"""Page geometry constants, Base-14 AFM font metrics, wrapping, and WinAnsi PDF encoding."""

from __future__ import annotations

import re
import unicodedata

# Strip C0/DEL control bytes from single-line PDF strings after replacing
# whitespace controls (\r, \n, \t) with spaces so raw linebreaks or NULs never
# corrupt content-stream ``(...) Tj`` operators or render missing-glyph boxes.
_PDF_WS_CTRL_RE = re.compile(r"[\r\n\t]+")
_PDF_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")

# A4 in PostScript points.
PAGE_WIDTH = 595
PAGE_HEIGHT = 842
MARGIN = 48

REGULAR = "F1"
BOLD = "F2"

# Max drawn logo box in the top-left header, in PostScript points.
_LOGO_MAX_WIDTH = 132.0
_LOGO_MAX_HEIGHT = 36.0
# Larger box when only the logo stands at the top (``compact_name`` layout),
# still clamped against the right-hand title/meta column. The legal seller name
# moves to a quiet page footer below ``MARGIN``.
_LOGO_COMPACT_MAX_WIDTH = 175.0
_LOGO_COMPACT_MAX_HEIGHT = 44.0
_COMPACT_FOOTER_SIZE = 7.5
_COMPACT_FOOTER_LEADING = 9.5
_COMPACT_FOOTER_BASE = 20.0

# The masthead when the company has a logo: the logo, a thin rule, and the name
# beside it in a smaller size. The name used to stand under the logo at full
# letterhead size, which read as two letterheads stacked, and a customer took
# their logo off rather than send invoices that way (feedback, December 2026).
# The logo already says who is sending; the name stays because § 5-1-1 nr. 2
# asks for it, and because many logos are only a mark.
_MASTHEAD_NAME_SIZE = 12.0
_MASTHEAD_LEADING = 14.0
_MASTHEAD_GAP = 12.0  # on each side of the rule
_MASTHEAD_RULE_WIDTH = 0.75
_MASTHEAD_RULE_GREY = 0.6
# Room kept between the name and the title and meta column on its right.
_MASTHEAD_CLEARANCE = 18.0
# Helvetica's cap height, in em. A line is centred on its capitals, which is
# where the eye puts its middle, and not on the full ascender-to-descender box.
_CAP_HEIGHT = 0.718

_Rgb = tuple[float, float, float]

# Helvetica advance widths, in 1/1000 em, for the printable ASCII range. Used to
# right-align amounts and to truncate descriptions to their column. Helvetica-Bold
# differs on letters but *not* on digits, space, comma or period -- every character
# a right-aligned amount is made of -- so this table serves bold amounts too.
# Bold *words* that must fit a width (the seller's name beside the logo) are
# measured with ``_ASCII_WIDTHS_BOLD`` below instead.
# fmt: off
# Laid out sixteen to a row so the index of a value is countable by eye; the
# formatter would otherwise put each of the ninety-five on its own line.
_ASCII_WIDTHS = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
)
# Outside ASCII: the Norwegian letters, the accented ones a customer name may
# carry, and the dashes and section sign that cp1252 encodes directly.
_EXTRA_WIDTHS = {
    "æ": 889, "ø": 611, "å": 556, "Æ": 1000, "Ø": 778, "Å": 667,
    "é": 556, "è": 556, "ü": 556, "ä": 556, "ö": 556, "§": 556,
    "²": 333, "³": 333, "\u2013": 556, "\u2014": 1000, "\u2026": 1000,
}
# Helvetica-Bold, from the same AFM metrics. Up to ten per cent wider than the
# regular cut on lowercase, which is the difference between a name that fits
# beside the logo and one that runs into the invoice title.
_ASCII_WIDTHS_BOLD = (
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
    975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
    333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
    611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
)
_EXTRA_WIDTHS_BOLD = {
    "æ": 889, "ø": 611, "å": 556, "Æ": 1000, "Ø": 778, "Å": 722,
    "é": 556, "è": 556, "ü": 611, "ä": 556, "ö": 611, "§": 556,
    "²": 333, "³": 333, "\u2013": 556, "\u2014": 1000, "\u2026": 1000,
}
# fmt: on
_FALLBACK_WIDTH = 556
_FALLBACK_WIDTH_BOLD = 611

# Times-Roman / Times-Bold advance widths (Adobe Base-14 AFM, 1/1000 em),
# used by the ``klassisk`` serif invoice style so right-aligned numbers and
# wrapped lines measure identically to what PDF readers draw.
# fmt: off
_TIMES_ASCII_WIDTHS = (
    250, 333, 408, 500, 500, 833, 778, 180, 333, 333, 500, 564, 250, 333, 250, 278,
    500, 500, 500, 500, 500, 500, 500, 500, 500, 500, 278, 278, 564, 564, 564, 444,
    921, 722, 667, 667, 722, 611, 556, 722, 722, 333, 389, 722, 611, 889, 722, 722,
    556, 722, 667, 556, 611, 722, 722, 944, 722, 722, 611, 333, 278, 333, 469, 500,
    333, 444, 500, 444, 500, 444, 333, 500, 500, 278, 278, 500, 278, 778, 500, 500,
    500, 500, 333, 389, 278, 500, 500, 722, 500, 500, 444, 480, 200, 480, 541,
)
_TIMES_EXTRA_WIDTHS = {
    "æ": 667, "ø": 500, "å": 444, "Æ": 889, "Ø": 722, "Å": 722,
    "é": 444, "è": 444, "ü": 500, "ä": 444, "ö": 500, "§": 500,
    "²": 300, "³": 300, "\u2013": 500, "\u2014": 1000, "\u2026": 1000,
}
_TIMES_ASCII_WIDTHS_BOLD = (
    250, 333, 555, 500, 500, 1000, 833, 278, 333, 333, 500, 570, 250, 333, 250, 278,
    500, 500, 500, 500, 500, 500, 500, 500, 500, 500, 333, 333, 570, 570, 570, 500,
    930, 722, 667, 722, 722, 667, 611, 778, 778, 389, 500, 778, 667, 944, 722, 778,
    611, 778, 722, 556, 667, 722, 722, 1000, 722, 722, 667, 333, 278, 333, 581, 500,
    333, 500, 556, 444, 556, 444, 333, 500, 556, 278, 333, 556, 278, 833, 556, 500,
    556, 556, 444, 389, 333, 556, 500, 722, 500, 500, 444, 394, 220, 394, 520,
)
_TIMES_EXTRA_WIDTHS_BOLD = {
    "æ": 722, "ø": 500, "å": 500, "Æ": 1000, "Ø": 778, "Å": 722,
    "é": 444, "è": 444, "ü": 556, "ä": 500, "ö": 500, "§": 500,
    "²": 300, "³": 300, "\u2013": 500, "\u2014": 1000, "\u2026": 1000,
}
# fmt: on
_TIMES_FALLBACK_WIDTH = 500
_TIMES_FALLBACK_WIDTH_BOLD = 556


def _char_width(character: str, *, bold: bool = False, serif: bool = False) -> int:
    code = ord(character)
    if serif:
        if 32 <= code <= 126:
            return (_TIMES_ASCII_WIDTHS_BOLD if bold else _TIMES_ASCII_WIDTHS)[code - 32]
        if bold:
            return _TIMES_EXTRA_WIDTHS_BOLD.get(character, _TIMES_FALLBACK_WIDTH_BOLD)
        return _TIMES_EXTRA_WIDTHS.get(character, _TIMES_FALLBACK_WIDTH)
    if 32 <= code <= 126:
        return (_ASCII_WIDTHS_BOLD if bold else _ASCII_WIDTHS)[code - 32]
    if bold:
        return _EXTRA_WIDTHS_BOLD.get(character, _FALLBACK_WIDTH_BOLD)
    return _EXTRA_WIDTHS.get(character, _FALLBACK_WIDTH)


def _normalize_single_line(text: str) -> str:
    """Normalise to NFC, collapse whitespace controls to spaces, and strip C0/DEL bytes."""
    normalized = unicodedata.normalize("NFC", text)
    return _PDF_CTRL_RE.sub("", _PDF_WS_CTRL_RE.sub(" ", normalized))


def text_width(text: str, size: float, *, bold: bool = False, serif: bool = False) -> float:
    """How wide ``text`` renders at ``size`` points."""
    cleaned = _normalize_single_line(text)
    return (
        sum(_char_width(character, bold=bold, serif=serif) for character in cleaned) * size / 1000
    )


def truncate(
    text: str,
    size: float,
    limit: float,
    *,
    bold: bool = False,
    serif: bool = False,
) -> str:
    """``text`` shortened with an ellipsis until it fits ``limit`` points.

    Normalises control characters identically to :func:`_encode` so measured
    widths match rendered glyphs, and scans left-to-right once (O(N)) rather
    than re-measuring prefixes on each trimmed character.
    """
    cleaned = _normalize_single_line(text)
    if not cleaned or size <= 0:
        return cleaned
    ellipsis = "…"
    ellipsis_units = _char_width(ellipsis, bold=bold, serif=serif)
    units = 0
    cut = 0
    exceeded = False
    for index, character in enumerate(cleaned):
        ch_width = _char_width(character, bold=bold, serif=serif)
        if (units + ch_width) * size / 1000 > limit:
            exceeded = True
            break
        units += ch_width
        if (units + ellipsis_units) * size / 1000 <= limit:
            cut = index + 1
    if not exceeded:
        return cleaned
    return cleaned[:cut].rstrip() + ellipsis


def _split_token(
    token: str, size: float, limit: float, *, bold: bool = False, serif: bool = False
) -> list[str]:
    """Break a single whitespace-free token that is wider than ``limit``.

    Prefers breaking after a hyphen or slash -- Norwegian cost-centre and project
    references often carry no spaces -- and falls back to a character cut so
    nothing is dropped or overruns its column. Runs in O(len(token)) time by
    accumulating character widths incrementally rather than re-measuring prefixes.
    """
    if not token:
        return []
    scale = size / 1000.0
    widths = [_char_width(ch, bold=bold, serif=serif) * scale for ch in token]
    chunks: list[str] = []
    start = 0
    length = len(token)
    while start < length:
        end = start + 1
        acc = widths[start]
        while end < length and acc + widths[end] <= limit:
            acc += widths[end]
            end += 1
        if end < length:
            cut = end
            for index in range(end - 1, start, -1):
                if token[index] in "-/":
                    cut = index + 1
                    break
        else:
            cut = end
        chunks.append(token[start:cut])
        start = cut
    return chunks


def wrap(
    text: str,
    size: float,
    limit: float,
    *,
    preserve_blank_lines: bool = False,
    bold: bool = False,
    serif: bool = False,
) -> list[str]:
    """Break ``text`` into lines that each fit within ``limit`` points.

    Used instead of :func:`truncate` where every character matters: a cut-off
    buyer reference, order number or free-text note drops information the
    customer was meant to read or route the invoice by.

    When ``preserve_blank_lines`` is true, intentional empty lines separating
    paragraphs or sections are kept as single ``""`` markers (stripping leading,
    trailing, and consecutive blank lines). ``bold`` measures in the bold cut
    and ``serif`` switches to Times metrics for the classic invoice style.
    """
    lines: list[str] = []
    pending_blank = False
    for paragraph in text.splitlines():
        words = _normalize_single_line(paragraph).split()
        if not words:
            if preserve_blank_lines and lines:
                pending_blank = True
            continue
        if pending_blank:
            lines.append("")
            pending_blank = False
        current = ""
        for word in words:
            candidate = f"{current} {word}" if current else word
            if text_width(candidate, size, bold=bold, serif=serif) <= limit:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            if text_width(word, size, bold=bold, serif=serif) <= limit:
                current = word
            else:
                parts = _split_token(word, size, limit, bold=bold, serif=serif)
                lines.extend(parts[:-1])
                current = parts[-1]
        if current:
            lines.append(current)
    return lines


# Letters that carry a stroke or a bar rather than a detachable accent. NFKD
# does not decompose these, so decomposition alone leaves them to become "?".
_TRANSLITERATIONS = str.maketrans(
    {
        "ł": "l",
        "Ł": "L",
        "đ": "d",
        "Đ": "D",
        "ħ": "h",
        "Ħ": "H",
        "ŧ": "t",
        "Ŧ": "T",
        "ŋ": "n",
        "Ŋ": "N",
        "ı": "i",  # noqa: RUF001
        "ſ": "s",  # noqa: RUF001
        "ß": "ss",
        "œ": "oe",
        "Œ": "OE",
        "ð": "d",
        "Ð": "D",
        "þ": "th",
        "Þ": "Th",
        "ĸ": "k",
        "€": "EUR",
    }
)


def _encode_char(character: str) -> bytes:
    """Encode a single non-cp1252 character via explicit transliteration then NFKD."""
    translated = character.translate(_TRANSLITERATIONS)
    try:
        return translated.encode("cp1252")
    except UnicodeEncodeError:
        folded = unicodedata.normalize("NFKD", translated)
        stripped = "".join(c for c in folded if not unicodedata.combining(c))
        return stripped.translate(_TRANSLITERATIONS).encode("cp1252", errors="replace")


def _encode(text: str) -> bytes:
    """Text as WinAnsi bytes, transliterating only characters cp1252 cannot hold.

    Per-character fallback ensures a single symbol outside cp1252 (such as an
    arrow or Polish ``ł``) never runs NFKD across the whole string and strips
    the ring off valid Norwegian ``å`` / ``Å`` or accents off ``é`` / ``ö``.
    """
    cleaned = _normalize_single_line(text)
    try:
        return cleaned.encode("cp1252")
    except UnicodeEncodeError:
        parts: list[bytes] = []
        for ch in cleaned:
            try:
                parts.append(ch.encode("cp1252"))
            except UnicodeEncodeError:
                parts.append(_encode_char(ch))
        return b"".join(parts)


def _pdf_string(text: str) -> bytes:
    r"""A PDF literal string: ``(...)`` with ``\``, ``(`` and ``)`` escaped."""
    raw = _encode(text)
    for old, new in ((b"\\", b"\\\\"), (b"(", b"\\("), (b")", b"\\)")):
        raw = raw.replace(old, new)
    return b"(" + raw + b")"


def _number(value: float) -> bytes:
    """A PDF numeric literal: two decimals at most, never exponent notation."""
    text = f"{value:.2f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in {"", "-0"}:
        text = "0"
    return text.encode("ascii")


def _rgb_bytes(rgb: _Rgb) -> bytes:
    return b"%s %s %s" % (_number(rgb[0]), _number(rgb[1]), _number(rgb[2]))
