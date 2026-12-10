"""Report artifacts (specs/10): benchmark-report.md, accuracy.csv, performance.csv, methodology.json.

Every enabled case and workload appears, including failures, negative deltas and inconclusive results.
Synthetic / NYC workloads are reported in a separate, labelled section and never mixed into SG summaries.
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import Any

from onecity_core.timeutil import utc_now_iso

from onecity_eval.scorer import score_all

MODES = ("A", "B", "C", "D")


def load_runs(path: Path) -> list[dict[str, Any]]:
    runs = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [r for r in runs if not r.get("_warmup")]


def load_refs(ref_dir: Path) -> dict[str, dict[str, Any]]:
    return {p.stem: json.loads(p.read_text()) for p in ref_dir.glob("Q*.json")}


def accuracy_tables(scores: list[dict[str, Any]]) -> dict[str, Any]:
    by_mode: dict[str, list[dict]] = defaultdict(list)
    for s in scores:
        by_mode[s["mode_id"]].append(s)
    summary = {}
    for m in MODES:
        ss = by_mode.get(m, [])
        n = len(ss)
        passed = sum(1 for s in ss if s["passed"])
        abst = [s for s in ss if s["expected_status"] == "abstained"]
        predicted_abst = [s for s in ss if s["status"] == "abstained"]
        recalls = [s["discovery"]["recall"] for s in ss if s["discovery"]["recall"] is not None]
        precisions = [s["discovery"]["precision"] for s in ss if s["discovery"]["precision"] is not None]
        summary[m] = {
            "runs": n,
            "passed": passed,
            "accuracy_pct": round(100 * passed / n, 2) if n else None,
            "blocked": sum(1 for s in ss if s.get("blocked")),
            "pending_human_review": sum(1 for s in ss if s.get("pending_human_review")),
            "abstention_recall": round(sum(1 for s in abst if s["status"] == "abstained") / len(abst), 4)
            if abst
            else None,
            "abstention_precision": round(
                sum(1 for s in predicted_abst if s["expected_status"] == "abstained") / len(predicted_abst), 4
            )
            if predicted_abst
            else None,
            "discovery_recall_mean": round(sum(recalls) / len(recalls), 4) if recalls else None,
            "discovery_precision_mean": round(sum(precisions) / len(precisions), 4) if precisions else None,
            "median_tool_calls": median([s["tool_calls"] for s in ss]) if ss else None,
        }

    def uplift(a: str, b: str) -> float | None:
        x, y = summary[a]["accuracy_pct"], summary[b]["accuracy_pct"]
        return None if x is None or y is None else round(x - y, 2)

    per_case: dict[str, dict[str, list[bool]]] = defaultdict(lambda: defaultdict(list))
    for s in scores:
        per_case[s["case_id"]][s["mode_id"]].append(s["passed"])
    return {
        "by_mode": summary,
        "context_uplift_pp": {"B_minus_A": uplift("B", "A"), "D_minus_C": uplift("D", "C")},
        "per_case": {c: {m: v for m, v in modes.items()} for c, modes in sorted(per_case.items())},
        "provisional": any(s.get("pending_human_review") for s in scores),
    }


def write_accuracy_csv(scores: list[dict[str, Any]], path: Path) -> None:
    cols = [
        "case_id",
        "mode_id",
        "repetition",
        "run_id",
        "expected_status",
        "status",
        "passed",
        "fail_reason",
        "pending_human_review",
        "discovery_recall",
        "discovery_precision",
        "tool_calls",
        "score_hash",
    ]
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for s in sorted(
            scores, key=lambda x: (x["case_id"], x["mode_id"], x.get("repetition") or 0, x["run_id"])
        ):
            w.writerow(
                [
                    s["case_id"],
                    s["mode_id"],
                    s.get("repetition"),
                    s["run_id"],
                    s["expected_status"],
                    s["status"],
                    s["passed"],
                    s.get("fail_reason"),
                    s.get("pending_human_review"),
                    s["discovery"]["recall"],
                    s["discovery"]["precision"],
                    s["tool_calls"],
                    s["score_hash"],
                ]
            )


def write_performance_csv(samples: list[dict[str, Any]], path: Path) -> None:
    from onecity_api.export import SAMPLE_COLUMNS

    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(SAMPLE_COLUMNS)
        for s in samples:
            w.writerow([s.get(c) for c in SAMPLE_COLUMNS])


def build_report(
    out_dir: Path,
    *,
    runs_path: Path | None,
    ref_dir: Path | None,
    perf_export: Path | None,
    manifest: dict[str, Any],
    costs_path: Path | None = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        "# OneCity SG benchmark and evaluation report",
        "",
        f"Generated {utc_now_iso()} from raw artifacts. Release `{manifest['release_id']}` (dataset hash "
        f"`{manifest['dataset_hash']}`), months {', '.join(manifest['months'])}. "
        f"Label: {manifest.get('label')}.",
        "",
        "Positive effects are hypotheses, not release gates; all outcomes are reported, including failures, "
        "negative deltas and inconclusive results.",
        "",
    ]
    result: dict[str, Any] = {"release_id": manifest["release_id"]}
    if runs_path and ref_dir and runs_path.is_file():
        scores = score_all(load_runs(runs_path), load_refs(ref_dir))
        write_accuracy_csv(scores, out_dir / "accuracy.csv")
        acc = accuracy_tables(scores)
        result["accuracy"] = acc
        lines += [
            "## Experiment A - natural-language factorial",
            "",
            "| Mode | Runs | Passed | Accuracy % | Blocked | Pending human review | Abstention recall | "
            "Discovery recall | Median tool calls |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for m, s in acc["by_mode"].items():
            lines.append(
                f"| {m} | {s['runs']} | {s['passed']} | {s['accuracy_pct']} | {s['blocked']} | "
                f"{s['pending_human_review']} | {s['abstention_recall']} | {s['discovery_recall_mean']} | "
                f"{s['median_tool_calls']} |"
            )
        lines += [
            "",
            f"Context uplift (pp): B-A = {acc['context_uplift_pp']['B_minus_A']}, "
            f"D-C = {acc['context_uplift_pp']['D_minus_C']}. "
            + (
                "Caveat checks are keyword-rubric passes pending human review; accuracy is provisional."
                if acc["provisional"]
                else ""
            ),
            "",
        ]
    else:
        lines += [
            "## Experiment A - natural-language factorial",
            "",
            "Not run (no runs.jsonl). See IMPLEMENTATION_STATUS.md.",
            "",
        ]
    if perf_export and perf_export.is_file():
        export = json.loads(perf_export.read_text())
        samples = export.get("samples", [])
        write_performance_csv(samples, out_dir / "performance.csv")
        summary = (export.get("job") or {}).get("summary") or {}
        result["performance"] = summary
        section = "Experiment B - fixed SQL" + (
            " (SYNTHETIC / NON-SINGAPORE, separate)" if manifest.get("synthetic") else ""
        )
        lines += [
            f"## {section}",
            "",
            "| Workload | Valid pairs | Hash match | v3 p50 ms | DuckDB p50 ms | Speedup | Reason |",
            "|---|---|---|---|---|---|---|",
        ]
        for wid, w in (summary.get("workloads") or {}).items():
            if w.get("disabled"):
                lines.append(f"| {wid} | - | - | - | - | - | disabled: {w['reason']} |")
                continue
            lines.append(
                f"| {wid} | {w['valid_pairs']} | {w['result_hash_match']} | "
                f"{w['wall_ms']['Athena engine version 3']['p50']} | {w['wall_ms']['DuckDB']['p50']} | "
                f"{w.get('speedup')} | {w.get('speedup_reason') or ''} |"
            )
        lines += [
            "",
            "P95 with n<30 is exploratory (nearest rank). Client wall time includes 0.5-2 s polling "
            "jitter; engine time is reported separately in performance.csv.",
            "",
        ]
    methodology = {
        "seed": 20261209,
        "gold_repeats": 3,
        "performance_repeats": 10,
        "warmups_per_engine": 2,
        "min_valid_pairs_for_speedup": 8,
        "scoring": "deterministic rubric (eval/rubric.json) + numeric "
        "exact / 0.01 pp; narrative caveats pending human review; no LLM judge",
        "references": "independent local DuckDB + PyArrow cross-checks over curated Parquet",
        "release_id": manifest["release_id"],
        "dataset_hash": manifest["dataset_hash"],
    }
    (out_dir / "methodology.json").write_text(json.dumps(methodology, indent=1))
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str))
    if costs_path and costs_path.is_file():
        (out_dir / "costs.json").write_text(costs_path.read_text())
    (out_dir / "benchmark-report.md").write_text("\n".join(lines) + "\n")
    return result
