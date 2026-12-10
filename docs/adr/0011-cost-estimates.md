# ADR-0011 Cost estimates: v3 labelled estimate, DuckDB null

## Context
specs/06 forbids applying a bytes x v3 price to DuckDB and requires labelling estimated versus actual cost.

## Decision
Engine v3 queries get `estimated_cost_usd = max(scanned, 10 MB) / 1e12 x 5 USD`, the public us-east-1
on-demand rate, labelled as an estimate in the UI and the CSV. DuckDB queries get `null` with
`metrics_null_reasons.estimated_cost_usd`. Actual spend comes only from Cost Explorer (evaluator role). Projection
inputs live in `eval/pricing.json` with `verified: false` until the owner confirms the rates.

## Evidence
`tests/unit/test_athena_adapter.py` (cost on v3, null on DuckDB).
