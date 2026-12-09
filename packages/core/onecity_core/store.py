"""Run / event / job persistence.

`MemoryStore` serves local dev and tests; `DynamoStore` is the deployed implementation (single table,
PK = entity key, SK = record kind). Both implement the same conditional semantics:

* run metadata is immutable except status, event cursor, lease and completion fields;
* exactly one terminal state is stored (conditional finalize);
* event sequences are allocated atomically and are strictly increasing per run;
* idempotency keys are scoped to the user, same key + different payload is a conflict.
"""

from __future__ import annotations

import json
import threading
import time
from abc import ABC, abstractmethod
from copy import deepcopy
from typing import Any

from onecity_contracts.models import TERMINAL_RUN_STATUSES

from onecity_core.timeutil import utc_now_iso

TERMINAL = {str(s) for s in TERMINAL_RUN_STATUSES}
CLAIMABLE = {"accepted", "queued"}
# Fields of a run record that may change after creation (specs/03 "metadata immutable except ...").
MUTABLE_RUN_FIELDS = frozenset(
    {
        "status",
        "queries",
        "answer",
        "error",
        "end_to_end_ms",
        "completed_at",
        "discovery",
        "path_counters",
        "timeline",
        "cancel_requested",
        "lease_owner",
        "lease_expires",
        "checkpoint_key",
        "accuracy",
        "accuracy_status",
        "attempt",
        "pending_query",
    }
)
INTERACTIVE_TTL_S = 7 * 24 * 3600
REPORT_TTL_S = 90 * 24 * 3600


class ImmutableFieldError(ValueError):
    pass


class Store(ABC):
    @abstractmethod
    def create_run(self, rec: dict[str, Any]) -> None: ...

    @abstractmethod
    def get_run(self, run_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def update_run(
        self, run_id: str, fields: dict[str, Any], *, if_status_in: set[str] | None = None
    ) -> bool: ...

    @abstractmethod
    def finalize_run(self, run_id: str, status: str, fields: dict[str, Any]) -> bool: ...

    @abstractmethod
    def append_event(self, run_id: str, type_: str, payload: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    def list_events(self, run_id: str, after_sequence: int = 0) -> list[dict[str, Any]]: ...

    @abstractmethod
    def claim_run(self, run_id: str, worker_id: str, lease_s: int) -> bool: ...

    @abstractmethod
    def heartbeat(self, run_id: str, worker_id: str, lease_s: int) -> bool: ...

    @abstractmethod
    def put_idempotency(
        self, user: str, key: str, payload_hash: str, resource: dict[str, str]
    ) -> dict | None:
        """Store key -> resource. Returns the existing record if the key already exists (no write)."""

    @abstractmethod
    def create_job(self, rec: dict[str, Any]) -> None: ...

    @abstractmethod
    def get_job(self, job_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def update_job(self, job_id: str, fields: dict[str, Any]) -> None: ...

    @abstractmethod
    def acquire_user_slot(self, user: str, limit: int) -> bool: ...

    @abstractmethod
    def release_user_slot(self, user: str) -> None: ...

    @abstractmethod
    def add_daily_queries(self, user: str, day: str, n: int) -> int: ...

    @abstractmethod
    def get_daily_queries(self, user: str, day: str) -> int: ...

    @abstractmethod
    def put_blob(self, key: str, data: bytes) -> str: ...

    @abstractmethod
    def get_blob(self, key: str) -> bytes | None: ...

    @abstractmethod
    def get_flag(self, name: str) -> bool: ...

    @abstractmethod
    def set_flag(self, name: str, value: bool) -> None: ...

    # Shared helpers -----------------------------------------------------------------------------------
    @staticmethod
    def _check_mutable(fields: dict[str, Any]) -> None:
        bad = set(fields) - MUTABLE_RUN_FIELDS
        if bad:
            raise ImmutableFieldError(f"run fields are immutable: {sorted(bad)}")


class MemoryStore(Store):
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.runs: dict[str, dict[str, Any]] = {}
        self.events: dict[str, list[dict[str, Any]]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.idem: dict[tuple[str, str], dict[str, Any]] = {}
        self.slots: dict[str, int] = {}
        self.daily: dict[tuple[str, str], int] = {}
        self.blobs: dict[str, bytes] = {}
        self.flags: dict[str, bool] = {}

    def create_run(self, rec):
        with self._lock:
            if rec["run_id"] in self.runs:
                raise KeyError(f"run exists: {rec['run_id']}")
            r = deepcopy(rec)
            r.setdefault("seq", 0)
            self.runs[rec["run_id"]] = r
            self.events[rec["run_id"]] = []

    def get_run(self, run_id):
        with self._lock:
            r = self.runs.get(run_id)
            return deepcopy(r) if r else None

    def update_run(self, run_id, fields, *, if_status_in=None):
        self._check_mutable(fields)
        with self._lock:
            r = self.runs.get(run_id)
            if r is None or r["status"] in TERMINAL:
                return False
            if if_status_in is not None and r["status"] not in if_status_in:
                return False
            r.update(deepcopy(fields))
            return True

    def finalize_run(self, run_id, status, fields):
        assert status in TERMINAL, status
        self._check_mutable(fields)
        with self._lock:
            r = self.runs.get(run_id)
            if r is None or r["status"] in TERMINAL:
                return False
            r.update(deepcopy(fields))
            r["status"] = status
            r["completed_at"] = fields.get("completed_at") or utc_now_iso()
            r.pop("lease_owner", None)
            return True

    def append_event(self, run_id, type_, payload):
        with self._lock:
            r = self.runs[run_id]
            r["seq"] = int(r.get("seq", 0)) + 1
            ev = {
                "run_id": run_id,
                "sequence": r["seq"],
                "timestamp": utc_now_iso(),
                "type": type_,
                "payload": deepcopy(payload),
            }
            self.events[run_id].append(ev)
            return deepcopy(ev)

    def list_events(self, run_id, after_sequence=0):
        with self._lock:
            return [deepcopy(e) for e in self.events.get(run_id, []) if e["sequence"] > after_sequence]

    def claim_run(self, run_id, worker_id, lease_s):
        now = time.time()
        with self._lock:
            r = self.runs.get(run_id)
            if r is None or r["status"] in TERMINAL:
                return False
            free = r.get("lease_owner") is None and r["status"] in CLAIMABLE
            expired = r.get("lease_owner") is not None and float(r.get("lease_expires", 0)) < now
            if not (free or expired):
                return False
            r["lease_owner"] = worker_id
            r["lease_expires"] = now + lease_s
            r["attempt"] = int(r.get("attempt", 0)) + 1
            return True

    def heartbeat(self, run_id, worker_id, lease_s):
        with self._lock:
            r = self.runs.get(run_id)
            if r is None or r.get("lease_owner") != worker_id:
                return False
            r["lease_expires"] = time.time() + lease_s
            return True

    def put_idempotency(self, user, key, payload_hash, resource):
        with self._lock:
            existing = self.idem.get((user, key))
            if existing:
                return deepcopy(existing)
            self.idem[(user, key)] = {"payload_hash": payload_hash, **resource}
            return None

    def create_job(self, rec):
        with self._lock:
            self.jobs[rec["job_id"]] = deepcopy(rec)

    def get_job(self, job_id):
        with self._lock:
            j = self.jobs.get(job_id)
            return deepcopy(j) if j else None

    def update_job(self, job_id, fields):
        with self._lock:
            self.jobs[job_id].update(deepcopy(fields))

    def acquire_user_slot(self, user, limit):
        with self._lock:
            if self.slots.get(user, 0) >= limit:
                return False
            self.slots[user] = self.slots.get(user, 0) + 1
            return True

    def release_user_slot(self, user):
        with self._lock:
            self.slots[user] = max(0, self.slots.get(user, 0) - 1)

    def add_daily_queries(self, user, day, n):
        with self._lock:
            self.daily[(user, day)] = self.daily.get((user, day), 0) + n
            return self.daily[(user, day)]

    def get_daily_queries(self, user, day):
        with self._lock:
            return self.daily.get((user, day), 0)

    def put_blob(self, key, data):
        with self._lock:
            self.blobs[key] = bytes(data)
            return f"memory://{key}"

    def get_blob(self, key):
        with self._lock:
            return self.blobs.get(key)

    def get_flag(self, name):
        with self._lock:
            return self.flags.get(name, False)

    def set_flag(self, name, value):
        with self._lock:
            self.flags[name] = value


# --------------------------------------------------------------------------------------------------------
# DynamoDB implementation
# --------------------------------------------------------------------------------------------------------

_PLAIN = frozenset(
    {
        "status",
        "owner",
        "lease_owner",
        "lease_expires",
        "seq",
        "cancel_requested",
        "job_id",
        "created_at",
        "attempt",
    }
)


def _enc(name: str, value: Any) -> Any:
    if name in _PLAIN:
        return value
    return json.dumps(value, default=str)


def _dec(item: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in item.items():
        if k in {"pk", "sk", "ttl"}:
            continue
        if k in _PLAIN:
            out[k] = int(v) if k in {"seq", "attempt"} else (float(v) if k == "lease_expires" else v)
        else:
            out[k] = json.loads(v) if isinstance(v, str) else v
    return out


class DynamoStore(Store):
    """Single-table design. Keys: RUN#id/META, RUN#id/EVT#00000001, JOB#id/META, IDEM#user#key/META,
    USER#user/SLOTS, USER#user/DAY#yyyy-mm-dd, FLAG#name/META. Blobs live in the artifacts bucket."""

    def __init__(
        self, table_name: str, artifacts_bucket: str | None, region: str, dynamodb: Any = None, s3: Any = None
    ):
        import boto3

        self._ddb = dynamodb or boto3.client("dynamodb", region_name=region)
        self._s3 = s3 or boto3.client("s3", region_name=region)
        self._table = table_name
        self._bucket = artifacts_bucket
        from boto3.dynamodb.types import TypeDeserializer, TypeSerializer

        self._ser = TypeSerializer()
        self._des = TypeDeserializer()

    # serialization helpers
    def _item(self, d: dict[str, Any]) -> dict[str, Any]:
        from decimal import Decimal

        def conv(v: Any) -> Any:
            return Decimal(str(v)) if isinstance(v, float) else v

        return {k: self._ser.serialize(conv(v)) for k, v in d.items() if v is not None}

    def _plain(self, item: dict[str, Any]) -> dict[str, Any]:
        return {k: self._des.deserialize(v) for k, v in item.items()}

    def _ttl(self, seconds: int = INTERACTIVE_TTL_S) -> int:
        return int(time.time()) + seconds

    def create_run(self, rec):
        body = {k: _enc(k, v) for k, v in rec.items()}
        body.update({"pk": f"RUN#{rec['run_id']}", "sk": "META", "seq": 0, "ttl": self._ttl()})
        self._ddb.put_item(
            TableName=self._table, Item=self._item(body), ConditionExpression="attribute_not_exists(pk)"
        )

    def get_run(self, run_id):
        res = self._ddb.get_item(
            TableName=self._table, Key=self._item({"pk": f"RUN#{run_id}", "sk": "META"}), ConsistentRead=True
        )
        return _dec(self._plain(res["Item"])) if "Item" in res else None

    def _update(
        self,
        key: dict[str, str],
        fields: dict[str, Any],
        condition: str,
        extra_values: dict[str, Any] | None = None,
        remove: list[str] | None = None,
    ) -> bool:
        names, values, sets = {}, {}, []
        for i, (k, v) in enumerate(fields.items()):
            names[f"#f{i}"] = k
            values[f":v{i}"] = _enc(k, v)
            sets.append(f"#f{i} = :v{i}")
        values.update(extra_values or {})
        expr = "SET " + ", ".join(sets) if sets else ""
        if remove:
            for j, r in enumerate(remove):
                names[f"#r{j}"] = r
            expr += " REMOVE " + ", ".join(f"#r{j}" for j in range(len(remove)))
        from botocore.exceptions import ClientError

        if "#st" in condition:
            names["#st"] = "status"
        try:
            self._ddb.update_item(
                TableName=self._table,
                Key=self._item(key),
                UpdateExpression=expr.strip(),
                ConditionExpression=condition,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=self._item(values),
            )
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def update_run(self, run_id, fields, *, if_status_in=None):
        self._check_mutable(fields)
        vals = {f":t{i}": s for i, s in enumerate(sorted(TERMINAL))}
        cond = "attribute_exists(pk) AND NOT (#st IN (" + ", ".join(vals) + "))"
        if if_status_in:
            allowed = {f":a{i}": s for i, s in enumerate(sorted(if_status_in))}
            vals.update(allowed)
            cond += " AND #st IN (" + ", ".join(allowed) + ")"
        return self._update({"pk": f"RUN#{run_id}", "sk": "META"}, fields, cond, vals)

    def finalize_run(self, run_id, status, fields):
        assert status in TERMINAL
        self._check_mutable(fields)
        f = dict(fields)
        f["status"] = status
        f.setdefault("completed_at", utc_now_iso())
        vals = {f":t{i}": s for i, s in enumerate(sorted(TERMINAL))}
        cond = "attribute_exists(pk) AND NOT (#st IN (" + ", ".join(vals) + "))"
        return self._update({"pk": f"RUN#{run_id}", "sk": "META"}, f, cond, vals, remove=["lease_owner"])

    def append_event(self, run_id, type_, payload):
        res = self._ddb.update_item(
            TableName=self._table,
            Key=self._item({"pk": f"RUN#{run_id}", "sk": "META"}),
            UpdateExpression="ADD seq :one",
            ExpressionAttributeValues=self._item({":one": 1}),
            ConditionExpression="attribute_exists(pk)",
            ReturnValues="UPDATED_NEW",
        )
        seq = int(self._des.deserialize(res["Attributes"]["seq"]))
        ev = {
            "run_id": run_id,
            "sequence": seq,
            "timestamp": utc_now_iso(),
            "type": type_,
            "payload": payload,
        }
        self._ddb.put_item(
            TableName=self._table,
            Item=self._item(
                {
                    "pk": f"RUN#{run_id}",
                    "sk": f"EVT#{seq:08d}",
                    "event": json.dumps(ev, default=str),
                    "ttl": self._ttl(),
                }
            ),
        )
        return ev

    def list_events(self, run_id, after_sequence=0):
        out, start = [], None
        while True:
            kw = dict(
                TableName=self._table,
                ConsistentRead=True,
                KeyConditionExpression="pk = :pk AND sk BETWEEN :lo AND :hi",
                ExpressionAttributeValues=self._item(
                    {":pk": f"RUN#{run_id}", ":lo": f"EVT#{after_sequence + 1:08d}", ":hi": "EVT#99999999"}
                ),
            )
            if start:
                kw["ExclusiveStartKey"] = start
            res = self._ddb.query(**kw)
            out += [json.loads(self._plain(i)["event"]) for i in res["Items"]]
            start = res.get("LastEvaluatedKey")
            if not start:
                return out

    def claim_run(self, run_id, worker_id, lease_s):
        now = time.time()
        vals = {f":t{i}": s for i, s in enumerate(sorted(TERMINAL))}
        vals.update({":c0": "accepted", ":c1": "queued", ":now": now, ":one": 1, ":zero": 0})
        cond = (
            "attribute_exists(pk) AND NOT (#st IN ("
            + ", ".join(k for k in vals if k.startswith(":t"))
            + ")) AND ((attribute_not_exists(lease_owner) AND #st IN (:c0, :c1)) OR lease_expires < :now)"
        )
        from botocore.exceptions import ClientError

        try:
            self._ddb.update_item(
                TableName=self._table,
                Key=self._item({"pk": f"RUN#{run_id}", "sk": "META"}),
                UpdateExpression="SET lease_owner = :w, lease_expires = :exp, attempt = if_not_exists(attempt, :zero) + :one",
                ConditionExpression=cond,
                ExpressionAttributeNames={"#st": "status"},
                ExpressionAttributeValues=self._item({**vals, ":w": worker_id, ":exp": now + lease_s}),
            )
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def heartbeat(self, run_id, worker_id, lease_s):
        return self._update(
            {"pk": f"RUN#{run_id}", "sk": "META"},
            {"lease_expires": time.time() + lease_s},
            "lease_owner = :w",
            {":w": worker_id},
        )

    def put_idempotency(self, user, key, payload_hash, resource):
        from botocore.exceptions import ClientError

        item = {
            "pk": f"IDEM#{user}#{key}",
            "sk": "META",
            "payload_hash": payload_hash,
            **resource,
            "ttl": self._ttl(),
        }
        try:
            self._ddb.put_item(
                TableName=self._table, Item=self._item(item), ConditionExpression="attribute_not_exists(pk)"
            )
            return None
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
        res = self._ddb.get_item(
            TableName=self._table,
            ConsistentRead=True,
            Key=self._item({"pk": f"IDEM#{user}#{key}", "sk": "META"}),
        )
        p = self._plain(res["Item"])
        return {k: v for k, v in p.items() if k not in {"pk", "sk", "ttl"}}

    def create_job(self, rec):
        body = {
            "pk": f"JOB#{rec['job_id']}",
            "sk": "META",
            "doc": json.dumps(rec, default=str),
            "ttl": self._ttl(REPORT_TTL_S),
        }
        self._ddb.put_item(
            TableName=self._table, Item=self._item(body), ConditionExpression="attribute_not_exists(pk)"
        )

    def get_job(self, job_id):
        res = self._ddb.get_item(
            TableName=self._table, ConsistentRead=True, Key=self._item({"pk": f"JOB#{job_id}", "sk": "META"})
        )
        return json.loads(self._plain(res["Item"])["doc"]) if "Item" in res else None

    def update_job(self, job_id, fields):
        # Jobs are updated by a single coordinator at a time; read-modify-write with a version check.
        from botocore.exceptions import ClientError

        for _ in range(5):
            job = self.get_job(job_id)
            if job is None:
                raise KeyError(job_id)
            version = int(job.get("_v", 0))
            job.update(fields)
            job["_v"] = version + 1
            try:
                self._ddb.put_item(
                    TableName=self._table,
                    Item=self._item(
                        {
                            "pk": f"JOB#{job_id}",
                            "sk": "META",
                            "doc": json.dumps(job, default=str),
                            "v": version + 1,
                            "ttl": self._ttl(REPORT_TTL_S),
                        }
                    ),
                    ConditionExpression="attribute_not_exists(v) OR v = :v",
                    ExpressionAttributeValues=self._item({":v": version}),
                )
                return
            except ClientError as e:
                if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
        raise RuntimeError(f"job update contention: {job_id}")

    def acquire_user_slot(self, user, limit):
        from botocore.exceptions import ClientError

        try:
            self._ddb.update_item(
                TableName=self._table,
                Key=self._item({"pk": f"USER#{user}", "sk": "SLOTS"}),
                UpdateExpression="SET active = if_not_exists(active, :zero) + :one",
                ConditionExpression="attribute_not_exists(active) OR active < :limit",
                ExpressionAttributeValues=self._item({":zero": 0, ":one": 1, ":limit": limit}),
            )
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def release_user_slot(self, user):
        from botocore.exceptions import ClientError

        try:
            self._ddb.update_item(
                TableName=self._table,
                Key=self._item({"pk": f"USER#{user}", "sk": "SLOTS"}),
                UpdateExpression="SET active = active - :one",
                ConditionExpression="active > :zero",
                ExpressionAttributeValues=self._item({":zero": 0, ":one": 1}),
            )
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def add_daily_queries(self, user, day, n):
        res = self._ddb.update_item(
            TableName=self._table,
            Key=self._item({"pk": f"USER#{user}", "sk": f"DAY#{day}"}),
            UpdateExpression="ADD queries :n SET #ttl = :ttl",
            ExpressionAttributeNames={"#ttl": "ttl"},
            ExpressionAttributeValues=self._item({":n": n, ":ttl": self._ttl(2 * 24 * 3600)}),
            ReturnValues="UPDATED_NEW",
        )
        return int(self._des.deserialize(res["Attributes"]["queries"]))

    def get_daily_queries(self, user, day):
        res = self._ddb.get_item(
            TableName=self._table,
            ConsistentRead=True,
            Key=self._item({"pk": f"USER#{user}", "sk": f"DAY#{day}"}),
        )
        return int(self._plain(res["Item"]).get("queries", 0)) if "Item" in res else 0

    def put_blob(self, key, data):
        if not self._bucket:
            raise RuntimeError("artifacts bucket not configured")
        self._s3.put_object(Bucket=self._bucket, Key=key, Body=data, ServerSideEncryption="AES256")
        return f"s3://{self._bucket}/{key}"

    def get_blob(self, key):
        from botocore.exceptions import ClientError

        try:
            return self._s3.get_object(Bucket=self._bucket, Key=key)["Body"].read()
        except ClientError as e:
            if e.response["Error"]["Code"] in {"NoSuchKey", "404"}:
                return None
            raise

    def get_flag(self, name):
        res = self._ddb.get_item(
            TableName=self._table, ConsistentRead=True, Key=self._item({"pk": f"FLAG#{name}", "sk": "META"})
        )
        return bool(self._plain(res["Item"]).get("value")) if "Item" in res else False

    def set_flag(self, name, value):
        self._ddb.put_item(
            TableName=self._table, Item=self._item({"pk": f"FLAG#{name}", "sk": "META", "value": value})
        )


def build_store(settings: Any) -> Store:
    if settings.store == "dynamodb":
        if not settings.table_name:
            raise RuntimeError("ONECITY_TABLE is required for the dynamodb store")
        return DynamoStore(settings.table_name, settings.artifacts_bucket, settings.region)
    return MemoryStore()
