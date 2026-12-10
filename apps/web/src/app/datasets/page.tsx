"use client";

import Scroll from "@/components/Scroll";
import { useApp } from "@/components/AppShell";
import { fmtBytes, fmtInt } from "@/lib/format";

export default function DatasetsPage() {
  const { release } = useApp();
  if (!release) return <div><h1>Datasets</h1><p className="alert alert-warn">No frozen release is available. Ingest status is reported in IMPLEMENTATION_STATUS.md.</p></div>;
  return (
    <div>
      <h1>Datasets</h1>
      <section className="panel" data-testid="release-facts">
        <h2 className="h3">Release {release.release_id}</h2>
        <p>{release.label}. Months: <strong>{release.months.join(", ")}</strong>. Frozen {release.frozen_at}. Glue database <span className="mono">{release.glue_database}</span>.</p>
        <p className="mono" data-testid="release-hash">dataset hash {release.dataset_hash}</p>
        <p className="muted">Corpus digest <span className="mono">{release.corpus_digest.slice(0, 16)}</span> (shared by both discovery paths) · Context status {release.context_status}</p>
      </section>
      <section className="panel">
        <h2 className="h3">Tables</h2>
        <Scroll label="Tables"><table data-testid="tables-table">
          <thead><tr><th scope="col">Table</th><th scope="col">Rows</th><th scope="col">Bytes</th><th scope="col">Partitions</th><th scope="col">Columns</th></tr></thead>
          <tbody>
            {Object.entries(release.tables).map(([name, t]) => (
              <tr key={name}><td className="mono">{name}</td><td className="num">{fmtInt(t.rows)}</td><td>{fmtBytes(t.bytes)}</td><td>{t.partitions.join(", ") || "—"}</td><td>{t.columns.join(", ")}</td></tr>
            ))}
          </tbody>
        </table></Scroll>
      </section>
      <section className="panel">
        <h2 className="h3">Geographic mapping coverage (trip-weighted)</h2>
        <Scroll label="Mapping coverage"><table data-testid="coverage-table">
          <thead><tr><th scope="col">Mode</th><th scope="col">Month</th><th scope="col">Both ends mapped</th><th scope="col">Gate ≥98%</th></tr></thead>
          <tbody>
            {Object.entries(release.mapping_coverage).flatMap(([mode, months]) => Object.entries(months).map(([ym, c]) => (
              <tr key={mode + ym}><td>{mode}</td><td>{ym}</td><td className="num">{(c.both * 100).toFixed(2)}%</td><td>{c.both >= 0.98 ? "pass" : "FAIL"}</td></tr>
            )))}
          </tbody>
        </table></Scroll>
        {release.disabled_cases.length > 0 && <p className="warn" data-testid="disabled-cases">Disabled: {release.disabled_cases.map((d) => `${d.id} (${d.reason})`).join("; ")}</p>}
      </section>
      <section className="panel">
        <h2 className="h3">Sources and licences</h2>
        <ul data-testid="sources-list">
          {release.sources.map((s, i) => (
            <li key={i}><strong>{s.id}</strong> {s.url ? <a href={s.url}>{s.url}</a> : null} {s.licence ? <a href={s.licence}>licence</a> : null} <span className="mono muted">{s.sha256?.slice(0, 16)}</span></li>
          ))}
        </ul>
      </section>
    </div>
  );
}
