# ADR-0006 Pin Python 3.12

## Context
specs/03 names Python 3.12. The factory host runs 3.13.5.

## Decision
`requires-python = ">=3.12,<3.13"`, `.python-version` is 3.12, the Docker base is `python:3.12-slim`, and local
tests run on uv-managed CPython 3.12.16.

## Consequences
The same interpreter is used in CI, containers and tests. Pinned wheels (pyarrow, shapely, duckdb) are resolved
for 3.12.

## Alternatives rejected
3.13 everywhere (deviates from the spec without a reason).

## Evidence
`uv.lock`, `Dockerfile`, and PREFLIGHT.md PF03 (python 3.12.16).
