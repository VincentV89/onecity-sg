# ADR-0004 Post-merge deploy to a single staging environment with the existing OIDC deploy role

## Context
specs/12 describes dev/staging/prod. The owner chose staging only, with deploys only after a PR is merged into
main, using the IAM role selected by `AWS_DEPLOY_ROLE_ARN` in the GitHub staging environment.

## Decision
`.github/workflows/deploy.yml` triggers on `pull_request: closed` for `main`, runs only when `merged == true`,
checks out `merge_commit_sha`, checks that HEAD equals that SHA, and assumes the role through GitHub OIDC (no
static keys). It deploys with `-c commitSha=<sha>` and waits until `/config.json` serves that SHA. The workflow then assumes the
stack-managed smoke role, prepares missing staging inputs, and runs the live API and Playwright tests. CI (`ci.yml`) has no AWS credentials. There is no
`push` trigger.

## Consequences
The factory never modifies the deploy role. If its trust policy does not allow this repository or the
`staging` environment, or it lacks CDK bootstrap permissions, the deploy is BLOCKED and the owner must amend
the role. AWS Secrets Manager stores the origin verification header and staging login. The frozen release
registry supplies the release and Context IDs. The first import requires the existing LTA key in Parameter Store.

## Alternatives rejected
Deploy on push to main (also fires on direct pushes), and workflow_dispatch (could deploy unmerged commits).

## Evidence
`tests/unit/test_workflows.py`, `tests/unit/test_staging_smoke.py` and `infra/cdk/test/stack.test.ts`. A successful
OIDC assumption in the deploy job is required to verify trust for the selected role.
