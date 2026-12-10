"""Admin CLI: preflight | ingest | context-setup | fixture | review-stations."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from onecity_core.logging_setup import configure_logging
from onecity_core.settings import REPO_ROOT


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    ap = argparse.ArgumentParser(prog="onecity_ingest")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pf = sub.add_parser("preflight")
    pf.add_argument("--out", default=str(REPO_ROOT / "PREFLIGHT.md"))
    pf.add_argument("--json", default=str(REPO_ROOT / "docs" / "evidence" / "preflight.json"))
    ing = sub.add_parser("ingest")
    ing.add_argument("--bucket", required=True)
    ing.add_argument("--months", type=int, default=3)
    ctx = sub.add_parser("context-setup")
    ctx.add_argument("--bucket", required=True)
    ctx.add_argument("--release-id", required=True)
    ctx.add_argument("--ingestion-role-arn", required=True)
    ctx.add_argument("--ontology-id", default=None)
    fx = sub.add_parser("fixture")
    fx.add_argument("--root", default=str(Path(tempfile.gettempdir()) / "onecity-dev"))
    args = ap.parse_args(argv)

    if args.cmd == "preflight":
        from onecity_ingest.preflight import main as run

        return run(Path(args.out), Path(args.json))
    if args.cmd == "fixture":
        from onecity_ingest.fixture import build_fixture_release

        m = build_fixture_release(Path(args.root))
        print(json.dumps({"release_id": m["release_id"], "releases_dir": str(Path(args.root) / "releases")}))
        return 0
    import boto3

    from onecity_ingest.release import S3Writer

    s3 = boto3.client("s3")
    writer = S3Writer(s3, args.bucket)
    if args.cmd == "ingest":
        import httpx

        from onecity_ingest.pipeline import INGEST_CONFIG, run_ingest
        from onecity_ingest.sources import DataGovClient, LtaClient, read_lta_key

        key = read_lta_key(boto3.client("ssm"), INGEST_CONFIG["lta_key_parameter"])
        manifest = run_ingest(
            writer=writer,
            lta=LtaClient(key),
            datagov=DataGovClient(),
            http=httpx.Client(timeout=120, follow_redirects=True),
            glue=boto3.client("glue"),
            months_wanted=args.months,
            golden_path=REPO_ROOT / "eval" / "golden-questions.json",
        )
        print(
            json.dumps(
                {
                    "release_id": manifest["release_id"],
                    "months": manifest["months"],
                    "disabled_cases": manifest["disabled_cases"],
                },
                indent=1,
            )
        )
        return 0
    if args.cmd == "context-setup":
        from onecity_ingest.context_setup import setup_context

        manifest = json.loads(writer.get(f"releases/{args.release_id}/manifest.json"))
        docs = [
            {
                "filename": d["filename"],
                "sha256": d["sha256"],
                "text": writer.get(f"releases/{args.release_id}/docs/{d['filename']}").decode(),
            }
            for d in manifest["corpus"]["documents"]
        ]
        account = boto3.client("sts").get_caller_identity()["Account"]
        section = setup_context(
            boto3.client("context"),
            writer=writer,
            manifest=manifest,
            account_id=account,
            region=boto3.session.Session().region_name or "us-east-1",
            ingestion_role_arn=args.ingestion_role_arn,
            docs=docs,
            ontology_id=args.ontology_id,
        )
        print(json.dumps(section, indent=1, default=str))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
