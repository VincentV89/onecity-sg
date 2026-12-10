"""Trace redaction applied before persistence and logging (specs/03, specs/12).

Removes AWS credentials, LTA AccountKey values, presigned URL query strings and bearer tokens.
"""

from __future__ import annotations

import re
from typing import Any

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Presigned S3 / CloudFront URL query strings: keep the path, drop the signature.
    (
        re.compile(
            r"(https?://[^\s\"'?]+)\?[^\s\"']*(X-Amz-Signature|X-Amz-Credential|Signature=|Key-Pair-Id)[^\s\"']*",
            re.IGNORECASE,
        ),
        r"\1?[REDACTED_PRESIGNED_QUERY]",
    ),
    (re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"), "[REDACTED_AWS_ACCESS_KEY]"),
    (
        re.compile(
            r"(?i)(aws_secret_access_key|secretaccesskey|aws_session_token|sessiontoken)"
            r"([\"'\s:=]+)[A-Za-z0-9/+=]{16,}"
        ),
        r"\1\2[REDACTED]",
    ),
    (re.compile(r"(?i)(accountkey[\"']?\s*[:=]\s*[\"']?)[A-Za-z0-9+/=_\-]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9\-_\.=]{20,}"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)(x-amz-security-token[=:]\s*)[A-Za-z0-9/+=%]{16,}"), r"\1[REDACTED]"),
]

SENSITIVE_KEYS = frozenset(
    {
        "accountkey",
        "authorization",
        "password",
        "secret",
        "token",
        "x-api-key",
        "aws_secret_access_key",
        "aws_session_token",
        "client_secret",
    }
)


def redact_text(text: str) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


def redact(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if isinstance(k, str) and k.lower() in SENSITIVE_KEYS:
                out[k] = "[REDACTED]"
            else:
                out[k] = redact(v)
        return out
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return value


LEAK_PATTERNS = [
    re.compile(r"X-Amz-Signature", re.IGNORECASE),
    re.compile(r"X-Amz-Credential", re.IGNORECASE),
    re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"(?i)accountkey[\"']?\s*[:=]\s*[\"']?(?!\[REDACTED)[A-Za-z0-9+/=_\-]{8,}"),
]


def find_leaks(text: str) -> list[str]:
    return [p.pattern for p in LEAK_PATTERNS if p.search(text)]
