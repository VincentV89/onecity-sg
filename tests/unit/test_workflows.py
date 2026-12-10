"""Static guarantees for CI/CD (con-ci-pr-validation, con-post-merge-deploy)."""

import re

import yaml
from conftest import ROOT

WF = ROOT / ".github" / "workflows"


def load(name):
    doc = yaml.safe_load((WF / name).read_text())
    doc["on"] = doc.pop(True, doc.get("on"))  # PyYAML parses the bare `on` key as boolean True
    return doc


def test_ci_runs_on_pull_requests_only_and_never_deploys():
    ci = load("ci.yml")
    assert set(ci["on"]) == {"pull_request", "workflow_call"}, "no push / schedule / dispatch triggers"
    assert set(ci["on"]["pull_request"]["types"]) == {"opened", "synchronize", "reopened"}
    assert ci["permissions"] == {"contents": "read"}
    text = (WF / "ci.yml").read_text()
    assert "configure-aws-credentials" not in text and "cdk deploy" not in text and "id-token" not in text
    jobs = ci["jobs"]
    assert {"python", "web", "cdk", "secret-scan", "ci-required"} <= set(jobs)
    assert set(jobs["ci-required"]["needs"]) == {"python", "web", "cdk", "secret-scan"}
    assert jobs["ci-required"]["if"] == "always()"
    for name, job in jobs.items():
        assert "timeout-minutes" in job, name
    steps = " ".join(
        str(s.get("run", "")) + str(s.get("uses", "")) for j in jobs.values() for s in j["steps"]
    )
    for needle in (
        "ruff check",
        "pytest",
        "playwright test",
        "npm run typecheck",
        "cdk synth",
        "gitleaks",
        "pip-audit",
        "npm audit",
        "validate_spec.py",
        "gen_ts_contracts.py --check",
    ):
        assert needle in steps, needle


def test_deploy_only_after_merge_into_main_with_exact_merge_commit():
    dep = load("deploy.yml")
    assert set(dep["on"]) == {"pull_request"}, "no push / workflow_dispatch trigger may deploy"
    assert dep["on"]["pull_request"]["types"] == ["closed"]
    assert dep["on"]["pull_request"]["branches"] == ["main"]
    verify = dep["jobs"]["verify"]
    assert verify["uses"] == "./.github/workflows/ci.yml"
    assert verify["with"]["ref"] == "${{ github.event.pull_request.merge_commit_sha }}"
    assert verify["permissions"] == {"contents": "read"}
    assert "github.event.pull_request.merged == true" in verify["if"]
    job = dep["jobs"]["deploy"]
    assert job["needs"] == "verify", "deploy must wait for the merged commit to pass the quality gates"
    assert "github.event.pull_request.merged == true" in job["if"]
    assert "github.event.pull_request.base.ref == 'main'" in job["if"]
    assert job["environment"] == "staging"
    checkout = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout"))
    assert checkout["with"]["ref"] == "${{ github.event.pull_request.merge_commit_sha }}"
    creds = next(s for s in job["steps"] if "configure-aws-credentials" in str(s.get("uses", "")))
    assert creds["with"]["role-to-assume"] == "${{ env.AWS_DEPLOY_ROLE_ARN }}"
    assert job["env"]["AWS_DEPLOY_ROLE_ARN"] == "${{ vars.AWS_DEPLOY_ROLE_ARN }}"
    workflow = (WF / "deploy.yml").read_text()
    assert set(re.findall(r"vars\.([A-Z_]+)", workflow)) == {"AWS_DEPLOY_ROLE_ARN"}
    assert "secrets." not in workflow
    smoke_creds = next(s for s in job["steps"] if s.get("with", {}).get("role-chaining"))
    assert smoke_creds["with"]["role-to-assume"] == "${{ steps.deployment.outputs.smoke_role_arn }}"
    assert "aws-access-key-id" not in creds["with"], "OIDC only, no static keys"
    assert dep["permissions"] == {"contents": "read"}
    assert job["permissions"]["id-token"] == "write", "OIDC token only in the deploy job"
    runs = " ".join(str(s.get("run", "")) for s in job["steps"])
    assert 'commitSha="$DEPLOY_SHA"' in runs
    assert "scripts/staging_smoke.py infra/cdk/cdk-outputs.json" in runs
    assert "GITHUB_STEP_SUMMARY" in runs
