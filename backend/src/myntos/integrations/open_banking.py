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
import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.bank import camt
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingNotConfiguredError,
    OpenBankingRemoteError,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    OpenBankingProviderCode,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import BankAccountNotFoundError
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.integrations.ztl_service._consent_health import (
    _ACTIVE_CONSENT_STATUSES as _ACTIVE_CONSENT_STATUSES,
)
from myntos.integrations.ztl_service._consent_health import (
    RENEWAL_REMINDER_DAYS as RENEWAL_REMINDER_DAYS,
)
from myntos.integrations.ztl_service._consent_health import (
    ConnectedAccountRef as ConnectedAccountRef,
)
from myntos.integrations.ztl_service._consent_health import (
    ConsentHealth as ConsentHealth,
)
from myntos.integrations.ztl_service._consent_health import (
    _connected_account_identity as _connected_account_identity,
)
from myntos.integrations.ztl_service._consent_health import (
    _consent_covers_scope as _consent_covers_scope,
)
from myntos.integrations.ztl_service._consent_health import (
    _consent_order_key as _consent_order_key,
)
from myntos.integrations.ztl_service._consent_health import (
    _is_consent_superseded as _is_consent_superseded,
)
from myntos.integrations.ztl_service._consent_health import (
    _is_same_consent as _is_same_consent,
)
from myntos.integrations.ztl_service._consent_health import (
    consent_was_granted as consent_was_granted,
)
from myntos.integrations.ztl_service._consent_health import (
    evaluate_company_consents as evaluate_company_consents,
)
from myntos.integrations.ztl_service._consent_health import (
    evaluate_consent_health as evaluate_consent_health,
)

logger = logging.getLogger(__name__)

_HTTP_TIMEOUT = httpx.Timeout(12.0, connect=5.0)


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
    default_valid_days: int

    @property
    def required_env_vars(self) -> tuple[str, ...]:
        """Environment variable names required to activate this provider."""
        ...

    def is_configured(self) -> bool:
        """True when all required deployment credentials are set in environment variables."""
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


class _BaseHttpOpenBankingProvider:
    """Shared env-configuration and HTTP transport helper for PSD2 aggregators."""

    code: str
    display_name: str
    default_valid_days: int
    client_id_env: str
    client_secret_env: str
    base_url_env: str
    default_base_url: str

    @property
    def required_env_vars(self) -> tuple[str, ...]:
        return (self.client_id_env, self.client_secret_env)

    def _credentials(self) -> tuple[str, str]:
        return (
            (os.environ.get(self.client_id_env) or "").strip(),
            (os.environ.get(self.client_secret_env) or "").strip(),
        )

    def _base_url(self) -> str:
        raw = (os.environ.get(self.base_url_env) or self.default_base_url).strip()
        return raw.rstrip("/")

    def is_configured(self) -> bool:
        client_id, client_secret = self._credentials()
        return bool(client_id and client_secret)

    def configuration_hint(self) -> str:
        if self.is_configured():
            return f"{self.display_name} er konfigurert og klar for PSD2-samtykke."
        keys = " og ".join(self.required_env_vars)
        return (
            f"{self.display_name} er ikke aktivert ennå. Legg inn {keys} i serverens .env-fil "
            "for å slå på automatisk bankkobling (PSD2). I mellomtiden kan du importere "
            "camt.053-kontoutskrifter og OCR/camt.054-filer manuelt."
        )

    def _require_configured(self) -> tuple[str, str]:
        if not self.is_configured():
            raise OpenBankingNotConfiguredError(self.configuration_hint())
        return self._credentials()

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self._base_url(), timeout=_HTTP_TIMEOUT)

    async def initiate_consent(
        self,
        *,
        company_orgnr: str | None,
        redirect_uri: str,
        bank_account: str | None = None,
        valid_days: int = 180,
    ) -> ConsentInitiationResult:
        client_id, client_secret = self._require_configured()
        payload: dict[str, Any] = {
            "redirectUri": redirect_uri,
            "validDays": valid_days,
        }
        if company_orgnr:
            payload["organizationNumber"] = company_orgnr
        if bank_account is not None:
            payload["accountNumber"] = bank_account

        try:
            async with self._client() as client:
                response = await client.post(
                    "/v1/consents",
                    json=payload,
                    headers={
                        "X-Client-Id": client_id,
                        "X-Client-Secret": client_secret,
                    },
                )
                response.raise_for_status()
                raw_body: Any = response.json()
        except (httpx.HTTPError, ValueError) as error:
            status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else 0
            logger.error(
                "Open Banking consent initiation failed for provider %s: %s (HTTP %d)",
                self.code,
                type(error).__name__,
                status,
            )
            raise OpenBankingRemoteError(
                f"Fikk ikke kontakt med {self.display_name} ved opprettelse av samtykke. "
                "Kontroller tilkobling og nøkler, og prøv igjen."
            ) from error

        if not isinstance(raw_body, dict):
            logger.error("Open Banking provider %s returned non-object consent payload", self.code)
            raise OpenBankingRemoteError(
                f"{self.display_name} returnerte et ufullstendig samtykkesvar"
            )
        body: dict[str, Any] = raw_body
        consent_id = str(body.get("consentId") or body.get("id") or "").strip()
        consent_url = str(body.get("consentUrl") or body.get("authorizationUrl") or "").strip()
        if not consent_id or not consent_url:
            logger.error("Open Banking provider %s returned incomplete consent response", self.code)
            raise OpenBankingRemoteError(
                f"{self.display_name} returnerte et ufullstendig samtykkesvar"
            )
        parsed_consent = urlparse(consent_url)
        if (
            any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in consent_url)
            or parsed_consent.scheme.lower() != "https"
            or not parsed_consent.hostname
            or parsed_consent.username is not None
            or parsed_consent.password is not None
        ):
            logger.error(
                "Open Banking provider %s returned invalid non-HTTPS consent URL", self.code
            )
            raise OpenBankingRemoteError(
                f"{self.display_name} returnerte en ugyldig samtykkeadresse"
            )
        expires_raw = body.get("expiresAt")
        try:
            expires_at = (
                as_utc(datetime.fromisoformat(str(expires_raw)))
                if expires_raw
                else utc_now() + timedelta(days=valid_days)
            )
        except ValueError as error:
            logger.error(
                "Open Banking provider %s returned invalid expiresAt timestamp",
                self.code,
                exc_info=error,
            )
            expires_at = utc_now() + timedelta(days=valid_days)
        return ConsentInitiationResult(
            provider=self.code,
            external_consent_id=consent_id,
            consent_url=consent_url,
            expires_at=expires_at,
        )

    async def fetch_transactions(
        self,
        *,
        external_consent_id: str,
        account_number: str,
        from_date: date,
        to_date: date,
    ) -> list[ProviderTransaction]:
        client_id, client_secret = self._require_configured()
        from urllib.parse import quote

        safe_account = quote(account_number, safe="")
        try:
            async with self._client() as client:
                response = await client.get(
                    f"/v1/accounts/{safe_account}/transactions",
                    params={
                        "consentId": external_consent_id,
                        "dateFrom": from_date.isoformat(),
                        "dateTo": to_date.isoformat(),
                    },
                    headers={
                        "X-Client-Id": client_id,
                        "X-Client-Secret": client_secret,
                    },
                )
                response.raise_for_status()
                raw_body: Any = response.json()
        except (httpx.HTTPError, ValueError) as error:
            status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else 0
            # Never log exc_info on httpx errors here: the exception message
            # contains the full URL with account_number and consentId.
            logger.error(
                "Open Banking transaction sync failed for provider %s: %s (HTTP %d)",
                self.code,
                type(error).__name__,
                status,
            )
            raise OpenBankingRemoteError(
                f"Klarte ikke å hente transaksjoner fra {self.display_name}"
            ) from error

        if not isinstance(raw_body, dict):
            logger.error(
                "Open Banking provider %s returned non-object transaction payload", self.code
            )
            raise OpenBankingRemoteError(
                f"Klarte ikke å hente transaksjoner fra {self.display_name}"
            )
        body: dict[str, Any] = raw_body
        raw_tx = body.get("transactions")
        if isinstance(raw_tx, dict):
            # Berlin Group NextGenPSD2 nests booked rows under transactions.booked.
            raw_rows: Any = raw_tx.get("booked") or []
        elif isinstance(raw_tx, list):
            raw_rows = raw_tx
        else:
            raw_rows = body.get("booked") or []
        if not isinstance(raw_rows, list):
            raw_rows = []
        results: list[ProviderTransaction] = []
        for row in raw_rows:
            if not isinstance(row, dict):
                continue
            try:
                raw_amount = Decimal(str(row.get("amount", "0")))
                if not raw_amount.is_finite() or abs(raw_amount.adjusted()) > 15:
                    raise InvalidOperation("non-finite or out-of-range amount")
                amount_abs = abs(raw_amount).quantize(ORE)
            except InvalidOperation:
                logger.warning(
                    "Open Banking provider %s returned invalid transaction amount",
                    self.code,
                )
                continue
            direction = CashFlowDirection.INN if raw_amount >= ZERO else CashFlowDirection.UT
            if amount_abs <= ZERO:
                continue
            booking_raw = str(row.get("bookingDate") or row.get("booking_date") or "")
            value_raw = row.get("valueDate") or row.get("value_date")
            if not booking_raw:
                continue
            try:
                booking_date = date.fromisoformat(booking_raw[:10])
                value_date = date.fromisoformat(str(value_raw)[:10]) if value_raw else None
            except ValueError as error:
                logger.error(
                    "Open Banking provider %s returned invalid transaction date",
                    self.code,
                    exc_info=error,
                )
                continue
            results.append(
                ProviderTransaction(
                    booking_date=booking_date,
                    value_date=value_date,
                    amount=amount_abs,
                    direction=direction,
                    currency=str(row.get("currency") or camt.NOK).upper(),
                    counterparty_name=(
                        str(row["counterpartyName"]) if row.get("counterpartyName") else None
                    ),
                    remittance=str(row["remittance"]) if row.get("remittance") else None,
                    kid=str(row["kid"]) if row.get("kid") else None,
                    end_to_end_id=str(row["endToEndId"]) if row.get("endToEndId") else None,
                    provider_reference=(
                        str(row["transactionId"]) if row.get("transactionId") else None
                    ),
                    additional_info=(
                        str(row["additionalInfo"]) if row.get("additionalInfo") else None
                    ),
                )
            )
        return results


class ZtlOpenBankingProvider(_BaseHttpOpenBankingProvider):
    """ZTL Payment: Norwegian ERP Open Banking (PSD2 AIS/PIS) aggregator.

    Uses ZTL API V2 (OAuth 2.0 client credentials + ``/onboarding``,
    ``/api/v2/consents``, ``/api/v2/accounts``, ``/api/v2/payments``,
    ``/api/v2/payroll``) via :mod:`myntos.integrations.ztl`.
    """

    code = OpenBankingProviderCode.ZTL.value
    display_name = "ZTL Payment"
    default_valid_days = 180
    client_id_env = "ZTL_CLIENT_ID"
    client_secret_env = "ZTL_CLIENT_SECRET"  # noqa: S105 - env var name, not a secret
    base_url_env = "ZTL_API_BASE_URL"
    default_base_url = "https://api.ztlpay.io"

    @property
    def required_env_vars(self) -> tuple[str, ...]:
        from myntos.integrations import ztl

        if ztl.resolve_environment() == "sandbox":
            return ("ZTL_TEST_CLIENT_ID", "ZTL_TEST_SECRET")
        return ("ZTL_CLIENT_ID", "ZTL_CLIENT_SECRET")

    def is_configured(self) -> bool:
        from myntos.integrations import ztl

        return ztl.resolve_credentials() is not None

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


class _UnintegratedOpenBankingProvider:
    """Placeholder provider for PSD2 aggregators not yet integrated in Myntos."""

    code: str
    display_name: str
    default_valid_days: int

    @property
    def required_env_vars(self) -> tuple[str, ...]:
        return ()

    def is_configured(self) -> bool:
        return False

    def configuration_hint(self) -> str:
        return (
            f"{self.display_name} er ikke integrert i Myntos ennå. "
            "Bruk ZTL Payment for direkte PSD2-bankkobling, eller importer "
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
    default_valid_days = 180


class NeonomicsOpenBankingProvider(_UnintegratedOpenBankingProvider):
    """Neonomics: Nordic PSD2 Open Banking aggregator (not yet integrated)."""

    code = OpenBankingProviderCode.NEONOMICS.value
    display_name = "Neonomics"
    default_valid_days = 90


# --- Registry -------------------------------------------------------------------

PROVIDER_REGISTRY: dict[str, OpenBankingProvider] = {
    OpenBankingProviderCode.ZTL.value: ZtlOpenBankingProvider(),
    OpenBankingProviderCode.ARITMA.value: AritmaOpenBankingProvider(),
    OpenBankingProviderCode.NEONOMICS.value: NeonomicsOpenBankingProvider(),
}


def register_provider(provider: OpenBankingProvider) -> None:
    """Register or replace an Open Banking provider in :data:`PROVIDER_REGISTRY`."""
    PROVIDER_REGISTRY[provider.code] = provider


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
