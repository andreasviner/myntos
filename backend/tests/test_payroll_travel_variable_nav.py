"""End-to-end tests for Wave 4B payroll completeness:
- Approved travel claims wired into payroll runs (both already-booked on 2910 and
  approved-unbooked with VAT-deductible outlays), double-payment refusal, and
  clean unlinking on payroll reversal.
- Hourly and variable wage lines (timelonn, overtid, bonus, provisjon, tillegg,
  gross/net trekk) with exact Decimal math, payslip PDF itemization (zero fnr),
  and feriepenger/skattetrekk/AGA rules.
- NAV sykepenger / foreldrepenger refund tracking (1579 / 5800 / 5820 + 2770 / 5400),
  payout (1920 / 1579), period locks, and atomic reversal.
- Full A-melding A02 XML generation (travel allowances with fordel/antall, variable
  lines, and fradragIGrunnlagetForSone) validated against a-meldingen_v2_3.xsd, plus
  0.00 kr A07/ledger reconciliation across LONN accounts 5000, 2600, and 2770.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from lxml import etree as lxml_etree
from pypdf import PdfReader

from myntos.amelding import builder as amelding_builder
from myntos.amelding import reconcile as amelding_reconcile
from myntos.amelding.xmlwriter import AMELDING_NAMESPACE
from myntos.core.config import get_settings
from myntos.domain.ledger.models import Company
from tests.conftest import register, write
from tests.test_faktura_api import make_company

# Pin 2026 so exact Statens sats travel allowance figures stay stable across years.
THIS_YEAR = 2026
TENOR_FNR_1 = "26829398612"


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _setup_employer(
    client: TestClient,
    *,
    email: str = "lonn4b@example.no",
    orgnr: str = "910000012",
    underenhet_orgnr: str = "910000047",
    monthly_salary: str = "50000.00",
    prosent: str = "30.00",
    otp_rate: str = "0.0200",
) -> tuple[int, int]:
    session = register(client, email, full_name="Arbeidsgiver AS")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(
        client, org_id, orgnr=orgnr, name="Lønn Komplett AS", first_financial_year=THIS_YEAR
    )
    cid = int(company["id"])

    settings_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={
            "underenhet_orgnr": underenhet_orgnr,
            "aga_zone": "1",
            "aga_beregningsregel": "generelleNaeringer",
            "default_feriepenger_rate": "0.1200",
            "otp_rate": otp_rate,
            "default_payday_day": 25,
        },
    )
    assert settings_res.status_code == 200, settings_res.text

    emp_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={
            "full_name": "Kari Reisende",
            "fnr": TENOR_FNR_1,
            "employee_number": "101",
        },
    )
    assert emp_res.status_code == 201, emp_res.text
    emp_id = int(emp_res.json()["id"])

    card_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
        json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": prosent},
    )
    assert card_res.status_code == 200, card_res.text

    af_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={
            "start_date": f"{THIS_YEAR}-01-01",
            "monthly_salary": monthly_salary,
            "occupation_code": "1120105",
        },
    )
    assert af_res.status_code == 201, af_res.text
    return cid, emp_id


def _voucher_lines(client: TestClient, company_id: int, voucher_id: int) -> list[dict[str, Any]]:
    res = client.get(f"/api/v1/companies/{company_id}/bilag", params={"aar": THIS_YEAR})
    assert res.status_code == 200, res.text
    for row in res.json()["vouchers"]:
        if row["id"] == voucher_id:
            return list(row["lines"])
    raise AssertionError(f"voucher {voucher_id} not found in bilag")


def _account_net_balance(client: TestClient, company_id: int, account_number: str) -> Decimal:
    res = client.get(f"/api/v1/companies/{company_id}/bilag", params={"aar": THIS_YEAR})
    assert res.status_code == 200, res.text
    net = Decimal("0.00")
    for voucher in res.json()["vouchers"]:
        for ln in voucher["lines"]:
            if ln["account_number"] == account_number:
                net += Decimal(ln["debit"]) - Decimal(ln["credit"])
    return net


# --- 1. Travel claims in payroll (booked 2910 & unbooked 71xx + reversal) ----------------


def test_booked_travel_claim_in_payroll_no_double_booking_and_reversal_unlinks(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    cid, emp_id = _setup_employer(client, email="reise-bokfort@example.no")

    # Create a Statens sats travel claim linked to emp_id with taxable km & diett excess:
    # - 100 km: 530.00 total (350.00 tax-free, 180.00 taxable)
    # - overnight hotel diett: 1012.00 total (693.00 tax-free, 319.00 taxable)
    # - day diett 6-12h: 397.00 total (200.00 tax-free, 197.00 taxable)
    # - nattillegg: 452.00 total (452.00 tax-free, 0.00 taxable)
    # Totals: 2391.00 = 1695.00 tax-free + 696.00 taxable.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "employee_id": emp_id,
            "claimant_name": "Kari Reisende",
            "title": "Kundemøte Bergen",
            "purpose": "Prosjektgjennomgang",
            "rate_scheme": "statens_sats",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": f"{THIS_YEAR}-03-05",
                    "from_place": "Oslo",
                    "to_place": "Drammen",
                    "km": "100",
                },
                {
                    "item_kind": "diett",
                    "occurred_on": f"{THIS_YEAR}-03-05",
                    "diett_type": "over_hotell",
                    "quantity": 1,
                },
                {
                    "item_kind": "diett",
                    "occurred_on": f"{THIS_YEAR}-03-06",
                    "diett_type": "dag_6_12",
                    "quantity": 1,
                },
                {
                    "item_kind": "nattillegg",
                    "occurred_on": f"{THIS_YEAR}-03-05",
                    "quantity": 1,
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    claim_id = int(created.json()["id"])

    # Draft claim is NOT yet ready for payroll and refused if included.
    ready_before = client.get(f"/api/v1/companies/{cid}/lonn/reiseregninger-klare").json()
    assert ready_before == []
    draft_refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-25",
            "travel_claim_ids": [claim_id],
        },
    )
    assert draft_refused.status_code == 409

    # Approve and book to REISE (creates expense on 7100/7150 and liability on 2910).
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn").status_code
        == 200
    )
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor",
        json={"booked_on": f"{THIS_YEAR}-03-08"},
    )
    assert booked.status_code == 200, booked.text

    # Now it appears in ready-for-payroll list with exact tax-free / taxable excess split.
    ready = client.get(f"/api/v1/companies/{cid}/lonn/reiseregninger-klare").json()
    assert len(ready) == 1
    assert ready[0]["id"] == claim_id
    assert ready[0]["is_booked"] is True
    assert ready[0]["total_amount"] == "2391.00"
    assert ready[0]["tax_free_amount"] == "1695.00"
    assert ready[0]["taxable_amount"] == "696.00"
    assert ready[0]["km_total"] == "100.00"
    assert ready[0]["taxable_km_excess"] == "180.00"
    assert ready[0]["taxable_diett_excess"] == "516.00"

    # Create & post payroll run with this travel claim.
    run_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-25",
            "travel_claim_ids": [claim_id],
        },
    )
    assert run_draft.status_code == 201, run_draft.text
    run_id = int(run_draft.json()["id"])

    posted_res = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert posted_res.status_code == 200, posted_res.text
    run = posted_res.json()
    line = run["lines"][0]
    assert line["gross_salary"] == "50000.00"
    assert line["travel_tax_free"] == "1695.00"
    assert line["travel_taxable"] == "696.00"
    # Withholding tax 30% on (50 000 + 696 taxable travel) = 15 208.80 -> rounded to 15 209 kr.
    assert line["forskuddstrekk"] == "15209.00"
    # Net pay = 50 000 + 2 391 (full travel reimbursement) - 15 209 = 37 182.00.
    assert line["net_pay"] == "37182.00"
    # AGA basis = 50 000 + 696 taxable travel + 1 000 OTP = 51 696.00 -> 14.1% = 7 289.14.
    assert line["aga_basis"] == "51696.00"
    assert line["aga_amount"] == "7289.14"

    # Inspect LONN voucher: clears Dr 2910 (2 391.00), does NOT double-book 7100/7150, NEVER 1950!
    v_lines = _voucher_lines(client, cid, run["transaction_pk"])
    accts = {ln["account_number"] for ln in v_lines}
    assert "2910" in accts
    assert "7100" not in accts
    assert "7150" not in accts
    assert "1950" not in accts
    line_2910 = [ln for ln in v_lines if ln["account_number"] == "2910"]
    assert sum((Decimal(ln["debit"]) for ln in line_2910), Decimal("0.00")) == Decimal("2391.00")
    # Net balance on 2910 across REISE + LONN is 0.00 kr (fully moved to 2930 Skyldig lønn)!
    assert _account_net_balance(client, cid, "2910") == Decimal("0.00")

    # Claim is now marked utbetalt and linked to payroll_run_id; double payout/link is refused!
    claim_after = client.get(f"/api/v1/companies/{cid}/reise/{claim_id}").json()
    assert claim_after["status"] == "utbetalt"
    assert claim_after["payroll_run_id"] == run_id

    refuse_direct_payout = write(
        client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/utbetal", json={}
    )
    assert refuse_direct_payout.status_code == 409

    refuse_second_run = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": THIS_YEAR,
            "month": 4,
            "payday": f"{THIS_YEAR}-04-25",
            "travel_claim_ids": [claim_id],
        },
    )
    assert refuse_second_run.status_code == 409

    # Reversing the payroll run unlinks the travel claim and restores status to bokfort!
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/reverser",
        json={"reason": "Må korrigere lønnsslipp for mars"},
    )
    assert rev.status_code == 200, rev.text
    claim_unlinked = client.get(f"/api/v1/companies/{cid}/reise/{claim_id}").json()
    assert claim_unlinked["payroll_run_id"] is None
    assert claim_unlinked["status"] == "bokfort"

    # Ready list includes it again so it can be pulled into a replacement run!
    ready_again = client.get(f"/api/v1/companies/{cid}/lonn/reiseregninger-klare").json()
    assert [c["id"] for c in ready_again] == [claim_id]


def test_unbooked_approved_travel_claim_books_expenses_and_input_vat_in_lonn(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    cid, emp_id = _setup_employer(client, email="reise-ubokfort@example.no")

    # Create approved (NOT booked) travel claim with km + diett + VAT-deductible utlegg (12% VAT).
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "employee_id": emp_id,
            "claimant_name": "Kari Reisende",
            "title": "Dagstur Trondheim",
            "purpose": "Kundemøte",
            "rate_scheme": "skatteetaten_trekkfri",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": f"{THIS_YEAR}-03-10",
                    "from_place": "Oslo",
                    "to_place": "Gardermoen",
                    "km": "100",
                },
                {
                    "item_kind": "diett",
                    "occurred_on": f"{THIS_YEAR}-03-10",
                    "diett_type": "dag_6_12",
                    "quantity": 1,
                },
                {
                    "item_kind": "utlegg",
                    "occurred_on": f"{THIS_YEAR}-03-10",
                    "description": "Flytoget tur/retur",
                    "gross_amount": "1120.00",
                    "tax_code": "13",
                    "account_number": "7140",
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    claim_id = int(created.json()["id"])
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn").status_code
        == 200
    )

    ready = client.get(f"/api/v1/companies/{cid}/lonn/reiseregninger-klare").json()
    assert len(ready) == 1
    assert ready[0]["is_booked"] is False
    assert ready[0]["total_amount"] == "1670.00"  # 350 + 200 + 1120

    # Include directly in payroll run (without separate REISE booking).
    run_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-25",
            "travel_claim_ids": [claim_id],
        },
    )
    assert run_draft.status_code == 201, run_draft.text
    run_id = int(run_draft.json()["id"])
    posted = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor").json()

    # LONN voucher books 7100 (350), 7150 (200), 7140 (1000), and 2710 input VAT (120) directly!
    v_lines = _voucher_lines(client, cid, posted["transaction_pk"])
    debits_by_acct: dict[str, Decimal] = {}
    for ln in v_lines:
        debits_by_acct[ln["account_number"]] = debits_by_acct.get(
            ln["account_number"], Decimal("0.00")
        ) + Decimal(ln["debit"])
    assert debits_by_acct.get("7100") == Decimal("350.00")
    assert debits_by_acct.get("7150") == Decimal("200.00")
    assert debits_by_acct.get("7140") == Decimal("1000.00")
    assert debits_by_acct.get("2710") == Decimal("120.00")
    assert "2910" not in debits_by_acct

    # Claim is utbetalt; reversing payroll run restores status back to godkjent (not bokfort!).
    assert client.get(f"/api/v1/companies/{cid}/reise/{claim_id}").json()["status"] == "utbetalt"
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/reverser",
        json={"reason": "Korrigering av lønnskjøring med ubokført reise"},
    )
    assert rev.status_code == 200, rev.text
    restored = client.get(f"/api/v1/companies/{cid}/reise/{claim_id}").json()
    assert restored["status"] == "godkjent"
    assert restored["payroll_run_id"] is None


# --- 2. Hourly & variable wage lines + payslip PDF (zero fnr) ----------------------------


def test_variable_wage_lines_exact_decimal_and_payslip_pdf_without_fnr(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    cid, emp_id = _setup_employer(client, email="variabel@example.no", monthly_salary="50000.00")

    variable_lines = [
        {
            "employee_id": emp_id,
            "kind": "timelonn",
            "description": "Ekstratimer prosjekt A",
            "hours": "10.00",
            "rate": "450.00",
            "feriepenger_eligible": True,
        },
        {
            "employee_id": emp_id,
            "kind": "overtid",
            "description": "Overtid 50 %",
            "hours": "4.00",
            "rate": "675.00",
            "feriepenger_eligible": True,
        },
        {
            "employee_id": emp_id,
            "kind": "bonus",
            "description": "Engangsbonus uten feriepenger",
            "amount": "5000.00",
            "feriepenger_eligible": False,
        },
        {
            "employee_id": emp_id,
            "kind": "provisjon",
            "description": "Salgsprovisjon Q1",
            "amount": "3000.00",
            "feriepenger_eligible": True,
        },
        {
            "employee_id": emp_id,
            "kind": "tillegg",
            "description": "Ulempetillegg kveld",
            "amount": "800.00",
            "feriepenger_eligible": True,
        },
        {
            "employee_id": emp_id,
            "kind": "trekk",
            "description": "Bruttotrekk permisjon",
            "amount": "500.00",
            "is_net_deduction": False,
        },
        {
            "employee_id": emp_id,
            "kind": "trekk",
            "description": "Kantinetrekk",
            "amount": "600.00",
            "is_net_deduction": True,
        },
    ]

    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-25",
            "variable_lines": variable_lines,
        },
    )
    assert draft.status_code == 201, draft.text
    run_id = int(draft.json()["id"])

    posted = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor").json()
    line = posted["lines"][0]
    # Gross = 50000 + 4500 + 2700 + 5000 + 3000 + 800 - 500 = 65500.00.
    assert line["gross_salary"] == "65500.00"
    # Feriepenger basis excludes the 5000.00 bonus marked feriepenger_eligible=False -> 60500.00.
    assert line["feriepenger_basis"] == "60500.00"
    assert line["feriepenger_accrued"] == "7260.00"  # 12% of 60500
    # 30% forskuddstrekk on 65500 = 19650.00.
    assert line["forskuddstrekk"] == "19650.00"
    # Net deduction = 600.00; net pay = 65500 - 19650 - 600 = 45250.00.
    assert line["net_deduction"] == "600.00"
    assert line["net_pay"] == "45250.00"
    assert len(line["variable_lines"]) == 7

    # Verify net deduction credited to 2910 and 5000 net debit = 66 000 - 500 = 65 500.00.
    v_lines = _voucher_lines(client, cid, posted["transaction_pk"])
    net_5000 = sum(
        (
            Decimal(ln["debit"]) - Decimal(ln["credit"])
            for ln in v_lines
            if ln["account_number"] == "5000"
        ),
        Decimal("0.00"),
    )
    assert net_5000 == Decimal("65500.00")
    assert any(ln["account_number"] == "5000" and ln["debit"] == "66000.00" for ln in v_lines)
    assert any(ln["account_number"] == "5000" and ln["credit"] == "500.00" for ln in v_lines)
    assert any(ln["account_number"] == "2910" and ln["credit"] == "600.00" for ln in v_lines)

    # Payslip PDF shows itemized variable lines and NEVER includes plaintext fnr!
    pdf_res = client.get(
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/lonnsslipp/{line['id']}/pdf"
    )
    assert pdf_res.status_code == 200, pdf_res.text
    reader = PdfReader(io.BytesIO(pdf_res.content))
    assert reader.is_encrypted is False
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Ekstratimer prosjekt A" in text
    assert "Overtid 50 %" in text
    assert "Salgsprovisjon Q1" in text
    assert "Kantinetrekk" in text
    assert TENOR_FNR_1 not in text


# --- 3. NAV sykepenger / foreldrepenger refunds ------------------------------------------


def test_nav_refund_accrual_payout_period_lock_and_atomic_reversal(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    cid, emp_id = _setup_employer(client, email="nav-refusjon@example.no")

    # 1. Sykepenger refund: 20 000 + 2 400 feriepenger = 22 400, zone 1 AGA 14.1% = 3 158.40.
    syk_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/nav-refusjon",
        json={
            "employee_id": emp_id,
            "kind": "sykepenger",
            "period_from": f"{THIS_YEAR}-03-01",
            "period_to": f"{THIS_YEAR}-03-20",
            "refund_amount": "20000.00",
            "feriepenger_refund_amount": "2400.00",
            "reference": "NAV-SYK-01",
        },
    )
    assert syk_res.status_code == 201, syk_res.text
    syk = syk_res.json()
    assert syk["status"] == "bokfort"
    assert syk["total_refund_amount"] == "22400.00"
    assert syk["aga_rate"] == "0.1410"
    assert syk["aga_refund_amount"] == "3158.40"

    syk_lines = _voucher_lines(client, cid, syk["accrual_voucher_id"])
    assert {(ln["account_number"], ln["debit"], ln["credit"]) for ln in syk_lines} == {
        ("1579", "22400.00", "0.00"),
        ("5800", "0.00", "22400.00"),
        ("2770", "3158.40", "0.00"),
        ("5400", "0.00", "3158.40"),
    }

    # 2. Foreldrepenger refund credits 5820.
    for_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/nav-refusjon",
        json={
            "employee_id": emp_id,
            "kind": "foreldrepenger",
            "period_from": f"{THIS_YEAR}-04-01",
            "period_to": f"{THIS_YEAR}-04-15",
            "refund_amount": "10000.00",
        },
    )
    assert for_res.status_code == 201, for_res.text
    foreldre = for_res.json()
    for_lines = _voucher_lines(client, cid, foreldre["accrual_voucher_id"])
    assert any(ln["account_number"] == "5820" and ln["credit"] == "10000.00" for ln in for_lines)

    # Summary before payout: 32 400 receivable, 0 received, 4 568.40 AGA reduction.
    summary_1 = client.get(f"/api/v1/companies/{cid}/lonn/nav-refusjon").json()
    assert summary_1["outstanding_receivable"] == "32400.00"
    assert summary_1["received_ytd"] == "0.00"
    assert summary_1["total_aga_reduction"] == "4568.40"

    # 3. Mark sykepenger paid: Dr 1920 / Cr 1579.
    paid_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/nav-refusjon/{syk['id']}/utbetalt",
        json={"paid_date": f"{THIS_YEAR}-03-28"},
    )
    assert paid_res.status_code == 200, paid_res.text
    paid = paid_res.json()
    assert paid["status"] == "utbetalt"
    assert paid["payout_voucher_id"] is not None
    payout_lines = _voucher_lines(client, cid, paid["payout_voucher_id"])
    assert {(ln["account_number"], ln["debit"], ln["credit"]) for ln in payout_lines} == {
        ("1920", "22400.00", "0.00"),
        ("1579", "0.00", "22400.00"),
    }

    summary_2 = client.get(f"/api/v1/companies/{cid}/lonn/nav-refusjon").json()
    assert summary_2["outstanding_receivable"] == "10000.00"
    assert summary_2["received_ytd"] == "22400.00"

    # 4. Period lock blocks reversal in locked March.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas",
            json={"aar": THIS_YEAR, "maaned": 3, "notat": "Lukket mars"},
        ).status_code
        == 200
    )
    locked_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/nav-refusjon/{syk['id']}/reverser",
        json={"reason": "Forsøker å reversere i låst måned"},
    )
    assert locked_rev.status_code == 409
    assert locked_rev.json()["code"] == "period_locked"

    # Unlock March, then reverse paid sykepenger claim atomically (reverses payout AND accrual!).
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas-opp",
            json={"aar": THIS_YEAR, "maaned": 3, "begrunnelse": "Retter NAV-krav"},
        ).status_code
        == 200
    )
    rev_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/nav-refusjon/{syk['id']}/reverser",
        json={"reason": "NAV avslo kravet for sykepengeperioden"},
    )
    assert rev_res.status_code == 200, rev_res.text
    rev_body = rev_res.json()
    assert rev_body["status"] == "reversert"
    assert rev_body["reversed_by_voucher_id"] is not None
    assert rev_body["payout_reversal_voucher_id"] is not None

    # Only foreldrepenger remains on 1579 (10 000), 5800 and 1920 net to 0.00!
    assert _account_net_balance(client, cid, "5800") == Decimal("0.00")
    assert _account_net_balance(client, cid, "1920") == Decimal("0.00")
    assert _account_net_balance(client, cid, "1579") == Decimal("10000.00")


# --- 4. Full A-melding A02 XML + A07/Ledger reconciliation (0.00 kr diff!) ---------------


def test_amelding_a02_xml_and_reconciliation_with_variable_travel_and_nav_refund(
    client: TestClient, payroll_pii_key: str, tmp_path: Path
) -> None:
    del payroll_pii_key
    cid, emp_id = _setup_employer(client, email="amelding4b@example.no", monthly_salary="50000.00")

    # Book a Statens sats travel claim (km + overnight hotel diett + day diett + nattillegg).
    claim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "employee_id": emp_id,
            "claimant_name": "Kari Reisende",
            "title": "Salgsreise Stavanger",
            "purpose": "Kundemøter",
            "rate_scheme": "statens_sats",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": f"{THIS_YEAR}-03-04",
                    "from_place": "Oslo",
                    "to_place": "Sandefjord",
                    "km": "100",
                },
                {
                    "item_kind": "diett",
                    "occurred_on": f"{THIS_YEAR}-03-04",
                    "diett_type": "over_hotell",
                    "quantity": 1,
                },
                {
                    "item_kind": "diett",
                    "occurred_on": f"{THIS_YEAR}-03-05",
                    "diett_type": "dag_6_12",
                    "quantity": 1,
                },
                {
                    "item_kind": "nattillegg",
                    "occurred_on": f"{THIS_YEAR}-03-04",
                    "quantity": 1,
                },
            ],
        },
    ).json()
    claim_id = int(claim["id"])
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn").status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor",
            json={"booked_on": f"{THIS_YEAR}-03-06"},
        ).status_code
        == 200
    )

    # Post March payroll run combining variable lines + booked travel claim.
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-25",
            "travel_claim_ids": [claim_id],
            "variable_lines": [
                {
                    "employee_id": emp_id,
                    "kind": "timelonn",
                    "description": "Timelønn prosjekt",
                    "hours": "10.00",
                    "rate": "400.00",
                },
                {
                    "employee_id": emp_id,
                    "kind": "overtid",
                    "description": "Overtid 50 %",
                    "hours": "2.00",
                    "rate": "600.00",
                },
                {
                    "employee_id": emp_id,
                    "kind": "provisjon",
                    "description": "Salgsprovisjon",
                    "amount": "2500.00",
                },
                {
                    "employee_id": emp_id,
                    "kind": "bonus",
                    "description": "Resultatbonus",
                    "amount": "1000.00",
                },
                {
                    "employee_id": emp_id,
                    "kind": "tillegg",
                    "description": "Vaktillegg",
                    "amount": "500.00",
                },
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    run_id = int(draft.json()["id"])
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor").status_code
        == 200
    )

    # Also book a March NAV sykepenger refund (10 000 kr -> 1 410 kr AGA reduction on 2770/5400).
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/nav-refusjon",
            json={
                "employee_id": emp_id,
                "kind": "sykepenger",
                "period_from": f"{THIS_YEAR}-03-01",
                "period_to": f"{THIS_YEAR}-03-10",
                "refund_amount": "10000.00",
            },
        ).status_code
        == 201
    )

    # Check A-melding preview.
    preview_res = client.get(
        f"/api/v1/companies/{cid}/amelding/forhandsvis",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert preview_res.status_code == 200, preview_res.text
    preview = preview_res.json()
    assert preview["submittable"] is True
    assert preview["nav_refund_aga_basis"] == "10000.00"
    assert preview["nav_refund_aga_amount"] == "1410.00"

    # Download & parse canonical A02 XML and validate against Skatteetaten's v2.3 XSD.
    xml_res = client.get(
        f"/api/v1/companies/{cid}/amelding/xml",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert xml_res.status_code == 200, xml_res.text
    xsd_path = Path(__file__).parent / "fixtures" / "amelding" / "a-meldingen_v2_3.xsd"
    lxml_etree.XMLSchema(lxml_etree.parse(str(xsd_path))).assertValid(
        lxml_etree.fromstring(xml_res.content)
    )
    if shutil.which("xmllint") is not None:
        xml_file = tmp_path / "a02_nav.xml"
        xml_file.write_bytes(xml_res.content)
        lint = subprocess.run(  # noqa: S603
            ["xmllint", "--noout", "--schema", str(xsd_path), str(xml_file)],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        )
        assert lint.returncode == 0, lint.stderr

    root = ET.fromstring(xml_res.content)  # noqa: S314
    ns = {"a": AMELDING_NAMESPACE}

    inntekter = root.findall(".//a:inntekt", ns)
    parsed_inc: list[tuple[str, str, str, str, str, str | None]] = []
    for inc in inntekter:
        besk = inc.findtext("a:loennsinntekt/a:beskrivelse", default="", namespaces=ns)
        fordel = inc.findtext("a:fordel", default="", namespaces=ns)
        beloep = inc.findtext("a:beloep", default="", namespaces=ns)
        aga_flag = inc.findtext("a:utloeserArbeidsgiveravgift", default="", namespaces=ns)
        trekk_flag = inc.findtext("a:inngaarIGrunnlagForTrekk", default="", namespaces=ns)
        antall = inc.findtext("a:loennsinntekt/a:antall", default=None, namespaces=ns)
        parsed_inc.append((besk, fordel, beloep, aga_flag, trekk_flag, antall))

    # Variable wage lines emitted with exact A-melding descriptions & antall.
    assert ("fastloenn", "kontantytelse", "50000.00", "true", "true", None) in parsed_inc
    assert ("timeloenn", "kontantytelse", "4000.00", "true", "true", "10.00") in parsed_inc
    assert (
        "overtidsgodtgjoerelse",
        "kontantytelse",
        "1200.00",
        "true",
        "true",
        "2.00",
    ) in parsed_inc
    assert ("provisjon", "kontantytelse", "2500.00", "true", "true", None) in parsed_inc
    assert ("bonus", "kontantytelse", "1000.00", "true", "true", None) in parsed_inc
    assert ("annet", "kontantytelse", "500.00", "true", "true", None) in parsed_inc

    # Travel allowances: tax-free AND taxable excess with exact flags, fordel, and km antall.
    assert (
        "kilometergodtgjoerelseBil",
        "utgiftsgodtgjoerelse",
        "350.00",
        "false",
        "false",
        "100.00",
    ) in parsed_inc
    assert (
        "kilometergodtgjoerelseBil",
        "utgiftsgodtgjoerelse",
        "180.00",
        "true",
        "true",
        None,
    ) in parsed_inc
    assert (
        "reiseKostMedOvernatting",
        "utgiftsgodtgjoerelse",
        "693.00",
        "false",
        "false",
        None,
    ) in parsed_inc
    assert (
        "reiseKostMedOvernatting",
        "utgiftsgodtgjoerelse",
        "319.00",
        "true",
        "true",
        None,
    ) in parsed_inc
    assert (
        "reiseKostUtenOvernatting",
        "utgiftsgodtgjoerelse",
        "200.00",
        "false",
        "false",
        None,
    ) in parsed_inc
    assert (
        "reiseKostUtenOvernatting",
        "utgiftsgodtgjoerelse",
        "197.00",
        "true",
        "true",
        None,
    ) in parsed_inc
    assert (
        "reiseNattillegg",
        "utgiftsgodtgjoerelse",
        "452.00",
        "false",
        "false",
        None,
    ) in parsed_inc

    # NAV refund AGA reduction emitted under
    # <virksomhet><arbeidsgiveravgift><fradragIGrunnlagetForSone> with negative
    # avgiftsfradragBeloep per Skatteetaten formater-v2.3 row 242 / F183B.
    nav_el = root.find(".//a:virksomhet/a:arbeidsgiveravgift/a:fradragIGrunnlagetForSone", ns)
    assert nav_el is not None
    assert nav_el.findtext("a:beregningskodeForArbeidsgiveravgift", namespaces=ns) == (
        "generelleNaeringer"
    )
    assert nav_el.findtext("a:sone", namespaces=ns) == "1"
    assert nav_el.findtext("a:avgiftsfradragBeloep", namespaces=ns) == "-10000.00"
    assert nav_el.findtext("a:prosentsatsForAvgiftsberegning", namespaces=ns) == "14.1"

    # Reconcile preview figures directly against LONN ledger accounts 5000, 2600, and 2770:
    # MUST balance to exact 0.00 kr across all three accounts!
    sessions = client.app.dependency_overrides[  # type: ignore[attr-defined]
        next(k for k in client.app.dependency_overrides if k.__name__ == "get_import_sessions")  # type: ignore[attr-defined]
    ]()
    portal = client.portal
    assert portal is not None

    async def _reconcile_against_ledger() -> amelding_reconcile.ReconciliationResult:
        async with sessions() as db:
            company_row = await db.get(Company, cid)
            assert company_row is not None
            built = await amelding_builder.build_amelding(
                db, company=company_row, year=THIS_YEAR, month=3
            )
            ledger_totals = await amelding_reconcile.ledger_payroll_totals(
                db, company=company_row, year=THIS_YEAR, month_from=3, month_to=3
            )
            return amelding_reconcile.compare_figures(
                year=THIS_YEAR,
                month_from=3,
                month_to=3,
                source="a07",
                a07_reference=None,
                reported_gross=built.total_gross,
                reported_forskuddstrekk=built.total_forskuddstrekk,
                reported_aga=built.total_aga,
                reported_aga_basis=built.total_aga_basis,
                ledger=ledger_totals,
            )

    rec = portal.call(_reconcile_against_ledger)
    assert rec.diff_gross == Decimal("0.00"), rec.discrepancies
    assert rec.diff_forskuddstrekk == Decimal("0.00"), rec.discrepancies
    assert rec.diff_aga == Decimal("0.00"), rec.discrepancies
    assert rec.is_balanced is True
    assert rec.discrepancies == ()
