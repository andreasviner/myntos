"""Regression tests for cashflow, kontoplan, branding, Mottatt outlays, and account allocation."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos import ext
from myntos.core.clock import utc_now
from myntos.domain.bilag.service import DuplicateAttachmentMatch, format_duplicate_warning
from myntos.domain.ledger import kontoplan
from tests.conftest import register, write

THIS_YEAR = utc_now().year
PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def _org_id(client: TestClient, email: str) -> int:
    session = register(client, email)
    return int(session["memberships"][0]["organization_id"])


def _create_company(
    client: TestClient,
    organization_id: int,
    *,
    orgnr: str,
    name: str,
    organisation_form: str | None = "AS",
    first_financial_year: int = THIS_YEAR,
    vat_registered: bool = True,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "organization_id": organization_id,
        "orgnr": orgnr,
        "name": name,
        "first_financial_year": first_financial_year,
        "address_line": "Storgata 1",
        "postal_code": "0153",
        "city": "Oslo",
        "vat_registered": vat_registered,
        "bank_account": "15062033158",
    }
    if organisation_form is not None:
        payload["organisation_form"] = organisation_form
    resp = write(client, "POST", "/api/v1/companies", json=payload)
    assert resp.status_code == 201, resp.text
    data: dict[str, Any] = resp.json()
    return data


# --- Item 15: husleie defaults to code 0 (safe statutory default) -------------------


def test_husleie_defaults_to_no_vat_and_allows_explicit_25_percent(client: TestClient) -> None:
    org_id = _org_id(client, "rent-vat@example.no")
    company = _create_company(
        client,
        org_id,
        orgnr="910000004",
        name="Leietaker AS",
        organisation_form="AS",
        vat_registered=True,
    )
    cid = company["id"]

    catalogue = client.get(f"/api/v1/companies/{cid}/cashflow/types")
    assert catalogue.status_code == 200
    by_code = {t["code"]: t for t in catalogue.json()["types"]}
    assert by_code["husleie"]["default_tax_code"] == "0"
    assert by_code["refusjon_husleie"]["default_tax_code"] == "0"
    assert "mval. § 3-11" in by_code["husleie"]["note"]

    # Default booking omits tax_code -> booked with code 0 (no VAT deduction).
    default_post = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "husleie",
            "occurred_on": f"{THIS_YEAR}-02-01",
            "gross_amount": "12500.00",
            "description": "Kontorleie februar",
        },
    )
    assert default_post.status_code == 201, default_post.text
    body0 = default_post.json()
    assert body0["tax_code"] == "0"
    assert Decimal(body0["net_amount"]) == Decimal("12500.00")
    assert Decimal(body0["vat_amount"]) == Decimal("0.00")

    # Explicit tax_code="1" when landlord is voluntarily VAT-registered -> 25 % input VAT.
    vat_post = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "husleie",
            "occurred_on": f"{THIS_YEAR}-03-01",
            "gross_amount": "12500.00",
            "tax_code": "1",
            "description": "Kontorleie mars (frivillig registrert utleier)",
        },
    )
    assert vat_post.status_code == 201, vat_post.text
    body1 = vat_post.json()
    assert body1["tax_code"] == "1"
    assert Decimal(body1["net_amount"]) == Decimal("10000.00")
    assert Decimal(body1["vat_amount"]) == Decimal("2500.00")


# --- Item 16: privatuttak hidden & refused on AS, allowed on ENK --------------------


def test_privatuttak_hidden_and_refused_for_as_but_allowed_for_enk(client: TestClient) -> None:
    org_id = _org_id(client, "as-vs-enk@example.no")
    as_company = _create_company(
        client,
        org_id,
        orgnr="910000004",
        name="Eksempel AS",
        organisation_form="AS",
    )
    enk_company = _create_company(
        client,
        org_id,
        orgnr="910000012",
        name="Eksempel ENK",
        organisation_form="ENK",
    )

    as_cat = client.get(f"/api/v1/companies/{as_company['id']}/cashflow/types")
    assert as_cat.status_code == 200
    assert "privatuttak" not in {t["code"] for t in as_cat.json()["types"]}

    as_single = write(
        client,
        "POST",
        f"/api/v1/companies/{as_company['id']}/cashflow",
        json={
            "type_code": "privatuttak",
            "occurred_on": f"{THIS_YEAR}-04-01",
            "gross_amount": "5000.00",
            "description": "Uttak til eier",
        },
    )
    assert as_single.status_code == 422
    assert as_single.json()["code"] == "cash_flow_type_not_allowed"
    detail = as_single.json()["detail"]
    assert "/lonn/" in detail
    assert "/laan/" in detail
    assert "aksjonærlån" in detail

    as_comp = write(
        client,
        "POST",
        f"/api/v1/companies/{as_company['id']}/cashflow/sammensatt",
        json={
            "occurred_on": f"{THIS_YEAR}-04-02",
            "description": "Sammensatt med ulovlig privatuttak",
            "lines": [
                {"type_code": "privatuttak", "gross_amount": "1000.00"},
                {"type_code": "bankgebyr", "gross_amount": "50.00"},
            ],
        },
    )
    assert as_comp.status_code == 422
    assert as_comp.json()["code"] == "cash_flow_type_not_allowed"

    # ENK still gets privatuttak in catalogue and can book it normally.
    enk_cat = client.get(f"/api/v1/companies/{enk_company['id']}/cashflow/types")
    assert enk_cat.status_code == 200
    assert "privatuttak" in {t["code"] for t in enk_cat.json()["types"]}

    enk_post = write(
        client,
        "POST",
        f"/api/v1/companies/{enk_company['id']}/cashflow",
        json={
            "type_code": "privatuttak",
            "occurred_on": f"{THIS_YEAR}-04-03",
            "gross_amount": "5000.00",
            "description": "Privatuttak til innehaver",
        },
    )
    assert enk_post.status_code == 201, enk_post.text
    assert enk_post.json()["account_number"] == "2060"


# --- Item 17: GET /kontoplan falls back to latest open year on 1 January -----------


def test_kontoplan_falls_back_to_latest_open_year_on_jan_1(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    org_id = _org_id(client, "jan1-kontoplan@example.no")
    prior_year = THIS_YEAR - 1
    company = _create_company(
        client,
        org_id,
        orgnr="910000004",
        name="Nyttår AS",
        first_financial_year=prior_year,
    )
    cid = company["id"]

    # Simulate 1 January of the following calendar year before the new year is opened.
    monkeypatch.setattr(kontoplan, "oslo_today", lambda: date(prior_year + 1, 1, 1))

    res = client.get(f"/api/v1/companies/{cid}/kontoplan")
    assert res.status_code == 200, res.text
    assert res.json()["year"] == prior_year
    assert len(res.json()["accounts"]) > 10

    # Adding an account without explicit ?aar also falls back cleanly.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "6825", "description": "Domene og DNS"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["year"] == prior_year

    # Explicit unopened year still refuses with 422 period_outside_books.
    explicit_missing = client.get(
        f"/api/v1/companies/{cid}/kontoplan", params={"aar": prior_year + 1}
    )
    assert explicit_missing.status_code == 422
    assert explicit_missing.json()["code"] == "period_outside_books"


# --- Item S8: Brand name overrides hardcoded "Myntos" in domain messages ------------


def test_custom_brand_overrides_product_name_in_domain_messages(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ext, "brand", lambda: ext.BrandConfig(name="AcmeRegnskap"))
    org_id = _org_id(client, "brand-check@example.no")
    company = _create_company(
        client,
        org_id,
        orgnr="910000004",
        name="Merkevare AS",
    )
    cid = company["id"]

    # 1. kontoplan missing year
    missing_year = client.get(f"/api/v1/companies/{cid}/kontoplan", params={"aar": THIS_YEAR - 5})
    assert missing_year.status_code == 422
    assert "AcmeRegnskap" in missing_year.json()["detail"]
    assert "Myntos" not in missing_year.json()["detail"]

    # 2. kontoplan locked account deactivation
    kp = client.get(f"/api/v1/companies/{cid}/kontoplan").json()
    locked_1920 = next(a for a in kp["accounts"] if a["number"] == "1920")
    deact = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/kontoplan/{locked_1920['id']}",
        json={"is_active": False},
    )
    assert deact.status_code == 409
    assert "AcmeRegnskap" in deact.json()["detail"]
    assert "Myntos" not in deact.json()["detail"]

    # 3. cashflow locked account override
    locked_cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "annen_kostnad",
            "occurred_on": f"{THIS_YEAR}-05-01",
            "gross_amount": "500.00",
            "description": "Test",
            "account_number": "2710",
        },
    )
    assert locked_cf.status_code == 422
    assert "AcmeRegnskap" in locked_cf.json()["detail"]
    assert "Myntos" not in locked_cf.json()["detail"]

    # 4. manuelt_bilag review findings (year before books + direct 2710 VAT line)
    review_before = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag/kontroll",
        json={
            "occurred_on": f"{THIS_YEAR - 1}-12-31",
            "description": "Før første år",
            "explanation": "Sjekker at merkevaren brukes i feilmeldingen",
            "lines": [
                {"account_number": "6810", "debit": "100.00", "credit": "0.00"},
                {"account_number": "2710", "debit": "0.00", "credit": "100.00"},
            ],
        },
    )
    assert review_before.status_code == 200
    messages = [f["message"] for f in review_before.json()["findings"]]
    assert any("AcmeRegnskap" in m for m in messages)
    assert all("Myntos" not in m for m in messages)

    # 5. cashflow catalogue notes carry active brand name
    cat = client.get(f"/api/v1/companies/{cid}/cashflow/types").json()
    notes_joined = " ".join(t["note"] for t in cat["types"])
    assert "AcmeRegnskap" in notes_joined
    assert "Myntos" not in notes_joined


# --- Item S9: Private outlay (owner/employee) when booking Mottatt email/upload -----


def test_mottak_book_private_outlay_for_enk_and_as(client: TestClient) -> None:
    org_id = _org_id(client, "mottak-outlay@example.no")
    enk = _create_company(
        client,
        org_id,
        orgnr="910000004",
        name="Utlegg ENK",
        organisation_form="ENK",
    )
    corp = _create_company(
        client,
        org_id,
        orgnr="910000012",
        name="Utlegg AS",
        organisation_form="AS",
    )

    def _upload(cid: int, filename: str) -> int:
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mottak/last-opp",
            files=[("files", (filename, PDF_BYTES, "application/pdf"))],
        )
        assert res.status_code == 201, res.text
        return int(res.json()[0]["id"])

    # 1. ENK owner private outlay -> credits 2060 Privatkonto in MANUELT journal
    enk_mail = _upload(enk["id"], "kontorrekvisita.pdf")
    book_enk = write(
        client,
        "POST",
        f"/api/v1/companies/{enk['id']}/mottak/epost/{enk_mail}/bokfor",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-05-10",
            "gross_amount": "1250.00",
            "tax_code": "1",
            "description": "Blyanter og papir",
            "paid_privately": True,
            "paid_by_role": "eier",
            "paid_by_name": "Ola Nordmann",
        },
    )
    assert book_enk.status_code == 201, book_enk.text
    assert book_enk.json()["status"] == "bokfort"
    voucher_id = book_enk.json()["voucher_id"]
    assert voucher_id is not None

    bilag_enk = client.get(
        f"/api/v1/companies/{enk['id']}/bilag", params={"aar": THIS_YEAR, "journal": "MANUELT"}
    ).json()
    v_enk = next(v for v in bilag_enk["vouchers"] if v["id"] == voucher_id)
    assert len(v_enk["documents"]) == 1
    credit_lines = [ln for ln in v_enk["lines"] if Decimal(ln["credit"]) > 0]
    assert len(credit_lines) == 1
    assert credit_lines[0]["account_number"] == "2060"
    assert Decimal(credit_lines[0]["credit"]) == Decimal("1250.00")
    assert "Ola Nordmann" in credit_lines[0]["description"]
    # Never touched 1920 bank account
    assert all(ln["account_number"] != "1920" for ln in v_enk["lines"])

    # 2. AS employee private outlay -> auto-seeds and credits 2910 Gjeld til ansatte
    as_emp_mail = _upload(corp["id"], "ansatt-utlegg.pdf")
    book_as_emp = write(
        client,
        "POST",
        f"/api/v1/companies/{corp['id']}/mottak/epost/{as_emp_mail}/bokfor",
        json={
            "type_code": "datakostnad",
            "occurred_on": f"{THIS_YEAR}-05-12",
            "gross_amount": "625.00",
            "tax_code": "1",
            "description": "Programvarelisens",
            "paid_privately": True,
            "paid_by_role": "ansatt",
            "paid_by_name": "Kari",
        },
    )
    assert book_as_emp.status_code == 201, book_as_emp.text
    emp_vid = book_as_emp.json()["voucher_id"]

    # 3. AS owner private outlay -> auto-seeds and credits 2915 Kortsiktig gjeld til aksjonær
    as_owner_mail = _upload(corp["id"], "eier-utlegg.pdf")
    book_as_owner = write(
        client,
        "POST",
        f"/api/v1/companies/{corp['id']}/mottak/epost/{as_owner_mail}/bokfor",
        json={
            "type_code": "telefon_internett",
            "occurred_on": f"{THIS_YEAR}-05-13",
            "gross_amount": "500.00",
            "tax_code": "1",
            "description": "Mobilregning",
            "paid_privately": True,
            "paid_by_role": "eier",
        },
    )
    assert book_as_owner.status_code == 201, book_as_owner.text
    owner_vid = book_as_owner.json()["voucher_id"]

    bilag_as = client.get(
        f"/api/v1/companies/{corp['id']}/bilag", params={"aar": THIS_YEAR, "journal": "MANUELT"}
    ).json()
    by_id = {v["id"]: v for v in bilag_as["vouchers"]}
    assert any(
        ln["account_number"] == "2910" and Decimal(ln["credit"]) == Decimal("625.00")
        for ln in by_id[emp_vid]["lines"]
    )
    assert any(
        ln["account_number"] == "2915" and Decimal(ln["credit"]) == Decimal("500.00")
        for ln in by_id[owner_vid]["lines"]
    )

    # 4. Combining paid_privately + as_supplier_invoice is refused cleanly (422)
    conflict_mail = _upload(corp["id"], "konflikt.pdf")
    conflict_res = write(
        client,
        "POST",
        f"/api/v1/companies/{corp['id']}/mottak/epost/{conflict_mail}/bokfor",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-05-14",
            "gross_amount": "100.00",
            "as_supplier_invoice": True,
            "paid_privately": True,
            "invoice_number": "INV-1",
        },
    )
    assert conflict_res.status_code == 422
    assert conflict_res.json()["code"] == "mail_document_invalid"

    # 5. Income category cannot be booked as private outlay
    income_res = write(
        client,
        "POST",
        f"/api/v1/companies/{corp['id']}/mottak/epost/{conflict_mail}/bokfor",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": f"{THIS_YEAR}-05-14",
            "gross_amount": "100.00",
            "paid_privately": True,
        },
    )
    assert income_res.status_code == 422
    assert income_res.json()["code"] == "mail_document_invalid"


# --- Item S10: Cross-journal voucher numbering disambiguation -----------------------


def test_cross_journal_voucher_reference_warning_and_search(client: TestClient) -> None:
    match = DuplicateAttachmentMatch(
        sha256="a" * 64,
        attachment_id=1,
        filename="kvittering.pdf",
        uploaded_at=utc_now(),
        voucher_id=7,
        voucher_no="2026-0004",
        financial_year=2026,
        occurred_on=date(2026, 3, 14),
        description="Kontorutstyr",
        journal_id="KJOP",
    )
    nb_warn = format_duplicate_warning("kvittering.pdf", match, language="nb")
    en_warn = format_duplicate_warning("kvittering.pdf", match, language="en")
    assert "bilag KJOP 2026-0004" in nb_warn
    assert "voucher KJOP 2026-0004" in en_warn

    # Two distinct journals both produce 2026-0001; searching "MANUELT YYYY-0001" narrows cleanly.
    org_id = _org_id(client, "journal-search@example.no")
    company = _create_company(client, org_id, orgnr="910000004", name="Journal AS")
    cid = company["id"]

    cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-06-01",
            "gross_amount": "250.00",
            "description": "Kontantbilag",
        },
    )
    assert cf.status_code == 201
    cf_no = cf.json()["voucher_no"]

    mv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": f"{THIS_YEAR}-06-02",
            "description": "Manuelt bilag med samme nr",
            "explanation": "Tester skille mellom journaler med identisk bilagsnummer",
            "lines": [
                {"account_number": "6800", "debit": "200.00", "credit": "0.00"},
                {"account_number": "6810", "debit": "0.00", "credit": "200.00"},
            ],
        },
    )
    assert mv.status_code == 201, mv.text
    mv_no = mv.json()["voucher_no"]
    assert cf_no == mv_no

    narrowed = client.get(
        f"/api/v1/companies/{cid}/bilag",
        params={"aar": THIS_YEAR, "sok": f"MANUELT {mv_no}"},
    )
    assert narrowed.status_code == 200
    found = narrowed.json()["vouchers"]
    assert len(found) == 1
    assert found[0]["journal"] == "MANUELT"
    assert found[0]["voucher_no"] == mv_no


# --- Item S11: Auto-open 5900, 7350, 7360, 7420, 7430 in a new company -------------


@pytest.mark.parametrize(
    ("account_number", "expected_name_part"),
    [
        ("5900", "Gaver til ansatte"),
        ("7350", "Representasjon, fradragsberettiget"),
        ("7360", "Representasjon, ikke fradragsberettiget"),
        ("7420", "Gaver, fradragsberettiget"),
        ("7430", "Gaver, ikke fradragsberettiget"),
    ],
)
def test_new_company_auto_opens_representation_and_gift_accounts(
    client: TestClient,
    account_number: str,
    expected_name_part: str,
) -> None:
    org_id = _org_id(client, f"auto-open-{account_number}@example.no")
    company = _create_company(
        client,
        org_id,
        orgnr="910000004",
        name=f"AutoOpen {account_number} AS",
    )
    cid = company["id"]

    # Confirm account is not yet in the starter kontoplan before first booking.
    before = client.get(f"/api/v1/companies/{cid}/kontoplan").json()
    assert account_number not in {a["number"] for a in before["accounts"]}

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "annen_kostnad",
            "occurred_on": f"{THIS_YEAR}-07-01",
            "gross_amount": "450.00",
            "tax_code": "0",
            "account_number": account_number,
            "description": f"Test på konto {account_number}",
        },
    )
    assert booked.status_code == 201, booked.text
    assert booked.json()["account_number"] == account_number
    assert booked.json()["account_number"] != "7790"

    after = client.get(f"/api/v1/companies/{cid}/kontoplan").json()
    created = next(a for a in after["accounts"] if a["number"] == account_number)
    assert expected_name_part in created["description"]
    assert created["is_active"] is True


def test_privatuttak_blocked_on_supplier_invoice_bank_rule_and_csv_import_for_as(
    client: TestClient,
) -> None:
    """AS companies cannot bypass the privatuttak block via AP, bank rules, or CSV import."""
    org_id = _org_id(client, "privatuttak-secondary@example.no")
    as_company = _create_company(
        client,
        org_id,
        orgnr="910000004",
        name="Sekundær AS",
        organisation_form="AS",
    )
    cid = as_company["id"]

    sup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Leverandør AS"},
    )
    assert sup.status_code == 201, sup.text
    supplier_id = sup.json()["id"]

    # 1. Supplier invoice onto 2400 with privatuttak -> 422 cash_flow_type_not_allowed.
    ap_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier_id,
            "invoice_number": "PRIV-1",
            "invoice_date": f"{THIS_YEAR}-05-01",
            "due_date": f"{THIS_YEAR}-05-15",
            "lines": [
                {"type_code": "privatuttak", "gross_amount": "1000.00", "tax_code": "0"},
            ],
        },
    )
    assert ap_res.status_code == 422, ap_res.text
    assert ap_res.json()["code"] == "cash_flow_type_not_allowed"

    # 2. Bank rule with privatuttak -> 422 cash_flow_type_not_allowed.
    rule_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Privatuttak til eier",
            "direction": "ut",
            "match_text": "Overføring eier",
            "type_code": "privatuttak",
            "tax_code": "0",
        },
    )
    assert rule_res.status_code == 422, rule_res.text
    assert rule_res.json()["code"] == "cash_flow_type_not_allowed"

    # 3. Cashflow CSV import preview explains AS legal form rather than "deactivated account".
    csv_bytes = (
        f"dato;retning;kategori;belop_inkl_mva;mva_kode;beskrivelse\n"
        f"{THIS_YEAR}-05-02;Ut;privatuttak;1000,00;0;Uttak\n"
    ).encode()
    imp_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files=[("file", ("import.csv", csv_bytes, "text/csv"))],
    )
    assert imp_res.status_code == 200, imp_res.text
    rows = imp_res.json()["rows"]
    assert len(rows) == 1
    assert rows[0]["status"] == "error"
    assert "privatkonto (2060)" in rows[0]["message"]
    assert "deaktivert" not in rows[0]["message"]


def test_meta_errors_catalog_includes_product_has_stock_movements(client: TestClient) -> None:
    """GET /api/v1/meta/errors publishes product_has_stock_movements (HTTP 409)."""
    res = client.get("/api/v1/meta/errors")
    assert res.status_code == 200, res.text
    by_code = {item["code"]: item for item in res.json()["errors"]}
    assert "product_has_stock_movements" in by_code
    assert by_code["product_has_stock_movements"]["http_status"] == 409
