"""Athena adapter against the real botocore client model (Stubber): routing, engine verification, pagination,
timeouts and typed failures (T07/T08 offline parts)."""

import boto3
import pytest
from botocore.stub import ANY, Stubber
from onecity_contracts.errors import ErrorCode, OneCityError
from onecity_worker.discovery.base import SchemaCatalog
from onecity_worker.instrumentation import PathCounters
from onecity_worker.query.athena import AthenaQueryAdapter, EngineVerificationError
from onecity_worker.sql_safety import SqlValidator

SCHEMA = SchemaCatalog(
    "onecity_r1",
    {
        "fact_od": [
            {"name": c, "type": "string"} for c in ("mode", "origin_code", "total_trips", "year_month")
        ]
    },
)


def _client(counters=None):
    c = boto3.client("athena", region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x")
    if counters is not None:
        counters.attach(c, "athena")  # hooks must be registered before the Stubber short-circuits calls
    return c, Stubber(c)


def _qe(state="SUCCEEDED", effective="DuckDB", wg="onecity-duckdb-test", stats=True):
    qe = {
        "QueryExecutionId": "q-1",
        "WorkGroup": wg,
        "Status": {"State": state},
        "EngineVersion": {"SelectedEngineVersion": "DuckDB"},
    }
    if effective:
        qe["EngineVersion"]["EffectiveEngineVersion"] = effective
    if stats:
        qe["Statistics"] = {
            "EngineExecutionTimeInMillis": 120,
            "DataScannedInBytes": 2048,
            "TotalExecutionTimeInMillis": 150,
            "QueryQueueTimeInMillis": 5,
        }
    return {"QueryExecution": qe}


def _adapter(client, engine="DuckDB", wg="onecity-duckdb-test", **kw):
    return AthenaQueryAdapter(
        client, workgroup=wg, engine=engine, database="onecity_r1", sleep=lambda s: None, **kw
    )


def _validated():
    return SqlValidator(SCHEMA).validate("SELECT mode, SUM(total_trips) AS trips FROM fact_od GROUP BY mode")


def test_submit_uses_workgroup_token_and_frozen_database_then_verifies_engine():
    counters = PathCounters("onecity-v3-test", "onecity-duckdb-test")
    c, st = _client(counters)
    st.add_response(
        "start_query_execution",
        {"QueryExecutionId": "q-1"},
        {
            "QueryString": ANY,
            "ClientRequestToken": "run-q01-xxxxxxxxxxxxxxxxxxxxxxxxxxxx",
            "WorkGroup": "onecity-duckdb-test",
            "QueryExecutionContext": {"Catalog": "AwsDataCatalog", "Database": "onecity_r1"},
        },
    )
    st.add_response("get_query_execution", _qe(state="RUNNING"), {"QueryExecutionId": "q-1"})
    st.add_response("get_query_execution", _qe(), {"QueryExecutionId": "q-1"})
    st.add_response(
        "get_query_results",
        {
            "ResultSet": {
                "Rows": [
                    {"Data": [{"VarCharValue": "mode"}, {"VarCharValue": "trips"}]},
                    {"Data": [{"VarCharValue": "BUS"}, {"VarCharValue": "9007199254740993"}]},
                    {"Data": [{"VarCharValue": "TRAIN"}, {}]},
                ],
                "ResultSetMetadata": {
                    "ColumnInfo": [{"Name": "mode", "Type": "varchar"}, {"Name": "trips", "Type": "bigint"}]
                },
            }
        },
        None,
    )
    with st:
        r = _adapter(c).execute(_validated(), "run-q01-xxxxxxxxxxxxxxxxxxxxxxxxxxxx")
    assert r.engine_verification_status == "verified" and r.effective_engine == "DuckDB"
    assert r.rows == [["BUS", "9007199254740993"], ["TRAIN", None]]  # unsafe bigint as string, null kept
    assert r.engine_ms == 120 and r.scanned_bytes == 2048 and r.estimated_cost_usd is None
    assert "estimated_cost_usd" in r.metrics_null_reasons
    assert counters.snapshot()["athena.exec.duckdb"] == 1 and "athena.exec.v3" not in counters.snapshot()
    assert r.dialect == "duckdb" and "awsdatacatalog.onecity_r1.fact_od" in r.sql


def test_engine_mismatch_is_typed_failure():
    c, st = _client()
    st.add_response("start_query_execution", {"QueryExecutionId": "q-1"}, None)
    st.add_response("get_query_execution", _qe(effective="Athena engine version 3"), None)
    with st, pytest.raises(EngineVerificationError) as e:
        _adapter(c).execute(_validated(), "t" * 32)
    assert (
        e.value.code == ErrorCode.ENGINE_MISMATCH and e.value.result.engine_verification_status == "mismatch"
    )


def test_missing_effective_engine_is_unverified_not_success():
    c, st = _client()
    st.add_response("start_query_execution", {"QueryExecutionId": "q-1"}, None)
    st.add_response("get_query_execution", _qe(effective=None), None)
    with st, pytest.raises(EngineVerificationError) as e:
        _adapter(c).execute(_validated(), "t" * 32)
    assert e.value.code == ErrorCode.ENGINE_UNVERIFIED


def test_wrong_workgroup_in_metadata_is_mismatch():
    c, st = _client()
    st.add_response("start_query_execution", {"QueryExecutionId": "q-1"}, None)
    st.add_response("get_query_execution", _qe(wg="primary"), None)
    with st, pytest.raises(EngineVerificationError):
        _adapter(c).execute(_validated(), "t" * 32)


def test_timeout_cancels_through_same_adapter():
    c, st = _client()
    st.add_response("start_query_execution", {"QueryExecutionId": "q-1"}, None)
    st.add_response("get_query_execution", _qe(state="RUNNING"), None)
    st.add_response("stop_query_execution", {}, {"QueryExecutionId": "q-1"})
    with st, pytest.raises(OneCityError) as e:
        _adapter(c, query_timeout_s=0.0).execute(_validated(), "t" * 32)
    assert e.value.code == ErrorCode.QUERY_TIMEOUT
    st.assert_no_pending_responses()


def test_cancel_requested_stops_query():
    c, st = _client()
    st.add_response("start_query_execution", {"QueryExecutionId": "q-1"}, None)
    st.add_response("get_query_execution", _qe(state="RUNNING"), None)
    st.add_response("stop_query_execution", {}, {"QueryExecutionId": "q-1"})
    with st, pytest.raises(OneCityError) as e:
        _adapter(c, cancel_requested=lambda: True).execute(_validated(), "t" * 32)
    assert e.value.code == ErrorCode.CANCELLED


def test_throttling_retries_twice_then_typed():
    c, st = _client()
    for _ in range(3):
        st.add_client_error("start_query_execution", "ThrottlingException")
    with st, pytest.raises(OneCityError) as e:
        _adapter(c).execute(_validated(), "t" * 32)
    assert e.value.code == ErrorCode.THROTTLED


def test_access_denied_is_blocking_code():
    c, st = _client()
    st.add_client_error("start_query_execution", "AccessDeniedException")
    with st, pytest.raises(OneCityError) as e:
        _adapter(c).execute(_validated(), "t" * 32)
    assert e.value.code == ErrorCode.DEPENDENCY_ACCESS_DENIED


def test_v3_failed_query_returns_failed_result_with_cost_estimate():
    c, st = _client()
    st.add_response("start_query_execution", {"QueryExecutionId": "q-1"}, None)
    resp = _qe(state="FAILED", effective="Athena engine version 3", wg="onecity-v3-test")
    resp["QueryExecution"]["EngineVersion"]["SelectedEngineVersion"] = "Athena engine version 3"
    resp["QueryExecution"]["Status"]["AthenaError"] = {"ErrorMessage": "SYNTAX_ERROR line 1"}
    st.add_response("get_query_execution", resp, None)
    with st:
        r = _adapter(c, engine="Athena engine version 3", wg="onecity-v3-test").execute(
            _validated(), "t" * 32
        )
    assert r.status == "FAILED" and r.error_message.startswith("SYNTAX_ERROR")
    assert r.estimated_cost_usd == pytest.approx(10 * 1024 * 1024 / 1e12 * 5.0, abs=1e-8)


def test_engine_override_parameter_is_blocked_by_instrumentation():
    counters = PathCounters("onecity-v3-test", "onecity-duckdb-test")
    c, st = _client(counters)
    st.add_response("start_query_execution", {"QueryExecutionId": "never"}, None)
    with st, pytest.raises(OneCityError) as e:
        c.start_query_execution(QueryString="SELECT 1", WorkGroup="onecity-v3-test", EngineVersion="DuckDB")
    assert e.value.code == ErrorCode.CROSS_PATH_CALL
