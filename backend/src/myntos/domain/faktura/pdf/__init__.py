"""The human-readable salgsdokument, as a PDF.

The EHF XML is what a business customer's system reads and what the law requires
between bokføringspliktige. This is what a person reads: the consumer's copy, the
one attached to an email, and the one that goes into the bilag archive so the
document exists in a form anyone can open in five years without a UBL parser.

**Written by hand, with no PDF library.** The same trade as
:mod:`myntos.storage.sigv4`: what is needed here is a fixed one-page-per-N-lines
layout in Helvetica, which is a few hundred lines of byte assembly, against a
dependency that would have to be trusted with a legally required document and
kept patched for the next decade. The base-14 fonts are guaranteed present in
every conforming reader, so nothing is embedded and the output is a few kilobytes.
An optional company logo is embedded as a pure-Python ``/DCTDecode`` Image
XObject from a pre-normalised baseline RGB JPEG.

Two details that are easy to get wrong:

**Text is encoded WinAnsi (cp1252), not UTF-8.** A base-14 Type1 font with
``/WinAnsiEncoding`` maps single bytes; writing UTF-8 produces mojibake exactly on
æ, ø and å, which is to say on every Norwegian invoice. Characters outside cp1252
are transliterated rather than dropped, so a customer named with a Polish ł gets
``l`` and not a hole.

**Byte offsets in the xref table must be exact.** They are computed while
assembling, never estimated; a table that disagrees with the file by one byte
produces a PDF that some readers repair silently and others refuse.
"""

from __future__ import annotations

from .canvas import (
    _build_pdf,
    _logo_box,
    _Page,
    masthead,
    right_column_left,
)
from .flow import PdfFlowWriter
from .footer import (
    _exemption_reasons,
    _subtotal_label,
)
from .header import (
    COLUMNS,
    _kroner,
    _quantity,
)
from .metrics import (
    _LOGO_MAX_WIDTH,
    _MASTHEAD_NAME_SIZE,
    BOLD,
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    REGULAR,
    _number,
    _pdf_string,
    text_width,
    truncate,
    wrap,
)
from .render import (
    build_sample_document,
    filename_for,
    render,
)

__all__ = [
    "BOLD",
    "COLUMNS",
    "MARGIN",
    "PAGE_HEIGHT",
    "PAGE_WIDTH",
    "REGULAR",
    "_LOGO_MAX_WIDTH",
    "_MASTHEAD_NAME_SIZE",
    "PdfFlowWriter",
    "_Page",
    "_build_pdf",
    "_exemption_reasons",
    "_kroner",
    "_logo_box",
    "_number",
    "_pdf_string",
    "_quantity",
    "_subtotal_label",
    "build_sample_document",
    "filename_for",
    "masthead",
    "render",
    "right_column_left",
    "text_width",
    "truncate",
    "wrap",
]
