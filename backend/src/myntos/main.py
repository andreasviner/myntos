"""Application entry point.

Run locally with:

    uv run uvicorn myntos.main:app --reload
"""

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from myntos import __version__
from myntos.api.analyse_ki import get_analysis_ki
from myntos.api.deps import get_document_storage, get_mailer, get_working_files
from myntos.api.errors import (
    OuterErrorLoggingMiddleware,
    UnhandledErrorMiddleware,
    approval_held_handler,
    domain_error_handler,
    http_error_handler,
    idempotency_replayed_handler,
    validation_error_handler,
)
from myntos.api.openapi import generate_operation_id, install_custom_openapi
from myntos.api.v1 import client_errors
from myntos.api.v1.feedback import keep_out_of_the_access_log
from myntos.api.v1.router import api_router
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import idempotency
from myntos.auth.approvals import ApprovalHeld
from myntos.auth.idempotency import IdempotencyReplayedError, idempotency_middleware
from myntos.auth.oauth_mcp import OAuthMcpError
from myntos.auth.operator import OperatorError
from myntos.auth.passkeys import PasskeyError
from myntos.auth.signing_keys import warn_expiring_digdir_keys
from myntos.core.config import get_settings
from myntos.core.i18n import request_language_middleware
from myntos.core.security import (
    BodySizeLimitMiddleware,
    PortalScopedCorsMiddleware,
    security_headers_middleware,
)
from myntos.db.session import dispose_engine, get_engine
from myntos.domain.analyse import jobs as analyse_jobs
from myntos.domain.byraa.errors import ByraaError
from myntos.domain.faktura.errors import FakturaError
from myntos.domain.feedback import service as feedback_service
from myntos.domain.feedback.errors import FeedbackError
from myntos.domain.identity import closure, pruning
from myntos.domain.identity.errors import IdentityError
from myntos.domain.ki import invoicing as ki_invoicing
from myntos.domain.ki.errors import KiError
from myntos.domain.ki_questions import service as ki_question_service
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.leverandor.errors import LeverandorError
from myntos.domain.mottak import parser as mottak_parser
from myntos.domain.mottak.errors import MottakError
from myntos.domain.peppol.errors import PeppolError
from myntos.domain.produkter.errors import ProduktError
from myntos.domain.server_errors import recorder
from myntos.domain.server_errors import service as server_error_service
from myntos.domain.server_errors.errors import ServerErrorLogError
from myntos.domain.tilbud.errors import TilbudError
from myntos.domain.timer.errors import TimerError
from myntos.domain.webhooks.errors import WebhookError
from myntos.integrations import peppol_sync
from myntos.integrations.brreg import BrregError
from myntos.saft import intake, jobs, reader
from myntos.storage import close_cached_stores
from myntos.storage.base import DocumentStorage
from myntos.storage.working import WorkingStore

logger = logging.getLogger(__name__)

_PURGE_FIRST_DELAY = 5 * 60
_PURGE_INTERVAL = 24 * 60 * 60

_MIB = 1024 * 1024
# The import of the previous program's books, which takes Fiken's complete
# export as it downloads (saft/intake.py), and reads its body only once it
# knows who is sending it (api/v1/saft_innlesing.py). First, so the wider
# pattern below does not claim it.
_IMPORT_UPLOAD_PATH = re.compile(r"^/api/v1/companies/\d+/(saft/innlesing|import/gjenkjenn)$")
# The other routes that read the previous program's files, the one upload
# bigger than a few bilag: a SAF-T file read in the request, and Tripletex's
# printout of the vouchers with their attachments (saft/vedlegg), which is
# about as large for a year. FastAPI reads these bodies before it knows who
# sent them, so their ceiling stays at what Altinn takes in one attachment.
_SAFT_UPLOAD_PATHS = re.compile(
    r"^/api/v1/companies/\d+/(saft/|inngaende-balanse/saft$|utvidet/migrering/bilag-zip$)"
)
# Inbound email webhook receives raw RFC 5322 MIME (not multipart/form-data)
# up to Cloudflare Email Routing's 25 MiB ceiling plus framing.
_INBOUND_EMAIL_WEBHOOK_PATH = re.compile(r"^/api/v1/webhooks/inbound-email$")
# Only company-scoped routes accept 64 MiB multipart file uploads; public/auth/
# webhook routes never get elevated by sending Content-Type: multipart/*.
_COMPANY_UPLOAD_PATHS = re.compile(r"^/api/v1/companies/\d+/")
_MOLLIE_WEBHOOK_PATH = re.compile(r"^/api/v1/webhooks/mollie$")
_ADEMICO_WEBHOOK_PATH = re.compile(r"^/api/v1/webhooks/ademico$")

# Where production answers, named in the published document so that a client
# generated from it, or an agent reading it cold, calls the right host.
PUBLIC_API_URL = "https://api.myntos.no"

# The first thing a developer or an agent reads in /api/v1/openapi.json, so it
# says what the rest of the document assumes: the key extensions on every
# operation, where an agent starts, and what v1 promises
# (docs/agents-and-api.md rules 5, 11, 12 and 13).
_DESCRIPTION = """\
Myntos is a Norwegian accounting program for small companies: payments and \
receipts, vouchers, invoices, bank statements, payroll, the VAT return and the year end. \
This is its whole API: the web app at https://myntos.no is one client of it \
and calls nothing another client cannot.

**Developer portal & agent docs:** human-readable guides, examples and an interactive \
endpoint explorer live at https://myntos.no/api/. AI agents start at \
https://myntos.no/llms.txt, which explains how to connect and links a skill for \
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
- Errors are `{"detail", "code"}`: branch on `code`; `detail` is Norwegian by default \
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

    The first connection to Neon costs about 600 ms from this machine — TLS,
    then SCRAM, then the compute waking if it had gone to sleep — and without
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

    try:
        async with get_engine().connect() as connection:
            await connection.execute(text("select 1"))
    except Exception:  # startup must survive a database that is briefly unreachable
        logger.warning("Could not reach the database at startup", exc_info=True)
    # SAF-T imports a restart stopped halfway start again (myntos.saft.jobs).
    # Through the dependencies, so a test's database is the one looked in and
    # its store the one the old program's documents are put in.
    sessions = app.dependency_overrides.get(get_import_sessions, get_import_sessions)
    storage = app.dependency_overrides.get(get_document_storage, get_document_storage)
    working = app.dependency_overrides.get(get_working_files, get_working_files)
    saft_resuming = jobs.resume_in_background(sessions, storage, working)
    # And KI reading a company's books, with the model through its dependency
    # too, so a test's fake Løynd answers a resumed run (docs/analyse.md «Runs»).
    analysis = app.dependency_overrides.get(get_analysis_ki, get_analysis_ki)
    analyse_resuming = analyse_jobs.resume_in_background(sessions, analysis)
    purging = loop.create_task(_purge_daily(sessions, storage, working))
    # The error log's counts are written every few seconds and once more on
    # the way out, so a restart loses none of what was counted
    # (docs/operator.md). The mailer through the dependencies too, so a test's
    # outbox gets the operator's notice and no real mail leaves a test run.
    mailer = app.dependency_overrides.get(get_mailer, get_mailer)()
    recording = loop.create_task(recorder.store_regularly(sessions(), mailer))
    # Ademico pushes deliveries and received EHF to the webhook as they
    # happen; this sweep, every 15 minutes, finds whatever no push brought.
    peppol_sweeping = loop.create_task(peppol_sync.sweep_regularly(sessions()))
    # Monthly KI subscriptions renew and issue their section 5-1 invoices here.
    ki_billing = loop.create_task(ki_invoicing.sweep_regularly(sessions, storage, mailer))

    supervised: tuple[tuple[str, asyncio.Task[object], bool], ...] = (
        ("saft_resuming", saft_resuming, False),
        ("analyse_resuming", analyse_resuming, False),
        ("purging", purging, False),
        ("recording", recording, True),
        ("peppol_sweeping", peppol_sweeping, False),
        ("ki_billing", ki_billing, False),
    )
    for task_name, task, is_recorder in supervised:
        _supervise_task(task, name=task_name, is_recorder=is_recorder)

    try:
        yield
    finally:
        background_tasks = tuple(task for _, task, _ in supervised)
        for task in background_tasks:
            task.cancel()
        # Let every cancelled task finish its unwind before the event loop closes,
        # otherwise startup tasks mid-query can outlive TestClient teardown.
        await asyncio.gather(*background_tasks, return_exceptions=True)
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
        loop.set_exception_handler(previous_loop_handler)


async def _purge_daily(
    sessions: Callable[[], jobs.Sessions],
    storage: Callable[[], DocumentStorage],
    working: Callable[[], WorkingStore],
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
                    logger.info(
                        "Pruned expired identity rows: oauth=%d government=%d "
                        "pending_signup=%d totp_challenge=%d biometric_challenge=%d tombstones=%d",
                        pruned.oauth_attempts,
                        pruned.government_attempts,
                        pruned.pending_signups,
                        pruned.totp_challenges,
                        pruned.biometric_challenges,
                        pruned.tombstones,
                    )
                await db.commit()
        except Exception:  # as above: tomorrow again, and the loop goes on
            logger.exception("Could not prune expired identity rows")
        try:
            async with sessions()() as db:
                days = get_settings().feedback_retention_days
                if purged := await feedback_service.purge_closed(db, retention_days=days):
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
            async with sessions()() as db:
                days = get_settings().ki_question_log_retention_days
                if purged := await ki_question_service.purge(db, retention_days=days):
                    logger.info(
                        "Deleted %d anonymous KI question log entries older than %d days",
                        purged,
                        days,
                    )
                await db.commit()
        except Exception:  # as above
            logger.exception("Could not purge the KI question log")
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
        await asyncio.sleep(_PURGE_INTERVAL)


def _log_our_own(level: str) -> None:
    """Hand the ``myntos`` loggers' records to stderr, at ``LOG_LEVEL``.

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
    package = logging.getLogger("myntos")
    configured = getattr(logging, level.upper(), logging.INFO)
    # Never let LOG_LEVEL=CRITICAL drop ERROR records before RECORDER sees them:
    # the stderr handler honors LOG_LEVEL while the logger passes ERROR+ through.
    package.setLevel(min(configured, logging.ERROR))
    stream_handler = next(
        (handler for handler in package.handlers if getattr(handler, "_myntos_own", False)),
        None,
    )
    if stream_handler is None:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        stream_handler._myntos_own = True  # type: ignore[attr-defined]
        package.addHandler(stream_handler)
    stream_handler.setLevel(configured)


def create_app() -> FastAPI:
    settings = get_settings()
    production = settings.environment == "production"
    _log_our_own(settings.log_level)
    # Every ERROR under ``myntos``, kept without its data for the operator's
    # page (docs/operator.md). The journal keeps the whole line as before.
    recorder.install()
    if settings.operator_key_sha256 is not None and settings.operator_key_digest is None:
        logger.warning("OPERATOR_KEY_SHA256 is not a SHA-256 digest; the operator's page is off")
    # Digdir registered keys expire after at most one year; warn on startup when
    # a configured Maskinporten or ID-porten key file is within 30 days of that.
    warn_expiring_digdir_keys(settings)

    app = FastAPI(
        title="Myntos API",
        version=__version__,
        description=_DESCRIPTION,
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
        servers=[{"url": PUBLIC_API_URL}] if production else None,
        lifespan=lifespan,
    )
    install_custom_openapi(app)

    # Middleware, innermost first — each call wraps the ones before it, so the
    # order below is the reverse of the order a response passes through them.
    #
    # UnhandledErrorMiddleware goes first (innermost) so pre-header 500 JSON
    # responses sit inside CORSMiddleware and receive CORS + security headers,
    # while pure ASGI catches post-header DbSession commit, BackgroundTasks,
    # and StreamingResponse crashes too. OuterErrorLoggingMiddleware wraps
    # everything outside it so crashes in outer middlewares still reach /drift/.
    app.add_middleware(UnhandledErrorMiddleware)
    # Resolve request language from X-Myntos-Language / Accept-Language so
    # error handlers, emails, AI prompts, and PDFs respect English clients.
    app.middleware("http")(request_language_middleware)
    # Persists 2xx outcomes for claimed ``Idempotency-Key`` writes after the
    # route's DB session commits, and clears the claim on 4xx/5xx failures.
    app.middleware("http")(idempotency_middleware)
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
        ),
        large_bodies=((_INBOUND_EMAIL_WEBHOOK_PATH, mottak_parser.MAX_RAW_EMAIL_BYTES),),
        upload_paths=(_COMPANY_UPLOAD_PATHS,),
        small_bodies=(
            (_MOLLIE_WEBHOOK_PATH, 16 * 1024),
            (_ADEMICO_WEBHOOK_PATH, 256 * 1024),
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
        ],
    )
    app.add_middleware(PortalScopedCorsMiddleware)
    app.middleware("http")(security_headers_middleware)
    app.add_middleware(OuterErrorLoggingMiddleware)

    # One handler for every error hierarchy we render — the status code for each
    # error lives in myntos.api.errors, not in the endpoints. A hierarchy that is
    # in that table but *not* registered here does not become a 400: it escapes
    # the handler entirely and surfaces as a 500, so the two lists have to be
    # kept in step. (Bilag errors need no line of their own; they subclass
    # LedgerError.)
    app.add_exception_handler(IdentityError, domain_error_handler)
    app.add_exception_handler(LedgerError, domain_error_handler)
    app.add_exception_handler(FakturaError, domain_error_handler)
    app.add_exception_handler(ProduktError, domain_error_handler)
    app.add_exception_handler(TilbudError, domain_error_handler)
    app.add_exception_handler(LeverandorError, domain_error_handler)
    app.add_exception_handler(PeppolError, domain_error_handler)
    app.add_exception_handler(MottakError, domain_error_handler)
    app.add_exception_handler(BrregError, domain_error_handler)
    app.add_exception_handler(FeedbackError, domain_error_handler)
    app.add_exception_handler(OperatorError, domain_error_handler)
    app.add_exception_handler(ServerErrorLogError, domain_error_handler)
    app.add_exception_handler(KiError, domain_error_handler)
    app.add_exception_handler(TimerError, domain_error_handler)
    app.add_exception_handler(WebhookError, domain_error_handler)
    app.add_exception_handler(ByraaError, domain_error_handler)
    app.add_exception_handler(PasskeyError, domain_error_handler)
    app.add_exception_handler(OAuthMcpError, domain_error_handler)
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

    app.include_router(api_router, prefix="/api/v1")
    # Anonymous feedback and browser error reports stay anonymous in the journal too.
    keep_out_of_the_access_log()
    client_errors.keep_out_of_the_access_log()
    return app


app = create_app()
