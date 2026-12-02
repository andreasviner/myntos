"""Domain errors for HR and personnel management.

Every error inherits from the payroll/ledger error hierarchy so
:func:`myntos.api.errors.status_for` resolves 404/409/422 deterministically
with clean machine-readable codes.
"""

from myntos.domain.lonn.errors import (
    EmployeeNotFoundError,
    InvalidPayrollDataError,
    PayrollRunStateError,
)


class InvalidHrDataError(InvalidPayrollDataError):
    """Invalid HR profile, contract, checklist, certificate, or equipment input."""


class HrContractStateError(PayrollRunStateError):
    """The employment contract is not in a state that permits the requested action."""


class HrProfileNotFoundError(EmployeeNotFoundError):
    """No HR personnel profile for this employee belongs to the company."""


class HrContractNotFoundError(EmployeeNotFoundError):
    """No employment contract with this id belongs to the company."""


class HrChecklistItemNotFoundError(EmployeeNotFoundError):
    """No onboarding/offboarding checklist item with this id belongs to the company."""


class HrCertificateNotFoundError(EmployeeNotFoundError):
    """No certificate or course record with this id belongs to the company."""


class HrEquipmentNotFoundError(EmployeeNotFoundError):
    """No equipment handover record with this id belongs to the company."""
