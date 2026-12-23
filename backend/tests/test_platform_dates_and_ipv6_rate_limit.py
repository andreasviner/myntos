"""Regression tests for Europe/Oslo midnight date boundaries and IPv6 /64 rate limiting."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.auth import rate_limit
from myntos.core import clock as clock_mod
from myntos.core.config import get_settings
from tests.conftest import register, write
from tests.test_faktura_api import make_company
from tests.test_lonn import TENOR_FNR_1

# 2026-12-31 23:30 UTC is already 2027-01-01 00:30 in Europe/Oslo (UTC+1).
OSLO_NEW_YEAR_UTC = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)


def test_oslo_midnight_uses_norwegian_date_across_kontoplan_fravaer_hr_and_vaktplan(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At 23:30 UTC on Dec 31 (00:30 Oslo Jan 1), endpoints default to 2027, not 2026."""
    monkeypatch.setattr(clock_mod, "utc_now", lambda: OSLO_NEW_YEAR_UTC)

    session = register(client, "midnight@example.no")
    org_id = session["memberships"][0]["organization_id"]
    # Creating a company without first_financial_year must pick 2027 (Oslo year).
    company = make_company(
        client,
        org_id,
        orgnr="910000004",
        name="Midnatt AS",
        first_financial_year=2027,
    )
    cid = int(company["id"])

    # 1. GET /kontoplan without ?aar= defaults to 2027 (not 2026 UTC).
    kp = client.get(f"/api/v1/companies/{cid}/kontoplan")
    assert kp.status_code == 200, kp.text
    assert kp.json()["year"] == 2027

    # 2. GET /fravaer/feriesaldo without ?year= defaults to 2027.
    vac = client.get(f"/api/v1/companies/{cid}/fravaer/feriesaldo")
    assert vac.status_code == 200, vac.text
    assert vac.json()["year"] == 2027

    # 3. GET /fravaer/oppfolging without ?as_of= defaults to 2027-01-01.
    fup = client.get(f"/api/v1/companies/{cid}/fravaer/oppfolging")
    assert fup.status_code == 200, fup.text
    assert fup.json()["as_of"] == "2027-01-01"

    # 4. GET /vaktplan/uke without ?uke= snaps 2027-01-01 (ISO week 53 of 2026, Mon 2026-12-28).
    roster = client.get(f"/api/v1/companies/{cid}/vaktplan/uke")
    assert roster.status_code == 200, roster.text
    assert roster.json()["week_start"] == date(2026, 12, 28).isoformat()
    assert roster.json()["week_end"] == date(2027, 1, 3).isoformat()

    # 5. HR overview uses Oslo date 2027-01-01 (cert expiring 2026-12-31 is already expired).
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    try:
        emp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte",
            json={"full_name": "Kari Midnatt", "fnr": TENOR_FNR_1},
        )
        assert emp.status_code == 201, emp.text
        emp_id = int(emp.json()["id"])
        cert = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/hr/sertifikater",
            json={
                "employee_id": emp_id,
                "name": "HMS-kurs",
                "expires_at": "2026-12-31",
            },
        )
        assert cert.status_code == 201, cert.text
        hr_ov = client.get(f"/api/v1/companies/{cid}/hr/oversikt")
        assert hr_ov.status_code == 200, hr_ov.text
        assert hr_ov.json()["expired_certificates"] == 1
        assert hr_ov.json()["expiring_certificates_60d"] == 0
    finally:
        get_settings.cache_clear()


def test_ipv6_rate_limit_normalizes_to_64_prefix() -> None:
    """Rotating IPv6 host IDs inside one /64 share one rate-limit key; IPv4 stays exact."""
    assert rate_limit.normalize_rate_limit_ip("2001:db8:abcd:1234::1") == "2001:db8:abcd:1234::/64"
    assert (
        rate_limit.normalize_rate_limit_ip("2001:db8:abcd:1234:dead:beef:cafe:9999")
        == "2001:db8:abcd:1234::/64"
    )
    # Different /64 network gets a distinct bucket.
    assert rate_limit.normalize_rate_limit_ip("2001:db8:abcd:5678::1") == "2001:db8:abcd:5678::/64"
    # IPv4-mapped IPv6 collapses to the canonical IPv4 address.
    assert rate_limit.normalize_rate_limit_ip("::ffff:198.51.100.42") == "198.51.100.42"
    assert rate_limit.normalize_rate_limit_ip("198.51.100.42") == "198.51.100.42"
    # Link-local zone index is stripped safely.
    assert rate_limit.normalize_rate_limit_ip("fe80::1%eth0") == "fe80::/64"
    # Non-IP placeholders pass through safely.
    assert rate_limit.normalize_rate_limit_ip("testclient") == "testclient"
    assert rate_limit.normalize_rate_limit_ip("") == "unknown"


def test_ipv6_rotating_interface_ids_cannot_bypass_login_rate_limit(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Different IPv6 addresses in the same /64 exhaust one login rate-limit bucket."""
    rate_limit.reset_auth_rate_limits()
    monkeypatch.setattr(rate_limit, "_LOGIN_TOTAL_MAX_PER_IP", 2)

    current_ip = ["2001:db8:1111:2222::1"]
    monkeypatch.setattr(rate_limit, "client_ip", lambda _req: current_ip[0])

    # Attempt 1 from ::1 and attempt 2 from ::9999 share 2001:db8:1111:2222::/64.
    r1 = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "nobody@example.no", "password": "wrongpassword123"},
    )
    assert r1.status_code == 401

    current_ip[0] = "2001:db8:1111:2222:1234:5678:9abc:def0"
    r2 = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "nobody@example.no", "password": "wrongpassword123"},
    )
    assert r2.status_code == 401

    # Attempt 3 from yet another host ID in the same /64 is rate-limited (429)!
    current_ip[0] = "2001:db8:1111:2222::ffff"
    r3 = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "nobody@example.no", "password": "wrongpassword123"},
    )
    assert r3.status_code == 429, r3.text
    assert r3.json()["code"] == "auth_rate_limited"

    # A caller in a different /64 is NOT rate-limited.
    current_ip[0] = "2001:db8:1111:3333::1"
    r4 = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "nobody@example.no", "password": "wrongpassword123"},
    )
    assert r4.status_code == 401
