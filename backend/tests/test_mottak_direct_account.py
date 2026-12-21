"""Tests for direct account-number booking in Mottatt (EHF & email/uploads) and user preference."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from tests.conftest import insert_incoming_ehf, register, write
from tests.test_mottak_email import PDF_BYTES, create_company
from tests.test_peppol import build_incoming_ubl

ORGNR = "910000004"
THIS_YEAR = utc_now().year
BOOK_DATE = f"{THIS_YEAR}-04-15"


def _add_custom_account(
    client: TestClient,
    company_id: int,
    *,
    number: str,
    description: str,
    account_type: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"number": number, "description": description}
    if account_type is not None:
        payload["account_type"] = account_type
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/kontoplan",
        json=payload,
    )
    assert resp.status_code == 201, resp.text
    for account in resp.json()["accounts"]:
        if account["number"] == number:
            return dict(account)
    raise AssertionError(f"created account {number} not returned in kontoplan")


def _upload_mail(client: TestClient, company_id: int, filename: str = "kvittering.pdf") -> int:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/last-opp",
        files=[("files", (filename, PDF_BYTES, "application/pdf"))],
    )
    assert resp.status_code == 201, resp.text
    items = resp.json()
    assert len(items) == 1
    return int(items[0]["id"])


def _create_supplier(client: TestClient, company_id: int, name: str = "Skatebygg AS") -> int:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": name},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def _voucher_lines(client: TestClient, company_id: int, voucher_id: int) -> list[dict[str, Any]]:
    resp = client.get(f"/api/v1/companies/{company_id}/bilag", params={"aar": THIS_YEAR})
    assert resp.status_code == 200, resp.text
    for row in resp.json()["vouchers"]:
        if row["id"] == voucher_id:
            return list(row["lines"])
    raise AssertionError(f"voucher {voucher_id} not found in bilag list")


def test_mail_book_direct_custom_expense_asset_liability_and_income(client: TestClient) -> None:
    """Uploaded/emailed bilag can be booked directly to any active non-locked account."""
    session = register(client, "mottak-acc@example.com")
    org_id = session["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, orgnr=ORGNR, name="Skateklubb AS")["id"]
    supplier_id = _create_supplier(client, company_id)

    _add_custom_account(client, company_id, number="6600", description="Reparasjon og vedlikehold")
    _add_custom_account(client, company_id, number="1700", description="Forskuddsbetalt kostnad")
    _add_custom_account(
        client, company_id, number="2910", description="Gjeld til ansatte", account_type="gjeld"
    )
    _add_custom_account(client, company_id, number="5900", description="Annen personalkostnad")

    # 1) Paid custom KOSTNAD account (6600) without type_code
    mail_1 = _upload_mail(client, company_id, "rep.pdf")
    resp_1 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_1}/bokfor",
        json={
            "account_number": "6600",
            "occurred_on": BOOK_DATE,
            "gross_amount": "1250.00",
            "tax_code": "1",
            "payment_method": "bank",
            "party_id": supplier_id,
            "description": "Reparasjon av rampe",
        },
    )
    assert resp_1.status_code == 201, resp_1.text
    lines_1 = _voucher_lines(client, company_id, resp_1.json()["voucher_id"])
    by_acc_1 = {line["account_number"]: line for line in lines_1}
    assert Decimal(by_acc_1["6600"]["debit"]) == Decimal("1000.00")
    assert Decimal(by_acc_1["2710"]["debit"]) == Decimal("250.00")
    assert Decimal(by_acc_1["1920"]["credit"]) == Decimal("1250.00")

    # 2) Unpaid supplier invoice on custom EIENDEL account (1700) without type_code
    mail_2 = _upload_mail(client, company_id, "forskudd.pdf")
    resp_2 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_2}/bokfor",
        json={
            "account_number": "1700",
            "occurred_on": BOOK_DATE,
            "gross_amount": "2000.00",
            "tax_code": "0",
            "party_id": supplier_id,
            "as_supplier_invoice": True,
            "invoice_number": "INV-1700",
            "due_date": f"{THIS_YEAR}-05-01",
            "description": "Forskuddsbetalt forsikring",
        },
    )
    assert resp_2.status_code == 201, resp_2.text
    body_2 = resp_2.json()
    assert body_2["supplier_invoice_id"] is not None
    lines_2 = _voucher_lines(client, company_id, body_2["voucher_id"])
    by_acc_2 = {line["account_number"]: line for line in lines_2}
    assert Decimal(by_acc_2["1700"]["debit"]) == Decimal("2000.00")
    assert Decimal(by_acc_2["2400"]["credit"]) == Decimal("2000.00")

    # 3) Unpaid supplier invoice on custom GJELD account (2910) without type_code
    mail_3 = _upload_mail(client, company_id, "utlegg.pdf")
    resp_3 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_3}/bokfor",
        json={
            "account_number": "2910",
            "occurred_on": BOOK_DATE,
            "gross_amount": "500.00",
            "tax_code": "0",
            "party_id": supplier_id,
            "as_supplier_invoice": True,
            "invoice_number": "INV-2910",
            "due_date": f"{THIS_YEAR}-05-01",
            "description": "Oppgjør utlegg",
        },
    )
    assert resp_3.status_code == 201, resp_3.text
    lines_3 = _voucher_lines(client, company_id, resp_3.json()["voucher_id"])
    by_acc_3 = {line["account_number"]: line for line in lines_3}
    assert Decimal(by_acc_3["2910"]["debit"]) == Decimal("500.00")
    assert Decimal(by_acc_3["2400"]["credit"]) == Decimal("500.00")

    # 4) Custom 5xxx payroll account without explicit tax_code defaults to 0 % VAT (never 25 %)
    mail_4 = _upload_mail(client, company_id, "personal.pdf")
    resp_4 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_4}/bokfor",
        json={
            "account_number": "5900",
            "occurred_on": BOOK_DATE,
            "gross_amount": "800.00",
            "payment_method": "bank",
            "description": "Personalkostnad",
        },
    )
    assert resp_4.status_code == 201, resp_4.text
    lines_4 = _voucher_lines(client, company_id, resp_4.json()["voucher_id"])
    by_acc_4 = {line["account_number"]: line for line in lines_4}
    assert "2710" not in by_acc_4
    assert Decimal(by_acc_4["5900"]["debit"]) == Decimal("800.00")

    # 5) Paid income account (3900) posts as money IN (debit 1920, credit 3900)
    mail_5 = _upload_mail(client, company_id, "tilskudd.pdf")
    resp_5 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_5}/bokfor",
        json={
            "account_number": "3900",
            "occurred_on": BOOK_DATE,
            "gross_amount": "15000.00",
            "tax_code": "0",
            "payment_method": "bank",
            "description": "Kommunalt driftstilskudd",
        },
    )
    assert resp_5.status_code == 201, resp_5.text
    lines_5 = _voucher_lines(client, company_id, resp_5.json()["voucher_id"])
    by_acc_5 = {line["account_number"]: line for line in lines_5}
    assert Decimal(by_acc_5["1920"]["debit"]) == Decimal("15000.00")
    assert Decimal(by_acc_5["3900"]["credit"]) == Decimal("15000.00")


def test_mail_book_direct_account_refusals(client: TestClient) -> None:
    """Missing both fields, locked/inactive/unknown accounts, and income on 2400 are refused."""
    session = register(client, "mottak-refuse@example.com")
    org_id = session["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, orgnr=ORGNR, name="Test Refusal AS")["id"]
    supplier_id = _create_supplier(client, company_id)

    acc = _add_custom_account(client, company_id, number="6600", description="Reparasjon")
    deact = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company_id}/kontoplan/{acc['id']}",
        json={"is_active": False},
    )
    assert deact.status_code == 200, deact.text

    mail_id = _upload_mail(client, company_id, "bill.pdf")

    # Neither type_code nor account_number
    r_missing = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_id}/bokfor",
        json={"occurred_on": BOOK_DATE, "gross_amount": "100.00"},
    )
    assert r_missing.status_code == 422

    # Locked account (2400)
    r_locked = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_id}/bokfor",
        json={"account_number": "2400", "occurred_on": BOOK_DATE, "gross_amount": "100.00"},
        headers={"Accept-Language": "en"},
    )
    assert r_locked.status_code == 422
    assert r_locked.json()["code"] == "invalid_account_number"
    assert "reserved by Myntos" in r_locked.json()["detail"]

    # Unknown account
    r_unknown = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_id}/bokfor",
        json={"account_number": "6699", "occurred_on": BOOK_DATE, "gross_amount": "100.00"},
    )
    assert r_unknown.status_code == 404
    assert r_unknown.json()["code"] == "account_not_found"

    # Inactive account
    r_inactive = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_id}/bokfor",
        json={"account_number": "6600", "occurred_on": BOOK_DATE, "gross_amount": "100.00"},
    )
    assert r_inactive.status_code == 409
    assert r_inactive.json()["code"] == "inactive_account"

    # Income account on unpaid supplier invoice (2400)
    r_income_ap = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/epost/{mail_id}/bokfor",
        json={
            "account_number": "3900",
            "occurred_on": BOOK_DATE,
            "gross_amount": "100.00",
            "party_id": supplier_id,
            "as_supplier_invoice": True,
            "invoice_number": "INV-3900",
        },
        headers={"Accept-Language": "en"},
    )
    assert r_income_ap.status_code == 422
    assert r_income_ap.json()["code"] == "invalid_supplier_invoice"
    assert "Income account 3900" in r_income_ap.json()["detail"]


def test_ehf_book_direct_account_invoice_and_credit_note(client: TestClient) -> None:
    """Incoming EHF invoice and credit note support direct account_number booking."""
    session = register(client, "ehf-acc@example.com")
    org_id = session["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, orgnr=ORGNR, name="EHF Direct AS")["id"]
    _add_custom_account(client, company_id, number="6600", description="Reparasjon og vedlikehold")
    _add_custom_account(client, company_id, number="1700", description="Forskuddsbetalt kostnad")

    # 1) EHF invoice -> custom expense 6600 onto 2400
    inv_xml = build_incoming_ubl(
        kind="Invoice",
        invoice_number="EHF-6600",
        issue_date=BOOK_DATE,
        due_date=f"{THIS_YEAR}-05-01",
        net="1000.00",
        vat="250.00",
        gross="1250.00",
    )
    ehf_inv_id = insert_incoming_ehf(client, company_id, raw_xml=inv_xml)

    # Income account on EHF invoice must be refused
    r_bad = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/peppol/innkommende/{ehf_inv_id}/bokfor",
        json={"account_number": "3000", "as_supplier_invoice": False},
        headers={"Accept-Language": "en"},
    )
    assert r_bad.status_code == 422
    assert "Income account 3000" in r_bad.json()["detail"]

    r_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/peppol/innkommende/{ehf_inv_id}/bokfor",
        json={
            "account_number": "6600",
            "tax_code": "1",
            "as_supplier_invoice": True,
        },
    )
    assert r_ok.status_code == 201, r_ok.text
    lines = _voucher_lines(client, company_id, r_ok.json()["voucher_id"])
    by_acc = {line["account_number"]: line for line in lines}
    assert Decimal(by_acc["6600"]["debit"]) == Decimal("1000.00")
    assert Decimal(by_acc["2710"]["debit"]) == Decimal("250.00")
    assert Decimal(by_acc["2400"]["credit"]) == Decimal("1250.00")

    # 2) EHF credit note -> custom expense 6600 credited against 2400
    cn_xml = build_incoming_ubl(
        kind="CreditNote",
        invoice_number="KN-6600",
        issue_date=BOOK_DATE,
        due_date=f"{THIS_YEAR}-05-01",
        net="400.00",
        vat="100.00",
        gross="500.00",
    )
    ehf_cn_id = insert_incoming_ehf(client, company_id, raw_xml=cn_xml)
    r_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/peppol/innkommende/{ehf_cn_id}/bokfor",
        json={
            "account_number": "6600",
            "tax_code": "1",
            "as_supplier_invoice": True,
        },
    )
    assert r_cn.status_code == 201, r_cn.text
    cn_lines = _voucher_lines(client, company_id, r_cn.json()["voucher_id"])
    cn_by_acc = {line["account_number"]: line for line in cn_lines}
    assert Decimal(cn_by_acc["6600"]["credit"]) == Decimal("400.00")
    assert Decimal(cn_by_acc["2710"]["credit"]) == Decimal("100.00")
    assert Decimal(cn_by_acc["2400"]["debit"]) == Decimal("500.00")


def test_account_preference_mottak_direct_account(client: TestClient) -> None:
    """mottak_direct_account defaults false, persists via PATCH, and stays portal-blocked."""
    register(client, "pref-mottak@example.com")

    me_initial = client.get("/api/v1/auth/me")
    assert me_initial.status_code == 200
    assert me_initial.json()["user"]["mottak_direct_account"] is False

    enable = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"mottak_direct_account": True},
    )
    assert enable.status_code == 200, enable.text
    assert enable.json()["mottak_direct_account"] is True

    me_after = client.get("/api/v1/auth/me")
    assert me_after.status_code == 200
    assert me_after.json()["user"]["mottak_direct_account"] is True

    disable = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"mottak_direct_account": False},
    )
    assert disable.status_code == 200, disable.text
    assert disable.json()["mottak_direct_account"] is False
