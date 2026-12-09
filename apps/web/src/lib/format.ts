export const fmtInt = (v: unknown): string =>
  typeof v === "number" ? v.toLocaleString("en-SG", { maximumFractionDigits: 2 }) : v === null || v === undefined ? "—" : String(v);

export const fmtMs = (v: number | null | undefined): string => (v === null || v === undefined ? "N/A" : `${Math.round(v).toLocaleString("en-SG")} ms`);

export const fmtBytes = (v: number | null | undefined): string => {
  if (v === null || v === undefined) return "N/A";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let n = v;
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n.toFixed(i ? 1 : 0)} ${units[i]}`;
};

export const STATUS_TONE: Record<string, "ok" | "warn" | "bad" | "info"> = {
  completed: "ok",
  abstained: "info",
  partial: "warn",
  blocked: "warn",
  failed: "bad",
  cancelled: "warn",
};
