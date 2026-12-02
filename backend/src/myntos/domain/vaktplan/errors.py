"""Domain errors for shift scheduling (vaktplan) and capacity planning.

Subclasses registered payroll errors so :func:`myntos.api.errors.status_for`
deterministically maps every refusal to HTTP 404, 409, or 422 with stable
snake_case machine codes.
"""

from myntos.domain.lonn.errors import (
    EmployeeNotFoundError,
    InvalidPayrollDataError,
    PayrollRunStateError,
)


class WorkShiftNotFoundError(EmployeeNotFoundError):
    """No shift with this id belongs to the company."""


class ShiftSwapNotFoundError(EmployeeNotFoundError):
    """No shift swap request with this id belongs to the company."""


class ResourceAllocationNotFoundError(EmployeeNotFoundError):
    """No resource allocation with this id belongs to the company."""


class ShiftStateError(PayrollRunStateError):
    """The shift or swap request is not in a state that permits this action."""


class InvalidVaktplanDataError(InvalidPayrollDataError):
    """Input validation failed for a work shift, swap request, or capacity allocation."""
