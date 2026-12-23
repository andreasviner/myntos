"""Refusals for payment-service settlements (betalingsoppgjør) and daily Z-reports (dagsoppgjør).

Subclasses :class:`~myntos.domain.ledger.errors.LedgerError` so every refusal flows
through the standard API error table (:mod:`myntos.api.errors`) as structured JSON
with Norwegian prose for the user and a stable machine-readable ``code``.
"""

from __future__ import annotations

from myntos.domain.ledger.errors import LedgerError


class OppgjorError(LedgerError):
    """Base refusal for payment-service settlements and daily cash Z-reports."""


class InvalidOppgjorError(OppgjorError):
    """Malformed or invalid settlement / Z-report input (dates, accounts, amounts, VAT codes)."""


class UnsupportedSettlementFormatError(OppgjorError):
    """Uploaded CSV file cannot be recognised as a supported NOK payment settlement export."""


class UnbalancedZReportError(OppgjorError):
    """Daily Z-report payments and sales disagree and variance booking is not permitted."""


class DuplicateSettlementError(OppgjorError):
    """A payment settlement with the same provider and reference is already booked."""
