"""Structured answer validation (specs/07): numbers must come from returned SQL rows, citations must resolve
to retrieved evidence, abstentions carry no numeric metrics."""

from __future__ import annotations

import math
from typing import Any

from onecity_contracts.models import Answer
from pydantic import ValidationError


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int | float):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.replace(",", ""))
        except ValueError:
            return None
    return None


def value_in_rows(value: Any, rows: list[list[Any]]) -> bool:
    """Exact match for integers / strings; for decimals allow display rounding of a returned cell."""
    target = _num(value)
    for row in rows:
        for cell in row:
            if cell == value or (isinstance(cell, str) and isinstance(value, str) and cell == value):
                return True
            c = _num(cell)
            if target is None or c is None:
                continue
            if c == target:
                return True
            if not float(target).is_integer() or not float(c).is_integer():
                decimals = max(0, len(repr(target).split(".")[-1])) if "." in repr(target) else 0
                if math.isclose(round(c, decimals), target, rel_tol=0, abs_tol=10 ** -(decimals + 3)):
                    return True
    return False


def validate_answer(
    raw: dict[str, Any],
    *,
    query_rows: dict[str, list[list[Any]]],
    evidence_ids: set[str],
    known_tables: set[str],
) -> tuple[Answer | None, list[str]]:
    try:
        answer = Answer.model_validate(raw)
    except ValidationError as e:
        return None, [f"schema: {err['loc']} {err['msg']}" for err in e.errors()[:10]]
    errors: list[str] = []
    for m in answer.metrics:
        if m.query_id not in query_rows:
            errors.append(f"metric '{m.label}' references unknown or failed query {m.query_id}")
        elif m.value is not None and not value_in_rows(m.value, query_rows[m.query_id]):
            errors.append(f"metric '{m.label}' value {m.value!r} is not present in rows of {m.query_id}")
    for c in answer.citations:
        if c.source_id not in evidence_ids:
            errors.append(f"citation {c.source_id} was not returned by discovery")
        if c.query_id and c.query_id not in query_rows:
            errors.append(f"citation query {c.query_id} unknown")
    for qid in answer.query_ids:
        if qid not in query_rows:
            errors.append(f"query_ids lists unknown query {qid}")
    if answer.table and answer.table.rows:
        qid = answer.table.query_id or (answer.query_ids[-1] if answer.query_ids else None)
        rows = query_rows.get(qid or "", [])
        for row in answer.table.rows[:200]:
            for cell in row:
                if _num(cell) is not None and not value_in_rows(cell, rows):
                    errors.append(f"table cell {cell!r} not present in rows of {qid}")
                    break
    unknown_tables = {t.split(".")[-1].lower() for t in answer.discovered_table_ids} - known_tables
    if unknown_tables:
        errors.append(f"discovered_table_ids not seen in discovery/schema: {sorted(unknown_tables)}")
    if answer.status == "abstained":
        if answer.metrics:
            errors.append("an abstention must not include numeric metrics")
        if not answer.limitations:
            errors.append("an abstention must state the limitation (grain or coverage reason)")
    if answer.status == "answered":
        if not answer.query_ids and answer.metrics:
            errors.append("answered metrics require query evidence")
        if not answer.citations:
            errors.append("answered results require at least one citation")
    return (answer if not errors else None), errors
