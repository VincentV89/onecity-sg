# Cost report — OneCity SG

Owner decision: USD 1000 soft ceiling. Live suites stop when projected cumulative spend would exceed USD 800
(`onecity_eval.costs.CostGuard`). Budgets are alerts, not caps.

## Measured spend so far (factory session, 2026-12-09)
| Driver | Usage measured | Cost basis | Amount |
|---|---|---|---|
| Bedrock `us.anthropic.claude-opus-5-5` | Preflight probes (~30 tokens) plus three dev hybrid runs (real model on MOCK data): the two saved in `docs/evidence/dev/` used 36,822 input / 2,928 output tokens; one earlier unsaved run used ~40k input / ~2.2k output | No verified price; estimate only, with the conservative placeholder in `eval/pricing.json` (USD 15 / 75 per M tokens) | **≈ USD 1.6 estimated, not an actual** |
| Athena, Glue, S3, Fargate, ALB, CloudFront, DynamoDB, Context | None. The factory role is denied these services (PREFLIGHT.md) | — | USD 0 (not deployed) |
| **Actual (Cost Explorer)** | **BLOCKED**: `ce:GetCostAndUsage` is denied to the factory role (PREFLIGHT PF14) | — | unknown |

## Projected staging cost (estimates, us-east-1 public list prices, to be confirmed by the owner)
| Driver | Assumption | Monthly / per-suite estimate |
|---|---|---|
| Fargate (ARM64, 6 always-on tasks: API + A/B/C/D/PERF workers, 0.5 vCPU / 1 GB) | ~USD 0.02 per task-hour | ≈ USD 87 / month |
| ALB + CloudFront + DynamoDB on-demand + S3 + CloudWatch logs (30-day retention) | low traffic demo | ≈ USD 25–35 / month |
| Experiment A (33–36 enabled cases × 4 modes × 3 reps ≈ 400–430 runs + warm-up) | ~40k input + 2.5k output tokens per run (measured in dev hybrid runs) | USD 105 at USD 5/25 per M tokens; **USD 315** at the conservative USD 15/75 placeholder |
| One full rerun of Experiment A (pre-approved) | same | same again |
| Experiment B (7 workloads × 2 engines × (2 warm-ups + 10 measured)) | 168 queries; v3 at USD 5/TB scanned with the 10 MB minimum; DuckDB pricing basis unverified (null) | < USD 5 for v3 at Singapore data sizes (the DuckDB amount is unknown) |
| AWS Context | pricing not verified | unknown; will be reported from Cost Explorer |

**Risk:** at the conservative token price, the full factorial plus one rerun (~USD 630) plus a month of
infrastructure (~USD 120) gets close to the USD 800 stop line. The cost guard checks Cost Explorer actuals
before each suite and halts with a report instead of overrunning. The owner should confirm the real Opus 5.5
token price in `eval/pricing.json` (`verified: true`) before the final suites.

## How actual cost is produced after deployment
`python -m onecity_eval factorial|benchmark` writes `costs.json` with each suite's pre-run projection, the Cost
Explorer actual (tag `project=onecity-sg`), the measured tokens and bytes per run, and whether prices were
verified. `make report` copies it into the report bundle.
