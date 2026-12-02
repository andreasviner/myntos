"""Domain errors for time tracking, projects, timesheets, and re-invoicing."""

from __future__ import annotations


class TimerError(Exception):
    """Base class for every time tracking and project billing refusal."""


class ProjectNotFoundError(TimerError):
    """No project with that id exists in this company."""


class TimeEntryNotFoundError(TimerError):
    """No time entry with that id exists in this company."""


class RebillExpenseNotFoundError(TimerError):
    """No rebill expense with that id exists in this company."""


class DuplicateProjectCodeError(TimerError):
    """Another project in this company already uses that project code."""


class ProjectInUseError(TimerError):
    """A project with recorded hours, outlays, sub-projects, or milestones cannot be deleted."""


class ProjectInactiveError(TimerError):
    """New hours, clock-ins, or rebill expenses cannot be recorded on an inactive project."""


class EntryAlreadyInvoicedError(TimerError):
    """A time entry linked to an invoice draft or issued invoice cannot be modified or deleted."""


class ExpenseAlreadyInvoicedError(TimerError):
    """A rebill expense linked to an invoice draft or issued invoice cannot be deleted."""


class NothingToInvoiceError(TimerError):
    """There are no unbilled billable hours or rebill expenses to invoice for this project."""


class ProjectCustomerRequiredError(TimerError):
    """Creating a draft invoice requires a customer on the project or in the request."""


class InvalidTimerDataError(TimerError):
    """Input values failed validation (hours, rate, markup, tax code, or customer type)."""


# --- Timesheets, live clock-in/out, and fixed-price milestones -----------------------
# Subclassing the registered base errors above ensures api/errors.py maps each
# new refusal to its exact HTTP status (404/409/422) via MRO while emitting a
# distinct machine-readable snake_case error code.


class TimesheetPeriodNotFoundError(TimeEntryNotFoundError):
    """No timesheet period with that id exists in this company."""


class ActiveClockNotFoundError(TimeEntryNotFoundError):
    """No active clock-in (stempling) exists for this user or employee in this company."""


class TimesheetPeriodLockedError(EntryAlreadyInvoicedError):
    """Time entries in an approved or payroll-transferred period cannot be edited or deleted."""


class TimesheetStateError(EntryAlreadyInvoicedError):
    """The timesheet period is not in a state that allows the requested transition."""


class ActiveClockExistsError(EntryAlreadyInvoicedError):
    """An active clock-in is already running; stop it before starting a new one."""


class TimesheetAlreadyTransferredError(EntryAlreadyInvoicedError):
    """The timesheet period or one of its entries has already been transferred to payroll."""


class MilestoneExceedsContractError(InvalidTimerDataError):
    """The requested a-konto invoice exceeds the remaining fixed-price contract value."""
