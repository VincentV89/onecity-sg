"use client";

import { useEffect, useState } from "react";
import { useApp } from "@/components/AppShell";
import { api, ApiError, download } from "@/lib/api";
import { fmtBytes, fmtMs } from "@/lib/format";
import type { JobView } from "@/lib/types";
import { WORKLOADS } from "@/lib/workloads";

type EngineStats = { n: number; p50: number | null; p95: number | null; p95_exploratory: boolean };
type WorkloadSummary = {
  disabled?: boolean; reason?: string; rendered?: Record<string, string>; valid_pairs?: number; result_hash_match?: boolean;
  speedup?: number | null; speedup_reason?: string | null; wall_ms?: Record<string, EngineStats>; engine_ms?: Record<string, EngineStats>;
  scanned_bytes?: Record<string, number | null>; success_rate?: Record<string, number>; engine_time_speedup?: number | null;
};
const ENGINES = ["Athena engine version 3", "DuckDB"];

export default function PerformancePage() {
  const { release } = useApp();
  const [workload, setWorkload] = useState("P01");
  const [repetitions, setRepetitions] = useState(1);
  const [seed, setSeed] = useState(20261209);
  const [job, setJob] = useState<JobView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const w = WORKLOADS.find((x) => x.id === workload)!;
  const disabled = release?.disabled_cases.find((d) => d.id === workload);

  useEffect(() => {
    if (!job || ["completed", "completed_with_failures", "failed"].includes(job.status)) return;
    const t = setTimeout(() => api.job(job.job_id).then(setJob).catch((e) => setError(e.message)), 1500);
    return () => clearTimeout(t);
  }, [job]);

  async function start() {
    if (!release) return;
    setError(null);
    try {
      setJob(await api.performance({ release_id: release.release_id, workload_ids: [workload], repetitions, seed }));
    } catch (e) {
      setError(`${(e as ApiError).code}: ${(e as ApiError).message}`);
    }
  }
  const summary = (job?.summary as { workloads?: Record<string, WorkloadSummary>; dataset?: { label: string; synthetic: boolean } } | undefined);
  const ws = summary?.workloads?.[workload];
  return (
    <div>
      <h1>Performance lab</h1>
      <p className="muted">Fixed equivalent SQL on both managed Athena engines. Bypasses the model and Context entirely. Genuine Singapore data unless labelled synthetic.</p>
      <div className="panel">
        <div className="row">
          <label htmlFor="pf-workload">Workload</label>
          <select id="pf-workload" value={workload} onChange={(e) => setWorkload(e.target.value)} data-testid="perf-workload">
            {WORKLOADS.map((x) => <option key={x.id} value={x.id}>{x.id} — {x.description}</option>)}
          </select>
          <label htmlFor="pf-reps">Repetitions</label>
          <select id="pf-reps" value={repetitions} onChange={(e) => setRepetitions(Number(e.target.value))} data-testid="perf-reps">
            <option value={1}>1 (interactive smoke)</option>
            <option value={10}>10 (benchmark, admin only)</option>
            <option value={30}>30 (benchmark, admin only)</option>
          </select>
          <label htmlFor="pf-seed">Seed</label>
          <input id="pf-seed" type="number" value={seed} onChange={(e) => setSeed(Number(e.target.value))} data-testid="perf-seed" />
          <button onClick={start} disabled={!release || !!disabled} data-testid="perf-run">Run</button>
        </div>
        {disabled && <p className="warn">Disabled for this release: {disabled.reason}</p>}
        <h2 className="h3">Logical SQL (shared)</h2>
        <pre data-testid="perf-logical-sql"><code>{w.logical_sql}</code></pre>
        {error && <p className="alert alert-bad" role="alert" data-testid="perf-error">{error}</p>}
      </div>
      {job && (
        <section className="panel" data-testid="perf-result">
          <p>Job {job.job_id.slice(0, 8)} · <strong data-testid="perf-status">{job.status}</strong> · {job.label} · {summary?.dataset?.synthetic ? "SYNTHETIC data" : "measured on genuine release"}</p>
          {ws?.disabled && <p className="warn">{ws.reason}</p>}
          {ws && !ws.disabled && (
            <>
              <p data-testid="perf-hash-match">Result hash match: <strong>{ws.result_hash_match ? "MATCH" : "MISMATCH — no valid speedup"}</strong> · valid pairs {ws.valid_pairs}</p>
              <p data-testid="perf-speedup">Speedup (median v3 / median DuckDB client wall): {ws.speedup ?? `none — ${ws.speedup_reason}`}</p>
              <div className="grid2">
                {ENGINES.map((e) => (
                  <article className="panel card" key={e} data-testid={`perf-engine-${e.startsWith("Duck") ? "duckdb" : "v3"}`}>
                    <h3 className="h3">{e}</h3>
                    <dl className="facts">
                      <dt>Client wall P50</dt><dd>{fmtMs(ws.wall_ms?.[e]?.p50)}</dd>
                      <dt>Client wall P95</dt><dd>{fmtMs(ws.wall_ms?.[e]?.p95)}{ws.wall_ms?.[e]?.p95_exploratory ? " (exploratory, n<30)" : ""}</dd>
                      <dt>Engine P50</dt><dd>{fmtMs(ws.engine_ms?.[e]?.p50)}</dd>
                      <dt>Scanned</dt><dd>{fmtBytes(ws.scanned_bytes?.[e])}</dd>
                      <dt>Success rate</dt><dd>{ws.success_rate?.[e] !== undefined ? `${Math.round((ws.success_rate[e]) * 100)}%` : "N/A"}</dd>
                      <dt>Cost</dt><dd>{e.startsWith("Duck") ? "N/A (pricing basis unverified)" : "estimate in export"}</dd>
                    </dl>
                    <pre><code>{ws.rendered?.[e]}</code></pre>
                  </article>
                ))}
              </div>
              <div className="actions">
                <button data-testid="perf-export-csv" onClick={() => download(api.exportUrl("jobs", job.job_id, "csv"), `performance-${job.job_id}.csv`)}>Export raw samples CSV</button>
                <button data-testid="perf-export-json" onClick={() => download(api.exportUrl("jobs", job.job_id, "json"), `performance-${job.job_id}.json`)}>Export JSON</button>
              </div>
            </>
          )}
        </section>
      )}
    </div>
  );
}
