"""End-to-end tests for plain-language CSV & Excel (.xlsx) sales invoice and expense imports.

Covers:
- Sales invoices (CSV & .xlsx): dry-run preview, draft creation, multi-line grouping,
  gross-to-net exact Decimal derivation, VAT code mapping, non-VAT company forcing code 0,
  direct issuing (mode="utstedt") + payment registration, and per-invoice savepoint isolation.
- Expenses & supplier bills (CSV & .xlsx): dry-run preview, plain-language category matching
  (Norwegian/English keywords + NS 4102 account numbers), paid cashflow booking (1920 bank &
  1900 cash), unpaid supplier bills on 2400, non-VAT company forcing code 0, and locked-period
  / bad-row savepoint isolation.
- CSV template downloads (with round-trip auto-detection and dry-run import).
- Auto-detection of invoices_csv, invoices_xlsx, expenses_csv, expenses_xlsx without
  regressing journal_csv, parties_csv, or products_xlsx.
- Strict company isolation (404) and viewer/Leser RBAC enforcement (403 on POST, 200 on GET).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from myntos.core.clock import oslo_today
from tests.conftest import TEST_ORIGIN, join_company, register, write
from tests.test_faktura_api import make_company
from tests.test_xlsx_reader import make_xlsx

THIS_YEAR = oslo_today().year
SELLER_ORGNR = "910000004"
CUST_ORGNR_A = "910000012"
CUST_ORGNR_B = "910000020"
SUPP_ORGNR_A = "987654325"
SUPP_ORGNR_B = "923609016"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = SELLER_ORGNR,
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = register(client, email=email)
    org_id = session["memberships"][0]["organization_id"]
    return make_company(
        client,
        org_id,
        orgnr=orgnr,
        vat_registered=vat_registered,
        first_financial_year=THIS_YEAR,
    )


def _upload(
    client: TestClient,
    path: str,
    *,
    filename: str,
    content: bytes,
    content_type: str = "text/csv",
) -> Any:
    return client.post(
        path,
        headers={"Origin": TEST_ORIGIN},
        files={"file": (filename, content, content_type)},
    )


# --- 1. Sales invoices CSV: dry-run, multi-line grouping, gross-to-net, drafts ---


def test_sales_invoices_csv_dry_run_and_draft_creation(client: TestClient) -> None:
    company = _setup_company(client, email="inv-csv@example.no")
    cid = company["id"]

    # Pre-create one existing customer so we verify both "existing" and "will_create"/"created".
    p_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Nordlys Konsult AS",
            "orgnr": CUST_ORGNR_A,
            "address_line": "Storgata 10",
            "postal_code": "0155",
            "city": "Oslo",
        },
    )
    assert p_resp.status_code == 201, p_resp.text

    # 3 rows -> 2 invoices:
    # - 1001 has 2 lines: net unit_price (25% VAT) + gross 1 150,00 (15% VAT -> 1000 + 150)
    # - Row 3 has no invoice ref -> standalone invoice, gross 1 120,00 (12% VAT -> 1000 + 120)
    csv_text = (
        "\ufeffFakturanr;Kunde;Orgnr;Adresse;Postnr;Poststed;Fakturadato;Forfallsdato;"
        "Beskrivelse;Antall;Enhetspris;Beløp inkl. mva;MVA\n"
        f"1001;Nordlys Konsult AS;{CUST_ORGNR_A};Storgata 10;0155;Oslo;{THIS_YEAR}-01-10;"
        f"{THIS_YEAR}-01-24;Rådgivning januar;2;1 500,00;;25%\n"
        f"1001;Nordlys Konsult AS;{CUST_ORGNR_A};Storgata 10;0155;Oslo;{THIS_YEAR}-01-10;"
        f"{THIS_YEAR}-01-24;Servering møte;1;;1 150,00;15%\n"
        f";Fjord Design AS;{CUST_ORGNR_B};Bryggen 2;5003;Bergen;{THIS_YEAR}-01-15;"
        f"{THIS_YEAR}-01-29;Persontransport;1;;1 120,00;12%\n"
    ).encode()

    # Dry-run first: computes exact totals, creates NOTHING in DB.
    dry = _upload(
        client,
        f"/api/v1/companies/{cid}/utvidet/migrering/fakturaer-csv?mode=utkast&dry_run=true",
        filename="fakturaer.csv",
        content=csv_text,
    )
    assert dry.status_code == 200, dry.text
    dry_body = dry.json()
    assert dry_body["dry_run"] is True
    assert dry_body["mode"] == "utkast"
    assert dry_body["total_rows"] == 3
    assert dry_body["total_invoices"] == 2
    assert dry_body["valid_count"] == 2
    assert dry_body["created_count"] == 0
    assert dry_body["error_count"] == 0
    assert Decimal(dry_body["total_net"]) == Decimal("5000.00")
    assert Decimal(dry_body["total_vat"]) == Decimal("1020.00")
    assert Decimal(dry_body["total_gross"]) == Decimal("6020.00")

    inv1, inv2 = dry_body["invoices"]
    assert inv1["invoice_ref"] == "1001"
    assert inv1["row_numbers"] == [1, 2]
    assert inv1["line_count"] == 2
    assert inv1["party_action"] == "existing"
    assert Decimal(inv1["net_total"]) == Decimal("4000.00")
    assert Decimal(inv1["vat_total"]) == Decimal("900.00")
    assert Decimal(inv1["gross_total"]) == Decimal("4900.00")

    assert inv2["customer_name"] == "Fjord Design AS"
    assert inv2["party_action"] == "will_create"
    assert Decimal(inv2["net_total"]) == Decimal("1000.00")
    assert Decimal(inv2["vat_total"]) == Decimal("120.00")
    assert Decimal(inv2["gross_total"]) == Decimal("1120.00")

    # Confirm zero drafts & zero new customers written during dry_run.
    assert client.get(f"/api/v1/companies/{cid}/faktura").json() == []
    parties_after_dry = client.get(f"/api/v1/companies/{cid}/parties").json()
    assert len(parties_after_dry) == 1

    # Real import (mode="utkast"): creates 2 drafts + 1 new customer.
    real = _upload(
        client,
        f"/api/v1/companies/{cid}/utvidet/migrering/fakturaer-csv?mode=utkast&dry_run=false",
        filename="fakturaer.csv",
        content=csv_text,
    )
    assert real.status_code == 200, real.text
    real_body = real.json()
    assert real_body["dry_run"] is False
    assert real_body["created_count"] == 2
    assert real_body["issued_count"] == 0
    assert real_body["error_count"] == 0
    assert [i["status"] for i in real_body["invoices"]] == ["draft_created", "draft_created"]
    assert real_body["invoices"][1]["party_action"] == "created"
    assert all(i["document_id"] is not None for i in real_body["invoices"])

    drafts = client.get(f"/api/v1/companies/{cid}/faktura").json()
    assert len(drafts) == 2
    assert all(d["status"] == "utkast" for d in drafts)
    parties_after = client.get(f"/api/v1/companies/{cid}/parties").json()
    assert {p["name"] for p in parties_after} == {"Nordlys Konsult AS", "Fjord Design AS"}


# --- 2. Sales invoices Excel (.xlsx) & non-VAT company forcing code 0 -----------


def test_sales_invoices_xlsx_and_unregistered_company_forces_zero_vat(
    client: TestClient,
) -> None:
    company = _setup_company(client, email="inv-xlsx-novat@example.no", vat_registered=False)
    cid = company["id"]

    xlsx_bytes = make_xlsx(
        [
            (
                "Salgsfakturaer",
                [
                    [
                        "Invoice No",
                        "Customer",
                        "Invoice Date",
                        "Description",
                        "Qty",
                        "Unit Price",
                        "VAT",
                    ],
                    [
                        "INV-50",
                        "Sørlandet Studio AS",
                        f"{THIS_YEAR}-02-01",
                        "Design",
                        4,
                        1250,
                        "25%",
                    ],
                    [
                        "INV-50",
                        "Sørlandet Studio AS",
                        f"{THIS_YEAR}-02-01",
                        "Oppsett",
                        1,
                        500,
                        "25%",
                    ],
                ],
            )
        ]
    )

    resp = _upload(
        client,
        f"/api/v1/companies/{cid}/utvidet/migrering/fakturaer-csv?mode=utkast",
        filename="invoices.xlsx",
        content=xlsx_bytes,
        content_type=XLSX_MIME,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_invoices"] == 1
    assert body["created_count"] == 1
    assert body["error_count"] == 0
    inv = body["invoices"][0]
    assert inv["line_count"] == 2
    assert Decimal(inv["net_total"]) == Decimal("5500.00")
    assert Decimal(inv["vat_total"]) == Decimal("0.00")
    assert Decimal(inv["gross_total"]) == Decimal("5500.00")

    doc_id = inv["document_id"]
    detail = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}").json()
    assert all(line["tax_code"] == "0" for line in detail["lines"])


# --- 3. Sales invoices mode="utstedt" + payment receipt + savepoint isolation ---


def test_sales_invoices_issue_mode_with_payments_and_error_isolation(
    client: TestClient,
) -> None:
    from datetime import date, timedelta

    today = date.today()
    inv_day = today - timedelta(days=10)
    paid_day = today - timedelta(days=3)
    due_day = today + timedelta(days=4)
    session = register(client, email="inv-issue@example.no")
    company = make_company(
        client,
        session["memberships"][0]["organization_id"],
        first_financial_year=inv_day.year,
    )
    cid = company["id"]

    inv_date = inv_day.isoformat()
    paid_date = paid_day.isoformat()
    due_date = due_day.isoformat()
    # Invoice A: valid, with Betalt_dato -> issued + payment recorded
    # Invoice B: invalid orgnr -> error isolated, does not abort A or C
    # Invoice C: valid, unpaid -> issued only
    csv_bytes = (
        "Fakturanr;Kunde;Orgnr;Adresse;Postnr;Poststed;Fakturadato;Forfallsdato;"
        "Beskrivelse;Antall;Enhetspris;MVA;Betalt_dato\n"
        f"A1;Alpha Kunde AS;{CUST_ORGNR_A};Gate 1;0150;Oslo;{inv_date};{due_date};"
        f"Utvikling;1;10000,00;25%;{paid_date}\n"
        f"B1;Feil Org AS;123456789;Gate 2;0150;Oslo;{inv_date};{due_date};"
        "Skal feile;1;500,00;25%;\n"
        f"C1;Beta Kunde AS;{CUST_ORGNR_B};Gate 3;5000;Bergen;{inv_date};{due_date};"
        "Rådgivning;2;2000,00;25%;\n"
    ).encode()

    resp = _upload(
        client,
        (
            f"/api/v1/companies/{cid}/utvidet/migrering/fakturaer-csv"
            "?mode=utstedt&register_payments=true"
        ),
        filename="utstedte.csv",
        content=csv_bytes,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["mode"] == "utstedt"
    assert body["total_invoices"] == 3
    assert body["issued_count"] == 2
    assert body["payments_recorded_count"] == 1
    assert body["error_count"] == 1
    assert Decimal(body["total_gross"]) == Decimal("17500.00")

    by_ref = {i["invoice_ref"]: i for i in body["invoices"]}
    assert by_ref["A1"]["status"] == "issued_and_paid"
    assert by_ref["A1"]["document_number"] is not None
    assert by_ref["A1"]["payment_voucher_no"] is not None
    assert by_ref["B1"]["status"] == "error"
    assert by_ref["B1"]["document_id"] is None
    assert by_ref["C1"]["status"] == "issued"
    assert by_ref["C1"]["payment_voucher_no"] is None

    # Verify A1 is paid (outstanding == 0) and C1 is issued/open in /faktura/{id}.
    doc_a = client.get(f"/api/v1/companies/{cid}/faktura/{by_ref['A1']['document_id']}").json()
    doc_c = client.get(f"/api/v1/companies/{cid}/faktura/{by_ref['C1']['document_id']}").json()
    assert doc_a["status"] == "utstedt"
    assert Decimal(doc_a["paid_amount"]) == Decimal("12500.00")
    assert Decimal(doc_a["outstanding"]) == Decimal("0.00")
    assert doc_c["status"] == "utstedt"
    assert Decimal(doc_c["outstanding"]) == Decimal("5000.00")


# --- 4. Expenses CSV: dry-run, category resolution, paid (bank/cash) & unpaid 2400 ---


def test_expenses_csv_dry_run_paid_and_unpaid_with_category_matching(
    client: TestClient,
) -> None:
    company = _setup_company(client, email="exp-csv@example.no")
    cid = company["id"]

    d1 = f"{THIS_YEAR}-01-10"
    d2 = f"{THIS_YEAR}-01-12"
    d3 = f"{THIS_YEAR}-01-15"
    due3 = f"{THIS_YEAR}-01-30"
    csv_bytes = (
        "\ufeffDato;Forfallsdato;Fakturanr;Leverandør;Orgnr;Kategori;Beskrivelse;"
        "Beløp;MVA;Status;Betalt_via\n"
        f"{d1};;;Skyhost AS;{SUPP_ORGNR_A};Programvare;Skytjeneste;1 250,00;25%;Betalt;Bank\n"
        f"{d2};;;Kaffe & Kontor AS;;Office supplies;Kaffe og papir;500,00;25%;Ja;Kontant\n"
        f"{d3};{due3};LEV-2026-9;Regnskapspartner AS;{SUPP_ORGNR_B};Regnskap;Månedsoppfølging;"
        "2 500,00;25%;Ubetalt;\n"
        f"{d3};;;Telenor Norge AS;;6900;Mobilabonnement;625,00;25%;Betalt;Bank\n"
    ).encode()

    # Dry-run preview: verifies categories, VAT splits, and writes nothing.
    dry = _upload(
        client,
        f"/api/v1/companies/{cid}/utvidet/migrering/utgifter-csv?dry_run=true",
        filename="utgifter.csv",
        content=csv_bytes,
    )
    assert dry.status_code == 200, dry.text
    dry_body = dry.json()
    assert dry_body["dry_run"] is True
    assert dry_body["total_rows"] == 4
    assert dry_body["valid_count"] == 4
    assert dry_body["booked_paid_count"] == 0
    assert dry_body["registered_unpaid_count"] == 0
    assert dry_body["error_count"] == 0
    assert Decimal(dry_body["total_gross"]) == Decimal("4875.00")
    assert Decimal(dry_body["total_net"]) == Decimal("3900.00")
    assert Decimal(dry_body["total_vat"]) == Decimal("975.00")

    rows_dry = dry_body["rows"]
    assert rows_dry[0]["category_code"] == "datakostnad"
    assert rows_dry[0]["account_number"] == "6810"
    assert rows_dry[0]["tax_code"] == "1"
    assert rows_dry[0]["payment_mode"] == "betalt"
    assert rows_dry[1]["category_code"] == "kontorrekvisita"
    assert rows_dry[1]["account_number"] == "6800"
    assert rows_dry[2]["category_code"] == "fremmed_tjeneste"
    assert rows_dry[2]["account_number"] == "6700"
    assert rows_dry[2]["payment_mode"] == "ubetalt"
    assert rows_dry[3]["category_code"] == "telefon_internett"
    assert rows_dry[3]["account_number"] == "6900"

    assert client.get(f"/api/v1/companies/{cid}/leverandorfakturaer").json()["items"] == []

    # Real import: 3 paid cashflow vouchers + 1 unpaid supplier invoice on 2400.
    real = _upload(
        client,
        f"/api/v1/companies/{cid}/utvidet/migrering/utgifter-csv?dry_run=false",
        filename="utgifter.csv",
        content=csv_bytes,
    )
    assert real.status_code == 200, real.text
    real_body = real.json()
    assert real_body["booked_paid_count"] == 3
    assert real_body["registered_unpaid_count"] == 1
    assert real_body["error_count"] == 0

    rows_real = real_body["rows"]
    assert rows_real[0]["status"] == "booked_paid"
    assert rows_real[0]["voucher_no"] is not None
    assert rows_real[1]["status"] == "booked_paid"
    assert rows_real[1]["voucher_no"] is not None
    assert rows_real[2]["status"] == "registered_unpaid"
    assert rows_real[2]["supplier_invoice_id"] is not None
    assert rows_real[3]["status"] == "booked_paid"

    bills = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer").json()["items"]
    assert len(bills) == 1
    assert bills[0]["invoice_number"] == "LEV-2026-9"
    assert bills[0]["payment_state"] in ("ubetalt", "forfalt")
    assert Decimal(bills[0]["gross_amount"]) == Decimal("2500.00")
    assert Decimal(bills[0]["paid_amount"]) == Decimal("0.00")
    assert Decimal(bills[0]["outstanding"]) == Decimal("2500.00")


# --- 5. Expenses Excel (.xlsx), non-VAT company, locked period isolation --------


def test_expenses_xlsx_unregistered_and_locked_period_isolation(
    client: TestClient,
) -> None:
    company = _setup_company(client, email="exp-xlsx-lock@example.no", vat_registered=False)
    cid = company["id"]

    # Lock January so a January row is rejected while a February row succeeds cleanly.
    lock_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": THIS_YEAR, "maaned": 1, "notat": "Januar låst"},
    )
    assert lock_resp.status_code in (200, 201), lock_resp.text

    xlsx_bytes = make_xlsx(
        [
            (
                "Utgifter",
                [
                    ["Dato", "Leverandør", "Kategori", "Beskrivelse", "Netto", "MVA", "Status"],
                    [
                        f"{THIS_YEAR}-01-10",
                        "Låst Leverandør AS",
                        "Husleie",
                        "Januar",
                        5000,
                        "0%",
                        "Betalt",
                    ],
                    [
                        f"{THIS_YEAR}-02-10",
                        "Kontorbygg AS",
                        "Husleie",
                        "Februar",
                        5000,
                        "25%",
                        "Betalt",
                    ],
                    [
                        f"{THIS_YEAR}-02-12",
                        "Reisebyrå AS",
                        "Reise",
                        "Flybillett",
                        -100,
                        "0%",
                        "Betalt",
                    ],
                ],
            )
        ]
    )

    resp = _upload(
        client,
        f"/api/v1/companies/{cid}/utvidet/migrering/utgifter-csv?default_status=betalt",
        filename="utgifter.xlsx",
        content=xlsx_bytes,
        content_type=XLSX_MIME,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_rows"] == 3
    assert body["booked_paid_count"] == 1
    assert body["error_count"] == 2

    r1, r2, r3 = body["rows"]
    assert r1["status"] == "error"
    assert "låst" in r1["message"].lower()
    assert r2["status"] == "booked_paid"
    assert r2["tax_code"] == "0"
    assert Decimal(r2["vat_amount"]) == Decimal("0.00")
    # Unregistered company with Netto 5000 + explicit 25% supplier VAT -> 6250 total cost.
    assert Decimal(r2["gross_amount"]) == Decimal("6250.00")
    assert r3["status"] == "error"


# --- 6. Template CSV downloads & round-trip detection + dry-run import ----------


def test_template_downloads_round_trip_detect_and_dry_run(client: TestClient) -> None:
    session = register(client, email="tpl-vat@example.no")
    org_id = session["memberships"][0]["organization_id"]
    vat_co = make_company(
        client,
        org_id,
        orgnr=SELLER_ORGNR,
        vat_registered=True,
        first_financial_year=THIS_YEAR,
    )
    novat_co = make_company(
        client,
        org_id,
        orgnr=CUST_ORGNR_A,
        vat_registered=False,
        first_financial_year=THIS_YEAR,
    )

    # VAT-registered company templates carry 25% example rows.
    t_inv = client.get(f"/api/v1/companies/{vat_co['id']}/utvidet/migrering/mal/fakturaer.csv")
    assert t_inv.status_code == 200
    assert t_inv.headers["content-type"].startswith("text/csv")
    assert t_inv.content.startswith(b"\xef\xbb\xbf")
    assert b"25%" in t_inv.content

    t_exp = client.get(f"/api/v1/companies/{vat_co['id']}/utvidet/migrering/mal/utgifter.csv")
    assert t_exp.status_code == 200
    assert t_exp.headers["content-type"].startswith("text/csv")
    assert t_exp.content.startswith(b"\xef\xbb\xbf")
    assert b"25%" in t_exp.content

    # Non-VAT company templates use 0%.
    t_inv_nv = client.get(f"/api/v1/companies/{novat_co['id']}/utvidet/migrering/mal/fakturaer.csv")
    assert t_inv_nv.status_code == 200
    assert b";0%;" in t_inv_nv.content

    # Auto-detect recognizes both downloaded templates cleanly.
    det = write(
        client,
        "POST",
        f"/api/v1/companies/{vat_co['id']}/import/gjenkjenn",
        files=[
            ("files", ("myntos-mal-salgsfakturaer.csv", t_inv.content, "text/csv")),
            ("files", ("myntos-mal-utgifter.csv", t_exp.content, "text/csv")),
        ],
    )
    assert det.status_code == 200, det.text
    by_name = {f["filename"]: f for f in det.json()["files"]}
    assert by_name["myntos-mal-salgsfakturaer.csv"]["export_type"] == "invoices_csv"
    assert by_name["myntos-mal-salgsfakturaer.csv"]["target_route"] == "invoices_csv"
    assert by_name["myntos-mal-utgifter.csv"]["export_type"] == "expenses_csv"
    assert by_name["myntos-mal-utgifter.csv"]["target_route"] == "expenses_csv"

    # Both templates pass dry_run=true with zero errors!
    dry_inv = _upload(
        client,
        f"/api/v1/companies/{vat_co['id']}/utvidet/migrering/fakturaer-csv?dry_run=true",
        filename="mal-fakturaer.csv",
        content=t_inv.content,
    )
    assert dry_inv.status_code == 200, dry_inv.text
    assert dry_inv.json()["error_count"] == 0
    assert dry_inv.json()["valid_count"] == 2

    dry_exp = _upload(
        client,
        f"/api/v1/companies/{vat_co['id']}/utvidet/migrering/utgifter-csv?dry_run=true",
        filename="mal-utgifter.csv",
        content=t_exp.content,
    )
    assert dry_exp.status_code == 200, dry_exp.text
    assert dry_exp.json()["error_count"] == 0
    assert dry_exp.json()["valid_count"] == 2


# --- 7. Auto-detection (.csv & .xlsx) without regressing existing formats -------


def test_detect_invoices_and_expenses_csv_and_xlsx_without_regressions(
    client: TestClient,
) -> None:
    company = _setup_company(client, email="det-sheet@example.no")
    cid = company["id"]

    inv_csv = (
        "Fakturanr;Kunde;Fakturadato;Beskrivelse;Enhetspris;MVA\n"
        f"1001;Kunde A AS;{THIS_YEAR}-03-01;Konsulent;1500;25%\n"
    ).encode()
    inv_xlsx = make_xlsx(
        [
            (
                "Fakturaer",
                [
                    ["Invoice No", "Customer", "Invoice Date", "Description", "Total", "VAT"],
                    ["2001", "Acme AS", f"{THIS_YEAR}-03-02", "Hosting", 1250, "25%"],
                ],
            )
        ]
    )
    exp_csv = (
        "Dato;Leverandør;Kategori;Beskrivelse;Beløp;MVA;Status\n"
        f"{THIS_YEAR}-03-05;Skyhost AS;Programvare;Server;625;25%;Betalt\n"
    ).encode()
    exp_xlsx = make_xlsx(
        [
            (
                "Expenses",
                [
                    ["Date", "Vendor", "Category", "Description", "Amount"],
                    [f"{THIS_YEAR}-03-06", "Posten", "Kontorrekvisita", "Porto", 120],
                ],
            )
        ]
    )
    # Must NOT be hijacked:
    journal_csv = (
        f"Bilagsnr;Dato;Konto;Beskrivelse;Debet;Kredit\n1;{THIS_YEAR}-01-10;1920;Salg;1000;0\n"
    ).encode()
    parties_csv = b"Kundenr;Kundenavn;Orgnr;Adresse\n10001;Nordic AS;910000012;Gata 1\n"
    products_xlsx = make_xlsx(
        [("Produkter", [["Produktnr", "Produktnavn", "Enhetspris"], ["P1", "Konsulent", 1200]])]
    )

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/import/gjenkjenn",
        files=[
            ("files", ("fakturaer.csv", inv_csv, "text/csv")),
            ("files", ("fakturaer.xlsx", inv_xlsx, XLSX_MIME)),
            ("files", ("utgifter.csv", exp_csv, "text/csv")),
            ("files", ("utgifter.xlsx", exp_xlsx, XLSX_MIME)),
            ("files", ("hovedbok.csv", journal_csv, "text/csv")),
            ("files", ("kunder.csv", parties_csv, "text/csv")),
            ("files", ("produkter.xlsx", products_xlsx, XLSX_MIME)),
        ],
    )
    assert resp.status_code == 200, resp.text
    by_name = {f["filename"]: f for f in resp.json()["files"]}

    assert by_name["fakturaer.csv"]["export_type"] == "invoices_csv"
    assert by_name["fakturaer.csv"]["target_route"] == "invoices_csv"
    assert by_name["fakturaer.csv"]["years"] == [THIS_YEAR]

    assert by_name["fakturaer.xlsx"]["export_type"] == "invoices_xlsx"
    assert by_name["fakturaer.xlsx"]["target_route"] == "invoices_csv"
    assert by_name["fakturaer.xlsx"]["years"] == [THIS_YEAR]

    assert by_name["utgifter.csv"]["export_type"] == "expenses_csv"
    assert by_name["utgifter.csv"]["target_route"] == "expenses_csv"
    assert by_name["utgifter.csv"]["years"] == [THIS_YEAR]

    assert by_name["utgifter.xlsx"]["export_type"] == "expenses_xlsx"
    assert by_name["utgifter.xlsx"]["target_route"] == "expenses_csv"
    assert by_name["utgifter.xlsx"]["years"] == [THIS_YEAR]

    assert by_name["hovedbok.csv"]["export_type"] == "journal_csv"
    assert by_name["kunder.csv"]["export_type"] == "parties_csv"
    assert by_name["produkter.xlsx"]["export_type"] == "products_xlsx"

    # Verify formats catalogue exposes both new formats.
    cat = client.get(f"/api/v1/companies/{cid}/import/formater")
    assert cat.status_code == 200
    fmt_codes = {f["code"] for f in cat.json()["formats"]}
    assert {"invoices_csv", "expenses_csv"} <= fmt_codes


# --- 8. Strict company isolation, viewer RBAC, and validation errors (422) ------


def test_company_isolation_rbac_and_validation_errors(client: TestClient) -> None:
    company_a = _setup_company(client, email="owner-a@example.no", orgnr=SELLER_ORGNR)
    cid_a = company_a["id"]

    # Validation errors on owner's own company -> 422 invalid_migration_data.
    empty_resp = _upload(
        client,
        f"/api/v1/companies/{cid_a}/utvidet/migrering/fakturaer-csv",
        filename="empty.csv",
        content=b"",
    )
    assert empty_resp.status_code == 422
    assert empty_resp.json()["code"] == "invalid_migration_data"

    bad_cat_csv = f"Dato;Leverandør;Beløp\n{THIS_YEAR}-01-10;Test AS;100\n".encode()
    bad_cat = _upload(
        client,
        f"/api/v1/companies/{cid_a}/utvidet/migrering/utgifter-csv?default_category=finnes_ikke",
        filename="exp.csv",
        content=bad_cat_csv,
    )
    assert bad_cat.status_code == 422
    assert bad_cat.json()["code"] == "invalid_migration_data"

    # Viewer (Leser) joins cid_a -> 403 on POST imports, 200 on GET templates.
    join_company(client, cid_a, email="viewer-a@example.no", role="viewer")
    sample_inv = (
        f"Kunde;Fakturadato;Beskrivelse;Enhetspris\nKunde AS;{THIS_YEAR}-01-10;Test;100\n"
    ).encode()
    assert (
        _upload(
            client,
            f"/api/v1/companies/{cid_a}/utvidet/migrering/fakturaer-csv?dry_run=true",
            filename="inv.csv",
            content=sample_inv,
        ).status_code
        == 403
    )
    assert (
        _upload(
            client,
            f"/api/v1/companies/{cid_a}/utvidet/migrering/utgifter-csv?dry_run=true",
            filename="exp.csv",
            content=bad_cat_csv,
        ).status_code
        == 403
    )
    assert (
        client.get(f"/api/v1/companies/{cid_a}/utvidet/migrering/mal/fakturaer.csv").status_code
        == 200
    )
    assert (
        client.get(f"/api/v1/companies/{cid_a}/utvidet/migrering/mal/utgifter.csv").status_code
        == 200
    )

    # Unrelated user from Company B -> 404 on all 4 endpoints for Company A.
    _setup_company(client, email="owner-b@example.no", orgnr=CUST_ORGNR_A)
    assert (
        _upload(
            client,
            f"/api/v1/companies/{cid_a}/utvidet/migrering/fakturaer-csv?dry_run=true",
            filename="inv.csv",
            content=sample_inv,
        ).status_code
        == 404
    )
    assert (
        _upload(
            client,
            f"/api/v1/companies/{cid_a}/utvidet/migrering/utgifter-csv?dry_run=true",
            filename="exp.csv",
            content=bad_cat_csv,
        ).status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/companies/{cid_a}/utvidet/migrering/mal/fakturaer.csv").status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/companies/{cid_a}/utvidet/migrering/mal/utgifter.csv").status_code
        == 404
    )
