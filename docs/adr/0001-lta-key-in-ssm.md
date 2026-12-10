# ADR-0001 LTA AccountKey read from SSM Parameter Store, not Secrets Manager

## Context
specs/04 and specs/12 say the LTA DataMall key lives in Secrets Manager. The owner stored it as an SSM
parameter: `arn:aws:ssm:us-east-1:879594333699:parameter/one-city-sg/lta-key`.

## Decision
Ingest reads `/one-city-sg/lta-key` with `ssm:GetParameter WithDecryption=true`, server-side only
(`onecity_ingest.sources.read_lta_key`). Only the CDK `IngestRole` may read it. The key is never logged,
never put in a manifest or trace, and never reaches the browser or the app task roles.

## Consequences
The intent (server-side secret, least privilege, no repo or `.env` secret) is kept. Secrets Manager features
such as rotation are not used. If the parameter is a plain String rather than SecureString, `WithDecryption` is a
no-op and the owner should convert it.

## Alternatives rejected
Copying the key into Secrets Manager would make a second copy the owner did not ask for. An environment
variable on the ingest host would leak through process listings and CI logs.

## Evidence
PREFLIGHT.md PF05: the factory runtime role is denied `ssm:GetParameter`, so live ingest is BLOCKED.
`tests/unit/test_ingest_pipeline.py` shows the key never appears in the manifest.
