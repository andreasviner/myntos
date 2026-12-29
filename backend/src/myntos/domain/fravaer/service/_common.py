"""Shared constants, dataclasses, Norwegian calendar/rule helpers, and loaders for fravær."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.holidays import is_norwegian_business_day
from myntos.domain.fravaer.errors import InvalidAbsenceDataError
from myntos.domain.fravaer.models import (
    AbsenceKind,
    AbsenceStatus,
    InntektsmeldingStatus,
    InntektsmeldingYtelse,
    NavApiFamily,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ZERO, quantize_money
from myntos.domain.lonn._decimals import MAX_PAYROLL_AMOUNT
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.domain.lonn.feriepenger import turns_60_in_or_before
from myntos.domain.lonn.models import Employee, Employment

logger = logging.getLogger("myntos.domain.fravaer.service")

STATUTORY_VACATION_DAYS = 25
STATUTORY_VACATION_DAYS_60_PLUS = 31
MAX_TRANSFERRED_VACATION_DAYS = 12
EMPLOYER_SICK_PERIOD_DAYS = 16
NAV_WEEKDAYS_PER_YEAR = Decimal("260")
MIN_VALID_YEAR = 1900
MAX_VALID_YEAR = 2150
_MAX_PG_INT32 = 2_147_483_647
# 3 full calendar years (including leap day): caps single absence spans well
# within the 999.99 workday ceiling and keeps business-day iteration O(1 ms).
MAX_ABSENCE_SPAN_DAYS = 1096


def _is_valid_pg_id(value: int) -> bool:
    """Return True if ``value`` is a valid PostgreSQL positive INT4 primary/foreign key."""
    return not isinstance(value, bool) and 1 <= value <= _MAX_PG_INT32


def _reject_nul(value: str | None) -> str | None:
    """Reject NUL bytes that PostgreSQL UTF-8 VARCHAR/TEXT columns refuse with 500."""
    if value is not None and "\x00" in value:
        raise InvalidAbsenceDataError("feltet inneholder ugyldige tegn")
    return value


def _clean_fravaer_text(value: str | None, *, max_len: int) -> str | None:
    """Reject NUL bytes, strip whitespace, bound length, and normalize blanks to ``None``."""
    if value is None:
        return None
    _reject_nul(value)
    return value.strip()[:max_len] or None


def _reject_nested_nul(obj: Any) -> None:
    if isinstance(obj, str):
        if "\x00" in obj:
            raise InvalidAbsenceDataError("feltet inneholder ugyldige tegn")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _reject_nested_nul(k)
            _reject_nested_nul(v)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _reject_nested_nul(item)


_VALID_ABSENCE_KINDS = frozenset(k.value for k in AbsenceKind)
_VALID_ABSENCE_STATUSES = frozenset(s.value for s in AbsenceStatus)
_VALID_CREATE_STATUSES = frozenset({AbsenceStatus.UTKAST.value, AbsenceStatus.SOKT.value})
_INACTIVE_ABSENCE_STATUSES = frozenset(
    {AbsenceStatus.AVSLATT.value, AbsenceStatus.KANSELLERT.value}
)
_SICK_KINDS = frozenset({AbsenceKind.EGENMELDING.value, AbsenceKind.SYKEMELDING.value})
_VALID_YTELSER = frozenset(y.value for y in InntektsmeldingYtelse)
_VALID_IM_STATUSES = frozenset(s.value for s in InntektsmeldingStatus)
_MANUAL_IM_STATUSES = frozenset(
    {
        InntektsmeldingStatus.UTKAST.value,
        InntektsmeldingStatus.KLAR.value,
        InntektsmeldingStatus.SENDT_MANUELT.value,
    }
)
_VALID_AARSAK = frozenset({"Ny", "Endring"})
_VALID_NAV_APIS = frozenset(f.value for f in NavApiFamily)

_KIND_LABELS_NB: dict[str, str] = {
    AbsenceKind.FERIE.value: "ferie",
    AbsenceKind.EGENMELDING.value: "egenmelding",
    AbsenceKind.SYKEMELDING.value: "sykemelding",
    AbsenceKind.OMSORGSDAGER.value: "omsorgsdager",
    AbsenceKind.FORELDREPERMISJON.value: "foreldrepermisjon",
    AbsenceKind.ULONNET_PERMISJON.value: "ulønnet permisjon",
    AbsenceKind.AVSPASERING.value: "avspasering",
}


def ytelse_to_nav_api_family(ytelse: str) -> str:
    """Resolve which NAV LPS API owns a Myntos ``InntektsmeldingYtelse`` value."""
    if ytelse == InntektsmeldingYtelse.SYKEPENGER.value:
        return NavApiFamily.SYKEPENGER.value
    if ytelse in (
        InntektsmeldingYtelse.FORELDREPENGER.value,
        InntektsmeldingYtelse.SVANGERSKAPSPENGER.value,
    ):
        return NavApiFamily.FORELDREPENGER.value
    return NavApiFamily.SIF.value


def _validate_optional_uuid(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return str(uuid.UUID(cleaned))
    except ValueError as err:
        raise InvalidAbsenceDataError("ugyldig UUID for NAV-forespørsels-ID") from err


def _json_default(obj: object) -> str:
    if isinstance(obj, Decimal):
        return f"{quantize_money(obj):.2f}"
    if isinstance(obj, date):
        return obj.isoformat()
    return str(obj)


def encode_json_list(items: list[dict[str, Any]] | None) -> str | None:
    """Serialize an optional structured list to compact UTF-8 JSON for encrypted storage."""
    if items is None:
        return None
    _reject_nested_nul(items)
    return json.dumps(items, ensure_ascii=False, default=_json_default)


def decode_json_list(raw: str | None) -> list[dict[str, Any]]:
    """Decode an encrypted JSON list column defensively (returning ``[]`` when empty)."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, dict)]


@dataclass(frozen=True)
class VacationBalanceView:
    """Computed annual vacation balance for one employee."""

    employee_id: int
    employee_name: str
    employee_number: str | None
    fnr_masked: str
    birth_date: date | None
    is_age_60_plus: bool
    year: int
    statutory_days: int
    extra_days: int
    entitled_days: int
    transferred_days: int
    total_available_days: Decimal
    used_days: Decimal
    planned_days: Decimal
    remaining_days: Decimal
    has_custom_entitlement: bool


@dataclass(frozen=True)
class FollowupMilestone:
    """One statutory Norwegian employer follow-up deadline for a sick leave."""

    code: str
    title: str
    legal_ref: str
    due_date: date
    days_until_due: int
    status: str  # 'forfalt' | 'snart' | 'kommende'
    action_hint: str


@dataclass(frozen=True)
class SickLeaveFollowupCase:
    """Active sick-leave spell with its 5 statutory follow-up milestones."""

    employee_id: int
    employee_name: str
    fnr_masked: str
    latest_absence_id: int
    kind: str
    status: str
    degree_percent: Decimal
    first_absence_day: date
    current_end_date: date
    days_sick: int
    employer_period_end: date
    requires_inntektsmelding: bool
    has_nav_refund_claim: bool
    next_milestone_code: str | None
    next_milestone_due_date: date | None
    milestones: tuple[FollowupMilestone, ...]


@dataclass(frozen=True)
class ThreeMonthIncomeResult:
    """Result of the folketrygdloven § 8-28 3-month income calculation."""

    monthly_income: Decimal
    source: str  # 'payroll_3m' | 'employment_salary' | 'none'
    months_used: int
    reference_periods: tuple[str, ...]
    note: str


# --- Pure Norwegian calendar & rule helpers -------------------------------------------


def _check_date_in_range(value: date, *, label: str = "dato") -> date:
    """Reject extreme calendar years so downstream timedelta arithmetic cannot overflow."""
    if value.year < MIN_VALID_YEAR or value.year > MAX_VALID_YEAR:
        raise InvalidAbsenceDataError(
            f"{label} må ligge mellom år {MIN_VALID_YEAR} og {MAX_VALID_YEAR}"
        )
    return value


def _check_fravaer_decimal(
    value: Decimal,
    *,
    error_message: str,
    max_abs: Decimal = MAX_PAYROLL_AMOUNT,
) -> Decimal:
    """Validate that ``value`` is a finite, bounded ``Decimal`` safe for quantization."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidAbsenceDataError(error_message)
    if abs(value.adjusted()) > MAX_DECIMAL_EXPONENT or abs(value) > max_abs:
        raise InvalidAbsenceDataError(error_message)
    return value


def default_statutory_vacation_days(birth_date: date | None, year: int) -> int:
    """Return 31 days for employees turning 60 in or before ``year``, else 25 (ferieloven § 5)."""
    if turns_60_in_or_before(birth_date, year):
        return STATUTORY_VACATION_DAYS_60_PLUS
    return STATUTORY_VACATION_DAYS


def count_norwegian_workdays(
    start_date: date,
    end_date: date,
    *,
    degree_percent: Decimal = Decimal("100.00"),
) -> Decimal:
    """Count Norwegian business days (excluding weekends & public holidays), scaled by degree %."""
    _check_date_in_range(start_date, label="startdato")
    _check_date_in_range(end_date, label="sluttdato")
    if end_date < start_date:
        raise InvalidAbsenceDataError("sluttdato kan ikke være før startdato")
    if (end_date - start_date).days + 1 > MAX_ABSENCE_SPAN_DAYS:
        raise InvalidAbsenceDataError(
            f"en enkelt fraværsregistrering kan ikke overstige {MAX_ABSENCE_SPAN_DAYS} dager"
        )
    _check_fravaer_decimal(
        degree_percent,
        error_message="gradering må være mellom 0,01 % og 100 %",
        max_abs=Decimal("100.00"),
    )
    if degree_percent <= ZERO or degree_percent > Decimal("100"):
        raise InvalidAbsenceDataError("gradering må være mellom 0,01 % og 100 %")

    business_days = 0
    cursor = start_date
    while cursor <= end_date:
        if is_norwegian_business_day(cursor):
            business_days += 1
        cursor += timedelta(days=1)

    scaled = Decimal(business_days) * degree_percent / Decimal("100")
    return scaled.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def count_nav_weekdays(
    start_date: date,
    end_date: date,
    *,
    degree_percent: Decimal = Decimal("100.00"),
) -> Decimal:
    """Count Mon-Fri NAV benefit days (including weekday public holidays), scaled by degree %.

    Under folketrygdloven § 8-10 / § 8-11 / § 14-7, NAV pays sykepenger and
    foreldrepenger for 5 weekdays per week (260 days/year), including public
    holidays falling Monday through Friday.
    """
    if end_date < start_date:
        raise InvalidAbsenceDataError("sluttdato kan ikke være før startdato")
    _check_fravaer_decimal(
        degree_percent,
        error_message="gradering må være mellom 0,01 % og 100 %",
        max_abs=Decimal("100.00"),
    )
    if degree_percent <= ZERO or degree_percent > Decimal("100"):
        raise InvalidAbsenceDataError("gradering må være mellom 0,01 % og 100 %")

    total_days = (end_date - start_date).days + 1
    full_weeks, rem = divmod(total_days, 7)
    start_wd = start_date.weekday()
    weekdays = full_weeks * 5 + sum(1 for offset in range(rem) if (start_wd + offset) % 7 < 5)

    return Decimal(weekdays) * degree_percent / Decimal("100")


def build_sick_leave_milestones(
    first_day: date,
    as_of: date,
    *,
    employer_period_end: date | None = None,
) -> tuple[FollowupMilestone, ...]:
    """Build the 5 statutory Norwegian sick-leave follow-up milestones from ``first_day``."""
    _check_date_in_range(first_day, label="første fraværsdag")
    specs: tuple[tuple[str, str, str, date, str], ...] = (
        (
            "arbeidsgiverperiode_slutt",
            "Arbeidsgiverperiode slutt (dag 16)",
            "Folketrygdloven § 8-19",
            employer_period_end or (first_day + timedelta(days=15)),
            "Send inntektsmelding til NAV hvis sykefraværet varer utover 16 kalenderdager, "
            "og registrer eventuelt krav om NAV-refusjon.",
        ),
        (
            "oppfolgingsplan_uke_4",
            "Oppfølgingsplan (uke 4)",
            "Arbeidsmiljøloven § 4-6 (3)",
            first_day + timedelta(days=28),
            "Utarbeid oppfølgingsplan sammen med den ansatte om tilrettelegging og "
            "arbeidsoppgaver.",
        ),
        (
            "dialogmote_1_uke_7",
            "Dialogmøte 1 (uke 7)",
            "Arbeidsmiljøloven § 4-6 (4)",
            first_day + timedelta(days=49),
            "Innkall til og gjennomfør dialogmøte 1 med den ansatte (og eventuelt sykmelder).",
        ),
        (
            "dialogmote_2_uke_26",
            "Dialogmøte 2 med NAV (uke 26)",
            "Folketrygdloven § 8-7 a",
            first_day + timedelta(days=182),
            "Send oppdatert oppfølgingsplan til NAV senest en uke før dialogmøte 2.",
        ),
        (
            "maksdato_sykepenger_uke_52",
            "Maksdato sykepenger (uke 52)",
            "Folketrygdloven § 8-12",
            first_day + timedelta(days=364),
            "Sykepengeretten nærmer seg maksdato (52 uker). Avklar overgang til arbeid eller AAP.",
        ),
    )
    milestones: list[FollowupMilestone] = []
    for code, title, legal_ref, due, hint in specs:
        delta = (due - as_of).days
        if delta < 0:
            m_status = "forfalt"
        elif delta <= 7:
            m_status = "snart"
        else:
            m_status = "kommende"
        milestones.append(
            FollowupMilestone(
                code=code,
                title=title,
                legal_ref=legal_ref,
                due_date=due,
                days_until_due=delta,
                status=m_status,
                action_hint=hint,
            )
        )
    return tuple(milestones)


def _three_preceding_months(first_absence_day: date) -> tuple[tuple[int, int], ...]:
    """Return the 3 calendar ``(year, month)`` tuples preceding ``first_absence_day``'s month."""
    y = first_absence_day.year
    m = first_absence_day.month
    months: list[tuple[int, int]] = []
    for _ in range(3):
        m -= 1
        if m == 0:
            m = 12
            y -= 1
        months.append((y, m))
    months.reverse()
    return tuple(months)


# --- Internal loaders -----------------------------------------------------------------


async def _load_employee(db: AsyncSession, company: Company, employee_id: int) -> Employee:
    if not _is_valid_pg_id(employee_id):
        raise EmployeeNotFoundError("finner ikke den ansatte")
    emp = await db.scalar(
        select(Employee)
        .options(selectinload(Employee.employments))
        .where(Employee.id == employee_id, Employee.company_id == company.id)
    )
    if emp is None:
        raise EmployeeNotFoundError("finner ikke den ansatte")
    return emp


def _primary_employment(employee: Employee) -> Employment | None:
    if not employee.employments:
        return None
    for af in employee.employments:
        if af.is_primary and af.end_date is None:
            return af
    for af in employee.employments:
        if af.is_primary:
            return af
    return employee.employments[0]
