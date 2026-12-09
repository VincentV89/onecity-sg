"""T12 rules: speedup only with >= 8 valid matching pairs; mismatches never yield a speedup; P95 exploratory."""

from onecity_worker.benchmark import bootstrap_ci, nearest_rank, summarize_workload

V3, DK = "Athena engine version 3", "DuckDB"


def samples(n, v3_ms=200.0, dk_ms=100.0, hash_dk="h", status_dk="SUCCEEDED"):
    out = []
    for i in range(n):
        for engine, ms, h, st in ((V3, v3_ms, "h", "SUCCEEDED"), (DK, dk_ms, hash_dk, status_dk)):
            out.append(
                {
                    "phase": "measured",
                    "pair_index": i,
                    "engine": engine,
                    "status": st,
                    "wall_ms": ms + i,
                    "engine_ms": ms / 2,
                    "result_hash": h,
                    "engine_verification_status": "verified",
                    "scanned_bytes": 10,
                    "row_count": 3,
                }
            )
    out.append(
        {
            "phase": "warmup",
            "pair_index": 0,
            "engine": V3,
            "status": "SUCCEEDED",
            "wall_ms": 9999,
            "engine_ms": 1,
            "result_hash": "h",
            "engine_verification_status": "verified",
            "scanned_bytes": 1,
            "row_count": 3,
        }
    )
    return out


def test_valid_speedup_with_ten_pairs():
    s = summarize_workload(samples(10), seed=1)
    assert s["valid_pairs"] == 10 and s["result_hash_match"]
    assert s["speedup"] == round(median_v3(10) / median_dk(10), 4)
    assert s["wall_ms"][V3]["p95_exploratory"] is True
    assert s["paired_ratio_ci95"] is not None


def median_v3(n):
    from statistics import median

    return median([200.0 + i for i in range(n)])


def median_dk(n):
    from statistics import median

    return median([100.0 + i for i in range(n)])


def test_no_speedup_below_eight_pairs():
    s = summarize_workload(samples(7), seed=1)
    assert s["speedup"] is None and "valid pairs" in s["speedup_reason"]


def test_no_speedup_on_hash_mismatch():
    s = summarize_workload(samples(10, hash_dk="other"), seed=1)
    assert s["speedup"] is None and not s["result_hash_match"]


def test_failures_counted_in_success_rate():
    s = summarize_workload(samples(10, status_dk="FAILED"), seed=1)
    assert s["success_rate"][DK] == 0.0 and s["speedup"] is None


def test_nearest_rank_and_ci():
    assert nearest_rank([5, 1, 3], 50) == 3 and nearest_rank([], 95) is None
    assert bootstrap_ci([1.0] * 9, 1) is None
