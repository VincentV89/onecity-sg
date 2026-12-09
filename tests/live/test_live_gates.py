"""Live gates (T02, T06, T07, T13 live parts; post-deploy smoke). Real AWS only - never mocked.

Run: ONECITY_LIVE=1 ONECITY_API_URL=https://<cloudfront> ONECITY_RELEASE_ID=<id> ONECITY_COGNITO_CLIENT_ID=...
     ONECITY_EVAL_USER=... ONECITY_EVAL_PASSWORD=... pytest -m live tests/live
Each test writes raw evidence (real run/query IDs, effective engine metadata, sanitized traces) under
$ONECITY_EVIDENCE_DIR (default docs/evidence/live/<commit>). Missing prerequisites are reported BLOCKED.
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.live
if os.environ.get("ONECITY_LIVE") != "1":
    pytest.skip("live gates require ONECITY_LIVE=1 and real AWS credentials", allow_module_level=True)

REQUIRED = ("ONECITY_API_URL", "ONECITY_RELEASE_ID")
MISSING = [k for k in REQUIRED if not os.environ.get(k)]
COMMIT = os.environ.get("GITHUB_SHA", os.environ.get("ONECITY_COMMIT_SHA", "local"))[:12]
EVIDENCE = Path(os.environ.get("ONECITY_EVIDENCE_DIR", f"docs/evidence/live/{COMMIT}"))
MODES = {"A": (False, False), "B": (True, False), "C": (False, True), "D": (True, True)}
QUESTION = "What were the ten busiest bus stop origin-destination pairs on weekday mornings in {M1}?"


def write(name: str, data) -> None:
    from onecity_core.redaction import find_leaks, redact

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    text = json.dumps(redact(data), indent=1, default=str)
    assert find_leaks(text) == [], "evidence would contain a secret / presigned URL"
    (EVIDENCE / name).write_text(text)


@pytest.fixture(scope="module")
def base_url():
    if MISSING:
        write("BLOCKED.json", {"status": "BLOCKED", "missing_env": MISSING})
        pytest.skip(f"BLOCKED: missing {MISSING}")
    return os.environ["ONECITY_API_URL"].rstrip("/")


@pytest.fixture(scope="module")
def api(base_url):
    from onecity_eval.runner import ApiClient, cognito_token

    token = os.environ.get("ONECITY_TOKEN") or cognito_token(
        os.environ.get("AWS_REGION", "us-east-1"),
        os.environ["ONECITY_COGNITO_CLIENT_ID"],
        os.environ["ONECITY_EVAL_USER"],
        os.environ["ONECITY_EVAL_PASSWORD"],
    )
    return ApiClient(os.environ["ONECITY_API_URL"], token, timeout=60)


@pytest.fixture(scope="module")
def release(api):
    rel = next(r for r in api.get("/releases") if r["release_id"] == os.environ["ONECITY_RELEASE_ID"])
    assert rel["frozen"] and not rel["synthetic"], "live gates must run on the genuine Singapore release"
    return rel


def test_health_dependencies(base_url):
    import httpx

    h = httpx.get(base_url + "/api/v1/health", timeout=30).json()
    write("health.json", h)
    assert h["fixture_mode"] is False
    assert (
        h["dependencies"]["athena_v3"]["status"] == "ok"
        and h["dependencies"]["athena_duckdb"]["status"] == "ok"
    )


def test_unauthenticated_denied(base_url):
    import httpx

    r = httpx.get(base_url + "/api/v1/releases", timeout=30)
    assert r.status_code == 401


@pytest.mark.parametrize("mode", list(MODES))
def test_live_run_each_mode(api, release, mode):
    ctx, duck = MODES[mode]
    sub = api.post(
        "/runs",
        {
            "question": QUESTION.replace("{M1}", release["M1"]),
            "release_id": release["release_id"],
            "context_enabled": ctx,
            "duckdb_enabled": duck,
        },
    )
    run = api.wait_run(sub["run_id"])
    events = api.http.get(f"{api.base}/runs/{run['run_id']}/events").text
    write(f"run-mode-{mode}.json", {"run": run, "events": events})
    cfg = run["config"]
    assert (cfg["context_enabled"], cfg["duckdb_enabled"], cfg["mode_id"]) == (ctx, duck, mode)
    assert run["status"] not in {"blocked"}, run.get("error")
    c = run["path_counters"]
    if ctx:
        assert c.get("context.SearchAgentContext", 0) >= 1 and c.get("context.TraverseAgentContext", 0) >= 1
    else:
        assert not any(k.startswith("context.") for k in c)
    assert not any(k.startswith("context.forbidden") for k in c)
    assert c.get("athena.exec.v3" if duck else "athena.exec.duckdb", 0) == 0
    for q in run["queries"]:
        if q["status"] == "SUCCEEDED":
            assert q["engine_verification_status"] == "verified" and q["effective_engine"] == cfg["engine"]
            assert not q["query_id"].startswith("MOCK")


def test_live_engine_equivalence_p01(api, release):
    job = api.post(
        "/performance",
        {"release_id": release["release_id"], "workload_ids": ["P01", "P02"], "repetitions": 1},
    )
    import time

    for _ in range(120):
        job = api.get(f"/jobs/{job['job_id']}")
        if job["status"] in {"completed", "completed_with_failures", "failed"}:
            break
        time.sleep(5)
    export = api.get(f"/jobs/{job['job_id']}/export")
    write("engine-equivalence.json", export)
    for wid in ("P01", "P02"):
        w = job["summary"]["workloads"][wid]
        assert w["result_hash_match"], f"{wid} results differ between engines"
    ids = {s["query_id"] for s in export["samples"]}
    assert len(ids) == len(export["samples"]) and not any(i.startswith("MOCK") for i in ids)
    assert {s["effective_engine"] for s in export["samples"]} == {"Athena engine version 3", "DuckDB"}


def test_live_context_search_and_traverse_direct():
    """T06: direct SDK search + traverse against the release Agent context (Context read role)."""
    import boto3

    context_id = os.environ.get("ONECITY_CONTEXT_ID")
    if not context_id:
        write("context-BLOCKED.json", {"status": "BLOCKED", "reason": "ONECITY_CONTEXT_ID not provided"})
        pytest.skip("BLOCKED: ONECITY_CONTEXT_ID not provided")
    from onecity_worker.discovery.context import unwrap_props

    c = boto3.client("context", region_name="us-east-1")
    s = c.search_agent_context(
        agentContextId=context_id,
        searchType="AUTO",
        maxResults=8,
        query="which planning area does the origin bus stop or station belong to",
    )
    assert s["items"], "search returned no entities"
    t = c.traverse_agent_context(
        agentContextId=context_id,
        nodeId=s["items"][0]["nodeId"],
        traversalStrategy={"direction": "BOTH", "maxDepth": 2},
        maxResults=50,
    )
    edges = [
        {
            "from": e["edgeId"]["from"],
            "to": e["edgeId"]["to"],
            "type": unwrap_props(e.get("properties")).get("edgeType"),
        }
        for n in t["items"]
        for e in n.get("pathEdges", [])
    ]
    write(
        "context-search-traverse.json",
        {
            "context_id": context_id,
            "search_node_ids": [i["nodeId"] for i in s["items"]],
            "node_types": [unwrap_props(i.get("properties")).get("nodeType") for i in s["items"]],
            "observed_edges": edges,
        },
    )
    assert edges, "traversal returned no edges"


def test_self_signup_rejected():
    import boto3

    client_id = os.environ.get("ONECITY_COGNITO_CLIENT_ID")
    if not client_id:
        pytest.skip("BLOCKED: ONECITY_COGNITO_CLIENT_ID not provided")
    idp = boto3.client("cognito-idp", region_name="us-east-1")
    with pytest.raises(idp.exceptions.NotAuthorizedException):
        idp.sign_up(
            ClientId=client_id, Username=f"probe-{uuid.uuid4().hex[:8]}@example.com", Password="Aa1!aaaaaaaa"
        )
