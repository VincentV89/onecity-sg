import { STATUS_TONE } from "@/lib/format";

export default function StatusBadge({ status, testid }: { status: string; testid?: string }) {
  const tone = STATUS_TONE[status] ?? "info";
  return (
    <span className={`badge badge-${tone}`} data-testid={testid ?? "status-badge"}>
      {status.toUpperCase()}
    </span>
  );
}
