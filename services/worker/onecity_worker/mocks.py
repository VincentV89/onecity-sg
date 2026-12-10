"""MOCK_ clients for local development and CI only (AGENTS.md: explicitly labelled mocks, never deployed).

Settings.validate() refuses ONECITY_ADAPTERS=mock outside dev/test (tests/unit/test_aws_edges.py), and the
deployed image is built with `uv sync --no-dev`, so the duckdb package that MOCK_AthenaClient needs is absent.
Every mock emits the same botocore `before-parameter-build` events as a real client, so the cross-path
instrumentation is exercised exactly as in live runs.

MOCK_AthenaClient executes SQL with a local in-process DuckDB over the MOCK_FIXTURE Parquet files. This is a
test double only: live paths always use managed Athena (specs/06).
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import botocore.session
from botocore.hooks import HierarchicalEmitter
from onecity_contracts.errors import ErrorCode, OneCityError
from onecity_core.modes import ENGINE_DUCKDB, ENGINE_V3

from onecity_worker.discovery.text import BM25, terms

MOCK_LABEL = "MOCK"
_SESSION = botocore.session.get_session()


class MockClientError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}")
        self.response = {"Error": {"Code": code, "Message": message}}


class _MockClient:
    service = ""

    def __init__(self) -> None:
        model = _SESSION.get_service_model(self.service)
        self.meta = SimpleNamespace(
            events=HierarchicalEmitter(), service_model=model, region_name="us-east-1"
        )

    def _emit(self, op: str, params: dict[str, Any]) -> None:
        om = self.meta.service_model.operation_model(op)
        sid = self.meta.service_model.service_id.hyphenize()
        self.meta.events.emit(
            f"before-parameter-build.{sid}.{op}", model=om, params=params, request_signer=None, context={}
        )


# --------------------------------------------------------------------------------------------------------
class MOCK_GlueClient(_MockClient):  # noqa: N801 - MOCK_ prefix is a labelling requirement
    service = "glue"

    def __init__(self, schema_doc: dict[str, Any]):
        super().__init__()
        self._doc = schema_doc

    def get_paginator(self, name: str):
        assert name == "get_tables"
        client = self

        class _P:
            def paginate(self, DatabaseName: str):  # noqa: N803
                client._emit("GetTables", {"DatabaseName": DatabaseName})
                if DatabaseName != client._doc["database"]:
                    raise MockClientError("EntityNotFoundException", DatabaseName)
                tables = []
                for name, cols in client._doc["tables"].items():
                    pk = client._doc["partition_keys"].get(name, [])
                    tables.append(
                        {
                            "Name": name,
                            "StorageDescriptor": {
                                "Columns": [
                                    {"Name": c["name"], "Type": c["type"]}
                                    for c in cols
                                    if c["name"] not in pk
                                ]
                            },
                            "PartitionKeys": [
                                {"Name": c["name"], "Type": c["type"]} for c in cols if c["name"] in pk
                            ],
                        }
                    )
                yield {"TableList": tables}

        return _P()


# --------------------------------------------------------------------------------------------------------
class MOCK_AthenaClient(_MockClient):  # noqa: N801
    service = "athena"

    def __init__(
        self,
        release_root: Path,
        database: str,
        workgroups: dict[str, str],
        *,
        effective_engine_override: dict[str, str | None] | None = None,
        unavailable_workgroups: set[str] | None = None,
        throttle_times: int = 0,
        running_polls: int = 0,
        fail_sql_pattern: str | None = None,
    ):
        super().__init__()
        import duckdb  # dev/test dependency only

        self._db = database
        self._workgroups = workgroups
        self._override = effective_engine_override or {}
        self._unavailable = unavailable_workgroups or set()
        self._throttle = throttle_times
        self._running_polls = running_polls
        self._fail = re.compile(fail_sql_pattern) if fail_sql_pattern else None
        self._lock = threading.Lock()
        self.executions: dict[str, dict[str, Any]] = {}
        self._tokens: dict[str, str] = {}
        self.start_calls = 0
        self._con = duckdb.connect(":memory:")
        self._con.execute("ATTACH ':memory:' AS awsdatacatalog")
        self._con.execute(f'CREATE SCHEMA awsdatacatalog."{database}"')
        for table_dir in sorted(
            p for p in release_root.iterdir() if p.is_dir() and p.name.startswith(("fact_", "dim_"))
        ):
            partitioned = any(c.name.startswith("year_month=") for c in table_dir.iterdir())
            glob = f"{table_dir}/*/*.parquet" if partitioned else f"{table_dir}/*.parquet"
            self._con.execute(
                f'CREATE VIEW awsdatacatalog."{database}".{table_dir.name} AS SELECT * FROM '
                f"read_parquet('{glob}', hive_partitioning={'true' if partitioned else 'false'})"
            )

    def _maybe_throttle(self) -> None:
        if self._throttle > 0:
            self._throttle -= 1
            raise MockClientError("ThrottlingException", "MOCK throttle")

    def start_query_execution(self, **params: Any) -> dict[str, Any]:
        self._emit("StartQueryExecution", params)
        self._maybe_throttle()
        wg = params["WorkGroup"]
        if wg in self._unavailable:
            raise MockClientError("InvalidRequestException", f"WorkGroup {wg} is not available (MOCK)")
        if wg not in self._workgroups:
            raise MockClientError("InvalidRequestException", f"WorkGroup {wg} not found")
        with self._lock:
            token = params.get("ClientRequestToken")
            if token and token in self._tokens:
                return {"QueryExecutionId": self._tokens[token]}
            self.start_calls += 1
            qid = f"MOCK-{uuid.uuid4()}"
            if token:
                self._tokens[token] = qid
            self.executions[qid] = {"params": params, "state": "QUEUED", "polls": 0}
        self._run(qid)
        return {"QueryExecutionId": qid}

    def _run(self, qid: str) -> None:
        ex = self.executions[qid]
        sql = ex["params"]["QueryString"]
        engine = self._workgroups[ex["params"]["WorkGroup"]]
        import sqlglot

        local = sqlglot.transpile(sql, read="trino" if engine == ENGINE_V3 else "duckdb", write="duckdb")[0]
        t0 = time.monotonic()
        try:
            if self._fail and self._fail.search(sql):
                raise RuntimeError("MOCK injected query failure")
            cur = self._con.execute(local)
            ex["columns"] = [d[0] for d in cur.description]
            ex["types"] = [str(d[1]) for d in cur.description]
            ex["rows"] = cur.fetchall()
            ex["final"] = "SUCCEEDED"
        except Exception as e:  # mirror Athena FAILED state
            ex["final"] = "FAILED"
            ex["error"] = str(e)[:300]
        ex["engine_ms"] = round((time.monotonic() - t0) * 1000, 3)

    def get_query_execution(self, **params: Any) -> dict[str, Any]:
        self._emit("GetQueryExecution", params)
        ex = self.executions[params["QueryExecutionId"]]
        ex["polls"] += 1
        if ex["state"] not in {"CANCELLED"}:
            ex["state"] = "RUNNING" if ex["polls"] <= self._running_polls else ex["final"]
        wg = ex["params"]["WorkGroup"]
        engine = self._workgroups[wg]
        effective = self._override.get(wg, engine)
        status: dict[str, Any] = {"State": ex["state"]}
        if ex["state"] == "FAILED":
            status["AthenaError"] = {"ErrorMessage": ex.get("error", "failed")}
        ev = {"SelectedEngineVersion": engine}
        if effective is not None:
            ev["EffectiveEngineVersion"] = effective
        return {
            "QueryExecution": {
                "QueryExecutionId": params["QueryExecutionId"],
                "WorkGroup": wg,
                "Status": status,
                "EngineVersion": ev,
                "Statistics": {
                    "EngineExecutionTimeInMillis": ex["engine_ms"],
                    "TotalExecutionTimeInMillis": ex["engine_ms"],
                },
            }
        }

    def stop_query_execution(self, **params: Any) -> dict[str, Any]:
        self._emit("StopQueryExecution", params)
        self.executions[params["QueryExecutionId"]]["state"] = "CANCELLED"
        return {}

    @staticmethod
    def _athena_type(t: str) -> str:
        t = t.upper()
        if t in {"BIGINT", "HUGEINT", "UBIGINT"}:
            return "bigint"
        if t in {"INTEGER", "INT", "SMALLINT", "TINYINT"}:
            return "integer"
        if t.startswith("DECIMAL") or t in {"DOUBLE", "FLOAT", "REAL"}:
            return "double"
        if t == "BOOLEAN":
            return "boolean"
        return "varchar"

    def get_query_results(self, **params: Any) -> dict[str, Any]:
        self._emit("GetQueryResults", params)
        ex = self.executions[params["QueryExecutionId"]]
        start = int(params.get("NextToken") or 0)
        size = int(params.get("MaxResults", 1000))
        rows = ex["rows"]
        page = rows[start : start + size]

        def cell(v: Any) -> dict[str, str]:
            if v is None:
                return {}
            if isinstance(v, bool):
                return {"VarCharValue": "true" if v else "false"}
            return {"VarCharValue": str(v)}

        out_rows = [{"Data": [cell(v) for v in r]} for r in page]
        if start == 0:
            out_rows.insert(0, {"Data": [{"VarCharValue": c} for c in ex["columns"]]})
        res: dict[str, Any] = {
            "ResultSet": {
                "Rows": out_rows,
                "ResultSetMetadata": {
                    "ColumnInfo": [
                        {"Name": c, "Label": c, "Type": self._athena_type(t)}
                        for c, t in zip(ex["columns"], ex["types"], strict=True)
                    ]
                },
            }
        }
        if start + size < len(rows):
            res["NextToken"] = str(start + size)
        return res


# --------------------------------------------------------------------------------------------------------
def _any(props: dict[str, Any]) -> dict[str, Any]:
    """Wrap property values as the service's AnyValue union, exactly like the real API."""
    return {k: {"stringValue": str(v)} for k, v in props.items()}


class MOCK_ContextClient(_MockClient):  # noqa: N801
    """In-memory graph built from the fixture schema + corpus. Exposes only Search and Traverse; the forbidden
    operations exist so tests can prove the instrumentation blocks them before any call."""

    service = "context"

    def __init__(
        self,
        schema_doc: dict[str, Any],
        index: dict[str, Any],
        *,
        unavailable: bool = False,
        throttle_times: int = 0,
    ):
        super().__init__()
        self._unavailable = unavailable
        self._throttle = throttle_times
        self.nodes: dict[str, dict[str, Any]] = {}
        self.edges: list[tuple[str, str, str]] = []
        for t, cols in schema_doc["tables"].items():
            self.nodes[f"MOCKNODE-table-{t}"] = {
                "nodeType": "AWS::GLUE::TABLE",
                "name": t,
                "summary": f"Glue table {t} with columns " + ", ".join(c["name"] for c in cols),
            }
            for c in cols:
                cid = f"MOCKNODE-col-{t}.{c['name']}"
                self.nodes[cid] = {
                    "nodeType": "AWS::GLUE::COLUMN",
                    "name": f"{t}.{c['name']}",
                    "summary": f"column {c['name']} ({c['type']}) of {t}",
                }
                self.edges.append((f"MOCKNODE-table-{t}", cid, "AWS::GLUE::HAS_COLUMN"))
        for a, b in (
            ("fact_od", "dim_node"),
            ("fact_node", "dim_node"),
            ("dim_node", "dim_area"),
            ("fact_od", "dim_calendar"),
            ("dim_station_alias", "dim_node"),
        ):
            self.edges.append((f"MOCKNODE-table-{a}", f"MOCKNODE-table-{b}", "MOCK::JOINS_TO"))
        for ch in index["chunks"]:
            nid = f"MOCKNODE-doc-{ch['chunk_id']}"
            self.nodes[nid] = {
                "nodeType": "DOCUMENT",
                "name": ch["title"],
                "summary": ch["text"],
                "sourceUri": ch["uri"],
            }
            for t in schema_doc["tables"]:
                if t in ch["text"]:
                    self.edges.append((nid, f"MOCKNODE-table-{t}", "MOCK::DESCRIBES"))
        self._ids = list(self.nodes)
        self._bm25 = BM25([terms(self.nodes[i]["name"] + " " + self.nodes[i]["summary"]) for i in self._ids])

    def _check(self) -> None:
        if self._unavailable:
            raise MockClientError("ResourceNotFoundException", "MOCK Agent context not active")
        if self._throttle > 0:
            self._throttle -= 1
            raise MockClientError("ThrottlingException", "MOCK throttle")

    def search_agent_context(self, **params: Any) -> dict[str, Any]:
        self._emit("SearchAgentContext", params)
        self._check()
        ranked = self._bm25.rank(terms(params["query"]), int(params.get("maxResults", 10)))
        items = []
        for i, score in ranked:
            nid = self._ids[i]
            n = self.nodes[nid]
            items.append(
                {
                    "nodeId": nid,
                    "entityType": "NODE",
                    "summary": n["summary"][:1200],
                    "score": score,
                    "properties": _any({k: v for k, v in n.items() if k != "summary"}),
                }
            )
        return {"items": items}

    def traverse_agent_context(self, **params: Any) -> dict[str, Any]:
        self._emit("TraverseAgentContext", params)
        self._check()
        seed = params["nodeId"]
        out = []
        for a, b, et in self.edges:
            if seed in (a, b):
                other = b if a == seed else a
                n = self.nodes[other]
                out.append(
                    {
                        "nodeId": other,
                        "depth": 1,
                        "properties": _any({k: v for k, v in n.items() if k != "summary"}),
                        "pathEdges": [{"edgeId": {"from": a, "to": b}, "properties": _any({"edgeType": et})}],
                    }
                )
        return {"items": out[: int(params.get("maxResults", 20))]}

    def agentic_retrieve(self, **params: Any) -> dict[str, Any]:
        self._emit("AgenticRetrieve", params)
        raise AssertionError("AgenticRetrieve must never be reached")

    def execute_sql(self, **params: Any) -> dict[str, Any]:
        self._emit("ExecuteSql", params)
        raise AssertionError("ExecuteSql must never be reached")


# --------------------------------------------------------------------------------------------------------
class MOCK_ScriptedPlanner:  # noqa: N801
    """Deterministic stand-in for the Bedrock model in dev/CI. It follows the same tool protocol and its
    answers are computed from the MOCK query rows; it is NOT an evaluation subject and its outputs are
    marked fixture_mode on every run."""

    model_id = "MOCK_SCRIPTED_PLANNER"
    ABSTAIN = (
        "unique individual",
        "unique people",
        "first tuesday",
        "service number",
        "only on sundays",
        "actually live",
        "caused by",
        "forecast",
    )

    def __init__(self, fail_mode: str | None = None):
        self.usage = {"inputTokens": 0, "outputTokens": 0, "calls": 0}
        self.fail_mode = fail_mode

    @staticmethod
    def _last_results(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for c in messages[-1]["content"]:
            if "toolResult" in c:
                r = c["toolResult"]
                out.append(
                    {
                        "status": r["status"],
                        "json": next((x["json"] for x in r["content"] if "json" in x), None),
                        "text": next((x["text"] for x in r["content"] if "text" in x), None),
                    }
                )
        return out

    def _tool(self, name: str, args: dict[str, Any], n: int) -> dict[str, Any]:
        return {
            "output": {
                "message": {
                    "role": "assistant",
                    "content": [{"toolUse": {"toolUseId": f"mock-{n}", "name": name, "input": args}}],
                }
            },
            "stopReason": "tool_use",
            "usage": {"inputTokens": 0, "outputTokens": 0},
        }

    def _sql(self, q: str) -> tuple[str, str, str]:
        mode = "TRAIN" if "train" in q else "BUS"
        day = "WEEKENDS/HOLIDAY" if "weekend" in q else "WEEKDAY"
        hours = "(7,8,9)" if "morning" in q else "(17,18,19)" if "evening" in q else None
        hour_filter = f" AND hour_sgt IN {hours}" if hours else ""
        if "tap-in" in q or "tap-out" in q:
            col = "tap_in" if "tap-in" in q else "tap_out"
            return (
                f"SELECT node_code, SUM({col}) AS taps FROM fact_node WHERE year_month = :M1 AND mode = '{mode}' "
                f"AND day_type = '{day}'{hour_filter} GROUP BY node_code ORDER BY taps DESC, node_code LIMIT 5",
                "taps",
                f"Rank {mode} nodes by {col}",
            )
        if "pair" in q:
            return (
                f"SELECT origin_code, destination_code, SUM(total_trips) AS trips FROM fact_od WHERE year_month = :M1 "
                f"AND mode = '{mode}' AND day_type = '{day}'{hour_filter} GROUP BY origin_code, destination_code "
                "ORDER BY trips DESC, origin_code, destination_code LIMIT 10",
                "trips",
                "Rank OD pairs",
            )
        return (
            f"SELECT SUM(total_trips) AS trips FROM fact_od WHERE year_month = :M1 AND mode = '{mode}' "
            f"AND day_type = '{day}'{hour_filter}",
            "trips",
            f"Total {mode} trips",
        )

    def converse(self, *, system, messages, tools):
        self.usage["calls"] += 1
        n = self.usage["calls"]
        if self.fail_mode == "model_unavailable":
            # Same typed error BedrockLLM raises for AccessDenied/ResourceNotFound (no alternative model).
            raise OneCityError(ErrorCode.MODEL_UNAVAILABLE, "MOCK model unavailable: AccessDeniedException")
        question = messages[0]["content"][0]["text"].lower()
        history = [
            c["toolUse"]["name"]
            for m in messages
            if m["role"] == "assistant"
            for c in m["content"]
            if "toolUse" in c
        ]
        results = self._last_results(messages) if len(messages) > 1 else []
        if not history:
            return self._tool("discover", {"query": question.replace("question:", "").strip()}, n)
        self._evidence = self._evidence_from(messages)
        if history[-1] == "discover":
            if any(k in question for k in self.ABSTAIN):
                return self._tool("finish", self._abstain(), n)
            return self._tool(
                "describe_table", {"table_id": "fact_node" if "tap-" in question else "fact_od"}, n
            )
        if history[-1] == "describe_table":
            sql, _, purpose = self._sql(question)
            if self.fail_mode == "bad_sql":
                sql = "DROP TABLE fact_od"
            return self._tool("query", {"sql": sql, "purpose": purpose}, n)
        if history[-1] == "query":
            res = results[0]
            if res["status"] != "success":
                if history.count("query") < 2:
                    sql, _, purpose = self._sql(question)
                    return self._tool("query", {"sql": sql, "purpose": "Repair: " + purpose}, n)
                return self._tool(
                    "finish", {**self._abstain(), "status": "partial", "summary": "Query failed."}, n
                )
            data = res["json"]
            return self._tool("finish", self._answer(data), n)
        if history[-1] == "finish":
            return self._tool("finish", self._abstain(), n)
        return self._tool("finish", self._abstain(), n)

    @staticmethod
    def _evidence_from(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Derive state from the conversation only, so a resumed run behaves like the original."""
        out = []
        for m in messages:
            for c in m["content"]:
                if "toolResult" in c:
                    for x in c["toolResult"]["content"]:
                        if "json" in x and isinstance(x["json"], dict) and "records" in x["json"]:
                            out += x["json"]["records"]
        return out

    def _citations(self) -> list[dict[str, Any]]:
        ev = getattr(self, "_evidence", [])[:2]
        return [
            {"source_id": e["source_id"], "uri": e["uri"], "title": e["title"], "query_id": None} for e in ev
        ]

    def _abstain(self) -> dict[str, Any]:
        return {
            "status": "abstained",
            "summary": "MOCK: the release cannot support this question.",
            "metrics": [],
            "table": None,
            "chart": None,
            "citations": self._citations(),
            "assumptions": [],
            "limitations": [
                "Monthly aggregates by published day bucket; no person-level, daily or service data."
            ],
            "discovered_table_ids": [],
            "query_ids": [],
            "suggested_alternative": "Ask for monthly totals by published day bucket instead.",
        }

    def _answer(self, data: dict[str, Any]) -> dict[str, Any]:
        qid = data["query_id"]
        cols, rows = data["columns"], data["rows"]
        metrics = []
        if rows and len(rows) == 1 and len(cols) == 1:
            metrics.append(
                {"label": cols[0], "value": rows[0][0], "unit": "trips", "period": "M1", "query_id": qid}
            )
        elif rows:
            metrics.append(
                {
                    "label": f"top {cols[0]}",
                    "value": rows[0][-1],
                    "unit": cols[-1],
                    "period": "M1",
                    "query_id": qid,
                }
            )
        return {
            "status": "answered",
            "summary": f"MOCK answer computed from {len(rows)} MOCK row(s).",
            "metrics": metrics,
            "table": {"columns": cols, "rows": rows, "query_id": qid},
            "chart": {"kind": "bar", "dimension": cols[0], "measure": cols[-1]} if len(cols) > 1 else None,
            "citations": self._citations(),
            "assumptions": ["MOCK fixture data"],
            "limitations": ["MOCK FIXTURE - synthetic development data, not government data"],
            "discovered_table_ids": ["fact_od" if "trips" in cols[-1] else "fact_node"],
            "query_ids": [qid],
            "suggested_alternative": None,
        }


# --------------------------------------------------------------------------------------------------------
class MOCK_ClientProvider:  # noqa: N801
    """Drop-in replacement for factory.ClientProvider in fixture mode. Failure injection via `faults`."""

    fixture = True

    def __init__(self, settings: Any, release_id: str, faults: dict[str, Any] | None = None):
        self.settings = settings
        root = Path(settings.releases_dir) / release_id
        self._root = root
        self._schema = json.loads((root / "MOCK_glue_schema.json").read_text())
        self._index = json.loads((root / "baseline_index.json").read_text())
        self.faults = faults or {}
        self.athena: MOCK_AthenaClient | None = None

    def client(self, service: str) -> Any:
        if service == "glue":
            return MOCK_GlueClient(self._schema)
        if service == "context":
            return MOCK_ContextClient(
                self._schema,
                self._index,
                unavailable=self.faults.get("context_unavailable", False),
                throttle_times=self.faults.get("context_throttle", 0),
            )
        if service == "athena":
            wgs = {self.settings.workgroup_v3: ENGINE_V3, self.settings.workgroup_duckdb: ENGINE_DUCKDB}
            self.athena = MOCK_AthenaClient(
                self._root,
                self._schema["database"],
                wgs,
                effective_engine_override=self.faults.get("effective_engine_override"),
                unavailable_workgroups=self.faults.get("unavailable_workgroups"),
                throttle_times=self.faults.get("athena_throttle", 0),
                running_polls=self.faults.get("running_polls", 0),
                fail_sql_pattern=self.faults.get("fail_sql_pattern"),
            )
            return self.athena
        if service == "s3":
            return SimpleNamespace()
        raise ValueError(f"MOCK provider has no client for {service}")

    def llm(self, config: Any) -> MOCK_ScriptedPlanner:
        return MOCK_ScriptedPlanner(fail_mode=self.faults.get("llm_fail_mode"))
