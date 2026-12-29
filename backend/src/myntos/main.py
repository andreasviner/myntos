"""Application entry point.

Run locally with:

    uv run uvicorn myntos.main:app --reload
"""

import asyncio
import logging
import os
import re
import sys
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TextIO

from fastapi import APIRouter, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.exceptions import HTTPException as StarletteHTTPException

from myntos import __version__, ext
from myntos.api.deps import get_document_storage, get_mailer, get_working_files
from myntos.api.errors import (
    OuterErrorLoggingMiddleware,
    UnhandledErrorMiddleware,
    approval_held_handler,
    domain_error_handler,
    handled_error_bases,
    http_error_handler,
    idempotency_replayed_handler,
    register_plugin_errors,
    validation_error_handler,
)
from myntos.api.openapi import generate_operation_id, install_custom_openapi
from myntos.api.v1 import client_errors
from myntos.api.v1 import oauth_mcp as oauth_mcp_api
from myntos.api.v1.feedback import keep_out_of_the_access_log
from myntos.api.v1.router import API_V1_ROUTERS
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import idempotency
from myntos.auth.approvals import ApprovalHeld
from myntos.auth.idempotency import IdempotencyMiddleware, IdempotencyReplayedError
from myntos.auth.oidc.providers import warm_configured_providers
from myntos.auth.signing_keys import warn_expiring_digdir_keys
from myntos.core.client_context import RequestClientMiddleware
from myntos.core.config import get_settings
from myntos.core.doc_mail import log_eea_doc_mail_startup_status
from myntos.core.i18n import RequestLanguageMiddleware
from myntos.core.i18n_audit import EnglishResponseAuditMiddleware
from myntos.core.security import (
    BodySizeLimitMiddleware,
    PortalScopedCorsMiddleware,
    SecurityHeadersMiddleware,
    redact_sensitive_access_logs,
)
from myntos.db.session import dispose_engine, get_engine, is_pooled_database_url
from myntos.db.verify_schema import verify_async_connection
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.feedback import attachments as feedback_attachments
from myntos.domain.feedback import service as feedback_service
from myntos.domain.identity import closure, pitr_ledger, pruning
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.mottak import parser as mottak_parser
from myntos.domain.mottak import spam as mottak_spam
from myntos.domain.notifications import service as notifications_service
from myntos.domain.server_errors import recorder
from myntos.domain.server_errors import service as server_error_service
from myntos.domain.status import service as status_service
from myntos.domain.webhooks import service as webhook_service
from myntos.integrations import peppol_sync, ztl_sync
from myntos.saft import intake, jobs, reader
from myntos.skattemelding import scheduled as skattemelding_scheduled
from myntos.storage import close_cached_stores
from myntos.storage.base import DocumentStorage
from myntos.storage.working import WorkingStore

logger = logging.getLogger(__name__)

_PURGE_FIRST_DELAY = 5 * 60
_PURGE_INTERVAL = 24 * 60 * 60
# Fixed 64-bit PostgreSQL session advisory lock key so multiple uvicorn workers
# sharing one direct Postgres database elect a single leader for background sweeps.
_BACKGROUND_LEADER_LOCK_KEY = 7391826401532941
_FALSE_ENV_VALUES = frozenset({"0", "false", "no", "off", "never"})
_TRUE_ENV_VALUES = frozenset({"1", "true", "yes", "on", "always"})


async def _dispose_leader_lock(conn: AsyncConnection | None, engine: AsyncEngine) -> None:
    """Close and dispose a standalone PostgreSQL leader-lock connection and engine."""
    try:
        if conn is not None:
            try:
                await conn.close()
            except Exception:
                logger.warning("Could not close leader lock connection", exc_info=True)
    finally:
        try:
            await engine.dispose()
        except Exception:
            logger.warning("Could not dispose leader lock engine", exc_info=True)


class _BackgroundLeaderLock:
    """Dedicated ``AUTOCOMMIT`` ``NullPool`` PostgreSQL connection holding the leader lock.

    Using a standalone ``NullPool`` connection in ``AUTOCOMMIT`` mode prevents:
    1. Leaving a connection ``idle in transaction`` (which PostgreSQL terminates
       on ``idle_in_transaction_session_timeout``, silently dropping the lock).
    2. Returning a pooled connection to ``get_engine()`` with the session-level
       advisory lock still held.
    3. Permanently consuming a slot in the HTTP request connection pool.
    """

    def __init__(self, *, engine: AsyncEngine, connection: AsyncConnection) -> None:
        self._engine = engine
        self.connection = connection
        self._closed = False

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            await self.connection.execute(
                text("SELECT pg_advisory_unlock(:lock_key)"),
                {"lock_key": _BACKGROUND_LEADER_LOCK_KEY},
            )
        except Exception:
            logger.warning("Could not unlock PostgreSQL background leader lock", exc_info=True)
        finally:
            await _dispose_leader_lock(self.connection, self._engine)


def _background_tasks_mode() -> str:
    """Resolve ``MYNTOS_BACKGROUND_TASKS`` into ``'auto'``, ``'always'``, or ``'never'``."""
    raw_env = os.environ.get("MYNTOS_BACKGROUND_TASKS")
    raw = (
        raw_env.strip().lower()
        if raw_env is not None and raw_env.strip()
        else get_settings().myntos_background_tasks.strip().lower()
    )
    if raw in _FALSE_ENV_VALUES:
        return "never"
    if raw in _TRUE_ENV_VALUES:
        return "always"
    return "auto"


def _is_reload_process() -> bool:
    """Return True when running under a local dev reloader (``uvicorn --reload``)."""
    if "--reload" in sys.argv or os.environ.get("RUN_MAIN") == "true":
        return True
    try:
        parent_cmdline = Path(f"/proc/{os.getppid()}/cmdline").read_bytes()
    except OSError:
        return False
    return b"--reload" in parent_cmdline.split(b"\x00")


async def _acquire_background_leader_lock(
    *, use_real_engine: bool
) -> tuple[bool, _BackgroundLeaderLock | None]:
    """Decide whether this process owns singleton background sweeps.

    Per-process tasks (``recording`` and ``oidc_warming``) always run in every
    worker. Cluster-wide sweeps (Peppol, ZTL, webhooks, recurring invoices,
    notifications, daily purge, status snapshots, and plugin loops) run only
    when enabled: ``never`` disables sweeps, ``always`` enables unconditionally,
    and ``auto`` disables sweeps under ``uvicorn --reload`` and otherwise elects
    one leader via ``pg_try_advisory_lock`` on direct PostgreSQL.
    """
    mode = _background_tasks_mode()
    if mode == "never":
        logger.info("Background singleton sweeps disabled via MYNTOS_BACKGROUND_TASKS")
        return False, None
    if mode == "always" or not use_real_engine:
        return True, None
    if _is_reload_process():
        logger.info(
            "Background singleton sweeps disabled automatically under reload server "
            "(set MYNTOS_BACKGROUND_TASKS=always to override)"
        )
        return False, None

    url = get_settings().database_url
    if url.strip().lower().startswith("sqlite"):
        return True, None
    if is_pooled_database_url(url):
        logger.warning(
            "PostgreSQL advisory leader lock is unavailable on a pooled DATABASE_URL; "
            "set MYNTOS_BACKGROUND_TASKS=never on non-primary or local dev instances"
        )
        return True, None

    lock_engine = create_async_engine(url, poolclass=NullPool)
    conn: AsyncConnection | None = None
    try:
        conn = await lock_engine.connect()
        conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
        acquired = bool(
            await conn.scalar(
                text("SELECT pg_try_advisory_lock(:lock_key)"),
                {"lock_key": _BACKGROUND_LEADER_LOCK_KEY},
            )
        )
    except BaseException as exc:
        await _dispose_leader_lock(conn, lock_engine)
        if not isinstance(exc, Exception):
            raise
        logger.warning(
            "Could not acquire PostgreSQL background leader lock; starting sweeps anyway",
            exc_info=True,
        )
        return True, None

    if not acquired:
        await _dispose_leader_lock(conn, lock_engine)
        logger.info(
            "Background singleton sweep lock held by another worker; "
            "running web-only in this worker"
        )
        return False, None
    return True, _BackgroundLeaderLock(engine=lock_engine, connection=conn)


_MIB = 1024 * 1024
# The import of the previous program's books, which takes Fiken's complete
# export as it downloads (saft/intake.py), and reads its body only once it
# knows who is sending it (api/v1/saft_innlesing.py). First, so the wider
# pattern below does not claim it.
_IMPORT_UPLOAD_PATH = re.compile(r"^/api/v1/companies/\d+/(saft/innlesing|import/gjenkjenn)\Z")
# The other routes that read the previous program's files, the one upload
# bigger than a few bilag: a SAF-T file read in the request, and Tripletex's
# printout of the vouchers with their attachments (saft/vedlegg), which is
# about as large for a year. FastAPI reads these bodies before it knows who
# sent them, so their ceiling stays at what Altinn takes in one attachment.
_SAFT_UPLOAD_PATHS = re.compile(
    r"^/api/v1/companies/\d+/(saft/|inngaende-balanse/saft\Z|utvidet/migrering/bilag-zip\Z)"
)
# Inbound email webhook receives raw RFC 5322 MIME (not multipart/form-data)
# up to Cloudflare Email Routing's 25 MiB ceiling plus framing.
_INBOUND_EMAIL_WEBHOOK_PATH = re.compile(r"^/api/v1/webhooks/inbound-email\Z")
# Remote MCP JSON-RPC carries base64-encoded documents up to 25 MiB (~33.3 MiB
# base64 + JSON envelope) for ``upload_to_mottak``; mcp_routes.py enforces the
# strict 2 MiB cap for every other MCP request after auth.
_MCP_PATH = re.compile(r"^/api/v1/mcp\Z")
_MCP_UPLOAD_MAX_BODY_BYTES = 35 * _MIB
# Only company-scoped routes accept 64 MiB multipart file uploads; public/auth/
# webhook routes never get elevated by sending Content-Type: multipart/*.
# Optional feedback screenshots use a dedicated 5 MiB multipart ceiling gated by
# the one-time feedback reference.
_FEEDBACK_SCREENSHOT_PATH = re.compile(r"^/api/v1/tilbakemeldinger/[^/\r\n]+/skjermbilde\Z")
_COMPANY_UPLOAD_PATHS = re.compile(r"^/api/v1/companies/\d+/")
_ADEMICO_WEBHOOK_PATH = re.compile(r"^/api/v1/webhooks/ademico\Z")
_ZTL_WEBHOOK_PATH = re.compile(r"^/api/v1/webhooks/ztl\Z")
_CONNECTOR_WEBHOOK_PATH = re.compile(r"^/api/v1/webhooks/koblinger/[^/\r\n]+\Z")

# The first thing a developer or an agent reads in /api/v1/openapi.json, so it
# says what the rest of the document assumes: the key extensions on every
# operation, where an agent starts, and what v1 promises
# (docs/agents-and-api.md rules 5, 11, 12 and 13).
_DESCRIPTION_TEMPLATE = """\
{brand_name} is a Norwegian accounting program for small companies: payments and \
receipts, vouchers, invoices, bank statements, payroll, the VAT return and the year end. \
This is its whole API: the web app at {website} is one client of it \
and calls nothing another client cannot.

**Developer portal & agent docs:** human-readable guides, examples and an interactive \
endpoint explorer live at {website}/api/. AI agents start at \
{website}/llms.txt, which explains how to connect and links a skill for \
every feature.

**Key scopes & approvals:** every operation declares what a key made for an agent \
or a program may do with it. `x-myntos-key-scope` is `read`, `write` (can be undone), \
`post` (cannot be undone) or `none` (no credential needed); an operation without it \
is closed to keys (403 `not_for_agent_keys`). A writing operation carries \
`x-myntos-approval-label`, the words a person approves when the key may only \
ask (the request then answers 202 `approval_pending` with `Location`), and \
`x-myntos-key-preview` marks a write that stores nothing. Routes carrying \
`x-myntos-integration: faktura` are callable directly by IP-bound server integration \
keys (`myntos_ik_…`).

**Reliability & conventions:**
- Errors are `{{"detail", "code"}}`: branch on `code`; `detail` is Norwegian by default \
  (or English when `Accept-Language: en` / `X-Myntos-Language: en` is sent). \
  Full live error code catalog: `GET /api/v1/meta/errors`.
- Every response includes `X-Request-Id` (echoing a valid client-supplied `X-Request-Id`). \
  API-key responses include `X-RateLimit-Limit`, `X-RateLimit-Remaining`, and `X-RateLimit-Reset`.
- Send `Idempotency-Key` (1-128 ASCII chars, e.g. UUIDv4) on any authenticated \
  `POST`/`PUT`/`PATCH` for safe 24-hour retries (`Idempotency-Replayed: true` on replay, \
  409 `idempotency_conflict` on payload mismatch).
- Amounts are decimal strings (`"1250.00"`), never floats.
- Outbound HTTPS webhooks are signed with HMAC-SHA256; discover all events at \
  `GET /api/v1/webhooks/events`.
- Within v1, changes are additive: new operations, fields and optional parameters. Anything \
  renamed or removed means v2, announced in llms.txt with a deprecation period.
"""


def _openapi_description(brand: ext.BrandConfig, *, website: str | None = None) -> str:
    """Render the OpenAPI description for the active deployment."""
    resolved_website = (website or brand.website_url).rstrip("/")
    return _DESCRIPTION_TEMPLATE.format(brand_name=brand.name, website=resolved_website)


def _supervise_task(task: asyncio.Task[object], *, name: str, is_recorder: bool = False) -> None:
    """Log immediately if a lifespan background task dies with an unhandled exception."""

    def _on_done(done: asyncio.Task[object]) -> None:
        if done.cancelled():
            return
        exc = done.exception()
        if exc is None:
            return
        if is_recorder:
            # Never log recorder failures at ERROR (recursion).
            logger.warning("Background task %s stopped unexpectedly", name, exc_info=exc)
        else:
            logger.error("Background task %s crashed unexpectedly", name, exc_info=exc)

    task.add_done_callback(_on_done)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open one database connection before anyone asks for one.

    The first connection to Neon costs about 600 ms from this machine (TLS,
    then SCRAM, then the compute waking if it had gone to sleep), and without
    this it is paid by whoever loads a page first after a deploy. The unit
    restarts on every ``./update.sh``, so that was reliably a real person.

    Deliberately not fatal. A backend that refuses to start because the database
    is briefly unreachable is worse than one that starts and says so on the
    first request: ``/api/v1/health`` is what update.sh waits for, and failing
    it here would turn a blip in Frankfurt into a failed deployment.
    """
    loop = asyncio.get_running_loop()
    previous_loop_handler = loop.get_exception_handler()

    def _handle_loop_exception(
        active_loop: asyncio.AbstractEventLoop, context: dict[str, object]
    ) -> None:
        exc = context.get("exception")
        if isinstance(exc, BaseException) and not isinstance(exc, asyncio.CancelledError):
            logger.error("Unhandled asyncio loop exception", exc_info=exc)
        elif exc is None:
            # Record callback / future errors that arrive without an exception instance.
            logger.error("Unhandled asyncio loop error")
        if previous_loop_handler is not None:
            previous_loop_handler(active_loop, context)
        else:
            active_loop.default_exception_handler(context)

    loop.set_exception_handler(_handle_loop_exception)

    # SAF-T imports a restart stopped halfway start again (myntos.saft.jobs).
    # Through the dependencies, so a test's database is the one looked in and
    # its store the one the old program's documents are put in.
    sessions = app.dependency_overrides.get(get_import_sessions, get_import_sessions)
    saft_resuming: asyncio.Task[object] | None = None
    leader_lock_conn: _BackgroundLeaderLock | None = None
    supervised_list: list[tuple[str, asyncio.Task[object], bool]] = []
    mailer = None
    try:
        try:
            if sessions is get_import_sessions:
                async with get_engine().connect() as connection:
                    await connection.execute(text("select 1"))
                    drift = await verify_async_connection(connection)
                    if not drift.ok:
                        logger.error(
                            "Database schema mismatch detected at startup: %s",
                            drift.format_report(),
                        )
            else:
                async with sessions()() as session:
                    await session.execute(text("select 1"))
        except Exception:  # startup must survive a database that is briefly unreachable
            logger.warning("Could not reach the database at startup", exc_info=True)
        storage = app.dependency_overrides.get(get_document_storage, get_document_storage)
        working = app.dependency_overrides.get(get_working_files, get_working_files)
        run_singleton_sweeps, leader_lock_conn = await _acquire_background_leader_lock(
            use_real_engine=sessions is get_import_sessions
        )
        # The error log's counts are written every few seconds and once more on
        # the way out, so a restart loses none of what was counted
        # (docs/operator.md). The mailer through the dependencies too, so a test's
        # outbox gets the operator's notice and no real mail leaves a test run.
        mailer = app.dependency_overrides.get(get_mailer, get_mailer)()
        recording = loop.create_task(recorder.store_regularly(sessions(), mailer))
        supervised_list.append(("recording", recording, True))
        if run_singleton_sweeps:
            saft_resuming = jobs.resume_in_background(sessions, storage, working)
            supervised_list.append(("saft_resuming", saft_resuming, False))
            plugin_ctx = ext.PluginLifespanContext(
                app=app,
                loop=loop,
                sessions=sessions,
                storage=storage,
                working=working,
                mailer=mailer,
            )
            # Ademico pushes deliveries and received EHF to the webhook as they
            # happen; peppol_sweeping (30 min) finds whatever no push brought.
            # ZTL pushes lifecycle events to /api/v1/webhooks/ztl; ztl_sweeping
            # (hourly) reconciles missed updates, consents, and unattended AIS syncs.
            sweep_factories: tuple[
                tuple[str, Callable[[], Coroutine[object, object, None]]], ...
            ] = (
                ("purging", lambda: _purge_daily(sessions, storage, working, plugin_ctx)),
                ("peppol_sweeping", lambda: peppol_sync.sweep_regularly(sessions())),
                ("ztl_sweeping", lambda: ztl_sync.sweep_regularly(sessions(), storage)),
                ("connector_sweeping", lambda: koblinger_sync.sweep_regularly(sessions)),
                (
                    "recurring_sweeping",
                    lambda: recurring_service.sweep_regularly(sessions, storage),
                ),
                ("auto_purring_sweeping", lambda: mass_service.sweep_regularly(sessions, storage)),
                ("notification_sweeping", lambda: notifications_service.sweep_regularly(sessions)),
                ("webhook_sweeping", lambda: webhook_service.sweep_regularly(sessions())),
                ("status_recording", lambda: status_service.record_regularly(sessions())),
            )
            for sweep_name, make_coro in sweep_factories:
                supervised_list.append((sweep_name, loop.create_task(make_coro()), False))
            for plugin in ext.loaded_plugins():
                supervised_list.extend(plugin.start_lifespan_tasks(plugin_ctx))
        if sessions is get_import_sessions:
            supervised_list.append(
                ("oidc_warming", loop.create_task(warm_configured_providers()), False)
            )
        for task_name, task, is_recorder in supervised_list:
            _supervise_task(task, name=task_name, is_recorder=is_recorder)

        yield
    finally:
        try:
            # Let the one-shot startup resume query finish cleanly before cancelling
            # when shutdown follows right after startup (such as short tests), so
            # an in-flight aiosqlite worker thread does not race event-loop teardown.
            if saft_resuming is not None and not saft_resuming.done():
                await asyncio.wait({saft_resuming}, timeout=0.2)
            background_tasks = tuple(task for _, task, _ in supervised_list)
            for task in background_tasks:
                task.cancel()
            # Let every cancelled task finish its unwind before the event loop closes,
            # otherwise startup tasks mid-query can outlive TestClient teardown.
            if background_tasks:
                await asyncio.gather(*background_tasks, return_exceptions=True)
            if leader_lock_conn is not None:
                await leader_lock_conn.close()
            if mailer is not None:
                try:
                    await recorder.store_pending(sessions(), mailer)
                except Exception as error:
                    logger.warning(
                        "Could not flush error recorder on shutdown: %s",
                        type(error).__name__,
                        exc_info=True,
                    )
            try:
                await close_cached_stores()
            except Exception:
                logger.warning("Could not close cached storage clients on shutdown", exc_info=True)
            try:
                await dispose_engine()
            except Exception:
                logger.warning("Could not dispose database engine on shutdown", exc_info=True)
        finally:
            loop.set_exception_handler(previous_loop_handler)


async def _purge_daily(
    sessions: Callable[[], jobs.Sessions],
    storage: Callable[[], DocumentStorage],
    working: Callable[[], WorkingStore],
    plugin_ctx: ext.PluginLifespanContext | None = None,
) -> None:
    """Delete, once a day, deleted companies whose retention has run out.

    And feedback that was closed longer ago than ``feedback_retention_days``
    (docs/feedback.md), the error log's failures not seen for
    ``server_error_retention_days`` (docs/operator.md), and the uploaded SAF-T
    files and printouts nothing needs any more (``jobs.sweep``), for the same
    reason: what decides it ships with it.

    In the process rather than on a systemd timer, so that it is deployed with
    the code that decides what it deletes and cannot be forgotten on a rebuilt
    machine. Nothing is due before the first books deleted from Myntos reach
    the end of their five years, so on most days it asks one question and
    goes back to sleep. The storage is only built when something is due,
    because a deployment without R2 credentials refuses to build it, and a
    process should not fail daily over a deletion with nothing to delete.

    Five minutes after startup rather than at once: a deploy is busy enough,
    and a day's delay in deleting something kept for five years is nothing.
    """
    await asyncio.sleep(_PURGE_FIRST_DELAY)
    while True:
        try:
            async with sessions()() as db:
                if await closure.due_for_purge(db):
                    await closure.purge_expired(db, storage())
        except Exception:  # a failed run is retried tomorrow, and must not end the loop
            logger.exception("Could not purge companies past their retention")
        # Run identity pruning right after company purge so tombstones that were
        # only kept alive by a just-purged company disappear on the same day.
        try:
            async with sessions()() as db:
                pruned = await pruning.prune_expired(db)
                if pruned.total:
                    logger.info("Pruned %d expired identity rows", pruned.total)
                await db.commit()
        except Exception:  # as above: tomorrow again, and the loop goes on
            logger.exception("Could not prune expired identity rows")
        try:
            async with sessions()() as db:
                days = get_settings().feedback_retention_days
                if purged := await feedback_service.purge_closed(
                    db, retention_days=days, storage=storage
                ):
                    logger.info("Deleted %d closed feedback items past their retention", purged)
                await db.commit()
        except Exception:  # as above: tomorrow again, and the loop goes on
            logger.exception("Could not purge closed feedback")
        try:
            async with sessions()() as db:
                days = get_settings().server_error_retention_days
                if purged := await server_error_service.purge(db, retention_days=days):
                    logger.info("Deleted %d recorded failures not seen for %d days", purged, days)
                await db.commit()
        except Exception:  # as above
            logger.exception("Could not purge the error log")
        try:
            if swept := await jobs.sweep(sessions(), working()):
                logger.info("Deleted %d working copies of uploads nothing needs", swept)
        except Exception:  # as above; the bucket's lifecycle rule is the backstop
            logger.exception("Could not sweep the working copies of uploads")
        try:
            async with sessions()() as db:
                if pruned_idem := await idempotency.prune_expired(db):
                    logger.info("Pruned %d expired idempotency records", pruned_idem)
                await db.commit()
        except Exception:  # as above
            logger.exception("Could not prune expired idempotency records")
        try:
            async with sessions()() as db:
                days = get_settings().status_check_retention_days
                if pruned_status := await status_service.purge_old_checks(db, retention_days=days):
                    logger.info(
                        "Deleted %d status check snapshots older than %d days",
                        pruned_status,
                        days,
                    )
                await db.commit()
        except Exception:  # as above
            logger.exception("Could not purge old status check snapshots")
        try:
            async with sessions()() as db:
                days = get_settings().inbound_email_spam_retention_days
                if await mottak_spam.due_for_spam_purge(db, retention_days=days):
                    if purged_spam := await mottak_spam.purge_expired_spam(
                        db, storage(), retention_days=days
                    ):
                        logger.info(
                            "Deleted %d expired Mottatt spam emails past %d-day retention",
                            purged_spam,
                            days,
                        )
                    await db.commit()
        except Exception:  # as above
            logger.exception("Could not purge expired Mottatt spam emails")
        try:
            warn_expiring_digdir_keys(get_settings())
        except Exception:  # never interrupt daily maintenance over key-age logging
            logger.exception("Could not check Digdir signing key expiry")
        try:
            await pitr_ledger.run_daily_prune(storage)
        except Exception:  # never interrupt daily maintenance over ledger pruning
            logger.exception("Could not prune expired PITR erasure ledger entries")
        try:
            await skattemelding_scheduled.run_daily_prefetch(sessions())
        except Exception:  # never interrupt daily maintenance over scheduled tax prefetch
            logger.exception("Scheduled AS skattemelding prefetch sweep failed")
        if plugin_ctx is not None:
            for plugin in ext.loaded_plugins():
                try:
                    await plugin.run_daily_maintenance(plugin_ctx)
                except Exception:  # never interrupt daily maintenance over a plugin task
                    logger.exception("Plugin %s daily maintenance failed", plugin.name)
        await asyncio.sleep(_PURGE_INTERVAL)


class _MyntosStreamHandler(logging.StreamHandler[TextIO]):
    """Marker subclass so repeated ``create_app`` calls reuse our stderr handler."""

    _myntos_own: bool = True


def _log_our_own(level: str, extra_loggers: tuple[str, ...] = ()) -> None:
    """Hand the ``myntos`` loggers' records (and installed plugin roots) to stderr.

    uvicorn configures its own loggers and nobody else's, so everything below
    WARNING that Myntos itself logged went nowhere: Python's last-resort handler
    prints warnings and drops the rest. Among what it dropped was the line
    saying an invitation had been handed to Cloudflare, with the id Cloudflare's
    analytics are searched by, which is the line 2026-10-23 needed and did not
    have. systemd puts stderr in the journal.

    Once, however many times ``create_app`` runs, and still propagating, so a
    test's ``caplog`` sees the same records. Every INFO line under ``myntos``
    was written to leave the user's content out (a prompt, a filename, an
    address), which is what makes turning them on safe; keep it so.
    """
    configured = logging.getLevelNamesMapping().get(level.upper(), logging.INFO)
    for logger_name in ("myntos", *extra_loggers):
        package = logging.getLogger(logger_name)
        # Never let LOG_LEVEL=CRITICAL drop ERROR records before RECORDER sees them:
        # the stderr handler honors LOG_LEVEL while the logger passes ERROR+ through.
        package.setLevel(min(configured, logging.ERROR))
        stream_handler = next(
            (handler for handler in package.handlers if isinstance(handler, _MyntosStreamHandler)),
            None,
        )
        if stream_handler is None:
            stream_handler = _MyntosStreamHandler()
            stream_handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
            package.addHandler(stream_handler)
        stream_handler.setLevel(configured)


def create_app() -> FastAPI:
    settings = get_settings()
    plugins = ext.load_plugins()
    for plugin in plugins:
        plugin.validate_settings(settings)
        for source_prefix in plugin.source_prefixes:
            recorder.register_source_prefix(source_prefix)
    extra_loggers = tuple(prefix for plugin in plugins for prefix in plugin.logger_prefixes)
    production = settings.environment == "production"
    _log_our_own(settings.log_level, extra_loggers=extra_loggers)
    # Every ERROR under ``myntos`` (and loaded plugin roots), kept without its
    # data for the operator's page (docs/operator.md). The journal keeps the
    # whole line as before.
    recorder.install(extra_loggers=extra_loggers)
    if settings.operator_key_sha256 is not None and settings.operator_key_digest is None:
        logger.warning("OPERATOR_KEY_SHA256 is not a SHA-256 digest; the operator's page is off")
    # Digdir registered keys expire after at most one year; warn on startup when
    # a configured Maskinporten or ID-porten key file is within 30 days of that.
    warn_expiring_digdir_keys(settings)
    log_eea_doc_mail_startup_status()

    from myntos.core import brand as core_brand

    brand = ext.brand()
    effective_website = core_brand.public_website_url(settings)
    effective_api_url = core_brand.public_api_url(settings)
    app = FastAPI(
        title=f"{brand.name} API",
        version=__version__,
        description=_openapi_description(brand, website=effective_website),
        generate_unique_id_function=generate_operation_id,
        # The schema is published everywhere, production included: it is the
        # reference developers and agents build against (docs/agents-and-api.md
        # rule 11). Nothing in it is a secret. The source it is generated from
        # is public, and every route already states in it what a key may do.
        # Under /api/v1/ because it describes v1, and a v2 gets its own.
        openapi_url="/api/v1/openapi.json",
        # The interactive page is a development tool, not the reference: it
        # loads its script from a CDN and sends requests from a form. Never in
        # production (production has the self-hosted explorer at myntos.no/api/).
        # It reads the schema from openapi_url above.
        docs_url=None if production else "/docs",
        redoc_url=None,
        # Production's address in production only. A development server whose
        # document named production would aim /docs' «Try it out» there; with
        # no servers listed, a client uses the host the document came from.
        servers=[{"url": effective_api_url}] if production else None,
        lifespan=lifespan,
    )
    install_custom_openapi(app)

    # Middleware, innermost first: each call wraps the ones before it, so the
    # order below is the reverse of the order a response passes through them.
    #
    # UnhandledErrorMiddleware goes first (innermost) so pre-header 500 JSON
    # responses sit inside CORSMiddleware and receive CORS + security headers,
    # while pure ASGI catches post-header DbSession commit, BackgroundTasks,
    # and StreamingResponse crashes too. OuterErrorLoggingMiddleware wraps
    # everything outside it so crashes in outer middlewares still reach /drift/.
    # Zero-PII audit of allowlisted system-message keys on English JSON responses
    # (runs innermost inside UnhandledErrorMiddleware + RequestLanguageMiddleware so
    # leaks inherit the route template and land in server_error -> /drift/).
    app.add_middleware(EnglishResponseAuditMiddleware)
    app.add_middleware(UnhandledErrorMiddleware)
    # Resolve request language from X-Myntos-Language / Accept-Language so
    # error handlers, emails, AI prompts, and PDFs respect English clients.
    app.add_middleware(RequestLanguageMiddleware)
    # Bind coarse zero-PII client source ("web" vs "app") so AI chat prompts
    # and anonymous operator logs know when a request came from the mobile app.
    app.add_middleware(RequestClientMiddleware)
    # Persists 2xx outcomes for claimed ``Idempotency-Key`` writes after the
    # route's DB session commits, and clears the claim on 4xx/5xx failures.
    app.add_middleware(IdempotencyMiddleware)
    # Outside the error middleware, so nothing it catches can stand in for the
    # 413, and inside CORS, so a browser is shown the 413 rather than a CORS
    # failure. The numbers are in BodySizeLimitMiddleware's docstring.
    app.add_middleware(
        BodySizeLimitMiddleware,
        body=2 * _MIB,
        upload=64 * _MIB,
        large_uploads=(
            (_IMPORT_UPLOAD_PATH, intake.MAX_UPLOAD_BYTES),
            (_SAFT_UPLOAD_PATHS, reader.MAX_UPLOAD_BYTES),
            (_FEEDBACK_SCREENSHOT_PATH, feedback_attachments.MAX_SCREENSHOT_BYTES),
        ),
        large_bodies=(
            (_INBOUND_EMAIL_WEBHOOK_PATH, mottak_parser.MAX_RAW_EMAIL_BYTES),
            (_MCP_PATH, _MCP_UPLOAD_MAX_BODY_BYTES),
        ),
        upload_paths=(_COMPANY_UPLOAD_PATHS,),
        small_bodies=(
            (_ADEMICO_WEBHOOK_PATH, 256 * 1024),
            (_ZTL_WEBHOOK_PATH, 256 * 1024),
            (_CONNECTOR_WEBHOOK_PATH, 512 * 1024),
            *(rule for plugin in plugins for rule in plugin.small_body_rules()),
        ),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.all_cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["*"],
        expose_headers=[
            "Location",
            "Retry-After",
            "X-Request-Id",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
            "Idempotency-Replayed",
            "Content-Disposition",
            "X-Merged-Attachments-Count",
            "X-Skipped-Attachments-Count",
        ],
    )
    app.add_middleware(PortalScopedCorsMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(OuterErrorLoggingMiddleware)

    # One handler for every registered core and plugin error hierarchy; the
    # authoritative registry lives in myntos.api.errors so a newly added
    # hierarchy cannot drift between status lookup and FastAPI dispatch.
    for plugin in plugins:
        plugin_bases, plugin_statuses = plugin.register_errors()
        register_plugin_errors(plugin_bases, plugin_statuses)
    for base in handled_error_bases():
        app.add_exception_handler(base, domain_error_handler)
    # Not an error: a key's request stored to wait for its person (rule 13).
    app.add_exception_handler(ApprovalHeld, approval_held_handler)
    # Not an error: an idempotent retry replaying its saved 2xx response.
    app.add_exception_handler(IdempotencyReplayedError, idempotency_replayed_handler)
    # FastAPI 422 validation failures (e.g. frontend/backend contract mismatch)
    # are logged at ERROR with route template and no input values before sending 422.
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    # Explicit HTTPExceptions (502/503 from Altinn, Skatteetaten, OIDC, etc.)
    # bypass domain_error_handler; log 5xx at ERROR so they land on /drift/.
    app.add_exception_handler(StarletteHTTPException, http_error_handler)

    # Mount each v1 sub-router directly on ``app`` instead of stacking
    # ``app -> v1 -> api_router -> sub_router``: FastAPI keeps nested
    # ``include_router`` wrappers at dispatch time and re-walks the route tree
    # once per nesting level on every request.
    # Root-level RFC 9728 / RFC 8414 well-known OAuth/MCP discovery documents
    # and the MCP 2025-03-26 /authorize redirect live outside /api/v1 so remote
    # MCP clients (Claude, Claude Code, Cursor) discover OAuth endpoints automatically.
    app.include_router(oauth_mcp_api.discovery_router)
    for sub_router in API_V1_ROUTERS:
        app.include_router(sub_router, prefix="/api/v1")
    if plugins:
        plugin_v1 = APIRouter()
        for plugin in plugins:
            plugin.register_routers(plugin_v1)
        app.include_router(plugin_v1, prefix="/api/v1")
    # Anonymous feedback and browser error reports stay anonymous in the journal too,
    # and long-lived URL bearer tokens / OAuth query params are redacted from access logs.
    keep_out_of_the_access_log()
    client_errors.keep_out_of_the_access_log()
    redact_sensitive_access_logs()
    return app


app = create_app()
