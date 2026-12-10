"""Ingest quality gates, reconciliation, geo tie rule and composite codes (T05 offline part)."""

import pytest
from onecity_ingest import geo
from onecity_ingest.qa import QAError, check_no_fanout, transform_facts
from onecity_ingest.release import disabled_cases
from onecity_ingest.sources import safe_url

HDR = "YEAR_MONTH,DAY_TYPE,TIME_PER_HOUR,PT_TYPE,ORIGIN_PT_CODE,DESTINATION_PT_CODE,TOTAL_TRIPS\n"


def od(rows):
    return (HDR + "".join(r + "\n" for r in rows)).encode()


def test_clean_file_reconciles_and_keeps_leading_zeros():
    t, rep = transform_facts(
        od(["2026-10,WEEKDAY,7,BUS,01012,01013,5", "2026-10,WEEKENDS/HOLIDAY,8,BUS,01012,01019,7"]),
        source_id="lta_bus_od",
        kind="od",
        mode="BUS",
        year_month="2026-10",
    )
    assert rep.reconciled and rep.raw_totals == rep.curated_totals == {"total_trips": 12}
    assert t["origin_code"].to_pylist()[0] == "01012"


def test_nulls_quarantined_not_zeroed_and_reconciled_with_rejects():
    t, rep = transform_facts(
        od(
            [
                "2026-10,WEEKDAY,7,BUS,01012,01013,5",
                "2026-10,WEEKDAY,8,BUS,01012,01013,",
                "2026-10,WEEKDAY,25,BUS,01012,01013,3",
                "2026-10,WEEKDAY,9,BUS,01012,01013,-1",
            ]
        ),
        source_id="s",
        kind="od",
        mode="BUS",
        year_month="2026-10",
    )
    assert t.num_rows == 1 and rep.rejects == {"null_measure": 1, "bad_hour": 1, "negative_measure": 1}
    assert (
        rep.raw_totals["total_trips"]
        == 5 + 3 - 1
        == rep.curated_totals["total_trips"] + rep.reject_measure["total_trips"]
    )


def test_identical_duplicate_quarantined_conflicting_duplicate_aborts():
    _, rep = transform_facts(
        od(["2026-10,WEEKDAY,7,BUS,1,2,5", "2026-10,WEEKDAY,7,BUS,1,2,5"]),
        source_id="s",
        kind="od",
        mode="BUS",
        year_month="2026-10",
    )
    assert rep.identical_duplicates == 1
    with pytest.raises(QAError, match="conflicting duplicate"):
        transform_facts(
            od(["2026-10,WEEKDAY,7,BUS,1,2,5", "2026-10,WEEKDAY,7,BUS,1,2,6"]),
            source_id="s",
            kind="od",
            mode="BUS",
            year_month="2026-10",
        )


def test_header_month_and_encoding_gates():
    with pytest.raises(QAError, match="headers"):
        transform_facts(b"A,B\n1,2\n", source_id="s", kind="od", mode="BUS", year_month="2026-10")
    with pytest.raises(QAError, match="does not match"):
        transform_facts(
            od(["2026-09,WEEKDAY,7,BUS,1,2,5"]), source_id="s", kind="od", mode="BUS", year_month="2026-10"
        )
    with pytest.raises(QAError, match="UTF-8"):
        transform_facts(
            HDR.encode() + b"\xff\xfe", source_id="s", kind="od", mode="BUS", year_month="2026-10"
        )


def test_composite_interchange_code_kept_as_one_row():
    t, _ = transform_facts(
        od(["2026-10,WEEKDAY,7,TRAIN,NS1/EW24,NE6/NS24/CC1,40"]),
        source_id="s",
        kind="od",
        mode="TRAIN",
        year_month="2026-10",
    )
    assert t.num_rows == 1 and t["origin_code"][0].as_py() == "NS1/EW24"


def test_no_fanout_gate():
    check_no_fanout([("BUS", "1")], [("BUS", "1")])
    with pytest.raises(QAError):
        check_no_fanout([("BUS", "1")], [("BUS", "1"), ("BUS", "1")])
    with pytest.raises(QAError):
        check_no_fanout([("BUS", "2")], [("BUS", "1")])


SQUARES = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"PLN_AREA_N": "DOWNTOWN CORE", "PLN_AREA_C": "DT", "REGION_N": "CENTRAL"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [[103.80, 1.30], [103.85, 1.30], [103.85, 1.35], [103.80, 1.35], [103.80, 1.30]]
                ],
            },
        },
        {
            "type": "Feature",
            "properties": {"PLN_AREA_N": "ORCHARD", "PLN_AREA_C": "OR", "REGION_N": "CENTRAL"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [[103.85, 1.30], [103.90, 1.30], [103.90, 1.35], [103.85, 1.35], [103.85, 1.30]]
                ],
            },
        },
    ],
}


def test_point_in_polygon_and_boundary_tie_rule():
    idx = geo.AreaIndex(SQUARES)
    assert idx.cbd_area_id == "DT"
    assert idx.locate(103.82, 1.32)[0] == "mapped"
    assert idx.locate(103.85, 1.32) == ("ambiguous", None)  # on the shared boundary
    assert idx.locate(104.0, 1.32) == ("unknown", None)
    assert idx.locate(float("nan"), 1.3) == ("unknown", None)


def test_station_mapping_requires_all_exits_in_one_area_and_composites_agree():
    idx = geo.AreaIndex(SQUARES)
    exits = {
        "features": [
            {
                "properties": {"STATION_NA": "ALPHA MRT STATION"},
                "geometry": {"type": "Point", "coordinates": [103.81, 1.31]},
            },
            {
                "properties": {"STATION_NA": "ALPHA MRT STATION"},
                "geometry": {"type": "Point", "coordinates": [103.82, 1.31]},
            },
            {
                "properties": {"STATION_NA": "BETA MRT STATION"},
                "geometry": {"type": "Point", "coordinates": [103.84, 1.31]},
            },
            {
                "properties": {"STATION_NA": "BETA MRT STATION"},
                "geometry": {"type": "Point", "coordinates": [103.86, 1.31]},
            },
        ]
    }
    st = geo.map_train_stations(
        [
            {"stn_code": "AA1", "mrt_station_english": "Alpha"},
            {"stn_code": "BB1", "mrt_station_english": "Beta"},
            {"stn_code": "CC1", "mrt_station_english": "Alpha"},
        ],
        exits,
        idx,
    )
    assert st["AA1"]["mapping_status"] == "mapped" and st["AA1"]["area_id"] == "DT"
    assert st["BB1"]["mapping_status"] == "ambiguous" and st["BB1"]["area_id"] is None
    assert geo.resolve_train_code("AA1/CC1", st)["area_id"] == "DT"
    assert geo.resolve_train_code("AA1/BB1", st)["mapping_status"] == "ambiguous"
    assert geo.resolve_train_code("ZZ9", st)["mapping_status"] == "unknown"
    reviewed = geo.apply_reviews("TRAIN", "BB1", st["BB1"], {("TRAIN", "BB1"): {"area_id": "OR"}})
    assert reviewed["mapping_status"] == "reviewed" and reviewed["area_id"] == "OR"


def test_cbd_label_must_exist_in_source():
    bad = {"features": [dict(SQUARES["features"][1])]}
    with pytest.raises(ValueError, match="DOWNTOWN CORE"):
        geo.AreaIndex(bad)


def test_coverage_gate_disables_geo_cases_and_workload():
    cov = {"TRAIN": {"2026-10": {"both": 0.95}}, "BUS": {"2026-10": {"both": 0.99}}}
    ids = {d["id"] for d in disabled_cases(cov, "2026-10")}
    assert ids == {"Q01", "Q27", "Q28", "P03"}
    assert (
        disabled_cases({"TRAIN": {"2026-10": {"both": 0.99}}, "BUS": {"2026-10": {"both": 0.99}}}, "2026-10")
        == []
    )


def test_signed_url_never_recorded():
    assert (
        safe_url("https://x.s3.amazonaws.com/a/b.zip?X-Amz-Signature=abc&X-Amz-Credential=k")
        == "https://x.s3.amazonaws.com/a/b.zip"
    )


def test_fixture_manifest_is_frozen_checksummed_and_labelled(fixture_manifest, fixture_root):
    import hashlib

    m = fixture_manifest
    assert m["frozen"] and m["synthetic"] and "MOCK FIXTURE" in m["label"]
    for f in m["tables"]["fact_od"]["files"]:
        data = (fixture_root.parent / f["key"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == f["sha256"]
    assert m["tables"]["fact_od"]["partitions"] == ["2026-09", "2026-10"]
