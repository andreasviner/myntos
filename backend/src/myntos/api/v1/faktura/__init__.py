"""Fakturering: writing, issuing and crediting a salgsdokument.

The shape of this API follows the document's lifecycle rather than CRUD, because
the document's lifecycle is what the law describes. A draft can be written,
changed and thrown away freely. Issuing is one irreversible call. After it there
is no PATCH and no DELETE, only ``/kreditnota``, which is not an API design
preference but bokføringsforskriften § 5-2-7.

``POST /faktura/{id}/innbetalinger`` is the customer paying: a voucher of its
own, weeks after the invoice, booked from what the bank statement says. It is
never assumed on the due date (:mod:`myntos.domain.faktura.payments`), and
every document says what it has been paid and what is left.

``GET /faktura/{id}/kontroll`` exists so the interface can show what still stands
between a draft and a lawful invoice *before* the user commits. Issuing checks the
same rules and refuses; the difference is that this one is safe to call on every
keystroke and answers with the list rather than an error.

``POST /faktura/forslag`` and ``POST /faktura/linjeforslag`` are the two routes
here that talk to a model. They store nothing and post nothing: the first turns
whatever the seller pastes, a sentence about the sale or the customer's e-mail
with their invoice details, into a proposed buyer, terms and lines; the second
asks for the lines alone. The user then edits, saves and issues the result by
hand like anything typed. Both answer 200 with nothing proposed when no model is
configured or none answers, because a form that cannot be filled in by hand
when the model is down would be a worse trade than never asking.

The two download routes serve the two documents this produces. ``/ehf`` is the
e-invoice (the legally required format for a sale to another bokføringspliktig
from 1 January 2027), served exactly as it was frozen at issue. ``/pdf`` is the
readable copy, which is also filed in the bilag archive so it survives
independently of this endpoint.
"""

from __future__ import annotations

from fastapi import APIRouter

from . import documents, lifecycle, payments, recurring, recurring_setup, settings
from .documents import (
    check_faktura,
    copy_faktura,
    create_faktura,
    delete_faktura,
    download_ehf,
    download_pdf,
    get_faktura,
    list_faktura,
    update_faktura,
)
from .helpers import (
    _OSLO,
    _faktura_response,
    _line_response,
    _number_series_response,
    _oslo_today,
    _peppol_setup_required,
    _recurring_response,
    _settled_faktura_response,
    _violation_response,
    logger,
)
from .lifecycle import (
    change_faktura_date,
    change_faktura_due_date,
    credit_faktura,
    issue_faktura,
    preview_change_faktura_date,
)
from .payments import (
    register_credit_note_refund,
    register_payment,
    reverse_all_payments,
    reverse_payment,
)
from .recurring import (
    configure_fast_faktura_automatisering,
    create_fast_faktura,
    delete_fast_faktura,
    execute_fast_faktura,
    generate_due_faste_fakturaer,
    generate_fast_faktura,
    list_fast_faktura_historikk,
    list_faste_fakturaer,
    preview_fast_faktura,
    preview_fast_faktura_payload,
    preview_fast_faktura_payload_pdf,
    preview_fast_faktura_pdf,
    update_fast_faktura,
)
from .recurring_schemas import (
    CreateRecurringInvoiceRequest,
    ExecuteRecurringResponse,
    GenerateRecurringResponse,
    RecurringAutomationRequest,
    RecurringDeliveryPreviewResponse,
    RecurringInvoiceResponse,
    RecurringPreviewRequest,
    RecurringPreviewResponse,
    RecurringRunResponse,
    RecurringSetupResponse,
    RecurringUpcomingRunResponse,
    UpdateRecurringInvoiceRequest,
    UpdateRecurringSetupRequest,
)
from .recurring_setup import (
    get_faste_fakturaer_oppsett,
    update_faste_fakturaer_oppsett,
)
from .schemas import (
    ChangeDueDateRequest,
    ChangeInvoiceDatePreviewResponse,
    ChangeInvoiceDateRequest,
    ChangeInvoiceDateResponse,
    CreateFakturaRequest,
    CreditNoteRefundResponse,
    CreditNoteRequest,
    ExchangeRateResponse,
    FakturaCatalogueResponse,
    FakturaResponse,
    InvoiceAttachmentSummaryResponse,
    InvoicePaymentResponse,
    InvoiceSeriesResponse,
    IssueFakturaRequest,
    LinePayload,
    LineResponse,
    LogoResponse,
    NextNumberResponse,
    PdfStyleResponse,
    RegisterCreditNoteRefundRequest,
    RegisterPaymentRequest,
    SalesTaxOptionResponse,
    TaxSubtotalResponse,
    UnitResponse,
    UpdateFakturaRequest,
    UpdateInvoiceSeriesRequest,
    UpdateLogoLayoutRequest,
    UpdatePdfStyleRequest,
    ViolationResponse,
)
from .settings import (
    catalogue,
    delete_faktura_logo,
    get_exchange_rate,
    get_faktura_logo,
    get_number_series,
    next_number,
    preview_faktura_pdf_style,
    update_faktura_logo_layout,
    update_faktura_pdf_style,
    update_number_series,
    upload_faktura_logo,
)

router = APIRouter()
# Literal /faktura/* routes (logo, utseende, nummerserie, neste-nummer, valutakurs)
# MUST be mounted before /faktura/{document_id}.
router.include_router(settings.router)
router.include_router(documents.router)
router.include_router(lifecycle.router)
router.include_router(payments.router)
# Literal /faste-fakturaer/oppsett MUST be mounted before /faste-fakturaer/{recurring_id}.
router.include_router(recurring_setup.router)
router.include_router(recurring.router)

__all__ = [
    "_OSLO",
    "ChangeDueDateRequest",
    "ChangeInvoiceDatePreviewResponse",
    "ChangeInvoiceDateRequest",
    "ChangeInvoiceDateResponse",
    "CreateFakturaRequest",
    "CreateRecurringInvoiceRequest",
    "CreditNoteRefundResponse",
    "CreditNoteRequest",
    "ExchangeRateResponse",
    "ExecuteRecurringResponse",
    "FakturaCatalogueResponse",
    "FakturaResponse",
    "GenerateRecurringResponse",
    "InvoiceAttachmentSummaryResponse",
    "InvoicePaymentResponse",
    "InvoiceSeriesResponse",
    "IssueFakturaRequest",
    "LinePayload",
    "LineResponse",
    "LogoResponse",
    "NextNumberResponse",
    "PdfStyleResponse",
    "RecurringAutomationRequest",
    "RecurringDeliveryPreviewResponse",
    "RecurringInvoiceResponse",
    "RecurringPreviewRequest",
    "RecurringPreviewResponse",
    "RecurringRunResponse",
    "RecurringSetupResponse",
    "RecurringUpcomingRunResponse",
    "RegisterCreditNoteRefundRequest",
    "RegisterPaymentRequest",
    "SalesTaxOptionResponse",
    "TaxSubtotalResponse",
    "UnitResponse",
    "UpdateFakturaRequest",
    "UpdateInvoiceSeriesRequest",
    "UpdateLogoLayoutRequest",
    "UpdatePdfStyleRequest",
    "UpdateRecurringInvoiceRequest",
    "UpdateRecurringSetupRequest",
    "ViolationResponse",
    "_faktura_response",
    "_line_response",
    "_number_series_response",
    "_oslo_today",
    "_peppol_setup_required",
    "_recurring_response",
    "_settled_faktura_response",
    "_violation_response",
    "catalogue",
    "change_faktura_date",
    "change_faktura_due_date",
    "check_faktura",
    "configure_fast_faktura_automatisering",
    "copy_faktura",
    "create_faktura",
    "create_fast_faktura",
    "credit_faktura",
    "delete_faktura",
    "delete_faktura_logo",
    "delete_fast_faktura",
    "download_ehf",
    "download_pdf",
    "execute_fast_faktura",
    "generate_due_faste_fakturaer",
    "generate_fast_faktura",
    "get_exchange_rate",
    "get_faktura",
    "get_faktura_logo",
    "get_faste_fakturaer_oppsett",
    "get_number_series",
    "issue_faktura",
    "list_faktura",
    "list_fast_faktura_historikk",
    "list_faste_fakturaer",
    "logger",
    "next_number",
    "preview_change_faktura_date",
    "preview_faktura_pdf_style",
    "preview_fast_faktura",
    "preview_fast_faktura_payload",
    "preview_fast_faktura_payload_pdf",
    "preview_fast_faktura_pdf",
    "register_credit_note_refund",
    "register_payment",
    "reverse_all_payments",
    "reverse_payment",
    "router",
    "update_faktura",
    "update_faktura_logo_layout",
    "update_faktura_pdf_style",
    "update_fast_faktura",
    "update_faste_fakturaer_oppsett",
    "update_number_series",
    "upload_faktura_logo",
]
