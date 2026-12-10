// Mirrors config/modes.json (single source of truth on the server; asserted by tests/unit/test_web_modes.py).
export type ModeId = "A" | "B" | "C" | "D";

export const MODES: Record<ModeId, { context: boolean; duckdb: boolean; discovery: string; engine: string }> = {
  A: { context: false, duckdb: false, discovery: "Glue + BM25 baseline", engine: "Athena engine version 3" },
  B: { context: true, duckdb: false, discovery: "AWS Context", engine: "Athena engine version 3" },
  C: { context: false, duckdb: true, discovery: "Glue + BM25 baseline", engine: "DuckDB" },
  D: { context: true, duckdb: true, discovery: "AWS Context", engine: "DuckDB" },
};

export function modeFor(context: boolean, duckdb: boolean): ModeId {
  return (Object.keys(MODES) as ModeId[]).find((m) => MODES[m].context === context && MODES[m].duckdb === duckdb)!;
}

export const DEFAULT_FLAGS = { context: true, duckdb: true };
const FLAGS_STORAGE_NAME = "onecity.flags.v1";

export function loadFlags(): { context: boolean; duckdb: boolean } {
  if (typeof window === "undefined") return DEFAULT_FLAGS;
  try {
    const raw = window.localStorage.getItem(FLAGS_STORAGE_NAME);
    if (!raw) return DEFAULT_FLAGS;
    const v = JSON.parse(raw);
    if (typeof v.context === "boolean" && typeof v.duckdb === "boolean") return { context: v.context, duckdb: v.duckdb };
  } catch {
    /* ignore corrupt local state */
  }
  return DEFAULT_FLAGS;
}

export function saveFlags(flags: { context: boolean; duckdb: boolean }): void {
  // Browser-only persistence; never a global backend default (specs/02 state rules).
  window.localStorage.setItem(FLAGS_STORAGE_NAME, JSON.stringify(flags));
}

// External-store binding so the persisted selection hydrates without a server/client mismatch.
const listeners = new Set<() => void>();
export function subscribeFlags(cb: () => void): () => void {
  listeners.add(cb);
  window.addEventListener("storage", cb);
  return () => {
    listeners.delete(cb);
    window.removeEventListener("storage", cb);
  };
}
export function flagsSnapshot(): string {
  const f = loadFlags();
  return `${f.context}|${f.duckdb}`;
}
export function parseFlags(snapshot: string): { context: boolean; duckdb: boolean } {
  const [c, d] = snapshot.split("|");
  return { context: c === "true", duckdb: d === "true" };
}
export function setFlags(flags: { context: boolean; duckdb: boolean }): void {
  saveFlags(flags);
  listeners.forEach((l) => l());
}
