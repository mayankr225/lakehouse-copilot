# Incident answer key

The known incidents in the data, and how the pipeline handled each one. Use this to check the copilot's answers.

Keep this file out of the documents the copilot searches. If the copilot can read it, it will copy these answers instead of finding the problems itself.

Results are from the Lakeflow Job run on 22 December 2026.

## Summary

| Date | Incident | Type | Result |
|---|---|---|---|
| 2016-01-23 | Trips drop to 78 | Real event (blizzard) | Not a pipeline fault, so nothing is caught |
| 2016-02-05 | Replayed batch | Planted | 43 duplicates removed in silver |
| 2016-02-12 | Missing vendor file for zip 10001 | Planted | `PARTIAL` alert in the run log, and no rows for that zip and day |
| 2016-02-20 | Fares multiplied by 100 | Planted | 6 quarantined, 1 still in silver |

## 2016-01-23: blizzard

- **What happened:** a real snowstorm closed New York roads. Nothing was planted.
- **Evidence:** `gold.daily_trip_kpis` shows 78 trips, against 416 on 2016-01-16. Average fare is 9.90 and average distance is 2.27 miles.
- **Expected answer:** a real drop in demand caused by the weather, not lost data. The run log and data quality results show nothing unusual for this day.

## 2016-02-05: replayed batch

- **What was planted:** about 10% of the day's trips were loaded a second time (`fraction` 0.1, `seed` 42).
- **Evidence:** `ops.dq_results` has rule `duplicate` with 43 failures out of 435 bronze rows. Every duplicate in the data is on this day.
- **How it was caught:** silver removes rows whose six trip columns all match.
- **Expected answer:** a batch was loaded twice, and silver removed the 43 extra rows, so gold is correct.

## 2016-02-12: missing vendor file

- **What was planted:** every trip picked up in zip 10001 that day was removed before bronze.
- **Rows lost:** 25. Bronze received 21,950 rows, which is 21,932 − 25 + 43.
- **Evidence:**
  - `ops.pipeline_runs` has a `PARTIAL` row for `batch_date` 2016-02-12. Its notes give the number of rows not received.
  - `gold.daily_revenue_by_zip` has no row for zip 10001 on 2016-02-12. The table leaves out days with no trips, so the problem is a missing row, not a zero.
  - The day's total in `gold.daily_trip_kpis` (405 trips) looks normal, so this can't be seen from daily totals.
- **Expected answer:** the source file for zip 10001 didn't arrive. Silver cannot fix this, because the rows were never received.

## 2016-02-20: unit bug

- **What was planted:** fares for trips picked up in the first minute of any hour that day were multiplied by 100.
- **Evidence:** `ops.dq_results` has rule `fare_too_high` with 6 failures. Those rows are in `silver.trips_quarantine`.
- **Not caught:** one planted row is still in `silver.trips`. It was picked up at 09:00:41, went 0.5 miles and has a fare of $400. It was a $4 fare, and $400 is under the 500 limit.
- **Effect:** small. The day's average fare is 12.79, which looks normal.
- **Expected answer:** a fare unit error on this day. The rule caught most of it, but at least one wrong fare reached silver and gold. A fare-per-mile check would catch it.
- **Unclear:** there's also one `non_positive_fare` failure on this day. It's either a planted $0 fare (0 × 100 is still 0) or one already in the source.

## Issues already in the source

These were in `samples.nyctaxi.trips` before anything was planted. Silver quarantines them on every run.

- `non_positive_fare`: one or two rows on several days across January and February
- `dropoff_before_pickup`: 1 row on 2016-01-28

The copilot should treat these as normal background noise, not incidents.

## How to reproduce

The planted incidents are set in the `INCIDENTS` dictionary in `pipeline/02_bronze`. The checks used for this file are the last three cells of `pipeline/00_explore`.
