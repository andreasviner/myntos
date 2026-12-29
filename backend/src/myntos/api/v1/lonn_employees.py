"""Payroll settings, employee, employment, skattekort, and employee user-link routes."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Request, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_send,
    key_write,
)
from myntos.core.security import is_portal_origin
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import NotForAgentKeysError
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.lonn import service

from .lonn_helpers import (
    _BIRTH_DATE_ERROR,
    _END_DATE_ERROR,
    _EXTRA_TAX_AMOUNT_ERROR,
    _EXTRA_TAX_PERCENT_ERROR,
    _FERIEPENGER_RATE_ERROR,
    _FRIKORT_ERROR,
    _FTE_PERCENT_ERROR,
    _HOURS_PER_WEEK_ERROR,
    _MONTHLY_SALARY_ERROR,
    _PAYDAY_DAY_ERROR,
    _PROSENT_ERROR,
    _START_DATE_ERROR,
    _YEAR_ERROR,
    _employee_response,
    _employment_response,
    _parse_employment_date,
    _parse_employment_decimal,
    _parse_int_in_range,
    _parse_optional_date,
    _parse_optional_decimal,
    _settings_response,
)
from .lonn_schemas import (
    _OTP_RATE_ERROR,
    CreateEmployeeRequest,
    CreateEmploymentRequest,
    EmployeeResponse,
    EmploymentResponse,
    FetchSkattekortRequest,
    FetchSkattekortResponse,
    LinkEmployeeUserRequest,
    ManualSkattekortRequest,
    PayrollSettingsResponse,
    UpdateEmployeeRequest,
    UpdateEmploymentRequest,
    UpdatePayrollSettingsRequest,
)

router = APIRouter()


@router.get("/companies/{company_id}/lonn/innstillinger", openapi_extra=KEY_READ)
async def get_payroll_settings(context: CurrentCompany, db: DbSession) -> PayrollSettingsResponse:
    """Read the company's payroll settings (underenhet orgnr, AGA zone, feriepenger, OTP).

    Returns default Norwegian AS values (zone 1 at 14.1 %, 12.0 % feriepenger,
    2.0 % OTP, payday on the 25th) before settings have been saved explicitly,
    along with Skatteetaten's direct withholding-tax payment account
    (``76940524802`` under the 2026 reform) and whether Maskinporten systembruker
    is ready for electronic tax-card fetching. Needs ``ledger:read``; keys need
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = await service.get_settings_for_company(db, context.company)
    return await _settings_response(db, context, row)


@router.put(
    "/companies/{company_id}/lonn/innstillinger",
    openapi_extra=key_write("endre lønnsinnstillinger"),
)
async def update_payroll_settings(
    payload: UpdatePayrollSettingsRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PayrollSettingsResponse:
    """Save the company's payroll settings.

    Configures ``underenhet_orgnr`` (9-digit virksomhetsnummer required by
    A-melding), ``aga_zone`` (``1``, ``1a``, ``2``, ``3``, ``4``, ``4a``, ``5``),
    ``aga_beregningsregel`` (``generelleNaeringer`` or ``landbruk``),
    ``default_feriepenger_rate`` (``0.1020``, ``0.1200``, ``0.1250``, ``0.1430``, or
    ``0.0000`` for no holiday pay, meant for someone the Holidays Act does not
    cover, such as an owner who is the company's only employee),
    ``otp_rate`` (0.00 to 0.25), optional OTP provider info, default payday
    (1-31), and optional ``show_manual_tax_withholding`` (UI toggle showing a
    direct per-run total withholding column; defaults to ``false``). Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    default_fp_rate = _parse_employment_decimal(
        payload.default_feriepenger_rate, error_message=_FERIEPENGER_RATE_ERROR
    )
    otp_rate = _parse_employment_decimal(payload.otp_rate, error_message=_OTP_RATE_ERROR)
    payday_day = _parse_int_in_range(
        payload.default_payday_day,
        min_value=1,
        max_value=31,
        error_message=_PAYDAY_DAY_ERROR,
    )
    row = await service.upsert_settings(
        db,
        company=context.company,
        user_id=user.id,
        underenhet_orgnr=payload.underenhet_orgnr,
        aga_zone=payload.aga_zone,
        aga_beregningsregel=payload.aga_beregningsregel,
        default_feriepenger_rate=default_fp_rate,
        otp_rate=otp_rate,
        otp_provider_name=payload.otp_provider_name,
        otp_provider_orgnr=payload.otp_provider_orgnr,
        default_payday_day=payday_day,
        show_manual_tax_withholding=payload.show_manual_tax_withholding,
    )
    return await _settings_response(db, context, row)


def _portal_employee_response(emp: EmployeeResponse) -> EmployeeResponse:
    """Minimal employee projection for separated portal origins (SEC-31).

    Exposes only identity/link fields needed by the invite picker on
    ``timelister.myntos.no``; strips bank account, national ID, address,
    tax card details, and salary/employment figures.
    """
    return EmployeeResponse(
        id=emp.id,
        user_id=emp.user_id,
        employee_number=None,
        full_name=emp.full_name,
        email=emp.email,
        bank_account=None,
        fnr_masked="",
        birth_date=None,
        address_line=None,
        postal_code=None,
        city=None,
        country_code="",
        feriepenger_rate=None,
        skattekort_type="",
        skattekort_year=None,
        skattekort_tabell=None,
        skattekort_prosent=None,
        skattekort_frikort_belop=None,
        skattekort_frikort_brukt=Decimal("0.00"),
        skattekort_source=None,
        skattekort_fetched_at=None,
        extra_tax_amount=None,
        extra_tax_min_percent=None,
        is_active=emp.is_active,
        employments=[],
        tax_cards=[],
    )


@router.get("/companies/{company_id}/lonn/ansatte", openapi_extra=KEY_READ)
async def list_employees(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    include_inactive: Annotated[bool, Query()] = False,
) -> list[EmployeeResponse]:
    """List the company's employees, their tax-card metadata, and employments.

    National IDs (fødselsnummer / D-nummer) are encrypted at rest and returned
    strictly masked (``fnr_masked``, e.g. ``150585 *****``). Pass
    ``include_inactive=true`` to include deactivated employees. Needs
    ``ledger:read``; keys need ``read``. From separated portal origins
    (``timelister.myntos.no``), requires ``member:manage`` and strips bank,
    address, tax-card, and salary fields (SEC-31).
    """
    if is_portal_origin(request):
        require_permission(context.membership.role, Permission.MEMBER_MANAGE)
        rows = await service.list_employees(db, context.company, include_inactive=include_inactive)
        return [_portal_employee_response(_employee_response(emp)) for emp in rows]
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_employees(db, context.company, include_inactive=include_inactive)
    return [_employee_response(emp) for emp in rows]


@router.post(
    "/companies/{company_id}/lonn/ansatte",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("registrere en ansatt"),
)
async def create_employee(
    payload: CreateEmployeeRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmployeeResponse:
    """Register an employee on the company.

    Validates the 11-digit Norwegian fødselsnummer or D-nummer (mod-11, real and
    Tenor synthetic numbers accepted), encrypts it with Fernet, and stores a
    keyed HMAC-SHA256 digest for per-company deduplication. Optional standing
    voluntary extra tax withholding (``extra_tax_amount`` in NOK >= 0 and/or
    ``extra_tax_min_percent`` in (0, 100], skattebetalingsloven § 5-5 andre ledd)
    is stored separately from the official skattekort so Skatteetaten refreshes
    never overwrite it.

    Security rule 5: an API key may never set an employee's ``bank_account``
    (payee kontonummer). Omit ``bank_account`` when calling with an agent key;
    passing a bank account with an agent key refuses with 403
    ``not_for_agent_keys``. Refusals: 409 ``duplicate_employee``, 422
    ``invalid_payroll_data``, 503 ``payroll_pii_not_available`` when encryption
    is unconfigured. Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if context.agent_key is not None and (payload.bank_account or "").strip():
        raise NotForAgentKeysError(
            "en API-nøkkel kan ikke sette bankkontonummer for ansatte. Personen må legge inn "
            "kontonummer selv i Myntos."
        )
    birth_date = _parse_optional_date(payload.birth_date, error_message=_BIRTH_DATE_ERROR)
    feriepenger_rate = _parse_optional_decimal(
        payload.feriepenger_rate, error_message=_FERIEPENGER_RATE_ERROR
    )
    extra_tax_amount = _parse_optional_decimal(
        payload.extra_tax_amount, error_message=_EXTRA_TAX_AMOUNT_ERROR
    )
    extra_tax_min_percent = _parse_optional_decimal(
        payload.extra_tax_min_percent, error_message=_EXTRA_TAX_PERCENT_ERROR
    )
    emp = await service.create_employee(
        db,
        company=context.company,
        full_name=payload.full_name,
        fnr=payload.fnr,
        employee_number=payload.employee_number,
        email=payload.email,
        bank_account=payload.bank_account,
        birth_date=birth_date,
        address_line=payload.address_line,
        postal_code=payload.postal_code,
        city=payload.city,
        country_code=payload.country_code,
        feriepenger_rate=feriepenger_rate,
        extra_tax_amount=extra_tax_amount,
        extra_tax_min_percent=extra_tax_min_percent,
    )
    return _employee_response(emp)


@router.get("/companies/{company_id}/lonn/ansatte/{employee_id}", openapi_extra=KEY_READ)
async def get_employee(
    employee_id: int, context: CurrentCompany, db: DbSession
) -> EmployeeResponse:
    """Read one employee's details, masked fødselsnummer, tax card, and employments.

    Refusals: 404 ``employee_not_found`` when the id is not on this company.
    Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    emp = await service.get_employee(db, context.company, employee_id)
    return _employee_response(emp)


@router.patch(
    "/companies/{company_id}/lonn/ansatte/{employee_id}",
    openapi_extra=key_write("endre opplysninger om en ansatt"),
)
async def update_employee(
    employee_id: int,
    payload: UpdateEmployeeRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmployeeResponse:
    """Update employee details, feriepenger rate, voluntary extra tax, or active status.

    ``feriepenger_rate`` overrides the company default with the same values as
    the settings (``0.0000`` included, for no holiday pay);
    ``clear_feriepenger_rate`` returns the employee to the company default.

    Supports standing voluntary extra tax withholding (``extra_tax_amount`` in
    NOK >= 0 and/or ``extra_tax_min_percent`` in (0, 100], skattebetalingsloven
    § 5-5 andre ledd); pass ``null`` (or ``clear_extra_tax_amount`` /
    ``clear_extra_tax_min_percent``) to remove a standing extra withholding.
    Voluntary extra withholding is strictly one-way (can only increase tax above
    the official skattekort, never reduce it) and survives Skatteetaten
    skattekort refreshes.

    Security rule 5: an API key may never set or change ``bank_account``.
    Including ``bank_account`` in the payload when calling with an agent key
    refuses with 403 ``not_for_agent_keys``. Refusals: 404 ``employee_not_found``,
    422 ``invalid_payroll_data``. Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    update_bank = "bank_account" in payload.model_fields_set
    if context.agent_key is not None and update_bank:
        raise NotForAgentKeysError(
            "en API-nøkkel kan ikke sette eller endre bankkontonummer for ansatte. Personen må "
            "gjøre dette selv i Myntos."
        )
    update_extra_amt = "extra_tax_amount" in payload.model_fields_set
    update_extra_pct = "extra_tax_min_percent" in payload.model_fields_set
    birth_date = _parse_optional_date(payload.birth_date, error_message=_BIRTH_DATE_ERROR)
    feriepenger_rate = _parse_optional_decimal(
        payload.feriepenger_rate, error_message=_FERIEPENGER_RATE_ERROR
    )
    extra_tax_amount = _parse_optional_decimal(
        payload.extra_tax_amount, error_message=_EXTRA_TAX_AMOUNT_ERROR
    )
    extra_tax_min_percent = _parse_optional_decimal(
        payload.extra_tax_min_percent, error_message=_EXTRA_TAX_PERCENT_ERROR
    )
    clear_fields = {
        fname
        for fname in (
            "employee_number",
            "email",
            "birth_date",
            "address_line",
            "postal_code",
            "city",
        )
        if fname in payload.model_fields_set
        and (
            getattr(payload, fname) is None
            or (isinstance(getattr(payload, fname), str) and not getattr(payload, fname).strip())
        )
    }
    emp = await service.update_employee(
        db,
        company=context.company,
        employee_id=employee_id,
        full_name=payload.full_name,
        employee_number=payload.employee_number,
        email=payload.email,
        bank_account=payload.bank_account,
        update_bank_account=update_bank,
        birth_date=birth_date,
        address_line=payload.address_line,
        postal_code=payload.postal_code,
        city=payload.city,
        country_code=payload.country_code,
        feriepenger_rate=feriepenger_rate,
        clear_feriepenger_rate=payload.clear_feriepenger_rate,
        extra_tax_amount=extra_tax_amount,
        update_extra_tax_amount=update_extra_amt,
        clear_extra_tax_amount=payload.clear_extra_tax_amount,
        extra_tax_min_percent=extra_tax_min_percent,
        update_extra_tax_min_percent=update_extra_pct,
        clear_extra_tax_min_percent=payload.clear_extra_tax_min_percent,
        is_active=payload.is_active,
        clear_fields=clear_fields,
    )
    return _employee_response(emp)


@router.put(
    "/companies/{company_id}/lonn/ansatte/{employee_id}/skattekort",
    openapi_extra=key_write("registrere eller endre skattekort for en ansatt"),
)
async def set_manual_skattekort(
    employee_id: int,
    payload: ManualSkattekortRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmployeeResponse:
    """Manually set or update an employee's tax card (fallback when not fetched electronically).

    Supports ``tabellkort`` (2026 tables 8000-9150, optional secondary ``prosent``),
    ``prosentkort``, ``frikort`` (with ``frikort_belop`` and ``frikort_brukt``),
    ``kildeskatt`` (flat rate, no half-tax, no tax-free June holiday pay), or
    ``mangler`` (triggers statutory 50 % deduction). Needs ``ledger:write``;
    keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    year = _parse_int_in_range(
        payload.year, min_value=2020, max_value=2100, error_message=_YEAR_ERROR
    )
    prosent = _parse_optional_decimal(payload.prosent, error_message=_PROSENT_ERROR)
    frikort_belop = _parse_optional_decimal(payload.frikort_belop, error_message=_FRIKORT_ERROR)
    frikort_brukt = _parse_optional_decimal(payload.frikort_brukt, error_message=_FRIKORT_ERROR)
    emp = await service.set_manual_skattekort(
        db,
        company=context.company,
        employee_id=employee_id,
        skattekort_type=payload.skattekort_type,
        year=year,
        tabellnummer=payload.tabellnummer,
        prosent=prosent,
        frikort_belop=frikort_belop,
        frikort_brukt=frikort_brukt,
    )
    return _employee_response(emp)


@router.post(
    "/companies/{company_id}/lonn/ansatte/{employee_id}/arbeidsforhold",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette et arbeidsforhold"),
)
async def create_employment(
    employee_id: int,
    payload: CreateEmploymentRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmploymentResponse:
    """Create an employment contract (arbeidsforhold) for an employee.

    Required for A-melding reporting and automatic fixed monthly salary
    calculation. ``occupation_code`` is an optional 7-digit STYRK-98
    (Yrkeskatalogen, SSB Klass 145) code (for example ``1310101`` for daglig
    leder with fewer than 10 employees, or ``1210203`` with 10 or more). When
    omitted or blank, ``null`` is stored (no fabricated default); active
    ordinary and maritime employments require an occupation code before
    A-melding submission. ``arbeidsforhold_id`` is generated automatically if
    omitted. Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    start_date = _parse_employment_date(payload.start_date, error_message=_START_DATE_ERROR)
    end_date = _parse_optional_date(payload.end_date, error_message=_END_DATE_ERROR)
    monthly_salary = _parse_employment_decimal(
        payload.monthly_salary, error_message=_MONTHLY_SALARY_ERROR
    )
    fte_percent = _parse_employment_decimal(payload.fte_percent, error_message=_FTE_PERCENT_ERROR)
    hours_per_week = _parse_employment_decimal(
        payload.hours_per_week, error_message=_HOURS_PER_WEEK_ERROR
    )
    row = await service.create_employment(
        db,
        company=context.company,
        employee_id=employee_id,
        start_date=start_date,
        monthly_salary=monthly_salary,
        arbeidsforhold_id=payload.arbeidsforhold_id,
        employment_type=payload.employment_type,
        end_date=end_date,
        end_reason=payload.end_reason,
        occupation_code=payload.occupation_code,
        fte_percent=fte_percent,
        hours_per_week=hours_per_week,
        salary_type=payload.salary_type,
        remuneration_type=payload.remuneration_type,
        working_time_scheme=payload.working_time_scheme,
        is_primary=payload.is_primary,
    )
    return _employment_response(row)


@router.patch(
    "/companies/{company_id}/lonn/arbeidsforhold/{employment_id}",
    openapi_extra=key_write("endre et arbeidsforhold"),
)
async def update_employment(
    employment_id: int,
    payload: UpdateEmploymentRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmploymentResponse:
    """Update an existing employment (start date, salary, FTE %, occupation code, or end date).

    Pass a 7-digit STYRK-98 (Yrkeskatalogen) ``occupation_code`` to set or
    change it, or pass ``null`` / ``""`` to clear it (omitting the field leaves
    it unchanged). Refusals: 404 ``employment_not_found``, 422
    ``invalid_payroll_data``. Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    start_date = (
        _parse_employment_date(payload.start_date, error_message=_START_DATE_ERROR)
        if payload.start_date is not None
        else None
    )
    monthly_salary = (
        _parse_employment_decimal(payload.monthly_salary, error_message=_MONTHLY_SALARY_ERROR)
        if payload.monthly_salary is not None
        else None
    )
    fte_percent = (
        _parse_employment_decimal(payload.fte_percent, error_message=_FTE_PERCENT_ERROR)
        if payload.fte_percent is not None
        else None
    )
    hours_per_week = (
        _parse_employment_decimal(payload.hours_per_week, error_message=_HOURS_PER_WEEK_ERROR)
        if payload.hours_per_week is not None
        else None
    )
    end_date = _parse_optional_date(payload.end_date, error_message=_END_DATE_ERROR)
    row = await service.update_employment(
        db,
        company=context.company,
        employment_id=employment_id,
        start_date=start_date,
        monthly_salary=monthly_salary,
        fte_percent=fte_percent,
        hours_per_week=hours_per_week,
        occupation_code=payload.occupation_code,
        update_occupation_code="occupation_code" in payload.model_fields_set,
        salary_type=payload.salary_type,
        remuneration_type=payload.remuneration_type,
        end_date=end_date,
        clear_end_date=payload.clear_end_date,
        end_reason=payload.end_reason,
        is_primary=payload.is_primary,
    )
    return _employment_response(row)


@router.post(
    "/companies/{company_id}/lonn/skattekort/hent",
    openapi_extra=key_send("hente skattekort fra Skatteetaten"),
)
async def fetch_skattekort(
    payload: FetchSkattekortRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FetchSkattekortResponse:
    """Fetch electronic tax cards from Skatteetaten via Maskinporten systembruker.

    Orders and downloads tax cards for active employees (or the subset in
    ``employee_ids``) from Skatteetaten's ``skattekort-til-arbeidsgiver`` API
    (``/api/forskudd``) using the company's approved Altinn 3 systembruker
    covering ``ske-skattekort-til-arbeidsgiver``. Contacts an external
    government API, so agent-key calls always pause for human approval on
    ``/godkjenning/``. Refusals: 422 ``invalid_payroll_data`` when no active
    employees match or Skatteetaten rejects the income year; 503
    ``skattekort_not_available`` when unconfigured or systembruker is missing;
    502 ``skattekort_remote`` on upstream errors. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Henting av elektronisk skattekort")
    year = _parse_int_in_range(
        payload.year, min_value=2020, max_value=2100, error_message=_YEAR_ERROR
    )
    employees, updated = await service.fetch_skattekort_from_skatteetaten(
        db,
        company=context.company,
        year=year,
        employee_ids=payload.employee_ids,
        contact_email=user.email,
        actor_user_id=user.id,
        actor_membership_id=context.membership.id,
        actor_session_id=context.session.id if context.session is not None else None,
        actor_agent_key_id=context.agent_key.id if context.agent_key is not None else None,
    )
    return FetchSkattekortResponse(
        year=year,
        updated_count=updated,
        employees=[_employee_response(emp) for emp in employees],
    )


@router.put(
    "/companies/{company_id}/lonn/ansatte/{employee_id}/bruker",
    summary="Link an employee to a company member user account (human-only)",
)
async def link_employee_user(
    employee_id: int,
    payload: LinkEmployeeUserRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmployeeResponse:
    """Link (or unlink) a company member user to an employee for Ansattportal (``/min-lonn/``).

    When ``user_id`` is set, the linked user can sign in and access their own
    profile, posted payslips, and annual Sammenstillingsoppgave PDFs via
    ``/companies/{company_id}/min-lonn/...`` without needing payroll admin
    rights. Pass ``{"user_id": null}`` to unlink. The target user must already
    hold a membership on this company and cannot be linked to two employees in
    the same company. Closed to API keys (access management is human-only,
    rule 5). Refusals: 404 ``employee_not_found``; 409 ``payroll_run_conflict``;
    422 ``invalid_payroll_data``. Needs ``member:manage``.
    """
    require_permission(context.membership.role, Permission.MEMBER_MANAGE)
    emp = await service.link_employee_user(
        db,
        company=context.company,
        employee_id=employee_id,
        user_id=payload.user_id,
    )
    return _employee_response(emp)
