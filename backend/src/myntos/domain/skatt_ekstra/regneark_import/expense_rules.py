"""Expense category classification, input VAT normalization, and payment-status parsing."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Literal

from myntos.domain.ledger import cashflow, kontoplan, landbruk, vatstatus
from myntos.domain.ledger.cashflow import CashFlowDirection, CashFlowType
from myntos.domain.ledger.chart import NO_VAT_CODE, TAX_CODES_BY_CODE
from myntos.domain.ledger.models import Account, AccountType, Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.skatt_ekstra.regneark_import.common import _fold_text
from myntos.domain.skatt_ekstra.regneark_import.constants import (
    _EXPENSE_CATEGORY_KEYWORDS,
    _FOUR_DIGIT_ACCOUNT_RE,
    _PAID_TOKENS,
    _UNPAID_TOKENS,
)


def _available_expense_types(company: Company) -> list[CashFlowType]:
    """Outgoing non-refund purchase/expense categories available to ``company``."""
    segments = landbruk.segments_for(company)
    return [
        t
        for t in cashflow.types_for(
            CashFlowDirection.UT,
            segments=segments,
            organisation_form=company.organisation_form,
        )
        if t.books_as is CashFlowDirection.UT and not t.is_refund and not t.deducts_from_sale
    ]


def _resolve_expense_category(
    raw_category: str,
    *,
    available: list[CashFlowType],
    by_code: dict[str, CashFlowType],
    by_label_folded: dict[str, CashFlowType],
    by_account: dict[str, CashFlowType],
    company_accounts: dict[str, Account],
    fallback: CashFlowType,
) -> tuple[CashFlowType, str | None, str | None]:
    """Resolve ``raw_category`` to ``(CashFlowType, account_override, error_message)``."""
    cleaned = raw_category.strip()
    if not cleaned:
        return fallback, None, None

    folded = _fold_text(cleaned)
    code_key = folded.replace(" ", "_").replace("-", "_")

    # 1. Exact cashflow code
    if code_key in by_code:
        return by_code[code_key], None, None

    # 2. Exact Norwegian label
    if folded in by_label_folded:
        return by_label_folded[folded], None, None

    # 3. Leading 4-digit NS 4102 account number (e.g. "6810" or "6810 Programvare")
    acct_match = _FOUR_DIGIT_ACCOUNT_RE.match(cleaned)
    if acct_match is not None:
        acct_no = acct_match.group(1)
        if acct_no in by_account:
            return by_account[acct_no], None, None
        account = company_accounts.get(acct_no)
        if account is None:
            return fallback, None, f"konto {acct_no} finnes ikke i selskapets kontoplan"
        if not account.is_active:
            return fallback, None, f"konto {acct_no} er deaktivert i kontoplanen"
        if acct_no in kontoplan.LOCKED_ACCOUNTS:
            return (
                fallback,
                None,
                f"konto {acct_no} brukes av Myntos selv og kan ikke velges for en utgift",
            )
        if account.account_type is AccountType.KOSTNAD and "annen_kostnad" in by_code:
            return by_code["annen_kostnad"], acct_no, None
        if account.account_type is AccountType.EIENDEL and "driftsmiddel" in by_code:
            return by_code["driftsmiddel"], acct_no, None
        return (
            fallback,
            None,
            f"konto {acct_no} er en {account.account_type.value}skonto og passer ikke som utgift",
        )

    # 4. Plain-language Norwegian / English keyword aliases
    for target_code, keywords in _EXPENSE_CATEGORY_KEYWORDS:
        if target_code not in by_code:
            continue
        for kw in keywords:
            kw_folded = _fold_text(kw)
            if len(kw_folded) < 5:
                if re.search(rf"\b{re.escape(kw_folded)}\b", folded):
                    return by_code[target_code], None, None
            elif kw_folded in folded:
                return by_code[target_code], None, None

    # 5. Substring match against any available category label (including landbruk)
    for entry in available:
        if folded in _fold_text(entry.label):
            return entry, None, None

    # Plain-language unrecognised text falls back gracefully to default category.
    return fallback, None, None


def _map_explicit_input_vat_code(raw_vat: str) -> str | None:
    """Map an explicit VAT code/rate string to its nominal SAF-T input VAT code."""
    cleaned = raw_vat.strip().replace("%", "").replace(",", ".")
    if not cleaned:
        return None
    lowered = cleaned.lower()
    if lowered in {"1", "3", "25", "25.0", "25.00", "0.25", "hoy", "høy", "high", "standard"}:
        return "1"
    if lowered in {"11", "31", "15", "15.0", "15.00", "0.15", "middels", "mat"}:
        return "11"
    if lowered in {"13", "33", "12", "12.0", "12.00", "0.12", "lav", "low"}:
        return "13"
    if lowered in {"12_fisk", "11.11", "0.1111"}:
        return "12"
    if lowered in {
        "0",
        "0.0",
        "0.00",
        "5",
        "6",
        "ingen",
        "ingen mva",
        "fritatt",
        "unntatt",
        "none",
        "no vat",
        "exempt",
        "nei",
    }:
        return NO_VAT_CODE
    if cleaned in TAX_CODES_BY_CODE and cleaned not in {
        "3",
        "31",
        "32",
        "33",
        "5",
        "6",
        "51",
        "52",
    }:
        return cleaned
    return None


def _normalize_input_vat_code(
    raw_vat: str,
    *,
    company: Company,
    expense_date: date,
    entry_type: CashFlowType,
    inferred_from_amounts: Decimal | None = None,
) -> tuple[str | None, str | None]:
    """Resolve input VAT code respecting ``company`` VAT registration on ``expense_date``."""
    registered = vatstatus.registered_on(company, expense_date)
    cleaned = raw_vat.strip().replace("%", "").replace(",", ".")

    if not cleaned:
        if not registered:
            return NO_VAT_CODE, None
        if inferred_from_amounts is not None:
            if inferred_from_amounts == ZERO:
                return NO_VAT_CODE, None
            if Decimal("0.22") <= inferred_from_amounts <= Decimal("0.28"):
                return "1", None
            if Decimal("0.135") <= inferred_from_amounts <= Decimal("0.165"):
                return "11", None
            if Decimal("0.10") <= inferred_from_amounts <= Decimal("0.134"):
                return "13", None
        return vatstatus.default_tax_code(entry_type.default_tax_code, True), None

    mapped = _map_explicit_input_vat_code(raw_vat)
    if mapped is None:
        return None, f"ugyldig mva-kode eller sats: {raw_vat!r}"

    if not registered:
        allowed = vatstatus.allowed_tax_codes_on(company, expense_date)
        if allowed is not None and mapped not in allowed:
            return NO_VAT_CODE, None
    return mapped, None


def _parse_expense_status(
    raw_status: str, default_status: Literal["betalt", "ubetalt"]
) -> Literal["betalt", "ubetalt"] | None:
    cleaned = raw_status.strip().lower()
    if not cleaned:
        return default_status
    if cleaned in _PAID_TOKENS:
        return "betalt"
    if cleaned in _UNPAID_TOKENS:
        return "ubetalt"
    return None
