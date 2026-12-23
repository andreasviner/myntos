"""Regression tests for liquidity forecasts crossing beyond enacted tax/AGA table years.

When forecasting from 2027 into 2028 (where Skatteetaten withholding tables,
AGA rates, and 1G caps are not enacted yet), the liquidity forecast must fall
back cleanly to the latest supported year's rates and mark both the forecast
and the 2028 payroll/tax/AGA events as provisional rather than crashing.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from myntos.core.i18n_audit import looks_like_untranslated_norwegian
from myntos.domain.likviditet import service as likviditet_service
from tests.conftest import register, write
from tests.test_faktura_api import make_company
from tests.test_lonn import TENOR_FNR_1

ORG_2027 = "910000004"


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _setup_salaried_company(client: TestClient) -> int:
    session = register(client, "likviditet-2027@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(
        client, org_id, orgnr=ORG_2027, name="Prognose 2027 AS", first_financial_year=2027
    )
    cid = int(company["id"])

    s_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={
            "underenhet_orgnr": "910000047",
            "aga_zone": "1",
            "aga_beregningsregel": "generelleNaeringer",
            "default_feriepenger_rate": "0.1200",
            "otp_rate": "0.0200",
            "default_payday_day": 25,
        },
    )
    assert s_resp.status_code == 200, s_resp.text

    emp_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Kari Fastlønn", "fnr": TENOR_FNR_1, "employee_number": "101"},
    )
    assert emp_resp.status_code == 201, emp_resp.text
    emp_id = int(emp_resp.json()["id"])

    # Use tabellkort (8010) so both skattetrekk table lookup AND AGA are exercised.
    tc_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
        json={"skattekort_type": "tabellkort", "year": 2027, "tabellnummer": "8010"},
    )
    assert tc_resp.status_code == 200, tc_resp.text

    af_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={
            "start_date": "2027-01-01",
            "monthly_salary": "55000.00",
            "occupation_code": "2512101",
            "fte_percent": "100.00",
            "hours_per_week": "37.50",
        },
    )
    assert af_resp.status_code == 201, af_resp.text
    return cid


@pytest.mark.parametrize(
    ("as_of", "horizon_days"),
    [
        (date(2027, 2, 1), 365),
        (date(2027, 8, 2), 180),
        (date(2027, 10, 28), 90),
    ],
)
def test_liquidity_forecast_2027_crossing_into_2028_uses_provisional_rates(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    payroll_pii_key: str,
    as_of: date,
    horizon_days: int,
) -> None:
    """Horizons reaching 2028-01-25 payday must not crash and must flag provisional 2028 figures."""
    del payroll_pii_key
    cid = _setup_salaried_company(client)
    monkeypatch.setattr(likviditet_service, "today_in_norway", lambda: as_of)

    resp = client.get(
        f"/api/v1/companies/{cid}/likviditet",
        params={"dager": horizon_days, "inkluder_mva": False},
    )
    assert resp.status_code == 200, resp.text
    data: dict[str, Any] = resp.json()

    assert data["provisional"] is True
    assert data["provisional_years"] == [2028]
    assert any("2028" in w and "2027" in w for w in data["warnings"]), data["warnings"]

    events_2028 = [
        ev
        for ev in data["events"]
        if ev["category"] in {"lonn", "forskuddstrekk"} and str(ev["reference"]).startswith("2028-")
    ]
    assert events_2028, "Expected projected 2028-01 payroll/forskuddstrekk events"
    assert all(ev["is_provisional"] is True for ev in events_2028)
    assert all(Decimal(ev["amount"]) < Decimal("0.00") for ev in events_2028)

    events_2027 = [
        ev
        for ev in data["events"]
        if ev["category"] in {"lonn", "forskuddstrekk"} and str(ev["reference"]).startswith("2027-")
    ]
    assert events_2027
    assert all(ev["is_provisional"] is False for ev in events_2027)


def test_liquidity_forecast_2027_within_supported_year_is_not_provisional_and_en_warning(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    payroll_pii_key: str,
) -> None:
    """A 2027-only horizon stays non-provisional; 2028 warning localizes cleanly in English."""
    del payroll_pii_key
    cid = _setup_salaried_company(client)

    monkeypatch.setattr(likviditet_service, "today_in_norway", lambda: date(2027, 5, 1))
    in_year = client.get(
        f"/api/v1/companies/{cid}/likviditet",
        params={"dager": 90, "inkluder_mva": False},
    )
    assert in_year.status_code == 200, in_year.text
    in_data = in_year.json()
    assert in_data["provisional"] is False
    assert in_data["provisional_years"] == []
    assert all(ev["is_provisional"] is False for ev in in_data["events"])

    monkeypatch.setattr(likviditet_service, "today_in_norway", lambda: date(2027, 10, 28))
    en_resp = client.get(
        f"/api/v1/companies/{cid}/likviditet",
        params={"dager": 90, "inkluder_mva": False},
        headers={"Accept-Language": "en"},
    )
    assert en_resp.status_code == 200, en_resp.text
    en_data = en_resp.json()
    assert en_data["provisional"] is True
    assert en_data["provisional_years"] == [2028]
    prov_warnings = [w for w in en_data["warnings"] if "provisional" in w.lower()]
    assert len(prov_warnings) == 1
    assert "2028" in prov_warnings[0] and "provisional 2027" in prov_warnings[0]
    assert not looks_like_untranslated_norwegian(prov_warnings[0])
