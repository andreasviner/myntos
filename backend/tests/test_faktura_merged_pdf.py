"""Unit and API tests for on-demand merged invoice + extra attachments PDF downloads."""

from __future__ import annotations

import asyncio
import hashlib
import io
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader, PdfWriter

from myntos.domain.faktura.merged_pdf import (
    A4_HEIGHT_PT,
    A4_WIDTH_PT,
    _concat_pdfs_isolated,
    _convert_image_isolated,
    _stage_pdf_isolated,
    image_bytes_to_a4_pdf,
    merged_filename_for,
)
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from tests.conftest import agent_header, register, write
from tests.test_faktura_api import THIS_YEAR, create_draft, issue, make_company, signed_in_company


def _make_text_pdf(pages: list[str]) -> bytes:
    """Build a minimal valid multi-page PDF with WinAnsi text on each page."""
    objs: list[bytes] = []
    page_ids: list[int] = []
    next_id = 4
    page_objs: list[tuple[int, int, bytes]] = []
    for text in pages:
        page_id, content_id = next_id, next_id + 1
        next_id += 2
        page_ids.append(page_id)
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 50 760 Td ({escaped}) Tj ET".encode("latin-1")
        page_objs.append((page_id, content_id, stream))

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objs.append(b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n")
    objs.append(
        f"2 0 obj << /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >> endobj\n".encode()
    )
    objs.append(
        b"3 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >> endobj\n"
    )
    for page_id, content_id, stream in page_objs:
        objs.append(
            (
                f"{page_id} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595.28 841.89] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >> endobj\n"
            ).encode()
        )
        objs.append(
            f"{content_id} 0 obj << /Length {len(stream)} >> stream\n".encode()
            + stream
            + b"\nendstream endobj\n"
        )

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


def _make_encrypted_pdf(text: str = "Secret attachment") -> bytes:
    writer = PdfWriter()
    writer.append(io.BytesIO(_make_text_pdf([text])))
    writer.encrypt("hemmelig-passord")
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_rgba_png(size: tuple[int, int] = (80, 60)) -> bytes:
    """PNG with fully transparent background and a solid red square in the centre."""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    for x in range(20, 60):
        for y in range(15, 45):
            img.putpixel((x, y), (220, 30, 30, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_palette_transparent_png() -> bytes:
    """Mode 'P' PNG with palette transparency index 0."""
    img = Image.new("P", (40, 40), 0)
    img.putpalette([0, 0, 0, 20, 120, 220] + [0] * (256 * 3 - 6))
    for x in range(10, 30):
        for y in range(10, 30):
            img.putpixel((x, y), 1)
    buf = io.BytesIO()
    img.save(buf, format="PNG", transparency=0)
    return buf.getvalue()


def _make_la_png() -> bytes:
    img = Image.new("LA", (40, 40), (0, 0))
    for x in range(10, 30):
        for y in range(10, 30):
            img.putpixel((x, y), (80, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_exif_rotated_jpeg(raw_size: tuple[int, int] = (240, 120)) -> bytes:
    """Landscape raw JPEG tagged EXIF Orientation=6 (90 deg CW -> portrait 120x240) + GPS tag."""
    img = Image.new("RGB", raw_size, (30, 110, 200))
    exif = img.getexif()
    exif[0x0112] = 6  # Orientation: Rotate 90 CW
    exif[0x010F] = "SecretPhoneModel"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def _make_webp(size: tuple[int, int] = (120, 90)) -> bytes:
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    for x in range(10, 110):
        for y in range(10, 80):
            img.putpixel((x, y), (40, 160, 80, 255))
    buf = io.BytesIO()
    img.save(buf, format="WEBP")
    return buf.getvalue()


def _upload_attachment(
    client: TestClient,
    company_id: int,
    document_id: int,
    *,
    filename: str,
    content: bytes,
    content_type: str,
) -> dict[str, Any]:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg",
        files={"file": (filename, content, content_type)},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


# --- Unit tests: domain/faktura/merged_pdf.py --------------------------------------------


def test_isolated_pdf_and_image_child_workers_merge_and_normalize_exif() -> None:
    base = _make_text_pdf(["Invoice page 1"])
    att_pdf = _make_text_pdf(["Timesheet page A", "Timesheet page B"])

    async def _run() -> bytes:
        staged_pdf = await _stage_pdf_isolated(att_pdf, remaining_pages=5)
        assert staged_pdf is not None
        assert staged_pdf[1] == 2
        png_pdf = await _convert_image_isolated(_make_rgba_png())
        jpeg_pdf = await _convert_image_isolated(_make_exif_rotated_jpeg())
        webp_pdf = await _convert_image_isolated(_make_webp())
        assert png_pdf is not None and jpeg_pdf is not None and webp_pdf is not None
        merged = await _concat_pdfs_isolated([base, staged_pdf[0], png_pdf, jpeg_pdf, webp_pdf])
        assert merged is not None
        return merged

    merged_bytes = asyncio.run(_run())
    reader = PdfReader(io.BytesIO(merged_bytes))
    assert len(reader.pages) == 1 + 2 + 1 + 1 + 1
    assert "Invoice page 1" in (reader.pages[0].extract_text() or "")
    assert "Timesheet page A" in (reader.pages[1].extract_text() or "")
    assert "Timesheet page B" in (reader.pages[2].extract_text() or "")

    # Verify the EXIF-rotated JPEG (raw 240x120, Orientation=6) became upright 120x240 on A4.
    jpeg_page = reader.pages[4]
    assert abs(float(jpeg_page.mediabox.width) - A4_WIDTH_PT) < 0.1
    assert abs(float(jpeg_page.mediabox.height) - A4_HEIGHT_PT) < 0.1
    images = list(jpeg_page.images)
    assert len(images) == 1
    assert images[0].data is not None
    with Image.open(io.BytesIO(images[0].data)) as embedded:
        assert embedded.size == (120, 240)
        assert not embedded.getexif()


def test_rgba_palette_and_la_images_flatten_onto_white_a4_page() -> None:
    for raw in (_make_rgba_png(), _make_palette_transparent_png(), _make_la_png()):
        page_pdf = image_bytes_to_a4_pdf(raw)
        reader = PdfReader(io.BytesIO(page_pdf))
        assert len(reader.pages) == 1
        page = reader.pages[0]
        assert abs(float(page.mediabox.width) - A4_WIDTH_PT) < 0.1
        assert abs(float(page.mediabox.height) - A4_HEIGHT_PT) < 0.1
        imgs = list(page.images)
        assert len(imgs) == 1
        assert imgs[0].data is not None
        with Image.open(io.BytesIO(imgs[0].data)) as embedded:
            # Corner pixel was transparent in source; must now be white (near 255 after JPEG).
            corner = embedded.convert("RGB").getpixel((0, 0))
            assert isinstance(corner, tuple)
            assert all(channel >= 245 for channel in corner)


def test_isolated_workers_skip_encrypted_corrupt_and_oversized_inputs() -> None:
    three_pages = _make_text_pdf(["P1", "P2", "P3"])
    valid_pdf = _make_text_pdf(["Valid appendix"])

    async def _run() -> None:
        assert await _stage_pdf_isolated(_make_encrypted_pdf(), remaining_pages=5) is None
        assert (
            await _stage_pdf_isolated(b"%PDF-1.7\nnot valid xref %%EOF", remaining_pages=5) is None
        )
        assert await _stage_pdf_isolated(three_pages, remaining_pages=2) is None
        assert await _convert_image_isolated(b"\x89PNG\r\n\x1a\nbroken") is None
        ok = await _stage_pdf_isolated(valid_pdf, remaining_pages=2)
        assert ok is not None and ok[1] == 1

    asyncio.run(_run())

    big_png = _make_rgba_png(size=(150, 150))  # 22 500 px (> 2x limit -> bomb guard)
    try:
        image_bytes_to_a4_pdf(big_png, max_pixels=5_000)
        raise AssertionError("expected pixel-bomb guard to reject oversized image")
    except (ValueError, Image.DecompressionBombError):
        pass


def test_merged_filename_for_norwegian_and_english_documents() -> None:
    def _doc(*, doc_type: DocumentType, number: str | None, language: str) -> SalesDocument:
        return SalesDocument(
            company_id=1,
            document_type=doc_type,
            status=InvoiceStatus.UTSTEDT if number else InvoiceStatus.UTKAST,
            document_number=number,
            language=language,
            buyer_name="Kunde AS",
            seller_name="Selger AS",
        )

    assert merged_filename_for(
        _doc(doc_type=DocumentType.FAKTURA, number="2026-0001", language="nb")
    ) == ("faktura-2026-0001-med-vedlegg.pdf")
    assert merged_filename_for(_doc(doc_type=DocumentType.FAKTURA, number=None, language="nb")) == (
        "faktura-utkast-med-vedlegg.pdf"
    )
    assert merged_filename_for(
        _doc(doc_type=DocumentType.KREDITNOTA, number="2026-0002", language="nb")
    ) == ("kreditnota-2026-0002-med-vedlegg.pdf")
    assert merged_filename_for(
        _doc(doc_type=DocumentType.FAKTURA, number="2026-0001", language="en")
    ) == ("invoice-2026-0001-with-attachments.pdf")
    assert merged_filename_for(
        _doc(doc_type=DocumentType.KREDITNOTA, number=None, language="en")
    ) == ("credit-note-draft-with-attachments.pdf")


# --- API tests: GET /api/v1/companies/{company_id}/faktura/{document_id}/pdf-med-vedlegg ---


def test_api_zero_attachments_returns_valid_pdf_for_draft_and_issued(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])

    draft_res = client.get(
        f"/api/v1/companies/{company['id']}/faktura/{draft['id']}/pdf-med-vedlegg"
    )
    assert draft_res.status_code == 200
    assert draft_res.headers["content-type"] == "application/pdf"
    assert draft_res.headers["content-disposition"] == (
        'attachment; filename="faktura-utkast-med-vedlegg.pdf"'
    )
    assert draft_res.headers["x-merged-attachments-count"] == "0"
    assert draft_res.headers["x-skipped-attachments-count"] == "0"
    assert draft_res.headers["x-content-type-options"] == "nosniff"
    assert len(PdfReader(io.BytesIO(draft_res.content)).pages) == 1

    issued_res = issue(client, company["id"], draft["id"])
    assert issued_res.status_code == 201
    doc_no = issued_res.json()["document_number"]

    inline_res = client.get(
        f"/api/v1/companies/{company['id']}/faktura/{draft['id']}/pdf-med-vedlegg?inline=1"
    )
    assert inline_res.status_code == 200
    assert inline_res.headers["content-disposition"] == (
        f'inline; filename="faktura-{doc_no}-med-vedlegg.pdf"'
    )
    assert inline_res.headers["x-merged-attachments-count"] == "0"
    assert inline_res.headers["x-skipped-attachments-count"] == "0"


def test_api_merges_pdf_and_images_skips_csv_and_exposes_no_pii_headers(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])
    cid, did = company["id"], draft["id"]

    _upload_attachment(
        client,
        cid,
        did,
        filename="timeliste-hemlig-navn.pdf",
        content=_make_text_pdf(["Timeliste side 1", "Timeliste side 2"]),
        content_type="application/pdf",
    )
    _upload_attachment(
        client,
        cid,
        did,
        filename="kvittering-rgba.png",
        content=_make_rgba_png(),
        content_type="image/png",
    )
    _upload_attachment(
        client,
        cid,
        did,
        filename="foto-rotert.jpg",
        content=_make_exif_rotated_jpeg(),
        content_type="image/jpeg",
    )
    _upload_attachment(
        client,
        cid,
        did,
        filename="ekstra.webp",
        content=_make_webp(),
        content_type="image/webp",
    )
    _upload_attachment(
        client,
        cid,
        did,
        filename="personlig-rapport.csv",
        content=b"dato,timer\n2026-03-14,8\n",
        content_type="text/csv",
    )

    issued = issue(client, cid, did)
    assert issued.status_code == 201, issued.text

    res = client.get(f"/api/v1/companies/{cid}/faktura/{did}/pdf-med-vedlegg")
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "application/pdf"
    assert f"faktura-{THIS_YEAR}-0001-med-vedlegg.pdf" in res.headers["content-disposition"]
    assert res.headers["x-merged-attachments-count"] == "4"
    assert res.headers["x-skipped-attachments-count"] == "1"

    # Never leak raw attachment filenames (possible PII) in HTTP headers.
    all_header_values = " ".join(res.headers.values()).lower()
    assert "hemlig-navn" not in all_header_values
    assert "personlig-rapport" not in all_header_values

    reader = PdfReader(io.BytesIO(res.content))
    # 1 invoice page + 2 PDF attachment pages + 3 image pages = 6 pages.
    assert len(reader.pages) == 6
    assert f"{THIS_YEAR}-0001" in (reader.pages[0].extract_text() or "")
    assert "Timeliste side 1" in (reader.pages[1].extract_text() or "")
    assert "Timeliste side 2" in (reader.pages[2].extract_text() or "")
    # Verify EXIF-rotated JPEG landed upright (120x240) via the isolated child worker.
    rot_imgs = list(reader.pages[4].images)
    assert len(rot_imgs) == 1
    assert rot_imgs[0].data is not None
    with Image.open(io.BytesIO(rot_imgs[0].data)) as embedded:
        assert embedded.size == (120, 240)
        assert not embedded.getexif()


def test_api_corrupt_pdf_attachment_skips_cleanly_without_500(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])
    cid, did = company["id"], draft["id"]

    # Starts with %PDF- so upload header sniffing accepts it, but xref/objects are broken.
    _upload_attachment(
        client,
        cid,
        did,
        filename="skadet.pdf",
        content=b"%PDF-1.4\n1 0 obj << /Broken >>\nnot-a-valid-pdf",
        content_type="application/pdf",
    )

    res = client.get(f"/api/v1/companies/{cid}/faktura/{did}/pdf-med-vedlegg")
    assert res.status_code == 200
    assert res.headers["x-merged-attachments-count"] == "0"
    assert res.headers["x-skipped-attachments-count"] == "1"
    assert len(PdfReader(io.BytesIO(res.content)).pages) == 1


def test_api_archived_primary_pdf_stays_byte_for_byte_untouched(client: TestClient) -> None:
    """Bokføringsloven § 13: merging on demand never mutates the archived invoice PDF."""
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])
    cid, did = company["id"], draft["id"]

    issued = issue(client, cid, did)
    assert issued.status_code == 201, issued.text
    voucher_id = issued.json()["voucher_id"]
    assert voucher_id is not None

    bilag_before = client.get(f"/api/v1/companies/{cid}/bilag/{voucher_id}")
    assert bilag_before.status_code == 200
    archived_att = bilag_before.json()["documents"][0]
    archived_before = client.get(f"/api/v1/companies/{cid}/dokument/{archived_att['id']}")
    assert archived_before.status_code == 200
    before_bytes = archived_before.content
    before_sha = hashlib.sha256(before_bytes).hexdigest()

    _upload_attachment(
        client,
        cid,
        did,
        filename="bilag-ekstra.pdf",
        content=_make_text_pdf(["Ekstra side"]),
        content_type="application/pdf",
    )
    _upload_attachment(
        client,
        cid,
        did,
        filename="kvittering.png",
        content=_make_rgba_png(),
        content_type="image/png",
    )

    merged = client.get(f"/api/v1/companies/{cid}/faktura/{did}/pdf-med-vedlegg")
    assert merged.status_code == 200
    assert merged.headers["x-merged-attachments-count"] == "2"
    assert len(PdfReader(io.BytesIO(merged.content)).pages) == 3

    # Archived primary PDF in the bilag archive must remain byte-for-byte identical.
    archived_after = client.get(f"/api/v1/companies/{cid}/dokument/{archived_att['id']}")
    assert archived_after.status_code == 200
    assert archived_after.content == before_bytes
    assert hashlib.sha256(archived_after.content).hexdigest() == before_sha

    # Plain GET .../pdf still returns only the 1-page invoice (not merged).
    plain_pdf = client.get(f"/api/v1/companies/{cid}/faktura/{did}/pdf")
    assert plain_pdf.status_code == 200
    assert len(PdfReader(io.BytesIO(plain_pdf.content)).pages) == 1


def test_api_cross_company_and_sibling_company_isolation_return_404(client: TestClient) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company_a = make_company(client, org_id, orgnr="910000004", name="Selskap A AS")
    company_b = make_company(client, org_id, orgnr="910000012", name="Selskap B AS")

    draft_a = create_draft(client, company_a["id"])
    _upload_attachment(
        client,
        company_a["id"],
        draft_a["id"],
        filename="vedlegg-a.pdf",
        content=_make_text_pdf(["Kun A"]),
        content_type="application/pdf",
    )

    # Owner reads under A -> 200.
    ok = client.get(f"/api/v1/companies/{company_a['id']}/faktura/{draft_a['id']}/pdf-med-vedlegg")
    assert ok.status_code == 200
    assert ok.headers["x-merged-attachments-count"] == "1"

    # Same user smuggling A's document_id through sibling company B -> 404.
    sibling_attempt = client.get(
        f"/api/v1/companies/{company_b['id']}/faktura/{draft_a['id']}/pdf-med-vedlegg"
    )
    assert sibling_attempt.status_code == 404

    # Agent key scoped to A works on A and gets 404 on sibling B.
    key_headers = agent_header(client, company_a["id"], scopes=["read"])
    assert (
        client.get(
            f"/api/v1/companies/{company_a['id']}/faktura/{draft_a['id']}/pdf-med-vedlegg",
            headers=key_headers,
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/companies/{company_b['id']}/faktura/{draft_a['id']}/pdf-med-vedlegg",
            headers=key_headers,
        ).status_code
        == 404
    )

    # Completely different account / organization -> 404.
    write(client, "POST", "/api/v1/auth/logout")
    other_session = register(client, "ola@example.no", organization_name="Annet AS")
    other_company = make_company(
        client, other_session["memberships"][0]["organization_id"], orgnr="915933149"
    )
    foreign_attempt = client.get(
        f"/api/v1/companies/{other_company['id']}/faktura/{draft_a['id']}/pdf-med-vedlegg"
    )
    assert foreign_attempt.status_code == 404


def test_api_pdf_merging_uses_isolated_subprocesses_and_skips_failed_child(
    client: TestClient,
    monkeypatch: Any,
) -> None:
    """SEC-28: build_merged_invoice_pdf never calls in-process merge_invoice_pdf for PDFs."""
    from myntos.domain.faktura import merged_pdf as merged_pdf_mod

    company = signed_in_company(client)
    draft = create_draft(client, company["id"])
    cid, did = company["id"], draft["id"]

    _upload_attachment(
        client,
        cid,
        did,
        filename="timeout-sim.pdf",
        content=_make_text_pdf(["Fails in child"]),
        content_type="application/pdf",
    )
    _upload_attachment(
        client,
        cid,
        did,
        filename="good.pdf",
        content=_make_text_pdf(["Good child PDF"]),
        content_type="application/pdf",
    )

    # Guarantee the legacy in-process pypdf merge helper no longer exists.
    assert not hasattr(merged_pdf_mod, "merge_invoice_pdf")

    real_stage = merged_pdf_mod._stage_pdf_isolated
    stage_calls: list[int] = []

    async def _wrapped_stage(content: bytes, *, remaining_pages: int) -> tuple[bytes, int] | None:
        stage_calls.append(len(content))
        if len(stage_calls) == 1:
            return None  # Simulate child timeout/OOM on first PDF attachment.
        return await real_stage(content, remaining_pages=remaining_pages)

    monkeypatch.setattr(merged_pdf_mod, "_stage_pdf_isolated", _wrapped_stage)

    res = client.get(f"/api/v1/companies/{cid}/faktura/{did}/pdf-med-vedlegg")
    assert res.status_code == 200, res.text
    assert len(stage_calls) == 2
    assert res.headers["x-merged-attachments-count"] == "1"
    assert res.headers["x-skipped-attachments-count"] == "1"
    reader = PdfReader(io.BytesIO(res.content))
    assert len(reader.pages) == 2
    assert "Good child PDF" in (reader.pages[1].extract_text() or "")
