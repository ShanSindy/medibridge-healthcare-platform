# API image (and, with the migrations target, the one-off migration task).
# NOT BUILT OR RUN: no container runtime was available when this was written (see
# docs/deployment/reference-architecture.md, section 12). Build from the repository root:
#   docker build -f deploy/api.Dockerfile --target api -t medibridge-api:local .
FROM python:3.14-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin medibridge

# --- migration task: adds Alembic; run as the migration database role ----------------------
FROM base AS migrations
COPY requirements.txt requirements-migrations.txt ./
RUN pip install -r requirements-migrations.txt
COPY . .
USER 10001
CMD ["alembic", "upgrade", "head"]

# --- API: runtime dependencies only ---------------------------------------------------------
FROM base AS api
COPY requirements.txt ./
RUN pip install -r requirements.txt
COPY . .
USER 10001
EXPOSE 8000
# Configuration and secrets are injected as environment variables at start. The image holds none.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "20"]
