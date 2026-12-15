"""Reminder issuance, listing, preview, and archived PDF retrieval."""

from __future__ import annotations

import hashlib
import sys
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import reminders_pdf
from myntos.domain.faktura.errors import InvalidReminderError, ReminderNotFoundError
from myntos.domain.faktura.models import InvoiceReminder, ReminderKind, SalesDocument
from myntos.domain.faktura.payments import today_in_norway
from myntos.domain.faktura.service import _sales_journal, _voucher_number, get_document
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    INTEREST_INCOME_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    REMINDER_FEE_ACCOUNT,
    REMINDER_VOUCHER_TYPE,
)
from myntos.domain.ledger.models import Company, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO
from myntos.storage.base import DocumentStorage

from .eligibility import (
    _compute_eligibility,
    _evaluate_reminder,
    _load_reminders,
    _require_active_accounts,
)
from .rates import (
    _DESCRIPTION_LENGTH,
    _KIND_VOUCHER_LABELS,
    _MAX_NOTE_LENGTH,
    ReminderEligibility,
    ReminderPreview,
    ReminderRecord,
)


def _pkg_today_in_norway() -> date:
    """Resolve ``today_in_norway`` via the package namespace for test monkeypatches."""
    pkg = sys.modules.get("myntos.domain.faktura.reminders")
    fn = getattr(pkg, "today_in_norway", today_in_norway)
    result: date = fn()
    return result


async def list_reminders_and_eligibility(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    today: date | None = None,
) -> tuple[SalesDocument, list[ReminderRecord], ReminderEligibility]:
    """List reminder history and current statutory eligibility for an invoice."""
    document = await get_document(db, company=company, document_pk=document_pk)
    settlement = await payment_service.settlement_of(db, company=company, document=document)
    records = await _load_reminders(db, company=company, document_pk=document.id)
    as_of = today or _pkg_today_in_norway()
    eligibility = _compute_eligibility(
        document=document, settlement=settlement, records=records, as_of=as_of
    )
    return document, records, eligibility


async def preview_reminder(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    kind: ReminderKind,
    sent_date: date | None = None,
    new_due_date: date | None = None,
    fee_amount: Decimal | None = None,
    include_interest: bool = False,
    interest_rate_override: Decimal | None = None,
    today: date | None = None,
) -> ReminderPreview:
    """Preview reminder figures and statutory compliance without persisting anything."""
    now_date = today or _pkg_today_in_norway()
    effective_sent = sent_date or now_date
    document = await get_document(db, company=company, document_pk=document_pk)
    settlement = await payment_service.settlement_of(db, company=company, document=document)
    records = await _load_reminders(db, company=company, document_pk=document.id)
    return _evaluate_reminder(
        document=document,
        settlement=settlement,
        records=records,
        kind=kind,
        sent_date=effective_sent,
        new_due_date=new_due_date,
        fee_amount=fee_amount,
        include_interest=include_interest,
        interest_rate_override=interest_rate_override,
        today=now_date,
        strict=False,
    )


async def create_reminder(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    kind: ReminderKind,
    sent_date: date | None = None,
    new_due_date: date | None = None,
    fee_amount: Decimal | None = None,
    include_interest: bool = False,
    interest_rate_override: Decimal | None = None,
    note: str | None = None,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> ReminderRecord:
    """Issue a reminder, archive its PDF, and post a fee/interest voucher if non-zero."""
    now_date = today or _pkg_today_in_norway()
    effective_sent = sent_date or now_date
    cleaned_note = note.strip() if note else None
    if cleaned_note and len(cleaned_note) > _MAX_NOTE_LENGTH:
        raise InvalidReminderError(f"merknaden kan ikke være lengre enn {_MAX_NOTE_LENGTH} tegn")

    # Lock the invoice row so two concurrent reminder requests cannot collide
    # on sequence_no or bypass the two-fee statutory cap.
    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    document = await get_document(db, company=company, document_pk=document_pk)
    settlement = await payment_service.settlement_of(db, company=company, document=document)
    records = await _load_reminders(db, company=company, document_pk=document.id)

    preview = _evaluate_reminder(
        document=document,
        settlement=settlement,
        records=records,
        kind=kind,
        sent_date=effective_sent,
        new_due_date=new_due_date,
        fee_amount=fee_amount,
        include_interest=include_interest,
        interest_rate_override=interest_rate_override,
        today=now_date,
        strict=True,
    )
    if preview.will_post_voucher and document.currency_code != "NOK":
        raise InvalidReminderError(
            "purregebyr og forsinkelsesrente med bokføring støttes foreløpig bare for fakturaer "
            f"i NOK (faktura {document.document_number} er i {document.currency_code})"
        )

    logo = await logo_service.load_logo(storage, company=company)
    pdf_bytes = reminders_pdf.render_reminder(
        document=document,
        kind=preview.kind,
        sequence_no=preview.sequence_no,
        sent_date=preview.sent_date,
        new_due_date=preview.new_due_date,
        invoice_total=preview.invoice_total,
        previously_paid=preview.previously_paid,
        prior_charges=preview.prior_charges,
        principal_amount=preview.principal_amount,
        fee_amount=preview.fee_amount,
        interest_amount=preview.interest_amount,
        interest_rate=preview.interest_rate,
        interest_days=preview.interest_days,
        total_amount=preview.total_amount,
        note=cleaned_note,
        logo=logo,
    )
    filename = reminders_pdf.filename_for_reminder(document, preview.kind, preview.sequence_no)

    transaction: Transaction | None = None
    if preview.will_post_voucher:
        financial_year = await ledger_service.ensure_financial_year(
            db, company, preview.sent_date.year, on=preview.sent_date
        )
        needed_accounts = {RECEIVABLES_ACCOUNT}
        if preview.fee_amount > ZERO:
            await kontoplan.ensure_seeded_account(db, company=company, number=REMINDER_FEE_ACCOUNT)
            needed_accounts.add(REMINDER_FEE_ACCOUNT)
        if preview.interest_amount > ZERO:
            await kontoplan.ensure_seeded_account(
                db, company=company, number=INTEREST_INCOME_ACCOUNT
            )
            needed_accounts.add(INTEREST_INCOME_ACCOUNT)

        accounts = await _require_active_accounts(db, company, needed_accounts)
        journal = await _sales_journal(db, company)
        voucher_no = await _voucher_number(db, journal, financial_year.year)

        kind_label = _KIND_VOUCHER_LABELS[preview.kind]
        doc_no = document.document_number or str(document.id)
        raw_desc = f"{kind_label} nr. {preview.sequence_no} faktura {doc_no}, {document.buyer_name}"
        description = raw_desc[:_DESCRIPTION_LENGTH]
        charge_total = preview.fee_amount + preview.interest_amount

        lines: list[TransactionLine] = [
            TransactionLine(
                record_id="1",
                account=accounts[RECEIVABLES_ACCOUNT],
                party=document.party,
                settles_document_pk=document.id,
                description=description,
                debit=charge_total,
                credit=ZERO,
            )
        ]
        next_record_id = 2
        if preview.fee_amount > ZERO:
            lines.append(
                TransactionLine(
                    record_id=str(next_record_id),
                    account=accounts[REMINDER_FEE_ACCOUNT],
                    description=f"Purregebyr faktura {doc_no}",
                    debit=ZERO,
                    credit=preview.fee_amount,
                )
            )
            next_record_id += 1
        if preview.interest_amount > ZERO:
            lines.append(
                TransactionLine(
                    record_id=str(next_record_id),
                    account=accounts[INTEREST_INCOME_ACCOUNT],
                    description=f"Forsinkelsesrente faktura {doc_no}",
                    debit=ZERO,
                    credit=preview.interest_amount,
                )
            )

        transaction = Transaction(
            journal_id=journal.id,
            transaction_id=voucher_no,
            financial_year=financial_year.year,
            period=preview.sent_date.month,
            transaction_date=preview.sent_date,
            gl_posting_date=preview.sent_date,
            description=description,
            source_document_id=document.document_number,
            voucher_type=REMINDER_VOUCHER_TYPE,
            created_by_user_id=created_by_user_id,
            lines=lines,
        )
        posting.post(transaction)
        db.add(transaction)
        await db.flush()

        # Archive the reminder PDF as primary documentation on the ledger voucher
        # so the voucher is backed in /bilag/ without storing duplicate blobs.
        attachment = await bilag_service.attach_document(
            db,
            storage,
            company=company,
            transaction=transaction,
            content=pdf_bytes,
            filename=filename,
            uploaded_by_user_id=created_by_user_id,
            content_type=PDF_CONTENT_TYPE,
        )
        storage_key = attachment.storage_key
        sha256 = attachment.sha256
    else:
        storage_key = await storage.save(
            content=pdf_bytes, filename=filename, content_type=PDF_CONTENT_TYPE
        )
        sha256 = hashlib.sha256(pdf_bytes).hexdigest()

    reminder = InvoiceReminder(
        company_id=company.id,
        sales_document_id=document.id,
        kind=preview.kind,
        sequence_no=preview.sequence_no,
        sent_date=preview.sent_date,
        new_due_date=preview.new_due_date,
        principal_amount=preview.principal_amount,
        fee_amount=preview.fee_amount,
        interest_amount=preview.interest_amount,
        interest_rate=preview.interest_rate,
        total_amount=preview.total_amount,
        transaction_pk=transaction.id if transaction is not None else None,
        pdf_storage_key=storage_key,
        pdf_sha256=sha256,
        created_by_user_id=created_by_user_id,
    )
    db.add(reminder)
    await db.flush()
    return ReminderRecord(
        reminder=reminder,
        voucher_no=transaction.transaction_id if transaction is not None else None,
        voucher_reversed=False,
    )


async def get_reminder_pdf(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    reminder_id: int,
) -> tuple[bytes, str]:
    """Load the archived PDF for one reminder, strictly scoped to company and invoice."""
    document = await get_document(db, company=company, document_pk=document_pk)
    reminder = await db.scalar(
        select(InvoiceReminder).where(
            InvoiceReminder.id == reminder_id,
            InvoiceReminder.company_id == company.id,
            InvoiceReminder.sales_document_id == document.id,
        )
    )
    if reminder is None:
        raise ReminderNotFoundError("finner ikke purringen")
    content = await storage.load(reminder.pdf_storage_key)
    filename = reminders_pdf.filename_for_reminder(document, reminder.kind, reminder.sequence_no)
    return content, filename
