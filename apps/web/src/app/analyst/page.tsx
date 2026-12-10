"use client";

import Link from "next/link";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { useApp } from "@/components/AppShell";
import ModeSwitches from "@/components/ModeSwitches";
import RunDetail from "@/components/RunDetail";
import { useRun } from "@/components/useRun";
import { api, ApiError } from "@/lib/api";
import { DEFAULT_FLAGS, flagsSnapshot, parseFlags, setFlags as persistFlags, subscribeFlags } from "@/lib/modes";
import type { Question } from "@/lib/types";

const MAX = 2000;

export default function AnalystPage() {
  const { health, releases, release, setReleaseId } = useApp();
  const flags = parseFlags(useSyncExternalStore(subscribeFlags, flagsSnapshot, () => `${DEFAULT_FLAGS.context}|${DEFAULT_FLAGS.duckdb}`));
  const [question, setQuestion] = useState("");
  const [goldId, setGoldId] = useState<string | null>(null);
  const [questions, setQuestions] = useState<Question[]>([]);
  const [runId, setRunId] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [accepted, setAccepted] = useState<string | null>(null);
  const { run, events } = useRun(runId);
  const statusRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (release) api.questions(release.release_id).then(setQuestions).catch(() => setQuestions([]));
  }, [release]);

  const changeFlags = (next: { context: boolean; duckdb: boolean }) => {
    persistFlags(next); // affects the NEXT run only; never starts a run
  };

  async function submit() {
    if (!release || !question.trim() || question.length > MAX) return;
    setSubmitting(true);
    setError(null);
    try {
      const r = await api.submitRun({ question, release_id: release.release_id, context_enabled: flags.context, duckdb_enabled: flags.duckdb, gold_id: goldId });
      setAccepted(`Accepted run ${r.run_id.slice(0, 8)} (mode ${r.config.mode_id}) — status ${r.status}`);
      setRunId(r.run_id);
    } catch (e) {
      const err = e as ApiError;
      setError(`${err.code}: ${err.message}${err.retryAfter ? ` (retry after ${err.retryAfter}s)` : ""}`);
    } finally {
      setSubmitting(false);
    }
  }

  const active = run && ["accepted", "queued", "discovering", "planning", "querying", "synthesizing"].includes(run.status);
  const suggested = questions.filter((q) => q.suggested);

  return (
    <div>
      <h1>Analyst workspace</h1>
      <div className="panel">
        <div className="row">
          <label htmlFor="release-select">Frozen release</label>
          <select id="release-select" data-testid="release-select" value={release?.release_id ?? ""} onChange={(e) => setReleaseId(e.target.value)}>
            {releases.map((r) => <option key={r.release_id} value={r.release_id}>{r.release_id} ({r.months.join(", ")}){r.synthetic ? " SYNTHETIC" : ""}</option>)}
          </select>
        </div>
        <ModeSwitches context={flags.context} duckdb={flags.duckdb} onChange={changeFlags} health={health} />
        <h2 className="h3">Suggested questions</h2>
        <ul className="suggestions" data-testid="suggested-questions">
          {suggested.map((q) => (
            <li key={q.id}>
              <button className="link-button" disabled={q.status === "disabled"} data-testid={`suggested-${q.id}`}
                onClick={() => { setQuestion(q.question); setGoldId(q.id); }}>
                {q.id}: {q.question}
              </button>
              {q.status === "disabled" && <span className="warn"> disabled — {q.disabled_reason}</span>}
            </li>
          ))}
        </ul>
        <label htmlFor="question">Question <span className="muted">({question.length}/{MAX})</span></label>
        <textarea id="question" data-testid="question-input" rows={3} maxLength={MAX} value={question}
          onChange={(e) => { setQuestion(e.target.value); setGoldId(null); }} />
        {goldId && <p className="muted" data-testid="gold-link">Matched to frozen gold case {goldId}; accuracy is scored offline by the evaluator.</p>}
        <div className="actions">
          <button data-testid="run-button" onClick={submit} disabled={submitting || !question.trim() || !release || !!active}>Run</button>
          <Link className="button-secondary" href={`/compare/?q=${encodeURIComponent(question)}${goldId ? `&gold=${goldId}` : ""}`} data-testid="compare-link">Compare all four</Link>
          {active && run && <button data-testid="cancel-button" className="danger" onClick={() => api.cancel(run.run_id)}>Cancel run</button>}
        </div>
        <div ref={statusRef} role="status" aria-live="polite" data-testid="submit-status">{accepted}</div>
        {error && <p className="alert alert-bad" role="alert" data-testid="submit-error">{error}</p>}
      </div>
      {run && <RunDetail run={run} events={events} />}
    </div>
  );
}
