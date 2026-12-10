"""SQS worker entrypoint: `python -m onecity_worker.main` (one ECS service per queue key A/B/C/D/PERF).

At-least-once delivery: a message is deleted only after the run reaches a terminal state or is already
claimed elsewhere; visibility is extended while running; after MAX_RECEIVES deliveries the run is finalized
as failed (typed) and the message is left for the DLQ redrive policy.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time

import boto3
from onecity_core.logging_setup import configure_logging
from onecity_core.queue import SqsQueue
from onecity_core.releases import ReleaseRegistry
from onecity_core.settings import load_settings
from onecity_core.store import build_store

from onecity_worker.dispatch import Dispatcher

log = logging.getLogger("onecity.worker.main")
MAX_RECEIVES = 3
VISIBILITY_S = 120


def main() -> None:
    configure_logging(os.environ.get("LOG_LEVEL", "INFO"))
    settings = load_settings()
    queue_key = settings.worker_mode
    store = build_store(settings)
    queue = SqsQueue(
        settings.mode_queue_urls | ({"PERF": settings.perf_queue_url} if settings.perf_queue_url else {}),
        settings.region,
    )
    url = (settings.mode_queue_urls | {"PERF": settings.perf_queue_url or ""})[queue_key]
    dispatcher = Dispatcher(store, settings, ReleaseRegistry(settings), queue)
    sqs = boto3.client("sqs", region_name=settings.region)
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    log.info("worker started", extra={"queue": queue_key})
    while not stopping.is_set():
        res = sqs.receive_message(
            QueueUrl=url,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=20,
            VisibilityTimeout=VISIBILITY_S,
            AttributeNames=["ApproximateReceiveCount"],
        )
        for msg in res.get("Messages", []):
            body = json.loads(msg["Body"])
            receives = int(msg["Attributes"].get("ApproximateReceiveCount", "1"))
            if receives > MAX_RECEIVES and body.get("kind") == "run":
                dispatcher.runs.fail_exhausted(
                    body["run_id"], f"worker delivery attempts exhausted ({receives})"
                )
                sqs.delete_message(QueueUrl=url, ReceiptHandle=msg["ReceiptHandle"])
                continue
            done = threading.Event()

            def extend(handle: str = msg["ReceiptHandle"], done: threading.Event = done) -> None:
                while not done.wait(VISIBILITY_S / 2):
                    sqs.change_message_visibility(
                        QueueUrl=url, ReceiptHandle=handle, VisibilityTimeout=VISIBILITY_S
                    )

            t = threading.Thread(target=extend, daemon=True)
            t.start()
            try:
                dispatcher(queue_key, body)
                sqs.delete_message(QueueUrl=url, ReceiptHandle=msg["ReceiptHandle"])
            except Exception:
                log.exception("message handling failed; will be redelivered", extra={"queue": queue_key})
            finally:
                done.set()
        time.sleep(0.1)


if __name__ == "__main__":
    main()
