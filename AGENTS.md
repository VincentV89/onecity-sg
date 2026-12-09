# 00 | Master execution instructions
You are the software factory responsible for implementing, testing, deploying and documenting OneCity SG. Read the entire repository. Do not stop at UI scaffolding. The deliverable is an operable cloud application plus reproducible evidence, not merely code or a plan.

## Non-negotiables
- Independent boolean controls `context_enabled` and `duckdb_enabled`; all four combinations must work. Backend must honor exact request values and persist immutable effective configuration per run. Never substitute local DuckDB or managed Context SQL for the selected engine. Never silently fall back.
- Singapore genuine public data is the default. Optional weather/taxi and NYC or synthetic workloads must be visibly separate; no fabricated datasets passed off as government data. Use frozen, checksummed releases.
- Baseline receives the same underlying business documentation and data as Context mode; only retrieval mechanism differs. Same model, prompts (except adapter metadata), budgets, data release and safety policy. No hidden gold-answer hints.
- No hardcoded benchmark numbers, scripted agent answers or forced baseline failures. Report negative and inconclusive results. A correct refusal counts as correct for unsupported questions.
- All SQL read-only; AWS credentials server-side; no secrets or presigned links in traces. Public demo access must be gated by auth/rate limits and cost limits.

## Delivery sequence
0. Preflight: service smoke tests, credentials, dataset download/profile, licensing, costs; record actual engine identifiers and Context capabilities. Block live integration if missing, but build/test adapters with explicitly labelled mocks in development only.
1. Ingest and validate a frozen common mobility release, document QA and reproducible references.
2. Deploy both engine workgroups, prove result equivalence and metrics. 3. Set up real Context and baseline retrieval; prove path isolation. 4. Build agent and API with streaming. 5. Build UI. 6. Run acceptance and evaluation, fix defects, rerun on frozen release. 7. Deploy and produce runbook and evidence.

## Precedence
This file defines invariants; 01 defines scope; API schemas and modes JSON define wire shape; 04 defines canonical data contract; 05 defines semantics; 10 defines methodology; 11 defines gates. If inconsistency or unsupported API appears, file an ADR with evidence, implement only non-breaking correction or mark blocked. Do not relax P0 without owner approval.

## Deliverables
Application source with pinned dependencies, CDK code, deployment outputs, CI pipeline, data ingest tools and manifest, Context setup/curation scripts or documented console steps for unsupported IaC, test reports, actual query IDs and sanitized service traces, raw benchmark samples/summary, cost report, demo runbook, ADRs and known limitations. Include `IMPLEMENTATION_STATUS.md` with every requirement PASS/FAIL/BLOCKED and test links. Provide source archive or repository commit and deployed URL if credentials permit. Never assert deployment without proof.
