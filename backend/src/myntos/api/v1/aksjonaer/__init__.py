"""Aksjeeierbok (shareholder register) and Aksjonærregisteroppgaven (RF-1086) endpoints.

Every Norwegian aksjeselskap (AS / ASA) must keep an aksjeeierbok (aksjeloven
§ 4-5) and file Aksjonærregisteroppgaven (RF-1086) to Skatteetaten by 31 January
each year through an end-user system (Skatteetaten retired the altinn.no web
form in June 2026).

Submission uses Maskinporten + Altinn 3 systembruker (no ID-porten session
required at send time, because the company approves Myntos once in Altinn).
Writes to the register are ``key_write``; calls that talk to Skatteetaten
(``/prefill`` and ``/send``) are ``key_send`` so an agent key always waits for
a person's confirmation on ``/godkjenning/`` before anything leaves Myntos
(docs/agents-and-api.md rule 5).
"""

from __future__ import annotations

from fastapi import APIRouter

from myntos.auth.maskinporten.client import get_token_provider as get_token_provider
from myntos.core.clock import oslo_today as _today

from . import filing, prefill_docs, register
from .filing import (
    get_aksjonaer_filing,
    get_aksjonaer_filing_document,
    send_aksjonaer,
)
from .helpers import (
    _codes_response,
    _contact_role_default,
    _default_year,
    _event_response,
    _failed_submission,
    _filing_response,
    _finding,
    _holdings_by_holder,
    _register_prefill_response,
    _role_to_response,
    _share_class_response,
    _shareholder_response,
    _snapshot,
    _snapshot_str,
    _YearQuery,
    is_submission_available,
    logger,
)
from .prefill_docs import (
    download_aksjeeierbok_pdf,
    fetch_aksjonaer_from_register,
    fetch_aksjonaer_prefill,
    import_aksjonaer_xml,
    preview_aksjonaer_xml,
)
from .register import (
    create_share_class,
    create_share_event,
    create_shareholder,
    delete_share_class,
    delete_share_event,
    delete_shareholder,
    get_aksjonaer_year,
    update_share_class,
    update_shareholder,
)
from .schemas import (
    AksjonaerCodesResponse,
    AksjonaerFilingDocumentResponse,
    AksjonaerFilingResponse,
    AksjonaerYearResponse,
    BookedDividendHintResponse,
    ClassSnapshotResponse,
    CreateEventLineBody,
    CreateShareClassBody,
    CreateShareEventBody,
    CreateShareholderBody,
    FindingResponse,
    PrefillBody,
    PrefillResultResponse,
    RegisterPrefillBody,
    RegisterPrefillImportResponse,
    RegisterPrefillResponse,
    RegisterRoleCandidateResponse,
    SendAksjonaerBody,
    ShareClassResponse,
    ShareClassYearResponse,
    ShareEventLineResponse,
    ShareEventResponse,
    ShareholderHoldingResponse,
    ShareholderResponse,
    UpdateShareClassBody,
    UpdateShareholderBody,
)

router = APIRouter()
router.include_router(register.router)
router.include_router(prefill_docs.router)
router.include_router(filing.router)

__all__ = [
    "AksjonaerCodesResponse",
    "AksjonaerFilingDocumentResponse",
    "AksjonaerFilingResponse",
    "AksjonaerYearResponse",
    "BookedDividendHintResponse",
    "ClassSnapshotResponse",
    "CreateEventLineBody",
    "CreateShareClassBody",
    "CreateShareEventBody",
    "CreateShareholderBody",
    "FindingResponse",
    "PrefillBody",
    "PrefillResultResponse",
    "RegisterPrefillBody",
    "RegisterPrefillImportResponse",
    "RegisterPrefillResponse",
    "RegisterRoleCandidateResponse",
    "SendAksjonaerBody",
    "ShareClassResponse",
    "ShareClassYearResponse",
    "ShareEventLineResponse",
    "ShareEventResponse",
    "ShareholderHoldingResponse",
    "ShareholderResponse",
    "UpdateShareClassBody",
    "UpdateShareholderBody",
    "_YearQuery",
    "_codes_response",
    "_contact_role_default",
    "_default_year",
    "_event_response",
    "_failed_submission",
    "_filing_response",
    "_finding",
    "_holdings_by_holder",
    "_register_prefill_response",
    "_role_to_response",
    "_share_class_response",
    "_shareholder_response",
    "_snapshot",
    "_snapshot_str",
    "_today",
    "create_share_class",
    "create_share_event",
    "create_shareholder",
    "delete_share_class",
    "delete_share_event",
    "delete_shareholder",
    "download_aksjeeierbok_pdf",
    "fetch_aksjonaer_from_register",
    "fetch_aksjonaer_prefill",
    "get_aksjonaer_filing",
    "get_aksjonaer_filing_document",
    "get_aksjonaer_year",
    "get_token_provider",
    "import_aksjonaer_xml",
    "is_submission_available",
    "logger",
    "preview_aksjonaer_xml",
    "router",
    "send_aksjonaer",
    "update_share_class",
    "update_shareholder",
]
