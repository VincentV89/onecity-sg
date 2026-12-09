"""Typed failure codes. A failure is never rewritten as success and never triggers a fallback path."""

from enum import StrEnum


class ErrorCode(StrEnum):
    # Request / contract
    VALIDATION_FAILED = "VALIDATION_FAILED"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    RELEASE_NOT_FOUND = "RELEASE_NOT_FOUND"
    GOLD_CASE_NOT_FOUND = "GOLD_CASE_NOT_FOUND"
    # Controls
    RATE_LIMITED = "RATE_LIMITED"
    QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
    KILL_SWITCH_ACTIVE = "KILL_SWITCH_ACTIVE"
    # Dependencies (typed, no fallback)
    CONTEXT_UNAVAILABLE = "CONTEXT_UNAVAILABLE"
    ENGINE_UNAVAILABLE = "ENGINE_UNAVAILABLE"
    ENGINE_MISMATCH = "ENGINE_MISMATCH"
    ENGINE_UNVERIFIED = "ENGINE_UNVERIFIED"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    THROTTLED = "THROTTLED"
    DEPENDENCY_ACCESS_DENIED = "DEPENDENCY_ACCESS_DENIED"
    # Agent / query
    SQL_REJECTED = "SQL_REJECTED"
    QUERY_FAILED = "QUERY_FAILED"
    QUERY_TIMEOUT = "QUERY_TIMEOUT"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    RUN_TIMEOUT = "RUN_TIMEOUT"
    ANSWER_VALIDATION_FAILED = "ANSWER_VALIDATION_FAILED"
    CROSS_PATH_CALL = "CROSS_PATH_CALL"
    CANCELLED = "CANCELLED"
    INTERNAL = "INTERNAL"


# Codes that put a run in `blocked` (dependency not available) rather than `failed`.
BLOCKING_CODES = frozenset(
    {
        ErrorCode.CONTEXT_UNAVAILABLE,
        ErrorCode.ENGINE_UNAVAILABLE,
        ErrorCode.MODEL_UNAVAILABLE,
        ErrorCode.DEPENDENCY_ACCESS_DENIED,
        ErrorCode.KILL_SWITCH_ACTIVE,
    }
)


class OneCityError(Exception):
    """Base typed error carried through adapters, worker and API."""

    def __init__(self, code: ErrorCode, message: str, *, retryable: bool = False, http_status: int = 500):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.retryable = retryable
        self.http_status = http_status

    def to_body(self) -> dict:
        return {"code": str(self.code), "message": self.message, "retryable": self.retryable}
