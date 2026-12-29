"""Resolve direct account-number booking for Mottatt (EHF and email/uploaded bilag).

When a bookkeeper or experienced user chooses a ledger account directly from the
company's kontoplan (for example ``6600 Reparasjon og vedlikehold``, ``1700
Forskuddsbetalt kostnad``, or ``2910 Gjeld til ansatte``) instead of picking
from the simplified cash-flow category list, both ``record_cash_flow`` and
``register_supplier_invoice`` still need a compatible ``CashFlowType.code`` so
``Transaction.voucher_type``, ``TransactionLine.entry_type``, direction, and
VAT-side rules stay consistent with SAF-T and MVA reporting.

This module maps an explicit ``account_number`` onto the most specific matching
category in the company's catalogue (or the canonical fallback for its
``AccountType``) while enforcing the exact same active/locked/side checks as
the rest of the ledger.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.brand import brand_name
from myntos.domain.ledger import cashflow, kontoplan, landbruk, vatstatus
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    KNOWN_ACCOUNTS,
    LANDBRUK_ACCOUNTS_BY_NUMBER,
    NO_VAT_CODE,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    InactiveAccountError,
    InvalidAccountNumberError,
)
from myntos.domain.ledger.models import Account, AccountType, Company
from myntos.domain.ledger.service.recording import CompositePart
from myntos.domain.leverandor.errors import InvalidSupplierInvoiceError
from myntos.domain.mottak.errors import MailDocumentInvalidError


@dataclass(frozen=True)
class ResolvedBookingTarget:
    """Resolved category, explicit account override, and effective VAT code."""

    type_code: str
    account_number: str | None
    tax_code: str | None


def resolve_credit_note_cashflow_type(type_code: str) -> str:
    """Ensure paid or private-outlay booking of a received credit note reverses the expense.

    When a caller passes an ordinary purchase/expense category (such as
    ``varekjop`` or ``kontorrekvisita``, direction ``ut``) with
    ``is_credit_note=True``, map it onto its derived ``refusjon_<code>`` twin
    (direction ``inn``, ``books_as=ut`` on the same account and VAT code) so
    cost and input VAT are credited and bank/outlay contra is debited instead of
    silently posting a second expense with inverted sign.
    """
    entry_type = cashflow.get_type(type_code)
    if entry_type.direction is CashFlowDirection.INN:
        return entry_type.code
    twin_code = f"refusjon_{entry_type.code}"
    if twin_code in cashflow.CASH_FLOW_TYPES:
        return twin_code
    raise MailDocumentInvalidError(
        f"kategorien «{entry_type.label}» kan ikke brukes som kreditnota ved "
        "kontantstrømbokføring. Velg en refusjonskategori (for eksempel "
        "refusjon_annen_kostnad) eller bokfør som leverandørkreditnota på konto 2400"
    )


def resolve_credit_note_composite_parts(parts: Sequence[CompositePart]) -> list[CompositePart]:
    """Map all-outflow composite lines onto ``refusjon_*`` twins when ``is_credit_note=True``."""
    part_list = list(parts)
    if any(
        cashflow.get_type(part.type_code).direction is CashFlowDirection.INN for part in part_list
    ):
        return part_list
    return [
        CompositePart(
            type_code=resolve_credit_note_cashflow_type(part.type_code),
            gross_amount=part.gross_amount,
            tax_code=part.tax_code,
            account_number=part.account_number,
            description=part.description,
            dimension_value_ids=part.dimension_value_ids,
            party_pk=part.party_pk,
        )
        for part in part_list
    ]


async def _resolve_account_type(
    db: AsyncSession,
    *,
    company: Company,
    account_number: str,
    segments: frozenset[str],
) -> AccountType:
    """Validate ``account_number`` against ``company``'s kontoplan and return its type."""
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
        return account.account_type

    if account_number in LANDBRUK_ACCOUNTS_BY_NUMBER:
        if landbruk.SEGMENT in segments:
            seeded = await kontoplan.ensure_seeded_account(
                db, company=company, number=account_number
            )
            return seeded.account_type
        raise AccountNotFoundError(f"kontoplanen har ingen konto {account_number}")
    if account_number in KNOWN_ACCOUNTS:
        seeded = await kontoplan.ensure_seeded_account(db, company=company, number=account_number)
        return seeded.account_type

    raise AccountNotFoundError(f"kontoplanen har ingen konto {account_number}")


def _exact_type_for_account(
    *,
    account_number: str,
    direction: CashFlowDirection,
    books_as: CashFlowDirection | None,
    prefer_reversal: bool,
    segments: frozenset[str],
    registered: bool,
    organisation_form: str | None = None,
) -> str | None:
    """Find a catalogue type whose own account is ``account_number``, if any."""
    candidates = [
        entry
        for entry in cashflow.types_for(
            direction, segments=segments, organisation_form=organisation_form
        )
        if entry.account_number == account_number
        and (books_as is None or entry.books_as is books_as)
        and (registered or entry.code not in vatstatus.REGISTERED_ONLY_TYPES)
    ]
    if not candidates:
        return None
    if prefer_reversal:
        for entry in candidates:
            if entry.reverses is not None:
                return entry.code
    else:
        for entry in candidates:
            if entry.reverses is None:
                return entry.code
    return candidates[0].code


async def ensure_line_accounts_seeded(
    db: AsyncSession,
    *,
    company: Company,
    account_numbers: Sequence[str | None],
) -> None:
    """Seed any known NS 4102 / farm accounts referenced by Mottatt booking lines on demand."""
    segments = landbruk.segments_for(company)
    unique_numbers = sorted(
        {
            cleaned
            for raw in account_numbers
            if (cleaned := (raw or "").strip()) and cleaned not in kontoplan.LOCKED_ACCOUNTS
        }
    )
    if not unique_numbers:
        return
    existing = set(
        await db.scalars(
            select(Account.account_number).where(
                Account.company_id == company.id,
                Account.account_number.in_(unique_numbers),
            )
        )
    )
    for number in unique_numbers:
        if number in existing:
            continue
        if (number in LANDBRUK_ACCOUNTS_BY_NUMBER and landbruk.SEGMENT in segments) or (
            number in KNOWN_ACCOUNTS and number not in LANDBRUK_ACCOUNTS_BY_NUMBER
        ):
            await kontoplan.ensure_seeded_account(db, company=company, number=number)


async def resolve_booking_target(
    db: AsyncSession,
    *,
    company: Company,
    type_code: str | None,
    account_number: str | None,
    tax_code: str | None,
    occurred_on: date,
    as_supplier_invoice: bool,
    is_credit_note: bool,
    forbid_income: bool = False,
) -> ResolvedBookingTarget:
    """Resolve ``(type_code, account_number, tax_code)`` for Mottatt booking.

    When ``type_code`` is supplied, preserves existing category-based booking
    behaviour unchanged (including optional same-type ``account_number``
    overrides). When ``type_code`` is omitted and ``account_number`` is
    supplied, resolves the matching category for that account across every
    eligible account class in the company's chart of accounts.
    """
    cleaned_type = (type_code or "").strip() or None
    cleaned_account = (account_number or "").strip() or None
    segments = landbruk.segments_for(company)
    if cleaned_type is not None:
        if cleaned_account is not None:
            await ensure_line_accounts_seeded(
                db, company=company, account_numbers=(cleaned_account,)
            )
        return ResolvedBookingTarget(
            type_code=cleaned_type,
            account_number=cleaned_account,
            tax_code=tax_code,
        )
    if cleaned_account is None:
        raise InvalidAccountNumberError(
            "oppgi enten kategori (type_code) eller kontonummer (account_number)"
        )

    registered = vatstatus.registered_on(company, occurred_on)
    account_type = await _resolve_account_type(
        db,
        company=company,
        account_number=cleaned_account,
        segments=segments,
    )

    if as_supplier_invoice:
        if account_type is AccountType.INNTEKT:
            raise InvalidSupplierInvoiceError(
                f"inntektskonto {cleaned_account} kan ikke brukes på en leverandørfaktura "
                "på konto 2400. Velg en kostnads- eller balansekonto"
            )
        if is_credit_note:
            exact = _exact_type_for_account(
                account_number=cleaned_account,
                direction=CashFlowDirection.INN,
                books_as=CashFlowDirection.UT,
                prefer_reversal=True,
                segments=segments,
                registered=registered,
                organisation_form=company.organisation_form,
            )
            fallback = {
                AccountType.KOSTNAD: "refusjon_annen_kostnad",
                AccountType.EIENDEL: "refusjon_driftsmiddel",
                AccountType.GJELD: "avdrag_lan",
                AccountType.EGENKAPITAL: "privatuttak",
            }[account_type]
        else:
            exact = _exact_type_for_account(
                account_number=cleaned_account,
                direction=CashFlowDirection.UT,
                books_as=CashFlowDirection.UT,
                prefer_reversal=False,
                segments=segments,
                registered=registered,
                organisation_form=company.organisation_form,
            )
            fallback = {
                AccountType.KOSTNAD: "annen_kostnad",
                AccountType.EIENDEL: "driftsmiddel",
                AccountType.GJELD: "avdrag_lan",
                AccountType.EGENKAPITAL: "privatuttak",
            }[account_type]
    elif forbid_income and account_type is AccountType.INNTEKT:
        raise InvalidAccountNumberError(
            f"inntektskonto {cleaned_account} kan ikke brukes på en innkommende faktura. "
            "Velg en kostnads- eller balansekonto"
        )
    elif is_credit_note:
        exact = _exact_type_for_account(
            account_number=cleaned_account,
            direction=CashFlowDirection.INN,
            books_as=None,
            prefer_reversal=True,
            segments=segments,
            registered=registered,
            organisation_form=company.organisation_form,
        )
        fallback = {
            AccountType.KOSTNAD: "refusjon_annen_kostnad",
            AccountType.EIENDEL: "refusjon_driftsmiddel",
            AccountType.GJELD: "laneopptak",
            AccountType.EGENKAPITAL: "egenkapitalinnskudd",
            AccountType.INNTEKT: "annen_inntekt",
        }[account_type]
    elif account_type is AccountType.INNTEKT:
        exact = _exact_type_for_account(
            account_number=cleaned_account,
            direction=CashFlowDirection.INN,
            books_as=CashFlowDirection.INN,
            prefer_reversal=False,
            segments=segments,
            registered=registered,
            organisation_form=company.organisation_form,
        )
        fallback = "annen_inntekt"
    else:
        exact = _exact_type_for_account(
            account_number=cleaned_account,
            direction=CashFlowDirection.UT,
            books_as=CashFlowDirection.UT,
            prefer_reversal=False,
            segments=segments,
            registered=registered,
            organisation_form=company.organisation_form,
        )
        fallback = {
            AccountType.KOSTNAD: "annen_kostnad",
            AccountType.EIENDEL: "driftsmiddel",
            AccountType.GJELD: "avdrag_lan",
            AccountType.EGENKAPITAL: "privatuttak",
        }[account_type]

    resolved_type = exact or fallback
    resolved_tax = tax_code
    if resolved_tax is None and exact is None and cleaned_account.startswith(("5", "8")):
        # Payroll (5xxx) and financial (8xxx) accounts do not carry VAT; avoid
        # inheriting annen_kostnad's 25 % default when the caller omitted tax_code.
        resolved_tax = NO_VAT_CODE

    return ResolvedBookingTarget(
        type_code=resolved_type,
        account_number=cleaned_account,
        tax_code=resolved_tax,
    )
