# ADR-0018 Accuracy scored offline; evaluation report published without reference values

## Decision
The app never sees gold references: the API image does not contain `eval/golden-questions.json`, the app roles
cannot read the evaluator bucket, and `/questions` serves only ids, text and status. Runs with `gold_id` show
`accuracy_status = pending_offline_scoring` until the evaluator scores them offline. The evaluator publishes
only aggregate and per-case pass/fail plus methodology to `web/evaluation/<release>/`, never reference SQL or
values. The Evaluation page says "not published" when that report is missing.

## Evidence
`tests/unit/test_contracts.py::test_public_questions_file_is_current_and_has_no_gold_fields`,
`infra/cdk/test/stack.test.ts::app roles cannot read the evaluator bucket`.
