# 01 | Product requirements
## Product thesis
A transport planner asks a question about movement across Singapore without knowing table names, join keys or transport definitions. OneCity SG discovers relevant LTA and URA data, executes analytical SQL and returns an auditable answer. The same user can switch context discovery and query engine independently and inspect their effects. Primary scenario: where are weekday morning train journeys into a demo-defined CBD originating, and which bus origin-destination pairs are most heavily used? Bus pairs are not route-level flows.

## Users and scope
Presenter (runs curated comparisons), policy analyst (asks questions and inspects sources), engineer (validates traces and benchmarks), admin (ingests data and configures credentials). P0: Singapore mobility release, one analyst workspace, four-mode comparison, performance lab, results/evidence export and reproducible evaluation. P1: historical rainfall/taxi analysis only after coverage checks, HDB accessibility only after verified block geocodes, optional map enhancements. No forecasts, official policy recommendations, unique commuter estimates, route-level inference, individual tracking, real-time operational dispatch, writeback or enterprise multi-tenancy in P0.

## Requirements
| ID | Priority | Requirement |
|---|---|---|
| R01 | P0 | Independent controls; exact truth table A/B/C/D; immutable snapshots; no fallback |
| R02 | P0 | Ask free text or select curated question; choose release; run single mode and compare all four |
| R03 | P0 | Stream phase/events, show final answer, tables/charts, limitations, source provenance, SQL and engine evidence |
| R04 | P0 | Real Singapore bus/train OD and node volumes plus transport and URA dimensions, frozen manifest |
| R05 | P0 | Real Context search/traverse and fair baseline catalog/document retrieval with source parity |
| R06 | P0 | Real Athena v3 and Athena DuckDB, dedicated workgroups, verified actual engine per query |
| R07 | P0 | Safe agent, bounded query loop, structured outputs, abstention and failure handling |
| R08 | P0 | Separate fixed-SQL benchmark and natural-language factorial evaluation |
| R09 | P0 | Gold reference results generated independently; at least 30 enabled cases; report all outcomes |
| R10 | P0 | Authentication, least privilege, read-only, cost and rate controls |
| R11 | P0 | Export results, trace and benchmark report with release and config provenance |
| R12 | P0 | Automated deployment, automated tests, logs, cleanup, runbook and documented blockers |
| R13 | P0 | Accessible responsive executive UI with transparent errors and honest results |
| R14 | P1 | Taxi/rainfall and housing modules only on validated overlap and geocodes |
| R15 | P1 | Clearly labelled synthetic/NYC scale benchmark, isolated from SG official metrics |

## Core journeys
Analyst lands on workspace, sees coverage and data release, chooses question, sets two switches, sees exact mode name and submits. Progress events show discovery, planning, SQL execution and synthesis (not hidden model reasoning). Answer shows metrics with units, dataset citations and caveats. Compare creates four independent sessions and shows A/B/C/D with actual measured accuracy only when gold exists, elapsed times and failure states. A user can compare arbitrary questions; accuracy is 'not evaluated' unless a matching frozen gold case is available. Performance lab runs fixed equivalent SQL on both engines; shows elapsed/engine times, result equality, cost if known, raw samples. Evidence panel shows source links, query IDs and effective configuration. Export preserves provenance.

## Success and completion
All P0 acceptance tests pass or explicit blocked status; at least 30 enabled golden questions, at least 6 fixed workloads, four verified live modes. Target (not promise): positive Context accuracy lift and faster DuckDB median on representative broad scans. Report measured result even if zero or negative. No guaranteed performance claims. Target UI event feedback within 1s of API accepting run (test locally); queries may take longer; service latency is measured separately. Aim at desktop demo 1440x900; functional down to 390px. No official government endorsement or AWS certification implied.
