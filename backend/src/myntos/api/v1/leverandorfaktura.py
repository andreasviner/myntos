"""Supplier invoices and accounts payable (leverandørreskontro).

Register unpaid supplier invoices (leverandørfakturaer) and supplier credit
notes (leverandørkreditnotaer) onto account 2400 (Leverandørgjeld), attach
bilag documents, record full or partial payments, and reverse unpaid entries.

Payment state is always derived from posted 2400 lines naming the supplier
invoice (``settles_supplier_invoice_pk``) and from whether the purchase voucher
in journal ``KJOP`` has been reversed. Nothing stores a mutable payment status.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, File, Form, Query, Request, UploadFile, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
)
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import Attachment
from myntos.domain.faktura import service as faktura_service
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import NotForAgentKeysError
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CASH_FLOW_TYPES
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor import prepayments as prepayments_service
from myntos.domain.leverandor import revaluation as revaluation_service
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.errors import InvalidSupplierInvoiceError
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.prepayments import (
    PrepaymentView,
    SupplierPrepaymentStatus,
)
from myntos.domain.leverandor.revaluation import (
    FxRevaluationBooked,
    FxRevaluationKind,
    FxRevaluationPreview,
)
from myntos.domain.leverandor.service import (
    MAX_SUPPLIER_INVOICE_LINES,
    SupplierInvoiceLineInput,
    SupplierPaymentState,
    SupplierSettlement,
)
from myntos.domain.webhooks import service as webhook_service

router = APIRouter(tags=["leverandørfaktura"])

ATTACH_TO_SUPPLIER_INVOICE = "/api/v1/companies/{company_id}/leverandorfakturaer/{id}/dokument"


class SupplierInvoiceLineRequest(BaseModel):
    """One cost line of a supplier invoice or supplier credit note."""

    type_code: str = Field(min_length=1, max_length=64)
    gross_amount: Decimal = Field(gt=0)
    tax_code: str | None = Field(default=None, max_length=32)
    account_number: str | None = Field(default=None, max_length=32)
    description: str | None = Field(default=None, max_length=255)
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)


class CreateSupplierInvoiceRequest(BaseModel):
    """Register an unpaid supplier invoice or supplier credit note onto 2400.

    Supply either ``lines`` (one or more cost lines) or the single-line
    shorthand fields ``type_code`` + ``gross_amount`` (with optional
    ``tax_code``, ``account_number`` and ``dimension_value_ids``).
    """

    party_id: int
    invoice_number: str = Field(min_length=1, max_length=128)
    invoice_date: date
    due_date: date
    payment_reference: str | None = Field(default=None, max_length=64)
    supplier_bank_account: str | None = Field(default=None, max_length=32)
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    exchange_rate: Decimal | None = Field(default=None, gt=0)
    exchange_rate_date: date | None = None
    is_credit_note: bool = False
    description: str | None = Field(default=None, max_length=255)
    # Multi-line payload (preferred for bills spanning several accounts or VAT rates).
    lines: list[SupplierInvoiceLineRequest] | None = Field(
        default=None, min_length=1, max_length=MAX_SUPPLIER_INVOICE_LINES
    )
    # Single-line shorthand when the whole bill belongs to one category.
    type_code: str | None = Field(default=None, min_length=1, max_length=64)
    gross_amount: Decimal | None = Field(default=None, gt=0)
    tax_code: str | None = Field(default=None, max_length=32)
    account_number: str | None = Field(default=None, max_length=32)
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)


class SupplierPaymentRequest(BaseModel):
    """Record a full or partial payment of a supplier invoice (or refund of a credit note)."""

    paid_on: date
    amount: Decimal = Field(gt=0)
    payment_method: PaymentMethod = PaymentMethod.BANK
    nok_paid_amount: Decimal | None = Field(default=None, gt=0)
    payment_exchange_rate: Decimal | None = Field(default=None, gt=0)


class SupplierInvoiceLineResponse(BaseModel):
    type_code: str | None
    type_label: str | None
    gross_amount: Decimal
    net_amount: Decimal
    vat_amount: Decimal
    account_number: str
    account_description: str
    tax_code: str | None
    description: str
    dimension_value_ids: list[int] = []
    currency_amount: Decimal | None = None


class SupplierPaymentResponse(BaseModel):
    voucher_id: int
    voucher_no: str
    paid_on: date
    amount: Decimal
    payment_account: str
    paid_nok: Decimal = Decimal("0.00")
    settled_nok: Decimal = Decimal("0.00")
    fx_gain_loss: Decimal = Decimal("0.00")


class SupplierAttachmentResponse(BaseModel):
    id: int
    filename: str
    content_type: str
    byte_size: int
    sha256: str


class SupplierInvoiceResponse(BaseModel):
    id: int
    company_id: int
    party_id: int
    supplier_name: str
    supplier_orgnr: str | None
    supplier_country: str = "NO"
    invoice_number: str
    invoice_date: date
    due_date: date
    payment_reference: str | None
    supplier_bank_account: str | None
    currency: str
    exchange_rate: Decimal
    exchange_rate_date: date | None
    gross_amount: Decimal
    net_total: Decimal
    vat_total: Decimal
    nok_net_total: Decimal
    nok_vat_total: Decimal
    nok_gross_total: Decimal
    is_credit_note: bool
    description: str
    voucher_id: int
    voucher_no: str
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime
    updated_at: datetime
    paid_amount: Decimal
    outstanding: Decimal
    paid_nok: Decimal
    outstanding_nok: Decimal
    payment_state: SupplierPaymentState
    overdue: bool
    reversed_by_voucher_id: int | None
    payments: list[SupplierPaymentResponse]
    lines: list[SupplierInvoiceLineResponse]
    attachments: list[SupplierAttachmentResponse]


class SupplierInvoiceListResponse(BaseModel):
    company_id: int
    unpaid_total: Decimal
    unpaid_count: int
    overdue_total: Decimal
    overdue_count: int
    items: list[SupplierInvoiceResponse]


def _label_for(type_code: str | None) -> str | None:
    if type_code is None:
        return None
    entry = CASH_FLOW_TYPES.get(type_code)
    return entry.label if entry is not None else None


def _invoice_response(
    invoice: SupplierInvoice,
    settlement: SupplierSettlement,
    *,
    attachments: list[Attachment] | None = None,
    created_by_name: str | None = None,
) -> SupplierInvoiceResponse:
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
            for a in attachments or []
        ],
    )


def _extract_lines(payload: CreateSupplierInvoiceRequest) -> list[SupplierInvoiceLineInput]:
    if payload.lines is not None:
        return [
            SupplierInvoiceLineInput(
                type_code=line.type_code,
                gross_amount=line.gross_amount,
                tax_code=line.tax_code,
                account_number=line.account_number,
                description=line.description,
                dimension_value_ids=tuple(line.dimension_value_ids),
            )
            for line in payload.lines
        ]
    if payload.type_code is not None and payload.gross_amount is not None:
        return [
            SupplierInvoiceLineInput(
                type_code=payload.type_code,
                gross_amount=payload.gross_amount,
                tax_code=payload.tax_code,
                account_number=payload.account_number,
                description=payload.description,
                dimension_value_ids=tuple(payload.dimension_value_ids),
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
) -> SupplierInvoiceListResponse:
    """List supplier invoices and credit notes (leverandørreskontro), with derived payment state.

    Returns open-payables headline totals (``unpaid_total``, ``unpaid_count``,
    ``overdue_total``, ``overdue_count``) alongside the filtered ``items``.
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
        sok=sok,
    )
    voucher_pks = [inv.transaction_pk for inv, _ in rows]
    attachments = await bilag_service.list_attachments(
        db, company=context.company, voucher_pks=voucher_pks
    )
    authors = await ledger_service._author_names(db, [inv.created_by_user_id for inv, _ in rows])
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
                created_by_name=(
                    authors.get(inv.created_by_user_id)
                    if inv.created_by_user_id is not None
                    else None
                ),
            )
            for inv, settlement in rows
        ],
    )


@router.post(
    "/companies/{company_id}/leverandorfakturaer",
    status_code=status.HTTP_201_CREATED,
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
    lines = _extract_lines(payload)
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
    attachments = await bilag_service.list_attachments(
        db, company=context.company, voucher_pks=[invoice.transaction_pk]
    )
    authors = await ledger_service._author_names(db, [invoice.created_by_user_id])
    return _invoice_response(
        invoice,
        settlement,
        attachments=attachments.get(invoice.transaction_pk, []),
        created_by_name=(
            authors.get(invoice.created_by_user_id)
            if invoice.created_by_user_id is not None
            else None
        ),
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
    invoice = await leverandor_service.get_supplier_invoice(
        db, company=context.company, supplier_invoice_id=supplier_invoice_id
    )
    content = await file.read()
    attachment = await bilag_service.attach_document(
        db,
        storage,
        company=context.company,
        transaction=invoice.transaction,
        content=content,
        filename=filename or file.filename or "bilag",
        uploaded_by_user_id=user.id,
    )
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
    attachments = await bilag_service.list_attachments(
        db, company=context.company, voucher_pks=[invoice.transaction_pk]
    )
    authors = await ledger_service._author_names(db, [invoice.created_by_user_id])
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
        created_by_name=(
            authors.get(invoice.created_by_user_id)
            if invoice.created_by_user_id is not None
            else None
        ),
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
    ``supplier_invoice_already_reversed``) or if any standing payments exist
    against it (409 ``supplier_invoice_has_payments``; reverse the payments in
    the cash-flow register first). Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    invoice, _, settlement = await leverandor_service.reverse_supplier_invoice(
        db,
        company=context.company,
        supplier_invoice_id=supplier_invoice_id,
        created_by_user_id=user.id,
    )
    attachments = await bilag_service.list_attachments(
        db, company=context.company, voucher_pks=[invoice.transaction_pk]
    )
    authors = await ledger_service._author_names(db, [invoice.created_by_user_id])
    return _invoice_response(
        invoice,
        settlement,
        attachments=attachments.get(invoice.transaction_pk, []),
        created_by_name=(
            authors.get(invoice.created_by_user_id)
            if invoice.created_by_user_id is not None
            else None
        ),
    )


# --- Supplier prepayments (forskuddsbetaling til leverandør) ---------------------


class CreateSupplierPrepaymentRequest(BaseModel):
    """Record a supplier advance payment on account 1480 (default) or 1570."""

    party_id: int
    payment_date: date
    amount: Decimal = Field(gt=0)
    prepayment_account_code: Literal["1480", "1570"] = "1480"
    payment_account_code: str = Field(default="1920", min_length=4, max_length=32)
    description: str | None = Field(default=None, max_length=255)
    reference: str | None = Field(default=None, max_length=128)


class ApplySupplierPrepaymentRequest(BaseModel):
    """Apply part or all of an open supplier prepayment against an unpaid 2400 invoice."""

    supplier_invoice_id: int
    amount: Decimal = Field(gt=0)
    applied_date: date


class ReversePrepaymentRequest(BaseModel):
    """Written reason required to reverse a supplier prepayment or application."""

    reason: str = Field(min_length=5, max_length=4000)


class SupplierPrepaymentApplicationResponse(BaseModel):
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


class SupplierPrepaymentResponse(BaseModel):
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
    applications: list[SupplierPrepaymentApplicationResponse]


class SupplierPrepaymentListResponse(BaseModel):
    company_id: int
    open_total: Decimal
    open_count: int
    items: list[SupplierPrepaymentResponse]


def _prepayment_response(view: PrepaymentView) -> SupplierPrepaymentResponse:
    return SupplierPrepaymentResponse(
        id=view.id,
        company_id=view.company_id,
        party_id=view.party_id,
        supplier_name=view.supplier_name,
        supplier_orgnr=view.supplier_orgnr,
        prepayment_account_code=view.prepayment_account_code,
        payment_account_code=view.payment_account_code,
        payment_date=view.payment_date,
        amount=view.amount,
        applied_amount=view.applied_amount,
        remaining_amount=view.remaining_amount,
        status=view.status,
        description=view.description,
        reference=view.reference,
        voucher_id=view.voucher_id,
        voucher_no=view.voucher_no,
        reversed_by_voucher_id=view.reversed_by_voucher_id,
        reversed_by_voucher_no=view.reversed_by_voucher_no,
        created_by_id=view.created_by_id,
        created_by_name=view.created_by_name,
        created_at=view.created_at,
        applications=[
            SupplierPrepaymentApplicationResponse(
                id=app.id,
                prepayment_id=app.prepayment_id,
                supplier_invoice_id=app.supplier_invoice_id,
                supplier_invoice_number=app.supplier_invoice_number,
                applied_amount=app.applied_amount,
                applied_date=app.applied_date,
                voucher_id=app.voucher_id,
                voucher_no=app.voucher_no,
                reversed_by_voucher_id=app.reversed_by_voucher_id,
                reversed_by_voucher_no=app.reversed_by_voucher_no,
                created_at=app.created_at,
            )
            for app in view.applications
        ],
    )


@router.get("/companies/{company_id}/leverandorfaktura/forskudd", openapi_extra=KEY_READ)
async def list_supplier_prepayments(
    context: CurrentCompany,
    db: DbSession,
    status_filter: Annotated[
        Literal["apen", "delvis_avregnet", "avregnet", "reversert", "alle"],
        Query(alias="status"),
    ] = "alle",
    party_id: Annotated[int | None, Query()] = None,
) -> SupplierPrepaymentListResponse:
    """List supplier advance payments (forskuddsbetalinger) with derived balances and applications.

    Each prepayment carries its derived ``applied_amount``, ``remaining_amount``,
    ``status`` (``apen``, ``delvis_avregnet``, ``avregnet``, or ``reversert``),
    and full list of invoice ``applications``. Filter optionally by ``status``
    or ``party_id``. Amounts are decimal strings. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items, summary = await prepayments_service.list_prepayments(
        db,
        company=context.company,
        party_id=party_id,
        status_filter=status_filter,
    )
    return SupplierPrepaymentListResponse(
        company_id=context.company.id,
        open_total=summary.open_total,
        open_count=summary.open_count,
        items=[_prepayment_response(v) for v in items],
    )


@router.post(
    "/companies/{company_id}/leverandorfaktura/forskudd",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre forskuddsbetaling til leverandør"),
)
async def create_supplier_prepayment(
    payload: CreateSupplierPrepaymentRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierPrepaymentResponse:
    """Record a VAT-free supplier advance payment (forskuddsbetaling til leverandør).

    Posts an immutable balanced voucher in journal ``KJOP`` on ``payment_date``:
    ``Debit 1480`` (Forskuddsbetaling til leverandører, default) or ``1570``
    carrying the supplier ``party_id``, ``Credit 1920`` (or another active bank
    account in the company's kontoplan). Enforces open financial year and
    monthly period locks on ``payment_date``.

    Refusals: 404 ``party_not_found``, 422 ``not_a_supplier``,
    ``invalid_supplier_prepayment``, 409 ``period_locked``,
    ``closed_financial_year``, ``inactive_account``. Needs ``ledger:write`` and
    ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await prepayments_service.record_prepayment(
        db,
        company=context.company,
        party_id=payload.party_id,
        payment_date=payload.payment_date,
        amount=payload.amount,
        prepayment_account_code=payload.prepayment_account_code,
        payment_account_code=payload.payment_account_code,
        description=payload.description,
        reference=payload.reference,
        created_by_user_id=user.id,
    )
    return _prepayment_response(view)


@router.post(
    "/companies/{company_id}/leverandorfaktura/forskudd/{prepayment_id}/avregn",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("avregne leverandørforskudd mot leverandørfaktura"),
)
async def apply_supplier_prepayment(
    prepayment_id: int,
    payload: ApplySupplierPrepaymentRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierPrepaymentResponse:
    """Apply part or all of a supplier prepayment against an unpaid 2400 supplier invoice.

    Posts an immutable VAT-free voucher in journal ``KJOP`` on ``applied_date``:
    ``Debit 2400`` (carrying the supplier ``party_id`` and
    ``settles_supplier_invoice_pk`` so the invoice's derived ``paid_amount`` and
    ``outstanding`` update automatically) / ``Credit 1480`` (or ``1570``, with
    supplier ``party_id``).

    Validates that both records belong to this company and the same supplier,
    neither is reversed, ``amount`` does not exceed the prepayment's
    ``remaining_amount`` or the invoice's ``outstanding``, and the period is
    unlocked. Refusals: 404 ``supplier_prepayment_not_found`` /
    ``supplier_invoice_not_found``, 422 ``prepayment_supplier_mismatch`` /
    ``prepayment_exceeds_remaining`` / ``payment_exceeds_outstanding``, 409
    ``prepayment_already_reversed`` / ``supplier_invoice_not_payable`` /
    ``period_locked``. Needs ``ledger:write`` and ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view, _ = await prepayments_service.apply_prepayment(
        db,
        company=context.company,
        prepayment_id=prepayment_id,
        supplier_invoice_id=payload.supplier_invoice_id,
        amount=payload.amount,
        applied_date=payload.applied_date,
        created_by_user_id=user.id,
    )
    return _prepayment_response(view)


@router.post(
    "/companies/{company_id}/leverandorfaktura/forskudd/{prepayment_id}/avregninger/{application_id}/reverser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("reversere avregning av leverandørforskudd"),
)
async def reverse_supplier_prepayment_application(
    prepayment_id: int,
    application_id: int,
    payload: ReversePrepaymentRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierPrepaymentResponse:
    """Reverse one prepayment application via ``posting.build_reversal`` with a written reason.

    Posts a mirror voucher in journal ``KJOP`` on the application's original
    posting date (restoring both the prepayment's ``remaining_amount`` and the
    supplier invoice's ``outstanding`` balance), enforces period locks, and
    records ``reason`` in ``VoucherExplanation``.

    Refusals: 404 ``supplier_prepayment_not_found`` /
    ``supplier_prepayment_application_not_found``, 409
    ``prepayment_application_already_reversed`` / ``period_locked`` /
    ``closed_financial_year``, 422 ``invalid_supplier_prepayment``. Needs
    ``ledger:write`` and ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await prepayments_service.reverse_application(
        db,
        company=context.company,
        prepayment_id=prepayment_id,
        application_id=application_id,
        reason=payload.reason,
        created_by_user_id=user.id,
    )
    return _prepayment_response(view)


@router.post(
    "/companies/{company_id}/leverandorfaktura/forskudd/{prepayment_id}/reverser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("reversere forskuddsbetaling til leverandør"),
)
async def reverse_supplier_prepayment(
    prepayment_id: int,
    payload: ReversePrepaymentRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierPrepaymentResponse:
    """Reverse a supplier prepayment via ``posting.build_reversal`` with a written reason.

    Refuses with 409 ``prepayment_has_applications`` if any non-reversed invoice
    applications still stand against this prepayment (reverse the applications
    first). Enforces period locks and open financial years on the original
    voucher date and stores ``reason`` in ``VoucherExplanation``.

    Refusals: 404 ``supplier_prepayment_not_found``, 409
    ``prepayment_has_applications`` / ``prepayment_already_reversed`` /
    ``period_locked`` / ``closed_financial_year``, 422
    ``invalid_supplier_prepayment``. Needs ``ledger:write`` and ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await prepayments_service.reverse_prepayment(
        db,
        company=context.company,
        prepayment_id=prepayment_id,
        reason=payload.reason,
        created_by_user_id=user.id,
    )
    return _prepayment_response(view)


# --- Foreign-currency rate lookup & year-end FX revaluation (valutavurdering) ----


class SupplierExchangeRateResponse(BaseModel):
    """Norges Bank published midkurs (NOK per 1 unit of foreign currency)."""

    currency_code: str
    quoted_on: date
    exchange_rate: Decimal


class FxClosingRateResponse(BaseModel):
    """Closing exchange rate applied for one foreign currency on ``as_of_date``."""

    currency: str
    closing_rate: Decimal
    quoted_on: date
    source: Literal["norges_bank", "manuell"]


class FxRevaluationItemResponse(BaseModel):
    """One open foreign-currency receivable (1500) or payable (2400) item."""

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


class FxRevaluationVoucherLineResponse(BaseModel):
    """One balanced double-entry line in the year-end FX revaluation voucher."""

    account_number: str
    account_description: str
    party_id: int | None
    party_name: str | None
    description: str
    debit: Decimal
    credit: Decimal


class FxRevaluationPreviewResponse(BaseModel):
    """Read-only preview of unrealized FX gains (8060) and losses (8160) per closing date."""

    company_id: int
    as_of_date: date
    closing_rates: list[FxClosingRateResponse]
    items: list[FxRevaluationItemResponse]
    total_unrealized_gain: Decimal
    total_unrealized_loss: Decimal
    net_fx_effect: Decimal
    total_debit: Decimal
    total_credit: Decimal
    lines: list[FxRevaluationVoucherLineResponse]
    warnings: list[str]


class PostFxRevaluationRequest(BaseModel):
    """Post a single balanced VAT-free year-end FX revaluation voucher on ``as_of_date``."""

    as_of_date: date
    rates: dict[str, Decimal] | None = None
    description: str | None = Field(default=None, max_length=255)


class FxRevaluationBookedResponse(FxRevaluationPreviewResponse):
    """Posted year-end FX revaluation voucher plus its full item breakdown."""

    voucher_id: int
    voucher_no: str
    journal_id: str
    voucher_type: str
    description: str


def _revaluation_preview_response(
    company_id: int, preview: FxRevaluationPreview
) -> FxRevaluationPreviewResponse:
    return FxRevaluationPreviewResponse(
        company_id=company_id,
        as_of_date=preview.as_of_date,
        closing_rates=[
            FxClosingRateResponse(
                currency=r.currency,
                closing_rate=r.closing_rate,
                quoted_on=r.quoted_on,
                source=r.source,
            )
            for r in preview.closing_rates
        ],
        items=[
            FxRevaluationItemResponse(
                kind=item.kind,
                account_number=item.account_number,
                document_id=item.document_id,
                document_number=item.document_number,
                document_date=item.document_date,
                party_id=item.party_id,
                party_name=item.party_name,
                is_credit_note=item.is_credit_note,
                currency=item.currency,
                open_foreign_amount=item.open_foreign_amount,
                carrying_rate=item.carrying_rate,
                carrying_nok=item.carrying_nok,
                closing_rate=item.closing_rate,
                closing_nok=item.closing_nok,
                unrealized_gain=item.unrealized_gain,
                unrealized_loss=item.unrealized_loss,
                fx_difference=item.fx_difference,
            )
            for item in preview.items
        ],
        total_unrealized_gain=preview.total_unrealized_gain,
        total_unrealized_loss=preview.total_unrealized_loss,
        net_fx_effect=preview.net_fx_effect,
        total_debit=preview.total_debit,
        total_credit=preview.total_credit,
        lines=[
            FxRevaluationVoucherLineResponse(
                account_number=ln.account_number,
                account_description=ln.account_description,
                party_id=ln.party_id,
                party_name=ln.party_name,
                description=ln.description,
                debit=ln.debit,
                credit=ln.credit,
            )
            for ln in preview.lines
        ],
        warnings=list(preview.warnings),
    )


def _revaluation_booked_response(
    company_id: int, booked: FxRevaluationBooked
) -> FxRevaluationBookedResponse:
    base = _revaluation_preview_response(company_id, booked.preview)
    return FxRevaluationBookedResponse(
        **base.model_dump(),
        voucher_id=booked.voucher_id,
        voucher_no=booked.voucher_no,
        journal_id=booked.journal_id,
        voucher_type=booked.voucher_type,
        description=booked.description,
    )


@router.get(
    "/companies/{company_id}/leverandorfaktura/valutakurs",
    summary="Hent valutakurs fra Norges Bank",
    openapi_extra=KEY_READ,
)
async def get_supplier_exchange_rate(
    context: CurrentCompany,
    valuta: Annotated[str, Query(min_length=3, max_length=3)],
    dato: Annotated[date | None, Query()] = None,
) -> SupplierExchangeRateResponse:
    """Look up Norges Bank's published midkurs for foreign-currency supplier invoices.

    Returns NOK per 1 unit of ``valuta`` on or before ``dato`` (defaulting to
    today in Norway), automatically looking back up to 10 days over weekends
    and Norwegian public holidays and dividing out Norges Bank's ``UNIT_MULT``
    (e.g. JPY and ISK quoted per 100 units).

    Refusals: 422 ``unsupported_currency`` for unknown currency codes, and 502
    ``exchange_rate_unavailable`` when Norges Bank cannot be reached or has no
    published rate around ``dato``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rate = await faktura_service.lookup_exchange_rate(
        valuta, on=dato or leverandor_service.today_in_norway()
    )
    return SupplierExchangeRateResponse(
        currency_code=rate.currency_code,
        quoted_on=rate.quoted_on,
        exchange_rate=rate.kroner_per_unit,
    )


@router.get(
    "/companies/{company_id}/leverandorfaktura/valutavurdering",
    summary="Forhåndsvis årsavslutning: valutavurdering",
    openapi_extra=KEY_READ,
)
async def preview_fx_revaluation_endpoint(
    context: CurrentCompany,
    db: DbSession,
    as_of_date: Annotated[date | None, Query()] = None,
) -> FxRevaluationPreviewResponse:
    """Preview year-end unrealized FX revaluation (regnskapsloven § 5-9) without posting.

    Scans all open foreign-currency customer invoices (``1500 Kundefordringer``)
    and open foreign-currency supplier invoices/credit notes (``2400 Leverandørgjeld``)
    as of ``as_of_date`` (defaulting to ``YYYY-12-31`` of the current year),
    fetches Norges Bank's closing midkurs per currency, compares carrying NOK
    against closing-date NOK per open item, and separates gross unrealized FX
    gain (``8060 Valutagevinst``, Cr) from gross unrealized FX loss
    (``8160 Valutatap``, Dr), VAT-free.

    Read-only: writes nothing to the database. Also surfaces period-lock,
    closed-year, and duplicate-revaluation warnings. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    closing_date = as_of_date or date(leverandor_service.today_in_norway().year, 12, 31)
    preview = await revaluation_service.preview_fx_revaluation(
        db,
        company=context.company,
        as_of_date=closing_date,
    )
    return _revaluation_preview_response(context.company.id, preview)


@router.post(
    "/companies/{company_id}/leverandorfaktura/valutavurdering",
    status_code=status.HTTP_201_CREATED,
    summary="Bokfør årsavslutning: valutavurdering",
    openapi_extra=key_post("bokføre valutavurdering"),
)
async def post_fx_revaluation_endpoint(
    payload: PostFxRevaluationRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FxRevaluationBookedResponse:
    """Post a single balanced VAT-free year-end FX revaluation voucher (regnskapsloven § 5-9).

    Revalues all open foreign-currency customer receivables (``1500``) and
    supplier payables/credit notes (``2400``) as of ``as_of_date`` using
    caller-supplied ``rates`` (optional ``{ISO_CODE: nok_per_unit}`` dict) and
    Norges Bank's published closing midkurs for any remaining currencies.

    Posts one immutable VAT-free voucher in journal ``BILAG`` with
    ``voucher_type="valutavurdering"``: each open item with a non-zero NOK
    difference adjusts ``1500`` or ``2400`` (with its counterparty ``party_id``
    and without altering invoice payment status), with gross unrealized gains
    credited to ``8060 Valutagevinst`` and gross unrealized losses debited to
    ``8160 Valutatap``. Enforces financial-year and monthly period locks, and
    can be undone via standard voucher reversal
    (``POST /api/v1/companies/{company_id}/cashflow/{voucher_id}/reversal``).

    Refusals: 422 ``invalid_supplier_invoice`` when there are no unrealized FX
    differences to book, 422 ``unsupported_currency`` / ``invalid_exchange_rate``,
    502 ``exchange_rate_unavailable``, 409 ``period_locked`` /
    ``closed_financial_year``, 403 ``permission_denied``. Needs ``ledger:write``
    and ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    booked = await revaluation_service.post_fx_revaluation(
        db,
        company=context.company,
        as_of_date=payload.as_of_date,
        rates=payload.rates,
        description=payload.description,
        created_by_user_id=user.id,
        agent_key_id=context.agent_key.id if context.agent_key is not None else None,
    )
    return _revaluation_booked_response(context.company.id, booked)
