"""Tests for Multi-Dimensional, Scenario, Balance & Liquidity Budgets (#80).

Covers:
1. Multiple scenarios per (company, financial_year): Hovedbudsjett, Optimistisk,
   Konservativt — unique scope_key across SQLite/PostgreSQL, side-by-side
   GET .../budsjett/{aar}/scenarier comparison.
2. Per-dimension (department/project) budgets with dimension-filtered actuals
   variance (matching TransactionLineAnalysis) and cross-company 404 isolation
   on foreign dimension_value_id.
3. Balance-sheet budgets (budget_kind='balanse', accounts 1000-2999): cumulative
   month-end ledger actuals including IB opening balances, year-end vs YTD
   ending balances (not summed across months), and refusal of P&L accounts.
4. Liquidity / cash-flow budgets (budget_kind='likviditet', accounts 1000-8299):
   allows both P&L and balance-sheet accounts (e.g. 3000, 6300, 1920, 2220),
   monthly flows, CSV/PDF export with scenario/kind/dimension headers.
"""

from __future__ import annotations

import io
from typing import Any

from fastapi.testclient import TestClient
from pypdf import PdfReader

from tests.conftest import register, write
from tests.test_arsoppgjor_api import _line, _post_opening
from tests.test_cashflow_api import record

YEAR = 2026
PRIOR = 2025


def _company(
    client: TestClient,
    *,
    email: str = "budv2@fjord.no",
    orgnr: str = "910000004",
    first_year: int = PRIOR,
) -> dict[str, Any]:
    session = register(client, email)
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": "Fjord Budsjett AS",
            "first_financial_year": first_year,
            "organisation_form": "AS",
            "vat_registered": True,
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def test_multiple_scenarios_and_side_by_side_comparison(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]

    # Create three scenarios for the exact same year
    for scen, rev, cost in (
        ("Hovedbudsjett", "1200000.00", "720000.00"),
        ("Optimistisk", "1800000.00", "900000.00"),
        ("Konservativt", "900000.00", "660000.00"),
    ):
        resp = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/budsjett/{YEAR}",
            json={
                "scenario": scen,
                "name": f"{scen} {YEAR}",
                "lines": [
                    {"account_number": "3000", "arsbelop": rev},
                    {"account_number": "6300", "arsbelop": cost},
                ],
            },
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["scenario"] == scen

    # Book 100 000 net revenue in January (125 000 gross at 25 %)
    r = record(
        client,
        cid,
        type_code="salg_hoy_sats",
        gross_amount="125000.00",
        occurred_on=f"{YEAR}-01-15",
        description="Januarsalg",
    )
    assert r.status_code == 201

    # List returns all 3 distinct scenarios for YEAR
    listed = client.get(f"/api/v1/companies/{cid}/budsjett").json()
    assert len(listed["budgets"]) == 3
    assert {b["scenario"] for b in listed["budgets"]} == {
        "Hovedbudsjett",
        "Optimistisk",
        "Konservativt",
    }

    # Side-by-side scenario comparison through January
    comp = client.get(
        f"/api/v1/companies/{cid}/budsjett/{YEAR}/scenarier?tom_maned=1&budget_kind=resultat"
    )
    assert comp.status_code == 200, comp.text
    by_scen = {s["scenario"]: s for s in comp.json()["scenarier"]}
    assert set(by_scen) == {"Hovedbudsjett", "Optimistisk", "Konservativt"}
    # Hovedbudsjett Jan = 100k vs actual 100k -> variance 0.00
    assert by_scen["Hovedbudsjett"]["hittil"]["inntekter"]["avvik_kr"] == "0.00"
    # Optimistisk Jan = 150k vs actual 100k -> variance -50 000.00 (unfavorable)
    assert by_scen["Optimistisk"]["hittil"]["inntekter"]["avvik_kr"] == "-50000.00"
    assert by_scen["Optimistisk"]["hittil"]["inntekter"]["gunstig"] is False
    # Konservativt Jan = 75k vs actual 100k -> variance +25 000.00 (favorable)
    assert by_scen["Konservativt"]["hittil"]["inntekter"]["avvik_kr"] == "25000.00"
    assert by_scen["Konservativt"]["hittil"]["inntekter"]["gunstig"] is True

    # Delete only Optimistisk; Hovedbudsjett & Konservativt stay intact
    d = write(
        client,
        "DELETE",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}?scenario=Optimistisk",
    )
    assert d.status_code == 204
    assert (
        client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}?scenario=Optimistisk").status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}?scenario=Hovedbudsjett").status_code
        == 200
    )


def test_dimension_budgets_filtered_actuals_and_cross_company_isolation(
    client: TestClient,
) -> None:
    company = _company(client, email="dimbud@fjord.no", orgnr="910000012")
    cid = company["id"]

    # Create Avdeling dimension with Oslo and Bergen values
    dim_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVDELING", "description": "Avdeling"},
    )
    assert dim_resp.status_code == 201, dim_resp.text
    dim_id = next(d["id"] for d in dim_resp.json() if d["code"] == "AVDELING")

    v1_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "10", "description": "Oslo"},
    )
    assert v1_resp.status_code == 201, v1_resp.text
    v2_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "20", "description": "Bergen"},
    )
    assert v2_resp.status_code == 201, v2_resp.text
    avd_values = next(d["values"] for d in v2_resp.json() if d["id"] == dim_id)
    v_oslo = next(v for v in avd_values if v["value"] == "10")
    v_bergen = next(v for v in avd_values if v["value"] == "20")

    # Post sales for Oslo (80 000 net) and Bergen (40 000 net) in Feb 2026
    r_oslo = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "gross_amount": "100000.00",
            "occurred_on": f"{YEAR}-02-10",
            "description": "Oslo prosjekt",
            "payment_method": "bank",
            "dimension_value_ids": [v_oslo["id"]],
        },
    )
    assert r_oslo.status_code == 201, r_oslo.text
    r_bergen = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "gross_amount": "50000.00",
            "occurred_on": f"{YEAR}-02-12",
            "description": "Bergen prosjekt",
            "payment_method": "bank",
            "dimension_value_ids": [v_bergen["id"]],
        },
    )
    assert r_bergen.status_code == 201, r_bergen.text

    # Save Oslo department budget (60 000 in Feb) and whole-company budget (100 000 in Feb)
    oslo_bud = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}",
        json={
            "scenario": "Hovedbudsjett",
            "dimension_value_id": v_oslo["id"],
            "name": "Avdeling Oslo 2026",
            "lines": [{"account_number": "3000", "maneder": {"2": "60000.00"}}],
        },
    )
    assert oslo_bud.status_code == 200, oslo_bud.text
    assert oslo_bud.json()["dimension_value_id"] == v_oslo["id"]
    assert "Oslo" in oslo_bud.json()["dimension_label"]

    whole_bud = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}",
        json={
            "scenario": "Hovedbudsjett",
            "name": "Hele selskapet 2026",
            "lines": [{"account_number": "3000", "maneder": {"2": "100000.00"}}],
        },
    )
    assert whole_bud.status_code == 200

    # Oslo variance sees ONLY Oslo's 80 000 actual (not Bergen's 40 000)!
    oslo_var = client.get(
        f"/api/v1/companies/{cid}/budsjett/{YEAR}/avvik"
        f"?tom_maned=2&dimension_value_id={v_oslo['id']}"
    ).json()
    assert oslo_var["hittil"]["inntekter"]["budsjett"] == "60000.00"
    assert oslo_var["hittil"]["inntekter"]["regnskap"] == "80000.00"
    assert oslo_var["hittil"]["inntekter"]["avvik_kr"] == "20000.00"

    # Whole company variance sees 80 000 + 40 000 = 120 000!
    whole_var = client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}/avvik?tom_maned=2").json()
    assert whole_var["hittil"]["inntekter"]["regnskap"] == "120000.00"

    # Cross-company isolation: Company B cannot reference Company A's dimension_value_id -> 404
    comp_b = _company(client, email="dimbud-b@fjord.no", orgnr="910000020")
    cid_b = comp_b["id"]
    bad_dim = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid_b}/budsjett/{YEAR}",
        json={
            "dimension_value_id": v_oslo["id"],
            "lines": [{"account_number": "3000", "arsbelop": "12000.00"}],
        },
    )
    assert bad_dim.status_code == 404
    assert bad_dim.json()["code"] == "dimension_not_found"


def test_balance_and_liquidity_budgets_with_exports(client: TestClient) -> None:
    company = _company(client, email="ballik@fjord.no", orgnr="910000039", first_year=YEAR)
    cid = company["id"]

    # Opening balance on 2026-01-01: Bank 1920 = 200 000, Equity 2050 = 200 000
    _post_opening(
        client,
        cid,
        [_line("1920", debit="200000.00"), _line("2050", credit="200000.00")],
        year=YEAR,
    )
    # Jan cash sale: gross 125k -> Bank 1920 +125k (ending 325k), 3000 +100k, 2700 +25k
    r = record(
        client,
        cid,
        type_code="salg_hoy_sats",
        gross_amount="125000.00",
        occurred_on=f"{YEAR}-01-20",
        description="Kontantsalg jan",
    )
    assert r.status_code == 201

    # 1. Eligible accounts for balanse include 1920/2050 and exclude 3000
    bal_list = client.get(f"/api/v1/companies/{cid}/budsjett?budget_kind=balanse").json()
    bal_accts = {a["account_number"] for a in bal_list["accounts"]}
    assert "1920" in bal_accts
    assert "2050" in bal_accts
    assert "3000" not in bal_accts

    # Refuses P&L account 3000 in a balanse budget
    bad_bal = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}",
        json={
            "budget_kind": "balanse",
            "lines": [{"account_number": "3000", "arsbelop": "50000.00"}],
        },
    )
    assert bad_bal.status_code == 422

    # Save balance budget: expected ending Bank 1920 = 300 000 in Jan, 400 000 in Dec;
    # Equity 2050 = 200 000 all year
    bal_saved = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}",
        json={
            "budget_kind": "balanse",
            "name": "Balansebudsjett 2026",
            "lines": [
                {"account_number": "1920", "maneder": {"1": "300000.00", "12": "400000.00"}},
                {"account_number": "2050", "arsbelop": "200000.00"},
            ],
        },
    )
    assert bal_saved.status_code == 200, bal_saved.text
    assert bal_saved.json()["budget_kind"] == "balanse"
    # Balance annual total uses December ending balance (NOT sum of 12 months!)
    assert bal_saved.json()["total_inntekter"] == "400000.00"
    assert bal_saved.json()["total_kostnader"] == "200000.00"

    # Balance variance Jan: actual Bank 1920 = 200k + 125k = 325k vs budget 300k (+25k)
    bal_var = client.get(
        f"/api/v1/companies/{cid}/budsjett/{YEAR}/avvik?budget_kind=balanse&tom_maned=1"
    )
    assert bal_var.status_code == 200, bal_var.text
    bv = bal_var.json()
    assert bv["budget_kind"] == "balanse"
    assert bv["hittil"]["inntekter"]["budsjett"] == "300000.00"
    assert bv["hittil"]["inntekter"]["regnskap"] == "325000.00"
    assert bv["hittil"]["inntekter"]["avvik_kr"] == "25000.00"
    assert bv["hittil"]["inntekter"]["gunstig"] is True

    # 2. Liquidity budget allows BOTH balance accounts (1920, 2220) AND P&L accounts (3000, 6300)
    liq_saved = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}",
        json={
            "budget_kind": "likviditet",
            "scenario": "Kontantstrøm Q1",
            "name": "Likviditetsbudsjett 2026",
            "lines": [
                {"account_number": "3000", "maneder": {"1": "90000.00"}},
                {"account_number": "6300", "maneder": {"1": "30000.00"}},
                {"account_number": "1920", "maneder": {"1": "100000.00"}},
            ],
        },
    )
    assert liq_saved.status_code == 200, liq_saved.text
    assert liq_saved.json()["budget_kind"] == "likviditet"
    assert liq_saved.json()["scenario"] == "Kontantstrøm Q1"

    # CSV & PDF exports respect scenario & budget_kind query parameters
    csv_resp = client.get(
        f"/api/v1/companies/{cid}/budsjett/{YEAR}/csv"
        "?budget_kind=likviditet&scenario=Kontantstr%C3%B8m%20Q1&tom_maned=1"
    )
    assert csv_resp.status_code == 200
    csv_text = csv_resp.content.decode("utf-8-sig")
    assert "Likviditet" in csv_text
    assert "Kontantstrøm Q1" in csv_text

    pdf_resp = client.get(
        f"/api/v1/companies/{cid}/budsjett/{YEAR}/pdf?budget_kind=balanse&tom_maned=1"
    )
    assert pdf_resp.status_code == 200
    pdf_text = "\n".join(
        page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_resp.content)).pages
    )
    assert "Balanse" in pdf_text
    assert "Balansebudsjett 2026" in pdf_text
