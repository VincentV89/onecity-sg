"""Immutable RunConfig resolved once at API submission (specs/03 isolation contract).

The two flags are copied verbatim from the request; nothing downstream may change them. Adapters are built
from this object only (worker factory), never from prompt content or global mutable defaults.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from types import MappingProxyType
from typing import Any

from onecity_core.hashing import sha256_json
from onecity_core.modes import mode_for
from onecity_core.prompt import PROMPT_VERSION, prompt_hash
from onecity_core.releases import Release
from onecity_core.settings import Settings
from onecity_core.timeutil import utc_now_iso

# Opus 5.5 rejects `temperature` ("deprecated for this model", preflight evidence); see ADR-0012.
MODEL_SETTINGS = MappingProxyType({"maxTokens": 2000, "temperature": None, "seed": None})


@dataclass(frozen=True)
class RunConfig:
    context_enabled: bool
    duckdb_enabled: bool
    mode_id: str
    discovery: str
    engine: str
    workgroup: str
    release_id: str
    glue_database: str
    dataset_hash: str
    corpus_digest: str
    baseline_index_digest: str | None
    context_id: str | None
    context_manifest_digest: str | None
    model_id: str
    model_settings: tuple[tuple[str, Any], ...]
    prompt_version: str
    prompt_hash: str
    budgets: tuple[tuple[str, int], ...]
    requested_at: str
    execution_kind: str

    @property
    def budget(self) -> dict[str, int]:
        return dict(self.budgets)

    def common_settings(self) -> dict[str, Any]:
        """Settings that must be identical across the A/B/C/D children of a compare."""
        return {
            "release_id": self.release_id,
            "glue_database": self.glue_database,
            "dataset_hash": self.dataset_hash,
            "corpus_digest": self.corpus_digest,
            "model_id": self.model_id,
            "model_settings": dict(self.model_settings),
            "prompt_version": self.prompt_version,
            "prompt_hash": self.prompt_hash,
            "budgets": dict(self.budgets),
        }

    def to_record(self) -> dict[str, Any]:
        d = asdict(self)
        d["model_settings"] = dict(self.model_settings)
        d["budgets"] = dict(self.budgets)
        d["common_settings_hash"] = sha256_json(self.common_settings())
        d["run_config_hash"] = sha256_json({k: v for k, v in d.items() if k != "common_settings_hash"})
        return d

    @classmethod
    def from_record(cls, d: dict[str, Any]) -> RunConfig:
        fields = {k: v for k, v in d.items() if k not in {"common_settings_hash", "run_config_hash"}}
        fields["model_settings"] = tuple(sorted(dict(fields["model_settings"]).items()))
        fields["budgets"] = tuple(sorted((k, int(v)) for k, v in dict(fields["budgets"]).items()))
        cfg = cls(**fields)
        if "run_config_hash" in d and cfg.to_record()["run_config_hash"] != d["run_config_hash"]:
            raise ValueError("persisted RunConfig hash mismatch; record was mutated")
        return cfg

    def effective_config_view(self) -> dict[str, Any]:
        rec = self.to_record()
        return {
            "context_enabled": self.context_enabled,
            "duckdb_enabled": self.duckdb_enabled,
            "mode_id": self.mode_id,
            "engine": self.engine,
            "workgroup": self.workgroup,
            "release_id": self.release_id,
            "model_id": self.model_id,
            "prompt_hash": self.prompt_hash,
            "dataset_hash": self.dataset_hash,
            "discovery_digest": self.context_manifest_digest
            if self.context_enabled
            else self.baseline_index_digest,
            "discovery": self.discovery,
            "prompt_version": self.prompt_version,
            "model_settings": dict(self.model_settings),
            "budgets": dict(self.budgets),
            "baseline_index_digest": self.baseline_index_digest,
            "context_id": self.context_id if self.context_enabled else None,
            "context_manifest_digest": self.context_manifest_digest,
            "corpus_digest": self.corpus_digest,
            "requested_at": self.requested_at,
            "execution_kind": self.execution_kind,
            "common_settings_hash": rec["common_settings_hash"],
            "run_config_hash": rec["run_config_hash"],
        }


def budgets_from_settings(settings: Settings) -> tuple[tuple[str, int], ...]:
    return tuple(
        sorted(
            {
                "discovery_calls": settings.discovery_calls,
                "evidence_chunks": settings.evidence_chunks,
                "evidence_tokens": settings.evidence_tokens,
                "max_sql_calls": settings.max_sql_calls,
                "repairs_per_query": 1,
                "run_seconds": settings.interactive_run_seconds,
                "query_seconds": settings.interactive_query_seconds,
                "max_rows": settings.max_rows,
            }.items()
        )
    )


def resolve_run_config(
    *,
    context_enabled: bool,
    duckdb_enabled: bool,
    release: Release,
    settings: Settings,
    execution_kind: str,
    requested_at: str | None = None,
) -> RunConfig:
    mode = mode_for(context_enabled, duckdb_enabled)
    model_id = settings.model_id or ("MOCK_MODEL" if settings.fixture_mode else "")
    if not model_id:
        raise ValueError("model_id is not configured")
    return RunConfig(
        context_enabled=context_enabled,
        duckdb_enabled=duckdb_enabled,
        mode_id=mode.id,
        discovery=mode.discovery,
        engine=mode.engine,
        workgroup=mode.workgroup(settings),
        release_id=release.release_id,
        glue_database=release.glue_database,
        dataset_hash=release.dataset_hash,
        corpus_digest=release.corpus_digest,
        baseline_index_digest=release.baseline_index_digest,
        context_id=release.context_id,
        context_manifest_digest=release.context_manifest_digest,
        model_id=model_id,
        model_settings=tuple(sorted(MODEL_SETTINGS.items())),
        prompt_version=PROMPT_VERSION,
        prompt_hash=prompt_hash(),
        budgets=budgets_from_settings(settings),
        requested_at=requested_at or utc_now_iso(),
        execution_kind=execution_kind,
    )
