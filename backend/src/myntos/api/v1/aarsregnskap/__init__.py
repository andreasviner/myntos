"""Årsregnskap til Regnskapsregisteret (Brønnøysundregistrene, RR-0002) API routes.

Supports both submission paths allowed by Brønnøysundregistrene's Altinn 3 app
``brg/aarsregnskap-vanlig-202406``:

1. **Systembruker + ID-porten signing (two-step):**
   - ``POST /companies/{company_id}/aarsregnskap/klargjor`` prepares, uploads
     Hovedskjema + Underskjema + optional PDF attachment, validates, and locks
     the instance into ``Signering`` using the company's approved Altinn 3
     systembruker.
   - ``POST /companies/{company_id}/aarsregnskap/innsendinger/{aarsregnskap_filing_id}/signer``
     signs and auto-submits the locked instance using a board member or
     representative's own ID-porten login (legally attaching a fødselsnummer),
     then downloads and archives ``ref-data-as-pdf`` for five-year retention.
2. **Direct ID-porten flow (no systembruker required):**
   - ``POST /companies/{company_id}/aarsregnskap/send`` prepares, validates, and
     locks the instance with the person's ID-porten login (and optionally signs
     and submits immediately when ``signer_direkte`` is true).

Every external mutation uses ``key_send`` so agent keys always hold for
explicit human approval (``docs/agents-and-api.md`` rule 5). Partial remote
failures return 502 via ``JSONResponse`` instead of raising, so the ``feilet``
row carrying the live ``altinn_instance_id`` is committed rather than rolled
back.
"""

from __future__ import annotations

from fastapi import APIRouter

from myntos.api.v1.skatt import government_login_for as government_login_for
from myntos.auth.idporten.client import is_configured as idporten_is_configured
from myntos.auth.idporten.vault import is_configured as vault_is_configured
from myntos.integrations.altinn.tokens import (
    exchange_id_porten_token as exchange_id_porten_token,
)
from myntos.integrations.altinn.tokens import (
    machine_tokens as machine_tokens,
)

from . import drafts_docs, prepare_submit, signing_archive
from .drafts_docs import (
    download_aarsregnskap_pdf,
    fetch_aarsregnskap_from_brreg,
    get_aarsregnskap,
    import_aarsregnskap_prior_files,
    preview_aarsregnskap_xml,
    save_aarsregnskap_draft,
)
from .helpers import (
    _OSLO,
    _client_for,
    _default_year,
    _doc_resp,
    _fetch_brreg_regnskap,
    _filing_resp,
    _finding_dict,
    _line_resp,
    _overview_response,
    _require_app_url,
    _require_ready_and_confirmed,
    _today_norway,
    logger,
)
from .prepare_submit import prepare_or_submit_with_idporten, prepare_with_systembruker
from .schemas import (
    AarsregnskapFilingResponse,
    AarsregnskapImportResponse,
    AarsregnskapOverviewResponse,
    AccountMappingAssignmentResponse,
    BoardMemberInput,
    DraftSettingsResponse,
    FetchBrregPayload,
    FilingDocumentResponse,
    FindingResponse,
    FixedAssetNoteResponse,
    LineOptionResponse,
    PreparePayload,
    ResolvedNotesResponse,
    SaveDraftPayload,
    SendWithIdPortenPayload,
    ShareholderSummaryResponse,
    SignFilingPayload,
    StatementLineResponse,
)
from .signing_archive import (
    download_archived_document,
    refresh_aarsregnskap_status,
    sign_aarsregnskap_filing,
)

router = APIRouter()
router.include_router(drafts_docs.router)
router.include_router(prepare_submit.router)
router.include_router(signing_archive.router)

__all__ = [
    "_OSLO",
    "AarsregnskapFilingResponse",
    "AarsregnskapImportResponse",
    "AarsregnskapOverviewResponse",
    "AccountMappingAssignmentResponse",
    "BoardMemberInput",
    "DraftSettingsResponse",
    "FetchBrregPayload",
    "FilingDocumentResponse",
    "FindingResponse",
    "FixedAssetNoteResponse",
    "LineOptionResponse",
    "PreparePayload",
    "ResolvedNotesResponse",
    "SaveDraftPayload",
    "SendWithIdPortenPayload",
    "ShareholderSummaryResponse",
    "SignFilingPayload",
    "StatementLineResponse",
    "_client_for",
    "_default_year",
    "_doc_resp",
    "_fetch_brreg_regnskap",
    "_filing_resp",
    "_finding_dict",
    "_line_resp",
    "_overview_response",
    "_require_app_url",
    "_require_ready_and_confirmed",
    "_today_norway",
    "download_aarsregnskap_pdf",
    "download_archived_document",
    "exchange_id_porten_token",
    "fetch_aarsregnskap_from_brreg",
    "get_aarsregnskap",
    "government_login_for",
    "idporten_is_configured",
    "import_aarsregnskap_prior_files",
    "logger",
    "machine_tokens",
    "prepare_or_submit_with_idporten",
    "prepare_with_systembruker",
    "preview_aarsregnskap_xml",
    "refresh_aarsregnskap_status",
    "router",
    "save_aarsregnskap_draft",
    "sign_aarsregnskap_filing",
    "vault_is_configured",
]
