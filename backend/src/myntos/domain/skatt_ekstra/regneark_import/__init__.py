"""Plain-language CSV and Excel (``.xlsx``) importers for sales invoices and expenses.

Designed for founders and small businesses migrating from spreadsheets or simple
invoicing lists without having to construct double-entry debit/credit journals:

1. **Sales invoices** (:func:`import_sales_invoices_spreadsheet`):
   - Supports single-row-per-invoice and multi-row-per-invoice spreadsheets
     (rows sharing an invoice reference are grouped onto one invoice).
   - Accepts either net unit price / net total or gross amount incl. VAT
     (deriving exact ``Decimal`` net unit prices so net + VAT matches gross to
     the øre).
   - Defaults to ``mode="utkast"`` (editable drafts in ``/faktura/``); supports
     optional ``mode="utstedt"`` (issues compliant invoices with gapless
     numbering, PDF archive, and optional customer payment receipt booking when
     a payment date column is populated).
2. **Expenses & supplier bills** (:func:`import_expenses_spreadsheet`):
   - Maps plain-language Norwegian and English categories (or 4-digit NS 4102
     account numbers) directly onto Myntos's :data:`~myntos.domain.ledger.cashflow.CASH_FLOW_TYPES`.
   - Books paid expenses via :func:`~myntos.domain.ledger.service.record_cash_flow`
     (bank ``1920`` or cash ``1900``) and registers unpaid supplier bills onto
     ``2400`` via :func:`~myntos.domain.leverandor.service.register_supplier_invoice`.

Every monetary figure uses exact :class:`~decimal.Decimal`, every query is
scoped to ``company.id``, nothing commits inside these functions (the request
owns the transaction), and every invoice/expense row executes inside its own
savepoint (``db.begin_nested()``) so one invalid row never aborts valid rows.
"""

from __future__ import annotations

from myntos.domain.skatt_ekstra.regneark_import.common import (
    _check_date_postable_readonly,
    _derive_unit_price_from_gross,
    _fold_text,
    _name_key,
    _normalize_row,
    _parse_checked_decimal,
    _parse_country_code,
    _parse_discount_rate,
    _parse_payment_method,
    _parse_unit_code,
    _pick,
    _validate_raw_spreadsheet,
)
from myntos.domain.skatt_ekstra.regneark_import.constants import (
    _CASH_METHOD_TOKENS,
    _CLEAN_KEY_RE,
    _COUNTRY_NAME_TO_ISO,
    _EXPENSE_CATEGORY_KEYWORDS,
    _EXPENSE_HEADERS,
    _FOUR_DIGIT_ACCOUNT_RE,
    _PAID_TOKENS,
    _PRICE_QUANT,
    _RATE_QUANT,
    _SAFT_LONG_TEXT_MAX,
    _SAFT_POSTAL_CODE_MAX,
    _SAFT_SOURCE_DOC_MAX,
    _SALES_INVOICE_HEADERS,
    _SPACE_COLLAPSE_RE,
    _UNIT_ALIASES,
    _UNPAID_TOKENS,
    _XML_ILLEGAL_CTRL_RE,
    MAX_SPREADSHEET_BYTES,
    MAX_SPREADSHEET_ROWS,
)
from myntos.domain.skatt_ekstra.regneark_import.expense_rules import (
    _available_expense_types,
    _map_explicit_input_vat_code,
    _normalize_input_vat_code,
    _parse_expense_status,
    _resolve_expense_category,
)
from myntos.domain.skatt_ekstra.regneark_import.expenses import (
    ExpenseImportOutcome,
    ExpenseSpreadsheetImportResult,
    _expense_error_outcome,
    import_expenses_spreadsheet,
)
from myntos.domain.skatt_ekstra.regneark_import.sales_invoices import (
    SalesInvoiceImportOutcome,
    SalesInvoiceSpreadsheetImportResult,
    _group_invoice_rows,
    _RawInvoiceGroup,
    _sales_vat_code_for_company,
    import_sales_invoices_spreadsheet,
)
from myntos.domain.skatt_ekstra.regneark_import.templates import (
    expenses_template_csv,
    sales_invoices_template_csv,
)

__all__ = [
    "MAX_SPREADSHEET_BYTES",
    "MAX_SPREADSHEET_ROWS",
    "_CASH_METHOD_TOKENS",
    "_CLEAN_KEY_RE",
    "_COUNTRY_NAME_TO_ISO",
    "_EXPENSE_CATEGORY_KEYWORDS",
    "_EXPENSE_HEADERS",
    "_FOUR_DIGIT_ACCOUNT_RE",
    "_PAID_TOKENS",
    "_PRICE_QUANT",
    "_RATE_QUANT",
    "_SAFT_LONG_TEXT_MAX",
    "_SAFT_POSTAL_CODE_MAX",
    "_SAFT_SOURCE_DOC_MAX",
    "_SALES_INVOICE_HEADERS",
    "_SPACE_COLLAPSE_RE",
    "_UNIT_ALIASES",
    "_UNPAID_TOKENS",
    "_XML_ILLEGAL_CTRL_RE",
    "ExpenseImportOutcome",
    "ExpenseSpreadsheetImportResult",
    "SalesInvoiceImportOutcome",
    "SalesInvoiceSpreadsheetImportResult",
    "_RawInvoiceGroup",
    "_available_expense_types",
    "_check_date_postable_readonly",
    "_derive_unit_price_from_gross",
    "_expense_error_outcome",
    "_fold_text",
    "_group_invoice_rows",
    "_map_explicit_input_vat_code",
    "_name_key",
    "_normalize_input_vat_code",
    "_normalize_row",
    "_parse_checked_decimal",
    "_parse_country_code",
    "_parse_discount_rate",
    "_parse_expense_status",
    "_parse_payment_method",
    "_parse_unit_code",
    "_pick",
    "_resolve_expense_category",
    "_sales_vat_code_for_company",
    "_validate_raw_spreadsheet",
    "expenses_template_csv",
    "import_expenses_spreadsheet",
    "import_sales_invoices_spreadsheet",
    "sales_invoices_template_csv",
]
