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

import re
from collections.abc import Sequence
from datetime import datetime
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
from myntos.domain.mottak.email_pdf_html import (
    _block_plain_text,
    _html_to_blocks,
    _plain_to_blocks,
    _RenderBlock,
    _SafeEmailHtmlExtractor,
    extract_readable_body_text,
)

__all__ = [
    "_SafeEmailHtmlExtractor",
    "extract_readable_body_text",
    "filename_for_email_body",
    "render_email_body_pdf",
]

_OSLO = ZoneInfo("Europe/Oslo")

_MAX_PDF_PAGES = 20
_MAX_INLINE_IMAGE_WIDTH_PT = 210.0
_MAX_INLINE_IMAGE_HEIGHT_PT = 170.0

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
