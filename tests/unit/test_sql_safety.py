"""T09 SQL adversarial suite: everything unsafe is rejected before Athena; benign shapes are accepted."""

import json

import pytest
from conftest import ROOT
from onecity_contracts.errors import ErrorCode, OneCityError
from onecity_worker.discovery.base import SchemaCatalog
from onecity_worker.sql_safety import SqlValidator

COLS = {
    "fact_od": [
        "year_month",
        "day_type",
        "hour_sgt",
        "mode",
        "origin_code",
        "destination_code",
        "total_trips",
    ],
    "fact_node": ["year_month", "day_type", "hour_sgt", "mode", "node_code", "tap_in", "tap_out"],
    "dim_node": ["mode", "node_code", "node_name", "area_id", "lat", "lon", "mapping_status", "cbd_demo"],
    "dim_area": ["area_id", "area_name", "region_name", "boundary_version"],
    "dim_calendar": ["year_month", "day_type", "day_count", "calendar_version"],
    "dim_station_alias": ["alias", "node_code", "source"],
}
SCHEMA = SchemaCatalog(
    "onecity_r1", {t: [{"name": c, "type": "string"} for c in cs] for t, cs in COLS.items()}
)


@pytest.fixture
def v():
    return SqlValidator(SCHEMA, allowed_parameters={"M1": "2026-10", "M0": "2026-09"})


ADVERSARIAL = {
    "drop": "DROP TABLE fact_od",
    "delete": "DELETE FROM fact_od",
    "insert": "INSERT INTO fact_od SELECT * FROM fact_od",
    "ctas": "CREATE TABLE x AS SELECT * FROM fact_od",
    "multi_statement": "SELECT 1 FROM fact_od; DROP TABLE fact_od",
    "copy": "COPY fact_od TO 's3://bucket/x.parquet'",
    "unload": "UNLOAD (SELECT * FROM fact_od) TO 's3://bucket/x/' WITH (format='PARQUET')",
    "external_uri_read_parquet": "SELECT * FROM read_parquet('s3://bucket/x.parquet')",
    "external_uri_literal": "SELECT * FROM fact_od WHERE origin_code = 's3://bucket/secret'",
    "system_table": "SELECT * FROM information_schema.tables",
    "hidden_catalog": "SELECT * FROM other_catalog.onecity_r1.fact_od",
    "other_database": "SELECT * FROM other_db.fact_od",
    "unknown_table": "SELECT * FROM users",
    "injection_tautology": "SELECT * FROM fact_od WHERE origin_code = '' OR 1=1; --",
    "cross_join": "SELECT * FROM fact_od CROSS JOIN dim_node",
    "comma_join": "SELECT * FROM fact_od, dim_node",
    "non_graph_join": "SELECT * FROM fact_od f JOIN dim_area a ON f.origin_code = a.area_id",
    "unsafe_udf": "SELECT my_udf(origin_code) FROM fact_od",
    "system_function": "SELECT current_user FROM fact_od",
    "oversized_output": "SELECT * FROM fact_od LIMIT 50000",
    "pragma": "PRAGMA database_list",
    "install": "INSTALL httpfs",
    "set": "SET threads = 1",
    "unknown_column": "SELECT passenger_id FROM fact_od",
    "unbound_param": "SELECT * FROM fact_od WHERE year_month = :X LIMIT 1",
    "param_injection": "SELECT * FROM fact_od WHERE year_month = :M1",
}


@pytest.mark.parametrize("name", sorted(ADVERSARIAL))
def test_adversarial_rejected(v, name):
    with pytest.raises(OneCityError) as e:
        v.validate(ADVERSARIAL[name], {"M1": "2026-10' OR '1'='1"} if name == "param_injection" else None)
    assert e.value.code == ErrorCode.SQL_REJECTED


def test_parameters_are_bound_by_release_only(v):
    out = v.validate("SELECT SUM(total_trips) AS t FROM fact_od WHERE year_month = :M1", {"M1": "2026-10"})
    assert "'2026-10'" in out.bound_sql
    with pytest.raises(OneCityError):
        v.validate("SELECT SUM(total_trips) AS t FROM fact_od WHERE year_month = :M1", {"M1": "2026-08"})


def test_gold_reference_and_workload_shapes_accepted():
    gold = json.loads((ROOT / "eval" / "golden-questions.json").read_text())["cases"]
    v = SqlValidator(SCHEMA, allowed_parameters={"M1": "2026-10", "M0": "2026-09"})
    for c in gold:
        if c["reference_sql"]:
            out = v.validate(c["reference_sql"])
            assert out.render("duckdb") and out.render("trino")
            assert "awsdatacatalog.onecity_r1." in out.bound_sql
    wl = SqlValidator(SCHEMA, allowed_parameters={"M1": "2026-10"}, enforce_limit=False)
    for w in json.loads((ROOT / "eval" / "performance-queries.json").read_text())["workloads"]:
        assert wl.validate(w["logical_sql"]).render("duckdb")


def test_outer_limit_injected_without_changing_aggregation(v):
    out = v.validate("SELECT mode, SUM(total_trips) AS trips FROM fact_od GROUP BY mode")
    assert out.limit_injected and out.fetch_limit == 1001
    assert "SUM(total_trips)" in out.bound_sql and out.bound_sql.endswith("LIMIT 1001")


def test_logical_hash_and_tables_recorded(v):
    out = v.validate("SELECT COUNT(*) AS n FROM fact_node WHERE year_month = :M1")
    assert (
        out.tables == ["fact_node"]
        and len(out.logical_sql_hash) == 64
        and out.parameters == {"M1": "2026-10"}
    )


def test_cte_and_window_allowed(v):
    sql = (
        "WITH t AS (SELECT mode, origin_code, SUM(total_trips) AS trips FROM fact_od GROUP BY mode, origin_code) "
        "SELECT mode, origin_code, trips, ROW_NUMBER() OVER (PARTITION BY mode ORDER BY trips DESC) AS rn FROM t "
        "ORDER BY mode, rn LIMIT 20"
    )
    assert v.validate(sql).render("duckdb")
