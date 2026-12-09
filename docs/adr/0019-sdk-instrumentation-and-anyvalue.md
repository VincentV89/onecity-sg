# ADR-0019 SDK-level call instrumentation; Context AnyValue properties

## Decision
Cross-path counters hook botocore `before-parameter-build.<service>.*` on each run's clients. Unlike
`before-call`, this event also fires under Stubber, and raising there blocks the request. AWS Context property
values are `AnyValue` unions (`{"stringValue": ...}`) in the pinned model and are unwrapped before use. Edge
types are read from `pathEdges[].properties.edgeType`.

## Evidence
Found by `tests/unit/test_context_adapter.py` (real botocore model validation of response shapes).
