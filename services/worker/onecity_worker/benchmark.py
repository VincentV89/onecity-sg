"""Fixed-SQL engine benchmark (specs/10 experiment B, T12). Bypasses the model and Context entirely.

For each enabled workload: reviewed shared logical SQL rendered per dialect, 2 unmeasured warm-ups per engine
(benchmark mode), then N measured pairs in seeded random within-pair order. No result reuse, no app cache.
Speedup = median v3 latency / median DuckDB latency, only with >= 8 valid matching pairs and equal result hashes.
"""

from __future__ import annotations

import json
import logging
import math
import random
import time
from collections.abc import Callable
from statistics import median
from typing import Any

from onecity_contracts.errors import OneCityError
from onecity_core.modes import ENGINE_DUCKDB, ENGINE_V3
from onecity_core.releases import Release
from onecity_core.settings import REPO_ROOT, Settings, load_json_config
from onecity_core.store import Store
from onecity_core.timeutil import utc_now_iso

from onecity_worker.discovery.base import SchemaCatalog
from onecity_worker.instrumentation import PathCounters
from onecity_worker.query.athena import AthenaQueryAdapter, EngineVerificationError
from onecity_worker.sql_safety import SqlValidator

log = logging.getLogger("onecity.benchmark")
MIN_VALID_PAIRS = 8


def load_workloads() -> list[dict[str, Any]]:
    path = REPO_ROOT / "eval" / "performance-queries.json"
    try:
        return json.loads(path.read_text())["workloads"]
    except FileNotFoundError:
        return load_json_config("performance-queries.json")["workloads"]


def nearest_rank(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = max(1, math.ceil(pct / 100 * len(s)))
    return s[k - 1]


def bootstrap_ci(ratios: list[float], seed: int, n: int = 2000) -> tuple[float, float] | None:
    if len(ratios) < 10:
        return None
    rng = random.Random(seed)
    meds = sorted(median(rng.choices(ratios, k=len(ratios))) for _ in range(n))
    return round(meds[int(0.025 * n)], 4), round(meds[int(0.975 * n) - 1], 4)


def summarize_workload(samples: list[dict[str, Any]], seed: int) -> dict[str, Any]:
    measured = [s for s in samples if s["phase"] == "measured"]
    pairs: dict[int, dict[str, dict[str, Any]]] = {}
    for s in measured:
        pairs.setdefault(s["pair_index"], {})[s["engine"]] = s
    valid, hashes = [], {ENGINE_V3: set(), ENGINE_DUCKDB: set()}
    for p in pairs.values():
        a, b = p.get(ENGINE_V3), p.get(ENGINE_DUCKDB)
        for x in (a, b):
            if x and x["status"] == "SUCCEEDED" and x["result_hash"]:
                hashes[x["engine"]].add(x["result_hash"])
        if (
            a
            and b
            and a["status"] == b["status"] == "SUCCEEDED"
            and a["engine_verification_status"] == "verified"
            and b["engine_verification_status"] == "verified"
            and a["result_hash"] == b["result_hash"]
        ):
            valid.append((a, b))
    hash_match = (
        bool(hashes[ENGINE_V3]) and hashes[ENGINE_V3] == hashes[ENGINE_DUCKDB] and len(hashes[ENGINE_V3]) == 1
    )

    def stats(engine: str, key: str) -> dict[str, Any]:
        vals = [
            s[key]
            for s in measured
            if s["engine"] == engine and s["status"] == "SUCCEEDED" and s[key] is not None
        ]
        return {
            "n": len(vals),
            "p50": nearest_rank(vals, 50),
            "p95": nearest_rank(vals, 95),
            "p95_exploratory": len(vals) < 30,
        }

    out: dict[str, Any] = {
        "pairs": len(pairs),
        "valid_pairs": len(valid),
        "result_hash_match": hash_match,
        "success_rate": {
            e: (
                sum(1 for s in measured if s["engine"] == e and s["status"] == "SUCCEEDED")
                / max(1, sum(1 for s in measured if s["engine"] == e))
            )
            for e in (ENGINE_V3, ENGINE_DUCKDB)
        },
        "wall_ms": {e: stats(e, "wall_ms") for e in (ENGINE_V3, ENGINE_DUCKDB)},
        "engine_ms": {e: stats(e, "engine_ms") for e in (ENGINE_V3, ENGINE_DUCKDB)},
        "scanned_bytes": {
            e: next((s["scanned_bytes"] for s in measured if s["engine"] == e and s["scanned_bytes"]), None)
            for e in (ENGINE_V3, ENGINE_DUCKDB)
        },
        "result_rows": next((s["row_count"] for s in measured if s["status"] == "SUCCEEDED"), None),
    }
    if not hash_match:
        out.update(
            speedup=None, speedup_reason="result hash mismatch or no successful results; no valid speedup"
        )
    elif len(valid) < MIN_VALID_PAIRS:
        out.update(
            speedup=None,
            speedup_reason=f"only {len(valid)} valid pairs (< {MIN_VALID_PAIRS}); no valid speedup",
        )
    else:
        v3 = [a["wall_ms"] for a, _ in valid]
        dk = [b["wall_ms"] for _, b in valid]
        ratios = [a["wall_ms"] / b["wall_ms"] for a, b in valid if b["wall_ms"]]
        eng = [(a["engine_ms"], b["engine_ms"]) for a, b in valid if a["engine_ms"] and b["engine_ms"]]
        out.update(
            speedup=round(median(v3) / median(dk), 4) if median(dk) else None,
            speedup_basis="median v3 client wall ms / median DuckDB client wall ms over valid pairs",
            engine_time_speedup=round(median([x for x, _ in eng]) / median([y for _, y in eng]), 4)
            if eng
            else None,
            median_paired_ratio=round(median(ratios), 4) if ratios else None,
            paired_ratio_ci95=bootstrap_ci(ratios, seed),
            speedup_reason=None,
        )
    return out


class BenchmarkExecutor:
    def __init__(
        self,
        store: Store,
        settings: Settings,
        provider_factory: Callable[[str], Any],
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.store = store
        self.settings = settings
        self.provider_factory = provider_factory
        self._sleep = sleep

    def execute(self, job_id: str, release: Release) -> dict[str, Any]:
        job = self.store.get_job(job_id)
        if job is None or job["status"] in {"completed", "failed", "completed_with_failures"}:
            return job or {}
        self.store.update_job(job_id, {"status": "running", "started_at": utc_now_iso()})
        provider = self.provider_factory(release.release_id)
        counters = PathCounters(self.settings.workgroup_v3, self.settings.workgroup_duckdb)
        try:
            schema = SchemaCatalog.from_glue(
                counters.attach(provider.client("glue"), "glue"), release.glue_database
            )
            athena = counters.attach(provider.client("athena"), "athena")
        except OneCityError as e:
            self.store.update_job(job_id, {"status": "failed", "error": e.to_body()})
            return self.store.get_job(job_id) or {}
        timeout = self.settings.benchmark_query_seconds
        adapters = {
            ENGINE_V3: AthenaQueryAdapter(
                athena,
                workgroup=self.settings.workgroup_v3,
                engine=ENGINE_V3,
                database=release.glue_database,
                max_rows=100_000,
                query_timeout_s=timeout,
            ),
            ENGINE_DUCKDB: AthenaQueryAdapter(
                athena,
                workgroup=self.settings.workgroup_duckdb,
                engine=ENGINE_DUCKDB,
                database=release.glue_database,
                max_rows=100_000,
                query_timeout_s=timeout,
            ),
        }
        validator = SqlValidator(schema, enforce_limit=False, allowed_parameters=release.parameters())
        workloads = {w["id"]: w for w in load_workloads()}
        disabled = {d["id"]: d["reason"] for d in release.manifest.get("disabled_cases", [])}
        reps, seed = int(job["repetitions"]), int(job["seed"])
        warmups = self.settings.warmups_per_engine if job.get("benchmark") else 0
        rng = random.Random(seed)
        all_samples, summaries = [], {}
        for wid in job["workload_ids"]:
            w = workloads.get(wid)
            if w is None or wid in disabled:
                summaries[wid] = {"disabled": True, "reason": disabled.get(wid, "unknown workload")}
                continue
            try:
                validated = validator.validate(w["logical_sql"])
            except OneCityError as e:
                summaries[wid] = {"disabled": True, "reason": f"workload SQL rejected: {e.message}"}
                continue
            samples = []
            for phase, count in (("warmup", warmups), ("measured", reps)):
                for i in range(count):
                    order = [ENGINE_V3, ENGINE_DUCKDB]
                    rng.shuffle(order)
                    for pos, engine in enumerate(order):
                        samples.append(
                            self._sample(job_id, wid, engine, adapters[engine], validated, phase, i, pos)
                        )
            all_samples += samples
            summaries[wid] = {
                "disabled": False,
                "description": w["description"],
                "logical_sql": w["logical_sql"],
                "rendered": {e: validated.render(a.dialect) for e, a in adapters.items()},
                **summarize_workload(samples, seed),
            }
        key = f"benchmarks/{job_id}/samples.json"
        self.store.put_blob(key, json.dumps(all_samples, default=str).encode())
        any_fail = any(s["status"] != "SUCCEEDED" for s in all_samples if s["phase"] == "measured")
        summary = {
            "workloads": summaries,
            "samples_key": key,
            "samples": len(all_samples),
            "seed": seed,
            "warmups_per_engine": warmups,
            "repetitions": reps,
            "path_counters": counters.snapshot(),
            "dataset": {
                "release_id": release.release_id,
                "dataset_hash": release.dataset_hash,
                "label": release.label,
                "synthetic": release.synthetic,
            },
            "workgroups": {
                ENGINE_V3: self.settings.workgroup_v3,
                ENGINE_DUCKDB: self.settings.workgroup_duckdb,
            },
            "result_reuse": "disabled on v3 workgroup; not supported/not set on DuckDB",
            "completed_at": utc_now_iso(),
        }
        self.store.update_job(
            job_id, {"status": "completed_with_failures" if any_fail else "completed", "summary": summary}
        )
        return self.store.get_job(job_id) or {}

    def _sample(
        self,
        job_id: str,
        wid: str,
        engine: str,
        adapter: AthenaQueryAdapter,
        validated: Any,
        phase: str,
        index: int,
        position: int,
    ) -> dict[str, Any]:
        token = f"{job_id}-{wid}-{'v3' if engine == ENGINE_V3 else 'dk'}-{phase[0]}{index:03d}"
        base = {
            "job_id": job_id,
            "workload_id": wid,
            "engine": engine,
            "workgroup": adapter.workgroup,
            "phase": phase,
            "pair_index": index,
            "order_position": position,
            "started_at": utc_now_iso(),
        }
        try:
            r = adapter.execute(validated, token)
            rec = r.evidence()
            rec.update(
                result_hash=r.result_hash,
                reused_previous_result=r.reused_previous_result,
                dpu_count=r.dpu_count,
            )
        except EngineVerificationError as e:
            rec = e.result.evidence()
            rec.update(result_hash=None, status="ENGINE_" + e.result.engine_verification_status.upper())
        except OneCityError as e:
            rec = {
                "query_id": None,
                "status": "ERROR",
                "error_code": str(e.code),
                "error_message": e.message,
                "wall_ms": None,
                "engine_ms": None,
                "scanned_bytes": None,
                "result_hash": None,
                "engine_verification_status": "unverified",
                "row_count": None,
            }
        rec.pop("sql", None)
        return {
            **base,
            **{
                k: rec.get(k)
                for k in (
                    "query_id",
                    "status",
                    "effective_engine",
                    "selected_engine",
                    "engine_verification_status",
                    "wall_ms",
                    "engine_ms",
                    "queue_ms",
                    "planning_ms",
                    "service_ms",
                    "fetch_ms",
                    "scanned_bytes",
                    "estimated_cost_usd",
                    "result_hash",
                    "row_count",
                    "error_code",
                    "error_message",
                    "metrics_null_reasons",
                    "reused_previous_result",
                    "dpu_count",
                )
            },
        }
