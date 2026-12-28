"""End-to-end tests for international bank accounts, pain.001 BIC/country/currency,
and full party/invoice/quote address, country, and language support.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date

from fastapi.testclient import TestClient

from myntos.domain.bank.pain001 import PAIN001_NAMESPACE
from tests.conftest import join_company, write
from tests.test_cashflow_api import signed_in_company

VALID_NORWEGIAN_ACCOUNT = "15062033158"
VALID_NORWEGIAN_IBAN = "NO9386011117947"
VALID_GERMAN_IBAN = "DE89370400440532013000"
VALID_NORWEGIAN_BIC = "DNBANOKKXXX"
VALID_GERMAN_BIC = "COBADEFFXXX"


def test_party_country_address_and_language_roundtrip(client: TestClient) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Nordic Export GmbH",
            "address_line": "Alexanderplatz 1",
            "postal_code": "10178",
            "city": "Berlin",
            "country": "de",
            "invoice_language": "en",
        },
    )
    assert created.status_code == 201, created.text
    party = created.json()
    assert party["address_line"] == "Alexanderplatz 1"
    assert party["postal_code"] == "10178"
    assert party["city"] == "Berlin"
    assert party["country"] == "DE"
    assert party["invoice_language"] == "en"

    # Fetching a single party and listing parties both return country and invoice_language.
    fetched = client.get(f"/api/v1/companies/{cid}/parties/{party['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["country"] == "DE"
    assert fetched.json()["invoice_language"] == "en"

    # Partial PATCH without country/invoice_language preserves existing values.
    kept = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party['id']}",
        json={
            "name": "Nordic Export GmbH",
            "address_line": "Unter den Linden 10",
            "postal_code": "10117",
            "city": "Berlin",
        },
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["address_line"] == "Unter den Linden 10"
    assert kept.json()["country"] == "DE"
    assert kept.json()["invoice_language"] == "en"

    # Full PATCH updates orgnr, address, country, and invoice_language.
    updated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party['id']}",
        json={
            "name": "Nordic Export AB",
            "orgnr": None,
            "address_line": "Kungsgatan 5",
            "postal_code": "11143",
            "city": "Stockholm",
            "country": "se",
            "invoice_language": "nb",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Nordic Export AB"
    assert updated.json()["address_line"] == "Kungsgatan 5"
    assert updated.json()["country"] == "SE"
    assert updated.json()["invoice_language"] == "nb"


def test_party_rejects_invalid_country_code(client: TestClient) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    bad_create = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Ugyldig Land AS", "country": "SWE"},
    )
    assert bad_create.status_code == 422
    assert bad_create.json()["code"] == "invalid_country_code"

    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Test Leverandør"},
    ).json()
    assert party["country"] == "NO"

    bad_update = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party['id']}",
        json={"name": "Test Leverandør", "country": "12"},
    )
    assert bad_update.status_code == 422
    assert bad_update.json()["code"] == "invalid_country_code"


def test_manual_invoice_and_quote_buyer_country_and_pdf(client: TestClient) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    # Add bank account with IBAN and BIC, then verify update and clear behavior.
    acct_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": VALID_NORWEGIAN_ACCOUNT,
            "label": "Valutakonto",
            "iban": VALID_NORWEGIAN_IBAN,
            "bic": VALID_NORWEGIAN_BIC,
        },
    )
    assert acct_resp.status_code == 201, acct_resp.text
    bank_acct = acct_resp.json()["bank_accounts"][0]
    assert bank_acct["iban"] == VALID_NORWEGIAN_IBAN
    assert bank_acct["bic"] == VALID_NORWEGIAN_BIC

    # Create a manual draft invoice with foreign buyer_country="SE".
    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "buyer_name": "Svenska Kunden AB",
            "buyer_address_line": "Drottninggatan 1",
            "buyer_postal_code": "11151",
            "buyer_city": "Stockholm",
            "buyer_country": "se",
            "buyer_is_business": False,
            "delivery_date": date.today().isoformat(),
            "delivery_place": "Stockholm",
            "language": "en",
            "lines": [
                {
                    "description": "Consulting",
                    "quantity": "2",
                    "unit_price": "1000.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert draft_resp.status_code == 201, draft_resp.text
    draft = draft_resp.json()
    assert draft["buyer_country"] == "SE"
    assert draft["seller_iban"] == VALID_NORWEGIAN_IBAN
    assert draft["seller_bic"] == VALID_NORWEGIAN_BIC

    # Update buyer_country via PATCH on the manual draft.
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"buyer_country": "gb"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["buyer_country"] == "GB"

    # Invalid buyer_country returns 422 invalid_country_code.
    invalid_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "buyer_name": "Feil Land",
            "buyer_country": "NOR",
            "lines": [
                {
                    "description": "Test",
                    "quantity": "1",
                    "unit_price": "100.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert invalid_draft.status_code == 422
    assert invalid_draft.json()["code"] == "invalid_country_code"

    # Rendered invoice PDF includes the English country name for GB and seller IBAN/BIC.
    pdf_resp = client.get(f"/api/v1/companies/{cid}/faktura/{draft['id']}/pdf")
    assert pdf_resp.status_code == 200
    assert b"United Kingdom" in pdf_resp.content
    assert b"DNBANOKKXXX" in pdf_resp.content

    # Create a manual quote with buyer_country="DE", render PDF, and convert to invoice.
    quote_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "buyer_name": "Berlin Partner GmbH",
            "buyer_address_line": "Friedrichstrasse 12",
            "buyer_postal_code": "10117",
            "buyer_city": "Berlin",
            "buyer_country": "de",
            "language": "nb",
            "lines": [
                {
                    "description": "Design",
                    "quantity": "5",
                    "unit_price": "800.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert quote_resp.status_code == 201, quote_resp.text
    quote = quote_resp.json()
    assert quote["buyer_country"] == "DE"

    quote_pdf = client.get(f"/api/v1/companies/{cid}/tilbud/{quote['id']}/pdf")
    assert quote_pdf.status_code == 200
    assert b"Tyskland" in quote_pdf.content

    converted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{quote['id']}/til-faktura",
        json={},
    )
    assert converted.status_code == 201, converted.text
    inv_id = converted.json()["invoice_id"]
    converted_inv = client.get(f"/api/v1/companies/{cid}/faktura/{inv_id}")
    assert converted_inv.status_code == 200
    assert converted_inv.json()["buyer_country"] == "DE"


def test_pain001_supplier_item_bic_country_and_manual_international_payment(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    acct_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": VALID_NORWEGIAN_ACCOUNT,
            "label": "Drift",
            "iban": VALID_NORWEGIAN_IBAN,
            "bic": VALID_NORWEGIAN_BIC,
        },
    )
    assert acct_resp.status_code == 201, acct_resp.text
    source_account_id = acct_resp.json()["bank_accounts"][0]["id"]

    # Register a German supplier with country="DE".
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "leverandor",
            "name": "Berliner Lieferant GmbH",
            "address_line": "Torstrasse 99",
            "postal_code": "10119",
            "city": "Berlin",
            "country": "DE",
        },
    ).json()

    # Register an open EUR supplier invoice (without Norwegian 11-digit account).
    today = date.today().isoformat()
    bill_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "DE-2026-001",
            "invoice_date": today,
            "due_date": today,
            "currency": "EUR",
            "exchange_rate": "11.5000",
            "type_code": "kontorrekvisita",
            "gross_amount": "250.00",
            "tax_code": "0",
        },
    )
    assert bill_resp.status_code == 201, bill_resp.text
    bill = bill_resp.json()
    assert bill["supplier_country"] == "DE"

    # Stage a payment batch supplying IBAN + BIC/SWIFT on the supplier invoice and
    # a manual EUR/SEPA payment with BIC, currency, and recipient country.
    batch_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_account_id,
            "execution_date": today,
            "require_two_person_approval": False,
            "supplier_items": [
                {
                    "supplier_invoice_id": bill["id"],
                    "creditor_account": VALID_GERMAN_IBAN,
                    "creditor_bic": VALID_GERMAN_BIC,
                }
            ],
            "manual_items": [
                {
                    "item_kind": "manuell",
                    "creditor_name": "Stockholm Studio AB",
                    "creditor_account": VALID_GERMAN_IBAN,
                    "creditor_bic": VALID_GERMAN_BIC,
                    "creditor_country": "DE",
                    "currency": "EUR",
                    "amount": "100.00",
                    "remittance_info": "Project milestone",
                }
            ],
        },
    )
    assert batch_resp.status_code == 201, batch_resp.text
    batch = batch_resp.json()
    assert batch["item_count"] == 2
    supp_item = next(i for i in batch["items"] if i["supplier_invoice_id"] == bill["id"])
    assert supp_item["creditor_account"] == VALID_GERMAN_IBAN
    assert supp_item["creditor_bic"] == VALID_GERMAN_BIC
    assert supp_item["creditor_country"] == "DE"
    assert supp_item["currency"] == "EUR"

    # Approve and export pain.001.xml, checking XML elements.
    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch['id']}/godkjenn",
    )
    assert approved.status_code == 200, approved.text

    xml_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch['id']}/eksporter-pain001",
    )
    assert xml_resp.status_code == 200, xml_resp.text
    root = ET.fromstring(xml_resp.content)  # noqa: S314
    ns = {"p": PAIN001_NAMESPACE}
    bics = [el.text for el in root.findall(".//p:CdtrAgt/p:FinInstnId/p:BIC", ns)]
    countries = [el.text for el in root.findall(".//p:Cdtr/p:PstlAdr/p:Ctry", ns)]
    ibans = [el.text for el in root.findall(".//p:CdtrAcct/p:Id/p:IBAN", ns)]
    svc_lvls = [el.text for el in root.findall(".//p:PmtTpInf/p:SvcLvl/p:Cd", ns)]
    assert bics == [VALID_GERMAN_BIC, VALID_GERMAN_BIC]
    assert countries == ["DE", "DE"]
    assert ibans == [VALID_GERMAN_IBAN, VALID_GERMAN_IBAN]
    assert "SEPA" in svc_lvls

    # Invalid BIC on supplier_items is rejected with 422 invalid_payment_batch.
    bad_bic = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_account_id,
            "execution_date": today,
            "require_two_person_approval": False,
            "supplier_items": [
                {
                    "supplier_invoice_id": bill["id"],
                    "creditor_account": VALID_GERMAN_IBAN,
                    "creditor_bic": "BAD",
                }
            ],
        },
    )
    assert bad_bic.status_code == 422
    assert bad_bic.json()["code"] == "invalid_payment_batch"

    # A member without organization:manage cannot override creditor_bic (SEC-13).
    join_company(client, cid, email="member@example.no", role="member")
    member_override = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_account_id,
            "execution_date": today,
            "require_two_person_approval": True,
            "supplier_items": [
                {
                    "supplier_invoice_id": bill["id"],
                    "creditor_account": VALID_GERMAN_IBAN,
                    "creditor_bic": VALID_GERMAN_BIC,
                }
            ],
        },
    )
    assert member_override.status_code == 403


def test_ztl_domestic_payload_unwraps_norwegian_iban_to_bban_for_kid_payments() -> None:
    """Domestic NOK ZTL payloads convert a Norwegian IBAN to 11-digit BBAN so OCR/KID works."""
    from decimal import Decimal
    from types import SimpleNamespace

    from myntos.integrations.ztl_service import PaymentLineInput
    from myntos.integrations.ztl_service.payments import _build_domestic_payload

    company = SimpleNamespace(name="Test AS", orgnr="910000004")
    consent = SimpleNamespace(bic="DNBANOKK")
    source_acct = SimpleNamespace(bban="15062033158", iban=None, currency="NOK")
    item = PaymentLineInput(
        creditor_name="Leverandør AS",
        creditor_account=VALID_NORWEGIAN_IBAN,
        amount=Decimal("1250.00"),
        currency="NOK",
        due_date=date(2026, 12, 20),
        kid="5200546959",
        creditor_country="NO",
    )

    payload = _build_domestic_payload(
        company=company,  # type: ignore[arg-type]
        consent=consent,  # type: ignore[arg-type]
        source_acct=source_acct,  # type: ignore[arg-type]
        item=item,
        end_to_end_id="e2e-test-1",
    )
    assert payload["to"]["account"] == {"type": "bban", "bban": "86011117947"}
    assert payload["remittanceInformation"] == {"type": "ocr", "value": "5200546959"}
