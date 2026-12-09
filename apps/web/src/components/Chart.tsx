// Inline SVG chart of measured values only (bar for ranks, line for series). Values come from the answer table.
type Props = { kind: "bar" | "line"; labels: string[]; values: number[]; measure: string };

export default function Chart({ kind, labels, values, measure }: Props) {
  if (!values.length) return null;
  const W = 640;
  const H = 240;
  const pad = { l: 64, r: 12, t: 12, b: 56 };
  const max = Math.max(...values, 0) || 1;
  const x = (i: number) => pad.l + (i + 0.5) * ((W - pad.l - pad.r) / values.length);
  const y = (v: number) => H - pad.b - (v / max) * (H - pad.t - pad.b);
  const bw = Math.max(4, ((W - pad.l - pad.r) / values.length) * 0.7);
  return (
    <figure className="chart" data-testid="answer-chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${kind} chart of ${measure}`}>
        <line x1={pad.l} y1={H - pad.b} x2={W - pad.r} y2={H - pad.b} stroke="#94a3b8" />
        <text x={pad.l - 8} y={pad.t + 8} textAnchor="end" fontSize="11">{max.toLocaleString("en-SG")}</text>
        <text x={pad.l - 8} y={H - pad.b} textAnchor="end" fontSize="11">0</text>
        {kind === "bar"
          ? values.map((v, i) => <rect key={i} x={x(i) - bw / 2} y={y(v)} width={bw} height={H - pad.b - y(v)} fill="#2563EB"><title>{`${labels[i]}: ${v.toLocaleString("en-SG")}`}</title></rect>)
          : <polyline fill="none" stroke="#2563EB" strokeWidth="2" points={values.map((v, i) => `${x(i)},${y(v)}`).join(" ")} />}
        {labels.map((l, i) => (
          <text key={i} x={x(i)} y={H - pad.b + 14} fontSize="10" textAnchor="end" transform={`rotate(-35 ${x(i)} ${H - pad.b + 14})`}>{l}</text>
        ))}
      </svg>
      <figcaption className="muted">{measure} (measured values from the query result)</figcaption>
    </figure>
  );
}
