"""Finite and bounded Decimal validation helpers for payroll calculations.

Prevents non-finite values (``NaN``, ``Infinity``) and extreme-exponent
``Decimal`` values (such as ``1e30`` or ``0e+1000000``) from bypassing
inequality checks or raising uncaught ``decimal.InvalidOperation`` (HTTP 500)
during ``.quantize(...)`` or floor-division lookups.
"""

from __future__ import annotations

from decimal import Decimal

from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT
from myntos.domain.lonn.errors import InvalidPayrollDataError

# Largest single payroll monetary amount accepted at API and domain boundaries.
MAX_PAYROLL_AMOUNT = Decimal("999999999999.99")
# Largest derived/cumulative basis accepted inside pure calculation helpers.
MAX_PAYROLL_CALC_AMOUNT = Decimal("999999999999999.99")
_DEFAULT_AMOUNT_ERROR = "oppgi et gyldig beløp i kroner"


def check_payroll_decimal(
    value: Decimal,
    *,
    error_message: str = _DEFAULT_AMOUNT_ERROR,
    max_abs: Decimal = MAX_PAYROLL_CALC_AMOUNT,
) -> Decimal:
    """Validate that ``value`` is a finite, bounded ``Decimal`` safe for quantization."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidPayrollDataError(error_message)
    if abs(value.adjusted()) > MAX_DECIMAL_EXPONENT or abs(value) > max_abs:
        raise InvalidPayrollDataError(error_message)
    return value
