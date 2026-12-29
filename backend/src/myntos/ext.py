"""Extension points for optional in-process plugins (such as Myntos KI).

Public Myntos holds the accounting engine, tax and VAT logic, SAF-T, Peppol/EHF,
bank reconciliation, payroll/A-melding, and every government integration
(Maskinporten, ID-porten, Altinn, Skatteetaten, Brønnøysund). Proprietary or
deployment-specific capabilities (such as Myntos's built-in KI assistant,
document intelligence, KI-revisor, and commercial plan quotas) plug into the
same FastAPI process through Python's standard ``importlib.metadata`` entry
points under group ``"myntos.plugins"``.

Design rules:
- Core modules never import a plugin package. They call the thin dispatch
  helpers in this module, each of which has a safe no-op default when no plugin
  is installed, so public Myntos runs, migrates, and passes its entire test
  suite standalone.
- Plugins may import core domain services, ORM models, and dependencies
  directly, sharing the same database session, authentication plane, and
  company-isolation checks without an extra network hop.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from fastapi import APIRouter, FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

if TYPE_CHECKING:
    from myntos.core.config import Settings
    from myntos.core.mail import Mailer
    from myntos.domain.ledger.models import Company
    from myntos.storage.base import DocumentStorage
    from myntos.storage.working import WorkingStore

logger = logging.getLogger(__name__)

PLUGIN_ENTRY_POINT_GROUP = "myntos.plugins"

ApprovalTargetResolver = Callable[[AsyncSession, "Company", str, int], Awaitable[str]]


@dataclass(frozen=True)
class PluginLifespanContext:
    """Shared runtime dependencies handed to plugins during app lifespan."""

    app: FastAPI
    loop: asyncio.AbstractEventLoop
    sessions: Callable[[], async_sessionmaker[AsyncSession]]
    storage: Callable[[], DocumentStorage]
    working: Callable[[], WorkingStore]
    mailer: Mailer


@dataclass(frozen=True)
class MailPdfReading:
    """Structured header fields read from an incoming PDF invoice for autopost."""

    seller_name: str | None = None
    orgnrs: tuple[str, ...] = ()
    currency_code: str | None = None
    gross_amount: Decimal | None = None
    net_amount: Decimal | None = None
    vat_amount: Decimal | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    invoice_number: str | None = None
    is_credit_note: bool = False
    item_text: str | None = None
    vat_rate: Decimal | None = None
    printed_rates: tuple[Decimal, ...] = ()
    buyer_name: str | None = None
    buyer_orgnr: str | None = None
    buyer_mismatch: bool = False


@dataclass(frozen=True)
class BrandConfig:
    """Deployment brand identity for outbound emails, OpenAPI metadata, and feeds.

    Defaults to Myntos. A white-label or sibling product plugin may override
    this via :meth:`MyntosPlugin.brand_config` without modifying core code.
    """

    name: str = "Myntos"
    legal_entity: str = "Myntos"
    public_api_url: str = "https://api.myntos.no"
    website_url: str = "https://myntos.no"
    contact_email: str = "kontakt@myntos.no"
    # Optional public review URL (e.g. Trustpilot) appended as a quiet footer
    # note in direct feedback replies. Defaults to None on the dataclass so
    # sibling or white-label brand plugins never inherit Myntos's review page
    # unless they explicitly set their own.
    trustpilot_url: str | None = None
    logo_cid: str = "myntos-logo"
    logo_width: int = 48
    ink_color: str = "#1c1f1e"
    accent_color: str = "#0f8a68"
    button_color: str = "#1b6b4a"
    logo_png_loader: Callable[[], bytes] | None = None
    logo_jpeg_loader: Callable[[], bytes] | None = None
    mobile_scheme: str = "myntos"
    mobile_bundle_id: str = "no.myntos.app"
    # Supported UI/API response languages for this brand. Norwegian Bokmål
    # ("nb") is always included; single-language deployments may restrict this
    # to ("nb",) so stray browser Accept-Language headers never switch responses
    # or prompts into an unsupported language.
    supported_languages: tuple[str, ...] = ("nb", "en")


@dataclass(frozen=True)
class CompanyCreationOptions:
    """Optional subscription/agreement fields passed on ``POST /api/v1/companies``.

    Core Myntos ignores these by default; a commercial product plugin may
    validate them before creation and activate an initial subscription inside
    the same database transaction.
    """

    plan: str | None = None
    billing_interval: str = "monthly"
    terms_accepted: bool = False
    billing_email: str | None = None
    is_test: bool = False


@dataclass(frozen=True)
class EhfPlanPolicy:
    """Monthly Peppol EHF fair-use cap derived from a deployment's plan plugin.

    When no plan plugin is installed (self-hosted core), ``limit`` is ``None``
    meaning unlimited.
    """

    plan_code: str | None = None
    plan_label: str | None = None
    limit: int | None = None


@dataclass(frozen=True)
class OpenBankingPlanPolicy:
    """Subscription policy for live PSD2 Open Banking access.

    Self-hosted core installations without a commercial plan plugin default to
    ``allowed=True`` so operators supplying their own ZTL credentials can
    connect freely. Commercial deployments with a plan plugin can restrict
    production PSD2 access to paid tiers because aggregator onboarding carries
    a recurring per-company fee.
    """

    allowed: bool = True
    plan_code: str | None = None
    plan_label: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class OperatorTierCount:
    """Open companies grouped under one tier in ``GET /api/v1/drift/statistikk``."""

    code: str
    name: str
    companies: int
    canceling: int


@dataclass(frozen=True)
class OperatorKiAnalysisWindow:
    """Aggregate KI analysis run counts for one rolling time window (24h, 7d or 30d)."""

    total: int
    by_kind: dict[str, int]
    by_status: dict[str, int]
    tokens_total: int
    tokens_charged: int


@dataclass(frozen=True)
class OperatorKiAnalysisSnapshot:
    """Deployment-wide KI analysis counts for ``GET /api/v1/drift/statistikk``."""

    last_24h: OperatorKiAnalysisWindow
    last_7d: OperatorKiAnalysisWindow
    last_30d: OperatorKiAnalysisWindow
    tokens_total: int
    tokens_charged: int
    failures_by_code: dict[str, int]
    dropped_paragraphs: int
    dyp_reports: int
    revisor_reports: int


@runtime_checkable
class MyntosPlugin(Protocol):
    """Contract implemented by an in-process Myntos plugin.

    Subclass :class:`BaseMyntosPlugin` to inherit safe no-op defaults for every
    optional hook.
    """

    name: str
    priority: int
    logger_prefixes: tuple[str, ...]
    source_prefixes: tuple[str, ...]
    #: Switches one plugin sets to leave out a part of another plugin's KI:
    #: the chat routes (it brings its own), a company's choice of its own KI
    #: provider, and the KI-revisor runs and reports.
    replaces_ki_router: bool
    disables_ki_backend: bool
    disables_ki_revisor: bool

    def register_models(self) -> None: ...

    def on_plugins_loaded(self) -> None: ...

    def brand_config(self) -> BrandConfig | None: ...

    def register_errors(
        self,
    ) -> tuple[tuple[type[Exception], ...], dict[type[Exception], int]]: ...

    def register_routers(self, router: APIRouter) -> None: ...

    def small_body_rules(self) -> tuple[tuple[re.Pattern[str], int], ...]: ...

    def validate_settings(self, settings: Settings) -> None: ...

    def start_lifespan_tasks(
        self, ctx: PluginLifespanContext
    ) -> tuple[tuple[str, asyncio.Task[object], bool], ...]: ...

    async def run_daily_maintenance(self, ctx: PluginLifespanContext) -> None: ...

    def reset_test_state(self) -> None: ...

    def health_features(self) -> dict[str, bool]: ...

    async def has_custom_ki_backend(self, db: AsyncSession, company_id: int) -> bool: ...

    def invoice_drafting_config(self) -> tuple[bool, int] | None: ...

    def interpret_mail_pdf(
        self,
        text: str,
        *,
        today: date,
        title: str,
        own_orgnr: str | None,
    ) -> MailPdfReading | None: ...

    async def classify_autopost_line(
        self,
        db: AsyncSession,
        company_id: int,
        *,
        system: str,
        prompt: str,
        max_tokens: int,
    ) -> str | None: ...

    async def complete_structured_extraction(
        self,
        db: AsyncSession,
        company_id: int,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 2400,
    ) -> str | None: ...

    async def analyze_mottak_document(
        self,
        db: AsyncSession,
        storage: DocumentStorage,
        *,
        company_id: int,
        mail_id: int,
        level: str | None = None,
    ) -> bool: ...

    async def ehf_plan_policy(
        self, db: AsyncSession, company_id: int, *, now: datetime
    ) -> EhfPlanPolicy | None: ...

    async def open_banking_plan_policy(
        self, db: AsyncSession, company_id: int, *, now: datetime
    ) -> OpenBankingPlanPolicy | None: ...

    async def record_peppol_ehf_usage(self, db: AsyncSession, *, company_id: int) -> None: ...

    def approval_target_resolvers(self) -> dict[str, ApprovalTargetResolver]: ...

    def approval_fallback_labels(self) -> dict[str, str]: ...

    async def on_user_erasure(self, db: AsyncSession, *, user_id: int) -> None: ...

    async def on_company_close(
        self, db: AsyncSession, *, company_id: int, now: datetime
    ) -> None: ...

    async def collect_company_storage_keys(
        self, db: AsyncSession, *, company_id: int
    ) -> list[str]: ...

    async def collect_working_storage_keys(self, db: AsyncSession) -> list[str]: ...

    def validate_company_creation(self, *, options: CompanyCreationOptions) -> None: ...

    async def on_company_created(
        self,
        db: AsyncSession,
        *,
        company: Company,
        user_id: int,
        user_email: str,
        options: CompanyCreationOptions,
        storage: DocumentStorage | None = None,
        mailer: Mailer | None = None,
    ) -> None: ...

    async def on_identity_prune(self, db: AsyncSession, *, now: datetime) -> int: ...

    async def operator_tier_counts(
        self, db: AsyncSession, *, active_companies: int, now: datetime
    ) -> tuple[OperatorTierCount, ...] | None: ...

    async def operator_ki_analysis_stats(
        self, db: AsyncSession, *, now: datetime
    ) -> OperatorKiAnalysisSnapshot | None: ...


class BaseMyntosPlugin:
    """Convenience base class with safe no-op defaults for every plugin hook."""

    name: str = "unnamed"
    priority: int = 0
    logger_prefixes: tuple[str, ...] = ()
    source_prefixes: tuple[str, ...] = ()
    replaces_ki_router: bool = False
    disables_ki_backend: bool = False
    disables_ki_revisor: bool = False

    def register_models(self) -> None:
        return None

    def on_plugins_loaded(self) -> None:
        return None

    def brand_config(self) -> BrandConfig | None:
        return None

    def register_errors(
        self,
    ) -> tuple[tuple[type[Exception], ...], dict[type[Exception], int]]:
        return ((), {})

    def register_routers(self, router: APIRouter) -> None:
        del router

    def small_body_rules(self) -> tuple[tuple[re.Pattern[str], int], ...]:
        return ()

    def validate_settings(self, settings: Settings) -> None:
        del settings

    def start_lifespan_tasks(
        self, ctx: PluginLifespanContext
    ) -> tuple[tuple[str, asyncio.Task[object], bool], ...]:
        del ctx
        return ()

    async def run_daily_maintenance(self, ctx: PluginLifespanContext) -> None:
        del ctx

    def reset_test_state(self) -> None:
        return None

    def health_features(self) -> dict[str, bool]:
        return {}

    async def has_custom_ki_backend(self, db: AsyncSession, company_id: int) -> bool:
        del db, company_id
        return False

    def invoice_drafting_config(self) -> tuple[bool, int] | None:
        return None

    def interpret_mail_pdf(
        self,
        text: str,
        *,
        today: date,
        title: str,
        own_orgnr: str | None,
    ) -> MailPdfReading | None:
        del text, today, title, own_orgnr
        return None

    async def classify_autopost_line(
        self,
        db: AsyncSession,
        company_id: int,
        *,
        system: str,
        prompt: str,
        max_tokens: int,
    ) -> str | None:
        del db, company_id, system, prompt, max_tokens
        return None

    async def complete_structured_extraction(
        self,
        db: AsyncSession,
        company_id: int,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 2400,
    ) -> str | None:
        del db, company_id, system, prompt, max_tokens
        return None

    async def analyze_mottak_document(
        self,
        db: AsyncSession,
        storage: DocumentStorage,
        *,
        company_id: int,
        mail_id: int,
        level: str | None = None,
    ) -> bool:
        del db, storage, company_id, mail_id, level
        return False

    async def ehf_plan_policy(
        self, db: AsyncSession, company_id: int, *, now: datetime
    ) -> EhfPlanPolicy | None:
        del db, company_id, now
        return None

    async def open_banking_plan_policy(
        self, db: AsyncSession, company_id: int, *, now: datetime
    ) -> OpenBankingPlanPolicy | None:
        del db, company_id, now
        return None

    async def record_peppol_ehf_usage(self, db: AsyncSession, *, company_id: int) -> None:
        del db, company_id

    def approval_target_resolvers(self) -> dict[str, ApprovalTargetResolver]:
        return {}

    def approval_fallback_labels(self) -> dict[str, str]:
        return {}

    async def on_user_erasure(self, db: AsyncSession, *, user_id: int) -> None:
        del db, user_id

    async def on_company_close(self, db: AsyncSession, *, company_id: int, now: datetime) -> None:
        del db, company_id, now

    async def collect_company_storage_keys(self, db: AsyncSession, *, company_id: int) -> list[str]:
        del db, company_id
        return []

    async def collect_working_storage_keys(self, db: AsyncSession) -> list[str]:
        del db
        return []

    def validate_company_creation(self, *, options: CompanyCreationOptions) -> None:
        del options

    async def on_company_created(
        self,
        db: AsyncSession,
        *,
        company: Company,
        user_id: int,
        user_email: str,
        options: CompanyCreationOptions,
        storage: DocumentStorage | None = None,
        mailer: Mailer | None = None,
    ) -> None:
        del db, company, user_id, user_email, options, storage, mailer

    async def on_identity_prune(self, db: AsyncSession, *, now: datetime) -> int:
        del db, now
        return 0

    async def operator_tier_counts(
        self, db: AsyncSession, *, active_companies: int, now: datetime
    ) -> tuple[OperatorTierCount, ...] | None:
        del db, active_companies, now
        return None

    async def operator_ki_analysis_stats(
        self, db: AsyncSession, *, now: datetime
    ) -> OperatorKiAnalysisSnapshot | None:
        del db, now
        return None


_plugins: list[MyntosPlugin] = []
_discovered: bool = False


def load_plugins() -> tuple[MyntosPlugin, ...]:
    """Discover and cache installed ``myntos.plugins`` entry points (idempotent)."""
    global _discovered
    if not _discovered:
        prior_plugins = list(_plugins)
        _discovered = True
        try:
            eps = sorted(
                importlib.metadata.entry_points(group=PLUGIN_ENTRY_POINT_GROUP),
                key=lambda ep: ep.name,
            )
            seen_names = {plugin.name for plugin in _plugins}
            for ep in eps:
                loaded = ep.load()
                plugin = loaded() if callable(loaded) else loaded
                if not isinstance(plugin, MyntosPlugin):
                    raise TypeError(
                        f"Entry point {ep.name!r} in group {PLUGIN_ENTRY_POINT_GROUP!r} "
                        f"did not resolve to a MyntosPlugin (got {type(plugin).__name__})"
                    )
                if plugin.name not in seen_names:
                    _plugins.append(plugin)
                    seen_names.add(plugin.name)
                    plugin.register_models()
                    logger.info("Loaded Myntos plugin %s", plugin.name)
            _plugins.sort(key=lambda p: (p.priority, p.name))
            for plugin in tuple(_plugins):
                plugin.on_plugins_loaded()
        except BaseException:
            _plugins[:] = prior_plugins
            _discovered = False
            raise
    return tuple(_plugins)


def register_plugin(plugin: MyntosPlugin) -> None:
    """Explicitly register a plugin (used by tests and programmatic embedding)."""
    if any(existing.name == plugin.name for existing in _plugins):
        return
    prior_plugins = list(_plugins)
    _plugins.append(plugin)
    _plugins.sort(key=lambda p: (p.priority, p.name))
    try:
        plugin.register_models()
        plugin.on_plugins_loaded()
    except BaseException:
        _plugins[:] = prior_plugins
        raise


def loaded_plugins() -> tuple[MyntosPlugin, ...]:
    """Return every loaded plugin, triggering entry-point discovery on first call."""
    return load_plugins()


def clear_plugins() -> None:
    """Reset the plugin registry (for unit tests only)."""
    global _discovered
    _plugins.clear()
    _discovered = False


# --- Typed dispatch helpers called by core modules ----------------------------------


_DEFAULT_BRAND = BrandConfig(
    trustpilot_url="https://no.trustpilot.com/review/myntos.no",
)


def brand() -> BrandConfig:
    """Return the active deployment's brand identity (highest-priority plugin wins)."""
    for plugin in reversed(loaded_plugins()):
        cfg = plugin.brand_config()
        if cfg is not None:
            return cfg
    return _DEFAULT_BRAND


def reset_plugin_test_state() -> None:
    for plugin in loaded_plugins():
        plugin.reset_test_state()


def health_features() -> dict[str, bool]:
    merged: dict[str, bool] = {}
    for plugin in loaded_plugins():
        merged.update(plugin.health_features())
    return merged


def has_ki_plugin() -> bool:
    """Return True when a loaded plugin provides KI capabilities."""
    return bool(health_features().get("ki"))


async def analyze_mottak_document(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company_id: int,
    mail_id: int,
    level: str | None = None,
) -> bool:
    """Run optional plugin auto-KI analysis for one Mottatt ``ny`` document.

    Highest-priority plugin wins.
    """
    for plugin in reversed(loaded_plugins()):
        if await plugin.analyze_mottak_document(
            db, storage, company_id=company_id, mail_id=mail_id, level=level
        ):
            return True
    return False


async def has_custom_ki_backend(db: AsyncSession, company_id: int) -> bool:
    plugins = loaded_plugins()
    if any(plugin.disables_ki_backend for plugin in plugins):
        return False
    for plugin in reversed(plugins):
        if await plugin.has_custom_ki_backend(db, company_id):
            return True
    return False


def invoice_drafting_config() -> tuple[bool, int]:
    """Return ``(ai_available, ai_max_chars)`` for ``GET /faktura/katalog``.

    Highest-priority plugin wins.
    """
    for plugin in reversed(loaded_plugins()):
        cfg = plugin.invoice_drafting_config()
        if cfg is not None:
            return cfg
    return (False, 0)


def interpret_mail_pdf(
    text: str, *, today: date, title: str, own_orgnr: str | None
) -> MailPdfReading | None:
    for plugin in reversed(loaded_plugins()):
        reading = plugin.interpret_mail_pdf(text, today=today, title=title, own_orgnr=own_orgnr)
        if reading is not None:
            return reading
    return None


async def classify_autopost_line(
    db: AsyncSession,
    company_id: int,
    *,
    system: str,
    prompt: str,
    max_tokens: int = 220,
) -> str | None:
    for plugin in reversed(loaded_plugins()):
        raw = await plugin.classify_autopost_line(
            db, company_id, system=system, prompt=prompt, max_tokens=max_tokens
        )
        if raw is not None:
            return raw
    return None


async def complete_structured_extraction(
    db: AsyncSession,
    company_id: int,
    *,
    system: str,
    prompt: str,
    max_tokens: int = 2400,
) -> str | None:
    """Optional interactive structured-extraction completion (highest-priority plugin wins)."""
    for plugin in reversed(loaded_plugins()):
        raw = await plugin.complete_structured_extraction(
            db, company_id, system=system, prompt=prompt, max_tokens=max_tokens
        )
        if raw is not None:
            return raw
    return None


async def ehf_plan_policy(db: AsyncSession, company_id: int, *, now: datetime) -> EhfPlanPolicy:
    """Return the active EHF plan policy (highest-priority plugin wins)."""
    for plugin in reversed(loaded_plugins()):
        policy = await plugin.ehf_plan_policy(db, company_id, now=now)
        if policy is not None:
            return policy
    return EhfPlanPolicy()


async def open_banking_plan_policy(
    db: AsyncSession, company_id: int, *, now: datetime
) -> OpenBankingPlanPolicy:
    """Return the active Open Banking / PSD2 plan policy (highest-priority plugin wins)."""
    for plugin in reversed(loaded_plugins()):
        policy = await plugin.open_banking_plan_policy(db, company_id, now=now)
        if policy is not None:
            return policy
    return OpenBankingPlanPolicy()


async def record_peppol_ehf_usage(db: AsyncSession, *, company_id: int) -> None:
    for plugin in loaded_plugins():
        await plugin.record_peppol_ehf_usage(db, company_id=company_id)


def approval_target_resolvers() -> dict[str, ApprovalTargetResolver]:
    resolvers: dict[str, ApprovalTargetResolver] = {}
    for plugin in loaded_plugins():
        resolvers.update(plugin.approval_target_resolvers())
    return resolvers


def approval_fallback_labels() -> dict[str, str]:
    labels: dict[str, str] = {}
    for plugin in loaded_plugins():
        labels.update(plugin.approval_fallback_labels())
    return labels


async def on_user_erasure(db: AsyncSession, *, user_id: int) -> None:
    for plugin in loaded_plugins():
        await plugin.on_user_erasure(db, user_id=user_id)


async def on_company_close(db: AsyncSession, *, company_id: int, now: datetime) -> None:
    for plugin in loaded_plugins():
        await plugin.on_company_close(db, company_id=company_id, now=now)


async def collect_company_storage_keys(db: AsyncSession, *, company_id: int) -> list[str]:
    """Collect plugin-owned ``DocumentStorage`` keys to delete when a company is purged."""
    keys: list[str] = []
    for plugin in loaded_plugins():
        keys.extend(await plugin.collect_company_storage_keys(db, company_id=company_id))
    return keys


async def collect_working_storage_keys(db: AsyncSession) -> list[str]:
    """Collect plugin-owned ``WorkingStore`` keys that must survive orphan sweeps."""
    keys: list[str] = []
    for plugin in loaded_plugins():
        keys.extend(await plugin.collect_working_storage_keys(db))
    return keys


def validate_company_creation(*, options: CompanyCreationOptions) -> None:
    for plugin in loaded_plugins():
        plugin.validate_company_creation(options=options)


async def on_company_created(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    user_email: str,
    options: CompanyCreationOptions,
    storage: DocumentStorage | None = None,
    mailer: Mailer | None = None,
) -> None:
    for plugin in loaded_plugins():
        await plugin.on_company_created(
            db,
            company=company,
            user_id=user_id,
            user_email=user_email,
            options=options,
            storage=storage,
            mailer=mailer,
        )


async def on_identity_prune(db: AsyncSession, *, now: datetime) -> int:
    total = 0
    for plugin in loaded_plugins():
        total += await plugin.on_identity_prune(db, now=now)
    return total


async def operator_tier_counts(
    db: AsyncSession, *, active_companies: int, now: datetime
) -> tuple[OperatorTierCount, ...]:
    """Deployment tier breakdown for ``/drift/statistikk`` (highest-priority plugin wins)."""
    for plugin in reversed(loaded_plugins()):
        tiers = await plugin.operator_tier_counts(db, active_companies=active_companies, now=now)
        if tiers is not None:
            return tiers
    return (OperatorTierCount(code="free", name="Gratis", companies=active_companies, canceling=0),)


def _empty_ki_analysis_window() -> OperatorKiAnalysisWindow:
    return OperatorKiAnalysisWindow(
        total=0,
        by_kind={},
        by_status={},
        tokens_total=0,
        tokens_charged=0,
    )


async def operator_ki_analysis_stats(
    db: AsyncSession, *, now: datetime
) -> OperatorKiAnalysisSnapshot:
    """Deployment KI analysis metrics for ``/drift/statistikk`` (highest-priority plugin wins)."""
    for plugin in reversed(loaded_plugins()):
        snapshot = await plugin.operator_ki_analysis_stats(db, now=now)
        if snapshot is not None:
            return snapshot
    return OperatorKiAnalysisSnapshot(
        last_24h=_empty_ki_analysis_window(),
        last_7d=_empty_ki_analysis_window(),
        last_30d=_empty_ki_analysis_window(),
        tokens_total=0,
        tokens_charged=0,
        failures_by_code={},
        dropped_paragraphs=0,
        dyp_reports=0,
        revisor_reports=0,
    )
