"""Supplier prepayments (forskuddsbetaling til leverandør) and application against 2400 invoices.

Double-entry model (all VAT-free, exact Decimal, period-lock enforced, immutable
posted vouchers in journal ``KJOP`` so reversals stay strictly synchronized with
:class:`SupplierPrepayment` and :class:`SupplierPrepaymentApplication` rows):

1. Record prepayment:
   ``Dr 1480`` (or ``1570``, carrying supplier ``party_id``) / ``Cr 1920`` (or chosen bank account).
2. Apply prepayment to an open 2400 supplier invoice from the same supplier:
   ``Dr 2400`` (with supplier ``party_id`` and ``settles_supplier_invoice_pk = invoice.id``) /
   ``Cr 1480`` (or ``1570``, with supplier ``party_id``).
   Because the 2400 debit carries ``settles_supplier_invoice_pk``,
   :func:`myntos.domain.leverandor.service.settlements` counts the application
   automatically when deriving invoice ``paid_amount``, ``outstanding``, and
   ``payment_state``, and reversing the application mirrors the 2400 line with
   ``settles_supplier_invoice_pk`` intact so the invoice reopens cleanly.
3. Reverse application or prepayment via :func:`posting.build_reversal` with a
   written reason stored in :class:`VoucherExplanation`. Reversing a prepayment
   is refused while any non-reversed application stands against it.
"""

from __future__ import annotations

import enum
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.faktura.errors import PaymentExceedsOutstandingError
from myntos.domain.ledger import kontoplan, parties, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    SUPPLIER_PREPAYMENT_ACCOUNT,
    SUPPLIER_PREPAYMENT_ALT_ACCOUNT,
    SUPPLIER_PREPAYMENT_APPLICATION_VOUCHER_TYPE,
    SUPPLIER_PREPAYMENT_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import InactiveAccountError, PartyNotFoundError
from myntos.domain.ledger.models import (
    Account,
    Company,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.errors import (
    InvalidSupplierPrepaymentError,
    NotASupplierError,
    PrepaymentAlreadyReversedError,
    PrepaymentApplicationAlreadyReversedError,
    PrepaymentExceedsRemainingError,
    PrepaymentHasApplicationsError,
    PrepaymentSupplierMismatchError,
    SupplierInvoiceNotFoundError,
    SupplierInvoiceNotPayableError,
    SupplierPrepaymentApplicationNotFoundError,
    SupplierPrepaymentNotFoundError,
)
from myntos.domain.leverandor.models import (
    SupplierInvoice,
    SupplierPrepayment,
    SupplierPrepaymentApplication,
)
from myntos.domain.leverandor.service import SupplierPaymentState
from myntos.domain.leverandor.settlements import _MAX_PG_INT32

ALLOWED_PREPAYMENT_ACCOUNTS: frozenset[str] = frozenset(
    {SUPPLIER_PREPAYMENT_ACCOUNT, SUPPLIER_PREPAYMENT_ALT_ACCOUNT}
)
MIN_REVERSAL_REASON = 5
MAX_REVERSAL_REASON = 4000
_DESCRIPTION_LENGTH = 255


class SupplierPrepaymentStatus(enum.StrEnum):
    """Derived lifecycle state of a supplier prepayment."""

    APEN = "apen"
    DELVIS_AVREGNET = "delvis_avregnet"
    AVREGNET = "avregnet"
    REVERSERT = "reversert"


@dataclass(frozen=True)
class PrepaymentApplicationView:
    """One application of a supplier prepayment against a supplier invoice."""

    id: int
    prepayment_id: int
    supplier_invoice_id: int
    supplier_invoice_number: str
    applied_amount: Decimal
    applied_date: date
    voucher_id: int
    voucher_no: str
    reversed_by_voucher_id: int | None
    reversed_by_voucher_no: str | None
    created_at: datetime


@dataclass(frozen=True)
class PrepaymentView:
    """One supplier prepayment with derived applied/remaining totals and status."""

    id: int
    company_id: int
    party_id: int
    supplier_name: str
    supplier_orgnr: str | None
    prepayment_account_code: str
    payment_account_code: str
    payment_date: date
    amount: Decimal
    applied_amount: Decimal
    remaining_amount: Decimal
    status: SupplierPrepaymentStatus
    description: str
    reference: str | None
    voucher_id: int
    voucher_no: str
    reversed_by_voucher_id: int | None
    reversed_by_voucher_no: str | None
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime
    applications: tuple[PrepaymentApplicationView, ...]


@dataclass(frozen=True)
class PrepaymentSummary:
    """Open balance summary across the company's supplier prepayments."""

    open_total: Decimal
    open_count: int


def _prepayment_query() -> Select[tuple[SupplierPrepayment]]:
    return select(SupplierPrepayment).options(
        selectinload(SupplierPrepayment.party),
        selectinload(SupplierPrepayment.voucher),
        selectinload(SupplierPrepayment.reversed_by_voucher),
        selectinload(SupplierPrepayment.applications).selectinload(
            SupplierPrepaymentApplication.supplier_invoice
        ),
        selectinload(SupplierPrepayment.applications).selectinload(
            SupplierPrepaymentApplication.voucher
        ),
        selectinload(SupplierPrepayment.applications).selectinload(
            SupplierPrepaymentApplication.reversed_by_voucher
        ),
    )


async def get_prepayment_row(
    db: AsyncSession, *, company: Company, prepayment_id: int
) -> SupplierPrepayment:
    """Load one supplier prepayment scoped strictly to ``company.id``, or raise 404."""
    if prepayment_id < 1 or prepayment_id > _MAX_PG_INT32:
        raise SupplierPrepaymentNotFoundError("finner ikke forskuddsbetalingen")
    row = await db.scalar(
        _prepayment_query()
        .where(
            SupplierPrepayment.id == prepayment_id,
            SupplierPrepayment.company_id == company.id,
        )
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise SupplierPrepaymentNotFoundError("finner ikke forskuddsbetalingen")
    return row


async def get_application_row(
    db: AsyncSession, *, company: Company, application_id: int
) -> SupplierPrepaymentApplication:
    """Load one prepayment application scoped strictly to ``company.id``, or raise 404."""
    if application_id < 1 or application_id > _MAX_PG_INT32:
        raise SupplierPrepaymentApplicationNotFoundError("finner ikke forskuddsavregningen")
    row = await db.scalar(
        select(SupplierPrepaymentApplication)
        .options(
            selectinload(SupplierPrepaymentApplication.supplier_invoice),
            selectinload(SupplierPrepaymentApplication.prepayment),
        )
        .where(
            SupplierPrepaymentApplication.id == application_id,
            SupplierPrepaymentApplication.company_id == company.id,
        )
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise SupplierPrepaymentApplicationNotFoundError("finner ikke forskuddsavregningen")
    return row


def _derive_amounts_and_status(
    row: SupplierPrepayment,
) -> tuple[Decimal, Decimal, SupplierPrepaymentStatus]:
    applied = sum(
        (app.applied_amount for app in row.applications if app.reversed_by_voucher_id is None),
        ZERO,
    )
    if row.reversed_by_voucher_id is not None:
        return applied, ZERO, SupplierPrepaymentStatus.REVERSERT
    remaining = max(ZERO, row.amount - applied)
    if remaining <= ZERO:
        state = SupplierPrepaymentStatus.AVREGNET
    elif applied > ZERO:
        state = SupplierPrepaymentStatus.DELVIS_AVREGNET
    else:
        state = SupplierPrepaymentStatus.APEN
    return applied, remaining, state


def _to_view(row: SupplierPrepayment, *, created_by_name: str | None = None) -> PrepaymentView:
    applied, remaining, state = _derive_amounts_and_status(row)
    return PrepaymentView(
        id=row.id,
        company_id=row.company_id,
        party_id=row.party_id,
        supplier_name=row.party.name,
        supplier_orgnr=row.party.orgnr,
        prepayment_account_code=row.prepayment_account_code,
        payment_account_code=row.payment_account_code,
        payment_date=row.payment_date,
        amount=row.amount,
        applied_amount=applied,
        remaining_amount=remaining,
        status=state,
        description=row.description,
        reference=row.reference,
        voucher_id=row.voucher_id,
        voucher_no=row.voucher.transaction_id,
        reversed_by_voucher_id=row.reversed_by_voucher_id,
        reversed_by_voucher_no=(
            row.reversed_by_voucher.transaction_id if row.reversed_by_voucher is not None else None
        ),
        created_by_id=row.created_by_user_id,
        created_by_name=created_by_name,
        created_at=row.created_at,
        applications=tuple(
            PrepaymentApplicationView(
                id=app.id,
                prepayment_id=app.prepayment_id,
                supplier_invoice_id=app.supplier_invoice_id,
                supplier_invoice_number=app.supplier_invoice.invoice_number,
                applied_amount=app.applied_amount,
                applied_date=app.applied_date,
                voucher_id=app.voucher_id,
                voucher_no=app.voucher.transaction_id,
                reversed_by_voucher_id=app.reversed_by_voucher_id,
                reversed_by_voucher_no=(
                    app.reversed_by_voucher.transaction_id
                    if app.reversed_by_voucher is not None
                    else None
                ),
                created_at=app.created_at,
            )
            for app in row.applications
        ),
    )


async def _resolve_prepayment_account(
    db: AsyncSession, company: Company, account_code: str
) -> Account:
    cleaned = account_code.strip()
    if cleaned not in ALLOWED_PREPAYMENT_ACCOUNTS:
        raise InvalidSupplierPrepaymentError(
            "forskuddsbetaling til leverandør må føres på konto 1480 eller 1570"
        )
    account = await kontoplan.ensure_seeded_account(db, company=company, number=cleaned)
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen før bokføring"
        )
    return account


async def _resolve_payment_account(
    db: AsyncSession, company: Company, account_code: str
) -> Account:
    cleaned = account_code.strip() or BANK_ACCOUNT
    account = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == cleaned)
    )
    if account is None:
        raise InvalidSupplierPrepaymentError(
            f"finner ikke betalingskonto {cleaned} i selskapets kontoplan"
        )
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen før bokføring"
        )
    if not kontoplan.counts_as_bank(account):
        raise InvalidSupplierPrepaymentError(
            f"konto {cleaned} er ikke en bank- eller kontantkonto. Bruk 1920, 1900 eller en "
            "konto merket som bankkonto i kontoplanen"
        )
    return account


async def record_prepayment(
    db: AsyncSession,
    *,
    company: Company,
    party_id: int,
    payment_date: date,
    amount: Decimal,
    prepayment_account_code: str = SUPPLIER_PREPAYMENT_ACCOUNT,
    payment_account_code: str = BANK_ACCOUNT,
    description: str | None = None,
    reference: str | None = None,
    created_by_user_id: int | None = None,
) -> PrepaymentView:
    """Book a supplier advance payment: Dr 1480 (or 1570) / Cr 1920 (or chosen bank account)."""
    for opt_text in (description, reference, prepayment_account_code, payment_account_code):
        if opt_text is not None and "\x00" in opt_text:
            raise InvalidSupplierPrepaymentError("feltet inneholder ugyldige tegn")
    party = await parties.get_party(db, company=company, party_pk=party_id)
    if party.party_type is not PartyType.LEVERANDOR:
        raise NotASupplierError(
            f"«{party.name}» er registrert som kunde, ikke leverandør. "
            "Velg en leverandør for forskuddsbetaling"
        )
    gross = ledger_service._check_gross(amount)
    locked_party = await db.scalar(
        select(Party)
        .where(Party.id == party.id, Party.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_party is None:
        raise PartyNotFoundError("finner ikke kunden eller leverandøren")
    party = locked_party
    if party.party_type is not PartyType.LEVERANDOR:
        raise NotASupplierError(
            f"«{party.name}» er registrert som kunde, ikke leverandør. "
            "Velg en leverandør for forskuddsbetaling"
        )
    financial_year = await ledger_service.ensure_financial_year(
        db, company, payment_date.year, on=payment_date
    )
    prep_account = await _resolve_prepayment_account(db, company, prepayment_account_code)
    bank_account = await _resolve_payment_account(db, company, payment_account_code)

    clean_ref = (reference or "").strip()[:128] or None
    default_desc = f"Forskuddsbetaling til {party.name}"
    if clean_ref:
        default_desc = f"{default_desc} ({clean_ref})"
    voucher_desc = ((description or "").strip() or default_desc)[:_DESCRIPTION_LENGTH]

    journal = await ledger_service.purchase_journal(db, company)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=payment_date.month,
        transaction_date=payment_date,
        gl_posting_date=payment_date,
        description=voucher_desc,
        voucher_type=SUPPLIER_PREPAYMENT_VOUCHER_TYPE,
        source_document_id=clean_ref or f"FORSKUDD-{party.id}",
        created_by_user_id=created_by_user_id,
    )
    tx.lines = ledger_service._numbered(
        [
            TransactionLine(
                account=prep_account,
                party=party,
                description=voucher_desc,
                debit=gross,
                credit=ZERO,
            ),
            TransactionLine(
                account=bank_account,
                description=voucher_desc,
                debit=ZERO,
                credit=gross,
            ),
        ]
    )
    posting.post(tx)
    db.add(tx)
    await db.flush()

    prepayment = SupplierPrepayment(
        company_id=company.id,
        party_id=party.id,
        prepayment_account_code=prep_account.account_number,
        payment_account_code=bank_account.account_number,
        payment_date=payment_date,
        amount=gross,
        description=voucher_desc,
        reference=clean_ref,
        voucher_id=tx.id,
        created_by_user_id=created_by_user_id,
    )
    db.add(prepayment)
    await db.flush()

    loaded = await get_prepayment_row(db, company=company, prepayment_id=prepayment.id)
    authors = await ledger_service._author_names(db, [loaded.created_by_user_id])
    return _to_view(
        loaded,
        created_by_name=(
            authors.get(loaded.created_by_user_id)
            if loaded.created_by_user_id is not None
            else None
        ),
    )


async def list_prepayments(
    db: AsyncSession,
    *,
    company: Company,
    party_id: int | None = None,
    status_filter: str | None = None,
) -> tuple[list[PrepaymentView], PrepaymentSummary]:
    """List supplier prepayments with derived applied/remaining amounts and open totals."""
    if party_id is not None and (party_id < 1 or party_id > _MAX_PG_INT32):
        return [], PrepaymentSummary(open_total=ZERO, open_count=0)
    query = _prepayment_query().where(SupplierPrepayment.company_id == company.id)
    if party_id is not None:
        query = query.where(SupplierPrepayment.party_id == party_id)
    rows: Sequence[SupplierPrepayment] = list(
        await db.scalars(
            query.order_by(SupplierPrepayment.payment_date.desc(), SupplierPrepayment.id.desc())
        )
    )
    authors = await ledger_service._author_names(db, [r.created_by_user_id for r in rows])

    all_views = [
        _to_view(
            r,
            created_by_name=(
                authors.get(r.created_by_user_id) if r.created_by_user_id is not None else None
            ),
        )
        for r in rows
    ]
    open_states = {SupplierPrepaymentStatus.APEN, SupplierPrepaymentStatus.DELVIS_AVREGNET}
    open_total = sum((v.remaining_amount for v in all_views if v.status in open_states), ZERO)
    open_count = sum(1 for v in all_views if v.status in open_states)
    summary = PrepaymentSummary(open_total=open_total, open_count=open_count)

    if status_filter is None or status_filter == "alle":
        filtered = all_views
    else:
        filtered = [v for v in all_views if v.status.value == status_filter]
    return filtered, summary


async def apply_prepayment(
    db: AsyncSession,
    *,
    company: Company,
    prepayment_id: int,
    supplier_invoice_id: int,
    amount: Decimal,
    applied_date: date,
    created_by_user_id: int | None = None,
    skip_attestering_check: bool = False,
) -> tuple[PrepaymentView, SupplierPrepaymentApplication]:
    """Apply an open supplier prepayment against an unpaid 2400 supplier invoice.

    Posts a balanced VAT-free voucher in journal ``KJOP``:
    ``Dr 2400`` (carrying ``party_id`` and ``settles_supplier_invoice_pk``) /
    ``Cr 1480`` (or ``1570``, carrying ``party_id``).

    ``skip_attestering_check`` is reserved exclusively for internal incoming-EHF
    ``PrepaidAmount`` registration offsets in the same booking transaction where
    money was already prepaid prior to invoice arrival and the brand-new
    ``SupplierInvoice`` cannot yet carry an approval request.
    """
    # Canonical lock order: SupplierInvoice -> SupplierPrepayment ->
    # SupplierPrepaymentApplication -> Journal(KJOP) (shared with
    # reverse_supplier_invoice, reverse_application, reverse_prepayment).
    if supplier_invoice_id < 1 or supplier_invoice_id > _MAX_PG_INT32:
        raise SupplierInvoiceNotFoundError("finner ikke leverandørfakturaen")
    if prepayment_id < 1 or prepayment_id > _MAX_PG_INT32:
        raise SupplierPrepaymentNotFoundError("finner ikke forskuddsbetalingen")
    locked_inv = await db.scalar(
        select(SupplierInvoice.id)
        .where(
            SupplierInvoice.id == supplier_invoice_id,
            SupplierInvoice.company_id == company.id,
        )
        .with_for_update()
    )
    if locked_inv is None:
        raise SupplierInvoiceNotFoundError("finner ikke leverandørfakturaen")

    locked_prep = await db.scalar(
        select(SupplierPrepayment.id)
        .where(
            SupplierPrepayment.id == prepayment_id,
            SupplierPrepayment.company_id == company.id,
        )
        .with_for_update()
    )
    if locked_prep is None:
        raise SupplierPrepaymentNotFoundError("finner ikke forskuddsbetalingen")

    prepayment = await get_prepayment_row(db, company=company, prepayment_id=prepayment_id)
    invoice = await leverandor_service.get_supplier_invoice(
        db, company=company, supplier_invoice_id=supplier_invoice_id, populate_existing=True
    )
    if not skip_attestering_check:
        from myntos.domain.attestering import service as attestering_service

        await attestering_service.assert_supplier_invoice_approved_for_payment(db, company, invoice)

    if prepayment.reversed_by_voucher_id is not None:
        raise PrepaymentAlreadyReversedError(
            "forskuddsbetalingen er reversert og kan ikke avregnes mot fakturaer"
        )
    if invoice.is_credit_note:
        raise InvalidSupplierPrepaymentError(
            "et leverandørforskudd kan bare avregnes mot en leverandørfaktura, ikke mot en "
            "leverandørkreditnota"
        )
    if prepayment.party_id != invoice.party_id:
        raise PrepaymentSupplierMismatchError(
            f"forskuddsbetalingen tilhører {prepayment.party.name}, men faktura "
            f"{invoice.invoice_number} tilhører {invoice.party.name}. Forskudd kan bare "
            "avregnes mot fakturaer fra samme leverandør"
        )

    gross = ledger_service._check_gross(amount)
    _, remaining, _ = _derive_amounts_and_status(prepayment)
    if gross > remaining:
        raise PrepaymentExceedsRemainingError(
            f"beløpet ({_kroner(gross)} kr) overstiger gjenstående forskudd "
            f"({_kroner(remaining)} kr)"
        )

    settlement = await leverandor_service.settlement_of(db, company=company, invoice=invoice)
    if invoice.currency != "NOK":
        raise SupplierInvoiceNotPayableError(
            f"leverandørfaktura {invoice.invoice_number} er i {invoice.currency} og kan ikke "
            "avregnes direkte mot et NOK-leverandørforskudd uten valutakursberegning"
        )
    if settlement.payment_state is SupplierPaymentState.REVERSERT:
        raise SupplierInvoiceNotPayableError(
            "leverandørfakturaen er reversert og kan ikke avregnes"
        )
    if settlement.outstanding <= ZERO:
        raise SupplierInvoiceNotPayableError(
            "leverandørfakturaen er allerede gjort opp i sin helhet"
        )
    if gross > settlement.outstanding:
        raise PaymentExceedsOutstandingError(
            f"beløpet ({_kroner(gross)} kr) er høyere enn det som står igjen på "
            f"leverandørfaktura {invoice.invoice_number} ({_kroner(settlement.outstanding)} kr)"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, applied_date.year, on=applied_date
    )
    payables_account = await leverandor_service.resolve_payables_account(db, company)
    prep_account = await _resolve_prepayment_account(
        db, company, prepayment.prepayment_account_code
    )

    desc = (
        f"Avregning leverandørforskudd mot faktura {invoice.invoice_number}, {invoice.party.name}"
    )[:_DESCRIPTION_LENGTH]
    journal = await ledger_service.purchase_journal(db, company)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=applied_date.month,
        transaction_date=applied_date,
        gl_posting_date=applied_date,
        description=desc,
        voucher_type=SUPPLIER_PREPAYMENT_APPLICATION_VOUCHER_TYPE,
        source_document_id=invoice.invoice_number,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = ledger_service._numbered(
        [
            TransactionLine(
                account=payables_account,
                party=invoice.party,
                description=desc,
                debit=gross,
                credit=ZERO,
                settles_supplier_invoice_pk=invoice.id,
            ),
            TransactionLine(
                account=prep_account,
                party=prepayment.party,
                description=desc,
                debit=ZERO,
                credit=gross,
            ),
        ]
    )
    posting.post(tx)
    db.add(tx)
    await db.flush()

    app = SupplierPrepaymentApplication(
        company_id=company.id,
        prepayment_id=prepayment.id,
        supplier_invoice_id=invoice.id,
        applied_amount=gross,
        applied_date=applied_date,
        voucher_id=tx.id,
        created_by_user_id=created_by_user_id,
    )
    db.add(app)
    await db.flush()

    db.expire(prepayment, ["applications"])
    loaded = await get_prepayment_row(db, company=company, prepayment_id=prepayment.id)
    authors = await ledger_service._author_names(db, [loaded.created_by_user_id])
    return (
        _to_view(
            loaded,
            created_by_name=(
                authors.get(loaded.created_by_user_id)
                if loaded.created_by_user_id is not None
                else None
            ),
        ),
        app,
    )


def _check_reason(reason: str) -> str:
    if "\x00" in reason:
        raise InvalidSupplierPrepaymentError("feltet inneholder ugyldige tegn")
    cleaned = reason.strip()
    if len(cleaned) < MIN_REVERSAL_REASON:
        raise InvalidSupplierPrepaymentError(
            f"begrunnelse for reversering må være minst {MIN_REVERSAL_REASON} tegn"
        )
    if len(cleaned) > MAX_REVERSAL_REASON:
        raise InvalidSupplierPrepaymentError(
            f"begrunnelse kan være høyst {MAX_REVERSAL_REASON} tegn"
        )
    return cleaned


async def reverse_application(
    db: AsyncSession,
    *,
    company: Company,
    prepayment_id: int,
    application_id: int,
    reason: str,
    created_by_user_id: int | None = None,
) -> PrepaymentView:
    """Reverse one prepayment application via ``posting.build_reversal`` with a written reason."""
    cleaned_reason = _check_reason(reason)
    if prepayment_id < 1 or prepayment_id > _MAX_PG_INT32:
        raise SupplierPrepaymentNotFoundError("finner ikke forskuddsbetalingen")
    if application_id < 1 or application_id > _MAX_PG_INT32:
        raise SupplierPrepaymentApplicationNotFoundError("finner ikke forskuddsavregningen")
    locked_prep = await db.scalar(
        select(SupplierPrepayment.id)
        .where(
            SupplierPrepayment.id == prepayment_id,
            SupplierPrepayment.company_id == company.id,
        )
        .with_for_update()
    )
    if locked_prep is None:
        raise SupplierPrepaymentNotFoundError("finner ikke forskuddsbetalingen")
    # Lock the target application BEFORE acquiring Journal(KJOP) so the lock
    # order matches reverse_supplier_invoice (Prepayment -> Application -> Journal).
    locked_app = await db.scalar(
        select(SupplierPrepaymentApplication.id)
        .where(
            SupplierPrepaymentApplication.id == application_id,
            SupplierPrepaymentApplication.prepayment_id == prepayment_id,
            SupplierPrepaymentApplication.company_id == company.id,
        )
        .with_for_update()
    )
    if locked_app is None:
        raise SupplierPrepaymentApplicationNotFoundError("finner ikke forskuddsavregningen")
    prepayment = await get_prepayment_row(db, company=company, prepayment_id=prepayment_id)
    application = next((a for a in prepayment.applications if a.id == application_id), None)
    if application is None:
        raise SupplierPrepaymentApplicationNotFoundError("finner ikke forskuddsavregningen")
    if application.reversed_by_voucher_id is not None:
        raise PrepaymentApplicationAlreadyReversedError(
            "denne forskuddsavregningen er allerede reversert"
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
        description=f"Reversering av forskuddsavregning ({original.transaction_id})",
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

    db.expire(prepayment, ["applications"])
    loaded = await get_prepayment_row(db, company=company, prepayment_id=prepayment.id)
    authors = await ledger_service._author_names(db, [loaded.created_by_user_id])
    return _to_view(
        loaded,
        created_by_name=(
            authors.get(loaded.created_by_user_id)
            if loaded.created_by_user_id is not None
            else None
        ),
    )


async def reverse_prepayment(
    db: AsyncSession,
    *,
    company: Company,
    prepayment_id: int,
    reason: str,
    created_by_user_id: int | None = None,
) -> PrepaymentView:
    """Reverse a supplier prepayment if no non-reversed applications remain against it."""
    cleaned_reason = _check_reason(reason)
    if prepayment_id < 1 or prepayment_id > _MAX_PG_INT32:
        raise SupplierPrepaymentNotFoundError("finner ikke forskuddsbetalingen")
    locked_prep = await db.scalar(
        select(SupplierPrepayment.id)
        .where(
            SupplierPrepayment.id == prepayment_id,
            SupplierPrepayment.company_id == company.id,
        )
        .with_for_update()
    )
    if locked_prep is None:
        raise SupplierPrepaymentNotFoundError("finner ikke forskuddsbetalingen")
    prepayment = await get_prepayment_row(db, company=company, prepayment_id=prepayment_id)
    if prepayment.reversed_by_voucher_id is not None:
        raise PrepaymentAlreadyReversedError("forskuddsbetalingen er allerede reversert")
    if any(app.reversed_by_voucher_id is None for app in prepayment.applications):
        raise PrepaymentHasApplicationsError(
            "forskuddsbetalingen er avregnet mot en eller flere leverandørfakturaer. "
            "Reverser avregningene først før forskuddsbetalingen kan reverseres"
        )

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=prepayment.voucher_id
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
        description=f"Reversering av forskuddsbetaling ({original.transaction_id})",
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
    prepayment.reversed_by_voucher_id = reversal.id
    await db.flush()

    db.expire(prepayment, ["reversed_by_voucher"])
    loaded = await get_prepayment_row(db, company=company, prepayment_id=prepayment.id)
    authors = await ledger_service._author_names(db, [loaded.created_by_user_id])
    return _to_view(
        loaded,
        created_by_name=(
            authors.get(loaded.created_by_user_id)
            if loaded.created_by_user_id is not None
            else None
        ),
    )
