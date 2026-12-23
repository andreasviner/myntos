"""Async engine and session management.

The engine is created lazily so importing the application never opens a
database connection (tests and tooling stay DB-free until needed).

Every setting below is about one fact: the database is not on this machine. It
is Neon in eu-central-1 and the round trip is roughly 33 ms, so a request costs
however many times it talks to Frankfurt, and that is the number worth keeping
down, not the SQL.
"""

import os
from collections.abc import AsyncIterator, Awaitable, Callable
from urllib.parse import urlsplit

from sqlalchemy import event
from sqlalchemy.exc import DBAPIError, DisconnectionError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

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
    raw_env = os.environ.get("DB_DISABLE_STATEMENT_CACHE")
    if raw_env is not None and raw_env.strip():
        if raw_env.strip().lower() in _TRUE_ENV_VALUES:
            return True
    elif get_settings().db_disable_statement_cache:
        return True
    parsed = urlsplit(url.strip())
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
    idx = lower_host.index("-pooler.")
    direct_host = host[:idx] + host[idx + len("-pooler") :]
    return raw.replace(host, direct_host, 1)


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
    if not url.startswith("sqlite"):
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


async def release_db_before_io(db: AsyncSession, *, commit_dirty: bool = False) -> None:
    """Return a checked-out DB connection to the pool before slow external I/O.

    Routes that inject ``DbSession`` open an implicit read transaction during
    ``CurrentCompany`` / permission checks. If the handler then awaits a slow
    external call (AI inference, OCR, object storage, government API) for
    10-120 seconds, that connection stays checked out ``idle in transaction``
    and can exhaust ``pool_size + max_overflow`` under moderate concurrency.

    When the session holds no pending writes (or ``commit_dirty=True``), this
    commits the transaction so SQLAlchemy immediately returns the underlying
    connection to the pool while preserving already-loaded ORM attributes
    (``expire_on_commit=False``). Pending writes are left untouched by default
    so multi-step atomic handlers are never partially committed.
    """
    if not db.in_transaction():
        return
    has_pending_writes = bool(db.new or db.dirty or db.deleted)
    if has_pending_writes and not commit_dirty:
        return
    await db.commit()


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
