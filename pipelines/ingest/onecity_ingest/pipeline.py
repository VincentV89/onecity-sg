"""Live Singapore ingest: `python -m onecity_ingest ingest --bucket ... [--months 2|3]`.

Month selection is driven by actual LTA availability (all four PV feeds must return a file for the month);
candidate months are probed newest-first, but nothing is assumed complete because of today's date.
Requires: ssm:GetParameter on the LTA key, s3:PutObject on the data bucket, glue:Create* on the release DB.
"""

from __future__ import annotations

import calendar
import json
import logging
import tempfile
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
from onecity_core.settings import REPO_ROOT

from onecity_ingest import geo
from onecity_ingest.qa import QAError, check_no_fanout, transform_facts
from onecity_ingest.release import (
    DIM_ALIAS_SCHEMA,
    DIM_AREA_SCHEMA,
    DIM_CALENDAR_SCHEMA,
    DIM_NODE_SCHEMA,
    Writer,
    finalize_release,
)
from onecity_ingest.sources import (
    PV_FEEDS,
    DataGovClient,
    Download,
    LtaClient,
    download_static,
    extract_single_csv,
)

log = logging.getLogger("onecity.ingest")
SOURCES = json.loads((REPO_ROOT / "config" / "sources.json").read_text())
INGEST_CONFIG = json.loads((Path(__file__).parent / "ingest_config.json").read_text())
FEED_KIND = {
    "lta_bus_od": ("od", "BUS"),
    "lta_train_od": ("od", "TRAIN"),
    "lta_bus_node": ("node", "BUS"),
    "lta_train_node": ("node", "TRAIN"),
}


def candidate_months(n: int, now: datetime | None = None) -> list[str]:
    """Probe candidates newest-first. These are only *candidates*; availability decides (specs/04)."""
    now = now or datetime.now(UTC)
    y, m = now.year, now.month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out


def probe_months(lta: LtaClient, candidates: list[str]) -> tuple[list[str], list[dict[str, Any]]]:
    probes, available = [], []
    for yyyymm in candidates:
        statuses = {}
        for source_id, feed in PV_FEEDS.items():
            status, _link, detail = lta.pv_link(feed, yyyymm)  # link discarded: never logged or stored
            statuses[source_id] = {"status": status, "detail": detail}
        probes.append({"month": yyyymm, "feeds": statuses})
        if all(s["status"] == "ok" for s in statuses.values()):
            available.append(yyyymm)
    return available, probes


def _raw_key(d: Download) -> str:
    stamp = d.retrieved_utc.replace(":", "").replace("-", "")
    return f"raw/{d.source_id}/{stamp}/{d.sha256}/{d.path.name if d.path else 'missing'}"


def build_calendar(months: list[str], holidays: set[str], verified: bool) -> pa.Table:
    rows = defaultdict(list)
    for ym in months:
        y, m = int(ym[:4]), int(ym[5:])
        counts = {"WEEKDAY": 0, "WEEKENDS/HOLIDAY": 0}
        for day in range(1, calendar.monthrange(y, m)[1] + 1):
            iso = f"{y:04d}-{m:02d}-{day:02d}"
            weekend = datetime(y, m, day).weekday() >= 5
            counts["WEEKENDS/HOLIDAY" if weekend or iso in holidays else "WEEKDAY"] += 1
        for dt, c in counts.items():
            rows["year_month"].append(ym)
            rows["day_type"].append(dt)
            rows["day_count"].append(c)
            rows["calendar_version"].append(INGEST_CONFIG["calendar_version"] if verified else "UNVERIFIED")
    return pa.table(dict(rows), schema=DIM_CALENDAR_SCHEMA)


def compute_coverage(od_parts: dict[str, dict[str, pa.Table]], node_area: dict[tuple[str, str], str | None]):
    cov: dict[str, dict[str, dict[str, float]]] = defaultdict(dict)
    for mode, parts in od_parts.items():
        for ym, table in parts.items():
            grouped = table.group_by(["origin_code", "destination_code"]).aggregate([("total_trips", "sum")])
            total = o_ok = d_ok = both = 0
            for o, d, t in zip(
                grouped["origin_code"].to_pylist(),
                grouped["destination_code"].to_pylist(),
                grouped["total_trips_sum"].to_pylist(),
                strict=True,
            ):
                om = node_area.get((mode, o)) is not None
                dm = node_area.get((mode, d)) is not None
                total += t
                o_ok += t if om else 0
                d_ok += t if dm else 0
                both += t if om and dm else 0
            cov[mode][ym] = {
                "origin": o_ok / total if total else 0.0,
                "destination": d_ok / total if total else 0.0,
                "both": both / total if total else 0.0,
                "total_trips": total,
            }
    return dict(cov)


def run_ingest(
    *,
    writer: Writer,
    lta: LtaClient,
    datagov: DataGovClient,
    http: Any,
    glue: Any,
    months_wanted: int = 3,
    probe_window: int = 6,
    golden_path: Path | None = None,
) -> dict[str, Any]:
    available, probes = probe_months(lta, candidate_months(probe_window))
    if len(available) < 2:
        raise QAError(f"fewer than 2 complete common months available: {available}; probes={probes}")
    selected = sorted(available[:months_wanted])
    months = [f"{m[:4]}-{m[4:]}" for m in selected]
    sources: list[dict[str, Any]] = []
    qa_reports: list[dict[str, Any]] = []
    od_parts: dict[str, dict[str, pa.Table]] = defaultdict(dict)
    node_parts: dict[str, dict[str, pa.Table]] = defaultdict(dict)
    with tempfile.TemporaryDirectory(prefix="onecity-ingest-") as tmp:
        tmpdir = Path(tmp)
        for yyyymm, ym in zip(selected, months, strict=True):
            for source_id in PV_FEEDS:
                d = lta.download_pv(source_id, yyyymm, tmpdir)
                rec = {
                    "id": source_id,
                    "month": ym,
                    "status": d.status,
                    "detail": d.detail,
                    "url": d.url_recorded,
                    "sha256": d.sha256,
                    "bytes": d.bytes,
                    "retrieved_utc": d.retrieved_utc,
                    "licence": "https://datamall.lta.gov.sg/content/datamall/en/api-terms-of-service.html",
                }
                sources.append(rec)
                if d.status != "ok" or d.path is None:
                    raise QAError(f"{source_id} {ym}: {d.status} ({d.detail})")
                rec["raw_key"] = writer.put(_raw_key(d), d.path.read_bytes())
                name, csv_bytes = extract_single_csv(d.path)
                kind, mode = FEED_KIND[source_id]
                table, report = transform_facts(
                    csv_bytes, source_id=source_id, kind=kind, mode=mode, year_month=ym
                )
                rec["rows"] = report.raw_rows
                qa_reports.append(report.to_json())
                (od_parts if kind == "od" else node_parts)[mode][ym] = table
                d.path.unlink()
        # Dimensions -----------------------------------------------------------------------------------
        stops, stops_info = lta.bus_stops()
        stops_bytes = json.dumps(stops, sort_keys=True).encode()
        import hashlib

        stops_sha = hashlib.sha256(stops_bytes).hexdigest()
        writer.put(
            f"raw/lta_bus_stops/{datetime.now(UTC):%Y%m%dT%H%M%SZ}/{stops_sha}/bus_stops.json", stops_bytes
        )
        sources.append(
            {
                "id": "lta_bus_stops",
                "status": "ok",
                "sha256": stops_sha,
                "rows": len(stops),
                "bytes": len(stops_bytes),
                "pagination": stops_info,
                "url": "https://datamall2.mytransport.sg/ltaodataservice/BusStops",
                "licence": "https://datamall.lta.gov.sg/content/datamall/en/api-terms-of-service.html",
            }
        )
        ura = datagov.download("ura_mp2019", INGEST_CONFIG["ura_dataset_id"], tmpdir)
        exits = datagov.download("lta_mrt_exits", INGEST_CONFIG["mrt_exits_dataset_id"], tmpdir)
        codes = download_static(http, "lta_station_lookup", INGEST_CONFIG["station_codes_url"], tmpdir)
        for d, lic in (
            (ura, "https://data.gov.sg/open-data-licence"),
            (exits, "https://data.gov.sg/open-data-licence"),
            (codes, "https://datamall.lta.gov.sg/content/datamall/en/api-terms-of-service.html"),
        ):
            if d.status != "ok" or d.path is None:
                raise QAError(f"{d.source_id}: {d.status} ({d.detail})")
            writer.put(_raw_key(d), d.path.read_bytes())
            sources.append(
                {
                    "id": d.source_id,
                    "status": "ok",
                    "sha256": d.sha256,
                    "bytes": d.bytes,
                    "url": d.url_recorded,
                    "retrieved_utc": d.retrieved_utc,
                    "licence": lic,
                }
            )
        areas = geo.AreaIndex(geo.load_geojson(ura.path))
        bus_map = geo.map_bus_stops(stops, areas)
        codes_path = codes.path
        if codes_path.suffix == ".zip":
            import zipfile

            with zipfile.ZipFile(codes_path) as z:
                xls = next(n for n in z.namelist() if n.lower().endswith(".xls"))
                (tmpdir / "codes.xls").write_bytes(z.read(xls))
            codes_path = tmpdir / "codes.xls"
        station_rows = geo.load_station_codes_xls(codes_path)
        stations = geo.map_train_stations(station_rows, geo.load_geojson(exits.path), areas)
    reviews = geo.load_reviews()
    fact_keys: set[tuple[str, str]] = set()
    for parts, cols in ((od_parts, ("origin_code", "destination_code")), (node_parts, ("node_code",))):
        for mode, by_month in parts.items():
            for t in by_month.values():
                for c in cols:
                    fact_keys |= {(mode, v) for v in pc.unique(t[c]).to_pylist()}
    cbd = areas.cbd_area_id
    node_rows = defaultdict(list)
    node_area: dict[tuple[str, str], str | None] = {}
    for mode, code in sorted(fact_keys):
        if mode == "BUS":
            rec = bus_map.get(code) or {
                "node_name": None,
                "lat": None,
                "lon": None,
                "mapping_status": "unknown",
                "area_id": None,
            }
        else:
            rec = geo.resolve_train_code(code, stations)
        rec = geo.apply_reviews(mode, code, rec, reviews)
        node_area[(mode, code)] = rec["area_id"]
        for k, v in (
            ("mode", mode),
            ("node_code", code),
            ("node_name", rec.get("node_name") or code),
            ("area_id", rec["area_id"]),
            ("lat", rec.get("lat")),
            ("lon", rec.get("lon")),
            ("mapping_status", rec["mapping_status"]),
            ("cbd_demo", None if rec["area_id"] is None else rec["area_id"] == cbd),
        ):
            node_rows[k].append(v)
    dim_node = pa.table(dict(node_rows), schema=DIM_NODE_SCHEMA)
    check_no_fanout(sorted(fact_keys), list(zip(node_rows["mode"], node_rows["node_code"], strict=True)))
    dim_area = pa.table(
        {
            "area_id": [a.area_id for a in areas.areas],
            "area_name": [a.area_name for a in areas.areas],
            "region_name": [a.region_name for a in areas.areas],
            "boundary_version": [geo.BOUNDARY_VERSION] * len(areas.areas),
        },
        schema=DIM_AREA_SCHEMA,
    )
    holidays = set(INGEST_CONFIG.get("public_holidays", {}).get("dates", []))
    dim_calendar = build_calendar(
        months, holidays, verified=bool(INGEST_CONFIG.get("public_holidays", {}).get("verified"))
    )
    alias = defaultdict(list)
    for r in station_rows:
        for col in ("mrt_station_english", "mrt_station_chinese"):
            if r.get(col):
                alias["alias"].append(r[col])
                alias["node_code"].append(r["stn_code"].upper())
                alias["source"].append(f"lta_station_lookup:{col}")
    dim_alias = pa.table(dict(alias), schema=DIM_ALIAS_SCHEMA)
    coverage = compute_coverage(od_parts, node_area)
    from onecity_ingest.qa import NODE_SCHEMA, OD_SCHEMA

    def concat(by_mode: dict[str, dict[str, pa.Table]]) -> dict[str, pa.Table]:
        return {
            ym: pa.concat_tables([by_mode[m][ym] for m in sorted(by_mode) if ym in by_mode[m]])
            for ym in months
        }

    tables = {
        "fact_od": {"partitioned": True, "parts": concat(od_parts), "schema": OD_SCHEMA},
        "fact_node": {"partitioned": True, "parts": concat(node_parts), "schema": NODE_SCHEMA},
        "dim_node": {"partitioned": False, "table": dim_node, "schema": DIM_NODE_SCHEMA},
        "dim_area": {"partitioned": False, "table": dim_area, "schema": DIM_AREA_SCHEMA},
        "dim_calendar": {"partitioned": False, "table": dim_calendar, "schema": DIM_CALENDAR_SCHEMA},
        "dim_station_alias": {"partitioned": False, "table": dim_alias, "schema": DIM_ALIAS_SCHEMA},
    }
    status_counts: dict[str, int] = defaultdict(int)
    for s in node_rows["mapping_status"]:
        status_counts[s] += 1
    return finalize_release(
        writer=writer,
        months=months,
        tables=tables,
        sources=sources,
        qa_reports=qa_reports,
        coverage=coverage,
        glue=glue,
        golden_path=golden_path,
        extra={
            "month_probes": probes,
            "node_mapping_status": dict(status_counts),
            "station_reviews_applied": len(reviews),
        },
    )
