"use client";

import Scroll from "@/components/Scroll";
import { useState } from "react";
import { api, download } from "@/lib/api";
import { fmtBytes, fmtInt, fmtMs } from "@/lib/format";
import type { RunEvent, RunView } from "@/lib/types";
import Chart from "./Chart";
import ResultTable from "./ResultTable";
import StatusBadge from "./StatusBadge";

const PHASES = ["accepted", "queued", "discovering", "planning", "querying", "synthesizing"];
const TABS = ["Datasets", "Definitions", "SQL", "Timeline", "Limitations"] as const;

function phaseLabel(ev: RunEvent): string {
  const p = ev.payload as Record<string, unknown>;
  switch (ev.type) {
    case "discovery_started": return `Discovery call ${p.call} (${p.adapter})`;
    case "discovery_result": return `Discovery returned ${p.records} record(s), ${p.tokens} tokens, tables ${(p.table_ids as string[] | undefined)?.join(", ") || "none"}`;
    case "plan_summary": return `Plan: ${p.summary}`;
    case "query_submitted": return `Query ${p.attempt} submitted to ${p.engine} (${p.query_id})`;
    case "query_completed": return `Query ${p.query_id} completed on ${p.effective_engine} (${p.engine_verification_status}), ${p.row_count} rows`;
    case "query_failed": return `Query attempt ${p.attempt} failed: ${p.code} ${p.message ?? ""}`;
    case "synthesis_started": return "Synthesizing structured answer";
    default: return ev.type;
  }
}

export function EventTimeline({ events }: { events: RunEvent[] }) {
  return (
    <ol className="timeline" data-testid="event-timeline">
      {events.map((e) => (
        <li key={e.sequence} data-testid={`event-${e.type}`}>
          <span className="muted mono">#{e.sequence} {e.timestamp.slice(11, 23)}</span> {phaseLabel(e)}
        </li>
      ))}
    </ol>
  );
}

export default function RunDetail({ run, events }: { run: RunView; events: RunEvent[] }) {
  const [tab, setTab] = useState<(typeof TABS)[number]>("Datasets");
  const a = run.answer;
  const terminal = !PHASES.includes(run.status);
  const unverified = run.queries.some((q) => q.status === "SUCCEEDED" && q.engine_verification_status !== "verified");
  const successTone = run.status === "completed" && !unverified;
  const chart = a?.chart as { kind: "bar" | "line"; dimension: string; measure: string } | null | undefined;
  const numericTable = a?.table?.columns && a.table.rows && a.table.rows.length > 0;
  const chartData = (() => {
    if (!chart || !a?.table?.columns || !a.table.rows) return null;
    const ci = a.table.columns.indexOf(chart.dimension);
    const mi = a.table.columns.indexOf(chart.measure);
    if (ci < 0 || mi < 0) return null;
    const rows = a.table.rows.filter((r) => typeof r[mi] === "number");
    return { labels: rows.map((r) => String(r[ci])), values: rows.map((r) => r[mi] as number) };
  })();
  return (
    <section className="panel" data-testid="run-detail" aria-labelledby={`run-${run.run_id}`}>
      <div className="run-head">
        <h2 id={`run-${run.run_id}`}>
          Run <span className="mono">{run.run_id.slice(0, 8)}</span> · mode {run.config.mode_id}
        </h2>
        <StatusBadge status={run.status} testid="run-status" />
        <span className="muted" data-testid="run-config">
          requested context_enabled={String(run.config.context_enabled)} duckdb_enabled={String(run.config.duckdb_enabled)} · {run.config.engine} · {run.config.workgroup}
        </span>
      </div>
      {!terminal && (
        <div className="progress" role="status" aria-live="polite" data-testid="run-progress">
          {PHASES.map((p) => <span key={p} className={`step ${p === run.status ? "active" : ""}`}>{p}</span>)}
        </div>
      )}
      {run.error && (
        <div className={`alert ${run.status === "blocked" ? "alert-warn" : "alert-bad"}`} role="alert" data-testid="run-error">
          <strong>{run.error.code}</strong>: {run.error.message}
          {run.error.validation_errors && <ul>{run.error.validation_errors.map((v) => <li key={v}>{v}</li>)}</ul>}
        </div>
      )}
      {unverified && <div className="alert alert-bad" role="alert">Effective engine not verified for at least one query — results are not valid evidence.</div>}
      {a && (
        <div className={`answer ${successTone ? "answer-ok" : ""}`} data-testid="answer">
          <p className="headline" data-testid="answer-summary">{a.summary}</p>
          {a.status === "abstained" && (
            <p className="alert alert-info" data-testid="abstention">
              Abstained: {a.limitations.join(" ")} {a.suggested_alternative ? `Try instead: ${a.suggested_alternative}` : ""}
            </p>
          )}
          {a.metrics.length > 0 && (
            <div className="kpis">
              {a.metrics.map((m, i) => (
                <div className="kpi" key={i} data-testid="kpi-card">
                  <div className="kpi-label">{m.label}</div>
                  <div className="kpi-value num">{fmtInt(m.value)} <span className="kpi-unit">{m.unit}</span></div>
                  <div className="muted">{m.period} · query {m.query_id.slice(0, 12)}</div>
                </div>
              ))}
            </div>
          )}
          {numericTable && <ResultTable columns={a.table!.columns!} rows={a.table!.rows!} testid="answer-table" />}
          {chartData && chart && <Chart kind={chart.kind} labels={chartData.labels} values={chartData.values} measure={chart.measure} />}
          <p className="muted" data-testid="accuracy">
            Accuracy: {run.accuracy_status === "scored" ? `${Math.round((run.accuracy ?? 0) * 100)}% (offline gold score)` : run.accuracy_status === "pending_offline_scoring" ? "pending offline scoring" : "not evaluated"}
          </p>
        </div>
      )}
      <div className="tabs" role="tablist" aria-label="Evidence">
        {TABS.map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={`tab ${tab === t ? "active" : ""}`} data-testid={`tab-${t.toLowerCase()}`} onClick={() => setTab(t)}>
            {t}
          </button>
        ))}
      </div>
      <div role="tabpanel" className="tabpanel" data-testid={`tabpanel-${tab.toLowerCase()}`}>
        {tab === "Datasets" && (
          <ul>
            {(a?.citations ?? []).map((c) => <li key={c.source_id}><strong>{c.title}</strong> <span className="mono">{c.source_id}</span> <span className="muted">{c.uri}</span></li>)}
            {(a?.discovered_table_ids ?? []).length > 0 && <li>Tables: {a!.discovered_table_ids.join(", ")}</li>}
            <li className="muted">Release {run.config.release_id} · dataset hash <span className="mono">{run.config.dataset_hash.slice(0, 16)}</span></li>
          </ul>
        )}
        {tab === "Definitions" && (
          <ul>
            {(run.discovery?.evidence ?? []).map((e) => (
              <li key={e.source_id}>
                <strong>{e.title}</strong> <span className="muted">({e.kind}, {e.source_id})</span>
                <blockquote>{e.excerpt}</blockquote>
                {e.relationship_hints.length > 0 && <p className="muted">Observed edges: {e.relationship_hints.map((h) => `${h.from}→${h.to} [${h.edge_type}]`).join("; ")}</p>}
              </li>
            ))}
            {!run.discovery && <li className="muted">No discovery evidence recorded.</li>}
          </ul>
        )}
        {tab === "SQL" && (
          <div>
            {run.queries.map((q) => (
              <div key={q.query_id} className="sql-block" data-testid="sql-block">
                <p>
                  <span className="mono" data-testid="query-id">{q.query_id}</span> · {q.status} · requested {q.requested_engine} · effective{" "}
                  <strong data-testid="effective-engine">{q.effective_engine ?? "unknown"}</strong> ({q.engine_verification_status}) · {q.dialect ?? ""}
                </p>
                <pre><code>{q.sql}</code></pre>
                <button className="link-button" onClick={() => navigator.clipboard?.writeText(q.sql)} data-testid="copy-sql">Copy SQL</button>
                {q.error_message && <p className="warn">{q.error_code}: {q.error_message}</p>}
              </div>
            ))}
            {run.queries.length === 0 && <p className="muted">No queries executed.</p>}
          </div>
        )}
        {tab === "Timeline" && (
          <div>
            <p>End-to-end (API accept → terminal): {fmtMs(run.end_to_end_ms)} · worker: {fmtMs(run.timeline?.worker_ms as number | undefined)}</p>
            <Scroll label="Query timings"><table>
              <thead><tr><th scope="col">Query</th><th scope="col">Client wall</th><th scope="col">Engine</th><th scope="col">Queue</th><th scope="col">Planning</th><th scope="col">Fetch</th><th scope="col">Scanned</th><th scope="col">Est. cost</th></tr></thead>
              <tbody>
                {run.queries.map((q) => (
                  <tr key={q.query_id}>
                    <td className="mono">{q.query_id.slice(0, 12)}</td><td>{fmtMs(q.wall_ms)}</td><td>{fmtMs(q.engine_ms)}</td><td>{fmtMs(q.queue_ms)}</td>
                    <td>{fmtMs(q.planning_ms)}</td><td>{fmtMs(q.fetch_ms)}</td><td>{fmtBytes(q.scanned_bytes)}</td>
                    <td>{q.estimated_cost_usd != null ? `$${q.estimated_cost_usd.toFixed(6)} (estimate)` : "N/A"}</td>
                  </tr>
                ))}
              </tbody>
            </table></Scroll>
            <EventTimeline events={events} />
          </div>
        )}
        {tab === "Limitations" && (
          <ul>
            {(a?.limitations ?? []).map((l) => <li key={l}>{l}</li>)}
            {(a?.assumptions ?? []).map((l) => <li key={l} className="muted">Assumption: {l}</li>)}
            {!a && <li className="muted">No answer.</li>}
          </ul>
        )}
      </div>
      {terminal && (
        <div className="actions">
          <button data-testid="export-json" onClick={() => download(api.exportUrl("runs", run.run_id, "json"), `run-${run.run_id}.json`)}>Export JSON</button>
          <button data-testid="export-csv" onClick={() => download(api.exportUrl("runs", run.run_id, "csv"), `run-${run.run_id}.csv`)}>Export CSV</button>
        </div>
      )}
    </section>
  );
}
