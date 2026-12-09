"""Result canonicalization and equality hashing (specs/06): BIGINT as decimal string when unsafe for JS,
nulls preserved, decimals compared with tolerance, rows compared in their documented sort order."""

from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from typing import Any

from onecity_core.hashing import sha256_json

JS_SAFE = 2**53 - 1
INT_TYPES = {"tinyint", "smallint", "integer", "int", "bigint", "hugeint", "ubigint", "uinteger", "long"}
FLOAT_TYPES = {"double", "float", "real"}
BOOL_TYPES = {"boolean", "bool"}


def _base_type(t: str) -> str:
    return (t or "varchar").lower().split("(")[0].strip()


def convert_cell(raw: str | None, col_type: str) -> Any:
    if raw is None:
        return None
    t = _base_type(col_type)
    if t in INT_TYPES:
        v = int(Decimal(raw))
        return v if abs(v) <= JS_SAFE else str(v)
    if t in FLOAT_TYPES:
        return float(raw)
    if t == "decimal":
        try:
            d = Decimal(raw)
        except InvalidOperation:
            return raw
        return int(d) if d == d.to_integral_value() and abs(d) <= JS_SAFE else float(d)
    if t in BOOL_TYPES:
        return raw.strip().lower() == "true"
    return raw


def normalize_value(v: Any, decimals: int = 6) -> Any:
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return str(v)
        r = round(v, decimals)
        return int(r) if r == int(r) and abs(r) <= JS_SAFE else r
    if isinstance(v, Decimal):
        return normalize_value(float(v), decimals)
    if isinstance(v, str):
        return v  # never coerce strings: bus stop codes keep leading zeros
    return str(v)


def result_hash(columns: list[str], rows: list[list[Any]], decimals: int = 6) -> str:
    """Hash of normalized rows in returned order (workloads specify a stable ORDER BY)."""
    norm = [[normalize_value(c, decimals) for c in r] for r in rows]
    return sha256_json({"columns": [c.lower() for c in columns], "rows": norm})
