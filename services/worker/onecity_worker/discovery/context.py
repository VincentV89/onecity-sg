"""Real AWS Context discovery: SearchAgentContext (AUTO) then TraverseAgentContext (specs/05).

Only `search_agent_context` and `traverse_agent_context` are called. AgenticRetrieve, AgenticRetrieveStream
and ExecuteSql are blocked by the instrumentation hook before any request is made. Edges are reported only
when actually returned by the service.
"""

from __future__ import annotations

import json
import random
import time
from typing import Any

from onecity_contracts.errors import ErrorCode, OneCityError

from onecity_worker.discovery.base import DiscoveryAdapter, DiscoveryBudget, EvidenceRecord, SchemaCatalog
from onecity_worker.discovery.corpus import CANONICAL_TABLES, tables_mentioned
from onecity_worker.instrumentation import PathCounters

THROTTLE_CODES = {"ThrottlingException", "TooManyRequestsException", "ServiceQuotaExceededException"}
UNAVAILABLE_CODES = {
    "ResourceNotFoundException",
    "ConflictException",
    "ValidationException",
    "AccessDeniedException",
    "InternalServerException",
    "ServiceUnavailableException",
}
TRAVERSE_RESULTS = 20


def unwrap(value: Any) -> Any:
    """Context property values are `AnyValue` unions ({"stringValue": ...}); return the populated member."""
    if isinstance(value, dict) and len(value) == 1 and next(iter(value)).endswith("Value"):
        return next(iter(value.values()))
    return value


def unwrap_props(props: dict[str, Any] | None) -> dict[str, Any]:
    return {k: unwrap(v) for k, v in (props or {}).items()}


def _client_error_code(e: Exception) -> str | None:
    resp = getattr(e, "response", None)
    return resp.get("Error", {}).get("Code") if isinstance(resp, dict) else None


class ContextDiscoveryAdapter(DiscoveryAdapter):
    name = "aws_context"

    def __init__(
        self,
        schema: SchemaCatalog,
        budget: DiscoveryBudget,
        client: Any,
        context_id: str,
        counters: PathCounters,
        max_retries: int = 2,
        sleep=time.sleep,
    ):
        super().__init__(schema, budget)
        if not context_id:
            raise OneCityError(ErrorCode.CONTEXT_UNAVAILABLE, "release has no active Agent context id")
        self._client = client
        self._context_id = context_id
        self._counters = counters
        self._max_retries = max_retries
        self._sleep = sleep

    def adapter_metadata(self) -> str:
        return (
            f"Discovery adapter: AWS Context Agent context (search then relationship traversal over the "
            f"Glue catalog and curated documentation). Release database: {self.schema.database}."
        )

    def _call(self, op: str, **kwargs: Any) -> dict[str, Any]:
        fn = getattr(self._client, op)
        for attempt in range(self._max_retries + 1):
            try:
                res = fn(**kwargs)
            except OneCityError:
                raise
            except Exception as e:
                code = _client_error_code(e)
                if code in THROTTLE_CODES and attempt < self._max_retries:
                    self._sleep(min(4.0, 0.5 * 2**attempt) * (0.5 + random.random() / 2))
                    continue
                if code in THROTTLE_CODES:
                    raise OneCityError(
                        ErrorCode.THROTTLED, f"Context {op} throttled after retries", retryable=True
                    ) from e
                if code in UNAVAILABLE_CODES or code is None:
                    raise OneCityError(
                        ErrorCode.CONTEXT_UNAVAILABLE, f"Context {op} failed: {code or type(e).__name__}"
                    ) from e
                raise OneCityError(ErrorCode.CONTEXT_UNAVAILABLE, f"Context {op} failed: {code}") from e
            if res.get("authorizationRequired"):
                raise OneCityError(ErrorCode.CONTEXT_UNAVAILABLE, "Context requires additional authorization")
            return res
        raise AssertionError("unreachable")

    @staticmethod
    def _props(item: dict[str, Any]) -> dict[str, Any]:
        return unwrap_props(item.get("properties"))

    def _table_ids(self, item: dict[str, Any]) -> list[str]:
        props = self._props(item)
        text = " ".join(
            str(v)
            for v in (
                props.get("name"),
                props.get("qualifiedName"),
                item.get("summary"),
                props.get("tableName"),
            )
            if v
        )
        found = tables_mentioned(text)
        return [t for t in found if t in CANONICAL_TABLES]

    def _uri(self, item: dict[str, Any]) -> str:
        props = self._props(item)
        for key in ("sourceUri", "uri", "documentUri", "arn", "resourceArn"):
            if props.get(key):
                return str(props[key])
        return f"context://{self._context_id}/{item['nodeId']}"

    def _excerpt(self, item: dict[str, Any]) -> str:
        summary = item.get("summary")
        if summary:
            return str(summary)
        props = {k: v for k, v in self._props(item).items() if k not in {"embedding"}}
        return json.dumps(props, sort_keys=True, default=str)[:1500]

    def discover(self, query: str) -> list[EvidenceRecord]:
        self.budget.take_call()
        t0 = time.monotonic()
        search = self._call(
            "search_agent_context",
            agentContextId=self._context_id,
            query=query,
            searchType="AUTO",
            maxResults=self.budget.max_records,
        )
        items = search.get("items", [])
        records: list[EvidenceRecord] = []
        for item in items:
            if item.get("entityType", "NODE") != "NODE" or not item.get("nodeId"):
                continue
            props = self._props(item)
            records.append(
                EvidenceRecord(
                    source_id=item["nodeId"],
                    uri=self._uri(item),
                    title=str(props.get("name") or props.get("nodeType") or item["nodeId"]),
                    excerpt=self._excerpt(item),
                    table_ids=self._table_ids(item),
                    relationship_hints=[],
                    rank=0,
                    score=item.get("score"),
                    observed_graph_ids=[item["nodeId"]],
                    kind=str(props.get("nodeType") or "node"),
                )
            )
        traversed: list[dict[str, Any]] = []
        seed = next((r for r in records if "TABLE" in r.kind.upper()), records[0] if records else None)
        if seed is not None:
            trav = self._call(
                "traverse_agent_context",
                agentContextId=self._context_id,
                nodeId=seed.source_id,
                traversalStrategy={"direction": "BOTH", "maxDepth": 1},
                maxResults=TRAVERSE_RESULTS,
            )
            for item in trav.get("items", []):
                edges = []
                for e in item.get("pathEdges", []):
                    eid = e.get("edgeId") or {}
                    edges.append(
                        {
                            "from": str(eid.get("from")),
                            "to": str(eid.get("to")),
                            "edge_type": str(unwrap_props(e.get("properties")).get("edgeType", "UNKNOWN")),
                        }
                    )
                traversed.append({"node_id": item.get("nodeId"), "edges": edges})
                if item.get("nodeId") in {r.source_id for r in records}:
                    continue
                props = self._props(item)
                records.append(
                    EvidenceRecord(
                        source_id=item["nodeId"],
                        uri=self._uri(item),
                        title=str(props.get("name") or props.get("nodeType") or item["nodeId"]),
                        excerpt=self._excerpt(item),
                        table_ids=self._table_ids(item),
                        relationship_hints=edges,
                        rank=0,
                        score=None,
                        observed_graph_ids=[item["nodeId"]] + [f"{e['from']}->{e['to']}" for e in edges],
                        kind=str(props.get("nodeType") or "node"),
                    )
                )
            # Attach observed edges to the seed record as relationship hints (never inferred).
            seed.relationship_hints = [e for t in traversed for e in t["edges"]]
        for n, r in enumerate(records, start=1):
            r.rank = n
        clipped = self.budget.clip(records)
        self.trace.add(
            call="discover",
            query=query,
            search_results=len(items),
            traverse_seed=seed.source_id if seed else None,
            traversed_nodes=len(traversed),
            observed_edges=sum(len(t["edges"]) for t in traversed),
            returned=[r.source_id for r in clipped],
            tokens=sum(r.tokens for r in clipped),
            elapsed_ms=round((time.monotonic() - t0) * 1000, 1),
        )
        return self._remember(clipped)
