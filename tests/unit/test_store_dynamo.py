"""DynamoStore conditional semantics against moto (exactly-once terminal, atomic sequences, idempotency, leases)."""

import boto3
import pytest
from moto import mock_aws
from onecity_core.store import DynamoStore, ImmutableFieldError, MemoryStore


@pytest.fixture(params=["memory", "dynamo"])
def store(request):
    if request.param == "memory":
        yield MemoryStore()
        return
    with mock_aws():
        ddb = boto3.client("dynamodb", region_name="us-east-1")
        ddb.create_table(
            TableName="t",
            BillingMode="PAY_PER_REQUEST",
            KeySchema=[
                {"AttributeName": "pk", "KeyType": "HASH"},
                {"AttributeName": "sk", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "pk", "AttributeType": "S"},
                {"AttributeName": "sk", "AttributeType": "S"},
            ],
        )
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="art")
        yield DynamoStore("t", "art", "us-east-1", dynamodb=ddb, s3=s3)


def rec(run_id="r1"):
    return {
        "run_id": run_id,
        "owner": "alice",
        "status": "accepted",
        "question": "q",
        "config": {"a": 1},
        "created_at": "t",
        "accepted_epoch": 1.5,
        "queries": [],
        "answer": None,
        "error": None,
    }


def test_run_lifecycle_exactly_one_terminal(store):
    store.create_run(rec())
    assert store.update_run("r1", {"status": "queued"}, if_status_in={"accepted"})
    assert not store.update_run("r1", {"status": "queued"}, if_status_in={"accepted"})
    assert store.finalize_run("r1", "completed", {"answer": {"x": 1}})
    assert not store.finalize_run("r1", "failed", {"error": {"code": "X"}})
    assert not store.update_run("r1", {"status": "querying"})
    r = store.get_run("r1")
    assert r["status"] == "completed" and r["answer"] == {"x": 1} and r["config"] == {"a": 1}


def test_immutable_fields_cannot_change(store):
    store.create_run(rec())
    with pytest.raises(ImmutableFieldError):
        store.update_run("r1", {"config": {"a": 2}})


def test_event_sequence_strictly_increasing_and_cursor(store):
    store.create_run(rec())
    for i in range(5):
        store.append_event("r1", "queued", {"i": i})
    evs = store.list_events("r1")
    assert [e["sequence"] for e in evs] == [1, 2, 3, 4, 5]
    assert [e["sequence"] for e in store.list_events("r1", 3)] == [4, 5]


def test_claim_lease_and_reclaim_after_expiry(store):
    store.create_run(rec())
    assert store.claim_run("r1", "w1", 60)
    assert not store.claim_run("r1", "w2", 60)
    assert store.heartbeat("r1", "w1", 60)
    store.update_run("r1", {"lease_expires": 0.0})
    assert store.claim_run("r1", "w2", 60)
    assert store.get_run("r1")["attempt"] == 2


def test_idempotency_and_slots_and_quota(store):
    assert store.put_idempotency("alice", "k", "h1", {"type": "run", "id": "r1"}) is None
    assert store.put_idempotency("alice", "k", "h2", {"type": "run", "id": "r2"})["id"] == "r1"
    assert store.put_idempotency("bob", "k", "h2", {"type": "run", "id": "r3"}) is None
    assert store.acquire_user_slot("alice", 1) and not store.acquire_user_slot("alice", 1)
    store.release_user_slot("alice")
    assert store.acquire_user_slot("alice", 1)
    assert (
        store.add_daily_queries("alice", "2026-12-09", 2) == 2
        and store.get_daily_queries("alice", "2026-12-09") == 2
    )


def test_jobs_blobs_flags(store):
    store.create_job({"job_id": "j", "status": "running", "owner": "alice"})
    store.update_job("j", {"status": "completed"})
    assert store.get_job("j")["status"] == "completed"
    store.put_blob("k/x.json", b"{}")
    assert store.get_blob("k/x.json") == b"{}" and store.get_blob("missing") is None
    assert store.get_flag("kill_switch") is False
    store.set_flag("kill_switch", True)
    assert store.get_flag("kill_switch") is True
