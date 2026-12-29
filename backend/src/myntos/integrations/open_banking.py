"""Pluggable Open Banking / PSD2 connector framework (ZTL, Aritma, Neonomics).

Provides:
1. :class:`OpenBankingProvider` protocol and a provider registry for Norwegian
   PSD2 AIS/PIS aggregators (``ztl``, ``aritma``, ``neonomics``).
2. Consent lifecycle tracking via :class:`~myntos.domain.bank.payment_models.BankConsent`
   with 90/180-day PSD2 RTS renewal reminders.
3. Pure adapter (:func:`provider_transaction_to_parsed_entry`) translating
   provider transactions straight into :class:`~myntos.domain.bank.camt.ParsedEntry`
   so live bank feeds share the exact deduplication and reconciliation pipeline
   as ``camt.053`` imports once provider credentials are added to ``.env``.

Logging uses ``%s`` formatting (never f-strings) and never emits secrets or PII.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlparse

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth.company_2fa import assert_company_2fa_satisfied
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.auth.sessions import is_live as session_is_live
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.core.i18n import current_language
from myntos.db.session import release_db_before_io
from myntos.domain.bank import camt
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingNotConfiguredError,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    OpenBankingProviderCode,
)
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import AccountDisabledError
from myntos.domain.identity.models import CompanyMembership, User, UserSession
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import BankAccountNotFoundError, CompanyNotFoundError
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations._open_banking_health import (
    ConnectedAccountRef as ConnectedAccountRef,
)
from myntos.integrations._open_banking_health import (
    ConsentHealth as ConsentHealth,
)
from myntos.integrations._open_banking_health import (
    consent_was_granted as consent_was_granted,
)
from myntos.integrations._open_banking_health import (
    evaluate_company_consents as evaluate_company_consents,
)
from myntos.integrations._open_banking_health import (
    evaluate_consent_health as evaluate_consent_health,
)

logger = logging.getLogger(__name__)
_PG_INT32_MAX = 2_147_483_647


async def _reverify_consent_post_io(
    db: AsyncSession,
    *,
    company_id: int,
    user_id: int | None,
    session_id: int | None = None,
    lock: bool = True,
) -> Company:
    """Acquire canonical ``User -> Company`` locks and re-verify live caller/2FA/open company.

    Called after external PSD2 consent HTTP I/O when no richer route-level
    ``post_io_verify`` callback was supplied so a concurrently closed company,
    deactivated user, revoked session, demoted/removed member, or newly enabled
    mandatory 2FA policy can never persist a new :class:`BankConsent`.
    """
    fresh_user: User | None = None
    live_session: UserSession | None = None
    if user_id is not None:
        user_stmt = select(User).where(User.id == user_id).execution_options(populate_existing=True)
        if lock:
            user_stmt = user_stmt.with_for_update(key_share=True)
        fresh_user = await db.scalar(user_stmt)
        if fresh_user is None or not fresh_user.is_active or fresh_user.deleted_at is not None:
            raise AccountDisabledError("kontoen er deaktivert")
        if session_id is not None:
            live_session = await db.scalar(
                select(UserSession)
                .where(UserSession.id == session_id, UserSession.user_id == fresh_user.id)
                .execution_options(populate_existing=True)
            )
            if live_session is None or not session_is_live(live_session, now=utc_now()):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Not signed in." if current_language() == "en" else "ikke innlogget",
                    headers={"WWW-Authenticate": "Bearer"},
                )

    company_stmt = (
        select(Company)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if lock:
        company_stmt = company_stmt.with_for_update(key_share=True)
    fresh_company = await db.scalar(company_stmt)
    if fresh_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    require_non_test_company(fresh_company, feature="Automatisk bankkobling (PSD2)")

    if fresh_user is not None:
        membership = await db.scalar(
            select(CompanyMembership)
            .where(
                CompanyMembership.company_id == fresh_company.id,
                CompanyMembership.user_id == fresh_user.id,
            )
            .execution_options(populate_existing=True)
        )
        if membership is None:
            raise CompanyNotFoundError("finner ikke selskapet")
        require_permission(membership.role, Permission.ORGANIZATION_MANAGE)
        await db.scalar(
            select(CompanySecurityPolicy)
            .where(CompanySecurityPolicy.company_id == fresh_company.id)
            .execution_options(populate_existing=True)
        )
        await assert_company_2fa_satisfied(db, fresh_company, fresh_user, session=live_session)

    return fresh_company


@dataclass(frozen=True)
class ProviderStatus:
    """Runtime availability and configuration requirements of one PSD2 provider."""

    code: str
    display_name: str
    configured: bool
    default_valid_days: int
    required_env_vars: tuple[str, ...]
    status_message: str


@dataclass(frozen=True)
class ConsentInitiationResult:
    """Result returned by a PSD2 aggregator when starting a BankID/SCA consent flow."""

    provider: str
    external_consent_id: str
    consent_url: str
    expires_at: datetime


@runtime_checkable
class OpenBankingScaChallenge(Protocol):
    """Provider-agnostic SCA challenge (redirect URL or QR payload) from a PSD2 flow."""

    @property
    def sca_type(self) -> str: ...

    @property
    def url(self) -> str | None: ...

    @property
    def qr_image(self) -> str | None: ...

    @property
    def qr_code(self) -> str | None: ...

    @property
    def qr_type(self) -> str | None: ...


@dataclass(frozen=True)
class ProviderTransaction:
    """One booked bank transaction returned by an Open Banking AIS endpoint."""

    booking_date: date
    value_date: date | None
    amount: Decimal
    direction: CashFlowDirection
    currency: str
    counterparty_name: str | None = None
    remittance: str | None = None
    kid: str | None = None
    end_to_end_id: str | None = None
    provider_reference: str | None = None
    additional_info: str | None = None


@runtime_checkable
class OpenBankingProvider(Protocol):
    """Protocol implemented by every Open Banking / PSD2 bank aggregator."""

    code: str
    display_name: str
    statement_format: str
    default_valid_days: int

    @property
    def required_env_vars(self) -> tuple[str, ...]:
        """Environment variable names required to activate this provider."""
        ...

    def is_configured(self) -> bool:
        """True when all required deployment credentials are set in environment variables."""
        ...

    def runtime_environment(self) -> str:
        """Active runtime environment label (``sandbox`` or ``production``)."""
        ...

    def webhook_configured(self) -> bool:
        """True when inbound provider webhook verification credentials are configured."""
        ...

    def configuration_hint(self) -> str:
        """Norwegian guidance explaining which environment variables activate this provider."""
        ...

    async def initiate_consent(
        self,
        *,
        company_orgnr: str | None,
        redirect_uri: str,
        bank_account: str | None = None,
        valid_days: int = 180,
    ) -> ConsentInitiationResult:
        """Start a PSD2 account-information consent session at the aggregator."""
        ...

    async def create_company_consent(
        self,
        db: AsyncSession,
        *,
        company: Company,
        redirect_uri: str,
        bank_account_id: int | None,
        valid_days: int = 180,
        user_id: int | None = None,
        bic: str | None = None,
        bank_user_id: str | None = None,
        psu: Any = None,
        country_code: str = "NO",
        bank_branch: str | None = None,
        usage: str = "BUSINESS",
        preferred_sca_method: str = "Redirect",
        organization_number_override: str | None = None,
        session_id: int | None = None,
        post_io_verify: Callable[[bool], Awaitable[None]] | None = None,
    ) -> tuple[BankConsent, ConsentHealth, Any]:
        """Create and persist a company PSD2 consent, returning optional SCA challenge metadata."""
        ...

    async def cancel_company_subscription(
        self, *, country_code: str, organization_number: str
    ) -> None:
        """Cancel per-company billing/subscription at the aggregator on company closure."""
        ...

    async def fetch_transactions(
        self,
        *,
        external_consent_id: str,
        account_number: str,
        from_date: date,
        to_date: date,
    ) -> list[ProviderTransaction]:
        """Fetch booked transactions for ``account_number`` over ``[from_date, to_date]``."""
        ...


class ZtlOpenBankingProvider:
    """ZTL Payment: Norwegian ERP Open Banking (PSD2 AIS/PIS) aggregator.

    Uses ZTL API V2 (OAuth 2.0 client credentials + ``/onboarding``,
    ``/api/v2/consents``, ``/api/v2/accounts``, ``/api/v2/payments``,
    ``/api/v2/payroll``) via :mod:`myntos.integrations.ztl`.

    Direct legacy ``/v1/consents`` / ``X-Client-Secret`` calls are retired;
    callers must initiate ZTL consents with a bank BIC via ZTL V2.
    """

    code = OpenBankingProviderCode.ZTL.value
    display_name = "ZTL Payment"
    statement_format = "ztl-v2"
    default_valid_days = 180

    @property
    def required_env_vars(self) -> tuple[str, ...]:
        from myntos.integrations import ztl

        if ztl.resolve_environment() == "sandbox":
            return ("ZTL_TEST_CLIENT_ID", "ZTL_TEST_SECRET")
        return ("ZTL_CLIENT_ID", "ZTL_CLIENT_SECRET")

    def is_configured(self) -> bool:
        from myntos.integrations import ztl

        return ztl.resolve_credentials() is not None

    def runtime_environment(self) -> str:
        from myntos.integrations import ztl

        return ztl.resolve_environment()

    def webhook_configured(self) -> bool:
        return get_settings().ztl_webhook_configured

    def configuration_hint(self) -> str:
        from myntos.integrations import ztl

        env = ztl.resolve_environment()
        if self.is_configured():
            env_label = "sandbox" if env == "sandbox" else "produksjon"
            return f"{self.display_name} ({env_label}) er konfigurert og klar for PSD2-bankkobling."
        if env == "sandbox":
            return (
                f"{self.display_name} er ikke aktivert ennå. Legg inn ZTL_TEST_CLIENT_ID og "
                "ZTL_TEST_SECRET (eller ZTL_CLIENT_ID og ZTL_CLIENT_SECRET) i serverens .env-fil "
                "for å slå på automatisk bankkobling (PSD2). I mellomtiden kan du importere "
                "camt.053-kontoutskrifter og OCR/camt.054-filer manuelt."
            )
        return (
            f"{self.display_name} er ikke aktivert ennå. Legg inn ZTL_CLIENT_ID og "
            "ZTL_CLIENT_SECRET i serverens .env-fil for å slå på automatisk bankkobling (PSD2). "
            "I mellomtiden kan du importere camt.053-kontoutskrifter og OCR/camt.054-filer manuelt."
        )

    async def initiate_consent(
        self,
        *,
        company_orgnr: str | None,
        redirect_uri: str,
        bank_account: str | None = None,
        valid_days: int = 180,
    ) -> ConsentInitiationResult:
        del company_orgnr, redirect_uri, bank_account, valid_days
        if not self.is_configured():
            raise OpenBankingNotConfiguredError(self.configuration_hint())
        raise InvalidOpenBankingRequestError(
            "ZTL Payment krever bankvalg (bic) for å opprette PSD2-samtykke via ZTL V2."
        )

    async def create_company_consent(
        self,
        db: AsyncSession,
        *,
        company: Company,
        redirect_uri: str,
        bank_account_id: int | None,
        valid_days: int = 180,
        user_id: int | None = None,
        bic: str | None = None,
        bank_user_id: str | None = None,
        psu: Any = None,
        country_code: str = "NO",
        bank_branch: str | None = None,
        usage: str = "BUSINESS",
        preferred_sca_method: str = "Redirect",
        organization_number_override: str | None = None,
        session_id: int | None = None,
        post_io_verify: Callable[[bool], Awaitable[None]] | None = None,
    ) -> tuple[BankConsent, ConsentHealth, Any]:
        if not (bic and bic.strip()):
            if not self.is_configured():
                raise OpenBankingNotConfiguredError(self.configuration_hint())
            raise InvalidOpenBankingRequestError(
                "ZTL Payment krever bankvalg (bic) for å opprette PSD2-samtykke via ZTL V2."
            )
        from myntos.integrations import ztl_service

        return await ztl_service.create_ztl_consent(
            db,
            company=company,
            bic=bic,
            bank_user_id=bank_user_id or "",
            redirect_uri=redirect_uri,
            psu=psu,
            country_code=country_code,
            bank_branch=bank_branch,
            usage=usage,
            bank_account_id=bank_account_id,
            valid_days=valid_days,
            preferred_sca_method=preferred_sca_method,
            organization_number_override=organization_number_override,
            user_id=user_id,
            session_id=session_id,
            post_io_verify=post_io_verify,
        )

    async def cancel_company_subscription(
        self, *, country_code: str, organization_number: str
    ) -> None:
        if not self.is_configured():
            return
        from myntos.integrations import ztl

        await ztl.ZTL_CLIENT.cancel_company_subscription(
            country_code=country_code, organization_number=organization_number
        )

    async def fetch_transactions(
        self,
        *,
        external_consent_id: str,
        account_number: str,
        from_date: date,
        to_date: date,
    ) -> list[ProviderTransaction]:
        del external_consent_id, account_number, from_date, to_date
        if not self.is_configured():
            raise OpenBankingNotConfiguredError(self.configuration_hint())
        raise InvalidOpenBankingRequestError(
            "ZTL Payment henter kontotransaksjoner via ZTL V2-integrasjonen."
        )


class _UnintegratedOpenBankingProvider:
    """Placeholder provider for PSD2 aggregators not yet integrated in Myntos."""

    code: str
    display_name: str
    statement_format: str
    default_valid_days: int

    @property
    def required_env_vars(self) -> tuple[str, ...]:
        return ()

    def is_configured(self) -> bool:
        return False

    def runtime_environment(self) -> str:
        return "sandbox"

    def webhook_configured(self) -> bool:
        return False

    def configuration_hint(self) -> str:
        return (
            f"{self.display_name} er ikke integrert i Myntos ennå. "
            "Bruk en aktivert PSD2-leverandør for direkte bankkobling, eller importer "
            "camt.053-kontoutskrifter og OCR/camt.054-filer manuelt."
        )

    async def initiate_consent(
        self,
        *,
        company_orgnr: str | None,
        redirect_uri: str,
        bank_account: str | None = None,
        valid_days: int = 180,
    ) -> ConsentInitiationResult:
        del company_orgnr, redirect_uri, bank_account, valid_days
        raise OpenBankingNotConfiguredError(self.configuration_hint())

    async def create_company_consent(
        self,
        db: AsyncSession,
        *,
        company: Company,
        redirect_uri: str,
        bank_account_id: int | None,
        valid_days: int = 180,
        user_id: int | None = None,
        bic: str | None = None,
        bank_user_id: str | None = None,
        psu: Any = None,
        country_code: str = "NO",
        bank_branch: str | None = None,
        usage: str = "BUSINESS",
        preferred_sca_method: str = "Redirect",
        organization_number_override: str | None = None,
        session_id: int | None = None,
        post_io_verify: Callable[[bool], Awaitable[None]] | None = None,
    ) -> tuple[BankConsent, ConsentHealth, Any]:
        del (
            bic,
            bank_user_id,
            psu,
            country_code,
            bank_branch,
            usage,
            preferred_sca_method,
            organization_number_override,
        )
        consent, health = await initiate_company_consent(
            db,
            company=company,
            provider_code=self.code,
            redirect_uri=redirect_uri,
            bank_account_id=bank_account_id,
            valid_days=valid_days,
            user_id=user_id,
            session_id=session_id,
            post_io_verify=post_io_verify,
        )
        return consent, health, None

    async def cancel_company_subscription(
        self, *, country_code: str, organization_number: str
    ) -> None:
        del country_code, organization_number
        return

    async def fetch_transactions(
        self,
        *,
        external_consent_id: str,
        account_number: str,
        from_date: date,
        to_date: date,
    ) -> list[ProviderTransaction]:
        del external_consent_id, account_number, from_date, to_date
        raise OpenBankingNotConfiguredError(self.configuration_hint())


class AritmaOpenBankingProvider(_UnintegratedOpenBankingProvider):
    """Aritma: Norwegian bank integration & ISO 20022/PSD2 aggregator (not yet integrated)."""

    code = OpenBankingProviderCode.ARITMA.value
    display_name = "Aritma"
    statement_format = "aritma-v1"
    default_valid_days = 180


class NeonomicsOpenBankingProvider(_UnintegratedOpenBankingProvider):
    """Neonomics: Nordic PSD2 Open Banking aggregator (not yet integrated)."""

    code = OpenBankingProviderCode.NEONOMICS.value
    display_name = "Neonomics"
    statement_format = "neonomics-v1"
    default_valid_days = 90


# --- Registry -------------------------------------------------------------------

PROVIDER_REGISTRY: dict[str, OpenBankingProvider] = {
    OpenBankingProviderCode.ZTL.value: ZtlOpenBankingProvider(),
    OpenBankingProviderCode.ARITMA.value: AritmaOpenBankingProvider(),
    OpenBankingProviderCode.NEONOMICS.value: NeonomicsOpenBankingProvider(),
}


def get_provider(code: str) -> OpenBankingProvider:
    """Resolve one provider by code, or raise :class:`InvalidOpenBankingRequestError`."""
    normalised = code.strip().lower()
    provider = PROVIDER_REGISTRY.get(normalised)
    if provider is None:
        supported = ", ".join(sorted(PROVIDER_REGISTRY))
        raise InvalidOpenBankingRequestError(
            f"ukjent bankkoblingsleverandør «{code}». Støttede leverandører er: {supported}"
        )
    return provider


def list_provider_statuses() -> list[ProviderStatus]:
    """Return availability status for every registered PSD2 Open Banking provider."""
    return [
        ProviderStatus(
            code=p.code,
            display_name=p.display_name,
            configured=p.is_configured(),
            default_valid_days=p.default_valid_days,
            required_env_vars=p.required_env_vars,
            status_message=p.configuration_hint(),
        )
        for p in PROVIDER_REGISTRY.values()
    ]


def psd2_statement_formats() -> frozenset[str]:
    """All ``BankStatementFile.camt_version`` labels produced by registered PSD2 providers."""
    return frozenset(p.statement_format for p in PROVIDER_REGISTRY.values() if p.statement_format)


def is_psd2_statement_format(statement_format: str | None) -> bool:
    """Whether ``statement_format`` belongs to any registered PSD2 Open Banking provider."""
    return bool(statement_format and statement_format in psd2_statement_formats())


def default_psd2_statement_format() -> str:
    """Statement format label of the primary registered PSD2 provider."""
    primary = next(iter(PROVIDER_REGISTRY.values()))
    return primary.statement_format


def default_provider_code() -> str:
    """Code of the active (configured) PSD2 provider, or the primary registered one."""
    for provider in PROVIDER_REGISTRY.values():
        if provider.is_configured():
            return provider.code
    return next(iter(PROVIDER_REGISTRY))


def registered_provider_codes() -> tuple[str, ...]:
    """All registered PSD2 provider codes in registry order."""
    return tuple(PROVIDER_REGISTRY)


def any_provider_configured() -> bool:
    """True when at least one registered PSD2 provider has deployment credentials."""
    return any(p.is_configured() for p in PROVIDER_REGISTRY.values())


def any_webhook_configured() -> bool:
    """True when at least one registered PSD2 provider has inbound webhook credentials."""
    return any(p.webhook_configured() for p in PROVIDER_REGISTRY.values())


def resolve_environment(provider_code: str | None = None) -> str:
    """Runtime environment (``sandbox`` or ``production``) for the chosen or default provider."""
    code = provider_code or default_provider_code()
    return get_provider(code).runtime_environment()


async def collect_company_subscription_targets(
    db: AsyncSession, company_id: int
) -> list[tuple[str, str, str]]:
    """Collect deduplicated ``(provider_code, country_code, orgnr)`` targets to cancel."""
    accepted = list(
        await db.scalars(
            select(BankOnboarding).where(
                BankOnboarding.company_id == company_id,
                BankOnboarding.status == "Accepted",
            )
        )
    )
    targets: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for onboarding in accepted:
        provider = PROVIDER_REGISTRY.get((onboarding.provider or "").strip().lower())
        if provider is None or not provider.is_configured():
            continue
        cc = (onboarding.country_code or "NO").strip().upper()
        orgnr = (onboarding.organization_number or "").strip()
        key = (provider.code, cc, orgnr)
        if not orgnr or key in seen:
            continue
        seen.add(key)
        targets.append(key)
    return targets


async def cancel_subscription_targets(
    targets: Sequence[tuple[str, str, str]], *, company_id: int
) -> None:
    """Best-effort cancel external PSD2 subscriptions outside any DB lock/transaction."""
    for provider_code, cc, orgnr in targets:
        provider = PROVIDER_REGISTRY.get(provider_code)
        if provider is None or not provider.is_configured():
            continue
        try:
            await provider.cancel_company_subscription(country_code=cc, organization_number=orgnr)
        except Exception:
            logger.warning(
                "Could not cancel Open Banking subscription (provider=%s) while closing "
                "company_id=%s",
                provider.code,
                company_id,
            )


async def initiate_company_consent_flow(
    db: AsyncSession,
    *,
    company: Company,
    provider_code: str,
    redirect_uri: str,
    bank_account_id: int | None,
    valid_days: int = 180,
    user_id: int | None = None,
    bic: str | None = None,
    bank_user_id: str | None = None,
    psu: Any = None,
    country_code: str = "NO",
    bank_branch: str | None = None,
    usage: str = "BUSINESS",
    preferred_sca_method: str = "Redirect",
    organization_number_override: str | None = None,
    session_id: int | None = None,
    post_io_verify: Callable[[bool], Awaitable[None]] | None = None,
) -> tuple[BankConsent, ConsentHealth, Any]:
    """Dispatch PSD2 consent initiation through the registered provider's capability."""
    provider = get_provider(provider_code)
    return await provider.create_company_consent(
        db,
        company=company,
        redirect_uri=redirect_uri,
        bank_account_id=bank_account_id,
        valid_days=valid_days,
        user_id=user_id,
        bic=bic,
        bank_user_id=bank_user_id,
        psu=psu,
        country_code=country_code,
        bank_branch=bank_branch,
        usage=usage,
        preferred_sca_method=preferred_sca_method,
        organization_number_override=organization_number_override,
        session_id=session_id,
        post_io_verify=post_io_verify,
    )


# --- ProviderTransaction -> ParsedEntry adapter ---------------------------------


def provider_transaction_to_parsed_entry(tx: ProviderTransaction) -> camt.ParsedEntry:
    """Convert one live Open Banking transaction into a :class:`~camt.ParsedEntry`.

    Preserves ``original_currency`` / ``original_amount`` for non-NOK entries and
    maps ``provider_reference`` to ``bank_reference`` so :func:`camt.dedup_keys`
    deduplicates live PSD2 syncs identically to manual ``camt.053`` imports.
    """
    ccy = tx.currency.strip().upper() or camt.NOK
    if not tx.amount.is_finite() or abs(tx.amount.adjusted()) > 12:
        raise InvalidOpenBankingRequestError(
            "transaksjonsbeløp fra bankleverandør må være over null"
        )
    try:
        amt = abs(tx.amount).quantize(ORE)
    except InvalidOperation as error:
        raise InvalidOpenBankingRequestError(
            "transaksjonsbeløp fra bankleverandør må være over null"
        ) from error
    if amt <= ZERO:
        raise InvalidOpenBankingRequestError(
            "transaksjonsbeløp fra bankleverandør må være over null"
        )
    return camt.ParsedEntry(
        booking_date=tx.booking_date,
        value_date=tx.value_date,
        amount=amt,
        direction=tx.direction,
        currency=ccy,
        counterparty_name=tx.counterparty_name,
        remittance=tx.remittance,
        kid=tx.kid,
        end_to_end_id=tx.end_to_end_id,
        bank_reference=tx.provider_reference,
        additional_info=tx.additional_info,
        reversal=False,
        original_currency=ccy if ccy != camt.NOK else None,
        original_amount=amt if ccy != camt.NOK else None,
    )


def provider_transactions_to_parsed_entries(
    transactions: Sequence[ProviderTransaction],
) -> tuple[camt.ParsedEntry, ...]:
    """Convert a sequence of provider transactions to :class:`~camt.ParsedEntry` objects."""
    return tuple(provider_transaction_to_parsed_entry(tx) for tx in transactions)


def _origin_of(raw_url: str) -> tuple[str, str, int] | None:
    parsed = urlparse(raw_url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").rstrip(".").lower()
    if not scheme or not host:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    effective_port = port if port is not None else (443 if scheme == "https" else 80)
    return (scheme, host, effective_port)


def _validate_redirect_uri(redirect_uri: str) -> str:
    cleaned = redirect_uri.strip()
    if not cleaned or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned) or "\\" in cleaned:
        raise InvalidOpenBankingRequestError(
            "redirect_uri må være en gyldig https-adresse (eller http://localhost under utvikling)"
        )
    parsed = urlparse(cleaned)
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise InvalidOpenBankingRequestError(
            "redirect_uri kan ikke inneholde brukernavn, passord eller fragment"
        )
    origin = _origin_of(cleaned)
    if origin is None:
        raise InvalidOpenBankingRequestError(
            "redirect_uri må være en gyldig https-adresse (eller http://localhost under utvikling)"
        )

    settings = get_settings()
    allowed_origins: set[tuple[str, str, int]] = set()
    for candidate in (settings.frontend_base_url, *settings.all_cors_origins):
        cand_origin = _origin_of(candidate)
        if cand_origin is not None:
            allowed_origins.add(cand_origin)
    if settings.environment != "production":
        allowed_origins.add(("https", "myntos.no", 443))

    if origin in allowed_origins and (
        origin[0] == "https"
        or (settings.environment != "production" and origin[1] in {"localhost", "127.0.0.1"})
    ):
        return cleaned
    if (
        settings.environment != "production"
        and origin[0] == "http"
        and origin[1] in {"localhost", "127.0.0.1"}
    ):
        return cleaned
    raise InvalidOpenBankingRequestError(
        "redirect_uri må peke til Myntos sin egen adresse (for eksempel https://myntos.no/...)"
    )


async def list_company_consents(
    db: AsyncSession,
    *,
    company: Company,
    connected_accounts: Sequence[ConnectedAccountRef] | None = None,
    now: datetime | None = None,
) -> list[tuple[BankConsent, ConsentHealth]]:
    """List every PSD2 bank consent on ``company`` with supersession-aware expiry health."""
    rows = list(
        await db.scalars(
            select(BankConsent)
            .where(BankConsent.company_id == company.id)
            .options(selectinload(BankConsent.bank_account))
            .order_by(BankConsent.created_at.desc(), BankConsent.id.desc())
        )
    )
    if not rows:
        return []
    accts = connected_accounts
    if accts is None:
        accts = list(
            await db.scalars(
                select(BankConnectedAccount).where(
                    BankConnectedAccount.company_id == company.id,
                    BankConnectedAccount.consent_id.in_([r.id for r in rows]),
                )
            )
        )
    return evaluate_company_consents(rows, connected_accounts=accts, now=now or utc_now())


async def initiate_company_consent(
    db: AsyncSession,
    *,
    company: Company,
    provider_code: str,
    redirect_uri: str,
    bank_account_id: int | None,
    valid_days: int = 180,
    user_id: int | None = None,
    session_id: int | None = None,
    post_io_verify: Callable[[bool], Awaitable[None]] | None = None,
) -> tuple[BankConsent, ConsentHealth]:
    """Initiate a PSD2 Open Banking consent flow for ``company`` and persist its record."""
    provider = get_provider(provider_code)
    safe_redirect = _validate_redirect_uri(redirect_uri)
    if valid_days not in (90, 180):
        raise InvalidOpenBankingRequestError(
            "gyldighetstid for PSD2-samtykke må være 90 eller 180 dager"
        )

    bank_account: CompanyBankAccount | None = None
    if bank_account_id is not None:
        if not (1 <= bank_account_id <= _PG_INT32_MAX):
            raise BankAccountNotFoundError("finner ikke bankkontoen")
        bank_account = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.id == bank_account_id,
                CompanyBankAccount.company_id == company.id,
            )
        )
        if bank_account is None:
            raise BankAccountNotFoundError("finner ikke bankkontoen")

    company_id = company.id
    bank_account_number = bank_account.account if bank_account is not None else None
    company_orgnr = company.orgnr
    await release_db_before_io(db)
    # Fails with OpenBankingNotConfiguredError (503) with Norwegian instructions when unconfigured.
    result = await provider.initiate_consent(
        company_orgnr=company_orgnr,
        redirect_uri=safe_redirect,
        bank_account=bank_account_number,
        valid_days=valid_days,
    )
    if post_io_verify is not None:
        await post_io_verify(True)
    else:
        await _reverify_consent_post_io(
            db, company_id=company_id, user_id=user_id, session_id=session_id, lock=True
        )
    if bank_account_id is not None:
        bank_account = await db.scalar(
            select(CompanyBankAccount)
            .where(
                CompanyBankAccount.id == bank_account_id,
                CompanyBankAccount.company_id == company_id,
            )
            .execution_options(populate_existing=True)
        )
        if bank_account is None:
            raise BankAccountNotFoundError("finner ikke bankkontoen")

    consent = BankConsent(
        company_id=company_id,
        provider=provider.code,
        bank_account_id=bank_account.id if bank_account is not None else None,
        external_consent_id=result.external_consent_id[:128],
        status=BankConsentStatus.VENTER.value,
        consent_url=result.consent_url[:1024],
        valid_days=valid_days,
        expires_at=result.expires_at,
        created_by_user_id=user_id,
    )
    consent.bank_account = bank_account
    db.add(consent)
    await db.flush()
    return consent, evaluate_consent_health(consent)
