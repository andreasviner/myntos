"""Shared types, constants, errors, and formatting helpers for automatic invoice posting."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from myntos.core.clock import utc_now
from myntos.domain.ledger.errors import InvalidOrgnrError
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import quantize_money
from myntos.domain.mottak.autopost_models import (
    AutopostAuditEntry,
    AutopostCodingSource,
    AutopostSourceKind,
)
from myntos.domain.mottak.errors import (
    MailDocumentAlreadyBookedError,
    MailDocumentInvalidError,
    MailDocumentNotFoundError,
)

logger = logging.getLogger("myntos.domain.mottak.autopost")

_OSLO = ZoneInfo("Europe/Oslo")
_CONF_SCALE = Decimal("0.001")
_MIN_CONFIDENCE_FLOOR = Decimal("0.500")
_MAX_CONFIDENCE_CEIL = Decimal("1.000")
_MAX_AUTO_AMOUNT_CEIL = Decimal("10000000.00")
_ROUNDING_TOLERANCE_NOK = Decimal("1.00")

#: Async model callback ``(system_prompt, user_prompt) -> raw_response_text``.
KiAskFn = Callable[[str, str], Awaitable[str]]


class AutopostRuleNotFoundError(MailDocumentNotFoundError):
    """The supplier coding rule does not exist or belongs to another company (HTTP 404)."""


class InvalidAutopostRuleError(MailDocumentInvalidError):
    """A supplier coding rule definition failed validation (HTTP 422)."""


class InvalidAutopostSettingsError(MailDocumentInvalidError):
    """Automatic posting settings failed validation (HTTP 422)."""


class AutopostDisabledError(MailDocumentAlreadyBookedError):
    """Automatic posting is disabled for this company and must be opted into first (HTTP 409)."""


@dataclass(frozen=True)
class IncomingLineForCoding:
    """One parsed incoming invoice line ready for deterministic or KI coding."""

    line_id: str
    description: str
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal
    vat_percent: Decimal | None = None


@dataclass(frozen=True)
class CodedLineProposal:
    """Coding decision for a single incoming invoice line."""

    line_id: str
    description: str
    gross_amount: Decimal
    net_amount: Decimal
    vat_amount: Decimal
    account_number: str | None
    tax_code: str | None
    dimension_value_id: int | None
    matched_rule_id: int | None
    rule_max_amount_nok: Decimal | None
    confidence: Decimal
    source: AutopostCodingSource | None
    note: str = ""


@dataclass(frozen=True)
class CodingMatchResult:
    """Result of running deterministic rules across all lines of an incoming invoice."""

    lines: tuple[CodedLineProposal, ...]
    all_matched: bool
    confidence: Decimal
    coding_source: AutopostCodingSource
    primary_rule_id: int | None


@dataclass(frozen=True)
class IncomingEvaluation:
    """Complete read-only preview/decision for one incoming EHF or email invoice."""

    source_kind: AutopostSourceKind
    source_id: int
    invoice_number: str | None
    invoice_date: date | None
    due_date: date | None
    supplier_name: str
    supplier_orgnr: str | None
    currency: str
    amount_nok: Decimal
    is_credit_note: bool
    eligible: bool
    confidence: Decimal
    coding_source: AutopostCodingSource
    primary_rule_id: int | None
    lines: tuple[CodedLineProposal, ...]
    hold_reasons: tuple[str, ...]
    payment_reference: str | None = None
    supplier_bank_account: str | None = None


@dataclass(frozen=True)
class AutopostPreviewBatch:
    """Preview summary across all unbooked incoming items for one company."""

    settings_enabled: bool
    eligible_count: int
    held_count: int
    items: tuple[IncomingEvaluation, ...]


@dataclass(frozen=True)
class AutopostRunResult:
    """Outcome summary of one automatic posting batch run."""

    booked_count: int
    held_count: int
    failed_count: int
    entries: tuple[AutopostAuditEntry, ...]


def today_oslo() -> date:
    """Today's calendar date in Norway (Europe/Oslo)."""
    return utc_now().astimezone(_OSLO).date()


def _kr(amount: Decimal) -> str:
    return f"{quantize_money(amount):,.2f}".replace(",", " ").replace(".", ",")


def _parse_decimal(raw: object) -> Decimal | None:
    if isinstance(raw, Decimal):
        return raw if raw.is_finite() else None
    if isinstance(raw, int) and not isinstance(raw, bool):
        return Decimal(raw)
    if isinstance(raw, str):
        cleaned = raw.strip().replace(" ", "").replace(",", ".")
        if not cleaned:
            return None
        try:
            value = Decimal(cleaned)
            return value if value.is_finite() else None
        except InvalidOperation:
            return None
    return None


def _normalise_orgnr_optional(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip().replace(" ", "").upper()
    if cleaned.startswith("NO") and cleaned.endswith("MVA"):
        cleaned = cleaned[2:-3]
    if not cleaned:
        return None
    try:
        return validate_orgnr(cleaned)
    except InvalidOrgnrError as error:
        raise InvalidAutopostRuleError(str(error)) from error


def _clean_orgnr_for_match(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip().replace(" ", "").upper()
    if cleaned.startswith("NO") and cleaned.endswith("MVA"):
        cleaned = cleaned[2:-3]
    if len(cleaned) == 9 and cleaned.isdigit():
        return cleaned
    return None
