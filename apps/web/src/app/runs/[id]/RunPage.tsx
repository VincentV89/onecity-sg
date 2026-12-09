"use client";

import { useSyncExternalStore } from "react";
import RunDetail from "@/components/RunDetail";
import { useRun } from "@/components/useRun";

const subscribe = () => () => {};
function runIdFromPath(): string | null {
  const m = window.location.pathname.match(/\/runs\/([^/]+)/);
  return m && m[1] !== "_" ? decodeURIComponent(m[1]) : null;
}

export default function RunPage() {
  const id = useSyncExternalStore(subscribe, runIdFromPath, () => null);
  const { run, events, error } = useRun(id);
  return (
    <div>
      <h1>Run evidence</h1>
      {error && <p className="alert alert-bad" role="alert">{error}</p>}
      {!id && <p className="muted">No run id in the URL.</p>}
      {run && <RunDetail run={run} events={events} />}
    </div>
  );
}
