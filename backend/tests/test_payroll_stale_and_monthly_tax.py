"""Regression tests for stale payroll draft guards and cumulative monthly tabelltrekk.

Covers:
1. Stale payroll draft refusal on posting when frikort usage, employee tax cards,
   cumulative monthly tabelltrekk, zone 1a AGA allowance, or the 12G OTP cap
   changed after draft creation.
2. Cumulative monthly tabelltrekk (skattebetalingsforskriften § 5-10-2 / § 5-10-3)
   when multiple regular payroll runs are posted in the same calendar month,
   preserving exact handling for extra_taxable, voluntary extra tax, halv_skatt,
   prosentkort, and frikort.
3. End-to-end saving and posting of styrehonorar, frilanser, and kaar variable lines.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from myntos.domain.lonn import skattetrekk
from myntos.domain.lonn.service._posting_freshness import STALE_PAYROLL_DRAFT_ERROR
from myntos.domain.lonn.skattetrekk import SkattekortType, TaxCardInput
from tests.conftest import register, write
from tests.test_amelding import TENOR_FNR_1, TENOR_FNR_2


@pytest.fixture(autouse=True)
def _pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000012",
    first_year: int = 2026,
    aga_zone: str = "1",
    otp_rate: str = "0.0200",
) -> int:
    session = register(client, email)
    org_id = session["memberships"][0]["organization_id"]
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "Tabell og Utkast AS",
            "first_financial_year": first_year,
            "vat_registered": True,
        },
    )
    assert resp.status_code == 201, resp.text
    cid = int(resp.json()["id"])
    settings_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={
            "underenhet_orgnr": "910000047",
            "aga_zone": aga_zone,
            "aga_beregningsregel": "generelleNaeringer",
            "default_feriepenger_rate": "0.1200",
            "otp_rate": otp_rate,
            "default_payday_day": 25,
        },
    )
    assert settings_resp.status_code == 200, settings_resp.text
    return cid


def _add_employee(
    client: TestClient,
    cid: int,
    *,
    full_name: str,
    fnr: str,
    employee_number: str = "1",
    start_date: str = "2026-01-01",
    monthly_salary: str = "50000.00",
    card: dict[str, Any] | None = None,
) -> int:
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": full_name, "fnr": fnr, "employee_number": employee_number},
    )
    assert emp.status_code == 201, emp.text
    eid = int(emp.json()["id"])
    if card is not None:
        tc = write(
            client, "PUT", f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/skattekort", json=card
        )
        assert tc.status_code == 200, tc.text
    af = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/arbeidsforhold",
        json={
            "start_date": start_date,
            "monthly_salary": monthly_salary,
            "salary_type": "fastloenn",
            "occupation_code": "1120105",
        },
    )
    assert af.status_code == 201, af.text
    return eid


# ---------------------------------------------------------------------------
# Fix First #6: Stale payroll drafts refused on posting
# ---------------------------------------------------------------------------


def test_frikort_two_drafts_created_before_posting_refuses_stale_second_draft(
    client: TestClient,
) -> None:
    """Frikort 60 000 kr + two 50 000 kr drafts before posting -> 2nd must refresh to 20 000 kr."""
    cid = _setup_company(client, email="frikort-stale@example.no", first_year=2026)
    _add_employee(
        client,
        cid,
        full_name="Sara Frikort",
        fnr=TENOR_FNR_1,
        monthly_salary="50000.00",
        card={"skattekort_type": "frikort", "year": 2026, "frikort_belop": "60000.00"},
    )

    # Both drafts are created BEFORE either is posted, so both snapshot 0 kr tax.
    jan = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": 2026, "month": 1, "payday": "2026-01-25"},
    )
    assert jan.status_code == 201, jan.text
    assert jan.json()["total_forskuddstrekk"] == "0.00"
    jan_id = int(jan.json()["id"])

    feb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": 2026, "month": 2, "payday": "2026-02-25"},
    )
    assert feb.status_code == 201, feb.text
    assert feb.json()["total_forskuddstrekk"] == "0.00"
    feb_id = int(feb.json()["id"])

    # Posting January succeeds with 0 kr tax (50 000 <= 60 000).
    post_jan = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{jan_id}/bokfor")
    assert post_jan.status_code == 200, post_jan.text
    assert post_jan.json()["total_forskuddstrekk"] == "0.00"

    # Posting stale February draft MUST be refused (409) instead of posting with 0 kr tax!
    post_feb_stale = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{feb_id}/bokfor"
    )
    assert post_feb_stale.status_code == 409, post_feb_stale.text
    assert post_feb_stale.json()["code"] == "payroll_run_conflict"
    assert post_feb_stale.json()["detail"] == STALE_PAYROLL_DRAFT_ERROR

    # Confirm February stayed an unposted draft.
    feb_check = client.get(f"/api/v1/companies/{cid}/lonn/kjoringer/{feb_id}")
    assert feb_check.status_code == 200
    assert feb_check.json()["status"] == "utkast"

    # Refresh February draft -> remaining frikort is 10 000 kr, excess 40 000 kr * 50 % = 20 000 kr.
    refreshed = write(client, "PATCH", f"/api/v1/companies/{cid}/lonn/kjoringer/{feb_id}", json={})
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["total_forskuddstrekk"] == "20000.00"
    assert refreshed.json()["total_net"] == "30000.00"

    # Posting the refreshed draft succeeds with 20 000 kr withheld (20 000 kr total across both).
    post_feb = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{feb_id}/bokfor")
    assert post_feb.status_code == 200, post_feb.text
    assert post_feb.json()["total_forskuddstrekk"] == "20000.00"
    total_tax = Decimal(post_jan.json()["total_forskuddstrekk"]) + Decimal(
        post_feb.json()["total_forskuddstrekk"]
    )
    assert total_tax == Decimal("20000.00")


def test_tax_card_updated_after_draft_creation_refuses_stale_draft_until_refreshed(
    client: TestClient,
) -> None:
    """Updating an employee's tax card after creating a draft blocks posting until refreshed."""
    cid = _setup_company(client, email="card-stale@example.no", first_year=2026)
    eid = _add_employee(
        client,
        cid,
        full_name="Henrik Skattekort",
        fnr=TENOR_FNR_1,
        monthly_salary="50000.00",
        # 2026 frikort cannot carry over into January 2027 -> 50 % fallback (25 000 kr).
        card={"skattekort_type": "frikort", "year": 2026, "frikort_belop": "70000.00"},
    )

    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": 2027, "month": 1, "payday": "2027-01-25"},
    )
    assert draft.status_code == 201, draft.text
    assert draft.json()["total_forskuddstrekk"] == "25000.00"
    run_id = int(draft.json()["id"])

    # Now the 2027 tax card arrives (prosentkort 30 % -> 15 000 kr).
    tc_2027 = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/skattekort",
        json={"skattekort_type": "prosentkort", "year": 2027, "prosent": "30.00"},
    )
    assert tc_2027.status_code == 200, tc_2027.text

    stale_post = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert stale_post.status_code == 409, stale_post.text
    assert stale_post.json()["code"] == "payroll_run_conflict"
    assert stale_post.json()["detail"] == STALE_PAYROLL_DRAFT_ERROR

    refreshed = write(client, "PATCH", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}", json={})
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["total_forskuddstrekk"] == "15000.00"
    assert refreshed.json()["lines"][0]["skattekort_type"] == "prosentkort"

    ok_post = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert ok_post.status_code == 200, ok_post.text
    assert ok_post.json()["total_forskuddstrekk"] == "15000.00"


def test_zone_1a_allowance_exhausted_between_drafts_refuses_stale_draft(
    client: TestClient,
) -> None:
    """Crossing zone 1a fribeløp on an earlier posted run invalidates an older draft."""
    cid = _setup_company(
        client, email="zone1a-stale@example.no", first_year=2026, aga_zone="1a", otp_rate="0.0000"
    )
    eid = _add_employee(
        client,
        cid,
        full_name="Mona Sone",
        fnr=TENOR_FNR_1,
        monthly_salary="20000000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "40.00"},
    )

    # Zone 1a basis cap is 24 285 714.29 kr. Two 20M drafts created before posting
    # each assume the full 10.6 % low rate.
    d1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": 2026, "month": 1, "payday": "2026-01-25"},
    )
    assert d1.status_code == 201, d1.text
    assert d1.json()["total_aga"] == "2120000.00"

    d2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": 2026,
            "month": 2,
            "payday": "2026-02-25",
            "overrides": [{"employee_id": eid, "base_salary": "10000000.00"}],
        },
    )
    assert d2.status_code == 201, d2.text
    assert d2.json()["total_aga"] == "1060000.00"
    d2_id = int(d2.json()["id"])

    p1 = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{d1.json()['id']}/bokfor")
    assert p1.status_code == 200, p1.text

    # Draft 2 crosses the 24 285 714.29 kr cap -> AGA jumps from 10.6 % to blended 10.6/14.1 %.
    p2_stale = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{d2_id}/bokfor")
    assert p2_stale.status_code == 409, p2_stale.text
    assert p2_stale.json()["detail"] == STALE_PAYROLL_DRAFT_ERROR

    refreshed = write(client, "PATCH", f"/api/v1/companies/{cid}/lonn/kjoringer/{d2_id}", json={})
    assert refreshed.status_code == 200, refreshed.text
    assert Decimal(refreshed.json()["total_aga"]) > Decimal("1060000.00")

    p2_ok = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{d2_id}/bokfor")
    assert p2_ok.status_code == 200, p2_ok.text


def test_otp_12g_cap_reached_between_drafts_refuses_stale_draft(client: TestClient) -> None:
    """Reaching the 12G annual OTP cap in an earlier posted run invalidates an older draft."""
    cid = _setup_company(
        client, email="otp12g-stale@example.no", first_year=2026, aga_zone="1", otp_rate="0.0200"
    )
    _add_employee(
        client,
        cid,
        full_name="Olav Pensjon",
        fnr=TENOR_FNR_1,
        monthly_salary="1000000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "40.00"},
    )

    # 2026 12G cap is ~1.56M kr. Creating Jan (1M) and Feb (1M) before either posts
    # snapshots 20 000 kr OTP on both, but once Jan is posted Feb must be capped.
    d1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": 2026, "month": 1, "payday": "2026-01-25"},
    )
    assert d1.status_code == 201, d1.text
    assert d1.json()["total_otp"] == "20000.00"

    d2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": 2026, "month": 2, "payday": "2026-02-25"},
    )
    assert d2.status_code == 201, d2.text
    assert d2.json()["total_otp"] == "20000.00"
    d2_id = int(d2.json()["id"])

    p1 = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{d1.json()['id']}/bokfor")
    assert p1.status_code == 200, p1.text

    p2_stale = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{d2_id}/bokfor")
    assert p2_stale.status_code == 409, p2_stale.text
    assert p2_stale.json()["detail"] == STALE_PAYROLL_DRAFT_ERROR

    refreshed = write(client, "PATCH", f"/api/v1/companies/{cid}/lonn/kjoringer/{d2_id}", json={})
    assert refreshed.status_code == 200, refreshed.text
    assert Decimal(refreshed.json()["total_otp"]) < Decimal("20000.00")

    p2_ok = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{d2_id}/bokfor")
    assert p2_ok.status_code == 200, p2_ok.text


# ---------------------------------------------------------------------------
# Medium: Cumulative monthly tabelltrekk across multiple runs in one month
# ---------------------------------------------------------------------------


def test_compute_withholding_cumulative_monthly_tabelltrekk_unit_rules() -> None:
    """Table 8010 (2027): 2x 30 000 kr equals 1x 60 000 kr (17 577 kr); preserves edge cases."""
    card = TaxCardInput(
        skattekort_type=SkattekortType.TABELLKORT,
        tabellnummer="8010",
        prosent=Decimal("34.00"),
    )

    single_60k = skattetrekk.compute_withholding(
        regular_gross=Decimal("60000.00"), card=card, year=2027
    )
    assert single_60k.amount == Decimal("17577.00")

    run1 = skattetrekk.compute_withholding(regular_gross=Decimal("30000.00"), card=card, year=2027)
    assert run1.amount == Decimal("5954.00")

    run2 = skattetrekk.compute_withholding(
        regular_gross=Decimal("30000.00"),
        card=card,
        year=2027,
        prior_month_regular_gross=Decimal("30000.00"),
        prior_month_table_tax=run1.amount,
    )
    assert run2.amount == Decimal("11623.00")
    assert run1.amount + run2.amount == single_60k.amount == Decimal("17577.00")

    # Halv skatt on both runs equals single halv_skatt run on 60 000 kr.
    single_half = skattetrekk.compute_withholding(
        regular_gross=Decimal("60000.00"), card=card, year=2027, halv_skatt=True
    )
    assert single_half.amount == Decimal("8789.00")
    half1 = skattetrekk.compute_withholding(
        regular_gross=Decimal("30000.00"), card=card, year=2027, halv_skatt=True
    )
    assert half1.amount == Decimal("2977.00")
    half2 = skattetrekk.compute_withholding(
        regular_gross=Decimal("30000.00"),
        card=card,
        year=2027,
        halv_skatt=True,
        prior_month_regular_gross=Decimal("30000.00"),
        prior_month_table_tax=half1.amount,
        prior_month_table_tax_is_halved=True,
    )
    assert half2.amount == Decimal("5812.00")
    assert half1.amount + half2.amount == single_half.amount

    # Pure extra_taxable (regular_gross=0) never triggers table tax.
    bonus_only = skattetrekk.compute_withholding(
        regular_gross=Decimal("0.00"),
        extra_taxable=Decimal("10000.00"),
        card=card,
        year=2027,
        prior_month_regular_gross=Decimal("30000.00"),
        prior_month_table_tax=Decimal("5954.00"),
    )
    assert bonus_only.amount == Decimal("3400.00")

    # Floor at 0.00 when a mid-month card switch yields lower combined table tax than prior tax.
    low_table_card = TaxCardInput(
        skattekort_type=SkattekortType.TABELLKORT,
        tabellnummer="8400",
        prosent=Decimal("34.00"),
    )
    floored = skattetrekk.compute_withholding(
        regular_gross=Decimal("5000.00"),
        card=low_table_card,
        year=2027,
        prior_month_regular_gross=Decimal("30000.00"),
        prior_month_table_tax=Decimal("15000.00"),
    )
    assert floored.amount == Decimal("0.00")

    # Pure prosentkort and frikort ignore prior monthly table parameters.
    pct_card = TaxCardInput(skattekort_type=SkattekortType.PROSENTKORT, prosent=Decimal("30.00"))
    pct_res = skattetrekk.compute_withholding(
        regular_gross=Decimal("30000.00"),
        card=pct_card,
        year=2027,
        prior_month_regular_gross=Decimal("30000.00"),
        prior_month_table_tax=Decimal("9000.00"),
    )
    assert pct_res.amount == Decimal("9000.00")


def test_two_payroll_runs_in_same_month_withhold_same_table_tax_as_single_run(
    client: TestClient,
) -> None:
    """Table 8010 (2027): 2x 30 000 kr and 3x 20 000 kr both withhold 17 577 kr total."""
    cid = _setup_company(client, email="tabell-split@example.no", first_year=2027)
    eid = _add_employee(
        client,
        cid,
        full_name="Lise Tabell",
        fnr=TENOR_FNR_1,
        start_date="2027-01-01",
        monthly_salary="60000.00",
        card={
            "skattekort_type": "tabellkort",
            "year": 2027,
            "tabellnummer": "8010",
            "prosent": "34.00",
        },
    )

    # Single run of 60 000 kr -> 17 577 kr.
    prev_single = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2027, "month": 1, "payday": "2027-01-25"},
    )
    assert prev_single.status_code == 200, prev_single.text
    assert prev_single.json()["total_forskuddstrekk"] == "17577.00"

    # Two drafts of 30 000 kr created BEFORE either is posted:
    # Run 1 posts 5 954 kr; Run 2 refuses as stale, refreshes to 11 623 kr, and posts!
    jan_payload: dict[str, Any] = {
        "year": 2027,
        "month": 1,
        "payday": "2027-01-15",
        "overrides": [{"employee_id": eid, "base_salary": "30000.00"}],
    }
    d1 = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer", json=jan_payload)
    assert d1.status_code == 201, d1.text
    assert d1.json()["total_forskuddstrekk"] == "5954.00"
    d1_id = int(d1.json()["id"])

    d2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={**jan_payload, "payday": "2027-01-28", "allow_duplicate": True},
    )
    assert d2.status_code == 201, d2.text
    assert d2.json()["total_forskuddstrekk"] == "5954.00"
    d2_id = int(d2.json()["id"])

    p1 = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{d1_id}/bokfor")
    assert p1.status_code == 200, p1.text
    assert p1.json()["total_forskuddstrekk"] == "5954.00"

    # Posting d2 without refreshing must be refused even with allow_duplicate=True.
    p2_stale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{d2_id}/bokfor",
        json={"allow_duplicate": True},
    )
    assert p2_stale.status_code == 409, p2_stale.text
    assert p2_stale.json()["detail"] == STALE_PAYROLL_DRAFT_ERROR

    d2_refreshed = write(
        client, "PATCH", f"/api/v1/companies/{cid}/lonn/kjoringer/{d2_id}", json={}
    )
    assert d2_refreshed.status_code == 200, d2_refreshed.text
    assert d2_refreshed.json()["total_forskuddstrekk"] == "11623.00"

    p2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{d2_id}/bokfor",
        json={"allow_duplicate": True},
    )
    assert p2.status_code == 200, p2.text
    assert Decimal(p1.json()["total_forskuddstrekk"]) + Decimal(
        p2.json()["total_forskuddstrekk"]
    ) == Decimal("17577.00")

    # February: three posted runs of 20 000 kr each also sum to 17 577 kr.
    feb_total = Decimal("0.00")
    for idx, day in enumerate((10, 20, 28)):
        run_resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer",
            json={
                "year": 2027,
                "month": 2,
                "payday": f"2027-02-{day:02d}",
                "allow_duplicate": idx > 0,
                "overrides": [{"employee_id": eid, "base_salary": "20000.00"}],
            },
        )
        assert run_resp.status_code == 201, run_resp.text
        post_resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer/{run_resp.json()['id']}/bokfor",
            json={"allow_duplicate": idx > 0},
        )
        assert post_resp.status_code == 200, post_resp.text
        feb_total += Decimal(post_resp.json()["total_forskuddstrekk"])
    assert feb_total == Decimal("17577.00")


def test_monthly_tabelltrekk_preserves_bonus_voluntary_extra_halv_skatt_and_prosentkort(
    client: TestClient,
) -> None:
    """Prior bonus and voluntary extra tax do not reduce table tax; halv_skatt/prosentkort kept."""
    cid = _setup_company(client, email="tabell-edges@example.no", first_year=2027)
    emp_tabell = _add_employee(
        client,
        cid,
        full_name="Knut Tabell",
        fnr=TENOR_FNR_1,
        employee_number="1",
        start_date="2027-01-01",
        monthly_salary="30000.00",
        card={
            "skattekort_type": "tabellkort",
            "year": 2027,
            "tabellnummer": "8010",
            "prosent": "34.00",
        },
    )
    emp_pct = _add_employee(
        client,
        cid,
        full_name="Ingrid Prosent",
        fnr=TENOR_FNR_2,
        employee_number="2",
        start_date="2027-01-01",
        monthly_salary="30000.00",
        card={"skattekort_type": "prosentkort", "year": 2027, "prosent": "30.00"},
    )

    # March Run 1: Knut gets 30 000 regular + 10 000 bonus (3 400 kr) + 1 000 kr voluntary extra.
    # Table tax is 5 954 kr, total forskuddstrekk = 5 954 + 3 400 + 1 000 = 10 354 kr.
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": 2027,
            "month": 3,
            "payday": "2027-03-15",
            "overrides": [
                {
                    "employee_id": emp_tabell,
                    "base_salary": "30000.00",
                    "bonus": "10000.00",
                    "extra_tax_amount": "1000.00",
                },
                {"employee_id": emp_pct, "base_salary": "30000.00"},
            ],
        },
    )
    assert r1.status_code == 201, r1.text
    p1 = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{r1.json()['id']}/bokfor")
    assert p1.status_code == 200, p1.text
    lines1 = {ln["employee_id"]: ln for ln in p1.json()["lines"]}
    assert lines1[emp_tabell]["forskuddstrekk"] == "10354.00"
    assert lines1[emp_tabell]["extra_forskuddstrekk"] == "1000.00"
    assert lines1[emp_pct]["forskuddstrekk"] == "9000.00"

    # March Run 2: 30 000 regular for both -> Knut must pay 11 623 kr (17 577 - 5 954), NOT less!
    # Ingrid (prosentkort) pays 9 000 kr (30 % of 30 000).
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": 2027,
            "month": 3,
            "payday": "2027-03-28",
            "allow_duplicate": True,
            "overrides": [
                {"employee_id": emp_tabell, "base_salary": "30000.00"},
                {"employee_id": emp_pct, "base_salary": "30000.00"},
            ],
        },
    )
    assert r2.status_code == 201, r2.text
    p2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{r2.json()['id']}/bokfor",
        json={"allow_duplicate": True},
    )
    assert p2.status_code == 200, p2.text
    lines2 = {ln["employee_id"]: ln for ln in p2.json()["lines"]}
    assert lines2[emp_tabell]["forskuddstrekk"] == "11623.00"
    assert lines2[emp_pct]["forskuddstrekk"] == "9000.00"

    # March Run 3: pure bonus 10 000 kr for Knut -> 3 400 kr (34 % only, zero table tax).
    r3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": 2027,
            "month": 3,
            "payday": "2027-03-31",
            "allow_duplicate": True,
            "overrides": [
                {"employee_id": emp_tabell, "base_salary": "0.00", "bonus": "10000.00"},
                {"employee_id": emp_pct, "base_salary": "0.00"},
            ],
        },
    )
    assert r3.status_code == 201, r3.text
    assert r3.json()["lines"][0]["forskuddstrekk"] == "3400.00"

    # December with halv_skatt=True on two 30 000 kr runs: 2 977 + 5 812 = 8 789 kr for Knut.
    dec1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": 2027,
            "month": 12,
            "payday": "2027-12-10",
            "halv_skatt": True,
            "overrides": [
                {"employee_id": emp_tabell, "base_salary": "30000.00"},
                {"employee_id": emp_pct, "base_salary": "30000.00"},
            ],
        },
    )
    assert dec1.status_code == 201, dec1.text
    p_dec1 = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{dec1.json()['id']}/bokfor"
    )
    assert p_dec1.status_code == 200, p_dec1.text
    d1_lines = {ln["employee_id"]: ln for ln in p_dec1.json()["lines"]}
    assert d1_lines[emp_tabell]["forskuddstrekk"] == "2977.00"
    assert d1_lines[emp_pct]["forskuddstrekk"] == "4500.00"

    dec2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": 2027,
            "month": 12,
            "payday": "2027-12-20",
            "halv_skatt": True,
            "allow_duplicate": True,
            "overrides": [
                {"employee_id": emp_tabell, "base_salary": "30000.00"},
                {"employee_id": emp_pct, "base_salary": "30000.00"},
            ],
        },
    )
    assert dec2.status_code == 201, dec2.text
    p_dec2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{dec2.json()['id']}/bokfor",
        json={"allow_duplicate": True},
    )
    assert p_dec2.status_code == 200, p_dec2.text
    d2_lines = {ln["employee_id"]: ln for ln in p_dec2.json()["lines"]}
    assert d2_lines[emp_tabell]["forskuddstrekk"] == "5812.00"
    assert d2_lines[emp_pct]["forskuddstrekk"] == "4500.00"
    assert Decimal(d1_lines[emp_tabell]["forskuddstrekk"]) + Decimal(
        d2_lines[emp_tabell]["forskuddstrekk"]
    ) == Decimal("8789.00")


# ---------------------------------------------------------------------------
# Fix First #1: Board fees, freelancer pay, and kaar variable lines end-to-end
# ---------------------------------------------------------------------------


def test_variable_lines_styrehonorar_frilanser_and_kaar_save_and_post(client: TestClient) -> None:
    """Saving and posting styrehonorar, frilanser, and kaar variable lines succeeds cleanly."""
    cid = _setup_company(client, email="styre-frilans@example.no", first_year=2026)
    eid = _add_employee(
        client,
        cid,
        full_name="Per Styreleder",
        fnr=TENOR_FNR_1,
        monthly_salary="0.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )

    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": 2026,
            "month": 4,
            "payday": "2026-04-25",
            "variable_lines": [
                {
                    "employee_id": eid,
                    "kind": "styrehonorar",
                    "description": "Styrehonorar 2026",
                    "amount": "25000.00",
                },
                {
                    "employee_id": eid,
                    "kind": "frilanser",
                    "description": "Konsulentoppdrag",
                    "amount": "10000.00",
                },
                {
                    "employee_id": eid,
                    "kind": "kaar",
                    "description": "Kårytelse",
                    "amount": "5000.00",
                },
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    run_id = int(draft.json()["id"])
    kinds = [vl["kind"] for vl in draft.json()["lines"][0]["variable_lines"]]
    assert kinds == ["styrehonorar", "frilanser", "kaar"]

    posted = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert posted.status_code == 200, posted.text
    assert posted.json()["status"] == "bokfort"
    assert posted.json()["total_gross"] == "40000.00"
    assert posted.json()["total_forskuddstrekk"] == "12000.00"
