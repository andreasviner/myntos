"""Customs declarations (tolldeklarasjoner) and reverse-charge import VAT (codes 81-85).

Norwegian VAT-registered businesses self-assess import VAT on their MVA-melding
(merverdiavgiftsloven § 11-1 annet ledd) based on Tolletaten's customs
declarations rather than paying VAT at the border:

- ``81``: 25 % import of goods with right to deduct (nets to 0, reported twice)
- ``82``: 25 % import of goods without right to deduct (owed, booked as cost)
- ``83``: 15 % import of goods (food) with right to deduct
- ``84``: 15 % import of goods (food) without right to deduct
- ``85``: 0 % import of VAT-exempt goods (reported with basis, 0 VAT)

Declarations can be entered manually, uploaded as Tolletaten XML/CSV/ZIP files,
or pulled live from Altinn 3 Correspondence API (``deklarasjonsoversikt-altinn3``)
using the company's approved Altinn 3 systembruker. Pulled and imported rows
always start in status ``registrert`` and are never auto-booked into the ledger.

Booking posts a balanced ``BILAG`` voucher using a memo cost-account basis pair
(so the foreign supplier invoice is not double-counted in cost of goods) with
SAF-T ``TaxInformation`` on the debit basis line and reverse-charge postings to
``2711`` (deductible input import VAT) and ``2700`` (output import VAT), ensuring
exact agreement between the ledger, ``MVA-melding``, and VAT reconciliation.
"""

from __future__ import annotations

from myntos.domain.skatt_ekstra.toll.altinn import (
    _is_altinn_correspondence_available,
    _is_pdf_attachment,
    _is_published_attachment,
    _is_structured_attachment,
    _map_correspondence_error,
    _resolve_pull_date_range,
    get_altinn_toll_status,
    pull_declarations_from_altinn,
)
from myntos.domain.skatt_ekstra.toll.crud import (
    _require_active_account,
    book_declaration,
    create_declaration,
    get_declaration,
    list_declarations,
)
from myntos.domain.skatt_ekstra.toll.csv_zip import (
    _extract_csv_freight_duty,
    _is_zip_bytes,
    _parse_single_customs_file,
    _parse_tolletaten_csv,
    _pick,
    _validate_zip_member_path,
    extract_customs_files_from_zip,
)
from myntos.domain.skatt_ekstra.toll.imports import (
    _apply_parsed_items,
    import_declarations,
)
from myntos.domain.skatt_ekstra.toll.types import (
    _CUSTOMS_DATA_EXTENSIONS,
    _EXPORT_KEYWORDS,
    _EXPORT_PROCEDURE_PREFIXES,
    _ISO_TIMESTAMP_RE,
    _ITEM_TAGS,
    _MISSING,
    _ORE,
    _PARTY_SKIP_ORGNR_TAGS,
    _PUBLISHED_ATTACHMENT_STATUSES,
    _ZIP_CHUNK_SIZE,
    _ZIP_JUNK_NAMES,
    _ZIP_MAGIC_PREFIXES,
    CUSTOMS_RATES,
    CUSTOMS_VOUCHER_TYPE,
    DEDUCTIBLE_CUSTOMS_CODES,
    MAX_ALTINN_CORRESPONDENCES_PER_PULL,
    MAX_ALTINN_PULL_SPAN_DAYS,
    MAX_CUSTOMS_ZIP_ENTRIES,
    MAX_CUSTOMS_ZIP_ENTRY_BYTES,
    MAX_CUSTOMS_ZIP_TOTAL_BYTES,
    AltinnCorrespondencePullSummary,
    AltinnCustomsPullResult,
    AltinnCustomsStatus,
    AltinnCustomsStatusCode,
    CustomsImportResult,
    CustomsImportRowResult,
    ParsedCustomsRow,
    _SkippedCustomsRow,
    _validate_currency,
    compute_customs_vat,
    validate_customs_code,
)
from myntos.domain.skatt_ekstra.toll.xml_parser import (
    _child_text,
    _direct_or_header_type_values,
    _extract_importer_orgnr,
    _extract_scope_freight_duty,
    _extract_xml_customs_value,
    _extract_xml_declaration_number,
    _extract_xml_freight_duty,
    _header_all_texts,
    _header_party_name,
    _header_text,
    _is_export_declaration,
    _is_export_procedure_code,
    _item_elements,
    _iter_header_nodes,
    _local_tag,
    _normalize_norwegian,
    _normalize_orgnr_value,
    _parse_date_text,
    _parse_tolletaten_xml,
    _resolve_mva_code_hint,
    _sum_decimal_texts,
)

__all__ = [
    "CUSTOMS_RATES",
    "CUSTOMS_VOUCHER_TYPE",
    "DEDUCTIBLE_CUSTOMS_CODES",
    "MAX_ALTINN_CORRESPONDENCES_PER_PULL",
    "MAX_ALTINN_PULL_SPAN_DAYS",
    "MAX_CUSTOMS_ZIP_ENTRIES",
    "MAX_CUSTOMS_ZIP_ENTRY_BYTES",
    "MAX_CUSTOMS_ZIP_TOTAL_BYTES",
    "_CUSTOMS_DATA_EXTENSIONS",
    "_EXPORT_KEYWORDS",
    "_EXPORT_PROCEDURE_PREFIXES",
    "_ISO_TIMESTAMP_RE",
    "_ITEM_TAGS",
    "_MISSING",
    "_ORE",
    "_PARTY_SKIP_ORGNR_TAGS",
    "_PUBLISHED_ATTACHMENT_STATUSES",
    "_ZIP_CHUNK_SIZE",
    "_ZIP_JUNK_NAMES",
    "_ZIP_MAGIC_PREFIXES",
    "AltinnCorrespondencePullSummary",
    "AltinnCustomsPullResult",
    "AltinnCustomsStatus",
    "AltinnCustomsStatusCode",
    "CustomsImportResult",
    "CustomsImportRowResult",
    "ParsedCustomsRow",
    "_SkippedCustomsRow",
    "_apply_parsed_items",
    "_child_text",
    "_direct_or_header_type_values",
    "_extract_csv_freight_duty",
    "_extract_importer_orgnr",
    "_extract_scope_freight_duty",
    "_extract_xml_customs_value",
    "_extract_xml_declaration_number",
    "_extract_xml_freight_duty",
    "_header_all_texts",
    "_header_party_name",
    "_header_text",
    "_is_altinn_correspondence_available",
    "_is_export_declaration",
    "_is_export_procedure_code",
    "_is_pdf_attachment",
    "_is_published_attachment",
    "_is_structured_attachment",
    "_is_zip_bytes",
    "_item_elements",
    "_iter_header_nodes",
    "_local_tag",
    "_map_correspondence_error",
    "_normalize_norwegian",
    "_normalize_orgnr_value",
    "_parse_date_text",
    "_parse_single_customs_file",
    "_parse_tolletaten_csv",
    "_parse_tolletaten_xml",
    "_pick",
    "_require_active_account",
    "_resolve_mva_code_hint",
    "_resolve_pull_date_range",
    "_sum_decimal_texts",
    "_validate_currency",
    "_validate_zip_member_path",
    "book_declaration",
    "compute_customs_vat",
    "create_declaration",
    "extract_customs_files_from_zip",
    "get_altinn_toll_status",
    "get_declaration",
    "import_declarations",
    "list_declarations",
    "pull_declarations_from_altinn",
    "validate_customs_code",
]
