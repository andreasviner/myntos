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
    DUMP_FORMAT,
    DUMP_FORMAT_VERSION,
    ZERO,
    RegnskapDump,
    _csv_cell,
    dump_filename,
)

__all__ = [
    "DUMP_FORMAT",
    "DUMP_FORMAT_VERSION",
    "ZERO",
    "RegnskapDump",
    "_csv_cell",
    "build_regnskap_dump",
    "dump_filename",
]
