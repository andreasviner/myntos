"""Tests for composite multi-line booking of Mottatt (incoming email / upload) documents."""

from __future__ import annotations

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from tests.conftest import register, write
from tests.test_mottak_email import PDF_BYTES, create_company

ORGNR = "910000012"
THIS_YEAR = utc_now().year
BOOK_DATE = f"{THIS_YEAR}-05-10"


def _upload_mail(client: TestClient, company_id: int, filename: str = "tollpass.pdf") -> int:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/last-opp",
        files=[("files", (filename, PDF_BYTES, "application/pdf"))],
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()[0]["id"])


def _create_supplier(client: TestClient, company_id: int, name: str = "Posten Bring AS") -> int:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": name},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def test_mail_book_paid_composite_customs_invoice(client: TestClient) -> None:
    """A customs/freight bill with import VAT + freight books as one composite voucher."""
    session = register(client, "mottak-comp@example.com")
    org_id = session["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, orgnr=ORGNR, name="Import AS")["id"]
    supplier_id = _create_supplier(client, company_id)
    mail_id = _upload_mail(client, company_id)

    book_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_id}/bokfor",
        json={
            "occurred_on": BOOK_DATE,
            "description": "Posten Bring AS, fortolling og utlegg innførselsmva",
            "payment_method": "bank",
            "party_id": supplier_id,
            "lines": [
                {
                    "type_code": "mva_innforsel",
                    "gross_amount": "844.00",
                    "tax_code": "14",
                    "description": "Utlagt innførselsmva",
                },
                {
                    "type_code": "annen_kostnad",
                    "gross_amount": "280.00",
                    "tax_code": "1",
                    "description": "Fortollingsgebyr",
                },
            ],
        },
    )
    assert book_resp.status_code == 201, book_resp.text
    detail = book_resp.json()
    assert detail["status"] == "bokfort"
    assert detail["voucher_id"] is not None
    assert detail["supplier_invoice_id"] is None

    entries = client.get(f"/api/v1/companies/{company_id}/cashflow").json()
    posted = next(e for e in entries if e["id"] == detail["voucher_id"])
    assert posted["type_code"] == "sammensatt"
    assert posted["direction"] == "ut"
    assert posted["gross_amount"] == "1124.00"
    assert len(posted["parts"]) == 2
    assert len(posted["attachments"]) == 1
    assert posted["attachments"][0]["filename"] == "tollpass.pdf"

    by_type = {p["type_code"]: p for p in posted["parts"]}
    assert by_type["mva_innforsel"]["tax_code"] == "14"
    assert by_type["mva_innforsel"]["gross_amount"] == "844.00"
    assert by_type["mva_innforsel"]["vat_amount"] == "844.00"
    assert by_type["mva_innforsel"]["account_number"] == "2710"
    assert by_type["annen_kostnad"]["tax_code"] == "1"
    assert by_type["annen_kostnad"]["gross_amount"] == "280.00"
    assert by_type["annen_kostnad"]["vat_amount"] == "56.00"


def test_mail_book_unpaid_supplier_invoice_composite(client: TestClient) -> None:
    """Multi-line Mottatt document can also be booked onto 2400 as a supplier invoice."""
    session = register(client, "mottak-comp-ap@example.com")
    org_id = session["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, orgnr="910000020", name="Import AP AS")["id"]
    supplier_id = _create_supplier(client, company_id, "DHL Express AS")
    mail_id = _upload_mail(client, company_id, "dhl-faktura.pdf")

    book_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_id}/bokfor",
        json={
            "occurred_on": BOOK_DATE,
            "due_date": f"{THIS_YEAR}-05-24",
            "description": "DHL Express AS, faktura 9001",
            "party_id": supplier_id,
            "as_supplier_invoice": True,
            "invoice_number": "9001",
            "lines": [
                {"type_code": "mva_innforsel", "gross_amount": "500.00", "tax_code": "14"},
                {"type_code": "annen_kostnad", "gross_amount": "250.00", "tax_code": "1"},
            ],
        },
    )
    assert book_resp.status_code == 201, book_resp.text
    detail = book_resp.json()
    assert detail["status"] == "bokfort"
    assert detail["voucher_id"] is not None
    assert detail["supplier_invoice_id"] is not None

    ap_resp = client.get(
        f"/api/v1/companies/{company_id}/leverandorfakturaer/{detail['supplier_invoice_id']}"
    )
    assert ap_resp.status_code == 200, ap_resp.text
    ap_data = ap_resp.json()
    assert ap_data["gross_amount"] == "750.00"
    assert ap_data["vat_total"] == "550.00"


def test_mail_book_validates_missing_amount_or_single_line(client: TestClient) -> None:
    """Single-line requests still require gross_amount; lines requires at least 2 entries."""
    session = register(client, "mottak-comp-val@example.com")
    org_id = session["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, orgnr="910000039", name="Validering AS")["id"]
    mail_id = _upload_mail(client, company_id)

    missing_amount = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_id}/bokfor",
        json={"type_code": "annen_kostnad", "occurred_on": BOOK_DATE},
    )
    assert missing_amount.status_code == 422

    too_few_lines = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_id}/bokfor",
        json={
            "occurred_on": BOOK_DATE,
            "lines": [{"type_code": "annen_kostnad", "gross_amount": "250.00"}],
        },
    )
    assert too_few_lines.status_code == 422
