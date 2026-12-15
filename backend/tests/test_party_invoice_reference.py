"""A customer's standing invoice reference and «Krever referanse».

Feedback from a user: their customers keep asking for an invoice to be sent
again with the PO number on it. An issued invoice cannot be edited (and from
2027 the EHF the buyer received *is* the invoice), so the fix has to land
before issue: the customer's standing reference is filled in on new drafts, and
a customer who rejects invoices without one cannot be invoiced without one.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import write
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_faktura_ehf_validation import assert_valid, ehf_of, issued_ehf

UBL_CBC = "{urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2}"
UBL_CAC = "{urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2}"


def _customer(client: TestClient, cid: int, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "party_type": "kunde",
        "name": "Innkjøp Kommune",
        "orgnr": "915933149",
        "address_line": "Rådhusgata 1",
        "postal_code": "0151",
        "city": "Oslo",
        **extra,
    }
    response = write(client, "POST", f"/api/v1/companies/{cid}/parties", json=payload)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _party_draft(client: TestClient, cid: int, party_id: int, **extra: Any) -> dict[str, Any]:
    return create_draft(client, cid, party_id=party_id, buyer_name=None, buyer_orgnr=None, **extra)


def test_reference_settings_roundtrip_and_partial_patch_keeps_them(client: TestClient) -> None:
    cid = signed_in_company(client)["id"]
    party = _customer(
        client, cid, default_buyer_reference="  Rammeavtale 2026-17  ", reference_required=True
    )
    assert party["default_buyer_reference"] == "Rammeavtale 2026-17"
    assert party["reference_required"] is True

    # An older caller that knows nothing about the fields must not wipe them.
    kept = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party['id']}",
        json={"name": "Innkjøp Kommune", "orgnr": "915933149", "postal_code": "0151"},
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["default_buyer_reference"] == "Rammeavtale 2026-17"
    assert kept.json()["reference_required"] is True

    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party['id']}",
        json={
            "name": "Innkjøp Kommune",
            "orgnr": "915933149",
            "postal_code": "0151",
            "default_buyer_reference": "   ",
            "reference_required": False,
        },
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["default_buyer_reference"] is None
    assert cleared.json()["reference_required"] is False

    listed = client.get(f"/api/v1/companies/{cid}/parties").json()
    assert listed[0]["reference_required"] is False

    # A plain customer has neither, as every customer did before the columns.
    plain = _customer(client, cid, name="Vanlig Kunde AS", orgnr=None)
    assert plain["default_buyer_reference"] is None
    assert plain["reference_required"] is False


def test_a_new_draft_inherits_the_standing_reference_unless_told_otherwise(
    client: TestClient,
) -> None:
    cid = signed_in_company(client)["id"]
    party = _customer(client, cid, default_buyer_reference="Kostnadssted 210")

    inherited = _party_draft(client, cid, party["id"])
    assert inherited["buyer_reference"] == "Kostnadssted 210"

    # Sending the key, even as null, is an answer: the form sends it when the
    # person cleared the field, and it must not come back.
    declined = _party_draft(client, cid, party["id"], buyer_reference=None)
    assert declined["buyer_reference"] is None

    typed = _party_draft(client, cid, party["id"], buyer_reference="Ola Nordmann")
    assert typed["buyer_reference"] == "Ola Nordmann"

    # A PO number on this invoice is the reference; the standing one stays out.
    with_po = _party_draft(client, cid, party["id"], order_reference="PO-4500123")
    assert with_po["buyer_reference"] is None
    assert with_po["order_reference"] == "PO-4500123"


def test_reference_required_blocks_issue_until_one_is_filled_in(client: TestClient) -> None:
    cid = signed_in_company(client)["id"]
    party = _customer(client, cid, reference_required=True)

    draft = _party_draft(client, cid, party["id"])
    blocking = [v for v in draft["violations"] if v["severity"] == "blokkerende"]
    assert [v["field"] for v in blocking] == ["buyer_reference"]
    assert blocking[0]["rule"] == "kundens krav (Krever referanse)"

    refused = issue(client, cid, draft["id"])
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invoice_not_compliant"
    # Refused before a number was spent: the draft is still a draft.
    still = client.get(f"/api/v1/companies/{cid}/faktura/{draft['id']}").json()
    assert still["status"] == "utkast"
    assert still["document_number"] is None

    # Whitespace is not a reference.
    write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"buyer_reference": "   "},
    )
    assert issue(client, cid, draft["id"]).status_code == 422

    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"order_reference": "PO-4500123"},
    )
    assert patched.status_code == 200, patched.text
    assert [v for v in patched.json()["violations"] if v["severity"] == "blokkerende"] == []

    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    assert issued.json()["order_reference"] == "PO-4500123"


def test_a_standing_reference_satisfies_reference_required(client: TestClient) -> None:
    cid = signed_in_company(client)["id"]
    party = _customer(
        client, cid, default_buyer_reference="Rammeavtale 2026-17", reference_required=True
    )
    draft = _party_draft(client, cid, party["id"])
    assert issue(client, cid, draft["id"]).status_code == 201


def test_reference_required_only_applies_to_the_customer_on_the_draft(
    client: TestClient,
) -> None:
    cid = signed_in_company(client)["id"]
    strict = _customer(client, cid, reference_required=True)
    relaxed = _customer(client, cid, name="Enkel Kunde AS", orgnr="974760673")

    draft = _party_draft(client, cid, strict["id"])
    moved = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"party_id": relaxed["id"]},
    )
    assert moved.status_code == 200, moved.text
    assert [v for v in moved.json()["violations"] if v["severity"] == "blokkerende"] == []

    back = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"party_id": strict["id"]},
    )
    assert [v["field"] for v in back.json()["violations"] if v["severity"] == "blokkerende"] == [
        "buyer_reference"
    ]

    # A typed-in buyer is nobody's customer record, and nobody's rule.
    typed = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"buyer_name": "Engangskunde AS", "buyer_orgnr": "974760673"},
    )
    assert typed.status_code == 200, typed.text
    assert typed.json()["party_id"] is None
    assert [v for v in typed.json()["violations"] if v["severity"] == "blokkerende"] == []


def test_turning_it_on_later_does_not_block_crediting_an_issued_invoice(
    client: TestClient,
) -> None:
    cid = signed_in_company(client)["id"]
    party = _customer(client, cid)
    invoice = issue(client, cid, _party_draft(client, cid, party["id"])["id"])
    assert invoice.status_code == 201, invoice.text

    write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party['id']}",
        json={
            "name": party["name"],
            "orgnr": party["orgnr"],
            "postal_code": party["postal_code"],
            "reference_required": True,
        },
    )
    credit = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice.json()['id']}/kreditnota",
        json={},
    )
    assert credit.status_code == 201, credit.text


# --- The buyer's PO, kept apart from our own numbers -----------------------------------


def _text(root: ET.Element, path: str) -> str | None:
    node = root.find(path)
    return None if node is None else node.text


def test_a_standing_po_is_inherited_with_the_standing_reference(client: TestClient) -> None:
    cid = signed_in_company(client)["id"]
    party = _customer(
        client,
        cid,
        default_buyer_reference="Ansvar 4410",
        default_order_reference="RA-2026-PO-7",
        reference_required=True,
    )
    assert party["default_order_reference"] == "RA-2026-PO-7"

    draft = _party_draft(client, cid, party["id"])
    assert draft["buyer_reference"] == "Ansvar 4410"
    assert draft["order_reference"] == "RA-2026-PO-7"

    # A PO alone satisfies «Krever referanse», and a customer may have only one.
    po_only = _customer(
        client, cid, name="Bare PO AS", orgnr="974760673", default_order_reference="4500999"
    )
    only = _party_draft(client, cid, po_only["id"])
    assert only["buyer_reference"] is None
    assert only["order_reference"] == "4500999"


def test_the_po_can_be_cleared_on_a_saved_draft(client: TestClient) -> None:
    cid = signed_in_company(client)["id"]
    draft = create_draft(client, cid, order_reference="PO-1", buyer_reference="Kari")
    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"order_reference": "", "buyer_reference": "  "},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["order_reference"] is None
    assert cleared.json()["buyer_reference"] is None


def test_our_quote_number_goes_out_as_sales_order_id_not_as_the_buyers_po(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    _, xml = issued_ehf(client, company, sales_order_reference="T-2026-0042")
    root = ET.fromstring(xml)  # noqa: S314 - our own output, not untrusted input
    # Peppol BIS Billing 3.0: "NA" when there is a sales order and no PO.
    assert _text(root, f"{UBL_CAC}OrderReference/{UBL_CBC}ID") == "NA"
    assert _text(root, f"{UBL_CAC}OrderReference/{UBL_CBC}SalesOrderID") == "T-2026-0042"
    # NA says nothing about where the invoice belongs; the buyer is told so.
    assert _text(root, f"{UBL_CBC}BuyerReference") == "Ikke oppgitt"
    assert_valid(xml)


def test_po_sales_order_and_project_all_validate_together(client: TestClient) -> None:
    company = signed_in_company(client)
    document_id, xml = issued_ehf(
        client,
        company,
        buyer_reference="Kari Nordmann",
        order_reference="4500123",
        sales_order_reference="T-2026-0042",
        project_reference="PRJ-17",
    )
    root = ET.fromstring(xml)  # noqa: S314 - our own output, not untrusted input
    assert _text(root, f"{UBL_CAC}OrderReference/{UBL_CBC}ID") == "4500123"
    assert _text(root, f"{UBL_CAC}OrderReference/{UBL_CBC}SalesOrderID") == "T-2026-0042"
    assert _text(root, f"{UBL_CAC}ProjectReference/{UBL_CBC}ID") == "PRJ-17"
    assert_valid(xml)

    # UBL's CreditNote has no ProjectReference; the credit note must still validate.
    cid = company["id"]
    credit = write(
        client, "POST", f"/api/v1/companies/{cid}/faktura/{document_id}/kreditnota", json={}
    )
    assert credit.status_code == 201, credit.text
    assert credit.json()["project_reference"] == "PRJ-17"
    credit_xml = ehf_of(client, cid, credit.json()["id"])
    assert "ProjectReference" not in credit_xml
    assert_valid(credit_xml)
