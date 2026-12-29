"""Offset / settle open supplier credit notes against open supplier invoices on 2400.

Double-entry model (zero-cash, VAT-free, exact Decimal, period-lock enforced,
immutable posted vouchers in journal ``KJOP`` so reversals stay strictly
synchronized with :class:`SupplierCreditNoteApplication` rows):

1. A regular supplier invoice (``is_credit_note=False``) posts ``Cr 2400`` when
   booked and is settled by ``Dr 2400`` lines carrying
   ``settles_supplier_invoice_pk = invoice.id``.
2. A supplier credit note (``is_credit_note=True``) posts ``Dr 2400`` when
   booked and is settled by ``Cr 2400`` lines carrying
   ``settles_supplier_invoice_pk = credit_note.id``.
3. Applying a credit note against an open invoice from the same supplier posts
   a balanced VAT-free voucher in journal ``KJOP``:
   - ``Dr 2400`` (``applied_amount``, ``party_id = supplier.id``,
     ``settles_supplier_invoice_pk = invoice.id``)
   - ``Cr 2400`` (``applied_amount``, ``party_id = supplier.id``,
     ``settles_supplier_invoice_pk = credit_note.id``)
   - For same-currency foreign bills booked at different carrying exchange rates,
     the NOK carrying difference is posted VAT-free to ``8060 Valutagevinst`` (Cr)
     or ``8160 Valutatap`` (Dr) so both 2400 subledger items relieve cleanly.
4. Reversing an offset via :func:`posting.build_reversal` requires a written
   reason stored in :class:`VoucherExplanation` and flips both 2400 lines while
   preserving ``settles_supplier_invoice_pk``, reopening both the credit note
   and the supplier invoice automatically.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.faktura.errors import PaymentExceedsOutstandingError
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    FX_GAIN_ACCOUNT,
    FX_LOSS_ACCOUNT,
    SUPPLIER_CREDIT_NOTE_OFFSET_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import InactiveAccountError, InvalidAmountError
from myntos.domain.ledger.models import Company, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.errors import (
    CreditNoteOffsetAlreadyReversedError,
    CreditNoteOffsetExceedsRemainingError,
    CreditNoteOffsetSupplierMismatchError,
    InvalidCreditNoteOffsetError,
    SupplierCreditNoteApplicationNotFoundError,
    SupplierInvoiceNotFoundError,
    SupplierInvoiceNotPayableError,
)
from myntos.domain.leverandor.models import SupplierCreditNoteApplication, SupplierInvoice
from myntos.domain.leverandor.service import (
    SupplierPaymentState,
    SupplierSettlement,
)
from myntos.domain.leverandor.service import (
    format_money as _format_money,
)
from myntos.domain.leverandor.settlements import _MAX_PG_INT32

MIN_REVERSAL_REASON = 5
MAX_REVERSAL_REASON = 4000
_DESCRIPTION_LENGTH = 255
# Matches SupplierCreditNoteApplication.applied_amount Numeric(14, 2).
_MAX_CREDIT_NOTE_OFFSET = Decimal("999999999999.99")


@dataclass(frozen=True)
class CreditNoteApplicationView:
    """One offset application linking a supplier credit note to a supplier invoice."""

    id: int
    company_id: int
    credit_note_id: int
    credit_note_number: str
    supplier_invoice_id: int
    supplier_invoice_number: str
    party_id: int
    supplier_name: str
    currency: str
    applied_amount: Decimal
    applied_date: date
    voucher_id: int
    voucher_no: str
    reversed_by_voucher_id: int | None
    reversed_by_voucher_no: str | None
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime


@dataclass(frozen=True)
class CreditNoteApplicationListView:
    """All offset applications involving a single credit note or supplier invoice."""

    document_id: int
    is_credit_note: bool
    currency: str
    gross_amount: Decimal
    applied_amount: Decimal
    remaining_amount: Decimal
    payment_state: SupplierPaymentState
    items: tuple[CreditNoteApplicationView, ...]


@dataclass(frozen=True)
class CreditNoteOffsetResult:
    """Result of applying or reversing a supplier credit-note offset."""

    application: CreditNoteApplicationView
    credit_note_settlement: SupplierSettlement
    invoice_settlement: SupplierSettlement


def _check_reason(reason: str) -> str:
    if "\x00" in reason:
        raise InvalidCreditNoteOffsetError("feltet inneholder ugyldige tegn")
    cleaned = reason.strip()
    if len(cleaned) < MIN_REVERSAL_REASON:
        raise InvalidCreditNoteOffsetError(
            f"begrunnelse for reversering må være minst {MIN_REVERSAL_REASON} tegn"
        )
    if len(cleaned) > MAX_REVERSAL_REASON:
        raise InvalidCreditNoteOffsetError(f"begrunnelse kan være høyst {MAX_REVERSAL_REASON} tegn")
    return cleaned


def _application_query() -> Select[tuple[SupplierCreditNoteApplication]]:
    return select(SupplierCreditNoteApplication).options(
        selectinload(SupplierCreditNoteApplication.credit_note).selectinload(SupplierInvoice.party),
        selectinload(SupplierCreditNoteApplication.supplier_invoice).selectinload(
            SupplierInvoice.party
        ),
        selectinload(SupplierCreditNoteApplication.voucher),
        selectinload(SupplierCreditNoteApplication.reversed_by_voucher),
    )


def _to_view(
    row: SupplierCreditNoteApplication, *, created_by_name: str | None = None
) -> CreditNoteApplicationView:
    return CreditNoteApplicationView(
        id=row.id,
        company_id=row.company_id,
        credit_note_id=row.credit_note_id,
        credit_note_number=row.credit_note.invoice_number,
        supplier_invoice_id=row.supplier_invoice_id,
        supplier_invoice_number=row.supplier_invoice.invoice_number,
        party_id=row.credit_note.party_id,
        supplier_name=row.credit_note.party.name,
        currency=row.credit_note.currency,
        applied_amount=row.applied_amount,
        applied_date=row.applied_date,
        voucher_id=row.voucher_id,
        voucher_no=row.voucher.transaction_id,
        reversed_by_voucher_id=row.reversed_by_voucher_id,
        reversed_by_voucher_no=(
            row.reversed_by_voucher.transaction_id if row.reversed_by_voucher is not None else None
        ),
        created_by_id=row.created_by_user_id,
        created_by_name=created_by_name,
        created_at=row.created_at,
    )


async def get_application_row(
    db: AsyncSession, *, company: Company, application_id: int
) -> SupplierCreditNoteApplication:
    """Load one credit-note offset application scoped strictly to ``company.id``, or raise 404."""
    if application_id < 1 or application_id > _MAX_PG_INT32:
        raise SupplierCreditNoteApplicationNotFoundError("finner ikke kreditnotaavregningen")
    row = await db.scalar(
        _application_query()
        .where(
            SupplierCreditNoteApplication.id == application_id,
            SupplierCreditNoteApplication.company_id == company.id,
        )
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise SupplierCreditNoteApplicationNotFoundError("finner ikke kreditnotaavregningen")
    return row


def _carrying_nok_for_offset(
    doc: SupplierInvoice,
    settlement: SupplierSettlement,
    *,
    applied_amount: Decimal,
) -> Decimal:
    """NOK amount relieved off 2400 for ``applied_amount`` in ``doc.currency``."""
    if doc.currency == "NOK":
        return applied_amount
    if applied_amount == settlement.outstanding:
        # Final settlement relieves the exact remaining NOK carrying value on
        # 2400 so prior partial-offset rounding never leaves øre dust.
        return settlement.outstanding_nok
    if settlement.outstanding_nok <= Decimal("0.01"):
        raise InvalidAmountError(
            "gjenstående bokført beløp i NOK er 0,01 kr og kan ikke delavregnes videre; "
            "avregn hele restbeløpet"
        )
    max_partial_nok = settlement.outstanding_nok - Decimal("0.01")
    relieved = min(quantize_money(applied_amount * doc.exchange_rate), max_partial_nok)
    if relieved <= ZERO:
        relieved = Decimal("0.01")
    return relieved


async def list_credit_note_applications(
    db: AsyncSession,
    *,
    company: Company,
    credit_note_id: int,
) -> CreditNoteApplicationListView:
    """List offset applications for a supplier credit note (or target supplier invoice)."""
    document = await leverandor_service.get_supplier_invoice(
        db, company=company, supplier_invoice_id=credit_note_id
    )
    filter_col = (
        SupplierCreditNoteApplication.credit_note_id
        if document.is_credit_note
        else SupplierCreditNoteApplication.supplier_invoice_id
    )
    rows: Sequence[SupplierCreditNoteApplication] = list(
        await db.scalars(
            _application_query()
            .where(
                SupplierCreditNoteApplication.company_id == company.id,
                filter_col == document.id,
            )
            .order_by(
                SupplierCreditNoteApplication.applied_date,
                SupplierCreditNoteApplication.id,
            )
        )
    )
    authors = await ledger_service._author_names(db, [r.created_by_user_id for r in rows])
    views = tuple(
        _to_view(
            r,
            created_by_name=(
                authors.get(r.created_by_user_id) if r.created_by_user_id is not None else None
            ),
        )
        for r in rows
    )
    settlement = await leverandor_service.settlement_of(db, company=company, invoice=document)
    applied_total = sum(
        (r.applied_amount for r in rows if r.reversed_by_voucher_id is None),
        ZERO,
    )
    return CreditNoteApplicationListView(
        document_id=document.id,
        is_credit_note=document.is_credit_note,
        currency=document.currency,
        gross_amount=document.gross_amount,
        applied_amount=applied_total,
        remaining_amount=settlement.outstanding,
        payment_state=settlement.payment_state,
        items=views,
    )


async def applications_by_document_ids(
    db: AsyncSession,
    *,
    company: Company,
    document_ids: Sequence[int],
) -> dict[int, list[CreditNoteApplicationView]]:
    """Batch-load offset applications keyed by credit-note and invoice IDs."""
    ids = list(dict.fromkeys(document_ids))
    if not ids:
        return {}
    rows: Sequence[SupplierCreditNoteApplication] = list(
        await db.scalars(
            _application_query()
            .where(
                SupplierCreditNoteApplication.company_id == company.id,
                or_(
                    SupplierCreditNoteApplication.credit_note_id.in_(ids),
                    SupplierCreditNoteApplication.supplier_invoice_id.in_(ids),
                ),
            )
            .order_by(
                SupplierCreditNoteApplication.applied_date,
                SupplierCreditNoteApplication.id,
            )
        )
    )
    if not rows:
        return {}
    authors = await ledger_service._author_names(db, [r.created_by_user_id for r in rows])
    wanted = set(ids)
    grouped: dict[int, list[CreditNoteApplicationView]] = {}
    for r in rows:
        view = _to_view(
            r,
            created_by_name=(
                authors.get(r.created_by_user_id) if r.created_by_user_id is not None else None
            ),
        )
        if r.credit_note_id in wanted:
            grouped.setdefault(r.credit_note_id, []).append(view)
        if r.supplier_invoice_id in wanted:
            grouped.setdefault(r.supplier_invoice_id, []).append(view)
    return grouped


async def apply_credit_note(
    db: AsyncSession,
    *,
    company: Company,
    credit_note_id: int,
    supplier_invoice_id: int,
    applied_amount: Decimal | None = None,
    applied_date: date | None = None,
    created_by_user_id: int | None = None,
) -> CreditNoteOffsetResult:
    """Offset part or all of an open supplier credit note against an open 2400 supplier invoice.

    When ``applied_amount`` is omitted, defaults to
    ``min(credit_note_remaining, invoice_outstanding)``.

    Posts a balanced VAT-free voucher in journal ``KJOP`` on ``applied_date``:
    - ``Dr 2400`` (``party_id = supplier.id``, ``settles_supplier_invoice_pk = invoice.id``)
    - ``Cr 2400`` (``party_id = supplier.id``, ``settles_supplier_invoice_pk = credit_note.id``)
    """
    # Lock both supplier_invoice rows in ascending ID order so concurrent
    # requests against the same pair never deadlock on PostgreSQL.
    if credit_note_id < 1 or credit_note_id > _MAX_PG_INT32:
        raise SupplierInvoiceNotFoundError("finner ikke leverandørkreditnotaen")
    if supplier_invoice_id < 1 or supplier_invoice_id > _MAX_PG_INT32:
        raise SupplierInvoiceNotFoundError("finner ikke leverandørfakturaen")
    lock_ids = sorted({credit_note_id, supplier_invoice_id})
    locked = set(
        await db.scalars(
            select(SupplierInvoice.id)
            .where(
                SupplierInvoice.company_id == company.id,
                SupplierInvoice.id.in_(lock_ids),
            )
            .order_by(SupplierInvoice.id)
            .with_for_update()
        )
    )
    if credit_note_id not in locked:
        raise SupplierInvoiceNotFoundError("finner ikke leverandørkreditnotaen")
    if supplier_invoice_id not in locked:
        raise SupplierInvoiceNotFoundError("finner ikke leverandørfakturaen")

    credit_note = await leverandor_service.get_supplier_invoice(
        db, company=company, supplier_invoice_id=credit_note_id, populate_existing=True
    )
    invoice = await leverandor_service.get_supplier_invoice(
        db, company=company, supplier_invoice_id=supplier_invoice_id, populate_existing=True
    )

    if not credit_note.is_credit_note:
        raise InvalidCreditNoteOffsetError(
            "bilaget er ikke en leverandørkreditnota. Velg en leverandørkreditnota for avregning"
        )
    if invoice.is_credit_note:
        raise InvalidCreditNoteOffsetError(
            "en leverandørkreditnota kan bare avregnes mot en leverandørfaktura, "
            "ikke mot en annen kreditnota"
        )
    if credit_note.party_id != invoice.party_id:
        raise CreditNoteOffsetSupplierMismatchError(
            f"leverandørkreditnota {credit_note.invoice_number} tilhører "
            f"{credit_note.party.name}, men faktura {invoice.invoice_number} tilhører "
            f"{invoice.party.name}. Kreditnota kan bare avregnes mot fakturaer fra samme "
            "leverandør"
        )
    if credit_note.currency != invoice.currency:
        raise InvalidCreditNoteOffsetError(
            f"leverandørkreditnota {credit_note.invoice_number} ({credit_note.currency}) og "
            f"leverandørfaktura {invoice.invoice_number} ({invoice.currency}) har ulike valutaer "
            "og kan ikke avregnes direkte mot hverandre"
        )

    current = await leverandor_service.settlements(
        db, company=company, invoices=[credit_note, invoice]
    )
    cn_st = current[credit_note.id]
    inv_st = current[invoice.id]

    if cn_st.payment_state is SupplierPaymentState.REVERSERT:
        raise SupplierInvoiceNotPayableError(
            "leverandørkreditnotaen er reversert og kan ikke avregnes"
        )
    if cn_st.outstanding <= ZERO:
        raise SupplierInvoiceNotPayableError(
            "leverandørkreditnotaen er allerede gjort opp i sin helhet"
        )
    if inv_st.payment_state is SupplierPaymentState.REVERSERT:
        raise SupplierInvoiceNotPayableError(
            "leverandørfakturaen er reversert og kan ikke avregnes"
        )
    if inv_st.outstanding <= ZERO:
        raise SupplierInvoiceNotPayableError(
            "leverandørfakturaen er allerede gjort opp i sin helhet"
        )

    if applied_amount is None:
        gross = min(cn_st.outstanding, inv_st.outstanding)
    else:
        gross = ledger_service._check_gross(applied_amount)
        if gross > cn_st.outstanding:
            raise CreditNoteOffsetExceedsRemainingError(
                f"beløpet ({_format_money(credit_note.currency, gross)}) overstiger gjenstående "
                f"beløp på leverandørkreditnota {credit_note.invoice_number} "
                f"({_format_money(credit_note.currency, cn_st.outstanding)})"
            )
        if gross > inv_st.outstanding:
            raise PaymentExceedsOutstandingError(
                f"beløpet ({_format_money(invoice.currency, gross)}) er høyere enn det som står "
                f"igjen på leverandørfaktura {invoice.invoice_number} "
                f"({_format_money(invoice.currency, inv_st.outstanding)})"
            )
    if gross > _MAX_CREDIT_NOTE_OFFSET:
        raise InvalidAmountError("beløpet er for stort")

    effective_date = applied_date or leverandor_service.today_in_norway()
    financial_year = await ledger_service.ensure_financial_year(
        db, company, effective_date.year, on=effective_date
    )
    payables_account = await leverandor_service.resolve_payables_account(db, company)

    is_foreign = invoice.currency != "NOK"
    inv_nok = _carrying_nok_for_offset(invoice, inv_st, applied_amount=gross)
    cn_nok = _carrying_nok_for_offset(credit_note, cn_st, applied_amount=gross)
    if inv_nok <= ZERO or cn_nok <= ZERO:
        raise InvalidAmountError("omregnet beløp i NOK må være større enn null")
    fx_diff = inv_nok - cn_nok

    desc = (
        f"Avregning kreditnota {credit_note.invoice_number} mot faktura "
        f"{invoice.invoice_number}, {credit_note.party.name}"
    )[:_DESCRIPTION_LENGTH]

    lines: list[TransactionLine] = [
        TransactionLine(
            account=payables_account,
            party=invoice.party,
            description=desc,
            debit=inv_nok,
            credit=ZERO,
            currency_code=invoice.currency,
            currency_amount=gross if is_foreign else None,
            exchange_rate=invoice.exchange_rate if is_foreign else None,
            settles_supplier_invoice_pk=invoice.id,
        ),
        TransactionLine(
            account=payables_account,
            party=credit_note.party,
            description=desc,
            debit=ZERO,
            credit=cn_nok,
            currency_code=credit_note.currency,
            currency_amount=gross if is_foreign else None,
            exchange_rate=credit_note.exchange_rate if is_foreign else None,
            settles_supplier_invoice_pk=credit_note.id,
        ),
    ]
    if fx_diff > ZERO:
        fx_gain_account = await kontoplan.ensure_seeded_account(
            db, company=company, number=FX_GAIN_ACCOUNT
        )
        if not fx_gain_account.is_active:
            raise InactiveAccountError(
                f"konto {FX_GAIN_ACCOUNT} er deaktivert. Aktiver den i kontoplanen før bokføring"
            )
        lines.append(
            TransactionLine(
                account=fx_gain_account,
                party=invoice.party,
                description=f"Valutagevinst ved avregning {credit_note.invoice_number}",
                debit=ZERO,
                credit=fx_diff,
            )
        )
    elif fx_diff < ZERO:
        fx_loss_account = await kontoplan.ensure_seeded_account(
            db, company=company, number=FX_LOSS_ACCOUNT
        )
        if not fx_loss_account.is_active:
            raise InactiveAccountError(
                f"konto {FX_LOSS_ACCOUNT} er deaktivert. Aktiver den i kontoplanen før bokføring"
            )
        lines.append(
            TransactionLine(
                account=fx_loss_account,
                party=invoice.party,
                description=f"Valutatap ved avregning {credit_note.invoice_number}",
                debit=-fx_diff,
                credit=ZERO,
            )
        )

    journal = await ledger_service.purchase_journal(db, company)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=effective_date.month,
        transaction_date=effective_date,
        gl_posting_date=effective_date,
        description=desc,
        voucher_type=SUPPLIER_CREDIT_NOTE_OFFSET_VOUCHER_TYPE,
        source_document_id=credit_note.invoice_number,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = ledger_service._numbered(lines)
    posting.post(tx)
    db.add(tx)
    await db.flush()

    app = SupplierCreditNoteApplication(
        company_id=company.id,
        credit_note_id=credit_note.id,
        supplier_invoice_id=invoice.id,
        applied_amount=gross,
        applied_date=effective_date,
        voucher_id=tx.id,
        created_by_user_id=created_by_user_id,
    )
    db.add(app)
    await db.flush()

    loaded = await get_application_row(db, company=company, application_id=app.id)
    authors = await ledger_service._author_names(db, [loaded.created_by_user_id])
    updated = await leverandor_service.settlements(
        db, company=company, invoices=[credit_note, invoice]
    )
    return CreditNoteOffsetResult(
        application=_to_view(
            loaded,
            created_by_name=(
                authors.get(loaded.created_by_user_id)
                if loaded.created_by_user_id is not None
                else None
            ),
        ),
        credit_note_settlement=updated[credit_note.id],
        invoice_settlement=updated[invoice.id],
    )


async def reverse_credit_note_application(
    db: AsyncSession,
    *,
    company: Company,
    application_id: int,
    reason: str,
    created_by_user_id: int | None = None,
) -> CreditNoteOffsetResult:
    """Reverse one supplier credit-note offset via ``posting.build_reversal`` with a reason."""
    cleaned_reason = _check_reason(reason)
    if application_id < 1 or application_id > _MAX_PG_INT32:
        raise SupplierCreditNoteApplicationNotFoundError("finner ikke kreditnotaavregningen")
    # Canonical lock order: SupplierInvoice (ASC) -> SupplierCreditNoteApplication ->
    # FinancialYear -> Journal(KJOP), matching apply_credit_note and reverse_supplier_invoice.
    ref = (
        await db.execute(
            select(
                SupplierCreditNoteApplication.credit_note_id,
                SupplierCreditNoteApplication.supplier_invoice_id,
            ).where(
                SupplierCreditNoteApplication.id == application_id,
                SupplierCreditNoteApplication.company_id == company.id,
            )
        )
    ).first()
    if ref is None:
        raise SupplierCreditNoteApplicationNotFoundError("finner ikke kreditnotaavregningen")

    lock_ids = sorted({int(ref[0]), int(ref[1])})
    await db.execute(
        select(SupplierInvoice.id)
        .where(
            SupplierInvoice.company_id == company.id,
            SupplierInvoice.id.in_(lock_ids),
        )
        .order_by(SupplierInvoice.id.asc())
        .with_for_update()
    )
    locked_app = await db.scalar(
        select(SupplierCreditNoteApplication.id)
        .where(
            SupplierCreditNoteApplication.id == application_id,
            SupplierCreditNoteApplication.company_id == company.id,
        )
        .with_for_update()
    )
    if locked_app is None:
        raise SupplierCreditNoteApplicationNotFoundError("finner ikke kreditnotaavregningen")

    application = await get_application_row(db, company=company, application_id=application_id)
    if application.reversed_by_voucher_id is not None:
        raise CreditNoteOffsetAlreadyReversedError(
            "denne kreditnotaavregningen er allerede reversert"
        )

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=application.voucher_id
    )
    financial_year = await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )
    reversal = posting.build_reversal(
        original,
        transaction_id=await ledger_service._next_voucher_number(
            db, original.journal_id, financial_year.year
        ),
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=financial_year.year,
        description=f"Reversering av kreditnotaavregning ({original.transaction_id})",
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = created_by_user_id
    posting.post(reversal)
    db.add(reversal)
    await db.flush()

    db.add(
        VoucherExplanation(
            company_id=company.id,
            transaction_pk=reversal.id,
            text=cleaned_reason,
        )
    )
    application.reversed_by_voucher_id = reversal.id
    await db.flush()

    loaded = await get_application_row(db, company=company, application_id=application.id)
    authors = await ledger_service._author_names(db, [loaded.created_by_user_id])
    updated = await leverandor_service.settlements(
        db, company=company, invoices=[loaded.credit_note, loaded.supplier_invoice]
    )
    return CreditNoteOffsetResult(
        application=_to_view(
            loaded,
            created_by_name=(
                authors.get(loaded.created_by_user_id)
                if loaded.created_by_user_id is not None
                else None
            ),
        ),
        credit_note_settlement=updated[loaded.credit_note_id],
        invoice_settlement=updated[loaded.supplier_invoice_id],
    )
