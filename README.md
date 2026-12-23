# Lakehouse Copilot

A data pipeline on Databricks that turns raw NYC taxi trips into daily KPIs, with data quality checks, a quarantine for bad records, and a log of every run. It runs as a Lakeflow Job on Unity Catalog and Delta tables.

![Lakeflow Job run with the bronze, silver and gold tasks all successful](docs/images/job-run.png)

## Architecture

```mermaid
flowchart LR
    SRC[(samples.nyctaxi.trips)] --> B
    subgraph JOB[Lakeflow Job: lakehouse_copilot_pipeline]
        B[02_bronze<br/>raw trips + metadata] --> S[03_silver<br/>dedupe + quality rules]
        S --> G[04_gold<br/>daily KPIs]
        G --> M[05_apply_descriptions<br/>table and column docs]
    end
    B --> BT[(bronze.trips_raw)]
    S --> ST[(silver.trips)]
    S --> SQ[(silver.trips_quarantine)]
    S --> DQ[(ops.dq_results)]
    G --> G1[(gold.daily_trip_kpis)]
    G --> G2[(gold.daily_revenue_by_zip)]
    YML[/metadata/tables.yml/] --> M
    B & S & G & M --> RUNS[(ops.pipeline_runs)]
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

Every table and column is described in [`metadata/tables.yml`](metadata/tables.yml). The `05_apply_descriptions` task copies these descriptions into Unity Catalog on every run, so they show in Catalog Explorer and stay in place when a table is recreated.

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

## Running it

1. Clone this repository as a Git folder in Databricks.
2. Create the `copilot` catalog and its `bronze`, `silver`, `gold` and `ops` schemas, using the cells in `pipeline/00_explore`.
3. Run `pipeline/01_setup` to create the run log table.
4. Run `02_bronze`, `03_silver`, `04_gold` and `05_apply_descriptions` in that order, or as a Lakeflow Job with four dependent tasks. Give each task the parameter `job_run_id` with the value `{{job.run_id}}`.

The source, `samples.nyctaxi.trips`, is a sample table included with Databricks.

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

## Tech stack

Databricks, Unity Catalog, Delta Lake, PySpark and Lakeflow Jobs.
