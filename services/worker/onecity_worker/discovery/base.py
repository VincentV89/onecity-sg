"""DiscoveryAdapter contract (specs/03 interfaces, specs/07 tool contract)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any

from onecity_contracts.errors import ErrorCode, OneCityError

from onecity_worker.discovery.text import count_tokens


@dataclass
class EvidenceRecord:
    source_id: str
    uri: str
    title: str
    excerpt: str
    table_ids: list[str]
    relationship_hints: list[dict[str, str]]
    rank: int
    score: float | None
    observed_graph_ids: list[str] | None
    tokens: int = 0
    kind: str = "document"

    def to_tool(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("tokens")
        return d


@dataclass
class DiscoveryBudget:
    max_calls: int
    max_records: int
    max_tokens: int
    calls_used: int = 0
    records_returned: int = 0
    tokens_returned: int = 0

    def take_call(self) -> None:
        if self.calls_used >= self.max_calls:
            raise OneCityError(ErrorCode.BUDGET_EXHAUSTED, f"discovery budget of {self.max_calls} calls used")
        self.calls_used += 1

    def clip(self, records: list[EvidenceRecord]) -> list[EvidenceRecord]:
        """Apply the per-call record and token caps identically for both adapters (ADR-0013)."""
        out, tokens = [], 0
        for r in records:
            r.tokens = count_tokens(r.excerpt) + count_tokens(r.title)
            if len(out) >= self.max_records or tokens + r.tokens > self.max_tokens:
                break
            out.append(r)
            tokens += r.tokens
        self.records_returned += len(out)
        self.tokens_returned += tokens
        return out


@dataclass
class DiscoveryTrace:
    adapter: str
    calls: list[dict[str, Any]] = field(default_factory=list)

    def add(self, **entry: Any) -> None:
        self.calls.append(entry)


class DiscoveryAdapter(ABC):
    name: str

    def __init__(self, schema: SchemaCatalog, budget: DiscoveryBudget):
        self.schema = schema
        self.budget = budget
        self.trace = DiscoveryTrace(self.name)
        self.seen_source_ids: dict[str, EvidenceRecord] = {}

    @abstractmethod
    def discover(self, query: str) -> list[EvidenceRecord]: ...

    def describe_table(self, table_id: str) -> dict[str, Any]:
        """Canonical schema only (column names and types), no hidden semantics. Shared by both modes."""
        return self.schema.describe(table_id)

    def _remember(self, records: list[EvidenceRecord]) -> list[EvidenceRecord]:
        for r in records:
            self.seen_source_ids[r.source_id] = r
        return records

    def adapter_metadata(self) -> str:
        """Only prompt difference between modes (AGENTS.md: same prompts except adapter metadata)."""
        raise NotImplementedError


class SchemaCatalog:
    """Glue table schemas for the frozen release database; drives describe_table and SQL whitelisting."""

    def __init__(
        self,
        database: str,
        tables: dict[str, list[dict[str, str]]],
        partition_keys: dict[str, list[str]] | None = None,
        source: str = "glue",
    ):
        self.database = database
        self.tables = tables
        self.partition_keys = partition_keys or {}
        self.source = source

    @classmethod
    def from_glue(cls, glue: Any, database: str) -> SchemaCatalog:
        tables: dict[str, list[dict[str, str]]] = {}
        parts: dict[str, list[str]] = {}
        paginator = glue.get_paginator("get_tables")
        try:
            for page in paginator.paginate(DatabaseName=database):
                for t in page["TableList"]:
                    cols = [{"name": c["Name"], "type": c["Type"]} for c in t["StorageDescriptor"]["Columns"]]
                    pk = [{"name": c["Name"], "type": c["Type"]} for c in t.get("PartitionKeys", [])]
                    tables[t["Name"]] = cols + pk
                    parts[t["Name"]] = [c["name"] for c in pk]
        except Exception as e:  # botocore ClientError and endpoint errors
            code = getattr(e, "response", {}).get("Error", {}).get("Code", type(e).__name__)
            if code in {"AccessDeniedException", "AccessDenied"}:
                raise OneCityError(ErrorCode.DEPENDENCY_ACCESS_DENIED, f"Glue access denied: {code}") from e
            raise OneCityError(ErrorCode.QUERY_FAILED, f"Glue schema lookup failed: {code}") from e
        if not tables:
            raise OneCityError(ErrorCode.RELEASE_NOT_FOUND, f"Glue database {database} has no tables")
        return cls(database, tables, parts)

    def describe(self, table_id: str) -> dict[str, Any]:
        name = table_id.split(".")[-1].strip('"').lower()
        if name not in self.tables:
            raise OneCityError(ErrorCode.VALIDATION_FAILED, f"unknown table {table_id}")
        return {
            "table_id": name,
            "database": self.database,
            "columns": self.tables[name],
            "partition_keys": self.partition_keys.get(name, []),
        }

    def columns(self, table: str) -> set[str]:
        return {c["name"].lower() for c in self.tables.get(table, [])}
