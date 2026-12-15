"""Opt-in automatic posting of incoming invoices & EHF line-level coding (#46).

This package implements deterministic rule matching (both supplier-level and
per-line EHF keyword coding), optional Løynd KI fallback (strictly gated on
``company.ki_enabled`` and ``not settings.require_supplier_rule``), six
deterministic Norwegian bookkeeping safety gates, read-only preview, and
audited batch posting via :mod:`myntos.domain.leverandor.service` (account 2400)
or :mod:`myntos.domain.ledger.service` (cash flow).

Automatic posting is strictly **opt-in** (``AutopostSettings.enabled = False``
by default) and never silently drops or swallows a held invoice: every held
document receives a concrete Norwegian explanation in ``AutopostAuditEntry``.
"""

from __future__ import annotations

from .evaluation import (
    _evaluate_ehf_document,
    _evaluate_mail_document,
    _evaluate_parsed_invoice,
    evaluate_incoming_item,
    preview_incoming_batch,
)
from .gates import (
    _check_period_open_reason,
    _find_duplicate_reason,
    _load_valid_purchase_accounts_and_tax,
)
from .parsing import _extract_json_object, _ki_suggest_line, _parse_ehf_lines
from .posting import (
    _build_supplier_lines,
    _post_evaluated_ehf,
    _post_evaluated_mail,
    _purchase_type_code_for_account,
    _resolve_or_create_supplier_party,
    list_audit_entries,
    run_autopost_batch,
)
from .rules import (
    _default_settings,
    _rule_confidence,
    _rule_matches,
    _rule_sort_key,
    _validate_account_for_purchase,
    _validate_dimension_value,
    _validate_tax_code_for_purchase,
    create_rule,
    delete_rule,
    get_rule,
    get_settings,
    list_rules,
    match_coding_rules,
    update_rule,
    update_settings,
)
from .types import (
    _CONF_SCALE,
    _MAX_AUTO_AMOUNT_CEIL,
    _MAX_CONFIDENCE_CEIL,
    _MIN_CONFIDENCE_FLOOR,
    _OSLO,
    _ROUNDING_TOLERANCE_NOK,
    AutopostDisabledError,
    AutopostPreviewBatch,
    AutopostRuleNotFoundError,
    AutopostRunResult,
    CodedLineProposal,
    CodingMatchResult,
    IncomingEvaluation,
    IncomingLineForCoding,
    InvalidAutopostRuleError,
    InvalidAutopostSettingsError,
    KiAskFn,
    _clean_orgnr_for_match,
    _kr,
    _normalise_orgnr_optional,
    _parse_decimal,
    logger,
    today_oslo,
)

__all__ = [
    "_CONF_SCALE",
    "_MAX_AUTO_AMOUNT_CEIL",
    "_MAX_CONFIDENCE_CEIL",
    "_MIN_CONFIDENCE_FLOOR",
    "_OSLO",
    "_ROUNDING_TOLERANCE_NOK",
    "AutopostDisabledError",
    "AutopostPreviewBatch",
    "AutopostRuleNotFoundError",
    "AutopostRunResult",
    "CodedLineProposal",
    "CodingMatchResult",
    "IncomingEvaluation",
    "IncomingLineForCoding",
    "InvalidAutopostRuleError",
    "InvalidAutopostSettingsError",
    "KiAskFn",
    "_build_supplier_lines",
    "_check_period_open_reason",
    "_clean_orgnr_for_match",
    "_default_settings",
    "_evaluate_ehf_document",
    "_evaluate_mail_document",
    "_evaluate_parsed_invoice",
    "_extract_json_object",
    "_find_duplicate_reason",
    "_ki_suggest_line",
    "_kr",
    "_load_valid_purchase_accounts_and_tax",
    "_normalise_orgnr_optional",
    "_parse_decimal",
    "_parse_ehf_lines",
    "_post_evaluated_ehf",
    "_post_evaluated_mail",
    "_purchase_type_code_for_account",
    "_resolve_or_create_supplier_party",
    "_rule_confidence",
    "_rule_matches",
    "_rule_sort_key",
    "_validate_account_for_purchase",
    "_validate_dimension_value",
    "_validate_tax_code_for_purchase",
    "create_rule",
    "delete_rule",
    "evaluate_incoming_item",
    "get_rule",
    "get_settings",
    "list_audit_entries",
    "list_rules",
    "logger",
    "match_coding_rules",
    "preview_incoming_batch",
    "run_autopost_batch",
    "today_oslo",
    "update_rule",
    "update_settings",
]
