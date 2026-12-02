"""Year-end unrealized foreign-currency revaluation (valutavurdering, regnskapsloven § 5-9).

Norwegian accounting law requires open monetary items in foreign currency —
open customer receivables on ``1500 Kundefordringer`` and open supplier payables
on ``2400 Leverandørgjeld`` — to be restated at the closing-date exchange rate
(typically Norges Bank's midkurs on ``YYYY-12-31``):

- **Receivable (1500)** or **supplier credit note (2400 debit)**:
  ``closing_nok > carrying_nok`` -> unrealized FX gain (**Dr 1500/2400 / Cr 8060**).
  ``closing_nok < carrying_nok`` -> unrealized FX loss (**Dr 8160 / Cr 1500/2400**).
- **Payable (2400 credit)**:
  ``closing_nok < carrying_nok`` -> unrealized FX gain (**Dr 2400 / Cr 8060**).
  ``closing_nok > carrying_nok`` -> unrealized FX loss (**Dr 8160 / Cr 2400**).

Unrealized FX gains (``8060 Valutagevinst``) and unrealized FX losses
(``8160 Valutatap``) are always presented gross on separate lines, VAT-free.
Revaluation lines on ``1500``/``2400`` carry the counterparty's ``party_id`` so
sub-ledgers agree with the GL, and deliberately leave ``settles_document_pk``
and ``settles_supplier_invoice_pk`` unset so invoice payment status is never
mutated. The posted voucher lives in journal ``BILAG`` with
``voucher_type="valutavurdering"`` and can be reversed directly via standard
voucher reversal (``POST /api/v1/companies/{company_id}/cashflow/{voucher_id}/reversal``).
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.payments import _signed_doc_amount
from myntos.domain.faktura.service import lookup_exchange_rate
from myntos.domain.faktura.totals import effective_exchange_rate, nok_restatement, totals
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BAD_DEBT_VOUCHER_TYPE,
    CREDIT_NOTE_REFUND_VOUCHER_TYPE,
    FX_GAIN_ACCOUNT,
    FX_LOSS_ACCOUNT,
    FX_REVALUATION_VOUCHER_TYPE,
    OPPGJOR_JOURNAL_ID,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    REMINDER_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import ChartIncompleteError
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.leverandor.errors import InvalidSupplierInvoiceError
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.service import (
    _RATE_SCALE,
    _signed_inv_amount,
    _validate_currency,
    _validate_exchange_rate,
    effective_nok_gross,
)
from myntos.domain.oppgjor.common import ensure_oppgjor_journal, period_warnings

_DESCRIPTION_LENGTH = 255


class FxRevaluationKind(enum.StrEnum):
    """Whether an open foreign-currency balance belongs to AR (1500) or AP (2400)."""

    KUNDEFORDRING = "kundefordring"
    LEVERANDORGJELD = "leverandorgjeld"


@dataclass(frozen=True)
class FxClosingRate:
    """Closing exchange rate used for one foreign currency on ``as_of_date``."""

    currency: str
    closing_rate: Decimal
    quoted_on: date
    source: Literal["norges_bank", "manuell"]


@dataclass(frozen=True)
class FxRevaluationItem:
    """One open foreign-currency invoice restated to the closing-date rate."""

    kind: FxRevaluationKind
    account_number: str
    document_id: int
    document_number: str
    document_date: date
    party_id: int | None
    party_name: str
    is_credit_note: bool
    currency: str
    open_foreign_amount: Decimal
    carrying_rate: Decimal
    carrying_nok: Decimal
    closing_rate: Decimal
    closing_nok: Decimal
    unrealized_gain: Decimal
    unrealized_loss: Decimal
    fx_difference: Decimal


@dataclass(frozen=True)
class FxRevaluationVoucherLine:
    """One balanced double-entry line in the revaluation voucher."""

    account_number: str
    account_description: str
    party_id: int | None
    party_name: str | None
    description: str
    debit: Decimal
    credit: Decimal


@dataclass(frozen=True)
class FxRevaluationPreview:
    """Read-only year-end FX revaluation calculation and balanced voucher preview."""

    as_of_date: date
    closing_rates: tuple[FxClosingRate, ...]
    items: tuple[FxRevaluationItem, ...]
    total_unrealized_gain: Decimal
    total_unrealized_loss: Decimal
    net_fx_effect: Decimal
    total_debit: Decimal
    total_credit: Decimal
    lines: tuple[FxRevaluationVoucherLine, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class FxRevaluationBooked:
    """Posted year-end FX revaluation voucher plus its full item breakdown."""

    preview: FxRevaluationPreview
    voucher_id: int
    voucher_no: str
    journal_id: str
    voucher_type: str
    description: str
    total_debit: Decimal
    total_credit: Decimal


@dataclass(frozen=True)
class _OpenFxPosition:
    kind: FxRevaluationKind
    account_number: str
    document_id: int
    document_number: str
    document_date: date
    party_id: int | None
    party_name: str
    is_credit_note: bool
    currency: str
    open_foreign_amount: Decimal
    carrying_rate: Decimal
    carrying_nok: Decimal


async def _open_customer_fx_positions(
    db: AsyncSession,
    *,
    company: Company,
    as_of_date: date,
) -> list[_OpenFxPosition]:
    """Open foreign-currency sales invoices on 1500 as of ``as_of_date``."""
    docs = list(
        await db.scalars(
            select(SalesDocument)
            .options(
                selectinload(SalesDocument.lines),
                selectinload(SalesDocument.party),
            )
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
                SalesDocument.document_type == DocumentType.FAKTURA,
                SalesDocument.currency_code != "NOK",
                SalesDocument.issue_date <= as_of_date,
            )
            .order_by(SalesDocument.issue_date, SalesDocument.id)
        )
    )
    if not docs:
        return []

    doc_by_id = {doc.id: doc for doc in docs}
    doc_ids = list(doc_by_id)

    # Credit notes issued on or before as_of_date reducing those invoices.
    credit_notes = list(
        await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
                SalesDocument.document_type == DocumentType.KREDITNOTA,
                SalesDocument.credits_document_pk.in_(doc_ids),
                SalesDocument.issue_date <= as_of_date,
            )
        )
    )
    credited_foreign: dict[int, Decimal] = {}
    credited_nok: dict[int, Decimal] = {}
    for cn in credit_notes:
        target_id = cn.credits_document_pk
        if target_id is None:
            continue
        cn_tot = totals(cn)
        cn_nok = nok_restatement(cn, cn_tot)
        credited_foreign[target_id] = credited_foreign.get(target_id, ZERO) + cn_tot.payable
        credited_nok[target_id] = credited_nok.get(target_id, ZERO) + (
            cn_nok.payable_nok if cn_nok is not None else cn_tot.payable
        )

    # Payments, reminder charges, and bad-debt write-offs posted on or before as_of_date.
    rows = (
        await db.execute(
            select(
                TransactionLine.settles_document_pk,
                Transaction.voucher_type,
                TransactionLine.debit,
                TransactionLine.credit,
                TransactionLine.currency_code,
                TransactionLine.currency_amount,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date <= as_of_date,
                TransactionLine.settles_document_pk.in_(doc_ids),
            )
        )
    ).all()

    paid_foreign: dict[int, Decimal] = {}
    paid_nok: dict[int, Decimal] = {}
    charges_foreign: dict[int, Decimal] = {}
    charges_nok: dict[int, Decimal] = {}
    writeoff_foreign: dict[int, Decimal] = {}
    writeoff_nok: dict[int, Decimal] = {}

    for row in rows:
        doc_pk = row.settles_document_pk
        if doc_pk is None or doc_pk not in doc_by_id:
            continue
        doc = doc_by_id[doc_pk]
        debit = row.debit or ZERO
        credit = row.credit or ZERO
        if row.voucher_type == REMINDER_VOUCHER_TYPE:
            charges_nok[doc_pk] = charges_nok.get(doc_pk, ZERO) + (debit - credit)
            charges_foreign[doc_pk] = charges_foreign.get(doc_pk, ZERO) + _signed_doc_amount(
                doc,
                debit=debit,
                credit=credit,
                currency_code=row.currency_code,
                currency_amount=row.currency_amount,
                credit_is_positive=False,
            )
        elif row.voucher_type == BAD_DEBT_VOUCHER_TYPE:
            writeoff_nok[doc_pk] = writeoff_nok.get(doc_pk, ZERO) + (credit - debit)
            writeoff_foreign[doc_pk] = writeoff_foreign.get(doc_pk, ZERO) + _signed_doc_amount(
                doc,
                debit=debit,
                credit=credit,
                currency_code=row.currency_code,
                currency_amount=row.currency_amount,
                credit_is_positive=True,
            )
        elif row.voucher_type == CREDIT_NOTE_REFUND_VOUCHER_TYPE:
            continue
        else:
            paid_nok[doc_pk] = paid_nok.get(doc_pk, ZERO) + (credit - debit)
            paid_foreign[doc_pk] = paid_foreign.get(doc_pk, ZERO) + _signed_doc_amount(
                doc,
                debit=debit,
                credit=credit,
                currency_code=row.currency_code,
                currency_amount=row.currency_amount,
                credit_is_positive=True,
            )

    positions: list[_OpenFxPosition] = []
    for doc in docs:
        doc_tot = totals(doc)
        total_foreign = doc_tot.payable
        cred_f = credited_foreign.get(doc.id, ZERO)
        if cred_f >= total_foreign and total_foreign > ZERO:
            continue
        nok = nok_restatement(doc, doc_tot)
        total_nok = nok.payable_nok if nok is not None else total_foreign
        open_foreign = (
            total_foreign
            - cred_f
            + charges_foreign.get(doc.id, ZERO)
            - paid_foreign.get(doc.id, ZERO)
            - writeoff_foreign.get(doc.id, ZERO)
        )
        carrying_nok = (
            total_nok
            - credited_nok.get(doc.id, ZERO)
            + charges_nok.get(doc.id, ZERO)
            - paid_nok.get(doc.id, ZERO)
            - writeoff_nok.get(doc.id, ZERO)
        )
        if open_foreign <= ZERO or carrying_nok <= ZERO:
            continue
        rate = effective_exchange_rate(doc) or Decimal("1.000000")
        assert doc.issue_date is not None  # noqa: S101 - issued documents carry issue_date
        positions.append(
            _OpenFxPosition(
                kind=FxRevaluationKind.KUNDEFORDRING,
                account_number=RECEIVABLES_ACCOUNT,
                document_id=doc.id,
                document_number=doc.document_number or str(doc.id),
                document_date=doc.issue_date,
                party_id=doc.party_id,
                party_name=doc.buyer_name,
                is_credit_note=False,
                currency=doc.currency_code,
                open_foreign_amount=open_foreign,
                carrying_rate=rate.quantize(_RATE_SCALE, rounding=ROUND_HALF_UP),
                carrying_nok=carrying_nok,
            )
        )
    return positions


async def _open_supplier_fx_positions(
    db: AsyncSession,
    *,
    company: Company,
    as_of_date: date,
) -> list[_OpenFxPosition]:
    """Open foreign-currency supplier invoices and credit notes on 2400 as of ``as_of_date``."""
    invoices = list(
        await db.scalars(
            select(SupplierInvoice)
            .options(selectinload(SupplierInvoice.party))
            .where(
                SupplierInvoice.company_id == company.id,
                SupplierInvoice.currency != "NOK",
                SupplierInvoice.invoice_date <= as_of_date,
            )
            .order_by(SupplierInvoice.invoice_date, SupplierInvoice.id)
        )
    )
    if not invoices:
        return []

    inv_by_id = {inv.id: inv for inv in invoices}
    inv_ids = list(inv_by_id)
    tx_pks = [inv.transaction_pk for inv in invoices]

    # Reversed purchase vouchers (reversals carry the original posting date <= as_of_date).
    reversed_tx_pks = set(
        await db.scalars(
            select(Transaction.reverses_transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk.in_(tx_pks),
                Transaction.transaction_date <= as_of_date,
            )
        )
    )

    rows = (
        await db.execute(
            select(
                TransactionLine.settles_supplier_invoice_pk,
                TransactionLine.debit,
                TransactionLine.credit,
                TransactionLine.currency_code,
                TransactionLine.currency_amount,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date <= as_of_date,
                TransactionLine.settles_supplier_invoice_pk.in_(inv_ids),
            )
        )
    ).all()

    paid_foreign: dict[int, Decimal] = {}
    paid_nok: dict[int, Decimal] = {}
    for row in rows:
        inv_pk = row.settles_supplier_invoice_pk
        if inv_pk is None or inv_pk not in inv_by_id:
            continue
        inv = inv_by_id[inv_pk]
        debit = row.debit or ZERO
        credit = row.credit or ZERO
        moved_nok = (credit - debit) if inv.is_credit_note else (debit - credit)
        moved_doc = _signed_inv_amount(
            inv,
            debit=debit,
            credit=credit,
            currency_code=row.currency_code,
            currency_amount=row.currency_amount,
        )
        paid_nok[inv.id] = paid_nok.get(inv.id, ZERO) + moved_nok
        paid_foreign[inv.id] = paid_foreign.get(inv.id, ZERO) + moved_doc

    positions: list[_OpenFxPosition] = []
    for inv in invoices:
        if inv.transaction_pk in reversed_tx_pks:
            continue
        open_foreign = inv.gross_amount - paid_foreign.get(inv.id, ZERO)
        carrying_nok = effective_nok_gross(inv) - paid_nok.get(inv.id, ZERO)
        if open_foreign <= ZERO or carrying_nok <= ZERO:
            continue
        positions.append(
            _OpenFxPosition(
                kind=FxRevaluationKind.LEVERANDORGJELD,
                account_number=PAYABLES_ACCOUNT,
                document_id=inv.id,
                document_number=inv.invoice_number,
                document_date=inv.invoice_date,
                party_id=inv.party_id,
                party_name=inv.party.name,
                is_credit_note=inv.is_credit_note,
                currency=inv.currency,
                open_foreign_amount=open_foreign,
                carrying_rate=inv.exchange_rate.quantize(_RATE_SCALE, rounding=ROUND_HALF_UP),
                carrying_nok=carrying_nok,
            )
        )
    return positions


async def _existing_revaluation_warning(
    db: AsyncSession, *, company: Company, as_of_date: date
) -> list[str]:
    """Warn if a standing (non-reversed) FX revaluation voucher already exists on ``as_of_date``."""
    revals = (
        await db.execute(
            select(Transaction.id, Transaction.transaction_id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.voucher_type == FX_REVALUATION_VOUCHER_TYPE,
                Transaction.transaction_date == as_of_date,
                Transaction.reverses_transaction_pk.is_(None),
                Transaction.posted_at.is_not(None),
            )
        )
    ).all()
    if not revals:
        return []
    reval_ids = [r.id for r in revals]
    reversed_ids = set(
        await db.scalars(
            select(Transaction.reverses_transaction_pk).where(
                Transaction.reverses_transaction_pk.in_(reval_ids)
            )
        )
    )
    standing = [r.transaction_id for r in revals if r.id not in reversed_ids]
    if not standing:
        return []
    joined = ", ".join(standing)
    return [
        f"Det finnes allerede et bokført valutavurderingsbilag per {as_of_date:%d.%m.%Y} "
        f"({joined}). Reverser eksisterende bilag før du bokfører på nytt for å unngå "
        "dobbeltføring."
    ]


async def _plan_fx_revaluation(
    db: AsyncSession,
    *,
    company: Company,
    as_of_date: date,
    rates: Mapping[str, Decimal] | None = None,
    for_booking: bool = False,
) -> tuple[FxRevaluationPreview, dict[str, Account]]:
    """Compute open FX items, closing rates, gain/loss split, and balanced voucher lines."""
    # Validate caller-provided rates up front so invalid currencies or rates
    # fail clearly even when there are no open items in that currency.
    manual_rates: dict[str, Decimal] = {}
    if rates is not None:
        for raw_code, raw_rate in rates.items():
            code = _validate_currency(raw_code)
            if code == "NOK":
                continue
            manual_rates[code] = _validate_exchange_rate(raw_rate)

    customer_positions = await _open_customer_fx_positions(
        db, company=company, as_of_date=as_of_date
    )
    supplier_positions = await _open_supplier_fx_positions(
        db, company=company, as_of_date=as_of_date
    )
    all_positions = [*customer_positions, *supplier_positions]

    needed_currencies = sorted({pos.currency for pos in all_positions})
    closing_rates: dict[str, FxClosingRate] = {}
    for code in needed_currencies:
        if code in manual_rates:
            closing_rates[code] = FxClosingRate(
                currency=code,
                closing_rate=manual_rates[code],
                quoted_on=as_of_date,
                source="manuell",
            )
        else:
            fetched = await lookup_exchange_rate(code, on=as_of_date)
            closing_rates[code] = FxClosingRate(
                currency=code,
                closing_rate=fetched.kroner_per_unit.quantize(_RATE_SCALE, rounding=ROUND_HALF_UP),
                quoted_on=fetched.quoted_on,
                source="norges_bank",
            )

    items: list[FxRevaluationItem] = []
    total_gain = ZERO
    total_loss = ZERO
    for pos in all_positions:
        rate_info = closing_rates[pos.currency]
        closing_nok = quantize_money(pos.open_foreign_amount * rate_info.closing_rate)
        # Receivables (1500) and supplier credit notes (2400 debit) gain when closing NOK rises;
        # regular supplier payables (2400 credit) gain when closing NOK falls.
        if pos.kind is FxRevaluationKind.KUNDEFORDRING or pos.is_credit_note:
            fx_diff = closing_nok - pos.carrying_nok
        else:
            fx_diff = pos.carrying_nok - closing_nok

        gain = fx_diff if fx_diff > ZERO else ZERO
        loss = -fx_diff if fx_diff < ZERO else ZERO
        total_gain += gain
        total_loss += loss
        items.append(
            FxRevaluationItem(
                kind=pos.kind,
                account_number=pos.account_number,
                document_id=pos.document_id,
                document_number=pos.document_number,
                document_date=pos.document_date,
                party_id=pos.party_id,
                party_name=pos.party_name,
                is_credit_note=pos.is_credit_note,
                currency=pos.currency,
                open_foreign_amount=pos.open_foreign_amount,
                carrying_rate=pos.carrying_rate,
                carrying_nok=pos.carrying_nok,
                closing_rate=rate_info.closing_rate,
                closing_nok=closing_nok,
                unrealized_gain=gain,
                unrealized_loss=loss,
                fx_difference=fx_diff,
            )
        )

    if for_booking:
        if total_gain > ZERO:
            await kontoplan.ensure_seeded_account(db, company=company, number=FX_GAIN_ACCOUNT)
        if total_loss > ZERO:
            await kontoplan.ensure_seeded_account(db, company=company, number=FX_LOSS_ACCOUNT)

    accounts = await ledger_service._accounts_by_number(db, company)

    def _acct_desc(number: str, fallback: str) -> str:
        acc = accounts.get(number)
        return acc.description if acc is not None else fallback

    planned_lines: list[FxRevaluationVoucherLine] = []
    for item in items:
        if item.fx_difference == ZERO:
            continue
        acc_fallback = (
            "Kundefordringer" if item.account_number == RECEIVABLES_ACCOUNT else "Leverandørgjeld"
        )
        rate_txt = f"{item.closing_rate:.6f}".rstrip("0").rstrip(".")
        line_desc = (
            f"Valutavurdering {item.document_number} "
            f"({item.currency} {item.open_foreign_amount} @ {rate_txt}), {item.party_name}"
        )[:_DESCRIPTION_LENGTH]
        if item.fx_difference > ZERO:
            planned_lines.append(
                FxRevaluationVoucherLine(
                    account_number=item.account_number,
                    account_description=_acct_desc(item.account_number, acc_fallback),
                    party_id=item.party_id,
                    party_name=item.party_name,
                    description=line_desc,
                    debit=item.fx_difference,
                    credit=ZERO,
                )
            )
        else:
            planned_lines.append(
                FxRevaluationVoucherLine(
                    account_number=item.account_number,
                    account_description=_acct_desc(item.account_number, acc_fallback),
                    party_id=item.party_id,
                    party_name=item.party_name,
                    description=line_desc,
                    debit=ZERO,
                    credit=-item.fx_difference,
                )
            )

    if total_gain > ZERO:
        planned_lines.append(
            FxRevaluationVoucherLine(
                account_number=FX_GAIN_ACCOUNT,
                account_description=_acct_desc(FX_GAIN_ACCOUNT, "Valutagevinst"),
                party_id=None,
                party_name=None,
                description=f"Urealisert valutagevinst per {as_of_date:%d.%m.%Y}",
                debit=ZERO,
                credit=total_gain,
            )
        )
    if total_loss > ZERO:
        planned_lines.append(
            FxRevaluationVoucherLine(
                account_number=FX_LOSS_ACCOUNT,
                account_description=_acct_desc(FX_LOSS_ACCOUNT, "Valutatap"),
                party_id=None,
                party_name=None,
                description=f"Urealisert valutatap per {as_of_date:%d.%m.%Y}",
                debit=total_loss,
                credit=ZERO,
            )
        )

    total_debit = sum((ln.debit for ln in planned_lines), ZERO)
    total_credit = sum((ln.credit for ln in planned_lines), ZERO)

    warnings: list[str] = []
    if not for_booking:
        warnings.extend(await period_warnings(db, company, as_of_date))
        warnings.extend(
            await _existing_revaluation_warning(db, company=company, as_of_date=as_of_date)
        )

    preview = FxRevaluationPreview(
        as_of_date=as_of_date,
        closing_rates=tuple(closing_rates[c] for c in needed_currencies),
        items=tuple(items),
        total_unrealized_gain=total_gain,
        total_unrealized_loss=total_loss,
        net_fx_effect=total_gain - total_loss,
        total_debit=total_debit,
        total_credit=total_credit,
        lines=tuple(planned_lines),
        warnings=tuple(warnings),
    )
    return preview, accounts


async def preview_fx_revaluation(
    db: AsyncSession,
    *,
    company: Company,
    as_of_date: date,
    rates: Mapping[str, Decimal] | None = None,
) -> FxRevaluationPreview:
    """Preview year-end unrealized FX revaluation across open 1500 and 2400 FX items.

    Read-only: writes nothing to the database.
    """
    preview, _ = await _plan_fx_revaluation(
        db,
        company=company,
        as_of_date=as_of_date,
        rates=rates,
        for_booking=False,
    )
    return preview


async def post_fx_revaluation(
    db: AsyncSession,
    *,
    company: Company,
    as_of_date: date,
    rates: Mapping[str, Decimal] | None = None,
    description: str | None = None,
    created_by_user_id: int | None = None,
    agent_key_id: int | None = None,
) -> FxRevaluationBooked:
    """Post a single balanced VAT-free FX revaluation voucher on ``as_of_date``.

    Enforces financial-year locks and monthly period locks via
    :func:`myntos.domain.ledger.service.ensure_financial_year`. The posted
    voucher lives in journal ``BILAG`` with ``voucher_type="valutavurdering"``
    and can be undone through standard voucher reversal.
    """
    financial_year = await ledger_service.ensure_financial_year(
        db, company, as_of_date.year, on=as_of_date
    )
    preview, accounts = await _plan_fx_revaluation(
        db,
        company=company,
        as_of_date=as_of_date,
        rates=rates,
        for_booking=True,
    )
    if not preview.lines:
        raise InvalidSupplierInvoiceError(
            f"det er ingen urealiserte valutadifferanser å bokføre per {as_of_date:%d.%m.%Y}"
        )

    needed_accounts = {ln.account_number for ln in preview.lines}
    for number in needed_accounts:
        if number not in accounts:
            raise ChartIncompleteError(f"kontoplanen mangler konto {number}")
        if not accounts[number].is_active:
            from myntos.domain.ledger.errors import InactiveAccountError

            raise InactiveAccountError(f"konto {number} er deaktivert i kontoplanen")

    journal = await ensure_oppgjor_journal(db, company)
    # Lock journal before checking for duplicate same-date revaluation & numbering.
    await db.execute(select(Journal.id).where(Journal.id == journal.id).with_for_update())
    existing_warning = await _existing_revaluation_warning(
        db, company=company, as_of_date=as_of_date
    )
    if existing_warning:
        raise InvalidSupplierInvoiceError(
            f"det finnes allerede en ikke-reversert valutavurdering per {as_of_date:%d.%m.%Y}. "
            "Reverser det eksisterende bilaget før du bokfører på nytt"
        )
    voucher_no = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)
    voucher_desc = (
        (description or "").strip() or f"Valutavurdering av åpne poster per {as_of_date:%d.%m.%Y}"
    )[:_DESCRIPTION_LENGTH]

    tx_lines: list[TransactionLine] = []
    for index, planned in enumerate(preview.lines, start=1):
        tx_lines.append(
            TransactionLine(
                record_id=str(index),
                account=accounts[planned.account_number],
                party_id=planned.party_id,
                description=planned.description[:_DESCRIPTION_LENGTH],
                debit=planned.debit,
                credit=planned.credit,
            )
        )

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=voucher_no,
        financial_year=financial_year.year,
        period=as_of_date.month,
        transaction_date=as_of_date,
        gl_posting_date=as_of_date,
        description=voucher_desc,
        voucher_type=FX_REVALUATION_VOUCHER_TYPE,
        source_document_id=f"VALUTA-{as_of_date.isoformat()}",
        created_by_user_id=created_by_user_id,
    )
    if agent_key_id is not None:
        transaction.created_via_agent_key_id = agent_key_id
    transaction.lines = tx_lines
    posting.post(transaction)
    db.add(transaction)
    await db.flush()

    total_debit, total_credit = posting.totals(transaction)
    return FxRevaluationBooked(
        preview=preview,
        voucher_id=transaction.id,
        voucher_no=transaction.transaction_id,
        journal_id=OPPGJOR_JOURNAL_ID,
        voucher_type=FX_REVALUATION_VOUCHER_TYPE,
        description=voucher_desc,
        total_debit=total_debit,
        total_credit=total_credit,
    )
