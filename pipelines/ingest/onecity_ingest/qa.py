"""Raw -> canonical fact transformation with quality gates (specs/04 quality gates).

Gates: exact headers, UTF-8, requested month, enumerations, hours 0-23, non-negative integer counts, no
implicit null -> zero (nulls are quarantined), duplicate keys quarantined (identical) or abort (conflicting),
and exact reconciliation of totals before/after transformation excluding documented rejects.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

OD_HEADERS = [
    "YEAR_MONTH",
    "DAY_TYPE",
    "TIME_PER_HOUR",
    "PT_TYPE",
    "ORIGIN_PT_CODE",
    "DESTINATION_PT_CODE",
    "TOTAL_TRIPS",
]
NODE_HEADERS = [
    "YEAR_MONTH",
    "DAY_TYPE",
    "TIME_PER_HOUR",
    "PT_TYPE",
    "PT_CODE",
    "TOTAL_TAP_IN_VOLUME",
    "TOTAL_TAP_OUT_VOLUME",
]
DAY_TYPES = {
    "WEEKDAY": "WEEKDAY",
    "WEEKENDS/HOLIDAY": "WEEKENDS/HOLIDAY",
    "WEEKEND/HOLIDAY": "WEEKENDS/HOLIDAY",
    "WEEKENDS/HOLIDAYS": "WEEKENDS/HOLIDAY",
}
MODES = {"BUS": "BUS", "TRAIN": "TRAIN"}

OD_SCHEMA = pa.schema(
    [
        ("day_type", pa.string()),
        ("hour_sgt", pa.int32()),
        ("mode", pa.string()),
        ("origin_code", pa.string()),
        ("destination_code", pa.string()),
        ("total_trips", pa.int64()),
    ]
)
NODE_SCHEMA = pa.schema(
    [
        ("day_type", pa.string()),
        ("hour_sgt", pa.int32()),
        ("mode", pa.string()),
        ("node_code", pa.string()),
        ("tap_in", pa.int64()),
        ("tap_out", pa.int64()),
    ]
)


class QAError(RuntimeError):
    """Fatal QA failure: the release must not be frozen."""


@dataclass
class QAReport:
    source_id: str
    year_month: str
    raw_rows: int = 0
    curated_rows: int = 0
    rejects: dict[str, int] = field(default_factory=dict)
    reject_measure: dict[str, int] = field(default_factory=dict)
    raw_totals: dict[str, int] = field(default_factory=dict)
    curated_totals: dict[str, int] = field(default_factory=dict)
    distinct_keys: int = 0
    identical_duplicates: int = 0
    reconciled: bool = False

    def reject(self, reason: str, measures: dict[str, int] | None = None) -> None:
        self.rejects[reason] = self.rejects.get(reason, 0) + 1
        for k, v in (measures or {}).items():
            self.reject_measure[k] = self.reject_measure.get(k, 0) + v

    def to_json(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _decode(data: bytes, source_id: str) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise QAError(f"{source_id}: file is not valid UTF-8") from e


def _int(value: str) -> int | None:
    v = (value or "").strip()
    if v == "":
        return None
    if not v.lstrip("-").isdigit():
        raise ValueError(v)
    return int(v)


def _month(raw: str) -> str:
    v = raw.strip()
    if len(v) == 6 and v.isdigit():
        return f"{v[:4]}-{v[4:]}"
    return v


def transform_facts(
    data: bytes, *, source_id: str, kind: str, mode: str, year_month: str
) -> tuple[pa.Table, QAReport]:
    """kind: 'od' or 'node'. Returns the curated Arrow table (without the year_month partition column)."""
    text = _decode(data, source_id)
    reader = csv.reader(io.StringIO(text))
    headers = [h.strip().upper() for h in next(reader, [])]
    expected = OD_HEADERS if kind == "od" else NODE_HEADERS
    if headers != expected:
        raise QAError(f"{source_id}: unexpected headers {headers}; expected {expected}")
    measures = ["total_trips"] if kind == "od" else ["tap_in", "tap_out"]
    report = QAReport(
        source_id,
        year_month,
        raw_totals=dict.fromkeys(measures, 0),
        curated_totals=dict.fromkeys(measures, 0),
    )
    rows: dict[tuple, tuple] = {}
    for raw in reader:
        if not raw or all(not c.strip() for c in raw):
            continue
        report.raw_rows += 1
        if len(raw) != len(expected):
            report.reject("wrong_field_count")
            continue
        rec = dict(zip(expected, raw, strict=True))
        try:
            vals = (
                [_int(rec["TOTAL_TRIPS"])]
                if kind == "od"
                else [_int(rec["TOTAL_TAP_IN_VOLUME"]), _int(rec["TOTAL_TAP_OUT_VOLUME"])]
            )
        except ValueError:
            report.reject("non_integer_measure")
            continue
        meas = dict(zip(measures, vals, strict=True))
        for k, v in meas.items():
            if v is not None:
                report.raw_totals[k] += v
        known = {k: v for k, v in meas.items() if v is not None}
        if any(v is None for v in vals):
            report.reject("null_measure", known)  # never null -> zero
            continue
        if any(v < 0 for v in vals):
            report.reject("negative_measure", known)
            continue
        if _month(rec["YEAR_MONTH"]) != year_month:
            raise QAError(f"{source_id}: month {rec['YEAR_MONTH']} does not match requested {year_month}")
        day = DAY_TYPES.get(rec["DAY_TYPE"].strip().upper())
        pt = MODES.get(rec["PT_TYPE"].strip().upper())
        try:
            hour = int(rec["TIME_PER_HOUR"].strip())
        except ValueError:
            hour = -1
        if day is None:
            report.reject("bad_day_type", known)
            continue
        if pt != mode:
            report.reject("bad_mode", known)
            continue
        if not 0 <= hour <= 23:
            report.reject("bad_hour", known)
            continue
        codes = (
            (rec["ORIGIN_PT_CODE"].strip(), rec["DESTINATION_PT_CODE"].strip())
            if kind == "od"
            else (rec["PT_CODE"].strip(),)
        )
        if any(not c for c in codes):
            report.reject("empty_code", known)
            continue
        key = (day, hour, pt, *codes)
        value = tuple(vals)
        if key in rows:
            if rows[key] != value:
                raise QAError(f"{source_id}: conflicting duplicate key {key}")
            report.identical_duplicates += 1
            report.reject("identical_duplicate", known)
            continue
        rows[key] = value
    report.curated_rows = len(rows)
    report.distinct_keys = len(rows)
    cols: dict[str, list] = defaultdict(list)
    for key, value in rows.items():
        cols["day_type"].append(key[0])
        cols["hour_sgt"].append(key[1])
        cols["mode"].append(key[2])
        if kind == "od":
            cols["origin_code"].append(key[3])
            cols["destination_code"].append(key[4])
            cols["total_trips"].append(value[0])
        else:
            cols["node_code"].append(key[3])
            cols["tap_in"].append(value[0])
            cols["tap_out"].append(value[1])
    schema = OD_SCHEMA if kind == "od" else NODE_SCHEMA
    table = pa.table({f.name: pa.array(cols[f.name], type=f.type) for f in schema}, schema=schema)
    for m in measures:
        report.curated_totals[m] = int(pc.sum(table[m]).as_py() or 0)
        if report.curated_totals[m] + report.reject_measure.get(m, 0) != report.raw_totals[m]:
            raise QAError(
                f"{source_id}: reconciliation failed for {m}: raw {report.raw_totals[m]} != curated "
                f"{report.curated_totals[m]} + rejects {report.reject_measure.get(m, 0)}"
            )
    report.reconciled = True
    return table, report


def check_no_fanout(fact_keys: list[tuple[str, str]], dim_keys: list[tuple[str, str]]) -> None:
    """Join cardinality: each (mode, code) in the dimension must be unique, so fact joins cannot fan out."""
    seen: set[tuple[str, str]] = set()
    for k in dim_keys:
        if k in seen:
            raise QAError(f"dim_node key {k} is not unique; joins would fan out")
        seen.add(k)
    missing = {k for k in fact_keys if k not in seen}
    if missing:
        raise QAError(
            f"{len(missing)} fact node codes have no dim_node row (must exist, mapping may be unknown)"
        )
