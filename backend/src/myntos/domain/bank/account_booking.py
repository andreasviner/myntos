"""Direct NS 4102 account-number resolution for Bank reconciliation booking (feedback #41, #42).

Lets experienced users and accountants book an unmatched bank statement line
directly to any active NS 4102 account (e.g. ``8079 Annen finansinntekt``,
``6600 Reparasjon og vedlikehold``, ``1500 Kundefordringer`` + customer, or
``2400 Leverandørgjeld`` + supplier) without hunting through the simplified
category dropdown:

- ``1500`` on an incoming bank line routes seamlessly into
  ``kundefordring_oppgjor`` (VAT ``0``) so opening-balance receivables clear
  automatically in reskontro.
- ``2400`` on an outgoing bank line routes seamlessly into
  ``leverandorgjeld_oppgjor`` (VAT ``0``) so opening-balance payables clear
  automatically in reskontro.
- Standard NS 4102 accounts in :data:`KNOWN_ACCOUNTS` that are not yet present
  in the company's ``account`` table (for example ``8079``) are auto-seeded
  on demand via :func:`kontoplan.ensure_seeded_account` with their standard
  SAF-T næringsspesifikasjon grouping, while locked system/VAT/closing accounts
  and deactivated company accounts remain strictly refused.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.brand import brand_name
from myntos.domain.bank.errors import BankMatchMismatchError
from myntos.domain.ledger import cashflow, kontoplan, landbruk, vatstatus
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    KNOWN_ACCOUNTS,
    LANDBRUK_ACCOUNTS_BY_NUMBER,
    NO_VAT_CODE,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    InactiveAccountError,
    InvalidAccountNumberError,
)
from myntos.domain.ledger.models import Account, AccountType, Company

_SUBLEDGER_CUSTOMER_TYPE = "kundefordring_oppgjor"
_SUBLEDGER_SUPPLIER_TYPE = "leverandorgjeld_oppgjor"


@dataclass(frozen=True)
class ResolvedBankBookingTarget:
    """Resolved cashflow type, optional explicit account override, and effective VAT code."""

    type_code: str
    account_number: str | None
    tax_code: str | None


def is_auto_seedable_standard_account(
    account_number: str,
    *,
    segments: frozenset[str],
) -> bool:
    """True when ``account_number`` is a non-locked NS 4102 seed eligible for auto-seeding."""
    if account_number in kontoplan.LOCKED_ACCOUNTS:
        return False
    if account_number in LANDBRUK_ACCOUNTS_BY_NUMBER:
        return landbruk.SEGMENT in segments
    return account_number in KNOWN_ACCOUNTS


async def ensure_eligible_account(
    db: AsyncSession,
    *,
    company: Company,
    account_number: str,
    segments: frozenset[str],
) -> Account:
    """Validate ``account_number`` for direct booking, auto-seeding eligible NS 4102 seeds."""
    if "\x00" in account_number:
        raise AccountNotFoundError(
            f"kontoplanen har ingen konto {account_number.replace(chr(0), '')}"
        )
    if account_number in kontoplan.LOCKED_ACCOUNTS:
        raise InvalidAccountNumberError(
            f"konto {account_number} brukes av {brand_name()} selv og kan ikke velges for et bilag"
        )
    account = await db.scalar(
        select(Account).where(
            Account.company_id == company.id,
            Account.account_number == account_number,
        )
    )
    if account is not None:
        if not account.is_active:
            raise InactiveAccountError(
                f"konto {account.account_number} er deaktivert. Aktiver den i kontoplanen, eller "
                "velg en annen konto"
            )
        return account

    if is_auto_seedable_standard_account(account_number, segments=segments):
        return await kontoplan.ensure_seeded_account(db, company=company, number=account_number)

    raise AccountNotFoundError(f"kontoplanen har ingen konto {account_number}")


def _exact_type_for_account(
    *,
    account_number: str,
    direction: CashFlowDirection,
    segments: frozenset[str],
    registered: bool,
    organisation_form: str | None = None,
) -> str | None:
    candidates = [
        entry
        for entry in cashflow.types_for(
            direction, segments=segments, organisation_form=organisation_form
        )
        if entry.account_number == account_number
        and (registered or entry.code not in vatstatus.REGISTERED_ONLY_TYPES)
    ]
    if not candidates:
        return None
    for entry in candidates:
        if entry.reverses is None:
            return entry.code
    return candidates[0].code


async def resolve_bank_booking_target(
    db: AsyncSession,
    *,
    company: Company,
    direction: CashFlowDirection,
    type_code: str | None,
    account_number: str | None,
    tax_code: str | None,
    occurred_on: date,
    forbid_income: bool = False,
) -> ResolvedBankBookingTarget:
    """Resolve ``(type_code, account_number, tax_code)`` for booking a bank statement line."""
    cleaned_type = (type_code or "").strip() or None
    cleaned_account = (account_number or "").strip() or None
    if cleaned_account is not None and "\x00" in cleaned_account:
        raise AccountNotFoundError(
            f"kontoplanen har ingen konto {cleaned_account.replace(chr(0), '')}"
        )
    segments = landbruk.segments_for(company)

    if cleaned_type is not None:
        if cleaned_account is not None and cleaned_account not in (
            RECEIVABLES_ACCOUNT,
            PAYABLES_ACCOUNT,
        ):
            # Allow same-type override onto an eligible standard NS 4102 seed not
            # yet present in the company's chart (e.g. 8079 under renteinntekt).
            existing = await db.scalar(
                select(Account).where(
                    Account.company_id == company.id,
                    Account.account_number == cleaned_account,
                )
            )
            if existing is None and is_auto_seedable_standard_account(
                cleaned_account, segments=segments
            ):
                await kontoplan.ensure_seeded_account(db, company=company, number=cleaned_account)
        return ResolvedBankBookingTarget(
            type_code=cleaned_type,
            account_number=cleaned_account,
            tax_code=tax_code,
        )

    if cleaned_account is None:
        raise InvalidAccountNumberError(
            "oppgi enten kategori (type_code) eller kontonummer (account_number)"
        )

    # Bridge 1500 / 2400 directly into the subledger settlement categories so
    # onboarding users can settle opening-balance receivables/payables by
    # picking konto 1500 or 2400 directly (feedback #41 + #42).
    if cleaned_account == RECEIVABLES_ACCOUNT:
        if direction is not CashFlowDirection.INN:
            raise BankMatchMismatchError(
                "konto 1500 (Kundefordringer) brukes ved innbetalinger fra kunder (penger inn)"
            )
        return ResolvedBankBookingTarget(
            type_code=_SUBLEDGER_CUSTOMER_TYPE,
            account_number=None,
            tax_code=tax_code or NO_VAT_CODE,
        )
    if cleaned_account == PAYABLES_ACCOUNT:
        if direction is not CashFlowDirection.UT:
            raise BankMatchMismatchError(
                "konto 2400 (Leverandørgjeld) brukes ved utbetalinger til leverandører (penger ut)"
            )
        return ResolvedBankBookingTarget(
            type_code=_SUBLEDGER_SUPPLIER_TYPE,
            account_number=None,
            tax_code=tax_code or NO_VAT_CODE,
        )

    registered = vatstatus.registered_on(company, occurred_on)
    account = await ensure_eligible_account(
        db,
        company=company,
        account_number=cleaned_account,
        segments=segments,
    )
    account_type = account.account_type
    if forbid_income and account_type is AccountType.INNTEKT:
        raise InvalidAccountNumberError(
            f"inntektskonto {cleaned_account} kan ikke brukes på en innkommende faktura. "
            "Velg en kostnads- eller balansekonto"
        )

    exact = _exact_type_for_account(
        account_number=cleaned_account,
        direction=direction,
        segments=segments,
        registered=registered,
        organisation_form=company.organisation_form,
    )
    if direction is CashFlowDirection.INN:
        fallback = {
            AccountType.INNTEKT: "annen_inntekt",
            AccountType.KOSTNAD: "refusjon_annen_kostnad",
            AccountType.EIENDEL: "refusjon_driftsmiddel",
            AccountType.GJELD: "laneopptak",
            AccountType.EGENKAPITAL: "egenkapitalinnskudd",
        }[account_type]
    else:
        fallback = {
            AccountType.KOSTNAD: "annen_kostnad",
            AccountType.EIENDEL: "driftsmiddel",
            AccountType.GJELD: "avdrag_lan",
            AccountType.EGENKAPITAL: "privatuttak",
            AccountType.INNTEKT: "kreditnota_annen_inntekt",
        }[account_type]

    resolved_type = exact or fallback
    resolved_tax = tax_code
    is_fixed_asset = cleaned_account.startswith(("10", "11", "12"))
    if (
        resolved_tax is None
        and exact is None
        and (
            cleaned_account.startswith(("5", "8"))
            or account_type in (AccountType.GJELD, AccountType.EGENKAPITAL)
            or (account_type is AccountType.EIENDEL and not is_fixed_asset)
        )
    ):
        # Payroll (5xxx), financial (8xxx), liability/equity, and non-fixed-asset
        # balance-sheet accounts (13xx-19xx: receivables such as 1570, deposits,
        # prepayments, financial assets, bank, cash) carry no VAT by default;
        # avoid inheriting annen_inntekt/annen_kostnad/driftsmiddel's 25 %
        # default when the caller omitted tax_code.
        resolved_tax = NO_VAT_CODE

    return ResolvedBankBookingTarget(
        type_code=resolved_type,
        account_number=cleaned_account,
        tax_code=resolved_tax,
    )
