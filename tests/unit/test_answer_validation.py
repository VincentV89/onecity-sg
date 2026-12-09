"""T10: numeric claims must match query rows; citations must resolve; abstentions carry no numbers."""

from onecity_worker.agent.validation import validate_answer, value_in_rows

ROWS = {"q1": [["BUS", 45698], ["TRAIN", 12.345]]}


def base(**kw):
    a = {
        "status": "answered",
        "summary": "s",
        "metrics": [{"label": "bus", "value": 45698, "unit": "trips", "period": "2026-10", "query_id": "q1"}],
        "citations": [{"source_id": "doc1", "uri": "u", "title": "t"}],
        "assumptions": [],
        "limitations": ["l"],
        "discovered_table_ids": ["fact_od"],
        "query_ids": ["q1"],
    }
    a.update(kw)
    return a


def check(a):
    return validate_answer(a, query_rows=ROWS, evidence_ids={"doc1"}, known_tables={"fact_od"})


def test_valid_answer_passes():
    ans, errs = check(base())
    assert ans is not None and errs == []


def test_fabricated_metric_rejected():
    _, errs = check(
        base(metrics=[{"label": "x", "value": 45699, "unit": "trips", "period": "p", "query_id": "q1"}])
    )
    assert any("not present" in e for e in errs)


def test_unknown_query_and_citation_rejected():
    _, errs = check(
        base(
            metrics=[{"label": "x", "value": 1, "unit": "u", "period": "p", "query_id": "q9"}],
            citations=[{"source_id": "nope", "uri": "u", "title": "t"}],
        )
    )
    assert any("unknown" in e for e in errs) and any("not returned by discovery" in e for e in errs)


def test_abstention_with_numbers_rejected_and_without_limitation_rejected():
    _, errs = check(base(status="abstained"))
    assert any("must not include numeric metrics" in e for e in errs)
    _, errs = check(base(status="abstained", metrics=[], limitations=[]))
    assert any("limitation" in e for e in errs)


def test_display_rounding_of_decimal_cell_allowed():
    assert value_in_rows(12.35, ROWS["q1"]) and value_in_rows(12.345, ROWS["q1"])
    assert not value_in_rows(12.4, ROWS["q1"])


def test_table_cells_must_come_from_rows():
    _, errs = check(base(table={"columns": ["m", "t"], "rows": [["BUS", 99]], "query_id": "q1"}))
    assert any("table cell" in e for e in errs)


def test_schema_violation_reported():
    ans, errs = check({"status": "answered"})
    assert ans is None and errs
