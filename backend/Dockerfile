# Myntos backend (public core, standalone without optional plugins).
# Build context is the repository root (`.`) so `backend/` and `docs/agents/`
# keep the exact relative layout expected by `REPO_ROOT`.

FROM ghcr.io/astral-sh/uv:0.9-python3.12-bookworm-slim@sha256:e5b65587bce7de595f299855d7385fe7fca39b8a74baa261ba1b7147afa78e58 AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1

WORKDIR /app/backend

COPY backend/pyproject.toml backend/uv.lock backend/README.md ./
RUN uv sync --frozen --no-install-project

COPY backend/src ./src
COPY backend/migrations ./migrations
COPY backend/alembic.ini ./alembic.ini
RUN uv sync --frozen

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/backend/.venv/bin:$PATH" \
    # Override in .env or compose when port 8000 is reachable from untrusted RFC 1918 peers.
    FORWARDED_ALLOW_IPS="127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7"

ARG MYNTOS_UID=1000
ARG MYNTOS_GID=1000

RUN groupadd --gid "${MYNTOS_GID}" myntos \
    && useradd --uid "${MYNTOS_UID}" --gid "${MYNTOS_GID}" --home-dir /app --shell /usr/sbin/nologin --no-create-home myntos

WORKDIR /app/backend

COPY --from=builder /app/backend/.venv /app/backend/.venv
COPY backend/src /app/backend/src
COPY backend/migrations /app/backend/migrations
COPY backend/alembic.ini /app/backend/alembic.ini
COPY backend/docker-entrypoint.sh /usr/local/bin/myntos-entrypoint
COPY docs/agents /app/docs/agents

# Keep application code, virtualenv, migrations, and docs owned by root
# (read-only for the runtime user) and grant write ownership only to /app/data.
RUN chmod 0755 /usr/local/bin/myntos-entrypoint \
    && mkdir -p /app/data/bilag /app/data/working /app/secrets \
    && chown -R myntos:myntos /app/data

USER myntos

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import sys, urllib.request; r = urllib.request.build_opener(urllib.request.ProxyHandler({})).open('http://127.0.0.1:8000/api/v1/health', timeout=3); sys.exit(0 if r.status == 200 else 1)"

ENTRYPOINT ["/usr/local/bin/myntos-entrypoint"]
CMD ["uvicorn", "myntos.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
