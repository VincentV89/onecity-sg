# Operations runbook (staging)

## First deployment
1. Owner prerequisites: the role `strikezone-github-deploy` must trust GitHub OIDC for this repository
   (`repo:<org>/<repo>:environment:staging`) and have CDK bootstrap and deploy permissions. The account must be
   bootstrapped (`cdk bootstrap aws://879594333699/us-east-1`). Create the GitHub environment `staging` with these
   settings: secrets `ORIGIN_VERIFY_SECRET` (random 32+ chars), `E2E_USER` and `E2E_PASSWORD`; variables
   `ONECITY_RELEASE_ID`, `ONECITY_CONTEXT_ID` and optional `ALARM_EMAIL`.
2. Merge a PR into `main`. `deploy-staging` deploys `merge_commit_sha`, records `deployment-outputs.json`, waits for
   `/config.json` to report that SHA, then runs the live smoke tests and the Playwright test against the URL. Evidence
   is uploaded as the `deploy-evidence-<sha>` artifact.
3. Users (self sign-up is disabled):
   `aws cognito-idp admin-create-user --user-pool-id <UserPoolId> --username presenter --message-action SUPPRESS`,
   then `aws cognito-idp admin-set-user-password --user-pool-id <UserPoolId> --username presenter --password '<out-of-band>' --permanent`.
   Repeat for `evaluator` (add it to group `admin`) and two test users for the ownership tests. Never commit credentials.
4. Data: run `make preflight`, then `make ingest BUCKET=<DataBucket>` as the IngestRole, then `make context-setup ...`.
   Set `ONECITY_RELEASE_ID` and re-run the deploy job (or merge any PR) so the live gates run against the release.

## Controls
- Rate and concurrency: 1 active run per user (429 plus Retry-After). Globally at most one run per mode worker
  (4 concurrent agent runs). 50 queries per user per day (429 with the reset time).
- Kill switch: `ONECITY_STORE=dynamodb ONECITY_TABLE=<RunsTable> python -m onecity_api.admin kill-switch on|off|status`.
- Budgets: AWS Budget alerts at 50/80/100% of USD 1000 go to the SNS alarm topic. These are alerts, not caps. The
  evaluator's cost guard halts suites when projected spend would exceed USD 800.
- Alarms: DLQ depth per worker, failed runs, throttled runs, API p95 latency and API 5xx, all to SNS.

## Rollback
Revert the PR and merge the revert. The deploy job ships the previous code as a new immutable image. ECS circuit
breakers roll back failed task sets automatically. Frozen releases are never mutated: switching releases means
changing `ONECITY_RELEASE_ID`, and the UI release selector only lists frozen releases.

## Teardown
`make destroy ENV=staging` removes the compute, network, queues and distribution. The data bucket, evaluator
bucket, artifacts bucket, runs table and user pool are **RETAINED** and need owner-approved manual deletion.
Also delete the Agent context and connection (`aws context delete-agent-context`, `delete-connection`) and the
release Glue databases `onecity_*`. Check that nothing is orphaned: workgroups (deleted with the stack),
contexts, buckets and log groups.
