"""Test fixtures for the HTTP API.

The API tests run the real application against a real (SQLite) database, so a
signup exercises the endpoint, the service layer, the ORM and the schema
together: the seams where an auth bug actually hides.

Two details are deliberate:

- **The schema is created with a synchronous engine on the same file.** An
  ``AsyncEngine`` binds to whichever event loop first connects on it, and
  ``TestClient`` runs the application in a loop of its own. Creating tables from
  a pytest-owned loop and then serving requests from the client's loop is the
  standard way to get "attached to a different loop" failures; doing the setup
  synchronously sidesteps the question entirely.

- **The client speaks ``https://testserver``.** Outside development the session
  cookie is marked ``Secure``, and an HTTP test client would silently refuse to
  send it back. The tests would then be exercising a code path no browser uses.
"""

import contextlib
import functools
import shutil
import sqlite3
import uuid
from collections.abc import AsyncIterator, Iterator, Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from argon2 import PasswordHasher
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos import ext
from myntos.aarsregnskap import models as aarsregnskap_models  # noqa: F401  (registers tables)
from myntos.aksjonaer import models as aksjonaer_models  # noqa: F401  (registers tables)
from myntos.amelding import models as amelding_models  # noqa: F401  (registers tables)
from myntos.api.deps import (
    KEY_PSD2_EXTENSION,
    KEY_SCOPE_EXTENSION,
    KEY_SEND_EXTENSION,
    get_document_storage,
    get_mailer,
    get_working_files,
)
from myntos.api.v1 import autopost as autopost_api
from myntos.api.v1 import client_errors as client_errors_api
from myntos.api.v1 import passkeys as passkeys_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import (
    agent_keys,
    oauth_models,  # noqa: F401  (registers tables)
    passkey_models,  # noqa: F401  (registers tables)
    passwords,
)
from myntos.auth import (
    rate_limit as auth_rate_limit,
)
from myntos.auth.idporten import client as idporten_client
from myntos.auth.maskinporten import client as maskinporten_client
from myntos.auth.oidc import providers as oidc_providers
from myntos.core import mail_guard
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.mail import Delivery, Mail
from myntos.db.base import Base
from myntos.db.session import get_session
from myntos.domain.altinn import models as altinn_models  # noqa: F401  (registers tables)
from myntos.domain.anlegg import models as anlegg_models  # noqa: F401  (registers tables)
from myntos.domain.arsoppgjor import (
    landbruk_models as arsoppgjor_landbruk_models,  # noqa: F401  (registers tables)
)
from myntos.domain.arsoppgjor import models as arsoppgjor_models  # noqa: F401  (registers tables)
from myntos.domain.attestering import models as attestering_models  # noqa: F401  (registers tables)
from myntos.domain.avtaler import models as avtaler_models  # noqa: F401  (registers tables)
from myntos.domain.bank import models as bank_models  # noqa: F401  (registers tables)
from myntos.domain.bank import (
    payment_models as bank_payment_models,  # noqa: F401  (registers tables)
)
from myntos.domain.bilag import models as bilag_models  # noqa: F401  (registers tables)
from myntos.domain.budsjett import models as budsjett_models  # noqa: F401  (registers tables)
from myntos.domain.byraa import models as byraa_models  # noqa: F401  (registers tables)
from myntos.domain.crm import models as crm_models  # noqa: F401  (registers tables)
from myntos.domain.data_sharing import (
    models as data_sharing_models,  # noqa: F401  (registers tables)
)
from myntos.domain.dokumentarkiv import (
    models as dokumentarkiv_models,  # noqa: F401  (registers tables)
)
from myntos.domain.faktura import logo as faktura_logo
from myntos.domain.faktura import models as faktura_models  # noqa: F401  (registers tables)
from myntos.domain.faktura import (
    portal_models as faktura_portal_models,  # noqa: F401  (registers tables)
)
from myntos.domain.feedback import models as feedback_models  # noqa: F401  (registers tables)
from myntos.domain.feedback import service as feedback_service
from myntos.domain.firmakort import models as firmakort_models  # noqa: F401  (registers tables)
from myntos.domain.forening import models as forening_models  # noqa: F401  (registers tables)
from myntos.domain.fravaer import models as fravaer_models  # noqa: F401  (registers tables)
from myntos.domain.frister import models as frister_models  # noqa: F401  (registers tables)
from myntos.domain.hr import models as hr_models  # noqa: F401  (registers tables)
from myntos.domain.identity import models as identity_models  # noqa: F401  (registers tables)
from myntos.domain.klima import models as klima_models  # noqa: F401  (registers tables)
from myntos.domain.konsern import models as konsern_models  # noqa: F401  (registers tables)
from myntos.domain.laan import models as laan_models  # noqa: F401  (registers tables)
from myntos.domain.lager import models as lager_models  # noqa: F401  (registers tables)
from myntos.domain.ledger import models as ledger_models  # noqa: F401  (registers tables)
from myntos.domain.leverandor import models as leverandor_models  # noqa: F401  (registers tables)
from myntos.domain.lonn import models as lonn_models  # noqa: F401  (registers tables)
from myntos.domain.mottak import autopost_models  # noqa: F401  (registers tables)
from myntos.domain.mottak import models as mottak_models  # noqa: F401  (registers tables)
from myntos.domain.mva import models as mva_models  # noqa: F401  (registers tables)
from myntos.domain.notifications import (
    models as notifications_models,  # noqa: F401  (registers tables)
)
from myntos.domain.parter import warnings as parter_warnings
from myntos.domain.peppol import models as peppol_models  # noqa: F401  (registers tables)
from myntos.domain.periodisering import (
    models as periodisering_models,  # noqa: F401  (registers tables)
)
from myntos.domain.produkter import models as produkter_models  # noqa: F401  (registers tables)
from myntos.domain.reise import models as reise_models  # noqa: F401  (registers tables)
from myntos.domain.server_errors import (
    models as server_error_models,  # noqa: F401  (registers tables)
)
from myntos.domain.server_errors.recorder import RECORDER
from myntos.domain.skatt_ekstra import (
    models as skatt_ekstra_models,  # noqa: F401  (registers tables)
)
from myntos.domain.status import models as status_models  # noqa: F401  (registers tables)
from myntos.domain.tilbud import models as tilbud_models  # noqa: F401  (registers tables)
from myntos.domain.timer import models as timer_models  # noqa: F401  (registers tables)
from myntos.domain.vaktplan import models as vaktplan_models  # noqa: F401  (registers tables)
from myntos.domain.verdipapirer import (
    models as verdipapirer_models,  # noqa: F401  (registers tables)
)
from myntos.domain.webhooks import models as webhooks_models  # noqa: F401  (registers tables)
from myntos.integrations import ademico, brreg, norgesbank, peppol_smp, peppol_sync, ztl
from myntos.integrations.altinn import tokens as altinn_tokens
from myntos.main import create_app
from myntos.saft import models as saft_models  # noqa: F401  (registers tables)
from myntos.skattemelding import models as skattemelding_models  # noqa: F401  (registers tables)
from myntos.storage import get_storage, get_working_store
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.working import LocalWorkingStore

# Register explicit SQLite date/datetime adapters matching SQLAlchemy's default
# ISO format so raw ``sa.text()`` parameter binds in tests do not emit Python
# 3.12's deprecated default-adapter warnings.
sqlite3.register_adapter(datetime, lambda value: value.isoformat(" "))
sqlite3.register_adapter(date, lambda value: value.isoformat())

# The frontend origin the tests pretend to be. Cookie-authenticated writes are
# checked against the CORS allow-list, so the two have to agree.
TEST_ORIGIN = "https://testserver"

# Every password used in the tests. Long enough for the policy; the point of the
# constant is that a policy change breaks one line rather than twenty.
PASSWORD = "korrekt-hest-batteri-stift"


@pytest.fixture(scope="session", autouse=True)
def test_settings() -> Iterator[None]:
    """Pin the settings the API tests assume.

    No ``.env`` is read at all, so the suite gives the same answer on a
    developer's machine, on the production box and in CI.
    """
    patcher = pytest.MonkeyPatch()
    # The root of it. On the production box the repo-root .env is the live
    # configuration, and reading it made a couple of hundred tests assert on a
    # configured deployment where CI has an unconfigured one. Blanking settings
    # one at a time (below) kept missing the newest, so the standing advice was
    # to move .env aside before every run, and a run interrupted halfway left
    # production without its configuration at the next restart.
    patcher.setitem(Settings.model_config, "env_file", None)
    patcher.setenv("ENVIRONMENT", "test")
    patcher.setenv("CORS_ORIGINS", f'["{TEST_ORIGIN}"]')
    patcher.setenv("FRONTEND_BASE_URL", "https://app.example")
    # Low enough to lock out inside a test without twenty requests.
    patcher.setenv("LOGIN_MAX_FAILED_ATTEMPTS", "3")
    # No model, ever. Environment variables outrank the repo-root .env, so this
    # holds even for a developer whose own key is sitting in one: a suite that
    # reaches the network is a suite that fails for reasons unrelated to the
    # code. The tests that want a model stub it themselves.
    patcher.setenv("LOYND_KEY", "")
    patcher.setenv("VERTEX_AI_API_KEY", "")
    patcher.setenv("VERTEX_AI_PROJECT_ID", "")
    # And no federated provider, for the same reason. Several tests assert on
    # what an *unconfigured* deployment offers, so a developer with real client
    # credentials in their .env would see them fail while CI (which has none)
    # passes. The OIDC tests do not need these set: they replace the client
    # itself (`auth_endpoints._client_for`), not the configuration.
    for provider in ("GOOGLE", "MICROSOFT", "BANKID"):
        patcher.setenv(f"{provider}_CLIENT_ID", "")
        patcher.setenv(f"{provider}_CLIENT_SECRET", "")
        patcher.setenv(f"{provider}_REDIRECT_URI", "")
    # BankID's issuer and key, which the BankID tests set for themselves.
    for name in ("BANKID_ISSUER", "BANKID_JWK_PATH", "BANKID_JWK", "BANKID_KID"):
        patcher.setenv(name, "")
    # And the government login, which is the same trap with higher stakes: this
    # repository's own .env holds a working ID-porten test client, so a suite
    # that read it would assert on a configured deployment here and an
    # unconfigured one in CI. Tests that want it configured set these
    # themselves.
    for name in (
        "IDPORTEN_CLIENT_ID",
        "IDPORTEN_CLIENT_SECRET",
        "IDPORTEN_JWK_PATH",
        "IDPORTEN_KID",
        "IDPORTEN_REDIRECT_URI",
        "IDPORTEN_SCOPES",
        "GOVERNMENT_TOKEN_KEY",
        "TOTP_ENCRYPTION_KEY",
        "WEBHOOK_ENCRYPTION_KEY",
        "PAYROLL_PII_ENCRYPTION_KEY",
        "STORAGE_ENCRYPTION_KEY",
        "STORAGE_ENCRYPTION_LEGACY_KEYS",
        "DATA_ENCRYPTION_KEY",
        "DATA_ENCRYPTION_LEGACY_KEYS",
        "MASKINPORTEN_CLIENT_ID",
        "MASKINPORTEN_JWK_PATH",
        "MASKINPORTEN_JWK",
        "ALTINN_VENDOR_ORGNR",
        "SKATTEETATEN_API_BASE_URL",
        "SKATTEETATEN_FRISTER_API_BASE_URL",
        "SKATTEETATEN_KRAV_API_BASE_URL",
        "SKATTEETATEN_SKATTEKORT_API_BASE_URL",
        "SKATTEETATEN_AMELDING_API_BASE_URL",
        "ADEMICO_CLIENT_ID",
        "ADEMICO_CLIENT_SECRET",
        "ADEMICO_USER",
        "ADEMICO_PASSWORD",
        "ADEMICO_TOKEN",
        "ADEMICO_API_BASE_URL",
        "ADEMICO_WEBHOOK_SECRET",
        "INBOUND_EMAIL_WEBHOOK_SECRET",
        "SERVER_ERROR_NOTIFY_TO",
        "DEVELOPER_MAIL",
        "CLOUDFLARE_ACCOUNT_ID",
        "CLOUDFLARE_EMAIL_TOKEN",
        "SMTP_HOST",
        "MAIL_FROM",
        "EEA_DOC_MAIL_SMTP_HOST",
        "EEA_DOC_MAIL_HTTP_URL",
        "TURNSTILE_SITE_KEY",
        "TURNSTILE_SECRET_KEY",
    ):
        patcher.setenv(name, "")
    # Never run real DNS MX lookups or choke multi-user test fixtures on IP/cooldown
    # limits by default; dedicated guard/rate-limit tests override these explicitly.
    patcher.setenv("MAIL_CHECK_MX", "false")
    patcher.setenv("EMAIL_VERIFICATION_COOLDOWN_SECONDS", "0")
    patcher.setenv("AUTH_REGISTER_MAX_PER_IP_PER_HOUR", "0")
    patcher.setenv("AUTH_PASSWORD_RESET_MAX_PER_IP_PER_HOUR", "0")
    patcher.setenv("INVITATION_MAX_PER_USER_PER_HOUR", "0")
    patcher.setenv("INVITATION_MAX_PER_COMPANY_PER_HOUR", "0")
    patcher.setenv("INVITATION_UNVERIFIED_MAX_PER_HOUR", "0")
    for name in ("ADEMICO_OAUTH2_TOKEN_URL", "ADEMICO_OAUTH2_SCOPE"):
        patcher.delenv(name, raising=False)
    # Never start background Ademico, ZTL, KI billing, notification, or status check loops
    # inside unrelated tests.
    patcher.setenv("PEPPOL_SWEEP_INTERVAL_SECONDS", "0")
    patcher.setenv("ZTL_SWEEP_INTERVAL_SECONDS", "0")
    patcher.setenv("NOTIFICATION_SWEEP_INTERVAL_SECONDS", "0")
    patcher.setenv("STATUS_CHECK_INTERVAL_SECONDS", "0")
    patcher.setenv("PUSH_EXPO_ENABLED", "false")
    for name in (
        "EXPO_ACCESS_TOKEN",
        "APNS_KEY_ID",
        "APNS_TEAM_ID",
        "APNS_BUNDLE_ID",
        "APNS_PRIVATE_KEY_PATH",
        "APNS_PRIVATE_KEY",
    ):
        patcher.setenv(name, "")
    for name in (
        "ZTL_PARTNER_ID",
        "ZTL_CLIENT_ID",
        "ZTL_CLIENT_SECRET",
        "ZTL_SECRET",
        "ZTL_SECRET_KEY_ID",
        "ZTL_TEST_PARTNER_ID",
        "ZTL_TEST_CLIENT_ID",
        "ZTL_TEST_SECRET",
        "ZTL_TEST_SECRET_KEY_ID",
        "ZTL_API_BASE_URL",
        "ZTL_OIDC_BASE_URL",
        "ZTL_OAUTH_SCOPE",
        "ZTL_WEBHOOK_SIGNING_SECRET",
        "ZTL_WEBHOOK_BEARER_TOKEN",
    ):
        patcher.setenv(name, "")
    for name in ("ZTL_ENVIRONMENT", "ZTL_REQUIRE_PAID_PLAN"):
        patcher.delenv(name, raising=False)
    patcher.setenv("KI_BILLING_COMPANY_ID", "")
    patcher.setenv("KI_BILLING_INTERVAL_SECONDS", "0")
    # And no payment provider: KI plans are not on sale unless a test says so,
    # whatever keys the person running the suite has exported.
    patcher.setenv("MOLLIE_TEST_KEY", "")
    patcher.setenv("MOLLIE_LIVE_KEY", "")
    patcher.setenv("MOLLIE_MODE", "test")
    get_settings.cache_clear()
    yield
    patcher.undo()
    get_settings.cache_clear()


@pytest.fixture(scope="session", autouse=True)
def fast_password_hashing() -> Iterator[None]:
    """Use minimal Argon2id cost in tests so auth/boundary suites stay fast.

    Still runs real argon2-cffi Argon2id hashing and verification (salts,
    Unicode NFKC normalisation, decoy checks), without spending 64 MiB and
    ~110 ms on every registration call.
    """
    patcher = pytest.MonkeyPatch()
    patcher.setattr(
        passwords,
        "_HASHER",
        PasswordHasher(time_cost=1, memory_cost=8, parallelism=1),
    )
    passwords._decoy_hash.cache_clear()
    yield
    patcher.undo()
    passwords._decoy_hash.cache_clear()


@pytest.fixture(autouse=True)
def a_cold_ademico_token_cache() -> Iterator[None]:
    """Every test starts with no cached Ademico OAuth2 access token."""
    ademico.reset_token_cache()
    yield
    ademico.reset_token_cache()


@pytest.fixture(autouse=True)
def an_empty_error_recorder() -> Iterator[None]:
    """Every test starts with nothing counted for the error log.

    ``recorder.RECORDER`` is process-wide like the reading cache, and the
    application's lifespan writes what it holds into the test's own database on
    the way out, so a failure one test logged on purpose would otherwise turn up
    in the next test's ``server_error`` table. The operator's quiet hour is
    the recorder's too, and one test's notice must not silence the next one's.
    """
    RECORDER.take()
    RECORDER.notified_at = None
    get_settings.cache_clear()
    yield
    RECORDER.take()
    RECORDER.notified_at = None
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def fresh_key_counters() -> Iterator[None]:
    """Every test counts its keys' requests and refusals from zero.

    The counters live in the process (myntos.auth.agent_keys, rule 10) and are
    keyed by key id, and every test's database hands out id 1 again. Without
    this, the boundary tests' refusals would add up across tests until some
    unrelated test's key was stopped for probing.
    """
    agent_keys.forget_counts()
    auth_rate_limit.reset_auth_rate_limits()
    mail_guard.reset_mail_guard()
    feedback_service.forget_rate_limits()
    client_errors_api.reset_rate_limit()
    passkeys_api.reset_passkey_login_rate_limits()
    autopost_api._preview_calls.clear()
    ext.reset_plugin_test_state()
    faktura_logo._CHILD_SEMAPHORES.clear()
    parter_warnings.clear_cache()
    norgesbank._CACHE.clear()
    altinn_tokens.reset_machine_tokens()
    peppol_sync.reset_sync_throttle()
    ztl.ZTL_CLIENT.clear_caches()
    oidc_providers.reset_clients()
    idporten_client.reset_client()
    maskinporten_client.reset_provider()
    get_storage.cache_clear()
    get_working_store.cache_clear()
    yield
    agent_keys.forget_counts()
    auth_rate_limit.reset_auth_rate_limits()
    mail_guard.reset_mail_guard()
    feedback_service.forget_rate_limits()
    client_errors_api.reset_rate_limit()
    passkeys_api.reset_passkey_login_rate_limits()
    autopost_api._preview_calls.clear()
    ext.reset_plugin_test_state()
    faktura_logo._CHILD_SEMAPHORES.clear()
    parter_warnings.clear_cache()
    norgesbank._CACHE.clear()
    altinn_tokens.reset_machine_tokens()
    peppol_sync.reset_sync_throttle()
    ztl.ZTL_CLIENT.clear_caches()
    oidc_providers.reset_clients()
    idporten_client.reset_client()
    maskinporten_client.reset_provider()
    get_storage.cache_clear()
    get_working_store.cache_clear()


@pytest.fixture(autouse=True)
def no_exchange_rates() -> Iterator[None]:
    """No calls to Norges Bank, for the same reason there are no calls to Løynd.

    The rate lookup is best-effort and silent about failing, so a suite that
    reached the network would pass either way while quietly depending on a
    public API being up and on today's midkurs. Refusing by default makes the
    absence of a rate the tested default; the tests that want a conversion
    supply the rate themselves.
    """
    patcher = pytest.MonkeyPatch()

    async def refuse(currency_code: str, *, on: date) -> norgesbank.Rate:
        raise norgesbank.RateUnavailableError(f"no network in tests ({currency_code} on {on})")

    patcher.setattr(norgesbank, "rate_for", refuse)
    yield
    patcher.undo()


@contextlib.contextmanager
def block_register_lookups() -> Iterator[None]:
    """Patch Brønnøysundregistrene's HTTP client to refuse outbound requests."""
    patcher = pytest.MonkeyPatch()

    def refuse() -> httpx.AsyncClient:
        def unreachable(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no network in tests", request=request)

        return httpx.AsyncClient(transport=httpx.MockTransport(unreachable))

    patcher.setattr(brreg, "_client", refuse)
    try:
        yield
    finally:
        patcher.undo()


@pytest.fixture(autouse=True)
def no_register_lookups(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """No calls to Brønnøysundregistrene, for the reason above.

    Creating a company now reads the register to fill in the næringskode and
    contact details, and confirming one reads it again. Both are best effort and
    swallow a failure, so a suite that reached the network would pass either way
    while quietly depending on Brønnøysund being up, and would spend a real
    round trip in every test that sets up a set of books.

    Refusing by default makes "the register said nothing" the tested default.
    The tests that want an answer install their own transport
    (``brreg_answers`` in test_enhetsregisteret_api.py), which replaces the same
    seam and therefore overrides this.
    """
    del monkeypatch
    with block_register_lookups():
        yield


@pytest.fixture(autouse=True)
def no_peppol_smp_lookups() -> Iterator[None]:
    """No real DNS NAPTR or SMP HTTP lookups during the test suite."""
    patcher = pytest.MonkeyPatch()

    async def no_dns(_hostname: str) -> str | None:
        raise peppol_smp.SmpLookupError("no DNS in tests")

    patcher.setattr(peppol_smp, "_resolve_smp_url", no_dns)
    yield
    patcher.undo()


class RecordingMailer:
    """The mailer every test gets: keeps the messages, sends nothing.

    Installed by default rather than opted into, for the reason
    ``no_register_lookups`` is: this repository's own ``.env`` may hold working
    SMTP credentials, and a suite that used them would mail real people from a
    test run. Nothing here opens a socket.

    ``configured`` and ``fails_with`` are what the tests set to describe a
    deployment that never set up mail, and one whose relay refused the message.
    """

    def __init__(self) -> None:
        self.sent: list[Mail] = []
        self.configured = True
        self.fails_with: str | None = None

    async def send(self, mail: Mail) -> Delivery:
        if not self.configured:
            return Delivery(sent=False)
        if self.fails_with is not None:
            return Delivery(sent=False, error=self.fails_with)
        self.sent.append(mail)
        return Delivery(sent=True)

    @property
    def only(self) -> Mail:
        """The single message sent, asserting that there was exactly one."""
        assert len(self.sent) == 1, f"expected one message, got {len(self.sent)}"
        return self.sent[0]


@pytest.fixture
def outbox() -> RecordingMailer:
    """What the application sent, for the test to read afterwards."""
    return RecordingMailer()


_TEMPLATE_DBS: dict[frozenset[str], Path] = {}


def schema_template_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build and cache a per-worker empty SQLite schema template."""
    ext.load_plugins()
    table_key = frozenset(Base.metadata.tables)
    template = _TEMPLATE_DBS.get(table_key)
    if template is None or not template.exists():
        template_dir = tmp_path_factory.mktemp("schema-template")
        template = template_dir / "template.db"
        sync_engine = sa.create_engine(f"sqlite:///{template}")
        Base.metadata.create_all(sync_engine)
        sync_engine.dispose()
        _TEMPLATE_DBS[table_key] = template
    return template


@pytest.fixture
def database_url(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """A fresh SQLite file per test, cloned from a per-worker schema template."""
    template = schema_template_db(tmp_path_factory)
    path = tmp_path / "myntos-test.db"
    shutil.copyfile(template, path)
    try:
        yield f"sqlite+aiosqlite:///{path}"
    finally:
        path.unlink(missing_ok=True)


_APP_CACHE: dict[tuple[object, ...], FastAPI] = {}


def _cached_test_app() -> FastAPI:
    """Reuse one FastAPI instance per worker for identical app-level settings.

    FastAPI lazily compiles route matchers on first traversal across ~790
    routes (~1.6 s per fresh app). Reusing the app while clearing
    ``dependency_overrides`` and running ``TestClient`` lifespan per test keeps
    every test isolated without recompiling the router thousands of times.
    """
    settings = get_settings()
    plugins = ext.load_plugins()
    key = (
        settings.environment,
        settings.log_level,
        tuple(settings.all_cors_origins),
        settings.operator_key_sha256,
        tuple(plugin.name for plugin in plugins),
    )
    app = _APP_CACHE.get(key)
    if app is None:
        app = create_app()
        _APP_CACHE[key] = app
    return app


@contextlib.contextmanager
def open_test_client(
    database_url: str,
    tmp_path: Path,
    outbox: RecordingMailer,
    *,
    app: FastAPI | None = None,
) -> Iterator[TestClient]:
    """Open a ``TestClient`` bound to an isolated SQLite database and stores."""
    # NullPool closes every aiosqlite connection (and joins its worker thread)
    # on the same event loop when each session closes, instead of keeping idle
    # connections in a queue pool that fail with MissingGreenlet during sync
    # engine teardown or deadlock across event loops.
    engine = create_async_engine(database_url, poolclass=NullPool)

    # SQLite ignores foreign keys unless asked, and half of what the identity
    # schema relies on is ON DELETE behaviour. Synchronous/journal pragmas stay
    # in memory since each test owns an ephemeral temp database.
    @sa.event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA synchronous=OFF")
        cursor.execute("PRAGMA journal_mode=MEMORY")
        cursor.close()

    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def override_session() -> AsyncIterator[AsyncSession]:
        # Mirrors myntos.db.session.get_session: one transaction per request.
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    target_app = _cached_test_app() if app is None else app
    # Snapshot routes because tests like test_server_errors.py and test_cors.py
    # attach ad-hoc routes (sometimes with function-local Pydantic models) onto
    # the cached FastAPI instance. Restoring them on teardown keeps later tests
    # in the same xdist worker from hitting stale ForwardRefs in app.openapi().
    saved_routes = list(target_app.router.routes)
    target_app.dependency_overrides.clear()
    target_app.dependency_overrides[get_session] = override_session
    # Bilag uploads must not land in the developer's repository. A per-test
    # directory also means one test's PDFs cannot be read by another's.
    storage = LocalDocumentStorage(tmp_path / "bilag")
    target_app.dependency_overrides[get_document_storage] = lambda: storage
    # Uploaded SAF-T files and printouts the same, in a directory of their own.
    working = LocalWorkingStore(tmp_path / "working")
    target_app.dependency_overrides[get_working_files] = lambda: working
    target_app.dependency_overrides[get_mailer] = lambda: outbox
    # The SAF-T import works after its request has answered, in sessions of its
    # own: they must open on this database too.
    target_app.dependency_overrides[get_import_sessions] = lambda: session_factory
    try:
        with TestClient(target_app, base_url=TEST_ORIGIN) as test_client:
            yield test_client
    finally:
        if (
            len(target_app.router.routes) != len(saved_routes)
            or target_app.router.routes != saved_routes
        ):
            target_app.router.routes[:] = saved_routes
            target_app.openapi_schema = None
        target_app.dependency_overrides.clear()
        engine.sync_engine.dispose()


@pytest.fixture
def client(database_url: str, tmp_path: Path, outbox: RecordingMailer) -> Iterator[TestClient]:
    with open_test_client(database_url, tmp_path, outbox) as test_client:
        yield test_client


def register(
    client: TestClient,
    email: str = "kari@example.no",
    *,
    full_name: str = "Kari Nordmann",
    organization_name: str | None = None,
    password: str = PASSWORD,
) -> dict[str, Any]:
    """Register an account and return the session response body."""
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": full_name,
            "organization_name": organization_name,
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def invite_to_company(
    client: TestClient,
    company_id: int,
    *,
    email: str,
    role: str = "member",
    full_name: str | None = None,
) -> str:
    """Invite an address to one company's books and return the acceptance token.

    Called as whoever is signed in, who therefore needs ``member:manage`` on
    that company. Access is per company, so there is no way to invite somebody
    to "the account": that is the whole point of
    :class:`~myntos.domain.identity.models.CompanyMembership`.
    """
    payload: dict[str, Any] = {"email": email, "role": role}
    if full_name is not None:
        payload["full_name"] = full_name
    response = write(client, "POST", f"/api/v1/companies/{company_id}/invitations", json=payload)
    assert response.status_code == 201, response.text
    url: str = response.json()["invite_url"]
    return url.split("token=")[1]


def verify_latest_email(client: TestClient, *, email: str | None = None) -> None:
    """Confirm the latest pending verification email from the test outbox (SEC-08/SEC-24)."""
    outbox = client.app.dependency_overrides[get_mailer]()  # type: ignore[attr-defined]
    marker = "/bekreft-epost/#token="
    for mail in reversed(outbox.sent):
        if email is not None and mail.to.lower() != email.lower():
            continue
        if marker in mail.text:
            token = mail.text.split(marker, maxsplit=1)[1].split()[0]
            resp = write(client, "POST", "/api/v1/auth/email/verify", json={"token": token})
            assert resp.status_code == 204, resp.text
            return


def join_company(
    client: TestClient,
    company_id: int,
    *,
    email: str,
    role: str = "member",
    full_name: str = "Ola Nordmann",
) -> dict[str, Any]:
    """Invite somebody to one company, then become them.

    The whole round trip the product actually asks of a colleague: the person
    signed in invites an address, signs out, that address registers an account
    of its own, and accepts. Returns the invitee's session body, and leaves the
    client signed in **as the invitee**, which is what every test using this
    goes on to assert about.

    Their new account has a set of books of its own (signup makes none, so it is
    empty) and exactly one company they can open: the one they were invited to.
    """
    token = invite_to_company(client, company_id, email=email, role=role)
    write(client, "POST", "/api/v1/auth/logout")
    session = register(client, email, full_name=full_name)
    verify_latest_email(client, email=email)
    accepted = write(client, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert accepted.status_code == 200, accepted.text
    body: dict[str, Any] = accepted.json()
    return body or session


ALL_SCOPES = ("read", "write", "post")


@functools.cache
def app_openapi_schema() -> dict[str, Any]:
    """Build the flattened OpenAPI schema once per pytest worker process."""
    return create_app().openapi()


@functools.cache
def _declared_scopes() -> dict[tuple[str, str], str | None]:
    schema = app_openapi_schema()
    return {
        (method.upper(), path): operation.get(KEY_SCOPE_EXTENSION)
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
    }


@functools.cache
def _declared_sends() -> frozenset[tuple[str, str]]:
    schema = app_openapi_schema()
    return frozenset(
        (method.upper(), path)
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        if operation.get(KEY_SEND_EXTENSION) is True
    )


def is_send(method: str, path: str) -> bool:
    """Whether a key's request to the route always waits for its person (``key_send``)."""
    return (method, path) in _declared_sends()


@functools.cache
def _declared_psd2() -> frozenset[tuple[str, str]]:
    schema = app_openapi_schema()
    return frozenset(
        (method.upper(), path)
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        if operation.get(KEY_PSD2_EXTENSION) is True
    )


def is_psd2(method: str, path: str) -> bool:
    """Whether a key's request to the route waits on /godkjenning/ until PSD2 access is enabled."""
    return (method, path) in _declared_psd2()


def assert_key_refused(response: Any, method: str, path: str) -> None:
    """What a key is answered on a route it must not reach (rule 9).

    A route open to keys answers 404, exactly as it does a session: the id is
    not this key's to know about. A route closed to keys answers 403
    ``not_for_agent_keys`` before any id is looked at, which says nothing about
    whether the id exists. Never a 2xx, and never anything else.
    """
    if _declared_scopes()[(method, path)] in (None, "none"):
        assert response.status_code == 403, (
            f"{method} {path} answered {response.status_code} to a key: {response.text[:200]}"
        )
        assert response.json()["code"] == "not_for_agent_keys", response.text[:200]
    else:
        assert response.status_code == 404, (
            f"{method} {path} answered {response.status_code} to a key: {response.text[:200]}"
        )


def connection_key(
    client: TestClient,
    company_id: int,
    *,
    scopes: Sequence[str] = ALL_SCOPES,
    approval_scopes: Sequence[str] = (),
    name: str = "Testagent",
    psd2_read_allowed: bool = False,
) -> str:
    """Switch keys on for a company, as whoever is signed in, and make one.

    Returns the connection key the Tilgang page would show. The person signed
    in needs ``member:manage`` for the switch, which every company's creator
    has; tests about who may switch it do so themselves. Pass
    ``psd2_read_allowed=True`` when a test explicitly exercises direct agent
    calls to Open Banking / PSD2 routes (off by default on every new key).
    """
    switched = write(
        client, "PUT", f"/api/v1/companies/{company_id}/agent-access", json={"enabled": True}
    )
    assert switched.status_code == 200, switched.text
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": name, "scopes": list(scopes), "approval_scopes": list(approval_scopes)},
    )
    assert made.status_code == 201, made.text
    if psd2_read_allowed:
        key_id = int(made.json()["key"]["id"])
        enabled = write(
            client,
            "PUT",
            f"/api/v1/companies/{company_id}/agent-keys/{key_id}/psd2",
            json={"allowed": True},
        )
        assert enabled.status_code == 200, enabled.text
    key: str = made.json()["connection_key"]
    return key


def agent_tokens(client: TestClient, key: str) -> dict[str, Any]:
    """Exchange a connection key, as an agent would, and return the answer."""
    response = client.post(
        "/api/v1/agent/token", json={"grant_type": "connection_key", "connection_key": key}
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def agent_header(
    client: TestClient,
    company_id: int,
    *,
    scopes: Sequence[str] = ALL_SCOPES,
    approval_scopes: Sequence[str] = (),
    psd2_read_allowed: bool = False,
) -> dict[str, str]:
    """An ``Authorization`` header for a fresh key on ``company_id``.

    The whole round trip a person and their agent make: switch on, make the
    key, exchange it. The client stays signed in as the person, so a test can
    go on acting as either; a request carrying this header is the agent, since
    a bearer token is read before the cookie.
    """
    tokens = agent_tokens(
        client,
        connection_key(
            client,
            company_id,
            scopes=scopes,
            approval_scopes=approval_scopes,
            psd2_read_allowed=psd2_read_allowed,
        ),
    )
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def write(client: TestClient, method: str, url: str, **kwargs: Any) -> Any:
    """A state-changing request carrying the ``Origin`` a browser would send.

    Cookie-authenticated writes are origin-checked, so every test write goes
    through here rather than remembering the header at each call site.
    """
    headers = {"Origin": TEST_ORIGIN, **kwargs.pop("headers", {})}
    return client.request(method, url, headers=headers, **kwargs)


def insert_mva_filing(
    client: TestClient,
    company_id: int,
    *,
    year: int,
    index: int,
    status: str = "validert",
    fastsatt: str = "0.00",
    period_type: str = "toMaaneder",
    content_hash: str = "0" * 64,
    validation_xml: str = (
        '<valideringsresultat xmlns="no:skatteetaten:fastsetting:avgift:mva:'
        'valideringsresultat:v1"><avvikVedMeldingslevering>ingen avvik'
        "</avvikVedMeldingslevering></valideringsresultat>"
    ),
    altinn_instance_id: str | None = None,
) -> int:
    """A filing row written straight into the app's database, and its id.

    Through the app's own session factory and on the app's own event loop
    (``client.portal``): the async engine's connections belong to that loop, and
    a second one would deadlock on SQLite. Driving the dependency generator to
    its end is what commits, exactly as a request would.

    For tests that need a filing to exist without standing up ID-porten and
    Skatteetaten's validation to produce one, such as the company wall.
    """
    from myntos.domain.mva.models import MvaFiling

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def insert() -> int:
        sessions = override()
        session = await sessions.__anext__()
        filing = MvaFiling(
            company_id=company_id,
            year=year,
            period_type=period_type,
            period_index=index,
            category="alminnelig",
            status=status,
            reference=str(uuid.uuid4()),
            melding_xml="<mvaMeldingDto/>",
            content_hash=content_hash,
            fastsatt_merverdiavgift=Decimal(fastsatt),
            lines=[],
            validation_status="ingen avvik",
            validation_xml=validation_xml,
            altinn_instance_id=altinn_instance_id,
            documents=[],
        )
        session.add(filing)
        await session.flush()
        filing_id = int(filing.id)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return filing_id

    portal = client.portal
    assert portal is not None, "insert_mva_filing needs the client inside its with-block"
    return portal.call(insert)


def insert_skattemelding_filing(
    client: TestClient,
    company_id: int,
    *,
    year: int,
    status: str = "validert",
    skattemessig_resultat: str = "0.00",
    altinn_instance_id: str | None = None,
) -> int:
    """A skattemelding filing row written straight into the app's database, and its id.

    The MVA helper's reasoning and session handling. The validation answer is
    Skatteetaten's real one from TT02, because reading a filing parses it.
    """
    from myntos.skattemelding.models import SkattemeldingFiling

    validation_xml = (
        Path(__file__).parent / "fixtures" / "skattemelding" / "tt02-validering-314067630-2025.xml"
    ).read_text(encoding="utf-8")
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def insert() -> int:
        sessions = override()
        session = await sessions.__anext__()
        filing = SkattemeldingFiling(
            company_id=company_id,
            year=year,
            status=status,
            melding_id="SKI:755:32858",
            partsnummer=3001570199,
            request_xml="<skattemeldingOgNaeringsspesifikasjonRequest/>",
            content_hash="0" * 64,
            answers={},
            has_auditor=False,
            aarsresultat=Decimal(skattemessig_resultat),
            skattemessig_resultat=Decimal(skattemessig_resultat),
            findings=[],
            validation_status="validertOK",
            validation_xml=validation_xml,
            altinn_instance_id=altinn_instance_id,
            documents=[],
        )
        session.add(filing)
        await session.flush()
        filing_id = int(filing.id)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return filing_id

    portal = client.portal
    assert portal is not None, "insert_skattemelding_filing needs the client inside its with-block"
    return portal.call(insert)


def insert_imported_document(
    client: TestClient, company_id: int, *, content: bytes = b"%PDF-1.7\n%%EOF\n"
) -> int:
    """A document kept from an old program's export, stored and recorded, and its id.

    The bytes go to the app's own document store and the row through the app's
    own session, as in ``insert_mva_filing``. For tests that need one to exist
    without a SAF-T export posted to produce it, such as the company wall.
    """
    import hashlib

    from myntos.saft.models import ImportedDocument

    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def insert() -> int:
        key = await storage.save(
            content=content, filename="kvittering.pdf", content_type="application/pdf"
        )
        sessions = override()
        session = await sessions.__anext__()
        document = ImportedDocument(
            company_id=company_id,
            software="Fiken AS",
            export_name="fiken-komplett.zip",
            path="Bilag/kvittering.pdf",
            filename="kvittering.pdf",
            content_type="application/pdf",
            byte_size=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            storage_key=key,
        )
        session.add(document)
        await session.flush()
        document_id = int(document.id)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return document_id

    portal = client.portal
    assert portal is not None, "insert_imported_document needs the client inside its with-block"
    return portal.call(insert)


_SAMPLE_INCOMING_EHF = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"'
    ' xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"'
    ' xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
    "<cbc:ID>LEV-2026-001</cbc:ID>"
    "<cbc:IssueDate>2026-03-14</cbc:IssueDate>"
    "<cbc:DueDate>2026-03-28</cbc:DueDate>"
    "<cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>"
    "<cac:AccountingSupplierParty><cac:Party>"
    '<cbc:EndpointID schemeID="0192">915933149</cbc:EndpointID>'
    "<cac:PostalAddress><cbc:StreetName>Leverandørveien 1</cbc:StreetName>"
    "<cbc:CityName>Oslo</cbc:CityName><cbc:PostalZone>0155</cbc:PostalZone>"
    "<cac:Country><cbc:IdentificationCode>NO</cbc:IdentificationCode></cac:Country>"
    "</cac:PostalAddress>"
    "<cac:PartyLegalEntity><cbc:RegistrationName>Hemmelig Leverandør AS</cbc:RegistrationName>"
    '<cbc:CompanyID schemeID="0192">915933149</cbc:CompanyID></cac:PartyLegalEntity>'
    "</cac:Party></cac:AccountingSupplierParty>"
    "<cac:PaymentMeans><cbc:PaymentMeansCode>30</cbc:PaymentMeansCode>"
    "<cbc:PaymentID>000123456</cbc:PaymentID>"
    "<cac:PayeeFinancialAccount><cbc:ID>15062033158</cbc:ID></cac:PayeeFinancialAccount>"
    "</cac:PaymentMeans>"
    '<cac:TaxTotal><cbc:TaxAmount currencyID="NOK">250.00</cbc:TaxAmount>'
    '<cac:TaxSubtotal><cbc:TaxableAmount currencyID="NOK">1000.00</cbc:TaxableAmount>'
    '<cbc:TaxAmount currencyID="NOK">250.00</cbc:TaxAmount>'
    "<cac:TaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>25</cbc:Percent>"
    "<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:TaxCategory>"
    "</cac:TaxSubtotal></cac:TaxTotal>"
    "<cac:LegalMonetaryTotal>"
    '<cbc:LineExtensionAmount currencyID="NOK">1000.00</cbc:LineExtensionAmount>'
    '<cbc:TaxExclusiveAmount currencyID="NOK">1000.00</cbc:TaxExclusiveAmount>'
    '<cbc:TaxInclusiveAmount currencyID="NOK">1250.00</cbc:TaxInclusiveAmount>'
    '<cbc:PayableAmount currencyID="NOK">1250.00</cbc:PayableAmount>'
    "</cac:LegalMonetaryTotal>"
    "<cac:InvoiceLine><cbc:ID>1</cbc:ID>"
    '<cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>'
    '<cbc:LineExtensionAmount currencyID="NOK">1000.00</cbc:LineExtensionAmount>'
    "<cac:Item><cbc:Name>Kontorrekvisita</cbc:Name>"
    "<cac:ClassifiedTaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>25</cbc:Percent>"
    "<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:ClassifiedTaxCategory></cac:Item>"
    '<cac:Price><cbc:PriceAmount currencyID="NOK">1000.00</cbc:PriceAmount></cac:Price>'
    "</cac:InvoiceLine></Invoice>"
).encode()


def insert_incoming_ehf(
    client: TestClient,
    company_id: int,
    *,
    raw_xml: bytes = _SAMPLE_INCOMING_EHF,
    transmission_id: str | None = None,
) -> int:
    """An incoming Peppol EHF invoice stored straight into the app's database, and its id."""
    from myntos.core.clock import utc_now
    from myntos.domain.ledger.models import Company
    from myntos.domain.peppol import service as peppol_service

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    tx_id = transmission_id or f"tx-{uuid.uuid4()}"

    async def insert() -> int:
        sessions = override()
        session = await sessions.__anext__()
        company = await session.get(Company, company_id)
        assert company is not None
        document, _ = await peppol_service.store_incoming(
            session,
            company=company,
            transmission_id=tx_id,
            sbdh_transmission_id=None,
            raw_xml=raw_xml,
            received_at=utc_now(),
            fallback_sender="0192:915933149",
        )
        doc_id = int(document.id)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return doc_id

    portal = client.portal
    assert portal is not None, "insert_incoming_ehf needs the client inside its with-block"
    return portal.call(insert)


def insert_incoming_mail(
    client: TestClient,
    company_id: int,
    *,
    sender_email: str = "faktura@leverandor.no",
    subject: str = "Faktura 4201",
    filename: str = "faktura.pdf",
    content: bytes = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n",
) -> int:
    """An incoming e-mail invoice attachment stored straight into the app's database, and its id."""
    import hashlib

    from myntos.core.clock import utc_now
    from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

    async def insert() -> int:
        key = await storage.save(
            content=content,
            filename=filename,
            content_type="application/pdf",
        )
        sessions = override()
        session = await sessions.__anext__()
        doc = IncomingMailDocument(
            company_id=company_id,
            message_id=f"<{uuid.uuid4()}@leverandor.no>",
            attachment_index=0,
            sender_email=sender_email,
            sender_name="Leverandør Faktura",
            envelope_from=sender_email,
            reply_to=None,
            recipient_address="klient@myntos.no",
            subject=subject,
            body_excerpt="Vedlagt følger faktura.",
            spf_result="pass",
            dkim_result="pass",
            dmarc_result="pass",
            filename=filename,
            content_type="application/pdf",
            byte_size=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            storage_key=key,
            status=MailDocumentStatus.NY,
            received_at=utc_now(),
        )
        session.add(doc)
        await session.flush()
        doc_id = int(doc.id)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return doc_id

    portal = client.portal
    assert portal is not None, "insert_incoming_mail needs the client inside its with-block"
    return portal.call(insert)


def insert_aksjonaer_filing(
    client: TestClient,
    company_id: int,
    *,
    year: int = 2026,
    status: str = "bekreftet",
    share_class_code: str = "01",
) -> int:
    """An RF-1086 filing written straight into the app's database, and its id."""
    from myntos.aksjonaer.models import AksjonaerFiling

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def insert() -> int:
        sessions = override()
        session = await sessions.__anext__()
        filing = AksjonaerFiling(
            company_id=company_id,
            share_class_id=None,
            share_class_code=share_class_code,
            year=year,
            status=status,
            hovedskjema_xml="<Skjema/>",
            underskjema_count=1,
            content_hash="0" * 64,
            idempotency_key=str(uuid.uuid4()),
            hovedskjema_id=str(uuid.uuid4()),
            leveranse_referanse="ref-test-1086" if status == "bekreftet" else None,
            dialog_id=str(uuid.uuid4()) if status == "bekreftet" else None,
            forsendelse_id=str(uuid.uuid4()) if status == "bekreftet" else None,
            contact_email="post@example.no",
            contact_name="Test Person",
            findings=[],
        )
        session.add(filing)
        await session.flush()
        filing_id = int(filing.id)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return filing_id

    portal = client.portal
    assert portal is not None, "insert_aksjonaer_filing needs the client inside its with-block"
    return portal.call(insert)


def insert_aarsregnskap_filing(
    client: TestClient,
    company_id: int,
    *,
    year: int = 2026,
    status: str = "laast",
    with_document: bool = True,
) -> int:
    """An årsregnskap (RR-0002) filing written straight into the app's DB, and its id."""
    import hashlib

    from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingDocument

    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def insert() -> int:
        sessions = override()
        session = await sessions.__anext__()
        filing = AarsregnskapFiling(
            company_id=company_id,
            year=year,
            status=status,
            auth_method="systembruker",
            altinn_instance_id=f"50012345/{uuid.uuid4()}",
            hovedskjema_data_id=str(uuid.uuid4()),
            underskjema_data_id=str(uuid.uuid4()),
            altinn_portal_url=f"https://brg.apps.tt02.altinn.no/brg/aarsregnskap-vanlig-202406/#/instance/50012345/{uuid.uuid4()}",
            content_hash="0" * 64,
            aarsresultat=Decimal("100000.00"),
            sum_eiendeler=Decimal("250000.00"),
            sum_egenkapital=Decimal("130000.00"),
            fastsettelsedato=date(year + 1, 5, 15),
            bekreftende_representant="Kari Nordmann",
            hovedskjema_xml="<melding/>",
            underskjema_xml="<melding/>",
            validation_issues=[],
            findings=[],
        )
        session.add(filing)
        await session.flush()
        if with_document:
            xml_bytes = b"<melding/>"
            key = await storage.save(
                content=xml_bytes,
                filename=f"aarsregnskap-{year}-hovedskjema.xml",
                content_type="application/xml",
            )
            session.add(
                AarsregnskapFilingDocument(
                    filing_id=filing.id,
                    document_type="hovedskjema",
                    external_document_id=filing.hovedskjema_data_id,
                    filename=f"aarsregnskap-{year}-hovedskjema.xml",
                    content_type="application/xml",
                    byte_size=len(xml_bytes),
                    sha256=hashlib.sha256(xml_bytes).hexdigest(),
                    storage_key=key,
                )
            )
            await session.flush()
        filing_id = int(filing.id)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return filing_id

    portal = client.portal
    assert portal is not None, "insert_aarsregnskap_filing needs the client inside its with-block"
    return portal.call(insert)


def insert_system_user(
    client: TestClient,
    company_id: int,
    *,
    status: str = "accepted",
    resources: tuple[str, ...] | None = None,
    external_ref: str | None = None,
) -> int:
    """An Altinn 3 systembruker row written straight into the app's DB, and its id."""
    from myntos.core.clock import utc_now
    from myntos.domain.altinn.models import CompanySystemUser
    from myntos.integrations.altinn import systemregister

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    res_list = list(resources) if resources is not None else list(systemregister.SYSTEM_RESOURCES)
    ref = external_ref or f"myntos-{company_id}-{uuid.uuid4().hex[:8]}"

    async def insert() -> int:
        sessions = override()
        session = await sessions.__anext__()
        now = utc_now()
        row = CompanySystemUser(
            company_id=company_id,
            system_id="938193045_myntos",
            external_ref=ref,
            altinn_request_id=str(uuid.uuid4()),
            status=status,
            resources=res_list,
            access_packages=[],
            confirm_url=None,
            requested_by_user_id=None,
            requested_at=now,
            checked_at=now,
            approved_at=now if status == "accepted" else None,
        )
        session.add(row)
        await session.flush()
        row_id = int(row.id)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return row_id

    portal = client.portal
    assert portal is not None, "insert_system_user needs the client inside its with-block"
    return portal.call(insert)


def insert_skattemelding_validation_job(
    client: TestClient,
    company_id: int,
    *,
    year: int = 2025,
    job_id: str | None = None,
    status: str = "completed",
) -> str:
    """An asynchronous skattemelding validation job written directly into the app's DB."""
    from myntos.skattemelding.models import SkattemeldingValidationJob

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    chosen_job_id = job_id or f"job-{company_id}-{uuid.uuid4().hex[:10]}"

    async def insert() -> str:
        sessions = override()
        session = await sessions.__anext__()
        row = SkattemeldingValidationJob(
            company_id=company_id,
            year=year,
            job_id=chosen_job_id,
            status=status,
            melding_id="SKI:755:99999",
            partsnummer=3001570199,
            request_xml="<skattemeldingOgNaeringsspesifikasjonRequest/>",
            content_hash="a" * 64,
            answers={"ytelser_til_aksjonaerer": False, "innsendingstype": "komplett"},
            has_auditor=False,
            forhaandsfastsetting=False,
            aarsresultat=Decimal("100000.00"),
            skattemessig_resultat=Decimal("100000.00"),
            findings=[],
            filing_id=None,
            error="validering feilet" if status == "failed" else None,
        )
        session.add(row)
        await session.flush()
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return chosen_job_id

    portal = client.portal
    assert portal is not None, (
        "insert_skattemelding_validation_job needs the client inside its with-block"
    )
    return portal.call(insert)


def insert_webhook_delivery(
    client: TestClient,
    company_id: int,
    endpoint_id: int,
    *,
    event_type: str = "faktura.utstedt",
    status: str = "failed",
) -> int:
    """A webhook delivery row written directly into the app's DB (offline-safe)."""
    from myntos.domain.webhooks.models import WebhookDelivery

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def insert() -> int:
        sessions = override()
        session = await sessions.__anext__()
        event_id = str(uuid.uuid4())
        row = WebhookDelivery(
            company_id=company_id,
            endpoint_id=endpoint_id,
            event_type=event_type,
            event_id=event_id,
            payload_json=(
                f'{{"company_id":{company_id},"event_id":"{event_id}",'
                f'"event_type":"{event_type}","occurred_at":"2026-03-14T12:00:00+00:00",'
                '"resource_id":"1","resource_type":"invoice"}'
            ),
            status=status,
            attempts=1 if status != "queued" else 0,
            http_status=502 if status == "failed" else None,
            error_code="http_502" if status == "failed" else None,
        )
        session.add(row)
        await session.flush()
        row_id = int(row.id)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return row_id

    portal = client.portal
    assert portal is not None, "insert_webhook_delivery needs the client inside its with-block"
    return portal.call(insert)


def insert_bank_consent(
    client: TestClient,
    company_id: int,
    *,
    status: str = "aktiv",
    bic: str = "DNBANOKK",
) -> int:
    """A PSD2 BankConsent row written directly into the app's DB (offline-safe)."""
    from myntos.domain.bank.payment_models import BankConsent

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def insert() -> int:
        sessions = override()
        session = await sessions.__anext__()
        row = BankConsent(
            company_id=company_id,
            provider="ztl",
            bic=bic,
            bank_name="DNB",
            usage="BUSINESS",
            provider_status="VALID" if status == "aktiv" else "AWAITING_AUTHORIZATION",
            external_consent_id=str(uuid.uuid4()),
            status=status,
            valid_days=180,
            expires_at=utc_now() + timedelta(days=180),
        )
        session.add(row)
        await session.flush()
        row_id = int(row.id)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return row_id

    portal = client.portal
    assert portal is not None, "insert_bank_consent needs the client inside its with-block"
    return portal.call(insert)


def insert_bank_connected_account(
    client: TestClient,
    company_id: int,
    consent_id: int,
    *,
    bban: str = "15062033158",
) -> int:
    """A PSD2 BankConnectedAccount row written directly into the app's DB (offline-safe)."""
    from myntos.domain.bank.payment_models import BankConnectedAccount

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def insert() -> int:
        sessions = override()
        session = await sessions.__anext__()
        row = BankConnectedAccount(
            company_id=company_id,
            consent_id=consent_id,
            provider="ztl",
            external_account_id=str(uuid.uuid4()),
            name="Driftskonto",
            bic="DNBANOKK",
            bban=bban,
            iban=f"NO00{bban}",
            country="NO",
            currency="NOK",
        )
        session.add(row)
        await session.flush()
        row_id = int(row.id)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return row_id

    portal = client.portal
    assert portal is not None, (
        "insert_bank_connected_account needs the client inside its with-block"
    )
    return portal.call(insert)


def insert_bank_payment_instruction(
    client: TestClient,
    company_id: int,
    consent_id: int,
    connected_account_id: int,
    *,
    kind: str = "domestic",
) -> int:
    """A PSD2 BankPaymentInstruction row written directly into the app's DB (offline-safe)."""
    from myntos.domain.bank.payment_models import BankPaymentInstruction

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def insert() -> int:
        sessions = override()
        session = await sessions.__anext__()
        row = BankPaymentInstruction(
            company_id=company_id,
            provider="ztl",
            kind=kind,
            consent_id=consent_id,
            connected_account_id=connected_account_id,
            external_payment_id=str(uuid.uuid4()),
            end_to_end_id=f"E2E-{uuid.uuid4().hex[:12]}",
            source_account="15062033158",
            source_currency="NOK",
            creditor_name="Mottaker AS",
            creditor_account="12345678903",
            creditor_country="NO",
            amount=Decimal("250.00"),
            currency="NOK",
            due_date=utc_now().date(),
            remittance_type="message",
            message="Testbetaling",
            status="Unsigned",
        )
        session.add(row)
        await session.flush()
        row_id = int(row.id)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return row_id

    portal = client.portal
    assert portal is not None, (
        "insert_bank_payment_instruction needs the client inside its with-block"
    )
    return portal.call(insert)
