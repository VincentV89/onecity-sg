"""MOCK_FIXTURE release for local development and CI only.

Synthetic, seeded, tiny and conspicuously labelled. It is never uploaded to the data bucket, never registered
in Glue and never used for benchmark or accuracy reporting. The UI shows a fixture banner whenever the API
runs with MOCK adapters (specs/02 state rules).
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import pyarrow as pa

from onecity_ingest.qa import NODE_SCHEMA, OD_SCHEMA
from onecity_ingest.release import (
    DIM_ALIAS_SCHEMA,
    DIM_AREA_SCHEMA,
    DIM_CALENDAR_SCHEMA,
    DIM_NODE_SCHEMA,
    LocalWriter,
    finalize_release,
)

FIXTURE_LABEL = "MOCK FIXTURE - synthetic development data, not government data"
MONTHS = ["2026-09", "2026-10"]
AREAS = [
    ("DT", "DOWNTOWN CORE", "CENTRAL REGION"),
    ("OR", "ORCHARD", "CENTRAL REGION"),
    ("TP", "TAMPINES", "EAST REGION"),
    ("JE", "JURONG EAST", "WEST REGION"),
    ("WD", "WOODLANDS", "NORTH REGION"),
    ("SK", "SENGKANG", "NORTH-EAST REGION"),
]
BUS = [(f"{i:05d}", AREAS[i % len(AREAS)][0] if i % 11 else None) for i in range(1010, 1040)]
TRAIN = [
    ("NS1/EW24", "JE"),
    ("EW2", "TP"),
    ("NS22", "OR"),
    ("CE1/DT16", "DT"),
    ("DT17", "DT"),
    ("NS9/TE2", "WD"),
    ("NE16/STC", "SK"),
    ("EW14/NS26", "DT"),
    ("TE11", None),
    ("CC1/NE6/NS24", "OR"),
]


def _facts(rng: random.Random, mode: str, nodes: list[tuple[str, str | None]]) -> tuple[dict, dict]:
    od: dict[str, pa.Table] = {}
    node: dict[str, pa.Table] = {}
    for ym in MONTHS:
        o = {k: [] for k in OD_SCHEMA.names}
        n = {k: [] for k in NODE_SCHEMA.names}
        for day in ("WEEKDAY", "WEEKENDS/HOLIDAY"):
            for hour in range(5, 24):
                for code, _ in nodes:
                    n["day_type"].append(day)
                    n["hour_sgt"].append(hour)
                    n["mode"].append(mode)
                    n["node_code"].append(code)
                    n["tap_in"].append(rng.randint(0, 900))
                    n["tap_out"].append(rng.randint(0, 900))
                for _ in range(len(nodes) * 2):
                    a, b = rng.sample(nodes, 2)
                    o["day_type"].append(day)
                    o["hour_sgt"].append(hour)
                    o["mode"].append(mode)
                    o["origin_code"].append(a[0])
                    o["destination_code"].append(b[0])
                    o["total_trips"].append(rng.randint(1, 500))
        # Collapse random duplicates so OD keys are unique (sum within the synthetic generator only).
        agg: dict[tuple, int] = {}
        for i in range(len(o["total_trips"])):
            key = (
                o["day_type"][i],
                o["hour_sgt"][i],
                o["mode"][i],
                o["origin_code"][i],
                o["destination_code"][i],
            )
            agg[key] = agg.get(key, 0) + o["total_trips"][i]
        cols = list(zip(*[(*k, v) for k, v in sorted(agg.items())], strict=True))
        od[ym] = pa.table(dict(zip(OD_SCHEMA.names, cols, strict=True)), schema=OD_SCHEMA)
        node[ym] = pa.table(n, schema=NODE_SCHEMA)
    return od, node


def build_fixture_release(root: Path, seed: int = 20261209) -> dict[str, Any]:
    rng = random.Random(seed)
    bus_od, bus_node = _facts(rng, "BUS", BUS)
    train_od, train_node = _facts(rng, "TRAIN", TRAIN)
    fact_od = {ym: pa.concat_tables([bus_od[ym], train_od[ym]]) for ym in MONTHS}
    fact_node = {ym: pa.concat_tables([bus_node[ym], train_node[ym]]) for ym in MONTHS}
    nodes = [("BUS", c, a) for c, a in BUS] + [("TRAIN", c, a) for c, a in TRAIN]
    dim_node = pa.table(
        {
            "mode": [m for m, _, _ in nodes],
            "node_code": [c for _, c, _ in nodes],
            "node_name": [f"MOCK {m} {c}" for m, c, _ in nodes],
            "area_id": [a for _, _, a in nodes],
            "lat": [None if a is None else 1.30 + i / 1000 for i, (_, _, a) in enumerate(nodes)],
            "lon": [None if a is None else 103.80 + i / 1000 for i, (_, _, a) in enumerate(nodes)],
            "mapping_status": ["unknown" if a is None else "mapped" for _, _, a in nodes],
            "cbd_demo": [None if a is None else a == "DT" for _, _, a in nodes],
        },
        schema=DIM_NODE_SCHEMA,
    )
    dim_area = pa.table(
        {
            "area_id": [a[0] for a in AREAS],
            "area_name": [a[1] for a in AREAS],
            "region_name": [a[2] for a in AREAS],
            "boundary_version": ["URA-MP2019"] * len(AREAS),
        },
        schema=DIM_AREA_SCHEMA,
    )
    dim_calendar = pa.table(
        {
            "year_month": [m for m in MONTHS for _ in range(2)],
            "day_type": ["WEEKDAY", "WEEKENDS/HOLIDAY"] * 2,
            "day_count": [22, 8, 22, 9],
            "calendar_version": ["MOCK"] * 4,
        },
        schema=DIM_CALENDAR_SCHEMA,
    )
    dim_alias = pa.table(
        {"alias": ["Mock Interchange"], "node_code": ["NS1/EW24"], "source": ["MOCK"]},
        schema=DIM_ALIAS_SCHEMA,
    )
    area_of = {(m, c): a for m, c, a in nodes}
    coverage: dict[str, dict[str, dict[str, float]]] = {}
    for mode, od in (("BUS", bus_od), ("TRAIN", train_od)):
        coverage[mode] = {}
        for ym, t in od.items():
            total = both = 0
            for o, d, n in zip(
                t["origin_code"].to_pylist(),
                t["destination_code"].to_pylist(),
                t["total_trips"].to_pylist(),
                strict=True,
            ):
                total += n
                both += n if area_of[(mode, o)] and area_of[(mode, d)] else 0
            coverage[mode][ym] = {
                "origin": both / total,
                "destination": both / total,
                "both": both / total,
                "total_trips": total,
            }
    tables = {
        "fact_od": {"partitioned": True, "parts": fact_od, "schema": OD_SCHEMA},
        "fact_node": {"partitioned": True, "parts": fact_node, "schema": NODE_SCHEMA},
        "dim_node": {"partitioned": False, "table": dim_node, "schema": DIM_NODE_SCHEMA},
        "dim_area": {"partitioned": False, "table": dim_area, "schema": DIM_AREA_SCHEMA},
        "dim_calendar": {"partitioned": False, "table": dim_calendar, "schema": DIM_CALENDAR_SCHEMA},
        "dim_station_alias": {"partitioned": False, "table": dim_alias, "schema": DIM_ALIAS_SCHEMA},
    }
    writer = LocalWriter(root)
    manifest = finalize_release(
        writer=writer,
        months=MONTHS,
        tables=tables,
        sources=[
            {"id": "MOCK_FIXTURE", "status": "synthetic", "sha256": str(seed), "url": None, "licence": None}
        ],
        qa_reports=[],
        coverage=coverage,
        glue=None,
        prefix="mockfixture",
        synthetic=True,
        label=FIXTURE_LABEL,
    )
    manifest["context"] = {
        "status": "MOCK_ACTIVE",
        "context_id": "MOCK_CONTEXT",
        "manifest_digest": manifest["corpus"]["digest"],
    }
    writer.put(f"releases/{manifest['release_id']}/manifest.json", json.dumps(manifest, indent=1).encode())
    schema = {
        name: [
            {
                "name": f.name,
                "type": {
                    "string": "string",
                    "int32": "int",
                    "int64": "bigint",
                    "double": "double",
                    "bool": "boolean",
                }[str(f.type)],
            }
            for f in t["schema"]
        ]
        + ([{"name": "year_month", "type": "string"}] if t["partitioned"] else [])
        for name, t in tables.items()
    }
    writer.put(
        f"releases/{manifest['release_id']}/MOCK_glue_schema.json",
        json.dumps(
            {
                "database": manifest["glue_database"],
                "tables": schema,
                "partition_keys": {n: ["year_month"] for n, t in tables.items() if t["partitioned"]},
            }
        ).encode(),
    )
    return manifest
