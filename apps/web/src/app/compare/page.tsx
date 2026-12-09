"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { useApp } from "@/components/AppShell";
import StatusBadge from "@/components/StatusBadge";
import { api, ApiError, download } from "@/lib/api";
import { fmtMs } from "@/lib/format";
import { MODES, type ModeId } from "@/lib/modes";
import type { JobView, RunView } from "@/lib/types";

const GRID: ModeId[] = ["A", "B", "C", "D"];
const TERMINAL = new Set(["completed", "abstained", "partial", "failed", "cancelled", "blocked"]);

function Card({ mode, run }: { mode: ModeId; run: RunView | null }) {
  const m = MODES[mode];
  const sqlMs = run?.queries.reduce((s, q) => s + (q.engine_ms ?? 0), 0);
  return (
    <article className="panel card" data-testid={`compare-card-${mode}`} aria-labelledby={`card-${mode}`}>
      <h2 id={`card-${mode}`} className="h3">
        {mode}: Context {m.context ? "On" : "Off"} / DuckDB {m.duckdb ? "On" : "Off"}
      </h2>
      {!run ? <p className="muted">Waiting…</p> : (
        <>
          <p>
            <StatusBadge status={run.status} testid={`compare-status-${mode}`} /> requested {mode} · actual{" "}
            <strong data-testid={`compare-actual-${mode}`}>{run.config.mode_id}</strong>
          </p>
          <dl className="facts">
            <dt>Score</dt><dd data-testid={`compare-score-${mode}`}>{run.accuracy_status === "scored" ? run.accuracy : run.accuracy_status === "pending_offline_scoring" ? "pending offline scoring" : "not evaluated"}</dd>
            <dt>End-to-end</dt><dd>{fmtMs(run.end_to_end_ms)}</dd>
            <dt>Total SQL engine time</dt><dd>{fmtMs(sqlMs || null)}</dd>
            <dt>Queries</dt><dd>{run.queries.length}</dd>
            <dt>Engine</dt><dd>{run.queries.map((q) => `${q.effective_engine ?? "?"} (${q.engine_verification_status})`).join(", ") || "—"}</dd>
            <dt>Discovered sources</dt><dd>{(run.discovery?.evidence ?? []).slice(0, 4).map((e) => e.source_id).join(", ") || "—"}</dd>
          </dl>
          {run.error && <p className="warn" data-testid={`compare-error-${mode}`}>{run.error.code}: {run.error.message}</p>}
          {run.answer && <p className="snippet">{run.answer.summary.slice(0, 240)}</p>}
          <Link href={`/runs/${run.run_id}/`} data-testid={`compare-evidence-${mode}`}>Full evidence</Link>
        </>
      )}
    </article>
  );
}

function ComparePageInner() {
  const { release } = useApp();
  const params = useSearchParams();
  const [question, setQuestion] = useState(() => params.get("q") ?? "");
  const [gold, setGold] = useState<string | null>(() => params.get("gold"));
  const [execution, setExecution] = useState<"sequential" | "parallel">("sequential");
  const [seed, setSeed] = useState(20261209);
  const [job, setJob] = useState<JobView | null>(null);
  const [runs, setRuns] = useState<Record<string, RunView>>({});
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!job) return;
    let stop = false;
    const tick = async () => {
      const j = await api.job(job.job_id);
      const rs = await Promise.all(j.run_ids.map((id) => api.run(id)));
      if (stop) return;
      setRuns(Object.fromEntries(rs.map((r) => [r.config.mode_id, r])));
      setJob(j);
      if (!["completed", "completed_with_failures"].includes(j.status) || rs.some((r) => !TERMINAL.has(r.status))) setTimeout(tick, 1000);
    };
    tick();
    return () => { stop = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job?.job_id]);

  async function start() {
    if (!release) return;
    setError(null);
    setRuns({});
    try {
      setJob(await api.compare({ question, release_id: release.release_id, gold_id: gold, execution, seed }));
    } catch (e) {
      setError(`${(e as ApiError).code}: ${(e as ApiError).message}`);
    }
  }
  const summary = job?.summary as { context_effect?: Record<string, unknown>; engine_effect?: Record<string, unknown> } | undefined;
  return (
    <div>
      <h1>Compare A / B / C / D</h1>
      <div className="panel">
        <label htmlFor="cmp-question">Pinned question</label>
        <textarea id="cmp-question" rows={2} maxLength={2000} value={question} onChange={(e) => { setQuestion(e.target.value); setGold(null); }} data-testid="compare-question" />
        <div className="row">
          <label htmlFor="cmp-exec">Execution</label>
          <select id="cmp-exec" value={execution} onChange={(e) => setExecution(e.target.value as "sequential" | "parallel")} data-testid="compare-execution">
            <option value="sequential">Sequential, randomized order (measurement)</option>
            <option value="parallel">Parallel interactive (NOT a benchmark)</option>
          </select>
          <label htmlFor="cmp-seed">Seed</label>
          <input id="cmp-seed" type="number" value={seed} onChange={(e) => setSeed(Number(e.target.value))} data-testid="compare-seed" />
          <button onClick={start} disabled={!question.trim() || !release} data-testid="compare-run">Run all four</button>
        </div>
        {job && <p data-testid="compare-job">Job {job.job_id.slice(0, 8)} · {job.status} · order {job.order?.join(" → ")} · seed {job.seed} · {job.label}</p>}
        {error && <p className="alert alert-bad" role="alert">{error}</p>}
      </div>
      <div className="grid2x2" data-testid="compare-grid">
        {GRID.map((m) => <Card key={m} mode={m} run={runs[m] ?? null} />)}
      </div>
      {summary && (
        <section className="panel" data-testid="compare-summary">
          <h2 className="h3">Effects</h2>
          <p>Context effect on accuracy: B−A = {String(summary.context_effect?.B_minus_A_accuracy ?? "not evaluated")}, D−C = {String(summary.context_effect?.D_minus_C_accuracy ?? "not evaluated")}{summary.context_effect?.accuracy_note ? ` (${summary.context_effect.accuracy_note})` : ""}</p>
          <p>End-to-end latency difference C−A = {fmtMs(summary.engine_effect?.C_minus_A_end_to_end_ms as number | null)}, D−B = {fmtMs(summary.engine_effect?.D_minus_B_end_to_end_ms as number | null)}.</p>
          <p className="warn">{String(summary.engine_effect?.note ?? "")}</p>
          <button data-testid="compare-export" onClick={() => download(api.exportUrl("jobs", job!.job_id, "json"), `compare-${job!.job_id}.json`)}>Export JSON</button>
        </section>
      )}
    </div>
  );
}

export default function ComparePage() {
  return <Suspense fallback={null}><ComparePageInner /></Suspense>;
}
