"""Customer document portal, EEA outbound document email, pakkseddel PDFs,
invoice extra attachments, customer groups, mass draft invoicing, scheduled
auto-purring plans, and debt-collection (inkasso) hand-off exports.

Two routers are combined into :data:`router`:

1. ``company_router`` (tag ``utsendelse``) under
   ``/companies/{company_id}/utsendelse/...``, authenticated via
   :data:`CurrentCompany` with strict ``company_id`` isolation and explicit
   agent key scopes (``KEY_READ``, ``key_write``, ``key_post``, ``key_send``).
2. ``public_router`` (tag ``vis_dokument``) under ``/vis-dokument/{token}...``,
   serving unauthenticated, token-authenticated customer portal views, PDF
   downloads, and online quote acceptance/decline actions. Closed to agent keys
   (no ``openapi_extra`` scope; documented for ``_NOT_FOR_AGENTS``).
"""

from __future__ import annotations

from fastapi import APIRouter

from . import delivery, mass_purring
from .delivery import (
    create_delingslenke,
    delete_faktura_vedlegg,
    download_faktura_pakkseddel,
    download_faktura_vedlegg,
    download_tilbud_pakkseddel,
    get_epost_status,
    list_delingslenker,
    list_epost_logg,
    list_faktura_vedlegg,
    revoke_delingslenke,
    send_dokument_epost,
    upload_faktura_vedlegg,
)
from .helpers import (
    _email_log_response,
    _extra_attachment_response,
    _group_response,
    _link_is_active,
    _plan_response,
    _public_view_response,
    _share_link_response,
)
from .mass_purring import (
    add_kundegruppe_medlemmer,
    create_kundegruppe,
    create_massefaktura_utkast,
    delete_kundegruppe,
    export_inkasso_pakke,
    get_kundegruppe,
    get_purreplan,
    list_kundegrupper,
    preview_forfalte_purringer,
    remove_kundegruppe_medlem,
    run_forfalte_purringer,
    update_kundegruppe,
    update_purreplan,
)
from .public_portal import (
    download_shared_pdf,
    download_shared_vedlegg,
    get_shared_document,
    public_router,
    respond_shared_quote,
)
from .schemas import (
    AddGroupMembersRequest,
    AutoPurringPlanResponse,
    AutoPurringPreviewResponse,
    CreateCustomerGroupRequest,
    CreatedAutoPurringResponse,
    CreatedShareLinkResponse,
    CreateShareLinkRequest,
    CustomerGroupMemberResponse,
    CustomerGroupResponse,
    DocumentEmailLogResponse,
    DueAutoPurringItemResponse,
    EeaEmailStatusResponse,
    InkassoCaseResponse,
    InkassoExportRequest,
    InkassoExportResponse,
    InkassoReminderHistoryResponse,
    InvoiceExtraAttachmentResponse,
    MassInvoiceDraftItem,
    MassInvoiceLinePayload,
    MassInvoiceRequest,
    MassInvoiceResponse,
    PublicBuyerResponse,
    PublicDocumentResponse,
    PublicExtraAttachmentResponse,
    PublicLineResponse,
    PublicQuoteRespondRequest,
    PublicSellerResponse,
    PublicSubtotalResponse,
    RunAutoPurringRequest,
    RunAutoPurringResponse,
    SendDocumentEmailRequest,
    SendDocumentEmailResponse,
    ShareLinkResponse,
    UpdateAutoPurringPlanRequest,
    UpdateCustomerGroupRequest,
)

company_router = APIRouter()
company_router.include_router(delivery.router)
company_router.include_router(mass_purring.router)

router = APIRouter()
router.include_router(company_router)
router.include_router(public_router)

__all__ = [
    "AddGroupMembersRequest",
    "AutoPurringPlanResponse",
    "AutoPurringPreviewResponse",
    "CreateCustomerGroupRequest",
    "CreateShareLinkRequest",
    "CreatedAutoPurringResponse",
    "CreatedShareLinkResponse",
    "CustomerGroupMemberResponse",
    "CustomerGroupResponse",
    "DocumentEmailLogResponse",
    "DueAutoPurringItemResponse",
    "EeaEmailStatusResponse",
    "InkassoCaseResponse",
    "InkassoExportRequest",
    "InkassoExportResponse",
    "InkassoReminderHistoryResponse",
    "InvoiceExtraAttachmentResponse",
    "MassInvoiceDraftItem",
    "MassInvoiceLinePayload",
    "MassInvoiceRequest",
    "MassInvoiceResponse",
    "PublicBuyerResponse",
    "PublicDocumentResponse",
    "PublicExtraAttachmentResponse",
    "PublicLineResponse",
    "PublicQuoteRespondRequest",
    "PublicSellerResponse",
    "PublicSubtotalResponse",
    "RunAutoPurringRequest",
    "RunAutoPurringResponse",
    "SendDocumentEmailRequest",
    "SendDocumentEmailResponse",
    "ShareLinkResponse",
    "UpdateAutoPurringPlanRequest",
    "UpdateCustomerGroupRequest",
    "_email_log_response",
    "_extra_attachment_response",
    "_group_response",
    "_link_is_active",
    "_plan_response",
    "_public_view_response",
    "_share_link_response",
    "add_kundegruppe_medlemmer",
    "company_router",
    "create_delingslenke",
    "create_kundegruppe",
    "create_massefaktura_utkast",
    "delete_faktura_vedlegg",
    "delete_kundegruppe",
    "download_faktura_pakkseddel",
    "download_faktura_vedlegg",
    "download_shared_pdf",
    "download_shared_vedlegg",
    "download_tilbud_pakkseddel",
    "export_inkasso_pakke",
    "get_epost_status",
    "get_kundegruppe",
    "get_purreplan",
    "get_shared_document",
    "list_delingslenker",
    "list_epost_logg",
    "list_faktura_vedlegg",
    "list_kundegrupper",
    "preview_forfalte_purringer",
    "public_router",
    "remove_kundegruppe_medlem",
    "respond_shared_quote",
    "revoke_delingslenke",
    "router",
    "run_forfalte_purringer",
    "send_dokument_epost",
    "update_kundegruppe",
    "update_purreplan",
    "upload_faktura_vedlegg",
]
