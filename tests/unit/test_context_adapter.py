"""Context adapter via the real botocore `context` model (Stubber): Search(AUTO) then Traverse, only observed
edges, budgets, forbidden operations, typed unavailability (T02/T06/T08 offline parts)."""

import boto3
import pytest
from botocore.stub import Stubber
from onecity_contracts.errors import ErrorCode, OneCityError
from onecity_worker.discovery.base import DiscoveryBudget, SchemaCatalog
from onecity_worker.discovery.context import ContextDiscoveryAdapter
from onecity_worker.instrumentation import PathCounters

SCHEMA = SchemaCatalog("onecity_r1", {"fact_od": [{"name": "origin_code", "type": "string"}]})


def _setup(budget=None):
    counters = PathCounters("v3", "dk")
    c = boto3.client("context", region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x")
    counters.attach(c, "context")
    st = Stubber(c)
    a = ContextDiscoveryAdapter(
        SCHEMA, budget or DiscoveryBudget(4, 8, 6000), c, "ac-123", counters, sleep=lambda s: None
    )
    return a, st, counters


SEARCH = {
    "items": [
        {
            "nodeId": "n-fact",
            "entityType": "NODE",
            "summary": "Table fact_od origin destination trips",
            "score": 0.9,
            "properties": {
                "nodeType": {"stringValue": "AWS::GLUE::TABLE"},
                "name": {"stringValue": "fact_od"},
            },
        },
        {
            "nodeId": "n-doc",
            "entityType": "NODE",
            "summary": "Join map document",
            "score": 0.5,
            "properties": {
                "nodeType": {"stringValue": "DOCUMENT"},
                "name": {"stringValue": "Join map"},
                "sourceUri": {"stringValue": "s3://b/releases/r/docs/03-join-map.md"},
            },
        },
    ]
}
TRAVERSE = {
    "items": [
        {
            "nodeId": "n-node",
            "depth": 1,
            "properties": {
                "nodeType": {"stringValue": "AWS::GLUE::TABLE"},
                "name": {"stringValue": "dim_node"},
            },
            "pathEdges": [
                {
                    "edgeId": {"from": "n-fact", "to": "n-node"},
                    "properties": {"edgeType": {"stringValue": "REFERENCES"}},
                }
            ],
        }
    ]
}


def test_search_then_traverse_with_observed_edges_only():
    a, st, counters = _setup()
    st.add_response(
        "search_agent_context",
        SEARCH,
        {"agentContextId": "ac-123", "query": "origin trips", "searchType": "AUTO", "maxResults": 8},
    )
    st.add_response(
        "traverse_agent_context",
        TRAVERSE,
        {
            "agentContextId": "ac-123",
            "nodeId": "n-fact",
            "traversalStrategy": {"direction": "BOTH", "maxDepth": 1},
            "maxResults": 20,
        },
    )
    with st:
        recs = a.discover("origin trips")
    assert [r.source_id for r in recs] == ["n-fact", "n-doc", "n-node"]
    assert recs[0].relationship_hints == [{"from": "n-fact", "to": "n-node", "edge_type": "REFERENCES"}]
    assert recs[1].uri.startswith("s3://") and recs[2].table_ids == ["dim_node"]
    snap = counters.snapshot()
    assert snap["context.SearchAgentContext"] == 1 and snap["context.TraverseAgentContext"] == 1
    assert a.trace.calls[0]["observed_edges"] == 1


def test_forbidden_operations_never_leave_the_process():
    a, st, counters = _setup()
    for op, kw in (
        ("agentic_retrieve", {"agentContextId": "x", "query": "q"}),
        ("execute_sql", {"agentContextId": "x", "sql": "SELECT 1"}),
    ):
        with pytest.raises(OneCityError) as e:
            getattr(a._client, op)(**kw)
        assert e.value.code == ErrorCode.CROSS_PATH_CALL
    assert counters.snapshot() == {"context.forbidden.AgenticRetrieve": 1, "context.forbidden.ExecuteSql": 1}


def test_context_not_ready_is_typed_unavailable():
    a, st, _ = _setup()
    st.add_client_error("search_agent_context", "ResourceNotFoundException", "context not active")
    with st, pytest.raises(OneCityError) as e:
        a.discover("q")
    assert e.value.code == ErrorCode.CONTEXT_UNAVAILABLE


def test_throttle_retries_then_succeeds():
    a, st, _ = _setup()
    st.add_client_error("search_agent_context", "ThrottlingException")
    st.add_response("search_agent_context", {"items": []}, None)
    with st:
        assert a.discover("q") == []


def test_budget_caps_records_and_calls():
    a, st, _ = _setup(DiscoveryBudget(1, 1, 6000))
    st.add_response("search_agent_context", SEARCH, None)
    st.add_response("traverse_agent_context", TRAVERSE, None)
    with st:
        assert len(a.discover("q")) == 1
    with pytest.raises(OneCityError) as e:
        a.discover("again")
    assert e.value.code == ErrorCode.BUDGET_EXHAUSTED


def test_missing_context_id_is_unavailable():
    with pytest.raises(OneCityError) as e:
        ContextDiscoveryAdapter(SCHEMA, DiscoveryBudget(4, 8, 6000), object(), "", PathCounters("a", "b"))
    assert e.value.code == ErrorCode.CONTEXT_UNAVAILABLE
