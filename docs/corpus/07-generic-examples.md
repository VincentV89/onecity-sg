# Generic query patterns — release {{release_id}}

These generic patterns illustrate table usage. They are not evaluation questions.

Count the distinct node codes that appear in the node fact table for each mode in one month:

```sql
SELECT mode, COUNT(DISTINCT node_code) AS nodes
FROM fact_node
WHERE year_month = :M1
GROUP BY mode
ORDER BY mode
```

Inspect geographic mapping status of nodes by mode:

```sql
SELECT mode, mapping_status, COUNT(*) AS nodes
FROM dim_node
GROUP BY mode, mapping_status
ORDER BY mode, mapping_status
```

Role-playing joins from the origin-destination fact to the node dimension (origin role `o`, destination
role `n`), then to planning areas, for a single station code:

```sql
SELECT n.node_name, SUM(f.total_trips) AS trips
FROM fact_od f
JOIN dim_node o ON f.mode = o.mode AND f.origin_code = o.node_code
JOIN dim_node n ON f.mode = n.mode AND f.destination_code = n.node_code
WHERE f.year_month = :M1 AND f.mode = 'TRAIN' AND o.node_code = 'EXAMPLE_CODE'
GROUP BY n.node_name
ORDER BY trips DESC, n.node_name
LIMIT 20
```

Tap-in and tap-out totals by published day bucket for a single node:

```sql
SELECT day_type, SUM(tap_in) AS taps_in, SUM(tap_out) AS taps_out
FROM fact_node
WHERE year_month = :M1 AND mode = 'BUS' AND node_code = 'EXAMPLE_CODE'
GROUP BY day_type
ORDER BY day_type
```
