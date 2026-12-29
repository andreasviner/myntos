"""Folio API v2 adapter: Norwegian business bank accounts, transactions, and balances.

Authenticates directly with a company's Folio API key created at
``https://app.folio.no/til/api-tilgang`` (``Authorization: Bearer <api_key>``)
strictly bound to ``https://api.folio.no/v2``.

Only what is special to Folio's API lives here: its addresses, its field names
and how it tells which way the money went. What happens to the movements
afterwards is the same for every bank
(:mod:`myntos.domain.koblinger.bank_connection_sync`).

All monetary values are parsed directly as exact :class:`~decimal.Decimal`
strings quantized to whole øre (``0.01``), never floats.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from myntos.domain.koblinger.adapters.bank import (
    BankConnectorAdapter,
    BankFeedAccount,
    BankFeedBalance,
    BankFeedBatch,
    BankFeedTransaction,
    bank_config_fields,
    normalize_account_number,
)
from myntos.domain.koblinger.adapters.base import (
    ConnectorFieldSpec,
    ConnectorManifest,
    fetch_bounded_bytes,
    parse_decimal_json,
    require_non_empty,
)
from myntos.domain.koblinger.canonical import (
    MAX_COMMERCE_MONEY,
    ORE,
    ZERO,
    AuthMode,
    ConnectorCategory,
    EventKind,
)
from myntos.domain.koblinger.errors import ConnectorAuthError, ConnectorSyncError
from myntos.domain.ledger.bankkonto import format_bank_account
from myntos.domain.ledger.cashflow import CashFlowDirection

FOLIO_API_BASE = "https://api.folio.no/v2"
_FOLIO_ALLOWED_HOST = "api.folio.no"
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _build_folio_url(path: str) -> str:
    """Build a strictly host-pinned HTTPS URL under ``https://api.folio.no/v2/``."""
    if not path.startswith("/"):
        raise ConnectorSyncError("Blokkerte ugyldig Folio-adresse")
    url = f"{FOLIO_API_BASE}{path}"
    parsed = urlparse(url)
    segments = [seg for seg in parsed.path.split("/") if seg]
    if (
        parsed.scheme != "https"
        or (parsed.hostname or "").lower() != _FOLIO_ALLOWED_HOST
        or parsed.port is not None
        or not parsed.path.startswith("/v2/")
        or ".." in segments
        or "." in segments
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ConnectorSyncError("Blokkerte ugyldig Folio-adresse")
    return url


def _folio_headers(api_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }


def _parse_decimal(raw: Any, *, field_name: str) -> Decimal:
    """Parse a Folio decimal string into exact øre (2 decimal places), never float."""
    if isinstance(raw, (bool, float)) or raw is None:
        raise ConnectorSyncError(f"Folio returnerte et ugyldig beløp for {field_name}")
    text = str(raw).strip()
    if not text:
        raise ConnectorSyncError(f"Folio returnerte et ugyldig beløp for {field_name}")
    try:
        dec = raw if isinstance(raw, Decimal) else Decimal(text)
    except InvalidOperation as err:
        raise ConnectorSyncError(f"Folio returnerte et ugyldig beløp for {field_name}") from err
    if not dec.is_finite() or abs(dec) > MAX_COMMERCE_MONEY:
        raise ConnectorSyncError(f"Folio returnerte et ugyldig beløp for {field_name}")
    quantized = dec.quantize(ORE, rounding=ROUND_HALF_UP)
    if abs(quantized) > MAX_COMMERCE_MONEY:
        raise ConnectorSyncError(f"Folio returnerte et ugyldig beløp for {field_name}")
    return quantized


def _parse_optional_decimal(raw: Any, *, field_name: str) -> Decimal | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    return _parse_decimal(raw, field_name=field_name)


def _parse_iso_date(raw: Any) -> date | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _clean_text(raw: Any) -> str | None:
    if raw is None:
        return None
    cleaned = " ".join(_CONTROL_CHARS_RE.sub("", str(raw)).split())
    return cleaned or None


def _resolve_direction(
    *,
    raw_amount: Decimal,
    account_number_norm: str,
    creditor_account_norm: str | None,
    debtor_account_norm: str | None,
    creditor_name: str | None,
    debtor_name: str | None,
    has_card_auth: bool,
) -> CashFlowDirection:
    """Resolve ``inn`` vs ``ut`` for a Folio transaction on ``account_number_norm``.

    Folio's OpenAPI v2 schema specifies unsigned decimal strings for
    ``transactionAmount.amount`` while also carrying ``debtor`` (payer) and
    ``creditor`` (recipient). We support both signed negative amounts and
    unsigned amounts resolved by comparing the account number against
    ``debtor.accountNumber`` / ``creditor.accountNumber``.
    """
    if raw_amount < ZERO:
        return CashFlowDirection.UT
    if debtor_account_norm == account_number_norm and creditor_account_norm != account_number_norm:
        return CashFlowDirection.UT
    if creditor_account_norm == account_number_norm and debtor_account_norm != account_number_norm:
        return CashFlowDirection.INN
    if has_card_auth and not debtor_name:
        return CashFlowDirection.UT
    if creditor_name and not debtor_name:
        return CashFlowDirection.UT
    return CashFlowDirection.INN


class FolioAdapter(BankConnectorAdapter):
    """Direct Folio API v2 bank connector (accounts, booked transactions, and balances)."""

    api_version = "v2"

    manifest = ConnectorManifest(
        slug="folio",
        name="Folio",
        category=ConnectorCategory.BANK,
        monogram="FO",
        tagline_nb="Automatisk synkronisering av banktransaksjoner og saldo fra Folio.",
        tagline_en="Automatic sync of bank transactions and balances from Folio.",
        description_nb=(
            "Henter bokførte banktransaksjoner, KID-referanser og saldo direkte fra "
            "Folio API v2 inn på Bankavstemming (/bank/). Krever ingen PSD2-avtale og "
            "er inkludert til 0 kr."
        ),
        description_en=(
            "Fetches booked bank transactions, KID references, and balances directly from "
            "Folio API v2 into Bank Reconciliation (/bank/). Requires no PSD2 agreement "
            "and is included at 0 kr."
        ),
        setup_steps_nb=(
            (
                "Logg inn i Folio og åpne https://app.folio.no/til/api-tilgang for å "
                "opprette en API-nøkkel."
            ),
            (
                "Lim inn API-nøkkelen her, og kontroller at Folio-kontonummeret er "
                "registrert under Selskapet → Bankkontoer."
            ),
            (
                "Trykk Koble til, og klikk deretter Synkroniser nå for å hente bokførte "
                "bevegelser rett inn på Bankavstemming (/bank/)."
            ),
        ),
        setup_steps_en=(
            (
                "Sign in to Folio and open https://app.folio.no/til/api-tilgang to "
                "create an API key."
            ),
            (
                "Paste the API key below and make sure your Folio account number is "
                "registered under Company → Bank accounts."
            ),
            (
                "Click Connect, then click Sync now to pull booked movements directly "
                "into Bank Reconciliation (/bank/)."
            ),
        ),
        auth_modes=(AuthMode.API_KEY,),
        supports_polling=True,
        supports_webhooks=False,
        default_event_kind=EventKind.SETTLEMENT,
        credential_fields=(
            ConnectorFieldSpec(
                key="api_key",
                label_nb="API-nøkkel fra Folio",
                label_en="Folio API key",
                kind="secret",
                required=True,
                placeholder="Lim inn API-nøkkel fra Folio",
                help_nb=(
                    "Opprett en API-nøkkel på https://app.folio.no/til/api-tilgang "
                    "og lim den inn her."
                ),
                help_en=(
                    "Create an API key at https://app.folio.no/til/api-tilgang and paste it here."
                ),
            ),
        ),
        config_fields=bank_config_fields("Folio", placeholder="3606.00.00000"),
    )

    async def fetch_accounts(
        self,
        *,
        credentials: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> list[BankFeedAccount]:
        """Fetch all business accounts accessible to the stored Folio API key."""
        api_key = require_non_empty(credentials, "api_key", label="API-nøkkel fra Folio")
        url = _build_folio_url("/accounts")
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "GET",
            url,
            provider_name="Folio",
            headers=_folio_headers(api_key),
        )
        if status_code in {401, 403}:
            raise ConnectorAuthError(
                "Folio avviste API-nøkkelen. Kontroller nøkkelen på app.folio.no/til/api-tilgang."
            )
        if status_code >= 400:
            raise ConnectorSyncError(f"Folio svarte med HTTP {status_code} ved henting av kontoer")

        body = parse_decimal_json(raw_body, provider_name="Folio")
        if not isinstance(body, dict) or not isinstance(body.get("accounts"), list):
            raise ConnectorSyncError("Folio returnerte ugyldig kontoliste")

        accounts: list[BankFeedAccount] = []
        for item in body["accounts"]:
            if not isinstance(item, dict):
                continue
            raw_num = str(item.get("accountNumber") or "").strip()
            norm_num = normalize_account_number(raw_num)
            if not raw_num or not norm_num:
                continue
            # Folio dates the balance and the transactions it has worked in. Only when the
            # two agree is the balance the sum of what the transaction list shows.
            balance = _parse_optional_decimal(item.get("balance"), field_name="balance")
            updated_at = _clean_text(item.get("balanceUpdatedAt"))
            is_settled = (
                updated_at is not None
                and _clean_text(item.get("matchingTransactionsAt")) == updated_at
            )
            accounts.append(
                BankFeedAccount(
                    account_number=norm_num,
                    external_id=raw_num,
                    name=_clean_text(item.get("name")) or format_bank_account(norm_num),
                    account_type=str(item.get("type") or "").strip() or "Operational",
                    current_balance=balance if is_settled else None,
                )
            )
        return accounts

    async def fetch_account_transactions(
        self,
        *,
        credentials: dict[str, Any],
        account: BankFeedAccount,
        start_date: date,
        end_date: date,
        http_client: httpx.AsyncClient,
    ) -> BankFeedBatch:
        """Fetch booked transactions for one Folio account over ``[start_date, end_date]``."""
        api_key = require_non_empty(credentials, "api_key", label="API-nøkkel fra Folio")
        url = _build_folio_url(f"/accounts/{quote(account.external_id, safe='')}/transactions")
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "GET",
            url,
            provider_name="Folio",
            headers=_folio_headers(api_key),
            params={"startDate": start_date.isoformat(), "endDate": end_date.isoformat()},
        )
        if status_code in {401, 403}:
            raise ConnectorAuthError(
                "Folio avviste tilgang til kontotransaksjoner. Kontroller API-nøkkelen."
            )
        if status_code == 404:
            raise ConnectorSyncError(
                f"Folio fant ikke konto {format_bank_account(account.account_number)} (HTTP 404)"
            )
        if status_code >= 400:
            raise ConnectorSyncError(
                f"Folio svarte med HTTP {status_code} ved henting av transaksjoner"
            )

        body = parse_decimal_json(raw_body, provider_name="Folio")
        if not isinstance(body, dict):
            raise ConnectorSyncError("Folio returnerte ugyldig transaksjonssvar")

        tx_container = body.get("transactions")
        if not isinstance(tx_container, dict):
            raise ConnectorSyncError("Folio returnerte ugyldig transaksjonssvar")

        raw_booked_list = tx_container.get("booked")
        if raw_booked_list is None:
            raw_booked_list = []
        if not isinstance(raw_booked_list, list):
            raise ConnectorSyncError("Folio returnerte ugyldig transaksjonssvar")

        raw_pending = tx_container.get("pending")
        skipped_unbooked = len(raw_pending) if isinstance(raw_pending, list) else 0

        merchants_by_id: dict[str, str] = {}
        includes = body.get("includes")
        if isinstance(includes, dict) and isinstance(includes.get("merchants"), list):
            for merchant in includes["merchants"]:
                if isinstance(merchant, dict):
                    mid = _clean_text(merchant.get("id"))
                    mname = _clean_text(merchant.get("name"))
                    if mid and mname:
                        merchants_by_id[mid] = mname

        booked: list[BankFeedTransaction] = []
        for item in raw_booked_list:
            if not isinstance(item, dict):
                skipped_unbooked += 1
                continue
            # Defensively skip any non-booked status or entry missing bookingDate.
            raw_status = _clean_text(item.get("status"))
            if raw_status is not None and raw_status.lower() != "booked":
                skipped_unbooked += 1
                continue
            booking_date = _parse_iso_date(item.get("bookingDate"))
            if booking_date is None:
                skipped_unbooked += 1
                continue

            tx_id = _clean_text(item.get("id"))
            if not tx_id:
                skipped_unbooked += 1
                continue

            tx_amount_obj = item.get("transactionAmount")
            if not isinstance(tx_amount_obj, dict):
                raise ConnectorSyncError("Folio returnerte et ugyldig beløp for transactionAmount")
            raw_amount = _parse_decimal(
                tx_amount_obj.get("amount"), field_name="transactionAmount.amount"
            )
            abs_amount = abs(raw_amount).quantize(ORE, rounding=ROUND_HALF_UP)
            if abs_amount <= ZERO:
                skipped_unbooked += 1
                continue
            tx_currency = (_clean_text(tx_amount_obj.get("currency")) or "NOK").upper()

            orig_amount: Decimal | None = None
            orig_currency: str | None = None
            ccy_amount_obj = item.get("currencyAmount")
            if isinstance(ccy_amount_obj, dict):
                parsed_orig = _parse_optional_decimal(
                    ccy_amount_obj.get("amount"), field_name="currencyAmount.amount"
                )
                parsed_ccy = (_clean_text(ccy_amount_obj.get("currency")) or "").upper()
                if parsed_orig is not None and parsed_ccy and parsed_ccy != tx_currency:
                    orig_amount = abs(parsed_orig).quantize(ORE, rounding=ROUND_HALF_UP)
                    orig_currency = parsed_ccy

            raw_creditor = item.get("creditor")
            creditor: dict[str, Any] = raw_creditor if isinstance(raw_creditor, dict) else {}
            raw_debtor = item.get("debtor")
            debtor: dict[str, Any] = raw_debtor if isinstance(raw_debtor, dict) else {}
            creditor_name = _clean_text(creditor.get("name"))
            creditor_acc = normalize_account_number(creditor.get("accountNumber"))
            debtor_name = _clean_text(debtor.get("name"))
            debtor_acc = normalize_account_number(debtor.get("accountNumber"))

            card_auth = item.get("cardAuthorization")
            has_card_auth = isinstance(card_auth, dict)
            card_merchant_name: str | None = None
            if isinstance(card_auth, dict):
                mid = _clean_text(card_auth.get("merchantId"))
                card_merchant_name = (merchants_by_id.get(mid) if mid else None) or _clean_text(
                    card_auth.get("merchantName")
                )

            direction = _resolve_direction(
                raw_amount=raw_amount,
                account_number_norm=account.account_number,
                creditor_account_norm=creditor_acc,
                debtor_account_norm=debtor_acc,
                creditor_name=creditor_name,
                debtor_name=debtor_name,
                has_card_auth=has_card_auth,
            )

            payer_or_payee = debtor_name if direction is CashFlowDirection.INN else creditor_name
            description = _clean_text(item.get("description"))
            booked.append(
                BankFeedTransaction(
                    id=tx_id,
                    booking_date=booking_date,
                    direction=direction,
                    amount=abs_amount,
                    currency=tx_currency,
                    counterparty_name=payer_or_payee or card_merchant_name,
                    # The payer's own words first, so the movement reads as it does in the bank.
                    message=_clean_text(item.get("message")) or description,
                    details=(
                        description,
                        _clean_text(item.get("purpose")),
                        _clean_text(item.get("note")),
                    ),
                    kid=_clean_text(item.get("kid")),
                    original_amount=orig_amount,
                    original_currency=orig_currency,
                    raw=item,
                )
            )

        return BankFeedBatch(booked=tuple(booked), skipped_unbooked=skipped_unbooked)

    async def fetch_account_balance(
        self,
        *,
        credentials: dict[str, Any],
        account: BankFeedAccount,
        as_of_date: date,
        http_client: httpx.AsyncClient,
    ) -> BankFeedBalance | None:
        """Fetch historical incoming/outgoing balance for one account on ``as_of_date``."""
        api_key = require_non_empty(credentials, "api_key", label="API-nøkkel fra Folio")
        url = _build_folio_url(
            f"/accounts/{quote(account.external_id, safe='')}/balance/{as_of_date.isoformat()}"
        )
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "GET",
            url,
            provider_name="Folio",
            headers=_folio_headers(api_key),
        )
        if status_code in {401, 403}:
            raise ConnectorAuthError(
                "Folio avviste tilgang til kontosaldo. Kontroller API-nøkkelen."
            )
        if status_code == 404:
            return None
        if status_code >= 400:
            raise ConnectorSyncError(
                f"Folio svarte med HTTP {status_code} ved henting av kontosaldo"
            )

        body = parse_decimal_json(raw_body, provider_name="Folio")
        if not isinstance(body, dict):
            raise ConnectorSyncError("Folio returnerte ugyldig saldosvar")

        incoming = _parse_optional_decimal(
            body.get("incomingBalance"), field_name="incomingBalance"
        )
        outgoing = _parse_optional_decimal(
            body.get("outgoingBalance"), field_name="outgoingBalance"
        )
        if incoming is None and outgoing is None:
            return None
        return BankFeedBalance(as_of_date=as_of_date, opening=incoming, closing=outgoing)
