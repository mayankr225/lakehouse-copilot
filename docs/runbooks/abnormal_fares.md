# Abnormal fares

Fare values are wrong by a factor, or outside a sensible range. A typical cause is a unit mix-up, such as cents sent as dollars, which makes fares 100 times too high.

## Symptoms

- `copilot.ops.dq_results` has `fare_too_high` (fare above 500) or `non_positive_fare` (fare of 0 or less) rows for the affected day.
- The day's `avg_fare` or `revenue` in `copilot.gold.daily_trip_kpis` is higher than on similar days.
- Single trips with a large fare for a very short distance.

## How to check

1. See which days had fare rule failures:

```sql
SELECT batch_date, rule_name, failed_count, total_count
FROM copilot.ops.dq_results
WHERE rule_name IN ('fare_too_high', 'non_positive_fare')
ORDER BY failed_count DESC;
```

2. Look at the quarantined trips:

```sql
SELECT tpep_pickup_datetime, trip_distance, fare_amount, failed_rule
FROM copilot.silver.trips_quarantine
WHERE failed_rule IN ('fare_too_high', 'non_positive_fare')
ORDER BY fare_amount DESC;
```

If many fares are round multiples of 100, or a normal fare times 100, suspect a unit error.

3. Find bad fares that got past the rules. A small fare multiplied by 100 can still be under the 500 limit: a $3 fare becomes $300, which passes. These rows are in `silver.trips` and inflate gold. A very high fare per mile is the giveaway:

```sql
SELECT tpep_pickup_datetime, trip_distance, fare_amount,
       ROUND(fare_amount / trip_distance, 1) AS fare_per_mile
FROM copilot.silver.trips
WHERE trip_distance > 0
  AND fare_amount >= 100
  AND fare_amount / trip_distance > 30
ORDER BY fare_per_mile DESC;
```

4. Compare each day's average fare with the overall average:

```sql
SELECT trip_date, avg_fare,
       ROUND(avg_fare / AVG(avg_fare) OVER (), 2) AS vs_overall
FROM copilot.gold.daily_trip_kpis
ORDER BY vs_overall DESC
LIMIT 10;
```

One extreme fare among hundreds of trips barely moves the average, so use check 3 as well as this one.

## Likely causes

- A unit mix-up in the source, such as cents sent as dollars.
- A bug or bad release in the system that calculates fares.
- Refunds or cancellations sent as zero or negative fares.
- A meter fault that records the wrong distance or fare.

## How to fix

1. Confirm the pattern from checks 2 and 3: which day, which time window and roughly what factor.
2. Ask the source team to fix and resend the affected records.
3. For rows that got past the rules, add a rule that catches them, such as a fare-per-mile limit, and re-run the job.
4. Confirm the fix: check 3 returns no rows, and the day's `avg_fare` is back in line with similar days.

Until it's fixed, revenue for the affected day is overstated by every bad fare still in silver.

## Prevention

- Add a fare-per-mile rule as well as the fixed fare limit, so small fares multiplied by a factor are caught.
- Alert when a day's average fare moves far from its usual level.
- Agree units and allowed ranges with the source team, and check them when data arrives.
