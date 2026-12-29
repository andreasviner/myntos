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

from myntos.domain.skatt_ekstra.regneark_import.constants import (
    MAX_SPREADSHEET_BYTES,
    MAX_SPREADSHEET_ROWS,
)
from myntos.domain.skatt_ekstra.regneark_import.expenses import (
    ExpenseImportOutcome,
    ExpenseSpreadsheetImportResult,
    import_expenses_spreadsheet,
)
from myntos.domain.skatt_ekstra.regneark_import.sales_invoices import (
    SalesInvoiceImportOutcome,
    SalesInvoiceSpreadsheetImportResult,
    import_sales_invoices_spreadsheet,
)
from myntos.domain.skatt_ekstra.regneark_import.templates import (
    expenses_template_csv,
    sales_invoices_template_csv,
)

__all__ = [
    "MAX_SPREADSHEET_BYTES",
    "MAX_SPREADSHEET_ROWS",
    "ExpenseImportOutcome",
    "ExpenseSpreadsheetImportResult",
    "SalesInvoiceImportOutcome",
    "SalesInvoiceSpreadsheetImportResult",
    "expenses_template_csv",
    "import_expenses_spreadsheet",
    "import_sales_invoices_spreadsheet",
    "sales_invoices_template_csv",
]
