#!/bin/sh
set -eu

# Validate Settings early so configuration guardrail errors (e.g. wildcard CORS
# or default DATABASE_URL in production) fail immediately with a clear message
# rather than retrying database checks 15 times claiming PostgreSQL is unavailable.
# When local storage is active, also check the resolved storage directories
# (anchoring relative ./data/... paths identically to Settings) before booting.
python - <<'PY'
import os
import sys
from pathlib import Path

from myntos.core.config import get_settings

settings = get_settings()
if settings.storage_backend == "local":
    for path in (settings.local_storage_path, settings.local_working_path):
        target = Path(path)
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        if not target.is_dir() or not os.access(target, os.W_OK | os.X_OK):
            uid, gid = os.getuid(), os.getgid()
            print(
                f"myntos-entrypoint: storage directory '{target}' is not writable "
                f"by uid={uid} gid={gid}.",
                file=sys.stderr,
            )
            print(
                "myntos-entrypoint: run './scripts/init-selfhost.sh' or fix host ownership: "
                f"sudo chown -R {uid}:{gid} ./data",
                file=sys.stderr,
            )
            sys.exit(1)
PY

# Run Alembic migrations automatically before starting uvicorn unless disabled.
if [ "${MYNTOS_RUN_MIGRATIONS:-1}" != "0" ]; then
  attempt=1
  until python - <<'PY'
import asyncio
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from myntos.core.config import get_settings
from myntos.db.session import direct_migration_url, is_pooled_database_url


async def check() -> None:
    url = direct_migration_url(get_settings().database_url)
    connect_args = {"statement_cache_size": 0} if is_pooled_database_url(url) else {}
    eng = create_async_engine(url, poolclass=NullPool, connect_args=connect_args)
    try:
        async with eng.connect() as conn:
            await conn.execute(text("SELECT 1"))
    finally:
        await eng.dispose()


try:
    asyncio.run(asyncio.wait_for(check(), timeout=5.0))
except Exception as exc:
    orig = getattr(exc, "orig", None)
    kind = type(orig).__name__ if orig is not None else type(exc).__name__
    print(f"myntos-entrypoint: database check failed ({kind})", file=sys.stderr)
    sys.exit(1)
PY
  do
    if [ "$attempt" -ge 15 ]; then
      echo "myntos-entrypoint: could not reach database after ${attempt} attempts" >&2
      exit 1
    fi
    echo "myntos-entrypoint: waiting for PostgreSQL (attempt ${attempt}/15)..." >&2
    attempt=$((attempt + 1))
    sleep 2
  done

  alembic upgrade head
fi

exec "$@"
