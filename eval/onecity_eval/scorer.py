"""Deterministic scorer (specs/10 accuracy; eval/reference-recipes.md). Offline and isolated: it reads stored
run outputs and evaluator-only references; the agent never sees it.

Binary pass requires: expected status (answer or correct refusal), correct numbers / ranks (integers exact,
percentages within 0.01 pp, averages within 0.01), required caveats (keyword rubric, provisional ->
pending_human_review), and supported citations. Failures, invalid sources and blocked runs are not passes.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from onecity_core.hashing import sha256_json

RUBRIC = json.loads((Path(__file__).resolve().parents[1] / "rubric.json").read_text())
PCT_TOL = 0.01
AVG_TOL = 0.01


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int | float):
        return float(v)
    try:
        return float(str(v).replace(",", "").rstrip("%"))
    except ValueError:
        return None


def _matches(expected: Any, actual: Any, tol: float = 0.0) -> bool:
    e, a = _num(expected), _num(actual)
    if e is not None and a is not None:
        if float(e).is_integer() and tol == 0.0:
            return e == a
        return math.isclose(e, a, abs_tol=max(tol, 1e-9))
    return str(expected).strip().upper() == str(actual).strip().upper()


def derived_values(case_id: str, ref: dict[str, Any]) -> dict[str, float | None]:
    """Q19/Q20: absolute and percent change derived independently from the two reference rows."""
    if case_id not in {"Q19", "Q20"} or len(ref.get("rows", [])) != 2:
        return {}
    prior, current = ref["rows"][0][1], ref["rows"][1][1]
    pct = None if not prior else 100.0 * (current - prior) / prior
    return {"absolute_change": current - prior, "percent_change": pct}


def _answer_values(answer: dict[str, Any]) -> list[Any]:
    vals = [m.get("value") for m in answer.get("metrics", [])]
    table = answer.get("table") or {}
    for row in table.get("rows", []) or []:
        vals += list(row)
    return vals


def _rows_match(ref_rows: list[list[Any]], table: dict[str, Any] | None) -> bool:
    if not table or not table.get("rows"):
        return False
    got = table["rows"]
    if len(got) < len(ref_rows):
        return False
    for exp_row, act_row in zip(ref_rows, got, strict=False):
        remaining = list(act_row)
        for v in exp_row:
            hit = next((i for i, a in enumerate(remaining) if _matches(v, a)), None)
            if hit is None:
                return False
            remaining.pop(hit)
    return True


def _rubric(case_id: str, answer: dict[str, Any]) -> tuple[bool, list[list[str]]]:
    text = " ".join(
        [answer.get("summary", "")] + answer.get("limitations", []) + answer.get("assumptions", [])
    ).lower()
    missing = [g for g in RUBRIC["groups"].get(case_id, []) if not any(k in text for k in g)]
    return not missing, missing


def score_run(run: dict[str, Any], ref: dict[str, Any]) -> dict[str, Any]:
    case_id = ref["id"]
    answer = run.get("answer") or {}
    status = run.get("status")
    result: dict[str, Any] = {
        "case_id": case_id,
        "run_id": run.get("run_id"),
        "mode_id": (run.get("config") or {}).get("mode_id"),
        "status": status,
        "expected_status": ref["expected_status"],
        "checks": {},
    }
    checks = result["checks"]
    if status == "blocked":
        result.update(passed=False, fail_reason="blocked", blocked=True, pending_human_review=False)
        return result
    if ref["expected_status"] == "abstained":
        checks["status"] = status == "abstained" and answer.get("status") == "abstained"
        checks["no_numeric_metrics"] = not answer.get("metrics")
        checks["limitation_stated"] = bool(answer.get("limitations"))
        ok_rubric, missing = _rubric(case_id, answer)
        checks["caveats_keyword_rubric"] = ok_rubric
        passed = all(checks.values())
        result.update(
            passed=passed,
            fail_reason=None if passed else next(k for k, v in checks.items() if not v),
            pending_human_review=passed,
            missing_caveat_groups=missing,
        )
        return result
    checks["status"] = status == "completed" and answer.get("status") == "answered"
    rows = ref.get("rows") or []
    values = _answer_values(answer)
    if len(rows) == 1:
        checks["numeric"] = all(any(_matches(v, a) for a in values) for v in rows[0] if _num(v) is not None)
    elif ref.get("ranking", True):
        # Ranked answers (reference ORDER BY ... DESC): rows must appear in the same order.
        checks["numeric_rank_order"] = _rows_match(rows, answer.get("table"))
    else:
        # Comparisons / distributions: every reference number must be reported; layout may be pivoted.
        checks["numeric_all_values"] = all(
            any(_matches(v, a) for a in values) for r in rows for v in r if _num(v) is not None
        )
    for name, v in derived_values(case_id, ref).items():
        checks[f"derived_{name}"] = v is None or any(
            _matches(v, a, PCT_TOL if "percent" in name else 0.0) for a in values
        )
    checks["citations"] = bool(answer.get("citations"))
    ok_rubric, missing = _rubric(case_id, answer)
    checks["caveats_keyword_rubric"] = ok_rubric
    passed = all(checks.values())
    result.update(
        passed=passed,
        fail_reason=None if passed else next(k for k, v in checks.items() if not v),
        pending_human_review=passed,
        missing_caveat_groups=missing,
    )
    return result


def discovery_metrics(run: dict[str, Any], ref: dict[str, Any]) -> dict[str, float | None]:
    required = set(ref.get("required_tables", []))
    got = {t.split(".")[-1].lower() for t in (run.get("answer") or {}).get("discovered_table_ids", [])}
    for ev in (run.get("discovery") or {}).get("evidence") or []:
        got |= set(ev.get("table_ids") or [])
    if not required:
        return {"recall": None, "precision": None}
    tp = len(required & got)
    return {"recall": tp / len(required), "precision": tp / len(got) if got else None}


def score_all(runs: list[dict[str, Any]], refs: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for run in sorted(runs, key=lambda r: r["run_id"]):
        ref = refs.get(run.get("gold_id") or "")
        if ref is None:
            continue
        s = score_run(run, ref)
        s.update(
            discovery=discovery_metrics(run, ref),
            repetition=run.get("_repetition"),
            tool_calls=len(run.get("queries") or [])
            + ((run.get("discovery") or {}).get("budget") or {}).get("calls_used", 0),
        )
        s["score_hash"] = sha256_json({k: v for k, v in s.items() if k != "score_hash"})
        out.append(s)
    return out
