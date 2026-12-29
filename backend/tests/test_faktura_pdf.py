"""The hand-written PDF.

Two classes of thing are worth testing on a PDF nobody parses semantically.

**Structural validity.** The cross-reference table is a list of byte offsets, and
a wrong one produces a file that some readers repair silently and others refuse:
a failure mode that would never show up in a browser preview during development
and would show up in an auditor's reader in 2031. So the tests parse the xref
back out and check every offset points at the object it claims.

**Text encoding.** Base-14 fonts with ``/WinAnsiEncoding`` map single bytes;
writing UTF-8 would produce mojibake on exactly æ, ø and å. The tests read the
content stream back and assert on cp1252 bytes.
"""

import re
from datetime import date
from decimal import Decimal
from typing import Any

from myntos.domain.faktura import pdf
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.vat import REVERSE_CHARGE_MARKING
from tests.test_faktura_domain import make_document, make_line

XREF_ENTRY = re.compile(rb"^(\d{10}) (\d{5}) ([nf]) $", re.MULTILINE)


def issued(**overrides: Any) -> SalesDocument:
    document = make_document(**overrides)
    document.status = InvoiceStatus.UTSTEDT
    document.document_number = "1"
    document.issue_date = date(2026, 8, 16)
    return document


def content_streams(raw: bytes) -> bytes:
    """Every content stream concatenated, for text assertions."""
    return b"".join(re.findall(rb"stream\n(.*?)\nendstream", raw, re.DOTALL))


def test_the_output_is_a_pdf() -> None:
    raw = pdf.render(issued())
    assert raw.startswith(b"%PDF-1.4")
    assert raw.rstrip().endswith(b"%%EOF")


def test_every_xref_offset_points_at_the_object_it_claims() -> None:
    """A table that disagrees with the file by one byte is a broken PDF."""
    raw = pdf.render(issued())

    startxref = int(raw.rsplit(b"startxref", maxsplit=1)[1].split(b"%%EOF")[0].strip())
    assert raw[startxref : startxref + 4] == b"xref"

    entries = XREF_ENTRY.findall(raw[startxref:])
    # Entry 0 is the mandatory free head; the rest are objects 1..n in order.
    assert entries[0][2] == b"f"
    for number, (offset, _generation, kind) in enumerate(entries[1:], start=1):
        assert kind == b"n"
        assert raw[int(offset) :].startswith(b"%d 0 obj" % number), f"object {number}"

    # /Size counts the free entry too.
    size = int(re.search(rb"/Size (\d+)", raw).group(1))  # type: ignore[union-attr]
    assert size == len(entries)


def test_stream_lengths_match_the_declared_length() -> None:
    raw = pdf.render(issued())
    for declared, stream in re.findall(
        rb"<< /Length (\d+) >>\nstream\n(.*?)\nendstream", raw, re.DOTALL
    ):
        assert len(stream) == int(declared)


def test_norwegian_letters_are_written_as_winansi_bytes() -> None:
    raw = pdf.render(issued(buyer_name="Grønn Ørn Ærlig AS"))
    streams = content_streams(raw)

    assert "Grønn Ørn Ærlig AS".encode("cp1252") in streams
    # And emphatically not UTF-8, which the font would render as mojibake.
    assert "Grønn".encode() not in streams


def test_characters_outside_cp1252_are_transliterated_not_dropped() -> None:
    """A question mark in the middle of a customer's name is not an acceptable answer.

    ``ł`` is the awkward case: NFKD does not decompose it, so the stroke-letter
    table is what saves it. ``ā`` exercises the decomposition path instead.
    """
    raw = pdf.render(issued(buyer_name="Wesoły Sklep"))
    assert b"Wesoly Sklep" in content_streams(raw)

    raw = pdf.render(issued(buyer_name="Jānis Bērziņš SIA"))
    # ā, ē, ņ fold via NFKD while š (U+0161) is natively valid WinAnsi (0x9A).
    assert "Janis Berzinš SIA".encode("cp1252") in content_streams(raw)


def test_parentheses_in_a_name_cannot_break_out_of_the_string() -> None:
    """An unescaped ``)`` would end the string and corrupt the rest of the page."""
    raw = pdf.render(issued(buyer_name="Hansen (Norge) AS"))
    assert rb"Hansen \(Norge\) AS" in content_streams(raw)


def test_the_seller_orgnr_carries_the_mva_suffix_when_registered() -> None:
    registered = content_streams(pdf.render(issued(vat_registered=True)))
    assert b"Org.nr. 910 000 004 MVA" in registered

    unregistered = content_streams(
        pdf.render(issued(vat_registered=False, lines=[make_line(tax_code="0")]))
    )
    assert b"Org.nr. 910 000 004" in unregistered
    assert b"MVA" not in unregistered.split(b"Org.nr. 910 000 004")[1][:20]


def test_the_foretaksregisteret_marking_is_printed() -> None:
    streams = content_streams(pdf.render(issued(seller_in_foretaksregisteret=True)))
    assert b"Foretaksregisteret" in streams


def test_the_reverse_charge_marking_is_printed_verbatim() -> None:
    """§ 5-1-1 nr. 7 prescribes the wording, so it is not paraphrased."""
    streams = content_streams(pdf.render(issued(reverse_charge=True)))
    assert REVERSE_CHARGE_MARKING.encode("cp1252") in streams


def test_amounts_are_formatted_norwegian() -> None:
    streams = content_streams(pdf.render(issued(lines=[make_line(unit_price="1234567.80")])))
    # Thin-spaced thousands and a decimal comma.
    assert b"1 234 567,80" in streams
    assert b"1 543 209,75" in streams  # gross, at 25 %


def test_negative_amounts_use_a_hyphen_cp1252_can_encode() -> None:
    assert pdf._kroner(Decimal("-42.50")) == "-42,50"
    assert "-42,50".encode("cp1252") == b"-42,50"


def test_the_vat_breakdown_is_printed_group_by_group() -> None:
    """§ 5-1-5: each rate and each category shown and summed for itself."""
    document = issued(
        lines=[
            make_line(1, unit_price="1000.00", tax_code="3"),
            make_line(2, unit_price="200.00", tax_code="33"),
            make_line(3, unit_price="100.00", tax_code="52"),
        ]
    )
    streams = content_streams(pdf.render(document))
    assert "Avgiftspliktig omsetning, 25 %".encode("cp1252") in streams
    assert "Avgiftspliktig omsetning, 12 %".encode("cp1252") in streams
    assert "Utførsel, avgiftsfritt".encode("cp1252") in streams


def test_a_draft_prints_utkast_where_the_number_goes() -> None:
    """Which is what makes a preview possible before anything is numbered."""
    draft = make_document()
    streams = content_streams(pdf.render(draft))
    assert b"utkast" in streams
    assert b"FAKTURA" in streams


def test_a_credit_note_says_so() -> None:
    document = issued()
    document.document_type = DocumentType.KREDITNOTA
    streams = content_streams(pdf.render(document))
    assert b"KREDITNOTA" in streams
    assert "Krediteres".encode("cp1252") in streams


def test_many_lines_spill_onto_further_pages() -> None:
    document = issued(
        lines=[make_line(index, description=f"Linje {index}") for index in range(1, 61)]
    )
    raw = pdf.render(document)

    count = int(re.search(rb"/Count (\d+)", raw).group(1))  # type: ignore[union-attr]
    assert count > 1
    assert len(re.findall(rb"/Type /Page[^s]", raw)) == count
    streams = content_streams(raw)
    # Every line made it, and the page numbering says how many there are. The
    # label and the value are separate Tj operations (the header draws every
    # meta row as a right-aligned pair), so they are asserted separately.
    assert b"Linje 60" in streams
    assert b"(Side)" in streams
    for page_no in range(1, count + 1):
        assert b"(%d av %d)" % (page_no, count) in streams


def test_a_single_page_invoice_says_nothing_about_pages() -> None:
    assert b"Side" not in content_streams(pdf.render(issued()))


def test_long_descriptions_are_truncated_rather_than_overrunning_the_column() -> None:
    document = issued(lines=[make_line(description="A" * 300)])
    streams = content_streams(pdf.render(document))
    assert b"A" * 300 not in streams
    assert "…".encode("cp1252") in streams


def test_a_long_buyer_reference_wraps_onto_further_lines_without_an_ellipsis() -> None:
    """A reference is a routing key; truncating it drops what the buyer needs."""
    reference = "GS-HR00003-02-05, Att: Kari Nordmann"
    lines = pdf.wrap(reference, 8.5, 130)
    assert len(lines) == 2
    assert " ".join(lines) == reference

    streams = content_streams(pdf.render(issued(buyer_reference=reference)))
    assert "…".encode("cp1252") not in streams
    for line in lines:
        assert line.encode("cp1252") in streams


def test_wrap_breaks_oversized_tokens_without_dropping_characters() -> None:
    """Cost-centre codes often have no spaces, so wrapping must still fit the column."""
    hyphenated = "KOSTNADSSTED-4200-PROSJEKT-2026-08-AVD-NORD"
    parts = pdf.wrap(hyphenated, 8.5, 130)
    assert len(parts) == 2
    assert parts[0].endswith("-")
    assert "".join(parts) == hyphenated
    assert all(pdf.text_width(part, 8.5) <= 130 for part in parts)

    unbroken = "A" * 60
    chunks = pdf.wrap(unbroken, 8.5, 130)
    assert len(chunks) > 1
    assert "".join(chunks) == unbroken
    assert all(pdf.text_width(chunk, 8.5) <= 130 for chunk in chunks)


def test_wrapped_header_details_stay_between_dates_and_line_table() -> None:
    """Wrapped details grow downwards, never into the dates above or the table below."""
    document = issued(
        buyer_address_line=None,
        buyer_postal_code=None,
        buyer_city=None,
        buyer_reference="Prosjekt 4200, oppfølging / Åsgårdstrand og Øvre Eiker",
        order_reference="KOSTNADSSTED-4200-PROSJEKT-2026-08-AVD-NORD",
        delivery_place="Bærum kommune, Sandviksveien 184, 1337 Sandvika",
    )
    streams = content_streams(pdf.render(document))
    assert "…".encode("cp1252") not in streams

    placed = [
        (float(x), float(y), text.decode("cp1252"))
        for x, y, text in re.findall(
            rb"1 0 0 1 ([0-9.]+) ([0-9.]+) Tm \(([^)]*)\) Tj",
            streams,
        )
    ]
    by_text = {text: (x, y) for x, y, text in placed}
    forfall_y = by_text["Forfall"][1]
    table_y = by_text["Beskrivelse"][1]
    label_x = by_text["Deres referanse"][0]
    label_end = label_x + pdf.text_width("Deres referanse", 7.5)

    detail_lines = (
        pdf.wrap(document.buyer_reference or "", 8.5, 130)
        + pdf.wrap(document.order_reference or "", 8.5, 130)
        + pdf.wrap(document.delivery_place or "", 8.5, 130)
    )
    assert len(detail_lines) >= 6
    ys: list[float] = []
    for line in detail_lines:
        x, y = by_text[line]
        assert x > label_end
        assert table_y < y < forfall_y
        ys.append(y)
    # Every line sits strictly below the one before it.
    assert ys == sorted(ys, reverse=True)
    assert len(set(ys)) == len(ys)


def test_a_long_note_wraps_onto_further_lines_without_an_ellipsis() -> None:
    """Fritekst can run up to 1000 characters and must wrap without clipping payment details."""
    note = (
        "Takk for oppdraget! Betaling merkes med fakturanummer og prosjekt 48120-Nord. "
        "Ved spørsmål om grunnlaget, ta kontakt på regnskap@nordmann.no før forfallsdato. "
        "Etter forfall påløper forsinkelsesrente etter gjeldende sats fra Finansdepartementet."
    )
    note_lines = pdf.wrap(note, 8.5, pdf.PAGE_WIDTH - 2 * pdf.MARGIN)
    assert len(note_lines) >= 2
    assert " ".join(note_lines) == note

    streams = content_streams(pdf.render(issued(note=note)))
    assert "…".encode("cp1252") not in streams
    for line in note_lines:
        assert line.encode("cp1252") in streams

    # Even near the 1000-character limit, the taller foot lifts cleanly so the
    # payment line stays above the bottom margin rather than falling off the page.
    long_note = " ".join(
        f"Avsnitt {i} om leveransen i Åsgårdstrand og Øvre Eiker." for i in range(1, 18)
    )
    long_lines = pdf.wrap(long_note, 8.5, pdf.PAGE_WIDTH - 2 * pdf.MARGIN)
    assert len(long_lines) >= 7
    long_streams = content_streams(pdf.render(issued(note=long_note)))
    assert "…".encode("cp1252") not in long_streams

    placed = [
        (float(x), float(y), text.decode("cp1252"))
        for x, y, text in re.findall(
            rb"1 0 0 1 ([0-9.]+) ([0-9.]+) Tm \(([^)]*)\) Tj",
            long_streams,
        )
    ]
    by_text = {text: y for _x, y, text in placed}
    payable_y = by_text["Å betale"]
    payment_y = next(y for _x, y, text in placed if text.startswith("Kontonummer "))
    assert payment_y > pdf.MARGIN

    note_ys = [by_text[line] for line in long_lines]
    assert all(payment_y < y < payable_y for y in note_ys)
    assert note_ys == sorted(note_ys, reverse=True)
    assert len(set(note_ys)) == len(note_ys)


def test_a_long_note_paginates_rather_than_colliding_with_invoice_lines() -> None:
    """Pagination must reserve room for every wrapped note line in the foot."""
    long_note = " ".join(f"Merknad {i} om avtalevilkår og levering." for i in range(1, 24))
    document = issued(
        note=long_note,
        lines=[make_line(index, description=f"Linje {index}") for index in range(1, 31)],
    )
    raw = pdf.render(document)
    page_streams = re.findall(rb"stream\n(.*?)\nendstream", raw, re.DOTALL)
    assert len(page_streams) >= 2

    last_placed = [
        (float(x), float(y), text.decode("cp1252"))
        for x, y, text in re.findall(
            rb"1 0 0 1 ([0-9.]+) ([0-9.]+) Tm \(([^)]*)\) Tj",
            page_streams[-1],
        )
    ]
    grunnlag_y = next(y for _x, y, text in last_placed if text == "Grunnlag")
    payment_y = next(y for _x, y, text in last_placed if text.startswith("Kontonummer "))
    line_ys = [y for _x, y, text in last_placed if text.startswith("Linje ")]
    assert payment_y > pdf.MARGIN
    assert all(y > grunnlag_y for y in line_ys)


def test_rendering_is_deterministic() -> None:
    """The archived copy and a later download have to be the same bytes."""
    document = issued()
    assert pdf.render(document) == pdf.render(document)


def test_filename_names_the_document_type_and_number() -> None:
    assert pdf.filename_for(issued()) == "faktura-1.pdf"
    credit = issued()
    credit.document_type = DocumentType.KREDITNOTA
    assert pdf.filename_for(credit) == "kreditnota-1.pdf"


def test_english_invoice_and_credit_note_keep_norwegian_legal_markings() -> None:
    """language='en' translates labels while keeping Norwegian § 5-1 legal disclosures."""
    doc = issued(
        language="en",
        seller_in_foretaksregisteret=True,
        reverse_charge=True,
        lines=[make_line(unit_price="1000.00", discount_rate="0.10")],
    )
    raw = pdf.render(doc)
    streams = content_streams(raw)

    assert b"(INVOICE)" in streams
    assert b"(Invoice no.)" in streams
    assert b"(Issue date)" in streams
    assert b"(Due date)" in streams
    assert b"(Description)" in streams
    assert b"(Qty)" in streams
    assert b"(Unit price)" in streams
    assert b"(Discount 10 %)" in streams
    assert b"(Total due)" in streams
    assert b"Account number " in streams
    # Mandatory Norwegian legal markings stay intact.
    assert b"Org.nr. 910 000 004 MVA" in streams
    assert b"Foretaksregisteret" in streams
    assert REVERSE_CHARGE_MARKING.encode("cp1252") in streams

    credit = issued(language="en")
    credit.document_type = DocumentType.KREDITNOTA
    credit_streams = content_streams(pdf.render(credit))
    assert b"(CREDIT NOTE)" in credit_streams
    assert b"(Total credited)" in credit_streams
    assert pdf.filename_for(doc) == "invoice-1.pdf"
    assert pdf.filename_for(credit) == "credit-note-1.pdf"


def test_document_discount_row_is_rendered_and_paginates_cleanly() -> None:
    """Document-level discount prints above VAT breakdown in both languages."""
    nb_doc = issued(
        document_discount_rate=Decimal("0.10"),
        lines=[make_line(1, unit_price="1000.00", tax_code="3")],
    )
    nb_streams = content_streams(pdf.render(nb_doc))
    assert rb"Fakturarabatt \(10 %\)" in nb_streams
    assert b"-100,00" in nb_streams
    assert b"1 125,00" in nb_streams

    en_doc = issued(
        language="en",
        document_discount_amount=Decimal("250.00"),
        lines=[make_line(1, unit_price="1000.00", tax_code="3")],
    )
    en_streams = content_streams(pdf.render(en_doc))
    assert b"Invoice discount" in en_streams
    assert b"-250,00" in en_streams


def test_embedded_company_logo_produces_valid_xref_and_stream_lengths() -> None:
    """Embedding a JPEG XObject keeps every xref offset and stream length exact."""
    from io import BytesIO

    from PIL import Image

    from myntos.domain.faktura.logo import LogoImage

    buf = BytesIO()
    Image.new("RGB", (180, 60), color=(24, 64, 128)).save(buf, format="JPEG", quality=85)
    jpeg = buf.getvalue()
    logo = LogoImage(jpeg_bytes=jpeg, width_px=180, height_px=60)

    raw = pdf.render(issued(), logo=logo)
    assert raw.startswith(b"%PDF-1.4")
    assert raw.rstrip().endswith(b"%%EOF")
    assert b"/Subtype /Image" in raw
    assert b"/Filter /DCTDecode" in raw
    assert b"/Im1 Do" in raw

    # Verify every xref entry points at its exact object header.
    startxref = int(raw.rsplit(b"startxref", maxsplit=1)[1].split(b"%%EOF")[0].strip())
    assert raw[startxref : startxref + 4] == b"xref"
    entries = XREF_ENTRY.findall(raw[startxref:])
    assert entries[0][2] == b"f"
    for number, (offset, _generation, kind) in enumerate(entries[1:], start=1):
        assert kind == b"n"
        assert raw[int(offset) :].startswith(b"%d 0 obj" % number), f"object {number}"
    size = int(re.search(rb"/Size (\d+)", raw).group(1))  # type: ignore[union-attr]
    assert size == len(entries)

    # Verify both content streams and the JPEG XObject stream match their /Length.
    for declared, stream in re.findall(
        rb"/Length (\d+)[^\n]*>>\nstream\n(.*?)\nendstream", raw, re.DOTALL
    ):
        assert len(stream) == int(declared)

    # Deterministic bytes across repeated renders.
    assert pdf.render(issued(), logo=logo) == raw


# One text-show operator as ``_Page.text`` writes it: font, size, x, y, string.
TEXT_OP = re.compile(rb"BT /(F\d) ([\d.]+) Tf 1 0 0 1 ([\d.]+) ([\d.]+) Tm \((.*?)\) Tj ET")
IMAGE_OP = re.compile(rb"q ([\d.]+) 0 0 ([\d.]+) ([\d.]+) ([\d.]+) cm /Im1 Do Q")
STROKE_OP = re.compile(rb"q [\d.]+ G [\d.]+ w ([\d.]+) ([\d.]+) m ([\d.]+) ([\d.]+) l S Q")


def _jpeg_logo(width_px: int, height_px: int, *, layout: Any | None = None) -> Any:
    from io import BytesIO

    from PIL import Image

    from myntos.domain.faktura.logo import LogoImage, LogoLayout

    buf = BytesIO()
    Image.new("RGB", (width_px, height_px), color=(11, 122, 97)).save(buf, format="JPEG")
    return LogoImage(
        jpeg_bytes=buf.getvalue(),
        width_px=width_px,
        height_px=height_px,
        layout=layout or LogoLayout.SIDE_BY_SIDE,
    )


def _first_page(raw: bytes) -> bytes:
    """Page 1's content stream. With a logo, the JPEG's stream comes first in the file."""
    streams: list[bytes] = re.findall(rb"stream\n(.*?)\nendstream", raw, re.DOTALL)
    return next(stream for stream in streams if b" Tj ET" in stream)


def test_with_a_logo_the_name_stands_beside_it_after_a_rule_not_under_it() -> None:
    """A customer took their logo off because the name sat under it like a second letterhead."""
    page = _first_page(pdf.render(issued(), logo=_jpeg_logo(180, 60)))
    width, height, x, y = (float(v) for v in IMAGE_OP.search(page).groups())  # type: ignore[union-attr]
    names = [m for m in TEXT_OP.finditer(page) if m.group(5) == b"Nordmann Consulting AS"]
    assert len(names) == 1
    font, size, name_x, name_y = names[0].group(1, 2, 3, 4)
    assert font == pdf.BOLD.encode()
    assert float(size) < 15, "smaller than the letterhead size it has without a logo"
    assert float(name_x) > x + width, "to the right of the logo"
    assert y < float(name_y) < y + height, "on the logo's row"

    verticals = [
        tuple(float(v) for v in m.groups())
        for m in STROKE_OP.finditer(page)
        if m.group(1) == m.group(3)
    ]
    assert len(verticals) == 1
    rule_x, rule_top, _, rule_bottom = verticals[0]
    assert x + width < rule_x < float(name_x), "the rule stands between logo and name"
    assert rule_bottom <= y and rule_top >= y + height, "as tall as the logo"


def test_a_long_name_beside_a_logo_wraps_whole_and_stays_clear_of_the_title_block() -> None:
    name = "Nordre Jæren Landbruksmaskiner og Reservedeler AS"
    page = _first_page(pdf.render(issued(seller_name=name), logo=_jpeg_logo(480, 120)))
    label = next(m for m in TEXT_OP.finditer(page) if m.group(5) == b"Nr.")
    meta_left = float(label.group(3))
    name_size = pdf._MASTHEAD_NAME_SIZE
    lines = [
        m
        for m in TEXT_OP.finditer(page)
        if m.group(1) == pdf.BOLD.encode() and float(m.group(2)) == name_size
    ]
    assert len(lines) > 1
    assert b" ".join(m.group(5) for m in lines) == name.encode("cp1252"), "nothing dropped"
    for m in lines:
        right_edge = float(m.group(3)) + pdf.text_width(
            m.group(5).decode("cp1252"), name_size, bold=True
        )
        assert right_edge < meta_left


def test_without_a_logo_the_name_is_the_letterhead_as_before() -> None:
    page = _first_page(pdf.render(issued()))
    name = next(m for m in TEXT_OP.finditer(page) if m.group(5) == b"Nordmann Consulting AS")
    assert name.group(2, 3, 4) == (b"15", b"48", b"790")
    assert not any(m.group(1) == m.group(3) for m in STROKE_OP.finditer(page))


def test_stacked_logo_layout_places_full_size_name_below_logo_without_divider() -> None:
    from myntos.domain.faktura.logo import LogoLayout

    raw = pdf.render(issued(), logo=_jpeg_logo(180, 60, layout=LogoLayout.STACKED))
    _assert_valid_pdf_structure(raw)
    page = _first_page(raw)
    _w, _h, img_x, img_y = (float(v) for v in IMAGE_OP.search(page).groups())  # type: ignore[union-attr]
    name = next(m for m in TEXT_OP.finditer(page) if m.group(5) == b"Nordmann Consulting AS")
    assert name.group(1) == pdf.BOLD.encode()
    assert float(name.group(2)) == 15.0
    assert float(name.group(3)) == img_x
    assert float(name.group(4)) < img_y, "name sits below the logo"
    assert not any(m.group(1) == m.group(3) for m in STROKE_OP.finditer(page))


def test_compact_name_logo_layout_shows_only_logo_at_top_and_legal_name_in_footer() -> None:
    from myntos.domain.faktura.logo import LogoLayout

    raw = pdf.render(issued(), logo=_jpeg_logo(320, 80, layout=LogoLayout.COMPACT_NAME))
    _assert_valid_pdf_structure(raw)
    page = _first_page(raw)
    width, _height, img_x, img_y = (float(v) for v in IMAGE_OP.search(page).groups())  # type: ignore[union-attr]
    # Wider than the standard 132 pt box because only the logo stands at the top.
    assert width > pdf._LOGO_MAX_WIDTH
    names = [m for m in TEXT_OP.finditer(page) if m.group(5) == b"Nordmann Consulting AS"]
    assert len(names) == 1
    assert float(names[0].group(3)) == img_x
    assert float(names[0].group(4)) < pdf.MARGIN, "legal name moves cleanly to the page footer"
    assert float(names[0].group(4)) < img_y
    assert not any(m.group(1) == m.group(3) for m in STROKE_OP.finditer(page))


def test_none_logo_layout_omits_image_object_and_renders_text_letterhead() -> None:
    from myntos.domain.faktura.logo import LogoLayout

    raw = pdf.render(issued(), logo=_jpeg_logo(180, 60, layout=LogoLayout.NONE))
    _assert_valid_pdf_structure(raw)
    assert b"/Subtype /Image" not in raw
    assert b"/Im1 Do" not in raw
    page = _first_page(raw)
    name = next(m for m in TEXT_OP.finditer(page) if m.group(5) == b"Nordmann Consulting AS")
    assert name.group(2, 3, 4) == (b"15", b"48", b"790")


def test_attachment_filenames_rendered_in_norwegian_and_english_pdf_footer() -> None:
    """Finding 5: outgoing PDF lists attached supporting filenames without breaking layout."""
    nb_raw = pdf.render(issued(), attachment_names=("togbillett.pdf", "timeliste.xlsx"))
    nb_streams = content_streams(nb_raw)
    assert b"Vedlegg: togbillett.pdf, timeliste.xlsx" in nb_streams

    en_raw = pdf.render(issued(language="en"), attachment_names=("receipt.pdf", "hours.csv"))
    en_streams = content_streams(en_raw)
    assert b"Attachments: receipt.pdf, hours.csv" in en_streams

    credit = issued()
    credit.document_type = DocumentType.KREDITNOTA
    credit_streams = content_streams(pdf.render(credit, attachment_names=("grunnlag.pdf",)))
    assert b"Vedlegg: grunnlag.pdf" in credit_streams


def test_pdf_renders_human_readable_unit_labels_instead_of_unece_codes() -> None:
    """UN/ECE codes belong in EHF XML; the PDF must show readable units in nb and en."""
    lines_nb = [
        make_line(1, description="Konsulentarbeid", unit_code="HUR"),
        make_line(2, description="Utstyr", unit_code="EA"),
        make_line(3, description="Areal", unit_code="MTK"),
        make_line(4, description="Kjøring", unit_code="KMT"),
        make_line(5, description="Abonnement", unit_code="MON"),
    ]
    nb_streams = content_streams(pdf.render(issued(language="nb", lines=lines_nb)))
    assert b"(time)" in nb_streams
    assert b"(stk)" in nb_streams
    assert "(m²)".encode("cp1252") in nb_streams
    assert b"(km)" in nb_streams
    assert "(måned)".encode("cp1252") in nb_streams
    assert b"(HUR)" not in nb_streams
    assert b"(EA)" not in nb_streams
    assert b"(MTK)" not in nb_streams

    lines_en = [
        make_line(1, description="Consulting", unit_code="HUR"),
        make_line(2, description="Equipment", unit_code="EA"),
        make_line(3, description="Subscription", unit_code="MON"),
    ]
    en_streams = content_streams(pdf.render(issued(language="en", lines=lines_en)))
    assert b"(hour)" in en_streams
    assert b"(pcs)" in en_streams
    assert b"(month)" in en_streams
    assert b"(HUR)" not in en_streams
    assert b"(EA)" not in en_streams


def _assert_valid_pdf_structure(raw: bytes) -> None:
    """Assert exact xref byte offsets and stream lengths for a rendered PDF."""
    assert raw.startswith(b"%PDF-1.4")
    assert raw.rstrip().endswith(b"%%EOF")
    startxref = int(raw.rsplit(b"startxref", maxsplit=1)[1].split(b"%%EOF")[0].strip())
    assert raw[startxref : startxref + 4] == b"xref"
    entries = XREF_ENTRY.findall(raw[startxref:])
    assert entries[0][2] == b"f"
    for number, (offset, _generation, kind) in enumerate(entries[1:], start=1):
        assert kind == b"n"
        assert raw[int(offset) :].startswith(b"%d 0 obj" % number), f"object {number}"
    for declared, stream in re.findall(
        rb"/Length (\d+)[^\n]*>>\nstream\n(.*?)\nendstream", raw, re.DOTALL
    ):
        assert len(stream) == int(declared)


def test_monthly_multiline_note_overflows_to_page_2_keeping_payment_on_page_1() -> None:
    """A 30+ line monthly work log flows onto page 2 while totals and payment stay on page 1."""
    daily_lines = [
        f"{day:02d}.03.2026: Utført rådgivning, oppfølging og leveranse for arbeidsdag {day}."
        for day in range(1, 31)
    ]
    # Include blank lines between weeks and enough detail to exceed page 1 cleanly.
    daily_lines.insert(7, "")
    daily_lines.insert(15, "")
    daily_lines.insert(23, "")
    monthly_note = "\n".join(daily_lines)
    assert len(monthly_note) > 2000

    # With 12 invoice lines + 30 daily note lines, totals + payment fit on page 1
    # while the full note moves cleanly onto page 2.
    document = issued(
        note=monthly_note,
        lines=[make_line(i, description=f"Konsulentarbeid uke {i}") for i in range(1, 13)],
    )
    raw = pdf.render(document)
    _assert_valid_pdf_structure(raw)

    page_streams = re.findall(rb"stream\n(.*?)\nendstream", raw, re.DOTALL)
    assert len(page_streams) == 2

    # Page 1 keeps lines, totals, payment info, and a clear 'see page 2' pointer.
    p1 = page_streams[0]
    assert b"(1 av 2)" in p1
    assert "Å betale".encode("cp1252") in p1
    assert b"Kontonummer " in p1
    assert b"(Merknad: se side 2)" in p1
    assert b"01.03.2026:" not in p1

    # Page 2 holds the dedicated Merknad section with every day's entry intact.
    p2 = page_streams[1]
    assert b"(2 av 2)" in p2
    assert b"(Merknad)" in p2
    assert b"01.03.2026:" in p2
    assert b"30.03.2026:" in p2
    assert "…".encode("cp1252") not in p2


def test_very_long_note_paginates_across_multiple_continuation_pages_in_english() -> None:
    """90+ daily/detail lines span page 2 and page 3 with proper English labels."""
    note_lines = [
        f"Day {i:02d}: Completed sprint work, customer review, and QA documentation."
        for i in range(1, 91)
    ]
    document = issued(language="en", note="\n".join(note_lines))
    raw = pdf.render(document)
    _assert_valid_pdf_structure(raw)

    page_streams = re.findall(rb"stream\n(.*?)\nendstream", raw, re.DOTALL)
    assert len(page_streams) == 3

    # Page 1 keeps totals and payment details and points to page 2.
    assert b"(1 of 3)" in page_streams[0]
    assert b"(Total due)" in page_streams[0]
    assert b"Account number " in page_streams[0]
    assert b"(Notes: see page 2)" in page_streams[0]

    # Page 2 starts with Notes; Page 3 continues with Notes (continued).
    assert b"(2 of 3)" in page_streams[1]
    assert b"(Notes)" in page_streams[1]
    assert b"Day 01:" in page_streams[1]

    assert b"(3 of 3)" in page_streams[2]
    assert b"(Notes \\(continued\\))" in page_streams[2]
    assert b"Day 90:" in page_streams[2]


def test_short_multiline_note_stays_on_page_1_and_preserves_blank_paragraph_gap() -> None:
    """Short notes with intentional blank lines stay inline on page 1."""
    note = "Uke 1: Oppstart og kartlegging.\n\nUke 2: Leveranse og overlevering."
    raw = pdf.render(issued(note=note))
    _assert_valid_pdf_structure(raw)

    page_streams = re.findall(rb"stream\n(.*?)\nendstream", raw, re.DOTALL)
    assert len(page_streams) == 1
    p1 = page_streams[0]
    assert b"se side" not in p1
    assert b"Uke 1: Oppstart og kartlegging." in p1
    assert b"Uke 2: Leveranse og overlevering." in p1

    placed = [
        (float(x), float(y), text.decode("cp1252"))
        for x, y, text in re.findall(
            rb"1 0 0 1 ([0-9.]+) ([0-9.]+) Tm \(([^)]*)\) Tj",
            p1,
        )
    ]
    by_text = {text: y for _x, y, text in placed}
    # A blank line between the two paragraphs leaves a 22pt drop (2 * 11pt) rather than 11pt.
    assert (
        by_text["Uke 1: Oppstart og kartlegging."] - by_text["Uke 2: Leveranse og overlevering."]
        == 22.0
    )


def test_draft_pdf_shows_kid_and_unset_issue_fields_as_utkast_or_draft() -> None:
    """Draft previews show ``utkast``/``draft`` for auto-KID, unset issue date, and FX rate."""
    draft_nb = make_document(
        payment_reference=None,
        payment_reference_auto=True,
        issue_date=None,
        currency_code="EUR",
        exchange_rate=None,
    )
    nb_raw = pdf.render(draft_nb)
    _assert_valid_pdf_structure(nb_raw)
    nb_streams = content_streams(nb_raw)
    assert b"(Nr.)" in nb_streams
    assert b"(KID)" in nb_streams
    assert b"(Fakturadato)" in nb_streams
    assert b"(Valutakurs)" in nb_streams
    assert b"KID utkast" in nb_streams
    # Header has bold "utkast" for Nr., Fakturadato, KID, and Valutakurs.
    bold_drafts = [
        m
        for m in TEXT_OP.finditer(nb_streams)
        if m.group(1) == pdf.BOLD.encode() and m.group(5) == b"utkast"
    ]
    assert len(bold_drafts) == 4

    # English draft uses "draft" instead of "utkast".
    draft_en = make_document(
        language="en",
        payment_reference=None,
        payment_reference_auto=True,
        issue_date=None,
    )
    en_streams = content_streams(pdf.render(draft_en))
    assert b"(KID)" in en_streams
    assert b"KID draft" in en_streams

    # Turning KID off omits KID completely on the draft PDF.
    no_kid = make_document(payment_reference=None, payment_reference_auto=False)
    no_kid_streams = content_streams(pdf.render(no_kid))
    assert b"(KID)" not in no_kid_streams
    assert b"KID utkast" not in no_kid_streams

    # A manual KID on a draft prints the chosen KID directly.
    manual_kid = make_document(payment_reference="2026121349", payment_reference_auto=False)
    manual_streams = content_streams(pdf.render(manual_kid))
    assert b"(2026121349)" in manual_streams
    assert b"KID 2026121349" in manual_streams


def test_all_five_pdf_styles_render_valid_distinct_pdfs_with_logo_and_notes() -> None:
    """Every visual style produces valid xrefs/streams, preserves § 5-1 text, and paginates."""
    from myntos.domain.faktura.models import PdfStyle

    rendered_by_style: dict[str, bytes] = {}
    long_note = "\n".join(
        f"Linje {i}: Detaljert beskrivelse av utført arbeid." for i in range(1, 45)
    )

    for style in PdfStyle:
        doc = issued(
            pdf_style=style.value,
            payment_reference="2026121349",
            seller_in_foretaksregisteret=True,
            seller_iban="NO9386011117947",
            seller_bic="DNBANOKK",
            note="Takk for oppdraget.",
            lines=[
                make_line(1, description="Rådgivning", unit_price="1000.00"),
                make_line(2, description="Oppsett", unit_price="500.00", discount_rate="0.10"),
            ],
        )
        raw = pdf.render(doc, logo=_jpeg_logo(180, 60), attachment_names=("vedlegg.pdf",))
        _assert_valid_pdf_structure(raw)
        rendered_by_style[style.value] = raw

        streams = content_streams(raw)
        assert b"Nordmann Consulting AS" in streams
        assert b"Org.nr. 910 000 004 MVA" in streams
        assert b"Foretaksregisteret" in streams
        assert b"2026121349" in streams
        assert b"15062033158" in streams
        assert b"DNBANOKK" in streams
        assert b"Vedlegg: vedlegg.pdf" in streams

        if style is PdfStyle.KLASSISK:
            assert b"/BaseFont /Times-Roman" in raw
            assert b"/BaseFont /Times-Bold" in raw
        else:
            assert b"/BaseFont /Helvetica" in raw
            assert b"/BaseFont /Helvetica-Bold" in raw

        # Multi-page overflow notes must also stay structurally valid in every style.
        multi = pdf.render(issued(pdf_style=style.value, note=long_note))
        _assert_valid_pdf_structure(multi)
        assert int(re.search(rb"/Count (\d+)", multi).group(1)) >= 2  # type: ignore[union-attr]

    # Every preset produces genuinely distinct PDF output.
    assert len(set(rendered_by_style.values())) == len(PdfStyle)


def test_draft_pdf_renders_diagonal_utkast_or_draft_watermark_and_issued_omits_it() -> None:
    """Draft PDFs carry a prominent diagonal UTKAST/DRAFT watermark; issued PDFs never do."""
    draft_nb_streams = content_streams(pdf.render(make_document()))
    assert b"(UTKAST) Tj" in draft_nb_streams
    assert b"0.7071 0.7071 -0.7071 0.7071" in draft_nb_streams

    draft_en_streams = content_streams(pdf.render(make_document(language="en")))
    assert b"(DRAFT) Tj" in draft_en_streams
    assert b"(UTKAST) Tj" not in draft_en_streams

    # Multi-page drafts repeat the watermark on every page.
    long_note = "\n".join(f"Linje {idx}: tekst for utkast." for idx in range(1, 90))
    multi_draft_raw = pdf.render(make_document(note=long_note))
    page_count = int(re.search(rb"/Count (\d+)", multi_draft_raw).group(1))  # type: ignore[union-attr]
    assert page_count >= 2
    assert content_streams(multi_draft_raw).count(b"(UTKAST) Tj") == page_count

    # Issued documents and sample style previews never carry the draft watermark.
    issued_streams = content_streams(pdf.render(issued()))
    assert b"(UTKAST) Tj" not in issued_streams
    assert b"(DRAFT) Tj" not in issued_streams

    # Test-company drafts keep TESTFAKTURA rather than stacking two watermarks.
    test_draft_streams = content_streams(pdf.render(make_document(), is_test=True))
    assert b"(TESTFAKTURA) Tj" in test_draft_streams
    assert b"(UTKAST) Tj" not in test_draft_streams


def test_document_dates_and_spaced_orgnr_across_pdfs() -> None:
    """Items 2 & 3: language-aware dates and spaced org.nr. across all sales PDFs."""
    from myntos.core.formatting import format_document_date
    from myntos.domain.faktura import pakkseddel, reminders_pdf
    from myntos.domain.faktura.models import ReminderKind
    from myntos.domain.tilbud import pdf as tilbud_pdf
    from myntos.domain.tilbud.models import Quote, QuoteKind, QuoteLine, QuoteStatus

    assert format_document_date(date(2026, 12, 23), "nb") == "23.12.2026"
    assert format_document_date(date(2026, 12, 23), "en") == "23 December 2026"
    assert format_document_date(date(2026, 5, 5), "en") == "5 May 2026"

    # 1. Invoice PDF (Norwegian + English + continuation page).
    nb_inv = issued(
        buyer_orgnr="910000039",
        delivery_date=date(2026, 8, 10),
        due_date=date(2026, 8, 30),
        note="\n".join(f"Linje {i}" for i in range(1, 90)),
    )
    nb_streams = content_streams(pdf.render(nb_inv))
    assert b"16.08.2026" in nb_streams
    assert b"10.08.2026" in nb_streams
    assert b"30.08.2026" in nb_streams
    assert b"2026-08-16" not in nb_streams
    assert b"2026-08-30" not in nb_streams
    assert b"Org.nr. 910 000 004 MVA" in nb_streams
    assert b"Org.nr. 910 000 039" in nb_streams
    assert b"910000004" not in nb_streams
    assert b"910000039" not in nb_streams

    en_inv = issued(
        language="en",
        buyer_orgnr="910000039",
        delivery_date=date(2026, 8, 10),
        due_date=date(2026, 8, 30),
    )
    en_streams = content_streams(pdf.render(en_inv))
    assert b"16 August 2026" in en_streams
    assert b"10 August 2026" in en_streams
    assert b"30 August 2026" in en_streams
    assert b"2026-08-16" not in en_streams
    assert b"Org.nr. 910 000 004 MVA" in en_streams
    assert b"Org.nr. 910 000 039" in en_streams

    # 2. Reminder PDF (Norwegian + English).
    for lang, expected_dates, org_lbl in (
        ("nb", (b"05.05.2026", b"19.05.2026", b"30.08.2026"), b"Org.nr."),
        ("en", (b"5 May 2026", b"19 May 2026", b"30 August 2026"), b"Org. No."),
    ):
        rem_doc = issued(language=lang, buyer_orgnr="910000039", due_date=date(2026, 8, 30))
        rem_streams = content_streams(
            reminders_pdf.render_reminder(
                document=rem_doc,
                kind=ReminderKind.PURRING,
                sequence_no=1,
                sent_date=date(2026, 5, 5),
                new_due_date=date(2026, 5, 19),
                invoice_total=Decimal("1250.00"),
                previously_paid=Decimal("0.00"),
                prior_charges=Decimal("0.00"),
                principal_amount=Decimal("1250.00"),
                fee_amount=Decimal("38.00"),
                interest_amount=Decimal("0.00"),
                interest_rate=Decimal("0.120000"),
                interest_days=0,
                total_amount=Decimal("1288.00"),
            )
        )
        for d in expected_dates:
            assert d in rem_streams
        assert b"2026-05-05" not in rem_streams
        assert b"2026-05-19" not in rem_streams
        assert org_lbl + b" 910 000 004 MVA" in rem_streams
        assert org_lbl + b" 910 000 039" in rem_streams

    # 3. Quote PDF (Norwegian + English).
    from myntos.domain.ledger.models import Company

    seller_company = Company(
        name="Nordmann Consulting AS",
        orgnr="910000004",
        vat_registered=True,
    )
    for lang, expected_dates in (
        ("nb", (b"16.08.2026", b"30.08.2026", b"20.08.2026")),
        ("en", (b"16 August 2026", b"30 August 2026", b"20 August 2026")),
    ):
        quote = Quote(
            company_id=1,
            quote_number="T-1",
            kind=QuoteKind.TILBUD,
            status=QuoteStatus.SENDT,
            buyer_name="Kunde AS",
            buyer_orgnr="910000039",
            issue_date=date(2026, 8, 16),
            valid_until=date(2026, 8, 30),
            delivery_date=date(2026, 8, 20),
            language=lang,
            document_discount_rate=Decimal("0.000000"),
            document_discount_amount=Decimal("0.00"),
            lines=[
                QuoteLine(
                    line_no=1,
                    description="Rådgivning",
                    quantity=Decimal("1"),
                    unit="stk",
                    unit_price=Decimal("1000.00"),
                    discount_percent=Decimal("0"),
                    tax_code="3",
                    tax_rate=Decimal("0.250000"),
                    income_account_number="3000",
                    net_amount=Decimal("1000.00"),
                    vat_amount=Decimal("250.00"),
                )
            ],
        )
        q_streams = content_streams(tilbud_pdf.render(quote, seller_company))
        for d in expected_dates:
            assert d in q_streams
        assert b"2026-08-16" not in q_streams
        assert b"Org.nr. 910 000 004 MVA" in q_streams
        assert b"Org.nr. 910 000 039" in q_streams

    # 4. Pakkseddel PDF (Norwegian + English).
    for lang, expected_date in (("nb", b"10.08.2026"), ("en", b"10 August 2026")):
        p_doc = issued(language=lang, buyer_orgnr="910000039", delivery_date=date(2026, 8, 10))
        p_streams = content_streams(pakkseddel.render_for_invoice(p_doc))
        assert expected_date in p_streams
        assert b"2026-08-10" not in p_streams
        assert b"Org.nr. 910 000 004 MVA" in p_streams
        assert b"Org.nr. 910 000 039" in p_streams
