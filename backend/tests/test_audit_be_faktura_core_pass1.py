"""Regression tests for be-faktura-core Pass 1 audit fixes."""

from __future__ import annotations

import io
import subprocess
import sys
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from myntos.domain.faktura import _logo_worker, compliance, ehf, kid, logo, pdf
from myntos.domain.faktura.errors import InvalidLogoError
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocumentLine
from myntos.domain.faktura.pdf.canvas import _Page, masthead
from myntos.domain.faktura.pdf.metrics import _number, _pdf_string
from myntos.domain.faktura.vat import clean_decimal
from tests.conftest import write
from tests.test_faktura_api import create_draft, draft_payload, issue, signed_in_company
from tests.test_faktura_domain import TODAY, make_document, make_line
from tests.test_faktura_ehf_validation import Validator


def test_decimal_overflow_bounds_return_domain_422_not_500(client: TestClient) -> None:
    """Unbounded Decimal inputs must be rejected cleanly with domain 422s, never 500."""
    company = signed_in_company(client)
    cid = company["id"]

    for label, line_override in [
        ("huge_product", {"quantity": "10000000000", "unit_price": "100000000000000000000"}),
        ("huge_quantity", {"quantity": "10000000000000", "unit_price": "1"}),
        ("huge_price", {"quantity": "1", "unit_price": "10000000000000"}),
        ("huge_net", {"quantity": "10000000", "unit_price": "10000000"}),
    ]:
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura",
            json=draft_payload(lines=[{"description": label, "tax_code": "3", **line_override}]),
        )
        assert res.status_code == 422, (label, res.status_code, res.text)
        assert res.json()["code"] == "invalid_line"

    huge_fx = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(currency_code="EUR", exchange_rate="10000000000000000000000000"),
    )
    assert huge_fx.status_code == 422, huge_fx.text
    assert huge_fx.json()["code"] == "invalid_exchange_rate"

    huge_discount_empty_lines = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(lines=[], document_discount_amount="1000000000000000000000000000"),
    )
    assert huge_discount_empty_lines.status_code == 422, huge_discount_empty_lines.text
    assert huge_discount_empty_lines.json()["code"] == "invalid_discount"

    draft = create_draft(client, cid)
    issued = issue(client, cid, draft["id"]).json()
    huge_payment = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "1000000000000000000000000000000"},
    )
    assert huge_payment.status_code == 422, huge_payment.text
    assert huge_payment.json()["code"] == "invalid_amount"

    assert clean_decimal(Decimal("1e30")) == Decimal("1e30")


def test_buyer_orgnr_normalization_validation_and_inline_patch(client: TestClient) -> None:
    """Spaced orgnr normalizes to 9 digits; invalid orgnr returns 422; inline PATCH works."""
    company = signed_in_company(client)
    cid = company["id"]

    spaced = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(buyer_orgnr="910 000 012"),
    )
    assert spaced.status_code == 201, spaced.text
    assert spaced.json()["buyer_orgnr"] == "910000012"

    bad_orgnr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(buyer_orgnr="notanorg"),
    )
    assert bad_orgnr.status_code == 422, bad_orgnr.text
    assert bad_orgnr.json()["code"] == "invalid_orgnr"

    bad_mod11 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(buyer_orgnr="987654321"),
    )
    assert bad_mod11.status_code == 422, bad_mod11.text
    assert bad_mod11.json()["code"] == "invalid_orgnr"

    blank_orgnr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(buyer_orgnr="   "),
    )
    assert blank_orgnr.status_code == 201, blank_orgnr.text
    draft_id = blank_orgnr.json()["id"]
    assert blank_orgnr.json()["buyer_orgnr"] is None

    # Updating only buyer_orgnr and buyer_address_line on an inline draft without
    # re-sending buyer_name must apply the update rather than silently dropping it.
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft_id}",
        json={"buyer_orgnr": "910 000 012", "buyer_address_line": "  Nyveien 7  "},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["buyer_orgnr"] == "910000012"
    assert patched.json()["buyer_address_line"] == "Nyveien 7"
    assert patched.json()["buyer_name"] == "Kunde AS"


def test_compliance_non_sales_tax_code_and_whitespace_fields() -> None:
    """compliance.check reports invalid input VAT codes and rejects whitespace-only fields."""
    bad_line = SalesDocumentLine(
        line_no=1,
        description="Kjøp",
        quantity=Decimal("1"),
        unit_code="EA",
        unit_price=Decimal("100.00"),
        discount_rate=Decimal("0"),
        tax_code="1",
        tax_rate=Decimal("0.25"),
        income_account_number="3000",
        net_amount=Decimal("100.00"),
        vat_amount=Decimal("25.00"),
    )
    doc = make_document(
        lines=[bad_line],
        buyer_orgnr="   ",
        buyer_address_line="   ",
        buyer_postal_code="   ",
        seller_in_foretaksregisteret=True,
        seller_address_line="   ",
        delivery_place="   ",
    )
    violations = compliance.check(doc, today=TODAY)
    fields = {v.field for v in compliance.blocking(violations)}
    assert "lines[1].tax_code" in fields
    assert "buyer_address_line" in fields
    assert "seller_address_line" in fields
    assert "delivery_place" in fields
    assert "lines" not in fields


def test_ehf_strips_whitespace_and_control_chars_for_peppol_r008() -> None:
    """Whitespace-only fields and control-char attachment descriptions never emit empty elements."""
    doc = make_document(
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0001",
        issue_date=TODAY,
        buyer_reference="   ",
        order_reference="   ",
        sales_order_reference="   ",
        project_reference="   ",
        buyer_address_line="   ",
        delivery_place="   ",
        payment_reference="   ",
        note="   ",
        lines=[make_line()],
    )
    att = ehf.EhfAttachment(
        id="\x00",
        filename="vedlegg\x00.pdf",
        mime_type="application/pdf",
        content=b"%PDF-1.4\n%%EOF",
        description="\x00\x01  ",
    )
    xml = ehf.render(doc, attachments=[att])
    validator = Validator()
    fatals = [f for f in validator.validate(xml) if f.fatal]
    assert fatals == []

    # CSV sniffing rejects >64 leading spaces before HTML/script and late control chars.
    padded_html = (b" " * 80) + b"<script>alert(1)</script>"
    assert ehf.sniff_ehf_attachment_type(padded_html, "data.csv") is None
    late_ctrl = (b"a,b\n" * 1500) + b"\x07bad\n"
    assert ehf.sniff_ehf_attachment_type(late_ctrl, "data.csv") is None
    assert ehf.sniff_ehf_attachment_type(b"a,b\n1,2\n", "data.csv") == ehf.CSV_CONTENT_TYPE


def test_kid_rejects_non_ascii_digits_and_handles_24_digit_mod11(client: TestClient) -> None:
    """Non-ASCII digits never crash is_valid; 24-digit MOD11 bases always stay valid MOD11."""
    assert kid.is_valid("²³") is False
    assert kid.is_valid_for_modulus("²³", "mod10") is False
    assert kid.is_valid_for_modulus("²³", "mod11") is False
    assert kid.is_valid("١٢٣٤٥") is False

    for suffix in range(100):
        doc_no = "1" + "0" * 14 + f"{suffix:02d}"[-1]
        generated = kid.build(
            doc_no,
            issue_date=TODAY,
            kid_format="dato_faktura",
            kid_length=None,
            modulus="mod11",
        )
        assert len(generated) <= kid.MAX_LENGTH
        assert kid.is_valid_for_modulus(generated, "mod11"), (doc_no, generated)

    company = signed_in_company(client)
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura",
        json=draft_payload(payment_reference="²³", payment_reference_auto=False),
    )
    assert res.status_code == 201, res.text
    assert any(v["field"] == "payment_reference" for v in res.json()["violations"])


def test_logo_worker_and_merged_pdf_safety_bounds() -> None:
    """Logo worker enforces edge/size caps, restores MAX_IMAGE_PIXELS, and bounds stdin."""
    prev_limit = Image.MAX_IMAGE_PIXELS
    with pytest.raises(ValueError, match="byte limit"):
        _logo_worker.normalize_logo_bytes(b"")
    with pytest.raises(ValueError, match="byte limit"):
        _logo_worker.normalize_logo_bytes(b"\x89PNG" + b"0" * (_logo_worker._MAX_INPUT_BYTES + 1))

    # Extreme aspect-ratio PNG (10001 x 1): under 16M pixels, rejected by _MAX_EDGE_PX.
    wide = Image.new("RGB", (_logo_worker._MAX_EDGE_PX + 1, 1), (255, 0, 0))
    buf = io.BytesIO()
    wide.save(buf, format="PNG")
    with pytest.raises(ValueError, match="dimensions out of bounds"):
        _logo_worker.normalize_logo_bytes(buf.getvalue())
    assert prev_limit == Image.MAX_IMAGE_PIXELS

    # Fake SOF marker placed after Start-Of-Scan (0xDA) must not be trusted.
    fake_after_sos = b"\xff\xd8\xff\xda\x00\x04\x00\x00\xff\xc0\x00\x0b\x08\x00\x10\x00\x10\x01"
    with pytest.raises(InvalidLogoError):
        logo.jpeg_dimensions(fake_after_sos)

    # _logo_worker CLI rejects oversized stdin cleanly.
    proc = subprocess.run(
        [sys.executable, "-I", "-m", "myntos.domain.faktura._logo_worker"],
        input=b"x" * (_logo_worker._MAX_INPUT_BYTES + 10),
        capture_output=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 1


def test_number_series_unseparated_collision_and_credit_note_no_gap_on_refusal(
    client: TestClient,
) -> None:
    """Switching to unseparated YYYYNNNN blocks collisions; failed credit notes leave no gap."""
    company = signed_in_company(client)
    cid = company["id"]

    # Switch to sequential and issue 20260002.
    set_seq = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "sequential", "next_number": 20260002},
    )
    assert set_seq.status_code == 200, set_seq.text

    draft1 = create_draft(client, cid, issue_date=TODAY.isoformat())
    inv1 = issue(client, cid, draft1["id"]).json()
    assert inv1["document_number"] == "20260002"

    # Switching to unseparated year_sequence at 1 would collide on the 2nd invoice (20260002).
    bad_switch = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={
            "number_format": "year_sequence",
            "year": TODAY.year,
            "year_separator": "",
            "sequence_digits": 4,
            "next_number": 1,
        },
    )
    assert bad_switch.status_code == 409, bad_switch.text
    assert bad_switch.json()["code"] == "number_series_conflict"

    # Failed partial credit note (exceeding invoice total) must NOT advance the number series.
    before = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").json()["document_number"]
    too_big_credit = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv1['id']}/kreditnota",
        json={
            "lines": [
                {
                    "description": "For stor kreditering",
                    "quantity": "999",
                    "unit_price": "1500.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert too_big_credit.status_code == 422, too_big_credit.text
    assert too_big_credit.json()["code"] == "credit_exceeds_invoice"
    after = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").json()["document_number"]
    assert after == before

    # Foreign-currency partial credit note converting to 0.00 NOK fails with domain 422 (not 500).
    fx_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(
            currency_code="JPY",
            exchange_rate="0.07000000",
            lines=[
                {"description": "Tjeneste", "quantity": "100", "unit_price": "10", "tax_code": "52"}
            ],
        ),
    )
    assert fx_draft.status_code == 201, fx_draft.text
    fx_inv = issue(client, cid, fx_draft.json()["id"]).json()
    before_fx = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").json()[
        "document_number"
    ]
    tiny_fx_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{fx_inv['id']}/kreditnota",
        json={
            "lines": [
                {
                    "description": "Øreavrunding",
                    "quantity": "1",
                    "unit_price": "0.05",
                    "tax_code": "52",
                }
            ]
        },
    )
    assert tiny_fx_cn.status_code == 422, tiny_fx_cn.text
    assert tiny_fx_cn.json()["code"] == "invalid_line"
    after_fx = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").json()["document_number"]
    assert after_fx == before_fx

    # Out-of-range year on neste-nummer returns 422 invalid_invoice_date.
    bad_preview_date = client.get(
        f"/api/v1/companies/{cid}/faktura/neste-nummer", params={"on": "0001-01-01"}
    )
    assert bad_preview_date.status_code == 422, bad_preview_date.text
    assert bad_preview_date.json()["code"] == "invalid_invoice_date"


def test_pdf_control_char_escaping_negative_zero_and_narrow_masthead() -> None:
    """PDF strings strip control bytes, _number avoids -0, and narrow mastheads stay bounded."""
    encoded = _pdf_string("Linje 1\r\nLinje 2\t(ok)\x00\\slutt")
    assert b"\n" not in encoded
    assert b"\r" not in encoded
    assert b"\x00" not in encoded
    assert encoded == b"(Linje 1 Linje 2 \\(ok\\)\\\\slutt)"
    assert _number(-0.001) == b"0"

    # Narrow clear_of must not explode into 1-char-per-line vertical overflow.
    sample_logo = logo.LogoImage(jpeg_bytes=b"\xff\xd8\xff\xd9", width_px=132, height_px=36)
    page = _Page()
    next_y = masthead(page, "Nordmann Consulting AS", logo=sample_logo, size=15, clear_of=200.0)
    assert next_y > 650.0

    # Draft test-company PDF renders validly with is_test=True.
    doc = make_document(
        status=InvoiceStatus.UTKAST,
        document_type=DocumentType.FAKTURA,
        lines=[make_line(description="Linje\nmed\rkontroll\x00tegn")],
    )
    raw_pdf = pdf.render(doc, is_test=True)
    assert raw_pdf.startswith(b"%PDF-1.4")
    assert b"\x00" not in raw_pdf
