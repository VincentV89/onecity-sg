"""Message dispatch shared by the SQS worker loop and the local in-process queue."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from onecity_core.queue import WorkQueue
from onecity_core.releases import ReleaseRegistry
from onecity_core.settings import Settings
from onecity_core.store import Store

from onecity_worker.benchmark import BenchmarkExecutor
from onecity_worker.factory import ClientProvider
from onecity_worker.runner import RunExecutor

log = logging.getLogger("onecity.dispatch")


def provider_factory_for(settings: Settings, faults: dict[str, Any] | None = None) -> Callable[[str], Any]:
    if settings.fixture_mode:
        from onecity_worker.mocks import MOCK_ClientProvider

        return lambda release_id: MOCK_ClientProvider(settings, release_id, faults)
    return lambda release_id: ClientProvider(settings)


class Dispatcher:
    def __init__(
        self,
        store: Store,
        settings: Settings,
        registry: ReleaseRegistry,
        queue: WorkQueue | None,
        provider_factory: Callable[[str], Any] | None = None,
    ):
        self.store = store
        self.settings = settings
        self.registry = registry
        pf = provider_factory or provider_factory_for(settings)
        self.runs = RunExecutor(store, settings, registry, pf, queue)
        self.bench = BenchmarkExecutor(store, settings, pf)

    def __call__(self, queue_key: str, message: dict[str, Any]) -> None:
        kind = message.get("kind")
        if kind == "run":
            self.runs.execute(message["run_id"])
        elif kind == "performance":
            job = self.store.get_job(message["job_id"])
            release = self.registry.get(job["release_id"]) if job else None
            if job and release:
                self.bench.execute(message["job_id"], release)
            elif job:
                self.store.update_job(
                    message["job_id"],
                    {
                        "status": "failed",
                        "error": {"code": "RELEASE_NOT_FOUND", "message": "release missing"},
                    },
                )
        else:
            log.error("unknown message kind", extra={"kind": kind})
