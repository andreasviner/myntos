"""Private outlay (eier-/ansattutlegg) voucher booking for Mottatt documents.

When an owner or employee paid a business receipt out of pocket and forwarded
the receipt to Mottatt, booking it against 1920 Bankinnskudd would falsely
reduce the company's bank balance and fail bank reconciliation. Instead, this
module posts one immutable, balanced double-entry voucher into the manual
journal (``MANUELT``) crediting the statutory private/outlay contra account:

- Sole proprietorship / partnership / private profile (ENK, ANS, DA, PRIVAT):
  ``2060 Privatkonto`` by default, or ``2910 Gjeld til ansatte`` when
  ``paid_by_role="ansatt"``.
- Separate legal entity (AS, ASA, SA, NUF, STI, FLI, etc.):
  ``2910 Gjeld til ansatte`` by default (or when ``paid_by_role="ansatt"``),
  and ``2915 Kortsiktig gjeld til aksjonær`` when ``paid_by_role="eier"``.

Reuses the ledger's exact VAT calculation, account validation, and dimension
allocation (:func:`myntos.domain.ledger.service.allocation._trade`) and writes
a § 5-12 :class:`VoucherExplanation` so the voucher is auditable, reversible
under ``/manuelt-bilag/``, and included accurately in MVA and SAF-T exports.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import cashflow, dimensions, kontoplan, landbruk, parties, posting
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    EMPLOYEE_PAYABLES_ACCOUNT,
    MANUAL_VOUCHER_TYPE,
    PRIVATE_ACCOUNT,
    SHORT_TERM_SHAREHOLDER_LOAN_ACCOUNT,
)
from myntos.domain.ledger.errors import (
    CashFlowTypeNotAllowedError,
    ChartIncompleteError,
    InactiveAccountError,
    InvalidCompositeEntryError,
)
from myntos.domain.ledger.lookups import write_voucher_explanation
from myntos.domain.ledger.models import (
    Account,
    Company,
    Party,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.service._common import MAX_COMPOSITE_PARTS, ZERO
from myntos.domain.ledger.service.allocation import (
    _accounts_for,
    _allocate,
    _check_gross,
    _next_voucher_number,
    _numbered,
    _trade,
)
from myntos.domain.ledger.service.financial_years import ensure_financial_year
from myntos.domain.ledger.service.recording import CompositePart
from myntos.domain.manuelt_bilag.service import _journal as _manual_journal
from myntos.domain.mottak import account_booking as mottak_account_booking
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak.errors import MailDocumentInvalidError

PaidByRole = Literal["eier", "ansatt"]


def resolve_outlay_contra_account(
    company: Company,
    *,
    paid_by_role: PaidByRole | None = None,
) -> tuple[str, str]:
    """Return ``(account_number, role_label)`` for a private outlay on ``company``."""
    if paid_by_role == "ansatt":
        return EMPLOYEE_PAYABLES_ACCOUNT, "ansatt"
    if cashflow.allows_private_withdrawal(company.organisation_form):
        return PRIVATE_ACCOUNT, "eier"
    if paid_by_role == "eier":
        return SHORT_TERM_SHAREHOLDER_LOAN_ACCOUNT, "eier"
    return EMPLOYEE_PAYABLES_ACCOUNT, "ansatt/eier"


async def _ensure_contra_account(
    db: AsyncSession,
    *,
    company: Company,
    accounts: dict[str, Account],
    contra_number: str,
) -> Account:
    account = accounts.get(contra_number)
    if account is None:
        if contra_number in (EMPLOYEE_PAYABLES_ACCOUNT, SHORT_TERM_SHAREHOLDER_LOAN_ACCOUNT):
            account = await kontoplan.ensure_seeded_account(
                db, company=company, number=contra_number
            )
            accounts[contra_number] = account
        else:
            raise ChartIncompleteError(f"kontoplanen mangler konto {contra_number}")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {account.account_number} er deaktivert. Aktiver den i kontoplanen, eller "
            "velg en annen betalingsmåte"
        )
    return account


def _outlay_texts(
    *,
    description: str,
    contra_account: Account,
    role_label: str,
    paid_by_name: str | None,
) -> tuple[str, str]:
    cleaned_name = email_parser._clean_single_line(paid_by_name, limit=200)
    payer = f"{role_label}: {cleaned_name}" if cleaned_name else role_label
    line_text = f"Privat utlegg ({payer}) \u2013 {description}"[:255]
    explanation = (
        f"Bokført fra Mottatt som privat utlegg betalt av {payer} "
        f"(motkonto {contra_account.account_number} {contra_account.description})."
    )[:1000]
    return line_text, explanation


async def record_private_outlay(
    db: AsyncSession,
    *,
    company: Company,
    occurred_on: date,
    description: str,
    gross_amount: Decimal | None,
    type_code: str | None,
    account_number: str | None,
    tax_code: str | None,
    lines: Sequence[CompositePart] | None,
    party_id: int | None,
    dimension_value_ids: Sequence[int],
    is_credit_note: bool,
    paid_by_role: PaidByRole | None,
    paid_by_name: str | None,
    created_by_user_id: int | None,
) -> Transaction:
    """Post a received receipt paid privately by the owner or an employee."""
    cleaned_description = email_parser._clean_single_line(description, limit=255)
    if not cleaned_description:
        raise MailDocumentInvalidError("beskrivelsen kan ikke være tom")
    description = cleaned_description
    contra_number, role_label = resolve_outlay_contra_account(company, paid_by_role=paid_by_role)

    if lines is not None and len(lines) > 0:
        if len(lines) < 2:
            raise InvalidCompositeEntryError(
                "et sammensatt bilag må ha minst to linjer. En enkelt linje føres som et vanlig "
                "utlegg"
            )
        if len(lines) > MAX_COMPOSITE_PARTS:
            raise InvalidCompositeEntryError(
                f"et sammensatt bilag kan ha høyst {MAX_COMPOSITE_PARTS} linjer"
            )
        part_specs: list[
            tuple[
                cashflow.CashFlowType,
                Decimal,
                str | None,
                str | None,
                str,
                tuple[int, ...],
                int | None,
            ]
        ] = []
        effective_lines = (
            mottak_account_booking.resolve_credit_note_composite_parts(lines)
            if is_credit_note
            else list(lines)
        )
        for part in effective_lines:
            entry_type = cashflow.get_type(part.type_code)
            if (
                entry_type.code == cashflow.PRIVATE_WITHDRAWAL_TYPE_CODE
                and not cashflow.allows_private_withdrawal(company.organisation_form)
            ):
                raise CashFlowTypeNotAllowedError(
                    cashflow.private_withdrawal_refusal_message(company.organisation_form)
                )
            if entry_type.books_as is CashFlowDirection.INN:
                raise MailDocumentInvalidError(
                    "inntektslinjer kan ikke føres som privat utlegg. Før inntekter via bank "
                    "eller faktura"
                )
            landbruk.require_segment(company, entry_type.segment)
            gross = _check_gross(part.gross_amount)
            cleaned_line_desc = (
                email_parser._clean_single_line(part.description, limit=255) or description
            )
            part_specs.append(
                (
                    entry_type,
                    gross,
                    part.tax_code,
                    part.account_number,
                    cleaned_line_desc,
                    tuple(part.dimension_value_ids),
                    part.party_pk,
                )
            )
        await mottak_account_booking.ensure_line_accounts_seeded(
            db,
            company=company,
            account_numbers=[spec[3] for spec in part_specs],
        )
    else:
        if gross_amount is None:
            raise MailDocumentInvalidError(
                "oppgi beløp (gross_amount) når du ikke sender linjer (lines)"
            )
        gross = _check_gross(gross_amount)
        resolved = await mottak_account_booking.resolve_booking_target(
            db,
            company=company,
            type_code=type_code,
            account_number=account_number,
            tax_code=tax_code,
            occurred_on=occurred_on,
            as_supplier_invoice=False,
            is_credit_note=is_credit_note,
            forbid_income=True,
        )
        resolved_type_code = (
            mottak_account_booking.resolve_credit_note_cashflow_type(resolved.type_code)
            if is_credit_note
            else resolved.type_code
        )
        entry_type = cashflow.get_type(resolved_type_code)
        if (
            entry_type.code == cashflow.PRIVATE_WITHDRAWAL_TYPE_CODE
            and not cashflow.allows_private_withdrawal(company.organisation_form)
        ):
            raise CashFlowTypeNotAllowedError(
                cashflow.private_withdrawal_refusal_message(company.organisation_form)
            )
        if entry_type.books_as is CashFlowDirection.INN:
            raise MailDocumentInvalidError(
                "inntekt kan ikke føres som privat utlegg. Før inntekter via bank eller faktura"
            )
        landbruk.require_segment(company, entry_type.segment)
        part_specs = [
            (
                entry_type,
                gross,
                resolved.tax_code,
                resolved.account_number,
                description,
                tuple(dimension_value_ids),
                None,
            )
        ]

    financial_year = await ensure_financial_year(db, company, occurred_on.year, on=occurred_on)
    journal = await _manual_journal(db, company)
    accounts = await _accounts_for(
        db,
        company,
        [(spec[0], spec[3]) for spec in part_specs],
    )
    contra_account = await _ensure_contra_account(
        db,
        company=company,
        accounts=accounts,
        contra_number=contra_number,
    )

    voucher_party: Party | None = (
        None
        if party_id is None
        else await parties.get_party(db, company=company, party_pk=party_id)
    )

    trades = []
    for (
        entry_type,
        gross,
        line_tax,
        line_account,
        line_desc,
        line_dims,
        line_party_pk,
    ) in part_specs:
        effective_acct = (line_account or "").strip() or entry_type.account_number
        if effective_acct == contra_account.account_number:
            raise MailDocumentInvalidError(
                f"utlegget kan ikke føres både mot og på konto {contra_account.account_number}. "
                "Velg en kostnads- eller balansekonto for selve kjøpet"
            )
        line_party = (
            await parties.get_party(db, company=company, party_pk=line_party_pk)
            if line_party_pk is not None
            else voucher_party
        )
        chosen_dims = await dimensions.resolve(db, company=company, value_ids=line_dims)
        trade = await _trade(
            db,
            company=company,
            entry_type=entry_type,
            occurred_on=occurred_on,
            gross=gross,
            description=line_desc,
            tax_code=line_tax,
            account_number=line_account,
            party=line_party,
            accounts=accounts,
        )
        _allocate(trade, chosen_dims)
        trades.append(trade)

    net = sum((trade.cash for trade in trades), ZERO)
    if net == ZERO:
        raise InvalidCompositeEntryError(
            "linjene går i null, så utlegget har ikke noe beløp å føre mot privatkonto eller "
            "ansattgjeld"
        )

    contra_desc, explanation = _outlay_texts(
        description=description,
        contra_account=contra_account,
        role_label=role_label,
        paid_by_name=paid_by_name,
    )
    contra_line = TransactionLine(
        account=contra_account,
        description=contra_desc,
        debit=max(ZERO, net),
        credit=-net if net < ZERO else ZERO,
    )

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await _next_voucher_number(db, journal.id, financial_year.year),
        financial_year=financial_year.year,
        period=occurred_on.month,
        transaction_date=occurred_on,
        gl_posting_date=occurred_on,
        description=description.strip()[:255],
        voucher_type=MANUAL_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = _numbered(
        [*(line for trade in trades for line in trade.lines), contra_line]
    )
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    await write_voucher_explanation(db, company, transaction, explanation)
    return transaction
