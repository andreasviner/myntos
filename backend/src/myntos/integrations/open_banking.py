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
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.core.config import get_settings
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
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import BankAccountNotFoundError
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.ledger.posting import ORE, ZERO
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


async def cancel_company_subscriptions(db: AsyncSession, company_id: int) -> None:
    """Stop per-company billing across all registered PSD2 providers on company closure.

    Best-effort: remote or transport errors are logged without PII, orgnr, or
    secrets so company closure always succeeds cleanly.
    """
    accepted = list(
        await db.scalars(
            select(BankOnboarding).where(
                BankOnboarding.company_id == company_id,
                BankOnboarding.status == "Accepted",
            )
        )
    )
    if not accepted:
        return
    seen_targets: set[tuple[str, str, str]] = set()
    for onboarding in accepted:
        provider = PROVIDER_REGISTRY.get((onboarding.provider or "").strip().lower())
        if provider is None or not provider.is_configured():
            continue
        cc = (onboarding.country_code or "NO").strip().upper()
        orgnr = (onboarding.organization_number or "").strip()
        key = (provider.code, cc, orgnr)
        if not orgnr or key in seen_targets:
            continue
        seen_targets.add(key)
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
    )


# --- ProviderTransaction -> ParsedEntry adapter ---------------------------------


def provider_transaction_to_parsed_entry(tx: ProviderTransaction) -> camt.ParsedEntry:
    """Convert one live Open Banking transaction into a :class:`~camt.ParsedEntry`.

    Preserves ``original_currency`` / ``original_amount`` for non-NOK entries and
    maps ``provider_reference`` to ``bank_reference`` so :func:`camt.dedup_keys`
    deduplicates live PSD2 syncs identically to manual ``camt.053`` imports.
    """
    ccy = tx.currency.strip().upper() or camt.NOK
    amt = abs(tx.amount).quantize(ORE)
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
        bank_account = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.id == bank_account_id,
                CompanyBankAccount.company_id == company.id,
            )
        )
        if bank_account is None:
            raise BankAccountNotFoundError("finner ikke bankkontoen")

    # Fails with OpenBankingNotConfiguredError (503) with Norwegian instructions when unconfigured.
    result = await provider.initiate_consent(
        company_orgnr=company.orgnr,
        redirect_uri=safe_redirect,
        bank_account=bank_account.account if bank_account is not None else None,
        valid_days=valid_days,
    )

    consent = BankConsent(
        company_id=company.id,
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
