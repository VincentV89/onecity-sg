"""Pydantic mirrors of contracts/openapi.yaml and contracts/event.schema.json.

Request models are strict: booleans must be real JSON booleans (no "true", 1, null coercion), unknown
fields are rejected (openapi `additionalProperties: false`). Response models may carry additive fields
documented in docs/adr/0008-additive-effective-config-fields.md.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

MAX_QUESTION_CHARS = 2000


class RunStatus(StrEnum):
    accepted = "accepted"
    queued = "queued"
    discovering = "discovering"
    planning = "planning"
    querying = "querying"
    synthesizing = "synthesizing"
    completed = "completed"
    abstained = "abstained"
    partial = "partial"
    failed = "failed"
    cancelled = "cancelled"
    blocked = "blocked"


TERMINAL_RUN_STATUSES = frozenset(
    {
        RunStatus.completed,
        RunStatus.abstained,
        RunStatus.partial,
        RunStatus.failed,
        RunStatus.cancelled,
        RunStatus.blocked,
    }
)


class EventType(StrEnum):
    accepted = "accepted"
    queued = "queued"
    discovery_started = "discovery_started"
    discovery_result = "discovery_result"
    plan_summary = "plan_summary"
    query_submitted = "query_submitted"
    query_completed = "query_completed"
    query_failed = "query_failed"
    synthesis_started = "synthesis_started"
    completed = "completed"
    abstained = "abstained"
    partial = "partial"
    blocked = "blocked"
    failed = "failed"
    cancelled = "cancelled"


TERMINAL_EVENT_TYPES = frozenset(
    {
        EventType.completed,
        EventType.abstained,
        EventType.partial,
        EventType.blocked,
        EventType.failed,
        EventType.cancelled,
    }
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RunRequest(_Strict):
    question: StrictStr = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    release_id: StrictStr = Field(min_length=1)
    context_enabled: StrictBool
    duckdb_enabled: StrictBool
    gold_id: StrictStr | None = None


class CompareRequest(_Strict):
    question: StrictStr = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    release_id: StrictStr
    gold_id: StrictStr | None = None
    execution: Literal["sequential", "parallel"] = "sequential"
    seed: StrictInt = 20261209


class PerformanceRequest(_Strict):
    release_id: StrictStr
    workload_ids: list[StrictStr] = Field(min_length=1)
    repetitions: StrictInt = Field(ge=1, le=100)
    seed: StrictInt = 20261209


class ErrorBody(BaseModel):
    code: str
    message: str
    retryable: bool = False


class EffectiveConfig(BaseModel):
    context_enabled: bool
    duckdb_enabled: bool
    mode_id: Literal["A", "B", "C", "D"]
    engine: Literal["Athena engine version 3", "DuckDB"]
    workgroup: str
    release_id: str
    model_id: str
    prompt_hash: str
    dataset_hash: str
    discovery_digest: str | None = None
    # Additive fields (ADR-0008)
    discovery: Literal["glue_bm25", "aws_context"]
    prompt_version: str
    model_settings: dict[str, Any]
    budgets: dict[str, int]
    baseline_index_digest: str | None = None
    context_id: str | None = None
    context_manifest_digest: str | None = None
    corpus_digest: str
    requested_at: str
    execution_kind: Literal["interactive", "compare_child", "evaluation", "smoke"]
    common_settings_hash: str
    run_config_hash: str


class QueryEvidence(BaseModel):
    query_id: str
    requested_engine: str
    effective_engine: str | None
    engine_verified: bool
    status: str
    wall_ms: float | None
    sql: str
    logical_sql_hash: str | None = None
    workgroup: str | None = None
    engine_ms: float | None = None
    queue_ms: float | None = None
    service_ms: float | None = None
    planning_ms: float | None = None
    fetch_ms: float | None = None
    scanned_bytes: float | None = None
    estimated_cost_usd: float | None = None
    # Additive
    engine_verification_status: Literal["verified", "mismatch", "unverified"] = "unverified"
    selected_engine: str | None = None
    dialect: str | None = None
    rendered_sql_hash: str | None = None
    row_count: int | None = None
    truncated: bool | None = None
    error_code: str | None = None
    error_message: str | None = None
    metrics_null_reasons: dict[str, str] = Field(default_factory=dict)


class Metric(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str
    value: float | int | str | None
    unit: str
    period: str
    query_id: str


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str
    uri: str
    title: str
    query_id: str | None = None


class AnswerTable(BaseModel):
    model_config = ConfigDict(extra="forbid")
    columns: list[str]
    rows: list[list[Any]]
    query_id: str | None = None


class AnswerChart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["bar", "line"]
    dimension: str
    measure: str


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["answered", "abstained", "partial"]
    summary: str
    metrics: list[Metric]
    table: AnswerTable | None = None
    chart: AnswerChart | None = None
    citations: list[Citation]
    assumptions: list[str]
    limitations: list[str]
    discovered_table_ids: list[str]
    query_ids: list[str]
    suggested_alternative: str | None = None


class Run(BaseModel):
    run_id: str
    status: RunStatus
    config: EffectiveConfig
    queries: list[QueryEvidence]
    answer: Answer | None
    accuracy: float | None = Field(default=None, ge=0, le=1)
    end_to_end_ms: float | None = None
    error: ErrorBody | None = None
    # Additive
    question: str
    gold_id: str | None = None
    job_id: str | None = None
    created_at: str
    completed_at: str | None = None
    accuracy_status: Literal["not_evaluated", "pending_offline_scoring", "scored"] = "not_evaluated"
    discovery: dict[str, Any] | None = None
    path_counters: dict[str, int] = Field(default_factory=dict)
    timeline: dict[str, Any] = Field(default_factory=dict)
    fixture_mode: bool = False


class Job(BaseModel):
    job_id: str
    status: str
    run_ids: list[str]
    report_uri: str | None = None
    # Additive
    kind: Literal["compare", "performance"]
    execution: str | None = None
    seed: int | None = None
    order: list[str] | None = None
    benchmark: bool | None = None
    label: str | None = None
    created_at: str
    summary: dict[str, Any] | None = None
    error: ErrorBody | None = None


class RunEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str
    sequence: int = Field(ge=1)
    timestamp: str
    type: EventType
    payload: dict[str, Any]
