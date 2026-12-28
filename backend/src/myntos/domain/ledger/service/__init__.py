"""Company setup and the cash-flow register.

Everything that reads or writes the accounting tables lives here; the API layer
maps HTTP onto these functions and their errors. Like the identity service,
nothing here commits: the request owns the transaction, so "create the
company, seed its kontoplan, open its first financial year" cannot half-happen.

The register is deliberately thin over the double-entry core rather than beside
it. A payment recorded here is an ordinary posted voucher: two or three lines,
balanced, immutable, carrying its VAT code on the basis line. It shows up in
the SAF-T export and the MVA-melding with no special-casing, and a correction
is a reversal like any other. The only thing the register adds is the
*question* (what was this payment for) and the mapping from that answer to an
account and a VAT code (:mod:`.cashflow`)."""

from __future__ import annotations

from myntos.domain.ledger.chart import PAYMENT_ACCOUNTS as PAYMENT_ACCOUNTS

from ._common import (
    COMPOSITE_LABEL,
    COMPOSITE_TYPE,
    FIRST_FINANCIAL_YEAR_MAX,
    FIRST_FINANCIAL_YEAR_MIN,
    MAX_COMPOSITE_PARTS,
    OWED_VAT_ACCOUNTS,
    SEEDED_VAT_RATES_FIRST_YEAR,
    SEEDED_VAT_RATES_VALID_FROM,
    UNSET,
    VAT_ACCOUNTS,
    ZERO,
    PaymentMethod,
    _seeded_tax_rate_valid_from,
    _UnsetType,
    logger,
)
from .allocation import (
    _accounts_by_number,
    _accounts_for,
    _allocate,
    _basis_account,
    _cash_journal,
    _check_gross,
    _next_voucher_number,
    _numbered,
    _resolve_tax_code,
    _trade,
    _voucher_query,
    get_voucher,
    is_vat_rounding_adjustment,
    purchase_journal,
    resolve_explicit_vat,
)
from .bank_accounts import (
    add_bank_account,
    delete_bank_account,
    get_bank_account,
    update_bank_account,
)
from .companies import (
    REGISTER_FIELDS,
    assert_orgnr_unclaimed_or_acknowledged,
    claimed_elsewhere,
    confirm_company_ownership,
    confirm_company_via_system_user,
    create_company,
    get_company_for_user,
    get_register_snapshot,
    list_companies,
    refresh_company_from_register,
    store_register_snapshot,
    update_company_profile,
)
from .financial_years import (
    _open_financial_year,
    ensure_financial_year,
    extend_observed_tax_rates,
    first_financial_year_for,
    first_financial_years_by_company,
    open_earlier_years,
)
from .first_year_change import change_first_financial_year
from .recording import CompositePart, record_cash_flow, record_composite, reverse_cash_flow
from .settlements import (
    record_credit_note_refund,
    record_invoice_payment,
    record_liability_payout,
    record_supplier_invoice_payment,
)
from .summary import (
    CashFlowSummary,
    TypeTotal,
    not_a_settlement,
    summarise,
)
from .views import (
    CashFlowPart,
    CashFlowView,
    _author_names,
    _key_names,
    _parts,
    _reversal_map,
    describe,
    list_cash_flows,
)

__all__ = [
    "COMPOSITE_LABEL",
    "COMPOSITE_TYPE",
    "FIRST_FINANCIAL_YEAR_MAX",
    "FIRST_FINANCIAL_YEAR_MIN",
    "MAX_COMPOSITE_PARTS",
    "OWED_VAT_ACCOUNTS",
    "PAYMENT_ACCOUNTS",
    "REGISTER_FIELDS",
    "SEEDED_VAT_RATES_FIRST_YEAR",
    "SEEDED_VAT_RATES_VALID_FROM",
    "UNSET",
    "VAT_ACCOUNTS",
    "ZERO",
    "CashFlowPart",
    "CashFlowSummary",
    "CashFlowView",
    "CompositePart",
    "PaymentMethod",
    "TypeTotal",
    "_UnsetType",
    "_accounts_by_number",
    "_accounts_for",
    "_allocate",
    "_author_names",
    "_basis_account",
    "_cash_journal",
    "_check_gross",
    "_key_names",
    "_next_voucher_number",
    "_numbered",
    "_open_financial_year",
    "_parts",
    "_resolve_tax_code",
    "_reversal_map",
    "_seeded_tax_rate_valid_from",
    "_trade",
    "_voucher_query",
    "add_bank_account",
    "assert_orgnr_unclaimed_or_acknowledged",
    "change_first_financial_year",
    "claimed_elsewhere",
    "confirm_company_ownership",
    "confirm_company_via_system_user",
    "create_company",
    "delete_bank_account",
    "describe",
    "ensure_financial_year",
    "extend_observed_tax_rates",
    "first_financial_year_for",
    "first_financial_years_by_company",
    "get_bank_account",
    "get_company_for_user",
    "get_register_snapshot",
    "get_voucher",
    "is_vat_rounding_adjustment",
    "list_cash_flows",
    "list_companies",
    "logger",
    "not_a_settlement",
    "open_earlier_years",
    "purchase_journal",
    "record_cash_flow",
    "record_composite",
    "record_credit_note_refund",
    "record_invoice_payment",
    "record_liability_payout",
    "record_supplier_invoice_payment",
    "refresh_company_from_register",
    "resolve_explicit_vat",
    "reverse_cash_flow",
    "store_register_snapshot",
    "summarise",
    "update_bank_account",
    "update_company_profile",
]
