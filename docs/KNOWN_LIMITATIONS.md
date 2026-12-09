# Known limitations

## Environment blockers in this delivery (see PREFLIGHT.md)
- The factory runtime role can call Bedrock only. SSM (LTA key), Athena, Glue, S3, AWS Context, CloudFormation,
  IAM and Cost Explorer are all AccessDenied. So there is **no live ingest, no live Athena or Context run, no
  deployment and no benchmark from this session**. Every affected gate is BLOCKED in IMPLEMENTATION_STATUS.md with
  the denied action. The deploy job runs these gates after a merge if the deploy role allows it.
- No docker, cdk or gh on the factory host. Images build in GitHub Actions, and `cdk synth` ran locally from the
  npm-pinned CDK CLI.

## Data
- Singapore passenger volumes are monthly aggregates by published day bucket and hour. Exact dates, specific
  weekdays, unique people, residence, bus services or routes, and causation are unsupported (correct abstention).
- Train station areas come from MRT exit points. 29 of 213 station codes span several planning areas and stay
  unknown until reviewed (ADR-0010), which can disable Q01, Q27, Q28 and P03 under the 98% gate.
- The public-holiday calendar is unverified (`ingest_config.json`). Per-day averages are not supported until the
  owner records verified holiday dates.
- The ingest transform is a streaming Python CSV parser kept in memory per file. A bus OD month needs a host with
  about 8 GB RAM.
- Singapore data volume may be too small to show engine differences (A4). R15 synthetic or NYC tiers are designed
  as a separate labelled release namespace, but no synthetic or NYC data is generated in this delivery (BLOCKED
  behind the live benchmark).

## Platform
- The CloudFront to ALB hop is HTTP (no custom domain or ACM certificate). The ALB accepts only the CloudFront
  prefix list plus the secret origin header. The viewer TLS policy is the CloudFront default.
- Fargate tasks run in public subnets (no NAT, to save cost). Security groups allow inbound traffic only from the
  ALB.
- Opus 5.5 rejects `temperature`, so runs are not temperature-pinned. Variability is measured by repetitions
  (ADR-0012). The US cross-region inference profile may serve from us-east-2 or us-west-2.
- Client wall time includes Athena polling jitter (0.5–2 s by spec). Engine time from the service is reported
  separately and is the better engine signal for short queries.
- DuckDB cost is reported as null: the pricing basis is not verified.
- Context curation of pending change sets is a documented console step. The approved IDs are recorded in the
  manifest by hand.
- The caveat rubric is keyword-based and provisional until human review (ADR-0003).
- Replay mode is not built: recorded runs are ordinary stored runs, opened read-only via `/runs/<id>/`.
- P1 R14 (taxi, rainfall, HDB) is not implemented beyond the documented validation-gate design. It is BLOCKED
  until coverage can be probed (no data access from the factory role).
