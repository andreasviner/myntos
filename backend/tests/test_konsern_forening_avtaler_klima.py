"""End-to-end & unit tests for Batch 2F:
- Wave 9 Group Consolidation & Advanced AS Tax / DA-ANS (`konsern`: #60, #61, #62)
- Associations & Nonprofits (`forening`: #59)
- Contract Vault, Property/Lease Register & Control/HMS Checklists (`avtaler`: #66, #88)
- Climate & ESG Accounting (`klima`: #68)

Covers pure domain calculations, PostgreSQL 63-byte identifier limits, HTTP API
lifecycles, PDF/CSV/XML exports, strict group-member `ledger:read` authorization,
and cross-company 404 isolation.
"""

from __future__ import annotations

import io
from datetime import date, timedelta
from decimal import Decimal
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from myntos.db.base import Base
from myntos.domain.avtaler import models as avtaler_models  # noqa: F401
from myntos.domain.forening import models as forening_models  # noqa: F401
from myntos.domain.klima import models as klima_models  # noqa: F401
from myntos.domain.konsern import avanser_skatt
from myntos.domain.konsern import models as konsern_models  # noqa: F401
from tests.conftest import join_company, register, write
from tests.test_cashflow_api import OTHER_ORGNR, THIS_YEAR, create_company, record

THIRD_ORGNR = "910000020"


@pytest.fixture
def batch_client(client: TestClient) -> TestClient:
    """Return the standard test client (Batch 2F routers are wired in router.py)."""
    return client


# --- 0. PostgreSQL 63-byte identifier check & GDPR user FK rule -------------------------


def test_all_batch_2f_identifiers_within_pg_63_bytes_and_user_fks_set_null() -> None:
    expected_tables = {
        "konsern_group",
        "konsern_group_member",
        "konsern_elimination",
        "advanced_tax_schedule",
        "forening_member",
        "forening_donor_gift",
        "company_contract",
        "property_lease",
        "control_checklist",
        "control_checklist_item",
        "climate_activity_override",
    }
    for name in expected_tables:
        assert name in Base.metadata.tables, f"missing table {name}"
        table = Base.metadata.tables[name]
        assert len(table.name) <= 63
        assert "company_id" in table.c
        assert table.c["company_id"].nullable is False

        for constraint in table.constraints:
            if isinstance(constraint.name, str):
                assert len(constraint.name) <= 63, (
                    f"{name}: constraint {constraint.name!r} exceeds 63 bytes"
                )
        for index in table.indexes:
            if index.name:
                assert len(index.name) <= 63, f"{name}: index {index.name!r} exceeds 63 bytes"
        for fk in table.foreign_keys:
            if fk.column.table.name == "app_user":
                assert fk.parent.nullable is True, f"{name}.{fk.parent.name} must be nullable"
                assert fk.ondelete == "SET NULL", (
                    f"{name}.{fk.parent.name} must have ON DELETE SET NULL"
                )


# --- 1. Pure unit tests: Advanced Norwegian Tax calculators -----------------------------


def test_skattefunn_caps_hours_hourly_rate_and_25m_limit() -> None:
    res = avanser_skatt.calculate_skattefunn(
        {
            "project_number": "345678",
            "project_name": "Autonom regnskapsmotor",
            "personnel": [
                {"employee_name": "Kari Utvikler", "hours": "2000", "hourly_rate": "950"},
            ],
            "external_rd_costs": "500000",
            "other_direct_costs": "100000",
        }
    )
    out = res["result"]
    # 1850 hrs * 700 kr = 1 295 000 kr + 500 000 + 100 000 = 1 895 000 kr
    assert out["eligible_internal_nok"] == "1295000.00"
    assert out["capped_basis_nok"] == "1895000.00"
    # 19 % of 1 895 000 = 360 050.00 kr
    assert out["tax_credit_nok"] == "360050.00"
    assert len(out["warnings"]) == 2

    # Annual 25 MNOK cap test
    capped = avanser_skatt.calculate_skattefunn({"external_rd_costs": "30000000"})
    assert capped["result"]["capped_basis_nok"] == "25000000.00"
    assert capped["result"]["tax_credit_nok"] == "4750000.00"


def test_konsernbidrag_tax_effect_split_and_balanced_voucher() -> None:
    res = avanser_skatt.calculate_konsernbidrag(
        {
            "direction": "avgitt",
            "counterparty_name": "Datter AS",
            "counterparty_orgnr": OTHER_ORGNR,
            "amount_nok": "1000000",
            "with_tax_effect": True,
            "ownership_over_90_percent": True,
            "giver_taxable_income_before": "600000",
        }
    )
    out = res["result"]
    assert out["with_tax_effect_nok"] == "600000.00"
    assert out["without_tax_effect_nok"] == "400000.00"
    # 22 % of 600 000 = 132 000 kr
    assert out["tax_effect_nok"] == "132000.00"
    assert out["net_equity_impact_nok"] == "868000.00"
    assert out["voucher_balanced"] is True
    assert out["voucher_total_nok"] == "1000000.00"
    sum_deb = sum((Decimal(ln["debit"]) for ln in out["voucher_lines"]), Decimal("0"))
    sum_cred = sum((Decimal(ln["credit"]) for ln in out["voucher_lines"]), Decimal("0"))
    assert sum_deb == sum_cred == Decimal("1000000.00")


def test_rentebegrensning_thresholds_ebitda_cap_and_equity_escape() -> None:
    # Under 25M group threshold -> 0 disallowed
    under = avanser_skatt.calculate_rentebegrensning(
        {"is_in_group": True, "net_interest_expense_nok": "20000000", "tax_ebitda_nok": "40000000"}
    )
    assert under["result"]["above_threshold"] is False
    assert under["result"]["disallowed_interest_nok"] == "0.00"

    # Over 25M group threshold -> 25 % of 80M = 20M cap -> 10M disallowed
    over = avanser_skatt.calculate_rentebegrensning(
        {"is_in_group": True, "net_interest_expense_nok": "30000000", "tax_ebitda_nok": "80000000"}
    )
    assert over["result"]["above_threshold"] is True
    assert over["result"]["ebitda_cap_nok"] == "20000000.00"
    assert over["result"]["disallowed_interest_nok"] == "10000000.00"
    assert over["result"]["deductible_interest_nok"] == "20000000.00"
    assert over["result"]["carryforward_years"] == 10

    # Equity escape rule (within 2 pp of group equity ratio) -> 0 disallowed
    escaped = avanser_skatt.calculate_rentebegrensning(
        {
            "is_in_group": True,
            "net_interest_expense_nok": "30000000",
            "tax_ebitda_nok": "80000000",
            "equity_ratio_company_percent": "38.50",
            "equity_ratio_group_percent": "40.00",
        }
    )
    assert escaped["result"]["equity_escape_applies"] is True
    assert escaped["result"]["disallowed_interest_nok"] == "0.00"

    # Standalone 5M threshold (only related-party interest disallowed)
    standalone = avanser_skatt.calculate_rentebegrensning(
        {
            "is_in_group": False,
            "net_interest_expense_nok": "8000000",
            "related_party_net_interest_nok": "3000000",
            "tax_ebitda_nok": "16000000",  # 25% = 4M -> raw excess 4M, capped to 3M related
        }
    )
    assert standalone["result"]["threshold_nok"] == "5000000.00"
    assert standalone["result"]["disallowed_interest_nok"] == "3000000.00"


def test_deltakerfastsetting_exact_split_withdrawals_and_fnr_masking() -> None:
    res = avanser_skatt.calculate_deltakerfastsetting(
        {
            "company_taxable_result_nok": "1000000.00",
            "company_net_wealth_nok": "500000.00",
            "shielding_rate_percent": "3.90",
            "partners": [
                {
                    "name": "Ola Deltaker",
                    "identifier_masked": "12058512345",
                    "ownership_percent": "60.00",
                    "withdrawals_nok": "250000.00",
                    "shielding_basis_nok": "200000.00",
                },
                {
                    "name": "Kari Deltaker",
                    "identifier_masked": "987654321",
                    "ownership_percent": "40.00",
                    "withdrawals_nok": "50000.00",
                    "shielding_basis_nok": "100000.00",
                },
            ],
        }
    )
    partners = res["result"]["partners"]
    assert partners[0]["identifier_masked"] == "120585*****"
    assert partners[0]["share_of_result_nok"] == "600000.00"
    assert partners[1]["share_of_result_nok"] == "400000.00"
    # Ola: ord tax 22% of 600k = 132 000; shielding 3.9% of 200k = 7 800
    # taxable withdrawal = 250 000 - 132 000 - 7 800 = 110 200
    # upward 1.72 * 110 200 = 189 544.00; withdrawal tax 22% = 41 699.68
    assert partners[0]["ordinary_income_tax_nok"] == "132000.00"
    assert partners[0]["shielding_deduction_nok"] == "7800.00"
    assert partners[0]["taxable_withdrawal_base_nok"] == "110200.00"
    assert partners[0]["upward_adjusted_addition_nok"] == "189544.00"
    assert partners[0]["withdrawal_tax_nok"] == "41699.68"


# --- 2. HTTP Integration: Konsern, Security Wall, Mellombalanse, RF-1321 & Schedules ----


def test_konsern_consolidation_security_mellombalanse_rf1321_and_schedules(
    batch_client: TestClient,
) -> None:
    session = register(batch_client, "konsern@firma.no", full_name="Konsern Sjef")
    org_id = session["memberships"][0]["organization_id"]
    mor = create_company(batch_client, org_id, name="Mor Holding AS")
    datter = create_company(batch_client, org_id, orgnr=OTHER_ORGNR, name="Datter Drift AS")

    # Book sales in both Mor (100k excl. VAT = 125k gross) and Datter (50k excl. VAT = 62.5k gross)
    r1 = record(batch_client, mor["id"], type_code="salg_hoy_sats", gross_amount="125000.00")
    assert r1.status_code == 201, r1.text
    r2 = record(batch_client, datter["id"], type_code="salg_hoy_sats", gross_amount="62500.00")
    assert r2.status_code == 201, r2.text

    # Also book a contractor expense with a supplier party in Mor for RF-1321
    sup = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{mor['id']}/parties",
        json={
            "party_type": "leverandor",
            "name": "Per Konsulent ENK",
            "orgnr": THIRD_ORGNR,
            "city": "Bergen",
        },
    )
    assert sup.status_code == 201, sup.text
    sup_id = sup.json()["id"]
    r3 = record(
        batch_client,
        mor["id"],
        type_code="fremmed_tjeneste",
        gross_amount="25000.00",
        party_id=sup_id,
    )
    assert r3.status_code == 201, r3.text

    # Create corporate group owned by Mor
    g_resp = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{mor['id']}/konsern/grupper",
        json={"name": "Nordmann Konsern", "description": "Mor + 80 % datter"},
    )
    assert g_resp.status_code == 201, g_resp.text
    group_id = g_resp.json()["id"]
    assert len(g_resp.json()["members"]) == 1
    assert g_resp.json()["members"][0]["role"] == "mor"

    # Add Datter at 80 % ownership
    m_resp = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{mor['id']}/konsern/grupper/{group_id}/medlemmer",
        json={"member_company_id": datter["id"], "ownership_percent": "80.00", "role": "datter"},
    )
    assert m_resp.status_code == 201, m_resp.text

    # Add balanced intercompany elimination: eliminate 10 000 kr internal sale (3000 / 6700)
    e1 = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{mor['id']}/konsern/grupper/{group_id}/elimineringer",
        json={
            "financial_year": THIS_YEAR,
            "account_number": "3000",
            "description": "Eliminering konserninternt salg",
            "debit": "10000.00",
            "credit": "0.00",
        },
    )
    assert e1.status_code == 201, e1.text
    e2 = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{mor['id']}/konsern/grupper/{group_id}/elimineringer",
        json={
            "financial_year": THIS_YEAR,
            "account_number": "6700",
            "description": "Eliminering konserninternt kjøp",
            "debit": "0.00",
            "credit": "10000.00",
        },
    )
    assert e2.status_code == 201, e2.text

    # Run consolidation
    cons = batch_client.get(
        f"/api/v1/companies/{mor['id']}/konsern/grupper/{group_id}/konsolidering?aar={THIS_YEAR}"
    )
    assert cons.status_code == 200, cons.text
    cdata = cons.json()
    assert cdata["eliminations_balanced"] is True
    sales_line = next(ln for ln in cdata["result_lines"] if ln["key"] == "driftsinntekter")
    # 100 000 + 50 000 = 150 000, minus 10 000 elimination = 140 000
    assert Decimal(sales_line["sum_companies"]) == Decimal("150000.00")
    assert Decimal(sales_line["eliminations"]) == Decimal("-10000.00")
    assert Decimal(sales_line["consolidated"]) == Decimal("140000.00")
    # Minority interest: 20 % of Datter's 50 000 profit = 10 000
    assert Decimal(cdata["minority_share_result"]) == Decimal("10000.00")

    # Consolidated PDF & CSV exports
    pdf_r = batch_client.get(
        f"/api/v1/companies/{mor['id']}/konsern/grupper/{group_id}/konsolidering/pdf?aar={THIS_YEAR}"
    )
    assert pdf_r.status_code == 200
    assert pdf_r.content.startswith(b"%PDF-1.4")
    reader = PdfReader(io.BytesIO(pdf_r.content))
    pdf_txt = "\n".join(p.extract_text() or "" for p in reader.pages)
    assert "Konsernregnskap" in pdf_txt
    assert "Nordmann Konsern" in pdf_txt

    csv_r = batch_client.get(
        f"/api/v1/companies/{mor['id']}/konsern/grupper/{group_id}/konsolidering/csv?aar={THIS_YEAR}"
    )
    assert csv_r.status_code == 200
    assert csv_r.content.startswith(b"\xef\xbb\xbf")
    assert "140000,00" in csv_r.content.decode("utf-8-sig")

    # Mellombalanse JSON + PDF
    mb_date = date(THIS_YEAR, 6, 30).isoformat()
    mb = batch_client.get(f"/api/v1/companies/{mor['id']}/konsern/mellombalanse?dato={mb_date}")
    assert mb.status_code == 200, mb.text
    assert Decimal(mb.json()["resultat_ytd"]) == Decimal("80000.00")  # 100k - 20k excl VAT

    mb_pdf = batch_client.get(
        f"/api/v1/companies/{mor['id']}/konsern/mellombalanse/pdf?dato={mb_date}"
    )
    assert mb_pdf.status_code == 200
    assert mb_pdf.content.startswith(b"%PDF-1.4")
    mb_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(mb_pdf.content)).pages)
    assert "Mellombalanse" in mb_text
    assert "8-2a" in mb_text

    # RF-1321 JSON + XML
    rf = batch_client.get(f"/api/v1/companies/{mor['id']}/konsern/rf1321?aar={THIS_YEAR}")
    assert rf.status_code == 200, rf.text
    assert rf.json()["contractor_count"] == 1
    assert Decimal(rf.json()["total_excl_vat"]) == Decimal("20000.00")

    rf_xml = batch_client.get(f"/api/v1/companies/{mor['id']}/konsern/rf1321/xml?aar={THIS_YEAR}")
    assert rf_xml.status_code == 200
    root = ET.fromstring(rf_xml.content)  # noqa: S314 - parsing our own generated XML
    assert root.attrib["skjema"] == "RF-1321"
    assert "Per Konsulent ENK" in rf_xml.content.decode("utf-8")

    # Save & read back SkatteFUNN schedule
    sf_put = write(
        batch_client,
        "PUT",
        f"/api/v1/companies/{mor['id']}/konsern/skatteberegning/skattefunn",
        json={
            "financial_year": THIS_YEAR,
            "payload": {"project_name": "KI-Prosjekt", "external_rd_costs": "1000000"},
        },
    )
    assert sf_put.status_code == 200, sf_put.text
    assert sf_put.json()["saved"] is True
    assert sf_put.json()["data"]["result"]["tax_credit_nok"] == "190000.00"

    sf_get = batch_client.get(
        f"/api/v1/companies/{mor['id']}/konsern/skatteberegning/skattefunn?aar={THIS_YEAR}"
    )
    assert sf_get.status_code == 200
    assert sf_get.json()["saved"] is True

    # SECURITY TEST: A second user who is a member of Mor ONLY (NOT Datter) MUST be refused
    # when trying to run consolidation on the group containing Datter!
    join_company(
        batch_client,
        company_id=mor["id"],
        email="kun-mor@firma.no",
        role="member",
    )
    refused = batch_client.get(
        f"/api/v1/companies/{mor['id']}/konsern/grupper/{group_id}/konsolidering?aar={THIS_YEAR}"
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "unauthorized_group_member"

    # And a stranger trying to attach Mor to their own group gets 404 (no company enumeration)
    stranger = register(batch_client, "stranger@annet.no", full_name="Fremmed")
    s_org = stranger["memberships"][0]["organization_id"]
    s_co = create_company(batch_client, s_org, orgnr=THIRD_ORGNR, name="Annet Selskap AS")
    sg = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{s_co['id']}/konsern/grupper",
        json={"name": "Fremmed Konsern"},
    )
    assert sg.status_code == 201
    add_unauth = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{s_co['id']}/konsern/grupper/{sg.json()['id']}/medlemmer",
        json={"member_company_id": mor["id"], "ownership_percent": "100.00", "role": "datter"},
    )
    assert add_unauth.status_code == 404

    # Cross-company 404 on Mor's group from stranger's company
    cross = batch_client.get(
        f"/api/v1/companies/{s_co['id']}/konsern/grupper/{group_id}/elimineringer"
    )
    assert cross.status_code == 404


# --- 3. HTTP Integration: Forening (Lag og forening) ------------------------------------


def test_forening_members_batch_kontingent_gifts_gaveinnberetning_and_momskomp(
    batch_client: TestClient,
) -> None:
    session = register(batch_client, "forening@klubb.no", full_name="Kasserer")
    org_id = session["memberships"][0]["organization_id"]
    club = create_company(batch_client, org_id, name="Fjord Idrettslag", vat_registered=False)
    other = create_company(
        batch_client, org_id, orgnr=OTHER_ORGNR, name="Naboklubben", vat_registered=False
    )

    # Create members
    m1 = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{club['id']}/forening/medlemmer",
        json={
            "full_name": "Anne Medlem",
            "email": "anne@example.no",
            "tier_name": "Ordinær",
            "annual_dues_nok": "450.00",
        },
    )
    assert m1.status_code == 201, m1.text
    assert m1.json()["member_number"] == "M-0001"

    m2 = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{club['id']}/forening/medlemmer",
        json={
            "full_name": "Per Støttemedlem",
            "tier_name": "Støtte",
            "annual_dues_nok": "300.00",
        },
    )
    assert m2.status_code == 201, m2.text

    # 1-click batch kontingent draft invoices (VAT code "0")
    batch = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{club['id']}/forening/kontingent/fakturer",
        json={"year": THIS_YEAR},
    )
    assert batch.status_code == 201, batch.text
    bdata = batch.json()
    assert bdata["created_count"] == 2
    assert Decimal(bdata["total_amount_nok"]) == Decimal("750.00")

    # Verify generated draft invoice via faktura API carries tax_code="0"
    doc_id = bdata["items"][0]["document_id"]
    inv = batch_client.get(f"/api/v1/companies/{club['id']}/faktura/{doc_id}")
    assert inv.status_code == 200, inv.text
    assert inv.json()["status"] == "utkast"
    assert inv.json()["lines"][0]["tax_code"] == "0"

    # Record donor gifts: one under 500 kr, one 30 000 kr with plaintext 11-digit fnr (must mask!)
    g_small = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{club['id']}/forening/gaver",
        json={
            "donor_name": "Liten Giver",
            "donor_id_masked": "01029012345",
            "gift_date": date(THIS_YEAR, 4, 10).isoformat(),
            "amount_nok": "400.00",
        },
    )
    assert g_small.status_code == 201, g_small.text
    assert g_small.json()["donor_id_masked"] == "010290*****"

    g_big = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{club['id']}/forening/gaver",
        json={
            "donor_name": "Stor Giver",
            "donor_id_masked": "15088054321",
            "gift_date": date(THIS_YEAR, 5, 1).isoformat(),
            "amount_nok": "30000.00",
        },
    )
    assert g_big.status_code == 201, g_big.text
    assert g_big.json()["donor_id_masked"] == "150880*****"

    # Gaveinnberetning summary: 500 kr min, 25 000 kr max cap
    rep = batch_client.get(
        f"/api/v1/companies/{club['id']}/forening/gaveinnberetning?aar={THIS_YEAR}"
    )
    assert rep.status_code == 200, rep.text
    rdata = rep.json()
    assert rdata["qualifying_donor_count"] == 1
    assert Decimal(rdata["total_reportable_nok"]) == Decimal("30000.00")
    assert Decimal(rdata["total_deductible_capped_nok"]) == Decimal("25000.00")

    # CSV & XML exports
    g_csv = batch_client.get(
        f"/api/v1/companies/{club['id']}/forening/gaveinnberetning/csv?aar={THIS_YEAR}"
    )
    assert g_csv.status_code == 200
    assert "25000,00" in g_csv.content.decode("utf-8-sig")
    assert "15088054321" not in g_csv.content.decode("utf-8-sig")

    g_xml = batch_client.get(
        f"/api/v1/companies/{club['id']}/forening/gaveinnberetning/xml?aar={THIS_YEAR}"
    )
    assert g_xml.status_code == 200
    xml_root = ET.fromstring(g_xml.content)  # noqa: S314 - parsing our own generated XML
    assert xml_root.attrib["skjema"] == "Gaveinnberetning"

    # Momskompensasjon simplified model: 9 000 000 kr -> 7M*8% + 2M*6% = 680 000 kr
    mk = batch_client.get(
        f"/api/v1/companies/{club['id']}/forening/momskompensasjon"
        f"?aar={THIS_YEAR}&driftskostnader_nok=9000000&fradrag_nok=0"
    )
    assert mk.status_code == 200, mk.text
    mkd = mk.json()
    assert mkd["meets_minimum_threshold"] is True
    assert Decimal(mkd["tier1_compensation_nok"]) == Decimal("560000.00")
    assert Decimal(mkd["tier2_compensation_nok"]) == Decimal("120000.00")
    assert Decimal(mkd["total_compensation_nok"]) == Decimal("680000.00")

    # Below 100 000 kr threshold -> 0 kr
    mk_low = batch_client.get(
        f"/api/v1/companies/{club['id']}/forening/momskompensasjon"
        f"?aar={THIS_YEAR}&driftskostnader_nok=80000"
    )
    assert mk_low.json()["meets_minimum_threshold"] is False
    assert Decimal(mk_low.json()["total_compensation_nok"]) == Decimal("0.00")

    # Cross-company 404 isolation
    assert (
        batch_client.delete(
            f"/api/v1/companies/{other['id']}/forening/medlemmer/{m1.json()['id']}",
            headers={"Origin": "https://testserver"},
        ).status_code
        == 404
    )
    assert (
        batch_client.delete(
            f"/api/v1/companies/{other['id']}/forening/gaver/{g_big.json()['id']}",
            headers={"Origin": "https://testserver"},
        ).status_code
        == 404
    )


# --- 4. HTTP Integration: Avtaler, Property Leases & HMS Checklists ---------------------


def test_avtaler_contracts_property_leases_kpi_rent_invoicing_and_hms_checklists(
    batch_client: TestClient,
) -> None:
    session = register(batch_client, "avtaler@eiendom.no", full_name="Eiendomssjef")
    org_id = session["memberships"][0]["organization_id"]
    co = create_company(batch_client, org_id, name="Fjord Eiendom AS", vat_registered=True)
    other = create_company(
        batch_client, org_id, orgnr=OTHER_ORGNR, name="Annen Eiendom AS", vat_registered=True
    )

    # 1. Contract with upcoming notice deadline (within 30 days -> severity 'haster')
    today = date.today()
    c_resp = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/avtaler/kontrakter",
        json={
            "title": "ERP-lisensavtale",
            "counterparty_name": "SkyLeverandør AS",
            "contract_kind": "lisens",
            "start_date": (today - timedelta(days=300)).isoformat(),
            "end_date": (today + timedelta(days=105)).isoformat(),
            "notice_days": 90,
            "auto_renews": True,
            "annual_value_nok": "120000.00",
        },
    )
    assert c_resp.status_code == 201, c_resp.text
    contract_id = c_resp.json()["id"]

    alerts = batch_client.get(f"/api/v1/companies/{co['id']}/avtaler/kontrakter/varsler?dager=90")
    assert alerts.status_code == 200
    assert len(alerts.json()) == 1
    assert alerts.json()[0]["severity"] == "haster"

    # 2. Property lease with voluntary VAT (25 %) + KPI adjustment + 1-click rent invoicing
    tenant = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/parties",
        json={"party_type": "kunde", "name": "Leietaker Kontor AS", "orgnr": THIRD_ORGNR},
    )
    assert tenant.status_code == 201
    tenant_id = tenant.json()["id"]

    lease_resp = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/avtaler/utleie",
        json={
            "property_name": "Storgata 10",
            "unit_label": "3. etasje kontor",
            "tenant_party_id": tenant_id,
            "start_date": date(THIS_YEAR, 1, 1).isoformat(),
            "monthly_rent_nok": "20000.00",
            "monthly_shared_cost_nok": "3500.00",
            "vat_applicable": True,
            "deposit_amount_nok": "60000.00",
            "cpi_base_index": "130.00",
        },
    )
    assert lease_resp.status_code == 201, lease_resp.text
    lease_id = lease_resp.json()["id"]

    # Preview KPI adjustment (130.00 -> 136.50 = +5.00 % -> 21 000.00 kr)
    kpi_prev = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/avtaler/utleie/{lease_id}/kpi-justering",
        json={"new_cpi_index": "136.50", "bruk": False},
    )
    assert kpi_prev.status_code == 200, kpi_prev.text
    assert kpi_prev.json()["applied"] is False
    assert Decimal(kpi_prev.json()["new_monthly_rent_nok"]) == Decimal("21000.00")

    # Apply KPI adjustment
    kpi_apply = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/avtaler/utleie/{lease_id}/kpi-justering",
        json={"new_cpi_index": "136.50", "bruk": True},
    )
    assert kpi_apply.status_code == 200
    assert kpi_apply.json()["applied"] is True

    # Generate monthly rent draft invoice (21 000 + 3 500 = 24 500 net, VAT code "3" 25 %)
    rent_inv = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/avtaler/utleie/fakturer",
        json={"year": THIS_YEAR, "month": 5},
    )
    assert rent_inv.status_code == 201, rent_inv.text
    rdata = rent_inv.json()
    assert rdata["created_count"] == 1
    assert Decimal(rdata["total_net_nok"]) == Decimal("24500.00")
    assert rdata["items"][0]["tax_code"] == "3"

    # 3. HMS starter checklist -> cannot sign while 'venter' -> evaluate all -> sign off
    hms = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/avtaler/sjekklister/hms-mal",
        json={"title": "Vår-vernerunde"},
    )
    assert hms.status_code == 201, hms.text
    chk_id = hms.json()["id"]
    items = hms.json()["items"]
    assert len(items) == 8

    # Signing while items are 'venter' fails with 422
    bad_sign = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/avtaler/sjekklister/{chk_id}/signere",
        json={"signed_by_name": "Verneombud", "status": "godkjent"},
    )
    assert bad_sign.status_code == 422

    # Evaluate all items
    for item in items:
        upd = write(
            batch_client,
            "PATCH",
            f"/api/v1/companies/{co['id']}/avtaler/sjekklister/{chk_id}/punkter/{item['id']}",
            json={"result": "ok", "comment": "Kontrollert OK"},
        )
        assert upd.status_code == 200

    # Sign off succeeds
    good_sign = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/avtaler/sjekklister/{chk_id}/signere",
        json={"signed_by_name": "Verneombud", "status": "godkjent"},
    )
    assert good_sign.status_code == 200
    assert good_sign.json()["status"] == "godkjent"
    assert good_sign.json()["signed_by_name"] == "Verneombud"
    assert good_sign.json()["signed_at"] is not None

    # Cross-company 404 isolation
    assert (
        batch_client.delete(
            f"/api/v1/companies/{other['id']}/avtaler/kontrakter/{contract_id}",
            headers={"Origin": "https://testserver"},
        ).status_code
        == 404
    )
    assert (
        batch_client.delete(
            f"/api/v1/companies/{other['id']}/avtaler/utleie/{lease_id}",
            headers={"Origin": "https://testserver"},
        ).status_code
        == 404
    )
    assert (
        batch_client.delete(
            f"/api/v1/companies/{other['id']}/avtaler/sjekklister/{chk_id}",
            headers={"Origin": "https://testserver"},
        ).status_code
        == 404
    )


# --- 5. HTTP Integration: Klimaregnskap & ESG (VSME PDF & CSV) --------------------------


def test_klima_spend_and_activity_emissions_intensity_vsme_pdf_csv_and_isolation(
    batch_client: TestClient,
) -> None:
    session = register(batch_client, "klima@gronn.no", full_name="ESG Leder")
    org_id = session["memberships"][0]["organization_id"]
    co = create_company(batch_client, org_id, name="Grønn Bedrift AS", vat_registered=True)
    other = create_company(
        batch_client, org_id, orgnr=OTHER_ORGNR, name="Nabo Bedrift AS", vat_registered=True
    )

    # Book revenue: 1 000 000 kr excl VAT (= 1 250 000 kr gross) so intensity == total_co2e_kg!
    assert (
        record(
            batch_client, co["id"], type_code="salg_hoy_sats", gross_amount="1250000.00"
        ).status_code
        == 201
    )
    # Book Scope 2 strøm (10 000 excl VAT = 12 500 gross -> 6340 -> 180.00 kg Scope 2)
    assert (
        record(batch_client, co["id"], type_code="strom", gross_amount="12500.00").status_code
        == 201
    )
    # Book Scope 3 varekjøp (10 000 excl VAT = 12 500 gross -> 4000 -> 650.00 kg Scope 3)
    assert (
        record(batch_client, co["id"], type_code="varekjop", gross_amount="12500.00").status_code
        == 201
    )

    # Check factors endpoint
    fac = batch_client.get(f"/api/v1/companies/{co['id']}/klima/faktorer")
    assert fac.status_code == 200
    assert len(fac.json()["spend_factors"]) >= 10
    assert len(fac.json()["activity_factors"]) == 6

    # Add physical activity overrides: 10 000 kWh (Scope 2: 190 kg) + 100 L diesel (Scope 1: 268 kg)
    ov1 = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/klima/aktiviteter",
        json={
            "financial_year": THIS_YEAR,
            "scope": "scope_2",
            "category": "strom_kontor",
            "description": "Kontorlokaler strømforbruk",
            "activity_amount": "10000.000",
            "activity_unit": "kWh",
        },
    )
    assert ov1.status_code == 201, ov1.text
    assert Decimal(ov1.json()["co2e_kg"]) == Decimal("190.00")

    ov2 = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/klima/aktiviteter",
        json={
            "financial_year": THIS_YEAR,
            "scope": "scope_1",
            "category": "firmabil_diesel",
            "description": "Varebil diesel",
            "activity_amount": "100.000",
            "activity_unit": "liter_diesel",
        },
    )
    assert ov2.status_code == 201, ov2.text
    assert Decimal(ov2.json()["co2e_kg"]) == Decimal("268.00")

    # Fetch full climate report
    rep = batch_client.get(f"/api/v1/companies/{co['id']}/klima/rapport?aar={THIS_YEAR}")
    assert rep.status_code == 200, rep.text
    kdata = rep.json()
    assert Decimal(kdata["scope_1_kg"]) == Decimal("268.00")
    # Measured 10 000 kWh (190.00 kg) replaces the 6340 spend estimate (180.00 kg)
    # under GHG Protocol / EFRAG VSME B3 instead of double-counting both.
    assert Decimal(kdata["scope_2_kg"]) == Decimal("190.00")
    assert Decimal(kdata["scope_3_kg"]) == Decimal("650.00")
    assert Decimal(kdata["spend_based_kg"]) == Decimal("650.00")
    assert Decimal(kdata["activity_based_kg"]) == Decimal("458.00")
    assert Decimal(kdata["total_co2e_kg"]) == Decimal("1108.00")
    assert Decimal(kdata["revenue_nok"]) == Decimal("1000000.00")
    # Since revenue == 1.00 MNOK, intensity_kg_per_mnok == total_co2e_kg!
    assert Decimal(kdata["intensity_kg_per_mnok"]) == Decimal(kdata["total_co2e_kg"])

    # VSME PDF & CSV exports
    pdf_r = batch_client.get(f"/api/v1/companies/{co['id']}/klima/pdf?aar={THIS_YEAR}")
    assert pdf_r.status_code == 200
    assert pdf_r.content.startswith(b"%PDF-1.4")
    pdf_txt = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_r.content)).pages)
    assert "VSME B1" in pdf_txt
    assert "VSME B3" in pdf_txt
    assert "Grønn Bedrift AS" in pdf_txt

    csv_r = batch_client.get(f"/api/v1/companies/{co['id']}/klima/csv?aar={THIS_YEAR}")
    assert csv_r.status_code == 200
    assert csv_r.content.startswith(b"\xef\xbb\xbf")
    assert "268,00" in csv_r.content.decode("utf-8-sig")

    # Cross-company 404 isolation
    assert (
        batch_client.delete(
            f"/api/v1/companies/{other['id']}/klima/aktiviteter/{ov1.json()['id']}",
            headers={"Origin": "https://testserver"},
        ).status_code
        == 404
    )


def test_klima_measured_activity_replaces_spend_and_non_overlapping_stays_additive(
    batch_client: TestClient,
) -> None:
    """Measured kWh / fuel / flights replace matching spend; unrelated activity is additive."""
    session = register(batch_client, "klima_override@gronn.no", full_name="ESG Analytiker")
    org_id = session["memberships"][0]["organization_id"]
    co = create_company(batch_client, org_id, name="Målt Energi AS", vat_registered=True)

    # Book 6340 strøm (10 000 kr excl. VAT -> 180.00 kg Scope 2) and
    # 4000 varekjøp (10 000 kr excl. VAT -> 650.00 kg Scope 3).
    assert (
        record(batch_client, co["id"], type_code="strom", gross_amount="12500.00").status_code
        == 201
    )
    assert (
        record(batch_client, co["id"], type_code="varekjop", gross_amount="12500.00").status_code
        == 201
    )

    # Baseline without overrides: both spend lines are counted.
    base = batch_client.get(f"/api/v1/companies/{co['id']}/klima/rapport?aar={THIS_YEAR}").json()
    assert Decimal(base["scope_2_kg"]) == Decimal("180.00")
    assert Decimal(base["scope_3_kg"]) == Decimal("650.00")
    assert Decimal(base["spend_based_kg"]) == Decimal("830.00")
    assert Decimal(base["activity_based_kg"]) == Decimal("0.00")
    assert Decimal(base["total_co2e_kg"]) == Decimal("830.00")

    # Add measured electricity (5 000 kWh = 95.00 kg) -> replaces 6340 spend (180.00 kg).
    ov_kwh = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/klima/aktiviteter",
        json={
            "financial_year": THIS_YEAR,
            "scope": "scope_2",
            "category": "strom_kontor",
            "description": "Målt strøm fra måler",
            "activity_amount": "5000.000",
            "activity_unit": "kWh",
        },
    )
    assert ov_kwh.status_code == 201, ov_kwh.text
    ov_kwh_id = ov_kwh.json()["id"]

    # Add non-overlapping Scope 3 car driving (1 000 km = 170.00 kg) -> additive.
    ov_car = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/klima/aktiviteter",
        json={
            "financial_year": THIS_YEAR,
            "scope": "scope_3",
            "category": "bilkjoring",
            "description": "Tjenestekjøring egen bil",
            "activity_amount": "1000.000",
            "activity_unit": "km_bil",
        },
    )
    assert ov_car.status_code == 201, ov_car.text

    after = batch_client.get(f"/api/v1/companies/{co['id']}/klima/rapport?aar={THIS_YEAR}").json()
    assert Decimal(after["scope_2_kg"]) == Decimal("95.00")
    assert Decimal(after["scope_3_kg"]) == Decimal("820.00")  # 650 spend + 170 km_bil
    assert Decimal(after["spend_based_kg"]) == Decimal("650.00")
    assert Decimal(after["activity_based_kg"]) == Decimal("265.00")  # 95 + 170
    assert Decimal(after["total_co2e_kg"]) == Decimal("915.00")
    assert all(ln["account_number"] != "6340" for ln in after["spend_lines"])

    # Deleting the measured kWh override restores the 6340 spend-based estimate.
    deleted = write(
        batch_client,
        "DELETE",
        f"/api/v1/companies/{co['id']}/klima/aktiviteter/{ov_kwh_id}",
    )
    assert deleted.status_code == 204
    restored = batch_client.get(
        f"/api/v1/companies/{co['id']}/klima/rapport?aar={THIS_YEAR}"
    ).json()
    assert Decimal(restored["scope_2_kg"]) == Decimal("180.00")
    assert Decimal(restored["spend_based_kg"]) == Decimal("830.00")
    assert Decimal(restored["total_co2e_kg"]) == Decimal("1000.00")


def test_avtaler_rent_invoicing_enforces_lease_start_date(batch_client: TestClient) -> None:
    """Rent drafts must never be generated for months before a lease starts."""
    session = register(batch_client, "avtaler_start@eiendom.no", full_name="Utleie Leder")
    org_id = session["memberships"][0]["organization_id"]
    co = create_company(batch_client, org_id, name="Startdato Eiendom AS", vat_registered=True)
    tenant = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/parties",
        json={"party_type": "kunde", "name": "Sommer Leietaker AS", "orgnr": THIRD_ORGNR},
    )
    assert tenant.status_code == 201
    tenant_id = tenant.json()["id"]

    # Lease starts mid-July of THIS_YEAR.
    lease = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/avtaler/utleie",
        json={
            "property_name": "Strandveien 4",
            "unit_label": "Kontor 2B",
            "tenant_party_id": tenant_id,
            "start_date": date(THIS_YEAR, 7, 15).isoformat(),
            "monthly_rent_nok": "15000.00",
            "vat_applicable": False,
        },
    )
    assert lease.status_code == 201, lease.text

    # June (before lease start) must refuse and create no drafts.
    june = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/avtaler/utleie/fakturer",
        json={"year": THIS_YEAR, "month": 6},
    )
    assert june.status_code == 422, june.text
    assert "startdato" in june.json()["detail"].lower()

    # July (lease starts on 15 July -> active in July) creates the draft.
    july = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{co['id']}/avtaler/utleie/fakturer",
        json={"year": THIS_YEAR, "month": 7},
    )
    assert july.status_code == 201, july.text
    assert july.json()["created_count"] == 1
    assert Decimal(july.json()["total_net_nok"]) == Decimal("15000.00")


def test_deltakerfastsetting_per_year_shielding_rate_and_rf1321_wording() -> None:
    """Shielding rate uses per-year table with provisional fallback; RF-1321 wording is honest."""
    base_payload: dict[str, object] = {
        "company_taxable_result_nok": "500000.00",
        "partners": [
            {
                "name": "Ola Deltaker",
                "ownership_percent": "100.00",
                "withdrawals_nok": "200000.00",
                "shielding_basis_nok": "100000.00",
            }
        ],
    }

    r2022 = avanser_skatt.calculate_deltakerfastsetting(base_payload, financial_year=2022)
    assert r2022["result"]["shielding_rate_percent"] == "1.70"
    assert r2022["result"]["shielding_rate_provisional"] is False
    assert r2022["result"]["partners"][0]["shielding_deduction_nok"] == "1700.00"

    r2024 = avanser_skatt.calculate_deltakerfastsetting(base_payload, financial_year=2024)
    assert r2024["result"]["shielding_rate_percent"] == "3.90"
    assert r2024["result"]["shielding_rate_provisional"] is False

    r2025 = avanser_skatt.calculate_deltakerfastsetting(base_payload, financial_year=2025)
    assert r2025["result"]["shielding_rate_percent"] == "3.60"
    assert r2025["result"]["shielding_rate_provisional"] is False
    assert r2025["result"]["partners"][0]["shielding_deduction_nok"] == "3600.00"

    # Future year not yet set by Skattedirektoratet falls back to latest known year as provisional.
    r2027 = avanser_skatt.calculate_deltakerfastsetting(base_payload, financial_year=2027)
    assert r2027["result"]["shielding_rate_percent"] == "3.60"
    assert r2027["result"]["shielding_rate_provisional"] is True
    assert r2027["result"]["shielding_rate_source_year"] == 2025
    assert any("2027" in n and "Foreløpig" in n for n in r2027["result"]["notes"])

    # RF-1321 wording must not claim "ready for Altinn" while official XSD is absent.
    assert "ready for altinn" not in (avanser_skatt.__doc__ or "").lower()
    assert "xsd" in (avanser_skatt.render_rf1321_xml.__doc__ or "").lower()


def test_xml_exporters_strip_illegal_control_chars_and_konsern_preserves_none_orgnr(
    batch_client: TestClient,
) -> None:
    """Forening/RF-1321/NAV XML strip XML 1.0 control chars; konsern keeps None orgnr."""
    from myntos.core.xml_safe import parse_xml_bytes
    from myntos.domain.forening import export as forening_export
    from myntos.domain.forening.service import DonorSummaryRow, GiftReportSummary
    from myntos.domain.fravaer.inntektsmelding import (
        InntektsmeldingRenderData,
        build_inntektsmelding_xml,
    )
    from myntos.domain.konsern.avanser_skatt import Rf1321ContractorRow
    from myntos.domain.ledger.models import Company

    # 1. Forening Gaveinnberetning XML strips C0 control characters.
    dirty_company = Company(name="Klubb\x0b\x0c AS", orgnr="910000004")
    gift_summary = GiftReportSummary(
        company_id=1,
        financial_year=2026,
        min_threshold_nok=Decimal("500.00"),
        max_deduction_nok=Decimal("25000.00"),
        total_gift_count=1,
        total_gifts_nok=Decimal("1000.00"),
        qualifying_donor_count=1,
        total_reportable_nok=Decimal("1000.00"),
        total_deductible_capped_nok=Decimal("1000.00"),
        donors=(
            DonorSummaryRow(
                donor_name="Giver\x00\x0b Navn",
                donor_id_masked="910\x0c000012",
                gift_count=1,
                total_given_nok=Decimal("1000.00"),
                qualifies=True,
                reportable_amount_nok=Decimal("1000.00"),
                deductible_capped_nok=Decimal("1000.00"),
                missing_identifier_warning=False,
            ),
        ),
    )
    gave_xml = forening_export.render_gaveinnberetning_xml(dirty_company, gift_summary)
    assert b"\x00" not in gave_xml and b"\x0b" not in gave_xml and b"\x0c" not in gave_xml
    assert parse_xml_bytes(gave_xml) is not None

    # 2. RF-1321 XML strips C0 control characters.
    rf_xml = avanser_skatt.render_rf1321_xml(
        company_name="Oppdragsgiver\x0b AS",
        company_orgnr="910000004",
        financial_year=2026,
        rows=(
            Rf1321ContractorRow(
                party_id=1,
                party_number="L-1",
                name="Konsulent\x0c ENK",
                orgnr="910000012",
                address="Gate\x00 1",
                total_excl_vat=Decimal("15000.00"),
                voucher_count=2,
            ),
        ),
    )
    assert b"\x00" not in rf_xml and b"\x0b" not in rf_xml and b"\x0c" not in rf_xml
    assert parse_xml_bytes(rf_xml) is not None

    # 3. NAV Inntektsmelding XML strips C0 control characters.
    im_xml = build_inntektsmelding_xml(
        InntektsmeldingRenderData(
            draft_id=1,
            company_name="Arbeidsgiver\x0b AS",
            company_orgnr="910000004",
            underenhet_orgnr=None,
            company_address=None,
            employee_name="Ansatt Navn",
            employee_number="1",
            arbeidsforhold_id="AF-\x0b1",
            fte_percent=Decimal("100.00"),
            ytelse="sykepenger",
            status="utkast",
            first_absence_day=date(2026, 3, 1),
            employer_period_start=date(2026, 3, 1),
            employer_period_end=date(2026, 3, 16),
            calculated_monthly_income=Decimal("50000.00"),
            overridden_monthly_income=None,
            income_basis_note=None,
            employer_requests_refund=False,
            refund_amount_monthly=Decimal("0.00"),
            naturalytelser_dropped_monthly=Decimal("0.00"),
            contact_name="Kontakt\x0c Person",
            contact_phone="9988\x007766",
            aarsak_innsending="Ny",
        ),
        employee_fnr_for_xml="010190 *****",
        fnr_is_masked=True,
    )
    im_bytes = im_xml.encode("utf-8")
    assert b"\x00" not in im_bytes and b"\x0b" not in im_bytes and b"\x0c" not in im_bytes
    assert parse_xml_bytes(im_bytes) is not None

    # 4. Konsern list_groups keeps None orgnr as None (never literal "None").
    session = register(batch_client, "konsern-noorgnr@example.no", full_name="Konsern Eier")
    org_id = session["memberships"][0]["organization_id"]
    parent = write(
        batch_client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": None,
            "is_private": True,
            "name": "Uten Orgnr Mor",
            "address_line": "Storgata 1",
        },
    )
    assert parent.status_code == 201, parent.text
    pid = parent.json()["id"]
    created = write(
        batch_client,
        "POST",
        f"/api/v1/companies/{pid}/konsern/grupper",
        json={"name": "Konsern Uten Orgnr"},
    )
    assert created.status_code == 201, created.text
    listed = batch_client.get(f"/api/v1/companies/{pid}/konsern/grupper")
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["members"][0]["member_orgnr"] is None
