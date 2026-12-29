"""Booking vouchers, incoming EHF/mail, composites, and invoice settlements from bank lines."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.core.formatting import format_kroner as _kroner
from myntos.db.session import release_db_before_io
from myntos.domain.bank import account_booking as bank_account_booking
from myntos.domain.bank.errors import (
    BankLineAlreadyMatchedError,
    BankMatchMismatchError,
)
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
from myntos.domain.ledger.errors import InvalidAmountError
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
    Transaction,
)
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.service import CompositePart, PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak import voucher_state
from myntos.domain.mottak.errors import (
    MailDocumentAlreadyBookedError,
    MailDocumentDismissedError,
    MailDocumentInSpamError,
    MailDocumentNotFoundError,
)
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol._incoming_attachments import (
    link_prepared_ehf_attachments,
    prepare_incoming_ehf_attachments,
)
from myntos.domain.peppol.errors import (
    IncomingInvoiceAlreadyBookedError,
    IncomingInvoiceDismissedError,
    IncomingInvoiceInvalidError,
    IncomingInvoiceNotFoundError,
)
from myntos.domain.peppol.models import IncomingDocumentType, IncomingStatus, PeppolIncomingDocument
from myntos.storage.base import DocumentStorage

from ._booking_guards import (
    _assert_no_duplicate_obligation_payment as _assert_no_duplicate_obligation_payment,
)
from ._booking_guards import (
    _lock_matching_psd2_instructions as _lock_matching_psd2_instructions,
)
from ._booking_guards import (
    _lock_matching_psd2_instructions_for_lines as _lock_matching_psd2_instructions_for_lines,
)
from ._booking_guards import (
    _mark_matching_psd2_instruction_settled as _mark_matching_psd2_instruction_settled,
)
from ._common import _MAX_PG_INT32, MATCH_CREATED, get_line
from .reconciliation import _link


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
    type_code: str | None = None,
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
    locked_psd2 = await _lock_matching_psd2_instructions(db, company=company, line=line)
    resolved = await bank_account_booking.resolve_bank_booking_target(
        db,
        company=company,
        direction=line.direction,
        type_code=type_code,
        account_number=account_number,
        tax_code=tax_code,
        occurred_on=line.booking_date,
    )
    entry_type = cashflow.get_type(resolved.type_code)
    if entry_type.direction is not line.direction:
        wanted = "en innbetaling" if line.direction is CashFlowDirection.INN else "en utbetaling"
        raise BankMatchMismatchError(
            f"«{entry_type.label}» går feil vei: banklinjen er {wanted}. Velg en type for "
            f"{'penger inn' if line.direction is CashFlowDirection.INN else 'penger ut'}"
        )
    payment_account_number = await _payment_account_for_line(db, line)
    await _assert_no_duplicate_obligation_payment(
        db,
        company=company,
        line=line,
        type_code=resolved.type_code,
        payment_account_number=payment_account_number,
    )
    transaction = await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code=resolved.type_code,
        occurred_on=line.booking_date,
        gross_amount=line.amount,
        description=description.replace("\x00", ""),
        tax_code=resolved.tax_code,
        payment_method=PaymentMethod.BANK,
        payment_account_number=payment_account_number,
        party_pk=party_pk,
        account_number=resolved.account_number,
        dimension_value_ids=dimension_value_ids,
        created_by_user_id=created_by_user_id,
    )
    await _link(db, line, transaction, kind=MATCH_CREATED, user_id=created_by_user_id)
    await _mark_matching_psd2_instruction_settled(
        db,
        company=company,
        line=line,
        transaction=transaction,
        locked_instructions=locked_psd2,
    )
    return line, transaction


async def create_entry_from_line_with_attachments(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    line_pk: int,
    type_code: str | None = None,
    description: str,
    tax_code: str | None,
    party_pk: int | None,
    files: Sequence[tuple[str | None, bytes]],
    account_number: str | None = None,
    dimension_value_ids: Sequence[int] = (),
    created_by_user_id: int | None,
) -> tuple[BankStatementLine, Transaction]:
    """Post a voucher from a bank line, archive 1-10 receipt files, and reconcile atomically.

    Validates and pre-uploads every file OUTSIDE ``FOR UPDATE`` locks so no DB
    lock spans R2 round trips, and rolls back strictly before deleting orphan
    blobs on failure.
    """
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

    # Read-only preflight before uploading blobs outside locks.
    pre_line = await get_line(db, company=company, line_pk=line_pk, for_update=False)
    if pre_line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    await release_db_before_io(db)

    prepared: list[bilag_service.PreparedAttachment] = []
    saved_keys: list[str] = []
    try:
        for display_name, sniffed, content in validated:
            att = await bilag_service.prepare_attachment(
                storage, content=content, filename=display_name, content_type=sniffed
            )
            prepared.append(att)
            saved_keys.append(att.storage_key)

        line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
        if line.is_matched:
            raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
        locked_psd2 = await _lock_matching_psd2_instructions(db, company=company, line=line)

        resolved = await bank_account_booking.resolve_bank_booking_target(
            db,
            company=company,
            direction=line.direction,
            type_code=type_code,
            account_number=account_number,
            tax_code=tax_code,
            occurred_on=line.booking_date,
        )
        entry_type = cashflow.get_type(resolved.type_code)
        if entry_type.direction is not line.direction:
            wanted = (
                "en innbetaling" if line.direction is CashFlowDirection.INN else "en utbetaling"
            )
            raise BankMatchMismatchError(
                f"«{entry_type.label}» går feil vei: banklinjen er {wanted}. Velg en type for "
                f"{'penger inn' if line.direction is CashFlowDirection.INN else 'penger ut'}"
            )

        payment_account_number = await _payment_account_for_line(db, line)
        await _assert_no_duplicate_obligation_payment(
            db,
            company=company,
            line=line,
            type_code=resolved.type_code,
            payment_account_number=payment_account_number,
        )
        transaction = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code=resolved.type_code,
            occurred_on=line.booking_date,
            gross_amount=line.amount,
            description=description,
            tax_code=resolved.tax_code,
            payment_method=PaymentMethod.BANK,
            payment_account_number=payment_account_number,
            party_pk=party_pk,
            account_number=resolved.account_number,
            dimension_value_ids=dimension_value_ids,
            created_by_user_id=created_by_user_id,
        )
        for pre_att in prepared:
            await bilag_service.link_prepared_attachment(
                db,
                company=company,
                transaction=transaction,
                prepared=pre_att,
                uploaded_by_user_id=created_by_user_id,
            )
        await _link(db, line, transaction, kind=MATCH_CREATED, user_id=created_by_user_id)
        await _mark_matching_psd2_instruction_settled(
            db,
            company=company,
            line=line,
            transaction=transaction,
            locked_instructions=locked_psd2,
        )
    except BaseException:
        await bilag_service.cleanup_orphan_blobs(db, storage, saved_keys)
        raise
    return line, transaction


def _check_bounded_amount(amount: Decimal, *, message: str = "beløpet er for stort") -> Decimal:
    if not amount.is_finite() or abs(amount.adjusted()) > 15:
        raise InvalidAmountError(message)
    return amount


async def _validate_composite_line_parts(
    db: AsyncSession,
    *,
    company: Company,
    line: BankStatementLine,
    parts: Sequence[tuple[CompositePart, CashFlowDirection | None]],
) -> list[CompositePart]:
    """Resolve direct account parts and validate signed total matches ``line`` to the exact øre."""
    net_signed = ZERO
    built_parts: list[CompositePart] = []
    for part, declared_direction in parts:
        raw_type = part.type_code.strip() or None
        resolved = await bank_account_booking.resolve_bank_booking_target(
            db,
            company=company,
            direction=declared_direction or line.direction,
            type_code=raw_type,
            account_number=part.account_number,
            tax_code=part.tax_code,
            occurred_on=line.booking_date,
        )
        entry_type = cashflow.get_type(resolved.type_code)
        if declared_direction is not None and declared_direction is not entry_type.direction:
            raise BankMatchMismatchError(
                f"retningen på linjen for «{entry_type.label}» stemmer ikke med kategorien "
                f"({entry_type.direction.value})"
            )
        gross = _check_bounded_amount(ledger_service._check_gross(part.gross_amount))
        net_signed += gross if entry_type.direction is CashFlowDirection.INN else -gross
        built_parts.append(
            CompositePart(
                type_code=resolved.type_code,
                gross_amount=part.gross_amount,
                tax_code=resolved.tax_code,
                account_number=resolved.account_number,
                description=part.description,
                dimension_value_ids=part.dimension_value_ids,
                party_pk=part.party_pk,
            )
        )

    expected_signed = line.amount if line.direction is CashFlowDirection.INN else -line.amount
    if net_signed != expected_signed:
        actual_dir = "inn" if net_signed >= ZERO else "ut"
        raise BankMatchMismatchError(
            f"nettobeløpet av linjene ({actual_dir} {_kroner(abs(net_signed))} kr) stemmer ikke "
            f"med banklinjen ({line.direction.value} {_kroner(line.amount)} kr). Summen må gå opp "
            "på øret"
        )
    return built_parts


async def book_incoming_ehf_from_line(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    line_pk: int,
    incoming_id: int,
    type_code: str | None = None,
    description: str | None = None,
    tax_code: str | None = None,
    party_pk: int | None = None,
    create_supplier: bool = True,
    account_number: str | None = None,
    dimension_value_ids: Sequence[int] = (),
    lines: Sequence[tuple[CompositePart, CashFlowDirection | None]] | None = None,
    vat_amount: Decimal | None = None,
    created_by_user_id: int | None = None,
    created_via_agent_key_id: int | None = None,
) -> tuple[BankStatementLine, PeppolIncomingDocument, Transaction]:
    """Book an unhandled EHF directly from a bank line, archive its PDF, and reconcile atomically.

    Locks both ``bank_statement_line`` and ``peppol_incoming_document`` inside
    ``company`` before judging line or document state so a sibling company's id
    always answers 404. Uses the bank line's authoritative booking date, amount,
    and direction so the ledger and bank statement match to the exact øre.
    """
    # Phase 1: read-only preflight + lock-free EHF PDF pre-upload.
    pre_line = await get_line(db, company=company, line_pk=line_pk, for_update=False)
    if incoming_id < 1 or incoming_id > _MAX_PG_INT32:
        raise IncomingInvoiceNotFoundError("finner ikke den innkommende e-fakturaen")
    pre_doc = await db.scalar(
        select(PeppolIncomingDocument).where(
            PeppolIncomingDocument.id == incoming_id,
            PeppolIncomingDocument.company_id == company.id,
        )
    )
    if pre_doc is None:
        raise IncomingInvoiceNotFoundError("finner ikke den innkommende e-fakturaen")
    if pre_line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    if pre_doc.status is IncomingStatus.BOKFORT and not await voucher_state.is_voucher_reversed(
        db, company_id=company.id, voucher_id=pre_doc.voucher_id
    ):
        raise IncomingInvoiceAlreadyBookedError("e-fakturaen er allerede bokført")
    if pre_doc.status is IncomingStatus.AVVIST:
        raise IncomingInvoiceDismissedError(
            "e-fakturaen er avvist. Åpne den på nytt før du bokfører den"
        )
    await release_db_before_io(db)
    prepared_ehf = await prepare_incoming_ehf_attachments(storage, document=pre_doc)
    saved_keys = [item.storage_key for item in prepared_ehf]

    try:
        # Phase 2: acquire FOR UPDATE locks and book + link purely in DB.
        line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
        locked_psd2 = await _lock_matching_psd2_instructions(db, company=company, line=line)
        document = await db.scalar(
            select(PeppolIncomingDocument)
            .where(
                PeppolIncomingDocument.id == incoming_id,
                PeppolIncomingDocument.company_id == company.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if document is None:
            raise IncomingInvoiceNotFoundError("finner ikke den innkommende e-fakturaen")
        if line.is_matched:
            raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
        if (
            document.status is IncomingStatus.BOKFORT
            and not await voucher_state.is_voucher_reversed(
                db, company_id=company.id, voucher_id=document.voucher_id
            )
        ):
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

        has_lines = lines is not None and len(lines) > 0
        if has_lines and vat_amount is not None:
            raise IncomingInvoiceInvalidError(
                "oppgi enten linjer (lines) eller eksplisitt mva-beløp (vat_amount), ikke begge"
            )
        if vat_amount is not None:
            _check_bounded_amount(vat_amount, message="mva-beløpet er for stort")

        kind = (
            "kreditnota" if document.document_type is IncomingDocumentType.KREDITNOTA else "faktura"
        )
        text = (
            (description or f"{document.seller_name}, {kind} {document.invoice_number}")
            .replace("\x00", "")
            .strip()[:255]
        )

        resolved_party_id = party_pk
        if resolved_party_id is None and create_supplier:
            resolved_party_id = await peppol_service._resolve_or_create_supplier(
                db, company=company, document=document
            )

        payment_account_number = await _payment_account_for_line(db, line)
        if has_lines:
            assert lines is not None  # noqa: S101 - guarded by has_lines
            built_parts = await _validate_composite_line_parts(
                db, company=company, line=line, parts=lines
            )
            voucher = await ledger_service.record_composite(
                db,
                company=company,
                occurred_on=line.booking_date,
                description=text,
                parts=built_parts,
                payment_method=PaymentMethod.BANK,
                payment_account_number=payment_account_number,
                party_pk=resolved_party_id,
                created_by_user_id=created_by_user_id,
            )
        else:
            if not (
                (type_code and type_code.strip()) or (account_number and account_number.strip())
            ):
                raise IncomingInvoiceInvalidError(
                    "oppgi kategori (type_code), kontonummer (account_number) eller linjer (lines)"
                )
            resolved = await bank_account_booking.resolve_bank_booking_target(
                db,
                company=company,
                direction=line.direction,
                type_code=type_code,
                account_number=account_number,
                tax_code=tax_code,
                occurred_on=line.booking_date,
                forbid_income=document.document_type is not IncomingDocumentType.KREDITNOTA,
            )
            entry_type = cashflow.get_type(resolved.type_code)
            if entry_type.direction is not line.direction:
                wanted = (
                    "en innbetaling" if line.direction is CashFlowDirection.INN else "en utbetaling"
                )
                raise BankMatchMismatchError(
                    f"«{entry_type.label}» går feil vei: banklinjen er {wanted}. Velg en type for "
                    f"{'penger inn' if line.direction is CashFlowDirection.INN else 'penger ut'}"
                )
            peppol_service.check_single_rate_ehf_booking(
                company=company,
                document=document,
                type_code=resolved.type_code,
                tax_code=resolved.tax_code,
                booking_date=line.booking_date,
                vat_amount=vat_amount,
            )
            voucher = await ledger_service.record_cash_flow(
                db,
                company=company,
                type_code=resolved.type_code,
                occurred_on=line.booking_date,
                gross_amount=line.amount,
                description=text,
                tax_code=resolved.tax_code,
                vat_amount=vat_amount,
                payment_method=PaymentMethod.BANK,
                payment_account_number=payment_account_number,
                party_pk=resolved_party_id,
                account_number=resolved.account_number,
                dimension_value_ids=dimension_value_ids,
                created_by_user_id=created_by_user_id,
            )
        if created_via_agent_key_id is not None:
            voucher.created_via_agent_key_id = created_via_agent_key_id

        await link_prepared_ehf_attachments(
            db,
            company=company,
            voucher=voucher,
            prepared=prepared_ehf,
            uploaded_by_user_id=created_by_user_id,
        )

        document.status = IncomingStatus.BOKFORT
        document.voucher_id = voucher.id
        document.booked_at = utc_now()
        await _link(db, line, voucher, kind=MATCH_CREATED, user_id=created_by_user_id)
        await _mark_matching_psd2_instruction_settled(
            db,
            company=company,
            line=line,
            transaction=voucher,
            locked_instructions=locked_psd2,
        )
        await db.flush()
    except BaseException:
        await bilag_service.cleanup_orphan_blobs(db, storage, saved_keys)
        raise
    return line, document, voucher


async def book_incoming_mail_from_line(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    line_pk: int,
    mail_id: int,
    type_code: str | None = None,
    description: str | None = None,
    tax_code: str | None = None,
    party_pk: int | None = None,
    account_number: str | None = None,
    dimension_value_ids: Sequence[int] = (),
    lines: Sequence[tuple[CompositePart, CashFlowDirection | None]] | None = None,
    vat_amount: Decimal | None = None,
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
    # Phase 1: read-only preflight + lock-free R2 load & pre-upload.
    pre_line = await get_line(db, company=company, line_pk=line_pk, for_update=False)
    if mail_id < 1 or mail_id > _MAX_PG_INT32:
        raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
    pre_doc = await db.scalar(
        select(IncomingMailDocument).where(
            IncomingMailDocument.id == mail_id,
            IncomingMailDocument.company_id == company.id,
        )
    )
    if pre_doc is None:
        raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
    if pre_line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    if pre_doc.status is MailDocumentStatus.BOKFORT and not await voucher_state.is_voucher_reversed(
        db, company_id=company.id, voucher_id=pre_doc.voucher_id
    ):
        raise MailDocumentAlreadyBookedError("e-postfakturaen er allerede bokført")
    if pre_doc.status is MailDocumentStatus.SPAM:
        raise MailDocumentInSpamError(
            "e-posten ligger i søppelpost. Flytt den til Innboks før du bokfører den"
        )
    if pre_doc.status is MailDocumentStatus.AVVIST:
        raise MailDocumentDismissedError(
            "e-postfakturaen er avvist. Åpne den på nytt før du bokfører den"
        )
    pre_storage_key = pre_doc.storage_key
    pre_filename = pre_doc.filename
    await release_db_before_io(db)

    raw_bytes = await storage.load(pre_storage_key)
    prepared_att = await bilag_service.prepare_attachment(
        storage, content=raw_bytes, filename=pre_filename
    )
    saved_keys = [prepared_att.storage_key]

    try:
        # Phase 2: lock rows, re-verify status, post voucher, and link purely in DB.
        line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
        locked_psd2 = await _lock_matching_psd2_instructions(db, company=company, line=line)
        doc = await db.scalar(
            select(IncomingMailDocument)
            .where(
                IncomingMailDocument.id == mail_id,
                IncomingMailDocument.company_id == company.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if doc is None:
            raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
        if line.is_matched:
            raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
        if doc.status is MailDocumentStatus.BOKFORT and not await voucher_state.is_voucher_reversed(
            db, company_id=company.id, voucher_id=doc.voucher_id
        ):
            raise MailDocumentAlreadyBookedError("e-postfakturaen er allerede bokført")
        if doc.status is MailDocumentStatus.SPAM:
            raise MailDocumentInSpamError(
                "e-posten ligger i søppelpost. Flytt den til Innboks før du bokfører den"
            )
        if doc.status is MailDocumentStatus.AVVIST:
            raise MailDocumentDismissedError(
                "e-postfakturaen er avvist. Åpne den på nytt før du bokfører den"
            )

        has_lines = lines is not None and len(lines) > 0
        if has_lines and vat_amount is not None:
            raise BankMatchMismatchError(
                "oppgi enten linjer (lines) eller eksplisitt mva-beløp (vat_amount), ikke begge"
            )
        if vat_amount is not None:
            _check_bounded_amount(vat_amount, message="mva-beløpet er for stort")

        fallback_text = doc.subject or doc.filename or doc.sender_email
        text = (description or fallback_text).replace("\x00", "").strip()[:255]
        payment_account_number = await _payment_account_for_line(db, line)
        if has_lines:
            assert lines is not None  # noqa: S101 - guarded by has_lines
            built_parts = await _validate_composite_line_parts(
                db, company=company, line=line, parts=lines
            )
            voucher = await ledger_service.record_composite(
                db,
                company=company,
                occurred_on=line.booking_date,
                description=text,
                parts=built_parts,
                payment_method=PaymentMethod.BANK,
                payment_account_number=payment_account_number,
                party_pk=party_pk,
                created_by_user_id=created_by_user_id,
            )
        else:
            if not (
                (type_code and type_code.strip()) or (account_number and account_number.strip())
            ):
                raise BankMatchMismatchError(
                    "oppgi kategori (type_code), kontonummer (account_number) eller linjer (lines)"
                )
            resolved = await bank_account_booking.resolve_bank_booking_target(
                db,
                company=company,
                direction=line.direction,
                type_code=type_code,
                account_number=account_number,
                tax_code=tax_code,
                occurred_on=line.booking_date,
            )
            entry_type = cashflow.get_type(resolved.type_code)
            if entry_type.direction is not line.direction:
                wanted = (
                    "en innbetaling" if line.direction is CashFlowDirection.INN else "en utbetaling"
                )
                raise BankMatchMismatchError(
                    f"«{entry_type.label}» går feil vei: banklinjen er {wanted}. Velg en type for "
                    f"{'penger inn' if line.direction is CashFlowDirection.INN else 'penger ut'}"
                )
            voucher = await ledger_service.record_cash_flow(
                db,
                company=company,
                type_code=resolved.type_code,
                occurred_on=line.booking_date,
                gross_amount=line.amount,
                description=text,
                tax_code=resolved.tax_code,
                vat_amount=vat_amount,
                payment_method=PaymentMethod.BANK,
                payment_account_number=payment_account_number,
                party_pk=party_pk,
                account_number=resolved.account_number,
                dimension_value_ids=dimension_value_ids,
                created_by_user_id=created_by_user_id,
            )
        if created_via_agent_key_id is not None:
            voucher.created_via_agent_key_id = created_via_agent_key_id

        await bilag_service.link_prepared_attachment(
            db,
            company=company,
            transaction=voucher,
            prepared=prepared_att,
            uploaded_by_user_id=created_by_user_id,
        )

        doc.status = MailDocumentStatus.BOKFORT
        doc.voucher_id = voucher.id
        doc.booked_at = utc_now()
        await _link(db, line, voucher, kind=MATCH_CREATED, user_id=created_by_user_id)
        await _mark_matching_psd2_instruction_settled(
            db,
            company=company,
            line=line,
            transaction=voucher,
            locked_instructions=locked_psd2,
        )
        await db.flush()
    except BaseException:
        await bilag_service.cleanup_orphan_blobs(db, storage, saved_keys)
        raise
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
    locked_psd2 = await _lock_matching_psd2_instructions(db, company=company, line=line)

    built_parts = await _validate_composite_line_parts(db, company=company, line=line, parts=parts)
    payment_account_number = await _payment_account_for_line(db, line)

    transaction = await ledger_service.record_composite(
        db,
        company=company,
        occurred_on=line.booking_date,
        description=description.replace("\x00", ""),
        parts=built_parts,
        payment_method=PaymentMethod.BANK,
        payment_account_number=payment_account_number,
        party_pk=party_pk,
        created_by_user_id=created_by_user_id,
    )
    await _link(db, line, transaction, kind=MATCH_CREATED, user_id=created_by_user_id)
    await _mark_matching_psd2_instruction_settled(
        db,
        company=company,
        line=line,
        transaction=transaction,
        locked_instructions=locked_psd2,
    )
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
    payment_account_number = await _payment_account_for_line(db, line)
    if payment_account_number is None:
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

    from myntos.domain.bank import multi_match

    line, transaction = await multi_match._settle_customer_invoices(
        db,
        company=company,
        line=line,
        allocations=(
            multi_match.CustomerInvoiceAllocation(document_id=document_pk, amount=line.amount),
        ),
        description=f"Innbetaling faktura {document.document_number}, {document.buyer_name}",
        created_by_user_id=created_by_user_id,
        today=None,
    )
    return line, document, transaction


async def settle_supplier_invoice_from_line(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    supplier_invoice_pk: int,
    created_by_user_id: int | None,
    _prelocked_psd2: Sequence[BankPaymentInstruction] | None = None,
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
    locked_psd2 = (
        list(_prelocked_psd2)
        if _prelocked_psd2 is not None
        else await _lock_matching_psd2_instructions(
            db, company=company, line=line, supplier_invoice_id=supplier_invoice_pk
        )
    )
    payment_account_number = await _payment_account_for_line(db, line)
    invoice, transaction, _ = await leverandor_service.register_payment(
        db,
        company=company,
        supplier_invoice_id=supplier_invoice_pk,
        paid_on=line.booking_date,
        amount=line.amount,
        payment_method=PaymentMethod.BANK,
        payment_account_number=payment_account_number,
        created_by_user_id=created_by_user_id,
    )
    await _link(db, line, transaction, kind=MATCH_CREATED, user_id=created_by_user_id)
    await _mark_matching_psd2_instruction_settled(
        db,
        company=company,
        line=line,
        transaction=transaction,
        supplier_invoice_id=supplier_invoice_pk,
        locked_instructions=locked_psd2,
    )
    return line, invoice, transaction
