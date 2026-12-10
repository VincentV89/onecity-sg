# ADR-0003 Deterministic rubric; narrative caveats pending human review; no LLM judge

## Context
specs/10 requires that every required limitation is present and forbids an LLM-only judge. The required
assertions are free prose, so they cannot be matched exactly.

## Decision
`onecity_eval.scorer` scores status, numbers (integers exact, percentages within 0.01 pp), rank order and
citations deterministically. Caveats use the keyword groups in `eval/rubric.json`. A caveat pass is provisional
and flagged `pending_human_review`. Reports mark accuracy as provisional until a recorded human review, with
double review on disagreement.

## Consequences
Re-scoring is byte-identical (tested). Human review is an owner/evaluator task and is listed in
IMPLEMENTATION_STATUS.md.

## Alternatives rejected
An LLM judge (forbidden), and exact string matching of the assertions (would fail every correct paraphrase).

## Evidence
`tests/unit/test_eval_scoring.py` covers reproducibility, rank order and missing caveats.
