# Evidence index

| Path | What | Real service? |
|---|---|---|
| `preflight.json` (+ `/PREFLIGHT.md`) | Phase 0 checks: identity, SDK surface, Bedrock model probes, denied actions verbatim, URA/MRT-exit/station-code profile | **Real** AWS STS/Bedrock calls and real data.gov.sg / LTA static downloads |
| `dev/hybrid-bedrock-*.json` | Agent loop with the **real** Bedrock Opus 5.5 model over **MOCK_** Athena/Context/Glue and the synthetic MOCK_FIXTURE release | Model real; data and engines mocked. **Not a live gate, not an accuracy result** |
| `dev/hybrid-bedrock-batch-scores.json` | Deterministic scorer applied to the dev batch with fixture references | Dev only |
| `tests/pytest-junit.xml`, `tests/coverage-summary.json` | 184 pytest tests (unit, contract, adapters against real botocore models, failure injection, API flows), 87.81% line coverage | Mocks (labelled) |
| `tests/cdk-test-output.txt`, `tests/cdk-synth-summary.json` | CDK assertion tests and the synthesized template summary | synth only (deploy BLOCKED) |
| `tests/validate_spec.txt` | spec pack structural check | — |
| `e2e/playwright-results.json`, `e2e/screenshots/` | 24 Playwright tests in real Chromium (desktop 1440x900 and mobile 390x844), fixture mode | UI real; API in MOCK fixture mode |
| `live/<commit>/` | written by `pytest -m live` (post-deploy job): real run/query IDs, engine metadata, sanitized traces | **not yet produced (BLOCKED)** |

Every JSON file here is scanned for credentials and presigned URLs (`onecity_core.redaction.find_leaks`) before it
is written by the live tests. The factory scan of this directory found no leaks.
