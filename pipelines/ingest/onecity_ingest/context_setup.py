"""AWS Context setup for a frozen release (specs/05). Idempotent, scripted SDK calls (no CloudFormation type
exists for Agent contexts in the pinned SDK era; see ADR-0005). Steps:

1. CreateConnection (GLUE_DATA_CATALOG) scoped to the frozen release database; wait ACTIVE.
2. CreateAgentContext mapping that connection; wait ACTIVE.
3. StartTask importDataDictionary with the SAME corpus documents the baseline indexes; wait COMPLETED.
4. Record PENDING change sets for human curation; approval IDs are appended by `context-approve` once reviewed in
   the console (automated promotion stays disabled while measuring).
5. Smoke: SearchAgentContext (AUTO) + TraverseAgentContext; record actual node/edge IDs (never fabricated).
6. Write the context section (id, connection, statuses, manifest digest) into the release manifest.
"""

from __future__ import annotations

import json
import time
from typing import Any

from onecity_core.hashing import sha256_json
from onecity_core.timeutil import utc_now_iso

from onecity_ingest.release import Writer

SMOKE_QUERY = "origin destination trips planning area of the origin node"


def _wait(
    fn, ok: set[str], fail: set[str], what: str, timeout_s: int = 1800, every: int = 15
) -> dict[str, Any]:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        res = fn()
        status = res.get("status")
        if status in ok:
            return res
        if status in fail:
            raise RuntimeError(f"{what} entered {status}: {json.dumps(res, default=str)[:500]}")
        time.sleep(every)
    raise TimeoutError(f"{what} not ready after {timeout_s}s")


def choose_ontology(ctx: Any, ontology_id: str | None) -> str:
    """CreateAgentContext requires >= 1 ontology mapping. Prefer an explicitly configured ontology, otherwise
    the first ACTIVE AWS-provided (standard) ontology; never invent one."""
    if ontology_id:
        return ontology_id
    items, token = [], None
    while True:
        res = ctx.list_ontologies(**({"nextToken": token} if token else {}))
        items += res.get("items", [])
        token = res.get("nextToken")
        if not token:
            break
    standard = [o for o in items if str(o.get("status", "")).upper() in {"ACTIVE", "PUBLISHED", "AVAILABLE"}]
    standard.sort(key=lambda o: (not str(o.get("name", "")).upper().startswith("AWS"), str(o.get("name"))))
    if not standard:
        raise RuntimeError(
            "BLOCKED: no ontology available for the Agent context; pass --ontology-id after creating "
            "or selecting one in the console (documented in docs/runbooks/context-setup.md)"
        )
    return standard[0]["id"]


def setup_context(
    ctx: Any,
    *,
    writer: Writer,
    manifest: dict[str, Any],
    account_id: str,
    region: str,
    ingestion_role_arn: str,
    docs: list[dict[str, Any]],
    ontology_id: str | None = None,
) -> dict[str, Any]:
    release_id = manifest["release_id"]
    db = manifest["glue_database"]
    name = f"onecity-{release_id}"[:63]
    existing = next((c for c in ctx.list_agent_contexts().get("items", []) if c.get("name") == name), None)
    if existing:
        context_id = existing["id"]
        info = ctx.get_agent_context(agentContextId=context_id)
        connection_id = info["connectionMappings"][0]["connectionId"]
    else:
        ontology = choose_ontology(ctx, ontology_id)
        conn = ctx.create_connection(
            name=name,
            clientToken=sha256_json({"conn": release_id})[:32],
            dataSource={
                "type": "GLUE_DATA_CATALOG",
                "location": {"arn": f"arn:aws:glue:{region}:{account_id}:catalog"},
            },
            scope={"selectors": [{"path": [{"level": "DATABASE", "id": db}]}]},
            ingestionConfig={"roleArn": ingestion_role_arn},
            publish=True,
            tags={"project": "onecity-sg", "release_id": release_id},
        )
        connection_id = conn["id"]
        _wait(lambda: ctx.get_connection(connectionId=connection_id), {"ACTIVE"}, {"FAILED"}, "connection")
        created = ctx.create_agent_context(
            name=name,
            clientToken=sha256_json({"ctx": release_id})[:32],
            description=f"OneCity SG frozen release {release_id}",
            connectionMappings=[
                {
                    "connectionId": connection_id,
                    "type": "GLUE_DATA_CATALOG",
                    "ontologyMappings": [{"ontologyId": ontology}],
                }
            ],
            tags={"project": "onecity-sg", "release_id": release_id},
        )
        context_id = created["id"]
    info = _wait(
        lambda: ctx.get_agent_context(agentContextId=context_id), {"ACTIVE"}, {"FAILED"}, "agent context"
    )
    task = ctx.start_task(
        agentContextId=context_id,
        clientToken=sha256_json({"task": release_id, "docs": [d["sha256"] for d in docs]})[:32],
        description=f"Import shared OneCity corpus for {release_id}",
        inputConfiguration={
            "importDataDictionary": {
                "documents": [
                    {"name": d["filename"], "contentType": "MARKDOWN", "content": d["text"].encode()}
                    for d in docs
                ]
            }
        },
    )
    task_done = _wait(
        lambda: ctx.get_task(agentContextId=context_id, taskId=task["id"]),
        {"COMPLETED"},
        {"FAILED", "CANCELLED"},
        "import task",
    )
    pending = ctx.list_change_sets(agentContextId=context_id, status="PENDING").get("items", [])
    search = ctx.search_agent_context(
        agentContextId=context_id, query=SMOKE_QUERY, searchType="AUTO", maxResults=8
    )
    items = search.get("items", [])
    traverse = (
        ctx.traverse_agent_context(
            agentContextId=context_id,
            nodeId=items[0]["nodeId"],
            traversalStrategy={"direction": "BOTH", "maxDepth": 1},
            maxResults=20,
        )
        if items
        else {"items": []}
    )
    from onecity_worker.discovery.context import unwrap_props

    edges = [
        {
            "from": e["edgeId"]["from"],
            "to": e["edgeId"]["to"],
            "edge_type": unwrap_props(e.get("properties")).get("edgeType"),
        }
        for n in traverse.get("items", [])
        for e in n.get("pathEdges", [])
    ]
    section = {
        "status": "ACTIVE" if items else "NO_SEARCH_RESULTS",
        "ontology_ids": [
            o["ontologyId"] for m in info.get("connectionMappings", []) for o in m.get("ontologyMappings", [])
        ],
        "context_id": context_id,
        "connection_id": connection_id,
        "agent_context_status": info.get("status"),
        "import_task_id": task["id"],
        "import_statistics": task_done.get("statistics"),
        "pending_change_sets": [c["id"] for c in pending],
        "approved_change_sets": [],
        "corpus_digest": manifest["corpus"]["digest"],
        "smoke": {
            "query": SMOKE_QUERY,
            "node_ids": [i["nodeId"] for i in items],
            "observed_edges": edges,
            "node_types": sorted({str(unwrap_props(i.get("properties")).get("nodeType")) for i in items}),
        },
        "configured_at": utc_now_iso(),
    }
    section["manifest_digest"] = sha256_json(
        {
            k: section[k]
            for k in (
                "context_id",
                "connection_id",
                "import_task_id",
                "approved_change_sets",
                "corpus_digest",
            )
        }
    )
    manifest["context"] = section
    writer.put(f"releases/{release_id}/manifest.json", json.dumps(manifest, indent=1, default=str).encode())
    return section
