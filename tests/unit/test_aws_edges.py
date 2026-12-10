"""AWS boundary code against real botocore models (Stubber): Bedrock client (no model fallback), Context setup
script, health probes, Cognito JWT verification, settings guards."""

import json
import time
from pathlib import Path

import boto3
import jwt
import pytest
from botocore.stub import ANY, Stubber
from conftest import ROOT
from onecity_contracts.errors import ErrorCode, OneCityError

TOOLS = [{"toolSpec": {"name": "finish", "inputSchema": {"json": {"type": "object"}}}}]
CREDS = {"region_name": "us-east-1", "aws_access_key_id": "x", "aws_secret_access_key": "x"}


# ---- Bedrock -------------------------------------------------------------------------------------------
def test_bedrock_converse_pins_model_and_omits_temperature():
    from onecity_worker.agent.llm import BedrockLLM

    c = boto3.client("bedrock-runtime", **CREDS)
    st = Stubber(c)
    st.add_response(
        "converse",
        {
            "output": {"message": {"role": "assistant", "content": [{"text": "ok"}]}},
            "stopReason": "end_turn",
            "usage": {"inputTokens": 3, "outputTokens": 1, "totalTokens": 4},
            "metrics": {"latencyMs": 1},
        },
        {
            "modelId": "us.anthropic.claude-opus-5-5",
            "system": ANY,
            "messages": ANY,
            "toolConfig": {"tools": TOOLS, "toolChoice": {"auto": {}}},
            "inferenceConfig": {"maxTokens": 2000},
        },
    )
    with st:
        llm = BedrockLLM(c, "us.anthropic.claude-opus-5-5")
        llm.converse(
            system=[{"text": "s"}], messages=[{"role": "user", "content": [{"text": "q"}]}], tools=TOOLS
        )
    assert llm.usage == {"inputTokens": 3, "outputTokens": 1, "calls": 1}


@pytest.mark.parametrize(
    "code,expected",
    [
        ("AccessDeniedException", ErrorCode.MODEL_UNAVAILABLE),
        ("ValidationException", ErrorCode.MODEL_UNAVAILABLE),
        ("ThrottlingException", ErrorCode.THROTTLED),
    ],
)
def test_bedrock_errors_are_typed_and_never_switch_models(code, expected):
    from onecity_worker.agent.llm import BedrockLLM

    c = boto3.client("bedrock-runtime", **CREDS)
    st = Stubber(c)
    for _ in range(3):
        st.add_client_error(
            "converse",
            code,
            expected_params={
                "modelId": "pinned",
                "system": ANY,
                "messages": ANY,
                "toolConfig": ANY,
                "inferenceConfig": ANY,
            },
        )
    with st, pytest.raises(OneCityError) as e:
        BedrockLLM(c, "pinned", sleep=lambda s: None).converse(
            system=[], messages=[{"role": "user", "content": [{"text": "q"}]}], tools=TOOLS
        )
    assert e.value.code == expected


# ---- Context setup script ----------------------------------------------------------------------------
def test_context_setup_scripted_sdk_flow(tmp_path, monkeypatch):
    from onecity_ingest import context_setup
    from onecity_ingest.release import LocalWriter

    monkeypatch.setattr(context_setup.time, "sleep", lambda s: None)
    c = boto3.client("context", **CREDS)
    st = Stubber(c)
    now = "2026-12-09T00:00:00Z"
    st.add_response("list_agent_contexts", {"items": []})
    st.add_response(
        "list_ontologies",
        {
            "items": [
                {
                    "id": "ont-std",
                    "arn": "arn:aws:context:us-east-1:1:ontology/ont-std",
                    "name": "AWS standard",
                    "status": "ACTIVE",
                    "updatedAt": now,
                }
            ]
        },
    )
    st.add_response(
        "create_connection",
        {
            "id": "conn-1",
            "arn": "arn:aws:context:us-east-1:1:connection/conn-1",
            "name": "onecity-sg-1",
            "dataSource": {
                "type": "GLUE_DATA_CATALOG",
                "location": {"arn": "arn:aws:glue:us-east-1:1:catalog"},
            },
            "ingestionConfig": {"roleArn": "arn:aws:iam::1:role/r"},
            "status": "CREATING",
            "createdAt": now,
            "updatedAt": now,
        },
    )
    st.add_response(
        "get_connection",
        {
            "id": "conn-1",
            "arn": "a",
            "name": "onecity-sg-1",
            "dataSource": {
                "type": "GLUE_DATA_CATALOG",
                "location": {"arn": "arn:aws:glue:us-east-1:1:catalog"},
            },
            "ingestionConfig": {"roleArn": "arn:aws:iam::1:role/ingest"},
            "status": "ACTIVE",
            "createdAt": now,
            "updatedAt": now,
        },
    )
    st.add_response(
        "create_agent_context",
        {
            "id": "ac-1",
            "arn": "a",
            "name": "onecity-sg-1",
            "status": "CREATING",
            "createdAt": now,
            "encryptionConfig": {"encryptionMode": "AWS_OWNED"},
            "updatedAt": now,
            "connectionMappings": [
                {
                    "connectionId": "conn-1",
                    "type": "GLUE_DATA_CATALOG",
                    "ontologyMappings": [{"ontologyId": "ont-std"}],
                }
            ],
        },
    )
    st.add_response(
        "get_agent_context",
        {
            "id": "ac-1",
            "arn": "a",
            "name": "onecity-sg-1",
            "status": "ACTIVE",
            "createdAt": now,
            "updatedAt": now,
            "encryptionConfig": {"encryptionMode": "AWS_OWNED"},
            "connectionMappings": [
                {
                    "connectionId": "conn-1",
                    "type": "GLUE_DATA_CATALOG",
                    "ontologyMappings": [{"ontologyId": "ont-std"}],
                }
            ],
        },
    )
    st.add_response(
        "start_task",
        {
            "id": "t-1",
            "arn": "a",
            "agentContextId": "ac-1",
            "type": "IMPORT_DATA_DICTIONARY",
            "status": "PENDING",
            "inputConfiguration": {
                "importDataDictionary": {
                    "documents": [{"name": "a.md", "sizeBytes": 3, "contentType": "MARKDOWN"}]
                }
            },
            "createdAt": now,
            "updatedAt": now,
        },
    )
    st.add_response(
        "get_task",
        {
            "id": "t-1",
            "arn": "a",
            "agentContextId": "ac-1",
            "type": "IMPORT_DATA_DICTIONARY",
            "status": "COMPLETED",
            "inputConfiguration": {
                "importDataDictionary": {
                    "documents": [{"name": "a.md", "sizeBytes": 3, "contentType": "MARKDOWN"}]
                }
            },
            "createdAt": now,
            "updatedAt": now,
            "statistics": {"numberOfDocumentsAnalyzed": 8},
        },
    )
    st.add_response(
        "list_change_sets",
        {
            "items": [
                {
                    "id": "cs-1",
                    "agentContextId": "ac-1",
                    "status": "PENDING",
                    "createdAt": now,
                    "updatedAt": now,
                }
            ]
        },
    )
    st.add_response(
        "search_agent_context",
        {
            "items": [
                {
                    "nodeId": "n1",
                    "entityType": "NODE",
                    "score": 1.0,
                    "properties": {"nodeType": {"stringValue": "AWS::GLUE::TABLE"}},
                }
            ]
        },
    )
    st.add_response(
        "traverse_agent_context",
        {
            "items": [
                {
                    "nodeId": "n2",
                    "depth": 1,
                    "pathEdges": [
                        {
                            "edgeId": {"from": "n1", "to": "n2"},
                            "properties": {"edgeType": {"stringValue": "AWS::GLUE::HAS_COLUMN"}},
                        }
                    ],
                }
            ]
        },
    )
    manifest = {"release_id": "sg-1", "glue_database": "onecity_sg_1", "corpus": {"digest": "d"}}
    with st:
        section = context_setup.setup_context(
            c,
            writer=LocalWriter(tmp_path),
            manifest=manifest,
            account_id="1",
            region="us-east-1",
            ingestion_role_arn="arn:aws:iam::1:role/r",
            docs=[{"filename": "a.md", "sha256": "s", "text": "doc"}],
        )
    st.assert_no_pending_responses()
    assert section["status"] == "ACTIVE" and section["context_id"] == "ac-1"
    assert section["smoke"]["observed_edges"] == [
        {"from": "n1", "to": "n2", "edge_type": "AWS::GLUE::HAS_COLUMN"}
    ]
    assert section["ontology_ids"] == ["ont-std"]
    assert section["pending_change_sets"] == ["cs-1"] and section["approved_change_sets"] == []
    saved = json.loads((tmp_path / "releases" / "sg-1" / "manifest.json").read_text())
    assert saved["context"]["manifest_digest"] == section["manifest_digest"]


# ---- Health probes -------------------------------------------------------------------------------------
def test_health_probes_report_status_without_arns(settings):
    from dataclasses import replace

    from onecity_api.health import HealthChecker
    from onecity_core.releases import Release, ReleaseRegistry

    live = replace(settings, adapters="live")
    ath = boto3.client("athena", **CREDS)
    ctx = boto3.client("context", **CREDS)
    sa, sc = Stubber(ath), Stubber(ctx)
    sa.add_response(
        "get_work_group",
        {
            "WorkGroup": {
                "Name": live.workgroup_v3,
                "State": "ENABLED",
                "Configuration": {
                    "EngineVersion": {
                        "SelectedEngineVersion": "Athena engine version 3",
                        "EffectiveEngineVersion": "Athena engine version 3",
                    }
                },
            }
        },
    )
    sa.add_client_error("get_work_group", "AccessDeniedException")
    sc.add_response(
        "get_agent_context",
        {
            "id": "ac",
            "arn": "arn:aws:context:us-east-1:1:agent-context/ac",
            "name": "onecity-sg-1",
            "status": "ACTIVE",
            "createdAt": "2026-12-09T00:00:00Z",
            "updatedAt": "2026-12-09T00:00:00Z",
            "encryptionConfig": {"encryptionMode": "AWS_OWNED"},
            "connectionMappings": [],
        },
    )
    clients = {"athena": ath, "context": ctx}
    h = HealthChecker(live, ReleaseRegistry(live), clients=lambda s: clients[s])
    rel = Release("r", True, ("2026-10",), "h", "db", "c", None, "ac", "m")
    with sa, sc:
        assert h.workgroup("Athena engine version 3")["status"] == "ok"
        down = h.workgroup("DuckDB")
        assert down == {"status": "unavailable", "engine": "DuckDB", "reason": "AccessDeniedException"}
        assert h.context(rel)["status"] == "ok"
        assert h.workgroup("Athena engine version 3")["status"] == "ok"  # cached, no second call
    assert h.context(None)["status"] == "unavailable"
    assert "arn:" not in json.dumps(h.report())


# ---- Cognito JWT ---------------------------------------------------------------------------------------
@pytest.fixture
def rsa_key():
    from cryptography.hazmat.primitives.asymmetric import rsa

    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _token(key, **claims):
    base = {
        "sub": "user-1",
        "iss": "https://cognito-idp.us-east-1.amazonaws.com/pool",
        "token_use": "id",
        "aud": "client",
        "exp": int(time.time()) + 300,
        "cognito:groups": ["admin"],
    }
    base.update(claims)
    return jwt.encode(base, key, algorithm="RS256", headers={"kid": "k1"})


def test_cognito_tokens_verified_for_client_and_groups(rsa_key, monkeypatch):
    from onecity_api.auth import Authenticator
    from onecity_core.settings import Settings

    s = Settings(
        env="staging",
        auth_mode="cognito",
        cognito_user_pool_id="pool",
        cognito_client_id="client",
        model_id="m",
        adapters="live",
    )
    a = Authenticator(s)

    class Key:
        key = rsa_key.public_key()

    monkeypatch.setattr(a._jwks, "get_signing_key_from_jwt", lambda token: Key)

    class Req:
        def __init__(self, token):
            self.headers = {"authorization": f"Bearer {token}"}

    p = a.authenticate(Req(_token(rsa_key)))
    assert p.user_id == "user-1" and p.is_admin
    access = a.authenticate(
        Req(_token(rsa_key, token_use="access", aud=None, client_id="client", **{"cognito:groups": []}))
    )
    assert not access.is_admin
    for bad in (
        _token(rsa_key, aud="other"),
        _token(rsa_key, exp=int(time.time()) - 10),
        _token(rsa_key, iss="https://evil"),
        _token(rsa_key, token_use="refresh"),
    ):
        with pytest.raises(OneCityError) as e:
            a.authenticate(Req(bad))
        assert e.value.http_status == 401
    with pytest.raises(OneCityError):
        a.authenticate(Req("").__class__.__new__(Req)) if False else a.authenticate(
            type("R", (), {"headers": {}})()
        )


# ---- Settings guards ------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "overrides",
    [{"adapters": "mock"}, {"auth_mode": "dev"}, {"cognito_user_pool_id": None}, {"model_id": None}],
)
def test_staging_refuses_mocks_dev_auth_and_unpinned_model(overrides):
    from onecity_core.settings import Settings, SettingsError

    base = dict(
        env="staging",
        adapters="live",
        auth_mode="cognito",
        cognito_user_pool_id="p",
        cognito_client_id="c",
        model_id="us.anthropic.claude-opus-5-5",
    )
    base.update(overrides)
    with pytest.raises(SettingsError):
        Settings(**base).validate()


def test_load_settings_from_env(monkeypatch):
    from onecity_core.settings import load_settings

    monkeypatch.setenv("ONECITY_ENV", "test")
    monkeypatch.setenv("ONECITY_ADAPTERS", "mock")
    monkeypatch.setenv("ONECITY_AUTH", "dev")
    monkeypatch.setenv("ONECITY_MODE_QUEUE_URLS", json.dumps({"A": "u"}))
    s = load_settings()
    assert s.fixture_mode and s.mode_queue_urls == {"A": "u"} and s.daily_queries_per_user == 50


def test_no_golden_file_in_image_build_context():
    ignore = (ROOT / ".dockerignore").read_text().split()
    docker = (ROOT / "Dockerfile").read_text()
    assert "eval/golden-questions.json" in ignore
    assert "COPY eval/golden" not in docker and "COPY eval/performance-queries.json" in docker
    assert "--no-dev" in docker  # no duckdb (MOCK Athena double) in the deployed image
    assert Path(ROOT / "uv.lock").is_file()


def test_admin_kill_switch_cli(monkeypatch, capsys):
    from onecity_api import admin
    from onecity_core.store import MemoryStore

    store = MemoryStore()
    monkeypatch.setattr(admin, "build_store", lambda s: store)
    monkeypatch.setenv("ONECITY_ENV", "test")
    assert admin.main(["kill-switch", "on"]) == 0 and store.get_flag("kill_switch") is True
    assert admin.main(["kill-switch", "status"]) == 0 and "kill_switch=on" in capsys.readouterr().out
    assert admin.main(["kill-switch", "maybe"]) == 2
