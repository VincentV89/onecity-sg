"use client";

import { useCallback, useEffect, useState } from "react";
import { api, streamEvents } from "@/lib/api";
import type { RunEvent, RunView } from "@/lib/types";

type State = { id: string | null; run: RunView | null; events: RunEvent[]; error: string | null };

/** Loads a run, streams its persisted events (SSE with reconnect) and refreshes the run on each event. */
export function useRun(runId: string | null) {
  const [state, setState] = useState<State>({ id: null, run: null, events: [], error: null });
  const refresh = useCallback(() => {
    if (!runId) return;
    api
      .run(runId)
      .then((run) => setState((s) => (s.id === runId ? { ...s, run } : { id: runId, run, events: [], error: null })))
      .catch((e) => setState((s) => ({ ...s, id: runId, error: e.message })));
  }, [runId]);
  useEffect(() => {
    if (!runId) return;
    refresh();
    const stop = streamEvents(
      runId,
      (e) => {
        setState((s) => {
          const base = s.id === runId ? s : { id: runId, run: null, events: [], error: null };
          return base.events.some((p) => p.sequence === e.sequence) ? base : { ...base, events: [...base.events, e] };
        });
        refresh();
      },
      refresh,
    );
    return stop;
  }, [runId, refresh]);
  const current = state.id === runId ? state : { run: null, events: [], error: null };
  return { run: current.run, events: current.events, error: current.error };
}
