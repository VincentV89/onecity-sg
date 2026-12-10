"""Provision the missing staging smoke-test inputs and exercise the deployed application."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import boto3
from botocore.exceptions import ClientError
from onecity_core.redaction import redact_text
from onecity_ingest.release import S3Writer

ROOT = Path(__file__).resolve().parents[1]


def latest_frozen_release(writer):
    index = json.loads(writer.get("releases/index.json") or '{"releases":[]}')
    for release_id in reversed(index["releases"]):
        if not re.fullmatch(r"[a-z0-9_-]+", release_id):
            raise RuntimeError("The staging release registry contains an invalid ID")
        raw = writer.get(f"releases/{release_id}/manifest.json")
        if raw is None:
            raise RuntimeError(f"The staging registry points to a missing manifest for {release_id}")
        manifest = json.loads(raw)
        if manifest["release_id"] != release_id:
            raise RuntimeError(f"The staging manifest ID does not match the registry entry for {release_id}")
        if manifest.get("frozen") is True and manifest.get("synthetic") is False:
            return manifest
    return None


def active_context(client, manifest):
    section = manifest.get("context", {})
    context_id = section.get("context_id")
    connection_id = section.get("connection_id")
    if not context_id:
        return None
    if not connection_id or section.get("corpus_digest") != manifest["corpus"]["digest"]:
        raise RuntimeError("The staging Context manifest is missing its connection or has a different corpus")
    try:
        current = client.get_agent_context(agentContextId=context_id)
    except client.exceptions.ResourceNotFoundException:
        return None
    if not any(item["connectionId"] == connection_id for item in current.get("connectionMappings", [])):
        raise RuntimeError("The staging Context no longer maps to the recorded Glue connection")
    connection = client.get_connection(connectionId=connection_id)
    if current.get("status") != "ACTIVE" or connection.get("status") != "ACTIVE":
        raise RuntimeError("The staging Context and its recorded connection must both be ACTIVE")
    return context_id


def run_ingest_command(deployment, *args):
    creds = boto3.client("sts").assume_role(
        RoleArn=deployment["IngestRoleArn"], RoleSessionName="onecity-staging-ingest"
    )["Credentials"]
    environ = {
        **os.environ,
        "AWS_ACCESS_KEY_ID": creds["AccessKeyId"],
        "AWS_SECRET_ACCESS_KEY": creds["SecretAccessKey"],
        "AWS_SESSION_TOKEN": creds["SessionToken"],
        "GITHUB_SHA": deployment["CommitSha"],
    }
    command, *extra = args
    # Only checked-in CLI subcommands and validated deployment identifiers are passed as arguments.
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "onecity_ingest", command, "--bucket", deployment["DataBucket"], *extra],
        cwd=ROOT,
        env=environ,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        print(redact_text(result.stderr), file=sys.stderr)
        raise RuntimeError(f"Staging {command} exited with status {result.returncode}")


def prepare_release(deployment):
    writer = S3Writer(boto3.client("s3"), deployment["DataBucket"])
    manifest = latest_frozen_release(writer)
    if manifest is None:
        print("Importing the initial frozen Singapore release", flush=True)
        run_ingest_command(deployment, "ingest")
        manifest = latest_frozen_release(writer)
        if manifest is None:
            raise RuntimeError("The ingest did not produce a genuine frozen Singapore release")

    release_id = manifest["release_id"]
    client = boto3.client("context")
    context_id = active_context(client, manifest)
    if context_id is None:
        print(f"Preparing AWS Context for {release_id}", flush=True)
        run_ingest_command(
            deployment,
            "context-setup",
            "--release-id",
            release_id,
            "--ingestion-role-arn",
            deployment["ContextIngestionRoleArn"],
        )
        raw = writer.get(f"releases/{release_id}/manifest.json")
        context_id = active_context(client, json.loads(raw)) if raw is not None else None
        if context_id is None:
            raise RuntimeError(f"AWS Context for {release_id} is not ready")
    return release_id, context_id


def prepare_user(client, pool_id, username, password):
    user = {"UserPoolId": pool_id, "Username": username}
    try:
        details = client.admin_get_user(**user)
    except client.exceptions.UserNotFoundException:
        details = client.admin_create_user(**user, TemporaryPassword=password, MessageAction="SUPPRESS")[
            "User"
        ]

    if details.get("Enabled") and details["UserStatus"] == "FORCE_CHANGE_PASSWORD":
        client.admin_set_user_password(**user, Password=password, Permanent=True)
    elif not details.get("Enabled") or details["UserStatus"] != "CONFIRMED":
        raise RuntimeError("The staging smoke-test user must be enabled and confirmed")


def run_smoke_tests(deployment, release_id, context_id, username, password):
    environment = {
        **os.environ,
        "GITHUB_SHA": deployment["CommitSha"],
        "ONECITY_LIVE": "1",
        "ONECITY_API_URL": deployment["Url"],
        "ONECITY_RELEASE_ID": release_id,
        "ONECITY_CONTEXT_ID": context_id,
        "ONECITY_COGNITO_CLIENT_ID": deployment["UserPoolClientId"],
        "ONECITY_EVIDENCE_DIR": "evidence/live",
        "ONECITY_EVAL_USER": username,
        "ONECITY_EVAL_PASSWORD": password,
    }
    # Use separate child environments so the browser never receives AWS role credentials.
    browser_environment = {key: value for key, value in os.environ.items() if not key.startswith("AWS_")}
    browser_environment.update(
        PLAYWRIGHT_BASE_URL=deployment["Url"], E2E_USER=username, E2E_PASSWORD=password
    )
    # Execute this interpreter and a fixed pytest invocation.
    api = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-m",
            "pytest",
            "-m",
            "live",
            "tests/live",
            "-o",
            "addopts=",
            "--junitxml=evidence/live-smoke.xml",
        ],
        cwd=ROOT,
        env=environment,
        check=False,
    )
    npx = shutil.which("npx")
    if npx is None:
        raise RuntimeError("Playwright requires npx on the staging runner")
    # Resolve npx from the runner PATH installed by setup-node.
    browser = subprocess.run(  # noqa: S603
        [npx, "playwright", "test", "--project=desktop", "tests/deployed.spec.ts", "tests/toggles.spec.ts"],
        cwd=ROOT / "apps/web",
        env=browser_environment,
        check=False,
    )
    blocked = any((ROOT / "evidence/live").glob("*BLOCKED*.json"))
    return api.returncode or browser.returncode or int(blocked)


def main(outputs_path):
    deployment = json.loads(Path(outputs_path).read_text())["OneCitySg-staging"]
    login = json.loads(
        boto3.client("secretsmanager").get_secret_value(SecretId=deployment["StagingSmokeSecretArn"])[
            "SecretString"
        ]
    )
    prepare_user(boto3.client("cognito-idp"), deployment["UserPoolId"], login["username"], login["password"])
    release_id, context_id = prepare_release(deployment)
    print(f"Running live smoke tests on {release_id}", flush=True)
    return run_smoke_tests(deployment, release_id, context_id, login["username"], login["password"])


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1]))
    except ClientError as exc:
        sys.exit(f"Staging setup failed in {exc.operation_name}: {exc.response['Error']['Code']}")
    except RuntimeError as exc:
        sys.exit(str(exc))
