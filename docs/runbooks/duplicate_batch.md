# Duplicate batch

Some data was loaded more than once, so the same trips appear twice in bronze.

## Symptoms

- `copilot.ops.dq_results` has a row with `rule_name = 'duplicate'` for the affected `batch_date`. `failed_count` is the number of extra copies.
- `copilot.bronze.trips_raw` has more rows for that day than silver keeps.
- If the duplicates weren't removed, trips and revenue in gold would be too high for that day. Silver removes exact duplicates, so gold is normally correct.

## How to check

1. See which days had duplicates, and what share of the day they were:

```sql
SELECT batch_date, failed_count, total_count,
       ROUND(100.0 * failed_count / total_count, 1) AS pct_duplicated
FROM copilot.ops.dq_results
WHERE rule_name = 'duplicate'
ORDER BY failed_count DESC;
```

A large share on a single day suggests a whole batch was replayed. One or two rows spread across many days is more likely normal noise in the source.

2. Compare bronze with what silver kept, per day:

```sql
WITH bronze AS (
  SELECT _batch_date AS day, COUNT(*) AS bronze_rows
  FROM copilot.bronze.trips_raw
  GROUP BY _batch_date
),
kept AS (
  SELECT _batch_date AS day, COUNT(*) AS kept_rows
  FROM (
    SELECT _batch_date FROM copilot.silver.trips
    UNION ALL
    SELECT _batch_date FROM copilot.silver.trips_quarantine
  )
  GROUP BY _batch_date
)
SELECT b.day, b.bronze_rows, k.kept_rows, b.bronze_rows - k.kept_rows AS duplicates_removed
FROM bronze b
JOIN kept k ON b.day = k.day
WHERE b.bronze_rows > k.kept_rows
ORDER BY duplicates_removed DESC;
```

3. Look at the repeated trips themselves:

```sql
SELECT tpep_pickup_datetime, tpep_dropoff_datetime, trip_distance, fare_amount,
       pickup_zip, dropoff_zip, COUNT(*) AS copies
FROM copilot.bronze.trips_raw
WHERE _batch_date = DATE'YYYY-MM-DD'
GROUP BY ALL
HAVING COUNT(*) > 1
ORDER BY copies DESC;
```

## Likely causes

- A job was re-run after a partial failure, and the part that had already loaded was loaded again.
- The source sent the same file twice, or sent a corrected file without removing the first.
- Two loads overlapped and both picked up the same file.

## How to fix

1. Check that gold is correct. Silver removes rows that match on all six trip columns: pickup and drop-off time, distance, fare, and pickup and drop-off zip.
2. If gold is correct, no data fix is needed. Find out upstream why the batch arrived twice, so it doesn't happen again.
3. If duplicates reached gold, re-run the job, then compare the day's trips in `gold.daily_trip_kpis` with the deduplicated count from check 2.

A file sent again with a corrected value isn't caught by this rule, because the two rows no longer match exactly. Look for trips that match on pickup and drop-off time and zips but have different fares.

## Prevention

- Keep a list of files already loaded, and skip any file that arrives again.
- Alert when the share of duplicates for a day is well above normal.
- Use a real trip ID from the source if one becomes available, and deduplicate on that.
