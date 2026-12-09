"""LLM client: Amazon Bedrock Converse with one pinned model/inference profile. No fallback model, ever."""

from __future__ import annotations

import random
import time
from abc import ABC, abstractmethod
from typing import Any

from onecity_contracts.errors import ErrorCode, OneCityError

THROTTLE_CODES = {
    "ThrottlingException",
    "TooManyRequestsException",
    "ServiceUnavailableException",
    "ModelNotReadyException",
}


class LLMClient(ABC):
    model_id: str

    @abstractmethod
    def converse(
        self, *, system: list[dict[str, Any]], messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Return a Converse-shaped response: {"output": {"message": ...}, "stopReason": ..., "usage": ...}."""


class BedrockLLM(LLMClient):
    def __init__(
        self, client: Any, model_id: str, max_tokens: int = 2000, max_retries: int = 2, sleep=time.sleep
    ):
        self._client = client
        self.model_id = model_id
        self._max_tokens = max_tokens
        self._max_retries = max_retries
        self._sleep = sleep
        self.usage = {"inputTokens": 0, "outputTokens": 0, "calls": 0}

    def converse(self, *, system, messages, tools):
        for attempt in range(self._max_retries + 1):
            try:
                # temperature is omitted and toolChoice is "auto": the pinned Opus 5.5 profile rejects
                # temperature and toolChoice any/tool (preflight evidence, ADR-0012).
                res = self._client.converse(
                    modelId=self.model_id,
                    system=system,
                    messages=messages,
                    toolConfig={"tools": tools, "toolChoice": {"auto": {}}},
                    inferenceConfig={"maxTokens": self._max_tokens},
                )
                u = res.get("usage", {})
                self.usage["inputTokens"] += int(u.get("inputTokens", 0))
                self.usage["outputTokens"] += int(u.get("outputTokens", 0))
                self.usage["calls"] += 1
                return res
            except Exception as e:
                code = (getattr(e, "response", None) or {}).get("Error", {}).get("Code")
                if code in THROTTLE_CODES and attempt < self._max_retries:
                    self._sleep(min(8.0, 1.0 * 2**attempt) * (0.5 + random.random() / 2))
                    continue
                if code in THROTTLE_CODES:
                    raise OneCityError(
                        ErrorCode.THROTTLED, "Bedrock throttled after retries", retryable=True
                    ) from e
                if code in {"AccessDeniedException", "ResourceNotFoundException"}:
                    raise OneCityError(
                        ErrorCode.MODEL_UNAVAILABLE, f"model {self.model_id} unavailable: {code}"
                    ) from e
                raise OneCityError(
                    ErrorCode.MODEL_UNAVAILABLE, f"Bedrock error {code or type(e).__name__}"
                ) from e
        raise AssertionError("unreachable")
