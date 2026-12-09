"use client";

import { MODES, modeFor } from "@/lib/modes";
import type { Health } from "@/lib/types";

type Props = {
  context: boolean;
  duckdb: boolean;
  onChange: (next: { context: boolean; duckdb: boolean }) => void;
  health: Health | null;
  disabled?: boolean;
};

function availability(health: Health | null, dep: string): { ok: boolean; text: string } {
  const d = health?.dependencies?.[dep];
  if (!d) return { ok: false, text: "availability unknown" };
  return d.status === "ok" ? { ok: true, text: "available" } : { ok: false, text: `unavailable${d.reason ? ` (${d.reason})` : ""}` };
}

export default function ModeSwitches({ context, duckdb, onChange, health, disabled }: Props) {
  const mode = modeFor(context, duckdb);
  const ctxAvail = availability(health, "context");
  const engAvail = availability(health, duckdb ? "athena_duckdb" : "athena_v3");
  return (
    <fieldset className="switches" data-testid="mode-switches">
      <legend className="sr-only">Experiment mode</legend>
      <div className="switch-row">
        <label className="switch" data-testid="switch-context-label">
          <input type="checkbox" role="switch" aria-checked={context} checked={context} disabled={disabled}
            data-testid="switch-context" onChange={(e) => onChange({ context: e.target.checked, duckdb })} />
          <span className="switch-track tone-context" aria-hidden="true" />
          <span>AWS Context <strong>{context ? "On" : "Off"}</strong></span>
        </label>
        <p className="switch-help">
          {context ? "Discovery via AWS Context search + relationship traversal" : "Discovery via Glue metadata + BM25 baseline over the same documents"}
          {" · "}<span className={ctxAvail.ok ? "ok" : "warn"} data-testid="context-availability">Context {ctxAvail.text}</span>
        </p>
      </div>
      <div className="switch-row">
        <label className="switch" data-testid="switch-duckdb-label">
          <input type="checkbox" role="switch" aria-checked={duckdb} checked={duckdb} disabled={disabled}
            data-testid="switch-duckdb" onChange={(e) => onChange({ context, duckdb: e.target.checked })} />
          <span className="switch-track tone-engine" aria-hidden="true" />
          <span>Athena DuckDB <strong>{duckdb ? "On" : "Off"}</strong></span>
        </label>
        <p className="switch-help">
          {duckdb ? "Queries run on the dedicated Athena DuckDB workgroup" : "Queries run on the dedicated Athena engine version 3 workgroup"}
          {" · "}<span className={engAvail.ok ? "ok" : "warn"} data-testid="engine-availability">{MODES[mode].engine} {engAvail.text}</span>
        </p>
      </div>
      <p className="mode-label" data-testid="mode-label" aria-live="polite">
        Mode <strong>{mode}</strong>: {MODES[mode].discovery} + {MODES[mode].engine}
      </p>
    </fieldset>
  );
}
