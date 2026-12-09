# Architecture decision records

Every spec conflict, unsupported or changed API, and owner decision is recorded here (AGENTS.md precedence:
file an ADR with evidence, implement only non-breaking corrections, never relax P0). Each ADR has Context,
Decision, Consequences, Alternatives rejected and Evidence.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-lta-key-in-ssm.md) | LTA AccountKey read from SSM Parameter Store, not Secrets Manager | Accepted |
| [0002](0002-abstention-cases-count-as-enabled.md) | Abstention cases count toward the >= 30 enabled golden cases | Accepted (owner) |
| [0003](0003-deterministic-rubric-pending-human-review.md) | Deterministic rubric; narrative caveats pending human review; no LLM judge | Accepted (owner) |
| [0004](0004-post-merge-deploy-existing-role.md) | Post-merge deploy to a single staging env with the existing OIDC deploy role | Accepted (owner) |
| [0005](0005-preview-service-iac.md) | Preview-service IaC: DuckDB workgroup via CloudFormation, AWS Context via scripted SDK | Accepted |
| [0006](0006-python-3-12-pin.md) | Pin Python 3.12 in containers and CI | Accepted |
| [0007](0007-static-export-cloudfront-alb.md) | Next.js static export on S3/CloudFront; same-origin /api to ALB with origin-verify header | Accepted |
| [0008](0008-additive-effective-config-fields.md) | openapi.yaml stays JSON; additive response fields only | Accepted |
| [0009](0009-event-status-vocabulary.md) | Mapping between run status and streamed event types | Accepted |
| [0010](0010-cbd-label-and-station-mapping.md) | CBD label verification and exit-based station area mapping | Accepted |
| [0011](0011-cost-estimates.md) | Cost estimates: v3 labelled estimate, DuckDB null | Accepted |
| [0012](0012-model-profile-and-settings.md) | Pinned Opus 5.5 US inference profile; no temperature; toolChoice auto | Accepted |
| [0013](0013-discovery-budget-interpretation.md) | Discovery budget applied per discover call, identically for both paths | Accepted |
| [0014](0014-explicit-orchestration.md) | Explicit Python agent loop instead of Strands | Accepted |
| [0015](0015-performance-smoke-vs-benchmark.md) | Smoke vs benchmark distinguished by repetitions; benchmark admin-only | Accepted |
| [0016](0016-per-mode-workers-and-iam.md) | One worker service and IAM role per mode; enforced workgroup configuration | Accepted |
| [0017](0017-sql-dialect-and-parameters.md) | Logical SQL rendered per dialect with sqlglot; parameters bound by the release | Accepted |
| [0018](0018-offline-scoring-and-report-publication.md) | Accuracy scored offline; evaluation report published without reference values | Accepted |
| [0019](0019-sdk-instrumentation-and-anyvalue.md) | SDK-level call instrumentation; Context AnyValue properties | Accepted |
