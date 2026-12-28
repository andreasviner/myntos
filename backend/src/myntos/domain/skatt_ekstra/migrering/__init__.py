"""Switching and migration tools: bulk CSV imports, invoice start number, generic bilag ZIP.

Makes moving from Fiken, Tripletex, PowerOffice Go, Conta, Visma eAccounting,
or spreadsheets seamless while preserving Myntos accounting invariants (#17):

1. **Bulk Product CSV import** with UTF-8 BOM / Windows-1252 / ``;`` / ``,``
   support and dry-run preview.
2. **Bulk Customer/Supplier CSV import** with orgnr modulus-11 validation and
   dry-run preview.
3. **Invoice number continuation**: advances :class:`DocumentSeries` forward to
   continue an existing invoice sequence without ever going backwards past
   already-issued invoices (bokføringsforskriften § 5-1-3).
4. **Generic bilag ZIP matcher**: matches PDFs and images in a ZIP export from
   another program to posted vouchers in this company and archives unmatched
   files safely in the append-only :class:`ImportedDocument` store.
"""

from __future__ import annotations

from myntos.domain.skatt_ekstra.migrering.bilag_matcher import (
    _base_voucher_key,
    _match_vouchers,
    _VoucherMatchResult,
)
from myntos.domain.skatt_ekstra.migrering.bilag_zip import (
    MAX_ZIP_FILES,
    MAX_ZIP_TOTAL_BYTES,
    BilagZipImportResult,
    BilagZipItemOutcome,
    import_bilag_zip,
)
from myntos.domain.skatt_ekstra.migrering.common import (
    _PARTY_HEADERS,
    _PRODUCT_HEADERS,
    BulkCsvImportResult,
    CsvRowOutcome,
    _clean_orgnr_input,
    _normalize_sales_tax_code,
    _parse_bool,
    _parse_party_type,
    _pick,
)
from myntos.domain.skatt_ekstra.migrering.invoice_series import (
    InvoiceStartNumberResult,
    set_invoice_start_number,
)
from myntos.domain.skatt_ekstra.migrering.parties_csv import import_parties_csv
from myntos.domain.skatt_ekstra.migrering.products_csv import import_products_csv

__all__ = [
    "MAX_ZIP_FILES",
    "MAX_ZIP_TOTAL_BYTES",
    "_PARTY_HEADERS",
    "_PRODUCT_HEADERS",
    "BilagZipImportResult",
    "BilagZipItemOutcome",
    "BulkCsvImportResult",
    "CsvRowOutcome",
    "InvoiceStartNumberResult",
    "_VoucherMatchResult",
    "_base_voucher_key",
    "_clean_orgnr_input",
    "_match_vouchers",
    "_normalize_sales_tax_code",
    "_parse_bool",
    "_parse_party_type",
    "_pick",
    "import_bilag_zip",
    "import_parties_csv",
    "import_products_csv",
    "set_invoice_start_number",
]
