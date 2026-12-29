"""Async engine and session management.

The engine is created lazily so importing the application never opens a
database connection (tests and tooling stay DB-free until needed).

Every setting below is about one fact: the database is not on this machine. It
is Neon in eu-central-1 and the round trip is roughly 33 ms, so a request costs
however many times it talks to Frankfurt, and that is the number worth keeping
down, not the SQL.
"""

import asyncio
import os
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import event
from sqlalchemy.exc import DBAPIError, DisconnectionError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import ORMExecuteState, Session, SessionTransaction, UOWTransaction
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.sql.selectable import TextualSelect

from myntos.core.config import get_settings

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


# Under Neon's own idle timeout, so a connection is retired by age before the
# far end can close it underneath us. Five minutes is when Neon suspends an idle
# compute; four gives the check somewhere to stand.
POOL_RECYCLE_SECONDS = 240
POOL_SIZE = 10
POOL_MAX_OVERFLOW = 20
POOL_TIMEOUT_SECONDS = 30

_TRUE_ENV_VALUES = frozenset({"1", "true", "yes", "on"})


def _positive_int_setting(name: str, setting_value: int, default: int) -> int:
    raw = os.environ.get(name)
    if raw is not None and raw.strip():
        try:
            parsed = int(raw.strip())
        except ValueError:
            return default
        return parsed if parsed > 0 else default
    return setting_value if setting_value > 0 else default


def is_pooled_database_url(url: str) -> bool:
    """Whether ``url`` targets a transaction-mode connection pooler (e.g. Neon ``-pooler``).

    PgBouncer in transaction pooling mode breaks ``asyncpg``'s client-side
    prepared-statement cache across pooled backend connections unless
    ``statement_cache_size=0`` is passed in ``connect_args``. Detecting Neon's
    ``-pooler`` hostname (or explicit ``DB_DISABLE_STATEMENT_CACHE=true`` in
    either the process environment or ``.env``) lets deployments switch to
    pooled endpoints without code changes or runtime
    ``DuplicatePreparedStatementError`` failures.
    """
    cleaned = url.strip()
    if cleaned.lower().startswith("sqlite"):
        return False
    raw_env = os.environ.get("DB_DISABLE_STATEMENT_CACHE")
    if raw_env is not None and raw_env.strip():
        if raw_env.strip().lower() in _TRUE_ENV_VALUES:
            return True
    elif get_settings().db_disable_statement_cache:
        return True
    parsed = urlsplit(cleaned)
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    return "-pooler." in host or host.endswith("-pooler")


def direct_migration_url(url: str) -> str:
    """Return a direct (non-PgBouncer) URL for Alembic DDL migrations when on Neon.

    Neon recommends running DDL migrations against the direct compute hostname
    rather than the transaction-mode ``-pooler`` PgBouncer endpoint. Replacing
    only the ``-pooler.`` suffix inside a ``.neon.tech`` host lets production
    keep one pooled ``DATABASE_URL`` in ``.env`` while Alembic still executes
    transactional DDL safely. Non-Neon URLs are returned unchanged.
    """
    raw = url.strip()
    parsed = urlsplit(raw)
    host = parsed.hostname or ""
    lower_host = host.lower()
    if "-pooler." not in lower_host or not lower_host.endswith(".neon.tech"):
        return raw
    userinfo, sep, hostport = parsed.netloc.rpartition("@")
    idx = hostport.lower().index("-pooler.")
    direct_hostport = hostport[:idx] + hostport[idx + len("-pooler") :]
    direct_netloc = f"{userinfo}{sep}{direct_hostport}"
    return urlunsplit((parsed.scheme, direct_netloc, parsed.path, parsed.query, parsed.fragment))


def database_engine_kwargs(url: str) -> dict[str, object]:
    """Build ``create_async_engine`` keyword arguments for ``url``."""
    settings = get_settings()
    kwargs: dict[str, object] = {
        "pool_recycle": _positive_int_setting(
            "DB_POOL_RECYCLE_SECONDS",
            settings.db_pool_recycle_seconds,
            POOL_RECYCLE_SECONDS,
        ),
    }
    if not url.strip().lower().startswith("sqlite"):
        kwargs.update(
            pool_size=_positive_int_setting("DB_POOL_SIZE", settings.db_pool_size, POOL_SIZE),
            max_overflow=_positive_int_setting(
                "DB_POOL_MAX_OVERFLOW",
                settings.db_pool_max_overflow,
                POOL_MAX_OVERFLOW,
            ),
            pool_timeout=_positive_int_setting(
                "DB_POOL_TIMEOUT_SECONDS",
                settings.db_pool_timeout_seconds,
                POOL_TIMEOUT_SECONDS,
            ),
        )
        if is_pooled_database_url(url):
            kwargs["connect_args"] = {"statement_cache_size": 0}
    return kwargs


_DIRTY_TX_IDS_KEY = "_myntos_dirty_tx_ids"
_LOCKED_TX_IDS_KEY = "_myntos_locked_tx_ids"
# Sentinel recorded when ``do_orm_execute`` runs a write/lock on a fresh session
# before SQLAlchemy autobegins the root ``SessionTransaction``.
_ROOT_TX_AUTOBEGIN_SENTINEL = 0
_LEADING_SQL_COMMENTS_RE = re.compile(
    r"^(?:\s|--[^\n]*(?:\n|$)|/\*.*?\*/)+",
    re.DOTALL,
)
_READ_ONLY_SQL_KEYWORDS = frozenset({"SELECT", "SHOW", "PRAGMA", "VALUES"})
_CTE_WRITE_SQL_RE = re.compile(
    r"\b(?:INSERT|UPDATE|DELETE|MERGE)\b",
    re.IGNORECASE,
)
_EXPLAIN_ANALYZE_RE = re.compile(r"\bANALYZE\b", re.IGNORECASE)
_RAW_WRITE_FUNC_RE = re.compile(r"\b(?:setval|nextval)\s*\(", re.IGNORECASE)
_RAW_ROW_LOCK_RE = re.compile(
    r"\bFOR\s+(?:NO\s+KEY\s+UPDATE|UPDATE|KEY\s+SHARE|SHARE)\b",
    re.IGNORECASE,
)
_RAW_XACT_LOCK_FUNC_RE = re.compile(
    r"\bpg_(?:try_)?advisory_xact_lock(?:_shared)?\s*\(",
    re.IGNORECASE,
)


def _tx_id_set(session: Session, key: str) -> set[int]:
    ids = session.info.get(key)
    if not isinstance(ids, set):
        ids = set()
        session.info[key] = ids
    return ids


def _raw_sql_is_write(sql: str) -> bool:
    """Return True if a raw ``text(...)`` statement may mutate database state."""
    cleaned = _LEADING_SQL_COMMENTS_RE.sub("", sql)
    if not cleaned:
        return False
    first_word = cleaned.split(None, 1)[0].rstrip(";(,").upper()
    if first_word == "EXPLAIN":
        # ``EXPLAIN ANALYZE`` actually executes the inner statement.
        return bool(_EXPLAIN_ANALYZE_RE.search(cleaned))
    if first_word in _READ_ONLY_SQL_KEYWORDS:
        return bool(_RAW_WRITE_FUNC_RE.search(cleaned))
    if first_word == "WITH":
        return bool(_CTE_WRITE_SQL_RE.search(cleaned) or _RAW_WRITE_FUNC_RE.search(cleaned))
    return True


def _raw_sql_acquires_lock(sql: str) -> bool:
    """Return True if a raw ``text(...)`` query acquires a transaction-scoped lock."""
    cleaned = _LEADING_SQL_COMMENTS_RE.sub("", sql)
    if not cleaned:
        return False
    return bool(_RAW_ROW_LOCK_RE.search(cleaned) or _RAW_XACT_LOCK_FUNC_RE.search(cleaned))


def _mark_active_tx(session: Session, key: str, *, root_only: bool = False) -> None:
    tx = (
        session.get_transaction()
        if root_only
        else (session.get_nested_transaction() or session.get_transaction())
    )
    _tx_id_set(session, key).add(id(tx) if tx is not None else _ROOT_TX_AUTOBEGIN_SENTINEL)


def _on_after_flush(session: Session, flush_context: UOWTransaction) -> None:
    if flush_context.states:
        _mark_active_tx(session, _DIRTY_TX_IDS_KEY)


def _unwrap_statement(stmt: object) -> object:
    """Unwrap ``FromStatement`` / ``TextualSelect`` wrappers to inspect inner SQL/locks."""
    seen: set[int] = set()
    current = stmt
    while id(current) not in seen and (
        isinstance(current, TextualSelect) or type(current).__name__ == "FromStatement"
    ):
        seen.add(id(current))
        inner = getattr(current, "element", None)
        if inner is None:
            break
        current = inner
    return current


def _on_do_orm_execute(orm_execute_state: ORMExecuteState) -> None:
    stmt = orm_execute_state.statement
    inner = _unwrap_statement(stmt)
    is_write = (
        orm_execute_state.is_insert
        or orm_execute_state.is_update
        or orm_execute_state.is_delete
        or (isinstance(inner, TextClause) and _raw_sql_is_write(inner.text))
    )
    if is_write:
        _mark_active_tx(orm_execute_state.session, _DIRTY_TX_IDS_KEY)
    raw_xact_lock = isinstance(inner, TextClause) and bool(
        _RAW_XACT_LOCK_FUNC_RE.search(_LEADING_SQL_COMMENTS_RE.sub("", inner.text))
    )
    acquires_lock = (
        getattr(stmt, "_for_update_arg", None) is not None
        or getattr(inner, "_for_update_arg", None) is not None
        or (isinstance(inner, TextClause) and _raw_sql_acquires_lock(inner.text))
    )
    if acquires_lock:
        _mark_active_tx(orm_execute_state.session, _LOCKED_TX_IDS_KEY, root_only=raw_xact_lock)


def _on_after_commit(session: Session) -> None:
    for key in (_DIRTY_TX_IDS_KEY, _LOCKED_TX_IDS_KEY):
        ids = session.info.get(key)
        if not isinstance(ids, set) or not ids:
            continue
        if session.in_nested_transaction():
            nested_tx = session.get_nested_transaction()
            if nested_tx is not None and id(nested_tx) in ids:
                ids.discard(id(nested_tx))
                if nested_tx.parent is not None:
                    ids.add(id(nested_tx.parent))
        else:
            ids.clear()


def _on_after_rollback(session: Session) -> None:
    for key in (_DIRTY_TX_IDS_KEY, _LOCKED_TX_IDS_KEY):
        ids = session.info.get(key)
        if not isinstance(ids, set) or not ids:
            continue
        if session.in_nested_transaction():
            nested_tx = session.get_nested_transaction()
            if nested_tx is not None:
                ids.discard(id(nested_tx))
        else:
            ids.clear()


def _on_after_soft_rollback(session: Session, previous_transaction: SessionTransaction) -> None:
    for key in (_DIRTY_TX_IDS_KEY, _LOCKED_TX_IDS_KEY):
        ids = session.info.get(key)
        if not isinstance(ids, set) or not ids:
            continue
        ids.discard(id(previous_transaction))
        if not session.in_transaction():
            ids.clear()


def _on_after_transaction_end(session: Session, transaction: SessionTransaction) -> None:
    """Clean up closed/aborted tx IDs (including outer savepoint rollback & ``db.close()``)."""
    for key in (_DIRTY_TX_IDS_KEY, _LOCKED_TX_IDS_KEY):
        ids = session.info.get(key)
        if not isinstance(ids, set) or not ids:
            continue
        ids.discard(id(transaction))
        if not session.in_transaction():
            ids.clear()


def _install_write_tracking_listeners() -> None:
    """Attach global SQLAlchemy Session listeners tracking flushed/Core writes & tx locks."""
    for event_name, listener in (
        ("after_flush", _on_after_flush),
        ("do_orm_execute", _on_do_orm_execute),
        ("after_commit", _on_after_commit),
        ("after_rollback", _on_after_rollback),
        ("after_soft_rollback", _on_after_soft_rollback),
        ("after_transaction_end", _on_after_transaction_end),
    ):
        if not event.contains(Session, event_name, listener):
            event.listen(Session, event_name, listener)


_install_write_tracking_listeners()


def _session_has_tracked_tx(db: AsyncSession, key: str) -> bool:
    if not db.in_transaction():
        return False
    sync_sess = getattr(db, "sync_session", None)
    info = getattr(sync_sess, "info", None)
    ids = info.get(key) if isinstance(info, dict) else None
    return isinstance(ids, set) and bool(ids)


def has_uncommitted_writes(db: AsyncSession) -> bool:
    """Whether ``db`` holds pending, flushed, or Core/raw DML writes in its active transaction."""
    if db.new or db.dirty or db.deleted:
        return True
    return _session_has_tracked_tx(db, _DIRTY_TX_IDS_KEY)


def has_active_tx_locks(db: AsyncSession) -> bool:
    """Whether ``db`` acquired row or xact advisory locks in its active transaction."""
    return _session_has_tracked_tx(db, _LOCKED_TX_IDS_KEY)


async def release_db_before_io(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
    """Return a checked-out DB connection to the pool before slow external I/O.

    Routes that inject ``DbSession`` open an implicit read transaction during
    ``CurrentCompany`` / permission checks. If the handler then awaits a slow
    external call (AI inference, OCR, object storage, government API) for
    10-120 seconds, that connection stays checked out ``idle in transaction``
    and can exhaust ``pool_size + max_overflow`` under moderate concurrency.

    When the session holds no pending, flushed, or Core DML writes and no
    active row/advisory locks (or ``commit_dirty=True`` outside a savepoint),
    this commits the transaction so SQLAlchemy immediately returns the
    underlying connection to the pool while preserving already-loaded ORM
    attributes (``expire_on_commit=False``). Active savepoints
    (``db.in_nested_transaction()``), uncommitted writes, and active row locks
    are never committed early when ``commit_dirty=False``.

    Returns ``True`` when no DB transaction remains open (either already idle or
    released here), and ``False`` when the transaction was intentionally kept
    open to protect enclosing writes, locks, or a savepoint.
    """
    if not db.in_transaction():
        return True
    if db.in_nested_transaction() is True:
        return False
    if (has_uncommitted_writes(db) or has_active_tx_locks(db)) and not commit_dirty:
        return False
    await db.commit()
    return True


async def run_uninterruptible[T](coro: Coroutine[Any, Any, T]) -> T:
    """Await ``coro`` to completion even on caller cancellation, then re-raise.

    Unlike bare ``await asyncio.shield(coro)`` (which immediately propagates
    ``CancelledError`` to the caller while leaving ``coro`` running concurrently
    on the same request-scoped ``AsyncSession`` as FastAPI's ``get_session()``
    teardown), this helper waits for the underlying task to finish before
    re-raising ``CancelledError`` so the DB commit or rollback completes
    cleanly first.
    """
    task: asyncio.Task[T] = asyncio.ensure_future(coro)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    if cancelled:
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                raise exc
        raise asyncio.CancelledError
    return task.result()


async def retry_first_read_on_disconnect[T](
    db: AsyncSession,
    read_fn: Callable[[], Awaitable[T]],
) -> T:
    """Run a read-only first query, retrying once if a stale pooled connection died.

    Complements :func:`install_closed_connection_guard` for half-open TCP
    connections where the far end dropped the socket without sending a FIN
    before checkout (so ``is_closed()`` was still ``False`` until the first
    round trip hit a reset). Never retries if ``db`` was already in a
    transaction or if SQLAlchemy did not invalidate the connection, and never
    swallows a persistent outage on the second attempt.
    """
    was_in_transaction = db.in_transaction()
    try:
        return await read_fn()
    except DBAPIError as exc:
        if was_in_transaction or not exc.connection_invalidated:
            raise
        await db.rollback()
        return await read_fn()


def _reject_closed_driver_connection(
    dbapi_connection: object,
    _connection_record: object,
    _connection_proxy: object,
) -> None:
    """Reject a pooled connection whose async driver already noticed EOF.

    ``get_engine()`` intentionally omits ``pool_pre_ping`` to avoid an extra
    round trip to Frankfurt on every checkout. When Neon or an intermediary
    closes an idle TCP connection before ``pool_recycle`` expires, ``asyncpg``'s
    event-loop protocol learns about the EOF while the connection is still
    idle in the pool and flips ``driver_connection.is_closed()`` to ``True`` in
    memory. Checking that boolean on checkout costs zero network round trips and
    tells SQLAlchemy's pool to invalidate the dead connection and reconnect
    transparently before handing it to callers (especially background sweeps and
    unauthenticated routes that bypass ``auth.sessions.resolve_session``).
    """
    driver_conn = getattr(dbapi_connection, "driver_connection", dbapi_connection)
    is_closed = getattr(driver_conn, "is_closed", None)
    if callable(is_closed) and is_closed():
        raise DisconnectionError("Pooled driver connection is already closed")


def _ensure_sqlite_tx_before_savepoint(
    conn: Any,
    cursor: Any,
    statement: str,
    _parameters: object,
    _context: object,
    _executemany: bool,
) -> None:
    """Start an explicit SQLite transaction before ``SAVEPOINT`` when idle.

    Python's ``sqlite3``/``aiosqlite`` default ``isolation_level=""`` keeps
    pure ``SELECT`` statements outside a SQLite transaction (so concurrent
    readers/writers observe newly committed rows like PostgreSQL
    ``READ COMMITTED`` rather than pinning a stale SQLite snapshot on the first
    ``SELECT``) and implicitly emits ``BEGIN`` before DML, *except* before
    ``SAVEPOINT``. Without an outer ``BEGIN``, ``RELEASE SAVEPOINT``
    permanently commits nested writes even if the enclosing transaction later
    calls ``rollback()``.
    """
    if not statement.lstrip().upper().startswith("SAVEPOINT "):
        return
    fairy = getattr(conn, "connection", None)
    driver_conn = getattr(fairy, "driver_connection", None)
    if getattr(driver_conn, "in_transaction", None) is False:
        cursor.execute("BEGIN")


def install_sqlite_savepoint_support(engine: AsyncEngine) -> None:
    """Configure SQLite engines so ``begin_nested()`` honors outer rollbacks.

    Emits ``BEGIN`` lazily right before ``SAVEPOINT`` whenever the underlying
    SQLite connection is not yet in a transaction, restoring PostgreSQL-like
    ``SAVEPOINT`` rollback semantics without pinning a SQLite snapshot on pure
    ``SELECT`` queries.
    """
    if engine.dialect.name != "sqlite":
        return
    sync_engine = engine.sync_engine
    if not event.contains(
        sync_engine,
        "before_cursor_execute",
        _ensure_sqlite_tx_before_savepoint,
    ):
        event.listen(
            sync_engine,
            "before_cursor_execute",
            _ensure_sqlite_tx_before_savepoint,
        )


def install_closed_connection_guard(engine: AsyncEngine) -> None:
    """Attach :func:`_reject_closed_driver_connection` to ``engine``'s pool."""
    if not event.contains(engine.sync_engine, "checkout", _reject_closed_driver_connection):
        event.listen(engine.sync_engine, "checkout", _reject_closed_driver_connection)


def get_engine() -> AsyncEngine:
    """The one engine, built on first use.

    ``pool_recycle`` rather than ``pool_pre_ping``, and the difference is
    visible to the user. Pre-ping proves a pooled connection is alive by using
    it (a rollback and a ``SELECT 1`` before the request's own work), which is
    three extra round trips to Frankfurt on *every* request. Measured from this
    machine: 200 ms to check out a connection and run one query with pre-ping,
    96 ms without. The front page makes four requests, so it was paying about
    four hundred milliseconds to ask a question it can answer another way.

    Recycling by age answers it another way. Neon closes a connection when it
    suspends the compute, which it does after five minutes idle; a connection
    older than four minutes is discarded and replaced without asking anybody, so
    the dead one is never handed out in the first place. Replacing costs about
    240 ms, but only to whoever arrives after four idle minutes, and that
    request was going to be slow regardless, because a compute that has been
    idle that long is about to be woken up too. What matters is that somebody
    working in the app, request after request, now pays nothing for either.

    :func:`install_closed_connection_guard` closes the main gap left by skipping
    ``pool_pre_ping``: when the far end closes an idle ``asyncpg`` socket inside
    the four-minute window and the event loop has already received the FIN/RST,
    checking ``driver_connection.is_closed()`` on checkout rejects the dead
    connection at zero RTT and lets SQLAlchemy reconnect transparently. For
    silent half-open drops where no FIN arrived before checkout, first-read
    callers can also wrap their initial query in
    :func:`retry_first_read_on_disconnect`.
    """
    global _engine
    if _engine is None:
        url = get_settings().database_url
        _engine = create_async_engine(url, **database_engine_kwargs(url))
        install_closed_connection_guard(_engine)
        install_sqlite_savepoint_support(_engine)
    return _engine


async def dispose_engine() -> None:
    """Dispose the global engine on application shutdown if it was initialized."""
    global _engine, _session_factory
    if _engine is not None:
        engine = _engine
        _engine = None
        _session_factory = None
        await engine.dispose()


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(get_engine(), expire_on_commit=False)
    return _session_factory


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a database session.

    One transaction per request: committed when the handler returns, rolled back
    when it raises. Standard endpoints bind this dependency with
    ``scope="function"`` (:data:`myntos.api.deps.DbSession`) so the commit runs
    *before* FastAPI sends the HTTP response; a commit failure (deadlock,
    deferred constraint, dropped connection) therefore fails the request with
    HTTP 500 instead of returning 200/201 for data that never persisted.

    SSE ``StreamingResponse`` endpoints whose async generator reads or writes
    the database while yielding chunks use ``scope="request"``
    (:data:`myntos.api.deps.StreamDbSession`) and manage explicit commits inside
    the stream.

    A handler that must persist something *while still failing* (recording a
    failed login attempt, for instance) commits it deliberately before raising;
    see :func:`myntos.domain.identity.service.authenticate_with_password`.
    """
    async with get_session_factory()() as session:
        try:
            yield session
            if session.in_transaction() or session.new or session.dirty or session.deleted:
                await session.commit()
        except Exception:
            await session.rollback()
            raise
