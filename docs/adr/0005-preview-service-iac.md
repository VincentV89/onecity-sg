# ADR-0005 Preview-service IaC: DuckDB workgroup via CloudFormation, AWS Context via scripted SDK

## Context
Athena powered by DuckDB is in preview and AWS Context is newly GA. specs/12 forbids invented CloudFormation
resource types and allows documented console or CLI steps where IaC is unsupported.

## Decision
- Both workgroups are `AWS::Athena::WorkGroup`. The DuckDB one sets `EngineVersion.SelectedEngineVersion: DuckDB`,
  the documented API value (duckdb-workgroups.html). Settings the API rejects on DuckDB workgroups
  (ExecutionRole, MonitoringConfiguration, CustomerContentEncryptionConfiguration, IdentityCenter, S3 Access
  Grants) are not set. Both workgroups enforce their configuration, which also blocks per-query engine overrides.
- The pinned botocore model has no CloudFormation type for AWS Context resources, so
  `python -m onecity_ingest context-setup` runs idempotent SDK calls: CreateConnection (GLUE_DATA_CATALOG scoped
  to the release DB), CreateAgentContext (which **requires** at least one ontology mapping, so a standard
  ontology is selected or passed explicitly), StartTask importDataDictionary with the same corpus documents the
  baseline indexes, then search and traverse smoke checks. Pending change sets are recorded for human curation.
  Console steps are in docs/runbooks/context-setup.md.

## Consequences
If CloudFormation rejects the DuckDB engine value in this account, the fallback is an `AwsCustomResource` that
calls `Athena:CreateWorkGroup` with the same parameters. It is not needed unless the deploy proves it.

## Alternatives rejected
Invented `AWS::Context::*` types (forbidden), and console-only setup (not reproducible).

## Evidence
`infra/cdk/test/stack.test.ts` checks that only `AWS::*`/`Custom::*` types are present and that the workgroup
engine values are correct. `tests/unit/test_aws_edges.py::test_context_setup_scripted_sdk_flow` was validated
against the real botocore model, which is how the ontology requirement was found.
