// Keyboard-focusable horizontal scroll region for wide tables (axe scrollable-region-focusable; no clipping).
export default function Scroll({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="table-wrap" role="region" aria-label={label} tabIndex={0}>
      {children}
    </div>
  );
}
