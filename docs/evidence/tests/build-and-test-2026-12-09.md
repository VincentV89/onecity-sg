# Build and test run — 2026-12-09 (factory build-and-test stage)

Run on a clean copy of the git-tracked tree (`git ls-files | tar` into `/tmp/oc`). The workspace mount returns an
empty listing for the repo root, so tools that walk from `.` (ruff) find no files there.
Toolchain: uv 0.13.x / Python 3.12, Node 24.22.3, Playwright Chromium headless shell 159.

| Step | Command | Result |
|---|---|---|
| Python deps | `uv sync --frozen --all-groups` | OK (lockfile honoured) |
| Spec pack check | `uv run python tests/validate_spec.py` | PASS (4 modes, 36 gold cases, 7 workloads; structural only) |
| Lint / format | `uv run ruff check .` / `uv run ruff format --check .` | PASS / 135 files formatted |
| Generated contracts current | `scripts/gen_ts_contracts.py --check`, `onecity_eval.public_questions --check` | PASS |
| Unit + integration (MOCK_ adapters) | `uv run pytest --cov` | **184 passed, 1 skipped** (live module), coverage **87.85%** (floor 80%) — [pytest-junit.xml](pytest-junit.xml), [coverage-summary.json](coverage-summary.json) |
| Python dependency scan | `pip-audit -r <uv export> --strict` | No known vulnerabilities |
| Web | `npm ci && npm run lint && npm run typecheck && npm run build` | PASS; static export of 10 pages |
| Web dependency scan | `npm audit --omit=dev --audit-level=high` | 0 vulnerabilities |
| E2E (real Chromium, fixture mode) | `npx playwright test` | **24 passed, 1 skipped** (`deployed.spec.ts` needs `PLAYWRIGHT_BASE_URL`) — [playwright-results.json](../e2e/playwright-results.json) |
| CDK | `npm ci && npm test` | 6/6 assertion tests pass |
| CDK synth | `npx cdk synth -q -c env=staging ...` | PASS, 136 resources — [cdk-synth-summary.json](cdk-synth-summary.json). The first attempt failed because it ran before `apps/web/out` existed. `ci.yml` and `deploy.yml` build the web assets first. |
| Live gates | `ONECITY_LIVE=1 pytest -m live tests/live` | **9 skipped as BLOCKED** (no deployed API, release id, Context id or Cognito client) — [live-gates-BLOCKED.json](../live-probe/live-gates-BLOCKED.json) |

## Defects found and fixed in this stage
- **BUG-001 (High): evidence was never committed.** `.gitignore` had `evidence/`, which also matches `docs/evidence/`.
  Every evidence link in `IMPLEMENTATION_STATUS.md` pointed at untracked files. Fixed by changing the pattern to
  `/evidence/`, so only the CI scratch dir at the repo root stays ignored. The evidence tree was scanned with
  `onecity_core.redaction.find_leaks` and has 0 leaks.
- **BUG-002 (Medium): one live gate crashed and was not reported BLOCKED.** `test_unauthenticated_denied` and
  `test_health_dependencies` read `os.environ["ONECITY_API_URL"]` directly. With no URL set, they raised `KeyError`
  and did not report BLOCKED. Fixed with a shared `base_url` fixture that writes `BLOCKED.json` and skips. Re-run: 9/9 BLOCKED, 0 errors.

## Live AWS probe (factory role, 2026-12-09)
`sts:GetCallerIdentity` works (account 879594333699, role `CollaborativeBedrock-Platform`). These calls return
AccessDenied ("no identity-based policy allows"): `ssm:GetParameter` on `/one-city-sg/lta-key`,
`athena:ListWorkGroups`, `athena:ListEngineVersions`, `glue:GetDatabases`, `s3:ListAllMyBuckets`,
`cloudformation:ListStacks`, `context:ListAgentContexts`. The root blocker in PREFLIGHT.md is unchanged.
