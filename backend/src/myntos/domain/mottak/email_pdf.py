"""Render attachment-less inbound email receipts (HTML/plain text) to A4 PDF.

Security and compliance design:
- Pure Python only, built on the same dependency-free WinAnsi PDF canvas as
  :mod:`myntos.domain.faktura.pdf` and :mod:`myntos.domain.peppol.incoming_pdf`.
- Never executes scripts, evaluates CSS, or fetches remote images/URLs (zero
  XSS, zero SSRF, zero native browser/HTML engine dependencies). Safe inline
  ``cid:`` and ``data:image/`` payloads (e.g. receipt QR codes) are decoded and
  re-encoded as baseline RGB JPEGs inside an isolated child process (SEC-28).
- Preserves structured multi-column HTML tables (VAT breakdowns, order summaries,
  itemised lines) with aligned columns and wrapped cells rather than flattening
  them into pipe-separated prose.
- Stamps full provenance metadata (``Fra``, ``Til``, ``Sendt`` from the original
  RFC 5322 ``Date:`` header, ``Mottatt``, ``Emne``, SPF/DKIM/DMARC status,
  technical envelope/Reply-To mismatches, and the full untruncated 64-character
  SHA-256 digest of the archived raw ``.eml``) so the archived PDF preserves a
  verifiable audit trail (bokføringsloven § 4 og § 13, bokføringsforskriften
  §§ 7-1 og 7-2) and exposes a crisp text layer for ``pypdf``, deterministic
  bank hints, and KI.
"""

from __future__ import annotations

import html
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from myntos.core.brand import brand_name
from myntos.domain.faktura.pdf import (
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    _build_pdf,
    _Page,
    text_width,
    truncate,
    wrap,
)
from myntos.domain.mottak import email_pdf_images

_OSLO = ZoneInfo("Europe/Oslo")

_MAX_HTML_INPUT_CHARS = 512_000
_MAX_TEXT_INPUT_CHARS = 100_000
_MAX_EXTRACTED_CHARS = 40_000
_MAX_PDF_PAGES = 20
_MAX_TABLE_COLS = 6
_MAX_INLINE_IMAGE_WIDTH_PT = 210.0
_MAX_INLINE_IMAGE_HEIGHT_PT = 170.0
_MIN_IMG_ATTR_PX = 16

_SKIP_TAGS = frozenset({"script", "style", "head", "title", "noscript", "template", "svg"})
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

_HIDDEN_STYLE_RE = re.compile(
    r"(?i)(?:^|;)\s*(?:"
    r"display\s*:\s*none"
    r"|visibility\s*:\s*hidden"
    r"|opacity\s*:\s*0(?:\.0+)?(?:\s|;|$)"
    r"|font-size\s*:\s*0(?:px|pt|em|rem|%)?(?:\s|;|$)"
    r"|max-height\s*:\s*0(?:px|pt|em|rem|%)?(?:\s|;|$)"
    r"|mso-hide\s*:\s*all"
    r")"
)
_WS_RUN = re.compile(r"[ \t\r\n\u00a0]+")
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff\u00ad\u034f]")
_FWD_PREFIX_RE = re.compile(r"^(?:(?:fwd?|re|sv|vs)\s*:\s*)+", re.IGNORECASE)
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9æøåÆØÅ._ -]+")
_NUMERIC_CELL_RE = re.compile(
    r"^(?:(?:kr|nok|eur|usd|gbp|sek|dkk|[€$£])\s*)?"
    r"[-+]?\d[\d\s.,]*(?:%|stk|kr|nok|eur|usd|gbp|sek|dkk|[€$£])?$",
    re.IGNORECASE,
)
_TOTAL_ROW_RE = re.compile(
    r"(?i)\b(?:total|totalt|sum|å betale|amount due|amount paid|grand total|beløp å betale)\b"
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


def _is_hidden_attrs(attrs: list[tuple[str, str | None]]) -> bool:
    for key, val in attrs:
        low_key = key.lower()
        if low_key == "hidden":
            return True
        if low_key == "aria-hidden" and (val or "").strip().lower() == "true":
            return True
        if low_key == "style" and val and _HIDDEN_STYLE_RE.search(val):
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
_MAX_HIDDEN_STACK_DEPTH = 128


class _SafeEmailHtmlExtractor(HTMLParser):
    """Extract structured blocks (text, aligned tables, safe inline images) from email HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[_RenderBlock] = []
        self._buf: list[str] = []
        self._skip_depth = 0
        self._hidden_stack: list[bool] = []
        self._hidden_depth = 0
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
        return self._skip_depth > 0 or self._hidden_depth > 0 or self._truncated

    def _push_hidden(self, hidden: bool) -> None:
        if len(self._hidden_stack) < _MAX_HIDDEN_STACK_DEPTH:
            self._hidden_stack.append(hidden)
            if hidden:
                self._hidden_depth += 1

    def _pop_hidden(self) -> None:
        if self._hidden_stack and self._hidden_stack.pop():
            self._hidden_depth = max(0, self._hidden_depth - 1)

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

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        hidden = _is_hidden_attrs(attrs)
        if low in _VOID_TAGS:
            # Void tags never receive a matching end tag: never push them onto
            # _hidden_stack (otherwise a hidden tracking pixel `<img style="display:none">`
            # would permanently suppress the rest of the receipt).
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

        self._push_hidden(hidden)
        if low in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._is_suppressed():
            return

        if low == "table":
            if self._cell_has_nested_table:
                self._cell_has_nested_table[-1] = True
            self._flush_buf()
            if self._table_stack:
                parent = self._table_stack[-1]
                if parent.rows:
                    # Flush earlier rows in chronological order before descending.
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
        if low in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            self._pop_hidden()
            return

        was_suppressed = self._is_suppressed()
        self._pop_hidden()
        if was_suppressed:
            return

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

    def handle_data(self, data: str) -> None:
        if self._is_suppressed():
            return
        self._buf.append(data)

    def finish(self) -> tuple[list[_RenderBlock], bool]:
        self._flush_buf()
        while self._row_stack:
            row = self._row_stack.pop()
            cells = [c for c in row.cells if c]
            if cells:
                if self._table_stack and not self._table_stack[-1].has_nested_table:
                    self._table_stack[-1].rows.append((cells, row.is_header))
                else:
                    self._emit_block("paragraph", "  |  ".join(cells))
        while self._table_stack:
            table = self._table_stack.pop()
            if table.rows:
                self._emit_table_rows(table.rows)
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


def filename_for_email_body(subject: str) -> str:
    """Build a safe, readable PDF filename for an email-body receipt."""
    cleaned_subj = _FWD_PREFIX_RE.sub("", subject or "").strip()
    slug = _SAFE_SLUG_RE.sub("-", cleaned_subj)
    slug = re.sub(r"[\s-]+", "-", slug).strip(" .-_")[:64]
    if slug:
        return f"epost-{slug}.pdf"
    return "epost-kvittering.pdf"


def _fmt_timestamp(value: datetime) -> str:
    return value.astimezone(_OSLO).strftime("%d.%m.%Y %H:%M")


def _fmt_auth_token(value: str | None) -> str:
    if not value:
        return "ikke sjekket"
    return value.strip().lower()


def _column_layout(
    rows: tuple[tuple[str, ...], ...], *, header_rows: int, total_width: float
) -> tuple[list[float], list[bool]]:
    """Compute balanced column widths and right-alignment flags for a PDF table."""
    num_cols = max(len(row) for row in rows)
    cell_font = 8.5
    pad = 10.0

    right_align: list[bool] = []
    desired: list[float] = []
    for col in range(num_cols):
        col_cells = [row[col] for row in rows if col < len(row)]
        data_cells = [row[col] for row in rows[header_rows:] if col < len(row)] or col_cells
        numeric_hits = sum(1 for cell in data_cells if _NUMERIC_CELL_RE.match(cell.strip()))
        is_right = col > 0 and bool(data_cells) and numeric_hits >= max(1, len(data_cells) // 2)
        right_align.append(is_right)
        max_w = max((text_width(c, cell_font, bold=True) for c in col_cells), default=36.0)
        # Keep numeric columns compact while allowing descriptive columns to expand.
        cap = 135.0 if is_right else max(160.0, total_width * 0.65)
        desired.append(max(44.0, min(max_w + pad, cap)))

    sum_desired = sum(desired)
    if sum_desired <= total_width:
        # Give remaining horizontal space to the widest non-numeric column (or col 0).
        slack = total_width - sum_desired
        text_cols = [i for i, r in enumerate(right_align) if not r]
        target = max(text_cols, key=lambda i: desired[i]) if text_cols else 0
        desired[target] += slack
    else:
        scale = total_width / sum_desired
        desired = [max(36.0, w * scale) for w in desired]
        excess = sum(desired) - total_width
        if excess > 0:
            widest = max(range(num_cols), key=lambda i: desired[i])
            desired[widest] = max(36.0, desired[widest] - excess)
    return desired, right_align


def _collect_referenced_images(
    blocks: list[_RenderBlock],
    inline_images: Sequence[tuple[str, bytes]],
) -> dict[str, email_pdf_images.EmbeddedPdfImage]:
    cid_lookup = {cid.strip().lower(): raw for cid, raw in inline_images if cid and raw}
    raw_refs: dict[str, bytes] = {}
    for block in blocks:
        if block.kind != "image" or not block.image_ref or block.image_ref in raw_refs:
            continue
        if len(raw_refs) >= email_pdf_images.MAX_INLINE_PDF_IMAGES:
            break
        if block.image_ref.startswith("cid:"):
            cid = block.image_ref[4:]
            payload = cid_lookup.get(cid)
            if payload is not None:
                raw_refs[block.image_ref] = payload
        elif block.image_ref.lower().startswith("data:image/"):
            payload = email_pdf_images.decode_data_image_uri(block.image_ref)
            if payload is not None:
                raw_refs[block.image_ref] = payload
    if not raw_refs:
        return {}
    return email_pdf_images.normalize_inline_images(raw_refs)


def _scaled_image_box(img: email_pdf_images.EmbeddedPdfImage) -> tuple[float, float]:
    # Default ~0.6 pt per pixel keeps crisp 200x200 QR codes scannable (~120x120 pt)
    # without blowing up small icons or overflowing the A4 body column.
    base_w = img.width_px * 0.6
    base_h = img.height_px * 0.6
    scale = min(
        _MAX_INLINE_IMAGE_WIDTH_PT / max(base_w, 1.0),
        _MAX_INLINE_IMAGE_HEIGHT_PT / max(base_h, 1.0),
        1.0,
    )
    return base_w * scale, base_h * scale


def render_email_body_pdf(
    *,
    sender_email: str,
    sender_name: str | None,
    envelope_from: str,
    reply_to: str | None,
    recipient_address: str,
    subject: str,
    sent_at: datetime | None,
    received_at: datetime,
    spf_result: str | None,
    dkim_result: str | None,
    dmarc_result: str | None,
    raw_sha256: str,
    body_text: str | None,
    body_html: str | None,
    inline_images: Sequence[tuple[str, bytes]] = (),
) -> bytes:
    """Render an attachment-less email's headers, tables, inline images, and body to A4 PDF."""
    blocks: list[_RenderBlock] = []
    truncated = False
    if body_html:
        blocks, truncated = _html_to_blocks(body_html)
    html_chars = sum(len(_block_plain_text(b)) for b in blocks)
    if html_chars < 20 and body_text:
        blocks, truncated = _plain_to_blocks(body_text)

    if not blocks:
        blocks = [_RenderBlock(kind="paragraph", text="(E-posten inneholdt ingen lesbar tekst.)")]

    embedded_images = _collect_referenced_images(blocks, inline_images)
    used_xobjects: dict[str, email_pdf_images.EmbeddedPdfImage] = {}

    right_edge = PAGE_WIDTH - MARGIN
    usable_width = right_edge - MARGIN
    sender_label = (
        f"{sender_name.strip()} <{sender_email}>"
        if sender_name and sender_name.strip().lower() != sender_email.lower()
        else sender_email
    )
    received_label = _fmt_timestamp(received_at)
    sent_label = _fmt_timestamp(sent_at) if sent_at is not None else None
    header_date_for_cont = sent_label or received_label
    auth_line = (
        f"SPF: {_fmt_auth_token(spf_result)}  |  "
        f"DKIM: {_fmt_auth_token(dkim_result)}  |  "
        f"DMARC: {_fmt_auth_token(dmarc_result)}"
    )

    pages: list[_Page] = []

    def start_page(page_no: int) -> tuple[_Page, float]:
        page = _Page()
        pages.append(page)
        y = PAGE_HEIGHT - MARGIN
        if page_no == 1:
            page.text(MARGIN, y, "E-postkvittering", size=15, bold=True)
            page.right(right_edge, y + 2, f"Mottatt {received_label}", size=8.5)
            y -= 14
            page.text(
                MARGIN,
                y,
                f"Konvertert fra e-posttekst til PDF ved mottak i {brand_name()}",
                size=8.5,
                grey=0.32,
            )
            y -= 12
            page.line(MARGIN, y, right_edge, width=0.75, grey=0.45)
            y -= 14

            meta_rows: list[tuple[str, str]] = [
                ("Fra:", sender_label),
                ("Til:", recipient_address),
            ]
            if sent_label is not None:
                meta_rows.append(("Sendt:", sent_label))
            meta_rows.extend(
                [
                    ("Mottatt:", received_label),
                    ("Emne:", subject or "(Uten emne)"),
                    ("Kontroll:", auth_line),
                ]
            )
            if envelope_from and envelope_from.lower() != sender_email.lower():
                meta_rows.append(("Teknisk avsender:", envelope_from))
            if reply_to and reply_to.lower() != sender_email.lower():
                meta_rows.append(("Reply-To:", reply_to))

            label_col = 86.0
            value_width = usable_width - label_col
            for label, val in meta_rows:
                wrapped_val = wrap(val, 8.5, value_width)[:2] or ["-"]
                page.text(MARGIN, y, label, size=8.5, bold=True)
                for idx, val_line in enumerate(wrapped_val):
                    page.text(MARGIN + label_col, y, val_line, size=8.5)
                    if idx < len(wrapped_val) - 1:
                        y -= 11
                y -= 12

            y -= 4
            page.line(MARGIN, y, right_edge, width=0.75, grey=0.45)
            return page, y - 16

        page.text(
            MARGIN,
            y,
            truncate(f"E-postkvittering: {subject or sender_email}", 9, usable_width - 96),
            size=9,
            bold=True,
        )
        page.right(right_edge, y, header_date_for_cont, size=8.5)
        y -= 10
        page.line(MARGIN, y, right_edge, width=0.5, grey=0.7)
        return page, y - 14

    page, y = start_page(1)
    bottom_limit = MARGIN + 34
    page_capped = False

    def ensure_space(needed: float) -> bool:
        nonlocal page, y, page_capped
        if y - needed >= bottom_limit:
            return True
        if len(pages) >= _MAX_PDF_PAGES:
            page_capped = True
            return False
        page, y = start_page(len(pages) + 1)
        return True

    def draw_table_row(
        row: tuple[str, ...],
        *,
        col_widths: list[float],
        right_align: list[bool],
        is_header: bool,
        is_total: bool,
    ) -> bool:
        nonlocal y
        font_size = 8.5
        line_step = 11.0
        pad_x = 5.0
        pad_y = 4.0
        bold = is_header or is_total

        if len(row) == 1 and len(col_widths) > 1:
            # Single-column subheader row spanning full width.
            wrapped_span = wrap(row[0], font_size, usable_width - 2 * pad_x) or [""]
            row_h = len(wrapped_span) * line_step + 2 * pad_y
            if not ensure_space(row_h):
                return False
            fill = (0.95, 0.96, 0.97) if is_header else None
            if fill is not None:
                page.rect(MARGIN, y - row_h + 2, usable_width, row_h, fill_rgb=fill)
            baseline = y - pad_y - 6.5
            for line in wrapped_span:
                page.text(MARGIN + pad_x, baseline, line, size=font_size, bold=bold)
                baseline -= line_step
            y -= row_h
            page.line(MARGIN, y + 2, right_edge, width=0.4, grey=0.86)
            return True

        wrapped_cols: list[list[str]] = []
        for idx, width in enumerate(col_widths):
            cell_text = row[idx] if idx < len(row) else ""
            lines = wrap(cell_text, font_size, max(20.0, width - 2 * pad_x)) or [""]
            wrapped_cols.append(lines)
        max_lines = max(len(lines) for lines in wrapped_cols)
        row_h = max_lines * line_step + 2 * pad_y
        if not ensure_space(row_h):
            return False

        fill_rgb = (0.94, 0.96, 0.97) if is_header else ((0.97, 0.98, 0.98) if is_total else None)
        if fill_rgb is not None:
            page.rect(MARGIN, y - row_h + 2, usable_width, row_h, fill_rgb=fill_rgb)

        x = float(MARGIN)
        for idx, width in enumerate(col_widths):
            baseline = y - pad_y - 6.5
            for line in wrapped_cols[idx]:
                if line:
                    if right_align[idx]:
                        page.right(x + width - pad_x, baseline, line, size=font_size, bold=bold)
                    else:
                        page.text(x + pad_x, baseline, line, size=font_size, bold=bold)
                baseline -= line_step
            x += width

        y -= row_h
        page.line(
            MARGIN,
            y + 2,
            right_edge,
            width=0.7 if (is_header or is_total) else 0.4,
            grey=0.68 if (is_header or is_total) else 0.86,
        )
        return True

    for block in blocks:
        if block.kind == "rule":
            if not ensure_space(16):
                break
            y -= 3
            page.line(MARGIN, y, right_edge, width=0.5, grey=0.78)
            y -= 11
            continue

        if block.kind == "image":
            img = embedded_images.get(block.image_ref)
            if img is None:
                continue
            draw_w, draw_h = _scaled_image_box(img)
            if not ensure_space(draw_h + 12):
                break
            box_y = y - draw_h
            page.image(MARGIN, box_y, draw_w, draw_h, name=img.xobject_name)
            page.rect(MARGIN, box_y, draw_w, draw_h, stroke_rgb=(0.86, 0.88, 0.90), line_width=0.5)
            used_xobjects[img.xobject_name] = img
            y = box_y - 10
            continue

        if block.kind == "table" and block.rows:
            col_widths, right_align = _column_layout(
                block.rows, header_rows=block.header_rows, total_width=usable_width
            )
            y -= 3
            page.line(MARGIN, y + 2, right_edge, width=0.5, grey=0.76)
            for r_idx, row in enumerate(block.rows):
                is_hdr = r_idx < block.header_rows
                first_cell = row[0] if row else ""
                is_tot = not is_hdr and bool(_TOTAL_ROW_RE.search(first_cell))
                if not draw_table_row(
                    row,
                    col_widths=col_widths,
                    right_align=right_align,
                    is_header=is_hdr,
                    is_total=is_tot,
                ):
                    break
            if page_capped:
                break
            y -= 6
            continue

        is_heading = block.kind == "heading"
        font_size = 10.5 if is_heading else 9.0
        line_step = 13.5 if is_heading else 11.8
        lines = wrap(block.text, font_size, usable_width)
        if not lines:
            continue
        if is_heading:
            y -= 4
        for line in lines:
            if not ensure_space(line_step):
                break
            page.text(MARGIN, y, line, size=font_size, bold=is_heading)
            y -= line_step
        if page_capped:
            break
        y -= 3.5

    if truncated or page_capped:
        if y < bottom_limit and len(pages) < _MAX_PDF_PAGES:
            page, y = start_page(len(pages) + 1)
        if y >= bottom_limit:
            page.text(
                MARGIN,
                y,
                "[Resten av e-posten ble avkortet på grunn av lengdebegrensning.]",
                size=8,
                bold=True,
            )

    total_pages = len(pages)
    digest_full = raw_sha256.strip().lower() if raw_sha256 else "-"
    for page_no, rendered_page in enumerate(pages, start=1):
        rendered_page.line(MARGIN, MARGIN + 20, right_edge, width=0.4, grey=0.8)
        rendered_page.text(
            MARGIN,
            MARGIN + 10,
            f"Konvertert fra e-posttekst i {brand_name()} (original .eml arkivert for "
            "etterkontroll)",
            size=7.0,
            grey=0.35,
        )
        rendered_page.right(
            right_edge, MARGIN + 10, f"Side {page_no} av {total_pages}", size=7.0, grey=0.35
        )
        rendered_page.text(
            MARGIN,
            MARGIN,
            f"SHA-256 rå e-post (.eml): {digest_full}",
            size=6.5,
            grey=0.4,
        )

    extra_xobjects = [
        (img.xobject_name, img.jpeg_bytes, img.width_px, img.height_px)
        for img in used_xobjects.values()
    ]
    return _build_pdf(pages, extra_images=extra_xobjects)
