"""NAV Inntektsmelding § 8-28 calculation, draft CRUD, XML/PDF export, and NAV refund creation."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.fravaer.errors import (
    AbsenceNotFoundError,
    AbsenceStateError,
    InntektsmeldingNotFoundError,
    InvalidAbsenceDataError,
)
from myntos.domain.fravaer.inntektsmelding import (
    InntektsmeldingRenderData,
    build_inntektsmelding_xml,
    provisional_6g_warning,
    render_inntektsmelding_pdf,
)
from myntos.domain.fravaer.models import (
    AbsenceKind,
    AbsenceRecord,
    AbsenceStatus,
    InntektsmeldingDraft,
    InntektsmeldingStatus,
    InntektsmeldingYtelse,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import nav_refund, pii
from myntos.domain.lonn.feriepenger import six_g_cap_on
from myntos.domain.lonn.models import (
    Employee,
    NavRefundClaim,
    NavRefundKind,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollSettings,
)
from myntos.domain.lonn.service._common import company_address_line as _company_address_line

from ._common import (
    _MANUAL_IM_STATUSES,
    _VALID_AARSAK,
    _VALID_IM_STATUSES,
    _VALID_NAV_APIS,
    _VALID_YTELSER,
    EMPLOYER_SICK_PERIOD_DAYS,
    NAV_WEEKDAYS_PER_YEAR,
    ThreeMonthIncomeResult,
    _check_date_in_range,
    _check_fravaer_decimal,
    _clean_fravaer_text,
    _is_valid_pg_id,
    _load_employee,
    _primary_employment,
    _reject_nul,
    _three_preceding_months,
    _validate_optional_uuid,
    count_nav_weekdays,
    decode_json_list,
    encode_json_list,
    logger,
    ytelse_to_nav_api_family,
)
from .absences import _lock_employee_for_absences, _sick_spell_first_day, get_absence


async def compute_three_month_income(
    db: AsyncSession,
    company: Company,
    employee: Employee,
    first_absence_day: date,
) -> ThreeMonthIncomeResult:
    """Derive monthly sick/parental pay income from last 3 posted payroll months (§ 8-28).

    Adds back June ``vacation_deduction`` (ferietrekk) so holiday pay settlement
    months keep the employee's normal monthly salary basis. Falls back cleanly to
    ``Employment.monthly_salary`` with an explicit note when fewer than 3 posted
    runs exist in the 3-month reference window.
    """
    ref_months = _three_preceding_months(first_absence_day)
    ref_labels = tuple(f"{y:04d}-{m:02d}" for y, m in ref_months)
    ref_set = set(ref_months)

    stmt = (
        select(
            PayrollRun.year,
            PayrollRun.month,
            PayrollRunLine.gross_salary,
            PayrollRunLine.vacation_deduction,
        )
        .join(PayrollRun, PayrollRunLine.payroll_run_id == PayrollRun.id)
        .where(
            PayrollRun.company_id == company.id,
            PayrollRunLine.company_id == company.id,
            PayrollRunLine.employee_id == employee.id,
            PayrollRun.status == PayrollRunStatus.BOKFORT.value,
            PayrollRun.year.in_(sorted({y for y, _ in ref_months})),
        )
    )
    rows = (await db.execute(stmt)).all()

    totals_by_month: dict[tuple[int, int], Decimal] = {}
    for run_year, run_month, gross, vac_ded in rows:
        key = (int(run_year), int(run_month))
        if key not in ref_set:
            continue
        normal_salary = max(ZERO, Decimal(gross) + Decimal(vac_ded))
        totals_by_month[key] = totals_by_month.get(key, ZERO) + normal_salary

    if len(totals_by_month) == 3:
        total_3m = sum(totals_by_month.values(), ZERO)
        avg_monthly = quantize_money(total_3m / Decimal("3"))
        parts = [f"{y:04d}-{m:02d}: {totals_by_month[(y, m)]:.2f} kr" for y, m in ref_months]
        note = (
            "Gjennomsnitt av siste 3 kalendermåneder med bokført lønn "
            f"({', '.join(parts)}) etter folketrygdloven § 8-28."
        )
        return ThreeMonthIncomeResult(
            monthly_income=avg_monthly,
            source="payroll_3m",
            months_used=3,
            reference_periods=ref_labels,
            note=note,
        )

    primary_af = _primary_employment(employee)
    found_count = len(totals_by_month)
    if primary_af is not None and primary_af.monthly_salary > ZERO:
        fallback_salary = quantize_money(primary_af.monthly_salary)
        note = (
            f"Fant {found_count} av 3 bokførte lønnskjøringer i beregningsperioden "
            f"({ref_labels[0]} til {ref_labels[-1]}). Månedsinntekt er derfor hentet fra "
            f"fast månedslønn i arbeidsforholdet ({fallback_salary:.2f} kr/mnd) etter "
            "folketrygdloven § 8-28."
        )
        return ThreeMonthIncomeResult(
            monthly_income=fallback_salary,
            source="employment_salary",
            months_used=found_count,
            reference_periods=ref_labels,
            note=note,
        )

    note = (
        f"Fant {found_count} av 3 bokførte lønnskjøringer i beregningsperioden "
        f"({ref_labels[0]} til {ref_labels[-1]}) og ingen fast månedslønn i arbeidsforhold. "
        "Fyll inn månedsinntekt manuelt."
    )
    return ThreeMonthIncomeResult(
        monthly_income=ZERO,
        source="none",
        months_used=found_count,
        reference_periods=ref_labels,
        note=note,
    )


async def get_inntektsmelding_draft(
    db: AsyncSession,
    company: Company,
    draft_id: int,
    *,
    populate_existing: bool = False,
) -> InntektsmeldingDraft:
    """Load one NAV Inntektsmelding draft scoped strictly to ``company.id``, or raise 404."""
    if not _is_valid_pg_id(draft_id):
        raise InntektsmeldingNotFoundError("finner ikke utkastet til inntektsmelding")
    stmt = (
        select(InntektsmeldingDraft)
        .options(
            selectinload(InntektsmeldingDraft.employee).selectinload(Employee.employments),
            selectinload(InntektsmeldingDraft.absence_record),
        )
        .where(InntektsmeldingDraft.id == draft_id, InntektsmeldingDraft.company_id == company.id)
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    row = await db.scalar(stmt)
    if row is None:
        raise InntektsmeldingNotFoundError("finner ikke utkastet til inntektsmelding")
    return row


async def list_inntektsmelding_drafts(
    db: AsyncSession,
    company: Company,
    *,
    employee_id: int | None = None,
    status: str | None = None,
) -> list[InntektsmeldingDraft]:
    """List NAV Inntektsmelding drafts for ``company``."""
    if status is not None and status not in _VALID_IM_STATUSES:
        raise InvalidAbsenceDataError(f"ugyldig status «{status}» for inntektsmelding")
    if employee_id is not None and not _is_valid_pg_id(employee_id):
        return []

    query = (
        select(InntektsmeldingDraft)
        .options(
            selectinload(InntektsmeldingDraft.employee).selectinload(Employee.employments),
            selectinload(InntektsmeldingDraft.absence_record),
        )
        .where(InntektsmeldingDraft.company_id == company.id)
        .order_by(InntektsmeldingDraft.created_at.desc(), InntektsmeldingDraft.id.desc())
    )
    if employee_id is not None:
        query = query.where(InntektsmeldingDraft.employee_id == employee_id)
    if status is not None:
        query = query.where(InntektsmeldingDraft.status == status)
    return list(await db.scalars(query))


def _append_note_within_limit(base: str, suffix: str | None, *, max_len: int = 500) -> str:
    """Append ``suffix`` onto ``base`` without exceeding ``max_len`` or truncating ``suffix``."""
    clean_base = base.strip()
    if not suffix:
        return clean_base[:max_len]
    clean_suffix = suffix.strip()
    if not clean_base:
        return clean_suffix[:max_len]
    combined = f"{clean_base} {clean_suffix}"
    if len(combined) <= max_len:
        return combined
    available = max_len - len(clean_suffix) - 1
    if available <= 0:
        return clean_suffix[:max_len]
    return f"{clean_base[:available].rstrip()} {clean_suffix}"


async def create_inntektsmelding_draft(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    ytelse: str = InntektsmeldingYtelse.SYKEPENGER.value,
    first_absence_day: date | None = None,
    absence_record_id: int | None = None,
    employer_period_start: date | None = None,
    employer_period_end: date | None = None,
    overridden_monthly_income: Decimal | None = None,
    employer_requests_refund: bool = True,
    refund_amount_monthly: Decimal | None = None,
    naturalytelser_dropped_monthly: Decimal = ZERO,
    nav_forespoersel_id: str | None = None,
    nav_ytelse_api: str | None = None,
    contact_name: str | None = None,
    contact_phone: str | None = None,
    aarsak_innsending: str = "Ny",
    endring_aarsaker: list[dict[str, Any]] | None = None,
    naturalytelser: list[dict[str, Any]] | None = None,
    refusjon_endringer: list[dict[str, Any]] | None = None,
    user_id: int | None = None,
) -> InntektsmeldingDraft:
    """Create a NAV Inntektsmelding draft with automatic 3-month § 8-28 salary calculation."""
    if ytelse not in _VALID_YTELSER:
        raise InvalidAbsenceDataError(f"ugyldig ytelsestype «{ytelse}»")
    if aarsak_innsending not in _VALID_AARSAK:
        raise InvalidAbsenceDataError("aarsak_innsending må være «Ny» eller «Endring»")
    if nav_ytelse_api is not None and nav_ytelse_api not in _VALID_NAV_APIS:
        raise InvalidAbsenceDataError("ugyldig NAV-tjeneste for inntektsmelding")
    clean_nav_ref = _validate_optional_uuid(nav_forespoersel_id)

    emp = await _load_employee(db, company, employee_id)

    linked_absence: AbsenceRecord | None = None
    if absence_record_id is not None:
        linked_absence = await get_absence(db, company, absence_record_id)
        if linked_absence.employee_id != emp.id:
            raise InvalidAbsenceDataError("valgt fravær tilhører ikke den valgte ansatte")

    resolved_first_day = (
        first_absence_day
        if first_absence_day is not None
        else (
            await _sick_spell_first_day(db, company, linked_absence)
            if linked_absence is not None
            else None
        )
    )
    if resolved_first_day is None:
        raise InvalidAbsenceDataError(
            "oppgi første fraværsdag eller knytt utkastet til en fraværsregistrering"
        )
    _check_date_in_range(resolved_first_day, label="første fraværsdag")

    agp_start = employer_period_start
    agp_end = employer_period_end
    if ytelse == InntektsmeldingYtelse.SYKEPENGER.value and agp_start is None and agp_end is None:
        agp_start = resolved_first_day
        agp_end = resolved_first_day + timedelta(days=EMPLOYER_SICK_PERIOD_DAYS - 1)
    if (agp_start is None) != (agp_end is None):
        raise InvalidAbsenceDataError("oppgi både startdato og sluttdato for arbeidsgiverperioden")
    if agp_start is not None and agp_end is not None:
        _check_date_in_range(agp_start, label="startdato for arbeidsgiverperioden")
        _check_date_in_range(agp_end, label="sluttdato for arbeidsgiverperioden")
        if agp_end < agp_start:
            raise InvalidAbsenceDataError(
                "sluttdato for arbeidsgiverperioden kan ikke være før startdato"
            )

    income_calc = await compute_three_month_income(db, company, emp, resolved_first_day)
    clean_calc = quantize_money(income_calc.monthly_income)

    clean_override: Decimal | None = None
    if overridden_monthly_income is not None:
        _check_fravaer_decimal(
            overridden_monthly_income,
            error_message="overstyrt månedsinntekt må være et gyldig ikke-negativt beløp",
        )
        if overridden_monthly_income < ZERO:
            raise InvalidAbsenceDataError("overstyrt månedsinntekt kan ikke være negativ")
        clean_override = quantize_money(overridden_monthly_income)

    effective_income = clean_override if clean_override is not None else clean_calc

    if refund_amount_monthly is not None:
        _check_fravaer_decimal(
            refund_amount_monthly,
            error_message="refusjonsbeløp per måned må være et gyldig ikke-negativt beløp",
        )
        if refund_amount_monthly < ZERO:
            raise InvalidAbsenceDataError("refusjonsbeløp per måned kan ikke være negativt")
        clean_refund = quantize_money(refund_amount_monthly) if employer_requests_refund else ZERO
    else:
        clean_refund = effective_income if employer_requests_refund else ZERO

    _check_fravaer_decimal(
        naturalytelser_dropped_monthly,
        error_message="bortfalte naturalytelser må være et gyldig ikke-negativt beløp",
    )
    if naturalytelser_dropped_monthly < ZERO:
        raise InvalidAbsenceDataError("bortfalte naturalytelser kan ikke være negative")
    clean_nat = quantize_money(naturalytelser_dropped_monthly)

    resolved_api = nav_ytelse_api or ytelse_to_nav_api_family(ytelse)
    clean_contact_name = _clean_fravaer_text(contact_name, max_len=120)
    clean_contact_phone = _clean_fravaer_text(contact_phone, max_len=32)
    monthly_6g_cap = quantize_money(six_g_cap_on(resolved_first_day) / Decimal("12"))
    provisional_note = provisional_6g_warning(
        resolved_first_day,
        capped_above_6g=effective_income > monthly_6g_cap,
    )
    basis_note = _append_note_within_limit(income_calc.note, provisional_note, max_len=500)

    draft = InntektsmeldingDraft(
        company_id=company.id,
        employee_id=emp.id,
        absence_record_id=linked_absence.id if linked_absence is not None else None,
        ytelse=ytelse,
        first_absence_day=resolved_first_day,
        employer_period_start=agp_start,
        employer_period_end=agp_end,
        calculated_monthly_income=clean_calc,
        overridden_monthly_income=clean_override,
        income_basis_note=basis_note,
        employer_requests_refund=employer_requests_refund,
        refund_amount_monthly=clean_refund,
        naturalytelser_dropped_monthly=clean_nat,
        status=InntektsmeldingStatus.UTKAST.value,
        nav_forespoersel_id=clean_nav_ref,
        nav_ytelse_api=resolved_api,
        contact_name=clean_contact_name,
        contact_phone=clean_contact_phone,
        aarsak_innsending=aarsak_innsending,
        endring_aarsaker_json=encode_json_list(endring_aarsaker),
        naturalytelser_json=encode_json_list(naturalytelser),
        refusjon_endringer_json=encode_json_list(refusjon_endringer),
        created_by_user_id=user_id,
        created_at=utc_now(),
    )
    db.add(draft)
    await db.flush()
    return await get_inntektsmelding_draft(db, company, draft.id)


async def update_inntektsmelding_draft(
    db: AsyncSession,
    *,
    company: Company,
    draft_id: int,
    employer_period_start: date | None = None,
    clear_employer_period: bool = False,
    employer_period_end: date | None = None,
    overridden_monthly_income: Decimal | None = None,
    clear_overridden_monthly_income: bool = False,
    employer_requests_refund: bool | None = None,
    refund_amount_monthly: Decimal | None = None,
    naturalytelser_dropped_monthly: Decimal | None = None,
    status: str | None = None,
    nav_forespoersel_id: str | None = None,
    clear_nav_forespoersel_id: bool = False,
    contact_name: str | None = None,
    contact_phone: str | None = None,
    aarsak_innsending: str | None = None,
    endring_aarsaker: list[dict[str, Any]] | None = None,
    naturalytelser: list[dict[str, Any]] | None = None,
    refusjon_endringer: list[dict[str, Any]] | None = None,
) -> InntektsmeldingDraft:
    """Update fields or status on a NAV Inntektsmelding draft."""
    if not _is_valid_pg_id(draft_id):
        raise InntektsmeldingNotFoundError("finner ikke utkastet til inntektsmelding")
    clean_contact_name = (
        _clean_fravaer_text(contact_name, max_len=120) if contact_name is not None else None
    )
    clean_contact_phone = (
        _clean_fravaer_text(contact_phone, max_len=32) if contact_phone is not None else None
    )
    locked_id = await db.scalar(
        select(InntektsmeldingDraft.id)
        .where(
            InntektsmeldingDraft.id == draft_id,
            InntektsmeldingDraft.company_id == company.id,
        )
        .with_for_update()
    )
    if locked_id is None:
        raise InntektsmeldingNotFoundError("finner ikke utkastet til inntektsmelding")
    draft = await get_inntektsmelding_draft(db, company, draft_id, populate_existing=True)

    if draft.status in (
        InntektsmeldingStatus.SENDT_NAV.value,
        InntektsmeldingStatus.GODKJENT_NAV.value,
    ):
        if draft.nav_status in ("SENDER", "USIKKER"):
            raise AbsenceStateError(
                "inntektsmeldingen er under innsending eller har usikker status hos NAV "
                "og kan ikke redigeres; oppdater status fra NAV først"
            )
        if aarsak_innsending != "Endring" or status is not None:
            raise AbsenceStateError(
                "inntektsmeldingen er allerede sendt til NAV og kan ikke endres uten "
                "aarsak_innsending='Endring'"
            )

    if status is not None:
        if status not in _MANUAL_IM_STATUSES:
            raise InvalidAbsenceDataError(
                f"ugyldig status «{status}» for manuell oppdatering av inntektsmelding"
            )
        draft.status = status

    if clear_nav_forespoersel_id:
        draft.nav_forespoersel_id = None
    elif nav_forespoersel_id is not None:
        draft.nav_forespoersel_id = _validate_optional_uuid(nav_forespoersel_id)

    if contact_name is not None:
        draft.contact_name = clean_contact_name
    if contact_phone is not None:
        draft.contact_phone = clean_contact_phone
    if aarsak_innsending is not None:
        if aarsak_innsending not in _VALID_AARSAK:
            raise InvalidAbsenceDataError("aarsak_innsending må være «Ny» eller «Endring»")
        draft.aarsak_innsending = aarsak_innsending
    if endring_aarsaker is not None:
        draft.endring_aarsaker_json = encode_json_list(endring_aarsaker)
    if naturalytelser is not None:
        draft.naturalytelser_json = encode_json_list(naturalytelser)
    if refusjon_endringer is not None:
        draft.refusjon_endringer_json = encode_json_list(refusjon_endringer)

    if clear_employer_period:
        draft.employer_period_start = None
        draft.employer_period_end = None
    else:
        new_start = (
            employer_period_start
            if employer_period_start is not None
            else draft.employer_period_start
        )
        new_end = (
            employer_period_end if employer_period_end is not None else draft.employer_period_end
        )
        if (new_start is None) != (new_end is None):
            raise InvalidAbsenceDataError(
                "oppgi både startdato og sluttdato for arbeidsgiverperioden"
            )
        if new_start is not None and new_end is not None:
            _check_date_in_range(new_start, label="startdato for arbeidsgiverperioden")
            _check_date_in_range(new_end, label="sluttdato for arbeidsgiverperioden")
            if new_end < new_start:
                raise InvalidAbsenceDataError(
                    "sluttdato for arbeidsgiverperioden kan ikke være før startdato"
                )
        draft.employer_period_start = new_start
        draft.employer_period_end = new_end

    if clear_overridden_monthly_income:
        draft.overridden_monthly_income = None
    elif overridden_monthly_income is not None:
        _check_fravaer_decimal(
            overridden_monthly_income,
            error_message="overstyrt månedsinntekt må være et gyldig ikke-negativt beløp",
        )
        if overridden_monthly_income < ZERO:
            raise InvalidAbsenceDataError("overstyrt månedsinntekt kan ikke være negativ")
        draft.overridden_monthly_income = quantize_money(overridden_monthly_income)

    if employer_requests_refund is not None:
        draft.employer_requests_refund = employer_requests_refund
        if not employer_requests_refund:
            draft.refund_amount_monthly = ZERO
        elif refund_amount_monthly is None and draft.refund_amount_monthly == ZERO:
            effective = (
                draft.overridden_monthly_income
                if draft.overridden_monthly_income is not None
                else draft.calculated_monthly_income
            )
            draft.refund_amount_monthly = effective

    if refund_amount_monthly is not None:
        _check_fravaer_decimal(
            refund_amount_monthly,
            error_message="refusjonsbeløp per måned må være et gyldig ikke-negativt beløp",
        )
        if refund_amount_monthly < ZERO:
            raise InvalidAbsenceDataError("refusjonsbeløp per måned kan ikke være negativt")
        draft.refund_amount_monthly = (
            quantize_money(refund_amount_monthly) if draft.employer_requests_refund else ZERO
        )

    if naturalytelser_dropped_monthly is not None:
        _check_fravaer_decimal(
            naturalytelser_dropped_monthly,
            error_message="bortfalte naturalytelser må være et gyldig ikke-negativt beløp",
        )
        if naturalytelser_dropped_monthly < ZERO:
            raise InvalidAbsenceDataError("bortfalte naturalytelser kan ikke være negative")
        draft.naturalytelser_dropped_monthly = quantize_money(naturalytelser_dropped_monthly)

    await db.flush()
    return await get_inntektsmelding_draft(db, company, draft.id)


async def _build_render_data(
    db: AsyncSession,
    company: Company,
    draft: InntektsmeldingDraft,
) -> InntektsmeldingRenderData:
    settings_row = await db.scalar(
        select(PayrollSettings).where(PayrollSettings.company_id == company.id)
    )
    emp = draft.employee
    af = _primary_employment(emp)
    return InntektsmeldingRenderData(
        draft_id=draft.id,
        company_name=company.name,
        company_orgnr=company.orgnr,
        underenhet_orgnr=settings_row.underenhet_orgnr if settings_row is not None else None,
        company_address=_company_address_line(company),
        employee_name=emp.full_name,
        employee_number=emp.employee_number,
        arbeidsforhold_id=af.arbeidsforhold_id if af is not None else None,
        fte_percent=af.fte_percent if af is not None else None,
        ytelse=draft.ytelse,
        status=draft.status,
        first_absence_day=draft.first_absence_day,
        employer_period_start=draft.employer_period_start,
        employer_period_end=draft.employer_period_end,
        calculated_monthly_income=draft.calculated_monthly_income,
        overridden_monthly_income=draft.overridden_monthly_income,
        income_basis_note=draft.income_basis_note,
        employer_requests_refund=draft.employer_requests_refund,
        refund_amount_monthly=draft.refund_amount_monthly,
        naturalytelser_dropped_monthly=draft.naturalytelser_dropped_monthly,
        contact_name=draft.contact_name,
        contact_phone=draft.contact_phone,
        aarsak_innsending=draft.aarsak_innsending,
        nav_innsending_id=draft.nav_innsending_id,
        endring_aarsaker=tuple(decode_json_list(draft.endring_aarsaker_json)),
    )


async def export_inntektsmelding_xml(
    db: AsyncSession,
    *,
    company: Company,
    draft_id: int,
    include_fnr: bool = False,
) -> tuple[str, str]:
    """Build NAV Inntektsmelding v1 XML and filename.

    Unmasked 11-digit ``fnr`` is included ONLY when ``include_fnr=True`` (human
    user with ``ledger:write``) and PII decryption is available; otherwise the
    employee's masked ``fnr_masked`` is emitted so agent keys never receive raw
    national IDs.
    """
    draft = await get_inntektsmelding_draft(db, company, draft_id)
    render_data = await _build_render_data(db, company, draft)

    fnr_is_masked = True
    fnr_val = draft.employee.fnr_masked
    if include_fnr and pii.is_pii_encryption_configured():
        fnr_val = pii.open_fnr(draft.employee.fnr_encrypted)
        fnr_is_masked = False

    xml_str = build_inntektsmelding_xml(
        render_data,
        employee_fnr_for_xml=fnr_val,
        fnr_is_masked=fnr_is_masked,
    )
    filename = f"inntektsmelding-{draft.id}-{draft.first_absence_day.isoformat()}.xml"
    return xml_str, filename


async def export_inntektsmelding_pdf(
    db: AsyncSession,
    *,
    company: Company,
    draft_id: int,
) -> tuple[bytes, str]:
    """Build pure-Python printable summary PDF (strictly zero ``fnr``) and filename."""
    draft = await get_inntektsmelding_draft(db, company, draft_id)
    render_data = await _build_render_data(db, company, draft)
    pdf_bytes = render_inntektsmelding_pdf(render_data)
    filename = f"inntektsmelding-{draft.id}-{draft.first_absence_day.isoformat()}.pdf"
    return pdf_bytes, filename


# --- 1-click NAV refund claim helper from approved absence ----------------------------


async def create_nav_refund_from_absence(
    db: AsyncSession,
    *,
    company: Company,
    absence_id: int,
    refund_amount: Decimal | None = None,
    feriepenger_refund_amount: Decimal = ZERO,
    booked_date: date | None = None,
    reference: str | None = None,
    note: str | None = None,
    user_id: int | None = None,
) -> tuple[AbsenceRecord, NavRefundClaim]:
    """Create and book a ``NavRefundClaim`` (1579/5800|5820 + AGA) from an approved absence."""
    if not _is_valid_pg_id(absence_id):
        raise AbsenceNotFoundError("finner ikke fraværsregistreringen")
    _reject_nul(reference)
    _reject_nul(note)
    if booked_date is not None:
        _check_date_in_range(booked_date, label="bokføringsdato")
    _check_fravaer_decimal(
        feriepenger_refund_amount,
        error_message="feriepengerefusjon må være et gyldig ikke-negativt beløp",
    )
    if feriepenger_refund_amount < ZERO:
        raise InvalidAbsenceDataError("feriepengerefusjon kan ikke være negativ")
    emp_id = await db.scalar(
        select(AbsenceRecord.employee_id).where(
            AbsenceRecord.id == absence_id, AbsenceRecord.company_id == company.id
        )
    )
    if emp_id is None:
        raise AbsenceNotFoundError("finner ikke fraværsregistreringen")
    await _lock_employee_for_absences(db, company_id=company.id, employee_id=int(emp_id))
    record = await get_absence(db, company, absence_id, for_update=True)
    if record.status != AbsenceStatus.GODKJENT.value:
        raise AbsenceStateError(
            "fraværet må være godkjent før det kan opprettes et NAV-refusjonskrav"
        )
    if record.kind not in (AbsenceKind.SYKEMELDING.value, AbsenceKind.FORELDREPERMISJON.value):
        raise AbsenceStateError(
            "bare sykemelding og foreldrepermisjon kan kobles til et NAV-refusjonskrav"
        )
    if record.nav_period_days <= 0:
        raise AbsenceStateError(
            "fraværet har ingen dager utover 16-dagers arbeidsgiverperiode å kreve refusjon for"
        )
    if record.nav_refund_claim_id is not None:
        raise AbsenceStateError("det er allerede opprettet et NAV-refusjonskrav for dette fraværet")

    if record.kind == AbsenceKind.SYKEMELDING.value:
        nav_kind = NavRefundKind.SYKEPENGER.value
        period_from = record.start_date + timedelta(days=record.employer_period_days)
    else:
        nav_kind = NavRefundKind.FORELDREPENGER.value
        period_from = record.start_date
    period_to = record.end_date

    emp = await _load_employee(db, company, record.employee_id)
    resolved_refund: Decimal
    provisional_note: str | None = None
    if refund_amount is not None:
        _check_fravaer_decimal(
            refund_amount,
            error_message="refusjonsbeløpet må være et gyldig beløp i kroner",
        )
        resolved_refund = quantize_money(refund_amount)
    else:
        first_absence_day = await _sick_spell_first_day(db, company, record)
        income_res = await compute_three_month_income(db, company, emp, first_absence_day)
        annual_cap = six_g_cap_on(first_absence_day)
        annual_income = income_res.monthly_income * Decimal("12")
        capped_annual = min(annual_income, annual_cap)
        provisional_note = provisional_6g_warning(
            first_absence_day,
            capped_above_6g=annual_income > annual_cap,
        )
        # NAV pays sykepenger/foreldrepenger for all Mon-Fri weekdays (including
        # weekday public holidays) at annual_basis / 260 (folketrygdloven § 8-10/§ 8-11).
        nav_weekdays = count_nav_weekdays(
            period_from, period_to, degree_percent=record.degree_percent
        )
        if capped_annual <= ZERO or nav_weekdays <= ZERO:
            raise InvalidAbsenceDataError(
                "kunne ikke beregne refusjonsbeløp automatisk; oppgi refusjonsbeløp manuelt"
            )
        resolved_refund = quantize_money(capped_annual * nav_weekdays / NAV_WEEKDAYS_PER_YEAR)

    if resolved_refund <= ZERO:
        raise InvalidAbsenceDataError("refusjonsbeløpet må være større enn 0 kr")

    resolved_ref = (reference or "").strip()[:128] or f"FRAVAER-{record.id}"
    base_note = (note or "").strip() or (
        f"Automatisk opprettet fra fravær #{record.id} "
        f"({record.nav_period_days} NAV-dager, grad {record.degree_percent:.0f} %)"
    )
    resolved_note = _append_note_within_limit(base_note, provisional_note, max_len=500)

    claim = await nav_refund.create_nav_refund(
        db,
        company=company,
        employee_id=record.employee_id,
        kind=nav_kind,
        period_from=period_from,
        period_to=period_to,
        refund_amount=resolved_refund,
        feriepenger_refund_amount=feriepenger_refund_amount,
        booked_date=booked_date,
        reference=resolved_ref,
        note=resolved_note,
        user_id=user_id,
    )

    record.nav_refund_claim_id = claim.id
    await db.flush()
    logger.info(
        "Linked NAV refund claim %s to absence %s for company %s",
        claim.id,
        record.id,
        company.id,
    )
    updated = await get_absence(db, company, record.id)
    return updated, claim
