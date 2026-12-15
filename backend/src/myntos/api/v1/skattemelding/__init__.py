"""The skattemelding: see the year, check it with Skatteetaten, file it, keep the answer.

An aksjeselskap (AS) or enkeltpersonforetak (ENK) files two documents together each
spring: the **næringsspesifikasjon**, which is the books (the result and balance per
post, the saldo specification, equity reconciliation, and for ENK beregnet
personinntekt and omløpsmiddel specifications), and the **skattemelding**, which
Skatteetaten serves as an utkast (``skattemeldingUpersonlig`` for AS on orgnr,
``skattemeldingPersonlig`` for ENK on the owner's fødselsnummer). For an ENK, every
personal item in the fetched skattemelding (salary, bank accounts, loans, deductions)
is preserved untouched, and submissions default to ``ikkeKomplett`` so the owner
reviews and completes personal items on skatteetaten.no.

The routes follow the lifecycle, as ``/mva`` does:

``GET /companies/{id}/skattemelding?aar=``
    The year's næringsspesifikasjon as the books have it now, what stops it,
    and the filings made for the year. What the person reads first.

``POST /companies/{id}/skattemelding/kontroll``
    Fetches the current skattemelding from Skatteetaten (on orgnr for AS, on
    the logged-in owner's fødselsnummer for ENK), prepares the pair, sends it
    to Skatteetaten's validation, and keeps the exact envelope with the answer.
    Nothing is filed. Uses the caller's ID-porten login when active, or an
    approved Altinn 3 systembruker for AS (ENK always requires ID-porten).

``POST /companies/{id}/skattemelding/innsendinger/{filing}/send``
    Files the checked envelope through Altinn, byte for byte, and only while
    the books still build the same næringsspesifikasjon. Always requires a
    personal ID-porten login (never systembruker).

``POST /companies/{id}/skattemelding/innsendinger/{filing}/tilbakemelding``
    Fetches Skatteetaten's answer once it has processed the melding.

As with the MVA-melding, the government login is not spent, and a failure in
the middle of a submission is recorded rather than rolled back: the send route
answers 502 by *returning* a response, so the row that says an instance may
now exist in Altinn is committed with it.

**A wound-up AS's last year** (``company.wound_up_on``, set under
Årsavslutning) is checked and filed as soon as its last day is past, as a
forhåndsfastsetting (skatteforvaltningsloven § 8-2): Myntos asks Skatteetaten
to prepare the melding when it has none (``klargjoerforhaandsfastsetting``),
and sends it marked as fully wound up, with what the shareholders were paid.
Proven end to end in TT02 on 2026-10-22 (docs/integrations/skatteetaten.md).
"""

from __future__ import annotations

from fastapi import APIRouter

from myntos.api.v1.skatt import government_login_for as government_login_for
from myntos.core.clock import oslo_today as _today
from myntos.integrations.altinn.tokens import (
    exchange_id_porten_token as exchange_id_porten_token,
)

from . import attachments, overview, submission, validation
from .attachments import (
    add_skattemelding_attachment,
    delete_skattemelding_attachment,
    list_skattemelding_attachments,
)
from .helpers import (
    _APP_ID,
    _NO_LOGIN,
    _PID_RE,
    _PORTAL,
    _VIEWER,
    _approved_skattemelding_systemuser,
    _async_job_response,
    _attachment_response,
    _client,
    _current_hash_for,
    _default_year,
    _enk_details_for,
    _filer_name,
    _filing_response,
    _finding,
    _is_as,
    _log_validation_rejected,
    _personinntekt_response,
    _portal_url,
    _redact_text,
    _require_pid,
    _resolve_read_or_validate_auth,
    _SkatteetatenAuth,
    _submission_configured,
    _viewer_url,
    _Year,
    logger,
)
from .overview import (
    _build_year_response,
    fetch_prior_year_from_skatteetaten,
    import_prior_year_skattemelding,
    save_prior_year_values,
    year_overview,
)
from .schemas import (
    AsyncValidationJobResponse,
    AvvikResponse,
    CodeOptionResponse,
    DifferenceResponse,
    DocumentResponse,
    FetchPriorSkattemeldingPayload,
    FilingResponse,
    FindingResponse,
    FormueResponse,
    FormueValuationSummaryResponse,
    FritaksmetodenSummaryResponse,
    LandbrukSkattekortSummaryResponse,
    LinearAssetResponse,
    NonDepreciableAssetResponse,
    PersoninntektResponse,
    PostResponse,
    SaldoResponse,
    SavePriorValuesPayload,
    SkattemeldingAttachmentListResponse,
    SkattemeldingAttachmentResponse,
    SkattemeldingPriorImportResponse,
    SkjermingsgrunnlagResponse,
    SubmissionPayload,
    TempDiffOptionResponse,
    TemporaryDifferencePayload,
    TemporaryDifferenceResponse,
    ValidationPayload,
    VeiledningResponse,
    YearResponse,
)
from .submission import (
    _failed,
    _store_answer,
    fetch_feedback,
    filed_document,
    get_filing,
    submit_filing,
)
from .validation import poll_validation_job, validate_year

router = APIRouter()
router.include_router(overview.router)
router.include_router(validation.router)
router.include_router(attachments.router)
router.include_router(submission.router)

__all__ = [
    "_APP_ID",
    "_NO_LOGIN",
    "_PID_RE",
    "_PORTAL",
    "_VIEWER",
    "AsyncValidationJobResponse",
    "AvvikResponse",
    "CodeOptionResponse",
    "DifferenceResponse",
    "DocumentResponse",
    "FetchPriorSkattemeldingPayload",
    "FilingResponse",
    "FindingResponse",
    "FormueResponse",
    "FormueValuationSummaryResponse",
    "FritaksmetodenSummaryResponse",
    "LandbrukSkattekortSummaryResponse",
    "LinearAssetResponse",
    "NonDepreciableAssetResponse",
    "PersoninntektResponse",
    "PostResponse",
    "SaldoResponse",
    "SavePriorValuesPayload",
    "SkattemeldingAttachmentListResponse",
    "SkattemeldingAttachmentResponse",
    "SkattemeldingPriorImportResponse",
    "SkjermingsgrunnlagResponse",
    "SubmissionPayload",
    "TempDiffOptionResponse",
    "TemporaryDifferencePayload",
    "TemporaryDifferenceResponse",
    "ValidationPayload",
    "VeiledningResponse",
    "YearResponse",
    "_SkatteetatenAuth",
    "_Year",
    "_approved_skattemelding_systemuser",
    "_async_job_response",
    "_attachment_response",
    "_build_year_response",
    "_client",
    "_current_hash_for",
    "_default_year",
    "_enk_details_for",
    "_failed",
    "_filer_name",
    "_filing_response",
    "_finding",
    "_is_as",
    "_log_validation_rejected",
    "_personinntekt_response",
    "_portal_url",
    "_redact_text",
    "_require_pid",
    "_resolve_read_or_validate_auth",
    "_store_answer",
    "_submission_configured",
    "_today",
    "_viewer_url",
    "add_skattemelding_attachment",
    "delete_skattemelding_attachment",
    "exchange_id_porten_token",
    "fetch_feedback",
    "fetch_prior_year_from_skatteetaten",
    "filed_document",
    "get_filing",
    "government_login_for",
    "import_prior_year_skattemelding",
    "list_skattemelding_attachments",
    "logger",
    "poll_validation_job",
    "router",
    "save_prior_year_values",
    "submit_filing",
    "validate_year",
    "year_overview",
]
