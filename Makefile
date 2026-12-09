# OneCity SG developer / operator entrypoints (specs/12). Python via uv (pinned uv.lock), Node via npm ci.
SHELL := /bin/bash
ENV ?= staging
PY := uv run --frozen python
export PYTHONPATH := $(CURDIR)/packages/contracts:$(CURDIR)/packages/core:$(CURDIR)/services/api:$(CURDIR)/services/worker:$(CURDIR)/pipelines/ingest:$(CURDIR)/eval
OUT ?= docs/evidence/runs/$(shell date -u +%Y%m%dT%H%M%SZ)

.PHONY: help install dev test test-e2e lint preflight ingest context-setup deploy evaluate benchmark report destroy contracts

help:
	@grep -E '^[a-z-]+:' Makefile | cut -d: -f1

install:
	uv sync --frozen --all-groups
	cd apps/web && npm ci
	cd infra/cdk && npm ci

contracts:  ## regenerate TS contracts + public question list from the JSON sources of truth
	$(PY) scripts/gen_ts_contracts.py
	$(PY) -m onecity_eval.public_questions

dev:  ## local dev: MOCK adapters + MOCK_FIXTURE release, API + static UI on http://127.0.0.1:8765 (fixture banner shown)
	cd apps/web && npm run build
	bash scripts/e2e_server.sh

lint:
	uv run ruff check . && uv run ruff format --check .
	cd apps/web && npm run lint && npm run typecheck

test:  ## unit + integration (labelled mocks) + spec pack check
	$(PY) tests/validate_spec.py
	uv run pytest --cov
	cd infra/cdk && npm test

test-e2e:
	cd apps/web && npm run build && npx playwright test

preflight:  ## Phase 0: real AWS + data checks -> PREFLIGHT.md + docs/evidence/preflight.json
	$(PY) -m onecity_ingest preflight

ingest:  ## admin: requires the IngestRole (SSM LTA key, data bucket, Glue). BUCKET=<DataBucket output>
	@test -n "$(BUCKET)" || (echo "usage: make ingest BUCKET=<data bucket>"; exit 2)
	$(PY) -m onecity_ingest ingest --bucket $(BUCKET) --months 3

context-setup:  ## admin: BUCKET=... RELEASE=... ROLE=<ContextIngestionRoleArn> [ONTOLOGY=...]
	$(PY) -m onecity_ingest context-setup --bucket $(BUCKET) --release-id $(RELEASE) --ingestion-role-arn $(ROLE) $(if $(ONTOLOGY),--ontology-id $(ONTOLOGY),)

deploy:  ## normally run by .github/workflows/deploy.yml after a PR merge; manual use requires the deploy role
	cd apps/web && npm ci && npm run build
	cd infra/cdk && npm ci && npm run build && npx cdk deploy -c env=$(ENV) -c commitSha=$$(git rev-parse HEAD) \
	  -c originVerifySecret=$${ORIGIN_VERIFY_SECRET:?set ORIGIN_VERIFY_SECRET} --require-approval never --outputs-file cdk-outputs.json

evaluate:  ## evaluator role: references + factorial (cost-guarded). API=<Url> RELEASE=<id> RELEASE_DIR=<local curated copy>
	$(PY) -m onecity_eval references --release-dir $(RELEASE_DIR) --manifest $(RELEASE_DIR)/manifest.json --out $(OUT)/references
	$(PY) -m onecity_eval factorial --api $(API) --release-id $(RELEASE) --out $(OUT) --repetitions 3

benchmark:  ## admin: fixed-SQL benchmark, 10 measured pairs per workload
	$(PY) -m onecity_eval benchmark --api $(API) --release-id $(RELEASE) --out $(OUT) --repetitions 10

report:
	$(PY) -m onecity_eval report --out $(OUT)/report --manifest $(MANIFEST) --runs $(OUT)/runs.jsonl --refs $(OUT)/references --perf $(OUT)/performance-export.json --costs $(OUT)/costs.json

destroy:  ## tears down the stack; RETAINed buckets/table/user pool need owner-approved manual deletion (docs/runbooks/operations.md)
	cd infra/cdk && npm run build && npx cdk destroy -c env=$(ENV) -c originVerifySecret=teardown --force
