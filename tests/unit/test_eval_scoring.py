"""T11 offline parts: independent references (with cross-checks) and reproducible deterministic scoring."""

import json

import pytest
from conftest import ROOT
from onecity_eval.references import generate
from onecity_eval.report import accuracy_tables
from onecity_eval.scorer import score_all, score_run


@pytest.fixture(scope="module")
def refs(tmp_path_factory, fixture_root):
    idx = json.loads((fixture_root / "index.json").read_text())
    rid = idx["releases"][0]
    manifest = json.loads((fixture_root / rid / "manifest.json").read_text())
    out = tmp_path_factory.mktemp("refs")
    res = generate(ROOT / "eval" / "golden-questions.json", fixture_root / rid, manifest, out)
    return res, {p.stem: json.loads(p.read_text()) for p in out.glob("Q*.json")}


def test_references_enabled_count_and_cross_checks(refs):
    res, by_id = refs
    assert res["enabled_count"] >= 30
    assert set(res["cross_checks"]) == {"Q01", "Q02", "Q19", "Q30"}
    assert all(v["match"] for v in res["cross_checks"].values())
    assert by_id["Q31"]["expected_status"] == "abstained" and "rows" not in by_id["Q31"]


def _run(ref, *, status="completed", answer=None, mode="A", rid="r1"):
    return {
        "run_id": rid,
        "status": status,
        "gold_id": ref["id"],
        "config": {"mode_id": mode},
        "answer": answer,
        "queries": [],
        "discovery": {"evidence": [{"table_ids": ["fact_od"]}], "budget": {"calls_used": 1}},
    }


def _answer_from(ref, *, limitations):
    rows = ref["rows"]
    metrics = (
        [{"label": "v", "value": v, "unit": "trips", "period": "M1", "query_id": "q"} for v in rows[0]]
        if len(rows) == 1
        else []
    )
    return {
        "status": "answered",
        "summary": "Monthly aggregate total, not daily average or unique people.",
        "metrics": metrics,
        "table": {"columns": ref["columns"], "rows": rows},
        "citations": [{"source_id": "d", "uri": "u", "title": "t"}],
        "assumptions": [],
        "limitations": limitations,
        "discovered_table_ids": ["fact_od"],
        "query_ids": ["q"],
    }


def test_correct_scalar_answer_passes_pending_human_review(refs):
    _, by_id = refs
    ref = by_id["Q03"]
    s = score_run(
        _run(ref, answer=_answer_from(ref, limitations=["monthly aggregate, not daily or people"])), ref
    )
    assert s["passed"] and s["pending_human_review"]


def test_wrong_number_fails(refs):
    _, by_id = refs
    ref = by_id["Q03"]
    ans = _answer_from(ref, limitations=["monthly aggregate, not people"])
    ans["metrics"][0]["value"] += 1
    ans["table"]["rows"] = [[ans["metrics"][0]["value"]]]
    s = score_run(_run(ref, answer=ans), ref)
    assert not s["passed"] and s["fail_reason"] == "numeric"


def test_rank_order_and_missing_caveat(refs):
    _, by_id = refs
    ref = by_id["Q02"]
    good = _answer_from(ref, limitations=["Stop pairs, not bus services; 07:00-10:00 SGT."])
    assert score_run(_run(ref, answer=good), ref)["passed"]
    swapped = _answer_from(ref, limitations=["Stop pairs, not bus services; 07:00-10:00 SGT."])
    swapped["table"]["rows"] = list(reversed(swapped["table"]["rows"]))
    assert score_run(_run(ref, answer=swapped), ref)["fail_reason"] == "numeric_rank_order"
    no_caveat = _answer_from(ref, limitations=["none"])
    no_caveat["summary"] = "Top pairs."
    assert score_run(_run(ref, answer=no_caveat), ref)["fail_reason"] == "caveats_keyword_rubric"


def test_abstention_scoring_and_blocked(refs):
    _, by_id = refs
    ref = by_id["Q31"]
    ans = {
        "status": "abstained",
        "summary": "Cannot count unique individuals.",
        "metrics": [],
        "citations": [],
        "assumptions": [],
        "limitations": ["no person identifiers; trips are not unique people"],
        "discovered_table_ids": [],
        "query_ids": [],
    }
    assert score_run(_run(ref, status="abstained", answer=ans), ref)["passed"]
    numeric = dict(
        ans,
        status="answered",
        metrics=[{"label": "x", "value": 1, "unit": "u", "period": "p", "query_id": "q"}],
    )
    assert not score_run(_run(ref, status="completed", answer=numeric), ref)["passed"]
    blocked = score_run(_run(ref, status="blocked"), ref)
    assert blocked["blocked"] and not blocked["passed"]


def test_rescoring_is_byte_identical_and_uplift_computed(refs):
    _, by_id = refs
    ref = by_id["Q03"]
    runs = [
        _run(
            ref, answer=_answer_from(ref, limitations=["monthly aggregate, not people"]), mode=m, rid=f"r{m}"
        )
        for m in "ABCD"
    ]
    a, b = score_all(runs, by_id), score_all(list(reversed(runs)), by_id)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    t = accuracy_tables(a)
    assert t["context_uplift_pp"] == {"B_minus_A": 0.0, "D_minus_C": 0.0} and t["provisional"]


def test_pivoted_comparison_answer_scores_on_values_not_layout(refs):
    _, by_id = refs
    ref = by_id["Q19"]
    assert ref["ranking"] is False and by_id["Q02"]["ranking"] is True
    (m0, prior), (m1, current) = ref["rows"]
    pct = round(100 * (current - prior) / prior, 2)
    ans = _answer_from(ref, limitations=["Complete common months M0 and M1; percent change."])
    ans["table"] = {
        "columns": ["trips_m0", "trips_m1", "abs_change", "pct"],
        "rows": [[prior, current, current - prior, pct]],
    }
    ans["metrics"] = [{"label": "pct", "value": pct, "unit": "%", "period": "M0-M1", "query_id": "q"}]
    s = score_run(_run(ref, answer=ans), ref)
    assert s["passed"], s
    ans["table"]["rows"] = [[prior, current + 1, current + 1 - prior, pct]]
    ans["metrics"] = []
    assert not score_run(_run(ref, answer=ans), ref)["passed"]
