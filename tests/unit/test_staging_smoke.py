import importlib.util
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from conftest import ROOT

spec = importlib.util.spec_from_file_location("staging_smoke", ROOT / "scripts/staging_smoke.py")
staging = importlib.util.module_from_spec(spec)
spec.loader.exec_module(staging)


def frozen_manifest():
    return {
        "release_id": "sg_example",
        "frozen": True,
        "synthetic": False,
        "corpus": {"digest": "example-digest"},
    }


def context_section():
    return {"context_id": "ac-example", "connection_id": "conn-example", "corpus_digest": "example-digest"}


def context_client():
    return Mock(
        **{
            "get_agent_context.return_value": {
                "status": "ACTIVE",
                "connectionMappings": [{"connectionId": "conn-example"}],
            },
            "get_connection.return_value": {"status": "ACTIVE"},
        }
    )


def test_latest_release_skips_synthetic_and_unfrozen_entries():
    files = {
        "releases/index.json": json.dumps({"releases": ["sg_example", "fixture", "draft"]}),
        "releases/sg_example/manifest.json": json.dumps(frozen_manifest()),
        "releases/fixture/manifest.json": json.dumps(
            {"release_id": "fixture", "frozen": True, "synthetic": True}
        ),
        "releases/draft/manifest.json": json.dumps(
            {"release_id": "draft", "frozen": False, "synthetic": False}
        ),
    }
    assert staging.latest_frozen_release(SimpleNamespace(get=files.get)) == frozen_manifest()


def test_fresh_stage_imports_and_configures_once_then_reuses(monkeypatch):
    files = {}
    client = context_client()
    monkeypatch.setattr(staging.boto3, "client", lambda service: client)
    monkeypatch.setattr(staging, "S3Writer", lambda client, bucket: SimpleNamespace(get=files.get))
    deploy = {"DataBucket": "staging-bucket", "ContextIngestionRoleArn": "context-ingestion"}
    manifest_path = "releases/sg_example/manifest.json"
    calls = []

    def provision(outputs, *args):
        assert outputs is deploy
        calls.append(args)
        if args == ("ingest",):
            files[manifest_path] = json.dumps(frozen_manifest())
            files["releases/index.json"] = json.dumps({"releases": ["sg_example"]})
        else:
            files[manifest_path] = json.dumps({**frozen_manifest(), "context": context_section()})

    monkeypatch.setattr(staging, "run_ingest_command", provision)
    assert staging.prepare_release(deploy) == staging.prepare_release(deploy) == ("sg_example", "ac-example")
    assert calls == [
        ("ingest",),
        ("context-setup", "--release-id", "sg_example", "--ingestion-role-arn", "context-ingestion"),
    ]


def test_context_with_changed_mapping_fails_before_provisioning():
    client = context_client()
    client.get_agent_context.return_value["connectionMappings"] = [{"connectionId": "conn-unrelated"}]
    with pytest.raises(RuntimeError, match="no longer maps"):
        staging.active_context(client, {**frozen_manifest(), "context": context_section()})
    client.get_connection.assert_not_called()


@pytest.mark.parametrize("existing", [None, "FORCE_CHANGE_PASSWORD", "CONFIRMED"])
def test_smoke_user_is_created_resumed_or_reused(existing):
    class UserNotFound(Exception):
        pass

    client = Mock(exceptions=SimpleNamespace(UserNotFoundException=UserNotFound))
    if existing:
        client.admin_get_user.return_value = {"Enabled": True, "UserStatus": existing}
    else:
        client.admin_get_user.side_effect = UserNotFound
        client.admin_create_user.return_value = {
            "User": {"Enabled": True, "UserStatus": "FORCE_CHANGE_PASSWORD"}
        }
    credentials = {"UserPoolId": "pool", "Username": "staging-smoke"}
    sample = "-".join(["test", "only"])
    staging.prepare_user(client, "pool", "staging-smoke", sample)
    if existing is None:
        client.admin_create_user.assert_called_once_with(
            **credentials, TemporaryPassword=sample, MessageAction="SUPPRESS"
        )
    else:
        client.admin_create_user.assert_not_called()
    if existing == "CONFIRMED":
        client.admin_set_user_password.assert_not_called()
    else:
        client.admin_set_user_password.assert_called_once_with(**credentials, Password=sample, Permanent=True)


def test_browser_smoke_runs_after_api_failure_without_aws_credentials(monkeypatch):
    monkeypatch.setenv("AWS_SESSION_TOKEN", "offline")
    monkeypatch.setattr(staging.shutil, "which", lambda name: "/test/bin/npx")
    run = Mock(side_effect=[SimpleNamespace(returncode=1), SimpleNamespace(returncode=0)])
    monkeypatch.setattr(staging.subprocess, "run", run)
    deploy = {"CommitSha": "0123", "Url": "https://staging.test", "UserPoolClientId": "client"}
    assert staging.run_smoke_tests(deploy, "sg_example", "ac-example", "smoke", "test-only") == 1
    api, browser = run.call_args_list
    assert ["-m", "live", "tests/live"] == api.args[0][3:6]
    assert api.kwargs["env"]["ONECITY_CONTEXT_ID"] == "ac-example"
    assert api.kwargs["env"]["AWS_SESSION_TOKEN"] == "offline"
    assert "tests/deployed.spec.ts" in browser.args[0]
    assert browser.kwargs["env"]["PLAYWRIGHT_BASE_URL"] == deploy["Url"]
    assert "AWS_SESSION_TOKEN" not in browser.kwargs["env"]
