"""Tests for year-to-date feriepenger accrual recalculation and adjustment."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from tests.conftest import join_company, register, write
from tests.test_faktura_api import make_company
from tests.test_lonn import TENOR_FNR_1

# Use 2026 so year + 1 (2027) is within supported AGA & grunnbeløp schedules.
PAYROLL_YEAR = 2026


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _setup_employee_and_runs(
    client: TestClient,
    *,
    email: str,
    months: tuple[int, ...],
    monthly_salary: str = "50000.00",
    default_fp_rate: str = "0.1020",
    aga_zone: str = "1",
) -> tuple[int, int]:
    """Register user, create company with settings + 1 employee, post runs."""
    session = register(client, email=email)
    company_id = make_company(
        client,
        session["memberships"][0]["organization_id"],
        first_financial_year=PAYROLL_YEAR,
    )["id"]
    r_set = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/lonn/innstillinger",
        json={
            "underenhet_orgnr": "910000020",
            "aga_zone": aga_zone,
            "aga_beregningsregel": "generelleNaeringer",
            "default_feriepenger_rate": default_fp_rate,
            "otp_rate": "0.0200",
            "default_payday_day": 25,
        },
    )
    assert r_set.status_code == 200, r_set.text

    r_emp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte",
        json={
            "full_name": "Kari Daglig Leder",
            "fnr": TENOR_FNR_1,
            "birth_date": "1993-02-26",
            "email": "kari@example.com",
        },
    )
    assert r_emp.status_code == 201, r_emp.text
    emp_id = r_emp.json()["id"]

    r_af = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={
            "arbeidsforhold_id": "AF-1",
            "start_date": f"{PAYROLL_YEAR}-01-01",
            "occupation_code": "1120105",
            "fte_percent": "100.00",
            "hours_per_week": "37.50",
            "monthly_salary": monthly_salary,
        },
    )
    assert r_af.status_code == 201, r_af.text

    r_tax = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/lonn/ansatte/{emp_id}/skattekort",
        json={"skattekort_type": "prosentkort", "year": PAYROLL_YEAR, "prosent": "30.00"},
    )
    assert r_tax.status_code == 200, r_tax.text

    for month in months:
        r_run = write(
            client,
            "POST",
            f"/api/v1/companies/{company_id}/lonn/kjoringer",
            json={"year": PAYROLL_YEAR, "month": month, "payday": f"{PAYROLL_YEAR}-{month:02d}-25"},
        )
        assert r_run.status_code == 201, r_run.text
        run_id = r_run.json()["id"]
        r_post = write(
            client,
            "POST",
            f"/api/v1/companies/{company_id}/lonn/kjoringer/{run_id}/bokfor",
        )
        assert r_post.status_code == 200, r_post.text

    return company_id, emp_id


def test_feriepenger_downward_adjustment_10_2_to_0_updates_ledger_avstemming_and_june(
    client: TestClient,
    payroll_pii_key: str,
) -> None:
    """Adjusting 10.2 % -> 0 % clears 5020/2940, 5401/2780, avstemming, and June."""
    del payroll_pii_key
    company_id, emp_id = _setup_employee_and_runs(
        client,
        email="fp-down@example.com",
        months=(1, 2),
        monthly_salary="50000.00",
        default_fp_rate="0.1020",
    )

    # Preview adjusting all posted runs this year to 0 %.
    r_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering/forhandsvis",
        json={
            "year": PAYROLL_YEAR,
            "entry_date": f"{PAYROLL_YEAR}-03-01",
            "target_rate": "0.0000",
        },
    )
    assert r_prev.status_code == 200, r_prev.text
    prev = r_prev.json()
    assert prev["can_post"] is True
    assert Decimal(prev["total_basis_ytd"]) == Decimal("100000.00")
    assert Decimal(prev["total_booked_feriepenger"]) == Decimal("10200.00")
    assert Decimal(prev["total_target_feriepenger"]) == Decimal("0.00")
    assert Decimal(prev["total_feriepenger_delta"]) == Decimal("-10200.00")
    assert Decimal(prev["total_aga_feriepenger_delta"]) == Decimal("-1438.20")
    assert len(prev["lines"]) == 1
    assert prev["lines"][0]["employee_id"] == emp_id
    # Downward voucher: D 2940 / K 5020 and D 2780 / K 5401.
    by_acct = {
        ln["account_number"]: (Decimal(ln["debit"]), Decimal(ln["credit"]))
        for ln in prev["voucher_lines"]
    }
    assert by_acct["2940"] == (Decimal("10200.00"), Decimal("0.00"))
    assert by_acct["5020"] == (Decimal("0.00"), Decimal("10200.00"))
    assert by_acct["2780"] == (Decimal("1438.20"), Decimal("0.00"))
    assert by_acct["5401"] == (Decimal("0.00"), Decimal("1438.20"))

    # Post the adjustment and also update company default rate to 0 %.
    r_post = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering",
        json={
            "year": PAYROLL_YEAR,
            "entry_date": f"{PAYROLL_YEAR}-03-01",
            "target_rate": "0.0000",
            "apply_rate_to_settings": True,
            "note": "Eier/daglig leder uten feriepenger",
        },
    )
    assert r_post.status_code == 201, r_post.text
    posted = r_post.json()
    assert posted["affected_employees"] == 1
    assert posted["settings_updated"] is True
    assert Decimal(posted["total_feriepenger_delta"]) == Decimal("-10200.00")
    assert Decimal(posted["total_aga_feriepenger_delta"]) == Decimal("-1438.20")
    assert posted["transaction_pk"] > 0

    # Settings now carry 0.0000 for future runs.
    r_settings = client.get(f"/api/v1/companies/{company_id}/lonn/innstillinger")
    assert r_settings.status_code == 200
    assert Decimal(r_settings.json()["default_feriepenger_rate"]) == Decimal("0.0000")

    # Re-preview using current settings: delta is now 0 and prior adjustment appears in history.
    r_prev2 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering/forhandsvis",
        json={"year": PAYROLL_YEAR, "entry_date": f"{PAYROLL_YEAR}-03-01"},
    )
    assert r_prev2.status_code == 200
    prev2 = r_prev2.json()
    assert prev2["can_post"] is False
    assert Decimal(prev2["total_feriepenger_delta"]) == Decimal("0.00")
    assert Decimal(prev2["total_aga_feriepenger_delta"]) == Decimal("0.00")
    assert len(prev2["previous_adjustments"]) == 1
    assert prev2["previous_adjustments"][0]["transaction_pk"] == posted["transaction_pk"]
    assert prev2["previous_adjustments"][0]["is_reversed"] is False

    # Sammenstillingsoppgave reflects 0.00 accrued feriepenger.
    r_sam = client.get(
        f"/api/v1/companies/{company_id}/amelding/sammenstilling?year={PAYROLL_YEAR}"
    )
    assert r_sam.status_code == 200
    assert Decimal(r_sam.json()["employees"][0]["total_feriepenger_accrued"]) == Decimal("0.00")

    # Avstemming keeps 2940 balanced (closing 0.00 == expected 0.00).
    r_avs = client.get(
        f"/api/v1/companies/{company_id}/avstemming?year={PAYROLL_YEAR}&as_of={PAYROLL_YEAR}-03-31"
    )
    assert r_avs.status_code == 200, r_avs.text
    lonn_check = next(c for c in r_avs.json()["checks"] if c["code"] == "lonn")
    assert all("2940" not in issue for issue in lonn_check["issues"])

    # Next year June settlement preview sees 0.00 accrued holiday pay.
    r_june = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/kjoringer/forhandsvis",
        json={
            "year": PAYROLL_YEAR + 1,
            "month": 6,
            "payday": f"{PAYROLL_YEAR + 1}-06-25",
            "is_june_settlement": True,
        },
    )
    assert r_june.status_code == 200, r_june.text
    assert Decimal(r_june.json()["lines"][0]["holiday_pay_payout"]) == Decimal("0.00")


def test_feriepenger_upward_adjustment_and_voucher_reversal(
    client: TestClient,
    payroll_pii_key: str,
) -> None:
    """Changing rate 10.2 % -> 12.0 % books D 5020 / K 2940, and reversing undoes it cleanly."""
    del payroll_pii_key
    company_id, _emp_id = _setup_employee_and_runs(
        client,
        email="fp-up@example.com",
        months=(1,),
        monthly_salary="50000.00",
        default_fp_rate="0.1020",
    )

    # First change settings to 12.0 %, then preview with target_rate=None (uses current settings).
    r_set = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/lonn/innstillinger",
        json={
            "underenhet_orgnr": "910000020",
            "aga_zone": "1",
            "aga_beregningsregel": "generelleNaeringer",
            "default_feriepenger_rate": "0.1200",
            "otp_rate": "0.0200",
            "default_payday_day": 25,
        },
    )
    assert r_set.status_code == 200

    r_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering/forhandsvis",
        json={"year": PAYROLL_YEAR, "entry_date": f"{PAYROLL_YEAR}-02-01"},
    )
    assert r_prev.status_code == 200
    prev = r_prev.json()
    assert prev["can_post"] is True
    assert Decimal(prev["total_booked_feriepenger"]) == Decimal("5100.00")
    assert Decimal(prev["total_target_feriepenger"]) == Decimal("6000.00")
    assert Decimal(prev["total_feriepenger_delta"]) == Decimal("900.00")
    assert Decimal(prev["total_aga_feriepenger_delta"]) == Decimal("126.90")

    r_post = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering",
        json={"year": PAYROLL_YEAR, "entry_date": f"{PAYROLL_YEAR}-02-01"},
    )
    assert r_post.status_code == 201
    tx_pk = r_post.json()["transaction_pk"]

    # Next year June settlement preview sees 6000.00.
    r_june = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/kjoringer/forhandsvis",
        json={
            "year": PAYROLL_YEAR + 1,
            "month": 6,
            "payday": f"{PAYROLL_YEAR + 1}-06-25",
            "is_june_settlement": True,
        },
    )
    assert r_june.status_code == 200
    assert Decimal(r_june.json()["lines"][0]["holiday_pay_payout"]) == Decimal("6000.00")

    # Reverse the adjustment voucher via payroll adjustment reversal endpoint.
    r_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering/{tx_pk}/reverser",
        json={"reason": "Reverserer feiljustering av feriepenger"},
    )
    assert r_rev.status_code == 200, r_rev.text
    assert r_rev.json()["original_transaction_pk"] == tx_pk
    assert r_rev.json()["reversal_transaction_pk"] > 0

    # Reversing twice is refused with 409.
    r_rev2 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering/{tx_pk}/reverser",
        json={"reason": "Forsøk på dobbel reversering"},
    )
    assert r_rev2.status_code == 409

    # Re-preview shows the 900.00 delta is back and the previous voucher is marked reversed.
    r_prev_after = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering/forhandsvis",
        json={"year": PAYROLL_YEAR, "entry_date": f"{PAYROLL_YEAR}-02-03"},
    )
    assert r_prev_after.status_code == 200
    after = r_prev_after.json()
    assert after["can_post"] is True
    assert Decimal(after["total_feriepenger_delta"]) == Decimal("900.00")
    assert after["previous_adjustments"][0]["is_reversed"] is True

    # June settlement falls back to 5100.00.
    r_june2 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/kjoringer/forhandsvis",
        json={
            "year": PAYROLL_YEAR + 1,
            "month": 6,
            "payday": f"{PAYROLL_YEAR + 1}-06-25",
            "is_june_settlement": True,
        },
    )
    assert r_june2.status_code == 200
    assert Decimal(r_june2.json()["lines"][0]["holiday_pay_payout"]) == Decimal("5100.00")


def test_feriepenger_adjustment_refusals_locks_and_permissions(
    client: TestClient,
    payroll_pii_key: str,
) -> None:
    """Refuses zero delta, wrong entry year, locked period, viewers, and cross-company calls."""
    del payroll_pii_key
    company_id, _emp_id = _setup_employee_and_runs(
        client,
        email="fp-refuse@example.com",
        months=(1,),
        monthly_salary="50000.00",
        default_fp_rate="0.1020",
    )

    # Zero delta -> 422.
    r_zero = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering",
        json={"year": PAYROLL_YEAR, "entry_date": f"{PAYROLL_YEAR}-02-01"},
    )
    assert r_zero.status_code == 422
    assert r_zero.json()["code"] == "invalid_payroll_data"

    # Entry date in another year -> 422.
    r_bad_year = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering/forhandsvis",
        json={
            "year": PAYROLL_YEAR,
            "entry_date": date(PAYROLL_YEAR + 1, 1, 10).isoformat(),
            "target_rate": "0.0000",
        },
    )
    assert r_bad_year.status_code == 422

    # Lock February -> preview warns can_post=False, post returns 409 period_locked.
    r_lock = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/periodelas/laas",
        json={"aar": PAYROLL_YEAR, "maaned": 2},
    )
    assert r_lock.status_code in (200, 201), r_lock.text

    r_prev_lock = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering/forhandsvis",
        json={
            "year": PAYROLL_YEAR,
            "entry_date": f"{PAYROLL_YEAR}-02-15",
            "target_rate": "0.0000",
        },
    )
    assert r_prev_lock.status_code == 200
    assert r_prev_lock.json()["can_post"] is False

    r_post_lock = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering",
        json={
            "year": PAYROLL_YEAR,
            "entry_date": f"{PAYROLL_YEAR}-02-15",
            "target_rate": "0.0000",
        },
    )
    assert r_post_lock.status_code == 409
    assert r_post_lock.json()["code"] == "period_locked"

    # Viewer can preview (200) but cannot post (403).
    join_company(client, company_id=company_id, email="viewer-fp@example.com", role="viewer")
    r_v_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering/forhandsvis",
        json={"year": PAYROLL_YEAR, "entry_date": f"{PAYROLL_YEAR}-03-01", "target_rate": "0.0000"},
    )
    assert r_v_prev.status_code == 200
    r_v_post = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering",
        json={"year": PAYROLL_YEAR, "entry_date": f"{PAYROLL_YEAR}-03-01", "target_rate": "0.0000"},
    )
    assert r_v_post.status_code == 403

    # Cross-company employee_ids refused with 404.
    other_session = register(client, email="other-fp@example.com")
    other_company_id = make_company(
        client,
        other_session["memberships"][0]["organization_id"],
        orgnr="910000020",
        name="Annet Lønn AS",
        first_financial_year=PAYROLL_YEAR,
    )["id"]
    r_cross = write(
        client,
        "POST",
        f"/api/v1/companies/{other_company_id}/lonn/feriepenger-justering/forhandsvis",
        json={
            "year": PAYROLL_YEAR,
            "entry_date": f"{PAYROLL_YEAR}-03-01",
            "employee_ids": [_emp_id],
        },
    )
    assert r_cross.status_code == 404
