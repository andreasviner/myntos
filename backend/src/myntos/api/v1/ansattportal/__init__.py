"""Employee Self-Service Portal (Ansattportal, ``ansatt.myntos.no``) endpoints.

Every route is strictly scoped to the signed-in user's OWN linked ``Employee``
record (``Employee.user_id == user.id`` AND ``Employee.company_id == company.id``)
and/or ``created_by_user_id == user.id``. Zero accounting, ledger, colleague
salary, or other-employee data ever leaves these endpoints.

Covers all five self-service areas of ``ansatt.myntos.no``:
1. **Min lønn**: own profile (masked fnr, skattekort, employments, benefits,
   deductions), posted payslip PDFs, and annual Sammenstillingsoppgave PDFs.
2. **Oversikt**: unified dashboard snapshot (shifts, vacation days remaining,
   latest payslip, open expense claims, current week's logged hours).
3. **Vaktplan**: own published shifts + open/unassigned published shifts,
   claiming open shifts, and requesting shift swaps (never staffing costs or
   colleagues' shifts).
4. **Ferie og fravær**: own annual vacation balance, own absence records,
   submitting vacation/egenmelding/avspasering requests, and cancelling pending
   requests.
5. **Utlegg og reise**: statutory rates, listing/creating/deleting own draft
   expense & travel claims, attaching receipts to booked own claims, and
   reading receipt photos/PDFs via Løynd OCR (zero books data).

GDPR boundaries:
- Employee ``fnr`` is NEVER returned in plaintext (only ``fnr_masked``).
- Payslip and Sammenstillingsoppgave PDFs NEVER print ``fnr`` and are NEVER
  password-protected with ``fnr``.
"""

from __future__ import annotations

from fastapi import APIRouter

from .claims import (
    attach_own_claim_receipt,
    create_own_claim,
    delete_own_claim,
    get_own_travel_rates,
    list_own_claims,
)
from .claims import router as claims_router
from .helpers import (
    _OSLO,
    _absence_response,
    _claim_response,
    _find_own_employee,
    _is_own_claim,
    _require_own_employee,
    _shift_response,
    _today_oslo,
)
from .payroll_overview import (
    download_own_payslip_pdf,
    download_own_sammenstilling_pdf,
    get_ansatt_oversikt,
    get_own_payroll_profile,
    list_own_payslips,
)
from .payroll_overview import router as payroll_overview_router
from .schemas import (
    CreateSelfAbsenceRequest,
    CreateSelfClaimRequest,
    PortalAbsenceResponse,
    PortalBenefitResponse,
    PortalClaimAttachmentResponse,
    PortalClaimItemInput,
    PortalClaimItemResponse,
    PortalClaimResponse,
    PortalDashboardResponse,
    PortalDeductionResponse,
    PortalDiettRateResponse,
    PortalEmploymentResponse,
    PortalFerieOverviewResponse,
    PortalPayslipListResponse,
    PortalPayslipSummaryResponse,
    PortalProfileResponse,
    PortalShiftListResponse,
    PortalShiftResponse,
    PortalShiftSwapResponse,
    PortalTravelRatesResponse,
    PortalVacationBalanceResponse,
    RequestShiftSwapPayload,
)
from .shifts_absence import (
    cancel_own_absence,
    claim_open_shift,
    create_own_absence,
    get_own_ferie_overview,
    list_own_shift_swaps,
    list_own_shifts,
    request_own_shift_swap,
)
from .shifts_absence import router as shifts_absence_router

router = APIRouter(tags=["ansattportal"])
router.include_router(payroll_overview_router)
router.include_router(shifts_absence_router)
router.include_router(claims_router)

__all__ = [
    "_OSLO",
    "CreateSelfAbsenceRequest",
    "CreateSelfClaimRequest",
    "PortalAbsenceResponse",
    "PortalBenefitResponse",
    "PortalClaimAttachmentResponse",
    "PortalClaimItemInput",
    "PortalClaimItemResponse",
    "PortalClaimResponse",
    "PortalDashboardResponse",
    "PortalDeductionResponse",
    "PortalDiettRateResponse",
    "PortalEmploymentResponse",
    "PortalFerieOverviewResponse",
    "PortalPayslipListResponse",
    "PortalPayslipSummaryResponse",
    "PortalProfileResponse",
    "PortalShiftListResponse",
    "PortalShiftResponse",
    "PortalShiftSwapResponse",
    "PortalTravelRatesResponse",
    "PortalVacationBalanceResponse",
    "RequestShiftSwapPayload",
    "_absence_response",
    "_claim_response",
    "_find_own_employee",
    "_is_own_claim",
    "_require_own_employee",
    "_shift_response",
    "_today_oslo",
    "attach_own_claim_receipt",
    "cancel_own_absence",
    "claim_open_shift",
    "create_own_absence",
    "create_own_claim",
    "delete_own_claim",
    "download_own_payslip_pdf",
    "download_own_sammenstilling_pdf",
    "get_ansatt_oversikt",
    "get_own_ferie_overview",
    "get_own_payroll_profile",
    "get_own_travel_rates",
    "list_own_claims",
    "list_own_payslips",
    "list_own_shift_swaps",
    "list_own_shifts",
    "request_own_shift_swap",
    "router",
]
