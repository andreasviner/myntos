"""Low-level pure-Python PDF page builder, masthead renderer, and xref file assembler."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from myntos.domain.faktura.logo import LogoLayout

from .metrics import (
    _CAP_HEIGHT,
    _COMPACT_FOOTER_BASE,
    _COMPACT_FOOTER_LEADING,
    _COMPACT_FOOTER_SIZE,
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
    BOLD,
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    REGULAR,
    _number,
    _pdf_string,
    _Rgb,
    _rgb_bytes,
    text_width,
    wrap,
)

if TYPE_CHECKING:
    from myntos.domain.faktura.logo import LogoImage


@dataclass
class _Page:
    """One page's content stream, built as a list of operators."""

    operators: list[bytes] = field(default_factory=list)

    def text(
        self,
        x: float,
        y: float,
        value: str,
        *,
        size: float = 9,
        bold: bool = False,
        grey: float = 0.0,
        rgb: _Rgb | None = None,
    ) -> None:
        if not value:
            return
        body = b"BT /%s %s Tf 1 0 0 1 %s %s Tm %s Tj ET" % (
            (BOLD if bold else REGULAR).encode("ascii"),
            _number(size),
            _number(x),
            _number(y),
            _pdf_string(value),
        )
        if rgb is not None:
            self.operators.append(b"q %s rg %s Q" % (_rgb_bytes(rgb), body))
        elif grey > 0.0:
            self.operators.append(b"q %s g %s Q" % (_number(grey), body))
        else:
            self.operators.append(body)

    def right(
        self,
        x: float,
        y: float,
        value: str,
        *,
        size: float = 9,
        bold: bool = False,
        grey: float = 0.0,
        rgb: _Rgb | None = None,
        serif: bool = False,
    ) -> None:
        """Draw ``value`` ending at ``x`` so numeric columns align cleanly."""
        self.text(
            x - text_width(value, size, bold=bold, serif=serif),
            y,
            value,
            size=size,
            bold=bold,
            grey=grey,
            rgb=rgb,
        )

    def line(
        self,
        x1: float,
        y: float,
        x2: float,
        *,
        width: float = 0.5,
        grey: float = 0.75,
        rgb: _Rgb | None = None,
    ) -> None:
        stroke = b"%s RG" % _rgb_bytes(rgb) if rgb is not None else b"%s G" % _number(grey)
        self.operators.append(
            b"q %s %s w %s %s m %s %s l S Q"
            % (stroke, _number(width), _number(x1), _number(y), _number(x2), _number(y))
        )

    def vline(
        self,
        x: float,
        y1: float,
        y2: float,
        *,
        width: float = 0.5,
        grey: float = 0.75,
        rgb: _Rgb | None = None,
    ) -> None:
        stroke = b"%s RG" % _rgb_bytes(rgb) if rgb is not None else b"%s G" % _number(grey)
        self.operators.append(
            b"q %s %s w %s %s m %s %s l S Q"
            % (stroke, _number(width), _number(x), _number(y1), _number(x), _number(y2))
        )

    def rect(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        *,
        fill_rgb: _Rgb | None = None,
        stroke_rgb: _Rgb | None = None,
        line_width: float = 0.5,
    ) -> None:
        """Draw a filled and/or stroked rectangle with lower-left corner ``(x, y)``."""
        if fill_rgb is None and stroke_rgb is None:
            return
        parts: list[bytes] = [b"q"]
        if fill_rgb is not None:
            parts.append(b"%s rg" % _rgb_bytes(fill_rgb))
        if stroke_rgb is not None:
            parts.append(b"%s RG %s w" % (_rgb_bytes(stroke_rgb), _number(line_width)))
        paint = (
            b"B"
            if (fill_rgb is not None and stroke_rgb is not None)
            else (b"f" if fill_rgb is not None else b"S")
        )
        parts.append(
            b"%s %s %s %s re %s Q"
            % (_number(x), _number(y), _number(width), _number(height), paint)
        )
        self.operators.append(b" ".join(parts))

    def image(self, x: float, y: float, width: float, height: float, *, name: str = "Im1") -> None:
        """Draw an XObject image with lower-left corner at ``(x, y)``."""
        self.operators.append(
            b"q %s 0 0 %s %s %s cm /%s Do Q"
            % (_number(width), _number(height), _number(x), _number(y), name.encode("ascii"))
        )

    def test_banner(self, label: str) -> None:
        """Draw a full-width top ochre warning strip marking a test-company PDF."""
        bar_h = 20.0
        bar_y = PAGE_HEIGHT - bar_h
        self.rect(0, bar_y, PAGE_WIDTH, bar_h, fill_rgb=(0.984, 0.949, 0.859))
        self.line(0, bar_y, PAGE_WIDTH, width=0.75, rgb=(0.82, 0.64, 0.24))
        w = text_width(label, 8.0, bold=True)
        x = max(MARGIN, (PAGE_WIDTH - w) / 2.0)
        self.text(x, bar_y + 6.5, label, size=8.0, bold=True, rgb=(0.48, 0.33, 0.02))

    def diagonal_watermark(
        self,
        label: str,
        *,
        size: float = 38.0,
        rgb: _Rgb = (0.92, 0.88, 0.80),
    ) -> None:
        """Prepend a light 45-degree diagonal watermark centered behind page content."""
        # 45-degree rotation matrix (cos 45 = sin 45 ~= 0.7071). Center the
        # rotated text bounding box (w x 0.72*size) at the optical page center
        # (slightly above geometric midpoint so it clears the bottom totals block
        # and is immediately visible in scrolled preview dialogs).
        w = text_width(label, size, bold=True)
        h = size * 0.72
        cos45 = 0.7071
        x = (PAGE_WIDTH / 2.0) - (cos45 * w / 2.0) + (cos45 * h / 2.0)
        y = (PAGE_HEIGHT * 0.54) - (cos45 * w / 2.0) - (cos45 * h / 2.0)
        op = b"q %s %s %s rg BT /%s %s Tf 0.7071 0.7071 -0.7071 0.7071 %s %s Tm %s Tj ET Q" % (
            _number(rgb[0]),
            _number(rgb[1]),
            _number(rgb[2]),
            BOLD.encode("ascii"),
            _number(size),
            _number(x),
            _number(y),
            _pdf_string(label),
        )
        self.operators.insert(0, op)

    def render(self) -> bytes:
        return b"\n".join(self.operators)


def _pdf_logo(logo: LogoImage | None) -> LogoImage | None:
    """Drop a logo when layout is ``none`` so no unused image XObject is embedded."""
    if logo is None or logo.layout is LogoLayout.NONE:
        return None
    return logo


def _logo_box(
    logo: LogoImage,
    *,
    max_width: float = _LOGO_MAX_WIDTH,
    max_height: float = _LOGO_MAX_HEIGHT,
) -> tuple[float, float]:
    """Scale logo pixel dimensions to fit inside ``max_width x max_height`` pt."""
    scale = min(max_width / logo.width_px, max_height / logo.height_px, 1.0)
    return logo.width_px * scale, logo.height_px * scale


def right_column_left(
    *,
    title: str,
    title_size: float,
    label_right: float,
    labels: Iterable[str],
    serif: bool = False,
) -> float:
    """Where a header's right-hand column starts: its bold title and its 8.5 pt labels.

    The masthead keeps the seller's name left of this. Both stand on the top
    lines of the page, beside the logo, so either can be what the name meets.
    """
    title_left = PAGE_WIDTH - MARGIN - text_width(title, title_size, bold=True, serif=serif)
    widest_label = max((text_width(label, 8.5, serif=serif) for label in labels), default=0.0)
    return min(title_left, label_right - widest_label)


def masthead(
    page: _Page,
    name: str,
    *,
    logo: LogoImage | None,
    size: float,
    clear_of: float,
    serif: bool = False,
    ink_rgb: _Rgb | None = None,
    rule_rgb: _Rgb | None = None,
) -> float:
    """Draw the seller's name and optional logo using ``logo.layout``. Returns the address's y.

    Without a logo (or with ``LogoLayout.NONE``) the name is the
    letterhead: ``size`` points on the top line, as it always was. Otherwise:

    - ``side_by_side``: logo, thin vertical rule, and smaller 12 pt bold name
      centred beside it, wrapped before ``clear_of``.
    - ``stacked``: logo on top and full-size ``size`` pt bold name underneath,
      wrapped before ``clear_of``.
    - ``compact_name``: only the larger logo stands at the top-left (ideal for
      wordmark logos that already include the company name), while the full
      legal name is printed in a quiet footer at the bottom of the page.

    Every variant prints the full legal seller name (never truncated), because
    bokføringsforskriften § 5-1-1 nr. 2 requires it.
    """
    top = PAGE_HEIGHT - MARGIN
    active_logo = _pdf_logo(logo)
    if active_logo is None:
        page.text(MARGIN, top - 4, name, size=size, bold=True, rgb=ink_rgb)
        return top - 22

    if active_logo.layout is LogoLayout.STACKED:
        draw_w, draw_h = _logo_box(active_logo)
        page.image(MARGIN, top - draw_h, draw_w, draw_h)
        limit = max(120.0, clear_of - _MASTHEAD_CLEARANCE - MARGIN)
        lines = wrap(name, size, limit, bold=True, serif=serif) or [name]
        # Give ~9 pt of air below the logo box before the capital letters start.
        baseline = top - draw_h - 20
        leading = size + 3
        for line in lines:
            page.text(MARGIN, baseline, line, size=size, bold=True, rgb=ink_rgb)
            baseline -= leading
        return baseline

    if active_logo.layout is LogoLayout.COMPACT_NAME:
        max_w = min(
            _LOGO_COMPACT_MAX_WIDTH,
            max(_LOGO_MAX_WIDTH, clear_of - _MASTHEAD_CLEARANCE - MARGIN),
        )
        draw_w, draw_h = _logo_box(
            active_logo, max_width=max_w, max_height=_LOGO_COMPACT_MAX_HEIGHT
        )
        page.image(MARGIN, top - draw_h, draw_w, draw_h)
        footer_lines = wrap(name, _COMPACT_FOOTER_SIZE, PAGE_WIDTH - 2 * MARGIN, serif=serif) or [
            name
        ]
        footer_top = _COMPACT_FOOTER_BASE + (len(footer_lines) - 1) * _COMPACT_FOOTER_LEADING
        page.line(MARGIN, footer_top + 10, PAGE_WIDTH - MARGIN, width=0.4, grey=0.82, rgb=rule_rgb)
        footer_y = footer_top
        for line in footer_lines:
            page.text(MARGIN, footer_y, line, size=_COMPACT_FOOTER_SIZE, grey=0.35)
            footer_y -= _COMPACT_FOOTER_LEADING
        return top - draw_h - 16

    draw_w, draw_h = _logo_box(active_logo)
    rule_x = MARGIN + draw_w + _MASTHEAD_GAP
    name_x = rule_x + _MASTHEAD_RULE_WIDTH + _MASTHEAD_GAP
    limit = max(60.0, clear_of - _MASTHEAD_CLEARANCE - name_x)
    lines = wrap(name, _MASTHEAD_NAME_SIZE, limit, bold=True, serif=serif) or [name]
    cap = _CAP_HEIGHT * _MASTHEAD_NAME_SIZE
    name_h = cap + (len(lines) - 1) * _MASTHEAD_LEADING
    # A short wide logo and a two-line name: the row is as tall as the taller
    # of the two, and the other is centred on it.
    row_h = max(draw_h, name_h)

    page.image(MARGIN, top - (row_h + draw_h) / 2, draw_w, draw_h)
    page.vline(
        rule_x + _MASTHEAD_RULE_WIDTH / 2,
        top,
        top - row_h,
        width=_MASTHEAD_RULE_WIDTH,
        grey=_MASTHEAD_RULE_GREY,
        rgb=rule_rgb,
    )
    baseline = top - (row_h - name_h) / 2 - cap
    for line in lines:
        page.text(name_x, baseline, line, size=_MASTHEAD_NAME_SIZE, bold=True, rgb=ink_rgb)
        baseline -= _MASTHEAD_LEADING
    return top - row_h - 18


def _build_pdf(
    pages: list[_Page],
    *,
    logo: LogoImage | None = None,
    serif: bool = False,
    extra_images: Iterable[tuple[str, bytes, int, int]] = (),
) -> bytes:
    """Assemble pages (and optional JPEG Image XObjects) into a PDF file.

    Object numbering is fixed: 1 catalog, 2 page tree, 3 and 4 the two fonts,
    followed by any Image XObjects (optional ``logo`` as ``Im1`` plus any
    ``extra_images`` tuples ``(name, jpeg_bytes, width_px, height_px)``), then a
    (page, contents) pair per page. Fixing it keeps xref construction a single
    pass.
    """
    logo = _pdf_logo(logo)
    objects: dict[int, bytes] = {}

    regular_font = b"/Times-Roman" if serif else b"/Helvetica"
    bold_font = b"/Times-Bold" if serif else b"/Helvetica-Bold"

    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[3] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont %s /Encoding /WinAnsiEncoding >>" % regular_font
    )
    objects[4] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont %s /Encoding /WinAnsiEncoding >>" % bold_font
    )

    image_entries: list[tuple[str, bytes, int, int]] = []
    if logo is not None:
        image_entries.append(("Im1", logo.jpeg_bytes, logo.width_px, logo.height_px))
    image_entries.extend(extra_images)

    next_id = 5
    xobject_refs: list[bytes] = []
    for img_name, jpeg_bytes, width_px, height_px in image_entries:
        obj_id = next_id
        next_id += 1
        objects[obj_id] = (
            b"<< /Type /XObject /Subtype /Image /Width %d /Height %d "
            b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
            b"/Length %d >>\nstream\n%s\nendstream"
            % (width_px, height_px, len(jpeg_bytes), jpeg_bytes)
        )
        xobject_refs.append(b"/%s %d 0 R" % (img_name.encode("ascii"), obj_id))
    xobject_clause = b" /XObject << %s >>" % b" ".join(xobject_refs) if xobject_refs else b""

    first_page_id = next_id
    page_ids = [first_page_id + index * 2 for index in range(len(pages))]
    kids = b" ".join(b"%d 0 R" % page_id for page_id in page_ids)
    objects[2] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(pages))

    for index, page in enumerate(pages):
        page_id = page_ids[index]
        contents_id = page_id + 1
        objects[page_id] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
            b"/Resources << /Font << /%s 3 0 R /%s 4 0 R >>%s >> /Contents %d 0 R >>"
            % (
                PAGE_WIDTH,
                PAGE_HEIGHT,
                REGULAR.encode("ascii"),
                BOLD.encode("ascii"),
                xobject_clause,
                contents_id,
            )
        )
        stream = page.render()
        objects[contents_id] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)

    out = bytearray(b"%PDF-1.4\n")
    # A binary comment marks the file as containing binary data, so a transport
    # that guesses at text does not mangle it.
    out += b"%\xe2\xe3\xcf\xd3\n"
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, objects[number])

    xref_offset = len(out)
    count = len(objects) + 1
    out += b"xref\n0 %d\n" % count
    out += b"0000000000 65535 f \n"
    for number in sorted(objects):
        out += b"%010d 00000 n \n" % offsets[number]
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (count, xref_offset)
    return bytes(out)
