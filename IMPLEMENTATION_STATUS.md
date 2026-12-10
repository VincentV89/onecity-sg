# IMPLEMENTATION_STATUS — OneCity SG

**As of:** 2026-12-09 (factory build-and-test stage; the code-generation baseline was re-verified).
**Commit:** built on base `13625b9` (spec pack). The implementation commit SHA is assigned when the engine
commits this working tree. CI and deploy evidence will cite that SHA (`deploy.yml` records `merge_commit_sha`
in `deployment-outputs.json`).
**Deployed URL:** **none — not deployed (BLOCKED).** The factory runtime role cannot call CloudFormation, S3, IAM or
`sts:AssumeRole` on the deploy role (PREFLIGHT.md PF10, PF12, PF13). No deployment is claimed. The URL is added
here only after `deploy.yml` verifies it in a browser.

Status values are **PASS** (evidence linked), **FAIL**, or **BLOCKED** (exact missing prerequisite). A BLOCKED gate is
never counted as a pass. "Offline" means the evidence comes from labelled `MOCK_` adapters or a
synthetic `MOCK_FIXTURE` release. Per specs/11 that proves logic only and never substitutes for real AWS proof.

## Root blocker (applies to every BLOCKED live gate)
The factory runtime role `CollaborativeBedrock-Platform` can only invoke Bedrock. These were measured, verbatim,
in [PREFLIGHT.md](PREFLIGHT.md) and [docs/evidence/preflight.json](docs/evidence/preflight.json):
`ssm:GetParameter` on `/one-city-sg/lta-key`, `athena:ListEngineVersions`/`GetWorkGroup`, `glue:GetDatabases`,
`s3:ListAllMyBuckets`, `context:ListAgentContexts`, `cloudformation:ListStacks`, `iam:GetRole`,
`sts:AssumeRole` (deploy role), `ce:GetCostAndUsage`, `ec2:DescribeAvailabilityZones`: **AccessDenied**.
**Owner actions:** configure the deploy role's OIDC trust and CDK access, and set its ARN as
`AWS_DEPLOY_ROLE_ARN` in the GitHub `staging` environment. An initial import also requires the LTA key in AWS. The merged-PR deploy job
prepares missing staging resources and runs the live gates. See [the staging runbook](docs/runbooks/operations.md).
Local workflow, provisioning and CDK assertions are covered by
[test_workflows.py](tests/unit/test_workflows.py), [test_staging_smoke.py](tests/unit/test_staging_smoke.py) and
[stack.test.ts](infra/cdk/test/stack.test.ts). Local re-verification passed with 191 Python tests and seven CDK assertions. The live gates remain
BLOCKED pending a successful deployment.

## Build-and-test re-verification (2026-12-09)
Full log: [build-and-test-2026-12-09.md](docs/evidence/tests/build-and-test-2026-12-09.md).
- ruff lint/format, spec check, contract freshness: PASS
- pytest: 184 passed, 1 skipped, 87.85% coverage
- pip-audit and npm audit: clean
- web lint, typecheck and build: PASS
- Playwright: 24 passed, 1 skipped (deployed-only)
- CDK: 6/6 tests pass; synth produces 136 resources
- Live gates with `ONECITY_LIVE=1`: 9/9 BLOCKED with the exact missing prerequisite ([live-gates-BLOCKED.json](docs/evidence/live-probe/live-gates-BLOCKED.json))

The live AWS probe the same day shows the root blocker is unchanged. Two defects were fixed:
- BUG-001: the evidence directory was not committed.
- BUG-002: a live gate crashed with `KeyError` instead of reporting BLOCKED.

## Acceptance tests (specs/11)
| Test | Status | Evidence scope | Test command | Evidence |
|---|---|---|---|---|
| T01 toggle matrix (Playwright) | **PASS** | Real Chromium against the API in fixture mode | `cd apps/web && npx playwright test tests/toggles.spec.ts` | [playwright-results.json](docs/evidence/e2e/playwright-results.json) |
| T02 adapters exact per mode, zero cross-path calls | **BLOCKED** (live part) | Offline: PASS for all 4 modes via SDK-level counters and IAM synth. Live: needs real Context, Athena and the release (root blocker) | `pytest tests/integration/test_api_flows.py -k each_mode`; live `pytest -m live tests/live -k live_run_each_mode` | [pytest-junit.xml](docs/evidence/tests/pytest-junit.xml), [cdk-test-output.txt](docs/evidence/tests/cdk-test-output.txt) |
| T03 strict booleans 422; toggle affects next run only; concurrent users | **PASS** | API logic (mock adapters) | `pytest tests/integration/test_api_flows.py -k "non_boolean or missing_flag or immutable or concurrent"` | [pytest-junit.xml](docs/evidence/tests/pytest-junit.xml) |
| T04 compare: 4 children, shared settings, no substitution, null score | **PASS** | API and worker logic (mock adapters) | `pytest tests/integration/test_api_flows.py -k compare` | [pytest-junit.xml](docs/evidence/tests/pytest-junit.xml) |
| T05 real ingest ≥2 months, checksums, QA, reconciliation, geo gate, ≥30 cases | **BLOCKED** | LTA key unreadable (PF05) and no S3/Glue (PF09, PF10). Offline ingest QA/geo/manifest logic: PASS. Real public URA, exit and station data profiled: PASS (PF15, PF16) | `make ingest BUCKET=...`; offline `pytest tests/unit/test_ingest_*` | [preflight.json](docs/evidence/preflight.json) |
| T06 Context active; real search + traverse; digest parity; no gold leakage | **BLOCKED** | `context:*` denied (PF11). Offline: adapter (real botocore model), setup script, corpus parity and leakage scan PASS | `make context-setup ...`; live `pytest -m live -k context_search` | [pytest-junit.xml](docs/evidence/tests/pytest-junit.xml) |
| T07 both workgroups run equivalent SQL; effective engine verified; reuse off | **BLOCKED** | Athena denied (PF07, PF08). Workgroups defined and synthesized (enforced config, DuckDB engine value); verification logic PASS offline | live `pytest -m live -k engine_equivalence` | [cdk-synth-summary.json](docs/evidence/tests/cdk-synth-summary.json) |
| T08 wrong engine / unavailable preview / throttling / Context down → typed, no fallback | **PASS** | Failure injection with mocks (permitted by specs/11) | `pytest tests/integration/test_api_flows.py -k "mismatch or unverified or unavailable or throttling or model_unavailable"` | [pytest-junit.xml](docs/evidence/tests/pytest-junit.xml) |
| T09 SQL adversarial suite blocked before submission | **PASS** | 26 adversarial cases rejected; all 30 gold SQL and 7 workloads accepted and rendered in both dialects | `pytest tests/unit/test_sql_safety.py` | [pytest-junit.xml](docs/evidence/tests/pytest-junit.xml) |
| T10 abstention; real citations; numbers checked against rows | **BLOCKED** (live release) | Offline validator: PASS. Real Opus 5.5 on MOCK data (dev evidence, not a gate): Q31–Q36 abstained in modes A and B (12/12), and Q03/Q19 answered with row-validated numbers; deterministic scorer 16/16 on fixture references ([batch](docs/evidence/dev/hybrid-bedrock-batch.json), [scores](docs/evidence/dev/hybrid-bedrock-batch-scores.json)) | `pytest tests/unit/test_answer_validation.py`; live: `make evaluate` after ingest | [docs/evidence/dev/](docs/evidence/dev/) |
| T11 gold runner ≥30 cases × 4 modes × 3 reps; independent references; reproducible | **BLOCKED** | Needs a deployed API and a frozen SG release. Runner, references (cross-checked Q01/Q02/Q19/Q30) and deterministic scorer PASS offline | `make evaluate API=... RELEASE=... RELEASE_DIR=...` | [pytest-junit.xml](docs/evidence/tests/pytest-junit.xml) |
| T12 ≥6 workloads × 2 engines × ≥10 samples; hashes; warm-ups excluded | **BLOCKED** | Needs live Athena. Executor and statistics PASS offline (warm-ups, <8 pairs, mismatch) | `make benchmark API=... RELEASE=...` | [pytest-junit.xml](docs/evidence/tests/pytest-junit.xml) |
| T13 auth and ownership; no keys or presigned URLs; IAM least privilege | **PASS** (offline) / live re-check BLOCKED | 401 without token; other user gets 404; Cognito JWT validation; redaction; CDK IAM assertions | `pytest -k "unauthenticated or other_users or cognito or redact"`; `cd infra/cdk && npm test` | [pytest-junit.xml](docs/evidence/tests/pytest-junit.xml), [cdk-test-output.txt](docs/evidence/tests/cdk-test-output.txt) |
| T14 idempotency, worker restart, cancel, SSE reconnect, single terminal, quotas | **PASS** | Includes kill-after-submit restart with no duplicate Athena submission | `pytest tests/integration/test_api_flows.py -k "idempotent or restart or cancel or sse or quota"` | [pytest-junit.xml](docs/evidence/tests/pytest-junit.xml) |
| T15 UI 1440x900 and 390px, keyboard, axe, screenshots | **PASS** | Fixture-mode UI (banner shown); no serious or critical axe violations | `npx playwright test tests/a11y.spec.ts` | [screenshots](docs/evidence/e2e/screenshots/), [playwright-results.json](docs/evidence/e2e/playwright-results.json) |
| T16 exports with provenance; CSV formula escaping; IDs reconcile; not evaluated | **PASS** | API logic | `pytest -k "export or formula"` | [pytest-junit.xml](docs/evidence/tests/pytest-junit.xml) |
| T17 CDK deploy from clean env, smoke, CI logs, secret injection, rollback/teardown | **BLOCKED** | CloudFormation and AssumeRole denied (PF12, PF13). `cdk synth` and assertions PASS; runbook written | `deploy.yml` on merge | [cdk-synth-summary.json](docs/evidence/tests/cdk-synth-summary.json), [operations.md](docs/runbooks/operations.md) |
| T18 demo rehearsal on live system | **BLOCKED** | Needs a deployment and a release | follow [DEMO_RUNBOOK.md](docs/DEMO_RUNBOOK.md) | — |
| T19 P1 optional feeds | **BLOCKED** | No data access to probe coverage; P1 modules not activated (by design they stay off until their validation gates pass) | — | [KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md) |

**P0 gate: NOT MET.** T02, T05, T06, T07, T10, T11, T12, T17 and T18 are BLOCKED on the root blocker above.
None is reported as passed.

## Product requirements (specs/01, traceability per specs/14)
| Req | Status | Implementation | Tests |
|---|---|---|---|
| R01 independent controls, truth table, immutable snapshots, no fallback | **BLOCKED** (live T02) — offline PASS | `packages/core/onecity_core/{modes,runconfig}.py`, `services/worker/onecity_worker/{factory,instrumentation}.py`, `apps/web/src/components/ModeSwitches.tsx` | T01 PASS, T02 BLOCKED, T03 PASS, T08 PASS |
| R02 ask/select, release, single run, compare | **PASS** (logic) | `services/api/onecity_api/app.py`, `services/worker/onecity_worker/jobs.py`, `apps/web/src/app/{analyst,compare}` | T03, T04, T14 |
| R03 streaming, answer, tables/charts, provenance, SQL and engine evidence | **BLOCKED** (needs live T06/T07 evidence) — UI/SSE PASS | `RunDetail.tsx`, SSE in `app.py` | T15 PASS, T06/T07 BLOCKED |
| R04 real SG data, frozen manifest | **BLOCKED** | `pipelines/ingest/onecity_ingest/*` | T05 |
| R05 real Context + fair baseline with source parity | **BLOCKED** | `discovery/{context,baseline,corpus,text}.py`, `onecity_ingest/{corpus,context_setup}.py` | T02, T06, T08 |
| R06 Athena v3 + DuckDB, dedicated workgroups, verified engine | **BLOCKED** | `query/athena.py`, `infra/cdk/lib/onecity-stack.ts` | T07 |
| R07 safe agent, bounded loop, structured output, abstention | **BLOCKED** (live T10) — T09/T14 PASS | `agent/*`, `sql_safety.py` | T09, T10, T14 |
| R08 fixed-SQL benchmark and NL factorial | **BLOCKED** | `benchmark.py`, `eval/onecity_eval/runner.py` | T12 |
| R09 independent gold references, ≥30 cases, all outcomes | **BLOCKED** | `eval/onecity_eval/{references,scorer,report}.py` | T05, T11 |
| R10 auth, least privilege, read-only, cost/rate controls | **PASS** (offline) | `auth.py`, quotas and kill switch in `app.py`/`admin.py`, IAM in CDK, `sql_safety.py` | T09, T13, T14 |
| R11 exports with provenance | **PASS** | `export.py` | T16 |
| R12 automated deploy, tests, logs, cleanup, runbook, blockers | **BLOCKED** (deploy) | `.github/workflows/*`, `infra/cdk`, `docs/runbooks/*` | T17, T18 |
| R13 accessible responsive UI | **PASS** | `apps/web` | T01, T15 |
| R14 P1 taxi/rainfall/HDB | **BLOCKED** | design only (gates documented); not activated | T19 |
| R15 labelled synthetic/NYC scale benchmark | **BLOCKED** | release namespace prefix and synthetic labelling supported (`finalize_release(prefix, synthetic)`); no tier generated | T12, T19 |

## Requirement catalogue (requirements artifact)
| ID | Status | Path | Evidence / reason |
|---|---|---|---|
| fr-mode-toggles | PASS | `apps/web/src/components/ModeSwitches.tsx`, `lib/modes.ts` | T01 Playwright |
| fr-immutable-run-config | PASS | `onecity_core/runconfig.py`, `store.py` (immutable fields) | `test_modes_runconfig.py`, `test_store_dynamo.py`, T03 |
| fr-adapter-isolation | BLOCKED (live) | `factory.py`, `instrumentation.py`, CDK roles | offline counters PASS; live Search/Traverse trace needs Context |
| fr-no-fallback-typed-failures | PASS | `errors.py`, adapters, `runner.py` | T08 tests |
| fr-single-run | PASS | analyst page, `POST /runs`, cancel | flows + cancel tests |
| fr-compare-four | PASS | `jobs.py`, compare page | T04 tests and Playwright compare |
| fr-streaming-events | PASS | SSE in `app.py`, `lib/api.ts streamEvents` | SSE schema/reconnect test; Playwright timeline |
| fr-answer-and-evidence | BLOCKED (live query IDs) | `RunDetail.tsx` | UI PASS with MOCK ids; a real Athena query id needs live |
| fr-ingest-frozen-release | BLOCKED | `pipeline.py`, `release.py`, `sources.py` | PF05; offline e2e ingest test PASS |
| fr-data-quality-gates | PASS (offline) | `qa.py` | `test_ingest_qa_geo.py` (live data run BLOCKED) |
| fr-geo-mapping | PASS (offline) / live coverage BLOCKED | `geo.py`, `release.disabled_cases` | PF15/PF16 on real public geodata; trip-weighted coverage needs LTA facts |
| fr-shared-docs-corpus | PASS (offline) | `docs/corpus/*`, `onecity_ingest/corpus.py` | digest parity + leakage tests; Context import BLOCKED |
| fr-context-discovery | BLOCKED | `discovery/context.py` | PF11 |
| fr-baseline-discovery | PASS (offline) | `discovery/baseline.py` | determinism + zero-Context tests; Glue live BLOCKED |
| fr-athena-dual-engine | BLOCKED | CDK workgroups, `query/athena.py` | PF07/PF08 |
| fr-engine-verification | PASS (logic) / live BLOCKED | `query/athena.py` `_verify_engine` | Stubber tests: verified/mismatch/unverified |
| fr-sql-safety | PASS | `sql_safety.py` | T09 |
| fr-agent-bounded-loop | PASS (logic) | `agent/orchestrator.py`, `llm.py` | budgets/validation tests; real model dev hybrid runs |
| fr-structured-answer-validation | PASS | `agent/validation.py` | `test_answer_validation.py` |
| fr-abstention | BLOCKED (live release) | prompt + validation | dev hybrid batch with real model (labelled, not a gate) |
| fr-fixed-sql-benchmark | BLOCKED | `benchmark.py` | offline stats PASS |
| fr-gold-evaluation | BLOCKED | `eval/onecity_eval/*` | offline references/scoring PASS |
| fr-performance-lab-ui | PASS (UI) / live BLOCKED | `apps/web/src/app/performance` | Playwright smoke + admin-only 403 |
| fr-datasets-evaluation-ui | PASS (UI) | datasets/evaluation pages, coverage badge | Playwright; evaluation shows "not published" honestly |
| fr-export-provenance | PASS | `export.py`, `eval/onecity_eval/report.py` | T16 |
| fr-p1-optional-feeds | BLOCKED | — | T19 |
| fr-scale-benchmark-isolated | BLOCKED | synthetic labelling path | no tier generated |
| nfr-auth-ownership | PASS (offline) / live BLOCKED | `auth.py`, Cognito in CDK (self sign-up off) | T13 tests; `test_self_signup_rejected` live |
| nfr-least-privilege-secrets | PASS (synth) / live BLOCKED | CDK roles, `redaction.py`, SSM read in `sources.py` | CDK assertions, redaction tests |
| nfr-rate-cost-controls | PASS (app) / budget live BLOCKED | `app.py` quotas, kill switch, CDK budget + workgroup scan cutoff | quota/kill-switch tests; cdk test |
| nfr-idempotency-resilience | PASS | `store.py`, `runner.py`, `main.py` | T14 restart test |
| nfr-ui-accessibility-responsive | PASS | `apps/web` | T15 |
| nfr-ui-feedback-latency | PASS | analyst submit status | Playwright 10 trials, max 49 ms ([results](docs/evidence/e2e/playwright-results.json)) |
| nfr-observability | PASS (synth) / live BLOCKED | JSON logs + `run_finalized` metric filters, alarms, SNS, `/health` | cdk test (≥9 alarms); health test (no ARNs) |
| nfr-honest-reporting | PASS | MOCK labelling, fixture banner, nulls with reasons, this file | Playwright banner test; settings guard tests |
| nfr-test-suite | PASS | `tests/`, `apps/web/tests`, `infra/cdk/test` | 184 pytest (87.81% line coverage), 24 Playwright, 6 CDK |
| con-preflight | PASS | `onecity_ingest/preflight.py` | [PREFLIGHT.md](PREFLIGHT.md) (records the BLOCKED items) |
| con-region-model | PASS | `config/defaults.json` region, CDK `modelId` context | PF04; ADR-0012 |
| con-iac-preview-services | PASS (synth) | CDK + `context_setup.py` | ADR-0005, cdk test (no unknown types) |
| con-ci-pr-validation | PASS (static) | `.github/workflows/ci.yml` (single required check `ci-required`) | `test_workflows.py`, actionlint clean; first run happens on the PR |
| con-post-merge-deploy | PASS (static) / execution BLOCKED | `.github/workflows/deploy.yml` (`verify` re-runs ci.yml on `merge_commit_sha` before `deploy`) | `test_workflows.py`, actionlint clean; role trust unverified (PF13) |
| con-deployed-verification | BLOCKED | deploy job: live pytest + Playwright on URL | no deployment |
| con-cost-ceiling | PASS (guard) / actuals BLOCKED | `eval/onecity_eval/costs.py`, CDK budget | [COST_REPORT.md](docs/COST_REPORT.md); `ce:GetCostAndUsage` denied |
| con-adr-for-conflicts | PASS | `docs/adr/` (19 ADRs) | [docs/adr/README.md](docs/adr/README.md) |
| con-implementation-status | PASS | this file | — |
| con-deliverables | PASS (artifacts) / live evidence BLOCKED | see the deliverables table below | — |
| con-repo-hygiene | PASS | layout, `.gitignore`, no data committed. Build-and-test fixed BUG-001: `evidence/` used to ignore `docs/evidence/`; the pattern is now `/evidence/` | `python tests/validate_spec.py` PASS ([output](docs/evidence/tests/validate_spec.txt)), [run log](docs/evidence/tests/build-and-test-2026-12-09.md) |

## Deliverables (AGENTS.md)
| Deliverable | Location | Status |
|---|---|---|
| Application source, pinned deps | `packages/`, `services/`, `pipelines/`, `eval/`, `apps/web`; `uv.lock`, `apps/web/package-lock.json`, `infra/cdk/package-lock.json` | Delivered |
| CDK code | `infra/cdk` | Delivered (synth only) |
| Deployment outputs | produced by `deploy.yml` as `deployment-outputs.json` | BLOCKED (not deployed) |
| CI pipeline | `.github/workflows/ci.yml`, `deploy.yml` | Delivered |
| Ingest tools + manifest | `pipelines/ingest`, manifest written by `finalize_release` | Tools delivered; real manifest BLOCKED |
| Context setup scripts + console steps | `onecity_ingest/context_setup.py`, [context-setup.md](docs/runbooks/context-setup.md) | Delivered; execution BLOCKED |
| Test reports | [docs/evidence/tests](docs/evidence/tests), [docs/evidence/e2e](docs/evidence/e2e) | Delivered |
| Actual query IDs + sanitized service traces | written by live gates to `docs/evidence/live/<sha>/` | BLOCKED |
| Raw benchmark samples + summary | `make benchmark` → `performance.csv`, `benchmark-report.md` | BLOCKED |
| Cost report | [docs/COST_REPORT.md](docs/COST_REPORT.md) | Delivered (estimates; actuals BLOCKED) |
| Demo runbook | [docs/DEMO_RUNBOOK.md](docs/DEMO_RUNBOOK.md) | Delivered |
| ADRs + known limitations | [docs/adr](docs/adr), [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md) | Delivered |
| Make targets dev/test/deploy/ingest/preflight/evaluate/benchmark/destroy | [Makefile](Makefile) | Delivered |
