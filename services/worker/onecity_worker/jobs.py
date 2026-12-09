"""Compare-job coordination (specs/02 compare, T04).

Sequential execution (default, benchmark-grade) runs the four children one at a time in a seeded random
order; parallel execution enqueues all four at once and is labelled non-benchmark. A failed or blocked child
is shown as such; no other mode is substituted.
"""

from __future__ import annotations

import random
from statistics import median
from typing import Any

from onecity_core.queue import WorkQueue
from onecity_core.store import TERMINAL, Store

MODE_IDS = ("A", "B", "C", "D")


def seeded_order(seed: int) -> list[str]:
    order = list(MODE_IDS)
    random.Random(seed).shuffle(order)
    return order


def enqueue_child(store: Store, queue: WorkQueue | None, run_id: str, mode_id: str) -> None:
    if store.update_run(run_id, {"status": "queued"}, if_status_in={"accepted"}):
        store.append_event(run_id, "queued", {"queue": mode_id})
    if queue is not None:
        queue.send(mode_id, {"kind": "run", "run_id": run_id})


def _sql_engine_ms(run: dict[str, Any]) -> float | None:
    vals = [q.get("engine_ms") for q in run.get("queries") or [] if q.get("engine_ms") is not None]
    return round(sum(vals), 1) if vals else None


def compare_summary(store: Store, job: dict[str, Any]) -> dict[str, Any]:
    cards = {}
    for mode_id, run_id in job["children"].items():
        r = store.get_run(run_id) or {}
        cards[mode_id] = {
            "run_id": run_id,
            "requested_mode": mode_id,
            "actual_mode": (r.get("config") or {}).get("mode_id"),
            "status": r.get("status"),
            "accuracy": r.get("accuracy"),
            "accuracy_status": r.get("accuracy_status", "not_evaluated"),
            "end_to_end_ms": r.get("end_to_end_ms"),
            "total_sql_engine_ms": _sql_engine_ms(r),
            "query_count": len(r.get("queries") or []),
            "engines_verified": all(
                q.get("engine_verification_status") == "verified"
                for q in r.get("queries") or []
                if q.get("status") == "SUCCEEDED"
            ),
            "error": r.get("error"),
        }

    def diff(a: str, b: str, key: str) -> float | None:
        x, y = cards[a].get(key), cards[b].get(key)
        return None if x is None or y is None else round(x - y, 4)

    scored = all(cards[m]["accuracy"] is not None for m in MODE_IDS)
    return {
        "cards": cards,
        "context_effect": {
            "B_minus_A_accuracy": diff("B", "A", "accuracy") if scored else None,
            "D_minus_C_accuracy": diff("D", "C", "accuracy") if scored else None,
            "accuracy_note": None
            if scored
            else "not evaluated (no matching frozen gold case or not yet scored)",
        },
        "engine_effect": {
            "C_minus_A_end_to_end_ms": diff("C", "A", "end_to_end_ms"),
            "D_minus_B_end_to_end_ms": diff("D", "B", "end_to_end_ms"),
            "note": "End-to-end latency with model-generated SQL that may differ between runs; this is not an "
            "engine-only comparison. Use the Performance lab fixed SQL for engine effects.",
        },
        "median_end_to_end_ms": median(
            [c["end_to_end_ms"] for c in cards.values() if c["end_to_end_ms"] is not None]
        )
        if any(c["end_to_end_ms"] is not None for c in cards.values())
        else None,
    }


def on_child_terminal(store: Store, queue: WorkQueue | None, job_id: str, run_id: str) -> None:
    job = store.get_job(job_id)
    if job is None or job.get("kind") != "compare":
        return
    statuses = {m: (store.get_run(r) or {}).get("status") for m, r in job["children"].items()}
    if job.get("execution") == "sequential":
        for mode_id in job["order"]:
            if statuses[mode_id] == "accepted":
                enqueue_child(store, queue, job["children"][mode_id], mode_id)
                break
    if all(s in TERMINAL for s in statuses.values()) and job["status"] not in {
        "completed",
        "completed_with_failures",
    }:
        ok = all(s in {"completed", "abstained"} for s in statuses.values())
        store.update_job(
            job_id,
            {
                "status": "completed" if ok else "completed_with_failures",
                "summary": compare_summary(store, job),
            },
        )
        if job.get("holds_slot"):
            store.release_user_slot(job["owner"])
