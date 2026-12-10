"""Explicit, bounded agent loop (specs/07 state machine).

accepted -> queued -> discovering -> planning -> querying (repeat) -> synthesizing -> terminal.
Only observable actions and tool outputs are emitted/persisted; model free text is never stored.
The loop state is checkpointed before tools execute so a restarted worker resumes the same tool calls with the
same Athena ClientRequestTokens (no duplicate submission).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from onecity_contracts.errors import BLOCKING_CODES, ErrorCode, OneCityError
from onecity_core.prompt import SYSTEM_PROMPT_V1, TOOL_PROTOCOL_V1
from onecity_core.redaction import redact
from onecity_core.runconfig import RunConfig

from onecity_worker.agent.llm import LLMClient
from onecity_worker.agent.tools import tool_specs
from onecity_worker.agent.validation import validate_answer
from onecity_worker.discovery.base import DiscoveryAdapter
from onecity_worker.query.athena import AthenaQueryAdapter, EngineVerificationError
from onecity_worker.sql_safety import SqlValidator

MAX_TURNS = 16
ROWS_TO_MODEL = 200
FATAL_QUERY_CODES = BLOCKING_CODES | {
    ErrorCode.THROTTLED,
    ErrorCode.ENGINE_MISMATCH,
    ErrorCode.ENGINE_UNVERIFIED,
    ErrorCode.CANCELLED,
    ErrorCode.QUOTA_EXCEEDED,
    ErrorCode.CROSS_PATH_CALL,
}


class RunHooks(Protocol):
    def emit(self, type_: str, payload: dict[str, Any]) -> None: ...
    def set_status(self, status: str) -> None: ...
    def is_cancelled(self) -> bool: ...
    def checkpoint(self, state: dict[str, Any]) -> None: ...
    def consume_query_quota(self) -> None: ...
    def heartbeat(self) -> None: ...


@dataclass
class AgentOutcome:
    status: str  # completed | abstained | partial | failed | blocked | cancelled
    answer: dict[str, Any] | None
    queries: list[dict[str, Any]]
    error: OneCityError | None = None
    validation_errors: list[str] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentState:
    messages: list[dict[str, Any]] = field(default_factory=list)
    turn: int = 0
    sql_attempts: int = 0
    consecutive_failures: int = 0
    finish_attempts: int = 0
    phase: str = "queued"
    queries: list[dict[str, Any]] = field(default_factory=list)
    query_rows: dict[str, list[list[Any]]] = field(default_factory=dict)
    evidence_ids: list[str] = field(default_factory=list)
    known_tables: list[str] = field(default_factory=list)
    pending_tool_uses: list[dict[str, Any]] = field(default_factory=list)
    emitted: list[str] = field(default_factory=list)
    final_answer: dict[str, Any] | None = None
    validation_errors: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return self.__dict__.copy()

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> AgentState:
        return cls(**d)


PHASE_ORDER = ["queued", "discovering", "planning", "querying", "synthesizing"]


class AgentOrchestrator:
    def __init__(
        self,
        *,
        run_id: str,
        question: str,
        config: RunConfig,
        release_parameters: dict[str, str],
        discovery: DiscoveryAdapter,
        query: AthenaQueryAdapter,
        validator: SqlValidator,
        llm: LLMClient,
        hooks: RunHooks,
        deadline_monotonic: float,
    ):
        self.run_id = run_id
        self.question = question
        self.config = config
        self.params = release_parameters
        self.discovery = discovery
        self.query = query
        self.validator = validator
        self.llm = llm
        self.hooks = hooks
        self.deadline = deadline_monotonic
        self.budget = config.budget

    # ---------------------------------------------------------------------------------------------------
    def system_blocks(self) -> list[dict[str, Any]]:
        release = (
            f"Frozen release {self.config.release_id}; Glue database {self.config.glue_database}; "
            f"catalog AwsDataCatalog. Month parameters available: "
            + ", ".join(f":{k} = {v}" for k, v in sorted(self.params.items()))
            + f". Budgets: {self.budget['discovery_calls']} discover calls, {self.budget['max_sql_calls']} "
            f"query executions (failures count), {self.budget['max_rows']} rows per query."
        )
        return [
            {"text": SYSTEM_PROMPT_V1},
            {"text": TOOL_PROTOCOL_V1},
            {"text": self.discovery.adapter_metadata() + " " + release},
        ]

    def _advance(self, state: AgentState, phase: str) -> None:
        if PHASE_ORDER.index(phase) > PHASE_ORDER.index(state.phase) or (
            phase == "querying" and state.phase != phase
        ):
            state.phase = phase
            self.hooks.set_status(phase)

    def _emit_once(self, state: AgentState, key: str, type_: str, payload: dict[str, Any]) -> None:
        if key in state.emitted:
            return
        state.emitted.append(key)
        self.hooks.emit(type_, redact(payload))

    def _check_time(self) -> None:
        if self.hooks.is_cancelled():
            raise OneCityError(ErrorCode.CANCELLED, "run cancelled by user")
        if time.monotonic() > self.deadline:
            raise OneCityError(ErrorCode.RUN_TIMEOUT, f"run exceeded {self.budget['run_seconds']}s")

    # ---------------------------------------------------------------------------------------------------
    def run(self, state: AgentState | None = None) -> AgentOutcome:
        state = state or AgentState(messages=[{"role": "user", "content": [{"text": self._user_prompt()}]}])
        try:
            while state.final_answer is None:
                self._check_time()
                if state.pending_tool_uses:
                    self._execute_pending(state)
                    continue
                if state.turn >= MAX_TURNS:
                    raise OneCityError(
                        ErrorCode.BUDGET_EXHAUSTED, f"no valid finish within {MAX_TURNS} turns"
                    )
                state.turn += 1
                self.hooks.heartbeat()
                res = self.llm.converse(
                    system=self.system_blocks(), messages=state.messages, tools=tool_specs()
                )
                msg = res["output"]["message"]
                tool_uses = [c["toolUse"] for c in msg.get("content", []) if "toolUse" in c]
                # Keep only tool-use blocks in history: model free text is never persisted (no hidden reasoning).
                state.messages.append(
                    {
                        "role": "assistant",
                        "content": [{"toolUse": t} for t in tool_uses] or [{"text": "(no tool call)"}],
                    }
                )
                if not tool_uses:
                    state.messages.append(
                        {"role": "user", "content": [{"text": "Respond by calling a tool."}]}
                    )
                    continue
                state.pending_tool_uses = tool_uses
                self.hooks.checkpoint(state.to_json())
            return self._outcome(state)
        except OneCityError as e:
            return self._failure(state, e)

    def _user_prompt(self) -> str:
        return f"Question: {self.question}"

    def _execute_pending(self, state: AgentState) -> None:
        results = []
        for tu in state.pending_tool_uses:
            try:
                content = self._dispatch(state, tu["name"], tu.get("input") or {})
                results.append(
                    {
                        "toolResult": {
                            "toolUseId": tu["toolUseId"],
                            "status": "success",
                            "content": [{"json": content}],
                        }
                    }
                )
            except _ToolError as e:
                results.append(
                    {
                        "toolResult": {
                            "toolUseId": tu["toolUseId"],
                            "status": "error",
                            "content": [{"text": e.message}],
                        }
                    }
                )
            if state.final_answer is not None:
                break
        state.pending_tool_uses = []
        if state.final_answer is None:
            state.messages.append({"role": "user", "content": results})
        self.hooks.checkpoint(state.to_json())

    def _dispatch(self, state: AgentState, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "discover":
            return self._tool_discover(state, str(args.get("query", ""))[:500])
        if name == "describe_table":
            return self._tool_describe(state, str(args.get("table_id", "")))
        if name == "query":
            return self._tool_query(state, args)
        if name == "finish":
            return self._tool_finish(state, args)
        raise _ToolError(f"unknown tool {name}")

    # tools -------------------------------------------------------------------------------------------
    def _tool_discover(self, state: AgentState, query: str) -> dict[str, Any]:
        self._advance(state, "discovering")
        call_no = self.discovery.budget.calls_used + 1
        self._emit_once(
            state,
            f"disc-start-{call_no}",
            "discovery_started",
            {"adapter": self.discovery.name, "call": call_no, "query": query},
        )
        try:
            records = self.discovery.discover(query)
        except OneCityError as e:
            if e.code == ErrorCode.BUDGET_EXHAUSTED:
                raise _ToolError(e.message) from e
            raise
        for r in records:
            if r.source_id not in state.evidence_ids:
                state.evidence_ids.append(r.source_id)
            for t in r.table_ids:
                if t not in state.known_tables:
                    state.known_tables.append(t)
        self._emit_once(
            state,
            f"disc-result-{call_no}",
            "discovery_result",
            {
                "adapter": self.discovery.name,
                "call": call_no,
                "records": len(records),
                "source_ids": [r.source_id for r in records],
                "table_ids": sorted({t for r in records for t in r.table_ids}),
                "tokens": sum(r.tokens for r in records),
                "observed_edges": sum(len(r.relationship_hints) for r in records),
                "sources": [
                    {
                        "source_id": r.source_id,
                        "uri": r.uri,
                        "title": r.title,
                        "kind": r.kind,
                        "excerpt": r.excerpt[:400],
                    }
                    for r in records
                ],
            },
        )
        return {
            "records": [r.to_tool() for r in records],
            "budget": {
                "discover_calls_used": self.discovery.budget.calls_used,
                "discover_calls_max": self.discovery.budget.max_calls,
            },
        }

    def _tool_describe(self, state: AgentState, table_id: str) -> dict[str, Any]:
        self._advance(state, "planning")
        try:
            schema = self.discovery.describe_table(table_id)
        except OneCityError as e:
            raise _ToolError(e.message) from e
        if schema["table_id"] not in state.known_tables:
            state.known_tables.append(schema["table_id"])
        return schema

    def _tool_query(self, state: AgentState, args: dict[str, Any]) -> dict[str, Any]:
        max_sql = self.budget["max_sql_calls"]
        if state.sql_attempts >= max_sql:
            raise _ToolError(f"query budget of {max_sql} executions is exhausted; call finish")
        if state.consecutive_failures >= 2:
            raise _ToolError(
                "repair budget exhausted (one repair per query); call finish with status partial"
            )
        state.sql_attempts += 1
        attempt = state.sql_attempts
        purpose = str(args.get("purpose", ""))[:300]
        self._advance(state, "planning")
        self._emit_once(state, f"plan-{attempt}", "plan_summary", {"attempt": attempt, "summary": purpose})
        sql = str(args.get("sql", ""))
        params = {str(k): str(v) for k, v in (args.get("parameters") or {}).items()}
        try:
            validated = self.validator.validate(sql, params)
        except OneCityError as e:
            state.consecutive_failures += 1
            state.queries.append(
                {
                    "query_id": f"rejected-{attempt}",
                    "requested_engine": self.config.engine,
                    "effective_engine": None,
                    "engine_verified": False,
                    "status": "REJECTED",
                    "wall_ms": None,
                    "sql": sql[:4000],
                    "error_code": str(e.code),
                    "error_message": e.message,
                    "workgroup": None,
                    "engine_verification_status": "unverified",
                }
            )
            self._emit_once(
                state,
                f"q-fail-{attempt}",
                "query_failed",
                {"attempt": attempt, "code": str(e.code), "message": e.message, "submitted": False},
            )
            raise _ToolError(f"SQL rejected before submission: {e.message}") from e
        self.hooks.consume_query_quota()
        self._advance(state, "querying")
        # Deterministic per (run, attempt): a restarted worker re-attaches instead of re-submitting.
        token = f"{self.run_id}-q{attempt:02d}"

        def submitted(query_id: str, rendered: str) -> None:
            self._emit_once(
                state,
                f"q-sub-{attempt}",
                "query_submitted",
                {
                    "attempt": attempt,
                    "query_id": query_id,
                    "engine": self.config.engine,
                    "workgroup": self.config.workgroup,
                    "dialect": self.query.dialect,
                    "logical_sql_hash": validated.logical_sql_hash,
                    "sql": rendered,
                },
            )

        try:
            result = self.query.execute(validated, token, on_submitted=submitted)
        except EngineVerificationError as e:
            state.queries.append(e.result.evidence())
            self._emit_once(
                state,
                f"q-fail-{attempt}",
                "query_failed",
                {
                    "attempt": attempt,
                    "query_id": e.result.query_id,
                    "code": str(e.code),
                    "message": e.message,
                    "effective_engine": e.result.effective_engine,
                },
            )
            raise
        except OneCityError as e:
            self._emit_once(
                state,
                f"q-fail-{attempt}",
                "query_failed",
                {"attempt": attempt, "code": str(e.code), "message": e.message},
            )
            if e.code in FATAL_QUERY_CODES:
                raise
            state.consecutive_failures += 1
            raise _ToolError(e.message) from e
        state.queries.append(result.evidence())
        if result.status != "SUCCEEDED":
            state.consecutive_failures += 1
            self._emit_once(
                state,
                f"q-fail-{attempt}",
                "query_failed",
                {
                    "attempt": attempt,
                    "query_id": result.query_id,
                    "code": result.error_code,
                    "message": result.error_message,
                    "effective_engine": result.effective_engine,
                },
            )
            raise _ToolError(f"query {result.query_id} {result.status}: {result.error_message}")
        state.consecutive_failures = 0
        state.query_rows[result.query_id] = result.rows
        self._emit_once(
            state,
            f"q-done-{attempt}",
            "query_completed",
            {
                "attempt": attempt,
                "query_id": result.query_id,
                "effective_engine": result.effective_engine,
                "engine_verification_status": result.engine_verification_status,
                "workgroup": result.workgroup,
                "row_count": result.row_count,
                "truncated": result.truncated,
                "wall_ms": result.wall_ms,
                "engine_ms": result.engine_ms,
                "scanned_bytes": result.scanned_bytes,
            },
        )
        return {
            "query_id": result.query_id,
            "engine": result.effective_engine,
            "columns": result.columns,
            "column_types": result.column_types,
            "rows": result.rows[:ROWS_TO_MODEL],
            "row_count_preview": min(result.row_count, ROWS_TO_MODEL),
            "row_count": result.row_count,
            "truncation": {
                "result_truncated_at_max_rows": result.truncated,
                "rows_shown_to_model": min(result.row_count, ROWS_TO_MODEL),
            },
            "stats": {"engine_ms": result.engine_ms, "scanned_bytes": result.scanned_bytes},
            "status": result.status,
        }

    def _tool_finish(self, state: AgentState, args: dict[str, Any]) -> dict[str, Any]:
        self._advance(state, "synthesizing")
        state.finish_attempts += 1
        self._emit_once(
            state, f"synth-{state.finish_attempts}", "synthesis_started", {"attempt": state.finish_attempts}
        )
        answer, errors = validate_answer(
            args,
            query_rows=state.query_rows,
            evidence_ids=set(state.evidence_ids),
            known_tables=set(state.known_tables) | set(self.discovery.schema.tables),
        )
        if answer is not None:
            state.final_answer = answer.model_dump()
            return {"accepted": True}
        state.validation_errors = errors
        if state.finish_attempts >= 2:
            raise OneCityError(
                ErrorCode.ANSWER_VALIDATION_FAILED,
                "answer failed validation after one repair: " + "; ".join(errors)[:800],
            )
        raise _ToolError(
            "answer validation failed; repair once and call finish again: " + json.dumps(errors)[:1500]
        )

    # outcomes ----------------------------------------------------------------------------------------
    def _outcome(self, state: AgentState) -> AgentOutcome:
        a = state.final_answer or {}
        status = {"answered": "completed", "abstained": "abstained", "partial": "partial"}[a["status"]]
        return AgentOutcome(
            status=status, answer=a, queries=state.queries, usage=getattr(self.llm, "usage", {})
        )

    def _failure(self, state: AgentState, e: OneCityError) -> AgentOutcome:
        if e.code == ErrorCode.CANCELLED:
            status = "cancelled"
        elif e.code in BLOCKING_CODES:
            status = "blocked"
        else:
            status = "failed"
        return AgentOutcome(
            status=status,
            answer=None,
            queries=state.queries,
            error=e,
            validation_errors=state.validation_errors,
            usage=getattr(self.llm, "usage", {}),
        )


class _ToolError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message
