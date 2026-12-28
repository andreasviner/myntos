"""Tests for duplicate_supplier_invoice & allow_duplicate on POST mottak/epost/{id}/bokfor."""

from __future__ import annotations

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from tests.conftest import register, write
from tests.test_mottak_email import PDF_BYTES, create_company

THIS_YEAR = utc_now().year
BOOK_DATE = f"{THIS_YEAR}-05-10"
DUE_DATE = f"{THIS_YEAR}-05-24"


def _upload_mail(client: TestClient, company_id: int, filename: str) -> int:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/last-opp",
        files=[("files", (filename, PDF_BYTES, "application/pdf"))],
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()[0]["id"])


def _create_supplier(client: TestClient, company_id: int, name: str = "Strømleverandør AS") -> int:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": name},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def test_mail_book_single_line_supplier_invoice_duplicate_requires_allow_duplicate(
    client: TestClient,
) -> None:
    """Single-line mottak booking onto 2400 refuses duplicates until allow_duplicate=true."""
    session = register(client, "mottak-dup-single@example.com")
    org_id = session["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, orgnr="910000047", name="Duplikat Epost AS")["id"]
    supplier_id = _create_supplier(client, company_id)

    mail_1 = _upload_mail(client, company_id, "faktura-1.pdf")
    mail_2 = _upload_mail(client, company_id, "faktura-2.pdf")

    payload = {
        "type_code": "datakostnad",
        "occurred_on": BOOK_DATE,
        "due_date": DUE_DATE,
        "gross_amount": "1250.00",
        "tax_code": "1",
        "party_id": supplier_id,
        "as_supplier_invoice": True,
        "invoice_number": "INV-2026-42",
        "description": "Strømleverandør AS, faktura INV-2026-42",
    }
    first = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_1}/bokfor",
        json=payload,
    )
    assert first.status_code == 201, first.text
    first_ap_id = first.json()["supplier_invoice_id"]
    assert first_ap_id is not None

    # Second inbox document with same supplier + invoice number (case/whitespace variant) -> 409.
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_2}/bokfor",
        json={**payload, "invoice_number": "  inv-2026-42  "},
    )
    assert dup.status_code == 409, dup.text
    assert dup.json()["code"] == "duplicate_supplier_invoice"
    assert "bekreft duplikat" in dup.json()["detail"].lower()

    # English Accept-Language returns the localized duplicate explanation.
    dup_en = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_2}/bokfor",
        json=payload,
        headers={"Accept-Language": "en"},
    )
    assert dup_en.status_code == 409, dup_en.text
    assert dup_en.json()["code"] == "duplicate_supplier_invoice"
    assert "confirm duplicate" in dup_en.json()["detail"].lower()

    # The refused mail document must remain unhandled (ny) with no voucher attached.
    still_ny = client.get(f"/api/v1/companies/{company_id}/mottak/epost/{mail_2}")
    assert still_ny.status_code == 200
    assert still_ny.json()["status"] == "ny"
    assert still_ny.json()["voucher_id"] is None

    # Confirming with allow_duplicate=true posts cleanly and archives the PDF.
    confirmed = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_2}/bokfor",
        json={**payload, "allow_duplicate": True},
    )
    assert confirmed.status_code == 201, confirmed.text
    body = confirmed.json()
    assert body["status"] == "bokfort"
    assert body["voucher_id"] is not None
    assert body["supplier_invoice_id"] is not None
    assert body["supplier_invoice_id"] != first_ap_id

    ap_detail = client.get(
        f"/api/v1/companies/{company_id}/leverandorfakturaer/{body['supplier_invoice_id']}"
    )
    assert ap_detail.status_code == 200
    assert len(ap_detail.json()["attachments"]) == 1
    assert ap_detail.json()["attachments"][0]["filename"] == "faktura-2.pdf"


def test_mail_book_composite_supplier_invoice_duplicate_requires_allow_duplicate(
    client: TestClient,
) -> None:
    """Multi-line (composite) mottak booking onto 2400 also forwards allow_duplicate."""
    session = register(client, "mottak-dup-comp@example.com")
    org_id = session["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, orgnr="910000055", name="Duplikat Linjer AS")["id"]
    supplier_id = _create_supplier(client, company_id, "Fraktpartner AS")

    mail_1 = _upload_mail(client, company_id, "frakt-1.pdf")
    mail_2 = _upload_mail(client, company_id, "frakt-2.pdf")
    mail_3 = _upload_mail(client, company_id, "frakt-3.pdf")

    payload = {
        "occurred_on": BOOK_DATE,
        "due_date": DUE_DATE,
        "party_id": supplier_id,
        "as_supplier_invoice": True,
        "invoice_number": "FRAKT-77",
        "description": "Fraktpartner AS, faktura FRAKT-77",
        "lines": [
            {"type_code": "mva_innforsel", "gross_amount": "500.00", "tax_code": "14"},
            {"type_code": "annen_kostnad", "gross_amount": "250.00", "tax_code": "1"},
        ],
    }
    first = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_1}/bokfor",
        json=payload,
    )
    assert first.status_code == 201, first.text
    first_ap_id = first.json()["supplier_invoice_id"]

    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_2}/bokfor",
        json=payload,
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "duplicate_supplier_invoice"

    confirmed = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_2}/bokfor",
        json={**payload, "allow_duplicate": True},
    )
    assert confirmed.status_code == 201, confirmed.text
    second_ap_id = confirmed.json()["supplier_invoice_id"]
    assert confirmed.json()["status"] == "bokfort"
    assert second_ap_id is not None and second_ap_id != first_ap_id

    # Reversing both active invoices allows booking the same number again without allow_duplicate.
    for ap_id in (first_ap_id, second_ap_id):
        rev = write(
            client,
            "POST",
            f"/api/v1/companies/{company_id}/leverandorfakturaer/{ap_id}/reversering",
        )
        assert rev.status_code == 201, rev.text

    after_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_3}/bokfor",
        json=payload,
    )
    assert after_rev.status_code == 201, after_rev.text
    assert after_rev.json()["status"] == "bokfort"
