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
    _pdf_logo,
    masthead,
    right_column_left,
)
from .footer import (
    _attachment_lines,
    _draw_payment_block,
    _exemption_reasons,
    _foot,
    _foot_height,
    _note_lines,
    _row_height,
    _subtotal_label,
)
from .header import (
    COLUMNS,
    _currency,
    _display_title,
    _draw_rule,
    _effective_kid,
    _format_rate,
    _header,
    _kroner,
    _quantity,
    _table_head,
)
from .metrics import (
    _ASCII_WIDTHS,
    _ASCII_WIDTHS_BOLD,
    _CAP_HEIGHT,
    _COMPACT_FOOTER_BASE,
    _COMPACT_FOOTER_LEADING,
    _COMPACT_FOOTER_SIZE,
    _EXTRA_WIDTHS,
    _EXTRA_WIDTHS_BOLD,
    _FALLBACK_WIDTH,
    _FALLBACK_WIDTH_BOLD,
    _LOGO_COMPACT_MAX_HEIGHT,
    _LOGO_COMPACT_MAX_WIDTH,
    _LOGO_MAX_HEIGHT,
    _LOGO_MAX_WIDTH,
    _MASTHEAD_CLEARANCE,
    _MASTHEAD_GAP,
    _MASTHEAD_LEADING,
    _MASTHEAD_NAME_SIZE,
    _MASTHEAD_RULE_GREY,
    _MASTHEAD_RULE_WIDTH,
    _TIMES_ASCII_WIDTHS,
    _TIMES_ASCII_WIDTHS_BOLD,
    _TIMES_EXTRA_WIDTHS,
    _TIMES_EXTRA_WIDTHS_BOLD,
    _TIMES_FALLBACK_WIDTH,
    _TIMES_FALLBACK_WIDTH_BOLD,
    _TRANSLITERATIONS,
    BOLD,
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    REGULAR,
    _char_width,
    _encode,
    _number,
    _pdf_string,
    _Rgb,
    _rgb_bytes,
    _split_token,
    text_width,
    truncate,
    wrap,
)
from .render import (
    _NOTE_PAGE_BLANK_STEP,
    _NOTE_PAGE_FLOOR,
    _NOTE_PAGE_LINE_STEP,
    _NOTE_PAGE_TOP_OFFSET,
    _continuation_header,
    _LayoutPlan,
    _paginate,
    _paginate_notes,
    _plan_layout,
    _vat_label,
    build_sample_document,
    filename_for,
    render,
)
from .styles import _LABELS, _STYLE_SPECS, _labels, _lang, _style_of, _StyleSpec

__all__ = [
    "BOLD",
    "COLUMNS",
    "MARGIN",
    "PAGE_HEIGHT",
    "PAGE_WIDTH",
    "REGULAR",
    "_ASCII_WIDTHS",
    "_ASCII_WIDTHS_BOLD",
    "_CAP_HEIGHT",
    "_COMPACT_FOOTER_BASE",
    "_COMPACT_FOOTER_LEADING",
    "_COMPACT_FOOTER_SIZE",
    "_EXTRA_WIDTHS",
    "_EXTRA_WIDTHS_BOLD",
    "_FALLBACK_WIDTH",
    "_FALLBACK_WIDTH_BOLD",
    "_LABELS",
    "_LOGO_COMPACT_MAX_HEIGHT",
    "_LOGO_COMPACT_MAX_WIDTH",
    "_LOGO_MAX_HEIGHT",
    "_LOGO_MAX_WIDTH",
    "_MASTHEAD_CLEARANCE",
    "_MASTHEAD_GAP",
    "_MASTHEAD_LEADING",
    "_MASTHEAD_NAME_SIZE",
    "_MASTHEAD_RULE_GREY",
    "_MASTHEAD_RULE_WIDTH",
    "_NOTE_PAGE_BLANK_STEP",
    "_NOTE_PAGE_FLOOR",
    "_NOTE_PAGE_LINE_STEP",
    "_NOTE_PAGE_TOP_OFFSET",
    "_STYLE_SPECS",
    "_TIMES_ASCII_WIDTHS",
    "_TIMES_ASCII_WIDTHS_BOLD",
    "_TIMES_EXTRA_WIDTHS",
    "_TIMES_EXTRA_WIDTHS_BOLD",
    "_TIMES_FALLBACK_WIDTH",
    "_TIMES_FALLBACK_WIDTH_BOLD",
    "_TRANSLITERATIONS",
    "_LayoutPlan",
    "_Page",
    "_Rgb",
    "_StyleSpec",
    "_attachment_lines",
    "_build_pdf",
    "_char_width",
    "_continuation_header",
    "_currency",
    "_display_title",
    "_draw_payment_block",
    "_draw_rule",
    "_effective_kid",
    "_encode",
    "_exemption_reasons",
    "_foot",
    "_foot_height",
    "_format_rate",
    "_header",
    "_kroner",
    "_labels",
    "_lang",
    "_logo_box",
    "_note_lines",
    "_number",
    "_paginate",
    "_paginate_notes",
    "_pdf_logo",
    "_pdf_string",
    "_plan_layout",
    "_quantity",
    "_rgb_bytes",
    "_row_height",
    "_split_token",
    "_style_of",
    "_subtotal_label",
    "_table_head",
    "_vat_label",
    "build_sample_document",
    "filename_for",
    "masthead",
    "render",
    "right_column_left",
    "text_width",
    "truncate",
    "wrap",
]
