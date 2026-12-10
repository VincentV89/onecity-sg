# ADR-0012 Pinned Opus 5.5 US inference profile; no temperature; toolChoice auto

## Context
specs/07 asks for one pinned model with temperature 0. Owner Q4 asked for the latest Claude Opus, with a
cross-region profile only if required and recorded.

## Decision
`us.anthropic.claude-opus-5-5`, identical in every RunConfig. Preflight evidence shows it is required and
that the settings below are imposed by the model:
- the on-demand model `anthropic.claude-opus-5-5` is rejected ("on-demand throughput isn't supported"), so the
  US geo inference profile (us-east-1, us-east-2, us-west-2) is required;
- `temperature` is rejected ("deprecated for this model"), so it is omitted and recorded as `null` in
  `model_settings`;
- `toolChoice: any/tool` is rejected, so `auto` is used. Model free text is never persisted; only tool calls
  and tool results are kept.
maxTokens is 2000. There is no fallback model on any error (MODEL_UNAVAILABLE, typed and blocked).

## Consequences
Determinism is not guaranteed by temperature. Model variability is measured by the 3 repetitions in
experiment A. Inference may run in us-east-2/us-west-2 under the profile, which is recorded here.

## Evidence
PREFLIGHT.md PF04 `setting_probes`. Dev hybrid smoke in `docs/evidence/dev/` (real model, MOCK data).
`tests/unit/test_aws_edges.py` pins the request shape.
