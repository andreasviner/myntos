#!/bin/sh
set -eu

# Run Alembic migrations automatically before starting uvicorn unless disabled.
if [ "${MYNTOS_RUN_MIGRATIONS:-1}" != "0" ]; then
  attempt=1
  until alembic upgrade head; do
    if [ "$attempt" -ge 15 ]; then
      echo "myntos-entrypoint: alembic upgrade head failed after ${attempt} attempts" >&2
      exit 1
    fi
    echo "myntos-entrypoint: waiting for PostgreSQL (attempt ${attempt}/15)..." >&2
    attempt=$((attempt + 1))
    sleep 2
  done
fi

exec "$@"
