"""Dependency readiness (specs/12 operations; specs/07 'validate dependency readiness before enqueue').

Reports ok | degraded | unavailable per dependency without ARNs, keys or account details. Results are cached
briefly so a burst of submissions does not hammer control-plane APIs.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from onecity_core.modes import ENGINE_DUCKDB, ENGINE_V3
from onecity_core.releases import Release, ReleaseRegistry
from onecity_core.settings import Settings

CACHE_S = 30


class HealthChecker:
    def __init__(
        self,
        settings: Settings,
        registry: ReleaseRegistry,
        clients: Any = None,
        mock_faults: dict[str, Any] | None = None,
    ):
        self.settings = settings
        self.registry = registry
        self._clients = clients
        self._faults = mock_faults or {}
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def _client(self, service: str) -> Any:
        if self._clients is not None:
            return self._clients(service)
        import boto3

        return boto3.client(service, region_name=self.settings.region)

    def _cached(self, key: str, fn) -> dict[str, Any]:
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.time() - hit[0] < CACHE_S:
                return hit[1]
        value = fn()
        with self._lock:
            self._cache[key] = (time.time(), value)
        return value

    def workgroup(self, engine: str) -> dict[str, Any]:
        wg = self.settings.workgroup_duckdb if engine == ENGINE_DUCKDB else self.settings.workgroup_v3
        if self.settings.fixture_mode:
            down = wg in set(self._faults.get("unavailable_workgroups", []))
            return {"status": "unavailable" if down else "ok", "engine": engine, "mock": True}

        def probe() -> dict[str, Any]:
            try:
                res = self._client("athena").get_work_group(WorkGroup=wg)["WorkGroup"]
                ev = (res.get("Configuration") or {}).get("EngineVersion") or {}
                effective = ev.get("EffectiveEngineVersion")
                state = res.get("State")
                ok = state == "ENABLED" and effective == engine
                return {
                    "status": "ok" if ok else "unavailable",
                    "engine": engine,
                    "effective_engine": effective,
                    "state": state,
                }
            except Exception as e:
                code = (getattr(e, "response", None) or {}).get("Error", {}).get("Code", type(e).__name__)
                return {"status": "unavailable", "engine": engine, "reason": code}

        return self._cached(f"wg:{engine}", probe)

    def context(self, release: Release | None) -> dict[str, Any]:
        if release is None or not release.context_id:
            return {"status": "unavailable", "reason": "no Agent context configured for the release"}
        if self.settings.fixture_mode:
            down = bool(self._faults.get("context_unavailable"))
            return {"status": "unavailable" if down else "ok", "mock": True}

        def probe() -> dict[str, Any]:
            try:
                res = self._client("context").get_agent_context(agentContextId=release.context_id)
                return {
                    "status": "ok" if res.get("status") == "ACTIVE" else "unavailable",
                    "state": res.get("status"),
                }
            except Exception as e:
                code = (getattr(e, "response", None) or {}).get("Error", {}).get("Code", type(e).__name__)
                return {"status": "unavailable", "reason": code}

        return self._cached(f"ctx:{release.release_id}", probe)

    def report(self) -> dict[str, Any]:
        releases = []
        try:
            releases = [r for r in self.registry.list() if r.frozen]
        except Exception as e:
            release_status = {"status": "unavailable", "reason": type(e).__name__}
        else:
            release_status = {"status": "ok" if releases else "unavailable", "frozen_releases": len(releases)}
        latest = releases[-1] if releases else None
        deps = {
            "releases": release_status,
            "athena_v3": self.workgroup(ENGINE_V3),
            "athena_duckdb": self.workgroup(ENGINE_DUCKDB),
            "context": self.context(latest),
            "model": {
                "status": "ok" if (self.settings.model_id or self.settings.fixture_mode) else "unavailable",
                "model_id": self.settings.model_id or "MOCK_SCRIPTED_PLANNER",
            },
        }
        overall = "ok" if all(d["status"] == "ok" for d in deps.values()) else "degraded"
        return {
            "status": overall,
            "ready": release_status["status"] == "ok",
            "dependencies": deps,
            "fixture_mode": self.settings.fixture_mode,
            "auth_mode": self.settings.auth_mode,
            "env": self.settings.env,
        }
