"""Content-based auto-detection of accounting program exports.

Pure: takes an uploaded file stream and the active company's organisasjonsnummer,
inspects real bytes (magic headers, XML root & ``<Header>``, ZIP central
directory, Excel sheet headers, SIE4/GBAT10 markers, CSV column signatures, and
PDF cover pages) and returns:

- what kind of export the file is (``export_type``),
- which accounting program wrote it (``program_slug``, ``program_name``),
- which financial years and organisasjonsnummer it declares (with a warning if
  the file belongs to a different company, without exposing its ledger lines),
- which Myntos import route handles it (``target_route`` and optional
  ``ledger_format``), and
- a concise Norwegian summary for the UI.

Large archives (e.g. 500 MB Fiken complete exports) are never loaded whole into
memory: ZIP central directories are read in place and only the first kilobytes
of XML/CSV members are sniffed.
"""

from __future__ import annotations

from myntos.saft.detect.archives import (
    _detect_pdf,
    _detect_zip,
    _sniff_saft_header,
)
from myntos.saft.detect.catalogue import supported_programs_catalogue
from myntos.saft.detect.detector import detect_file
from myntos.saft.detect.tabular import (
    _detect_invoices_or_expenses,
    _detect_parties_or_products,
    _detect_xlsx,
    _looks_like_saldobalanse,
    _sniff_years_from_journal_rows,
)
from myntos.saft.detect.types import (
    _DOC_EXTS,
    _EXPENSE_META_HEADERS,
    _EXPENSE_SUPPLIER_HEADERS,
    _EXPORT_LABELS,
    _GL_ACCOUNT_HEADERS,
    _GL_DEBIT_CREDIT_HEADERS,
    _INVOICE_CUSTOMER_HEADERS,
    _INVOICE_META_HEADERS,
    _MAX_PDF_SNIFF_BYTES,
    _MAX_XLSX_SNIFF_BYTES,
    _PARTY_ADDRESS_HEADERS,
    _PARTY_NAME_HEADERS,
    _PARTY_STRONG_HEADERS,
    _PDF_ERRORS,
    _PDF_MAGIC,
    _PDF_ORGNR,
    _PDF_TRIPLETEX_HEADER,
    _PRODUCT_PRICE_OR_UNIT_HEADERS,
    _PRODUCT_STRONG_HEADERS,
    _SAFT_HEADER_READ_BYTES,
    _SHEET_AMOUNT_HEADERS,
    _SHEET_DATE_HEADERS,
    _SNIFF_HEAD_BYTES,
    _YEAR_RE,
    _ZIP_MAGIC,
    Confidence,
    DetectedFile,
    ExportType,
    TargetRoute,
    _HeaderDoneError,
    _infer_program_from_banner,
    _orgnr_warning,
    _SaftHeaderMeta,
    _years_label,
)

__all__ = [
    "Confidence",
    "DetectedFile",
    "ExportType",
    "TargetRoute",
    "detect_file",
    "supported_programs_catalogue",
]

_INTERNAL_REEXPORTS = (
    _DOC_EXTS,
    _EXPENSE_META_HEADERS,
    _EXPENSE_SUPPLIER_HEADERS,
    _EXPORT_LABELS,
    _GL_ACCOUNT_HEADERS,
    _GL_DEBIT_CREDIT_HEADERS,
    _INVOICE_CUSTOMER_HEADERS,
    _INVOICE_META_HEADERS,
    _MAX_PDF_SNIFF_BYTES,
    _MAX_XLSX_SNIFF_BYTES,
    _PARTY_ADDRESS_HEADERS,
    _PARTY_NAME_HEADERS,
    _PARTY_STRONG_HEADERS,
    _PDF_ERRORS,
    _PDF_MAGIC,
    _PDF_ORGNR,
    _PDF_TRIPLETEX_HEADER,
    _PRODUCT_PRICE_OR_UNIT_HEADERS,
    _PRODUCT_STRONG_HEADERS,
    _SAFT_HEADER_READ_BYTES,
    _SHEET_AMOUNT_HEADERS,
    _SHEET_DATE_HEADERS,
    _SNIFF_HEAD_BYTES,
    _YEAR_RE,
    _ZIP_MAGIC,
    _HeaderDoneError,
    _SaftHeaderMeta,
    _detect_invoices_or_expenses,
    _detect_parties_or_products,
    _detect_pdf,
    _detect_xlsx,
    _detect_zip,
    _infer_program_from_banner,
    _looks_like_saldobalanse,
    _orgnr_warning,
    _sniff_saft_header,
    _sniff_years_from_journal_rows,
    _years_label,
)
