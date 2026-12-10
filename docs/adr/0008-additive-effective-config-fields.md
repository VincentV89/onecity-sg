# ADR-0008 openapi.yaml stays JSON; additive response fields only

## Context
`contracts/openapi.yaml` is JSON-formatted because `tests/validate_spec.py` parses it with `json.loads`.
The response schemas omit fields the specs require for isolation and provenance: discovery path, budgets,
corpus/index digests, requested_at, execution_kind, engine verification status, accuracy status.

## Decision
The file stays JSON and the request schemas are unchanged (strict, `additionalProperties: false`). Response
schemas that do not set `additionalProperties: false` (EffectiveConfig, Run, QueryEvidence, Job) gain
**additive** fields only, mirrored in `onecity_contracts.models`. Typed error codes are enumerated in
`onecity_contracts.errors.ErrorCode`, and the error envelope keeps `code`/`message`/`retryable`.

## Consequences
Existing clients are unaffected. `tests/unit/test_contracts.py` checks that request models match the OpenAPI
fields exactly and that every required response field exists. The web client types are generated from the
OpenAPI file (`scripts/gen_ts_contracts.py --check` runs in CI).

## Alternatives rejected
Converting to YAML (breaks validate_spec.py), and editing request schemas (breaking).

## Evidence
`tests/unit/test_contracts.py`, `apps/web/src/lib/contracts.ts`.
