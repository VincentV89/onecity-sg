"""Evaluator CLI (separate evaluator IAM role; never deployed with the app).

python -m onecity_eval references --release-dir DIR --manifest FILE --out DIR
python -m onecity_eval factorial  --api URL --release-id ID --out DIR [--repetitions 3]
python -m onecity_eval benchmark  --api URL --release-id ID --out DIR [--repetitions 10]
python -m onecity_eval report     --out DIR --manifest FILE [--runs runs.jsonl --refs DIR --perf export.json]
python -m onecity_eval score      --runs runs.jsonl --refs DIR      (re-scoring is byte-reproducible)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from onecity_core.settings import REPO_ROOT


def _token() -> str:
    if os.environ.get("ONECITY_TOKEN"):
        return os.environ["ONECITY_TOKEN"]
    from onecity_eval.runner import cognito_token

    return cognito_token(
        os.environ.get("AWS_REGION", "us-east-1"),
        os.environ["ONECITY_COGNITO_CLIENT_ID"],
        os.environ["ONECITY_EVAL_USER"],
        os.environ["ONECITY_EVAL_PASSWORD"],
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="onecity_eval")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("references")
    r.add_argument("--release-dir", required=True)
    r.add_argument("--manifest", required=True)
    r.add_argument("--out", required=True)
    for name in ("factorial", "benchmark"):
        p = sub.add_parser(name)
        p.add_argument("--api", required=True)
        p.add_argument("--release-id", required=True)
        p.add_argument("--out", required=True)
        p.add_argument("--repetitions", type=int, default=3 if name == "factorial" else 10)
        p.add_argument("--seed", type=int, default=20261209)
        p.add_argument("--workloads", default="P01,P02,P03,P04,P05,P06,P07")
        p.add_argument("--cases", default="")
    rep = sub.add_parser("report")
    rep.add_argument("--out", required=True)
    rep.add_argument("--manifest", required=True)
    rep.add_argument("--runs")
    rep.add_argument("--refs")
    rep.add_argument("--perf")
    rep.add_argument("--costs")
    sc = sub.add_parser("score")
    sc.add_argument("--runs", required=True)
    sc.add_argument("--refs", required=True)
    args = ap.parse_args(argv)

    if args.cmd == "references":
        from onecity_eval.references import generate

        res = generate(
            REPO_ROOT / "eval" / "golden-questions.json",
            Path(args.release_dir),
            json.loads(Path(args.manifest).read_text()),
            Path(args.out),
        )
        print(
            json.dumps(
                {k: res[k] for k in ("enabled_count", "disabled", "cross_checks")}, indent=1, default=str
            )
        )
        return 0
    if args.cmd in {"factorial", "benchmark"}:
        import boto3

        from onecity_eval.costs import CostGuard
        from onecity_eval.runner import ApiClient, fixed_sql_benchmark, gold_factorial

        out = Path(args.out)
        try:
            ce = boto3.client("ce", region_name="us-east-1")
        except Exception:
            ce = None
        guard = CostGuard(out / "costs.json", ce)
        api = ApiClient(args.api, _token())
        if args.cmd == "factorial":
            gold_factorial(
                api,
                args.release_id,
                out,
                repetitions=args.repetitions,
                seed=args.seed,
                guard=guard,
                case_ids=[c for c in args.cases.split(",") if c] or None,
            )
        else:
            fixed_sql_benchmark(
                api,
                args.release_id,
                out,
                workload_ids=args.workloads.split(","),
                repetitions=args.repetitions,
                seed=args.seed,
                guard=guard,
            )
        return 0
    if args.cmd == "report":
        from onecity_eval.report import build_report

        build_report(
            Path(args.out),
            runs_path=Path(args.runs) if args.runs else None,
            ref_dir=Path(args.refs) if args.refs else None,
            perf_export=Path(args.perf) if args.perf else None,
            manifest=json.loads(Path(args.manifest).read_text()),
            costs_path=Path(args.costs) if args.costs else None,
        )
        return 0
    if args.cmd == "score":
        from onecity_eval.report import load_refs, load_runs
        from onecity_eval.scorer import score_all

        for s in score_all(load_runs(Path(args.runs)), load_refs(Path(args.refs))):
            print(json.dumps(s, sort_keys=True))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
