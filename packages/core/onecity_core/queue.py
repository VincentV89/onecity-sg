"""Work dispatch. Deployed: one SQS queue per mode (A/B/C/D) plus a PERF queue, each consumed by a worker
service whose IAM role can reach only that mode's workgroup and discovery path. Local dev: in-process pool.
"""

from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

log = logging.getLogger("onecity.queue")

QUEUE_KEYS = ("A", "B", "C", "D", "PERF")


class WorkQueue(ABC):
    @abstractmethod
    def send(self, queue_key: str, message: dict[str, Any]) -> None: ...


class InProcessQueue(WorkQueue):
    """Bounded thread pool; pool size = global active run limit. Dev/test only."""

    def __init__(self, handler: Callable[[str, dict[str, Any]], None] | None = None, workers: int = 4):
        self._handler = handler
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="onecity-worker")
        self.futures: list[Future] = []
        self.sent: list[tuple[str, dict[str, Any]]] = []

    def bind(self, handler: Callable[[str, dict[str, Any]], None]) -> None:
        self._handler = handler

    def send(self, queue_key, message):
        if queue_key not in QUEUE_KEYS:
            raise ValueError(queue_key)
        self.sent.append((queue_key, message))
        if self._handler is None:
            return
        handler = self._handler

        def run() -> None:
            try:
                handler(queue_key, message)
            except Exception:
                log.exception("in-process worker failed", extra={"queue": queue_key})

        self.futures.append(self._pool.submit(run))

    def drain(self, timeout: float = 60.0) -> None:
        # Handlers may enqueue follow-ups (sequential compare); loop until quiescent.
        seen = 0
        while seen < len(self.futures):
            batch = self.futures[seen:]
            seen = len(self.futures)
            for f in batch:
                f.result(timeout=timeout)


class SqsQueue(WorkQueue):
    def __init__(self, queue_urls: dict[str, str], region: str, sqs: Any = None):
        import boto3

        missing = [k for k in QUEUE_KEYS if k not in queue_urls]
        if missing:
            raise RuntimeError(f"missing queue urls for {missing}")
        self._urls = queue_urls
        self._sqs = sqs or boto3.client("sqs", region_name=region)

    def send(self, queue_key, message):
        self._sqs.send_message(QueueUrl=self._urls[queue_key], MessageBody=json.dumps(message))
