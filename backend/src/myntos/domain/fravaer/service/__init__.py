"""Service layer for vacation, sick leave, absence management, and NAV Inntektsmelding.

Norwegian legal rules encoded here:
- **Ferieloven § 5:** 25 statutory vacation days per year; employees turning 60
  during the holiday year (or older) receive 31 days (6 ekstra virkedager).
- **Ferieloven § 7 (3):** Up to 12 working days may be carried over by written
  agreement (``transferred_days`` 0..12).
- **Lov om helligdager og helligdagsfred:** Automatic workday counting excludes
  weekends and all 12 fixed and movable Norwegian public holidays via
  :mod:`myntos.core.holidays`.
- **Folketrygdloven § 8-19:** 16-calendar-day employer period
  (arbeidsgiverperiode) for sick leave (``egenmelding`` + ``sykemelding``),
  summing across contiguous spells separated by fewer than 16 calendar days;
  calendar days beyond day 16 accrue ``nav_period_days`` eligible for NAV
  sykepenger reimbursement.
- **Arbeidsmiljøloven § 4-6 & folketrygdloven §§ 8-7 a / 8-12:** Statutory
  employer follow-up calendar for active sick leaves (day 16 employer period
  end, week 4 oppfølgingsplan, week 7 dialogmøte 1, week 26 dialogmøte 2,
  week 52 maksdato sykepenger).
- **Folketrygdloven § 8-28:** NAV Inntektsmelding monthly income is calculated
  from the average of the last 3 calendar months' posted payroll runs
  (adding back June ``vacation_deduction`` so holiday settlement never skews
  sick-pay basis), falling back cleanly to ``Employment.monthly_salary`` with
  an explicit explanation note when fewer than 3 posted runs exist.
"""

from __future__ import annotations

from myntos.domain.fravaer.inntektsmelding import provisional_6g_warning

from ._common import (
    _INACTIVE_ABSENCE_STATUSES,
    _KIND_LABELS_NB,
    _MANUAL_IM_STATUSES,
    _SICK_KINDS,
    _VALID_AARSAK,
    _VALID_ABSENCE_KINDS,
    _VALID_ABSENCE_STATUSES,
    _VALID_CREATE_STATUSES,
    _VALID_IM_STATUSES,
    _VALID_NAV_APIS,
    _VALID_YTELSER,
    EMPLOYER_SICK_PERIOD_DAYS,
    MAX_TRANSFERRED_VACATION_DAYS,
    STANDARD_WORKDAYS_PER_MONTH,
    STATUTORY_VACATION_DAYS,
    STATUTORY_VACATION_DAYS_60_PLUS,
    FollowupMilestone,
    SickLeaveFollowupCase,
    ThreeMonthIncomeResult,
    VacationBalanceView,
    _company_address_line,
    _json_default,
    _load_employee,
    _primary_employment,
    _three_preceding_months,
    _validate_optional_uuid,
    build_sick_leave_milestones,
    count_norwegian_workdays,
    decode_json_list,
    default_statutory_vacation_days,
    encode_json_list,
    logger,
    ytelse_to_nav_api_family,
)
from .absences import (
    _assert_no_overlap,
    _recompute_employee_sick_periods,
    _sick_spell_first_day,
    _validate_absence_fields,
    approve_absence,
    create_absence,
    delete_absence,
    get_absence,
    get_sick_leave_followups,
    list_absences,
    reject_absence,
    update_absence,
)
from .inntektsmelding_drafts import (
    _build_render_data,
    compute_three_month_income,
    create_inntektsmelding_draft,
    create_nav_refund_from_absence,
    export_inntektsmelding_pdf,
    export_inntektsmelding_xml,
    get_inntektsmelding_draft,
    list_inntektsmelding_drafts,
    update_inntektsmelding_draft,
)
from .vacation import (
    _vacation_workdays_in_year,
    get_vacation_balances,
    upsert_vacation_entitlement,
)

__all__ = [
    "EMPLOYER_SICK_PERIOD_DAYS",
    "MAX_TRANSFERRED_VACATION_DAYS",
    "STANDARD_WORKDAYS_PER_MONTH",
    "STATUTORY_VACATION_DAYS",
    "STATUTORY_VACATION_DAYS_60_PLUS",
    "_INACTIVE_ABSENCE_STATUSES",
    "_KIND_LABELS_NB",
    "_MANUAL_IM_STATUSES",
    "_SICK_KINDS",
    "_VALID_AARSAK",
    "_VALID_ABSENCE_KINDS",
    "_VALID_ABSENCE_STATUSES",
    "_VALID_CREATE_STATUSES",
    "_VALID_IM_STATUSES",
    "_VALID_NAV_APIS",
    "_VALID_YTELSER",
    "FollowupMilestone",
    "SickLeaveFollowupCase",
    "ThreeMonthIncomeResult",
    "VacationBalanceView",
    "_assert_no_overlap",
    "_build_render_data",
    "_company_address_line",
    "_json_default",
    "_load_employee",
    "_primary_employment",
    "_recompute_employee_sick_periods",
    "_sick_spell_first_day",
    "_three_preceding_months",
    "_vacation_workdays_in_year",
    "_validate_absence_fields",
    "_validate_optional_uuid",
    "approve_absence",
    "build_sick_leave_milestones",
    "compute_three_month_income",
    "count_norwegian_workdays",
    "create_absence",
    "create_inntektsmelding_draft",
    "create_nav_refund_from_absence",
    "decode_json_list",
    "default_statutory_vacation_days",
    "delete_absence",
    "encode_json_list",
    "export_inntektsmelding_pdf",
    "export_inntektsmelding_xml",
    "get_absence",
    "get_inntektsmelding_draft",
    "get_sick_leave_followups",
    "get_vacation_balances",
    "list_absences",
    "list_inntektsmelding_drafts",
    "logger",
    "provisional_6g_warning",
    "reject_absence",
    "update_absence",
    "update_inntektsmelding_draft",
    "upsert_vacation_entitlement",
    "ytelse_to_nav_api_family",
]
