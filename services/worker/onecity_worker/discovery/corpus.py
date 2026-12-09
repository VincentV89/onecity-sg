"""Load the frozen documentation corpus and the deterministic baseline index for a release."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from onecity_contracts.errors import ErrorCode, OneCityError
from onecity_core.hashing import sha256_json

CANONICAL_TABLES = ("fact_od", "fact_node", "dim_node", "dim_area", "dim_calendar", "dim_station_alias")


def index_digest(index: dict[str, Any]) -> str:
    return sha256_json({k: index[k] for k in ("index_version", "corpus_digest", "documents", "chunks")})


def tables_mentioned(text: str) -> list[str]:
    low = text.lower()
    return [t for t in CANONICAL_TABLES if t in low]


class ReleaseArtifacts:
    """Reads release-scoped artifacts (docs, baseline index) from a local dir or the data bucket."""

    def __init__(
        self,
        release_id: str,
        *,
        releases_dir: str | None = None,
        data_bucket: str | None = None,
        s3: Any = None,
        region: str = "us-east-1",
    ):
        self.release_id = release_id
        self._dir = Path(releases_dir) / release_id if releases_dir else None
        self._bucket = data_bucket
        self._s3 = s3
        self._region = region

    def read_json(self, name: str) -> dict[str, Any]:
        if self._dir is not None:
            path = self._dir / name
            if not path.is_file():
                raise OneCityError(ErrorCode.RELEASE_NOT_FOUND, f"missing release artifact {name}")
            return json.loads(path.read_text())
        if self._s3 is None:
            import boto3

            self._s3 = boto3.client("s3", region_name=self._region)
        try:
            body = self._s3.get_object(Bucket=self._bucket, Key=f"releases/{self.release_id}/{name}")["Body"]
        except Exception as e:
            raise OneCityError(ErrorCode.RELEASE_NOT_FOUND, f"cannot read release artifact {name}") from e
        return json.loads(body.read())

    def baseline_index(self, expected_digest: str | None) -> dict[str, Any]:
        index = self.read_json("baseline_index.json")
        digest = index_digest(index)
        if expected_digest and digest != expected_digest:
            raise OneCityError(
                ErrorCode.VALIDATION_FAILED, "baseline index digest does not match the frozen RunConfig"
            )
        return index
