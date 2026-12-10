# AWS Context setup for a frozen release

There is no CloudFormation type for AWS Context resources (ADR-0005), so this step is scripted and idempotent:

```bash
# Assume the IngestRole (CDK output IngestRoleArn), then:
make context-setup BUCKET=<DataBucket> RELEASE=<release_id> ROLE=<ContextIngestionRoleArn> [ONTOLOGY=<ontology id>]
```

The script performs these steps:
1. `CreateConnection` of type `GLUE_DATA_CATALOG`, scoped to the release database `onecity_<release>`,
   with `ingestionConfig.roleArn` set to the ContextIngestionRole. It waits for `ACTIVE`.
2. `CreateAgentContext` with that connection. The API **requires at least one ontology mapping**. The script uses
   `--ontology-id`, or otherwise the first ACTIVE AWS-provided ontology from `ListOntologies`. If none exists the
   step is BLOCKED; create or select a standard ontology in the console and pass its id. No custom ontology is
   invented.
3. `StartTask` `importDataDictionary` with **the same 8 Markdown corpus documents** that the baseline BM25 index uses
   (`releases/<id>/docs/*.md`, digest in the manifest). It waits for `COMPLETED`.
4. `ListChangeSets(status=PENDING)` IDs are recorded in the manifest as `pending_change_sets`.
   **Console step (curation):** open the Agent context, then Curation, and review each pending change set against
   the frozen docs. Approve or reject each one and record the approved IDs in the manifest field
   `context.approved_change_sets` (that field feeds `manifest_digest`). Automated promotion stays disabled
   while measuring. Do not curate after the evaluation freeze.
5. Smoke: `SearchAgentContext` (AUTO) and `TraverseAgentContext` (BOTH, depth 1). The real node IDs, node types
   and observed edges are written to `manifest.context.smoke`.
6. The staging workflow reads `context.context_id` from the release manifest for the live T06 test.

The MCP endpoint (`https://context-mcp.us-east-1.api.aws/mcp`) is not used. The worker calls the same two operations
through boto3 and never calls AgenticRetrieve, AgenticRetrieveStream or ExecuteSql (IAM explicit deny plus SDK guard).
