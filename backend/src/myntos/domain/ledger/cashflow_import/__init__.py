"""Bulk Excel (``.xlsx``) and CSV import plus company-tailored Excel templates for In and out.

Users who do bookkeeping periodically (for example monthly or once a year) often
have 50 to 300 payments ready in a spreadsheet. Entering them one by one on
``/kontantstrom/`` is slow, while the general-ledger migration importer under
``/tidligere-program/`` expects double-entry debit/credit exports from another
accounting program.

This package provides two things directly for the cash-flow register
(``/kontantstrom/``):

1. :func:`build_cashflow_template_xlsx`: generates a pure-Python OOXML ``.xlsx``
   workbook tailored to one company's live active categories, VAT registration
   status, and language (Norwegian Bokmål or English). It includes:
   - Sheet 1 (``Inn og ut`` / ``In and out``): frozen styled headers, clear
     column instructions, two realistic example rows, and Excel dropdown data
     validation for direction, category, VAT code, and payment method.
   - Sheet 2 (``Kategorier`` / ``Categories``): every active cash-flow category
     available to the company, with its direction, code, NS 4102 account,
     default VAT code, and plain-language note.
   - Sheet 3 (``MVA-koder`` / ``VAT codes``): every SAF-T VAT code the company
     is allowed to use today.
2. :func:`import_cashflow_spreadsheet`: parses an uploaded ``.xlsx`` or ``.csv``
   file covering both money in (``inn``) and money out (``ut``), validates every
   row against Norwegian bookkeeping rules (exact ``Decimal`` amounts, period
   locks, closed years, company VAT status, VAT side matching, SAF-T text
   bounds, and existing-ledger duplicate checks), and either previews the result
   (``dry_run=True``) or books every valid row via
   :func:`~myntos.domain.ledger.service.record_cash_flow` inside per-row
   savepoints.

Every monetary figure stays exact :class:`~decimal.Decimal` end-to-end, every
query is scoped to ``company.id``, and nothing commits inside these functions
(the request owns the transaction).
"""

from __future__ import annotations

from myntos.saft.xlsx_export import XLSX_MEDIA_TYPE

from .constants import (
    MAX_IMPORT_BYTES,
    MAX_IMPORT_ROWS,
    category_label_for_language,
    template_filename,
)
from .importer import import_cashflow_rows, import_cashflow_spreadsheet
from .template import build_cashflow_template_xlsx
from .types import CashFlowImportResult, CashFlowImportRowInput, CashFlowImportRowOutcome

__all__ = [
    "MAX_IMPORT_BYTES",
    "MAX_IMPORT_ROWS",
    "XLSX_MEDIA_TYPE",
    "CashFlowImportResult",
    "CashFlowImportRowInput",
    "CashFlowImportRowOutcome",
    "build_cashflow_template_xlsx",
    "category_label_for_language",
    "import_cashflow_rows",
    "import_cashflow_spreadsheet",
    "template_filename",
]
