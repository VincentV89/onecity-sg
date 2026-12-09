# ADR-0014 Explicit Python agent loop instead of Strands

## Decision
`onecity_worker.agent.orchestrator` is a small explicit loop over Bedrock Converse with four tools, hard
budgets, a checkpoint before tool execution, and typed failures. It avoids framework retries, hidden memory and
model switching, which could breach the isolation and "no fallback" invariants.

## Consequences
The worker can resume deterministically. Each attempt has the same ClientRequestToken, so a restarted worker
re-attaches to the same Athena query.

## Evidence
`tests/integration/test_api_flows.py::test_worker_restart_resumes_without_duplicate_submission`.
