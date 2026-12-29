"""Shared input parsers and response serializers for payroll (lønn) routes."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel
from sqlalchemy import inspect as sa_inspect

from myntos.api.deps import CurrentCompany, DbSession
from myntos.core.clock import oslo_today
from myntos.core.error_messages_en import localize_list
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT
from myntos.domain.lonn import aga, pii, service
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.domain.lonn.models import (
    Employee,
    Employment,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollSettings,
)
from myntos.integrations.altinn import systemregister

from .lonn_schemas import (
    EmployeeResponse,
    EmployeeTaxCardResponse,
    EmploymentResponse,
    LinkedTravelClaimResponse,
    PayrollDraftLineOverrideRequest,
    PayrollLineOverrideRequest,
    PayrollRunBenefitLineResponse,
    PayrollRunDeductionLineResponse,
    PayrollRunLineResponse,
    PayrollRunPaymentItemStatusResponse,
    PayrollRunPaymentStatusResponse,
    PayrollRunResponse,
    PayrollSettingsResponse,
    PayrollVariableLineRequest,
    PayrollVariableLineResponse,
)

_DECIMAL_SPACES_RE = re.compile(r"[\s\u00a0\u2009\u202f]+")
_STRICT_DECIMAL_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$", re.ASCII)
_DOT_THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(?:\.\d{3})+$", re.ASCII)
_COMMA_THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+$", re.ASCII)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$", re.ASCII)
_INT_RE = re.compile(r"^[+-]?\d+$", re.ASCII)
_MAX_EMPLOYMENT_DECIMAL_ABS = Decimal("999999999999.99")

_MONTHLY_SALARY_ERROR = "oppgi en gyldig fast månedslønn (skriv 0 ved ren timelønn)"
_FTE_PERCENT_ERROR = "oppgi en gyldig stillingsprosent mellom 0 og 100"
_HOURS_PER_WEEK_ERROR = "oppgi et gyldig antall timer per uke for 100 % stilling"
_START_DATE_ERROR = "oppgi en gyldig startdato (ÅÅÅÅ-MM-DD)"
_END_DATE_ERROR = "oppgi en gyldig sluttdato (ÅÅÅÅ-MM-DD)"
_PAYDAY_DATE_ERROR = "oppgi en gyldig utbetalingsdato (ÅÅÅÅ-MM-DD)"
_BIRTH_DATE_ERROR = "oppgi en gyldig fødselsdato (ÅÅÅÅ-MM-DD)"
_PERIOD_FROM_ERROR = "oppgi en gyldig fra-dato (ÅÅÅÅ-MM-DD)"
_PERIOD_TO_ERROR = "oppgi en gyldig til-dato (ÅÅÅÅ-MM-DD)"
_BOOKED_DATE_ERROR = "oppgi en gyldig bokføringsdato (ÅÅÅÅ-MM-DD)"
_AMOUNT_ERROR = "oppgi et gyldig beløp i kroner"
_HOURS_ERROR = "oppgi et gyldig antall timer"
_RATE_ERROR = "oppgi en gyldig timesats i kroner"
_EXTRA_TAX_AMOUNT_ERROR = "oppgi et gyldig ekstra skattetrekk i kroner (0 eller høyere)"
_EXTRA_TAX_PERCENT_ERROR = "oppgi en gyldig minimum skatteprosent mellom 0 og 100"
_TARGET_TAX_ERROR = "oppgi et gyldig skattetrekk i kroner (0 eller høyere)"
_YEAR_ERROR = "oppgi et gyldig inntektsår mellom 2020 og 2100"
_MONTH_ERROR = "oppgi en gyldig måned mellom 1 og 12"
_PAYDAY_DAY_ERROR = "standard utbetalingsdag må være mellom 1 og 31"
_FERIEPENGER_RATE_ERROR = "oppgi en gyldig feriepengesats (f.eks. 0.1200 for 12 %)"
_PROSENT_ERROR = "prosentsats må være mellom 0 og 100"
_FRIKORT_ERROR = "oppgi et gyldig frikortbeløp i kroner (0 eller høyere)"
_AGA_RATE_ERROR = "oppgi en gyldig arbeidsgiveravgiftssats (f.eks. 0.1410)"


def _parse_employment_decimal(
    raw: Decimal | str,
    *,
    error_message: str,
    error_cls: type[Exception] = InvalidPayrollDataError,
) -> Decimal:
    """Parse a user-typed or canonical decimal into a finite ``Decimal``.

    Accepts standard decimals as well as Norwegian spacing and comma formats
    (e.g. ``"55 000"``, ``"55 000,50"``, ``"55.000,50"``). Blank or malformed
    strings raise ``error_cls`` (default ``InvalidPayrollDataError``) so form
    mistakes return localized 422 refusals (WARNING) instead of raw Pydantic
    422s logged at ERROR.
    """
    if isinstance(raw, Decimal):
        if (
            not raw.is_finite()
            or abs(raw.adjusted()) > MAX_DECIMAL_EXPONENT
            or abs(raw) > _MAX_EMPLOYMENT_DECIMAL_ABS
        ):
            raise error_cls(error_message)
        return raw

    text = _DECIMAL_SPACES_RE.sub("", raw).replace("\u2212", "-")
    if not text:
        raise error_cls(error_message)
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            if text.count(",") != 1:
                raise error_cls(error_message)
            int_part, frac_part = text.split(",", 1)
            if not _DOT_THOUSANDS_RE.match(int_part) or not frac_part.isdigit():
                raise error_cls(error_message)
            text = f"{int_part.replace('.', '')}.{frac_part}"
        else:
            if text.count(".") != 1:
                raise error_cls(error_message)
            int_part, frac_part = text.split(".", 1)
            if not _COMMA_THOUSANDS_RE.match(int_part) or not frac_part.isdigit():
                raise error_cls(error_message)
            text = f"{int_part.replace(',', '')}.{frac_part}"
    elif "," in text:
        if text.count(",") != 1:
            raise error_cls(error_message)
        text = text.replace(",", ".")

    if not _STRICT_DECIMAL_RE.match(text):
        raise error_cls(error_message)
    try:
        parsed = Decimal(text)
    except InvalidOperation as err:
        raise error_cls(error_message) from err
    if (
        not parsed.is_finite()
        or abs(parsed.adjusted()) > MAX_DECIMAL_EXPONENT
        or abs(parsed) > _MAX_EMPLOYMENT_DECIMAL_ABS
    ):
        raise error_cls(error_message)
    return parsed


def _parse_employment_date(
    raw: date | str,
    *,
    error_message: str,
    error_cls: type[Exception] = InvalidPayrollDataError,
) -> date:
    """Parse an ISO calendar date (``YYYY-MM-DD``) or raise ``error_cls``."""
    if isinstance(raw, date):
        return raw
    cleaned = raw.strip()
    if not _ISO_DATE_RE.match(cleaned):
        raise error_cls(error_message)
    try:
        return date.fromisoformat(cleaned)
    except ValueError as err:
        raise error_cls(error_message) from err


def _parse_optional_decimal(
    raw: Decimal | str | None,
    *,
    error_message: str,
    blank_as_none: bool = True,
    error_cls: type[Exception] = InvalidPayrollDataError,
) -> Decimal | None:
    """Parse an optional Norwegian/ISO decimal string into ``Decimal | None``."""
    if raw is None:
        return None
    if isinstance(raw, str) and not raw.strip():
        if blank_as_none:
            return None
        raise error_cls(error_message)
    return _parse_employment_decimal(raw, error_message=error_message, error_cls=error_cls)


def _parse_optional_date(
    raw: date | str | None,
    *,
    error_message: str,
    blank_as_none: bool = True,
    error_cls: type[Exception] = InvalidPayrollDataError,
) -> date | None:
    """Parse an optional ISO calendar date string into ``date | None``."""
    if raw is None:
        return None
    if isinstance(raw, str) and not raw.strip():
        if blank_as_none:
            return None
        raise error_cls(error_message)
    return _parse_employment_date(raw, error_message=error_message, error_cls=error_cls)


def _parse_optional_int(
    raw: int | str | None,
    *,
    error_message: str,
    blank_as_none: bool = True,
    error_cls: type[Exception] = InvalidPayrollDataError,
) -> int | None:
    """Parse an optional integer string into ``int | None``."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise error_cls(error_message)
    if isinstance(raw, int):
        return raw
    cleaned = raw.strip()
    if not cleaned:
        if blank_as_none:
            return None
        raise error_cls(error_message)
    if not _INT_RE.match(cleaned):
        raise error_cls(error_message)
    return int(cleaned)


def _parse_int_in_range(
    raw: int | str,
    *,
    min_value: int,
    max_value: int,
    error_message: str,
    error_cls: type[Exception] = InvalidPayrollDataError,
) -> int:
    """Parse a required integer in ``[min_value, max_value]`` or raise ``error_cls``."""
    parsed = _parse_optional_int(
        raw, error_message=error_message, blank_as_none=False, error_cls=error_cls
    )
    if parsed is None or not (min_value <= parsed <= max_value):
        raise error_cls(error_message)
    return parsed


def _employment_response(row: Employment) -> EmploymentResponse:
    return EmploymentResponse(
        id=row.id,
        employee_id=row.employee_id,
        arbeidsforhold_id=row.arbeidsforhold_id,
        employment_type=row.employment_type,
        start_date=row.start_date,
        end_date=row.end_date,
        end_reason=row.end_reason,
        occupation_code=row.occupation_code,
        fte_percent=row.fte_percent,
        hours_per_week=row.hours_per_week,
        salary_type=row.salary_type,
        monthly_salary=row.monthly_salary,
        remuneration_type=row.remuneration_type,
        working_time_scheme=row.working_time_scheme,
        is_primary=row.is_primary,
    )


def _employee_response(emp: Employee) -> EmployeeResponse:
    state = sa_inspect(emp, raiseerr=False)
    loaded_cards = list(emp.tax_cards) if state is None or "tax_cards" not in state.unloaded else []
    return EmployeeResponse(
        id=emp.id,
        user_id=emp.user_id,
        employee_number=emp.employee_number,
        full_name=emp.full_name,
        email=emp.email,
        bank_account=emp.bank_account,
        fnr_masked=emp.fnr_masked,
        birth_date=emp.birth_date,
        address_line=emp.address_line,
        postal_code=emp.postal_code,
        city=emp.city,
        country_code=emp.country_code,
        feriepenger_rate=emp.feriepenger_rate,
        skattekort_type=emp.skattekort_type,
        skattekort_year=emp.skattekort_year,
        skattekort_tabell=emp.skattekort_tabell,
        skattekort_prosent=emp.skattekort_prosent,
        skattekort_frikort_belop=emp.skattekort_frikort_belop,
        skattekort_frikort_brukt=emp.skattekort_frikort_brukt,
        skattekort_source=emp.skattekort_source,
        skattekort_fetched_at=emp.skattekort_fetched_at,
        extra_tax_amount=emp.extra_tax_amount,
        extra_tax_min_percent=emp.extra_tax_min_percent,
        is_active=emp.is_active,
        employments=[_employment_response(e) for e in emp.employments],
        tax_cards=[
            EmployeeTaxCardResponse(
                year=tc.year,
                skattekort_type=tc.skattekort_type,
                skattekort_tabell=tc.skattekort_tabell,
                skattekort_prosent=tc.skattekort_prosent,
                skattekort_frikort_belop=tc.skattekort_frikort_belop,
                skattekort_frikort_brukt=tc.skattekort_frikort_brukt,
                skattekort_source=tc.skattekort_source,
                skattekort_fetched_at=tc.skattekort_fetched_at,
            )
            for tc in sorted(loaded_cards, key=lambda c: c.year)
        ],
    )


def _linked_claim_response(item: service.LinkedTravelClaimInfo) -> LinkedTravelClaimResponse:
    return LinkedTravelClaimResponse(
        id=item.id,
        claim_number=item.claim_number,
        claim_type=item.claim_type,
        status=item.status,
        employee_id=item.employee_id,
        claimant_name=item.claimant_name,
        title=item.title,
        total_amount=item.total_amount,
        tax_free_amount=item.tax_free_amount,
        taxable_amount=item.taxable_amount,
        is_booked=item.is_booked,
    )


def _run_line_response(line: PayrollRunLine, *, is_draft: bool = False) -> PayrollRunLineResponse:
    needs_hp_year = (
        is_draft
        and line.holiday_pay_payout > Decimal("0.00")
        and line.holiday_pay_prior_year_part is None
        and line.holiday_pay_same_year_part is None
    )
    return PayrollRunLineResponse(
        id=line.id,
        employee_id=line.employee_id,
        employment_id=line.employment_id,
        employee_name=line.employee_name,
        fnr_masked=line.employee.fnr_masked if line.employee else "****** *****",
        skattekort_type=line.skattekort_type,
        skattekort_tabell=line.skattekort_tabell,
        skattekort_prosent=line.skattekort_prosent,
        base_salary=line.base_salary,
        bonus=line.bonus,
        other_taxable=line.other_taxable,
        vacation_deduction=line.vacation_deduction,
        holiday_pay_payout=line.holiday_pay_payout,
        holiday_pay_prior_year_part=line.holiday_pay_prior_year_part,
        holiday_pay_same_year_part=line.holiday_pay_same_year_part,
        requires_holiday_pay_year_choice=needs_hp_year,
        travel_tax_free=line.travel_tax_free,
        travel_taxable=line.travel_taxable,
        net_deduction=line.net_deduction,
        taxable_benefits=line.taxable_benefits,
        garnishment_deduction=line.garnishment_deduction,
        gross_salary=line.gross_salary,
        forskuddstrekk=line.forskuddstrekk,
        extra_forskuddstrekk=line.extra_forskuddstrekk,
        extra_tax_override_amount=line.extra_tax_override_amount,
        extra_tax_override_min_percent=line.extra_tax_override_min_percent,
        target_forskuddstrekk_override=line.target_forskuddstrekk_override,
        net_pay=line.net_pay,
        feriepenger_basis=line.feriepenger_basis,
        feriepenger_rate=line.feriepenger_rate,
        feriepenger_accrued=line.feriepenger_accrued,
        aga_basis=line.aga_basis,
        aga_amount=line.aga_amount,
        aga_feriepenger_accrued=line.aga_feriepenger_accrued,
        otp_basis=line.otp_basis,
        otp_amount=line.otp_amount,
        has_payslip_pdf=line.payslip_storage_key is not None,
        variable_lines=[
            PayrollVariableLineResponse(
                id=vl.id,
                employee_id=vl.employee_id,
                kind=vl.kind,
                description=vl.description,
                hours=vl.hours,
                rate=vl.rate,
                amount=vl.amount,
                feriepenger_eligible=vl.feriepenger_eligible,
                is_net_deduction=vl.is_net_deduction,
                pay_code_id=vl.pay_code_id,
                gl_account=vl.gl_account,
                aga_liable=vl.aga_liable,
                taxable=vl.taxable,
                amelding_beskrivelse=vl.amelding_beskrivelse,
            )
            for vl in line.variable_lines
        ],
        benefit_lines=[
            PayrollRunBenefitLineResponse(
                id=bl.id,
                benefit_id=bl.benefit_id,
                benefit_kind=bl.benefit_kind,
                description=bl.description,
                gl_account=bl.gl_account,
                taxable_value=bl.taxable_value,
            )
            for bl in line.benefit_lines
        ],
        deduction_lines=[
            PayrollRunDeductionLineResponse(
                id=dl.id,
                deduction_id=dl.deduction_id,
                deduction_kind=dl.deduction_kind,
                creditor_name=dl.creditor_name,
                gl_account=dl.gl_account,
                amount=dl.amount,
            )
            for dl in line.deduction_lines
        ],
    )


def _payment_item_response(
    item: service.PayrollRunPaymentItemStatus,
) -> PayrollRunPaymentItemStatusResponse:
    return PayrollRunPaymentItemStatusResponse(
        account_number=item.account_number,
        run_amount=item.run_amount,
        remaining_amount=item.remaining_amount,
        account_balance=item.account_balance,
        status=item.status,
    )


def _payment_status_response(
    ps: service.PayrollRunPaymentStatus | None,
) -> PayrollRunPaymentStatusResponse | None:
    if ps is None:
        return None
    return PayrollRunPaymentStatusResponse(
        net_salary=_payment_item_response(ps.net_salary),
        forskuddstrekk=_payment_item_response(ps.forskuddstrekk),
        aga=_payment_item_response(ps.aga),
        open_count=ps.open_count,
        all_settled=ps.all_settled,
    )


def _run_response(
    run: PayrollRun,
    *,
    travel_claims: list[service.LinkedTravelClaimInfo] | None = None,
    payment_status: service.PayrollRunPaymentStatus | None = None,
) -> PayrollRunResponse:
    is_draft = run.status == PayrollRunStatus.UTKAST.value
    line_responses = [_run_line_response(ln, is_draft=is_draft) for ln in run.lines]
    warnings = list(service.negative_net_pay_warnings(run.lines))
    for ln_resp in line_responses:
        if ln_resp.requires_holiday_pay_year_choice:
            warnings.append(
                f"{ln_resp.employee_name} får utbetalt {ln_resp.holiday_pay_payout:.2f} kr i "
                f"feriepenger uten registrert opptjening fra {run.year - 1} i Myntos. Velg om "
                f"feriepengene er opptjent i {run.year - 1} (trekkfritt) eller i {run.year} "
                "(skattepliktig) før bokføring."
            )
    return PayrollRunResponse(
        id=run.id,
        year=run.year,
        month=run.month,
        period=run.period,
        payday=run.payday,
        status=run.status,
        is_june_settlement=run.is_june_settlement,
        halv_skatt=run.halv_skatt,
        aga_zone=run.aga_zone,
        aga_beregningsregel=run.aga_beregningsregel,
        aga_rate=run.aga_rate,
        otp_rate=run.otp_rate,
        forskuddstrekk_due_date=aga.forskuddstrekk_due_date(run.payday),
        aga_due_date=aga.bimonthly_aga_due_date(run.year, run.month),
        skatteetaten_payment_account=aga.SKATTEETATEN_PAYMENT_ACCOUNT,
        total_gross=run.total_gross,
        total_holiday_pay_payout=run.total_holiday_pay_payout,
        total_vacation_deduction=run.total_vacation_deduction,
        total_forskuddstrekk=run.total_forskuddstrekk,
        total_net=run.total_net,
        total_aga=run.total_aga,
        total_feriepenger_accrued=run.total_feriepenger_accrued,
        total_aga_feriepenger_accrued=run.total_aga_feriepenger_accrued,
        total_otp=run.total_otp,
        total_travel_tax_free=run.total_travel_tax_free,
        total_travel_taxable=run.total_travel_taxable,
        total_net_deduction=run.total_net_deduction,
        total_taxable_benefits=run.total_taxable_benefits,
        total_garnishment_deduction=run.total_garnishment_deduction,
        transaction_pk=run.transaction_pk,
        reversal_transaction_pk=run.reversal_transaction_pk,
        reversal_reason=run.reversal_reason,
        created_at=run.created_at,
        posted_at=run.posted_at,
        reversed_at=run.reversed_at,
        lines=line_responses,
        travel_claims=[_linked_claim_response(c) for c in (travel_claims or [])],
        payment_status=_payment_status_response(payment_status),
        warnings=localize_list(warnings),
        holiday_pay_year_required=any(
            ln_resp.requires_holiday_pay_year_choice for ln_resp in line_responses
        ),
    )


async def _settings_response(
    db: DbSession, company_context: CurrentCompany, row: PayrollSettings
) -> PayrollSettingsResponse:
    skattekort_avail = service.is_skattekort_available()
    sysuser = (
        await systemuser_service.approved_for_resource(
            db, company_context.company, systemregister.SKATTEKORT_RESOURCE
        )
        if skattekort_avail
        else None
    )
    today = oslo_today()
    display_aga_year = max(
        aga.SUPPORTED_AGA_YEARS[0],
        min(today.year, aga.SUPPORTED_AGA_YEARS[-1]),
    )
    catchup_warnings = await service.age_59_feriepenger_catchup_warnings(
        db, company_context.company, year=today.year
    )
    if today.month <= 6:
        catchup_warnings.extend(
            await service.age_59_feriepenger_catchup_warnings(
                db, company_context.company, year=today.year - 1
            )
        )
    return PayrollSettingsResponse(
        company_id=company_context.company.id,
        underenhet_orgnr=row.underenhet_orgnr,
        aga_zone=row.aga_zone,
        aga_beregningsregel=row.aga_beregningsregel,
        aga_rate=aga.aga_rate(
            row.aga_zone, year=display_aga_year, beregningsregel=row.aga_beregningsregel
        ),
        default_feriepenger_rate=row.default_feriepenger_rate,
        otp_rate=row.otp_rate,
        otp_provider_name=row.otp_provider_name,
        otp_provider_orgnr=row.otp_provider_orgnr,
        default_payday_day=row.default_payday_day,
        show_manual_tax_withholding=row.show_manual_tax_withholding,
        skatteetaten_payment_account=aga.SKATTEETATEN_PAYMENT_ACCOUNT,
        pii_configured=pii.is_pii_encryption_configured(),
        skattekort_available=skattekort_avail,
        systembruker_skattekort_klar=skattekort_avail and sysuser is not None,
        feriepenger_catchup_warnings=localize_list(catchup_warnings),
        updated_at=row.updated_at,
    )


def _parse_extra_tax_override_field(
    item: BaseModel,
    field_name: str,
    *,
    error_message: str,
) -> Decimal | None:
    """Resolve an optional per-run extra-tax override field using ``model_fields_set``.

    - Field omitted -> ``None`` (inherit employee standing setting or draft default).
    - Field explicitly ``null`` or ``0`` -> ``Decimal("0.00")`` (disable extra tax for this run).
    - Field set to a numeric value -> parsed ``Decimal``.
    """
    if field_name not in item.model_fields_set:
        return None
    raw = getattr(item, field_name)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return Decimal("0.00")
    return _parse_employment_decimal(raw, error_message=error_message)


def _parse_optional_target_tax(raw: Decimal | str | None) -> Decimal | None:
    """Parse an optional target total withholding tax in NOK (None/blank -> automatic)."""
    if raw is None:
        return None
    if isinstance(raw, str) and not raw.strip():
        return None
    return _parse_employment_decimal(raw, error_message=_TARGET_TAX_ERROR)


def _to_overrides(items: list[PayrollLineOverrideRequest]) -> list[service.LineOverrideInput]:
    return [
        service.LineOverrideInput(
            employee_id=item.employee_id,
            base_salary=_parse_optional_decimal(item.base_salary, error_message=_AMOUNT_ERROR),
            bonus=(
                _parse_optional_decimal(item.bonus, error_message=_AMOUNT_ERROR) or Decimal("0.00")
            ),
            other_taxable=(
                _parse_optional_decimal(item.other_taxable, error_message=_AMOUNT_ERROR)
                or Decimal("0.00")
            ),
            vacation_deduction=(
                _parse_optional_decimal(item.vacation_deduction, error_message=_AMOUNT_ERROR)
                or Decimal("0.00")
            ),
            holiday_pay_payout=_parse_optional_decimal(
                item.holiday_pay_payout, error_message=_AMOUNT_ERROR
            ),
            holiday_pay_earning_year=item.holiday_pay_earning_year,
            holiday_pay_prior_year_part=_parse_optional_decimal(
                item.holiday_pay_prior_year_part, error_message=_AMOUNT_ERROR
            ),
            holiday_pay_same_year_part=_parse_optional_decimal(
                item.holiday_pay_same_year_part, error_message=_AMOUNT_ERROR
            ),
            extra_tax_amount=_parse_extra_tax_override_field(
                item, "extra_tax_amount", error_message=_EXTRA_TAX_AMOUNT_ERROR
            ),
            extra_tax_min_percent=_parse_extra_tax_override_field(
                item, "extra_tax_min_percent", error_message=_EXTRA_TAX_PERCENT_ERROR
            ),
            target_forskuddstrekk=_parse_optional_target_tax(item.target_forskuddstrekk),
        )
        for item in items
    ]


def _to_draft_override_patches(
    items: list[PayrollDraftLineOverrideRequest],
) -> list[service.DraftLineOverridePatch]:
    return [
        service.DraftLineOverridePatch(
            employee_id=item.employee_id,
            base_salary=_parse_optional_decimal(item.base_salary, error_message=_AMOUNT_ERROR),
            bonus=_parse_optional_decimal(item.bonus, error_message=_AMOUNT_ERROR),
            other_taxable=_parse_optional_decimal(item.other_taxable, error_message=_AMOUNT_ERROR),
            vacation_deduction=_parse_optional_decimal(
                item.vacation_deduction, error_message=_AMOUNT_ERROR
            ),
            holiday_pay_payout=_parse_optional_decimal(
                item.holiday_pay_payout, error_message=_AMOUNT_ERROR
            ),
            holiday_pay_earning_year=item.holiday_pay_earning_year,
            holiday_pay_prior_year_part=_parse_optional_decimal(
                item.holiday_pay_prior_year_part, error_message=_AMOUNT_ERROR
            ),
            holiday_pay_same_year_part=_parse_optional_decimal(
                item.holiday_pay_same_year_part, error_message=_AMOUNT_ERROR
            ),
            extra_tax_amount=_parse_extra_tax_override_field(
                item, "extra_tax_amount", error_message=_EXTRA_TAX_AMOUNT_ERROR
            ),
            extra_tax_min_percent=_parse_extra_tax_override_field(
                item, "extra_tax_min_percent", error_message=_EXTRA_TAX_PERCENT_ERROR
            ),
            clear_extra_tax_amount_override=item.clear_extra_tax_amount_override,
            clear_extra_tax_min_percent_override=item.clear_extra_tax_min_percent_override,
            target_forskuddstrekk=_parse_optional_target_tax(item.target_forskuddstrekk),
            clear_target_forskuddstrekk_override=item.clear_target_forskuddstrekk_override,
        )
        for item in items
    ]


def _to_variable_lines(
    items: list[PayrollVariableLineRequest],
) -> list[service.VariableLineInput]:
    return [
        service.VariableLineInput(
            employee_id=item.employee_id,
            kind=item.kind,
            description=item.description,
            hours=_parse_optional_decimal(item.hours, error_message=_HOURS_ERROR),
            rate=_parse_optional_decimal(item.rate, error_message=_RATE_ERROR),
            amount=_parse_optional_decimal(item.amount, error_message=_AMOUNT_ERROR),
            feriepenger_eligible=item.feriepenger_eligible,
            is_net_deduction=item.is_net_deduction,
            pay_code_id=item.pay_code_id,
            gl_account=item.gl_account,
            aga_liable=item.aga_liable,
            taxable=item.taxable,
            amelding_beskrivelse=item.amelding_beskrivelse,
        )
        for item in items
    ]
