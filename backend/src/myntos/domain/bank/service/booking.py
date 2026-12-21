"""Booking vouchers, incoming EHF/mail, composites, and invoice settlements from bank lines."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.bank.errors import BankLineAlreadyMatchedError, BankMatchMismatchError
from myntos.domain.bank.models import BankStatementLine
from myntos.domain.bank.payment_models import BankPaymentInstruction
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import UnsupportedDocumentError
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.service import get_document
from myntos.domain.ledger import cashflow
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import BANK_ACCOUNT
from myntos.domain.ledger.models import Company, CompanyBankAccount, Transaction
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.service import CompositePart, PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.errors import (
    MailDocumentAlreadyBookedError,
    MailDocumentDismissedError,
    MailDocumentInSpamError,
    MailDocumentNotFoundError,
)
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.errors import (
    IncomingInvoiceAlreadyBookedError,
    IncomingInvoiceDismissedError,
    IncomingInvoiceNotFoundError,
)
from myntos.domain.peppol.models import IncomingDocumentType, IncomingStatus, PeppolIncomingDocument
from myntos.storage.base import DocumentStorage

from ._common import MATCH_CREATED, get_line, logger
from .reconciliation import _link
from .suggestions import normalize_end_to_end_id


async def _payment_account_for_line(db: AsyncSession, line: BankStatementLine) -> str | None:
    """Resolve the mapped GL account for ``line``'s bank account, or ``None`` for default 1920."""
    if line.bank_account_id is None:
        return None
    bank_acct = await db.scalar(
        select(CompanyBankAccount).where(
            CompanyBankAccount.id == line.bank_account_id,
            CompanyBankAccount.company_id == line.company_id,
        )
    )
    if bank_acct is None:
        return None
    effective = bank_acct.effective_ledger_account
    return None if effective == BANK_ACCOUNT else effective


async def create_entry_from_line(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    type_code: str,
    description: str,
    tax_code: str | None,
    party_pk: int | None,
    account_number: str | None = None,
    dimension_value_ids: Sequence[int] = (),
    created_by_user_id: int | None,
) -> tuple[BankStatementLine, Transaction]:
    """Post a voucher for an unexplained bank line, and link the two.

    Through :func:`myntos.domain.ledger.service.record_cash_flow`, the same
    function the register's own form uses, so the type catalogue decides the
    account and the VAT treatment exactly as it does there. A second posting
    path for bank lines would be a second place for the VAT rules to drift.

    What the bank states is not the person's to change: the amount, the date
    and the direction come from the line. The type has to agree with the
    direction, because a money-in category on a payment out would post the
    double entry backwards.
    """
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    entry_type = cashflow.get_type(type_code)
    if entry_type.direction is not line.direction:
        wanted = "en innbetaling" if line.direction is CashFlowDirection.INN else "en utbetaling"
        raise BankMatchMismatchError(
            f"«{entry_type.label}» går feil vei: banklinjen er {wanted}. Velg en type for "
            f"{'penger inn' if line.direction is CashFlowDirection.INN else 'penger ut'}"
        )
    payment_account_number = await _payment_account_for_line(db, line)
    transaction = await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code=type_code,
        occurred_on=line.booking_date,
        gross_amount=line.amount,
        description=description,
        tax_code=tax_code,
        payment_method=PaymentMethod.BANK,
        payment_account_number=payment_account_number,
        party_pk=party_pk,
        account_number=account_number,
        dimension_value_ids=dimension_value_ids,
        created_by_user_id=created_by_user_id,
    )
    await _link(db, line, transaction, kind=MATCH_CREATED, user_id=created_by_user_id)
    return line, transaction


async def create_entry_from_line_with_attachments(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    line_pk: int,
    type_code: str,
    description: str,
    tax_code: str | None,
    party_pk: int | None,
    files: Sequence[tuple[str | None, bytes]],
    account_number: str | None = None,
    dimension_value_ids: Sequence[int] = (),
    created_by_user_id: int | None,
) -> tuple[BankStatementLine, Transaction]:
    """Post a voucher from a bank line, archive 1-10 receipt files, and reconcile atomically.

    Every uploaded file is validated via :func:`bilag_service.validate_document`
    BEFORE posting the voucher, so an empty, oversized, or unsupported file
    never posts an undocumented voucher.
    """
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    if not files:
        raise UnsupportedDocumentError("velg minst ett vedlegg for å føre bilag med vedlegg")
    if len(files) > mottak_service.MAX_DIRECT_UPLOAD_FILES:
        raise UnsupportedDocumentError(
            f"du kan legge ved høyst {mottak_service.MAX_DIRECT_UPLOAD_FILES} filer samtidig"
        )

    validated: list[tuple[str, str, bytes]] = []
    for raw_name, content in files:
        sniffed = bilag_service.validate_document(content)
        display_name = bilag_service.sanitise_filename(
            (raw_name or "").strip(), content_type=sniffed
        )
        validated.append((display_name, sniffed, content))

    entry_type = cashflow.get_type(type_code)
    if entry_type.direction is not line.direction:
        wanted = "en innbetaling" if line.direction is CashFlowDirection.INN else "en utbetaling"
        raise BankMatchMismatchError(
            f"«{entry_type.label}» går feil vei: banklinjen er {wanted}. Velg en type for "
            f"{'penger inn' if line.direction is CashFlowDirection.INN else 'penger ut'}"
        )

    payment_account_number = await _payment_account_for_line(db, line)
    transaction = await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code=type_code,
        occurred_on=line.booking_date,
        gross_amount=line.amount,
        description=description,
        tax_code=tax_code,
        payment_method=PaymentMethod.BANK,
        payment_account_number=payment_account_number,
        party_pk=party_pk,
        account_number=account_number,
        dimension_value_ids=dimension_value_ids,
        created_by_user_id=created_by_user_id,
    )
    saved_keys: list[str] = []
    try:
        for display_name, sniffed, content in validated:
            attachment = await bilag_service.attach_document(
                db,
                storage,
                company=company,
                transaction=transaction,
                content=content,
                filename=display_name,
                uploaded_by_user_id=created_by_user_id,
                content_type=sniffed,
            )
            saved_keys.append(attachment.storage_key)
        await _link(db, line, transaction, kind=MATCH_CREATED, user_id=created_by_user_id)
    except Exception:
        for key in saved_keys:
            try:
                await storage.delete(key)
            except Exception:
                logger.warning("Could not clean up orphaned attachment blob %s", key, exc_info=True)
        raise
    return line, transaction


async def book_incoming_ehf_from_line(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    line_pk: int,
    incoming_id: int,
    type_code: str,
    description: str | None = None,
    tax_code: str | None = None,
    party_pk: int | None = None,
    create_supplier: bool = True,
    account_number: str | None = None,
    dimension_value_ids: Sequence[int] = (),
    created_by_user_id: int | None = None,
    created_via_agent_key_id: int | None = None,
) -> tuple[BankStatementLine, PeppolIncomingDocument, Transaction]:
    """Book an unhandled EHF directly from a bank line, archive its PDF, and reconcile atomically.

    Locks both ``bank_statement_line`` and ``peppol_incoming_document`` inside
    ``company`` before judging line or document state so a sibling company's id
    always answers 404. Uses the bank line's authoritative booking date, amount,
    and direction so the ledger and bank statement match to the exact øre.
    """
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    document = await db.scalar(
        select(PeppolIncomingDocument)
        .where(
            PeppolIncomingDocument.id == incoming_id,
            PeppolIncomingDocument.company_id == company.id,
        )
        .with_for_update()
    )
    if document is None:
        raise IncomingInvoiceNotFoundError("finner ikke den innkommende e-fakturaen")
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    if document.status is IncomingStatus.BOKFORT:
        raise IncomingInvoiceAlreadyBookedError("e-fakturaen er allerede bokført")
    if document.status is IncomingStatus.AVVIST:
        raise IncomingInvoiceDismissedError(
            "e-fakturaen er avvist. Åpne den på nytt før du bokfører den"
        )

    expected_direction = (
        CashFlowDirection.INN
        if document.document_type is IncomingDocumentType.KREDITNOTA
        else CashFlowDirection.UT
    )
    if line.direction is not expected_direction:
        if document.document_type is IncomingDocumentType.KREDITNOTA:
            raise BankMatchMismatchError(
                "banklinjen er en utbetaling, mens en innkommende kreditnota gir penger inn"
            )
        raise BankMatchMismatchError(
            "banklinjen er en innbetaling, mens en innkommende leverandørfaktura gir penger ut"
        )

    entry_type = cashflow.get_type(type_code)
    if entry_type.direction is not line.direction:
        wanted = "en innbetaling" if line.direction is CashFlowDirection.INN else "en utbetaling"
        raise BankMatchMismatchError(
            f"«{entry_type.label}» går feil vei: banklinjen er {wanted}. Velg en type for "
            f"{'penger inn' if line.direction is CashFlowDirection.INN else 'penger ut'}"
        )

    kind = "kreditnota" if document.document_type is IncomingDocumentType.KREDITNOTA else "faktura"
    text = (description or f"{document.seller_name}, {kind} {document.invoice_number}").strip()[
        :255
    ]

    resolved_party_id = party_pk
    if resolved_party_id is None and create_supplier:
        resolved_party_id = await peppol_service._resolve_or_create_supplier(
            db, company=company, document=document
        )

    payment_account_number = await _payment_account_for_line(db, line)
    voucher = await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code=type_code,
        occurred_on=line.booking_date,
        gross_amount=line.amount,
        description=text,
        tax_code=tax_code,
        payment_method=PaymentMethod.BANK,
        payment_account_number=payment_account_number,
        party_pk=resolved_party_id,
        account_number=account_number,
        dimension_value_ids=dimension_value_ids,
        created_by_user_id=created_by_user_id,
    )
    if created_via_agent_key_id is not None:
        voucher.created_via_agent_key_id = created_via_agent_key_id

    await peppol_service.attach_incoming_ehf_documents(
        db,
        storage,
        company=company,
        voucher=voucher,
        document=document,
        uploaded_by_user_id=created_by_user_id,
    )

    document.status = IncomingStatus.BOKFORT
    document.voucher_id = voucher.id
    document.booked_at = utc_now()
    await _link(db, line, voucher, kind=MATCH_CREATED, user_id=created_by_user_id)
    await db.flush()
    return line, document, voucher


async def book_incoming_mail_from_line(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    line_pk: int,
    mail_id: int,
    type_code: str,
    description: str | None = None,
    tax_code: str | None = None,
    party_pk: int | None = None,
    account_number: str | None = None,
    dimension_value_ids: Sequence[int] = (),
    created_by_user_id: int | None = None,
    created_via_agent_key_id: int | None = None,
) -> tuple[BankStatementLine, IncomingMailDocument, Transaction]:
    """Book an unhandled Mottatt e-mail/upload directly from a bank line and reconcile atomically.

    Locks both ``bank_statement_line`` and ``incoming_mail_document`` inside
    ``company`` before checking line or document state so a sibling company's
    id always answers 404. Copies the original receipt into the append-only
    bilag archive, marks the Mottatt row ``bokfort``, and links the bank line
    in one transaction.
    """
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    doc = await db.scalar(
        select(IncomingMailDocument)
        .where(
            IncomingMailDocument.id == mail_id,
            IncomingMailDocument.company_id == company.id,
        )
        .with_for_update()
    )
    if doc is None:
        raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    if doc.status is MailDocumentStatus.BOKFORT:
        raise MailDocumentAlreadyBookedError("e-postfakturaen er allerede bokført")
    if doc.status is MailDocumentStatus.SPAM:
        raise MailDocumentInSpamError(
            "e-posten ligger i søppelpost. Flytt den til Innboks før du bokfører den"
        )
    if doc.status is MailDocumentStatus.AVVIST:
        raise MailDocumentDismissedError(
            "e-postfakturaen er avvist. Åpne den på nytt før du bokfører den"
        )

    entry_type = cashflow.get_type(type_code)
    if entry_type.direction is not line.direction:
        wanted = "en innbetaling" if line.direction is CashFlowDirection.INN else "en utbetaling"
        raise BankMatchMismatchError(
            f"«{entry_type.label}» går feil vei: banklinjen er {wanted}. Velg en type for "
            f"{'penger inn' if line.direction is CashFlowDirection.INN else 'penger ut'}"
        )

    fallback_text = doc.subject or doc.filename or doc.sender_email
    text = (description or fallback_text).strip()[:255]
    payment_account_number = await _payment_account_for_line(db, line)
    voucher = await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code=type_code,
        occurred_on=line.booking_date,
        gross_amount=line.amount,
        description=text,
        tax_code=tax_code,
        payment_method=PaymentMethod.BANK,
        payment_account_number=payment_account_number,
        party_pk=party_pk,
        account_number=account_number,
        dimension_value_ids=dimension_value_ids,
        created_by_user_id=created_by_user_id,
    )
    if created_via_agent_key_id is not None:
        voucher.created_via_agent_key_id = created_via_agent_key_id

    raw_bytes = await storage.load(doc.storage_key)
    await bilag_service.attach_document(
        db,
        storage,
        company=company,
        transaction=voucher,
        content=raw_bytes,
        filename=doc.filename,
        uploaded_by_user_id=created_by_user_id,
    )

    doc.status = MailDocumentStatus.BOKFORT
    doc.voucher_id = voucher.id
    doc.booked_at = utc_now()
    await _link(db, line, voucher, kind=MATCH_CREATED, user_id=created_by_user_id)
    await db.flush()
    return line, doc, voucher


async def create_composite_from_line(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    description: str,
    parts: Sequence[tuple[CompositePart, CashFlowDirection | None]],
    party_pk: int | None,
    created_by_user_id: int | None,
) -> tuple[BankStatementLine, Transaction]:
    """Split a bank statement line straight into a composite voucher and reconcile it.

    Covers farm settlements (Tine, Fatland, Felleskjøpet) and payment-service
    payouts (Vipps, Stripe) where several sales, fees, levies, or set-offs net
    into one bank movement. Validates that the net signed cash effect of the
    lines equals the bank line's signed amount to the exact øre, posts through
    :func:`myntos.domain.ledger.service.record_composite` dated on
    ``line.booking_date``, and links the bank line atomically as ``opprettet``.
    """
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")

    net_signed = ZERO
    built_parts: list[CompositePart] = []
    for part, declared_direction in parts:
        entry_type = cashflow.get_type(part.type_code)
        if declared_direction is not None and declared_direction is not entry_type.direction:
            raise BankMatchMismatchError(
                f"retningen på linjen for «{entry_type.label}» stemmer ikke med kategorien "
                f"({entry_type.direction.value})"
            )
        gross = ledger_service._check_gross(part.gross_amount)
        net_signed += gross if entry_type.direction is CashFlowDirection.INN else -gross
        built_parts.append(part)

    expected_signed = line.amount if line.direction is CashFlowDirection.INN else -line.amount
    if net_signed != expected_signed:
        actual_dir = "inn" if net_signed >= ZERO else "ut"
        raise BankMatchMismatchError(
            f"nettobeløpet av linjene ({actual_dir} {_kroner(abs(net_signed))} kr) stemmer ikke "
            f"med banklinjen ({line.direction.value} {_kroner(line.amount)} kr). Summen må gå opp "
            "på øret"
        )

    transaction = await ledger_service.record_composite(
        db,
        company=company,
        occurred_on=line.booking_date,
        description=description,
        parts=built_parts,
        payment_method=PaymentMethod.BANK,
        party_pk=party_pk,
        created_by_user_id=created_by_user_id,
    )
    await _link(db, line, transaction, kind=MATCH_CREATED, user_id=created_by_user_id)
    return line, transaction


async def settle_invoice_from_line(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    document_pk: int,
    created_by_user_id: int | None,
) -> tuple[BankStatementLine, SalesDocument, Transaction]:
    """Register a customer's payment of an invoice from the bank line that shows it.

    Through :func:`myntos.domain.faktura.payments.register_payment`, the same
    function the invoice's own «Registrer innbetaling» uses, so the same
    refusals hold: an invoice not issued, credited or already paid, and more
    than is left on it. The line gives the date and the amount, as it does for
    :func:`create_entry_from_line`: what the bank states is not the person's
    to change. The person gives only which invoice. The line's KID usually says
    that already (:func:`invoices_by_kid`), but a customer who left the KID out
    still paid, so any incoming line may pay any open invoice.

    The line is linked to the voucher as ``opprettet``, as a voucher posted
    from it always is.
    """
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    # Both ids are looked up before either is judged, so another company's
    # invoice is "not found" whatever state this company's line is in, rather
    # than refused as a mismatch that says nothing about whose invoice it was.
    document = await get_document(db, company=company, document_pk=document_pk)
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    if line.direction is not CashFlowDirection.INN:
        raise BankMatchMismatchError(
            "banklinjen er en utbetaling, og en kunde som betaler en faktura, gir penger inn"
        )
    if document.currency_code != "NOK":
        raise BankMatchMismatchError(
            f"faktura {document.document_number} er utstedt i {document.currency_code}. "
            "Registrer innbetalingen direkte på fakturaen slik at både NOK-beløp og oppgjort "
            "valutabeløp blir ført med riktig agio/disagio"
        )
    document, transaction = await faktura_payments.register_payment(
        db,
        company=company,
        document_pk=document_pk,
        paid_on=line.booking_date,
        amount=line.amount,
        payment_method=PaymentMethod.BANK,
        created_by_user_id=created_by_user_id,
    )
    await _link(db, line, transaction, kind=MATCH_CREATED, user_id=created_by_user_id)
    return line, document, transaction


async def settle_supplier_invoice_from_line(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    supplier_invoice_pk: int,
    created_by_user_id: int | None,
) -> tuple[BankStatementLine, SupplierInvoice, Transaction]:
    """Register a bank line as payment of an open supplier invoice or refund of a credit note."""
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    # Look up both ids inside company before checking state or direction, so a
    # sibling company's id always answers 404.
    invoice = await leverandor_service.get_supplier_invoice(
        db, company=company, supplier_invoice_id=supplier_invoice_pk
    )
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    expected_direction = CashFlowDirection.INN if invoice.is_credit_note else CashFlowDirection.UT
    if line.direction is not expected_direction:
        if invoice.is_credit_note:
            raise BankMatchMismatchError(
                "banklinjen er en utbetaling, mens en tilbakebetaling av leverandørkreditnota "
                "gir penger inn"
            )
        raise BankMatchMismatchError(
            "banklinjen er en innbetaling, og betaling av en leverandørfaktura gir penger ut"
        )
    if invoice.currency != "NOK":
        raise BankMatchMismatchError(
            f"leverandørfaktura {invoice.invoice_number} er i {invoice.currency}. "
            "Registrer betalingen direkte på leverandørfakturaen slik at både NOK-beløp og "
            "oppgjort valutabeløp blir ført med riktig agio/disagio"
        )
    invoice, transaction, _ = await leverandor_service.register_payment(
        db,
        company=company,
        supplier_invoice_id=supplier_invoice_pk,
        paid_on=line.booking_date,
        amount=line.amount,
        payment_method=PaymentMethod.BANK,
        created_by_user_id=created_by_user_id,
    )
    await _link(db, line, transaction, kind=MATCH_CREATED, user_id=created_by_user_id)
    if line.direction is CashFlowDirection.UT:
        e2e = normalize_end_to_end_id(line.end_to_end_id)
        if e2e is not None:
            instr = await db.scalar(
                select(BankPaymentInstruction)
                .where(
                    BankPaymentInstruction.company_id == company.id,
                    func.upper(func.trim(BankPaymentInstruction.end_to_end_id)) == e2e,
                    BankPaymentInstruction.settled_transaction_pk.is_(None),
                )
                .order_by(BankPaymentInstruction.id.desc())
                .limit(1)
            )
            if instr is not None:
                instr.settled_transaction_pk = transaction.id
                instr.updated_at = utc_now()
                await db.flush()
    return line, invoice, transaction
