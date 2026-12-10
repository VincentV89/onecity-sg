"""Frozen release registry. A release is usable only when its manifest is marked frozen (QA passed).

Releases come from `releases/index.json` + `releases/{id}/manifest.json` in the data bucket (live) or a local
directory (dev/test). No release is ever inferred from today's date (specs/04).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from onecity_core.settings import Settings


@dataclass(frozen=True)
class Release:
    release_id: str
    frozen: bool
    months: tuple[str, ...]
    dataset_hash: str
    glue_database: str
    corpus_digest: str
    baseline_index_digest: str | None
    context_id: str | None
    context_manifest_digest: str | None
    synthetic: bool = False
    label: str = "Singapore public data (LTA DataMall, URA via data.gov.sg)"
    manifest: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)

    @property
    def m1(self) -> str:
        return self.months[-1]

    @property
    def m0(self) -> str | None:
        return self.months[-2] if len(self.months) >= 2 else None

    def parameters(self) -> dict[str, str]:
        params = {"M1": self.m1}
        if self.m0:
            params["M0"] = self.m0
        return params

    def public_view(self) -> dict[str, Any]:
        m = self.manifest
        return {
            "release_id": self.release_id,
            "frozen": self.frozen,
            "months": list(self.months),
            "M0": self.m0,
            "M1": self.m1,
            "dataset_hash": self.dataset_hash,
            "glue_database": self.glue_database,
            "label": self.label,
            "synthetic": self.synthetic,
            "frozen_at": m.get("frozen_at"),
            "context_status": (m.get("context") or {}).get("status", "not_configured"),
            "mapping_coverage": m.get("mapping_coverage", {}),
            "disabled_cases": m.get("disabled_cases", []),
            "tables": m.get("tables", {}),
            "sources": [
                {k: s.get(k) for k in ("id", "url", "licence", "retrieved_utc", "sha256", "rows", "bytes")}
                for s in m.get("sources", [])
            ],
            "coverage_gaps": m.get("coverage_gaps", []),
            "corpus_digest": self.corpus_digest,
            "baseline_index_digest": self.baseline_index_digest,
        }


def release_from_manifest(m: dict[str, Any]) -> Release:
    ctx = m.get("context") or {}
    return Release(
        release_id=m["release_id"],
        frozen=bool(m.get("frozen")),
        months=tuple(m["months"]),
        dataset_hash=m["dataset_hash"],
        glue_database=m["glue_database"],
        corpus_digest=m["corpus"]["digest"],
        baseline_index_digest=(m.get("baseline_index") or {}).get("digest"),
        context_id=ctx.get("context_id"),
        context_manifest_digest=ctx.get("manifest_digest"),
        synthetic=bool(m.get("synthetic", False)),
        label=m.get("label", Release.label),
        manifest=m,
    )


class ReleaseRegistry:
    def __init__(self, settings: Settings, s3_client: Any | None = None):
        self._settings = settings
        self._s3 = s3_client

    def _read(self, key: str) -> dict[str, Any] | None:
        if self._settings.releases_dir:
            path = Path(self._settings.releases_dir) / key
            return json.loads(path.read_text()) if path.is_file() else None
        if not self._settings.data_bucket:
            return None
        s3 = self._s3
        if s3 is None:
            import boto3

            s3 = self._s3 = boto3.client("s3", region_name=self._settings.region)
        try:
            obj = s3.get_object(Bucket=self._settings.data_bucket, Key=f"releases/{key}")
        except s3.exceptions.NoSuchKey:
            return None
        return json.loads(obj["Body"].read())

    def list(self) -> list[Release]:
        index = self._read("index.json") or {"releases": []}
        out = []
        for rid in index.get("releases", []):
            m = self._read(f"{rid}/manifest.json")
            if m:
                out.append(release_from_manifest(m))
        return out

    def get(self, release_id: str) -> Release | None:
        if "/" in release_id or ".." in release_id:
            return None
        m = self._read(f"{release_id}/manifest.json")
        return release_from_manifest(m) if m else None
