# API image (target "api") and the one-off migration task (target "migrations").
# NOT BUILT OR RUN on the development machine: no container runtime is installed there (see
# docs/deployment/local-deployment.md). Build from the repository root:
#   docker build -f deploy/api.Dockerfile --target api -t medibridge-api:local .
FROM python:3.14-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin medibridge

# --- migrations: adds Alembic; run as the migration database role --------------------------
FROM base AS migrations
COPY requirements.txt requirements-migrations.txt ./
RUN pip install -r requirements-migrations.txt
COPY . .
USER 10001
ENTRYPOINT ["sh", "/app/deploy/entrypoint.sh"]
CMD ["alembic", "-x", "expected_database=medibridge", "upgrade", "head"]

# --- api: runtime dependencies only ---------------------------------------------------------
FROM base AS api
COPY requirements.txt ./
RUN pip install -r requirements.txt
COPY . .
USER 10001
EXPOSE 8000
ENTRYPOINT ["sh", "/app/deploy/entrypoint.sh"]
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "20"]
