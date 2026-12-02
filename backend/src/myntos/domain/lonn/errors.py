"""Domain errors for payroll (lønn).

Every error subclasses :class:`LedgerError` so the API error table and agent
approval target lookup handle them alongside the rest of the accounting core.
"""

from myntos.domain.ledger.errors import LedgerError


class LonnError(LedgerError):
    """Base error for payroll operations."""


class PayrollPiiNotAvailableError(LonnError):
    """No Fernet encryption key is configured for encrypting employee fnr at rest."""


class InvalidPayrollDataError(LonnError):
    """Invalid employee, employment, tax card, settings, or payroll run input."""


class EmployeeNotFoundError(LonnError):
    """No employee with this id belongs to the company."""


class DuplicateEmployeeError(LonnError):
    """An employee with this fødselsnummer already exists in the company."""


class EmploymentNotFoundError(LonnError):
    """No employment (arbeidsforhold) with this id belongs to the company."""


class PayrollRunNotFoundError(LonnError):
    """No payroll run with this id belongs to the company."""


class PayrollRunStateError(LonnError):
    """The payroll run is not in a state that permits the requested action."""


class PayrollRunConflictError(LonnError):
    """A conflicting payroll run or duplicate arbeidsforhold already exists."""


class PayslipNotFoundError(LonnError):
    """No payslip line with this id belongs to the company and payroll run."""


class SkattekortNotAvailableError(LonnError):
    """Skatteetaten Skattekort API or Maskinporten systembruker is not configured."""


class SkattekortRemoteError(LonnError):
    """Skatteetaten refused or failed a Skattekort til arbeidsgiver request."""


class NavRefundNotFoundError(LonnError):
    """No NAV refund claim with this id belongs to the company."""


class NavRefundStateError(LonnError):
    """The NAV refund claim is not in a state that permits the requested action."""


class EmployeeBenefitNotFoundError(EmployeeNotFoundError):
    """No employee benefit (naturalytelse) with this id belongs to the company."""


class EmployeeDeductionNotFoundError(EmployeeNotFoundError):
    """No employee deduction (utleggstrekk/trekk) with this id belongs to the company."""


class PayCodeNotFoundError(EmployeeNotFoundError):
    """No custom pay code (lønnsart) with this id belongs to the company."""


class DuplicatePayCodeError(PayrollRunConflictError):
    """A custom pay code with this code already exists in the company."""
