"""Dataclasses, constants, and scalar validation helpers for purchase/expense approval flows."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from myntos.domain.attestering.errors import InvalidApprovalError
from myntos.domain.attestering.models import (
    DocumentKind,
    RequestStatus,
    RequiredApproverRole,
    RuleDocumentKind,
    StepAction,
)
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ORE, ZERO

MAX_RULE_NAME = 120
MAX_RULE_PRIORITY = 1_000_000
MAX_NOTE = 2000
MAX_COMMENT = 2000
_MAX_PG_INT32 = 2_147_483_647

OPEN_REQUEST_STATUSES: tuple[str, ...] = (
    RequestStatus.VENTER.value,
    RequestStatus.DELVIS_GODKJENT.value,
)


@dataclass(frozen=True)
class RuleCreateInput:
    """Validated input for creating an approval rule."""

    name: str
    priority: int = 100
    active: bool = True
    document_kind: RuleDocumentKind = RuleDocumentKind.ALLE
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    party_id: int | None = None
    dimension_value_id: int | None = None
    required_role: RequiredApproverRole = RequiredApproverRole.ADMIN
    approver_user_id: int | None = None
    require_two_approvers: bool = False
    block_payment_until_approved: bool = False


@dataclass(frozen=True)
class RuleUpdateInput:
    """Partial update payload for an approval rule.

    Boolean ``clear_*`` flags distinguish "omit field" from "explicitly set to
    null", so PATCH can clear an optional bound, supplier, dimension or
    designated approver cleanly.
    """

    name: str | None = None
    priority: int | None = None
    active: bool | None = None
    document_kind: RuleDocumentKind | None = None
    min_amount: Decimal | None = None
    clear_min_amount: bool = False
    max_amount: Decimal | None = None
    clear_max_amount: bool = False
    party_id: int | None = None
    clear_party_id: bool = False
    dimension_value_id: int | None = None
    clear_dimension_value_id: bool = False
    required_role: RequiredApproverRole | None = None
    approver_user_id: int | None = None
    clear_approver_user_id: bool = False
    require_two_approvers: bool | None = None
    block_payment_until_approved: bool | None = None


@dataclass(frozen=True)
class RuleView:
    """Hydrated approval rule with supplier, dimension, and actor names."""

    id: int
    company_id: int
    name: str
    priority: int
    active: bool
    document_kind: RuleDocumentKind
    min_amount: Decimal | None
    max_amount: Decimal | None
    party_id: int | None
    party_name: str | None
    dimension_value_id: int | None
    dimension_label: str | None
    required_role: RequiredApproverRole
    approver_user_id: int | None
    approver_name: str | None
    require_two_approvers: bool
    block_payment_until_approved: bool
    created_by_user_id: int | None
    created_by_name: str | None
    created_at: datetime


@dataclass(frozen=True)
class StepView:
    """One recorded human approval or rejection step."""

    id: int
    step_no: int
    action: StepAction
    actor_user_id: int | None
    actor_name: str | None
    comment: str | None
    acted_at: datetime


@dataclass(frozen=True)
class TargetSummary:
    """Summary of the underlying supplier invoice or travel/expense claim."""

    title: str
    document_number: str | None
    counterparty_name: str | None
    due_date: date | None
    document_date: date | None
    document_status: str | None
    claim_type: str | None
    is_credit_note: bool
    exists: bool


@dataclass(frozen=True)
class RequestView:
    """Full approval request view including target summary, steps, and permissions."""

    id: int
    company_id: int
    document_kind: DocumentKind
    document_id: int
    matched_rule_id: int | None
    matched_rule_name: str | None
    required_role: RequiredApproverRole
    approver_user_id: int | None
    approver_name: str | None
    block_payment_until_approved: bool
    amount: Decimal
    approved_bank_account: str | None
    status: RequestStatus
    required_approvals: int
    approvals_count: int
    requested_by_user_id: int | None
    requested_by_name: str | None
    requested_at: datetime
    decided_at: datetime | None
    note: str | None
    target: TargetSummary
    steps: list[StepView]
    can_approve: bool
    can_reject: bool
    can_withdraw: bool


def _clean_name(raw: str) -> str:
    if "\x00" in raw:
        raise InvalidApprovalError("feltet inneholder ugyldige tegn")
    cleaned = raw.strip()
    if not cleaned:
        raise InvalidApprovalError("regelnavnet må fylles ut")
    if len(cleaned) > MAX_RULE_NAME:
        raise InvalidApprovalError(f"regelnavnet kan være høyst {MAX_RULE_NAME} tegn")
    return cleaned


def _clean_optional_text(raw: str | None, *, field: str, max_len: int) -> str | None:
    if raw is None:
        return None
    if "\x00" in raw:
        raise InvalidApprovalError("feltet inneholder ugyldige tegn")
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise InvalidApprovalError(f"{field} kan være høyst {max_len} tegn")
    return cleaned


def _clean_priority(value: int) -> int:
    if value < 0:
        raise InvalidApprovalError("prioritet kan ikke være negativ")
    if value > MAX_RULE_PRIORITY:
        raise InvalidApprovalError(f"prioritet kan være høyst {MAX_RULE_PRIORITY}")
    return value


def _clean_bound(value: Decimal | None, *, field: str) -> Decimal | None:
    if value is None:
        return None
    if not value.is_finite():
        raise InvalidApprovalError(f"{field} må være et gyldig tall")
    if value < ZERO:
        raise InvalidApprovalError(f"{field} kan ikke være negativt")
    if value != ZERO and abs(value.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidApprovalError(f"{field} er for stort")
    if value == ZERO and abs(value.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidApprovalError(f"{field} må være et gyldig tall")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidApprovalError(f"{field} kan ikke ha brøkdeler av et øre")
    return value.quantize(ORE)


def _check_amount_range(min_amount: Decimal | None, max_amount: Decimal | None) -> None:
    if min_amount is not None and max_amount is not None and max_amount < min_amount:
        raise InvalidApprovalError("maksbeløp kan ikke være lavere enn minstebeløp")
