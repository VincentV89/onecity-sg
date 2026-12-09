"""Run executor: claim -> build adapters from the frozen RunConfig -> bounded agent -> exactly-once finalize.

Shared by the deployed SQS workers (one per mode) and the local in-process queue. Heartbeat lease keeps a
claim alive; a crashed worker's run is re-claimed after lease expiry and resumes from its checkpoint.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from onecity_contracts.errors import BLOCKING_CODES, ErrorCode, OneCityError
from onecity_core.queue import WorkQueue
from onecity_core.redaction import redact
from onecity_core.releases import ReleaseRegistry
from onecity_core.runconfig import RunConfig
from onecity_core.settings import Settings
from onecity_core.store import TERMINAL, Store
from onecity_core.timeutil import monotonic_ms, utc_now_iso, utc_today

from onecity_worker.agent.orchestrator import AgentOrchestrator, AgentOutcome, AgentState
from onecity_worker.factory import ClientProvider, build_adapters
from onecity_worker.instrumentation import assert_isolation

log = logging.getLogger("onecity.worker")
LEASE_S = 60
TERMINAL_EVENT = {
    "completed": "completed",
    "abstained": "abstained",
    "partial": "partial",
    "failed": "failed",
    "cancelled": "cancelled",
    "blocked": "blocked",
}


class _Hooks:
    def __init__(self, store: Store, run_id: str, worker_id: str, owner: str, settings: Settings):
        self.store, self.run_id, self.worker_id, self.owner, self.settings = (
            store,
            run_id,
            worker_id,
            owner,
            settings,
        )
        self.checkpoint_key = f"checkpoints/{run_id}.json"
        self._last_hb = 0.0

    def emit(self, type_: str, payload: dict[str, Any]) -> None:
        self.store.append_event(self.run_id, type_, redact(payload))

    def set_status(self, status: str) -> None:
        self.store.update_run(self.run_id, {"status": status})

    def is_cancelled(self) -> bool:
        run = self.store.get_run(self.run_id)
        return bool(run and run.get("cancel_requested"))

    def checkpoint(self, state: dict[str, Any]) -> None:
        self.store.put_blob(self.checkpoint_key, json.dumps(state, default=str).encode())
        self.store.update_run(self.run_id, {"checkpoint_key": self.checkpoint_key})
        self.heartbeat()

    def consume_query_quota(self) -> None:
        used = self.store.add_daily_queries(self.owner, utc_today(), 1)
        if used > self.settings.daily_queries_per_user:
            raise OneCityError(ErrorCode.QUOTA_EXCEEDED, "daily query quota exhausted during run")

    def heartbeat(self) -> None:
        now = time.monotonic()
        if now - self._last_hb > 10:
            self.store.heartbeat(self.run_id, self.worker_id, LEASE_S)
            self._last_hb = now


class RunExecutor:
    def __init__(
        self,
        store: Store,
        settings: Settings,
        registry: ReleaseRegistry,
        provider_factory: Callable[[str], ClientProvider],
        queue: WorkQueue | None = None,
        worker_id: str | None = None,
    ):
        self.store = store
        self.settings = settings
        self.registry = registry
        self.provider_factory = provider_factory
        self.queue = queue
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"

    # ---------------------------------------------------------------------------------------------------
    def execute(self, run_id: str) -> str | None:
        run = self.store.get_run(run_id)
        if run is None or run["status"] in TERMINAL:
            return run["status"] if run else None
        if not self.store.claim_run(run_id, self.worker_id, LEASE_S):
            log.info("run already claimed", extra={"run_id": run_id})
            return None
        run = self.store.get_run(run_id)
        config = RunConfig.from_record(run["config"])
        if self.settings.worker_mode not in {"ALL", config.mode_id}:
            # Defence in depth: a mode worker never executes another mode's run.
            self._finalize(
                run,
                "failed",
                error=OneCityError(
                    ErrorCode.CROSS_PATH_CALL, f"worker {self.settings.worker_mode} got mode {config.mode_id}"
                ),
            )
            return "failed"
        hooks = _Hooks(self.store, run_id, self.worker_id, run["owner"], self.settings)
        stop = threading.Event()
        hb = threading.Thread(target=self._heartbeat_loop, args=(run_id, stop), daemon=True)
        hb.start()
        worker_start = monotonic_ms()
        try:
            outcome, counters, discovery_trace = self._run_agent(run, config, hooks)
        except OneCityError as e:
            outcome, counters, discovery_trace = (
                AgentOutcome(
                    status="blocked" if e.code in BLOCKING_CODES else "failed",
                    answer=None,
                    queries=[],
                    error=e,
                ),
                {},
                None,
            )
        except Exception as e:  # never leave a run non-terminal; surface as typed internal failure
            log.exception("run crashed", extra={"run_id": run_id})
            outcome, counters, discovery_trace = (
                AgentOutcome(
                    status="failed",
                    answer=None,
                    queries=[],
                    error=OneCityError(ErrorCode.INTERNAL, type(e).__name__),
                ),
                {},
                None,
            )
        finally:
            stop.set()
        violations = assert_isolation(config.context_enabled, config.duckdb_enabled, counters)
        if violations:
            outcome = AgentOutcome(
                status="failed",
                answer=None,
                queries=outcome.queries,
                error=OneCityError(ErrorCode.CROSS_PATH_CALL, "; ".join(violations)),
            )
        timeline = {
            "worker_ms": round(monotonic_ms() - worker_start, 1),
            "worker_id": self.worker_id,
            "attempt": run.get("attempt", 1),
            "llm_usage": outcome.usage,
            "queue_wait_ms": None,
        }
        self._finalize(
            run,
            outcome.status,
            answer=outcome.answer,
            queries=outcome.queries,
            error=outcome.error,
            counters=counters,
            discovery=discovery_trace,
            timeline=timeline,
            validation_errors=outcome.validation_errors,
        )
        return outcome.status

    def _heartbeat_loop(self, run_id: str, stop: threading.Event) -> None:
        while not stop.wait(15):
            self.store.heartbeat(run_id, self.worker_id, LEASE_S)

    def _run_agent(self, run: dict[str, Any], config: RunConfig, hooks: _Hooks):
        release = self.registry.get(config.release_id)
        if release is None or release.dataset_hash != config.dataset_hash:
            raise OneCityError(
                ErrorCode.RELEASE_NOT_FOUND, "frozen release missing or changed since submission"
            )
        provider = self.provider_factory(config.release_id)
        adapters = build_adapters(config, release, self.settings, provider, hooks.is_cancelled)
        state = None
        if int(run.get("attempt", 1)) > 1 and run.get("checkpoint_key"):
            blob = self.store.get_blob(run["checkpoint_key"])
            if blob:
                state = AgentState.from_json(json.loads(blob))
                log.info("resuming run from checkpoint", extra={"run_id": run["run_id"], "turn": state.turn})
        accepted_mono = float(run.get("accepted_epoch", time.time()))
        remaining = config.budget["run_seconds"] - max(0.0, time.time() - accepted_mono)
        orchestrator = AgentOrchestrator(
            run_id=run["run_id"],
            question=run["question"],
            config=config,
            release_parameters=release.parameters(),
            discovery=adapters.discovery,
            query=adapters.query,
            validator=adapters.validator,
            llm=adapters.llm,
            hooks=hooks,
            deadline_monotonic=time.monotonic() + max(1.0, remaining),
        )
        outcome = orchestrator.run(state)
        trace = {
            "adapter": adapters.discovery.name,
            "calls": adapters.discovery.trace.calls,
            "budget": {
                "calls_used": adapters.discovery.budget.calls_used,
                "records_returned": adapters.discovery.budget.records_returned,
                "tokens_returned": adapters.discovery.budget.tokens_returned,
            },
            "evidence": [
                {
                    "source_id": r.source_id,
                    "uri": r.uri,
                    "title": r.title,
                    "kind": r.kind,
                    "excerpt": r.excerpt[:600],
                    "table_ids": r.table_ids,
                    "relationship_hints": r.relationship_hints,
                    "observed_graph_ids": r.observed_graph_ids,
                }
                for r in adapters.discovery.seen_source_ids.values()
            ],
            "schema_source": adapters.schema.source,
        }
        return outcome, adapters.counters.snapshot(), trace

    # ---------------------------------------------------------------------------------------------------
    def _finalize(
        self,
        run: dict[str, Any],
        status: str,
        *,
        answer=None,
        queries=None,
        error=None,
        counters=None,
        discovery=None,
        timeline=None,
        validation_errors=None,
    ) -> None:
        accepted = float(run.get("accepted_epoch", time.time()))
        err = None
        if error is not None:
            err = {"code": str(error.code), "message": error.message, "retryable": error.retryable}
            if validation_errors:
                err["validation_errors"] = validation_errors[:20]
        fields = {
            "answer": answer,
            "queries": redact(queries or []),
            "error": err,
            "end_to_end_ms": round((time.time() - accepted) * 1000, 1),
            "completed_at": utc_now_iso(),
            "path_counters": counters or {},
            "discovery": redact(discovery) if discovery else None,
            "timeline": timeline or {},
            "accuracy_status": "pending_offline_scoring" if run.get("gold_id") else "not_evaluated",
        }
        if not self.store.finalize_run(run["run_id"], status, fields):
            log.info("run already terminal; finalize skipped", extra={"run_id": run["run_id"]})
            return
        # Structured line consumed by CloudWatch metric filters (FailedRuns / ThrottledRuns alarms).
        log.info(
            "run finalized",
            extra={
                "event": "run_finalized",
                "run_id": run["run_id"],
                "status": status,
                "error_code": err["code"] if err else None,
                "mode_id": run["config"]["mode_id"],
                "end_to_end_ms": fields["end_to_end_ms"],
            },
        )
        payload: dict[str, Any] = {"status": status}
        if err:
            payload["error"] = {k: err[k] for k in ("code", "message", "retryable")}
        if answer:
            payload["answer_status"] = answer.get("status")
        self.store.append_event(run["run_id"], TERMINAL_EVENT[status], payload)
        if run.get("holds_slot"):
            self.store.release_user_slot(run["owner"])
        if run.get("job_id"):
            from onecity_worker.jobs import on_child_terminal

            on_child_terminal(self.store, self.queue, run["job_id"], run["run_id"])

    def fail_exhausted(self, run_id: str, reason: str) -> None:
        """Called when the queue redelivery budget is exhausted (DLQ path): store one typed terminal state."""
        run = self.store.get_run(run_id)
        if run and run["status"] not in TERMINAL:
            self._finalize(run, "failed", error=OneCityError(ErrorCode.INTERNAL, reason))
