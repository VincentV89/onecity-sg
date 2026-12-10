"""Shared corpus parity, deterministic BM25, chunking bounds and gold-leakage scan (T06 offline part)."""

import json

from conftest import ROOT
from onecity_ingest.corpus import (
    CORPUS_WHITELIST,
    build_baseline_index,
    corpus_digest,
    leakage_scan,
    render_corpus,
)
from onecity_worker.discovery.base import DiscoveryBudget, SchemaCatalog
from onecity_worker.discovery.baseline import BaselineDiscoveryAdapter
from onecity_worker.discovery.corpus import index_digest
from onecity_worker.discovery.text import CHUNK_TOKENS, OVERLAP_TOKENS, chunk_document, count_tokens
from onecity_worker.instrumentation import PathCounters

FACTS = {
    "release_id": "r1",
    "glue_database": "onecity_r1",
    "months_list": "2026-09, 2026-10",
    "M1": "2026-10",
    "M0": "2026-09",
    "dataset_hash": "abc",
    "coverage_table": "|x|",
    "optional_note": "",
    "source_rows": "",
    "disabled_note": "none",
}


def docs():
    return render_corpus(FACTS, "s3://bucket/releases/r1/docs")


def test_corpus_whitelist_and_no_placeholders():
    d = docs()
    assert [x.filename for x in d] == list(CORPUS_WHITELIST)
    assert all("{{" not in x.text for x in d)


def test_no_gold_leakage_in_corpus():
    assert leakage_scan(docs(), ROOT / "eval" / "golden-questions.json") == []


def test_leakage_scan_detects_injected_gold_text():
    d = docs()
    gold = json.loads((ROOT / "eval" / "golden-questions.json").read_text())["cases"][1]
    poisoned = [d[0].__class__(**{**d[0].__dict__, "text": d[0].text + gold["reference_sql"]})] + d[1:]
    assert leakage_scan(poisoned, ROOT / "eval" / "golden-questions.json")


def test_index_digest_is_deterministic_and_bound_to_corpus():
    a, b = build_baseline_index(docs()), build_baseline_index(docs())
    assert a["digest"] == b["digest"] == index_digest(a)
    assert a["corpus_digest"] == corpus_digest(docs())


def test_chunks_respect_token_window_and_overlap():
    text = " ".join(f"word{i}" for i in range(3000))
    chunks = chunk_document("d", "t", "u", text)
    assert all(c.tokens <= CHUNK_TOKENS for c in chunks)
    assert all(c.tokens >= 400 for c in chunks[:-1])
    first_tail = chunks[0].text.split()[-20:]
    assert first_tail[-1] in chunks[1].text.split()[:OVERLAP_TOKENS]
    assert count_tokens("a, b") == 3


def _adapter():
    schema = SchemaCatalog(
        "onecity_r1",
        {
            "fact_od": [{"name": "total_trips", "type": "bigint"}, {"name": "origin_code", "type": "string"}],
            "dim_area": [{"name": "area_name", "type": "string"}],
        },
    )
    return BaselineDiscoveryAdapter(
        schema, DiscoveryBudget(4, 8, 6000), build_baseline_index(docs()), PathCounters("v3", "dk")
    )


def test_bm25_ranking_is_identical_across_runs_and_budgeted():
    a, b = _adapter(), _adapter()
    q = "planning area of the origin node and downtown core trips"
    ra, rb = a.discover(q), b.discover(q)
    assert [r.source_id for r in ra] == [r.source_id for r in rb]
    assert len(ra) <= 8 and sum(r.tokens for r in ra) <= 6000
    for _ in range(3):
        a.discover(q)
    try:
        a.discover(q)
        raise AssertionError("5th discovery call must fail")
    except Exception as e:
        assert "budget" in str(e)


def test_baseline_never_touches_context():
    a = _adapter()
    a.discover("trips")
    assert not any(k.startswith("context") for k in a._counters.snapshot())
