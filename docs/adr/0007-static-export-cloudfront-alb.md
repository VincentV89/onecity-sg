# ADR-0007 Next.js static export on S3/CloudFront; same-origin /api to ALB with origin-verify header

## Context
specs/03 allows a static-capable SPA on S3/CloudFront. `/runs/[id]` is a dynamic route, and no custom domain
or ACM certificate was provided.

## Decision
`output: "export"` with one prerendered shell (`/runs/_/`). A CloudFront Function rewrites `/runs/<id>/` to
the shell and the client reads the id from the path. `/api/*` goes to an internet-facing ALB that only accepts
the CloudFront origin-facing prefix list and returns 403 unless the CloudFront-injected `X-Origin-Verify`
header matches (no ALB origin bypass). Viewers use HTTPS through the CloudFront default certificate.

## Consequences
The CloudFront-to-ALB hop is HTTP inside the AWS network because there is no certificate for an origin
hostname. This is listed in KNOWN_LIMITATIONS. Adding a domain and ACM certificate would move the origin to
HTTPS without code changes. The CloudFront TLS policy is fixed by the default certificate. SSE works because
the API sends a keepalive every 10 s, inside the 60 s origin read timeout.

## Alternatives rejected
A Next.js server container (more cost and attack surface for no functional gain), and API Gateway HTTP API
(its 30 s integration timeout breaks SSE).

## Evidence
`infra/cdk/test/stack.test.ts` (403 default action plus header rule). The Playwright run-page deep link test.
