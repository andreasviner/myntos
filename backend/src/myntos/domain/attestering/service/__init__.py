"""Business logic for purchase and expense approval flows (attestering).

Re-exports the public and helper API from :mod:`.types`, :mod:`.rules`, and
:mod:`.requests` so all existing imports continue working identically.
"""

from __future__ import annotations

from myntos.domain.attestering._guards import normalize_approval_bank_account
from myntos.domain.attestering.service.requests import (
    active_rule_for_travel_claim,
    approve_request,
    assert_supplier_invoice_approved_for_payment,
    assert_travel_claim_approved_for_booking_or_payout,
    get_request,
    get_request_row,
    list_requests,
    reject_request,
    submit_for_approval,
    withdraw_request,
)
from myntos.domain.attestering.service.rules import (
    _active_write_member_ids,
    _dimension_labels,
    _party_names,
    _role_satisfies,
    create_rule,
    delete_rule,
    evaluate_rules,
    get_rule_row,
    list_rules,
    update_rule,
)
from myntos.domain.attestering.service.types import (
    MAX_COMMENT,
    MAX_NOTE,
    MAX_RULE_NAME,
    OPEN_REQUEST_STATUSES,
    RequestView,
    RuleCreateInput,
    RuleUpdateInput,
    RuleView,
    StepView,
    TargetSummary,
    _check_amount_range,
    _clean_bound,
    _clean_name,
    _clean_optional_text,
    _clean_priority,
)

__all__ = [
    "MAX_COMMENT",
    "MAX_NOTE",
    "MAX_RULE_NAME",
    "OPEN_REQUEST_STATUSES",
    "RequestView",
    "RuleCreateInput",
    "RuleUpdateInput",
    "RuleView",
    "StepView",
    "TargetSummary",
    "_active_write_member_ids",
    "_check_amount_range",
    "_clean_bound",
    "_clean_name",
    "_clean_optional_text",
    "_clean_priority",
    "_dimension_labels",
    "_party_names",
    "_role_satisfies",
    "active_rule_for_travel_claim",
    "approve_request",
    "assert_supplier_invoice_approved_for_payment",
    "assert_travel_claim_approved_for_booking_or_payout",
    "create_rule",
    "delete_rule",
    "evaluate_rules",
    "get_request",
    "get_request_row",
    "get_rule_row",
    "list_requests",
    "list_rules",
    "normalize_approval_bank_account",
    "reject_request",
    "submit_for_approval",
    "update_rule",
    "withdraw_request",
]
