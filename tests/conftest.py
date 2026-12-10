"""Shared fixtures. Every adapter here is a labelled MOCK_ double (dev/test only); live gates live in
tests/live and are skipped unless ONECITY_LIVE=1."""

from __future__ import annotations

import os
import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (
    "packages/contracts",
    "packages/core",
    "services/api",
    "services/worker",
    "pipelines/ingest",
    "eval",
):
    sys.path.insert(0, str(ROOT / p))

os.environ.setdefault("ONECITY_ENV", "test")


@pytest.fixture(scope="session")
def fixture_root(tmp_path_factory) -> Path:
    from onecity_ingest.fixture import build_fixture_release

    root = tmp_path_factory.mktemp("mock_releases")
    build_fixture_release(root)
    return root / "releases"


@pytest.fixture(scope="session")
def fixture_manifest(fixture_root):
    import json

    idx = json.loads((fixture_root / "index.json").read_text())
    return json.loads((fixture_root / idx["releases"][0] / "manifest.json").read_text())


@pytest.fixture
def settings(fixture_root):
    from onecity_core.settings import Settings

    return Settings(
        env="test",
        adapters="mock",
        auth_mode="dev",
        store="memory",
        releases_dir=str(fixture_root),
        workgroup_v3="onecity-v3-test",
        workgroup_duckdb="onecity-duckdb-test",
        model_id=None,
    ).validate()


@pytest.fixture
def make_app(settings):
    """Factory returning (client, api) with an in-process queue and optional MOCK fault injection."""
    from fastapi.testclient import TestClient
    from onecity_api.app import create_app

    def _make(faults=None, **overrides):
        s = replace(settings, **overrides) if overrides else settings
        app = create_app(settings=s, mock_faults=faults or {})
        return TestClient(app), app.state.api

    return _make


def auth(user="alice", admin=False):
    return {"Authorization": f"Bearer dev:{user}{':admin' if admin else ''}"}


@pytest.fixture
def release_id(fixture_manifest):
    return fixture_manifest["release_id"]
