"""Shared response mappers for vacation balances, absences, and NAV Inntektsmelding."""

from __future__ import annotations

from decimal import Decimal

from myntos.domain.fravaer import service
from myntos.domain.fravaer.models import (
    AbsenceRecord,
    InntektsmeldingDraft,
    NavForespoersel,
    NavSykmelding,
)
from myntos.domain.ledger.posting import quantize_money
from myntos.domain.lonn.feriepenger import six_g_cap_on

from .schemas import (
    AbsenceRecordResponse,
    InntektsmeldingDraftResponse,
    NavForespoerselResponse,
    NavSykmeldingResponse,
    VacationBalanceResponse,
)


def _balance_response(
    company_id: int, view: service.VacationBalanceView
) -> VacationBalanceResponse:
    return VacationBalanceResponse(
        company_id=company_id,
        employee_id=view.employee_id,
        employee_name=view.employee_name,
        employee_number=view.employee_number,
        fnr_masked=view.fnr_masked,
        birth_date=view.birth_date,
        is_age_60_plus=view.is_age_60_plus,
        year=view.year,
        statutory_days=view.statutory_days,
        extra_days=view.extra_days,
        entitled_days=view.entitled_days,
        transferred_days=view.transferred_days,
        total_available_days=view.total_available_days,
        used_days=view.used_days,
        planned_days=view.planned_days,
        remaining_days=view.remaining_days,
        has_custom_entitlement=view.has_custom_entitlement,
    )


def _absence_response(row: AbsenceRecord) -> AbsenceRecordResponse:
    return AbsenceRecordResponse(
        company_id=row.company_id,
        id=row.id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else "",
        fnr_masked=row.employee.fnr_masked if row.employee else "****** *****",
        kind=row.kind,
        status=row.status,
        start_date=row.start_date,
        end_date=row.end_date,
        calendar_days=(row.end_date - row.start_date).days + 1,
        workdays=row.workdays,
        degree_percent=row.degree_percent,
        employer_period_days=row.employer_period_days,
        nav_period_days=row.nav_period_days,
        notes=row.notes,
        requested_by_user_id=row.requested_by_user_id,
        approved_by_user_id=row.approved_by_user_id,
        approved_at=row.approved_at,
        rejection_reason=row.rejection_reason,
        nav_refund_claim_id=row.nav_refund_claim_id,
        created_at=row.created_at,
    )


def _draft_response(row: InntektsmeldingDraft) -> InntektsmeldingDraftResponse:
    effective = (
        row.overridden_monthly_income
        if row.overridden_monthly_income is not None
        else row.calculated_monthly_income
    )
    cap_monthly = quantize_money(six_g_cap_on(row.first_absence_day) / Decimal("12"))
    return InntektsmeldingDraftResponse(
        company_id=row.company_id,
        id=row.id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else "",
        fnr_masked=row.employee.fnr_masked if row.employee else "****** *****",
        absence_record_id=row.absence_record_id,
        ytelse=row.ytelse,
        first_absence_day=row.first_absence_day,
        employer_period_start=row.employer_period_start,
        employer_period_end=row.employer_period_end,
        calculated_monthly_income=row.calculated_monthly_income,
        overridden_monthly_income=row.overridden_monthly_income,
        effective_monthly_income=effective,
        monthly_6g_cap=cap_monthly,
        income_basis_note=row.income_basis_note,
        employer_requests_refund=row.employer_requests_refund,
        refund_amount_monthly=row.refund_amount_monthly,
        naturalytelser_dropped_monthly=row.naturalytelser_dropped_monthly,
        status=row.status,
        nav_forespoersel_id=row.nav_forespoersel_id,
        nav_innsending_id=row.nav_innsending_id,
        nav_ytelse_api=row.nav_ytelse_api,
        nav_status=row.nav_status,
        nav_error_code=row.nav_error_code,
        nav_error_message=row.nav_error_message,
        contact_name=row.contact_name,
        contact_phone=row.contact_phone,
        aarsak_innsending=row.aarsak_innsending,
        endring_aarsaker=service.decode_json_list(row.endring_aarsaker_json),
        naturalytelser=service.decode_json_list(row.naturalytelser_json),
        refusjon_endringer=service.decode_json_list(row.refusjon_endringer_json),
        submitted_to_nav_at=row.submitted_to_nav_at,
        submitted_by_user_id=row.submitted_by_user_id,
        nav_status_checked_at=row.nav_status_checked_at,
        nav_ainntekt_avg=row.nav_ainntekt_avg,
        created_at=row.created_at,
    )


def _forespoersel_response(row: NavForespoersel) -> NavForespoerselResponse:
    return NavForespoerselResponse(
        company_id=row.company_id,
        id=row.id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else None,
        fnr_masked=row.employee.fnr_masked if row.employee else row.fnr_masked,
        api_family=row.api_family,
        nav_forespoersel_id=row.nav_forespoersel_id,
        nav_loepenr=row.nav_loepenr,
        underenhet_orgnr=row.underenhet_orgnr,
        ytelse=row.ytelse,
        nav_ytelse_raw=row.nav_ytelse_raw,
        forespoersel_type=row.forespoersel_type,
        status=row.status,
        first_absence_day=row.first_absence_day,
        inntektsdato=row.inntektsdato,
        periods=service.decode_json_list(row.periods_json),
        egenmeldinger=service.decode_json_list(row.egenmeldinger_json),
        nav_inntektsmelding_id=row.nav_inntektsmelding_id,
        draft_id=row.draft_id,
        nav_created_at=row.nav_created_at,
        synced_at=row.synced_at,
        created_at=row.created_at,
    )


def _sykmelding_response(row: NavSykmelding) -> NavSykmeldingResponse:
    emp_name = row.employee.full_name if row.employee else row.employee_name
    fnr_masked = row.employee.fnr_masked if row.employee else row.fnr_masked
    return NavSykmeldingResponse(
        company_id=row.company_id,
        id=row.id,
        employee_id=row.employee_id,
        employee_name=emp_name,
        fnr_masked=fnr_masked,
        absence_record_id=row.absence_record_id,
        nav_sykmelding_id=row.nav_sykmelding_id,
        nav_loepenr=row.nav_loepenr,
        underenhet_orgnr=row.underenhet_orgnr,
        status=row.status,
        start_date=row.start_date,
        end_date=row.end_date,
        degree_percent=row.degree_percent,
        periods=service.decode_json_list(row.periods_json),
        egenmeldinger=service.decode_json_list(row.egenmeldinger_json),
        followup_note=row.followup_note,
        sent_at=row.sent_at,
        synced_at=row.synced_at,
        created_at=row.created_at,
    )
