"""Previewing and executing atomic invoice issue-date and due-date changes."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today, utc_now
from myntos.domain.faktura import compliance
from myntos.domain.faktura.errors import (
    InvalidInvoiceDateError,
    InvoiceDateChangeNotAllowedError,
    InvoiceNotCompliantError,
    InvoiceNotFoundError,
)
from myntos.domain.faktura.models import DEFAULT_PDF_STYLE, SalesDocument
from myntos.domain.faktura.portal_errors import InvalidInvoiceAttachmentError
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.faktura.totals import totals
from myntos.domain.ledger import period_locks, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company, Transaction
from myntos.domain.ledger.posting import ZERO
from myntos.integrations import norgesbank
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

from ._common import (
    LineInput,
    _document_query,
    _normalize_note,
    credit_summaries,
    get_document,
    logger,
)
from .date_checks import (
    ChangeDatePreview,
    ChangeDateResult,
    _build_prospective_replacement,
    _check_date_change_eligibility,
    _credit_note_period_warning,
    _date_book_violations,
    _fmt_date,
    _is_year_closed,
    _preview_two_numbers,
    _resolve_transfer_date,
    _sent_channels,
    _shifted_due_date,
    previous_month_end_if_lawful,
)
from .drafts import create_draft
from .issuing import credit_note, issue
from .validation import (
    _validate_issue_date,
    chosen_bank_account_kid_config,
    chosen_bank_account_ocr_enabled,
)


async def preview_change_issue_date(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    new_issue_date: date,
    new_due_date: date | None = None,
    new_delivery_date: date | None = None,
    today: date | None = None,
    peppol_setup_required: bool = False,
) -> ChangeDatePreview:
    """Compute a complete, read-only preview of changing an issued invoice's date."""
    from myntos.domain.faktura import payments as faktura_payments

    _validate_issue_date(new_issue_date)
    original = await get_document(db, company=company, document_pk=document_pk)
    existing_credits = list(
        await db.scalars(_document_query().where(SalesDocument.credits_document_pk == original.id))
    )
    settlement = (
        await faktura_payments.settlement_of(db, company=company, document=original)
        if original.is_issued and not original.is_credit_note
        else None
    )
    refusal = _check_date_change_eligibility(
        original,
        existing_credits=existing_credits,
        settlement_written_off=settlement.written_off if settlement is not None else ZERO,
        settlement_reminder_charges=(
            settlement.reminder_charges if settlement is not None else ZERO
        ),
    )
    if refusal is not None:
        raise InvoiceDateChangeNotAllowedError(refusal)

    assert original.issue_date is not None  # noqa: S101 - guaranteed by eligibility check
    assert original.document_number is not None  # noqa: S101

    today_date = today or oslo_today()
    resolved_due_date = _shifted_due_date(
        original, new_issue_date=new_issue_date, explicit_due_date=new_due_date
    )
    resolved_delivery_date = (
        new_delivery_date if new_delivery_date is not None else original.delivery_date
    )

    blocking: list[compliance.Violation] = []
    warnings: list[compliance.Violation] = []

    if new_issue_date == original.issue_date:
        blocking.append(
            compliance.Violation(
                rule="Fakturadato",
                field="issue_date",
                message=(
                    f"ny fakturadato ({_fmt_date(new_issue_date)}) er den samme som dagens "
                    "fakturadato. Velg en annen dato for å flytte fakturaen"
                ),
                severity=compliance.Severity.BLOKKERENDE,
            )
        )

    # GBS 1 Kreditnota & bokføringsforskriften § 5-2-7: a credit note carries
    # its actual date of issue (today), never backdated to erase an earlier period.
    credit_note_date = today_date
    credit_same_period = (original.issue_date.year, original.issue_date.month) == (
        credit_note_date.year,
        credit_note_date.month,
    )
    if await _is_year_closed(db, company=company, year=credit_note_date.year):
        blocking.append(
            compliance.Violation(
                rule="Årsavslutning",
                field="credit_note_date",
                message=(
                    f"regnskapsåret {credit_note_date.year} er lukket. Åpne året under "
                    "Årsavslutning før du kan utstede kreditnota i dag"
                ),
                severity=compliance.Severity.BLOKKERENDE,
            )
        )
    elif await period_locks.is_period_locked(
        db, company=company, year=credit_note_date.year, month=credit_note_date.month
    ):
        blocking.append(
            compliance.Violation(
                rule="Periodelås",
                field="credit_note_date",
                message=(
                    f"inneværende periode ({credit_note_date.year:04d}-"
                    f"{credit_note_date.month:02d}) er låst. "
                    "Lås opp perioden under Periodelås før kreditnotaen kan bokføres"
                ),
                severity=compliance.Severity.BLOKKERENDE,
            )
        )
    period_note = _credit_note_period_warning(
        original_issue_date=original.issue_date, credit_note_date=credit_note_date
    )
    if period_note is not None:
        warnings.append(period_note)

    attachments = list(
        await db.scalars(
            select(InvoiceExtraAttachment)
            .where(
                InvoiceExtraAttachment.company_id == company.id,
                InvoiceExtraAttachment.sales_document_id == original.id,
            )
            .order_by(InvoiceExtraAttachment.id)
        )
    )

    prospective = _build_prospective_replacement(
        original,
        company=company,
        new_issue_date=new_issue_date,
        new_due_date=resolved_due_date,
        new_delivery_date=resolved_delivery_date,
        exchange_rate=original.exchange_rate,
        exchange_rate_date=original.exchange_rate_date,
    )
    for finding in compliance.check(
        prospective,
        today=new_issue_date,
        peppol_setup_required=peppol_setup_required,
        attachments=attachments,
        seller_bank_account_ocr_enabled=chosen_bank_account_ocr_enabled(prospective, company),
        seller_bank_account_kid_config=chosen_bank_account_kid_config(prospective, company),
    ):
        if finding.severity is compliance.Severity.BLOKKERENDE:
            blocking.append(finding)
        else:
            warnings.append(finding)

    prospective_tax = totals(prospective).tax_total
    repl_has_vat = bool(
        vatstatus.registered_on(company, resolved_delivery_date or new_issue_date)
        or prospective_tax > ZERO
    )
    for finding in await _date_book_violations(
        db,
        company=company,
        issue_date=new_issue_date,
        today_date=today_date,
        delivery_date=resolved_delivery_date,
        exclude_pk=original.id,
        has_vat_or_registered=repl_has_vat,
        has_vat_amount=prospective_tax > ZERO,
    ):
        if finding.severity is compliance.Severity.BLOKKERENDE:
            blocking.append(finding)
        else:
            warnings.append(finding)

    sent_channels = await _sent_channels(db, company=company, document_pk=original.id)
    was_sent = bool(sent_channels)
    if was_sent:
        channel_names = {
            "ehf": "EHF (Peppol)",
            "epost": "e-post",
            "lenke": "delingslenke",
        }
        via = ", ".join(channel_names.get(ch, ch) for ch in sent_channels)
        warnings.append(
            compliance.Violation(
                rule="Utsendelse til kunde",
                field="sent",
                message=(
                    f"faktura {original.document_number} er allerede sendt til kunden via {via}. "
                    "Når du endrer dato, opprettes både en kreditnota og en ny faktura med nytt "
                    "fakturanummer og ny KID. Husk å sende begge dokumentene til kunden"
                ),
                severity=compliance.Severity.ADVARSEL,
            )
        )

    pay_count = 0
    pay_amount = ZERO
    pay_nok = ZERO
    transfer_date: date | None = None
    if settlement is not None and (settlement.paid > ZERO or settlement.paid_nok > ZERO):
        pay_count = len(settlement.payments)
        pay_amount = settlement.paid
        pay_nok = settlement.paid_nok
        latest_paid = max(p.paid_on for p in settlement.payments)
        transfer_date = await _resolve_transfer_date(
            db,
            company=company,
            latest_paid_on=latest_paid,
            credit_note_date=credit_note_date,
            today_date=today_date,
        )
        if transfer_date is None:
            blocking.append(
                compliance.Violation(
                    rule="Periodelås",
                    field="payment_transfer_date",
                    message=(
                        "finner ingen åpen periode å overføre eksisterende innbetalinger i. "
                        "Lås opp perioden under Periodelås først"
                    ),
                    severity=compliance.Severity.BLOKKERENDE,
                )
            )

    next_credit_num, next_inv_num = await _preview_two_numbers(
        db, company=company, first_date=credit_note_date, second_date=new_issue_date
    )

    return ChangeDatePreview(
        original_document_number=original.document_number,
        original_issue_date=original.issue_date,
        new_issue_date=new_issue_date,
        new_due_date=resolved_due_date,
        new_delivery_date=resolved_delivery_date,
        credit_note_date=credit_note_date,
        credit_note_same_period=credit_same_period,
        previous_month_end_lawful_date=previous_month_end_if_lawful(today_date),
        next_credit_note_number=next_credit_num,
        next_invoice_number=next_inv_num,
        was_sent_to_customer=was_sent,
        sent_channels=sent_channels,
        payments_to_transfer_count=pay_count,
        payments_to_transfer_amount=pay_amount,
        payments_to_transfer_nok=pay_nok,
        payment_transfer_date=transfer_date,
        currency_code=original.currency_code,
        warnings=tuple(warnings),
        blocking=tuple(blocking),
    )


async def change_issue_date(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    new_issue_date: date,
    new_due_date: date | None = None,
    new_delivery_date: date | None = None,
    note: str | None = None,
    user_id: int | None = None,
    today: date | None = None,
    now: datetime | None = None,
    peppol_setup_required: bool = False,
) -> ChangeDateResult:
    """Atomically move an issued invoice to ``new_issue_date`` via compliant background postings.

    In one database transaction, preserving bokføringsloven immutability:
    1. Issues a full credit note reversing ``original``, dated today in accordance
       with bokføringsforskriften § 5-2-7 and GBS 1 (credit notes are not backdated).
    2. Creates and issues a replacement invoice copied from ``original`` with
       ``issue_date = new_issue_date`` (new document number, fresh KID, frozen EHF XML,
       archived PDF, and ``SALG`` voucher in the target period/year).
    3. If ``original`` had standing customer payments, posts a balanced 1500
       reallocation voucher transferring the settlement onto the replacement invoice
       while leaving 1920/1900 and bank reconciliation untouched.
    """
    from myntos.domain.faktura import payments as faktura_payments

    _validate_issue_date(new_issue_date)
    locked = await db.scalar(
        select(SalesDocument)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")

    original = await get_document(db, company=company, document_pk=document_pk)
    existing_credits = list(
        await db.scalars(_document_query().where(SalesDocument.credits_document_pk == original.id))
    )
    settlement = (
        await faktura_payments.settlement_of(db, company=company, document=original)
        if original.is_issued and not original.is_credit_note
        else None
    )
    refusal = _check_date_change_eligibility(
        original,
        existing_credits=existing_credits,
        settlement_written_off=settlement.written_off if settlement is not None else ZERO,
        settlement_reminder_charges=(
            settlement.reminder_charges if settlement is not None else ZERO
        ),
    )
    if refusal is not None:
        raise InvoiceDateChangeNotAllowedError(refusal)

    assert original.issue_date is not None  # noqa: S101
    assert original.document_number is not None  # noqa: S101

    if new_issue_date == original.issue_date:
        raise InvalidInvoiceDateError(
            f"ny fakturadato ({_fmt_date(new_issue_date)}) er den samme som dagens fakturadato"
        )

    today_date = today or oslo_today()
    issued_at = now or utc_now()
    resolved_due_date = _shifted_due_date(
        original, new_issue_date=new_issue_date, explicit_due_date=new_due_date
    )
    resolved_delivery_date = (
        new_delivery_date if new_delivery_date is not None else original.delivery_date
    )

    # Pre-validate locks and compliance BEFORE allocating any document number or
    # archiving any PDF in object storage so failures leave zero side effects.
    # GBS 1 Kreditnota & bokføringsforskriften § 5-2-7: credit note is dated today.
    credit_note_date = today_date
    credit_same_period = (original.issue_date.year, original.issue_date.month) == (
        credit_note_date.year,
        credit_note_date.month,
    )
    await ledger_service.ensure_financial_year(
        db, company, credit_note_date.year, on=credit_note_date
    )
    await ledger_service.ensure_financial_year(db, company, new_issue_date.year, on=new_issue_date)

    transfer_date: date | None = None
    has_payments = settlement is not None and (settlement.paid > ZERO or settlement.paid_nok > ZERO)
    if has_payments and settlement is not None:
        latest_paid = max(p.paid_on for p in settlement.payments)
        transfer_date = await _resolve_transfer_date(
            db,
            company=company,
            latest_paid_on=latest_paid,
            credit_note_date=credit_note_date,
            today_date=today_date,
        )
        if transfer_date is None:
            # Trigger the exact domain lock error for the current date.
            await ledger_service.ensure_financial_year(db, company, today_date.year, on=today_date)

    # Resolve foreign-currency exchange rate for the new issue date before writing.
    repl_exchange_rate = original.exchange_rate
    repl_exchange_rate_date = original.exchange_rate_date
    if original.currency_code != "NOK" and original.exchange_rate_date is not None:
        try:
            fetched = await norgesbank.rate_for(original.currency_code, on=new_issue_date)
        except norgesbank.RateUnavailableError:
            pass
        else:
            repl_exchange_rate = fetched.kroner_per_unit
            repl_exchange_rate_date = fetched.quoted_on

    orig_attachments = list(
        await db.scalars(
            select(InvoiceExtraAttachment)
            .where(
                InvoiceExtraAttachment.company_id == company.id,
                InvoiceExtraAttachment.sales_document_id == original.id,
            )
            .order_by(InvoiceExtraAttachment.id)
        )
    )

    prospective = _build_prospective_replacement(
        original,
        company=company,
        new_issue_date=new_issue_date,
        new_due_date=resolved_due_date,
        new_delivery_date=resolved_delivery_date,
        exchange_rate=repl_exchange_rate,
        exchange_rate_date=repl_exchange_rate_date,
    )
    pre_violations = compliance.check(
        prospective,
        today=new_issue_date,
        peppol_setup_required=peppol_setup_required,
        attachments=orig_attachments,
    )
    pre_blocking = compliance.blocking(pre_violations)
    if pre_blocking:
        raise InvoiceNotCompliantError(pre_blocking)

    # Load any extra attachment blobs before issuing the credit note so a missing
    # blob never leaves a half-finished date change.
    copied_blobs: list[tuple[InvoiceExtraAttachment, bytes]] = []
    for att in orig_attachments:
        try:
            blob = await storage.load(att.storage_key)
        except ObjectNotFoundError as exc:
            logger.exception("Missing invoice attachment blob %s during date change", att.id)
            raise InvalidInvoiceAttachmentError(
                f"vedlegget «{att.filename}» ble ikke funnet i lagringen; kan ikke kopieres til "
                "den nye fakturaen"
            ) from exc
        copied_blobs.append((att, blob))

    # Capture warnings & sent state before posting.
    warnings: list[compliance.Violation] = [
        v for v in pre_violations if v.severity is compliance.Severity.ADVARSEL
    ]
    period_note = _credit_note_period_warning(
        original_issue_date=original.issue_date, credit_note_date=credit_note_date
    )
    if period_note is not None:
        warnings.append(period_note)
    prospective_tax = totals(prospective).tax_total
    repl_has_vat = bool(
        vatstatus.registered_on(company, resolved_delivery_date or new_issue_date)
        or prospective_tax > ZERO
    )
    warnings += [
        v
        for v in await _date_book_violations(
            db,
            company=company,
            issue_date=new_issue_date,
            today_date=today_date,
            delivery_date=resolved_delivery_date,
            exclude_pk=original.id,
            has_vat_or_registered=repl_has_vat,
            has_vat_amount=prospective_tax > ZERO,
        )
        if v.severity is compliance.Severity.ADVARSEL
    ]
    sent_channels = await _sent_channels(db, company=company, document_pk=original.id)
    was_sent = bool(sent_channels)

    # Step 1: Full credit note reversing the original invoice.
    default_credit_note = (
        f"Invoice date changed on invoice {original.document_number} "
        f"(from {original.issue_date.isoformat()} to {new_issue_date.isoformat()})"
        if original.language == "en"
        else (
            f"Endring av fakturadato på faktura {original.document_number} "
            f"(fra {_fmt_date(original.issue_date)} til {_fmt_date(new_issue_date)})"
        )
    )
    credit_doc = await credit_note(
        db,
        storage,
        company=company,
        document_pk=original.id,
        note=_normalize_note(note) or default_credit_note,
        user_id=user_id,
        today=credit_note_date,
        now=issued_at,
        # Keep billed time entries and project outlays attached so they transfer
        # atomically onto the replacement invoice below and can never be billed twice.
        release_time_entries=False,
    )

    # Step 2: Create and issue the replacement invoice on new_issue_date.
    active_bank_account_pk = (
        original.bank_account_id
        if original.bank_account_id is not None
        and any(acc.id == original.bank_account_id for acc in company.bank_accounts)
        else None
    )
    copied_lines = [
        LineInput(
            description=line.description,
            quantity=line.quantity,
            unit_price=line.unit_price,
            tax_code=line.tax_code,
            unit_code=line.unit_code,
            discount_rate=line.discount_rate,
            income_account_number=line.income_account_number,
        )
        for line in original.lines
    ]
    replacement_draft = await create_draft(
        db,
        company=company,
        party_pk=original.party_id,
        buyer_name=None if original.party_id is not None else original.buyer_name,
        buyer_orgnr=None if original.party_id is not None else original.buyer_orgnr,
        buyer_address_line=None if original.party_id is not None else original.buyer_address_line,
        buyer_postal_code=None if original.party_id is not None else original.buyer_postal_code,
        buyer_city=None if original.party_id is not None else original.buyer_city,
        buyer_country=None if original.party_id is not None else original.buyer_country,
        buyer_is_business=original.buyer_is_business,
        issue_date=new_issue_date,
        delivery_date=resolved_delivery_date,
        delivery_place=original.delivery_place,
        due_date=resolved_due_date,
        buyer_reference=original.buyer_reference,
        order_reference=original.order_reference,
        sales_order_reference=original.sales_order_reference,
        project_reference=original.project_reference,
        project_id=original.project_id,
        dimension_value_ids=original.get_dimension_value_ids(),
        require_active_project=False,
        payment_reference=None if original.payment_reference_auto else original.payment_reference,
        payment_reference_auto=original.payment_reference_auto,
        bank_account_pk=active_bank_account_pk,
        note=original.note,
        reverse_charge=original.reverse_charge,
        document_discount_rate=original.document_discount_rate,
        document_discount_amount=original.document_discount_amount,
        language=original.language,
        pdf_style=getattr(original, "pdf_style", DEFAULT_PDF_STYLE) or DEFAULT_PDF_STYLE,
        currency_code=original.currency_code,
        exchange_rate=repl_exchange_rate if original.currency_code != "NOK" else None,
        exchange_rate_date=repl_exchange_rate_date if original.currency_code != "NOK" else None,
        lines=copied_lines,
        today=new_issue_date,
    )

    for att, blob in copied_blobs:
        new_key = await storage.save(
            content=blob,
            filename=att.filename,
            content_type=att.content_type,
        )
        db.add(
            InvoiceExtraAttachment(
                company_id=company.id,
                sales_document_id=replacement_draft.id,
                filename=att.filename,
                content_type=att.content_type,
                size_bytes=len(blob),
                storage_key=new_key,
                sha256=att.sha256,
                description=att.description,
                included_in_ehf=False,
                uploaded_by_user_id=user_id,
            )
        )
    if copied_blobs:
        await db.flush()

    replacement = await issue(
        db,
        storage,
        company=company,
        document_pk=replacement_draft.id,
        user_id=user_id,
        today=new_issue_date,
        now=issued_at,
        peppol_setup_required=peppol_setup_required,
    )

    from myntos.domain.timer.entries import reassign_entries_for_redated_invoice

    await reassign_entries_for_redated_invoice(
        db,
        company_id=company.id,
        from_document_id=original.id,
        to_document_id=replacement.id,
        invoiced_at=replacement.issued_at,
    )

    # Step 3: Transfer standing customer payments onto the replacement invoice.
    transfer_voucher: Transaction | None = None
    transferred_amount = ZERO
    transferred_nok = ZERO
    if has_payments and settlement is not None and transfer_date is not None:
        (
            transfer_voucher,
            transferred_amount,
            transferred_nok,
        ) = await faktura_payments.transfer_payments_between_invoices(
            db,
            company=company,
            original=original,
            replacement=replacement,
            settlement=settlement,
            transfer_date=transfer_date,
            user_id=user_id,
            now=issued_at,
        )

    await db.flush()
    return ChangeDateResult(
        original=original,
        credit_note=credit_doc,
        replacement=replacement,
        payment_transfer_voucher=transfer_voucher,
        transferred_payment_amount=transferred_amount,
        transferred_payment_nok=transferred_nok,
        credit_note_date=credit_note_date,
        credit_note_same_period=credit_same_period,
        was_sent_to_customer=was_sent,
        sent_channels=sent_channels,
        warnings=tuple(warnings),
    )


async def change_due_date(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    new_due_date: date,
) -> SalesDocument:
    """Update ``due_date`` (forfallsdato) on an issued, open sales invoice without crediting.

    Why this is permitted without issuing a credit note: Norwegian
    bokføringsforskriften § 5-1-1 requires immutable document number, issue
    date, parties, line items, VAT, and delivery date/place, and § 5-2-7
    requires a credit note to alter those. Updating the payment deadline
    (forfallsdato) on an unpaid or partially paid invoice (for example to grant
    a customer a payment extension or fix a mistyped due date) does not alter
    revenue, VAT period, or posted ledger vouchers, and leaves both the frozen
    EHF XML and the archived original PDF in the bilag archive untouched.
    """
    from myntos.domain.faktura import payments as faktura_payments

    if not 1900 <= new_due_date.year <= 9999:
        raise InvalidInvoiceDateError("forfallsdatoen må ha et firesifret årstall")

    locked = await db.scalar(
        select(SalesDocument)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")

    document = await get_document(db, company=company, document_pk=document_pk)
    if not document.is_issued:
        raise InvoiceDateChangeNotAllowedError("et utkast kan endres direkte i fakturaskjemaet")
    if document.is_credit_note:
        raise InvoiceDateChangeNotAllowedError("en kreditnota har ingen forfallsdato")

    summaries = await credit_summaries(db, [document.id])
    summary = summaries.get(document.id)
    credited_amount = summary.credited_amount if summary is not None else ZERO
    credited_nok = summary.credited_amount_nok if summary is not None else ZERO
    settled = await faktura_payments.settlements(
        db,
        company=company,
        documents=[document],
        credited_amounts={document.id: credited_amount},
        credited_nok_amounts={document.id: credited_nok},
    )
    settlement = settled.get(document.id)
    if settlement is None or settlement.state not in (
        faktura_payments.PaymentState.UBETALT,
        faktura_payments.PaymentState.DELVIS_BETALT,
    ):
        raise InvoiceDateChangeNotAllowedError(
            "forfallsdato kan bare endres på en ubetalt eller delvis betalt faktura"
        )

    if document.issue_date is not None and new_due_date < document.issue_date:
        raise InvalidInvoiceDateError(
            f"ny forfallsdato ({_fmt_date(new_due_date)}) kan ikke være før "
            f"fakturadato ({_fmt_date(document.issue_date)})"
        )

    if document.due_date == new_due_date:
        raise InvalidInvoiceDateError(
            f"ny forfallsdato ({_fmt_date(new_due_date)}) er den samme som dagens forfallsdato"
        )

    document.due_date = new_due_date
    await db.flush()
    return document
