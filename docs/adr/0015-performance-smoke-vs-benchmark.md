# ADR-0015 Smoke vs benchmark distinguished by repetitions; benchmark admin-only

## Context
specs/02 lists a performance mode (interactive smoke or benchmark) and specs/12 makes benchmarks admin-only.
`PerformanceRequest` has no mode field and forbids additional properties.

## Decision
`repetitions == 1` is an interactive smoke run, open to any user, with no warm-ups. `repetitions > 1` is a
benchmark: admin group only (403 otherwise), 2 unmeasured warm-ups per engine and workload, and interleaved
randomized pairs. The job label records which it was.

## Evidence
`tests/integration/test_api_flows.py::test_benchmark_is_admin_only` and
`::test_admin_benchmark_runs_warmups_and_reports_speedup_rules`.
