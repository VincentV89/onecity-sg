"use client";

import Scroll from "@/components/Scroll";
import { useEffect, useMemo, useState } from "react";
import { useApp } from "@/components/AppShell";

type Report = {
  release_id: string;
  generated: string;
  accuracy?: { by_mode: Record<string, Record<string, number | null>>; context_uplift_pp: Record<string, number | null>; provisional: boolean;
    per_case: Record<string, Record<string, boolean[]>> };
  cases?: { id: string; expected_status: string; enabled: boolean; reason?: string }[];
};

export default function EvaluationPage() {
  const { release } = useApp();
  const [report, setReport] = useState<Report | null>(null);
  const [state, setState] = useState<"loading" | "missing" | "ok">("loading");
  const [filter, setFilter] = useState("");
  useEffect(() => {
    if (!release) return;
    fetch(`/evaluation/${encodeURIComponent(release.release_id)}/report.json`, { cache: "no-store" })
      .then(async (r) => (r.ok ? (setReport(await r.json()), setState("ok")) : setState("missing")))
      .catch(() => setState("missing"));
  }, [release]);
  const cases = useMemo(() => Object.entries(report?.accuracy?.per_case ?? {}).filter(([id]) => id.toLowerCase().includes(filter.toLowerCase())), [report, filter]);
  return (
    <div>
      <h1>Evaluation</h1>
      <p className="muted">Gold references are computed offline by the evaluator, independent of the agent and AWS Context. Golden values are never sent to the agent.</p>
      {state === "missing" && <p className="alert alert-warn" data-testid="evaluation-missing">No evaluation report has been published for {release?.release_id ?? "this release"}. Nothing is shown rather than estimated.</p>}
      {state === "ok" && report?.accuracy && (
        <>
          <section className="panel" data-testid="evaluation-summary">
            <h2 className="h3">Accuracy by mode {report.accuracy.provisional ? "(provisional: caveats pending human review)" : ""}</h2>
            <Scroll label="Accuracy by mode"><table>
              <thead><tr><th scope="col">Mode</th><th scope="col">Runs</th><th scope="col">Passed</th><th scope="col">Accuracy %</th><th scope="col">Blocked</th><th scope="col">Discovery recall</th><th scope="col">Discovery precision</th></tr></thead>
              <tbody>{Object.entries(report.accuracy.by_mode).map(([m, s]) => (
                <tr key={m}><td>{m}</td><td>{s.runs}</td><td>{s.passed}</td><td>{s.accuracy_pct ?? "—"}</td><td>{s.blocked}</td><td>{s.discovery_recall_mean ?? "—"}</td><td>{s.discovery_precision_mean ?? "—"}</td></tr>
              ))}</tbody>
            </table></Scroll>
            <p>Context uplift: B−A {String(report.accuracy.context_uplift_pp.B_minus_A)} pp · D−C {String(report.accuracy.context_uplift_pp.D_minus_C)} pp</p>
            <a href={`/evaluation/${encodeURIComponent(report.release_id)}/benchmark-report.md`} data-testid="evaluation-download">Download full report</a>
          </section>
          <section className="panel">
            <label htmlFor="case-filter">Filter cases</label>
            <input id="case-filter" value={filter} onChange={(e) => setFilter(e.target.value)} data-testid="evaluation-filter" />
            <Scroll label="Cases"><table data-testid="evaluation-cases">
              <thead><tr><th scope="col">Case</th>{["A", "B", "C", "D"].map((m) => <th scope="col" key={m}>{m}</th>)}</tr></thead>
              <tbody>{cases.map(([id, modes]) => (
                <tr key={id}><td>{id}</td>{["A", "B", "C", "D"].map((m) => <td key={m}>{(modes[m] ?? []).map((p) => (p ? "pass" : "fail")).join(" / ") || "—"}</td>)}</tr>
              ))}</tbody>
            </table></Scroll>
          </section>
        </>
      )}
    </div>
  );
}
