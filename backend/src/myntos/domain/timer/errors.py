"""Domain errors for time tracking, projects, and re-invoicing."""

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
    """A project with recorded hours or rebill expenses cannot be deleted."""


class ProjectInactiveError(TimerError):
    """New hours or rebill expenses cannot be recorded on an inactive project."""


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
