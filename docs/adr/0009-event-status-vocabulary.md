# ADR-0009 Mapping between run status and streamed event types

## Context
`Run.status` uses phase names (discovering, planning, querying, synthesizing). `event.schema.json` uses action
names (discovery_started, plan_summary, query_submitted ...). Both end in the same terminal names.

## Decision
| Run status | Events emitted while in that status |
|---|---|
| accepted | accepted |
| queued | queued |
| discovering | discovery_started, discovery_result |
| planning | plan_summary |
| querying | query_submitted, query_completed, query_failed |
| synthesizing | synthesis_started |
| completed / abstained / partial / failed / cancelled / blocked | exactly one event of the same name |

The terminal event is appended only after the conditional finalize succeeds, so each run gets exactly one.

## Consequences
The UI shows phases from `Run.status` and the timeline from events. SSE stops after the terminal event.

## Evidence
`tests/integration/test_api_flows.py::test_sse_events_ordered_schema_valid_reconnect_and_single_terminal`.
