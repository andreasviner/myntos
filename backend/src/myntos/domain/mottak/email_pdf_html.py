"""Safe HTML and plain-text block extraction for email-body PDFs.

Extracted from :mod:`myntos.domain.mottak.email_pdf` so both modules stay
cohesive and well below the domain size limit.

Security and correctness properties:
- Pure Python stdlib ``HTMLParser``; never executes scripts, evaluates CSS, or
  fetches remote URLs.
- Suppresses ``display:none`` / ``visibility:hidden`` / ``opacity:0`` /
  ``font-size:0`` / ``max-height:0`` / ``mso-hide:all`` / ``hidden`` /
  ``aria-hidden="true"`` and skip tags (``script``, ``style``, ``svg``,
  ``iframe``, ``noscript``, ``template``, ``head``, ``title``).
- Bounds ``_tag_stack`` to ``_MAX_TAG_STACK_DEPTH`` (512) so adversarial
  40,000-deep unclosed inline tags parse in strictly O(N) time without dropping
  visible text, while latching fail-closed suppression if any hidden or skip
  tag opens past the stack bound.
- Prevents stray inline closing tags from unwinding across hidden/skip
  boundaries, and handles HTML5 implicit closing of optional ``</td>``/``</th>``
  and ``</tr>`` end tags so structured tables never lose cells or swallow
  subsequent paragraphs.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

from myntos.domain.mottak import email_pdf_images

_MAX_HTML_INPUT_CHARS = 512_000
_MAX_TEXT_INPUT_CHARS = 100_000
_MAX_EXTRACTED_CHARS = 40_000
_MAX_TABLE_COLS = 6
_MIN_IMG_ATTR_PX = 16
_MAX_TAG_STACK_DEPTH = 512

_SKIP_TAGS = frozenset(
    {
        "script",
        "style",
        "head",
        "title",
        "noscript",
        "template",
        "svg",
        "iframe",
        "noembed",
        "noframes",
    }
)
# HTML5 § 13.2.6.4.4 ("in head" insertion mode): any start tag outside this set
# implicitly closes an open <head> when </head> was omitted.
_HEAD_METADATA_TAGS = frozenset(
    {
        "base",
        "basefont",
        "bgsound",
        "head",
        "link",
        "meta",
        "noframes",
        "noscript",
        "script",
        "style",
        "template",
        "title",
    }
)
# Elements whose start tag switches Python's HTMLParser into CDATA/RCDATA mode.
# In HTML5, a trailing "/>" on non-foreign HTML elements is ignored rather than
# self-closing the element, so handle_startendtag must keep them open too.
_CDATA_STARTEND_TAGS = frozenset(
    {"script", "style", "xmp", "iframe", "noembed", "noframes", "title", "textarea", "plaintext"}
)
_FOREIGN_SELF_CLOSING_TAGS = frozenset({"svg", "math"})
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4"})
_BLOCK_TAGS = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "header",
        "footer",
        "main",
        "blockquote",
        "pre",
        "address",
        "dt",
        "dd",
        "caption",
        "figcaption",
    }
)
_CONTAINER_TAGS = (
    _BLOCK_TAGS
    | _HEADING_TAGS
    | frozenset(
        {
            "table",
            "thead",
            "tbody",
            "tfoot",
            "tr",
            "td",
            "th",
            "ul",
            "ol",
            "li",
            "dl",
        }
    )
)
_TABLE_INNER_TAGS = frozenset({"caption", "colgroup", "tbody", "tfoot", "thead", "tr", "td", "th"})
# HTML5 spec § 13.2.4.2 scope boundaries: ordinary end tags (div/p/span/li/...)
# never unwind across table/cell/caption/template/foreign-content boundaries or
# out of "in select" insertion mode, and table-internal end tags (td/th/tr/...)
# never unwind across <table>.
_TABLE_SCOPE_BOUNDARIES = frozenset({"html", "table", "template"})
_ELEMENT_SCOPE_BOUNDARIES = frozenset(
    {
        "applet",
        "caption",
        "html",
        "marquee",
        "math",
        "object",
        "select",
        "svg",
        "table",
        "td",
        "template",
        "th",
    }
)
# Additional HTML5 § 13.2.4.2 scope boundaries specific to </p> (button scope)
# and </li> (list item scope).
_BUTTON_SCOPE_EXTRA = frozenset({"button"})
_LIST_ITEM_SCOPE_EXTRA = frozenset({"ol", "ul"})
_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

_CSS_ZERO = r"\+?(?:0+(?:\.0+)?|\.0+)(?:e[+-]?\d+)?"
_CSS_NEG = r"-(?:\d+(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?"
_CSS_UNIT = r"(?:[a-z]+|%)?"
_HIDDEN_STYLE_RE = re.compile(
    rf"(?i)(?:^|;)\s*(?:"
    rf"display\s*:\s*none(?:\s|;|!|$)"
    rf"|visibility\s*:\s*(?:hidden|collapse)(?:\s|;|!|$)"
    rf"|opacity\s*:\s*(?:{_CSS_ZERO}|{_CSS_NEG})%?(?:\s|;|!|$)"
    rf"|font-size\s*:\s*{_CSS_ZERO}{_CSS_UNIT}(?:\s|;|!|$)"
    rf"|max-height\s*:\s*{_CSS_ZERO}{_CSS_UNIT}(?:\s|;|!|$)"
    rf"|mso-hide\s*:\s*all(?:\s|;|!|$)"
    rf")"
)
_OVERFLOW_Y_HIDE_RE = re.compile(r"(?i)(?:^|;)\s*overflow(?:-y)?\s*:\s*(?:hidden|clip)(?:\s|;|!|$)")
_OVERFLOW_X_HIDE_RE = re.compile(r"(?i)(?:^|;)\s*overflow(?:-x)?\s*:\s*(?:hidden|clip)(?:\s|;|!|$)")
_ZERO_BOX_HEIGHT_RE = re.compile(
    rf"(?i)(?:^|;)\s*(?:height|max-height)\s*:\s*{_CSS_ZERO}{_CSS_UNIT}(?:\s|;|!|$)"
)
_ZERO_BOX_WIDTH_RE = re.compile(
    rf"(?i)(?:^|;)\s*(?:width|max-width)\s*:\s*{_CSS_ZERO}{_CSS_UNIT}(?:\s|;|!|$)"
)
# HTML5 spec § 13.2.4.3 active formatting elements: browsers reconstruct these
# across misnested </p>, </div>, or </li> end tags, so a hidden formatting
# element (e.g. ``<p><b style="display:none"></p>INJECTED</b>``) keeps the
# following text invisible in browsers and must not be unwound by </p> or </div>.
_FORMATTING_TAGS = frozenset(
    {
        "a",
        "b",
        "big",
        "code",
        "em",
        "font",
        "i",
        "nobr",
        "s",
        "small",
        "strike",
        "strong",
        "tt",
        "u",
    }
)
# HTML5 spec § 13.2.6.4.7: elements whose start tag implicitly closes an open <p>
# within the current button/table scope. Without this, ``<p><div style="display:none">
# </p>INJECTED</div>`` leaves ``<p>`` underneath the hidden ``<div>`` and lets the
# stray ``</p>`` unwind suppression (HTML5 parser differential).
_P_CLOSING_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "details",
        "dialog",
        "dir",
        "div",
        "dl",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hgroup",
        "hr",
        "main",
        "menu",
        "nav",
        "ol",
        "p",
        "pre",
        "search",
        "section",
        "table",
        "ul",
    }
)
_P_SCOPE_BOUNDARIES = _ELEMENT_SCOPE_BOUNDARIES | _BUTTON_SCOPE_EXTRA | frozenset({"tr"})
# Only table/cell/caption/template/svg boundaries clear active formatting markers;
# </button> or </select> must never unwind a hidden <b>/<a>/<font>.
_FORMATTING_UNWIND_BOUNDARIES = frozenset({"table", "tr", "td", "th", "caption", "template", "svg"})
_WS_RUN = re.compile(r"[ \t\r\n\u00a0]+")
_ZERO_WIDTH_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f"
    r"\u061c\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff\u00ad\u034f]"
)
_INT_ATTR_RE = re.compile(r"^\s*(\d+)")


@dataclass(frozen=True)
class _RenderBlock:
    kind: str  # "heading" | "paragraph" | "rule" | "table" | "image"
    text: str = ""
    rows: tuple[tuple[str, ...], ...] = ()
    header_rows: int = 0
    image_ref: str = ""


@dataclass
class _RowState:
    cells: list[str] = field(default_factory=list)
    is_header: bool = True


@dataclass
class _TableState:
    has_nested_table: bool = False
    rows: list[tuple[list[str], bool]] = field(default_factory=list)


def _normalise_inline(value: str) -> str:
    cleaned = _ZERO_WIDTH_RE.sub("", value)
    return _WS_RUN.sub(" ", cleaned).strip()


def _strip_css_comments(value: str) -> str:
    """Remove ``/* ... */`` CSS comments in strictly O(N) time (no regex backtracking)."""
    if "/*" not in value:
        return value
    parts: list[str] = []
    pos = 0
    while True:
        start = value.find("/*", pos)
        if start < 0:
            parts.append(value[pos:])
            break
        parts.append(value[pos:start])
        end = value.find("*/", start + 2)
        if end < 0:
            # Per CSS Syntax § 4.3.2, an unclosed comment consumes to EOF.
            break
        pos = end + 2
    return "".join(parts)


_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


def _decode_css_escapes(value: str) -> str:
    """Decode CSS Syntax Level 3 § 4.3.7 backslash escapes in strictly O(N) time."""
    if "\\" not in value:
        return value
    out: list[str] = []
    n = len(value)
    pos = 0
    while pos < n:
        ch = value[pos]
        if ch != "\\":
            out.append(ch)
            pos += 1
            continue
        pos += 1
        if pos >= n:
            out.append("\ufffd")
            break
        nxt = value[pos]
        if nxt in _HEX_DIGITS:
            hex_start = pos
            hex_end = min(n, pos + 6)
            while pos < hex_end and value[pos] in _HEX_DIGITS:
                pos += 1
            codepoint = int(value[hex_start:pos], 16)
            if pos < n and value[pos] in " \t\n\r\f":
                if value[pos] == "\r" and pos + 1 < n and value[pos + 1] == "\n":
                    pos += 2
                else:
                    pos += 1
            if codepoint == 0 or codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
                out.append("\ufffd")
            else:
                out.append(chr(codepoint))
        elif nxt in "\n\r\f":
            # Backslash followed by newline is invalid outside strings; keep literal.
            out.append("\\")
        else:
            out.append(nxt)
            pos += 1
    return "".join(out)


def _is_hidden_attrs(attrs: list[tuple[str, str | None]]) -> bool:
    for key, val in attrs:
        low_key = key.lower()
        if low_key == "hidden":
            return True
        if low_key == "aria-hidden" and (val or "").strip().lower() == "true":
            return True
        if low_key == "style" and val:
            cleaned_style = _decode_css_escapes(_strip_css_comments(val))
            if _HIDDEN_STYLE_RE.search(cleaned_style):
                return True
            if _OVERFLOW_Y_HIDE_RE.search(cleaned_style) and _ZERO_BOX_HEIGHT_RE.search(
                cleaned_style
            ):
                return True
            if _OVERFLOW_X_HIDE_RE.search(cleaned_style) and _ZERO_BOX_WIDTH_RE.search(
                cleaned_style
            ):
                return True
    return False


def _attr_map(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, val in attrs:
        if val is not None:
            out[key.lower()] = val
    return out


def _tiny_dimension_attr(value: str | None) -> bool:
    if not value:
        return False
    match = _INT_ATTR_RE.match(value)
    if match is None:
        return False
    try:
        return int(match.group(1)) < _MIN_IMG_ATTR_PX
    except ValueError:
        return False


class _SafeEmailHtmlExtractor(HTMLParser):
    """Extract structured blocks (text, aligned tables, safe inline images) from email HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[_RenderBlock] = []
        self._buf: list[str] = []
        self._skip_depth = 0
        self._hidden_depth = 0
        # Stack of (tag_name, is_hidden, is_skip, is_active) bounded at 512 entries.
        # ``is_active`` records whether the opening tag pushed onto structural
        # stacks so unwinding an unclosed inner tag (or closing a visible outer
        # tag around an unclosed hidden tag) keeps every stack in sync.
        self._tag_stack: list[tuple[str, bool, bool, bool]] = []
        # Counts of benign tags opened past _MAX_TAG_STACK_DEPTH so 40,000
        # unclosed <span> tags stay O(N) without dropping visible text, while
        # any hidden/skip tag opened past the depth limit latches fail-closed.
        self._overflow_tag_counts: dict[str, int] = {}
        self._overflow_suppressed = False
        self._heading_depth = 0
        self._in_list_item = False
        self._total_chars = 0
        self._truncated = False
        self._table_stack: list[_TableState] = []
        self._row_stack: list[_RowState] = []
        self._cell_stack: list[tuple[list[str], bool]] = []
        self._cell_has_nested_table: list[bool] = []
        self._image_count = 0

    def _is_suppressed(self) -> bool:
        return (
            self._skip_depth > 0
            or self._hidden_depth > 0
            or self._overflow_suppressed
            or self._truncated
        )

    def _close_structural_tag(self, low: str) -> None:
        if low in ("td", "th"):
            self._flush_buf()
            if self._cell_stack:
                cell_parts, is_th = self._cell_stack.pop()
                nested = self._cell_has_nested_table.pop() if self._cell_has_nested_table else False
                if not nested and cell_parts:
                    cell_text = " ".join(cell_parts)
                    if self._row_stack:
                        self._row_stack[-1].cells.append(cell_text)
                        if not is_th:
                            self._row_stack[-1].is_header = False
                    else:
                        self._emit_block("paragraph", cell_text)
            return
        if low == "tr":
            self._flush_buf()
            if self._row_stack:
                row = self._row_stack.pop()
                cells = [c for c in row.cells if c]
                if cells:
                    if self._table_stack and not self._table_stack[-1].has_nested_table:
                        self._table_stack[-1].rows.append((cells, row.is_header))
                    elif len(cells) == 1:
                        self._emit_block("paragraph", cells[0])
                    else:
                        self._emit_block("paragraph", "  |  ".join(cells))
            return
        if low == "table":
            self._flush_buf()
            if self._table_stack:
                table = self._table_stack.pop()
                if table.rows:
                    self._emit_table_rows(table.rows)
            return
        if low in _HEADING_TAGS:
            self._flush_buf(force_kind="heading")
            if self._heading_depth > 0:
                self._heading_depth -= 1
            return
        if low == "li":
            self._flush_buf()
            self._in_list_item = False
            return
        if low in _BLOCK_TAGS:
            self._flush_buf()

    def _unwind_to(self, match_idx: int) -> None:
        """Pop ``_tag_stack`` down to ``match_idx`` (inclusive), closing active structures."""
        for _ in range(len(self._tag_stack) - match_idx):
            popped_tag, was_hidden, was_skip, was_active = self._tag_stack.pop()
            if was_hidden:
                self._hidden_depth = max(0, self._hidden_depth - 1)
            if was_skip:
                self._skip_depth = max(0, self._skip_depth - 1)
            if was_active:
                self._close_structural_tag(popped_tag)

    def _implicitly_close_open_p(self) -> None:
        """Close an open ``<p>`` inside the current scope per HTML5 rules."""
        for idx in range(len(self._tag_stack) - 1, -1, -1):
            tag_name, is_hidden, is_skip, _ = self._tag_stack[idx]
            if is_hidden or is_skip or tag_name in _P_SCOPE_BOUNDARIES:
                return
            if tag_name == "p":
                self._unwind_to(idx)
                return

    def _implicitly_close_table_sibling(self, low: str) -> None:
        """Handle optional HTML5 end tags (``<td>A<td>B``, ``<tr>...<tr>...``, ``<li>A<li>B``)."""
        if low in ("td", "th"):
            for idx in range(len(self._tag_stack) - 1, -1, -1):
                tag_name = self._tag_stack[idx][0]
                if tag_name in ("td", "th"):
                    self._unwind_to(idx)
                    return
                if tag_name in ("tr", "table"):
                    return
        elif low == "tr":
            for idx in range(len(self._tag_stack) - 1, -1, -1):
                tag_name = self._tag_stack[idx][0]
                if tag_name == "tr":
                    self._unwind_to(idx)
                    return
                if tag_name == "table":
                    return
        elif low == "li":
            for idx in range(len(self._tag_stack) - 1, -1, -1):
                tag_name = self._tag_stack[idx][0]
                if tag_name == "li":
                    self._unwind_to(idx)
                    return
                if tag_name in ("ul", "ol", "table", "td", "th"):
                    return

    def _pop_matching_tag(self, tag: str) -> bool:
        """Close ``tag`` from overflow counts or ``_tag_stack`` without breaking suppression."""
        overflow_cnt = self._overflow_tag_counts.get(tag, 0)
        if overflow_cnt > 0:
            if overflow_cnt == 1:
                del self._overflow_tag_counts[tag]
            else:
                self._overflow_tag_counts[tag] = overflow_cnt - 1
            if not self._is_suppressed() and tag in (_BLOCK_TAGS | _HEADING_TAGS | {"li"}):
                self._flush_buf()
            return True

        match_idx = -1
        crossed_hidden = False
        crossed_hidden_formatting = False
        crossed_p_closing_block = False
        crossed_skip = False
        for idx in range(len(self._tag_stack) - 1, -1, -1):
            entry_tag, is_hidden, is_skip, _ = self._tag_stack[idx]
            if entry_tag == tag:
                match_idx = idx
                break
            if tag not in _SKIP_TAGS:
                if tag in _TABLE_INNER_TAGS:
                    if entry_tag in _TABLE_SCOPE_BOUNDARIES:
                        return False
                elif tag == "table":
                    if entry_tag in ("template", "html"):
                        return False
                elif tag not in ("body", "html"):
                    if entry_tag in _ELEMENT_SCOPE_BOUNDARIES:
                        return False
                    if tag == "p" and entry_tag in _BUTTON_SCOPE_EXTRA:
                        return False
                    if tag == "li" and entry_tag in _LIST_ITEM_SCOPE_EXTRA:
                        return False
            if is_hidden:
                crossed_hidden = True
                if entry_tag in _FORMATTING_TAGS:
                    crossed_hidden_formatting = True
            if entry_tag in _P_CLOSING_TAGS:
                crossed_p_closing_block = True
            if is_skip:
                crossed_skip = True
        if match_idx < 0:
            return False
        # Never allow a non-skip outer tag to close an active skip block
        # (<style>/<script>/<svg>/<iframe>), never allow an inline tag or
        # </body>/</html> (which never pop open elements in HTML5) to unwind a
        # hidden block, never allow </p> to close across an inner block element
        # (HTML5 differential), and never allow a non-table-scope end tag to
        # unwind a hidden HTML5 active formatting element (<b>/<a>/<font>/...)
        # that browsers reconstruct.
        if crossed_skip and tag not in _SKIP_TAGS:
            return False
        if crossed_hidden and tag not in _CONTAINER_TAGS:
            return False
        if tag == "p" and crossed_p_closing_block:
            return False
        if crossed_hidden_formatting and tag not in _FORMATTING_UNWIND_BOUNDARIES:
            return False

        self._overflow_tag_counts.clear()
        self._unwind_to(match_idx)
        return True

    def _reserve_chars(self, text: str) -> str:
        remaining = _MAX_EXTRACTED_CHARS - self._total_chars
        if remaining <= 0:
            self._truncated = True
            return ""
        if len(text) > remaining:
            self._truncated = True
            text = text[:remaining].rstrip()
        self._total_chars += len(text)
        return text

    def _emit_block(self, kind: str, text: str = "") -> None:
        if self._truncated:
            return
        if kind == "rule":
            if self.blocks and self.blocks[-1].kind != "rule":
                self.blocks.append(_RenderBlock(kind="rule"))
            return
        cleaned = _normalise_inline(text)
        if not cleaned:
            return
        kept = self._reserve_chars(cleaned)
        if not kept:
            return
        self.blocks.append(_RenderBlock(kind=kind, text=kept))

    def _emit_table_rows(self, rows: list[tuple[list[str], bool]]) -> None:
        """Emit a collected leaf table as either a structured table block or paragraphs."""
        if not rows or self._truncated:
            return
        max_cols = max(len(cells) for cells, _ in rows)
        has_multi_col = any(2 <= len(cells) <= _MAX_TABLE_COLS for cells, _ in rows)
        if not has_multi_col or max_cols > _MAX_TABLE_COLS:
            for cells, _ in rows:
                if len(cells) == 1:
                    self._emit_block("paragraph", cells[0])
                elif cells:
                    self._emit_block("paragraph", "  |  ".join(cells))
            return

        cleaned_rows: list[tuple[str, ...]] = []
        header_rows = 0
        in_leading_headers = True
        for cells, is_header in rows:
            row_cells: list[str] = []
            for cell in cells:
                kept = self._reserve_chars(_normalise_inline(cell))
                if kept:
                    row_cells.append(kept)
                elif self._truncated:
                    break
            if row_cells:
                cleaned_rows.append(tuple(row_cells))
                if in_leading_headers and is_header:
                    header_rows += 1
                else:
                    in_leading_headers = False
            if self._truncated:
                break
        if cleaned_rows:
            self.blocks.append(
                _RenderBlock(
                    kind="table",
                    rows=tuple(cleaned_rows),
                    header_rows=header_rows,
                )
            )

    def _flush_buf(self, *, force_kind: str | None = None) -> None:
        if not self._buf:
            return
        raw = "".join(self._buf)
        self._buf.clear()
        text = _normalise_inline(raw)
        if not text:
            return
        if self._cell_stack and not self._cell_has_nested_table[-1]:
            self._cell_stack[-1][0].append(text)
            return
        kind = force_kind or ("heading" if self._heading_depth > 0 else "paragraph")
        if self._in_list_item and kind == "paragraph" and not text.startswith("- "):
            text = f"- {text}"
        self._emit_block(kind, text)

    def _handle_img(self, attrs: list[tuple[str, str | None]]) -> None:
        if self._image_count >= email_pdf_images.MAX_INLINE_PDF_IMAGES:
            return
        attr_dict = _attr_map(attrs)
        if _tiny_dimension_attr(attr_dict.get("width")) or _tiny_dimension_attr(
            attr_dict.get("height")
        ):
            return
        src = (attr_dict.get("src") or "").strip()
        if not src:
            return
        low = src.lower()
        ref = ""
        if low.startswith("cid:"):
            cid = src[4:].strip().strip("<>").strip().lower()
            if cid:
                ref = f"cid:{cid}"
        elif (
            low.startswith("data:image/")
            and not low.startswith("data:image/svg")
            and ";base64," in low[:64]
            and len(src) <= email_pdf_images.MAX_DATA_URI_CHARS
        ):
            ref = src
        if not ref:
            return
        self._flush_buf()
        alt = _normalise_inline(attr_dict.get("alt") or "")[:120]
        self._image_count += 1
        self.blocks.append(_RenderBlock(kind="image", text=alt, image_ref=ref))

    def _implicitly_close_open_head(self, low: str) -> None:
        """Close an unclosed top-level ``<head>`` on body start tags (HTML5 § 13.2.6.4.4)."""
        if (
            low not in _HEAD_METADATA_TAGS
            and not self._overflow_suppressed
            and not self._overflow_tag_counts
            and self._tag_stack
            and self._tag_stack[-1][0] == "head"
            and all(entry[0] == "html" for entry in self._tag_stack[:-1])
        ):
            self._unwind_to(len(self._tag_stack) - 1)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Honor HTML5 self-closing rules so ``<div style="display:none"/>`` stays closed-off."""
        low = tag.lower()
        self._implicitly_close_open_head(low)
        if low in _FOREIGN_SELF_CLOSING_TAGS:
            # Foreign elements (<svg/>, <math/>) truly self-close in HTML5 with zero body.
            return
        self.handle_starttag(tag, attrs)
        if low in _CDATA_STARTEND_TAGS:
            self.set_cdata_mode(low)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        self._implicitly_close_open_head(low)
        hidden = _is_hidden_attrs(attrs)
        if low in _VOID_TAGS:
            if low == "hr" and not self._is_suppressed():
                self._implicitly_close_open_p()
            if hidden or self._is_suppressed():
                return
            if low == "img":
                self._handle_img(attrs)
            elif low == "br":
                self._flush_buf()
            elif low == "hr":
                self._flush_buf()
                self._emit_block("rule")
            return

        is_skip = low in _SKIP_TAGS
        if len(self._tag_stack) >= _MAX_TAG_STACK_DEPTH:
            if hidden or is_skip:
                # Fail closed once a hidden/skip element appears past the stack bound
                # so no stray end tag can ever leak hidden content from deep nesting.
                self._overflow_suppressed = True
            else:
                self._overflow_tag_counts[low] = self._overflow_tag_counts.get(low, 0) + 1
                if not self._is_suppressed() and low in (_BLOCK_TAGS | _HEADING_TAGS | {"li"}):
                    self._flush_buf()
            return

        # Close an open visible <p> BEFORE pushing a block start tag (even when
        # that start tag is hidden, e.g. ``<p><div style="display:none"></p>``).
        if not self._is_suppressed() and low in _P_CLOSING_TAGS:
            self._implicitly_close_open_p()

        active = not (hidden or is_skip or self._is_suppressed())
        if active and low in ("td", "th", "tr", "li"):
            self._implicitly_close_table_sibling(low)

        self._tag_stack.append((low, hidden, is_skip, active))
        if hidden:
            self._hidden_depth += 1
        if is_skip:
            self._skip_depth += 1
        if not active:
            return

        if low == "table":
            if self._cell_has_nested_table:
                self._cell_has_nested_table[-1] = True
            self._flush_buf()
            if self._table_stack:
                parent = self._table_stack[-1]
                if parent.rows:
                    self._emit_table_rows(parent.rows)
                    parent.rows.clear()
                parent.has_nested_table = True
            self._table_stack.append(_TableState())
            return
        if low == "tr":
            self._flush_buf()
            self._row_stack.append(_RowState())
            return
        if low in ("td", "th"):
            self._flush_buf()
            self._cell_stack.append(([], low == "th"))
            self._cell_has_nested_table.append(False)
            return
        if low in _HEADING_TAGS:
            self._flush_buf()
            self._heading_depth += 1
            return
        if low == "li":
            self._flush_buf()
            self._in_list_item = True
            return
        if low in _BLOCK_TAGS:
            self._flush_buf()

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in _VOID_TAGS:
            return
        self._pop_matching_tag(low)

    def handle_data(self, data: str) -> None:
        if self._is_suppressed():
            return
        self._buf.append(data)

    def finish(self) -> tuple[list[_RenderBlock], bool]:
        self._flush_buf()
        while self._cell_stack:
            self._close_structural_tag("td")
        while self._row_stack:
            self._close_structural_tag("tr")
        while self._table_stack:
            self._close_structural_tag("table")
        return self.blocks, self._truncated


def _block_plain_text(block: _RenderBlock) -> str:
    if block.kind == "table":
        return "\n".join(" | ".join(row) for row in block.rows if row)
    if block.kind == "image":
        return ""
    return block.text


def _html_to_blocks(raw_html: str) -> tuple[list[_RenderBlock], bool]:
    clipped = raw_html[:_MAX_HTML_INPUT_CHARS]
    extractor = _SafeEmailHtmlExtractor()
    extractor.feed(clipped)
    extractor.close()
    blocks, truncated = extractor.finish()
    return blocks, truncated or len(raw_html) > _MAX_HTML_INPUT_CHARS


def _plain_to_blocks(raw_text: str) -> tuple[list[_RenderBlock], bool]:
    truncated = len(raw_text) > _MAX_TEXT_INPUT_CHARS
    clipped = raw_text[:_MAX_TEXT_INPUT_CHARS]
    blocks: list[_RenderBlock] = []
    total = 0
    for raw_line in clipped.splitlines():
        line = _normalise_inline(html.unescape(raw_line))
        if not line:
            continue
        if set(line) <= {"-", "_", "=", "*"} and len(line) >= 5:
            if blocks and blocks[-1].kind != "rule":
                blocks.append(_RenderBlock(kind="rule"))
            continue
        remaining = _MAX_EXTRACTED_CHARS - total
        if remaining <= 0:
            truncated = True
            break
        if len(line) > remaining:
            line = line[:remaining].rstrip()
            truncated = True
        total += len(line)
        blocks.append(_RenderBlock(kind="paragraph", text=line))
    return blocks, truncated


def extract_readable_body_text(
    *,
    body_html: str | None,
    body_text: str | None,
    max_chars: int = _MAX_EXTRACTED_CHARS,
) -> str:
    """Return clean plain text from an email's HTML or plain-text body (never raw HTML)."""
    blocks: list[_RenderBlock] = []
    if body_html:
        blocks, _ = _html_to_blocks(body_html)
    text_from_html = "\n".join(text for b in blocks if (text := _block_plain_text(b)))
    if len(text_from_html) >= 20:
        return text_from_html[:max_chars].strip()
    if body_text:
        plain_blocks, _ = _plain_to_blocks(body_text)
        text_from_plain = "\n".join(text for b in plain_blocks if (text := _block_plain_text(b)))
        if text_from_plain:
            return text_from_plain[:max_chars].strip()
    return text_from_html[:max_chars].strip()
