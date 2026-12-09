"""Exports with provenance (R11, T16). CSV cells starting with = + - @ (or tab/CR) are escaped against
formula injection."""

from __future__ import annotations

import csv
import io
import os
from typing import Any

from onecity_core.timeutil import utc_now_iso

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def escape_cell(value: Any) -> Any:
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def to_csv(header: list[str], rows: list[list[Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow([escape_cell(h) for h in header])
    for r in rows:
        w.writerow([escape_cell("" if v is None else v) for v in r])
    return buf.getvalue()


def provenance(run: dict[str, Any]) -> dict[str, Any]:
    cfg = run["config"]
    return {
        "run_id": run["run_id"],
        "release_id": cfg["release_id"],
        "dataset_hash": cfg["dataset_hash"],
        "effective_config": cfg,
        "query_ids": [q["query_id"] for q in run.get("queries") or []],
        "exported_at": utc_now_iso(),
        "app_commit_sha": os.environ.get("ONECITY_COMMIT_SHA", "unknown"),
        "accuracy": run.get("accuracy"),
        "accuracy_status": run.get("accuracy_status", "not_evaluated"),
    }


def run_csv(run: dict[str, Any]) -> str:
    prov = provenance(run)
    rows: list[list[Any]] = [["provenance", k, v] for k, v in prov.items() if not isinstance(v, dict | list)]
    rows += [["provenance", "query_ids", ";".join(prov["query_ids"])]]
    ans = run.get("answer") or {}
    for m in ans.get("metrics", []):
        rows.append(["metric", m["label"], m["value"], m["unit"], m["period"], m["query_id"]])
    table = ans.get("table") or {}
    if table.get("columns"):
        rows.append(["table_header", *table["columns"]])
        rows += [["table_row", *r] for r in table.get("rows", [])]
    for q in run.get("queries") or []:
        rows.append(
            [
                "query",
                q["query_id"],
                q.get("effective_engine"),
                q.get("engine_verification_status"),
                q.get("status"),
                q.get("wall_ms"),
                q.get("engine_ms"),
                q.get("scanned_bytes"),
            ]
        )
    return to_csv(["section", "key", "value", "c4", "c5", "c6", "c7", "c8"], rows)


SAMPLE_COLUMNS = [
    "job_id",
    "workload_id",
    "engine",
    "workgroup",
    "phase",
    "pair_index",
    "order_position",
    "query_id",
    "status",
    "effective_engine",
    "engine_verification_status",
    "wall_ms",
    "engine_ms",
    "queue_ms",
    "planning_ms",
    "service_ms",
    "fetch_ms",
    "scanned_bytes",
    "estimated_cost_usd",
    "result_hash",
    "row_count",
    "error_code",
    "started_at",
]


def samples_csv(samples: list[dict[str, Any]]) -> str:
    return to_csv(SAMPLE_COLUMNS, [[s.get(c) for c in SAMPLE_COLUMNS] for s in samples])
