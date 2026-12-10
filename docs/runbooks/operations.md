# Operations runbook (staging)

## First deployment
1. Create the GitHub environment `staging` and add its only Actions variable, `AWS_DEPLOY_ROLE_ARN`. The role must
   trust this repository's `staging` OIDC subject and be able to deploy CDK stacks in the bootstrapped AWS account.
   Before an initial data import, the existing LTA DataMall key must be readable by the IngestRole at
   `/one-city-sg/lta-key` in AWS Systems Manager Parameter Store.
2. Merge a PR into `main`. The workflow validates the exact merged commit, deploys it, and waits for
   `/config.json` to show that commit. CDK generates the CloudFront origin header and the dedicated Cognito
   smoke-user password in AWS Secrets Manager. The deploy outputs include resource identifiers.
3. The workflow assumes the CDK-managed staging smoke-test role to create or reuse the dedicated Cognito user.
   It checks the most recently registered genuine frozen release in the data bucket. It imports data only when
   no genuine frozen release exists and sets up AWS Context when that release is missing its Agent Context.
   Review any pending Context change sets as described in [Context setup](context-setup.md).
4. Each successful setup is followed by the real API and Playwright smoke tests, including on redeploys that
   reuse all resources. The workflow uploads the test and deployment evidence as `deploy-evidence-<sha>`.
   An unavailable prerequisite or a failed smoke test fails the workflow. Configure optional alarm email via
   the stack's SNS topic. For an operator-run CDK deploy, export the same `AWS_DEPLOY_ROLE_ARN` before synthesizing.

## Controls
- Rate and concurrency: 1 active run per user (429 plus Retry-After). Globally at most one run per mode worker
  (4 concurrent agent runs). 50 queries per user per day (429 with the reset time).
- Kill switch: `ONECITY_STORE=dynamodb ONECITY_TABLE=<RunsTable> python -m onecity_api.admin kill-switch on|off|status`.
- Budgets: AWS Budget alerts at 50/80/100% of USD 1000 go to the SNS alarm topic. These are alerts, not caps. The
  evaluator's cost guard halts suites when projected spend would exceed USD 800.
- Alarms: DLQ depth per worker, failed runs, throttled runs, API p95 latency and API 5xx, all to SNS.

## Rollback
Revert the PR and merge the revert. The deploy job ships the previous code as a new immutable image. ECS circuit
breakers roll back failed task sets automatically. The UI lists frozen releases from the registry.

## Teardown
`make destroy ENV=staging` removes the compute, network, queues and distribution. The data bucket, evaluator
bucket, artifacts bucket, runs table and user pool are **RETAINED** and need owner-approved manual deletion.
Also delete the Agent context and connection (`aws context delete-agent-context`, `delete-connection`) and the
release Glue databases `onecity_*`. Check that nothing is orphaned: workgroups (deleted with the stack),
contexts, buckets and log groups.
