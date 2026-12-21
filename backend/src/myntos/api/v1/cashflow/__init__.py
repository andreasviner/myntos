"""The cash-flow register: money in, money out, and the bilag behind it.

Three things a user supplies per payment (the amount that moved, the date, and
**what it was for**), and one they may supply, the PDF. Everything else is
derived: the account, the VAT code and rate, the double entry, the bilagsnummer.

The type is not decoration. It decides which account the amount lands on, and
through that account which næringsspesifikasjon post it reaches in the
skattemelding; and it decides the VAT code the MVA-melding aggregates over.
That is why :func:`catalogue` returns the catalogue with its notes attached: the
user has to be able to see the assumption before accepting it.

Entries are posted immediately and are therefore immutable, which is what
bokføringsloven expects and what leaves an auditor able to see both an error and
its correction. Two endpoints act on that: :func:`reverse` for a payment that
should not have been recorded at all, and :func:`edit_entry` for one whose
details were wrong, which reverses and re-posts in a single transaction so the
user gets an edit and the ledger keeps its history.
"""

from __future__ import annotations

from fastapi import APIRouter

from . import catalog, documents, entries, imports
from .catalog import catalogue, company_catalogue
from .documents import (
    check_duplicate_documents,
    document_thumbnail,
    download_document,
    remove_document,
    upload_document,
)
from .entries import (
    edit_composite,
    edit_entry,
    list_entries,
    record_composite,
    record_entry,
    reverse,
    summary,
)
from .helpers import (
    _OSLO,
    _attachment_response,
    _cash_flow_response,
    _cashflow_import_response,
    _composite_parts,
    _label_for,
    _oslo_today,
    _part_response,
    _removed_attachment_response,
    _row_inputs,
    _via,
    duplicate_match_response,
)
from .imports import (
    download_import_template_xlsx,
    import_cashflow_entries,
    import_cashflow_reviewed_rows,
    preview_cashflow_import,
    preview_cashflow_import_rows,
)
from .schemas import (
    AttachmentResponse,
    CashFlowImportResponse,
    CashFlowImportRowRequest,
    CashFlowImportRowResponse,
    CashFlowImportRowsRequest,
    CashFlowPartResponse,
    CashFlowResponse,
    CashFlowTypeResponse,
    CatalogueAccountResponse,
    CatalogueResponse,
    CompanyCatalogueResponse,
    CompositeLineRequest,
    CreateCashFlowRequest,
    CreateCompositeRequest,
    DuplicateDocumentCheckRequest,
    DuplicateDocumentCheckResponse,
    DuplicateDocumentMatchResponse,
    RemoveAttachmentRequest,
    RemovedAttachmentResponse,
    SummaryResponse,
    TaxCodeResponse,
    TypeTotalResponse,
)

router = APIRouter()
router.include_router(catalog.router)
router.include_router(entries.router)
router.include_router(documents.router)
router.include_router(imports.router)

__all__ = [
    "_OSLO",
    "AttachmentResponse",
    "CashFlowImportResponse",
    "CashFlowImportRowRequest",
    "CashFlowImportRowResponse",
    "CashFlowImportRowsRequest",
    "CashFlowPartResponse",
    "CashFlowResponse",
    "CashFlowTypeResponse",
    "CatalogueAccountResponse",
    "CatalogueResponse",
    "CompanyCatalogueResponse",
    "CompositeLineRequest",
    "CreateCashFlowRequest",
    "CreateCompositeRequest",
    "DuplicateDocumentCheckRequest",
    "DuplicateDocumentCheckResponse",
    "DuplicateDocumentMatchResponse",
    "RemoveAttachmentRequest",
    "RemovedAttachmentResponse",
    "SummaryResponse",
    "TaxCodeResponse",
    "TypeTotalResponse",
    "_attachment_response",
    "_cash_flow_response",
    "_cashflow_import_response",
    "_composite_parts",
    "_label_for",
    "_oslo_today",
    "_part_response",
    "_removed_attachment_response",
    "_row_inputs",
    "_via",
    "catalogue",
    "check_duplicate_documents",
    "company_catalogue",
    "document_thumbnail",
    "download_document",
    "download_import_template_xlsx",
    "duplicate_match_response",
    "edit_composite",
    "edit_entry",
    "import_cashflow_entries",
    "import_cashflow_reviewed_rows",
    "list_entries",
    "preview_cashflow_import",
    "preview_cashflow_import_rows",
    "record_composite",
    "record_entry",
    "remove_document",
    "reverse",
    "router",
    "summary",
    "upload_document",
]
