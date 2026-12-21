"""Portable full accounting dump export for Myntos (ZIP with PDFs, images, CSVs and JSON).

Unlike SAF-T Financial XML (:mod:`myntos.saft.export`) and the SAF-T-based
repatriation archive (:mod:`myntos.saft.repatriation`), a ``regnskap-dump`` v1.0
ZIP does not depend on Skatteetaten's SAF-T schema or 2025 year cutoff. It
exports every posted voucher across every financial year, every uploaded bilag
PDF and image, rendered invoice and credit-note PDFs, frozen EHF XMLs, extra
invoice attachments, payment reminders, bank statement files, incoming EHF and
emailed documents, payslip PDFs, statutory filing XMLs and receipts, company
logo, Norwegian Excel-friendly CSV reports, and machine-readable JSON files in
``data/`` alongside ``README.txt`` and ``manifest.json`` with SHA-256 checksums.

The format is shared with sister program **Kronel** (``source_program="kronel"``)
so companies can back up, restore into Myntos (auto-detected under
«Hent regnskapet fra et annet program»), or move
to Kronel («Flytt fra Myntos») with every bilag PDF and image attached directly
to its voucher. Every query filters strictly on ``company.id``
(docs/company-isolation.md).
"""

from __future__ import annotations

from myntos.saft.dump_export.builder import build_regnskap_dump
from myntos.saft.dump_export.common import (
    _ACCOUNT_TYPE_TO_PORTABLE,
    _EXT_FOR_MIME,
    _PARTY_TYPE_TO_PORTABLE,
    _SPOOL_MAX_MEMORY,
    DUMP_FORMAT,
    DUMP_FORMAT_VERSION,
    ZERO,
    RegnskapDump,
    _build_csv,
    _csv_cell,
    _dec_str,
    _dimension_kind,
    _fmt_date_no,
    _fmt_nok_csv,
    _load_or_missing,
    _rate_str,
    dump_filename,
)

__all__ = [
    "DUMP_FORMAT",
    "DUMP_FORMAT_VERSION",
    "ZERO",
    "_ACCOUNT_TYPE_TO_PORTABLE",
    "_EXT_FOR_MIME",
    "_PARTY_TYPE_TO_PORTABLE",
    "_SPOOL_MAX_MEMORY",
    "RegnskapDump",
    "_build_csv",
    "_csv_cell",
    "_dec_str",
    "_dimension_kind",
    "_fmt_date_no",
    "_fmt_nok_csv",
    "_load_or_missing",
    "_rate_str",
    "build_regnskap_dump",
    "dump_filename",
]
