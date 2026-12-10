"""Structured JSON logging with redaction (CloudWatch-friendly; run_id/phase as fields)."""

from __future__ import annotations

import json
import logging
import sys

from onecity_core.redaction import redact, redact_text

_RESERVED = set(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
        }
        extras = {k: v for k, v in vars(record).items() if k not in _RESERVED}
        payload.update(redact(extras))
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # Never log request bodies/URLs from HTTP clients (LTA signed links).
    for noisy in ("botocore", "boto3", "urllib3", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
