#!/usr/bin/env bash
# Local / CI end-to-end server: MOCK adapters + MOCK_FIXTURE synthetic release + static web export, one origin.
# Never used for deployed environments (Settings.validate refuses mocks outside dev/test).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PYTHON:-uv run --frozen python}"
FIXTURE="${ONECITY_E2E_FIXTURE:-/tmp/onecity-e2e}"
WEB_OUT="${WEB_OUT:-$ROOT/apps/web/out}"
PORT="${PORT:-8765}"
cd "$ROOT"
export PYTHONPATH="$ROOT/packages/contracts:$ROOT/packages/core:$ROOT/services/api:$ROOT/services/worker:$ROOT/pipelines/ingest:$ROOT/eval"
$PY -m onecity_ingest fixture --root "$FIXTURE" >/dev/null
export ONECITY_ENV=dev ONECITY_ADAPTERS=mock ONECITY_AUTH=dev ONECITY_STORE=memory
export ONECITY_RELEASES_DIR="$FIXTURE/releases" ONECITY_STATIC_DIR="$WEB_OUT"
export ONECITY_WORKGROUP_V3=onecity-v3-dev ONECITY_WORKGROUP_DUCKDB=onecity-duckdb-dev
exec $PY -m uvicorn onecity_api.main:app --host 127.0.0.1 --port "$PORT" --log-level warning
