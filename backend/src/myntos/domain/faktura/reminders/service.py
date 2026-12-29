"""Reminder issuance, listing, preview, and archived PDF retrieval."""

from __future__ import annotations

import logging
import sys
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.db.session import has_active_tx_locks, has_uncommitted_writes, release_db_before_io
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import reminders_pdf
from myntos.domain.faktura.errors import (
    InvalidReminderError,
    ReminderNotAllowedError,
    ReminderNotFoundError,
)
from myntos.domain.faktura.models import InvoiceReminder, ReminderKind, SalesDocument
from myntos.domain.faktura.payments import today_in_norway
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
)
from myntos.domain.faktura.service import _sales_journal, _voucher_number, get_document
from myntos.domain.faktura.service._common import _MAX_PG_INT32, _require_valid_document_pk
from myntos.domain.identity import pitr_ledger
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
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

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


logger = logging.getLogger(__name__)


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


_LOGO_UNSET: object = object()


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
    expected_sequence_no: int | None = None,
    expected_fee_amount: Decimal | None = None,
    preloaded_logo: logo_service.LogoImage | object | None = _LOGO_UNSET,
    pre_prepared_pdf: tuple[ReminderPreview, date | None, bilag_service.PreparedAttachment]
    | None = None,
    uploaded_keys: list[str] | None = None,
) -> ReminderRecord:
    """Issue a reminder, archive its PDF, and post a fee/interest voucher if non-zero."""
    _require_valid_document_pk(document_pk)
    now_date = today or _pkg_today_in_norway()
    effective_sent = sent_date or now_date
    cleaned_note = strip_illegal_xml_chars(note).strip() or None if note else None
    if cleaned_note and len(cleaned_note) > _MAX_NOTE_LENGTH:
        raise InvalidReminderError(f"merknaden kan ikke være lengre enn {_MAX_NOTE_LENGTH} tegn")

    logo: logo_service.LogoImage | None
    had_prior_locks = has_active_tx_locks(db)
    own_saved_keys: list[str] = []
    stale_keys: list[str] = []

    if pre_prepared_pdf is not None:
        pre_preview, pre_due_date, prepared_pdf = pre_prepared_pdf
        logo = preloaded_logo if isinstance(preloaded_logo, logo_service.LogoImage) else None
    else:
        # Phase 1: read-only preflight + lock-free logo load, PDF render, and R2 upload.
        pre_doc = await get_document(
            db, company=company, document_pk=document_pk, populate_existing=True
        )
        pre_settlement = await payment_service.settlement_of(db, company=company, document=pre_doc)
        pre_records = await _load_reminders(db, company=company, document_pk=pre_doc.id)
        pre_preview = _evaluate_reminder(
            document=pre_doc,
            settlement=pre_settlement,
            records=pre_records,
            kind=kind,
            sent_date=effective_sent,
            new_due_date=new_due_date,
            fee_amount=fee_amount,
            include_interest=include_interest,
            interest_rate_override=interest_rate_override,
            today=now_date,
            strict=True,
        )
        if pre_preview.will_post_voucher and pre_doc.currency_code != "NOK":
            raise InvalidReminderError(
                "purregebyr og forsinkelsesrente med bokføring støttes foreløpig bare for "
                f"fakturaer i NOK (faktura {pre_doc.document_number} er i {pre_doc.currency_code})"
            )
        if expected_sequence_no is not None and pre_preview.sequence_no != expected_sequence_no:
            raise ReminderNotAllowedError(
                "purringstilstanden på fakturaen ble endret underveis, og varslet ble hoppet over"
            )
        if expected_fee_amount is not None and pre_preview.fee_amount != expected_fee_amount:
            raise ReminderNotAllowedError(
                "purregebyret på fakturaen ble endret underveis, og varslet ble hoppet over"
            )
        pre_due_date = pre_doc.due_date
        await release_db_before_io(db)
        logo = (
            await logo_service.load_logo(storage, company=company)
            if preloaded_logo is _LOGO_UNSET
            else (preloaded_logo if isinstance(preloaded_logo, logo_service.LogoImage) else None)
        )
        pre_pdf_bytes = reminders_pdf.render_reminder(
            document=pre_doc,
            kind=pre_preview.kind,
            sequence_no=pre_preview.sequence_no,
            sent_date=pre_preview.sent_date,
            new_due_date=pre_preview.new_due_date,
            invoice_total=pre_preview.invoice_total,
            previously_paid=pre_preview.previously_paid,
            previously_credited=pre_preview.previously_credited,
            prior_charges=pre_preview.prior_charges,
            principal_amount=pre_preview.principal_amount,
            fee_amount=pre_preview.fee_amount,
            interest_amount=pre_preview.interest_amount,
            interest_rate=pre_preview.interest_rate,
            interest_days=pre_preview.interest_days,
            total_amount=pre_preview.total_amount,
            note=cleaned_note,
            logo=logo,
            is_test=bool(getattr(company, "is_test", False)),
        )
        pre_filename = reminders_pdf.filename_for_reminder(
            pre_doc, pre_preview.kind, pre_preview.sequence_no
        )
        prepared_pdf = await bilag_service.prepare_attachment(
            storage,
            content=pre_pdf_bytes,
            filename=pre_filename,
            content_type=PDF_CONTENT_TYPE,
        )
        own_saved_keys.append(prepared_pdf.storage_key)
        if uploaded_keys is not None:
            uploaded_keys.append(prepared_pdf.storage_key)

    try:
        # Phase 2: lock SalesDocument FOR UPDATE, re-verify state, and book/link
        # purely in DB. If concurrent activity changed the preview while unlocked,
        # release the read-only lock first so re-upload stays lock-free.
        active_prepared = prepared_pdf
        for attempt in range(2):
            await db.execute(
                select(SalesDocument.id)
                .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
                .with_for_update()
            )
            document = await get_document(
                db, company=company, document_pk=document_pk, populate_existing=True
            )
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
                    "purregebyr og forsinkelsesrente med bokføring støttes foreløpig bare for "
                    f"fakturaer i NOK (faktura {document.document_number} er i "
                    f"{document.currency_code})"
                )
            if expected_sequence_no is not None and preview.sequence_no != expected_sequence_no:
                raise ReminderNotAllowedError(
                    "purringstilstanden på fakturaen ble endret underveis, og varslet ble hoppet "
                    "over"
                )
            if expected_fee_amount is not None and preview.fee_amount != expected_fee_amount:
                raise ReminderNotAllowedError(
                    "purregebyret på fakturaen ble endret underveis, og varslet ble hoppet over"
                )

            if preview == pre_preview and document.due_date == pre_due_date:
                break
            # Snapshot ORM attributes before rollback() expires ``document``.
            current_due_date = document.due_date
            fresh_pdf = reminders_pdf.render_reminder(
                document=document,
                kind=preview.kind,
                sequence_no=preview.sequence_no,
                sent_date=preview.sent_date,
                new_due_date=preview.new_due_date,
                invoice_total=preview.invoice_total,
                previously_paid=preview.previously_paid,
                previously_credited=preview.previously_credited,
                prior_charges=preview.prior_charges,
                principal_amount=preview.principal_amount,
                fee_amount=preview.fee_amount,
                interest_amount=preview.interest_amount,
                interest_rate=preview.interest_rate,
                interest_days=preview.interest_days,
                total_amount=preview.total_amount,
                note=cleaned_note,
                logo=logo,
                is_test=bool(getattr(company, "is_test", False)),
            )
            fresh_name = reminders_pdf.filename_for_reminder(
                document, preview.kind, preview.sequence_no
            )
            can_release = (
                attempt == 0
                and not had_prior_locks
                and not db.in_nested_transaction()
                and not has_uncommitted_writes(db)
            )
            if can_release:
                await db.rollback()
                await db.refresh(company)
                await release_db_before_io(db)
            old_active_key = active_prepared.storage_key
            active_prepared = await bilag_service.prepare_attachment(
                storage,
                content=fresh_pdf,
                filename=fresh_name,
                content_type=PDF_CONTENT_TYPE,
            )
            if pre_prepared_pdf is None or old_active_key != prepared_pdf.storage_key:
                stale_keys.append(old_active_key)
            own_saved_keys.append(active_prepared.storage_key)
            if uploaded_keys is not None:
                uploaded_keys.append(active_prepared.storage_key)
            pre_preview = preview
            pre_due_date = current_due_date
            if not can_release:
                break

        transaction: Transaction | None = None
        if preview.will_post_voucher:
            # Auto-seed optional accounts BEFORE locking ``preview.sent_date.year``:
            # ``kontoplan.create_account`` locks all open ``FinancialYear`` rows FOR
            # SHARE in ascending order, so seeding first prevents AB-BA deadlocks with
            # concurrent ``close_year`` / multi-year FOR UPDATE locks.
            needed_accounts = {RECEIVABLES_ACCOUNT}
            if preview.fee_amount > ZERO:
                await kontoplan.ensure_seeded_account(
                    db, company=company, number=REMINDER_FEE_ACCOUNT
                )
                needed_accounts.add(REMINDER_FEE_ACCOUNT)
            if preview.interest_amount > ZERO:
                await kontoplan.ensure_seeded_account(
                    db, company=company, number=INTEREST_INCOME_ACCOUNT
                )
                needed_accounts.add(INTEREST_INCOME_ACCOUNT)
            financial_year = await ledger_service.ensure_financial_year(
                db, company, preview.sent_date.year, on=preview.sent_date
            )

            accounts = await _require_active_accounts(db, company, needed_accounts)
            journal = await _sales_journal(db, company)
            voucher_no = await _voucher_number(db, journal, financial_year.year)

            kind_label = _KIND_VOUCHER_LABELS[preview.kind]
            doc_no = document.document_number or str(document.id)
            raw_desc = (
                f"{kind_label} nr. {preview.sequence_no} faktura {doc_no}, {document.buyer_name}"
            )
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

            # Archive the pre-uploaded reminder PDF as primary documentation on the
            # ledger voucher with zero storage I/O inside the lock.
            attachment = await bilag_service.link_prepared_attachment(
                db,
                company=company,
                transaction=transaction,
                prepared=active_prepared,
                uploaded_by_user_id=created_by_user_id,
            )
            storage_key = attachment.storage_key
            sha256 = attachment.sha256
        else:
            storage_key = active_prepared.storage_key
            sha256 = active_prepared.sha256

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
        # Reconcile any orphaned staged SENDT purring email log (stage-scoped or legacy
        # -document.id when disjoint) onto the persisted InvoiceReminder.id so manual
        # recovery unblocks future automated purring stages with a positive reference.
        from myntos.domain.faktura.portal_delivery import staged_purring_lookup_ref_ids

        lookup_refs = staged_purring_lookup_ref_ids(document.id, reminder.sequence_no)
        orphaned_logs = list(
            await db.scalars(
                select(DocumentEmailLog)
                .where(
                    DocumentEmailLog.company_id == company.id,
                    DocumentEmailLog.document_kind == DocumentEmailKind.PURRING,
                    DocumentEmailLog.document_ref_id.in_(lookup_refs),
                    DocumentEmailLog.status == DocumentEmailStatus.SENDT,
                )
                .order_by(DocumentEmailLog.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        for staged_log in orphaned_logs:
            staged_log.document_ref_id = reminder.id
        if orphaned_logs:
            await db.flush()
    except BaseException:
        if own_saved_keys and uploaded_keys is None:
            await bilag_service.cleanup_orphan_blobs(db, storage, own_saved_keys)
        raise

    if stale_keys:
        keys_to_delete = tuple(stale_keys)

        async def _delete_stale_reminder_blobs() -> None:
            for key in keys_to_delete:
                try:
                    await storage.delete(key)
                except Exception:
                    logger.warning("Could not delete stale reminder blob %s", key, exc_info=True)

        pitr_ledger.schedule_post_commit(db, _delete_stale_reminder_blobs)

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
    if reminder_id < 1 or reminder_id > _MAX_PG_INT32:
        raise ReminderNotFoundError("finner ikke purringen")
    reminder = await db.scalar(
        select(InvoiceReminder).where(
            InvoiceReminder.id == reminder_id,
            InvoiceReminder.company_id == company.id,
            InvoiceReminder.sales_document_id == document.id,
        )
    )
    if reminder is None:
        raise ReminderNotFoundError("finner ikke purringen")
    rem_id = reminder.id
    storage_key = reminder.pdf_storage_key
    filename = reminders_pdf.filename_for_reminder(document, reminder.kind, reminder.sequence_no)
    await release_db_before_io(db)
    try:
        content = await storage.load(storage_key)
    except ObjectNotFoundError as exc:
        logger.exception("Missing archived reminder PDF blob for reminder_id=%s", rem_id)
        raise ReminderNotFoundError("purrings-PDF ble ikke funnet i lagringen") from exc
    return content, filename
