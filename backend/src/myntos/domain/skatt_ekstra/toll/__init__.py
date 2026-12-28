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

The VAT basis is the statistical value plus duty and other import charges
(§ 4-11, see :mod:`~myntos.domain.skatt_ekstra.toll.basis`). A declaration whose
duty share is unknown is registered, but waits for the answer before booking.

Booking posts a balanced ``BILAG`` voucher using a memo cost-account basis pair
(so the foreign supplier invoice is not double-counted in cost of goods) with
SAF-T ``TaxInformation`` on the debit basis line and reverse-charge postings to
``2711`` (deductible input import VAT) and ``2700`` (output import VAT), ensuring
exact agreement between the ledger, ``MVA-melding``, and VAT reconciliation.
Duty and freight are owed to the supplier who is named, on ``2400``, or wait on
``2990``. A booked declaration is corrected by reversing its voucher and booking it
again (:mod:`~myntos.domain.skatt_ekstra.toll.booking`).
"""

from __future__ import annotations

from myntos.domain.skatt_ekstra.toll.altinn import (
    get_altinn_toll_status,
    pull_declarations_from_altinn,
)
from myntos.domain.skatt_ekstra.toll.basis import (
    VatBasisSource,
    basis_source,
    freight_part,
)
from myntos.domain.skatt_ekstra.toll.booking import (
    book_declaration,
    reverse_declaration,
)
from myntos.domain.skatt_ekstra.toll.crud import (
    create_declaration,
    get_declaration,
    list_declarations,
    set_vat_basis,
)
from myntos.domain.skatt_ekstra.toll.csv_zip import (
    _is_zip_bytes,
    _parse_single_customs_file,
    _pick,
    extract_customs_files_from_zip,
)
from myntos.domain.skatt_ekstra.toll.followup import (
    FollowUp,
    ReversalBlock,
    follow_ups,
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
    _is_export_declaration,
    _normalize_orgnr_value,
    _parse_tolletaten_xml,
    _resolve_mva_code_hint,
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
    "FollowUp",
    "ParsedCustomsRow",
    "ReversalBlock",
    "VatBasisSource",
    "_SkippedCustomsRow",
    "_apply_parsed_items",
    "_is_export_declaration",
    "_is_zip_bytes",
    "_normalize_orgnr_value",
    "_parse_single_customs_file",
    "_parse_tolletaten_xml",
    "_pick",
    "_resolve_mva_code_hint",
    "_validate_currency",
    "basis_source",
    "book_declaration",
    "compute_customs_vat",
    "create_declaration",
    "extract_customs_files_from_zip",
    "follow_ups",
    "freight_part",
    "get_altinn_toll_status",
    "get_declaration",
    "import_declarations",
    "list_declarations",
    "pull_declarations_from_altinn",
    "reverse_declaration",
    "set_vat_basis",
    "validate_customs_code",
]
