"""Deterministic computation of årsregnskap (RR-0002 / RR-0002-U) from the ledger.

Pure functions over loaded ledger balances, company metadata, draft settings,
optional shareholder register (aksjeeierbok), and optional fixed-asset register
(anleggsregister). No database queries or network calls live here so every
calculation, sign convention, rounding rule, note, and compliance check is
directly unit-testable.

Sign conventions follow Brønnøysundregistrene's official ``Oppstillingsplan``
for RR-0002-U:

- Resultatregnskap: income and cost lines are positive in their natural sign.
  ``driftsresultat = driftsinntekter - driftskostnader``;
  ``netto_finans = finansinntekter - finanskostnader``;
  ``aarsresultat = resultat_for_skatt - skattekostnad``.
- Overføringer og disponeringer: sum equals ``aarsresultat``. A profit moved to
  ``annen_egenkapital`` is positive; a loss carried to ``udekket_tap`` is
  negative on ``overfoeringer/udekketTap`` (ORID 185) so the sum matches a
  negative ``aarsresultat``.
- Balanse: assets, equity, and liabilities are positive in their natural sign,
  EXCEPT ``udekket_tap`` (ORID 249), which is stored as a **positive** integer
  and **subtracted** in ``sumOpptjentEgenkapital`` (ORID 9702), matching
  Brønnøysund's formula ``27579 + 23857 + 3274 - 249 + 7734``.
"""

from __future__ import annotations

from myntos.aarsregnskap.compute.engine import compute_aarsregnskap
from myntos.aarsregnskap.compute.findings import _compute_content_hash, _evaluate_findings
from myntos.aarsregnskap.compute.mapping import (
    _account_int,
    _aggregate_year,
    _classify_balance_account,
    _classify_result_account,
    _compute_totals,
    _is_result_account,
    _resolve_balance_line,
    _resolve_result_line,
)
from myntos.aarsregnskap.compute.notes import (
    _build_notes,
    default_accounting_principles_text,
)
from myntos.aarsregnskap.compute.schema import (
    ALL_OVERRIDE_KEYS,
    AUDIT_THRESHOLD_ASSETS,
    AUDIT_THRESHOLD_FTE,
    AUDIT_THRESHOLD_REVENUE,
    BALANCE_LEAF_KEYS,
    BALANCE_LEAF_KEYS_SET,
    BALANCE_LEAF_SIDE,
    BALANCE_LINE_LABELS,
    LEAF_ORID_MAP,
    MIN_SHARE_CAPITAL_AS,
    MIN_SHARE_CAPITAL_ASA,
    OFF_BALANCE_LEAF_KEYS,
    ONE_KR,
    RESULT_LEAF_KEYS,
    RESULT_LEAF_KEYS_SET,
    RESULT_LEAF_SIDE,
    RESULT_LINE_LABELS,
    SUPPORTED_FORMS,
    ZERO,
)
from myntos.aarsregnskap.compute.statements import _build_statement_lines
from myntos.aarsregnskap.compute.types import (
    AccountMappingAssignment,
    ComputedAarsregnskap,
    DraftInput,
    FixedAssetNoteSummary,
    LedgerAccountBalance,
    ResolvedNotes,
    ShareholderSummary,
    StatementLine,
    _parse_decimal,
    _parse_int,
    _parse_optional_decimal,
    round_kr,
)

__all__ = [
    "ALL_OVERRIDE_KEYS",
    "AUDIT_THRESHOLD_ASSETS",
    "AUDIT_THRESHOLD_FTE",
    "AUDIT_THRESHOLD_REVENUE",
    "BALANCE_LEAF_KEYS",
    "BALANCE_LEAF_KEYS_SET",
    "BALANCE_LEAF_SIDE",
    "BALANCE_LINE_LABELS",
    "LEAF_ORID_MAP",
    "MIN_SHARE_CAPITAL_AS",
    "MIN_SHARE_CAPITAL_ASA",
    "OFF_BALANCE_LEAF_KEYS",
    "ONE_KR",
    "RESULT_LEAF_KEYS",
    "RESULT_LEAF_KEYS_SET",
    "RESULT_LEAF_SIDE",
    "RESULT_LINE_LABELS",
    "SUPPORTED_FORMS",
    "ZERO",
    "AccountMappingAssignment",
    "ComputedAarsregnskap",
    "DraftInput",
    "FixedAssetNoteSummary",
    "LedgerAccountBalance",
    "ResolvedNotes",
    "ShareholderSummary",
    "StatementLine",
    "_account_int",
    "_aggregate_year",
    "_build_notes",
    "_build_statement_lines",
    "_classify_balance_account",
    "_classify_result_account",
    "_compute_content_hash",
    "_compute_totals",
    "_evaluate_findings",
    "_is_result_account",
    "_parse_decimal",
    "_parse_int",
    "_parse_optional_decimal",
    "_resolve_balance_line",
    "_resolve_result_line",
    "compute_aarsregnskap",
    "default_accounting_principles_text",
    "round_kr",
]
