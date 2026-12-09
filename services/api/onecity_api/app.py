"""FastAPI application implementing contracts/openapi.yaml under /api/v1."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from onecity_contracts.errors import ErrorCode, OneCityError
from onecity_contracts.models import (
    TERMINAL_EVENT_TYPES,
    CompareRequest,
    EffectiveConfig,
    Job,
    PerformanceRequest,
    QueryEvidence,
    Run,
    RunRequest,
)
from onecity_core.hashing import sha256_json
from onecity_core.modes import ENGINE_DUCKDB, ENGINE_V3, mode_by_id
from onecity_core.queue import InProcessQueue, SqsQueue, WorkQueue
from onecity_core.releases import Release, ReleaseRegistry
from onecity_core.runconfig import RunConfig, resolve_run_config
from onecity_core.settings import Settings, load_settings
from onecity_core.store import TERMINAL, Store, build_store
from onecity_core.timeutil import utc_now_iso, utc_today

from onecity_api.auth import Authenticator, Principal
from onecity_api.export import provenance, run_csv, samples_csv, to_csv
from onecity_api.health import HealthChecker

log = logging.getLogger("onecity.api")
PUBLIC_QUESTIONS = Path(__file__).with_name("public_questions.json")
SSE_POLL_S = 0.25
SSE_KEEPALIVE_S = 10.0


def _err(code: ErrorCode, message: str, status: int, retryable: bool = False, headers: dict | None = None):
    return JSONResponse(
        {"code": str(code), "message": message, "retryable": retryable}, status_code=status, headers=headers
    )


class Api:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        queue: WorkQueue,
        registry: ReleaseRegistry,
        health: HealthChecker,
    ):
        self.settings, self.store, self.queue, self.registry, self.health = (
            settings,
            store,
            queue,
            registry,
            health,
        )
        self.auth = Authenticator(settings)
        path = Path(settings.public_questions_path) if settings.public_questions_path else PUBLIC_QUESTIONS
        self.questions = {q["id"]: q for q in json.loads(path.read_text())["questions"]}

    # ---- helpers ---------------------------------------------------------------------------------------
    def owned_run(self, run_id: str, p: Principal) -> dict[str, Any]:
        run = self.store.get_run(run_id) if len(run_id) <= 64 else None
        if run is None or run["owner"] != p.user_id:
            raise OneCityError(ErrorCode.NOT_FOUND, "run not found", http_status=404)
        return run

    def owned_job(self, job_id: str, p: Principal) -> dict[str, Any]:
        job = self.store.get_job(job_id) if len(job_id) <= 64 else None
        if job is None or job["owner"] != p.user_id:
            raise OneCityError(ErrorCode.NOT_FOUND, "job not found", http_status=404)
        return job

    def release(self, release_id: str) -> Release:
        r = self.registry.get(release_id)
        if r is None or not r.frozen:
            raise OneCityError(
                ErrorCode.RELEASE_NOT_FOUND, f"release {release_id} is not a frozen release", http_status=422
            )
        return r

    def check_gold(self, gold_id: str | None, release: Release) -> None:
        if gold_id is None:
            return
        if gold_id not in self.questions:
            raise OneCityError(ErrorCode.GOLD_CASE_NOT_FOUND, f"unknown gold case {gold_id}", http_status=422)
        if gold_id in {d["id"] for d in release.manifest.get("disabled_cases", [])}:
            raise OneCityError(
                ErrorCode.GOLD_CASE_NOT_FOUND,
                f"gold case {gold_id} is disabled for this release",
                http_status=422,
            )

    def controls(self, p: Principal) -> None:
        if self.store.get_flag("kill_switch"):
            raise OneCityError(
                ErrorCode.KILL_SWITCH_ACTIVE,
                "new runs are disabled by the operator kill switch",
                http_status=503,
            )
        used = self.store.get_daily_queries(p.user_id, utc_today())
        if used >= self.settings.daily_queries_per_user:
            reset = (datetime.now(UTC) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            raise _RateLimited(
                ErrorCode.QUOTA_EXCEEDED,
                f"daily query quota of {self.settings.daily_queries_per_user} reached; resets "
                f"{reset.isoformat().replace('+00:00', 'Z')}",
                retry_after=int((reset - datetime.now(UTC)).total_seconds()),
            )

    def idempotent(self, p: Principal, key: str | None, kind: str, body: dict[str, Any], new_id: str):
        if not key or len(key) > 128:
            raise OneCityError(
                ErrorCode.VALIDATION_FAILED,
                "Idempotency-Key header (1-128 chars) is required",
                http_status=422,
            )
        h = sha256_json({"kind": kind, "body": body})
        existing = self.store.put_idempotency(p.user_id, key, h, {"type": kind, "id": new_id})
        if existing is None:
            return None
        if existing["payload_hash"] != h:
            raise OneCityError(
                ErrorCode.IDEMPOTENCY_CONFLICT,
                "Idempotency-Key reused with a different payload",
                http_status=409,
            )
        return existing["id"]

    def readiness_error(self, cfg: RunConfig, release: Release) -> OneCityError | None:
        if cfg.context_enabled and self.health.context(release)["status"] != "ok":
            return OneCityError(
                ErrorCode.CONTEXT_UNAVAILABLE,
                "AWS Context is not available for this release; modes A and C are unaffected",
            )
        engine = ENGINE_DUCKDB if cfg.duckdb_enabled else ENGINE_V3
        if self.health.workgroup(engine)["status"] != "ok":
            return OneCityError(
                ErrorCode.ENGINE_UNAVAILABLE,
                f"{engine} workgroup is not available; modes using the other engine are unaffected",
            )
        return None

    def create_run(
        self,
        p: Principal,
        question: str,
        release: Release,
        ctx: bool,
        duck: bool,
        gold_id: str | None,
        execution_kind: str,
        *,
        job_id: str | None = None,
        holds_slot: bool,
        requested_at: str,
        run_id: str | None = None,
        enqueue: bool = True,
    ) -> dict[str, Any]:
        cfg = resolve_run_config(
            context_enabled=ctx,
            duckdb_enabled=duck,
            release=release,
            settings=self.settings,
            execution_kind=execution_kind,
            requested_at=requested_at,
        )
        run_id = run_id or uuid.uuid4().hex
        rec = {
            "run_id": run_id,
            "owner": p.user_id,
            "status": "accepted",
            "question": question,
            "gold_id": gold_id,
            "job_id": job_id,
            "config": cfg.to_record(),
            "created_at": utc_now_iso(),
            "accepted_epoch": time.time(),
            "queries": [],
            "answer": None,
            "error": None,
            "holds_slot": holds_slot,
            "fixture_mode": self.settings.fixture_mode,
            "accuracy_status": "pending_offline_scoring" if gold_id else "not_evaluated",
        }
        self.store.create_run(rec)
        self.store.append_event(
            run_id,
            "accepted",
            {
                "mode_id": cfg.mode_id,
                "context_enabled": ctx,
                "duckdb_enabled": duck,
                "release_id": release.release_id,
            },
        )
        blocked = self.readiness_error(cfg, release)
        if blocked is not None:
            self.store.finalize_run(run_id, "blocked", {"error": blocked.to_body(), "end_to_end_ms": 0.0})
            self.store.append_event(run_id, "blocked", {"status": "blocked", "error": blocked.to_body()})
            if holds_slot:
                self.store.release_user_slot(p.user_id)
        elif enqueue:
            self.store.update_run(run_id, {"status": "queued"}, if_status_in={"accepted"})
            self.store.append_event(run_id, "queued", {"queue": cfg.mode_id})
            self.queue.send(cfg.mode_id, {"kind": "run", "run_id": run_id})
        return self.store.get_run(run_id)


class _RateLimited(OneCityError):
    def __init__(self, code: ErrorCode, message: str, retry_after: int):
        super().__init__(code, message, retryable=True, http_status=429)
        self.retry_after = retry_after


def run_view(run: dict[str, Any]) -> dict[str, Any]:
    cfg = RunConfig.from_record(run["config"])
    view = Run(
        run_id=run["run_id"],
        status=run["status"],
        config=EffectiveConfig(**cfg.effective_config_view()),
        queries=[
            QueryEvidence(**{k: v for k, v in q.items() if k in QueryEvidence.model_fields})
            for q in run.get("queries") or []
        ],
        answer=run.get("answer"),
        accuracy=run.get("accuracy"),
        end_to_end_ms=run.get("end_to_end_ms"),
        error=(
            {k: run["error"][k] for k in ("code", "message", "retryable") if k in run["error"]}
            if run.get("error")
            else None
        ),
        question=run["question"],
        gold_id=run.get("gold_id"),
        job_id=run.get("job_id"),
        created_at=run["created_at"],
        completed_at=run.get("completed_at"),
        accuracy_status=run.get("accuracy_status", "not_evaluated"),
        discovery=run.get("discovery"),
        path_counters=run.get("path_counters") or {},
        timeline=run.get("timeline") or {},
        fixture_mode=bool(run.get("fixture_mode")),
    )
    out = view.model_dump(mode="json")
    if run.get("error", {}) and run["error"].get("validation_errors"):
        out["error"]["validation_errors"] = run["error"]["validation_errors"]
    return out


def job_view(job: dict[str, Any]) -> dict[str, Any]:
    return Job(
        job_id=job["job_id"],
        status=job["status"],
        run_ids=job.get("run_ids", []),
        report_uri=job.get("report_uri"),
        kind=job["kind"],
        execution=job.get("execution"),
        seed=job.get("seed"),
        order=job.get("order"),
        benchmark=job.get("benchmark"),
        label=job.get("label"),
        created_at=job["created_at"],
        summary=job.get("summary"),
        error=job.get("error"),
    ).model_dump(mode="json")


def create_app(
    settings: Settings | None = None,
    store: Store | None = None,
    queue: WorkQueue | None = None,
    registry: ReleaseRegistry | None = None,
    health: HealthChecker | None = None,
    mock_faults: dict[str, Any] | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    store = store or build_store(settings)
    registry = registry or ReleaseRegistry(settings)
    faults = (
        mock_faults if mock_faults is not None else json.loads(os.environ.get("ONECITY_MOCK_FAULTS", "{}"))
    )
    if queue is None:
        if settings.mode_queue_urls:
            queue = SqsQueue(
                {**settings.mode_queue_urls, "PERF": settings.perf_queue_url or ""}, settings.region
            )
        else:
            from onecity_worker.dispatch import Dispatcher, provider_factory_for

            q = InProcessQueue(workers=settings.global_active_runs)
            q.bind(Dispatcher(store, settings, registry, q, provider_factory_for(settings, faults)))
            queue = q
    health = health or HealthChecker(settings, registry, mock_faults=faults)
    api = Api(settings, store, queue, registry, health)
    app = FastAPI(title="OneCity SG API", version="1.0.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.api = api

    @app.exception_handler(OneCityError)
    async def _typed(_: Request, e: OneCityError):
        headers = {"Retry-After": str(e.retry_after)} if isinstance(e, _RateLimited) else None
        return _err(e.code, e.message, e.http_status if e.http_status != 500 else 500, e.retryable, headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, e: RequestValidationError):
        details = [
            {"field": ".".join(str(x) for x in err["loc"][1:]), "reason": err["msg"]}
            for err in e.errors()[:10]
        ]
        return JSONResponse(
            {
                "code": "VALIDATION_FAILED",
                "message": "request validation failed",
                "retryable": False,
                "details": details,
            },
            status_code=422,
        )

    @app.middleware("http")
    async def _security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault(
            "Cache-Control", "no-store" if request.url.path.startswith("/api/") else "public, max-age=60"
        )
        return resp

    def principal(request: Request) -> Principal:
        return api.auth.authenticate(request)

    base = "/api/v1"

    @app.get(base + "/health")
    def health_endpoint():
        return api.health.report()

    @app.get(base + "/releases")
    def releases(p: Principal = Depends(principal)):
        return [r.public_view() for r in api.registry.list() if r.frozen]

    @app.get(base + "/questions")
    def questions(release_id: str | None = None, p: Principal = Depends(principal)):
        release = api.registry.get(release_id) if release_id else None
        disabled = {
            d["id"]: d["reason"] for d in (release.manifest.get("disabled_cases", []) if release else [])
        }
        params = release.parameters() if release else {}
        out = []
        for q in api.questions.values():
            text = q["question"]
            for k, v in params.items():
                text = text.replace("{" + k + "}", v)
            out.append(
                {
                    "id": q["id"],
                    "question": text,
                    "template": q["question"],
                    "suggested": q["suggested"],
                    "requires_geo": q["requires_geo"],
                    "status": "disabled" if q["id"] in disabled else "enabled",
                    "disabled_reason": disabled.get(q["id"]),
                }
            )
        return out

    @app.post(base + "/runs", status_code=202)
    def post_run(
        body: RunRequest,
        p: Principal = Depends(principal),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ):
        release = api.release(body.release_id)
        api.check_gold(body.gold_id, release)
        new_id = uuid.uuid4().hex
        existing = api.idempotent(p, idempotency_key, "run", body.model_dump(), new_id)
        if existing and api.store.get_run(existing):
            return JSONResponse(run_view(api.owned_run(existing, p)), status_code=202)
        new_id = existing or new_id  # key reserved by an earlier request that was rejected before creation
        api.controls(p)
        if not api.store.acquire_user_slot(p.user_id, api.settings.per_user_active_runs):
            raise _RateLimited(
                ErrorCode.RATE_LIMITED,
                f"at most {api.settings.per_user_active_runs} active run(s) per "
                "user; wait for the current run to finish",
                retry_after=5,
            )
        run = api.create_run(
            p,
            body.question,
            release,
            body.context_enabled,
            body.duckdb_enabled,
            body.gold_id,
            "interactive",
            holds_slot=True,
            requested_at=utc_now_iso(),
            run_id=new_id,
        )
        return JSONResponse(run_view(run), status_code=202)

    @app.get(base + "/runs/{run_id}")
    def get_run(run_id: str, p: Principal = Depends(principal)):
        return run_view(api.owned_run(run_id, p))

    @app.post(base + "/runs/{run_id}/cancel")
    def cancel_run(run_id: str, p: Principal = Depends(principal)):
        run = api.owned_run(run_id, p)
        if run["status"] not in TERMINAL:
            api.store.update_run(run_id, {"cancel_requested": True})
            if run["status"] in {"accepted", "queued"}:
                # Not yet claimed by a worker: terminal immediately, exactly once.
                if api.store.finalize_run(
                    run_id,
                    "cancelled",
                    {
                        "error": {
                            "code": "CANCELLED",
                            "message": "cancelled before execution",
                            "retryable": False,
                        }
                    },
                ):
                    api.store.append_event(run_id, "cancelled", {"status": "cancelled"})
                    if run.get("holds_slot"):
                        api.store.release_user_slot(p.user_id)
                    if run.get("job_id"):
                        from onecity_worker.jobs import on_child_terminal

                        on_child_terminal(api.store, api.queue, run["job_id"], run_id)
        return run_view(api.store.get_run(run_id))

    @app.get(base + "/runs/{run_id}/events")
    async def events(
        run_id: str,
        request: Request,
        p: Principal = Depends(principal),
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    ):
        await asyncio.to_thread(api.owned_run, run_id, p)
        try:
            cursor = int(last_event_id or request.query_params.get("last_event_id") or 0)
        except ValueError:
            cursor = 0

        async def stream():
            nonlocal cursor
            last_send = time.monotonic()
            while True:
                if await request.is_disconnected():
                    return
                evs = await asyncio.to_thread(api.store.list_events, run_id, cursor)
                done = False
                for ev in evs:
                    if ev["sequence"] != cursor + 1:
                        break  # deliver contiguous sequences only
                    cursor = ev["sequence"]
                    yield f"id: {ev['sequence']}\nevent: {ev['type']}\ndata: {json.dumps(ev, default=str)}\n\n"
                    last_send = time.monotonic()
                    if ev["type"] in {str(t) for t in TERMINAL_EVENT_TYPES}:
                        done = True
                if done:
                    return
                if time.monotonic() - last_send > SSE_KEEPALIVE_S:
                    yield ": keepalive\n\n"
                    last_send = time.monotonic()
                await asyncio.sleep(SSE_POLL_S)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.get(base + "/runs/{run_id}/export")
    def export_run(run_id: str, format: str = "json", p: Principal = Depends(principal)):
        run = api.owned_run(run_id, p)
        if format == "csv":
            return PlainTextResponse(
                run_csv(run),
                media_type="text/csv",
                headers={"Content-Disposition": f'attachment; filename="run-{run_id}.csv"'},
            )
        return {
            "provenance": provenance(run),
            "run": run_view(run),
            "events": api.store.list_events(run_id, 0),
        }

    @app.post(base + "/compare", status_code=202)
    def post_compare(
        body: CompareRequest,
        p: Principal = Depends(principal),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ):
        release = api.release(body.release_id)
        api.check_gold(body.gold_id, release)
        job_id = uuid.uuid4().hex
        existing = api.idempotent(p, idempotency_key, "compare", body.model_dump(), job_id)
        if existing and api.store.get_job(existing):
            return JSONResponse(job_view(api.owned_job(existing, p)), status_code=202)
        job_id = existing or job_id
        api.controls(p)
        if not api.store.acquire_user_slot(p.user_id, api.settings.per_user_active_runs):
            raise _RateLimited(
                ErrorCode.RATE_LIMITED, "an active run or compare is already in progress", retry_after=5
            )
        from onecity_worker.jobs import enqueue_child, on_child_terminal, seeded_order

        order = seeded_order(body.seed) if body.execution == "sequential" else ["A", "B", "C", "D"]
        requested_at = utc_now_iso()
        children = {}
        for mode_id in ("A", "B", "C", "D"):
            m = mode_by_id(mode_id)
            run = api.create_run(
                p,
                body.question,
                release,
                m.context_enabled,
                m.duckdb_enabled,
                body.gold_id,
                "compare_child",
                job_id=job_id,
                holds_slot=False,
                requested_at=requested_at,
                enqueue=False,
            )
            children[mode_id] = run["run_id"]
        job = {
            "job_id": job_id,
            "kind": "compare",
            "owner": p.user_id,
            "status": "running",
            "run_ids": [children[m] for m in order],
            "children": children,
            "order": order,
            "seed": body.seed,
            "execution": body.execution,
            "question": body.question,
            "release_id": release.release_id,
            "gold_id": body.gold_id,
            "created_at": requested_at,
            "holds_slot": True,
            "label": (
                "sequential randomized order (benchmark-grade)"
                if body.execution == "sequential"
                else "parallel interactive execution - NOT a benchmark measurement"
            ),
        }
        api.store.create_job(job)
        if body.execution == "parallel":
            for mode_id in order:
                if api.store.get_run(children[mode_id])["status"] == "accepted":
                    enqueue_child(api.store, api.queue, children[mode_id], mode_id)
        else:
            first = next((m for m in order if api.store.get_run(children[m])["status"] == "accepted"), None)
            if first:
                enqueue_child(api.store, api.queue, children[first], first)
            else:
                on_child_terminal(api.store, api.queue, job_id, children[order[0]])
        return JSONResponse(job_view(api.store.get_job(job_id)), status_code=202)

    @app.post(base + "/performance", status_code=202)
    def post_performance(
        body: PerformanceRequest,
        p: Principal = Depends(principal),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ):
        benchmark = body.repetitions > 1
        if benchmark and not p.is_admin:
            raise OneCityError(
                ErrorCode.FORBIDDEN,
                "benchmark runs (repetitions > 1) are admin-only; use 1 for smoke",
                http_status=403,
            )
        release = api.release(body.release_id)
        from onecity_worker.benchmark import load_workloads

        known = {w["id"] for w in load_workloads()}
        unknown = sorted(set(body.workload_ids) - known)
        if unknown:
            raise OneCityError(ErrorCode.VALIDATION_FAILED, f"unknown workloads {unknown}", http_status=422)
        job_id = uuid.uuid4().hex
        existing = api.idempotent(p, idempotency_key, "performance", body.model_dump(), job_id)
        if existing and api.store.get_job(existing):
            return JSONResponse(job_view(api.owned_job(existing, p)), status_code=202)
        job_id = existing or job_id
        api.controls(p)
        job = {
            "job_id": job_id,
            "kind": "performance",
            "owner": p.user_id,
            "status": "queued",
            "run_ids": [],
            "release_id": release.release_id,
            "workload_ids": body.workload_ids,
            "repetitions": body.repetitions,
            "seed": body.seed,
            "benchmark": benchmark,
            "created_at": utc_now_iso(),
            "label": (
                "benchmark (admin): 2 warm-ups per engine excluded, interleaved randomized pairs"
                if benchmark
                else "interactive smoke (1 repetition, no warm-ups) - not a benchmark"
            ),
        }
        api.store.create_job(job)
        api.queue.send("PERF", {"kind": "performance", "job_id": job_id})
        return JSONResponse(job_view(api.store.get_job(job_id)), status_code=202)

    @app.get(base + "/jobs/{job_id}")
    def get_job(job_id: str, p: Principal = Depends(principal)):
        return job_view(api.owned_job(job_id, p))

    @app.get(base + "/jobs/{job_id}/export")
    def export_job(job_id: str, format: str = "json", p: Principal = Depends(principal)):
        job = api.owned_job(job_id, p)
        if job["kind"] == "performance":
            key = (job.get("summary") or {}).get("samples_key")
            blob = api.store.get_blob(key) if key else None
            samples = json.loads(blob) if blob else []
            if format == "csv":
                return PlainTextResponse(
                    samples_csv(samples),
                    media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="performance-{job_id}.csv"'},
                )
            return {
                "job": job_view(job),
                "samples": samples,
                "provenance": {
                    "release_id": job["release_id"],
                    "exported_at": utc_now_iso(),
                    "app_commit_sha": os.environ.get("ONECITY_COMMIT_SHA", "unknown"),
                },
            }
        runs = [api.store.get_run(r) for r in job.get("run_ids", [])]
        if format == "csv":
            rows = [
                [
                    r["config"]["mode_id"],
                    r["run_id"],
                    r["status"],
                    r.get("accuracy"),
                    r.get("accuracy_status", "not_evaluated"),
                    r.get("end_to_end_ms"),
                    ";".join(q["query_id"] for q in r.get("queries") or []),
                ]
                for r in runs
                if r
            ]
            return PlainTextResponse(
                to_csv(
                    ["mode", "run_id", "status", "accuracy", "accuracy_status", "end_to_end_ms", "query_ids"],
                    rows,
                ),
                media_type="text/csv",
            )
        return {
            "job": job_view(job),
            "runs": [run_view(r) for r in runs if r],
            "provenance": {
                "release_id": job["release_id"],
                "seed": job.get("seed"),
                "order": job.get("order"),
                "exported_at": utc_now_iso(),
                "app_commit_sha": os.environ.get("ONECITY_COMMIT_SHA", "unknown"),
            },
        }

    if settings.static_dir and Path(settings.static_dir).is_dir():
        static_root = Path(settings.static_dir)

        @app.get("/runs/{run_id}")
        @app.get("/runs/{run_id}/")
        def run_page(run_id: str):
            return FileResponse(static_root / "runs" / "_" / "index.html")

        @app.get("/")
        def root():
            return Response(status_code=307, headers={"Location": "/analyst/"})

        app.mount("/", StaticFiles(directory=static_root, html=True), name="web")
    return app
