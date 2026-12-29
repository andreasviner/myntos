"""Scalar Decimal, CPI index, and date-bound validators for contracts and property leases."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from myntos.domain.avtaler.errors import InvalidAvtalerDataError
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT
from myntos.domain.ledger.posting import quantize_money as _q2

ZERO = Decimal("0.00")
HUNDRED = Decimal("100.00")
# Matches faktura._MAX_MONEY_AMOUNT so generated rent invoices never exceed
# invoicing/posting bounds or overflow Decimal.quantize(ORE).
MAX_AVTALER_AMOUNT = Decimal("999999999999.99")
# Matches PropertyLease.cpi_base_index Numeric(8, 2) column precision.
MAX_CPI_INDEX = Decimal("999999.99")
MAX_NOTICE_DAYS = 3650
MAX_PG_INT32 = 2_147_483_647


def reject_nul(*values: str | None) -> None:
    """Reject PostgreSQL-illegal NUL bytes in user-supplied text fields."""
    for value in values:
        if value is not None and "\x00" in value:
            raise InvalidAvtalerDataError("feltet inneholder ugyldige tegn")


def clean_money(value: Decimal, *, field: str, negative_message: str) -> Decimal:
    """Validate and round a non-negative NOK amount safely inside Decimal/DB bounds."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidAvtalerDataError(f"{field} må være et gyldig tall")
    if value < ZERO:
        raise InvalidAvtalerDataError(negative_message)
    if value == ZERO and abs(value.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidAvtalerDataError(f"{field} må være et gyldig tall")
    if value > MAX_AVTALER_AMOUNT:
        raise InvalidAvtalerDataError(f"{field} er for høyt")
    return _q2(value)


def clean_cpi_index(value: Decimal, *, field: str) -> Decimal:
    """Validate and round a positive SSB CPI index safely inside ``Numeric(8, 2)``."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidAvtalerDataError(f"{field} må være et gyldig tall")
    if value <= ZERO:
        raise InvalidAvtalerDataError(f"{field} må være større enn null")
    if value > MAX_CPI_INDEX:
        raise InvalidAvtalerDataError(f"{field} er for høy")
    rounded = _q2(value)
    if rounded <= ZERO:
        raise InvalidAvtalerDataError(f"{field} må være større enn null")
    return rounded


def clean_share_percent(value: Decimal) -> Decimal:
    """Validate and round a KPI adjustment share percentage in ``(0, 100]``."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidAvtalerDataError("KPI-justeringsandel må være mellom 0,01 og 100 prosent")
    if value <= ZERO or value > HUNDRED:
        raise InvalidAvtalerDataError("KPI-justeringsandel må være mellom 0,01 og 100 prosent")
    rounded = _q2(value)
    if rounded <= ZERO or rounded > HUNDRED:
        raise InvalidAvtalerDataError("KPI-justeringsandel må være mellom 0,01 og 100 prosent")
    return rounded


def clean_notice_days(value: int, *, negative_message: str) -> int:
    """Validate a contract notice period in ``[0, MAX_NOTICE_DAYS]``."""
    if value < 0:
        raise InvalidAvtalerDataError(negative_message)
    if value > MAX_NOTICE_DAYS:
        raise InvalidAvtalerDataError(f"Oppsigelsesfrist kan være høyst {MAX_NOTICE_DAYS} dager")
    return value


def safe_notice_deadline(end_date: date, notice_days: int) -> date:
    """Compute ``end_date - timedelta(days=notice_days)`` without ``OverflowError``."""
    if notice_days <= 0:
        return end_date
    if end_date.toordinal() <= notice_days:
        return date.min
    return end_date - timedelta(days=notice_days)
