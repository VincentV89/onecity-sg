# ADR-0004 Post-merge deploy to a single staging environment with the existing OIDC deploy role

## Context
specs/12 describes dev/staging/prod. The owner chose staging only, with deploys only after a PR is merged into
main, using the existing role `arn:aws:iam::879594333699:role/strikezone-github-deploy`.

## Decision
`.github/workflows/deploy.yml` triggers on `pull_request: closed` for `main`, runs only when `merged == true`,
checks out `merge_commit_sha`, checks that HEAD equals that SHA, and assumes the role through GitHub OIDC (no
static keys). It deploys with `-c commitSha=<sha>` and waits until `/config.json` serves that SHA. Then it runs
the live smoke tests and the Playwright test against the URL. CI (`ci.yml`) has no AWS credentials. There is no
`push` trigger.

## Consequences
The factory never modifies the deploy role. If its trust policy does not allow this repository or the
`staging` environment, or it lacks CDK bootstrap permissions, the deploy is BLOCKED and the owner must amend
the role. `ORIGIN_VERIFY_SECRET` must be set as a repository secret.

## Alternatives rejected
Deploy on push to main (also fires on direct pushes), and workflow_dispatch (could deploy unmerged commits).

## Evidence
`tests/unit/test_workflows.py`. PREFLIGHT.md PF13: the factory cannot read the role (`iam:GetRole` denied), so its
trust policy is unverified.
