"""Adapter factory: exactly one DiscoveryAdapter and one QueryAdapter per run, chosen from RunConfig only.

Each run gets fresh clients, budgets and counters (no shared memory, caches or plans across modes).
A baseline run never constructs a Context client. MOCK_ clients exist only in dev/test (settings.validate).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from onecity_contracts.errors import ErrorCode, OneCityError
from onecity_core.releases import Release
from onecity_core.runconfig import RunConfig
from onecity_core.settings import Settings

from onecity_worker.agent.llm import BedrockLLM, LLMClient
from onecity_worker.discovery.base import DiscoveryAdapter, DiscoveryBudget, SchemaCatalog
from onecity_worker.discovery.baseline import BaselineDiscoveryAdapter
from onecity_worker.discovery.context import ContextDiscoveryAdapter
from onecity_worker.discovery.corpus import ReleaseArtifacts
from onecity_worker.instrumentation import PathCounters
from onecity_worker.query.athena import AthenaQueryAdapter
from onecity_worker.sql_safety import SqlValidator


@dataclass
class RunAdapters:
    discovery: DiscoveryAdapter
    query: AthenaQueryAdapter
    validator: SqlValidator
    llm: LLMClient
    counters: PathCounters
    schema: SchemaCatalog


class ClientProvider:
    """Creates AWS clients. Replaced by MOCK_ClientProvider in dev/test fixture mode."""

    fixture = False

    def __init__(self, settings: Settings):
        self.settings = settings

    def client(self, service: str) -> Any:
        import boto3
        from botocore.config import Config

        return boto3.client(
            service,
            region_name=self.settings.region,
            config=Config(
                retries={"max_attempts": 1, "mode": "standard"}, read_timeout=120, connect_timeout=10
            ),
        )


def build_adapters(
    config: RunConfig,
    release: Release,
    settings: Settings,
    provider: ClientProvider,
    cancel_requested: Callable[[], bool],
) -> RunAdapters:
    counters = PathCounters(settings.workgroup_v3, settings.workgroup_duckdb)
    budget = config.budget
    glue = counters.attach(provider.client("glue"), "glue")
    schema = SchemaCatalog.from_glue(glue, config.glue_database)
    disc_budget = DiscoveryBudget(
        budget["discovery_calls"], budget["evidence_chunks"], budget["evidence_tokens"]
    )
    discovery: DiscoveryAdapter
    if config.discovery == "aws_context":
        if not config.context_id:
            raise OneCityError(ErrorCode.CONTEXT_UNAVAILABLE, "release has no Agent context configured")
        ctx = counters.attach(provider.client("context"), "context")
        discovery = ContextDiscoveryAdapter(schema, disc_budget, ctx, config.context_id, counters)
    elif config.discovery == "glue_bm25":
        artifacts = ReleaseArtifacts(
            release.release_id,
            releases_dir=settings.releases_dir,
            data_bucket=settings.data_bucket,
            s3=provider.client("s3"),
            region=settings.region,
        )
        index = artifacts.baseline_index(config.baseline_index_digest)
        discovery = BaselineDiscoveryAdapter(schema, disc_budget, index, counters)
    else:
        raise ValueError(config.discovery)
    athena = counters.attach(provider.client("athena"), "athena")
    query = AthenaQueryAdapter(
        athena,
        workgroup=config.workgroup,
        engine=config.engine,
        database=config.glue_database,
        max_rows=budget["max_rows"],
        query_timeout_s=budget["query_seconds"],
        cancel_requested=cancel_requested,
    )
    validator = SqlValidator(schema, max_rows=budget["max_rows"], allowed_parameters=release.parameters())
    llm = (
        provider.llm(config)
        if hasattr(provider, "llm")
        else BedrockLLM(
            counters.attach(provider.client("bedrock-runtime"), "bedrock"),
            config.model_id,
            max_tokens=int(dict(config.model_settings)["maxTokens"]),
        )
    )
    return RunAdapters(discovery, query, validator, llm, counters, schema)
