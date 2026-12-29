"""Finite Decimal, date-range, and statutory contract validation helpers for HR."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from myntos.domain.hr.errors import InvalidHrDataError
from myntos.domain.hr.models import HrContractStatus, HrContractType
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ZERO, quantize_money
from myntos.domain.lonn._decimals import MAX_PAYROLL_AMOUNT

_VALID_CONTRACT_TYPES = frozenset(c.value for c in HrContractType)
_VALID_CONTRACT_STATUSES = frozenset(s.value for s in HrContractStatus)

MIN_VALID_YEAR = 1900
MAX_VALID_YEAR = 2150
MAX_EXPIRING_WITHIN_DAYS = 36500
_MAX_PG_INT32 = 2_147_483_647
_HOURS_STEP = Decimal("0.01")
_MAX_WEEKLY_HOURS = Decimal("168.00")


def is_valid_pg_id(value: int) -> bool:
    """Return True if ``value`` is a valid PostgreSQL positive INT4 key."""
    return not isinstance(value, bool) and 1 <= value <= _MAX_PG_INT32


def clean_hr_text(value: str | None, *, max_len: int) -> str | None:
    """Reject NUL bytes, strip whitespace, bound length, and normalize blanks to ``None``."""
    if value is None:
        return None
    if "\x00" in value:
        raise InvalidHrDataError("feltet inneholder ugyldige tegn")
    return value.strip()[:max_len] or None


def require_hr_text(value: str, *, max_len: int, error_message: str) -> str:
    """Validate a required HR text field (no NUL bytes, non-empty after strip)."""
    cleaned = clean_hr_text(value, max_len=max_len)
    if cleaned is None:
        raise InvalidHrDataError(error_message)
    return cleaned


def check_hr_date(value: date, *, label: str = "dato") -> date:
    """Reject extreme calendar years so downstream timedelta offsets cannot overflow."""
    if value.year < MIN_VALID_YEAR or value.year > MAX_VALID_YEAR:
        raise InvalidHrDataError(f"{label} må ligge mellom år {MIN_VALID_YEAR} og {MAX_VALID_YEAR}")
    return value


def check_opt_hr_date(value: date | None, *, label: str = "dato") -> date | None:
    """Validate an optional HR date when present."""
    return check_hr_date(value, label=label) if value is not None else None


def check_hr_decimal(
    value: Decimal,
    *,
    error_message: str,
    max_abs: Decimal = MAX_PAYROLL_AMOUNT,
) -> Decimal:
    """Validate that ``value`` is a finite, bounded ``Decimal`` safe for quantization."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidHrDataError(error_message)
    if abs(value.adjusted()) > MAX_DECIMAL_EXPONENT or abs(value) > max_abs:
        raise InvalidHrDataError(error_message)
    return value


def quantize_contract_numbers(
    *,
    weekly_hours: Decimal,
    monthly_salary: Decimal | None,
    hourly_rate: Decimal | None,
) -> tuple[Decimal, Decimal | None, Decimal | None]:
    """Validate finiteness/bounds and quantize contract numeric fields without raising 500."""
    check_hr_decimal(
        weekly_hours,
        error_message="ukentlig arbeidstid må være over 0 og maksimalt 168 timer",
        max_abs=_MAX_WEEKLY_HOURS,
    )
    clean_hours = weekly_hours.quantize(_HOURS_STEP, rounding=ROUND_HALF_UP)

    clean_salary: Decimal | None = None
    if monthly_salary is not None:
        check_hr_decimal(
            monthly_salary,
            error_message="månedslønn må være et gyldig ikke-negativt beløp",
        )
        clean_salary = quantize_money(monthly_salary)

    clean_hourly: Decimal | None = None
    if hourly_rate is not None:
        check_hr_decimal(
            hourly_rate,
            error_message="timesats må være et gyldig ikke-negativt beløp",
        )
        clean_hourly = quantize_money(hourly_rate)

    return clean_hours, clean_salary, clean_hourly


def validate_contract_terms(
    *,
    contract_type: str,
    start_date: date,
    end_date: date | None,
    weekly_hours: Decimal,
    monthly_salary: Decimal | None,
    hourly_rate: Decimal | None,
    probation_months: int,
    notice_months: int,
    status: str,
    skip_fixed_term_probation_check: bool = False,
) -> tuple[Decimal, Decimal | None, Decimal | None]:
    """Validate all Norwegian aml. § 14-6 / § 15-6 contract terms and return quantized numbers."""
    if contract_type not in _VALID_CONTRACT_TYPES:
        raise InvalidHrDataError(
            f"ugyldig avtaletype «{contract_type}». Velg fast, midlertidig, ekstrahjelp, "
            "tilkalling eller styreverv."
        )
    if status not in _VALID_CONTRACT_STATUSES:
        raise InvalidHrDataError(
            f"ugyldig avtalestatus «{status}». Velg utkast, sendt, signert eller avsluttet."
        )
    check_hr_date(start_date, label="startdato")
    if end_date is not None:
        check_hr_date(end_date, label="sluttdato")
    if contract_type == HrContractType.MIDLERTIDIG.value and end_date is None:
        raise InvalidHrDataError(
            "midlertidig ansettelse krever en sluttdato (arbeidsmiljøloven § 14-6)"
        )
    if end_date is not None and end_date < start_date:
        raise InvalidHrDataError("sluttdato kan ikke være før startdato")

    clean_hours, clean_salary, clean_hourly = quantize_contract_numbers(
        weekly_hours=weekly_hours,
        monthly_salary=monthly_salary,
        hourly_rate=hourly_rate,
    )
    if clean_hours <= ZERO or clean_hours > _MAX_WEEKLY_HOURS:
        raise InvalidHrDataError("ukentlig arbeidstid må være over 0 og maksimalt 168 timer")
    if clean_salary is not None and clean_salary < ZERO:
        raise InvalidHrDataError("månedslønn kan ikke være negativ")
    if clean_hourly is not None and clean_hourly < ZERO:
        raise InvalidHrDataError("timesats kan ikke være negativ")
    if isinstance(probation_months, bool) or not 0 <= probation_months <= 6:
        raise InvalidHrDataError(
            "prøvetid kan maksimalt være 6 måneder etter arbeidsmiljøloven § 15-6"
        )
    if isinstance(notice_months, bool) or not 0 <= notice_months <= 24:
        raise InvalidHrDataError("oppsigelsestid må være mellom 0 og 24 måneder")
    # Post-July-2024 aml. § 15-6 (3): fixed-term probation cannot exceed half the duration.
    if (
        not skip_fixed_term_probation_check
        and contract_type == HrContractType.MIDLERTIDIG.value
        and end_date is not None
        and probation_months > 0
    ):
        duration_days = (end_date - start_date).days + 1
        if probation_months * 60 > duration_days + 30:
            raise InvalidHrDataError(
                "ved midlertidig ansettelse kan prøvetiden ikke overstige halvparten av "
                "ansettelsesforholdets varighet (arbeidsmiljøloven § 15-6 fra 1. juli 2024)"
            )
    return clean_hours, clean_salary, clean_hourly
