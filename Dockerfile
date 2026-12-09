# OneCity SG API + worker image (built in CI only; the factory host has no docker). Python 3.12 pinned (ADR-0006).
FROM public.ecr.aws/docker/library/python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY packages ./packages
COPY services ./services
COPY pipelines ./pipelines
COPY eval/onecity_eval ./eval/onecity_eval
# Production dependencies only: no duckdb (MOCK Athena double) and no test tooling in the image.
RUN uv sync --frozen --no-dev --no-editable \
 && rm -rf /root/.cache
# Runtime config: modes/defaults/sources + fixed workloads. The gold file (eval/golden-questions.json) is
# deliberately NOT copied: reference SQL and assertions never reach the app or agent runtime.
COPY config ./config
COPY eval/performance-queries.json ./config/performance-queries.json
RUN useradd --uid 10001 --no-create-home app && chown -R app /app
USER app
ENV PATH="/app/.venv/bin:$PATH" ONECITY_CONFIG_DIR=/app/config PYTHONPATH=/app/packages/contracts:/app/packages/core:/app/services/api:/app/services/worker:/app/pipelines/ingest:/app/eval
EXPOSE 8000
CMD ["uvicorn", "onecity_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
