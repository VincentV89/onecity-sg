"""Wire contracts for OneCity SG.

The JSON-formatted `contracts/openapi.yaml` and `contracts/event.schema.json` are the source of truth;
these Pydantic models mirror them and `tests/unit/test_contracts.py` asserts they stay aligned.
"""

from onecity_contracts.errors import ErrorCode, OneCityError
from onecity_contracts.models import (
    TERMINAL_RUN_STATUSES,
    Answer,
    Citation,
    CompareRequest,
    EffectiveConfig,
    ErrorBody,
    EventType,
    Job,
    Metric,
    PerformanceRequest,
    QueryEvidence,
    Run,
    RunEvent,
    RunRequest,
    RunStatus,
)

__all__ = [
    "TERMINAL_RUN_STATUSES",
    "Answer",
    "Citation",
    "CompareRequest",
    "EffectiveConfig",
    "ErrorBody",
    "ErrorCode",
    "EventType",
    "Job",
    "Metric",
    "OneCityError",
    "PerformanceRequest",
    "QueryEvidence",
    "Run",
    "RunEvent",
    "RunRequest",
    "RunStatus",
]
