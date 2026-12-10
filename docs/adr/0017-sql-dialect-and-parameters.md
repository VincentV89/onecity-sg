# ADR-0017 Logical SQL rendered per dialect with sqlglot; parameters bound by the release

## Context
Athena does not translate SQL between engines: a DuckDB workgroup needs the DuckDB dialect
(duckdb-engine-override.html).

## Decision
The agent and the fixed workloads write one logical SQL (Trino-compatible). The pinned sqlglot parses and
validates it, binds `:M0`/`:M1` as typed string literals from the frozen release (caller values that differ are
rejected), qualifies tables as `awsdatacatalog.<release_db>.<table>`, and renders `trino` for v3 and `duckdb` for
DuckDB. Logical and rendered SQL hashes are logged per query. Every gold reference SQL and P01-P07 renders for
both dialects (tested).

## Consequences
Translation is mechanical and identical for both engines. No engine-specific tuning is applied.

## Evidence
`tests/unit/test_sql_safety.py::test_gold_reference_and_workload_shapes_accepted`.
