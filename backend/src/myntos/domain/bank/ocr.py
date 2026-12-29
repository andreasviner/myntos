"""Nets OCR Giro and ISO 20022 camt.054 incoming KID payment parser and batch settlement.

Supports both Norwegian bank incoming-payment formats:

1. **Nets OCR Giro** (80-character fixed-width records: ``NY000010`` start
   transmission, ``NY090020`` start oppdrag, ``NY09xx30`` amount post 1 with
   DDMMYY settlement date, 17-digit øre amount, and 25-char KID, ``NY09xx31``
   amount post 2 with optional debit account, ``NY090088`` end oppdrag, and
   ``NY000089`` / ``NY090089`` end transmission with strict count/sum checks).
2. **ISO 20022 ``camt.054``** (``BkToCstmrDbtCdtNtfctn``), parsed with the same
   DTD-refusing expat parser as :mod:`myntos.domain.bank.camt` and supporting
   both single-entry notifications and Norwegian batch-credit notifications
   carrying multiple ``TxDtls`` inside one ``Ntry``.

Every imported file is archived byte-for-byte in :mod:`myntos.storage` and
deduplicated per company by SHA-256 (:class:`~myntos.domain.bank.payment_models.OcrImportFile`).
Matched KID payments can be previewed and then settled atomically in one click
via :func:`~myntos.domain.faktura.payments.register_payment` (posting
``innbetaling_faktura`` vouchers on 1920/1500 while enforcing period locks and
company isolation).
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.db.session import release_db_before_io
from myntos.domain.bank import camt
from myntos.domain.bank._ocr_parsers import (
    ParsedOcrPayment as ParsedOcrPayment,
)
from myntos.domain.bank._ocr_parsers import (
    parse_ocr_file as parse_ocr_file,
)
from myntos.domain.bank.errors import (
    BankStatementConflictError,
    InvalidOcrFileError,
    OcrAlreadySettledError,
    OcrImportNotFoundError,
)
from myntos.domain.bank.payment_models import (
    OcrFileFormat,
    OcrImportFile,
    OcrImportStatus,
)
from myntos.domain.bank.service._common import _MAX_PG_INT32
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import DocumentTooLargeError
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.bilag.service import sanitise_filename
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.models import DocumentType, SalesDocument
from myntos.domain.ledger import period_locks
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.ledger.service import PaymentMethod
from myntos.storage.base import DocumentStorage

OcrItemMatchStatus = Literal[
    "treff",
    "overbetaling",
    "allerede_betalt",
    "ukjent_kid",
    "utgaende",
    "bokfort",
]


@dataclass(frozen=True)
class OcrItemView:
    """One OCR payment item enriched with live customer-invoice KID match status."""

    index: int
    payment_date: date
    amount: Decimal
    currency: str
    direction: CashFlowDirection
    kid: str | None
    payer_name: str | None
    payer_account: str | None
    remittance: str | None
    reference: str | None
    match_status: OcrItemMatchStatus
    document_id: int | None
    document_number: str | None
    buyer_name: str | None
    invoice_outstanding: Decimal | None
    settled_voucher_id: int | None
    settled_voucher_no: str | None


@dataclass(frozen=True)
class OcrImportView:
    """Stored OCR/camt.054 import file together with live-evaluated items."""

    record: OcrImportFile
    already_imported: bool
    items: tuple[OcrItemView, ...]
    matched_count: int
    settled_count: int


@dataclass(frozen=True)
class SettledOcrVoucher:
    """One posted ``innbetaling_faktura`` voucher produced from an OCR item."""

    item_index: int
    document_id: int
    document_number: str | None
    voucher_id: int
    voucher_no: str
    amount: Decimal
    paid_on: date


@dataclass(frozen=True)
class OcrSettleResult:
    """Atomic settlement result for one OCR/camt.054 import."""

    ocr_view: OcrImportView
    vouchers: tuple[SettledOcrVoucher, ...]
    settled_total: Decimal


# --- DB persistence, live KID matching & atomic batch settlement ------------------


def _serialize_payment(p: ParsedOcrPayment) -> dict[str, object]:
    return {
        "index": p.index,
        "payment_date": p.payment_date.isoformat(),
        "amount": f"{p.amount:.2f}",
        "currency": p.currency,
        "direction": p.direction.value,
        "kid": p.kid,
        "payer_name": p.payer_name,
        "payer_account": p.payer_account,
        "remittance": p.remittance,
        "reference": p.reference,
        "settled_voucher_id": None,
        "settled_voucher_no": None,
        "settled_document_id": None,
    }


def _display_ocr_filename(filename: str | None, *, file_format: OcrFileFormat) -> str:
    raw = (filename or "").strip()
    ct = "application/xml" if file_format is OcrFileFormat.CAMT054 else "text/plain"
    fallback = "camt054.xml" if file_format is OcrFileFormat.CAMT054 else "ocr-giro.txt"
    cleaned = sanitise_filename(raw, content_type=ct) if raw else ""
    if not cleaned or (cleaned == "bilag.pdf" and not raw.lower().endswith(".pdf")):
        return fallback
    return cleaned


async def _evaluate_items(
    db: AsyncSession,
    *,
    company: Company,
    raw_items: Sequence[dict[str, object]],
) -> tuple[tuple[OcrItemView, ...], int, int]:
    kids = sorted({str(item["kid"]) for item in raw_items if item.get("kid")})
    settled_doc_ids = {
        int(doc_id)
        for item in raw_items
        if isinstance(doc_id := item.get("settled_document_id"), int)
    }

    docs_by_kid: dict[str, list[SalesDocument]] = {}
    docs_by_id: dict[int, SalesDocument] = {}
    _chunk = 5000
    if kids:
        kid_set = set(kids)
        for i in range(0, len(kids), _chunk):
            batch_kids = kids[i : i + _chunk]
            query = (
                select(SalesDocument)
                .where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.document_number.is_not(None),
                    SalesDocument.document_type == DocumentType.FAKTURA,
                    SalesDocument.payment_reference.in_(batch_kids),
                )
                .options(selectinload(SalesDocument.lines))
            )
            for doc in await db.scalars(query):
                if doc.id in settled_doc_ids:
                    docs_by_id[doc.id] = doc
                if doc.payment_reference and doc.payment_reference in kid_set:
                    docs_by_kid.setdefault(doc.payment_reference, []).append(doc)
    missing_settled_ids = sorted(settled_doc_ids - set(docs_by_id))
    for i in range(0, len(missing_settled_ids), _chunk):
        batch_ids = missing_settled_ids[i : i + _chunk]
        query = (
            select(SalesDocument)
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.document_number.is_not(None),
                SalesDocument.document_type == DocumentType.FAKTURA,
                SalesDocument.id.in_(batch_ids),
            )
            .options(selectinload(SalesDocument.lines))
        )
        for doc in await db.scalars(query):
            docs_by_id[doc.id] = doc

    settled_vids = sorted(
        {int(vid) for item in raw_items if isinstance(vid := item.get("settled_voucher_id"), int)}
    )
    reversed_vids: set[int] = set()
    for i in range(0, len(settled_vids), _chunk):
        batch_vids = settled_vids[i : i + _chunk]
        rev_rows = await db.scalars(
            select(Transaction.reverses_transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk.in_(batch_vids),
                Transaction.posted_at.is_not(None),
            )
        )
        reversed_vids.update(int(pk) for pk in rev_rows if pk is not None)

    all_docs = [doc for group in docs_by_kid.values() for doc in group] + list(docs_by_id.values())
    matched_docs = list({doc.id: doc for doc in all_docs}.values())
    settlement_map = (
        await faktura_payments.settlements(db, company=company, documents=matched_docs)
        if matched_docs
        else {}
    )

    views: list[OcrItemView] = []
    matched_count = 0
    settled_count = 0

    for item in raw_items:
        idx = int(str(item["index"]))
        pay_date = date.fromisoformat(str(item["payment_date"]))
        amount = Decimal(str(item["amount"])).quantize(ORE)
        currency = str(item.get("currency") or camt.NOK)
        direction = CashFlowDirection(str(item.get("direction") or CashFlowDirection.INN.value))
        kid_val = str(item["kid"]) if item.get("kid") is not None else None
        payer_name = str(item["payer_name"]) if item.get("payer_name") is not None else None
        payer_account = (
            str(item["payer_account"]) if item.get("payer_account") is not None else None
        )
        remittance = str(item["remittance"]) if item.get("remittance") is not None else None
        reference = str(item["reference"]) if item.get("reference") is not None else None

        raw_vid = item.get("settled_voucher_id")
        settled_voucher_id = int(raw_vid) if isinstance(raw_vid, int) else None
        settled_voucher_no = (
            str(item["settled_voucher_no"]) if item.get("settled_voucher_no") is not None else None
        )
        if settled_voucher_id is not None and settled_voucher_id in reversed_vids:
            # Previously booked voucher was reversed; reopen the OCR item so it can be re-booked.
            settled_voucher_id = None
            settled_voucher_no = None
        raw_sdoc = item.get("settled_document_id")
        settled_doc_id = int(raw_sdoc) if isinstance(raw_sdoc, int) else None

        matched_doc: SalesDocument | None = None
        if settled_doc_id is not None:
            matched_doc = docs_by_id.get(settled_doc_id)
        if matched_doc is None and kid_val is not None:
            candidates = docs_by_kid.get(kid_val, [])
            if len(candidates) == 1:
                matched_doc = candidates[0]
            elif len(candidates) > 1:
                # Refuse ambiguous KID auto-matching when more than one open
                # invoice shares the same KID (never silently settle the wrong bill).
                open_candidates = [
                    cand
                    for cand in candidates
                    if (cand_st := settlement_map.get(cand.id)) is not None
                    and cand_st.outstanding > ZERO
                    and cand_st.state
                    not in {
                        faktura_payments.PaymentState.BETALT,
                        faktura_payments.PaymentState.KREDITERT,
                        faktura_payments.PaymentState.TAPSFORT,
                    }
                ]
                if len(open_candidates) == 1:
                    matched_doc = open_candidates[0]

        outstanding: Decimal | None = None
        if settled_voucher_id is not None:
            match_status: OcrItemMatchStatus = "bokfort"
            matched_count += 1
            settled_count += 1
            if matched_doc is not None and matched_doc.id in settlement_map:
                outstanding = settlement_map[matched_doc.id].outstanding
        elif direction is not CashFlowDirection.INN:
            match_status = "utgaende"
        elif currency != camt.NOK or matched_doc is None:
            match_status = "ukjent_kid"
        else:
            st = settlement_map.get(matched_doc.id)
            if (
                st is None
                or st.outstanding <= ZERO
                or st.state
                in {
                    faktura_payments.PaymentState.BETALT,
                    faktura_payments.PaymentState.KREDITERT,
                    faktura_payments.PaymentState.TAPSFORT,
                }
            ):
                match_status = "allerede_betalt"
                outstanding = st.outstanding if st is not None else ZERO
            elif amount > st.outstanding:
                match_status = "overbetaling"
                outstanding = st.outstanding
                matched_count += 1
            else:
                match_status = "treff"
                outstanding = st.outstanding
                matched_count += 1

        views.append(
            OcrItemView(
                index=idx,
                payment_date=pay_date,
                amount=amount,
                currency=currency,
                direction=direction,
                kid=kid_val,
                payer_name=payer_name,
                payer_account=payer_account,
                remittance=remittance,
                reference=reference,
                match_status=match_status,
                document_id=matched_doc.id if matched_doc is not None else None,
                document_number=matched_doc.document_number if matched_doc is not None else None,
                buyer_name=matched_doc.buyer_name if matched_doc is not None else None,
                invoice_outstanding=outstanding,
                settled_voucher_id=settled_voucher_id,
                settled_voucher_no=settled_voucher_no,
            )
        )

    return tuple(views), matched_count, settled_count


async def import_ocr_file(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    content: bytes,
    filename: str | None,
    uploaded_by_user_id: int | None,
) -> OcrImportView:
    """Parse, SHA-256 deduplicate, archive, and preview an OCR Giro or camt.054 file."""
    if not content:
        raise InvalidOcrFileError("filen er tom")
    if len(content) > MAX_ATTACHMENT_BYTES:
        megabytes = MAX_ATTACHMENT_BYTES // (1024 * 1024)
        raise DocumentTooLargeError(f"filen er større enn {megabytes} MB")

    digest = hashlib.sha256(content).hexdigest()
    existing = await db.scalar(
        select(OcrImportFile).where(
            OcrImportFile.company_id == company.id,
            OcrImportFile.sha256 == digest,
        )
    )
    if existing is not None:
        items, matched_count, settled_count = await _evaluate_items(
            db, company=company, raw_items=existing.items_json
        )
        return OcrImportView(
            record=existing,
            already_imported=True,
            items=items,
            matched_count=matched_count,
            settled_count=settled_count,
        )

    parsed = parse_ocr_file(content)
    raw_items = [_serialize_payment(p) for p in parsed.payments]
    items, matched_count, settled_count = await _evaluate_items(
        db, company=company, raw_items=raw_items
    )

    display_name = _display_ocr_filename(filename, file_format=parsed.file_format)
    content_type = (
        "application/xml" if parsed.file_format is OcrFileFormat.CAMT054 else "text/plain"
    )
    await release_db_before_io(db)
    storage_key = await storage.save(
        content=content, filename=display_name, content_type=content_type
    )

    record = OcrImportFile(
        company_id=company.id,
        filename=display_name,
        file_format=parsed.file_format.value,
        byte_size=len(content),
        sha256=digest,
        storage_key=storage_key,
        bank_account_number=parsed.bank_account_number,
        message_id=parsed.message_id[:128] if parsed.message_id else None,
        status=OcrImportStatus.IMPORTERT.value,
        total_count=len(parsed.payments),
        matched_count=matched_count,
        settled_count=settled_count,
        total_amount=parsed.total_amount,
        items_json=raw_items,
        uploaded_by_user_id=uploaded_by_user_id,
    )
    try:
        async with db.begin_nested():
            db.add(record)
            await db.flush()
    except IntegrityError as err:
        await bilag_service.cleanup_orphan_blobs(db, storage, [storage_key])
        raise BankStatementConflictError(
            "en annen import av den samme kontoen ble lagret samtidig. Prøv igjen"
        ) from err
    except BaseException:
        await bilag_service.cleanup_orphan_blobs(db, storage, [storage_key])
        raise

    return OcrImportView(
        record=record,
        already_imported=False,
        items=items,
        matched_count=matched_count,
        settled_count=settled_count,
    )


async def list_ocr_imports(
    db: AsyncSession, *, company: Company, limit: int = 50, offset: int = 0
) -> list[OcrImportView]:
    """List imported OCR / camt.054 files for ``company`` newest first with live KID matches."""
    if offset > _MAX_PG_INT32:
        return []
    records = list(
        await db.scalars(
            select(OcrImportFile)
            .where(OcrImportFile.company_id == company.id)
            .order_by(OcrImportFile.uploaded_at.desc(), OcrImportFile.id.desc())
            .offset(max(0, offset))
            .limit(limit)
        )
    )
    views: list[OcrImportView] = []
    for record in records:
        items, matched_count, settled_count = await _evaluate_items(
            db, company=company, raw_items=record.items_json
        )
        views.append(
            OcrImportView(
                record=record,
                already_imported=False,
                items=items,
                matched_count=matched_count,
                settled_count=settled_count,
            )
        )
    return views


async def settle_ocr_import(
    db: AsyncSession,
    *,
    company: Company,
    ocr_file_id: int,
    user_id: int | None,
    item_indices: Sequence[int] | None = None,
    allow_overpayment: bool = False,
) -> OcrSettleResult:
    """Atomically post ``innbetaling_faktura`` vouchers for matched KID payments in an OCR import.

    All selected items run inside the caller's single database transaction: if any
    period is locked, any financial year is closed, or any invoice refuses payment,
    the exception rolls back the entire batch with nothing half-posted.
    """
    if ocr_file_id < 1 or ocr_file_id > _MAX_PG_INT32:
        raise OcrImportNotFoundError("finner ikke OCR-importfilen")
    record = await db.scalar(
        select(OcrImportFile)
        .where(
            OcrImportFile.id == ocr_file_id,
            OcrImportFile.company_id == company.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if record is None:
        raise OcrImportNotFoundError("finner ikke OCR-importfilen")

    items, _, _ = await _evaluate_items(db, company=company, raw_items=record.items_json)
    wanted_indices = set(item_indices) if item_indices is not None else None
    if wanted_indices is not None:
        valid_indices = {item.index for item in items}
        unknown = sorted(wanted_indices - valid_indices)
        if unknown:
            raise InvalidOcrFileError(f"ugyldig linjeindeks i OCR-import: {unknown}")

    eligible_statuses: set[OcrItemMatchStatus] = {"treff"}
    if allow_overpayment:
        eligible_statuses.add("overbetaling")

    targets = [
        item
        for item in items
        if (wanted_indices is None or item.index in wanted_indices)
        and item.match_status in eligible_statuses
        and item.document_id is not None
    ]
    if not targets:
        if any(item.match_status == "bokfort" for item in items):
            raise OcrAlreadySettledError(
                "alle matchede betalinger i denne OCR-filen er allerede bokført"
            )
        raise InvalidOcrFileError(
            "ingen åpne kundefakturaer matcher KID-betalingene i denne OCR-filen"
        )

    # Copy JSON payload so SQLAlchemy always marks the JSON column dirty.
    updated_raw = [dict(entry) for entry in record.items_json]
    raw_by_index = {int(str(entry["index"])): entry for entry in updated_raw}

    # Pre-lock all target SalesDocument rows in ascending ID order so raw OCR
    # file row ordering cannot deadlock AB-BA against multi_match or another batch.
    target_doc_ids = sorted({item.document_id for item in targets if item.document_id is not None})
    if target_doc_ids:
        await db.execute(
            select(SalesDocument.id)
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.id.in_(target_doc_ids),
            )
            .order_by(SalesDocument.id.asc())
            .with_for_update()
        )

    # Pre-lock all distinct FinancialYear rows in ascending (year, date) order
    # BEFORE item 1 acquires Journal(KASSE) FOR UPDATE so cross-year OCR batches
    # never invert FinancialYear -> Journal against closing/period locks.
    for payment_day in sorted({item.payment_date for item in targets}):
        await ledger_service.ensure_financial_year(db, company, payment_day.year, on=payment_day)

    vouchers: list[SettledOcrVoucher] = []
    settled_total = ZERO

    for item in targets:
        assert item.document_id is not None  # noqa: S101 - guaranteed by filter above
        if item.currency != camt.NOK:
            raise InvalidOcrFileError(
                f"betalingen er i {item.currency} og kan ikke bokføres automatisk fra en NOK "
                "OCR-fil"
            )
        target_doc = await db.scalar(
            select(SalesDocument).where(
                SalesDocument.id == item.document_id,
                SalesDocument.company_id == company.id,
            )
        )
        if target_doc is not None and target_doc.currency_code != "NOK":
            raise InvalidOcrFileError(
                f"faktura {target_doc.document_number} er i {target_doc.currency_code} og kan "
                "ikke bokføres automatisk fra en NOK OCR-fil uten valutabeløp"
            )
        await period_locks.require_period_open(db, company=company, on=item.payment_date)
        doc, tx = await faktura_payments.register_payment(
            db,
            company=company,
            document_pk=item.document_id,
            paid_on=item.payment_date,
            amount=item.amount,
            allow_overpayment=allow_overpayment,
            payment_method=PaymentMethod.BANK,
            created_by_user_id=user_id,
        )
        raw_entry = raw_by_index[item.index]
        raw_entry["settled_voucher_id"] = tx.id
        raw_entry["settled_voucher_no"] = tx.transaction_id
        raw_entry["settled_document_id"] = doc.id
        vouchers.append(
            SettledOcrVoucher(
                item_index=item.index,
                document_id=doc.id,
                document_number=doc.document_number,
                voucher_id=tx.id,
                voucher_no=tx.transaction_id,
                amount=item.amount,
                paid_on=item.payment_date,
            )
        )
        settled_total = (settled_total + item.amount).quantize(ORE)

    refreshed_items, matched_count, settled_count = await _evaluate_items(
        db, company=company, raw_items=updated_raw
    )
    remaining_matchable = sum(
        1 for it in refreshed_items if it.match_status in {"treff", "overbetaling"}
    )
    record.items_json = updated_raw
    record.matched_count = matched_count
    record.settled_count = settled_count
    record.status = (
        OcrImportStatus.BOKFORT.value
        if remaining_matchable == 0
        else OcrImportStatus.DELVIS_BOKFORT.value
    )
    record.settled_at = utc_now()
    record.settled_by_user_id = user_id
    await db.flush()

    return OcrSettleResult(
        ocr_view=OcrImportView(
            record=record,
            already_imported=False,
            items=refreshed_items,
            matched_count=matched_count,
            settled_count=settled_count,
        ),
        vouchers=tuple(vouchers),
        settled_total=settled_total,
    )
