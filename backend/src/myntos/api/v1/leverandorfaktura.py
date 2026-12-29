"""Supplier invoices and accounts payable (leverandørreskontro).

Register unpaid supplier invoices (leverandørfakturaer) and supplier credit
notes (leverandørkreditnotaer) onto account 2400 (Leverandørgjeld), attach
bilag documents, record full or partial payments, and reverse unpaid entries.

Payment state is always derived from posted 2400 lines naming the supplier
invoice (``settles_supplier_invoice_pk``) and from whether the purchase voucher
in journal ``KJOP`` has been reversed. Nothing stores a mutable payment status.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, File, Form, Query, Request, UploadFile, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
)
from myntos.api.files import read_upload_capped
from myntos.api.v1.cashflow.helpers import _label_for, _removed_attachment_response
from myntos.api.v1.leverandorfaktura_extras import (
    _credit_note_application_response,
)
from myntos.api.v1.leverandorfaktura_extras import (
    router as _extras_router,
)
from myntos.api.v1.leverandorfaktura_schemas import (
    CreateSupplierInvoiceRequest,
    SupplierAttachmentResponse,
    SupplierInvoiceLineResponse,
    SupplierInvoiceListResponse,
    SupplierInvoiceResponse,
    SupplierPaymentRequest,
    SupplierPaymentResponse,
)
from myntos.db.session import release_db_before_io, run_uninterruptible
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES, Attachment
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import NotForAgentKeysError
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    SUPPLIER_PREPAYMENT_ACCOUNT,
    SUPPLIER_PREPAYMENT_ALT_ACCOUNT,
)
from myntos.domain.leverandor import credit_note_offset as credit_note_offset_service
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.credit_note_offset import CreditNoteApplicationView
from myntos.domain.leverandor.errors import InvalidSupplierInvoiceError
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.service import (
    SupplierInvoiceLineInput,
    SupplierSettlement,
)
from myntos.domain.timer import project_dimension
from myntos.domain.webhooks import service as webhook_service

router = APIRouter(tags=["leverandørfaktura"])

ATTACH_TO_SUPPLIER_INVOICE = "/api/v1/companies/{company_id}/leverandorfakturaer/{id}/dokument"


async def _load_invoice_attachments(
    db: DbSession, context: CurrentCompany, voucher_pks: list[int]
) -> tuple[dict[int, list[Attachment]], dict[int, str]]:
    grouped = await bilag_service.list_attachments(
        db, company=context.company, voucher_pks=voucher_pks, include_removed=True
    )
    removed_names = await bilag_service.actor_names(
        db,
        [
            a.removed_by_user_id
            for items in grouped.values()
            for a in items
            if a.removed_at is not None
        ],
    )
    return grouped, removed_names


def _invoice_response(
    invoice: SupplierInvoice,
    settlement: SupplierSettlement,
    *,
    attachments: list[Attachment] | None = None,
    removed_by_names: dict[int, str] | None = None,
    created_by_name: str | None = None,
    credit_note_applications: list[CreditNoteApplicationView] | None = None,
) -> SupplierInvoiceResponse:
    active_atts, removed_atts = bilag_service.split_active_and_removed(attachments)
    names = removed_by_names or {}
    net_total, vat_total, _ = leverandor_service.document_totals_of(invoice)
    nok_gross = leverandor_service.effective_nok_gross(invoice)
    nok_net = (
        net_total
        if invoice.currency == "NOK" and invoice.nok_gross_total == Decimal("0.00")
        else invoice.nok_net_total
    )
    nok_vat = (
        vat_total
        if invoice.currency == "NOK" and invoice.nok_gross_total == Decimal("0.00")
        else invoice.nok_vat_total
    )
    prepaid_amount = sum(
        (
            p.amount
            for p in settlement.payments
            if p.payment_account in {SUPPLIER_PREPAYMENT_ACCOUNT, SUPPLIER_PREPAYMENT_ALT_ACCOUNT}
        ),
        Decimal("0.00"),
    )
    payable_amount = (
        invoice.gross_amount
        if invoice.is_credit_note
        else max(Decimal("0.00"), invoice.gross_amount - prepaid_amount)
    )
    return SupplierInvoiceResponse(
        id=invoice.id,
        company_id=invoice.company_id,
        party_id=invoice.party_id,
        supplier_name=invoice.party.name,
        supplier_orgnr=invoice.party.orgnr,
        supplier_country=(invoice.party.country or "NO").upper(),
        invoice_number=invoice.invoice_number,
        invoice_date=invoice.invoice_date,
        due_date=invoice.due_date,
        payment_reference=invoice.payment_reference,
        supplier_bank_account=invoice.supplier_bank_account,
        currency=invoice.currency,
        exchange_rate=invoice.exchange_rate,
        exchange_rate_date=invoice.exchange_rate_date,
        gross_amount=invoice.gross_amount,
        prepaid_amount=prepaid_amount,
        payable_amount=payable_amount,
        net_total=net_total,
        vat_total=vat_total,
        nok_net_total=nok_net,
        nok_vat_total=nok_vat,
        nok_gross_total=nok_gross,
        is_credit_note=invoice.is_credit_note,
        description=invoice.description,
        voucher_id=invoice.transaction_pk,
        voucher_no=invoice.transaction.transaction_id,
        created_by_id=invoice.created_by_user_id,
        created_by_name=created_by_name,
        created_at=invoice.created_at,
        updated_at=invoice.updated_at,
        paid_amount=settlement.paid_amount,
        outstanding=settlement.outstanding,
        paid_nok=settlement.paid_nok,
        outstanding_nok=settlement.outstanding_nok,
        payment_state=settlement.payment_state,
        overdue=settlement.overdue,
        reversed_by_voucher_id=settlement.reversed_by_voucher_id,
        payments=[
            SupplierPaymentResponse(
                voucher_id=p.voucher_id,
                voucher_no=p.voucher_no,
                paid_on=p.paid_on,
                amount=p.amount,
                payment_account=p.payment_account,
                paid_nok=p.paid_nok,
                settled_nok=p.settled_nok,
                fx_gain_loss=p.fx_gain_loss,
            )
            for p in settlement.payments
        ],
        lines=[
            SupplierInvoiceLineResponse(
                type_code=line.type_code,
                type_label=_label_for(line.type_code),
                gross_amount=line.gross_amount,
                net_amount=line.net_amount,
                vat_amount=line.vat_amount,
                account_number=line.account_number,
                account_description=line.account_description,
                tax_code=line.tax_code,
                description=line.description,
                dimension_value_ids=list(line.dimension_value_ids),
                currency_amount=line.currency_amount,
            )
            for line in leverandor_service.lines_of(invoice)
        ],
        attachments=[
            SupplierAttachmentResponse(
                id=a.id,
                filename=a.filename,
                content_type=a.content_type,
                byte_size=a.byte_size,
                sha256=a.sha256,
            )
            for a in active_atts
        ],
        removed_attachments=[
            _removed_attachment_response(
                a,
                names.get(a.removed_by_user_id) if a.removed_by_user_id is not None else None,
            )
            for a in removed_atts
        ],
        credit_note_applications=[
            _credit_note_application_response(app) for app in (credit_note_applications or ())
        ],
    )


async def _extract_lines(
    db: DbSession,
    *,
    context: CurrentCompany,
    payload: CreateSupplierInvoiceRequest,
) -> list[SupplierInvoiceLineInput]:
    if payload.lines is not None:
        resolved: list[SupplierInvoiceLineInput] = []
        for line in payload.lines:
            eff_project = line.project_id if line.project_id is not None else payload.project_id
            _, dim_ids = await project_dimension.resolve_project_dimension_ids(
                db,
                company=context.company,
                project_id=eff_project,
                dimension_value_ids=line.dimension_value_ids,
            )
            resolved.append(
                SupplierInvoiceLineInput(
                    type_code=line.type_code,
                    gross_amount=line.gross_amount,
                    tax_code=line.tax_code,
                    account_number=line.account_number,
                    description=line.description,
                    dimension_value_ids=tuple(dim_ids),
                )
            )
        return resolved
    if payload.type_code is not None and payload.gross_amount is not None:
        _, dim_ids = await project_dimension.resolve_project_dimension_ids(
            db,
            company=context.company,
            project_id=payload.project_id,
            dimension_value_ids=payload.dimension_value_ids,
        )
        return [
            SupplierInvoiceLineInput(
                type_code=payload.type_code,
                gross_amount=payload.gross_amount,
                tax_code=payload.tax_code,
                account_number=payload.account_number,
                description=payload.description,
                dimension_value_ids=tuple(dim_ids),
            )
        ]
    raise InvalidSupplierInvoiceError(
        "oppgi enten «lines» eller «type_code» og «gross_amount» for leverandørfakturaen"
    )


@router.get("/companies/{company_id}/leverandorfakturaer", openapi_extra=KEY_READ)
async def list_supplier_invoices(
    context: CurrentCompany,
    db: DbSession,
    status_filter: Annotated[
        Literal["ubetalt", "forfalt", "betalt", "delvis_betalt", "reversert", "alle"],
        Query(alias="status"),
    ] = "alle",
    party_id: Annotated[int | None, Query()] = None,
    fra: Annotated[date | None, Query()] = None,
    til: Annotated[date | None, Query()] = None,
    sok: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SupplierInvoiceListResponse:
    """List supplier invoices and credit notes (leverandørreskontro), with derived payment state.

    Returns open-payables headline totals (``unpaid_total``, ``unpaid_count``,
    ``overdue_total``, ``overdue_count``) alongside the filtered ``items``
    (paginated with ``limit`` 1..500, default 100, and ``offset``).
    Filter with ``status`` (``ubetalt`` includes unpaid, partially paid and
    overdue bills; ``forfalt`` only overdue unpaid bills; ``betalt`` settled
    bills; ``reversert`` reversed bills; ``alle`` everything), optionally
    ``party_id`` (one supplier), ``fra``..``til`` (inclusive ``invoice_date``
    range, ``YYYY-MM-DD``), and case-insensitive substring ``sok`` (invoice
    number, KID/payment reference, supplier name, or description).

    Payment state (``ubetalt``, ``delvis_betalt``, ``betalt``, ``forfalt``,
    ``reversert``) is always derived from posted 2400 lines and reversals.
    Amounts are decimal strings. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows, summary = await leverandor_service.list_supplier_invoices(
        db,
        company=context.company,
        status_filter=status_filter,
        party_id=party_id,
        fra=fra,
        til=til,
        sok=sok.replace("\x00", "") if sok is not None else None,
    )
    page_rows = rows[offset : offset + limit]
    voucher_pks = [inv.transaction_pk for inv, _ in page_rows]
    attachments, removed_names = await _load_invoice_attachments(db, context, voucher_pks)
    authors = await ledger_service._author_names(
        db, [inv.created_by_user_id for inv, _ in page_rows]
    )
    cn_apps = await credit_note_offset_service.applications_by_document_ids(
        db, company=context.company, document_ids=[inv.id for inv, _ in page_rows]
    )
    return SupplierInvoiceListResponse(
        company_id=context.company.id,
        unpaid_total=summary.unpaid_total,
        unpaid_count=summary.unpaid_count,
        overdue_total=summary.overdue_total,
        overdue_count=summary.overdue_count,
        items=[
            _invoice_response(
                inv,
                settlement,
                attachments=attachments.get(inv.transaction_pk, []),
                removed_by_names=removed_names,
                created_by_name=(
                    authors.get(inv.created_by_user_id)
                    if inv.created_by_user_id is not None
                    else None
                ),
                credit_note_applications=cn_apps.get(inv.id, []),
            )
            for inv, settlement in page_rows
        ],
    )


@router.post(
    "/companies/{company_id}/leverandorfakturaer",
    status_code=status.HTTP_201_CREATED,
    response_model=SupplierInvoiceResponse,
    openapi_extra=key_post(
        "registrere en leverandørfaktura",
        attachments=ATTACH_TO_SUPPLIER_INVOICE,
    ),
)
async def create_supplier_invoice(
    payload: CreateSupplierInvoiceRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierInvoiceResponse:
    """Register an unpaid supplier invoice or supplier credit note onto 2400 Leverandørgjeld.

    Posts an immutable purchase voucher in journal ``KJOP`` on ``invoice_date``:
    debit cost account(s) and input VAT (2710) where applicable, credit 2400
    with the supplier party. For a supplier credit note
    (``is_credit_note=true``), debit and credit are flipped (debit 2400, credit
    cost account(s) and 2710).

    Supply either ``lines`` (one or more cost categories, each with its own
    gross amount in ``currency``, VAT code, optional account override and
    dimensions) or the single-line shorthand ``type_code`` + ``gross_amount``.
    ``party_id`` must refer to a party of type ``leverandor`` in this company.
    Supports ``NOK`` and ISO 4217 foreign currencies (``EUR``, ``USD``, ``GBP``,
    ``SEK``, ``DKK``, ``CHF``, etc.): for foreign currencies, omit
    ``exchange_rate`` to auto-fetch Norges Bank's midkurs on ``invoice_date``
    (or ``exchange_rate_date``), or supply an explicit NOK-per-unit rate. The
    ``KJOP`` voucher is posted in NOK with SAF-T foreign-currency metadata on
    ``2400`` and cost lines. ``supplier_bank_account`` is mod-11 validated when
    supplied.

    Refuses accidental duplicates for the same ``(party_id, invoice_number)``
    (case-insensitive, excluding reversed entries) with 409
    ``duplicate_supplier_invoice`` unless ``allow_duplicate=true`` is
    explicitly passed.

    To attach the supplier's PDF or receipt afterwards, upload to
    ``POST …/leverandorfakturaer/{supplier_invoice_id}/dokument``. Amounts are
    decimal strings. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if context.agent_key is not None and (payload.supplier_bank_account or "").strip():
        raise NotForAgentKeysError(
            "en API-nøkkel kan ikke sette leverandørens bankkontonummer (regel 5). "
            "Utelat supplier_bank_account eller la personen legge inn kontonummer selv."
        )
    lines = await _extract_lines(db, context=context, payload=payload)
    invoice = await leverandor_service.register_supplier_invoice(
        db,
        company=context.company,
        party_id=payload.party_id,
        invoice_number=payload.invoice_number,
        invoice_date=payload.invoice_date,
        due_date=payload.due_date,
        lines=lines,
        description=payload.description,
        payment_reference=payload.payment_reference,
        supplier_bank_account=payload.supplier_bank_account,
        currency=payload.currency,
        exchange_rate=payload.exchange_rate,
        exchange_rate_date=payload.exchange_rate_date,
        is_credit_note=payload.is_credit_note,
        allow_duplicate=payload.allow_duplicate,
        created_by_user_id=user.id,
    )
    settlement = await leverandor_service.settlement_of(
        db, company=context.company, invoice=invoice
    )
    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="leverandorfaktura.bokfort",
        resource_type="supplier_invoice",
        resource_id=invoice.id,
    )
    return _invoice_response(
        invoice,
        settlement,
        attachments=[],
        created_by_name=user.full_name,
    )


@router.get(
    "/companies/{company_id}/leverandorfakturaer/{supplier_invoice_id}",
    openapi_extra=KEY_READ,
)
async def get_supplier_invoice(
    supplier_invoice_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> SupplierInvoiceResponse:
    """Read one supplier invoice with its lines, bilag attachments and payment history.

    Returns 404 ``supplier_invoice_not_found`` if the id does not exist or
    belongs to another company. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    invoice = await leverandor_service.get_supplier_invoice(
        db, company=context.company, supplier_invoice_id=supplier_invoice_id
    )
    settlement = await leverandor_service.settlement_of(
        db, company=context.company, invoice=invoice
    )
    attachments, removed_names = await _load_invoice_attachments(
        db, context, [invoice.transaction_pk]
    )
    authors = await ledger_service._author_names(db, [invoice.created_by_user_id])
    cn_apps = await credit_note_offset_service.applications_by_document_ids(
        db, company=context.company, document_ids=[invoice.id]
    )
    return _invoice_response(
        invoice,
        settlement,
        attachments=attachments.get(invoice.transaction_pk, []),
        removed_by_names=removed_names,
        created_by_name=(
            authors.get(invoice.created_by_user_id)
            if invoice.created_by_user_id is not None
            else None
        ),
        credit_note_applications=cn_apps.get(invoice.id, []),
    )


@router.post(
    "/companies/{company_id}/leverandorfakturaer/{supplier_invoice_id}/dokument",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("legge ved bilag til en leverandørfaktura"),
)
async def attach_supplier_invoice_document(
    supplier_invoice_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File()],
    filename: Annotated[str | None, Form()] = None,
) -> SupplierAttachmentResponse:
    """Attach a bilag file (PDF or image) to a supplier invoice's purchase voucher.

    Archived append-only in the company's bilag archive under the purchase
    voucher (``voucher_id``) and downloaded from ``GET …/dokument/{id}``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await leverandor_service.get_supplier_invoice(
        db, company=context.company, supplier_invoice_id=supplier_invoice_id
    )
    await release_db_before_io(db)
    content = await read_upload_capped(file, max_bytes=MAX_ATTACHMENT_BYTES)
    prepared = await bilag_service.prepare_attachment(
        storage,
        content=content,
        filename=filename or file.filename or "bilag",
    )
    committed = False
    try:

        async def _commit_link() -> Attachment:
            nonlocal committed
            invoice = await leverandor_service.get_supplier_invoice(
                db, company=context.company, supplier_invoice_id=supplier_invoice_id
            )
            att = await bilag_service.link_prepared_attachment(
                db,
                company=context.company,
                transaction=invoice.transaction,
                prepared=prepared,
                uploaded_by_user_id=user.id,
            )
            await db.commit()
            committed = True
            return att

        attachment = await run_uninterruptible(_commit_link())
    except BaseException:
        if not committed:
            await bilag_service.cleanup_orphan_blobs(db, storage, [prepared.storage_key])
        raise
    return SupplierAttachmentResponse(
        id=attachment.id,
        filename=attachment.filename,
        content_type=attachment.content_type,
        byte_size=attachment.byte_size,
        sha256=attachment.sha256,
    )


@router.post(
    "/companies/{company_id}/leverandorfakturaer/{supplier_invoice_id}/betalinger",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("registrere en betaling på en leverandørfaktura"),
)
async def register_supplier_payment(
    supplier_invoice_id: int,
    payload: SupplierPaymentRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierInvoiceResponse:
    """Record a full or partial payment of a supplier invoice (or refund of a credit note).

    Posts a payment voucher in journal ``KONTANT``: debit 2400 (with the
    supplier party and ``settles_supplier_invoice_pk``), credit 1920 Bank (or
    1900 Kontant). For a supplier credit note, debits bank/cash and credits
    2400. No VAT lines are posted here because VAT was recorded on the purchase
    voucher.

    For foreign-currency invoices, ``amount`` is the amount settled in the
    invoice's currency. Pass ``nok_paid_amount`` (the exact NOK debited on the
    bank statement) or ``payment_exchange_rate`` to post realized FX gain to
    ``8060 Valutagevinst`` (Cr, VAT-free) or loss to ``8160 Valutatap`` (Dr,
    VAT-free). Final settlement relieves the exact remaining NOK on ``2400``.

    Refuses overpayment (422 ``payment_exceeds_outstanding``), a future date
    (422 ``payment_in_future``), a reversed or already settled invoice (409
    ``supplier_invoice_not_payable``), and a closed financial year (409
    ``closed_financial_year``). Reversing the resulting payment voucher in the
    cash-flow register automatically reopens the supplier invoice. Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    invoice, _, settlement = await leverandor_service.register_payment(
        db,
        company=context.company,
        supplier_invoice_id=supplier_invoice_id,
        paid_on=payload.paid_on,
        amount=payload.amount,
        payment_method=payload.payment_method,
        nok_paid_amount=payload.nok_paid_amount,
        payment_exchange_rate=payload.payment_exchange_rate,
        created_by_user_id=user.id,
    )
    attachments, removed_names = await _load_invoice_attachments(
        db, context, [invoice.transaction_pk]
    )
    authors = await ledger_service._author_names(db, [invoice.created_by_user_id])
    cn_apps = await credit_note_offset_service.applications_by_document_ids(
        db, company=context.company, document_ids=[invoice.id]
    )
    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="leverandorfaktura.betalt",
        resource_type="supplier_invoice",
        resource_id=invoice.id,
    )
    return _invoice_response(
        invoice,
        settlement,
        attachments=attachments.get(invoice.transaction_pk, []),
        removed_by_names=removed_names,
        created_by_name=(
            authors.get(invoice.created_by_user_id)
            if invoice.created_by_user_id is not None
            else None
        ),
        credit_note_applications=cn_apps.get(invoice.id, []),
    )


@router.post(
    "/companies/{company_id}/leverandorfakturaer/{supplier_invoice_id}/reversering",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("reversere en leverandørfaktura"),
)
async def reverse_supplier_invoice(
    supplier_invoice_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierInvoiceResponse:
    """Reverse an unpaid supplier invoice by posting a mirrored voucher in journal KJOP.

    Refuses if the invoice is already reversed (409
    ``supplier_invoice_already_reversed``), if active credit-note offsets stand
    against it (409 ``credit_note_has_offset_applications``; reverse those
    offsets first), or if any standing payments exist against it (409
    ``supplier_invoice_has_payments``; reverse the payments in the cash-flow
    register first). Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    invoice, _, settlement = await leverandor_service.reverse_supplier_invoice(
        db,
        company=context.company,
        supplier_invoice_id=supplier_invoice_id,
        created_by_user_id=user.id,
    )
    attachments, removed_names = await _load_invoice_attachments(
        db, context, [invoice.transaction_pk]
    )
    authors = await ledger_service._author_names(db, [invoice.created_by_user_id])
    cn_apps = await credit_note_offset_service.applications_by_document_ids(
        db, company=context.company, document_ids=[invoice.id]
    )
    return _invoice_response(
        invoice,
        settlement,
        attachments=attachments.get(invoice.transaction_pk, []),
        removed_by_names=removed_names,
        created_by_name=(
            authors.get(invoice.created_by_user_id)
            if invoice.created_by_user_id is not None
            else None
        ),
        credit_note_applications=cn_apps.get(invoice.id, []),
    )


router.include_router(_extras_router)
