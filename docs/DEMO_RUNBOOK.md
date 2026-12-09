# Demo runbook — OneCity SG presenter flow (5–7 minutes)

Implements specs/13. Run it only on a **verified deployment** (IMPLEMENTATION_STATUS.md lists the deployed URL
only after browser verification). Never present the MOCK fixture as live data: if the yellow
"DEVELOPMENT FIXTURE MODE" banner is visible, you are not on the live system.

## T-30 minutes: preflight
1. `GET <url>/api/v1/health`. All dependencies should be `ok`. Note any `unavailable` dependency and pick the matching failure path below.
2. Sign in with the presenter account (admin-created; credentials are delivered out-of-band).
3. Datasets page: confirm the release id, months, dataset hash and mapping coverage, and that the badge shows the same months. Say "historical months", never "current ridership".
4. Performance lab: run a smoke of P01 (1 repetition). Both engine cards should show real query IDs and **MATCH**.
5. Analyst: run Q02 once in mode A as a warm-up (not used in the talk).
6. If a recorded run is needed as a fallback, open it from `/runs/<id>/` and say that it is a recording, with its timestamp and release. There is no fabricated playback.
7. Use a desktop browser at 1440x900 and close unrelated tabs. Check the daily query budget (50 per user by default).

## Script
| Time | Action | Say |
|---|---|---|
| 0:00 | Open Analyst | Pain point: an officer wants the origin areas of morning journeys into the CBD, which needs agency datasets, definitions and joins. **CBD here = URA planning area "Downtown Core" (demo convention). Origins are boarding locations, not homes.** |
| 0:45 | Pick suggested **Q01**, turn both switches **Off** (mode A), Run | Show discovery events, the SQL tab (query ID and effective engine "Athena engine version 3, verified"), the answer, caveats and latency. Do not imply the baseline must be wrong. |
| 1:45 | Turn **AWS Context On** only (mode B), Run again | Definitions tab: retrieved table/metric/join evidence and observed graph edges. Compare correctness and the number of exploratory calls. If both are correct, show the evidence difference or a pre-selected held-out question, and point to the full evaluation report rather than a cherry-picked claim. |
| 2:45 | Turn **Athena DuckDB On** (mode D), then "Compare all four" | Each card shows requested = actual mode, engine evidence and duration. Generated-SQL latency is **end-to-end**, not engine-only. If live latency exceeds the slot, open a prior recorded run and say it is recorded, with its date. |
| 3:45 | Performance lab, P01 then P02, 1 repetition | Same result hash on both engines and the measured times. A fixed query isolates the engine. If there is no uplift, show the raw samples and explain the data size and configuration. Never quote vendor maxima. |
| 5:00 | Evaluation and Datasets pages | Evaluation summary (or "not published"), source provenance and coverage. Close: *Discover, Understand, Accelerate.* Optional: ask "How many unique individuals took a train?" to show a correct abstention. |

## Failure handling (no disguised fallback)
- **Context unavailable**: modes B and D show BLOCKED `CONTEXT_UNAVAILABLE`. Explain this and run A and C only.
- **DuckDB unavailable**: modes C and D show BLOCKED `ENGINE_UNAVAILABLE`. Run A and B only.
- **Missing geo coverage** (Q01 disabled): use the non-geo bus pair question Q02.
- **No live data**: only a development fixture with its visible banner, and never as a live benchmark.
- **Data too small for engine differences**: use a separately labelled synthetic or NYC benchmark only (R15). Never imply Singapore observations.
- **Throttling or quota (429)**: wait for Retry-After. The kill switch (`python -m onecity_api.admin kill-switch on`) stops new runs.
Keep the verified source and query IDs visible. No official government endorsement or AWS certification is implied.
