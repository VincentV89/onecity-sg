"""Node -> URA MP2019 planning area mapping (specs/04).

* CRS: the data.gov.sg GeoJSON is WGS84 lon/lat (verified at preflight: coordinates ~103.6-104.1 E, 1.2-1.5 N).
* Boundary tie rule: a point strictly inside exactly one polygon is `mapped`; a point on a boundary or covered
  by several polygons is `ambiguous` and left unknown unless a reviewed mapping row exists.
* Train stations: area derived from LTA MRT station exit points; all exits must fall in one planning area,
  otherwise `ambiguous`. Exit points are not entrances and not walking distances.
* CBD demo = `area_name == 'DOWNTOWN CORE'` exactly as labelled in the source.
"""

from __future__ import annotations

import csv
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shapely.geometry import Point, shape
from shapely.strtree import STRtree

CBD_AREA_NAME = "DOWNTOWN CORE"
BOUNDARY_VERSION = "URA-MP2019"
SG_BBOX = (103.55, 1.15, 104.15, 1.50)
REVIEWS_CSV = Path(__file__).resolve().parent / "mappings" / "station_area_reviews.csv"


@dataclass(frozen=True)
class Area:
    area_id: str
    area_name: str
    region_name: str


def _prop(props: dict[str, Any], key: str) -> str | None:
    if key in props and props[key] is not None:
        return str(props[key]).strip()
    desc = props.get("Description") or ""
    m = re.search(rf"<th>{key}</th>\s*<td>([^<]*)</td>", desc)
    return m.group(1).strip() if m else None


class AreaIndex:
    def __init__(self, geojson: dict[str, Any]):
        self.areas: list[Area] = []
        geoms = []
        for f in geojson["features"]:
            p = f["properties"]
            name = _prop(p, "PLN_AREA_N")
            code = _prop(p, "PLN_AREA_C")
            region = _prop(p, "REGION_N") or ""
            if not name or not code:
                raise ValueError("planning area feature without PLN_AREA_N/PLN_AREA_C")
            geom = shape(f["geometry"])
            minx, miny, maxx, maxy = geom.bounds
            if not (SG_BBOX[0] <= minx and maxx <= SG_BBOX[2] and SG_BBOX[1] <= miny and maxy <= SG_BBOX[3]):
                raise ValueError(f"area {name} is outside the WGS84 Singapore bounding box; CRS not WGS84?")
            self.areas.append(Area(code, name.upper(), region.upper()))
            geoms.append(geom)
        self._geoms = geoms
        self._tree = STRtree(geoms)
        names = {a.area_name for a in self.areas}
        if CBD_AREA_NAME not in names:
            raise ValueError(f"source has no planning area labelled {CBD_AREA_NAME!r}")

    @property
    def cbd_area_id(self) -> str:
        return next(a.area_id for a in self.areas if a.area_name == CBD_AREA_NAME)

    def locate(self, lon: float, lat: float) -> tuple[str, Area | None]:
        if not (math.isfinite(lon) and math.isfinite(lat)):
            return "unknown", None
        pt = Point(lon, lat)
        covering = [i for i in self._tree.query(pt) if self._geoms[i].covers(pt)]
        if len(covering) == 1 and self._geoms[covering[0]].contains(pt):
            return "mapped", self.areas[covering[0]]
        if covering:
            return "ambiguous", None
        return "unknown", None


def _station_key(name: str) -> str:
    n = re.sub(r"\s+", " ", name.upper()).strip()
    n = re.sub(r"\b(MRT|LRT)\b", "", n)
    n = re.sub(r"\bSTATION\b", "", n)
    return re.sub(r"\s+", " ", n).strip()


def load_reviews(path: Path = REVIEWS_CSV) -> dict[tuple[str, str], dict[str, str]]:
    if not path.is_file():
        return {}
    with path.open() as f:
        return {(r["mode"], r["node_code"]): r for r in csv.DictReader(f) if r.get("node_code")}


def map_bus_stops(bus_stops: list[dict[str, Any]], areas: AreaIndex) -> dict[str, dict[str, Any]]:
    out = {}
    for s in bus_stops:
        code = str(s.get("BusStopCode", "")).strip()
        try:
            lat, lon = float(s.get("Latitude")), float(s.get("Longitude"))
        except (TypeError, ValueError):
            lat = lon = float("nan")
        status, area = areas.locate(lon, lat)
        finite = math.isfinite(lat) and math.isfinite(lon) and not (lat == 0 and lon == 0)
        out[code] = {
            "node_name": str(s.get("Description", "")).strip(),
            "lat": lat if finite else None,
            "lon": lon if finite else None,
            "mapping_status": status if finite else "unknown",
            "area_id": area.area_id if area else None,
        }
    return out


def map_train_stations(
    station_codes: list[dict[str, str]], exits_geojson: dict[str, Any], areas: AreaIndex
) -> dict[str, dict[str, Any]]:
    """station_codes rows: {'stn_code': 'NS1', 'mrt_station_english': 'Jurong East'}."""
    exits: dict[str, list[tuple[float, float]]] = {}
    for f in exits_geojson["features"]:
        name = _prop(f["properties"], "STATION_NA")
        if not name or f["geometry"]["type"] != "Point":
            continue
        lon, lat = f["geometry"]["coordinates"][:2]
        exits.setdefault(_station_key(name), []).append((float(lon), float(lat)))
    out = {}
    for row in station_codes:
        code = row["stn_code"].strip().upper()
        name = row["mrt_station_english"].strip()
        pts = exits.get(_station_key(name), [])
        located = [areas.locate(lon, lat) for lon, lat in pts]
        mapped = {a.area_id for s, a in located if s == "mapped" and a}
        if not pts:
            status, area_id = "unknown", None
        elif len(mapped) == 1 and all(s == "mapped" for s, _ in located):
            status, area_id = "mapped", next(iter(mapped))
        else:
            status, area_id = "ambiguous", None
        lat = sum(p[1] for p in pts) / len(pts) if pts else None
        lon = sum(p[0] for p in pts) / len(pts) if pts else None
        out[code] = {
            "node_name": name,
            "lat": lat,
            "lon": lon,
            "mapping_status": status,
            "area_id": area_id,
            "exit_count": len(pts),
        }
    return out


def resolve_train_code(code: str, stations: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Composite interchange codes (e.g. 'NS1/EW24') stay one node; components must agree on the area."""
    parts = [p.strip().upper() for p in code.split("/") if p.strip()]
    found = [stations[p] for p in parts if p in stations]
    if not found or len(found) != len(parts):
        return {
            "node_name": " / ".join(f["node_name"] for f in found) or code,
            "lat": None,
            "lon": None,
            "mapping_status": "unknown",
            "area_id": None,
        }
    names = sorted({f["node_name"] for f in found})
    areas_found = {f["area_id"] for f in found}
    statuses = {f["mapping_status"] for f in found}
    base = found[0]
    if statuses == {"mapped"} and len(areas_found) == 1:
        return {**base, "node_name": " / ".join(names)}
    return {**base, "node_name": " / ".join(names), "mapping_status": "ambiguous", "area_id": None}


def apply_reviews(mode: str, code: str, rec: dict[str, Any], reviews: dict) -> dict[str, Any]:
    r = reviews.get((mode, code))
    if r and rec["mapping_status"] in {"ambiguous", "unknown"}:
        return {**rec, "mapping_status": "reviewed", "area_id": r["area_id"]}
    return rec


def load_station_codes_xls(path: Path) -> list[dict[str, str]]:
    import xlrd

    book = xlrd.open_workbook(str(path))
    sheet = book.sheet_by_index(0)
    header = [str(c).strip().lower() for c in sheet.row_values(0)]
    rows = []
    for i in range(1, sheet.nrows):
        rec = dict(zip(header, (str(v).strip() for v in sheet.row_values(i)), strict=False))
        if rec.get("stn_code"):
            rows.append(rec)
    return rows


def load_geojson(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())
