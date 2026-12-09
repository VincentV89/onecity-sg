# ADR-0016 One worker service and IAM role per mode; enforced workgroup configuration

## Decision
There are SQS queues and Fargate worker services A, B, C, D and PERF, each with its own task role:
- A/C have an explicit Deny on `context:*`; B/D may call only Search and Traverse.
- AgenticRetrieve, AgenticRetrieveStream and ExecuteSql are explicitly denied to every role.
- A/B can start queries only on `onecity-v3-<env>`, C/D only on `onecity-duckdb-<env>`. PERF can use both and
  has no Bedrock access.
- Both workgroups set `EnforceWorkGroupConfiguration`, so a per-query engine override is rejected by the
  service. The SDK instrumentation also refuses any `EngineVersion` parameter.
- Workers also check `ONECITY_WORKER_MODE` against the run's mode.

## Consequences
A cross-path call is blocked by IAM and detected by the counters (CROSS_PATH_CALL), with no silent fallback.
The cost is five small always-on tasks, accepted in the cost report.

## Evidence
`infra/cdk/test/stack.test.ts` (role isolation), `tests/integration/test_api_flows.py` (counters per mode).
