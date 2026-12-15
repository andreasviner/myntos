"""Vacation, sick leave, absence management (ferie og fravær) & NAV Inntektsmelding endpoints.

Covers Norwegian HR and payroll compliance rules:
- **Ferieloven §§ 5 & 7:** Annual vacation balances per employee (25 statutory
  days; 31 days from the calendar year an employee turns 60) with up to 12
  carryover days (overført ferie) and custom extra days.
- **Public holiday calendar:** Automatic Norwegian workday counting excluding
  weekends and all 12 official public holidays (:mod:`myntos.core.holidays`).
- **Folketrygdloven § 8-19:** Automatic 16-calendar-day employer period
  (arbeidsgiverperiode) across contiguous sick leaves, tracking ``nav_period_days``
  eligible for NAV sykepenger refund and offering 1-click ``NavRefundClaim``
  booking in journal ``LONN`` (``1579 / 5800|5820 + 2770 / 5400``).
- **Arbeidsmiljøloven § 4-6 & folketrygdloven §§ 8-7 a / 8-12:** Statutory
  sick-leave follow-up calendar (day 16 employer-period end, week 4
  oppfølgingsplan, week 7 dialogmøte 1, week 26 dialogmøte 2, week 52 maksdato).
- **Folketrygdloven § 8-28:** NAV Inntektsmelding draft generator deriving
  monthly income from the last 3 calendar months' posted payroll runs (falling
  back to ``Employment.monthly_salary`` when fewer than 3 posted runs exist),
  exportable as NAV Inntektsmelding v1 XML and GDPR-safe A4 summary PDF.
"""

from __future__ import annotations

from fastapi import APIRouter

from . import absences, inntektsmelding, nav_lps
from .absences import (
    approve_absence_record,
    create_absence_record,
    create_nav_refund_from_absence_record,
    delete_absence_record,
    get_absence_record,
    list_absence_records,
    list_sick_leave_followups,
    list_vacation_balances,
    reject_absence_record,
    update_absence_record,
    upsert_vacation_entitlement,
)
from .helpers import (
    _absence_response,
    _balance_response,
    _draft_response,
    _forespoersel_response,
    _sykmelding_response,
)
from .inntektsmelding import (
    create_inntektsmelding_draft,
    download_inntektsmelding_pdf,
    download_inntektsmelding_xml,
    get_inntektsmelding_draft,
    list_inntektsmelding_drafts,
    update_inntektsmelding_draft,
)
from .nav_lps import (
    create_draft_from_nav_forespoersel,
    download_nav_sykmelding_pdf,
    fetch_nav_ainntekt_for_draft,
    get_nav_lps_status,
    import_nav_sykmelding,
    list_nav_forespoersler,
    list_nav_sykmeldinger,
    refresh_inntektsmelding_nav_status,
    send_inntektsmelding_to_nav,
    sync_nav_forespoersler,
    sync_nav_sykmeldinger,
)
from .schemas import (
    AbsenceListResponse,
    AbsenceNavRefundResponse,
    AbsenceRecordResponse,
    CreateAbsenceRequest,
    CreateDraftFromForespoerselRequest,
    CreateInntektsmeldingRequest,
    CreateNavRefundFromAbsenceRequest,
    FollowupMilestoneResponse,
    ImportNavSykmeldingRequest,
    ImportNavSykmeldingResponse,
    InntektsmeldingDraftResponse,
    InntektsmeldingListResponse,
    NavAinntektComparisonResponse,
    NavDatePeriodItem,
    NavEndringAarsakItem,
    NavForespoerselListResponse,
    NavForespoerselResponse,
    NavLpsStatusResponse,
    NavNaturalytelseItem,
    NavOmsorgspengerInfoInput,
    NavPartialDayItem,
    NavRefusjonEndringItem,
    NavSykmeldingListResponse,
    NavSykmeldingResponse,
    RejectAbsenceRequest,
    SickLeaveFollowupCaseResponse,
    SickLeaveFollowupListResponse,
    SubmitNavInntektsmeldingRequest,
    SyncNavForespoerslerRequest,
    SyncNavForespoerslerResponse,
    SyncNavSykmeldingerRequest,
    SyncNavSykmeldingerResponse,
    UpdateAbsenceRequest,
    UpdateInntektsmeldingRequest,
    UpsertVacationEntitlementRequest,
    VacationBalanceListResponse,
    VacationBalanceResponse,
)

router = APIRouter()
router.include_router(absences.router)
router.include_router(inntektsmelding.router)
router.include_router(nav_lps.router)

__all__ = [
    "AbsenceListResponse",
    "AbsenceNavRefundResponse",
    "AbsenceRecordResponse",
    "CreateAbsenceRequest",
    "CreateDraftFromForespoerselRequest",
    "CreateInntektsmeldingRequest",
    "CreateNavRefundFromAbsenceRequest",
    "FollowupMilestoneResponse",
    "ImportNavSykmeldingRequest",
    "ImportNavSykmeldingResponse",
    "InntektsmeldingDraftResponse",
    "InntektsmeldingListResponse",
    "NavAinntektComparisonResponse",
    "NavDatePeriodItem",
    "NavEndringAarsakItem",
    "NavForespoerselListResponse",
    "NavForespoerselResponse",
    "NavLpsStatusResponse",
    "NavNaturalytelseItem",
    "NavOmsorgspengerInfoInput",
    "NavPartialDayItem",
    "NavRefusjonEndringItem",
    "NavSykmeldingListResponse",
    "NavSykmeldingResponse",
    "RejectAbsenceRequest",
    "SickLeaveFollowupCaseResponse",
    "SickLeaveFollowupListResponse",
    "SubmitNavInntektsmeldingRequest",
    "SyncNavForespoerslerRequest",
    "SyncNavForespoerslerResponse",
    "SyncNavSykmeldingerRequest",
    "SyncNavSykmeldingerResponse",
    "UpdateAbsenceRequest",
    "UpdateInntektsmeldingRequest",
    "UpsertVacationEntitlementRequest",
    "VacationBalanceListResponse",
    "VacationBalanceResponse",
    "_absence_response",
    "_balance_response",
    "_draft_response",
    "_forespoersel_response",
    "_sykmelding_response",
    "approve_absence_record",
    "create_absence_record",
    "create_draft_from_nav_forespoersel",
    "create_inntektsmelding_draft",
    "create_nav_refund_from_absence_record",
    "delete_absence_record",
    "download_inntektsmelding_pdf",
    "download_inntektsmelding_xml",
    "download_nav_sykmelding_pdf",
    "fetch_nav_ainntekt_for_draft",
    "get_absence_record",
    "get_inntektsmelding_draft",
    "get_nav_lps_status",
    "import_nav_sykmelding",
    "list_absence_records",
    "list_inntektsmelding_drafts",
    "list_nav_forespoersler",
    "list_nav_sykmeldinger",
    "list_sick_leave_followups",
    "list_vacation_balances",
    "refresh_inntektsmelding_nav_status",
    "reject_absence_record",
    "router",
    "send_inntektsmelding_to_nav",
    "sync_nav_forespoersler",
    "sync_nav_sykmeldinger",
    "update_absence_record",
    "update_inntektsmelding_draft",
    "upsert_vacation_entitlement",
]
