"""Managed Athena query adapter (specs/06). One instance per run, bound to exactly one workgroup.

* StartQueryExecution with explicit WorkGroup, catalog AwsDataCatalog + frozen database and a per-attempt
  ClientRequestToken (deterministic, so a restarted worker re-attaches to the same execution).
* Poll GetQueryExecution with 0.5-2 s jitter; cancel (StopQueryExecution) on timeout or user cancel.
* Effective engine is read from QueryExecution.EngineVersion.EffectiveEngineVersion. Missing evidence ->
  ENGINE_UNVERIFIED, mismatch -> ENGINE_MISMATCH; never a valid metric.
* Never a per-query engine override, never local DuckDB.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from onecity_contracts.errors import ErrorCode, OneCityError
from onecity_core.hashing import sha256_text
from onecity_core.modes import ENGINE_DUCKDB, ENGINE_V3

from onecity_worker.query.normalize import convert_cell, result_hash
from onecity_worker.sql_safety import ValidatedSql

DIALECTS = {ENGINE_V3: "trino", ENGINE_DUCKDB: "duckdb"}
THROTTLE_CODES = {"ThrottlingException", "TooManyRequestsException", "SlowDown"}
ACCESS_CODES = {"AccessDeniedException", "AccessDenied", "UnrecognizedClientException"}
# Public on-demand price for engine v3 in us-east-1 (USD per TB scanned, 10 MB minimum per query).
# DuckDB pricing basis is not verified -> cost is null with a reason (specs/06, ADR-0011).
V3_USD_PER_TB = 5.0
V3_MIN_BYTES = 10 * 1024 * 1024


@dataclass
class QueryResult:
    query_id: str
    requested_engine: str
    selected_engine: str | None
    effective_engine: str | None
    engine_verification_status: str
    workgroup: str | None
    status: str
    dialect: str
    sql: str
    logical_sql_hash: str
    rendered_sql_hash: str
    columns: list[str] = field(default_factory=list)
    column_types: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    wall_ms: float | None = None
    engine_ms: float | None = None
    queue_ms: float | None = None
    service_ms: float | None = None
    planning_ms: float | None = None
    fetch_ms: float | None = None
    scanned_bytes: float | None = None
    estimated_cost_usd: float | None = None
    dpu_count: float | None = None
    reused_previous_result: bool | None = None
    error_code: str | None = None
    error_message: str | None = None
    metrics_null_reasons: dict[str, str] = field(default_factory=dict)
    result_hash: str | None = None
    submitted_at: float | None = None

    def evidence(self) -> dict[str, Any]:
        keys = [
            "query_id",
            "requested_engine",
            "effective_engine",
            "status",
            "wall_ms",
            "sql",
            "logical_sql_hash",
            "workgroup",
            "engine_ms",
            "queue_ms",
            "service_ms",
            "planning_ms",
            "fetch_ms",
            "scanned_bytes",
            "estimated_cost_usd",
            "engine_verification_status",
            "selected_engine",
            "dialect",
            "rendered_sql_hash",
            "row_count",
            "truncated",
            "error_code",
            "error_message",
            "metrics_null_reasons",
        ]
        d = {k: getattr(self, k) for k in keys}
        d["engine_verified"] = self.engine_verification_status == "verified"
        return d


def _code(e: Exception) -> str | None:
    resp = getattr(e, "response", None)
    return resp.get("Error", {}).get("Code") if isinstance(resp, dict) else None


class AthenaQueryAdapter:
    def __init__(
        self,
        client: Any,
        *,
        workgroup: str,
        engine: str,
        database: str,
        max_rows: int = 1000,
        query_timeout_s: float = 90.0,
        cancel_requested: Callable[[], bool] = lambda: False,
        sleep: Callable[[float], None] = time.sleep,
        max_retries: int = 2,
    ):
        if engine not in DIALECTS:
            raise ValueError(engine)
        self._client = client
        self.workgroup = workgroup
        self.engine = engine
        self.dialect = DIALECTS[engine]
        self.database = database
        self.max_rows = max_rows
        self.timeout_s = query_timeout_s
        self._cancel_requested = cancel_requested
        self._sleep = sleep
        self._max_retries = max_retries

    # ---------------------------------------------------------------------------------------------------
    def _with_retry(self, fn: Callable[..., Any], **kwargs: Any) -> Any:
        for attempt in range(self._max_retries + 1):
            try:
                return fn(**kwargs)
            except OneCityError:
                raise
            except Exception as e:
                code = _code(e)
                if code in THROTTLE_CODES and attempt < self._max_retries:
                    self._sleep(min(4.0, 0.5 * 2**attempt) * (0.5 + random.random() / 2))
                    continue
                if code in THROTTLE_CODES:
                    raise OneCityError(
                        ErrorCode.THROTTLED, "Athena throttled after retries", retryable=True
                    ) from e
                if code in ACCESS_CODES:
                    raise OneCityError(
                        ErrorCode.DEPENDENCY_ACCESS_DENIED,
                        f"Athena access denied for workgroup {self.workgroup}",
                    ) from e
                if code == "InvalidRequestException" and "workgroup" in str(e).lower():
                    raise OneCityError(
                        ErrorCode.ENGINE_UNAVAILABLE,
                        f"workgroup {self.workgroup} unavailable: {str(e)[:200]}",
                    ) from e
                if code in {"ResourceNotFoundException"}:
                    raise OneCityError(
                        ErrorCode.ENGINE_UNAVAILABLE, f"workgroup {self.workgroup} not found"
                    ) from e
                raise OneCityError(
                    ErrorCode.QUERY_FAILED, f"Athena {code or type(e).__name__}: {str(e)[:300]}"
                ) from e
        raise AssertionError("unreachable")

    def render(self, validated: ValidatedSql) -> str:
        return validated.render(self.dialect)

    def submit(self, rendered_sql: str, client_token: str) -> str:
        res = self._with_retry(
            self._client.start_query_execution,
            QueryString=rendered_sql,
            ClientRequestToken=client_token,
            WorkGroup=self.workgroup,
            QueryExecutionContext={"Catalog": "AwsDataCatalog", "Database": self.database},
        )
        return res["QueryExecutionId"]

    def cancel(self, query_id: str) -> None:
        self._with_retry(self._client.stop_query_execution, QueryExecutionId=query_id)

    def execute(
        self,
        validated: ValidatedSql,
        client_token: str,
        *,
        timeout_s: float | None = None,
        on_submitted: Callable[[str, str], None] | None = None,
        existing_query_id: str | None = None,
    ) -> QueryResult:
        rendered = self.render(validated)
        t0 = time.monotonic()
        query_id = existing_query_id or self.submit(rendered, client_token)
        if on_submitted:
            on_submitted(query_id, rendered)
        result = QueryResult(
            query_id=query_id,
            requested_engine=self.engine,
            selected_engine=None,
            effective_engine=None,
            engine_verification_status="unverified",
            workgroup=None,
            status="RUNNING",
            dialect=self.dialect,
            sql=rendered,
            logical_sql_hash=validated.logical_sql_hash,
            rendered_sql_hash=sha256_text(rendered),
            submitted_at=time.time(),
        )
        qe = self._poll(query_id, timeout_s or self.timeout_s, t0)
        result.wall_ms = round((time.monotonic() - t0) * 1000, 1)
        self._apply_execution(result, qe)
        self._verify_engine(result)
        if result.status != "SUCCEEDED":
            return result
        f0 = time.monotonic()
        self._fetch(result, validated.fetch_limit or (self.max_rows + 1))
        result.fetch_ms = round((time.monotonic() - f0) * 1000, 1)
        result.result_hash = result_hash(result.columns, result.rows)
        return result

    def _poll(self, query_id: str, timeout_s: float, t0: float) -> dict[str, Any]:
        while True:
            qe = self._with_retry(self._client.get_query_execution, QueryExecutionId=query_id)[
                "QueryExecution"
            ]
            state = qe["Status"]["State"]
            if state in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                return qe
            if self._cancel_requested():
                self.cancel(query_id)
                raise OneCityError(ErrorCode.CANCELLED, f"query {query_id} cancelled by user")
            if time.monotonic() - t0 > timeout_s:
                self.cancel(query_id)
                raise OneCityError(
                    ErrorCode.QUERY_TIMEOUT, f"query {query_id} exceeded {timeout_s:.0f}s; cancelled"
                )
            self._sleep(random.uniform(0.5, 2.0))

    def _apply_execution(self, r: QueryResult, qe: dict[str, Any]) -> None:
        status = qe["Status"]
        r.status = status["State"]
        r.workgroup = qe.get("WorkGroup")
        ev = qe.get("EngineVersion") or {}
        r.selected_engine = ev.get("SelectedEngineVersion")
        r.effective_engine = ev.get("EffectiveEngineVersion")
        stats = qe.get("Statistics") or {}

        def stat(key: str, attr: str) -> None:
            if key in stats and stats[key] is not None:
                setattr(r, attr, float(stats[key]))
            else:
                r.metrics_null_reasons[attr] = f"{key} not returned by GetQueryExecution"

        stat("EngineExecutionTimeInMillis", "engine_ms")
        stat("QueryQueueTimeInMillis", "queue_ms")
        stat("TotalExecutionTimeInMillis", "service_ms")
        stat("QueryPlanningTimeInMillis", "planning_ms")
        stat("DataScannedInBytes", "scanned_bytes")
        r.dpu_count = stats.get("DpuCount")
        reuse = stats.get("ResultReuseInformation") or {}
        r.reused_previous_result = reuse.get("ReusedPreviousResult")
        if self.engine == ENGINE_V3 and r.scanned_bytes is not None:
            billed = max(r.scanned_bytes, V3_MIN_BYTES)
            r.estimated_cost_usd = round(billed / 1e12 * V3_USD_PER_TB, 8)
        else:
            r.metrics_null_reasons["estimated_cost_usd"] = (
                "DuckDB pricing basis not verified; no bytes x v3 price applied"
                if self.engine == ENGINE_DUCKDB
                else "scanned bytes unavailable"
            )
        if r.status != "SUCCEEDED":
            err = status.get("AthenaError") or {}
            r.error_code = "QUERY_CANCELLED" if r.status == "CANCELLED" else "QUERY_FAILED"
            r.error_message = (err.get("ErrorMessage") or status.get("StateChangeReason") or r.status)[:500]

    def _verify_engine(self, r: QueryResult) -> None:
        if r.workgroup and r.workgroup != self.workgroup:
            r.engine_verification_status = "mismatch"
        elif r.effective_engine is None:
            r.engine_verification_status = "unverified"
        elif r.effective_engine == self.engine:
            r.engine_verification_status = "verified"
        else:
            r.engine_verification_status = "mismatch"
        if r.engine_verification_status == "mismatch":
            raise_err = OneCityError(
                ErrorCode.ENGINE_MISMATCH,
                f"query {r.query_id} ran on {r.effective_engine!r} in {r.workgroup!r}; requested {self.engine!r} "
                f"in {self.workgroup!r}",
            )
            r.error_code, r.error_message = str(raise_err.code), raise_err.message
            raise EngineVerificationError(raise_err, r)
        if r.engine_verification_status == "unverified" and r.status == "SUCCEEDED":
            err = OneCityError(
                ErrorCode.ENGINE_UNVERIFIED, f"query {r.query_id}: service returned no EffectiveEngineVersion"
            )
            r.error_code, r.error_message = str(err.code), err.message
            raise EngineVerificationError(err, r)

    def _fetch(self, r: QueryResult, limit: int) -> None:
        token, rows, first = None, [], True
        columns: list[str] = []
        types: list[str] = []
        while len(rows) < limit:
            kw: dict[str, Any] = {
                "QueryExecutionId": r.query_id,
                "MaxResults": min(1000, limit - len(rows) + 1),
            }
            if token:
                kw["NextToken"] = token
            page = self._with_retry(self._client.get_query_results, **kw)
            rs = page["ResultSet"]
            if first:
                info = rs.get("ResultSetMetadata", {}).get("ColumnInfo", [])
                columns = [c.get("Label") or c["Name"] for c in info]
                types = [c.get("Type", "varchar") for c in info]
            page_rows = [[d.get("VarCharValue") for d in row.get("Data", [])] for row in rs.get("Rows", [])]
            if first and page_rows and page_rows[0] == columns:
                page_rows = page_rows[1:]  # header row returned on the first page for SELECT
            first = False
            rows += [[convert_cell(v, t) for v, t in zip(row, types, strict=False)] for row in page_rows]
            token = page.get("NextToken")
            if not token:
                break
        r.columns, r.column_types = columns, types
        r.truncated = len(rows) > self.max_rows
        r.rows = rows[: self.max_rows]
        r.row_count = len(r.rows)


class EngineVerificationError(OneCityError):
    """Engine verification failure that still carries the partial QueryResult as evidence."""

    def __init__(self, err: OneCityError, result: QueryResult):
        super().__init__(err.code, err.message)
        self.result = result
