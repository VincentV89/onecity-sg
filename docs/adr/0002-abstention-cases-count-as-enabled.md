# ADR-0002 Abstention cases count toward the >= 30 enabled golden cases

## Context
R09 and T05 require at least 30 enabled golden cases. The pack has 30 answerable cases and 6 must-abstain
cases. Q01, Q27 and Q28 need geography and are disabled if the 98% mapping gate fails, which would leave 27
answerable cases.

## Decision
The owner decided in requirements-analysis-questions that abstention cases count as enabled, because a correct
refusal is a correct result (AGENTS.md). The enabled count is computed by
`onecity_eval.references.generate`, so 33 is the minimum when the geo cases are disabled.

## Consequences
Reports always list disabled cases with the coverage reason. Abstention precision and recall are reported
separately so refusals cannot inflate numeric accuracy unseen.

## Alternatives rejected
Lowering the geo gate (P0 relaxation, not allowed) or adding new answerable cases (changes the frozen gold set).

## Evidence
`tests/unit/test_eval_scoring.py::test_references_enabled_count_and_cross_checks` asserts enabled_count >= 30.
