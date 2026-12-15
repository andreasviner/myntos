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
    _BILAG_NUM_RE,
    _EURO_DATE_RE,
    _EXPLICIT_VOUCHER_PREFIX_RE,
    _ISO_DATE_RE,
    _LEADING_NUM_RE,
    _LEADING_YEAR_NUM_RE,
    _NON_VOUCHER_DIR_NAMES,
    _NON_VOUCHER_PREFIX_RE,
    _NUM_YEAR_RE,
    _SPLIT_PART_TX_RE,
    _SPLIT_TX_RE,
    _VOUCHER_DIR_NAMES,
    _YEAR_MONTH_TX_RE,
    _YEAR_NUM_RE,
    _YEAR_SEGMENT_RE,
    _base_voucher_key,
    _bounded_occurrences,
    _is_covered,
    _is_two_digit_month,
    _match_filename_vouchers,
    _match_vouchers,
    _strip_dates,
    _structured_bilag_dir,
    _unique_group_from_candidates,
    _unique_voucher_group,
    _VoucherMatchResult,
)
from myntos.domain.skatt_ekstra.migrering.bilag_zip import (
    _ANOMALY_COLLAPSE_THRESHOLD,
    _ANOMALY_STRUCTURED_UNPARSED_MIN,
    _ANOMALY_STRUCTURED_ZERO_MATCH_MIN,
    _ANOMALY_UNSUPPORTED_XML_MIN,
    _ARCHIVABLE_XML_ROOTS,
    _IGNORED_XML_ROOTS,
    _JUNK_NAMES,
    _SAFE_XML_ROOT_RE,
    _XML_CONTENT_TYPE,
    MAX_ZIP_FILES,
    MAX_ZIP_TOTAL_BYTES,
    BilagZipImportResult,
    BilagZipItemOutcome,
    _is_junk_member,
    _safe_software_label,
    _sniff_archivable_xml,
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
    "_ANOMALY_COLLAPSE_THRESHOLD",
    "_ANOMALY_STRUCTURED_UNPARSED_MIN",
    "_ANOMALY_STRUCTURED_ZERO_MATCH_MIN",
    "_ANOMALY_UNSUPPORTED_XML_MIN",
    "_ARCHIVABLE_XML_ROOTS",
    "_BILAG_NUM_RE",
    "_EURO_DATE_RE",
    "_EXPLICIT_VOUCHER_PREFIX_RE",
    "_IGNORED_XML_ROOTS",
    "_ISO_DATE_RE",
    "_JUNK_NAMES",
    "_LEADING_NUM_RE",
    "_LEADING_YEAR_NUM_RE",
    "_NON_VOUCHER_DIR_NAMES",
    "_NON_VOUCHER_PREFIX_RE",
    "_NUM_YEAR_RE",
    "_PARTY_HEADERS",
    "_PRODUCT_HEADERS",
    "_SAFE_XML_ROOT_RE",
    "_SPLIT_PART_TX_RE",
    "_SPLIT_TX_RE",
    "_VOUCHER_DIR_NAMES",
    "_XML_CONTENT_TYPE",
    "_YEAR_MONTH_TX_RE",
    "_YEAR_NUM_RE",
    "_YEAR_SEGMENT_RE",
    "BilagZipImportResult",
    "BilagZipItemOutcome",
    "BulkCsvImportResult",
    "CsvRowOutcome",
    "InvoiceStartNumberResult",
    "_VoucherMatchResult",
    "_base_voucher_key",
    "_bounded_occurrences",
    "_clean_orgnr_input",
    "_is_covered",
    "_is_junk_member",
    "_is_two_digit_month",
    "_match_filename_vouchers",
    "_match_vouchers",
    "_normalize_sales_tax_code",
    "_parse_bool",
    "_parse_party_type",
    "_pick",
    "_safe_software_label",
    "_sniff_archivable_xml",
    "_strip_dates",
    "_structured_bilag_dir",
    "_unique_group_from_candidates",
    "_unique_voucher_group",
    "import_bilag_zip",
    "import_parties_csv",
    "import_products_csv",
    "set_invoice_start_number",
]
