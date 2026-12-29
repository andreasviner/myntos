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
from myntos.domain.skatt_ekstra.toll.csv_zip import extract_customs_files_from_zip
from myntos.domain.skatt_ekstra.toll.followup import (
    FollowUp,
    ReversalBlock,
    follow_ups,
)
from myntos.domain.skatt_ekstra.toll.imports import import_declarations
from myntos.domain.skatt_ekstra.toll.types import (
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
    compute_customs_vat,
    validate_customs_code,
)
from myntos.domain.skatt_ekstra.toll.xml_parser import _parse_tolletaten_xml

__all__ = [
    "CUSTOMS_RATES",
    "CUSTOMS_VOUCHER_TYPE",
    "DEDUCTIBLE_CUSTOMS_CODES",
    "MAX_ALTINN_CORRESPONDENCES_PER_PULL",
    "MAX_ALTINN_PULL_SPAN_DAYS",
    "MAX_CUSTOMS_ZIP_ENTRIES",
    "MAX_CUSTOMS_ZIP_ENTRY_BYTES",
    "MAX_CUSTOMS_ZIP_TOTAL_BYTES",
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
    "_parse_tolletaten_xml",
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
