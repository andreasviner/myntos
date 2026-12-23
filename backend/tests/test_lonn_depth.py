"""Tests for Wave 6 Norwegian Payroll Depth (#72): naturalytelser, utleggstrekk,
custom pay codes (lønnsarter), styrehonorar/frilanser/kår, and Ansattportal (/min-lonn/).
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pypdf import PdfReader

from myntos.core.config import get_settings
from myntos.domain.lonn import benefits
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.domain.lonn.service import benefits as lonn_benefits_service
from myntos.domain.server_errors.recorder import RECORDER
from tests.conftest import (
    PASSWORD,
    TEST_ORIGIN,
    agent_header,
    join_company,
    register,
    write,
)
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_faktura_api import make_company
from tests.test_lonn import TENOR_FNR_1, TENOR_FNR_2


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


@pytest.fixture
def portal_client(client: TestClient) -> TestClient:
    """Return the standard test client (ansattportal router is wired in router.py)."""
    return client


def _login(client: TestClient, email: str) -> None:
    resp = write(client, "POST", "/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 200, resp.text


# --- Pure unit tests: 2026 EKOM, firmabil, utleggstrekk debt capping --------------------


def test_2026_ekom_and_firmabil_statutory_calculations() -> None:
    # EKOM: 2026 cap 4 392 kr/yr = 366.00 kr/mo.
    assert benefits.compute_ekom_monthly_value() == Decimal("366.00")
    assert benefits.compute_ekom_monthly_value(Decimal("250.00")) == Decimal("250.00")
    assert benefits.compute_ekom_monthly_value(Decimal("900.00")) == Decimal("366.00")
    with pytest.raises(InvalidPayrollDataError):
        benefits.compute_ekom_monthly_value(Decimal("-1.00"))

    # Year-versioned statutory rate table: 2025/2026 brackets, 2027 two-part, 2028 provisional.
    assert benefits.benefit_rates_for_year(2025).firmabil_bracket == Decimal("362300.00")
    assert benefits.benefit_rates_for_year(2025).provisional is False
    assert benefits.benefit_rates_for_year(2026).firmabil_bracket == Decimal("370300.00")
    assert benefits.benefit_rates_for_year(2026).provisional is False
    assert benefits.benefit_rates_for_year(2027).provisional is False
    assert benefits.benefit_rates_for_year(2027).uses_two_part_firmabil is True
    assert benefits.benefit_rates_for_year(2028).provisional is True

    # Firmabil below 370 300 kr bracket (30 %): 300 000 * 0.30 = 90 000 / 12 = 7 500.00 kr/mo.
    assert benefits.compute_firmabil_annual_value(Decimal("300000.00"), year=2026) == Decimal(
        "90000.00"
    )
    assert benefits.compute_firmabil_monthly_value(Decimal("300000.00"), year=2026) == Decimal(
        "7500.00"
    )

    # Firmabil above 2026 bracket 370 300 kr (30 % up to 370 300 + 20 % above):
    # 370 300 * 0.30 = 111 090.00; (500 000 - 370 300) * 0.20 = 25 940.00 => 137 030.00 / yr.
    assert benefits.compute_firmabil_annual_value(
        Decimal("500000.00"), car_first_reg_year=2025, year=2026
    ) == Decimal("137030.00")
    assert benefits.compute_firmabil_monthly_value(
        Decimal("500000.00"), car_first_reg_year=2025, year=2026
    ) == Decimal("11419.17")

    # 2025 bracket 362 300 kr: 362 300 * 0.30 + 137 700 * 0.20 = 136 230.00 / yr = 11 352.50 / mo.
    assert benefits.compute_firmabil_annual_value(
        Decimal("500000.00"), car_first_reg_year=2024, year=2025
    ) == Decimal("136230.00")
    assert benefits.compute_firmabil_monthly_value(
        Decimal("500000.00"), car_first_reg_year=2024, year=2025
    ) == Decimal("11352.50")

    # Car older than 3 years per 1 Jan 2026 (first registered 2022 -> 2026 - 2022 = 4 > 3):
    # 75 % of 400 000 = 300 000 => 30 % = 90 000 / yr = 7 500.00 / mo.
    assert benefits.compute_firmabil_monthly_value(
        Decimal("400000.00"), car_first_reg_year=2022, year=2026
    ) == Decimal("7500.00")
    # Registered 2023 -> 2026 - 2023 = 3 (not older than 3 years -> 100 % basis).
    assert benefits.compute_firmabil_annual_value(
        Decimal("400000.00"), car_first_reg_year=2023, year=2026
    ) == Decimal("117030.00")


def test_deduction_amount_fixed_percent_and_debt_cap() -> None:
    # Fixed monthly amount capped at remaining debt balance.
    assert benefits.compute_deduction_amount(
        gross_salary=Decimal("50000.00"),
        monthly_amount=Decimal("5000.00"),
        percent_of_gross=None,
        total_debt_amount=Decimal("12000.00"),
        deducted_so_far=Decimal("9500.00"),
    ) == Decimal("2500.00")

    # Already fully settled -> 0.00.
    assert benefits.compute_deduction_amount(
        gross_salary=Decimal("50000.00"),
        monthly_amount=Decimal("5000.00"),
        percent_of_gross=None,
        total_debt_amount=Decimal("12000.00"),
        deducted_so_far=Decimal("12000.00"),
    ) == Decimal("0.00")

    # Percent of gross without debt cap (e.g. union fee 1.5 % of 50 000 = 750.00).
    assert benefits.compute_deduction_amount(
        gross_salary=Decimal("50000.00"),
        monthly_amount=None,
        percent_of_gross=Decimal("1.50"),
        total_debt_amount=None,
        deducted_so_far=Decimal("0.00"),
    ) == Decimal("750.00")


# --- Full HTTP API integration tests: benefits, deductions, pay codes, GL & reversal ----


def test_benefits_garnishments_custom_pay_codes_gl_and_reversal(
    client: TestClient, payroll_pii_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    del payroll_pii_key
    year = 2026
    monkeypatch.setattr(lonn_benefits_service, "oslo_today", lambda: date(year, 3, 15))
    session = register(client, "admin@dybdelonn.no", full_name="Lønn Admin")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(
        client, org_id, orgnr="910000101", name="Dybdelønn AS", first_financial_year=year
    )
    cid = int(company["id"])

    # Configure payroll settings (zone 1 = 14.1 %, 12 % feriepenger, 2 % OTP).
    r = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={
            "underenhet_orgnr": "910000128",
            "aga_zone": "1",
            "default_feriepenger_rate": "0.1200",
            "otp_rate": "0.0200",
            "default_payday_day": 25,
        },
    )
    assert r.status_code == 200, r.text

    # Create employee with prosentkort 30 % so tax math is exact and easy to assert.
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={
            "full_name": "Per Ansatt",
            "fnr": TENOR_FNR_1,
            "employee_number": "201",
            "email": "per@dybdelonn.no",
        },
    ).json()
    emp_id = int(emp["id"])

    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
            json={"skattekort_type": "prosentkort", "year": year, "prosent": "30.00"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
            json={"start_date": f"{year}-01-01", "monthly_salary": "50000.00"},
        ).status_code
        == 201
    )

    # 1. Naturalytelser: EKOM (auto 366 kr/mo) + Firmabil (500 000 kr -> 11 419.17 kr/mo in 2026).
    ekom_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/naturalytelser",
        json={
            "employee_id": emp_id,
            "benefit_kind": "ekom",
            "description": "Fri mobil og bredbånd",
            "start_date": f"{year}-01-01",
        },
    )
    assert ekom_resp.status_code == 201, ekom_resp.text
    assert Decimal(ekom_resp.json()["monthly_taxable_value"]) == Decimal("366.00")

    car_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/naturalytelser",
        json={
            "employee_id": emp_id,
            "benefit_kind": "firmabil",
            "description": "Firmabil elbil",
            "car_list_price": "500000.00",
            "car_first_reg_year": year,
            "car_fuel_type": "elbil",
            "start_date": f"{year}-01-01",
        },
    )
    assert car_resp.status_code == 201, car_resp.text
    car_id = int(car_resp.json()["id"])
    assert Decimal(car_resp.json()["monthly_taxable_value"]) == Decimal("11419.17")

    # Update car list price with recalculate_value=True.
    car_upd = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/naturalytelser/{car_id}",
        json={"car_list_price": "300000.00", "recalculate_value": True, "year": year},
    )
    assert car_upd.status_code == 200, car_upd.text
    assert Decimal(car_upd.json()["monthly_taxable_value"]) == Decimal("7500.00")

    # 2. Employee deductions: utleggstrekk (3 000/mo, total debt 2 000 -> capped at 2 000!)
    #    + fagforening (500/mo, no cap).
    garn_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/trekk",
        json={
            "employee_id": emp_id,
            "deduction_kind": "utleggstrekk",
            "creditor_name": "Namsfogden i Oslo",
            "creditor_account": "15062033158",
            "kid": "123456789",
            "monthly_amount": "3000.00",
            "total_debt_amount": "2000.00",
            "start_date": f"{year}-01-01",
        },
    )
    assert garn_resp.status_code == 201, garn_resp.text
    garn_id = int(garn_resp.json()["id"])
    assert Decimal(garn_resp.json()["remaining_debt"]) == Decimal("2000.00")

    union_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/trekk",
        json={
            "employee_id": emp_id,
            "deduction_kind": "fagforening",
            "creditor_name": "Tekna",
            "monthly_amount": "500.00",
            "start_date": f"{year}-01-01",
        },
    )
    assert union_resp.status_code == 201, union_resp.text

    # Rule 5: agent key CANNOT set creditor_account on EmployeeDeduction (403 not_for_agent_keys).
    key_hdr = agent_header(client, cid, scopes=("read", "write"))
    key_ded = client.post(
        f"/api/v1/companies/{cid}/lonn/trekk",
        json={
            "employee_id": emp_id,
            "deduction_kind": "bidragstrekk",
            "creditor_name": "NAV Innkreving",
            "creditor_account": "15062033158",
            "monthly_amount": "1000.00",
            "start_date": f"{year}-01-01",
        },
        headers=key_hdr,
    )
    assert key_ded.status_code == 403
    assert key_ded.json()["code"] == "not_for_agent_keys"

    # 3. Custom pay codes (lønnsarter): Styrehonorar (5330) + Kår (5300, non-AGA).
    styre_pc = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/lonnsarter",
        json={
            "code": "STYRE",
            "name": "Styrehonorar",
            "category": "styrehonorar",
            "gl_account": "5330",
        },
    )
    assert styre_pc.status_code == 201, styre_pc.text
    styre_pc_id = int(styre_pc.json()["id"])
    assert styre_pc.json()["aga_liable"] is True
    assert styre_pc.json()["feriepenger_eligible"] is False

    # Duplicate pay code -> 409 duplicate_pay_code.
    dup_pc = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/lonnsarter",
        json={
            "code": "styre",
            "name": "Duplikat",
            "category": "styrehonorar",
            "gl_account": "5330",
        },
    )
    assert dup_pc.status_code == 409
    assert dup_pc.json()["code"] == "duplicate_pay_code"

    kaar_pc = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/lonnsarter",
        json={
            "code": "KAAR",
            "name": "Kår / føderåd",
            "category": "kaar",
            "gl_account": "5300",
        },
    )
    assert kaar_pc.status_code == 201, kaar_pc.text
    kaar_pc_id = int(kaar_pc.json()["id"])
    assert kaar_pc.json()["aga_liable"] is False
    assert kaar_pc.json()["feriepenger_eligible"] is False

    # 4. Preview & create payroll run combining base 50k + styrehonorar 10k + kår 5k +
    #    benefits (366 + 7 500 = 7 866) + deductions (utleggstrekk capped 2 000 + fagforening 500).
    run_payload = {
        "year": year,
        "month": 3,
        "payday": f"{year}-03-25",
        "variable_lines": [
            {"employee_id": emp_id, "pay_code_id": styre_pc_id, "amount": "10000.00"},
            {"employee_id": emp_id, "pay_code_id": kaar_pc_id, "amount": "5000.00"},
        ],
    }
    prev_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json=run_payload,
    )
    assert prev_resp.status_code == 200, prev_resp.text
    prev = prev_resp.json()
    ln = prev["lines"][0]

    # Gross cash = 50 000 + 10 000 + 5 000 = 65 000.
    assert Decimal(ln["gross_salary"]) == Decimal("65000.00")
    # Non-cash taxable benefits = 366 + 7 500 = 7 866.
    assert Decimal(ln["taxable_benefits"]) == Decimal("7866.00")
    # Tax basis = 65 000 + 7 866 = 72 866 -> 30 % = 21 860 (rounded to whole krone).
    assert Decimal(ln["forskuddstrekk"]) == Decimal("21860.00")
    # Garnishments = min(3000, 2000) + 500 = 2 500.
    assert Decimal(ln["garnishment_deduction"]) == Decimal("2500.00")
    # Net cash payout = 65 000 - 21 860 - 2 500 = 40 640 (benefits do NOT increase net cash!).
    assert Decimal(ln["net_pay"]) == Decimal("40640.00")
    # Feriepenger basis = 50 000 ONLY (styrehonorar, kår, and benefits excluded!).
    assert Decimal(ln["feriepenger_basis"]) == Decimal("50000.00")
    # OTP basis = 50 000 ONLY (styrehonorar, kår, and benefits excluded!) -> 2 % = 1 000.
    assert Decimal(ln["otp_basis"]) == Decimal("50000.00")
    assert Decimal(ln["otp_amount"]) == Decimal("1000.00")
    # AGA basis = 50 000 + 10 000 (styre) + 1 000 (OTP) + 7 866 (benefits) = 68 866 (no kår).
    assert Decimal(ln["aga_basis"]) == Decimal("68866.00")

    # Verify voucher lines are balanced and include 5200, 5210, 5290, 5300, 5330, 2620, 2690!
    vlines = prev["voucher_lines"]
    tot_dr = sum(Decimal(v["debit"]) for v in vlines)
    tot_cr = sum(Decimal(v["credit"]) for v in vlines)
    assert tot_dr == tot_cr
    accts_dr = {v["account_number"]: Decimal(v["debit"]) for v in vlines if Decimal(v["debit"]) > 0}
    accts_cr = {
        v["account_number"]: Decimal(v["credit"]) for v in vlines if Decimal(v["credit"]) > 0
    }
    assert accts_dr["5000"] == Decimal("50000.00")
    assert accts_dr["5330"] == Decimal("10000.00")
    assert accts_dr["5300"] == Decimal("5000.00")
    assert accts_dr["5200"] == Decimal("7500.00")
    assert accts_dr["5210"] == Decimal("366.00")
    assert accts_cr["5290"] == Decimal("7866.00")
    assert accts_cr["2620"] == Decimal("2000.00")
    assert accts_cr["2690"] == Decimal("500.00")
    assert "1950" not in accts_dr and "1950" not in accts_cr

    # 5. Create draft & post; verify deducted_so_far updated & debt auto-closed.
    draft = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer", json=run_payload
    ).json()
    run_id = int(draft["id"])
    line_id = int(draft["lines"][0]["id"])

    posted = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert posted.status_code == 200, posted.text

    deds_after = client.get(f"/api/v1/companies/{cid}/lonn/trekk").json()
    garn_after = next(d for d in deds_after if d["id"] == garn_id)
    assert Decimal(garn_after["deducted_so_far"]) == Decimal("2000.00")
    assert Decimal(garn_after["remaining_debt"]) == Decimal("0.00")
    assert garn_after["active"] is False

    # Verify payslip PDF mentions naturalytelse, utleggstrekk, and NEVER prints fnr!
    pdf_resp = client.get(
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/lonnsslipp/{line_id}/pdf"
    )
    assert pdf_resp.status_code == 200
    reader = PdfReader(io.BytesIO(pdf_resp.content))
    pdf_text = "\n".join(p.extract_text() or "" for p in reader.pages)
    assert TENOR_FNR_1 not in pdf_text
    assert "Naturalytelse" in pdf_text
    assert "Utleggstrekk" in pdf_text
    assert "Styrehonorar" in pdf_text

    # Verify A-melding preview picks up naturalytelser & styrehonorar cleanly.
    am_prev = client.get(f"/api/v1/companies/{cid}/amelding/forhandsvis?year={year}&month=3")
    assert am_prev.status_code == 200, am_prev.text
    inntekter = am_prev.json()["inntektsmottakere"][0]["inntekter"]
    besk_set = {(i["beskrivelse"], i["fordel"]) for i in inntekter}
    assert ("elektroniskKommunikasjon", "naturalytelse") in besk_set
    assert ("bil", "naturalytelse") in besk_set
    assert ("styrehonorarOgGodtgjoerelseIVerv", "kontantytelse") in besk_set

    # 6. Reverse payroll run: deducted_so_far must revert to 0 and garnishment re-activates!
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/reverser",
        json={"reason": "Test reversering av lønnskjøring med utleggstrekk"},
    )
    assert rev.status_code == 200, rev.text
    deds_rev = client.get(f"/api/v1/companies/{cid}/lonn/trekk").json()
    garn_rev = next(d for d in deds_rev if d["id"] == garn_id)
    assert Decimal(garn_rev["deducted_so_far"]) == Decimal("0.00")
    assert Decimal(garn_rev["remaining_debt"]) == Decimal("2000.00")
    assert garn_rev["active"] is True


def test_ansattportal_self_service_and_cross_company_isolation(
    portal_client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    owner_email = "eier@portal.no"
    viewer_email = "ansatt@portal.no"
    other_owner_email = "nabo@annen.no"

    owner_session = register(portal_client, owner_email, full_name="Sjef Eier")
    org_id = owner_session["memberships"][0]["organization_id"]
    company = create_company(portal_client, org_id, orgnr="910000209", name="Portal AS")
    cid = int(company["id"])

    # Create two employees: Employee A (will be linked to viewer) and Employee B (unlinked).
    emp_a = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Kari Ansatt", "fnr": TENOR_FNR_1, "email": viewer_email},
    ).json()
    emp_a_id = int(emp_a["id"])
    emp_b = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Hemmelig Kollega", "fnr": TENOR_FNR_2},
    ).json()
    emp_b_id = int(emp_b["id"])

    for eid, sal in ((emp_a_id, "48000.00"), (emp_b_id, "95000.00")):
        assert (
            write(
                portal_client,
                "PUT",
                f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/skattekort",
                json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "30.00"},
            ).status_code
            == 200
        )
        assert (
            write(
                portal_client,
                "POST",
                f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/arbeidsforhold",
                json={"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": sal},
            ).status_code
            == 201
        )

    # Add EKOM benefit on Employee A.
    ben_resp = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/naturalytelser",
        json={
            "employee_id": emp_a_id,
            "benefit_kind": "ekom",
            "description": "Mobilabonnement",
            "start_date": f"{THIS_YEAR}-01-01",
        },
    )
    assert ben_resp.status_code == 201
    ben_id = int(ben_resp.json()["id"])

    # Post January run and create an unposted February draft run.
    jan_draft = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 1, "payday": f"{THIS_YEAR}-01-25"},
    ).json()
    jan_run_id = int(jan_draft["id"])
    assert (
        write(
            portal_client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{jan_run_id}/bokfor"
        ).status_code
        == 200
    )

    feb_draft = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 2, "payday": f"{THIS_YEAR}-02-25"},
    ).json()
    feb_run_id = int(feb_draft["id"])

    # Invite viewer user to company (lowest non-admin role) and capture their user_id.
    join_company(
        portal_client,
        cid,
        email=viewer_email,
        role="viewer",
        full_name="Kari Ansatt",
    )
    me = portal_client.get("/api/v1/auth/me").json()
    viewer_user_id = int(me["user"]["id"])

    # Before linking: viewer gets 404 on /min-lonn/profil.
    assert portal_client.get(f"/api/v1/companies/{cid}/min-lonn/profil").status_code == 404

    # Sign back in as owner and link viewer_user_id to Employee A.
    write(portal_client, "POST", "/api/v1/auth/logout")
    _login(portal_client, owner_email)

    link_ok = write(
        portal_client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_a_id}/bruker",
        json={"user_id": viewer_user_id},
    )
    assert link_ok.status_code == 200, link_ok.text
    assert link_ok.json()["user_id"] == viewer_user_id

    # Linking same user to Employee B fails with 409.
    link_dup = write(
        portal_client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_b_id}/bruker",
        json={"user_id": viewer_user_id},
    )
    assert link_dup.status_code == 409

    # Sign in as viewer and test every /min-lonn/ endpoint!
    write(portal_client, "POST", "/api/v1/auth/logout")
    _login(portal_client, viewer_email)

    prof_resp = portal_client.get(f"/api/v1/companies/{cid}/min-lonn/profil")
    assert prof_resp.status_code == 200, prof_resp.text
    prof = prof_resp.json()
    assert prof["employee_id"] == emp_a_id
    assert prof["full_name"] == "Kari Ansatt"
    assert TENOR_FNR_1 not in prof_resp.text
    assert len(prof["benefits"]) == 1
    assert Decimal(prof["benefits"][0]["monthly_taxable_value"]) == Decimal("366.00")

    slips_resp = portal_client.get(f"/api/v1/companies/{cid}/min-lonn/lonnsslipper")
    assert slips_resp.status_code == 200, slips_resp.text
    slips_body = slips_resp.json()
    assert slips_body["available_years"] == [THIS_YEAR]
    # Only posted January run is visible (NOT February draft, NOT Employee B's 95k salary!).
    assert len(slips_body["payslips"]) == 1
    assert slips_body["payslips"][0]["run_id"] == jan_run_id
    assert Decimal(slips_body["payslips"][0]["gross_salary"]) == Decimal("48000.00")
    assert "Hemmelig Kollega" not in slips_resp.text

    # Download own payslip PDF for posted run.
    own_pdf = portal_client.get(f"/api/v1/companies/{cid}/min-lonn/lonnsslipper/{jan_run_id}/pdf")
    assert own_pdf.status_code == 200
    assert own_pdf.headers["content-type"] == "application/pdf"
    own_text = "\n".join(
        p.extract_text() or "" for p in PdfReader(io.BytesIO(own_pdf.content)).pages
    )
    assert "Kari Ansatt" in own_text
    assert "Hemmelig Kollega" not in own_text
    assert TENOR_FNR_1 not in own_text

    # Draft run payslip PDF returns 404.
    assert (
        portal_client.get(
            f"/api/v1/companies/{cid}/min-lonn/lonnsslipper/{feb_run_id}/pdf"
        ).status_code
        == 404
    )

    # Download own annual Sammenstillingsoppgave PDF.
    sam_pdf = portal_client.get(f"/api/v1/companies/{cid}/min-lonn/sammenstilling/{THIS_YEAR}/pdf")
    assert sam_pdf.status_code == 200
    assert sam_pdf.headers["content-type"] == "application/pdf"
    sam_text = "\n".join(
        p.extract_text() or "" for p in PdfReader(io.BytesIO(sam_pdf.content)).pages
    )
    assert "SAMMENSTILLINGSOPPGAVE" in sam_text
    assert "Kari Ansatt" in sam_text
    assert TENOR_FNR_1 not in sam_text

    # Cross-company isolation: another company's owner gets 404 on Company A's resources.
    write(portal_client, "POST", "/api/v1/auth/logout")
    other_session = register(portal_client, other_owner_email, full_name="Nabo Eier")
    other_org = other_session["memberships"][0]["organization_id"]
    other_comp = create_company(portal_client, other_org, orgnr="910000306", name="Nabo AS")
    other_cid = int(other_comp["id"])

    # Cannot link Company A's user or touch Company A's benefits from Company B.
    assert (
        write(
            portal_client,
            "PATCH",
            f"/api/v1/companies/{other_cid}/lonn/naturalytelser/{ben_id}",
            json={"description": "Hacket"},
        ).status_code
        == 404
    )
    assert portal_client.get(f"/api/v1/companies/{cid}/min-lonn/profil").status_code == 404


def test_firmabil_drops_to_75_percent_across_payroll_years_and_preserves_overrides(
    client: TestClient, payroll_pii_key: str
) -> None:
    """Verify FSFIN § 5-13-5: 2023 car drops to 75 % in 2027, and 2028 payroll refuses."""
    del payroll_pii_key
    session = register(client, "firmabil-age@example.no", full_name="Firmabil Eier")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000403", name="Bilpark AS")
    cid = int(company["id"])

    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={
                "underenhet_orgnr": "910000411",
                "aga_zone": "1",
                "default_feriepenger_rate": "0.1200",
                "otp_rate": "0.0200",
                "default_payday_day": 25,
            },
        ).status_code
        == 200
    )

    emp1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Standard Bil", "fnr": TENOR_FNR_1, "employee_number": "301"},
    ).json()
    emp1_id = int(emp1["id"])
    emp2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Overstyrt Bil", "fnr": TENOR_FNR_2, "employee_number": "302"},
    ).json()
    emp2_id = int(emp2["id"])

    for eid in (emp1_id, emp2_id):
        assert (
            write(
                client,
                "PUT",
                f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/skattekort",
                json={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
            ).status_code
            == 200
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/arbeidsforhold",
                json={"start_date": "2026-01-01", "monthly_salary": "50000.00"},
            ).status_code
            == 201
        )

    # Employee 1: standard-rule electric car registered in 2023, assigned in 2026 (500 000 kr).
    car_std = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/naturalytelser",
        json={
            "employee_id": emp1_id,
            "benefit_kind": "firmabil",
            "description": "Firmabil 2023",
            "car_list_price": "500000.00",
            "car_first_reg_year": 2023,
            "car_fuel_type": "elbil",
            "start_date": "2026-01-01",
        },
    )
    assert car_std.status_code == 201, car_std.text
    car_std_id = int(car_std.json()["id"])
    expected_display_val = Decimal("11419.17") if date.today().year <= 2026 else Decimal("7600.00")
    assert Decimal(car_std.json()["monthly_taxable_value"]) == expected_display_val

    # Employee 2: explicit manual override (e.g. > 40 000 km yrkeskjøring -> 75 % on a 2025 car).
    car_ov = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/naturalytelser",
        json={
            "employee_id": emp2_id,
            "benefit_kind": "firmabil",
            "description": "Yrkesbil >40 000 km",
            "car_list_price": "400000.00",
            "car_first_reg_year": 2025,
            "monthly_taxable_value": "7500.00",
            "start_date": "2026-01-01",
        },
    )
    assert car_ov.status_code == 201, car_ov.text
    assert Decimal(car_ov.json()["monthly_taxable_value"]) == Decimal("7500.00")

    def _preview_lines(yr: int) -> tuple[dict[int, dict[str, object]], list[str]]:
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
            json={"year": yr, "month": 1, "payday": f"{yr}-01-25"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        return {int(ln["employee_id"]): ln for ln in body["lines"]}, list(body["warnings"])

    # 2026: car is 3 years old (2026 - 2023 = 3 -> still 100 % basis: 11 419.17 kr);
    # manual override preserved (7 500 kr).
    lines_2026, warn_2026 = _preview_lines(2026)
    assert Decimal(str(lines_2026[emp1_id]["taxable_benefits"])) == Decimal("11419.17")
    assert Decimal(str(lines_2026[emp2_id]["taxable_benefits"])) == Decimal("7500.00")
    assert not any("naturalytelser" in w for w in warn_2026)

    # 2027: car is older than 3 years on 1 Jan 2027 (2027 - 2023 = 4 > 3) -> enacted 2027 two-part
    # model applies 75 % ONLY to the 20 % list-price component, NOT to the fixed surcharge:
    # (500 000 * 0.75 * 0.20 + 16 200) / 12 = (75 000 + 16 200) / 12 = 91 200 / 12 = 7 600.00 kr.
    # 2027 rates are confirmed (no provisional-rates warning).
    lines_2027, warn_2027 = _preview_lines(2027)
    assert Decimal(str(lines_2027[emp1_id]["taxable_benefits"])) == Decimal("7600.00")
    assert Decimal(str(lines_2027[emp1_id]["aga_amount"])) < Decimal(
        str(lines_2026[emp1_id]["aga_amount"])
    )
    assert Decimal(str(lines_2027[emp1_id]["forskuddstrekk"])) < Decimal(
        str(lines_2026[emp1_id]["forskuddstrekk"])
    )
    assert Decimal(str(lines_2027[emp2_id]["taxable_benefits"])) == Decimal("7500.00")
    assert not any("foreløpige" in w for w in warn_2027)

    # 2028 payroll preview refuses explicitly because 2028 AGA/tax rates are not published yet.
    res_2028 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2028, "month": 1, "payday": "2028-01-25"},
    )
    assert res_2028.status_code == 422, res_2028.text

    # PATCH with recalculate_value=True and year=2027 computes against enacted 2027 two-part model.
    recalc = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/naturalytelser/{car_std_id}",
        json={"recalculate_value": True, "year": 2027},
    )
    assert recalc.status_code == 200, recalc.text
    assert Decimal(recalc.json()["monthly_taxable_value"]) == Decimal("7600.00")


def test_benefits_deductions_and_pay_codes_return_domain_422_without_error_log(
    client: TestClient, payroll_pii_key: str
) -> None:
    """User-typed mistakes on /lonn/ benefit/deduction/pay-code forms return localized 422s.

    Regression test for myntos#54: submitting ``POST /lonn/naturalytelser`` with an
    empty ``description`` (or Norwegian decimals / blank dates / invalid years) from
    the ``novalidate`` form must raise ``InvalidPayrollDataError`` (422 WARNING,
    localized in ``nb`` and ``en``) instead of ``RequestValidationError`` (ERROR on
    ``/drift/``). Missing required JSON keys still log ``RequestValidationError``.
    """
    session = register(client, email="lonn-ben-val@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000047", name="Naturalytelse Test AS")
    cid = int(company["id"])

    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Kari Naturalytelse", "fnr": TENOR_FNR_1},
    ).json()
    emp_id = int(emp["id"])

    benefits_url = f"/api/v1/companies/{cid}/lonn/naturalytelser"
    deductions_url = f"/api/v1/companies/{cid}/lonn/trekk"
    paycodes_url = f"/api/v1/companies/{cid}/lonn/lonnsarter"
    RECORDER.take()

    # 1. Naturalytelser: blank description, blank start_date, bad decimals/years -> domain 422.
    for bad_payload, expected_nb in (
        (
            {
                "employee_id": emp_id,
                "benefit_kind": "ekom",
                "description": "",
                "start_date": f"{THIS_YEAR}-01-01",
            },
            "beskrivelse",
        ),
        (
            {
                "employee_id": emp_id,
                "benefit_kind": "ekom",
                "description": "   ",
                "start_date": f"{THIS_YEAR}-01-01",
            },
            "beskrivelse",
        ),
        (
            {
                "employee_id": emp_id,
                "benefit_kind": "ekom",
                "description": "Mobil",
                "start_date": "",
            },
            "startdato",
        ),
        (
            {
                "employee_id": emp_id,
                "benefit_kind": "ekom",
                "description": "Mobil",
                "monthly_taxable_value": "366 kr",
                "start_date": f"{THIS_YEAR}-01-01",
            },
            "skattepliktig verdi",
        ),
        (
            {
                "employee_id": emp_id,
                "benefit_kind": "firmabil",
                "description": "Firmabil",
                "car_list_price": "550 000 kr",
                "start_date": f"{THIS_YEAR}-01-01",
            },
            "listepris",
        ),
        (
            {
                "employee_id": emp_id,
                "benefit_kind": "firmabil",
                "description": "Firmabil",
                "car_list_price": "550000",
                "car_first_reg_year": "1920",
                "start_date": f"{THIS_YEAR}-01-01",
            },
            "førstegangsregistreringsår",
        ),
        (
            {
                "employee_id": emp_id,
                "benefit_kind": "firmabil",
                "description": "Firmabil",
                "car_list_price": "550000",
                "car_first_reg_year": "ikke-år",
                "start_date": f"{THIS_YEAR}-01-01",
            },
            "førstegangsregistreringsår",
        ),
    ):
        resp = write(client, "POST", benefits_url, json=bad_payload)
        assert resp.status_code == 422, resp.text
        assert resp.json()["code"] == "invalid_payroll_data"
        assert expected_nb in resp.json()["detail"].lower()

    # English clients get localized English detail without triggering I18nLeakError.
    en_benefit = client.post(
        benefits_url,
        json={
            "employee_id": emp_id,
            "benefit_kind": "ekom",
            "description": "",
            "start_date": f"{THIS_YEAR}-01-01",
        },
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert en_benefit.status_code == 422, en_benefit.text
    assert en_benefit.json()["code"] == "invalid_payroll_data"
    assert en_benefit.json()["detail"] == "The benefit in kind must have a description."

    # Norwegian formatted decimals are accepted cleanly on POST and PATCH.
    created_benefit = write(
        client,
        "POST",
        benefits_url,
        json={
            "employee_id": emp_id,
            "benefit_kind": "firmabil",
            "description": "Firmabil elbil",
            "car_list_price": "500 000,00",
            "car_first_reg_year": str(THIS_YEAR),
            "car_fuel_type": "elbil",
            "start_date": f"{THIS_YEAR}-01-01",
        },
    )
    assert created_benefit.status_code == 201, created_benefit.text
    benefit_id = int(created_benefit.json()["id"])
    assert Decimal(created_benefit.json()["car_list_price"]) == Decimal("500000.00")

    bad_benefit_patch = write(
        client,
        "PATCH",
        f"{benefits_url}/{benefit_id}",
        json={"description": ""},
    )
    assert bad_benefit_patch.status_code == 422
    assert bad_benefit_patch.json()["code"] == "invalid_payroll_data"

    ok_benefit_patch = write(
        client,
        "PATCH",
        f"{benefits_url}/{benefit_id}",
        json={"car_list_price": "300.000,00", "recalculate_value": True},
    )
    assert ok_benefit_patch.status_code == 200, ok_benefit_patch.text
    assert Decimal(ok_benefit_patch.json()["car_list_price"]) == Decimal("300000.00")

    # 2. Deductions: blank creditor_name / bad amounts -> localized domain 422.
    bad_ded = write(
        client,
        "POST",
        deductions_url,
        json={
            "employee_id": emp_id,
            "deduction_kind": "utleggstrekk",
            "creditor_name": "",
            "monthly_amount": "1500",
            "start_date": f"{THIS_YEAR}-01-01",
        },
    )
    assert bad_ded.status_code == 422, bad_ded.text
    assert bad_ded.json()["code"] == "invalid_payroll_data"

    en_ded = client.post(
        deductions_url,
        json={
            "employee_id": emp_id,
            "deduction_kind": "utleggstrekk",
            "creditor_name": "",
            "monthly_amount": "1500",
            "start_date": f"{THIS_YEAR}-01-01",
        },
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert en_ded.status_code == 422
    assert en_ded.json()["detail"] == "Creditor / recipient of the deduction must be specified."

    ok_ded = write(
        client,
        "POST",
        deductions_url,
        json={
            "employee_id": emp_id,
            "deduction_kind": "fagforening",
            "creditor_name": "Tekna",
            "monthly_amount": "1 250,50",
            "start_date": f"{THIS_YEAR}-01-01",
        },
    )
    assert ok_ded.status_code == 201, ok_ded.text
    assert Decimal(ok_ded.json()["monthly_amount"]) == Decimal("1250.50")

    # 3. Custom pay codes: empty code/name or short gl_account -> localized domain 422.
    for bad_pc in (
        {"code": "", "name": "Styre", "category": "styrehonorar", "gl_account": "5330"},
        {"code": "STYRE", "name": "", "category": "styrehonorar", "gl_account": "5330"},
        {"code": "STYRE", "name": "Styre", "category": "styrehonorar", "gl_account": "53"},
    ):
        resp = write(client, "POST", paycodes_url, json=bad_pc)
        assert resp.status_code == 422, resp.text
        assert resp.json()["code"] == "invalid_payroll_data"

    en_pc = client.post(
        paycodes_url,
        json={"code": "STYRE", "name": "", "category": "styrehonorar", "gl_account": "5330"},
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert en_pc.status_code == 422
    assert en_pc.json()["detail"] == "The pay code must have a name."

    # None of these user form inputs should pollute /drift/.
    assert RECORDER.take() == []

    # True contract mismatches (missing JSON keys) still hit RequestValidationError -> /drift/.
    broken_contract = write(client, "POST", benefits_url, json={})
    assert broken_contract.status_code == 422
    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert recorded[0].exception == "fastapi.exceptions.RequestValidationError"
