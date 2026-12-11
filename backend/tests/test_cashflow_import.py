"""End-to-end tests for In-and-out Excel (.xlsx) import templates and bulk import."""

from __future__ import annotations

import io
import zipfile
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from myntos.saft.xlsx_export import XLSX_MEDIA_TYPE
from myntos.saft.xlsx_reader import read_xlsx
from tests.conftest import PASSWORD, agent_header, join_company, register, write

ORGNR = "910000004"
OTHER_ORGNR = "910000012"
THIS_YEAR = utc_now().year


def _setup_company(
    client: TestClient,
    *,
    email: str = "import@example.no",
    orgnr: str = ORGNR,
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = register(client, email=email, full_name="Kari Nordmann")
    org_id = session["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "APB Reports AS",
            "first_financial_year": THIS_YEAR,
            "vat_registered": vat_registered,
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def test_download_template_xlsx_nb_and_en_and_round_trip(client: TestClient) -> None:
    company = _setup_company(client, vat_registered=True)
    cid = company["id"]

    # 1. Norwegian default template
    nb_res = client.get(f"/api/v1/companies/{cid}/cashflow/import/mal.xlsx")
    assert nb_res.status_code == 200
    assert nb_res.headers["content-type"].startswith(XLSX_MEDIA_TYPE)
    assert "myntos-inn-og-ut-mal.xlsx" in nb_res.headers["content-disposition"]

    nb_sheets = read_xlsx(nb_res.content)
    assert [s.name for s in nb_sheets] == ["Inn og ut", "Kategorier", "MVA-koder"]
    assert nb_sheets[0].rows[2][:9] == (
        "Dato",
        "Retning",
        "Kategori",
        "Beskrivelse",
        "Beløp inkl. mva",
        "MVA-kode",
        "MVA-beløp",
        "Motpart",
        "Betalt via",
    )
    # Verify OOXML frozen pane + dropdown data validations (including Credit card) are present.
    with zipfile.ZipFile(io.BytesIO(nb_res.content)) as zf:
        sheet1_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    assert 'ySplit="3"' in sheet1_xml
    assert "<dataValidations" in sheet1_xml
    assert "Kredittkort" in sheet1_xml
    assert "&apos;Kategorier&apos;!$B$2:$B$" in sheet1_xml or "'Kategorier'!$B$2:$B$" in sheet1_xml
    assert any(row[2] == "kredittkort_oppgjor" for row in nb_sheets[1].rows[1:])

    # 2. English template via Accept-Language and via ?lang=en
    en_res = client.get(
        f"/api/v1/companies/{cid}/cashflow/import/mal.xlsx",
        headers={"Accept-Language": "en"},
    )
    assert en_res.status_code == 200
    assert "myntos-in-and-out-template.xlsx" in en_res.headers["content-disposition"]
    en_sheets = read_xlsx(en_res.content)
    assert [s.name for s in en_sheets] == ["In and out", "Categories", "VAT codes"]
    assert en_sheets[0].rows[2][:9] == (
        "Date",
        "Direction",
        "Category",
        "Description",
        "Amount incl. VAT",
        "VAT code",
        "VAT amount",
        "Counterparty",
        "Payment method",
    )
    assert any(row[1] == "Credit card bill payment" for row in en_sheets[1].rows[1:])

    # 3. Round-trip the English .xlsx straight through preview (/kontroll) -> commit (/import)
    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("template.xlsx", en_res.content, XLSX_MEDIA_TYPE)},
    )
    assert preview.status_code == 200, preview.text
    pbody = preview.json()
    assert pbody["company_id"] == cid
    assert pbody["dry_run"] is True
    assert pbody["total_rows"] == 2
    assert pbody["valid_count"] == 2
    assert pbody["booked_count"] == 0
    assert pbody["error_count"] == 0
    assert pbody["duplicate_warning_count"] == 0
    assert pbody["missing_bilag_count"] == 2
    assert Decimal(pbody["total_out"]) == Decimal("1250.00")
    assert Decimal(pbody["total_in"]) == Decimal("12500.00")
    assert Decimal(pbody["net"]) == Decimal("11250.00")
    assert [r["row_number"] for r in pbody["rows"]] == [4, 5]
    assert pbody["rows"][0]["direction"] == "ut"
    assert pbody["rows"][0]["type_code"] == "datakostnad"
    assert Decimal(pbody["rows"][0]["net_amount"]) == Decimal("1000.00")
    assert Decimal(pbody["rows"][0]["vat_amount"]) == Decimal("250.00")
    assert pbody["rows"][1]["direction"] == "inn"
    assert pbody["rows"][1]["type_code"] == "salg_hoy_sats"
    assert Decimal(pbody["rows"][1]["net_amount"]) == Decimal("10000.00")
    assert Decimal(pbody["rows"][1]["vat_amount"]) == Decimal("2500.00")

    # Preview writes nothing to the ledger.
    assert client.get(f"/api/v1/companies/{cid}/cashflow").json() == []

    # Now commit!
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import",
        files={"file": ("template.xlsx", en_res.content, XLSX_MEDIA_TYPE)},
    )
    assert booked.status_code == 200, booked.text
    bbody = booked.json()
    assert bbody["dry_run"] is False
    assert bbody["booked_count"] == 2
    assert bbody["error_count"] == 0
    assert all(r["status"] == "booked" and r["voucher_no"] for r in bbody["rows"])
    assert all(r["party_action"] == "created" for r in bbody["rows"])

    entries = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    assert len(entries) == 2

    # 4. Re-uploading the same file flags possible duplicates in preview!
    dup_preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("template.xlsx", en_res.content, XLSX_MEDIA_TYPE)},
    )
    assert dup_preview.status_code == 200
    dbody = dup_preview.json()
    assert dbody["duplicate_warning_count"] == 2
    assert all(r["possible_duplicate"] is True for r in dbody["rows"])
    assert all(r["party_action"] == "existing" for r in dbody["rows"])


def test_unregistered_company_template_and_vat_rules(client: TestClient) -> None:
    company = _setup_company(
        client,
        email="novat@example.no",
        orgnr=OTHER_ORGNR,
        vat_registered=False,
    )
    cid = company["id"]

    tpl = client.get(f"/api/v1/companies/{cid}/cashflow/import/mal.xlsx?lang=en")
    assert tpl.status_code == 200
    sheets = read_xlsx(tpl.content)
    # Example rows must use VAT code 0 and non-VAT sales category.
    assert sheets[0].rows[3][5] == "0"
    assert sheets[0].rows[4][2] == "Sales without VAT"
    assert sheets[0].rows[4][5] == "0"

    # CSV mixing valid unregistered rows with illegal VAT code & registered-only sales category
    csv_data = (
        "Date,Direction,Category,Description,Amount incl. VAT,VAT code,Counterparty,"
        "Payment method\n"
        f"{THIS_YEAR}-02-01,In,Sales without VAT,Consulting fee,5000.00,0,Client A,Bank\n"
        f"{THIS_YEAR}-02-02,Out,Software and IT expenses,Cloud bill,990.00,,Skyhost,Cash\n"
        f"{THIS_YEAR}-02-03,In,Sales with 25% VAT,Should fail,1000.00,3,Client B,Bank\n"
        f"{THIS_YEAR}-02-04,Out,Software and IT expenses,Illegal deduction,1000.00,1,Skyhost,Bank\n"
    ).encode()

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import",
        files={"file": ("novat.csv", csv_data, "text/csv")},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total_rows"] == 4
    assert body["booked_count"] == 2
    assert body["error_count"] == 2
    assert body["rows"][0]["status"] == "booked"
    assert body["rows"][0]["tax_code"] == "0"
    assert body["rows"][1]["status"] == "booked"
    assert body["rows"][1]["payment_method"] == "kontant"
    assert body["rows"][1]["tax_code"] == "0"
    assert body["rows"][2]["status"] == "error"
    assert "ikke er mva-registrert" in body["rows"][2]["message"]
    assert body["rows"][3]["status"] == "error"
    assert "ikke er mva-registrert" in body["rows"][3]["message"]


def test_direction_inference_vat_side_checks_and_period_locks(client: TestClient) -> None:
    company = _setup_company(client, email="rules@example.no", vat_registered=True)
    cid = company["id"]

    # Lock February so a February row fails cleanly while March rows book.
    lock_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": THIS_YEAR, "maaned": 2},
    )
    assert lock_res.status_code == 200, lock_res.text

    csv_data = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Motpart;Betalt via\n"
        # Blank direction inferred from category + percentage VAT mapped to input code 1
        f"{THIS_YEAR}-03-01;;Programvare;SaaS lisens;1 250,00;25%;Vercel;Bankkonto\n"
        # Negative amount infers Out
        f"{THIS_YEAR}-03-02;;6800;Penn og papir;-250,00;;Staples;Kontant\n"
        # Contradictory direction & category -> error
        f"{THIS_YEAR}-03-03;Inn;Programvare;Feil retning;500,00;1;;\n"
        # Mismatched VAT side (output code 3 on purchase) -> error
        f"{THIS_YEAR}-03-04;Ut;Programvare;Feil mva-side;500,00;3;;\n"
        # Locked period (February) -> error
        f"{THIS_YEAR}-02-15;Ut;Kontorrekvisita;Låst måned;300,00;1;;\n"
        # Owner deposit requires_bilag=False
        f"{THIS_YEAR}-03-05;Inn;Innskudd fra eier;Kapital;20000,00;0;;\n"
    ).encode()

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import?create_missing_parties=false",
        files={"file": ("mixed.csv", csv_data, "text/csv")},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total_rows"] == 6
    assert body["booked_count"] == 3
    assert body["error_count"] == 3
    assert body["missing_bilag_count"] == 2  # owner deposit does not require bilag

    assert body["rows"][0]["status"] == "booked"
    assert body["rows"][0]["direction"] == "ut"
    assert body["rows"][0]["tax_code"] == "1"
    assert body["rows"][0]["party_action"] == "none"

    assert body["rows"][1]["status"] == "booked"
    assert body["rows"][1]["type_code"] == "kontorrekvisita"
    assert Decimal(body["rows"][1]["gross_amount"]) == Decimal("250.00")

    assert body["rows"][2]["status"] == "error"
    assert "retningen" in body["rows"][2]["message"]

    assert body["rows"][3]["status"] == "error"
    assert "gjelder salg" in body["rows"][3]["message"]

    assert body["rows"][4]["status"] == "error"
    assert "låst" in body["rows"][4]["message"]

    assert body["rows"][5]["status"] == "booked"
    assert body["rows"][5]["requires_bilag"] is False


def test_file_level_refusals_and_permissions(client: TestClient) -> None:
    company = _setup_company(client, email="owner@example.no")
    cid = company["id"]

    # Empty file -> 422 invalid_cash_flow_import
    empty = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("empty.csv", b"", "text/csv")},
    )
    assert empty.status_code == 422
    assert empty.json()["code"] == "invalid_cash_flow_import"

    # Unrecognized headers -> 422 invalid_cash_flow_import
    bad_headers = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("bad.csv", b"Foo;Bar\n1;2\n", "text/csv")},
    )
    assert bad_headers.status_code == 422
    assert bad_headers.json()["code"] == "invalid_cash_flow_import"

    # Over 500 rows -> 422 invalid_cash_flow_import
    many_rows = "Date,Direction,Category,Description,Amount incl. VAT\n" + (
        f"{THIS_YEAR}-01-10,Out,Software,Sub,100.00\n" * 501
    )
    too_many = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("many.csv", many_rows.encode(), "text/csv")},
    )
    assert too_many.status_code == 422
    assert too_many.json()["code"] == "invalid_cash_flow_import"

    # Viewer (Leser) can download the template, but cannot preview or post imports.
    join_company(client, cid, email="viewer@example.no", role="viewer")
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "viewer@example.no", "password": PASSWORD},
    )
    assert login.status_code == 200
    assert client.get(f"/api/v1/companies/{cid}/cashflow/import/mal.xlsx").status_code == 200
    csv_ok = (
        "Date,Direction,Category,Description,Amount incl. VAT\n"
        f"{THIS_YEAR}-01-10,Out,Software,Sub,100.00\n"
    ).encode()
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow/import/kontroll",
            files={"file": ("ok.csv", csv_ok, "text/csv")},
        ).status_code
        == 403
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow/import",
            files={"file": ("ok.csv", csv_ok, "text/csv")},
        ).status_code
        == 403
    )


def test_agent_key_preview_runs_and_post_waits_for_approval(client: TestClient) -> None:
    company = _setup_company(client, email="agentowner@example.no")
    cid = company["id"]
    headers = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))

    # Template download is KEY_READ -> 200
    tpl = client.get(
        f"/api/v1/companies/{cid}/cashflow/import/mal.xlsx",
        headers=headers,
    )
    assert tpl.status_code == 200

    # Preview is KEY_PREVIEW -> runs immediately (200) even when writes wait for approval!
    preview = client.post(
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        headers=headers,
        files={"file": ("template.xlsx", tpl.content, XLSX_MEDIA_TYPE)},
    )
    assert preview.status_code == 200
    assert preview.json()["valid_count"] == 2

    # Commit is key_post -> held for human approval (202 approval_pending)!
    commit = client.post(
        f"/api/v1/companies/{cid}/cashflow/import",
        headers=headers,
        files={"file": ("template.xlsx", tpl.content, XLSX_MEDIA_TYPE)},
    )
    assert commit.status_code == 202
    assert commit.json()["code"] == "approval_pending"

    # Reviewed JSON rows endpoints follow the exact same KEY_PREVIEW / key_post rules.
    row_payload = {
        "create_missing_parties": True,
        "rows": [
            {
                "row_number": 4,
                "occurred_on": f"{THIS_YEAR}-03-10",
                "direction": "ut",
                "type_code": "telefon_internett",
                "tax_code": "1",
                "description": "Mobile bill",
                "gross_amount": "1000.00",
                "explicit_vat_amount": "160.00",
                "payment_method": "kredittkort",
            }
        ],
    }
    row_preview = client.post(
        f"/api/v1/companies/{cid}/cashflow/import/rader/kontroll",
        headers=headers,
        json=row_payload,
    )
    assert row_preview.status_code == 200
    assert row_preview.json()["valid_count"] == 1
    assert Decimal(row_preview.json()["rows"][0]["vat_free_amount"]) == Decimal("200.00")

    row_commit = client.post(
        f"/api/v1/companies/{cid}/cashflow/import/rader",
        headers=headers,
        json=row_payload,
    )
    assert row_commit.status_code == 202
    assert row_commit.json()["code"] == "approval_pending"


def test_partial_vat_override_and_credit_card_settlement_flow(client: TestClient) -> None:
    company = _setup_company(client, email="ccflow@example.no", vat_registered=True)
    cid = company["id"]

    # 1. CSV with a mixed-VAT mobile bill paid by credit card, another card bill,
    #    a bank bill, and invalid partial VAT rows.
    csv_data = (
        "Date,Direction,Category,Description,Amount incl. VAT,VAT code,VAT amount,"
        "Counterparty,Payment method\n"
        # Mobile bill: 1000 kr total, 800 kr at 25% VAT (160 kr) -> 640 net + 160 VAT + 200 free
        f"{THIS_YEAR}-03-05,Out,Phone and internet,Telenor March,"
        "1000.00,1,160.00,Telenor,Credit card\n"
        # Full 25% VAT software bill on credit card (auto-calculated 250 kr VAT)
        f"{THIS_YEAR}-03-10,Out,Software and IT expenses,Cloud hosting,"
        "1250.00,1,,Skyhost,Credit card\n"
        # Ordinary bank bill
        f"{THIS_YEAR}-03-12,Out,Office supplies,Printer paper,500.00,1,,Staples,Bank\n"
        # Invalid: explicit VAT higher than mathematically possible at 25%
        f"{THIS_YEAR}-03-15,Out,Phone and internet,Too much VAT,"
        "1000.00,1,250.00,Telenor,Credit card\n"
        # Invalid: paying credit card bill with credit card itself
        f"{THIS_YEAR}-03-20,Out,Credit card bill payment,Self pay,"
        "2250.00,0,,Mastercard,Credit card\n"
    ).encode()

    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("cards.csv", csv_data, "text/csv")},
    )
    assert preview.status_code == 200, preview.text
    pbody = preview.json()
    assert pbody["valid_count"] == 3
    assert pbody["error_count"] == 2
    assert Decimal(pbody["total_out"]) == Decimal("2750.00")
    assert Decimal(pbody["total_credit_card"]) == Decimal("2250.00")
    assert Decimal(pbody["total_vat"]) == Decimal("510.00")  # 160 + 250 + 100

    # Check partial-VAT preview split on row 1 (mobile bill)
    r0 = pbody["rows"][0]
    assert r0["status"] == "preview"
    assert r0["payment_method"] == "kredittkort"
    assert Decimal(r0["gross_amount"]) == Decimal("1000.00")
    assert Decimal(r0["vat_amount"]) == Decimal("160.00")
    assert Decimal(r0["explicit_vat_amount"]) == Decimal("160.00")
    assert Decimal(r0["vat_free_amount"]) == Decimal("200.00")
    assert Decimal(r0["net_amount"]) == Decimal("840.00")

    # Errors keep their parsed fields so the user can adjust them in the UI
    assert pbody["rows"][3]["status"] == "error"
    assert Decimal(pbody["rows"][3]["gross_amount"]) == Decimal("1000.00")
    assert "høyere enn maks mulig" in pbody["rows"][3]["message"]
    assert pbody["rows"][4]["status"] == "error"
    assert "ikke kredittkort" in pbody["rows"][4]["message"]

    # 2. Simulate the user adjusting rows in the preview (keeping the 3 valid rows,
    #    fixing row 5 to Bank to pay off the exact 2250.00 credit card bill, dropping row 4)
    #    and posting via the reviewed JSON endpoint!
    reviewed: dict[str, Any] = {
        "create_missing_parties": True,
        "rows": [
            {
                "row_number": 2,
                "occurred_on": f"{THIS_YEAR}-03-05",
                "direction": "ut",
                "type_code": "telefon_internett",
                "tax_code": "1",
                "description": "Telenor March",
                "party_name": "Telenor",
                "payment_method": "kredittkort",
                "gross_amount": "1000.00",
                "explicit_vat_amount": "160.00",
            },
            {
                "row_number": 3,
                "occurred_on": f"{THIS_YEAR}-03-10",
                "direction": "ut",
                "type_code": "datakostnad",
                "tax_code": "1",
                "description": "Cloud hosting",
                "party_name": "Skyhost",
                "payment_method": "kredittkort",
                "gross_amount": "1250.00",
            },
            {
                "row_number": 4,
                "occurred_on": f"{THIS_YEAR}-03-12",
                "direction": "ut",
                "type_code": "kontorrekvisita",
                "tax_code": "1",
                "description": "Printer paper",
                "party_name": "Staples",
                "payment_method": "bank",
                "gross_amount": "500.00",
            },
        ],
    }
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/rader",
        json=reviewed,
    )
    assert booked.status_code == 200, booked.text
    bbody = booked.json()
    assert bbody["booked_count"] == 3
    assert bbody["error_count"] == 0

    # Check the posted vouchers in the register:
    # - Mobile bill is a 2-part composite entry on 2385 with exact 640+160 and 200 (code 0)
    entries = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    mobile = next(e for e in entries if e["description"] == "Telenor March")
    assert mobile["type_code"] == "sammensatt"
    assert mobile["payment_account"] == "2385"
    assert Decimal(mobile["gross_amount"]) == Decimal("1000.00")
    assert Decimal(mobile["vat_amount"]) == Decimal("160.00")
    assert Decimal(mobile["net_amount"]) == Decimal("840.00")
    assert len(mobile["parts"]) == 2
    assert mobile["parts"][0]["tax_code"] == "1"
    assert Decimal(mobile["parts"][0]["net_amount"]) == Decimal("640.00")
    assert Decimal(mobile["parts"][0]["vat_amount"]) == Decimal("160.00")
    assert mobile["parts"][1]["tax_code"] == "0"
    assert Decimal(mobile["parts"][1]["net_amount"]) == Decimal("200.00")

    # Summary before paying the credit card bill:
    # - cash_position = -500.00 (only Staples came out of 1920 Bank!)
    # - credit_card_balance = 2250.00 (Telenor 1000 + Skyhost 1250 owed on 2385!)
    # - input_vat = 510.00 (all 3 bills' VAT included immediately in MVA!)
    summary_before = client.get(f"/api/v1/companies/{cid}/cashflow/summary").json()
    assert Decimal(summary_before["cash_position"]) == Decimal("-500.00")
    assert Decimal(summary_before["credit_card_balance"]) == Decimal("2250.00")
    assert Decimal(summary_before["input_vat"]) == Decimal("510.00")

    # Re-previewing the same credit card bill triggers duplicate warning!
    dup_check = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/rader/kontroll",
        json={"create_missing_parties": False, "rows": [reviewed["rows"][0]]},
    )
    assert dup_check.status_code == 200
    assert dup_check.json()["duplicate_warning_count"] == 1
    assert dup_check.json()["rows"][0]["possible_duplicate"] is True

    # 3. Pay off the credit card bill via POST /cashflow (Dr 2385 / Cr 1920, 0% VAT)
    settle = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kredittkort_oppgjor",
            "occurred_on": f"{THIS_YEAR}-04-15",
            "gross_amount": "2250.00",
            "description": "Betaling av kredittkortregning mars",
            "tax_code": "0",
            "payment_method": "bank",
        },
    )
    assert settle.status_code == 201, settle.text
    sbody = settle.json()
    assert sbody["account_number"] == "2385"
    assert sbody["payment_account"] == "1920"
    assert Decimal(sbody["vat_amount"]) == Decimal("0.00")

    # Summary after paying the credit card bill:
    # - credit_card_balance = 0.00 (books balanced!)
    # - cash_position = -2750.00 (500 bank bill + 2250 card settlement)
    # - input_vat = still 510.00 (no double-counting!)
    summary_after = client.get(f"/api/v1/companies/{cid}/cashflow/summary").json()
    assert Decimal(summary_after["credit_card_balance"]) == Decimal("0.00")
    assert Decimal(summary_after["cash_position"]) == Decimal("-2750.00")
    assert Decimal(summary_after["input_vat"]) == Decimal("510.00")

    # Direct POST /cashflow with explicit partial VAT also works cleanly
    direct_partial = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "telefon_internett",
            "occurred_on": f"{THIS_YEAR}-04-20",
            "gross_amount": "500.00",
            "description": "Telia April",
            "tax_code": "1",
            "vat_amount": "60.00",
            "payment_method": "kredittkort",
        },
    )
    assert direct_partial.status_code == 201, direct_partial.text
    dp = direct_partial.json()
    assert dp["type_code"] == "sammensatt"
    assert dp["payment_account"] == "2385"
    assert Decimal(dp["vat_amount"]) == Decimal("60.00")
    assert Decimal(dp["net_amount"]) == Decimal("440.00")
    assert len(dp["parts"]) == 2
    assert Decimal(dp["parts"][0]["net_amount"]) == Decimal("240.00")
    assert Decimal(dp["parts"][1]["net_amount"]) == Decimal("200.00")
