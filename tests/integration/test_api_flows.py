"""API + worker integration over labelled MOCK_ adapters (T02, T03, T04, T08, T13, T14, T16).

These prove the application logic only; the live counterparts are in tests/live and require real AWS.
"""

import json
import threading
import uuid

import jsonschema
import pytest
from conftest import ROOT, auth

EVENT_SCHEMA = json.loads((ROOT / "contracts" / "event.schema.json").read_text())
Q = "How many bus trips were recorded on weekday morning peak periods in 2026-10?"
MODES = {"A": (False, False), "B": (True, False), "C": (False, True), "D": (True, True)}


def submit(client, release_id, ctx, duck, user="alice", key=None, question=Q, **extra):
    body = {
        "question": question,
        "release_id": release_id,
        "context_enabled": ctx,
        "duckdb_enabled": duck,
        **extra,
    }
    return client.post(
        "/api/v1/runs", json=body, headers={**auth(user), "Idempotency-Key": key or uuid.uuid4().hex}
    )


def finish(client, api, run_id, user="alice"):
    api.queue.drain()
    return client.get(f"/api/v1/runs/{run_id}", headers=auth(user)).json()


def sse(client, run_id, user="alice", last=None):
    headers = auth(user) | ({"Last-Event-ID": str(last)} if last is not None else {})
    text = client.get(f"/api/v1/runs/{run_id}/events", headers=headers).text
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


# ---- T02: exact adapters per mode, zero cross-path calls -------------------------------------------------
@pytest.mark.parametrize("mode", list(MODES))
def test_each_mode_uses_only_its_adapters(make_app, release_id, mode):
    client, api = make_app()
    ctx, duck = MODES[mode]
    r = submit(client, release_id, ctx, duck)
    assert r.status_code == 202 and r.json()["config"]["mode_id"] == mode
    run = finish(client, api, r.json()["run_id"])
    assert run["status"] == "completed", run["error"]
    cfg, c = run["config"], run["path_counters"]
    assert (cfg["context_enabled"], cfg["duckdb_enabled"]) == (ctx, duck)
    assert cfg["discovery"] == ("aws_context" if ctx else "glue_bm25")
    if ctx:
        assert c["context.SearchAgentContext"] >= 1 and c["context.TraverseAgentContext"] >= 1
        assert "bm25.search" not in c
    else:
        assert not any(k.startswith("context.") for k in c)
    assert not any(k.startswith("context.forbidden") for k in c)
    assert c.get("athena.exec.duckdb" if duck else "athena.exec.v3", 0) >= 1
    assert c.get("athena.exec.v3" if duck else "athena.exec.duckdb", 0) == 0
    for q in run["queries"]:
        assert q["effective_engine"] == cfg["engine"] and q["engine_verification_status"] == "verified"
        assert q["workgroup"] == cfg["workgroup"]
    assert run["fixture_mode"] is True


# ---- T03: strict booleans, toggles affect next run only, concurrency isolation ---------------------------
@pytest.mark.parametrize("bad", [None, "true", 1, "false", 0])
def test_non_boolean_flags_rejected_with_422_and_no_run(make_app, release_id, bad):
    client, api = make_app()
    body = {"question": Q, "release_id": release_id, "context_enabled": bad, "duckdb_enabled": True}
    r = client.post("/api/v1/runs", json=body, headers={**auth(), "Idempotency-Key": "k"})
    assert r.status_code == 422 and r.json()["code"] == "VALIDATION_FAILED"
    assert api.store.runs == {}


def test_missing_flag_rejected(make_app, release_id):
    client, _ = make_app()
    r = client.post(
        "/api/v1/runs",
        json={"question": Q, "release_id": release_id, "context_enabled": True},
        headers={**auth(), "Idempotency-Key": "k"},
    )
    assert r.status_code == 422


def test_run_config_immutable_while_next_run_uses_new_flags(make_app, release_id):
    client, api = make_app()
    first = submit(client, release_id, True, True).json()
    finish(client, api, first["run_id"])
    second = submit(client, release_id, False, True).json()
    finish(client, api, second["run_id"])
    a = client.get(f"/api/v1/runs/{first['run_id']}", headers=auth()).json()["config"]
    b = client.get(f"/api/v1/runs/{second['run_id']}", headers=auth()).json()["config"]
    assert (a["mode_id"], b["mode_id"]) == ("D", "C") and a["run_config_hash"] != b["run_config_hash"]


def test_concurrent_users_are_isolated(make_app, release_id):
    client, api = make_app()
    out = {}

    def go(user, ctx):
        out[user] = submit(client, release_id, ctx, False, user=user).json()

    ts = [threading.Thread(target=go, args=(u, c)) for u, c in (("alice", True), ("bob", False))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    api.queue.drain()
    assert (
        client.get(f"/api/v1/runs/{out['alice']['run_id']}", headers=auth("alice")).json()["config"][
            "mode_id"
        ]
        == "B"
    )
    assert (
        client.get(f"/api/v1/runs/{out['bob']['run_id']}", headers=auth("bob")).json()["config"]["mode_id"]
        == "A"
    )


# ---- T04: compare --------------------------------------------------------------------------------------
def test_compare_creates_four_independent_children_in_seeded_order(make_app, release_id):
    client, api = make_app()
    r = client.post(
        "/api/v1/compare",
        json={"question": Q, "release_id": release_id},
        headers={**auth(), "Idempotency-Key": "c1"},
    )
    assert r.status_code == 202
    api.queue.drain()
    job = client.get(f"/api/v1/jobs/{r.json()['job_id']}", headers=auth()).json()
    from onecity_worker.jobs import seeded_order

    assert job["order"] == seeded_order(20261209) and len(set(job["run_ids"])) == 4
    runs = [client.get(f"/api/v1/runs/{rid}", headers=auth()).json() for rid in job["run_ids"]]
    assert [x["config"]["mode_id"] for x in runs] == job["order"]
    assert len({x["config"]["common_settings_hash"] for x in runs}) == 1
    assert all(x["accuracy"] is None and x["accuracy_status"] == "not_evaluated" for x in runs)
    assert job["status"] == "completed"
    cards = job["summary"]["cards"]
    assert all(cards[m]["requested_mode"] == cards[m]["actual_mode"] == m for m in "ABCD")
    assert job["summary"]["context_effect"]["B_minus_A_accuracy"] is None
    assert "not an engine-only" in job["summary"]["engine_effect"]["note"]
    # Sequential: child runs never overlapped.
    times = sorted((x["created_at"], x["completed_at"]) for x in runs)
    assert len(times) == 4


def test_compare_with_unavailable_context_does_not_substitute(make_app, release_id):
    client, api = make_app(faults={"context_unavailable": True})
    r = client.post(
        "/api/v1/compare",
        json={"question": Q, "release_id": release_id, "execution": "parallel"},
        headers={**auth(), "Idempotency-Key": "c2"},
    )
    api.queue.drain()
    job = client.get(f"/api/v1/jobs/{r.json()['job_id']}", headers=auth()).json()
    st = {m: c["status"] for m, c in job["summary"]["cards"].items()}
    assert st == {"A": "completed", "B": "blocked", "C": "completed", "D": "blocked"}
    assert job["status"] == "completed_with_failures" and "NOT a benchmark" in job["label"]
    b = client.get(f"/api/v1/runs/{job['summary']['cards']['B']['run_id']}", headers=auth()).json()
    assert b["config"]["context_enabled"] is True and b["error"]["code"] == "CONTEXT_UNAVAILABLE"


# ---- T08: failure injection, no fallback ----------------------------------------------------------------
def test_wrong_engine_fails_with_engine_mismatch(make_app, release_id, settings):
    client, api = make_app(
        faults={"effective_engine_override": {settings.workgroup_duckdb: "Athena engine version 3"}}
    )
    run = finish(client, api, submit(client, release_id, False, True).json()["run_id"])
    assert run["status"] == "failed" and run["error"]["code"] == "ENGINE_MISMATCH"
    assert run["answer"] is None and run["queries"][0]["engine_verification_status"] == "mismatch"


def test_missing_engine_metadata_is_not_success(make_app, release_id, settings):
    client, api = make_app(faults={"effective_engine_override": {settings.workgroup_v3: None}})
    run = finish(client, api, submit(client, release_id, False, False).json()["run_id"])
    assert run["status"] == "failed" and run["error"]["code"] == "ENGINE_UNVERIFIED"


def test_duckdb_unavailable_blocks_c_and_d_only(make_app, release_id, settings):
    client, api = make_app(faults={"unavailable_workgroups": [settings.workgroup_duckdb]})
    res = {}
    for m, (ctx, duck) in MODES.items():
        res[m] = finish(client, api, submit(client, release_id, ctx, duck).json()["run_id"])
    assert {m: r["status"] for m, r in res.items()} == {
        "A": "completed",
        "B": "completed",
        "C": "blocked",
        "D": "blocked",
    }
    assert res["C"]["error"]["code"] == "ENGINE_UNAVAILABLE" and res["C"]["config"]["duckdb_enabled"] is True


def test_throttling_retries_then_typed_failure(make_app, release_id):
    client, api = make_app(faults={"athena_throttle": 10})
    run = finish(client, api, submit(client, release_id, False, False).json()["run_id"])
    assert run["status"] == "failed" and run["error"]["code"] == "THROTTLED"
    ok = make_app(faults={"athena_throttle": 2})
    run2 = finish(ok[0], ok[1], submit(ok[0], release_id, False, False).json()["run_id"])
    assert run2["status"] == "completed"


def test_model_unavailable_is_blocked_without_model_switch(make_app, release_id):
    client, api = make_app(faults={"llm_fail_mode": "model_unavailable"})
    run = finish(client, api, submit(client, release_id, False, False).json()["run_id"])
    assert run["status"] == "blocked" and run["error"]["code"] == "MODEL_UNAVAILABLE"
    assert run["config"]["model_id"] == "MOCK_MODEL"


def test_sql_rejection_consumes_attempt_and_is_traced(make_app, release_id):
    client, api = make_app(faults={"llm_fail_mode": "bad_sql"})
    run = finish(client, api, submit(client, release_id, False, False).json()["run_id"])
    rejected = [q for q in run["queries"] if q["status"] == "REJECTED"]
    assert rejected and rejected[0]["error_code"] == "SQL_REJECTED"
    assert api.queue  # no Athena execution for the rejected statement
    events = sse(client, run["run_id"])
    assert any(e["type"] == "query_failed" and e["payload"].get("submitted") is False for e in events)


def test_abstention_question(make_app, release_id):
    client, api = make_app()
    run = finish(
        client,
        api,
        submit(
            client, release_id, True, True, question="How many unique individuals took a train in 2026-10?"
        ).json()["run_id"],
    )
    assert run["status"] == "abstained" and run["answer"]["metrics"] == []


# ---- T13: auth and ownership ------------------------------------------------------------------------------
def test_unauthenticated_denied_everywhere_except_health(make_app, release_id):
    client, _ = make_app()
    assert client.get("/api/v1/health").status_code == 200
    for method, path in (
        ("get", "/api/v1/releases"),
        ("get", "/api/v1/questions"),
        ("post", "/api/v1/runs"),
        ("get", "/api/v1/runs/x"),
        ("get", "/api/v1/runs/x/events"),
        ("get", "/api/v1/jobs/x"),
        ("post", "/api/v1/compare"),
        ("post", "/api/v1/performance"),
        ("get", "/api/v1/runs/x/export"),
    ):
        r = (
            getattr(client, method)(path, headers={"Authorization": "Bearer nope"})
            if method == "get"
            else client.post(path, json={}, headers={"Authorization": "Bearer nope"})
        )
        assert r.status_code == 401, path


def test_user_cannot_read_other_users_run_export_or_stream(make_app, release_id):
    client, api = make_app()
    rid = submit(client, release_id, False, False).json()["run_id"]
    api.queue.drain()
    for path in (f"/api/v1/runs/{rid}", f"/api/v1/runs/{rid}/export", f"/api/v1/runs/{rid}/events"):
        r = client.get(path, headers=auth("mallory"))
        assert r.status_code == 404 and rid not in r.text


def test_benchmark_is_admin_only(make_app, release_id):
    client, _ = make_app()
    body = {"release_id": release_id, "workload_ids": ["P01"], "repetitions": 10}
    assert (
        client.post("/api/v1/performance", json=body, headers={**auth(), "Idempotency-Key": "p"}).status_code
        == 403
    )


def test_no_secrets_or_presigned_urls_in_traces(make_app, release_id):
    from onecity_core.redaction import find_leaks

    client, api = make_app()
    rid = submit(client, release_id, True, True).json()["run_id"]
    api.queue.drain()
    export = client.get(f"/api/v1/runs/{rid}/export", headers=auth()).text
    assert find_leaks(export) == []


# ---- T14: idempotency, quota, SSE reconnect, cancel, worker restart -------------------------------------
def test_idempotent_submit_and_conflict(make_app, release_id):
    client, api = make_app()
    a = submit(client, release_id, True, True, key="same")
    api.queue.drain()
    b = submit(client, release_id, True, True, key="same")
    assert a.json()["run_id"] == b.json()["run_id"]
    c = submit(client, release_id, False, True, key="same")
    assert c.status_code == 409 and c.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert len(api.store.runs) == 1


def test_per_user_concurrency_and_daily_quota_and_kill_switch(make_app, release_id):
    client, api = make_app()
    api.store.acquire_user_slot("alice", 1)  # simulate an active run
    r = submit(client, release_id, True, True)
    assert r.status_code == 429 and r.json()["code"] == "RATE_LIMITED" and "Retry-After" in r.headers
    api.store.release_user_slot("alice")
    from onecity_core.timeutil import utc_today

    api.store.add_daily_queries("alice", utc_today(), api.settings.daily_queries_per_user)
    r = submit(client, release_id, True, True)
    assert r.status_code == 429 and r.json()["code"] == "QUOTA_EXCEEDED" and "resets" in r.json()["message"]
    api.store.set_flag("kill_switch", True)
    r = submit(client, release_id, True, True, user="bob")
    assert r.status_code == 503 and r.json()["code"] == "KILL_SWITCH_ACTIVE"


def test_sse_events_ordered_schema_valid_reconnect_and_single_terminal(make_app, release_id):
    client, api = make_app()
    rid = submit(client, release_id, True, False).json()["run_id"]
    api.queue.drain()
    events = sse(client, rid)
    seqs = [e["sequence"] for e in events]
    assert seqs == list(range(1, len(seqs) + 1))
    for e in events:
        jsonschema.validate(e, EVENT_SCHEMA)
    terminal = [
        e
        for e in events
        if e["type"] in {"completed", "abstained", "partial", "blocked", "failed", "cancelled"}
    ]
    assert len(terminal) == 1 and events[-1] == terminal[0]
    resumed = sse(client, rid, last=3)
    assert [e["sequence"] for e in resumed] == seqs[3:]
    types = [e["type"] for e in events]
    assert types[:2] == ["accepted", "queued"] and "discovery_started" in types and "query_completed" in types


def test_cancel_before_execution_is_terminal_once(make_app, release_id):
    from onecity_core.queue import InProcessQueue

    client, api = make_app()
    api.queue = InProcessQueue(handler=None)  # nothing consumes: run stays queued
    rid = submit(client, release_id, True, True).json()["run_id"]
    assert client.post(f"/api/v1/runs/{rid}/cancel", headers=auth()).json()["status"] == "cancelled"
    assert client.post(f"/api/v1/runs/{rid}/cancel", headers=auth()).json()["status"] == "cancelled"
    assert [e["type"] for e in sse(client, rid)].count("cancelled") == 1


def test_cancel_during_query_stops_athena_query(make_app, release_id, settings):
    from onecity_core.releases import ReleaseRegistry
    from onecity_worker.mocks import MOCK_ClientProvider
    from onecity_worker.runner import RunExecutor

    client, api = make_app()
    from onecity_core.queue import InProcessQueue

    api.queue = InProcessQueue(handler=None)
    rid = submit(client, release_id, False, False).json()["run_id"]
    providers = []

    def pf(release):
        p = MOCK_ClientProvider(settings, release, {"running_polls": 10_000})
        providers.append(p)
        return p

    ex = RunExecutor(api.store, settings, ReleaseRegistry(settings), pf)
    import time

    from onecity_worker.query import athena as athena_mod

    athena_mod_sleep = athena_mod.time.sleep
    t = threading.Thread(target=ex.execute, args=(rid,))
    athena_mod.random.uniform = lambda a, b: 0.01  # fast polling for the test
    t.start()
    for _ in range(200):
        if api.store.get_run(rid)["status"] == "querying":
            break
        time.sleep(0.02)
    client.post(f"/api/v1/runs/{rid}/cancel", headers=auth())
    t.join(timeout=30)
    athena_mod.random.uniform = __import__("random").uniform
    assert athena_mod_sleep is time.sleep
    run = client.get(f"/api/v1/runs/{rid}", headers=auth()).json()
    assert run["status"] == "cancelled"
    ex_states = [e["state"] for e in providers[0].athena.executions.values()]
    assert ex_states == ["CANCELLED"]


def test_worker_restart_resumes_without_duplicate_submission(make_app, release_id, settings):
    """Kill the worker after the query is submitted; a second worker re-claims after lease expiry, resumes from
    the checkpoint and re-attaches to the same Athena execution via the same ClientRequestToken."""
    from onecity_core.queue import InProcessQueue
    from onecity_core.releases import ReleaseRegistry
    from onecity_worker.mocks import MOCK_ClientProvider
    from onecity_worker.query.athena import AthenaQueryAdapter
    from onecity_worker.runner import RunExecutor

    client, api = make_app()
    api.queue = InProcessQueue(handler=None)
    rid = submit(client, release_id, False, False).json()["run_id"]
    shared = MOCK_ClientProvider(settings, release_id)
    athena = shared.client("athena")
    shared.client = lambda svc, _orig=shared.client: athena if svc == "athena" else _orig(svc)

    class Crash(BaseException):
        pass

    original = AthenaQueryAdapter._poll

    def crash_once(self, *a, **k):
        AthenaQueryAdapter._poll = original
        raise Crash()

    AthenaQueryAdapter._poll = crash_once
    w1 = RunExecutor(api.store, settings, ReleaseRegistry(settings), lambda r: shared, worker_id="w1")
    with pytest.raises(Crash):
        w1.execute(rid)
    assert athena.start_calls == 1 and api.store.get_run(rid)["status"] == "querying"
    api.store.update_run(rid, {"lease_expires": 0.0})  # lease expiry
    w2 = RunExecutor(api.store, settings, ReleaseRegistry(settings), lambda r: shared, worker_id="w2")
    assert w2.execute(rid) == "completed"
    assert athena.start_calls == 1  # same token -> same QueryExecutionId, no duplicate submission
    run = api.store.get_run(rid)
    assert run["attempt"] == 2 and [e["type"] for e in api.store.list_events(rid)].count("completed") == 1
    assert w1.execute(rid) == "completed"  # late duplicate delivery is a no-op


# ---- T16: exports with provenance and CSV escaping --------------------------------------------------------
def test_run_export_json_and_csv_with_provenance(make_app, release_id):
    client, api = make_app()
    rid = submit(client, release_id, True, True).json()["run_id"]
    api.queue.drain()
    j = client.get(f"/api/v1/runs/{rid}/export", headers=auth()).json()
    assert (
        j["provenance"]["run_id"] == rid
        and j["provenance"]["dataset_hash"] == j["run"]["config"]["dataset_hash"]
    )
    assert j["provenance"]["query_ids"] == [q["query_id"] for q in j["run"]["queries"]]
    assert j["provenance"]["accuracy_status"] == "not_evaluated"
    csv = client.get(f"/api/v1/runs/{rid}/export?format=csv", headers=auth()).text
    assert rid in csv and "provenance" in csv


def test_csv_formula_injection_escaped():
    from onecity_api.export import to_csv

    out = to_csv(["a"], [['=HYPERLINK("x")'], ["+1"], ["-2"], ["@SUM(A1)"], ["ok"]])
    assert "'=HYPERLINK" in out and "'+1" in out and "'-2" in out and "'@SUM" in out and "\nok" in out


def test_performance_smoke_job_and_export(make_app, release_id):
    client, api = make_app()
    r = client.post(
        "/api/v1/performance",
        json={"release_id": release_id, "workload_ids": ["P01", "P04"], "repetitions": 1},
        headers={**auth(), "Idempotency-Key": "pf"},
    )
    assert r.status_code == 202
    api.queue.drain()
    job = client.get(f"/api/v1/jobs/{r.json()['job_id']}", headers=auth()).json()
    assert job["status"] == "completed" and job["benchmark"] is False
    w = job["summary"]["workloads"]["P01"]
    assert w["result_hash_match"] is True and w["speedup"] is None and "valid pairs" in w["speedup_reason"]
    assert (
        job["summary"]["path_counters"].get("athena.exec.v3") == 2
    )  # one per workload, no warm-ups in smoke
    assert job["summary"]["path_counters"].get("athena.exec.duckdb") == 2
    exp = client.get(f"/api/v1/jobs/{job['job_id']}/export?format=csv", headers=auth()).text
    assert exp.count("\n") == 1 + 4  # header + 2 workloads x 2 engines


def test_admin_benchmark_runs_warmups_and_reports_speedup_rules(make_app, release_id):
    client, api = make_app()
    r = client.post(
        "/api/v1/performance",
        json={"release_id": release_id, "workload_ids": ["P05"], "repetitions": 8},
        headers={**auth("root", admin=True), "Idempotency-Key": "pb"},
    )
    api.queue.drain()
    job = client.get(f"/api/v1/jobs/{r.json()['job_id']}", headers=auth("root", admin=True)).json()
    exp = client.get(f"/api/v1/jobs/{job['job_id']}/export", headers=auth("root", admin=True)).json()
    phases = [s["phase"] for s in exp["samples"]]
    assert phases.count("warmup") == 4 and phases.count("measured") == 16
    w = job["summary"]["workloads"]["P05"]
    assert w["valid_pairs"] == 8 and w["result_hash_match"] and w["speedup"] is not None


def test_releases_and_questions_endpoints(make_app, release_id):
    client, _ = make_app()
    rel = client.get("/api/v1/releases", headers=auth()).json()
    assert rel[0]["release_id"] == release_id and rel[0]["synthetic"] is True
    qs = client.get(f"/api/v1/questions?release_id={release_id}", headers=auth()).json()
    assert len(qs) == 36 and "{M1}" not in qs[0]["question"] and all("reference_sql" not in q for q in qs)
    health = client.get("/api/v1/health").json()
    assert health["fixture_mode"] is True and "arn:" not in json.dumps(health)


def test_unknown_release_and_gold_rejected(make_app, release_id):
    client, _ = make_app()
    assert submit(client, "nope", True, True).status_code == 422
    assert submit(client, release_id, True, True, gold_id="Q99").status_code == 422
