# 03 | Architecture
## Default deployment (proposed)
Region us-east-1 (both services available per official docs; account access preflight mandatory). Frontend Next.js static-capable SPA on S3/CloudFront or Next.js server container if needed; FastAPI service on ECS Fargate behind ALB, Cognito authentication, same-origin `/api` routing, DynamoDB run/event metadata, S3 private artifacts, Glue catalog, Athena workgroups, Bedrock model, Context service, CloudWatch. Background execution via SQS + Fargate worker; worker handles long runs, heartbeat and cancellation; local dev uses in-process adapter only. API SSE from persisted events supports reconnect. Choose CDK TypeScript; Python 3.12 backend and PyArrow/GeoPandas ingest. No need for Kubernetes. Keep costs bounded; select region supported by model and both services. Cross-region model profile allowed only if explicitly approved and recorded, same all modes.

```mermaid
flowchart TD
 U[Analyst UI] --> API[Authenticated API]
 API --> Q[SQS run queue]
 Q --> O[Shared agent worker]
 O -->|context off| B[Glue plus baseline BM25 docs]
 O -->|context on| C[AWS Context search/traverse]
 B --> L[Shared Bedrock model and planner]
 C --> L
 L --> V[SQL safety validator]
 V -->|duckdb off| T[Athena v3 workgroup]
 V -->|duckdb on| D[Athena DuckDB workgroup]
 T --> S[S3 Parquet and Glue]
 D --> S
 O --> E[Run events and results]
 E --> API
```

## Isolation contract
At submission resolve immutable RunConfig: two required bools, release ID, model ID/version, prompt version, retrieval budget, engine/workgroup, dataset hash, Context graph revision or stable curated manifest digest, baseline index digest, requested time, execution kind. Compare parent creates four child runs with same common settings. Dependency injection creates exactly one DiscoveryAdapter and one QueryAdapter per child. Never share memory/caches/plans across modes. Mode flags determine adapters, not prompt persuasion. Context on can use shared schema lookup for validation only (not alternative discovery); baseline on no Context credentials or calls. Enforce with separate worker task roles or separate adapter workers for Context capability and engine workgroup permission where practical; at minimum instrument and assert no cross-path calls plus IAM workgroup restrictions. If service blocked return typed error, do not change requested flags.

## Interfaces
`discover(question, release_id, budget) -> EvidenceBundle` with nodes/docs/table IDs, relationship hints, source locator, confidence/rank, adapter trace. `describe_table(table_id)` returns canonical schema; no hidden semantics. `execute(logical_sql, parameters, config) -> QueryResult` with actual dialect, engine, workgroup, query ID, status, rows, column types, stats nullable, timings and provenance. `cancel(query_id)` routes to original engine adapter. `score(run, gold)` offline isolated, no gold access from agent. All public endpoints from API contract; run metadata immutable except status/event cursor and completion fields. Use request idempotency key scoped to user; same key different payload = 409. At-least-once workers use conditional claim + heartbeat lease; persist Athena client token per attempt to avoid duplicate submission; recover outstanding query ID after restart. No auth bypass through run IDs.

## Persistence
DynamoDB partition run_id with metadata, ordered event sequence, ownership, TTL (default 7 days interactive; benchmark report 90 days); S3 encrypted JSON/Parquet results and reports. API stores only bounded previews. Trace redaction prior to persistence. Capture monotonic duration in worker and UTC timestamps; frontend elapsed is separate. Data release immutable in S3 with versioned catalog database/table definitions. Context graph must remain frozen during benchmark; no continuous curation changes. Use separate releases/graphs and manifests rather than mutate active tables.
