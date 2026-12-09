# 02 | UI/UX specification
## Design language
Use Next.js + TypeScript, accessible components, light default with optional dark theme. Canvas #F5F7FA, white panels, ink #12233B, teal #087F78 (Context), blue #2563EB (engine), neutral slate (baseline), amber warning. Text labels accompany color. System sans or Inter; 14px base, 24–32px page titles, tabular numerals, 8px spacing grid. No agency logos or visual implication of government ownership. Header: OneCity SG / Independent technology showcase. Persistent dataset freshness/coverage badge with exact release date and months.

## Routes and layouts
`/` redirects `/analyst`; `/analyst`, `/compare`, `/performance`, `/datasets`, `/evaluation`, `/runs/[id]`. Admin ingest is CLI P0. Desktop: 240px left rail, content area max 1600px, inspector drawer ~420px; mobile nav collapses and comparison cards stack. Use accessible semantic forms, keyboard navigation, focus rings, ARIA live status (not per-token flood), reduced motion. Never truncate critical numbers or hide error details.

### Analyst
Header shows question, release select, mode. Two separate switch inputs always visible: AWS Context [Off/On]; Athena DuckDB [Off/On]; default both ON. Under each show adapter description and availability. Clicking one never changes the other. Disabled unavailable mode must explain dependency; permit unaffected modes. Four suggested questions show exact date range via release substitutions. Text area max 2000 chars, run button, compare button, cancel active run. On submit freeze question/release/flags; changing switch affects next run only. Label current run independently. New session per run in comparison. No automatic run on toggle.

Result: headline answer, short explanation, KPI cards only for actual metrics, sortable table (stable tie ordering), bar chart for ranks and line for time series; display units and period. Map optional if dimension coordinates validated; otherwise table. Evidence tabs: Datasets (IDs/links/coverage), Definitions (retrieved source excerpts), SQL (copyable dialect + query ID, effective engine), Timeline (wall/engine times, retries), Limitations. State loading (staged progress), successful, abstained (why and next suggestion), partial, blocked, failed and cancelled. Raw result rows capped; export permitted within cap. No score for unscored free text.

### Compare
Pinned question/release; 2x2 grid A off/off, B on/off, C off/on, D on/on. Each card displays requested and actual mode, outcome, gold score or not evaluated, end-to-end duration, total SQL time, discovered source IDs, query count, and answer snippet; expand full evidence. Run all defaults sequential randomized order for measurement; optional parallel interactive execution clearly labelled non-benchmark. Show order/seed, per-mode state; do not suppress failures. Summary: B−A and D−C Context effect, C vs A and D vs B engine effect, with like-for-like caveat. Do not label latency from generated different SQL as engine-only. If result equivalence fails display mismatch, no valid speedup.

### Performance
Select frozen release, workload ID, repetitions (default 10; 1 for smoke), randomized seed, mode (interactive smoke / benchmark). Show fixed logical SQL and dialect diff, two engine cards, result hash match, raw durations, P50/P95 (P95 flagged exploratory for small n), queue and engine timings if exposed, scanned bytes and cost estimate or N/A. Display no speedup if errors/mismatch. Label genuine vs synthetic and measured vs replay. Export CSV/JSON.

### Datasets / Evaluation
Datasets: source catalog, exact data spans, table rows/bytes, coverage gaps, joins mapping coverage and license links, release hash. Evaluation: question filters, expected status, actual scores across modes, per-case rubric, source precision/recall, invalid results, methodology and downloadable report. Golden values not injected into agent.

## State rules
No mock data in deployed live UI. Fixtures only in dev with banner. Replay mode, if built, is read-only, conspicuously labelled with original timestamp/release. Never show green success for wrong actual engine, unresolved citation or unsupported question answered numerically. Toggle values sent as actual JSON booleans; persist last selection in browser only, not a global mutable backend default.
