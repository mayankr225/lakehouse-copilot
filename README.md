# Lakehouse Copilot

A data pipeline on Databricks that turns raw NYC taxi trips into daily KPIs, with data quality checks, a quarantine for bad records, and a log of every run. An MCP server on top gives AI clients guarded, read-only access to the data and to a searchable set of runbooks, so they can look into data problems with real numbers.

The pipeline runs as a Lakeflow Job on Unity Catalog and Delta tables. Document search uses Databricks AI Search.

![Lakeflow Job run with the bronze, silver and gold tasks all successful](docs/images/job-run.png)

## Architecture

```mermaid
%%{init: {"flowchart": {"curve": "basis", "nodeSpacing": 40, "rankSpacing": 60}}}%%
flowchart LR
    SRC[("samples.nyctaxi.trips")]:::source --> JOB
    YML[/"metadata/tables.yml"/]:::source --> JOB

    subgraph JOB["Lakeflow Job"]
        direction TB
        B("02_bronze") --> S("03_silver")
        S --> G("04_gold")
        G --> M("05_apply_descriptions")
    end

    subgraph UC["Unity Catalog: copilot"]
        direction LR
        BT[("bronze")]:::bronze
        ST[("silver")]:::silver
        GT[("gold")]:::gold
        OT[("ops")]:::ops
    end

    subgraph DOCS["Document search"]
        direction TB
        C("06_build_doc_chunks") --> DC[("ops.doc_chunks")]
        DC --> IX[("AI Search index")]
    end

    JOB ==> UC
    UC -->|descriptions| DOCS
    RB[/"docs/runbooks"/]:::source --> DOCS
    UC <-->|"list_tables<br/>describe_table<br/>run_sql"| SV{{"MCP server"}}:::mcp
    DOCS <-->|search_docs| SV
    SV <-->|MCP| AI(["AI client"]):::ai

    classDef source fill:#f4f4f5,stroke:#a1a1aa,color:#27272a
    classDef bronze fill:#f3e3d3,stroke:#b87333,color:#5c3317
    classDef silver fill:#eef1f4,stroke:#8a96a3,color:#334155
    classDef gold fill:#fbefc7,stroke:#c9a227,color:#5c4a0b
    classDef ops fill:#dbeafe,stroke:#3b82f6,color:#1e3a8a
    classDef mcp fill:#ede9fe,stroke:#7c3aed,color:#3b0764,stroke-width:2px
    classDef ai fill:#7c3aed,stroke:#5b21b6,color:#ffffff,stroke-width:2px
    classDef step fill:#ffffff,stroke:#2563eb,color:#1e293b
    classDef doc fill:#ffffff,stroke:#0d9488,color:#134e4a
    class B,S,G,M step
    class C,DC,IX doc

    style JOB fill:#eff6ff,stroke:#2563eb,stroke-width:1.5px,color:#1e3a8a
    style UC fill:#f8fafc,stroke:#64748b,stroke-width:1.5px,color:#334155
    style DOCS fill:#f0fdfa,stroke:#0d9488,stroke-width:1.5px,color:#134e4a

    linkStyle default stroke:#64748b,stroke-width:1.5px
```

All tables live in the `copilot` catalog.

| Layer | Table | One row is |
|---|---|---|
| Bronze | `bronze.trips_raw` | a trip as it arrived, plus load time, source and batch date |
| Silver | `silver.trips` | a unique trip that passed every quality rule |
| Silver | `silver.trips_quarantine` | a trip that failed a rule, with the rule's name |
| Gold | `gold.daily_trip_kpis` | a day: trips, revenue, average fare and average distance |
| Gold | `gold.daily_revenue_by_zip` | a day and pickup zip: trips and revenue |
| Ops | `ops.pipeline_runs` | a log entry for a layer's run |
| Ops | `ops.dq_results` | a day and rule: failed rows and total rows |
| Ops | `ops.doc_chunks` | a runbook section or a table description, ready for search |

Every pipeline table and column is described in [`metadata/tables.yml`](metadata/tables.yml). The `05_apply_descriptions` task copies these descriptions into Unity Catalog on every run, so they show in Catalog Explorer and stay in place when a table is recreated.

## Data quality

Silver checks each trip in this order and records the first rule it breaks:

| Rule | Fails when |
|---|---|
| `non_positive_fare` | `fare_amount <= 0` |
| `fare_too_high` | `fare_amount > 500` |
| `negative_distance` | `trip_distance < 0` |
| `dropoff_before_pickup` | drop-off is at or before pickup |

Failed trips go to the quarantine table instead of being deleted, so they can be reviewed later.

**Duplicates.** The source has no trip ID, so two rows count as the same trip only when all six source columns match: pickup and drop-off time, distance, fare, and pickup and drop-off zip. Load metadata is left out, so a file loaded twice is still recognised.

## Run logging and failures

Each layer writes its rows in, rows out, status, start and finish time, and notes to `ops.pipeline_runs`. Every row also records the Lakeflow Job run ID, passed to each task as the `job_run_id` parameter, so each log entry links back to the exact run that wrote it. The status is `SUCCESS`, `PARTIAL` or `FAILED`. When a layer fails, the error is logged and raised again, so the job stops before the next layer runs.

## Simulated incidents

The bronze notebook adds three common production problems to the data, so the checks have something real to work on:

| Date | Problem | Simulates | Where it shows |
|---|---|---|---|
| 2016-02-05 | About 10% of the day's trips arrive twice | A replayed batch | Duplicates in `ops.dq_results` |
| 2016-02-12 | No trips from pickup zip 10001 | A vendor file that never arrived | `PARTIAL` entry in `ops.pipeline_runs` |
| 2016-02-20 | Some fares are multiplied by 100 | A unit error at the source | `fare_too_high` rule |

The measured outcome of each incident is recorded in [`tests/incidents.md`](tests/incidents.md).

## Runbooks

[`docs/runbooks/`](docs/runbooks/) has a guide for each common data problem, with symptoms, SQL checks against these tables, likely causes, fixes and prevention:

| Runbook | Problem |
|---|---|
| [`missing_source_file.md`](docs/runbooks/missing_source_file.md) | Rows or partitions that never arrived |
| [`duplicate_batch.md`](docs/runbooks/duplicate_batch.md) | Data loaded more than once |
| [`abnormal_fares.md`](docs/runbooks/abnormal_fares.md) | Fares wrong by a factor or out of range |

## Document search

`06_build_doc_chunks` splits the documentation into small, single-topic chunks: one per runbook section and one per table, taken from the descriptions in Unity Catalog. An AI Search index, `ops.doc_chunks_index`, embeds them with `databricks-qwen3-embedding-0-6b` and searches by meaning and keywords together (hybrid search).

`07_vector_index` tests the search with six questions phrased the way an on-call engineer would ask them. The right document comes first for 5 of the 6 and is in the top 3 for all 6, so searches return three results by default.

## MCP server

[`mcp_server/server.py`](mcp_server/server.py) is a [Model Context Protocol](https://modelcontextprotocol.io) server built with FastMCP. It offers four tools:

| Tool | What it does |
|---|---|
| `list_tables` | Lists the tables with their descriptions |
| `describe_table` | Returns a table's columns, types and descriptions |
| `run_sql` | Runs one `SELECT` query and returns the rows |
| `search_docs` | Finds the runbook sections and table descriptions that match a question |

**Guardrails.** `run_sql` parses each query with `sqlglot` before anything reaches Databricks:

- Only a single `SELECT` statement is allowed, so `DROP`, `INSERT` or a second statement after a `;` is refused.
- Every table must be in the `bronze`, `silver`, `gold` or `ops` schema of the `copilot` catalog, including tables inside subqueries.
- Results stop at 200 rows, and a query is cancelled after 50 seconds.

`search_docs` returns at most five results. Errors come back as text, so the AI can correct a query and try again.

The server signs in with a saved Databricks CLI login, so there are no tokens in the code. Queries run with that login's permissions. For shared use, give it a login with read-only access to the `copilot` catalog.

## Running it

**Pipeline**

1. Clone this repository as a Git folder in Databricks.
2. Create the `copilot` catalog and its `bronze`, `silver`, `gold` and `ops` schemas, using the cells in `pipeline/00_explore`.
3. Run `pipeline/01_setup` to create the run log table.
4. Run `02_bronze`, `03_silver`, `04_gold` and `05_apply_descriptions` in that order, or as a Lakeflow Job with four dependent tasks. Give each task the parameter `job_run_id` with the value `{{job.run_id}}`.

The source, `samples.nyctaxi.trips`, is a sample table included with Databricks.

**Search index**

1. Run `06_build_doc_chunks` to create `ops.doc_chunks`.
2. Create an AI Search endpoint named `copilot_vs`.
3. On `ops.doc_chunks`, create an index named `doc_chunks_index` in the `ops` schema: primary key `chunk_id`, embedding source column `text`, embedding model `databricks-qwen3-embedding-0-6b`, sync mode Triggered.
4. Run `07_vector_index` to test the search. After changing a runbook, run `06_build_doc_chunks` again and sync the index.

**MCP server**

With Python 3.13 and the [Databricks CLI](https://docs.databricks.com/aws/en/dev-tools/cli/install) installed:

```bash
databricks auth login --host <your-workspace-url> --profile lakehouse

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

fastmcp list mcp_server/server.py
fastmcp call mcp_server/server.py run_sql query="SELECT * FROM copilot.gold.daily_trip_kpis ORDER BY trips LIMIT 3"
fastmcp call mcp_server/server.py search_docs question="Some fares look about 100 times too high"
```

| Environment variable | Purpose | Default |
|---|---|---|
| `DATABRICKS_CONFIG_PROFILE` | The CLI login to use | `lakehouse` |
| `DATABRICKS_WAREHOUSE_ID` | The SQL warehouse that runs queries | The first one in the workspace |

## Notebooks

| Notebook | Purpose |
|---|---|
| `00_explore` | Explores the source data |
| `01_setup` | Creates the run log table |
| `_common` | Shared `log_run` helper |
| `02_bronze` | Loads raw trips |
| `03_silver` | Removes duplicates, applies rules and quarantines bad rows |
| `04_gold` | Builds the daily KPI tables |
| `05_apply_descriptions` | Applies the descriptions in `metadata/tables.yml` to Unity Catalog |
| `06_build_doc_chunks` | Splits the runbooks and table descriptions into chunks for search |
| `07_vector_index` | Connects to the search index and tests retrieval |

## Tech stack

Databricks, Unity Catalog, Delta Lake, PySpark, Lakeflow Jobs, Databricks AI Search, Model Context Protocol (FastMCP), Databricks SDK for Python and sqlglot.
