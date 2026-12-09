"""Independent gold references (eval/reference-recipes.md).

Computed with a pinned local DuckDB over the curated Parquet of the frozen release, never through the app, the
agent, AWS Context or managed Athena. Named parameters are bound by typed AST substitution. Q01/Q02/Q19/Q30 are
cross-checked against independently authored PyArrow group-by calculations. Outputs go to the evaluator-only
location (never the app-accessible bucket or the corpus).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pyarrow.compute as pc
import pyarrow.dataset as ds
import sqlglot
from onecity_core.hashing import sha256_json, sha256_text
from sqlglot import exp

MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
CROSS_CHECKED = ("Q01", "Q02", "Q19", "Q30")


def bind(sql: str, params: dict[str, str]) -> str:
    tree = sqlglot.parse_one(sql, read="trino")
    for p in list(tree.find_all(exp.Placeholder)):
        value = params[p.name]
        if not MONTH_RE.match(value):
            raise ValueError(f"parameter {p.name} is not a month")
        p.replace(exp.Literal.string(value))
    return tree.sql(dialect="duckdb")


def _con(release_dir: Path):
    import duckdb

    con = duckdb.connect(":memory:")
    for t in sorted(p for p in release_dir.iterdir() if p.is_dir() and p.name.startswith(("fact_", "dim_"))):
        partitioned = any(c.name.startswith("year_month=") for c in t.iterdir())
        glob = f"{t}/*/*.parquet" if partitioned else f"{t}/*.parquet"
        con.execute(
            f"CREATE VIEW {t.name} AS SELECT * FROM read_parquet('{glob}', "
            f"hive_partitioning={'true' if partitioned else 'false'})"
        )
    return con


def _arrow(release_dir: Path, table: str):
    return ds.dataset(release_dir / table, format="parquet", partitioning="hive").to_table()


def cross_check(case_id: str, release_dir: Path, params: dict[str, str]) -> list[list[Any]] | None:
    """Independent group-by calculations (no SQL) for the cross-checked cases."""
    od = _arrow(release_dir, "fact_od")
    m1 = params["M1"]
    if case_id == "Q30":
        t = od.filter((pc.field("year_month") == m1) & (pc.field("mode") == "BUS"))
        return [[t.num_rows, int(pc.sum(t["total_trips"]).as_py() or 0)]]
    if case_id == "Q19":
        t = od.filter(pc.field("mode") == "BUS").filter(pc.field("year_month").isin([params["M0"], m1]))
        g = t.group_by("year_month").aggregate([("total_trips", "sum")]).sort_by("year_month")
        return [
            [ym, int(v)]
            for ym, v in zip(g["year_month"].to_pylist(), g["total_trips_sum"].to_pylist(), strict=True)
        ]
    if case_id == "Q02":
        t = od.filter(
            (pc.field("year_month") == m1)
            & (pc.field("mode") == "BUS")
            & (pc.field("day_type") == "WEEKDAY")
            & pc.field("hour_sgt").isin([7, 8, 9])
        )
        g = t.group_by(["origin_code", "destination_code"]).aggregate([("total_trips", "sum")]).to_pylist()
        g.sort(key=lambda r: (-r["total_trips_sum"], r["origin_code"], r["destination_code"]))
        return [[r["origin_code"], r["destination_code"], int(r["total_trips_sum"])] for r in g[:10]]
    if case_id == "Q01":
        nodes = {(r["mode"], r["node_code"]): r for r in _arrow(release_dir, "dim_node").to_pylist()}
        areas = {r["area_id"]: r["area_name"] for r in _arrow(release_dir, "dim_area").to_pylist()}
        t = od.filter(
            (pc.field("year_month") == m1)
            & (pc.field("mode") == "TRAIN")
            & (pc.field("day_type") == "WEEKDAY")
            & pc.field("hour_sgt").isin([7, 8, 9])
        )
        sums: dict[str, int] = {}
        for o, d, n in zip(
            t["origin_code"].to_pylist(),
            t["destination_code"].to_pylist(),
            t["total_trips"].to_pylist(),
            strict=True,
        ):
            on, dn = nodes.get(("TRAIN", o)), nodes.get(("TRAIN", d))
            if not on or not dn or dn["cbd_demo"] is not True or on["area_id"] not in areas:
                continue
            sums[areas[on["area_id"]]] = sums.get(areas[on["area_id"]], 0) + n
        return [[k, v] for k, v in sorted(sums.items(), key=lambda kv: (-kv[1], kv[0]))[:5]]
    return None


def geo_coverage(case: dict[str, Any], release_dir: Path, params: dict[str, str]) -> dict[str, Any] | None:
    """For geo cases: mapped vs total trip share for the case's own filter (recipes: compute separately)."""
    if not case.get("requires_geo"):
        return None
    od = _arrow(release_dir, "fact_od")
    nodes = {(r["mode"], r["node_code"]): r for r in _arrow(release_dir, "dim_node").to_pylist()}
    t = od.filter(
        (pc.field("year_month") == params["M1"])
        & (pc.field("mode") == "TRAIN")
        & (pc.field("day_type") == "WEEKDAY")
    )
    total = mapped = 0
    for o, d, n in zip(
        t["origin_code"].to_pylist(),
        t["destination_code"].to_pylist(),
        t["total_trips"].to_pylist(),
        strict=True,
    ):
        total += n
        on, dn = nodes.get(("TRAIN", o)), nodes.get(("TRAIN", d))
        if on and dn and on["area_id"] and dn["area_id"]:
            mapped += n
    return {"total_trips": total, "mapped_trips": mapped, "mapped_share": mapped / total if total else None}


def generate(golden_path: Path, release_dir: Path, manifest: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    cases = json.loads(golden_path.read_text())["cases"]
    months = manifest["months"]
    params = {"M1": months[-1], "M0": months[-2]} if len(months) > 1 else {"M1": months[-1]}
    disabled = {d["id"]: d["reason"] for d in manifest.get("disabled_cases", [])}
    con = _con(release_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = {
        "release_id": manifest["release_id"],
        "dataset_hash": manifest["dataset_hash"],
        "parameters": params,
        "enabled": [],
        "disabled": [],
        "cross_checks": {},
    }
    for c in cases:
        if c["id"] in disabled:
            results["disabled"].append({"id": c["id"], "reason": disabled[c["id"]]})
            continue
        results["enabled"].append(c["id"])
        ref: dict[str, Any] = {
            "id": c["id"],
            "expected_status": c["expected_status"],
            "release_id": manifest["release_id"],
            "dataset_hash": manifest["dataset_hash"],
            "required_tables": c.get("required_tables", []),
            "required_assertions": c.get("required_assertions", []),
        }
        if c["expected_status"] == "answered":
            sql = bind(c["reference_sql"], params)
            cur = con.execute(sql)
            ref["columns"] = [d[0] for d in cur.description]
            ref["rows"] = [[v if not hasattr(v, "item") else v.item() for v in r] for r in cur.fetchall()]
            ref["bound_sql"] = sql
            ref["ranking"] = " DESC" in c["reference_sql"].upper()
            ref["recipe_hash"] = sha256_text(c["reference_sql"])
            if any(v is None for r in ref["rows"] for v in r):
                ref["missing_evidence"] = "null in reference output; reported as missing evidence, not zero"
            if c["id"] in CROSS_CHECKED:
                independent = cross_check(c["id"], release_dir, params)
                ok = independent == ref["rows"]
                results["cross_checks"][c["id"]] = {"match": ok, "independent": independent}
                if not ok:
                    raise RuntimeError(f"{c['id']}: reference SQL disagrees with independent calculation")
            ref["geo_coverage"] = geo_coverage(c, release_dir, params)
        ref["reference_hash"] = sha256_json(ref)
        (out_dir / f"{c['id']}.json").write_text(json.dumps(ref, indent=1, default=str))
    results["enabled_count"] = len(results["enabled"])
    (out_dir / "references-index.json").write_text(json.dumps(results, indent=1, default=str))
    return results
