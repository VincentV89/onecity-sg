# OneCity SG | Software factory specification
**Version 1.0 · 9 December 2026 · Specification pack + implementation (not deployed; see IMPLEMENTATION_STATUS.md)**

OneCity SG is an independent demonstration of AI-assisted cross-agency mobility analytics on Singapore public data. It is not an official government service. The objective is to measure discovery and answer correctness with AWS Context, and query latency with Amazon Athena powered by DuckDB, independently and together.

## Start here
1. Read `AGENTS.md` and `specs/01-PRD.md` first. Treat all P0 requirements as mandatory.
2. Execute Phase 0 from `specs/12-DEPLOYMENT.md`; produce an evidence-backed feasibility report before committing to the data release.
3. Read all specs, contracts and configs; plan implementation milestones against `specs/14-TRACEABILITY.md`.
4. Implement real AWS integration, data ingestion, web application, reference calculations, test suite and deployment. Run tests and deliver measured results. Do not fabricate numbers or silently emulate cloud services.

## Navigation
| File | Contents |
|---|---|
| AGENTS.md | Master build instructions, precedence, delivery gates |
| specs/01-PRD.md | Product scope, requirements, journeys |
| specs/02-UI-UX.md | Screen-level specifications |
| specs/03-ARCHITECTURE.md | Components, data flows and isolation |
| specs/04-DATA.md | Source acquisition, schemas, joins and QA |
| specs/05-CONTEXT.md | Context ingestion, semantics, baseline parity |
| specs/06-ATHENA.md | Engine routing, SQL, telemetry |
| specs/07-AGENT.md | Prompt, tool contracts, safety and orchestration |
| contracts/openapi.yaml | Public API contract |
| contracts/event.schema.json | Streaming event contract |
| eval/golden-questions.json | 36 question cases with reference recipes and assertions |
| eval/reference-recipes.md | Independent reference generation and scoring |
| eval/performance-queries.json | Fixed logical workloads with SQL |
| specs/10-BENCHMARK.md | Experimental protocol and reporting |
| specs/11-ACCEPTANCE.md | Test cases, gates and definition of done |
| specs/12-DEPLOYMENT.md | Infrastructure, rollout, operations |
| specs/13-DEMO-RUNBOOK.md | Live presenter flow and failure handling |
| specs/14-TRACEABILITY.md | Requirement-to-test mapping |
| config/* | Machine-readable modes, data sources and release defaults |
| SOURCES.md | Official documentation and known uncertainties |
| tests/validate_spec.py | Structural checks on this specification pack |

Run `python tests/validate_spec.py` to verify the pack's internal references. It does not test the yet-to-be-built application. The factory must implement executable application tests for the acceptance cases.

No AWS account, API credentials, actual dataset snapshot or empirical benchmark results are included. The geographic definition of CBD, time windows, UI choices and benchmark thresholds are explicit proposed demo conventions, not government policy.

## Implementation (factory delivery)
Current status, blockers and evidence for every requirement are in **[IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md)**.
Phase 0 results are in **[PREFLIGHT.md](PREFLIGHT.md)**.

| Path | What |
|---|---|
| `packages/contracts` | Pydantic mirrors of `contracts/*` (strict request models, typed error codes) |
| `packages/core` | settings, mode table, immutable RunConfig, DynamoDB/memory store, queues, redaction, shared prompt v1 |
| `services/api` | FastAPI `/api/v1` (Cognito JWT, ownership, idempotency, quotas, kill switch, SSE, exports, health) |
| `services/worker` | discovery adapters (Glue+BM25 baseline, AWS Context search/traverse), sqlglot SQL safety, managed Athena adapter with engine verification, bounded Bedrock agent, run executor, compare jobs, fixed-SQL benchmark, labelled `MOCK_` doubles |
| `pipelines/ingest` | preflight, LTA/data.gov.sg ingest, QA gates, geo mapping, frozen manifest, shared corpus + BM25 index, Context setup |
| `eval/onecity_eval` | independent references, deterministic scorer, gold factorial / benchmark runners, cost guard, reports |
| `apps/web` | Next.js static UI (`/analyst`, `/compare`, `/performance`, `/datasets`, `/evaluation`, `/runs/[id]`) + Playwright |
| `infra/cdk` | CDK TypeScript stack (staging): S3, DynamoDB, SQS, ECS Fargate (API + per-mode workers), ALB, CloudFront, Cognito, Athena workgroups, alarms, budget |
| `.github/workflows` | `ci.yml` (PR validation), `deploy.yml` (post-merge deploy of the merge commit + live smoke + browser check) |
| `docs/` | ADRs, runbooks, cost report, known limitations, corpus templates, evidence |

Quick start (local, labelled MOCK fixture mode): `make install && make test && make dev`, then open
http://127.0.0.1:8765/ (yellow fixture banner; synthetic data; not a benchmark).
