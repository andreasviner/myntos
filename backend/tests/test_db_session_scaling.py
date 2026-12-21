"""Tests for DB pooling / PgBouncer detection, pool release before I/O, and multi-worker sweeps."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DisconnectionError, InterfaceError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool

from myntos import main as main_module
from myntos.core.config import get_settings
from myntos.db import session as db_session_module
from myntos.db.session import (
    POOL_MAX_OVERFLOW,
    POOL_RECYCLE_SECONDS,
    POOL_SIZE,
    POOL_TIMEOUT_SECONDS,
    _reject_closed_driver_connection,
    database_engine_kwargs,
    direct_migration_url,
    dispose_engine,
    get_engine,
    install_closed_connection_guard,
    is_pooled_database_url,
    release_db_before_io,
    retry_first_read_on_disconnect,
)
from myntos.domain.peppol import service as peppol_service
from myntos.integrations import ademico, peppol_sync


def test_is_pooled_database_url_detects_neon_pooler_and_env_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DB_DISABLE_STATEMENT_CACHE", raising=False)
    assert is_pooled_database_url(
        "postgresql+asyncpg://u:p@ep-still-mud-123-pooler.c-5.eu-central-1.aws.neon.tech/neondb"
    )
    assert is_pooled_database_url("postgresql+asyncpg://u:p@db-pooler/neondb")
    assert not is_pooled_database_url(
        "postgresql+asyncpg://u:p@ep-still-mud-123.c-5.eu-central-1.aws.neon.tech/neondb"
    )
    assert not is_pooled_database_url("sqlite+aiosqlite:///./test.db")

    monkeypatch.setenv("DB_DISABLE_STATEMENT_CACHE", "true")
    assert is_pooled_database_url("postgresql+asyncpg://u:p@127.0.0.1:5432/app")


def test_direct_migration_url_strips_neon_pooler_only() -> None:
    pooled_neon = "postgresql+asyncpg://u:p@ep-still-mud-123-pooler.c-5.eu-central-1.aws.neon.tech/neondb?ssl=require"
    assert direct_migration_url(pooled_neon) == (
        "postgresql+asyncpg://u:p@ep-still-mud-123.c-5.eu-central-1.aws.neon.tech/neondb?ssl=require"
    )
    direct_neon = "postgresql+asyncpg://u:p@ep-still-mud-123.c-5.eu-central-1.aws.neon.tech/neondb?ssl=require"
    assert direct_migration_url(direct_neon) == direct_neon
    other_pooler = "postgresql+asyncpg://u:p@pg-pooler.internal:6432/app"
    assert direct_migration_url(other_pooler) == other_pooler


def test_database_engine_kwargs_disables_statement_cache_only_for_pooled_pg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DB_DISABLE_STATEMENT_CACHE", raising=False)
    monkeypatch.delenv("DB_POOL_SIZE", raising=False)
    monkeypatch.delenv("DB_POOL_MAX_OVERFLOW", raising=False)
    monkeypatch.delenv("DB_POOL_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("DB_POOL_RECYCLE_SECONDS", raising=False)

    direct = database_engine_kwargs("postgresql+asyncpg://u:p@db.internal:5432/app")
    assert direct == {
        "pool_recycle": POOL_RECYCLE_SECONDS,
        "pool_size": POOL_SIZE,
        "max_overflow": POOL_MAX_OVERFLOW,
        "pool_timeout": POOL_TIMEOUT_SECONDS,
    }

    pooled = database_engine_kwargs(
        "postgresql+asyncpg://u:p@ep-abc-pooler.eu-central-1.aws.neon.tech/neondb"
    )
    assert pooled["connect_args"] == {"statement_cache_size": 0}

    sqlite_kwargs = database_engine_kwargs("sqlite+aiosqlite:///./local.db")
    assert sqlite_kwargs == {"pool_recycle": POOL_RECYCLE_SECONDS}

    monkeypatch.setenv("DB_POOL_SIZE", "16")
    monkeypatch.setenv("DB_POOL_MAX_OVERFLOW", "32")
    tuned = database_engine_kwargs("postgresql+asyncpg://u:p@db.internal:5432/app")
    assert tuned["pool_size"] == 16
    assert tuned["max_overflow"] == 32


@pytest.mark.asyncio
async def test_release_db_before_io_ends_read_only_transaction_and_keeps_dirty_writes(
    tmp_path: Path,
) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'pool.db'}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as db:
            await db.execute(text("SELECT 1"))
            assert db.in_transaction()
            await release_db_before_io(db)
            assert not db.in_transaction()
            # Re-using the session afterwards starts a fresh transaction cleanly.
            val = await db.scalar(text("SELECT 42"))
            assert val == 42
            assert db.in_transaction()

        # Pending dirty ORM state is NOT prematurely committed unless commit_dirty=True.
        fake_db = MagicMock(spec=AsyncSession)
        fake_db.in_transaction.return_value = True
        fake_db.new = {object()}
        fake_db.dirty = set()
        fake_db.deleted = set()
        fake_db.commit = AsyncMock()
        await release_db_before_io(fake_db)
        fake_db.commit.assert_not_awaited()

        await release_db_before_io(fake_db, commit_dirty=True)
        fake_db.commit.assert_awaited_once()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_background_tasks_mode_respects_env_and_never_disables_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MYNTOS_BACKGROUND_TASKS", "false")
    run_sweeps, lock_conn = await main_module._acquire_background_leader_lock(use_real_engine=True)
    assert run_sweeps is False
    assert lock_conn is None

    monkeypatch.setenv("MYNTOS_BACKGROUND_TASKS", "always")
    run_sweeps, lock_conn = await main_module._acquire_background_leader_lock(use_real_engine=True)
    assert run_sweeps is True
    assert lock_conn is None


@pytest.mark.asyncio
async def test_purge_daily_runs_digdir_key_expiry_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checked = 0

    def _fake_warn(_settings: object) -> list[object]:
        nonlocal checked
        checked += 1
        return []

    sleep_calls = 0

    async def _stop_after_one_pass(_seconds: float) -> None:
        nonlocal sleep_calls
        sleep_calls += 1
        if sleep_calls >= 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(main_module, "warn_expiring_digdir_keys", _fake_warn)
    monkeypatch.setattr(asyncio, "sleep", _stop_after_one_pass)

    # Dummy session factory that fails fast inside each sub-block's try/except
    # so only the Digdir check path is exercised cleanly.
    def _failing_sessions() -> object:
        raise RuntimeError("unused in test")

    with pytest.raises(asyncio.CancelledError):
        await main_module._purge_daily(
            _failing_sessions,  # type: ignore[arg-type]
            lambda: None,  # type: ignore[arg-type,return-value]
            lambda: None,  # type: ignore[arg-type,return-value]
            plugin_ctx=None,
        )
    assert checked == 1


class _FakeDriverConn:
    def __init__(self, *, closed: bool) -> None:
        self._closed = closed

    def is_closed(self) -> bool:
        return self._closed


class _FakeAdaptedConn:
    def __init__(self, *, closed: bool) -> None:
        self.driver_connection = _FakeDriverConn(closed=closed)


def test_reject_closed_driver_connection_checks_driver_liveness() -> None:
    """Closed async drivers trigger DisconnectionError; open or non-asyncpg drivers pass."""
    _reject_closed_driver_connection(_FakeAdaptedConn(closed=False), None, None)
    _reject_closed_driver_connection(object(), None, None)
    with pytest.raises(DisconnectionError):
        _reject_closed_driver_connection(_FakeAdaptedConn(closed=True), None, None)


@pytest.mark.asyncio
async def test_closed_connection_guard_transparently_replaces_dead_pooled_connection(
    tmp_path: Path,
) -> None:
    """When a pooled async driver flips to is_closed(), checkout reconnects transparently."""
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'guard.db'}",
        poolclass=AsyncAdaptedQueuePool,
        pool_size=1,
        max_overflow=0,
    )
    install_closed_connection_guard(engine)
    # Installing twice stays idempotent (single listener registered).
    install_closed_connection_guard(engine)

    connects = 0
    first_raw_conn: object | None = None

    @event.listens_for(engine.sync_engine, "connect")
    def _track_connect(dbapi_conn: object, _rec: object) -> None:
        nonlocal connects, first_raw_conn
        connects += 1
        if first_raw_conn is None:
            first_raw_conn = dbapi_conn

    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        # First checkout opens connection #1 and returns it healthy to the pool.
        async with factory() as db:
            assert await db.scalar(text("SELECT 1")) == 1
        assert connects == 1

        # Healthy reuse does not reconnect (zero network overhead).
        async with factory() as db:
            assert await db.scalar(text("SELECT 2")) == 2
        assert connects == 1

        # Simulate asyncpg receiving TCP FIN while connection #1 sits idle in the pool:
        # its driver_connection.is_closed() flips to True in memory.
        assert first_raw_conn is not None
        driver_conn = getattr(first_raw_conn, "driver_connection", None)
        assert driver_conn is not None
        driver_conn.is_closed = lambda: True

        # Next checkout must reject connection #1 and open connection #2 transparently.
        async with factory() as db:
            assert await db.scalar(text("SELECT 3")) == 3
        assert connects == 2
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_get_engine_installs_closed_connection_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The production engine factory always attaches the zero-RTT checkout guard."""
    await dispose_engine()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'prod_guard.db'}")
    get_settings.cache_clear()
    try:
        engine = get_engine()
        assert event.contains(engine.sync_engine, "checkout", _reject_closed_driver_connection)
        assert db_session_module._engine is engine
    finally:
        await dispose_engine()
        get_settings.cache_clear()


class _StubRetryDb:
    def __init__(self, *, in_tx: bool) -> None:
        self._in_tx = in_tx
        self.rollback_calls = 0

    def in_transaction(self) -> bool:
        return self._in_tx

    async def rollback(self) -> None:
        self.rollback_calls += 1
        self._in_tx = False


@pytest.mark.asyncio
async def test_retry_first_read_on_disconnect_retries_stale_interface_error_once() -> None:
    """Half-open or closed first read retries once after rollback; outages still raise."""
    closed_err = InterfaceError(
        "SELECT 1",
        {},
        RuntimeError("connection is closed"),
        connection_invalidated=True,
    )
    attempts = 0

    async def _recover_on_second() -> bool:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise closed_err
        return True

    db = _StubRetryDb(in_tx=False)
    assert await retry_first_read_on_disconnect(cast(AsyncSession, db), _recover_on_second) is True
    assert attempts == 2
    assert db.rollback_calls == 1

    # Persistent outage propagates on the second failure (never swallowed).
    db_down = _StubRetryDb(in_tx=False)
    down_attempts = 0

    async def _always_closed() -> bool:
        nonlocal down_attempts
        down_attempts += 1
        raise closed_err

    with pytest.raises(InterfaceError):
        await retry_first_read_on_disconnect(cast(AsyncSession, db_down), _always_closed)
    assert down_attempts == 2
    assert db_down.rollback_calls == 1

    # Existing transaction is never rolled back; non-disconnect errors never retried.
    in_tx_db = _StubRetryDb(in_tx=True)
    with pytest.raises(InterfaceError):
        await retry_first_read_on_disconnect(cast(AsyncSession, in_tx_db), _always_closed)
    assert in_tx_db.rollback_calls == 0

    non_disconnect = InterfaceError(
        "SELECT 1",
        {},
        RuntimeError("syntax error"),
        connection_invalidated=False,
    )

    async def _raise_non_disconnect() -> bool:
        raise non_disconnect

    other_db = _StubRetryDb(in_tx=False)
    with pytest.raises(InterfaceError):
        await retry_first_read_on_disconnect(cast(AsyncSession, other_db), _raise_non_disconnect)
    assert other_db.rollback_calls == 0


@pytest.mark.asyncio
async def test_peppol_sweep_received_recovers_from_stale_connection_and_logs_persistent_errors(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Peppol sweep retries a stale first read once and still logs ERROR on real DB outages."""
    record = ademico.DocumentRecord(
        transmission_id="tx-stale-1",
        direction="RECEIVING",
        document_type="INVOICE",
        document_status="RECEIVED",
        sender="0192:987654321",
        receiver="0192:123456789",
        sbdh_transmission_id="sbdh-1",
        created_at=None,
    )

    async def _list_docs(
        *, direction: str, since: object, page: int, page_size: int
    ) -> tuple[list[ademico.DocumentRecord], int]:
        return [record], 1

    monkeypatch.setattr(ademico, "list_documents", _list_docs)

    closed_err = InterfaceError(
        "SELECT peppol_incoming_document.id",
        {},
        RuntimeError("connection is closed"),
        connection_invalidated=True,
    )

    @asynccontextmanager
    async def _fake_sessions() -> AsyncIterator[_StubRetryDb]:
        yield _StubRetryDb(in_tx=False)

    # 1. Transient stale pooled connection on the first read recovers cleanly with zero ERROR logs.
    calls = 0

    async def _incoming_exists_flaky(_db: AsyncSession, *, transmission_id: str) -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise closed_err
        return True

    monkeypatch.setattr(peppol_service, "incoming_exists", _incoming_exists_flaky)
    tally_ok = peppol_sync._Tally()
    with caplog.at_level(logging.ERROR, logger="myntos.integrations.peppol_sync"):
        await peppol_sync._sweep_received(
            cast(async_sessionmaker[AsyncSession], _fake_sessions), tally_ok
        )
    assert calls == 2
    assert tally_ok.skipped == 0
    assert not caplog.records

    # 2. Persistent DB failure still surfaces at ERROR and counts as skipped.
    async def _incoming_exists_down(_db: AsyncSession, *, transmission_id: str) -> bool:
        raise closed_err

    monkeypatch.setattr(peppol_service, "incoming_exists", _incoming_exists_down)
    tally_fail = peppol_sync._Tally()
    with caplog.at_level(logging.ERROR, logger="myntos.integrations.peppol_sync"):
        await peppol_sync._sweep_received(
            cast(async_sessionmaker[AsyncSession], _fake_sessions), tally_fail
        )
    assert tally_fail.skipped == 1
    assert any(
        rec.levelno == logging.ERROR and "Unexpected error while sweeping received" in rec.message
        for rec in caplog.records
    )
