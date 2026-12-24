"""Quotes and order confirmations (tilbud og ordrebekreftelse) domain, PDF, and API tests."""

from __future__ import annotations

import io
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader

from tests.conftest import agent_header, join_company, register, write
from tests.test_faktura_api import make_company


def _setup_company(
    client: TestClient,
    *,
    email: str = "tilbud@example.com",
    vat_registered: bool = True,
    first_financial_year: int | None = None,
) -> dict[str, object]:
    session = register(client, email=email)
    org_id = session["memberships"][0]["organization_id"]
    overrides: dict[str, object] = {"vat_registered": vat_registered}
    if first_financial_year is not None:
        overrides["first_financial_year"] = first_financial_year
    return make_company(client, org_id, **overrides)


def _sample_png_bytes() -> bytes:
    image = Image.new("RGB", (120, 40), color=(24, 92, 68))
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def test_quote_crud_sequential_numbering_filters_and_zero_ledger_impact(
    client: TestClient,
) -> None:
    company = _setup_company(client, first_financial_year=(date.today() - timedelta(days=20)).year)
    cid = company["id"]

    # Register a customer with English invoice language default and a product.
    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Nordic Design AS",
            "orgnr": "915933149",
            "address_line": "Karl Johans gate 10",
            "postal_code": "0154",
            "city": "Oslo",
            "invoice_language": "en",
        },
    )
    assert customer.status_code == 201, customer.text
    party_id = customer.json()["id"]

    product = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={
            "name": "Rådgivningstime",
            "unit": "time",
            "unit_price": "1500.00",
            "tax_code": "3",
        },
    )
    assert product.status_code == 201, product.text
    product_id = product.json()["id"]

    today = date.today()
    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "party_id": party_id,
            "buyer_reference": "Kari Prosjekt",
            "issue_date": today.isoformat(),
            "valid_until": (today + timedelta(days=14)).isoformat(),
            "intro_text": "Takk for hyggelig samtale. Her er vårt tilbud.",
            "terms_text": "Betalingsbetingelser: 14 dager netto etter levering.",
            "lines": [
                {
                    "product_id": product_id,
                    "description": "Rådgivningstime",
                    "quantity": "10",
                    "unit": "time",
                    "unit_price": "1500.00",
                    "discount_percent": "10",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert first.status_code == 201, first.text
    q1 = first.json()
    assert q1["quote_number"] == "T-1"
    assert q1["kind"] == "tilbud"
    assert q1["status"] == "utkast"
    assert q1["language"] == "en"  # Inherited from party.invoice_language
    assert q1["buyer_name"] == "Nordic Design AS"
    assert q1["buyer_orgnr"] == "915933149"
    assert q1["is_expired"] is False
    # 10 * 1500 * 0.9 = 13 500.00 net, 25 % VAT = 3 375.00, gross = 16 875.00
    assert q1["line_total"] == "13500.00"
    assert q1["net_total"] == "13500.00"
    assert q1["vat_total"] == "3375.00"
    assert q1["gross_total"] == "16875.00"
    assert q1["lines"][0]["product_id"] == product_id

    # Create a second quote that is already past valid_until (manual buyer, Norwegian).
    past = today - timedelta(days=20)
    expired_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "kind": "tilbud",
            "buyer_name": "Fjord Verksted AS",
            "issue_date": past.isoformat(),
            "valid_until": (today - timedelta(days=2)).isoformat(),
            "language": "nb",
            "lines": [
                {
                    "description": "Serviceavtale",
                    "quantity": "1",
                    "unit": "stk",
                    "unit_price": "4000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert expired_res.status_code == 201, expired_res.text
    q2 = expired_res.json()
    assert q2["quote_number"] == "T-2"
    assert q2["is_expired"] is True

    # Filters: search, status=utlopt, kind.
    searched = client.get(f"/api/v1/companies/{cid}/tilbud", params={"sok": "Fjord"}).json()
    assert [item["id"] for item in searched] == [q2["id"]]

    expired_list = client.get(f"/api/v1/companies/{cid}/tilbud", params={"status": "utlopt"}).json()
    assert [item["id"] for item in expired_list] == [q2["id"]]

    # Update draft quote lines and intro text.
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/tilbud/{q1['id']}",
        json={
            "intro_text": "Oppdatert innledning",
            "document_discount_percent": "5",
        },
    )
    assert patched.status_code == 200, patched.text
    q1_updated = patched.json()
    assert q1_updated["intro_text"] == "Oppdatert innledning"
    assert q1_updated["allowance_total"] == "675.00"  # 5 % of 13 500
    assert q1_updated["net_total"] == "12825.00"
    assert q1_updated["vat_total"] == "3206.25"
    assert q1_updated["gross_total"] == "16031.25"

    # Mark q1 as sent -> records sent_at, blocks deletion, posts zero ledger vouchers.
    sent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{q1['id']}/status",
        json={"status": "sendt"},
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sendt"
    assert sent.json()["sent_at"] is not None

    del_sent = write(client, "DELETE", f"/api/v1/companies/{cid}/tilbud/{q1['id']}")
    assert del_sent.status_code == 409
    assert del_sent.json()["code"] == "quote_not_deletable"

    # Draft q2 can be deleted cleanly.
    del_draft = write(client, "DELETE", f"/api/v1/companies/{cid}/tilbud/{q2['id']}")
    assert del_draft.status_code == 204

    # Zero accounting vouchers created anywhere in the ledger.
    vouchers = client.get(f"/api/v1/companies/{cid}/bilag", params={"aar": today.year}).json()[
        "vouchers"
    ]
    assert vouchers == []


def test_quote_lifecycle_promote_to_order_and_one_click_convert_exact_ore(
    client: TestClient,
) -> None:
    company = _setup_company(client, email="convert@example.com")
    cid = company["id"]

    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Bergen Havn AS",
            "orgnr": "915933149",
            "address_line": "Bryggen 5",
            "postal_code": "5003",
            "city": "Bergen",
        },
    )
    assert customer.status_code == 201, customer.text
    party_id = customer.json()["id"]

    # Mixed VAT buckets (25 %, 15 %, 0 %) + fixed NOK document discount to verify
    # largest-remainder bucket allocation matches faktura_service.create_draft to the øre.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "party_id": party_id,
            "buyer_reference": "PO-9981",
            "language": "en",
            "document_discount_amount": "100.00",
            "terms_text": "Net 14 days",
            "lines": [
                {
                    "description": "Utvikling",
                    "quantity": "3.5",
                    "unit": "time",
                    "unit_price": "1333.33",
                    "discount_percent": "7.5",
                    "tax_code": "3",
                },
                {
                    "description": "Lunsjservering",
                    "quantity": "4",
                    "unit": "stk",
                    "unit_price": "249.50",
                    "discount_percent": "0",
                    "tax_code": "31",
                },
                {
                    "description": "Fagbøker",
                    "quantity": "2",
                    "unit": "stk",
                    "unit_price": "399.00",
                    "discount_percent": "0",
                    "tax_code": "5",
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    quote = created.json()

    # Promote tilbud -> ordrebekreftelse with delivery date.
    delivery = (date.today() + timedelta(days=7)).isoformat()
    promoted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{quote['id']}/status",
        json={"status": "ordrebekreftelse", "delivery_date": delivery},
    )
    assert promoted.status_code == 200, promoted.text
    order = promoted.json()
    assert order["kind"] == "ordrebekreftelse"
    assert order["status"] == "akseptert"
    assert order["accepted_at"] is not None
    assert order["delivery_date"] == delivery

    # 1-click convert to draft sales invoice.
    converted = write(client, "POST", f"/api/v1/companies/{cid}/tilbud/{quote['id']}/til-faktura")
    assert converted.status_code == 201, converted.text
    body = converted.json()
    assert body["quote"]["status"] == "fakturert"
    assert body["quote"]["converted_invoice_id"] == body["invoice_id"]
    assert body["invoice_status"] == "utkast"

    # Fetch the actual draft SalesDocument from /faktura/{id} and compare every øre.
    invoice_res = client.get(f"/api/v1/companies/{cid}/faktura/{body['invoice_id']}")
    assert invoice_res.status_code == 200, invoice_res.text
    invoice = invoice_res.json()
    assert invoice["status"] == "utkast"
    assert invoice["party_id"] == party_id
    assert invoice["buyer_reference"] == "PO-9981"
    # Our quote number is our sales order reference (BT-14), never the buyer's
    # PO (BT-13): a buyer matching on POs would find no order called «T-1».
    assert invoice["order_reference"] is None
    assert invoice["sales_order_reference"] == "T-1"
    assert invoice["delivery_date"] == delivery
    assert invoice["language"] == "en"
    assert invoice["document_discount_amount"] == "100.00"
    assert invoice["line_total"] == order["line_total"]
    assert invoice["allowance_total"] == order["allowance_total"]
    assert invoice["net_total"] == order["net_total"]
    assert invoice["vat_total"] == order["vat_total"]
    assert invoice["gross_total"] == order["gross_total"]
    assert invoice["lines"][0]["unit_code"] == "HUR"
    assert Decimal(invoice["lines"][0]["discount_percent"]) == Decimal("7.5")

    # Double conversion is strictly refused with 409 quote_already_invoiced.
    again = write(client, "POST", f"/api/v1/companies/{cid}/tilbud/{quote['id']}/til-faktura")
    assert again.status_code == 409
    assert again.json()["code"] == "quote_already_invoiced"

    # Editing or transitioning after conversion is refused.
    patch_after = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/tilbud/{quote['id']}",
        json={"intro_text": "For sent"},
    )
    assert patch_after.status_code == 409
    assert patch_after.json()["code"] == "quote_not_editable"

    status_after = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{quote['id']}/status",
        json={"status": "avslatt"},
    )
    assert status_after.status_code == 409
    assert status_after.json()["code"] == "invalid_quote_transition"

    # Still zero posted vouchers because conversion creates a draft invoice only.
    assert (
        client.get(f"/api/v1/companies/{cid}/bilag", params={"aar": date.today().year}).json()[
            "vouchers"
        ]
        == []
    )


def test_quote_pdf_rendering_norwegian_english_logo_and_multipage(client: TestClient) -> None:
    company = _setup_company(client, email="pdf-tilbud@example.com")
    cid = company["id"]

    # Upload a company logo through the existing logo endpoint.
    logo_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/logo",
        files={"file": ("logo.png", _sample_png_bytes(), "image/png")},
    )
    assert logo_res.status_code == 200, logo_res.text

    today = date.today()
    nb_quote = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "kind": "tilbud",
            "buyer_name": "Åsane Blåbær & Øl AS",
            "buyer_orgnr": "915933149",
            "buyer_address_line": "Løvstakkveien 12",
            "buyer_postal_code": "5055",
            "buyer_city": "Bergen",
            "buyer_reference": "Ola Nordmann",
            "issue_date": today.isoformat(),
            "valid_until": (today + timedelta(days=10)).isoformat(),
            "language": "nb",
            "document_discount_percent": "10",
            "intro_text": "Her er tilbud på levering av utstyr med æ, ø og å.",
            "terms_text": "Tilbudet er gyldig i 10 dager fra tilbudsdato.",
            "lines": [
                {
                    "description": "Tappekran i børstet stål",
                    "quantity": "2",
                    "unit": "stk",
                    "unit_price": "2500.00",
                    "discount_percent": "5",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert nb_quote.status_code == 201, nb_quote.text
    nb_id = nb_quote.json()["id"]

    nb_pdf_res = client.get(f"/api/v1/companies/{cid}/tilbud/{nb_id}/pdf")
    assert nb_pdf_res.status_code == 200
    assert nb_pdf_res.headers["content-type"].startswith("application/pdf")
    assert 'filename="tilbud-T-1.pdf"' in nb_pdf_res.headers["content-disposition"]
    assert b"/Subtype /Image" in nb_pdf_res.content
    assert b"/Filter /DCTDecode" in nb_pdf_res.content

    nb_reader = PdfReader(io.BytesIO(nb_pdf_res.content))
    nb_text = "\n".join(page.extract_text() or "" for page in nb_reader.pages)
    assert "TILBUD" in nb_text
    assert "T-1" in nb_text
    assert "Åsane Blåbær & Øl AS" in nb_text
    assert "Gyldig til" in nb_text
    assert "Tappekran i børstet stål" in nb_text
    assert "Totalt inkl. mva" in nb_text
    assert "Tilbudet er gyldig i 10 dager" in nb_text

    # English multi-page order confirmation (38 lines).
    en_lines = [
        {
            "description": f"Deliverable item {idx}",
            "quantity": "1",
            "unit": "stk",
            "unit_price": "100.00",
            "tax_code": "3",
        }
        for idx in range(1, 39)
    ]
    en_order = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "kind": "ordrebekreftelse",
            "buyer_name": "Oslo Marine Ltd",
            "delivery_date": (today + timedelta(days=5)).isoformat(),
            "language": "en",
            "terms_text": "Standard delivery terms apply.",
            "lines": en_lines,
        },
    )
    assert en_order.status_code == 201, en_order.text
    en_id = en_order.json()["id"]

    en_pdf_res = client.get(f"/api/v1/companies/{cid}/tilbud/{en_id}/pdf")
    assert en_pdf_res.status_code == 200
    assert 'filename="order-confirmation-T-2.pdf"' in en_pdf_res.headers["content-disposition"]
    en_reader = PdfReader(io.BytesIO(en_pdf_res.content))
    assert len(en_reader.pages) >= 2
    en_text = "\n".join(page.extract_text() or "" for page in en_reader.pages)
    assert "ORDER CONFIRMATION" in en_text
    assert "Oslo Marine Ltd" in en_text
    assert "Total incl. VAT" in en_text
    assert "Terms and conditions" in en_text


def test_quote_validation_declined_conversion_permissions_and_approval_target(
    client: TestClient,
) -> None:
    session = register(client, email="val-tilbud@example.com")
    org_id = session["memberships"][0]["organization_id"]
    company_a = make_company(client, org_id, orgnr="910000004", name="Tilbud A AS")
    company_b = make_company(client, org_id, orgnr="910000012", name="Tilbud B AS")
    cid_a = company_a["id"]
    cid_b = company_b["id"]

    # Product belonging to company B cannot be referenced from company A.
    prod_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/produkter",
        json={"name": "Hemmelig produkt", "unit_price": "500.00"},
    )
    assert prod_b.status_code == 201
    cross_prod = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/tilbud",
        json={
            "buyer_name": "Kunde AS",
            "lines": [
                {
                    "product_id": prod_b.json()["id"],
                    "description": "Kuppet",
                    "quantity": "1",
                    "unit_price": "500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert cross_prod.status_code == 404
    assert cross_prod.json()["code"] == "product_not_found"

    # Mutually exclusive document discounts refused with 422 invalid_quote.
    both_disc = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/tilbud",
        json={
            "buyer_name": "Kunde AS",
            "document_discount_percent": "10",
            "document_discount_amount": "50.00",
            "lines": [
                {
                    "description": "Test",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert both_disc.status_code == 422
    assert both_disc.json()["code"] == "invalid_quote"

    # valid_until earlier than issue_date refused.
    bad_dates = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/tilbud",
        json={
            "buyer_name": "Kunde AS",
            "issue_date": "2026-05-10",
            "valid_until": "2026-05-01",
        },
    )
    assert bad_dates.status_code == 422
    assert bad_dates.json()["code"] == "invalid_quote"

    # Quote with no lines cannot be converted to an invoice.
    empty_q = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/tilbud",
        json={"buyer_name": "Tom Kunde AS"},
    )
    assert empty_q.status_code == 201
    empty_convert = write(
        client, "POST", f"/api/v1/companies/{cid_a}/tilbud/{empty_q.json()['id']}/til-faktura"
    )
    assert empty_convert.status_code == 422
    assert empty_convert.json()["code"] == "invalid_quote"

    # Declined quote cannot be converted to an invoice or promoted to order confirmation.
    q_with_line = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/tilbud",
        json={
            "buyer_name": "Avslått Kunde AS",
            "lines": [
                {
                    "description": "Tjeneste",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert q_with_line.status_code == 201
    qid = q_with_line.json()["id"]
    declined = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/tilbud/{qid}/status",
        json={"status": "avslatt"},
    )
    assert declined.status_code == 200
    assert declined.json()["declined_at"] is not None

    conv_declined = write(client, "POST", f"/api/v1/companies/{cid_a}/tilbud/{qid}/til-faktura")
    assert conv_declined.status_code == 409
    assert conv_declined.json()["code"] == "invalid_quote_transition"

    # Agent key with approval_scopes=("write",) holds status transition and resolves quote target.
    header = agent_header(client, cid_a, scopes=("read",), approval_scopes=("write",))
    held = client.post(
        f"/api/v1/companies/{cid_a}/tilbud/{empty_q.json()['id']}/status",
        json={"status": "sendt"},
        headers=header,
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]
    detail = client.get(f"/api/v1/companies/{cid_a}/godkjenninger/{approval_id}").json()
    assert detail["label"] == "oppdatere status på tilbud"
    assert any("Tilbud T-1 til Tom Kunde AS" in line for line in detail["target"])

    # Viewer can read and download PDF but cannot mutate.
    join_company(client, cid_a, email="viewer-tilbud@example.com", role="viewer")
    assert client.get(f"/api/v1/companies/{cid_a}/tilbud").status_code == 200
    assert client.get(f"/api/v1/companies/{cid_a}/tilbud/{qid}/pdf").status_code == 200
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid_a}/tilbud",
            json={"buyer_name": "Ikke lov"},
        ).status_code
        == 403
    )


def test_quote_erasure_creates_no_tombstone(client: TestClient) -> None:
    session = register(client, email="erase-tilbud@example.com")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(client, org_id, orgnr="910000004", name="Slettbar Tilbud AS")
    cid = company["id"]

    # Add a second owner so company stays alive when the creator erases their account.
    second_owner = join_company(client, cid, email="owner2-tilbud@example.com", role="owner")
    assert second_owner is not None

    # Create a quote as owner2, then verify erasure plan says keeps_name=False.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={"buyer_name": "Engangskunde AS"},
    )
    assert created.status_code == 201, created.text

    plan = client.get("/api/v1/account/erasure")
    assert plan.status_code == 200, plan.text
    assert plan.json()["keeps_name"] is False


def test_quote_inherits_private_customer_and_converts_to_private_invoice(
    client: TestClient,
) -> None:
    """Item 5: quote to a private customer inherits buyer_is_business=False into invoice."""
    company = _setup_company(
        client,
        email="priv-tilbud@example.com",
        first_financial_year=date.today().year,
    )
    cid = company["id"]

    priv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Kari Privatperson",
            "is_business": False,
            "address_line": "Skogveien 3",
            "postal_code": "0255",
            "city": "Oslo",
        },
    ).json()
    assert priv["is_business"] is False

    biz = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Firma AS",
            "orgnr": "915933149",
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
        },
    ).json()

    # Omitting buyer_is_business inherits False from private customer.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "party_id": priv["id"],
            "lines": [
                {
                    "description": "Maling av stue",
                    "quantity": "1",
                    "unit_price": "4000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    quote = created.json()
    assert quote["buyer_is_business"] is False

    # Converting quote to draft invoice keeps buyer_is_business=False.
    conv = write(client, "POST", f"/api/v1/companies/{cid}/tilbud/{quote['id']}/til-faktura")
    assert conv.status_code == 201, conv.text
    inv_id = conv.json()["invoice_id"]
    inv = client.get(f"/api/v1/companies/{cid}/faktura/{inv_id}").json()
    assert inv["buyer_is_business"] is False

    # Switching party_id via PATCH from business -> private updates buyer_is_business.
    biz_quote = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={"party_id": biz["id"]},
    ).json()
    assert biz_quote["buyer_is_business"] is True

    switched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/tilbud/{biz_quote['id']}",
        json={"party_id": priv["id"]},
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["buyer_is_business"] is False


def test_expired_quote_revives_on_valid_until_extension_and_declined_reopens(
    client: TestClient,
) -> None:
    """Item S4: extending valid_until revives utlopt quotes; avslatt/utlopt can reopen."""
    company = _setup_company(
        client,
        email="s4-tilbud@example.com",
        first_financial_year=date.today().year,
    )
    cid = company["id"]
    today = date.today()

    # 1. Sent quote marked utlopt -> extending valid_until restores sendt.
    sent_q = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "buyer_name": "Utløpt Sendt AS",
            "issue_date": (today - timedelta(days=20)).isoformat(),
            "valid_until": (today - timedelta(days=5)).isoformat(),
        },
    ).json()
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/tilbud/{sent_q['id']}/status",
            json={"status": "sendt"},
        ).status_code
        == 200
    )
    expired = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{sent_q['id']}/status",
        json={"status": "utlopt"},
    ).json()
    assert expired["status"] == "utlopt"

    revived = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/tilbud/{sent_q['id']}",
        json={"valid_until": (today + timedelta(days=14)).isoformat()},
    )
    assert revived.status_code == 200, revived.text
    assert revived.json()["status"] == "sendt"
    assert revived.json()["is_expired"] is False

    # 2. Unsent draft marked utlopt -> extending valid_until restores utkast.
    draft_q = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "buyer_name": "Utløpt Utkast AS",
            "issue_date": (today - timedelta(days=10)).isoformat(),
            "valid_until": (today - timedelta(days=1)).isoformat(),
        },
    ).json()
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{draft_q['id']}/status",
        json={"status": "utlopt"},
    )
    revived_draft = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/tilbud/{draft_q['id']}",
        json={"valid_until": today.isoformat()},
    )
    assert revived_draft.status_code == 200, revived_draft.text
    assert revived_draft.json()["status"] == "utkast"

    # 3. Declined quote can be reopened as utkast, clearing declined_at.
    declined = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{draft_q['id']}/status",
        json={"status": "avslatt"},
    ).json()
    assert declined["status"] == "avslatt"
    assert declined["declined_at"] is not None

    reopened = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{draft_q['id']}/status",
        json={"status": "utkast"},
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["status"] == "utkast"
    assert reopened.json()["declined_at"] is None

    # 4. Accepted quote cannot be reopened to utkast.
    accepted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{draft_q['id']}/status",
        json={"status": "akseptert"},
    )
    assert accepted.status_code == 200
    bad_reopen = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{draft_q['id']}/status",
        json={"status": "utkast"},
    )
    assert bad_reopen.status_code == 409
    assert bad_reopen.json()["code"] == "invalid_quote_transition"


def test_quote_numbering_retries_on_concurrent_unique_collision(
    client: TestClient, monkeypatch: object
) -> None:
    """Item S2: transient uq_quote_company_number IntegrityError retries cleanly."""
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.ext.asyncio import AsyncSession

    company = _setup_company(client, email="s2-tilbud@example.com")
    cid = company["id"]

    # Create T-1 normally first.
    q1 = write(client, "POST", f"/api/v1/companies/{cid}/tilbud", json={"buyer_name": "Kunde 1"})
    assert q1.status_code == 201
    assert q1.json()["quote_number"] == "T-1"

    # Simulate a concurrent writer winning T-2 on the first flush attempt.
    original_flush = AsyncSession.flush
    injected = {"done": False}

    async def flaky_flush(self: AsyncSession, objects: object = None) -> None:
        if not injected["done"] and any(
            getattr(obj, "quote_number", None) == "T-2" for obj in self.new
        ):
            injected["done"] = True
            raise IntegrityError(
                "INSERT INTO quote",
                {},
                Exception("UNIQUE constraint failed: quote.company_id, quote.quote_number"),
            )
        await original_flush(self, objects)  # type: ignore[arg-type]

    monkeypatch.setattr(AsyncSession, "flush", flaky_flush)  # type: ignore[attr-defined]

    q2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "buyer_name": "Kunde 2",
            "lines": [
                {
                    "description": "Linje",
                    "quantity": "1",
                    "unit_price": "500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert q2.status_code == 201, q2.text
    assert injected["done"] is True
    assert q2.json()["quote_number"] == "T-2"
    assert len(q2.json()["lines"]) == 1
