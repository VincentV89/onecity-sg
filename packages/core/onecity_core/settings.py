"""Runtime settings resolved from environment variables plus versioned config/*.json.

Mocks and dev auth are only permitted when ONECITY_ENV is `dev` or `test`; a staging/prod process that is
configured with mock adapters refuses to start (no mock data in a deployed live UI, spec 02 state rules).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]

DEV_ENVS = frozenset({"dev", "test"})


class SettingsError(RuntimeError):
    pass


def _config_dir() -> Path:
    return Path(os.environ.get("ONECITY_CONFIG_DIR", REPO_ROOT / "config"))


@lru_cache(maxsize=4)
def load_json_config(name: str) -> dict[str, Any]:
    return json.loads((_config_dir() / name).read_text())


def defaults() -> dict[str, Any]:
    return load_json_config("defaults.json")


@dataclass(frozen=True)
class Settings:
    env: str = "dev"
    region: str = "us-east-1"
    adapters: str = "live"  # live | mock
    auth_mode: str = "cognito"  # cognito | dev
    store: str = "memory"  # memory | dynamodb
    table_name: str | None = None
    artifacts_bucket: str | None = None
    data_bucket: str | None = None
    releases_dir: str | None = None
    mode_queue_urls: dict[str, str] = field(default_factory=dict)
    perf_queue_url: str | None = None
    workgroup_v3: str = "onecity-v3-dev"
    workgroup_duckdb: str = "onecity-duckdb-dev"
    model_id: str | None = None
    cognito_user_pool_id: str | None = None
    cognito_client_id: str | None = None
    admin_group: str = "admin"
    kill_switch_param: str | None = None
    worker_mode: str = "ALL"
    static_dir: str | None = None
    public_questions_path: str | None = None
    max_question_chars: int = 2000
    discovery_calls: int = 4
    evidence_chunks: int = 8
    evidence_tokens: int = 6000
    max_sql_calls: int = 5
    interactive_run_seconds: int = 180
    interactive_query_seconds: int = 90
    benchmark_query_seconds: int = 180
    max_rows: int = 1000
    global_active_runs: int = 4
    per_user_active_runs: int = 1
    daily_queries_per_user: int = 50
    warmups_per_engine: int = 2
    performance_repeats: int = 10
    benchmark_seed: int = 20261209

    @property
    def fixture_mode(self) -> bool:
        return self.adapters == "mock"

    def validate(self) -> Settings:
        if self.adapters not in {"live", "mock"}:
            raise SettingsError(f"ONECITY_ADAPTERS must be live|mock, got {self.adapters!r}")
        if self.adapters == "mock" and self.env not in DEV_ENVS:
            raise SettingsError("MOCK adapters are only permitted when ONECITY_ENV is dev or test")
        if self.auth_mode == "dev" and self.env not in DEV_ENVS:
            raise SettingsError("dev auth is only permitted when ONECITY_ENV is dev or test")
        if self.auth_mode == "cognito" and self.env not in DEV_ENVS:
            if not (self.cognito_user_pool_id and self.cognito_client_id):
                raise SettingsError("Cognito user pool and client id are required outside dev")
        if self.adapters == "live" and self.env not in DEV_ENVS and not self.model_id:
            raise SettingsError("ONECITY_MODEL_ID must be pinned outside dev")
        return self


def _env_json(name: str) -> dict[str, str]:
    raw = os.environ.get(name)
    return json.loads(raw) if raw else {}


def load_settings() -> Settings:
    d = defaults()
    env = os.environ.get
    settings = Settings(
        env=env("ONECITY_ENV", "dev"),
        region=env("AWS_REGION", d["region"]),
        adapters=env("ONECITY_ADAPTERS", "live"),
        auth_mode=env("ONECITY_AUTH", "cognito"),
        store=env("ONECITY_STORE", "memory"),
        table_name=env("ONECITY_TABLE"),
        artifacts_bucket=env("ONECITY_ARTIFACTS_BUCKET"),
        data_bucket=env("ONECITY_DATA_BUCKET"),
        releases_dir=env("ONECITY_RELEASES_DIR"),
        mode_queue_urls=_env_json("ONECITY_MODE_QUEUE_URLS"),
        perf_queue_url=env("ONECITY_PERF_QUEUE_URL"),
        workgroup_v3=env("ONECITY_WORKGROUP_V3", "onecity-v3-dev"),
        workgroup_duckdb=env("ONECITY_WORKGROUP_DUCKDB", "onecity-duckdb-dev"),
        model_id=env("ONECITY_MODEL_ID", d.get("model_id")),
        cognito_user_pool_id=env("ONECITY_COGNITO_USER_POOL_ID"),
        cognito_client_id=env("ONECITY_COGNITO_CLIENT_ID"),
        admin_group=env("ONECITY_ADMIN_GROUP", "admin"),
        kill_switch_param=env("ONECITY_KILL_SWITCH_PARAM"),
        worker_mode=env("ONECITY_WORKER_MODE", "ALL"),
        static_dir=env("ONECITY_STATIC_DIR"),
        public_questions_path=env("ONECITY_PUBLIC_QUESTIONS"),
        max_question_chars=int(d["max_question_chars"]),
        discovery_calls=int(d["discovery_calls"]),
        evidence_chunks=int(d["evidence_chunks"]),
        evidence_tokens=int(d["evidence_tokens"]),
        max_sql_calls=int(d["max_sql_calls"]),
        interactive_run_seconds=int(d["interactive_run_seconds"]),
        interactive_query_seconds=int(d["interactive_query_seconds"]),
        benchmark_query_seconds=int(d["benchmark_query_seconds"]),
        max_rows=int(d["max_rows"]),
        global_active_runs=int(d["global_active_runs"]),
        per_user_active_runs=int(d["per_user_active_runs"]),
        daily_queries_per_user=int(env("ONECITY_DAILY_QUERIES", d["daily_queries_per_user"])),
        warmups_per_engine=int(d["warmups_per_engine"]),
        performance_repeats=int(d["performance_repeats"]),
        benchmark_seed=int(d["benchmark_seed"]),
    )
    return settings.validate()
