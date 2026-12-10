"""Release assembly: curated Parquet layout, Glue registration, docs corpus, baseline index and frozen manifest.

Layout (specs/04 storage):
  raw/{source}/{retrieved_utc}/{sha256}/{file}                       immutable raw objects
  releases/{release_id}/{table}/year_month=YYYY-MM/part-00000.parquet facts (Snappy)
  releases/{release_id}/{table}/part-00000.parquet                    dimensions (unpartitioned)
  releases/{release_id}/docs/*.md, baseline_index.json, manifest.json
  releases/index.json                                                 list of frozen releases
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
from onecity_core.hashing import sha256_bytes, sha256_json
from onecity_core.settings import REPO_ROOT
from onecity_core.timeutil import utc_now_iso

from onecity_ingest.corpus import build_baseline_index, corpus_digest, leakage_scan, render_corpus

GEO_CASES = ("Q01", "Q27", "Q28")
GEO_WORKLOADS = ("P03",)
COVERAGE_GATE = 0.98
MAX_ROWS_PER_FILE = 8_000_000  # ~64-256 MiB Snappy for these narrow tables

GLUE_TYPES = {
    pa.string(): "string",
    pa.int32(): "int",
    pa.int64(): "bigint",
    pa.float64(): "double",
    pa.bool_(): "boolean",
}

DIM_NODE_SCHEMA = pa.schema(
    [
        ("mode", pa.string()),
        ("node_code", pa.string()),
        ("node_name", pa.string()),
        ("area_id", pa.string()),
        ("lat", pa.float64()),
        ("lon", pa.float64()),
        ("mapping_status", pa.string()),
        ("cbd_demo", pa.bool_()),
    ]
)
DIM_AREA_SCHEMA = pa.schema(
    [
        ("area_id", pa.string()),
        ("area_name", pa.string()),
        ("region_name", pa.string()),
        ("boundary_version", pa.string()),
    ]
)
DIM_CALENDAR_SCHEMA = pa.schema(
    [
        ("year_month", pa.string()),
        ("day_type", pa.string()),
        ("day_count", pa.int32()),
        ("calendar_version", pa.string()),
    ]
)
DIM_ALIAS_SCHEMA = pa.schema([("alias", pa.string()), ("node_code", pa.string()), ("source", pa.string())])


class Writer(ABC):
    @abstractmethod
    def put(self, key: str, data: bytes) -> str: ...

    @abstractmethod
    def get(self, key: str) -> bytes | None: ...

    @abstractmethod
    def location(self, prefix: str) -> str: ...


class LocalWriter(Writer):
    def __init__(self, root: Path):
        self.root = root

    def put(self, key, data):
        p = self.root / key
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return str(p)

    def get(self, key):
        p = self.root / key
        return p.read_bytes() if p.is_file() else None

    def location(self, prefix):
        return str((self.root / prefix).resolve())


class S3Writer(Writer):
    def __init__(self, s3: Any, bucket: str):
        self.s3, self.bucket = s3, bucket

    def put(self, key, data):
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, ServerSideEncryption="AES256")
        return f"s3://{self.bucket}/{key}"

    def get(self, key):
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except self.s3.exceptions.NoSuchKey:
            return None

    def location(self, prefix):
        return f"s3://{self.bucket}/{prefix.rstrip('/')}/"


def git_sha() -> str:
    """Transform code version for the manifest (CI sets GITHUB_SHA; local runs ask git)."""
    if os.environ.get("GITHUB_SHA"):
        return os.environ["GITHUB_SHA"]
    git = shutil.which("git")
    if git is None:
        return "unknown"
    try:
        return subprocess.run(  # noqa: S603 - fixed argv, resolved executable
            [git, "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def safe_release_id(months: list[str], dataset_hash: str, prefix: str = "sg") -> str:
    return f"{prefix}-{months[0].replace('-', '')}-{months[-1].replace('-', '')}-{dataset_hash[:8]}"


def glue_database_name(release_id: str) -> str:
    return "onecity_" + re.sub(r"[^a-z0-9_]", "_", release_id.lower())


def parquet_bytes(table: pa.Table) -> bytes:
    buf = io.BytesIO()
    pq.write_table(table, buf, compression="snappy", row_group_size=1_000_000)
    return buf.getvalue()


def write_table_files(
    writer: Writer, release_id: str, name: str, table: pa.Table, year_month: str | None = None
) -> list[dict[str, Any]]:
    prefix = f"releases/{release_id}/{name}/" + (f"year_month={year_month}/" if year_month else "")
    files = []
    for i, start in enumerate(range(0, max(table.num_rows, 1), MAX_ROWS_PER_FILE)):
        part = table.slice(start, MAX_ROWS_PER_FILE)
        data = parquet_bytes(part)
        key = f"{prefix}part-{i:05d}.parquet"
        writer.put(key, data)
        files.append({"key": key, "rows": part.num_rows, "bytes": len(data), "sha256": sha256_bytes(data)})
    return files


def glue_columns(schema: pa.Schema) -> list[dict[str, str]]:
    return [{"Name": f.name, "Type": GLUE_TYPES[f.type]} for f in schema]


def register_glue(
    glue: Any,
    database: str,
    writer: Writer,
    release_id: str,
    tables: dict[str, dict[str, Any]],
    description: str,
) -> None:
    """Create the versioned database and explicit external Hive Parquet tables with explicit partitions."""
    glue.create_database(DatabaseInput={"Name": database, "Description": description})
    for name, t in tables.items():
        location = writer.location(f"releases/{release_id}/{name}")
        part_keys = [{"Name": "year_month", "Type": "string"}] if t["partitioned"] else []
        glue.create_table(
            DatabaseName=database,
            TableInput={
                "Name": name,
                "TableType": "EXTERNAL_TABLE",
                "Parameters": {
                    "classification": "parquet",
                    "EXTERNAL": "TRUE",
                    "parquet.compression": "SNAPPY",
                    "onecity.release_id": release_id,
                },
                "PartitionKeys": part_keys,
                "StorageDescriptor": {
                    "Columns": glue_columns(t["schema"]),
                    "Location": location,
                    "InputFormat": "org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat",
                    "OutputFormat": "org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat",
                    "SerdeInfo": {
                        "SerializationLibrary": "org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe"
                    },
                },
            },
        )
        if t["partitioned"]:
            parts = [
                {
                    "Values": [ym],
                    "StorageDescriptor": {
                        "Columns": glue_columns(t["schema"]),
                        "Location": f"{location.rstrip('/')}/year_month={ym}/",
                        "InputFormat": "org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat",
                        "OutputFormat": "org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat",
                        "SerdeInfo": {
                            "SerializationLibrary": "org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe"
                        },
                    },
                }
                for ym in t["partitions"]
            ]
            res = glue.batch_create_partition(DatabaseName=database, TableName=name, PartitionInputList=parts)
            if res.get("Errors"):
                raise RuntimeError(f"Glue partition errors for {name}: {res['Errors']}")


def coverage_rows(coverage: dict[str, dict[str, dict[str, float]]]) -> str:
    lines = [
        "| Mode | Month | Trip-weighted both-ends mapped | Origin mapped | Destination mapped | Gate (>=98%) |",
        "|---|---|---|---|---|---|",
    ]
    for mode in sorted(coverage):
        for ym in sorted(coverage[mode]):
            c = coverage[mode][ym]
            lines.append(
                f"| {mode} | {ym} | {c['both'] * 100:.2f}% | {c['origin'] * 100:.2f}% | "
                f"{c['destination'] * 100:.2f}% | {'pass' if c['both'] >= COVERAGE_GATE else 'FAIL'} |"
            )
    return "\n".join(lines)


def disabled_cases(coverage: dict[str, dict[str, dict[str, float]]], m1: str) -> list[dict[str, str]]:
    out = []
    train = coverage.get("TRAIN", {}).get(m1)
    if train is None or train["both"] < COVERAGE_GATE:
        pct = "missing" if train is None else f"{train['both'] * 100:.2f}%"
        out += [
            {"id": c, "reason": f"TRAIN {m1} trip-weighted mapping coverage {pct} < 98%"} for c in GEO_CASES
        ]
    worst = min((c["both"] for m in coverage.values() for c in m.values()), default=0.0)
    if worst < COVERAGE_GATE:
        out += [
            {"id": w, "reason": f"minimum mode/month mapping coverage {worst * 100:.2f}% < 98%"}
            for w in GEO_WORKLOADS
        ]
    return out


def finalize_release(
    *,
    writer: Writer,
    months: list[str],
    tables: dict[str, dict[str, Any]],
    sources: list[dict[str, Any]],
    qa_reports: list[dict[str, Any]],
    coverage: dict[str, dict[str, dict[str, float]]],
    glue: Any | None,
    prefix: str = "sg",
    synthetic: bool = False,
    label: str | None = None,
    extra: dict[str, Any] | None = None,
    golden_path: Path | None = None,
) -> dict[str, Any]:
    """Write tables, corpus and index; register Glue; write the frozen manifest; update releases/index.json."""
    content_hash = sha256_json(
        {
            "sources": sorted(s.get("sha256") or "" for s in sources),
            "tables": {n: [f["sha256"] for f in t.get("files", [])] for n, t in tables.items()},
        }
    )
    release_id = safe_release_id(months, content_hash, prefix)
    db = glue_database_name(release_id)
    table_meta = {}
    for name, t in tables.items():
        files = []
        if t["partitioned"]:
            for ym, part in t["parts"].items():
                files += write_table_files(writer, release_id, name, part, ym)
        else:
            files = write_table_files(writer, release_id, name, t["table"])
        t["files"] = files
        t["partitions"] = sorted(t["parts"]) if t["partitioned"] else []
        table_meta[name] = {
            "rows": sum(f["rows"] for f in files),
            "bytes": sum(f["bytes"] for f in files),
            "files": files,
            "partitions": t["partitions"],
            "columns": [f.name for f in t["schema"]],
        }
    dataset_hash = sha256_json({n: [f["sha256"] for f in m["files"]] for n, m in sorted(table_meta.items())})
    disabled = disabled_cases(coverage, months[-1]) if not synthetic else []
    facts = {
        "release_id": release_id,
        "glue_database": db,
        "months_list": ", ".join(months),
        "M1": months[-1],
        "M0": months[-2] if len(months) > 1 else "not available",
        "dataset_hash": dataset_hash,
        "coverage_table": coverage_rows(coverage) if coverage else "No geographic mapping computed.",
        "optional_note": "",
        "source_rows": "",
        "disabled_note": ", ".join(f"{d['id']} ({d['reason']})" for d in disabled) or "none",
    }
    uri_prefix = writer.location(f"releases/{release_id}/docs")
    docs = render_corpus(facts, uri_prefix if uri_prefix.startswith("s3://") else f"docs://{release_id}/docs")
    if golden_path:
        leaks = leakage_scan(docs, golden_path)
        if leaks:
            raise RuntimeError(f"gold leakage into corpus: {leaks}")
    for d in docs:
        writer.put(f"releases/{release_id}/docs/{d.filename}", d.text.encode())
    index = build_baseline_index(docs)
    writer.put(f"releases/{release_id}/baseline_index.json", json.dumps(index).encode())
    if glue is not None:
        register_glue(glue, db, writer, release_id, tables, f"OneCity SG frozen release {release_id}")
    manifest = {
        "release_id": release_id,
        "label": label or "Singapore public data (LTA DataMall, URA via data.gov.sg)",
        "synthetic": synthetic,
        "months": months,
        "glue_database": db,
        "dataset_hash": dataset_hash,
        "sources": sources,
        "qa": qa_reports,
        "tables": table_meta,
        "mapping_coverage": coverage,
        "disabled_cases": disabled,
        "coverage_gaps": [d["reason"] for d in disabled],
        "corpus": {
            "digest": corpus_digest(docs),
            "documents": [
                {"doc_id": d.doc_id, "filename": d.filename, "sha256": d.sha256, "uri": d.uri} for d in docs
            ],
        },
        "baseline_index": {
            "digest": index["digest"],
            "index_version": index["index_version"],
            "chunks": len(index["chunks"]),
        },
        "context": {"status": "not_configured"},
        "transform_git_sha": git_sha(),
        "created_at": utc_now_iso(),
        **(extra or {}),
    }
    manifest["frozen"] = True
    manifest["frozen_at"] = utc_now_iso()
    writer.put(f"releases/{release_id}/manifest.json", json.dumps(manifest, indent=1, default=str).encode())
    idx_raw = writer.get("releases/index.json")
    idx = json.loads(idx_raw) if idx_raw else {"releases": []}
    if release_id not in idx["releases"]:
        idx["releases"].append(release_id)
    writer.put("releases/index.json", json.dumps(idx, indent=1).encode())
    return manifest
