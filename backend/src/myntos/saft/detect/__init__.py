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

from myntos.saft.detect.catalogue import supported_programs_catalogue
from myntos.saft.detect.detector import detect_file
from myntos.saft.detect.types import (
    Confidence,
    DetectedFile,
    ExportType,
    TargetRoute,
)

__all__ = [
    "Confidence",
    "DetectedFile",
    "ExportType",
    "TargetRoute",
    "detect_file",
    "supported_programs_catalogue",
]
