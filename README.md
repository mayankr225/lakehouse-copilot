# Lakehouse Copilot

An AI agent that investigates data problems in a Databricks lakehouse. Ask it a question such as "Was anything wrong with the pipeline in February?" and it queries the tables, checks the run log and quality results, searches the runbooks, and answers with its evidence.

![Chat app start page: three example questions above a night skyline where each building is one day of taxi trips](docs/images/chat-app.png)

Underneath is a complete pipeline that turns raw NYC taxi trips into daily KPIs, with data quality checks, a quarantine for bad records and a log of every run. An MCP server gives the agent, or any other MCP client, guarded read-only access to it. The pipeline runs as a Lakeflow Job on Unity Catalog and Delta tables, and the agent runs in a chat app on Databricks Apps.

![Lakeflow Job run history with all five tasks successful: Bronze, Silver, Gold, Descriptions and Build_Doc_Chunks](docs/images/job-run.png)

## Architecture

![Architecture: a Lakeflow Job fills the copilot catalog, document search indexes the runbooks and table descriptions, an MCP server offers four tools over both, and an agent uses them to answer questions in a chat app, with traces in MLflow](docs/images/architecture.svg)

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

The job's last task, `06_build_doc_chunks`, splits the documentation into small, single-topic chunks: one per runbook section and one per table, taken from the descriptions in Unity Catalog. An AI Search index, `ops.doc_chunks_index`, embeds them with `databricks-qwen3-embedding-0-6b` and searches by meaning and keywords together (hybrid search). Each job run ends by starting an index sync, so search stays up to date with the runbooks and descriptions.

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

On your own machine the server signs in with a saved Databricks CLI login, and inside the chat app it uses the app's own service principal, so there are no tokens in the code. Queries run with that login's permissions. The app's service principal can only read the `copilot` catalog.

## Agent

[`agent/agent.py`](agent/agent.py) connects a language model, `gpt-oss-120b` on Databricks, to the four MCP tools. The model chooses a tool, the agent runs it and returns the result, and this repeats until the model can answer or reaches 25 rounds.

The instructions are in [`agent/prompt.md`](agent/prompt.md). For a simple fact, the agent runs one or two queries. For a problem, it works like an on-call engineer:

1. Check the run log for runs that did not succeed.
2. Check the quality results, because a successful run can still contain bad data.
3. Look at the rows behind each failed rule.
4. Look for bad values that passed the checks.
5. Search the runbooks before naming a cause.

It also has to separate incidents from normal noise, name the table behind every number, and say so when the data does not show the cause.

**Handling model failures.** The model sometimes returns an empty reply, with its next tool call written in its hidden reasoning. The agent keeps that reasoning out of the conversation, asks again with a tool call required, and turns the tools off in the last round so the model has to answer.

**Tracing.** Every question is saved as an MLflow trace, with the input, output and duration of each model and tool call.

## Testing the agent

[`tests/eval_questions.yml`](tests/eval_questions.yml) has eight questions with known answers: simple facts, the simulated incidents, a bad fare that passed the quality checks, a real drop in trips caused by a blizzard, and a question the data cannot answer. `tests/run_evals.py` asks one question and lists the expected facts missing from the answer. It accepts different spellings, so `2016-02-05` and `Feb 5` both count.

## Chat app

[`app/app.py`](app/app.py) is a Streamlit chat page that runs on Databricks Apps. It shows each step while the agent works, including the SQL it runs, and folds the steps away when the answer is ready. The skyline on the start page is a chart: each building is one day, and its height is that day's number of trips.

## Running it

**Pipeline**

1. Clone this repository as a Git folder in Databricks.
2. Create the `copilot` catalog and its `bronze`, `silver`, `gold` and `ops` schemas, using the cells in `pipeline/00_explore`.
3. Run `pipeline/01_setup` to create the run log table.
4. Run `02_bronze`, `03_silver`, `04_gold`, `05_apply_descriptions` and `06_build_doc_chunks` in that order, or as a Lakeflow Job with five dependent tasks. Give each task the parameter `job_run_id` with the value `{{job.run_id}}`.

The source, `samples.nyctaxi.trips`, is a sample table included with Databricks.

**Search index**

After the first pipeline run:

1. Create an AI Search endpoint named `copilot_vs`.
2. On `ops.doc_chunks`, create an index named `doc_chunks_index` in the `ops` schema: primary key `chunk_id`, embedding source column `text`, embedding model `databricks-qwen3-embedding-0-6b`, sync mode Triggered.
3. Run `07_vector_index` to test the search.

**MCP server, agent and app**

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

Ask the agent a question, run an evaluation question, or open the chat app:

```bash
python agent/agent.py "Which day had the fewest taxi trips?"
python tests/run_evals.py fares_feb_20
streamlit run app/app.py
```

**Deploying the app**

1. Create a Databricks App from this repository. [`app.yaml`](app.yaml) holds the start command.
2. Add two resources: a SQL warehouse with the key `sql-warehouse` (Can use), and the MLflow experiment `/Shared/lakehouse-copilot` (Can edit).
3. Give the app's service principal read access:

```sql
GRANT USE CATALOG, USE SCHEMA, SELECT ON CATALOG copilot TO `<service-principal-id>`;
```

4. Deploy the `main` branch.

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
| `06_build_doc_chunks` | Splits the runbooks and table descriptions into chunks and syncs the search index |
| `07_vector_index` | Connects to the search index and tests retrieval |

## Tech stack

Databricks, Unity Catalog, Delta Lake, PySpark, Lakeflow Jobs, Databricks AI Search, Model Context Protocol (FastMCP), MLflow, Databricks Apps, Streamlit, OpenAI Python client, Databricks SDK for Python and sqlglot.
