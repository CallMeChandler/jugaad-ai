# Jugaad API image (FastAPI + WebSockets). Build from the repository root:
#   docker build -f infra/docker/api.Dockerfile -t jugaad-api .
# Built in CI (no Docker on the development host). The code runner is NOT part of
# this image: untrusted code execution is disabled outside local/test (ADR 0024).
FROM ghcr.io/astral-sh/uv:0.13.1 AS uv

FROM python:3.12-slim-trixie AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app/services/api
COPY services/api/pyproject.toml services/api/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY services/api/ ./
RUN uv sync --locked --no-dev

FROM python:3.12-slim-trixie
RUN groupadd --system jugaad && useradd --system --gid jugaad --home /app --no-create-home jugaad
WORKDIR /app/services/api
COPY --from=build --chown=root:root /app/services/api /app/services/api
COPY --chown=root:root fixtures /app/fixtures
ENV PATH="/app/services/api/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    JUGAAD_FIXTURES_DIR=/app/fixtures \
    JUGAAD_HOST=0.0.0.0
# Writable only where documents are stored (mount a volume here).
RUN mkdir -p /data/objects && chown jugaad:jugaad /data/objects
USER jugaad
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2).status == 200 else 1)"]
# Single worker per container: session runtimes are in-process (scale with replicas +
# session affinity; see docs/DEPLOY.md).
CMD ["uvicorn", "app.main:app_factory", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--ws-max-size", "65536", "--proxy-headers", "--no-server-header"]
