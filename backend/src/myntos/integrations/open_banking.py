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
import re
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

logger = logging.getLogger(__name__)

# Days before PSD2 consent expiry when Myntos displays a renewal reminder.
RENEWAL_REMINDER_DAYS = 14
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


@dataclass(frozen=True)
class ConsentHealth:
    """Computed expiry and renewal-reminder state for one :class:`BankConsent`."""

    effective_status: str
    days_until_expiry: int | None
    needs_renewal_reminder: bool
    renewal_message: str | None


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


class AritmaOpenBankingProvider(_BaseHttpOpenBankingProvider):
    """Aritma: Norwegian bank integration & ISO 20022/PSD2 aggregator."""

    code = OpenBankingProviderCode.ARITMA.value
    display_name = "Aritma"
    default_valid_days = 180
    client_id_env = "ARITMA_CLIENT_ID"
    client_secret_env = "ARITMA_CLIENT_SECRET"  # noqa: S105 - env var name, not a secret
    base_url_env = "ARITMA_API_BASE_URL"
    default_base_url = "https://api.aritma.com"


class NeonomicsOpenBankingProvider(_BaseHttpOpenBankingProvider):
    """Neonomics: Nordic PSD2 Open Banking aggregator."""

    code = OpenBankingProviderCode.NEONOMICS.value
    display_name = "Neonomics"
    default_valid_days = 90
    client_id_env = "NEONOMICS_CLIENT_ID"
    client_secret_env = "NEONOMICS_CLIENT_SECRET"  # noqa: S105 - env var name, not a secret
    base_url_env = "NEONOMICS_API_BASE_URL"
    default_base_url = "https://api.neonomics.io"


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


# --- Consent lifecycle & 90/180-day renewal reminders ---------------------------

_ACTIVE_CONSENT_STATUSES: frozenset[str] = frozenset(
    {BankConsentStatus.AKTIV.value, BankConsentStatus.UTLOP_SNART.value}
)


class ConnectedAccountRef(Protocol):
    """Minimal account fields used to match accounts across renewed bank consents."""

    @property
    def consent_id(self) -> int: ...

    @property
    def company_bank_account_id(self) -> int | None: ...

    @property
    def bban(self) -> str | None: ...

    @property
    def iban(self) -> str | None: ...

    @property
    def external_account_id(self) -> str | None: ...


def consent_was_granted(
    consent: BankConsent,
    *,
    has_connected_accounts: bool = False,
) -> bool:
    """True when a consent was actually approved (not an abandoned BankID attempt).

    Live ZTL consents set ``granted_at`` the moment status reaches ``VALID``
    (``aktiv``). Consents in ``aktiv``/``utlop_snart``, with a prior
    ``last_synced_at``, or with discovered connected accounts are also treated
    as granted so legacy or test fixtures that omit ``granted_at`` behave
    accurately.
    """
    return (
        consent.granted_at is not None
        or consent.last_synced_at is not None
        or has_connected_accounts
        or consent.status in _ACTIVE_CONSENT_STATUSES
    )


def evaluate_consent_health(
    consent: BankConsent,
    *,
    now: datetime | None = None,
    has_connected_accounts: bool = False,
) -> ConsentHealth:
    """Evaluate expiry, effective status, and 90/180-day PSD2 renewal reminder."""
    reference_now = as_utc(now or utc_now())
    if consent.status in {
        BankConsentStatus.TILBAKEKALT.value,
        BankConsentStatus.FEILET.value,
    }:
        return ConsentHealth(
            effective_status=consent.status,
            days_until_expiry=None,
            needs_renewal_reminder=False,
            renewal_message=None,
        )

    # An uncompleted BankID authorization (``venter``) was never granted, so its
    # timeout must never ask the user to "renew" a connection they never had.
    if consent.status == BankConsentStatus.VENTER.value:
        if consent.expires_at is not None and as_utc(consent.expires_at) <= reference_now:
            return ConsentHealth(
                effective_status=BankConsentStatus.UTLOPT.value,
                days_until_expiry=None,
                needs_renewal_reminder=False,
                renewal_message=None,
            )
        return ConsentHealth(
            effective_status=BankConsentStatus.VENTER.value,
            days_until_expiry=None,
            needs_renewal_reminder=False,
            renewal_message=None,
        )

    # A consent already marked ``utlopt`` (e.g. ZTL reported EXPIRED) never has
    # remaining days even if its initial fallback ``expires_at`` is still ahead.
    if consent.status == BankConsentStatus.UTLOPT.value:
        if not consent_was_granted(consent, has_connected_accounts=has_connected_accounts):
            return ConsentHealth(
                effective_status=BankConsentStatus.UTLOPT.value,
                days_until_expiry=None,
                needs_renewal_reminder=False,
                renewal_message=None,
            )
        return ConsentHealth(
            effective_status=BankConsentStatus.UTLOPT.value,
            days_until_expiry=0,
            needs_renewal_reminder=True,
            renewal_message=(
                f"PSD2-samtykket ({consent.valid_days} dager) har utløpt. "
                "Forny samtykket med BankID for å gjenoppta automatisk banksynkronisering."
            ),
        )

    if consent.expires_at is None:
        is_soon = consent.status == BankConsentStatus.UTLOP_SNART.value
        return ConsentHealth(
            effective_status=consent.status,
            days_until_expiry=None,
            needs_renewal_reminder=is_soon,
            renewal_message=(
                "PSD2-samtykket utløper snart. "
                "Forny samtykket snart for å unngå opphold i banktransaksjonene."
                if is_soon
                else None
            ),
        )
    expires_utc = as_utc(consent.expires_at)
    delta_seconds = (expires_utc - reference_now).total_seconds()
    days_remaining = int(delta_seconds // 86400)

    if delta_seconds <= 0:
        return ConsentHealth(
            effective_status=BankConsentStatus.UTLOPT.value,
            days_until_expiry=0,
            needs_renewal_reminder=True,
            renewal_message=(
                f"PSD2-samtykket ({consent.valid_days} dager) har utløpt. "
                "Forny samtykket med BankID for å gjenoppta automatisk banksynkronisering."
            ),
        )
    if days_remaining <= RENEWAL_REMINDER_DAYS and consent.status in _ACTIVE_CONSENT_STATUSES:
        return ConsentHealth(
            effective_status=BankConsentStatus.UTLOP_SNART.value,
            days_until_expiry=days_remaining,
            needs_renewal_reminder=True,
            renewal_message=(
                f"PSD2-samtykket utløper om {days_remaining} dager. "
                "Forny samtykket snart for å unngå opphold i banktransaksjonene."
            ),
        )
    effective = (
        BankConsentStatus.AKTIV.value
        if consent.status in _ACTIVE_CONSENT_STATUSES
        else consent.status
    )
    return ConsentHealth(
        effective_status=effective,
        days_until_expiry=days_remaining,
        needs_renewal_reminder=False,
        renewal_message=None,
    )


def _connected_account_identity(acct: ConnectedAccountRef) -> str | None:
    """Stable per-account key matching the same bank account across renewed consents."""
    raw_bban = re.sub(r"[\s.-]+", "", (acct.bban or "").strip().upper())
    if raw_bban.startswith("NO") and len(raw_bban) == 15 and raw_bban[4:].isdigit():
        raw_bban = raw_bban[4:]
    if raw_bban:
        return f"bban:{raw_bban}"
    raw_iban = re.sub(r"[\s.-]+", "", (acct.iban or "").strip().upper())
    if raw_iban.startswith("NO") and len(raw_iban) == 15 and raw_iban[4:].isdigit():
        return f"bban:{raw_iban[4:]}"
    if raw_iban:
        return f"iban:{raw_iban}"
    if acct.company_bank_account_id is not None:
        return f"ba:{acct.company_bank_account_id}"
    ext = (acct.external_account_id or "").strip()
    return f"ext:{ext}" if ext else None


def _consent_covers_scope(replacement: BankConsent, target: BankConsent) -> bool:
    """True when ``replacement`` covers the same bank/branch/usage/account scope as ``target``."""
    if replacement.company_id != target.company_id or replacement.provider != target.provider:
        return False
    rep_bic = (replacement.bic or "").strip().upper()
    tgt_bic = (target.bic or "").strip().upper()
    if rep_bic and tgt_bic:
        if rep_bic != tgt_bic:
            return False
        rep_branch = (replacement.bank_branch or "").strip().upper()
        tgt_branch = (target.bank_branch or "").strip().upper()
        if rep_branch != tgt_branch:
            return False
        rep_usage = (replacement.usage or "BUSINESS").strip().upper()
        tgt_usage = (target.usage or "BUSINESS").strip().upper()
        if rep_usage != tgt_usage:
            return False
        # A narrower account-scoped consent cannot supersede a bank-wide consent
        # or a consent pinned to a different company bank account.
        return (
            replacement.bank_account_id is None
            or replacement.bank_account_id == target.bank_account_id
        )
    # Without BIC on both sides, only treat identical explicit bank_account_id as the same scope.
    return (
        replacement.bank_account_id is not None
        and replacement.bank_account_id == target.bank_account_id
    )


def _consent_order_key(consent: BankConsent) -> tuple[datetime, int]:
    """Monotonic recency key so newer expired consents supersede older ones without cycles."""
    ts = consent.granted_at or consent.created_at
    ts_utc = as_utc(ts) if ts is not None else as_utc(datetime(1970, 1, 1))
    return (ts_utc, consent.id or 0)


def _is_same_consent(a: BankConsent, b: BankConsent) -> bool:
    if a is b:
        return True
    return a.id is not None and b.id is not None and a.id == b.id


def _is_consent_superseded(
    target: BankConsent,
    target_health: ConsentHealth,
    evaluated: Sequence[tuple[BankConsent, ConsentHealth]],
    accounts_by_consent: dict[int, set[str]],
) -> bool:
    """True when a newer active (or newer expired) consent already covers ``target``."""
    qualifying: list[BankConsent] = []
    for candidate, cand_health in evaluated:
        if _is_same_consent(candidate, target):
            continue
        if not _consent_covers_scope(candidate, target):
            continue
        if target_health.effective_status == BankConsentStatus.UTLOPT.value:
            # Any active consent for the same scope supersedes an expired one;
            # a strictly newer granted expired consent also supersedes an older
            # historical expiry so multi-year renewal history never piles up warnings.
            if cand_health.effective_status in _ACTIVE_CONSENT_STATUSES or (
                cand_health.effective_status == BankConsentStatus.UTLOPT.value
                and cand_health.needs_renewal_reminder
                and _consent_order_key(candidate) > _consent_order_key(target)
            ):
                qualifying.append(candidate)
        elif target_health.effective_status == BankConsentStatus.UTLOP_SNART.value:
            # A proactive renewal suppresses an expiring-soon warning only when
            # the replacement is strictly healthy (``aktiv``) and expires later.
            if cand_health.effective_status != BankConsentStatus.AKTIV.value:
                continue
            if (
                candidate.expires_at is None
                or target.expires_at is None
                or as_utc(candidate.expires_at) > as_utc(target.expires_at)
            ):
                qualifying.append(candidate)

    if not qualifying:
        return False

    # When the expiring/expired consent had discovered accounts, require every
    # one of those accounts to be covered by the qualifying replacement(s) so
    # losing access to a second account at the same bank still warns loudly.
    target_accounts = accounts_by_consent.get(target.id, set()) if target.id is not None else set()
    if not target_accounts:
        return True
    covered_accounts: set[str] = set()
    for rep in qualifying:
        if rep.id is not None:
            covered_accounts.update(accounts_by_consent.get(rep.id, set()))
    return target_accounts <= covered_accounts


def evaluate_company_consents(
    consents: Sequence[BankConsent],
    *,
    connected_accounts: Sequence[ConnectedAccountRef] | None = None,
    now: datetime | None = None,
) -> list[tuple[BankConsent, ConsentHealth]]:
    """Evaluate every consent on one company, suppressing stale superseded reminders.

    Preserves each consent's own ``effective_status`` and ``days_until_expiry``
    while clearing ``needs_renewal_reminder`` / ``renewal_message`` on:
    - never-granted BankID attempts whose authorization window timed out, and
    - expired or expiring-soon consents already replaced by an active consent
      covering the same bank scope (and all previously discovered accounts).
    """
    ref_now = as_utc(now or utc_now())
    accounts_by_consent: dict[int, set[str]] = {}
    consents_with_accounts: set[int] = set()
    if connected_accounts is not None:
        for acct in connected_accounts:
            consents_with_accounts.add(acct.consent_id)
            ident = _connected_account_identity(acct)
            if ident is not None:
                accounts_by_consent.setdefault(acct.consent_id, set()).add(ident)

    base_evaluated: list[tuple[BankConsent, ConsentHealth]] = [
        (
            consent,
            evaluate_consent_health(
                consent,
                now=ref_now,
                has_connected_accounts=(
                    consent.id is not None and consent.id in consents_with_accounts
                ),
            ),
        )
        for consent in consents
    ]

    resolved: list[tuple[BankConsent, ConsentHealth]] = []
    for consent, health in base_evaluated:
        if health.needs_renewal_reminder and _is_consent_superseded(
            consent, health, base_evaluated, accounts_by_consent
        ):
            resolved.append(
                (
                    consent,
                    ConsentHealth(
                        effective_status=health.effective_status,
                        days_until_expiry=health.days_until_expiry,
                        needs_renewal_reminder=False,
                        renewal_message=None,
                    ),
                )
            )
        else:
            resolved.append((consent, health))
    return resolved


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
