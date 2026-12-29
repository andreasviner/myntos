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

from myntos.core.clock import oslo_today as today_oslo

from .evaluation import (
    _evaluate_parsed_invoice,
    preview_incoming_batch,
)
from .posting import (
    list_audit_entries,
    run_autopost_batch,
)
from .rules import (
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
    logger,
)

__all__ = [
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
    "_evaluate_parsed_invoice",
    "create_rule",
    "delete_rule",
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
