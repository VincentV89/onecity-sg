"use client";

import { useMemo, useState } from "react";
import { fmtInt } from "@/lib/format";

export default function ResultTable({ columns, rows, testid = "result-table" }: { columns: string[]; rows: unknown[][]; testid?: string }) {
  const [sort, setSort] = useState<{ col: number; dir: 1 | -1 } | null>(null);
  const sorted = useMemo(() => {
    const indexed = rows.map((r, i) => ({ r, i }));
    if (!sort) return indexed.map((x) => x.r);
    return indexed
      .sort((a, b) => {
        const va = a.r[sort.col];
        const vb = b.r[sort.col];
        const cmp = typeof va === "number" && typeof vb === "number" ? va - vb : String(va ?? "").localeCompare(String(vb ?? ""));
        return cmp * sort.dir || a.i - b.i; // stable tie ordering by original position
      })
      .map((x) => x.r);
  }, [rows, sort]);
  return (
    <div className="table-wrap" role="region" aria-label="Result rows" tabIndex={0}>
      <table data-testid={testid}>
        <thead>
          <tr>
            {columns.map((c, i) => (
              <th key={c} scope="col" aria-sort={sort?.col === i ? (sort.dir === 1 ? "ascending" : "descending") : "none"}>
                <button className="link-button" data-testid={`${testid}-sort-${c}`}
                  onClick={() => setSort({ col: i, dir: sort?.col === i && sort.dir === 1 ? -1 : 1 })}>{c}</button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sorted.map((r, i) => (
            <tr key={i}>
              {r.map((v, j) => <td key={j} className={typeof v === "number" ? "num" : ""}>{fmtInt(v)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
