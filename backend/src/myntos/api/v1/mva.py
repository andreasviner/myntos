"""The MVA-melding: see a period, check it with Skatteetaten, file it, keep the receipt.

The routes follow the filing's lifecycle, like ``/faktura``, because the law
describes the lifecycle and not a resource:

``GET /companies/{id}/mva``
    The year's periods, each with what the ledger says it comes to now, its
    deadline, and what has been filed for it.

``GET /companies/{id}/mva/termin?aar=&termin=``
    One period's melding in full, every line. This is what the person reads
    before anything is sent, and what is shown again when they confirm. The
    period is a query, not a path segment: it is not a record the company
    owns, and every company has a period called 2026/3.

``POST /companies/{id}/mva/termin/kontroll``
    Sends the melding to Skatteetaten's validation and keeps the exact bytes
    with the answer. Nothing is filed. Needs the ID-porten login.

``POST /companies/{id}/mva/termin/send``
    Validates with Skatteetaten and, only when the check comes back clean
    (``ingen avvik`` with zero findings), immediately delivers the validated
    bytes through Altinn in the same request. Any blocking error stops
    (``avvist``) and any warning or finding pauses (``validert``) for explicit
    review and confirmation via ``/innsendinger/{filing}/send``.

``POST /companies/{id}/mva/innsendinger/{filing}/send``
    Files the validated melding through Altinn. Refuses when the ledger has
    moved since the check, and when the confirmation does not name the figure
    that was checked: the person confirms one melding and exactly that one is
    filed.

``POST /companies/{id}/mva/innsendinger/{filing}/tilbakemelding``
    Fetches the receipt, the payment information and the final validation
    result, and stores them. Skatteetaten produces them after the submission,
    so the send route tries once and this one is for later.

The government login is **not spent** by any of this. Fetching the receipt
after the submission needs the same login, and spending it on submit would mean
a second BankID for a document the first one already paid for. What limits it is
ID-porten's own expiry, which is short.

A failure in the middle of a submission is recorded, not rolled back. The
request's transaction would otherwise throw away the one row that says an
instance may now exist in Altinn, so the send route answers 502 by *returning* a
response rather than raising, and the row is committed with it.
"""

from __future__ import annotations

from fastapi import APIRouter

from myntos.api.v1.skatt import government_login_for as government_login_for
from myntos.integrations.altinn.tokens import (
    exchange_id_porten_token as exchange_id_porten_token,
)

from . import mva_elsewhere, mva_filing, mva_lookups, mva_overview, mva_registrering
from .mva_elsewhere import (
    mark_filed_elsewhere,
    mark_year_filed_elsewhere,
    withdraw_filed_elsewhere,
)
from .mva_filing import (
    _failed,
    fetch_feedback,
    submit_filing,
    validate_and_submit_period,
    validate_period,
)
from .mva_helpers import (
    _client,
    _lookup_token,
    logger,
)
from .mva_lookups import (
    filed_document,
    filed_xml,
    get_filing,
    get_mva_register_status,
    get_mva_submission_status,
    import_mva_xml,
    sync_mva_from_altinn,
)
from .mva_overview import (
    overview,
    period,
    period_reconciliation,
    period_xml,
    remove_second_melding,
    replace_settings,
    set_second_melding,
    update_settings,
)
from .mva_schemas import (
    AccountRef,
    BlockerResponse,
    DirectSubmissionPayload,
    DocumentResponse,
    ElsewherePayload,
    ElsewhereResponse,
    FilingResponse,
    FindingResponse,
    LineResponse,
    MvaAltinnSyncPayload,
    MvaAltinnSyncResponse,
    MvaAltinnSyncTermResponse,
    MvaReconciliationCheckResponse,
    MvaRegisterStatusResponse,
    MvaSubmissionStatusResponse,
    MvaTermSubmissionStatusResponse,
    MvaXmlComparisonLineResponse,
    MvaXmlImportResponse,
    NaeringResponse,
    OverviewResponse,
    PaymentResponse,
    PeriodResponse,
    PeriodRowResponse,
    ProposalResponse,
    ReconciliationFindingResponse,
    ReconciliationResponse,
    SecondNaeringPayload,
    SecondNaeringResponse,
    SettingsPayload,
    SettingsResponse,
    SubmissionPayload,
    ValidationPayload,
    WithdrawElsewherePayload,
    YearElsewherePayload,
    YearElsewhereResponse,
)

router = APIRouter(tags=["mva"])
router.include_router(mva_overview.router)
router.include_router(mva_filing.router)
router.include_router(mva_elsewhere.router)
router.include_router(mva_lookups.router)
router.include_router(mva_registrering.router)

__all__ = [
    "AccountRef",
    "BlockerResponse",
    "DirectSubmissionPayload",
    "DocumentResponse",
    "ElsewherePayload",
    "ElsewhereResponse",
    "FilingResponse",
    "FindingResponse",
    "LineResponse",
    "MvaAltinnSyncPayload",
    "MvaAltinnSyncResponse",
    "MvaAltinnSyncTermResponse",
    "MvaReconciliationCheckResponse",
    "MvaRegisterStatusResponse",
    "MvaSubmissionStatusResponse",
    "MvaTermSubmissionStatusResponse",
    "MvaXmlComparisonLineResponse",
    "MvaXmlImportResponse",
    "NaeringResponse",
    "OverviewResponse",
    "PaymentResponse",
    "PeriodResponse",
    "PeriodRowResponse",
    "ProposalResponse",
    "ReconciliationFindingResponse",
    "ReconciliationResponse",
    "SecondNaeringPayload",
    "SecondNaeringResponse",
    "SettingsPayload",
    "SettingsResponse",
    "SubmissionPayload",
    "ValidationPayload",
    "WithdrawElsewherePayload",
    "YearElsewherePayload",
    "YearElsewhereResponse",
    "_client",
    "_failed",
    "_lookup_token",
    "exchange_id_porten_token",
    "fetch_feedback",
    "filed_document",
    "filed_xml",
    "get_filing",
    "get_mva_register_status",
    "get_mva_submission_status",
    "government_login_for",
    "import_mva_xml",
    "logger",
    "mark_filed_elsewhere",
    "mark_year_filed_elsewhere",
    "overview",
    "period",
    "period_reconciliation",
    "period_xml",
    "remove_second_melding",
    "replace_settings",
    "router",
    "set_second_melding",
    "submit_filing",
    "sync_mva_from_altinn",
    "update_settings",
    "validate_and_submit_period",
    "validate_period",
    "withdraw_filed_elsewhere",
]
