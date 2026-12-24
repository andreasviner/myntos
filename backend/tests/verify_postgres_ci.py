"""PostgreSQL-only CI verification for migrations, locks, JSONB, and Numeric scale.

Invoked by both ``.github/workflows/ci.yml`` (``backend-postgres`` job) and local
``check_pre_push.sh`` so both run the exact same ruff-linted, mypy-checked code
instead of a drifting inline YAML snippet.

Safety guard: refuses to run unless ``ENVIRONMENT=test`` and ``DATABASE_URL``
targets a local PostgreSQL host or a database whose name ends with ``_test``,
so it can never write seed rows to a production database.
"""

from __future__ import annotations

import asyncio
import os
from datetime import date
from decimal import Decimal
from urllib.parse import urlparse

import sqlalchemy as sa
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from myntos.core.config import get_settings
from myntos.db.session import dispose_engine, get_engine
from myntos.domain.faktura.models import DocumentSeries
from myntos.domain.faktura.service.numbering import _next_document_number
from myntos.domain.identity.models import Organization
from myntos.domain.ledger.models import Company
from myntos.main import _acquire_background_leader_lock, _BackgroundLeaderLock

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "postgres", "db"})


def _assert_safe_test_postgres() -> None:
    env = os.environ.get("ENVIRONMENT", "").strip().lower()
    assert env == "test", f"Refusing to run PG CI check with ENVIRONMENT={env!r} (expected 'test')"
    url = get_settings().database_url
    assert url.startswith("postgresql"), (
        f"Expected postgresql DATABASE_URL, got {url.split(':')[0]!r}"
    )
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    db_name = parsed.path.lstrip("/")
    assert host in _LOCAL_HOSTS or db_name.endswith("_test"), (
        f"Refusing to seed CI test data on non-local/non-test PostgreSQL target "
        f"(host={host!r}, db={db_name!r})"
    )


async def main() -> None:
    _assert_safe_test_postgres()
    engine = get_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    locks_to_close: list[_BackgroundLeaderLock] = []

    try:
        # 1. Verify PostgreSQL session advisory lock mutual exclusion on a dedicated
        # AUTOCOMMIT connection (no idle-in-transaction, genuine cross-session release).
        # Note: SQLAlchemy 2's client-side `conn.in_transaction()` returns True after
        # any query due to logical `_autobegin()`, even in AUTOCOMMIT mode; verify both
        # the SQLAlchemy AUTOCOMMIT execution option and PostgreSQL's real session state
        # in `pg_stat_activity` (`'idle'`, never `'idle in transaction'`).
        ok1, lock1 = await _acquire_background_leader_lock(use_real_engine=True)
        assert ok1 and lock1 is not None, "First worker should acquire PG advisory lock"
        locks_to_close.append(lock1)

        sync_conn = lock1.connection.sync_connection
        assert sync_conn is not None, "Expected active sync_connection on advisory lock"
        iso_opt = sync_conn.get_execution_options().get("isolation_level")
        assert iso_opt == "AUTOCOMMIT", (
            f"Advisory lock connection must configure AUTOCOMMIT, got {iso_opt!r}"
        )
        pid1 = await lock1.connection.scalar(text("SELECT pg_backend_pid()"))
        assert isinstance(pid1, int), f"Expected integer pg_backend_pid, got {pid1!r}"
        async with factory() as db:
            state1 = await db.scalar(
                text("SELECT state FROM pg_stat_activity WHERE pid = :pid"),
                {"pid": pid1},
            )
            assert state1 == "idle", f"Expected idle autocommit session, got {state1!r}"

        ok2, lock2 = await _acquire_background_leader_lock(use_real_engine=True)
        if lock2 is not None:
            locks_to_close.append(lock2)
        assert not ok2 and lock2 is None, "Second worker must not acquire PG advisory lock"

        await lock1.close()
        locks_to_close.remove(lock1)

        ok3, lock3 = await _acquire_background_leader_lock(use_real_engine=True)
        assert ok3 and lock3 is not None, "Lock should be re-acquirable after leader disconnect"
        locks_to_close.append(lock3)
        pid3 = await lock3.connection.scalar(text("SELECT pg_backend_pid()"))
        assert pid3 != pid1, f"Expected fresh session after NullPool close, got same pid {pid1}"
        await lock3.close()
        locks_to_close.remove(lock3)

        # 2. Seed an organization, company, and initial DocumentSeries row.
        async with factory() as db:
            org = Organization(slug="ci-pg-lock-org", name="CI PG Lock Org")
            db.add(org)
            await db.flush()
            company = Company(organization_id=org.id, orgnr="910000012", name="CI PG Lock AS")
            db.add(company)
            await db.flush()
            first_num = await _next_document_number(db, company, issue_date=date(2026, 6, 1))
            assert first_num == "2026-0001", f"Unexpected first number: {first_num}"
            company_id = company.id
            await db.commit()

        # 3. Verify real PostgreSQL SELECT ... FOR UPDATE serializes concurrent numbering.
        tx1_locked = asyncio.Event()
        tx2_started = asyncio.Event()
        events: list[str] = []

        async def worker_one() -> str:
            async with factory() as db1:
                c1 = await db1.get(Company, company_id)
                assert c1 is not None
                num = await _next_document_number(db1, c1, issue_date=date(2026, 6, 2))
                events.append("tx1_locked")
                tx1_locked.set()
                await tx2_started.wait()
                await asyncio.sleep(0.15)
                events.append("tx1_committing")
                await db1.commit()
                return num

        async def worker_two() -> str:
            await tx1_locked.wait()
            async with factory() as db2:
                c2 = await db2.get(Company, company_id)
                assert c2 is not None
                tx2_started.set()
                num = await _next_document_number(db2, c2, issue_date=date(2026, 6, 2))
                events.append("tx2_acquired")
                await db2.commit()
                return num

        n1, n2 = await asyncio.gather(worker_one(), worker_two())
        assert sorted([n1, n2]) == ["2026-0002", "2026-0003"], f"Race produced {(n1, n2)}"
        assert events.index("tx1_committing") < events.index("tx2_acquired"), (
            f"Expected FOR UPDATE to block tx2 until tx1 committed; got {events}"
        )

        # 4. Verify PostgreSQL-specific JSONB columns and fixed-scale Numeric behavior.
        async with factory() as db:
            jsonb_type = await db.scalar(
                text(
                    "SELECT data_type FROM information_schema.columns "
                    "WHERE table_schema = current_schema() "
                    "AND table_name = 'skattemelding_filing' AND column_name = 'answers'"
                )
            )
            assert jsonb_type == "jsonb", f"Expected jsonb column, got {jsonb_type!r}"
            series_count = await db.scalar(
                select(sa.func.count())
                .select_from(DocumentSeries)
                .where(DocumentSeries.company_id == company_id)
            )
            assert series_count == 1
            dec_val = await db.scalar(text("SELECT CAST('10.50' AS NUMERIC(38, 2))"))
            assert dec_val == Decimal("10.50")

        print("PostgreSQL verification passed: advisory lock, FOR UPDATE, JSONB, Numeric OK.")
    finally:
        for lock in list(locks_to_close):
            await lock.close()
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
