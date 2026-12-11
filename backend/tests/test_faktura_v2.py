"""Invoicing Suite v2 end-to-end tests: discounts, partial credit notes, English PDFs,
company logo embedding, and recurring invoice templates.
"""

from __future__ import annotations

import io
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader

from myntos.domain.faktura.models import RecurringInterval
from myntos.domain.faktura.recurring import advance_date
from tests.conftest import agent_header, join_company, register, write
from tests.test_faktura_api import create_draft, issue, make_company, signed_in_company
from tests.test_faktura_ehf_validation import assert_valid, ehf_of


def _make_png_bytes(width: int = 120, height: int = 40, *, rgba: bool = True) -> bytes:
    mode = "RGBA" if rgba else "RGB"
    color: tuple[int, ...] = (20, 90, 160, 200) if rgba else (20, 90, 160)
    image = Image.new(mode, (width, height), color)
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(width: int = 160, height: int = 60) -> bytes:
    image = Image.new("RGB", (width, height), (30, 110, 70))
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _make_webp_bytes(width: int = 140, height: int = 70, *, rgba: bool = True) -> bytes:
    mode = "RGBA" if rgba else "RGB"
    color: tuple[int, ...] = (15, 138, 104, 210) if rgba else (15, 138, 104)
    image = Image.new(mode, (width, height), color)
    buf = io.BytesIO()
    image.save(buf, format="WEBP")
    return buf.getvalue()


def _create_customer(
    client: TestClient,
    company_id: int,
    *,
    name: str = "Nordic Buyer AS",
    orgnr: str = "915933149",
    invoice_language: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "party_type": "kunde",
        "name": name,
        "orgnr": orgnr,
        "address_line": "Storgata 10",
        "postal_code": "0155",
        "city": "Oslo",
    }
    if invoice_language is not None:
        payload["invoice_language"] = invoice_language
    resp = write(client, "POST", f"/api/v1/companies/{company_id}/parties", json=payload)
    assert resp.status_code == 201, resp.text
    result: dict[str, Any] = resp.json()
    return result


# --- Discounts & Custom Product Revenue Account ---------------------------------------


def test_document_percentage_discount_agrees_across_api_voucher_pdf_and_ehf(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(
        client,
        cid,
        document_discount_percent="10",
        lines=[
            {
                "description": "Konsulentbistand",
                "quantity": "10",
                "unit_price": "1000.00",
                "tax_code": "3",
                "discount_percent": "10",  # line net = 9000.00
                "income_account_number": "3000",
            },
            {
                "description": "Serveringsvarer",
                "quantity": "2",
                "unit_price": "500.00",
                "tax_code": "31",  # line net = 1000.00
            },
            {
                "description": "Gratis prøve",
                "quantity": "1",
                "unit_price": "200.00",
                "tax_code": "3",
                "discount_percent": "100",  # 100% discounted line -> net 0.00
            },
        ],
    )
    assert draft["line_total"] == "10000.00"
    assert draft["allowance_total"] == "1000.00"
    assert draft["net_total"] == "9000.00"
    # 25% bucket: 9000 - 900 = 8100 -> VAT 2025.00
    # 15% bucket: 1000 - 100 = 900 -> VAT 135.00
    assert draft["vat_total"] == "2160.00"
    assert draft["gross_total"] == "11160.00"

    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    doc = issued.json()

    # Check ledger voucher balances to exact øre and matches API totals.
    year = date.fromisoformat(doc["issue_date"]).year
    journal = client.get(f"/api/v1/companies/{cid}/bilag?aar={year}&journal=SALG").json()
    voucher = next(v for v in journal["vouchers"] if v["id"] == doc["voucher_id"])
    debits = sum((Decimal(line["debit"]) for line in voucher["lines"]), Decimal("0.00"))
    credits = sum((Decimal(line["credit"]) for line in voucher["lines"]), Decimal("0.00"))
    assert debits == credits == Decimal("11160.00")
    vat_line = next(line for line in voucher["lines"] if line["account_number"] == "2700")
    assert Decimal(vat_line["credit"]) == Decimal("2160.00")

    # EHF passes full UBL 2.1 XSD + CEN EN 16931 + Peppol BIS Billing 3.0 Schematron.
    xml = ehf_of(client, cid, doc["id"])
    assert '<cbc:AllowanceTotalAmount currencyID="NOK">1000.00</cbc:AllowanceTotalAmount>' in xml
    assert "<cbc:MultiplierFactorNumeric>10</cbc:MultiplierFactorNumeric>" in xml
    assert_valid(xml)

    # PDF renders and includes document discount line.
    pdf_resp = client.get(f"/api/v1/companies/{cid}/faktura/{doc['id']}/pdf")
    assert pdf_resp.status_code == 200
    text = "\n".join(
        page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_resp.content)).pages
    )
    assert "Fakturarabatt (10 %)" in text
    assert "11 160,00" in text


def test_document_fixed_amount_discount_and_validation_refusals(client: TestClient) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    # Fixed NOK discount allocated across 3 VAT rates with tricky prime numbers -> exact øre.
    draft = create_draft(
        client,
        cid,
        document_discount_amount="100.00",
        lines=[
            {"description": "Tjeneste A", "quantity": "1", "unit_price": "333.33", "tax_code": "3"},
            {"description": "Mat B", "quantity": "1", "unit_price": "333.33", "tax_code": "31"},
            {
                "description": "Transport C",
                "quantity": "1",
                "unit_price": "333.34",
                "tax_code": "33",
            },
        ],
    )
    assert draft["line_total"] == "1000.00"
    assert draft["allowance_total"] == "100.00"
    assert draft["net_total"] == "900.00"

    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    xml = ehf_of(client, cid, issued.json()["id"])
    assert '<cbc:AllowanceTotalAmount currencyID="NOK">100.00</cbc:AllowanceTotalAmount>' in xml
    assert_valid(xml)

    # Cannot combine percent and fixed amount document discount.
    both = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "buyer_name": "Kunde AS",
            "document_discount_percent": "10",
            "document_discount_amount": "50.00",
            "lines": [
                {"description": "Vare", "quantity": "1", "unit_price": "500.00", "tax_code": "3"}
            ],
        },
    )
    assert both.status_code == 422
    assert both.json()["code"] == "invalid_discount"

    # Fixed discount exceeding line sum is refused.
    too_large = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "buyer_name": "Kunde AS",
            "document_discount_amount": "600.00",
            "lines": [
                {"description": "Vare", "quantity": "1", "unit_price": "500.00", "tax_code": "3"}
            ],
        },
    )
    assert too_large.status_code == 422
    assert too_large.json()["code"] == "invalid_discount"


# --- Partial Kreditnota Lifecycle -----------------------------------------------------


def test_partial_credit_note_settlement_cap_ehf_and_reminder_principal(client: TestClient) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    today = date.today()

    draft = create_draft(
        client,
        cid,
        delivery_date=(today - timedelta(days=20)).isoformat(),
        due_date=(today - timedelta(days=10)).isoformat(),
        lines=[
            {
                "description": "Rådgivning",
                "quantity": "10",
                "unit_price": "1000.00",
                "tax_code": "3",
            },
            {"description": "Reise", "quantity": "1", "unit_price": "2000.00", "tax_code": "3"},
        ],
    )
    inv = issue(client, cid, draft["id"]).json()
    assert inv["gross_total"] == "15000.00"
    assert inv["remaining_creditable"] == "15000.00"

    # Partial credit note #1: credit the 2000 ex VAT (2500 gross) travel line.
    cn1_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={
            "note": "Delkreditering av reiseutlegg",
            "lines": [
                {"description": "Reise", "quantity": "1", "unit_price": "2000.00", "tax_code": "3"}
            ],
        },
    )
    assert cn1_resp.status_code == 201, cn1_resp.text
    cn1 = cn1_resp.json()
    assert cn1["document_type"] == "kreditnota"
    assert cn1["gross_total"] == "2500.00"
    assert cn1["credits_document_id"] == inv["id"]

    # Partial credit note EHF carries BillingReference and validates against XSD + Schematron.
    cn1_xml = ehf_of(client, cid, cn1["id"])
    assert "<cac:BillingReference>" in cn1_xml
    assert_valid(cn1_xml)

    # Original invoice reflects partial credit and reduced open balance (12 500 kr).
    refreshed = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}").json()
    assert refreshed["credited_amount"] == "2500.00"
    assert refreshed["remaining_creditable"] == "12500.00"
    assert refreshed["credited_by_document_ids"] == [cn1["id"]]
    assert refreshed["payment_state"] == "ubetalt"
    assert refreshed["outstanding"] == "12500.00"

    # Reminder eligibility uses reduced uncredited principal (12 500 kr, not 15 000 kr).
    rem_overview = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer").json()
    assert rem_overview["eligibility"]["remaining_principal"] == "12500.00"
    assert rem_overview["eligibility"]["outstanding"] == "12500.00"

    # Full 1-click credit after a partial credit is refused (would exceed remaining).
    full_after_partial = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={},
    )
    assert full_after_partial.status_code == 422
    assert full_after_partial.json()["code"] == "credit_exceeds_invoice"

    # Partial credit exceeding remaining 12 500 kr is refused.
    over_credit = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={
            "lines": [
                {
                    "description": "For mye",
                    "quantity": "1",
                    "unit_price": "10001.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert over_credit.status_code == 422
    assert over_credit.json()["code"] == "credit_exceeds_invoice"

    # Paying more than remaining 12 500 kr is refused.
    overpay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger",
        json={"paid_on": today.isoformat(), "amount": "13000.00", "payment_method": "bank"},
    )
    assert overpay.status_code == 422
    assert overpay.json()["code"] == "payment_exceeds_outstanding"

    # Paying exact remaining 12 500 kr settles the invoice cleanly as BETALT.
    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger",
        json={"paid_on": today.isoformat(), "amount": "12500.00", "payment_method": "bank"},
    )
    assert paid.status_code == 201, paid.text
    assert paid.json()["payment_state"] == "betalt"
    assert paid.json()["outstanding"] == "0.00"


def test_multiple_partial_credits_summing_to_full_mark_invoice_kreditert(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(
        client,
        cid,
        lines=[
            {"description": "Prosjekt", "quantity": "1", "unit_price": "8000.00", "tax_code": "3"}
        ],
    )
    inv = issue(client, cid, draft["id"]).json()
    assert inv["gross_total"] == "10000.00"

    cn1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={
            "lines": [
                {"description": "Del 1", "quantity": "1", "unit_price": "3200.00", "tax_code": "3"}
            ]
        },
    )
    assert cn1.status_code == 201
    cn2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={
            "lines": [
                {"description": "Del 2", "quantity": "1", "unit_price": "4800.00", "tax_code": "3"}
            ]
        },
    )
    assert cn2.status_code == 201

    final_inv = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}").json()
    assert final_inv["credited_amount"] == "10000.00"
    assert final_inv["remaining_creditable"] == "0.00"
    assert final_inv["credited_by_document_ids"] == [cn1.json()["id"], cn2.json()["id"]]
    assert final_inv["payment_state"] == "kreditert"

    # A third credit note once remaining == 0 returns 409 already_credited.
    cn3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={
            "lines": [
                {"description": "Ekstra", "quantity": "1", "unit_price": "10.00", "tax_code": "3"}
            ]
        },
    )
    assert cn3.status_code == 409
    assert cn3.json()["code"] == "already_credited"


# --- English Invoice PDF & Company Logo -----------------------------------------------


def test_english_invoice_pdf_inherits_party_language_and_keeps_norwegian_legal_markings(
    client: TestClient,
) -> None:
    session = register(client, email="en-pdf@example.com")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(
        client,
        org_id,
        orgnr="910000004",
        name="Nordic Tech AS",
        address_line="Karl Johans gate 1",
        postal_code="0154",
        city="Oslo",
        vat_registered=True,
        in_foretaksregisteret=True,
        organisation_form="AS",
        bank_account="15062033158",
    )
    cid = company["id"]
    customer = _create_customer(client, cid, name="London Client Ltd", invoice_language="en")

    # Creating a draft for this customer without explicit language inherits "en".
    draft = create_draft(client, cid, party_id=customer["id"], buyer_name=None, buyer_orgnr=None)
    assert draft["language"] == "en"
    inv = issue(client, cid, draft["id"]).json()

    pdf_resp = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}/pdf")
    assert pdf_resp.status_code == 200
    assert "invoice-" in pdf_resp.headers["content-disposition"].lower()
    text = "\n".join(
        page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_resp.content)).pages
    )
    assert "INVOICE" in text
    assert "Invoice no." in text
    assert "Bill to" in text
    assert "Total due" in text
    assert "Account number" in text
    # Mandatory Norwegian § 5-1 legal disclosures remain verbatim.
    assert "Org.nr. 910000004 MVA" in text
    assert "Foretaksregisteret" in text

    # English credit note inherits "en".
    cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={},
    ).json()
    assert cn["language"] == "en"
    cn_pdf = client.get(f"/api/v1/companies/{cid}/faktura/{cn['id']}/pdf")
    cn_text = "\n".join(
        page.extract_text() or "" for page in PdfReader(io.BytesIO(cn_pdf.content)).pages
    )
    assert "CREDIT NOTE" in cn_text
    assert "Total credited" in cn_text

    # Unsupported language refused.
    bad_lang = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={"buyer_name": "Kunde", "language": "de"},
    )
    assert bad_lang.status_code == 422
    assert bad_lang.json()["code"] == "invalid_language"


def test_company_logo_upload_validation_pdf_embedding_and_delete(client: TestClient) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    # Initially no logo -> 404.
    assert client.get(f"/api/v1/companies/{cid}/faktura/logo").status_code == 404
    initial_co = client.get("/api/v1/companies").json()[0]
    assert initial_co["has_logo"] is False
    assert initial_co["logo_version"] is None

    # Reject non-image bytes and oversized uploads (> 2 MB).
    bad_file = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/logo",
        files={"file": ("logo.txt", b"not an image", "text/plain")},
    )
    assert bad_file.status_code == 422
    assert bad_file.json()["code"] == "invalid_logo"

    too_big = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/logo",
        files={
            "file": ("big.png", b"\x89PNG\r\n\x1a\n" + b"0" * (2 * 1024 * 1024 + 1024), "image/png")
        },
    )
    assert too_big.status_code == 422
    assert too_big.json()["code"] == "invalid_logo"

    # Upload transparent PNG -> normalised baseline JPEG embedded in invoice PDF.
    png_bytes = _make_png_bytes(180, 60, rgba=True)
    uploaded = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/logo",
        files={"file": ("logo.png", png_bytes, "image/png")},
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["has_logo"] is True
    v1 = uploaded.json()["logo_version"]
    assert isinstance(v1, str) and len(v1) == 12
    assert uploaded.json()["content_type"] == "image/jpeg"
    assert uploaded.json()["width_px"] == 180
    assert uploaded.json()["height_px"] == 60

    fetched = client.get(f"/api/v1/companies/{cid}/faktura/logo")
    assert fetched.status_code == 200
    assert fetched.content.startswith(b"\xff\xd8\xff")
    co_after_v1 = client.get("/api/v1/companies").json()[0]
    assert co_after_v1["has_logo"] is True
    assert co_after_v1["logo_version"] == v1

    # Draft & issued PDFs embed the logo Image XObject cleanly and parse in pypdf.
    draft = create_draft(client, cid)
    inv = issue(client, cid, draft["id"]).json()
    pdf_resp = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}/pdf")
    assert pdf_resp.status_code == 200
    assert b"/Subtype /Image" in pdf_resp.content
    assert b"/Filter /DCTDecode" in pdf_resp.content
    reader = PdfReader(io.BytesIO(pdf_resp.content))
    assert len(reader.pages) == 1
    assert len(reader.pages[0].images) == 1

    # Payment reminder (purring) PDF also embeds the uploaded company logo.
    today = date.today()
    overdue_draft = create_draft(
        client,
        cid,
        issue_date=(today - timedelta(days=30)).isoformat(),
        delivery_date=(today - timedelta(days=30)).isoformat(),
        due_date=(today - timedelta(days=16)).isoformat(),
    )
    overdue_inv = issue(client, cid, overdue_draft["id"]).json()
    reminder = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{overdue_inv['id']}/purringer",
        json={
            "kind": "betalingspaminnelse",
            "sent_date": today.isoformat(),
            "new_due_date": (today + timedelta(days=14)).isoformat(),
            "fee_amount": "0.00",
            "include_interest": False,
        },
    )
    assert reminder.status_code == 201, reminder.text
    reminder_id = reminder.json()["id"]
    rem_pdf = client.get(
        f"/api/v1/companies/{cid}/faktura/{overdue_inv['id']}/purringer/{reminder_id}/pdf"
    )
    assert rem_pdf.status_code == 200
    assert b"/Subtype /Image" in rem_pdf.content
    assert len(PdfReader(io.BytesIO(rem_pdf.content)).pages[0].images) == 1

    # Replace with transparent WebP -> updates logo_version.
    replaced_webp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/logo",
        files={"file": ("logo.webp", _make_webp_bytes(140, 70, rgba=True), "image/webp")},
    )
    assert replaced_webp.status_code == 200, replaced_webp.text
    v2 = replaced_webp.json()["logo_version"]
    assert isinstance(v2, str) and v2 != v1
    assert replaced_webp.json()["width_px"] == 140
    assert replaced_webp.json()["height_px"] == 70

    # Replace with JPEG and then delete.
    replaced = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/logo",
        files={"file": ("logo.jpg", _make_jpeg_bytes(200, 80), "image/jpeg")},
    )
    assert replaced.status_code == 200
    assert replaced.json()["width_px"] == 200
    v3 = replaced.json()["logo_version"]
    assert isinstance(v3, str) and v3 != v2

    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/faktura/logo")
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/companies/{cid}/faktura/logo").status_code == 404
    co_after_del = client.get("/api/v1/companies").json()[0]
    assert co_after_del["has_logo"] is False
    assert co_after_del["logo_version"] is None


def test_multi_company_selector_logos_endpoint_and_isolation(client: TestClient) -> None:
    """``GET /api/v1/companies/logos`` serves only the caller's open companies with logos."""
    # Another user's company with a logo — must NEVER be visible to our user.
    stranger_session = register(client, "stranger@example.no", full_name="Fremmed Eier")
    stranger_org = stranger_session["memberships"][0]["organization_id"]
    stranger_company = make_company(client, stranger_org, orgnr="915933149", name="Hemmelig AS")
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{stranger_company['id']}/faktura/logo",
            files={"file": ("s.png", _make_png_bytes(100, 50), "image/png")},
        ).status_code
        == 200
    )

    # Our multi-company owner: 3 companies (2 with logos, 1 without).
    owner_session = register(client, "multi@example.no", full_name="Flerselskap Eier")
    org_id = owner_session["memberships"][0]["organization_id"]
    c1 = make_company(client, org_id, orgnr="910000004", name="Alfa AS")
    c2 = make_company(client, org_id, orgnr="910000012", name="Beta AS")
    c3 = make_company(client, org_id, orgnr="910000020", name="Gamma AS")

    u1 = write(
        client,
        "PUT",
        f"/api/v1/companies/{c1['id']}/faktura/logo",
        files={"file": ("alfa.png", _make_png_bytes(120, 60), "image/png")},
    )
    assert u1.status_code == 200
    u2 = write(
        client,
        "PUT",
        f"/api/v1/companies/{c2['id']}/faktura/logo",
        files={"file": ("beta.webp", _make_webp_bytes(100, 100), "image/webp")},
    )
    assert u2.status_code == 200

    # Unfiltered batch fetch returns c1 and c2 only (c3 has no logo, stranger omitted).
    batch = client.get("/api/v1/companies/logos")
    assert batch.status_code == 200, batch.text
    logos_by_id = {item["company_id"]: item for item in batch.json()["logos"]}
    assert set(logos_by_id) == {c1["id"], c2["id"]}
    assert logos_by_id[c1["id"]]["logo_version"] == u1.json()["logo_version"]
    assert logos_by_id[c1["id"]]["data_url"].startswith("data:image/jpeg;base64,")
    assert logos_by_id[c2["id"]]["logo_version"] == u2.json()["logo_version"]
    assert logos_by_id[c2["id"]]["data_url"].startswith("data:image/jpeg;base64,")

    # Filtered request including stranger's ID and non-existent ID silently omits them.
    filtered = client.get(
        f"/api/v1/companies/logos?company_ids={c2['id']},{c3['id']},{stranger_company['id']},999999"
    )
    assert filtered.status_code == 200
    assert [item["company_id"] for item in filtered.json()["logos"]] == [c2["id"]]

    # /klienter carries has_logo + logo_version for each company.
    klienter_resp = client.get("/api/v1/klienter")
    assert klienter_resp.status_code == 200
    klienter_by_id = {row["company_id"]: row for row in klienter_resp.json()["clients"]}
    assert klienter_by_id[c1["id"]]["has_logo"] is True
    assert klienter_by_id[c1["id"]]["logo_version"] == u1.json()["logo_version"]
    assert klienter_by_id[c3["id"]]["has_logo"] is False
    assert klienter_by_id[c3["id"]]["logo_version"] is None

    # Agent keys are single-company only and must be refused on /companies/logos.
    headers = agent_header(client, c1["id"])
    refused = client.get("/api/v1/companies/logos", headers=headers)
    assert refused.status_code == 403
    assert refused.json()["code"] == "not_for_agent_keys"

    # An employee (`ansatt`) may read their employer's logo via /companies/logos.
    join_company(client, c1["id"], email="ansatt-logo@example.no", role="ansatt")
    emp_logos = client.get("/api/v1/companies/logos")
    assert emp_logos.status_code == 200
    assert [item["company_id"] for item in emp_logos.json()["logos"]] == [c1["id"]]


# --- Recurring Invoice Templates (faste fakturaer) ------------------------------------


def test_recurring_calendar_date_advancement() -> None:
    assert advance_date(date(2026, 1, 31), RecurringInterval.MAANEDLIG) == date(2026, 2, 28)
    assert advance_date(date(2024, 1, 31), RecurringInterval.MAANEDLIG) == date(2024, 2, 29)
    assert advance_date(date(2026, 1, 31), RecurringInterval.KVARTALSVIS) == date(2026, 4, 30)
    assert advance_date(date(2026, 8, 31), RecurringInterval.HALVAARLIG) == date(2027, 2, 28)
    assert advance_date(date(2024, 2, 29), RecurringInterval.AARLIG) == date(2025, 2, 28)


def test_recurring_invoice_crud_draft_generation_end_date_and_due_batch(client: TestClient) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    customer = _create_customer(client, cid, name="Abonnent AS")
    today = date.today()

    # Create a due monthly template ending right after its first run.
    due_tpl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Månedlig drift",
            "interval": "maanedlig",
            "next_issue_date": (today - timedelta(days=2)).isoformat(),
            "end_date": (today + timedelta(days=5)).isoformat(),
            "payment_terms_days": 21,
            "language": "en",
            "lines": [
                {
                    "description": "Monthly hosting",
                    "quantity": "1",
                    "unit_code": "MON",
                    "unit_price": "2000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert due_tpl.status_code == 201, due_tpl.text
    t1 = due_tpl.json()
    assert t1["active"] is True
    assert t1["language"] == "en"

    # Create a future quarterly template (not due yet).
    future_tpl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Kvartalsvis lisens",
            "interval": "kvartalsvis",
            "next_issue_date": (today + timedelta(days=30)).isoformat(),
            "lines": [
                {
                    "description": "Lisens",
                    "quantity": "1",
                    "unit_code": "EA",
                    "unit_price": "4000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert future_tpl.status_code == 201
    t2 = future_tpl.json()

    # Generate all due drafts: creates ONLY 1 draft (for t1), leaves t2 untouched.
    batch = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/generer-forfalte")
    assert batch.status_code == 201, batch.text
    results = batch.json()
    assert len(results) == 1
    draft = results[0]["draft"]
    updated_t1 = results[0]["template"]

    # Always an editable draft, never auto-issued or sent over Peppol.
    assert draft["status"] == "utkast"
    assert draft["document_number"] is None
    assert draft["has_ehf"] is False
    assert draft["ehf_sending"] is None
    assert draft["language"] == "en"
    assert draft["gross_total"] == "2500.00"
    assert draft["due_date"] == (today - timedelta(days=2) + timedelta(days=21)).isoformat()

    # Because next_issue_date moved past end_date, t1 auto-deactivated!
    assert updated_t1["active"] is False
    assert updated_t1["last_generated_at"] is not None

    # Generating again from deactivated template is refused.
    again = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/{t1['id']}/generer")
    assert again.status_code == 422
    assert again.json()["code"] == "invalid_recurring_invoice"

    # Manual generate on active future template advances next_issue_date by 3 months.
    gen2 = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/{t2['id']}/generer")
    assert gen2.status_code == 201
    expected_next = advance_date(today + timedelta(days=30), RecurringInterval.KVARTALSVIS)
    assert gen2.json()["template"]["next_issue_date"] == expected_next.isoformat()

    # PATCH and DELETE work cleanly.
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faste-fakturaer/{t2['id']}",
        json={"title": "Oppdatert lisens", "payment_terms_days": 30},
    )
    assert patched.status_code == 200
    assert patched.json()["title"] == "Oppdatert lisens"
    assert patched.json()["payment_terms_days"] == 30

    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/faste-fakturaer/{t2['id']}")
    assert deleted.status_code == 204

    # Viewer cannot mutate recurring templates.
    join_company(client, cid, email="viewer-rec@example.com", role="viewer")
    assert client.get(f"/api/v1/companies/{cid}/faste-fakturaer").status_code == 200
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/generer-forfalte"
        ).status_code
        == 403
    )
