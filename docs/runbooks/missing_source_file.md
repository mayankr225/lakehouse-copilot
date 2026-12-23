# Missing source file

Some rows for a day never arrived. Usually one vendor file or partition is missing, so a single zip or group has no data while the rest of the day looks normal.

## Symptoms

- `copilot.ops.pipeline_runs` has a row with `status = 'PARTIAL'` and `rows_out` lower than `rows_in`. Its `batch_date` is the affected day, and `notes` says what is missing.
- A pickup zip that has trips almost every day has no row in `copilot.gold.daily_revenue_by_zip` on the affected day. The table only has rows for days with trips, so a missing file shows as a missing row, not a zero.
- The day's total in `copilot.gold.daily_trip_kpis` can look normal, because one zip is a small share of the day. Daily totals alone won't show this problem.
- `copilot.ops.dq_results` shows nothing unusual. The rules only check rows that arrived.
- Someone reports revenue or trips for a zip as zero, or a zip missing from a report, for one day."

## How to check

1. Look for partial loads in the run log:

```sql
SELECT batch_date, layer, rows_in, rows_out, rows_in - rows_out AS rows_missing, notes, job_run_id
FROM copilot.ops.pipeline_runs
WHERE status = 'PARTIAL'
ORDER BY started_at DESC;
```

2. Find busy zips with no trips on a day when the rest of the data arrived:

```sql
WITH days AS (
  SELECT DISTINCT trip_date FROM copilot.gold.daily_trip_kpis
),
busy_zips AS (
  SELECT pickup_zip, AVG(trips) AS avg_trips
  FROM copilot.gold.daily_revenue_by_zip
  GROUP BY pickup_zip
  HAVING COUNT(*) >= 40 AND AVG(trips) >= 5
)
SELECT d.trip_date, b.pickup_zip, ROUND(b.avg_trips, 1) AS usual_trips
FROM days d
CROSS JOIN busy_zips b
LEFT ANTI JOIN copilot.gold.daily_revenue_by_zip g
  ON g.trip_date = d.trip_date AND g.pickup_zip = b.pickup_zip
ORDER BY usual_trips DESC;
```

Each result row is a zip that usually has trips but has none on that date.

3. Rule out a real drop in demand. If the whole day is low across most zips, and there's no `PARTIAL` row, the cause is probably a real event such as severe weather or a holiday, not missing data:

```sql
SELECT trip_date, trips, revenue, avg_fare
FROM copilot.gold.daily_trip_kpis
ORDER BY trips
LIMIT 10;
```

## Likely causes

- The vendor sent the file late, or not at all.
- An upload or transfer failed partway through.
- The file was renamed or put in the wrong folder, so the loader skipped it.
- One partition of the day's data failed to land, while the others did.

## How to fix

1. Find which file or partition is missing, from the `notes` in `ops.pipeline_runs` and the zips found in check 2.
2. Ask the vendor to send it again.
3. Re-run the Lakeflow Job. Bronze overwrites, so the reload doesn't create duplicates.
4. Confirm the fix: the zip has a row again in `gold.daily_revenue_by_zip` for that date, and the newest run log entry for that date is `SUCCESS`.

Until it's fixed, revenue and trip counts for that day are understated for the affected zip. Tell anyone who uses the daily numbers.

## Prevention

- Compare each zip's trips per day with its usual level, and alert when a busy zip has none.
- Check how many files or partitions arrived against how many were expected, before loading.
- Alert on any `PARTIAL` row in `ops.pipeline_runs`.
