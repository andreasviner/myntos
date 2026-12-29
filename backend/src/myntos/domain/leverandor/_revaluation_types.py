"""Dataclasses and description parser for year-end foreign-currency revaluation."""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal


class FxRevaluationKind(enum.StrEnum):
    """Whether an open foreign-currency balance belongs to AR (1500) or AP (2400)."""

    KUNDEFORDRING = "kundefordring"
    LEVERANDORGJELD = "leverandorgjeld"


@dataclass(frozen=True)
class FxClosingRate:
    """Closing exchange rate used for one foreign currency on ``as_of_date``."""

    currency: str
    closing_rate: Decimal
    quoted_on: date
    source: Literal["norges_bank", "manuell"]


@dataclass(frozen=True)
class FxRevaluationItem:
    """One open foreign-currency invoice restated to the closing-date rate."""

    kind: FxRevaluationKind
    account_number: str
    document_id: int
    document_number: str
    document_date: date
    party_id: int | None
    party_name: str
    is_credit_note: bool
    currency: str
    open_foreign_amount: Decimal
    carrying_rate: Decimal
    carrying_nok: Decimal
    closing_rate: Decimal
    closing_nok: Decimal
    unrealized_gain: Decimal
    unrealized_loss: Decimal
    fx_difference: Decimal


@dataclass(frozen=True)
class FxRevaluationVoucherLine:
    """One balanced double-entry line in the revaluation voucher."""

    account_number: str
    account_description: str
    party_id: int | None
    party_name: str | None
    description: str
    debit: Decimal
    credit: Decimal


@dataclass(frozen=True)
class FxRevaluationPreview:
    """Read-only year-end FX revaluation calculation and balanced voucher preview."""

    as_of_date: date
    closing_rates: tuple[FxClosingRate, ...]
    items: tuple[FxRevaluationItem, ...]
    total_unrealized_gain: Decimal
    total_unrealized_loss: Decimal
    net_fx_effect: Decimal
    total_debit: Decimal
    total_credit: Decimal
    lines: tuple[FxRevaluationVoucherLine, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class FxRevaluationBooked:
    """Posted year-end FX revaluation voucher plus its full item breakdown."""

    preview: FxRevaluationPreview
    voucher_id: int
    voucher_no: str
    journal_id: str
    voucher_type: str
    description: str
    total_debit: Decimal
    total_credit: Decimal


@dataclass(frozen=True)
class _OpenFxPosition:
    kind: FxRevaluationKind
    account_number: str
    document_id: int
    document_number: str
    document_date: date
    party_id: int | None
    party_name: str
    is_credit_note: bool
    currency: str
    open_foreign_amount: Decimal
    carrying_rate: Decimal
    carrying_nok: Decimal


# Non-greedy document number anchored to ``(<CCY> <amount> @ <rate>)`` so
# parenthesized currency/country tags in ``party_name`` (e.g. ``ACME (USA Corp)``)
# cannot hijack the match and double-count prior revaluations.
_REVAL_DOC_RE = re.compile(r"^Valutavurdering (.+?) \([A-Z]{3} [0-9.,-]+ @ [0-9.]+\)")


def _extract_reval_document_number(description: str | None) -> str | None:
    """Parse ``document_number`` from ``Valutavurdering <doc_no> (<CCY> ...)``."""
    match = _REVAL_DOC_RE.match((description or "").strip())
    return match.group(1) if match is not None else None
