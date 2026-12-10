"""Experiment runners driving the deployed API (specs/10).

Experiment A (gold factorial): enabled cases x 4 modes x R repetitions, fresh session per run, sequential,
block order randomized with the seed, one excluded warm-up run, all failures retained.
Experiment B (fixed SQL): one admin POST /performance job; samples exported raw.
Both stop before starting if the cost guard projects cumulative spend above the owner's USD 800 stop line.
"""

from __future__ import annotations

import json
import random
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from onecity_core.timeutil import utc_now_iso

from onecity_eval.costs import CostGuard

MODES = {"A": (False, False), "B": (True, False), "C": (False, True), "D": (True, True)}
WARMUP_QUESTION = "Which public transport modes are covered by this release, and which months?"
TERMINAL = {"completed", "abstained", "partial", "failed", "cancelled", "blocked"}


class ApiClient:
    def __init__(self, base_url: str, token: str, timeout: float = 30.0):
        self.base = base_url.rstrip("/") + "/api/v1"
        self.http = httpx.Client(timeout=timeout, headers={"Authorization": f"Bearer {token}"})

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        r = self.http.post(self.base + path, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
        if r.status_code >= 400:
            raise RuntimeError(f"POST {path} -> {r.status_code} {r.text[:300]}")
        return r.json()

    def get(self, path: str) -> Any:
        r = self.http.get(self.base + path)
        r.raise_for_status()
        return r.json()

    def wait_run(self, run_id: str, timeout_s: float = 400) -> dict[str, Any]:
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            run = self.get(f"/runs/{run_id}")
            if run["status"] in TERMINAL:
                return run
            time.sleep(2)
        raise TimeoutError(run_id)


def cognito_token(region: str, client_id: str, username: str, password: str) -> str:
    import boto3

    res = boto3.client("cognito-idp", region_name=region).initiate_auth(
        ClientId=client_id,
        AuthFlow="USER_PASSWORD_AUTH",
        AuthParameters={"USERNAME": username, "PASSWORD": password},
    )
    return res["AuthenticationResult"]["IdToken"]


def gold_factorial(
    api: ApiClient,
    release_id: str,
    out_dir: Path,
    *,
    repetitions: int,
    seed: int,
    guard: CostGuard,
    case_ids: list[str] | None = None,
) -> dict[str, Any]:
    questions = {q["id"]: q for q in api.get(f"/questions?release_id={release_id}")}
    enabled = [
        q for q in questions.values() if q["status"] == "enabled" and (not case_ids or q["id"] in case_ids)
    ]
    plan = [(rep, q["id"], m) for rep in range(1, repetitions + 1) for q in enabled for m in MODES]
    guard.check_projection("gold_factorial", runs=len(plan) + 1)
    rng = random.Random(seed)
    blocks: list[list[tuple[int, str, str]]] = []
    for rep in range(1, repetitions + 1):
        for q in enabled:
            block = [(rep, q["id"], m) for m in MODES]
            rng.shuffle(block)  # randomized mode order per (case, repetition) block
            blocks.append(block)
    rng.shuffle(blocks)
    out_dir.mkdir(parents=True, exist_ok=True)
    runs_path = out_dir / "runs.jsonl"
    warm = api.post(
        "/runs",
        {
            "question": WARMUP_QUESTION,
            "release_id": release_id,
            "context_enabled": True,
            "duckdb_enabled": True,
        },
    )
    warm_run = api.wait_run(warm["run_id"])
    order_log = []
    with runs_path.open("w") as f:
        f.write(json.dumps({"_warmup": True, "excluded": True, **warm_run}) + "\n")
        for block in blocks:
            for rep, case_id, mode in block:
                ctx, duck = MODES[mode]
                started = utc_now_iso()
                sub = api.post(
                    "/runs",
                    {
                        "question": questions[case_id]["question"],
                        "release_id": release_id,
                        "context_enabled": ctx,
                        "duckdb_enabled": duck,
                        "gold_id": case_id,
                    },
                )
                run = api.wait_run(sub["run_id"])
                run["_repetition"], run["_started_at"] = rep, started
                f.write(json.dumps(run, default=str) + "\n")
                f.flush()
                order_log.append({"run_id": run["run_id"], "case": case_id, "mode": mode, "repetition": rep})
                guard.record_run(run)
    meta = {
        "seed": seed,
        "repetitions": repetitions,
        "enabled_cases": [q["id"] for q in enabled],
        "disabled_cases": [
            {"id": q["id"], "reason": q["disabled_reason"]}
            for q in questions.values()
            if q["status"] == "disabled"
        ],
        "order": order_log,
        "warmup_run_id": warm_run["run_id"],
        "completed_at": utc_now_iso(),
    }
    (out_dir / "factorial-meta.json").write_text(json.dumps(meta, indent=1))
    return meta


def fixed_sql_benchmark(
    api: ApiClient,
    release_id: str,
    out_dir: Path,
    *,
    workload_ids: list[str],
    repetitions: int,
    seed: int,
    guard: CostGuard,
    timeout_s: float = 7200,
) -> dict[str, Any]:
    guard.check_projection("fixed_sql_benchmark", queries=len(workload_ids) * 2 * (repetitions + 2))
    job = api.post(
        "/performance",
        {"release_id": release_id, "workload_ids": workload_ids, "repetitions": repetitions, "seed": seed},
    )
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        job = api.get(f"/jobs/{job['job_id']}")
        if job["status"] in {"completed", "completed_with_failures", "failed"}:
            break
        time.sleep(10)
    export = api.get(f"/jobs/{job['job_id']}/export")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "performance-export.json").write_text(json.dumps(export, indent=1, default=str))
    return export
