"""Turn every ERROR logged under ``myntos`` into a row of the error log, minus the data.

A logging handler rather than a call at each place that fails, because the
failures that matter most are the ones nobody thought to report: a request
that crashed (``api.errors.unhandled_error_middleware``), an import that died
in the background (``saft.jobs``), the daily purge. They all log already, at
ERROR, so catching the log catches them all, and a new one is caught without
anybody remembering this exists.

The handler only boils the record down (:func:`boil_down`) and counts it in
memory. Writing to the database from inside ``emit`` would put a database
round trip, or a failure of one, in the middle of whatever was logging, so
the pending counts are stored every few seconds by :func:`store_regularly`,
which the application's lifespan runs, and once more when it stops. A restart
in between loses at most those seconds, which the journal still has.

The same write tells the operator, when ``SERVER_ERROR_NOTIFY_TO`` or
``DEVELOPER_MAIL`` is set, that a kind of failure is new or open again: one
mail for the first after a quiet hour, as feedback does
(:mod:`myntos.domain.server_errors.mail` says what it may carry).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import linecache
import logging
import re
import threading
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.exc import DisconnectionError, OperationalError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.types import Scope

from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.mail import Mailer, build_mailer
from myntos.domain.server_errors import service
from myntos.domain.server_errors.mail import Failure, failure_notice
from myntos.domain.server_errors.models import (
    EXCEPTION_LENGTH,
    LOGGER_LENGTH,
    ROUTE_LENGTH,
    TEMPLATE_LENGTH,
)

logger = logging.getLogger(__name__)

# How often what was counted is written. Short enough that the operator's page
# shows a failure the person who met it is still looking at.
STORE_EVERY_SECONDS = 10.0
# Deterministic poison-pill errors drop after 3 attempts; transient DB outages
# (connection drops, Neon wakes, operational/timeout errors) use a separate
# higher ceiling so a multi-minute DB hiccup never discards `/drift/` errors.
# Cap retry-tracking maps so prolonged poison-pill churn never leaks memory.
MAX_RETRY_MAP_SIZE = 1000
MAX_POISON_PILL_ATTEMPTS = 3
MAX_TRANSIENT_DB_ATTEMPTS = 180
_TRANSIENT_DB_ERRORS: tuple[type[BaseException], ...] = (
    OperationalError,
    DisconnectionError,
    SQLAlchemyTimeoutError,
    TimeoutError,
    ConnectionError,
    OSError,
)


def _is_transient_db_error(error: BaseException) -> bool:
    """Whether ``error`` (or its cause/context chain) indicates a transient DB/network outage."""
    seen: set[int] = set()
    curr: BaseException | None = error
    while curr is not None and id(curr) not in seen:
        seen.add(id(curr))
        if isinstance(curr, _TRANSIENT_DB_ERRORS):
            return True
        curr = curr.__cause__ or curr.__context__
    return False


# The innermost frames of a traceback. A request's goes through some twenty
# frames of Starlette before it reaches Myntos's own, and the failure is at the
# far end.
MAX_FRAMES = 40

# Kinds of failure held in memory between two writes. A deploy that breaks
# every route at once makes a few dozen; past this the rest are in the journal
# only, which is better than a process that grows while its database is down.
MAX_PENDING = 200
# Separate budget for anonymous browser reports (/api/v1/klientfeil) so frontend
# spam can never crowd out genuine backend 500 crashes (SEC-29).
MAX_CLIENT_PENDING = 50
CLIENT_LOGGER_PREFIX = "myntos.frontend."

# How far down ``raise … from …`` the causes are named.
MAX_CAUSES = 3

# One notice for the first news after this long without any. A failure that
# repeats is one kind and mails once; this is for a bad deploy that makes ten
# new kinds a minute apart, which is one thing to go and look at.
QUIET = timedelta(hours=1)

# The attribute ``UnhandledErrorMiddleware`` puts on its record, through
# ``extra``: the method and the route's template.
ROUTE_ATTRIBUTE = "myntos_route"

# File prefixes belonging to Myntos itself (backend Python, installed plugins,
# and bundled Astro frontends). Used to pick the frames that identify a failure.
_OWN_PREFIXES: list[str] = ["myntos/", "/_astro/", "frontend/", "timelister/", "ansatt/"]


def register_source_prefix(prefix: str) -> None:
    """Include a plugin's package path prefix when fingerprinting tracebacks."""
    if prefix and prefix not in _OWN_PREFIXES:
        _OWN_PREFIXES.append(prefix)


# Astro/Vite appends an 8-character content hash before ``.js`` on every build
# (``/_astro/faktura.astro_astro_type_script_index_0_lang.CPaoaM5R.js``).
# Stripping that hash inside the fingerprint keeps one frontend bug on one row
# across deploys, while ``frames`` still stores the live deploy's filename.
_ASSET_HASH = re.compile(r"\.[A-Za-z0-9_-]{8}(?=\.js$)")

# Holds a single-element mutable ``[scope]`` cell for the active HTTP request so
# any ``logger.error`` / ``logger.exception`` anywhere in the call stack inherits
# the route template automatically. Clearing the cell in ``finally`` ensures a
# background task spawned mid-request never retains ``scope`` or borrows the
# spawning route after the request finishes.
_REQUEST_SCOPE_SLOT: ContextVar[list[Scope] | None] = ContextVar(
    "myntos_error_request_scope", default=None
)

# Set while ``recorder._notify`` is sending an operator error alert so a mail
# delivery failure logged by ``myntos.core.mail`` at ERROR never re-enters the
# error recorder and loops.
_SUPPRESS_RECORDING: ContextVar[bool] = ContextVar("myntos_suppress_error_recording", default=False)


@contextmanager
def bind_request_scope(scope: Scope) -> Iterator[None]:
    """Expose ``scope`` to :func:`boil_down` for the lifetime of one HTTP request."""
    slot: list[Scope] = [scope]
    token = _REQUEST_SCOPE_SLOT.set(slot)
    try:
        yield
    finally:
        slot.clear()
        _REQUEST_SCOPE_SLOT.reset(token)


@contextmanager
def suppress_recording() -> Iterator[None]:
    """Temporarily prevent ERROR logs in this task from entering :data:`RECORDER`."""
    token = _SUPPRESS_RECORDING.set(True)
    try:
        yield
    finally:
        _SUPPRESS_RECORDING.reset(token)


def current_route_template() -> str | None:
    """Route template (``METHOD /api/v1/...``) for the active request, or ``None``."""
    slot = _REQUEST_SCOPE_SLOT.get()
    if not slot:
        return None
    scope = slot[0]
    route = getattr(scope.get("route"), "path", None)
    method = scope.get("method")
    if isinstance(route, str) and route and isinstance(method, str) and method:
        return f"{method} {route}"[:ROUTE_LENGTH]
    return None


def _pg_safe(value: str) -> str:
    """Strip PostgreSQL-fatal NUL bytes and lone UTF-16 surrogates from stored code strings."""
    cleaned = value.replace("\x00", "")
    try:
        cleaned.encode("utf-8")
        return cleaned
    except UnicodeEncodeError:
        return cleaned.encode("utf-8", errors="replace").decode("utf-8")


def _sanitize_frames(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sanitized: list[dict[str, Any]] = []
    for frame in frames[:MAX_FRAMES]:
        raw_line = frame.get("line")
        line = raw_line if isinstance(raw_line, int) and not isinstance(raw_line, bool) else 0
        raw_code = frame.get("code")
        sanitized.append(
            {
                "file": _pg_safe(str(frame.get("file") or "")),
                "line": line,
                "function": _pg_safe(str(frame.get("function") or "<unknown>")),
                "code": _pg_safe(raw_code) if isinstance(raw_code, str) else None,
            }
        )
    return sanitized


@dataclass
class Occurrence:
    """What may be kept of one or more ERROR records that are the same failure."""

    fingerprint: str
    logger: str
    template: str
    route: str | None
    exception: str | None
    causes: list[str]
    frames: list[dict[str, Any]]
    first_seen_at: datetime
    last_seen_at: datetime
    count: int = 1

    def absorb(self, later: Occurrence) -> None:
        """Count ``later`` into this one, keeping its frames: they are of the code running now."""
        self.count += later.count
        self_first = as_utc(self.first_seen_at)
        later_first = as_utc(later.first_seen_at)
        self.first_seen_at = min(self_first, later_first)
        later_last = as_utc(later.last_seen_at)
        if later_last >= as_utc(self.last_seen_at):
            self.last_seen_at = later_last
            self.frames = later.frames


def _short_path(path: str) -> str:
    """Where a frame's file is, relative to what installed it, without the machine's own paths."""
    normalized = path.replace("\\", "/")
    for marker in ("/site-packages/", "/src/"):
        if marker in normalized:
            return normalized.rsplit(marker, 1)[1]
    parts = normalized.rsplit("/", 2)
    return "/".join(parts[-2:])


def _qualified(kind: type[BaseException]) -> str:
    name = kind.__qualname__
    module = kind.__module__
    qualified = name if module in {"builtins", "__main__"} else f"{module}.{name}"
    return _pg_safe(qualified)[:EXCEPTION_LENGTH]


def _causes(error: BaseException) -> list[str]:
    """The types the error was raised from, outermost first. Types only: never their words."""
    found: list[str] = []
    seen: set[int] = {id(error)}
    current: BaseException | None = error
    while current is not None and len(found) < MAX_CAUSES:
        if isinstance(current, BaseExceptionGroup) and current.exceptions:
            nxt: BaseException | None = current.exceptions[0]
        elif current.__cause__ is not None:
            nxt = current.__cause__
        elif current.__context__ is not None and not current.__suppress_context__:
            nxt = current.__context__
        else:
            nxt = None
        if nxt is None or id(nxt) in seen:
            break
        seen.add(id(nxt))
        found.append(_qualified(type(nxt)))
        current = nxt
    return found


def _frames(error: BaseException | None, record: logging.LogRecord) -> list[dict[str, Any]]:
    """The traceback's frames, or where the line was logged when there is no exception.

    ``extract_tb`` is called without ``capture_locals``, so what comes back is
    the file, the line number, the function and the source line read from the
    file on disk. Nothing in it was a value at the time.
    """
    if error is not None and error.__traceback__ is not None:
        summary = traceback.extract_tb(error.__traceback__)[-MAX_FRAMES:]
        return [
            {
                "file": _pg_safe(_short_path(frame.filename)),
                "line": frame.lineno if isinstance(frame.lineno, int) else 0,
                "function": _pg_safe(frame.name or "<unknown>"),
                "code": _pg_safe(frame.line.strip()) if frame.line and frame.line.strip() else None,
            }
            for frame in summary
        ]
    pathname = record.pathname if isinstance(record.pathname, str) else ""
    lineno = record.lineno if isinstance(record.lineno, int) else 0
    raw_code = linecache.getline(pathname, lineno).strip() if pathname else ""
    code = _pg_safe(raw_code) if raw_code else None
    return [
        {
            "file": _pg_safe(_short_path(pathname)) if pathname else "<unknown>",
            "line": lineno,
            "function": _pg_safe(record.funcName)
            if isinstance(record.funcName, str)
            else "<unknown>",
            "code": code,
        }
    ]


def _fingerprint_file(file: str) -> str:
    if file.startswith("/_astro/"):
        return _ASSET_HASH.sub("", file)
    return file


def _fingerprint(
    name: str,
    template: str,
    route: str | None,
    exception: str | None,
    causes: list[str],
    frames: list[dict[str, Any]],
) -> str:
    prefixes = tuple(_OWN_PREFIXES)
    own = [frame for frame in frames if str(frame["file"]).startswith(prefixes)] or frames
    where = [(_fingerprint_file(str(frame["file"])), frame["function"]) for frame in own]
    material = json.dumps([name, template, route, exception, causes, where])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def boil_down(record: logging.LogRecord) -> Occurrence:
    """What may be kept of ``record``: its code, never its data. See the models docstring.

    ``record.msg`` is the template, before ``record.args`` were put into it,
    and only that is kept. A record whose ``msg`` is not a string was logged as
    ``logger.error(some_object)``, and the object's text is data, so only its
    type is kept.
    """
    exc_info = record.exc_info
    error = (
        exc_info[1]
        if isinstance(exc_info, tuple)
        and len(exc_info) >= 2
        and isinstance(exc_info[1], BaseException)
        else None
    )
    raw_template = record.msg if isinstance(record.msg, str) else f"<{type(record.msg).__name__}>"
    template = _pg_safe(raw_template)[:TEMPLATE_LENGTH]
    route = getattr(record, ROUTE_ATTRIBUTE, None)
    if not isinstance(route, str) or not route:
        route = current_route_template()
    route = _pg_safe(route)[:ROUTE_LENGTH] if isinstance(route, str) else None
    exception = _qualified(type(error)) if error is not None else None
    causes = _causes(error) if error is not None else []
    frames = _frames(error, record)
    name = _pg_safe(record.name)[:LOGGER_LENGTH]
    when = datetime.fromtimestamp(record.created, UTC)
    return Occurrence(
        fingerprint=_fingerprint(name, template, route, exception, causes, frames),
        logger=name,
        template=template,
        route=route,
        exception=exception,
        causes=causes,
        frames=frames,
        first_seen_at=when,
        last_seen_at=when,
    )


class ErrorRecorder(logging.Handler):
    """Counts ERROR records by kind of failure until :meth:`take` hands them over.

    ``emit`` may run on any thread (work handed to ``asyncio.to_thread`` logs
    too), so the pending counts sit behind a lock of their own, which
    :meth:`take` and :meth:`put_back_with_retry_cap` share.
    """

    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self._pending: dict[str, Occurrence] = {}
        self._client_pending: dict[str, Occurrence] = {}
        self._failed_attempts: dict[str, int] = {}
        self._transient_attempts: dict[str, int] = {}
        self._pending_lock = threading.Lock()
        # When the operator was last mailed. In the process, so a restart may
        # mail once more within the hour, which is the cheaper mistake.
        self.notified_at: datetime | None = None

    def emit(self, record: logging.LogRecord) -> None:
        # The recorder's own complaints (a write that failed) are warnings,
        # below this handler's level; this and _SUPPRESS_RECORDING guard against
        # a failure to store or mail a failure becoming a new recorded failure.
        if record.name == __name__ or _SUPPRESS_RECORDING.get():
            return
        try:
            seen = boil_down(record)
        except Exception:  # a log call must never fail because of what it is recorded in
            return
        self.record(seen)

    def record(self, seen: Occurrence) -> None:
        """Count an already-boiled-down occurrence (used by logging and client reports)."""
        with self._pending_lock:
            self._add(seen)

    def _add(self, seen: Occurrence) -> None:
        is_client = seen.logger.startswith(CLIENT_LOGGER_PREFIX)
        bucket = self._client_pending if is_client else self._pending
        cap = MAX_CLIENT_PENDING if is_client else MAX_PENDING
        existing = bucket.get(seen.fingerprint)
        if existing is not None:
            existing.absorb(seen)
        elif len(bucket) < cap:
            bucket[seen.fingerprint] = seen

    def take(self) -> list[Occurrence]:
        """Everything counted since the last call, emptied out of the recorder."""
        with self._pending_lock:
            taken = list(self._pending.values()) + list(self._client_pending.values())
            self._pending.clear()
            self._client_pending.clear()
        return taken

    def mark_stored(self, fingerprints: list[str]) -> None:
        """Clear retry counters for fingerprints that were persisted successfully."""
        with self._pending_lock:
            for fp in fingerprints:
                self._failed_attempts.pop(fp, None)
                self._transient_attempts.pop(fp, None)

    def put_back_with_retry_cap(
        self,
        occurrences: list[Occurrence],
        *,
        max_attempts: int = MAX_POISON_PILL_ATTEMPTS,
        transient: bool = False,
    ) -> int:
        """Re-queue failed occurrences up to ``max_attempts``, dropping poison pills.

        Transient DB outages use a dedicated counter (``_transient_attempts``)
        and ceiling so network/database blips never burn the 3-attempt
        deterministic poison-pill cap. Returns how many occurrences were dropped.
        """
        dropped = 0
        with self._pending_lock:
            counter = self._transient_attempts if transient else self._failed_attempts
            for seen in occurrences:
                attempts = counter.get(seen.fingerprint, 0) + 1
                if attempts >= max_attempts:
                    counter.pop(seen.fingerprint, None)
                    dropped += 1
                    continue
                counter[seen.fingerprint] = attempts
                while len(counter) > MAX_RETRY_MAP_SIZE:
                    counter.pop(next(iter(counter)), None)
                self._add(replace(seen))
        return dropped


RECORDER = ErrorRecorder()


def install(extra_loggers: tuple[str, ...] = ()) -> None:
    """Put :data:`RECORDER` on the ``myntos`` logger (and plugin loggers), once.

    On ``myntos`` (and explicitly registered plugin roots) rather than the root
    logger, so that what is recorded is our own failures: a library that logs
    an error it then handled is not one, and the request that it broke is
    recorded anyway, by the middleware, if it failed.
    """
    for logger_name in ("myntos", *extra_loggers):
        package = logging.getLogger(logger_name)
        if RECORDER not in package.handlers:
            package.addHandler(RECORDER)


def record_client_error(
    *,
    logger_name: str,
    template: str,
    route: str,
    exception: str,
    frames: list[dict[str, Any]],
) -> None:
    """Count a pre-sanitized browser failure directly into :data:`RECORDER`.

    All inputs must already be allowlisted and stripped of PII, query strings,
    and exception messages by the ingestion route.
    """
    when = utc_now()
    name = _pg_safe(logger_name)[:LOGGER_LENGTH]
    safe_template = _pg_safe(template)[:TEMPLATE_LENGTH]
    safe_route = _pg_safe(route)[:ROUTE_LENGTH]
    safe_exception = _pg_safe(exception)[:EXCEPTION_LENGTH]
    safe_frames = _sanitize_frames(frames)
    seen = Occurrence(
        fingerprint=_fingerprint(name, safe_template, safe_route, safe_exception, [], safe_frames),
        logger=name,
        template=safe_template,
        route=safe_route,
        exception=safe_exception,
        causes=[],
        frames=safe_frames,
        first_seen_at=when,
        last_seen_at=when,
    )
    RECORDER.record(seen)


async def store_pending(
    sessions: async_sessionmaker[AsyncSession], mailer: Mailer | None = None
) -> int:
    """Write what the recorder has counted, and return how many kinds of failure that was.

    On failure what was taken goes back, to be tried with the next batch: the
    database being unreachable is itself often the failure being recorded.

    Then, if any kind is new or open again, the operator is mailed
    (:func:`_notify`). ``mailer`` is the application's, so a test's outbox is
    the one written to; without one the deployment's own is built when needed.
    """
    taken = RECORDER.take()
    if not taken:
        return 0
    committed = False
    try:
        with suppress_recording():
            async with sessions() as db:
                news = [
                    Failure(
                        number=row.id,
                        logger=row.logger,
                        template=row.template,
                        route=row.route,
                        exception=row.exception,
                    )
                    for row in await service.store(db, taken)
                ]
                has_backend_news = any(
                    not item.logger.startswith(CLIENT_LOGGER_PREFIX) for item in news
                )
                open_now = await service.open_count(db) if has_backend_news else 0
                await db.commit()
                committed = True
        RECORDER.mark_stored([item.fingerprint for item in taken])
    except asyncio.CancelledError:
        # Preserve taken occurrences when store_regularly is cancelled mid-flush
        # during shutdown so the final shutdown flush persists them cleanly.
        if not committed:
            for item in taken:
                RECORDER.record(replace(item))
        raise
    except Exception as error:
        logger.warning(
            "Could not store %d recorded failures: %s",
            len(taken),
            type(error).__name__,
            exc_info=True,
        )
        if _is_transient_db_error(error):
            # Database/network outage: re-queue the whole batch without burning
            # the 3-attempt poison-pill cap or hammering the DB per item.
            dropped = RECORDER.put_back_with_retry_cap(
                taken, max_attempts=MAX_TRANSIENT_DB_ATTEMPTS, transient=True
            )
            if dropped:
                logger.warning(
                    "Dropped %d error recorder entries after prolonged DB outage",
                    dropped,
                )
            return 0
        # Deterministic/mixed batch failure: isolate per occurrence so a single
        # poison-pill record cannot starve healthy errors.
        if len(taken) > 1:
            stored_count = 0
            news = []
            open_now = 0
            poison_items: list[Occurrence] = []
            transient_items: list[Occurrence] = []
            for idx, item in enumerate(taken):
                item_committed = False
                try:
                    with suppress_recording():
                        async with sessions() as db:
                            rows = await service.store(db, [item])
                            item_news = [
                                Failure(
                                    number=row.id,
                                    logger=row.logger,
                                    template=row.template,
                                    route=row.route,
                                    exception=row.exception,
                                )
                                for row in rows
                            ]
                            if item_news:
                                open_now = await service.open_count(db)
                                news.extend(item_news)
                            await db.commit()
                            item_committed = True
                    RECORDER.mark_stored([item.fingerprint])
                    stored_count += 1
                except asyncio.CancelledError:
                    remaining = taken[idx + (1 if item_committed else 0) :]
                    for pending_item in (*transient_items, *poison_items, *remaining):
                        RECORDER.record(replace(pending_item))
                    raise
                except Exception as item_error:
                    if _is_transient_db_error(item_error):
                        transient_items.append(item)
                    else:
                        poison_items.append(item)
            if transient_items:
                RECORDER.put_back_with_retry_cap(
                    transient_items, max_attempts=MAX_TRANSIENT_DB_ATTEMPTS, transient=True
                )
            if poison_items:
                dropped = RECORDER.put_back_with_retry_cap(poison_items)
                if dropped:
                    logger.warning(
                        "Dropped %d poison-pill error recorder entries after repeated failures",
                        dropped,
                    )
            if stored_count == 0:
                return 0
            taken_count = stored_count
        else:
            dropped = RECORDER.put_back_with_retry_cap(taken)
            if dropped:
                logger.warning(
                    "Dropped %d poison-pill error recorder entries after repeated failures",
                    dropped,
                )
            return 0
    else:
        taken_count = len(taken)
    # Only notify by email for genuine backend failures, never unauthenticated
    # browser /klientfeil reports; otherwise anonymous spam could trigger
    # alert emails and arm the 1-hour quiet window, silencing real 500s (SEC-29).
    backend_news = [item for item in news if not item.logger.startswith(CLIENT_LOGGER_PREFIX)]
    if backend_news:
        try:
            await _notify(backend_news, open_now=open_now, mailer=mailer)
        except Exception as error:
            # Never let a notification fault crash store_regularly or app shutdown,
            # and never log at ERROR (recursion).
            logger.warning(
                "Could not deliver failure notice: %s", type(error).__name__, exc_info=True
            )
    return taken_count


async def _notify(news: list[Failure], *, open_now: int, mailer: Mailer | None) -> None:
    """Mail the operator about ``news``, unless nobody is to be told or they were lately.

    The quiet hour starts when a mail goes, and news inside it is not mailed
    later either: the page lists it, and the mail that did go said how many
    were open.
    """
    settings = get_settings()
    to = settings.error_notify_to
    if not to:
        return
    now = utc_now()
    if RECORDER.notified_at is not None and now - RECORDER.notified_at < QUIET:
        return
    post = mailer if mailer is not None else build_mailer(settings)
    if not post.configured:
        return
    page = f"{settings.frontend_base_url.rstrip('/')}/drift/"
    with suppress_recording():
        delivery = await post.send(
            failure_notice(to=to, failures=news, open_now=open_now, page=page)
        )
    if delivery.sent:
        RECORDER.notified_at = now
    elif delivery.error:
        # A warning, for the reason above: the failure is stored and on the
        # page whatever the mail does.
        logger.warning("Failure notice not sent: %s", delivery.error)


async def store_regularly(
    sessions: async_sessionmaker[AsyncSession], mailer: Mailer | None = None
) -> None:
    """Store what was recorded every :data:`STORE_EVERY_SECONDS`, until cancelled."""
    while True:
        await asyncio.sleep(STORE_EVERY_SECONDS)
        try:
            await store_pending(sessions, mailer)
        except Exception as error:
            # Never allow an unexpected error to terminate the recorder loop.
            logger.warning(
                "Error recorder flush loop failed: %s", type(error).__name__, exc_info=True
            )
