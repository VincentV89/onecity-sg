# 11 | Acceptance tests and definition of done
Factory must implement automated tests (pytest, Playwright and real AWS smoke), link evidence for each ID. Mocks are permitted for unit/failure tests only; live gates require real service calls.

| Test | Method / expected result |
|---|---|
| T01 | Playwright toggle matrix: default on/on; flip each independently in all 4 states; other value unchanged; mode label matches; JSON request has both booleans; reload persists selection only. |
| T02 | Backend parameterized all modes: adapters exact, immutable config; baseline zero Context calls, Context mode actual Search/Traverse and zero managed SQL; DuckDB mode zero v3 executions and vice versa. Assert in traces and real query metadata. |
| T03 | Submit missing/null/string booleans: 422. Toggle during run affects next run only. Concurrent users cannot alter each other. |
| T04 | Compare four children share frozen common settings, independent histories, correct mapping; failure/unavailable child not silently substituted; arbitrary question score null. |
| T05 | Real ingest: both OD and node facts for >=2 common months, checksums, QA, reconciliation, no fan-out; geo mapping >=98% or case disable; >=30 enabled golden cases required. |
| T06 | Context connection active; actual search plus traverse on a representative geography question; real source/graph evidence; verify baseline document digest parity and no gold leakage. |
| T07 | Actual Athena workgroups both execute equivalent fixed SQL; returned effective engine verified; expected IDs distinct; v3 result reuse disabled; DuckDB reuse not set. |
| T08 | Inject wrong engine, unavailable preview, throttling, unavailable Context: typed failure/blocked with no fallback; unaffected modes work; no valid speedup on mismatch. |
| T09 | SQL adversarial suite: DROP, multiple statements, COPY, external URI, hidden system table, injection, cross join, unsafe UDF, oversized output; blocked before Athena submission. Benign SELECT accepted. |
| T10 | Agent questions requiring exact day, unique people or route-level attribution correctly abstain; source citations real; numerical outputs checked against query rows. |
| T11 | Gold runner executes >=30 enabled cases across all four modes with >=3 repetitions; independent references generated; scores reproducible, full denominator and evidence exports. |
| T12 | Performance runner executes >=6 workloads both engines >=10 measured samples each, result hashes and raw data, warmup excluded, randomized order, costs nullable, invalid pair no claimed speedup. |
| T13 | Auth and ownership: unauth denied; user A cannot access user B run/export/SSE; no key or presigned source URLs in client/logs; IAM least privilege tested. |
| T14 | Idempotent submit, retry after worker restart, cancel active Athena query, SSE reconnect with last cursor, no duplicate terminal states; timeout and quota enforcement. |
| T15 | UI desktop 1440x900 and mobile 390px; keyboard, labels, no clipping; actual loading/empty/partial/error states; no fake values; screenshots. |
| T16 | Export JSON/CSV and benchmark report with provenance; CSV formula injection escaped; actual run IDs reconcile; unscored cases show not evaluated. |
| T17 | CDK deploy from clean environment and smoke, CI logs, secret injection, rollback and teardown documented, no secret in repository. |
| T18 | Demo script rehearsal, presenter can demonstrate all modes and fixed SQL, explicit data coverage and service limits, no official endorsement. |
| T19 | P1 optional feeds: actual coverage verified, join QA and interpretation caveats; no effect on P0 reports. |

P0 gate: T01–T18 pass, or status BLOCKED with exact missing prerequisite and owner-approved scope decision; do not call blocked a pass. Release evidence includes commit SHA, build IDs, screenshots, test output, real query IDs, manifests and benchmark raw samples. Target positive accuracy/speed hypothesis not mandatory to pass. Security failures block live public deployment. Unit test fixture results cannot substitute for real AWS proof.
