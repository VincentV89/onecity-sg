"""Cross-path call instrumentation (specs/03 isolation contract, T02).

Every AWS client a run uses is wrapped with a botocore `before-parameter-build` hook, so counting happens at the SDK
boundary rather than in adapter code that could be bypassed. Forbidden Context operations raise before
any request is sent.
"""

from __future__ import annotations

import threading
from collections import Counter
from typing import Any

from onecity_contracts.errors import ErrorCode, OneCityError

FORBIDDEN_CONTEXT_OPERATIONS = frozenset({"AgenticRetrieve", "AgenticRetrieveStream", "ExecuteSql"})


class PathCounters:
    def __init__(self, workgroup_v3: str, workgroup_duckdb: str):
        self._lock = threading.Lock()
        self._c: Counter[str] = Counter()
        self._wg_v3 = workgroup_v3
        self._wg_duckdb = workgroup_duckdb

    def incr(self, key: str, n: int = 1) -> None:
        with self._lock:
            self._c[key] += n

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return dict(sorted(self._c.items()))

    # botocore hooks ---------------------------------------------------------------------------------
    def _context_hook(self, model: Any, params: dict[str, Any], **_: Any) -> None:
        op = model.name
        if op in FORBIDDEN_CONTEXT_OPERATIONS:
            self.incr(f"context.forbidden.{op}")
            raise OneCityError(ErrorCode.CROSS_PATH_CALL, f"forbidden Context operation {op}")
        self.incr(f"context.{op}")

    def _athena_hook(self, model: Any, params: dict[str, Any], **_: Any) -> None:
        op = model.name
        self.incr(f"athena.{op}")
        if op == "StartQueryExecution":
            wg = params.get("WorkGroup")
            if wg == self._wg_v3:
                self.incr("athena.exec.v3")
            elif wg == self._wg_duckdb:
                self.incr("athena.exec.duckdb")
            else:
                self.incr("athena.exec.other")
            if params.get("EngineVersion"):
                # Per-query engine override would bypass workgroup routing; never allowed.
                self.incr("athena.exec.engine_override")
                raise OneCityError(ErrorCode.CROSS_PATH_CALL, "per-query engine override is not allowed")

    def _generic_hook(self, prefix: str):
        def hook(model: Any, params: dict[str, Any], **_: Any) -> None:
            self.incr(f"{prefix}.{model.name}")

        return hook

    def attach(self, client: Any, service: str) -> Any:
        events = client.meta.events
        service_id = client.meta.service_model.service_id.hyphenize()
        if service_id == "context":
            events.register("before-parameter-build.context.*", self._context_hook)
        elif service_id == "athena":
            events.register("before-parameter-build.athena.*", self._athena_hook)
        else:
            events.register(f"before-parameter-build.{service_id}.*", self._generic_hook(service))
        return client


def assert_isolation(context_enabled: bool, duckdb_enabled: bool, counters: dict[str, int]) -> list[str]:
    """Return violations of the mode isolation contract (empty list = isolated)."""
    violations = []
    context_calls = sum(v for k, v in counters.items() if k.startswith("context."))
    if not context_enabled and context_calls:
        violations.append(f"baseline run made {context_calls} Context call(s)")
    if context_enabled and counters.get("bm25.search", 0):
        violations.append("Context run used baseline BM25 discovery")
    if any(k.startswith("context.forbidden.") for k in counters):
        violations.append("forbidden Context operation attempted")
    if duckdb_enabled and counters.get("athena.exec.v3", 0):
        violations.append("DuckDB run executed on the v3 workgroup")
    if not duckdb_enabled and counters.get("athena.exec.duckdb", 0):
        violations.append("v3 run executed on the DuckDB workgroup")
    if counters.get("athena.exec.other", 0) or counters.get("athena.exec.engine_override", 0):
        violations.append("query submitted outside the selected workgroup")
    return violations
