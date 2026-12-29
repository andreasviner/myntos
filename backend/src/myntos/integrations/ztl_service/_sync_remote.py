"""Remote ZTL AIS fetch helpers (entries, balances, bank constraints, Norges Bank FX).

Split out of :mod:`myntos.integrations.ztl_service.sync` so all external HTTP
runs strictly before DB writes or savepoints.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc
from myntos.db.session import release_db_before_io
from myntos.domain.bank import camt
from myntos.domain.bank.errors import (
    BankStatementError,
    InvalidOpenBankingRequestError,
    UnsupportedStatementCurrencyError,
)
from myntos.domain.bank.payment_models import BankConnectedAccount, BankConsent
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.integrations import norgesbank, open_banking, ztl
from myntos.integrations.ztl import (
    PsuContext,
    ZtlAccountEntry,
    ZtlClient,
    ZtlSupportedBank,
)

from ._common import (
    logger,
)
from ._common import (
    pkg_oslo_now as oslo_now,
)
from ._common import (
    pkg_utc_now as utc_now,
)


@dataclass(frozen=True)
class _FetchedAccountSync:
    effective_from: date
    effective_to: date
    max_months: int | None
    max_note: str | None
    entries: list[ZtlAccountEntry]
    req_id: str | None
    balance_updated: bool
    booked_balance: Decimal | None
    available_balance: Decimal | None
    balance_currency: str
    balance_fetched_at: datetime | None
    skipped_unbooked: int
    parsed_entries: list[camt.ParsedEntry]
    has_verified_balance: bool
    closing_bal: Decimal


async def _bank_constraints_for_consent(
    consent: BankConsent, *, client: ZtlClient
) -> tuple[ZtlSupportedBank | None, ztl.ZtlBankConstraint | None]:
    if not consent.bic:
        return None, None
    country = "NO"
    if len(consent.bic) >= 6:
        cc = consent.bic[4:6].upper()
        if cc in {"NO", "SE", "DK"}:
            country = cc
    try:
        banks = await client.list_supported_banks(country)
    except (BankStatementError, httpx.HTTPError):
        logger.debug("Could not load ZTL bank constraints for consent %s", consent.id)
        return None, None
    bank = next((b for b in banks if b.bic == consent.bic.upper()), None)
    if bank is None:
        return None, None
    return bank, bank.effective_constraints(consent.bank_branch)


def _ztl_entry_to_provider_tx(entry: ZtlAccountEntry) -> open_banking.ProviderTransaction | None:
    if entry.booking_date is None or entry.amount <= ZERO:
        return None
    is_credit = entry.entry_type.strip().lower() == "credit"
    direction = CashFlowDirection.INN if is_credit else CashFlowDirection.UT
    counterparty = entry.debtor_name if is_credit else entry.creditor_name
    if not counterparty:
        counterparty = entry.creditor_name if is_credit else entry.debtor_name
    return open_banking.ProviderTransaction(
        booking_date=entry.booking_date,
        value_date=entry.value_date,
        amount=entry.amount,
        direction=direction,
        currency=entry.currency,
        counterparty_name=counterparty,
        remittance=entry.remittance_unstructured,
        kid=entry.remittance_reference,
        end_to_end_id=entry.end_to_end_id,
        provider_reference=entry.transaction_id,
        additional_info=entry.purpose_text,
    )


async def _fetch_account_sync_remote(
    db: AsyncSession,
    *,
    acct: BankConnectedAccount,
    consent: BankConsent,
    from_date: date | None,
    to_date: date | None,
    psu: PsuContext | None,
    client: ZtlClient,
) -> _FetchedAccountSync:
    """Fetch ZTL entries, balances, and ALL Norges Bank FX rates with zero DB writes."""
    ext_consent_id = consent.external_consent_id
    assert ext_consent_id is not None  # noqa: S101 - verified by caller
    ext_account_id = acct.external_account_id
    acct_id = acct.id
    acct_currency = acct.currency
    booked_balance = acct.booked_balance
    available_balance = acct.available_balance
    balance_currency = acct.balance_currency or acct.currency
    consent_granted_at = consent.granted_at

    await release_db_before_io(db)
    _, constraints = await _bank_constraints_for_consent(consent, client=client)
    max_months = constraints.ais_max_date_range_months if constraints else 12
    max_note = constraints.ais_max_date_range_note if constraints else None

    today = oslo_now().date()
    effective_to = to_date or today
    if from_date is not None:
        effective_from = from_date
    else:
        months_back = max_months or 12
        if (
            max_note
            and consent_granted_at is not None
            and (utc_now() - as_utc(consent_granted_at)) < timedelta(minutes=50)
            and "24" in max_note
        ):
            months_back = max(months_back, 24)
        effective_from = effective_to - timedelta(days=months_back * 30)

    if effective_from > effective_to:
        raise InvalidOpenBankingRequestError("Fra-dato kan ikke være etter til-dato.")

    entries, req_id = await client.get_account_entries(
        consent_id=ext_consent_id,
        account_id=ext_account_id,
        from_date=effective_from,
        to_date=effective_to,
        extended=True,
        psu=psu,
    )

    balance_updated = False
    balance_fetched_at: datetime | None = None
    balance_day: date | None = None
    try:
        bal = await client.get_account_balance(
            consent_id=ext_consent_id,
            account_id=ext_account_id,
            psu=psu,
        )
        booked_balance = bal.booked_amount
        available_balance = bal.available_amount
        balance_currency = bal.available_currency or bal.booked_currency or acct_currency
        balance_fetched_at = utc_now()
        balance_day = oslo_now(balance_fetched_at).date()
        balance_updated = True
    except (BankStatementError, httpx.HTTPError):
        logger.warning("Balance refresh during AIS sync failed for connected account %s", acct_id)

    skipped_unbooked = 0
    provider_txs: list[open_banking.ProviderTransaction] = []
    for entry in entries:
        if entry.status.strip().lower() != "booked":
            skipped_unbooked += 1
            continue
        converted = _ztl_entry_to_provider_tx(entry)
        if converted is not None:
            provider_txs.append(converted)

    parsed_entries = list(open_banking.provider_transactions_to_parsed_entries(provider_txs))

    # Convert foreign-currency entries and balance to NOK via Norges Bank BEFORE DB writes.
    rates: dict[tuple[str, date], Decimal] = {}
    if any(e.currency != camt.NOK for e in parsed_entries):
        converted_entries: list[camt.ParsedEntry] = []
        for parsed_entry in parsed_entries:
            if parsed_entry.currency == camt.NOK:
                converted_entries.append(parsed_entry)
                continue
            rate_key = (parsed_entry.currency, parsed_entry.booking_date)
            if rate_key not in rates:
                try:
                    quoted = await norgesbank.rate_for(
                        parsed_entry.currency, on=parsed_entry.booking_date
                    )
                except norgesbank.RateUnavailableError as error:
                    raise UnsupportedStatementCurrencyError(
                        f"Fant ikke valutakurs fra Norges Bank for {parsed_entry.currency} per "
                        f"{parsed_entry.booking_date.isoformat()}."
                    ) from error
                rates[rate_key] = quoted.kroner_per_unit
            nok_amount = (parsed_entry.amount * rates[rate_key]).quantize(ORE)
            converted_entries.append(
                camt.ParsedEntry(
                    booking_date=parsed_entry.booking_date,
                    value_date=parsed_entry.value_date,
                    amount=nok_amount,
                    direction=parsed_entry.direction,
                    currency=camt.NOK,
                    counterparty_name=parsed_entry.counterparty_name,
                    remittance=parsed_entry.remittance,
                    kid=parsed_entry.kid,
                    end_to_end_id=parsed_entry.end_to_end_id,
                    bank_reference=parsed_entry.bank_reference,
                    additional_info=parsed_entry.additional_info,
                    reversal=parsed_entry.reversal,
                    original_currency=parsed_entry.original_currency or parsed_entry.currency,
                    original_amount=parsed_entry.original_amount or parsed_entry.amount,
                )
            )
        parsed_entries = converted_entries

    has_verified_balance = booked_balance is not None and balance_day == effective_to
    closing_bal = ZERO
    if booked_balance is not None and has_verified_balance:
        bal_ccy = (balance_currency or acct_currency or camt.NOK).upper()
        if bal_ccy == camt.NOK:
            closing_bal = booked_balance.quantize(ORE)
        else:
            bal_rate_key = (bal_ccy, effective_to)
            if bal_rate_key not in rates:
                try:
                    quoted = await norgesbank.rate_for(bal_ccy, on=effective_to)
                    rates[bal_rate_key] = quoted.kroner_per_unit
                except norgesbank.RateUnavailableError:
                    logger.warning(
                        "Norges Bank FX rate unavailable for balance currency %s on %s "
                        "(connected account %s); omitting verified NOK closing balance",
                        bal_ccy,
                        effective_to.isoformat(),
                        acct_id,
                    )
                    has_verified_balance = False
            if has_verified_balance:
                closing_bal = (booked_balance * rates[bal_rate_key]).quantize(ORE)

    return _FetchedAccountSync(
        effective_from=effective_from,
        effective_to=effective_to,
        max_months=max_months,
        max_note=max_note,
        entries=entries,
        req_id=req_id,
        balance_updated=balance_updated,
        booked_balance=booked_balance,
        available_balance=available_balance,
        balance_currency=balance_currency,
        balance_fetched_at=balance_fetched_at,
        skipped_unbooked=skipped_unbooked,
        parsed_entries=parsed_entries,
        has_verified_balance=has_verified_balance,
        closing_bal=closing_bal,
    )
