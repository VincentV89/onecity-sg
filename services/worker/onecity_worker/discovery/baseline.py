"""Baseline discovery: Glue metadata + deterministic BM25 over the shared corpus (specs/05).

No Context client exists in this adapter or its worker role. No graph, no preselected answers.
"""

from __future__ import annotations

from typing import Any

from onecity_worker.discovery.base import DiscoveryAdapter, DiscoveryBudget, EvidenceRecord, SchemaCatalog
from onecity_worker.discovery.corpus import tables_mentioned
from onecity_worker.discovery.text import BM25, Chunk, terms
from onecity_worker.instrumentation import PathCounters

MAX_SCHEMA_MATCHES = 2


class BaselineDiscoveryAdapter(DiscoveryAdapter):
    name = "glue_bm25"

    def __init__(
        self, schema: SchemaCatalog, budget: DiscoveryBudget, index: dict[str, Any], counters: PathCounters
    ):
        super().__init__(schema, budget)
        self.index_version = index["index_version"]
        self.chunks = [Chunk(**c) for c in index["chunks"]]
        self._bm25 = BM25([terms(c.title + " " + c.text) for c in self.chunks])
        self._counters = counters

    def adapter_metadata(self) -> str:
        return (
            f"Discovery adapter: baseline catalog search (Glue table metadata plus BM25 ranked "
            f"documentation chunks, index {self.index_version}). Release database: {self.schema.database}."
        )

    def _schema_matches(self, query_terms: set[str]) -> list[EvidenceRecord]:
        """Exact table / column keyword lookup over Glue metadata."""
        self._counters.incr("glue.metadata_lookup")
        hits = []
        for table in sorted(self.schema.tables):
            cols = self.schema.columns(table)
            table_terms = set(table.split("_")) | {table}
            matched_cols = sorted(c for c in cols if c in query_terms or set(c.split("_")) <= query_terms)
            if table in query_terms or matched_cols or (table_terms & query_terms) - {"dim", "fact"}:
                hits.append((len(matched_cols) + (2 if table in query_terms else 0), table, matched_cols))
        hits.sort(key=lambda h: (-h[0], h[1]))
        out = []
        for score, table, matched in hits[:MAX_SCHEMA_MATCHES]:
            cols = self.schema.describe(table)["columns"]
            excerpt = f"Glue table {self.schema.database}.{table} columns: " + ", ".join(
                f"{c['name']} {c['type']}" for c in cols
            )
            if matched:
                excerpt += f". Matched columns: {', '.join(matched)}"
            out.append(
                EvidenceRecord(
                    source_id=f"glue:{self.schema.database}.{table}",
                    uri=f"glue://{self.schema.database}/{table}",
                    title=f"Glue schema {table}",
                    excerpt=excerpt,
                    table_ids=[table],
                    relationship_hints=[],
                    rank=0,
                    score=float(score),
                    observed_graph_ids=None,
                    kind="schema",
                )
            )
        return out

    def discover(self, query: str) -> list[EvidenceRecord]:
        self.budget.take_call()
        self._counters.incr("bm25.search")
        q = terms(query)
        schema_hits = self._schema_matches(set(q))
        ranked = self._bm25.rank(q, top_k=self.budget.max_records)
        records = list(schema_hits)
        for i, score in ranked:
            c = self.chunks[i]
            records.append(
                EvidenceRecord(
                    source_id=c.chunk_id,
                    uri=c.uri,
                    title=c.title,
                    excerpt=c.text,
                    table_ids=tables_mentioned(c.text),
                    relationship_hints=[],
                    rank=0,
                    score=round(score, 6),
                    observed_graph_ids=None,
                    kind="document",
                )
            )
        for n, r in enumerate(records, start=1):
            r.rank = n
        clipped = self.budget.clip(records)
        self.trace.add(
            call="discover",
            query=query,
            index_version=self.index_version,
            returned=[r.source_id for r in clipped],
            tokens=sum(r.tokens for r in clipped),
        )
        return self._remember(clipped)
