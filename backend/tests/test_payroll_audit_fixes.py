"""Regression tests for payroll, A-melding, and timelister audit fixes.

Covers issues #1, #6, #10, #11, #23, #24, #25, and #27.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.amelding import service as amelding_service
from myntos.core.config import get_settings
from myntos.domain.lonn import feriepenger
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding
from tests.conftest import insert_system_user, register, write
from tests.test_amelding import TENOR_FNR_1, TENOR_FNR_2
from tests.test_amelding_api_v1 import _RecordingTokenProvider

# Fixed historical statutory years permanently covered by 2025/2026 tax & AGA tables.
HIST_PREV = 2025
HIST_CURR = 2026


@pytest.fixture(autouse=True)
def _pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _create_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000012",
    name: str = "Revisjon Lønn AS",
    first_year: int = HIST_PREV,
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
            "name": name,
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
            "aga_zone": "1",
            "aga_beregningsregel": "generelleNaeringer",
            "default_feriepenger_rate": "0.1200",
            "otp_rate": "0.0200",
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
    start_date: str = f"{HIST_PREV}-01-01",
    end_date: str | None = None,
    monthly_salary: str = "50000.00",
    salary_type: str = "fastloenn",
    birth_date: str | None = None,
    card: dict[str, Any] | None = None,
) -> int:
    emp_payload: dict[str, Any] = {
        "full_name": full_name,
        "fnr": fnr,
        "employee_number": employee_number,
    }
    if birth_date is not None:
        emp_payload["birth_date"] = birth_date
    emp = write(client, "POST", f"/api/v1/companies/{cid}/lonn/ansatte", json=emp_payload)
    assert emp.status_code == 201, emp.text
    eid = int(emp.json()["id"])
    if card is not None:
        tc = write(
            client, "PUT", f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/skattekort", json=card
        )
        assert tc.status_code == 200, tc.text
    af_payload: dict[str, Any] = {
        "start_date": start_date,
        "monthly_salary": monthly_salary,
        "salary_type": salary_type,
        "occupation_code": "1120105",
    }
    if end_date is not None:
        af_payload["end_date"] = end_date
    af = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/arbeidsforhold",
        json=af_payload,
    )
    assert af.status_code == 201, af.text
    return eid


# --- Bug #1: Prior-year tax cards in January and Feb-Dec --------------------------------


def test_january_and_february_prior_year_tax_card_rules(client: TestClient) -> None:
    """Prior-year frikort takes 50 % + warning in Jan; prosentkort carries over in Jan only."""
    cid = _create_company(client, email="januar-kort@example.no")
    frikort_emp = _add_employee(
        client,
        cid,
        full_name="Frikort Ansatt",
        fnr=TENOR_FNR_1,
        employee_number="1",
        monthly_salary="20000.00",
        card={"skattekort_type": "frikort", "year": HIST_PREV, "frikort_belop": "70000.00"},
    )
    prosent_emp = _add_employee(
        client,
        cid,
        full_name="Prosent Ansatt",
        fnr=TENOR_FNR_2,
        employee_number="2",
        monthly_salary="40000.00",
        card={"skattekort_type": "prosentkort", "year": HIST_PREV, "prosent": "30.00"},
    )

    # 1. December of card year: both cards apply normally with zero year-mismatch warnings.
    dec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": HIST_PREV, "month": 12, "payday": f"{HIST_PREV}-12-20"},
    )
    assert dec.status_code == 200, dec.text
    dec_lines = {int(ln["employee_id"]): ln for ln in dec.json()["lines"]}
    assert dec_lines[frikort_emp]["forskuddstrekk"] == "0.00"
    assert dec_lines[frikort_emp]["skattekort_type"] == "frikort"
    assert dec_lines[prosent_emp]["forskuddstrekk"] == "12000.00"
    assert dec_lines[prosent_emp]["skattekort_type"] == "prosentkort"
    assert not any("skattekort" in w.lower() for w in dec.json()["warnings"])

    # 2. January of next year:
    #    - Prior-year frikort MUST NOT give 0 kr tax: falls back to 50 % (10 000 kr) + warning.
    #    - Prior-year prosentkort carries over temporarily in January (30 % = 12 000 kr) + warning.
    jan = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": HIST_CURR, "month": 1, "payday": f"{HIST_CURR}-01-25"},
    )
    assert jan.status_code == 200, jan.text
    jan_body = jan.json()
    jan_lines = {int(ln["employee_id"]): ln for ln in jan_body["lines"]}
    assert jan_lines[frikort_emp]["forskuddstrekk"] == "10000.00"
    assert jan_lines[frikort_emp]["skattekort_type"] == "mangler"
    assert jan_lines[prosent_emp]["forskuddstrekk"] == "12000.00"
    assert jan_lines[prosent_emp]["skattekort_type"] == "prosentkort"
    assert any(
        "Frikort Ansatt" in w and "frikort" in w.lower() and "50 %" in w
        for w in jan_body["warnings"]
    )
    assert any("Prosent Ansatt" in w and "midlertidig i januar" in w for w in jan_body["warnings"])

    # 3. February of next year: neither prior-year card is valid -> both take 50 % + warning.
    feb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": HIST_CURR, "month": 2, "payday": f"{HIST_CURR}-02-25"},
    )
    assert feb.status_code == 200, feb.text
    feb_body = feb.json()
    feb_lines = {int(ln["employee_id"]): ln for ln in feb_body["lines"]}
    assert feb_lines[frikort_emp]["forskuddstrekk"] == "10000.00"
    assert feb_lines[frikort_emp]["skattekort_type"] == "mangler"
    assert feb_lines[prosent_emp]["forskuddstrekk"] == "20000.00"
    assert feb_lines[prosent_emp]["skattekort_type"] == "mangler"
    assert any("Prosent Ansatt" in w and "50 %" in w for w in feb_body["warnings"])


# --- Bug #6: Prevent duplicate ordinary payroll runs in the same month ------------------


def test_duplicate_payroll_run_blocked_by_default_and_extra_run_allowed(
    client: TestClient,
) -> None:
    """Preview warns and creation/posting block accidental duplicate monthly runs."""
    cid = _create_company(client, email="dobbel-lonn@example.no")
    emp_id = _add_employee(
        client,
        cid,
        full_name="Ola Fastlønn",
        fnr=TENOR_FNR_1,
        card={"skattekort_type": "prosentkort", "year": HIST_CURR, "prosent": "30.00"},
    )
    run_body = {"year": HIST_CURR, "month": 3, "payday": f"{HIST_CURR}-03-25"}

    # 1. Create draft 1 -> trying to create a second draft for March fails 409 by default.
    d1 = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer", json=run_body)
    assert d1.status_code == 201, d1.text
    run1_id = int(d1.json()["id"])

    d2_draft_blocked = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer", json=run_body
    )
    assert d2_draft_blocked.status_code == 409, d2_draft_blocked.text
    assert d2_draft_blocked.json()["code"] == "payroll_run_conflict"

    # Preview warns while draft exists.
    prev_while_draft = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis", json=run_body
    )
    assert prev_while_draft.status_code == 200
    assert any("utkast" in w.lower() for w in prev_while_draft.json()["warnings"])

    # 2. Post run 1 -> preview warns about existing posted run, and creating run 2 fails 409.
    p1 = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run1_id}/bokfor")
    assert p1.status_code == 200, p1.text

    prev_after_post = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis", json=run_body
    )
    assert prev_after_post.status_code == 200
    assert any("allerede en bokført lønnskjøring" in w for w in prev_after_post.json()["warnings"])

    d2_post_blocked = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer", json=run_body
    )
    assert d2_post_blocked.status_code == 409, d2_post_blocked.text
    assert d2_post_blocked.json()["code"] == "payroll_run_conflict"

    # 3. Legitimate extra bonus run (allow_duplicate=True, base_salary=0) creates AND posts cleanly.
    bonus_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            **run_body,
            "allow_duplicate": True,
            "overrides": [{"employee_id": emp_id, "base_salary": "0.00", "bonus": "10000.00"}],
        },
    )
    assert bonus_draft.status_code == 201, bonus_draft.text
    bonus_id = int(bonus_draft.json()["id"])
    bonus_post = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{bonus_id}/bokfor")
    assert bonus_post.status_code == 200, bonus_post.text
    assert bonus_post.json()["total_gross"] == "10000.00"

    # 4. Creating an explicit duplicate draft WITH base_salary > 0 still blocks posting
    #    unless allow_duplicate=True is also confirmed on /bokfor.
    dup_base = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={**run_body, "allow_duplicate": True},
    )
    assert dup_base.status_code == 201, dup_base.text
    dup_base_id = int(dup_base.json()["id"])
    post_blocked = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{dup_base_id}/bokfor"
    )
    assert post_blocked.status_code == 409, post_blocked.text
    assert post_blocked.json()["code"] == "payroll_run_conflict"

    # Clean up unposted draft, reverse run 1 & bonus, and verify replacement works without flag.
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/lonn/kjoringer/{dup_base_id}").status_code
        == 204
    )
    for rid in (run1_id, bonus_id):
        rev = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer/{rid}/reverser",
            json={"reason": "Korreksjon av mars-lønn"},
        )
        assert rev.status_code == 200, rev.text
    replacement = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer", json=run_body)
    assert replacement.status_code == 201, replacement.text


# --- Bug #10: A-melding sent twice links erstatterMeldingsId even before A03 ------------


def test_amelding_sent_twice_before_a03_sets_erstatter_meldings_id(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resending A-melding while prior submission is still ``sendt`` links erstatterMeldingsId."""
    cid = _create_company(client, email="amelding-dobbel@example.no")
    _add_employee(
        client,
        cid,
        full_name="Kari Melding",
        fnr=TENOR_FNR_1,
        card={"skattekort_type": "prosentkort", "year": HIST_CURR, "prosent": "30.00"},
    )
    d = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": HIST_CURR, "month": 3, "payday": f"{HIST_CURR}-03-25"},
    )
    assert d.status_code == 201, d.text
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{d.json()['id']}/bokfor"
        ).status_code
        == 200
    )

    insert_system_user(client, cid, resources=(systemregister.AMELDING_RESOURCE,))
    monkeypatch.setenv("SKATTEETATEN_AMELDING_API_BASE_URL", "https://amelding.test")
    get_settings.cache_clear()
    monkeypatch.setattr(amelding_service, "is_amelding_available", lambda _cfg=None: True)
    monkeypatch.setattr(amelding_service, "get_token_provider", _RecordingTokenProvider)

    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        lev = body["leveranse"]
        sent.append(
            {
                "meldingsId": lev.get("meldingsId"),
                "erstatterMeldingsId": lev.get("erstatterMeldingsId"),
            }
        )
        return httpx.Response(
            200,
            json={
                "dialogId": "019c27bc-1111-7222-8333-444444444444",
                "forsendelseId": f"019e1686-1111-7222-8333-55555555555{len(sent)}",
                "meldingsId": lev.get("meldingsId"),
            },
        )

    monkeypatch.setattr(
        ske_amelding,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/send",
        json={"year": HIST_CURR, "month": 3},
    )
    assert r1.status_code == 201, r1.text
    assert r1.json()["status"] == "sendt"
    assert r1.json()["is_replacement"] is False

    # Send a second time BEFORE polling A03 (first row is still status="sendt"):
    # MUST link erstatterMeldingsId to the first submission's meldingsId!
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/send",
        json={"year": HIST_CURR, "month": 3},
    )
    assert r2.status_code == 201, r2.text
    assert r2.json()["is_replacement"] is True
    assert len(sent) == 2
    assert sent[0]["erstatterMeldingsId"] is None
    assert sent[1]["erstatterMeldingsId"] == sent[0]["meldingsId"]
    assert sent[1]["meldingsId"] != sent[0]["meldingsId"]

    # Manual XML download after a ``sendt`` submission also carries erstatterMeldingsId.
    xml_resp = client.get(
        f"/api/v1/companies/{cid}/amelding/xml", params={"year": HIST_CURR, "month": 3}
    )
    assert xml_resp.status_code == 200, xml_resp.text
    assert f"<erstatterMeldingsId>{sent[1]['meldingsId']}</erstatterMeldingsId>".encode() in (
        xml_resp.content
    )
    get_settings.cache_clear()


# --- Bug #11: Two June drafts cannot both pay out the same holiday pay -----------------


def test_two_june_drafts_cannot_double_pay_holiday_pay(client: TestClient) -> None:
    """Even if two June drafts exist before either posts, the second refuses double payout."""
    cid = _create_company(client, email="juni-dobbel@example.no")
    eid = _add_employee(
        client,
        cid,
        full_name="Ola Ferie",
        fnr=TENOR_FNR_1,
        card={"skattekort_type": "prosentkort", "year": HIST_CURR, "prosent": "30.00"},
    )
    june_payload: dict[str, Any] = {
        "year": HIST_CURR,
        "month": 6,
        "payday": f"{HIST_CURR}-06-25",
        "is_june_settlement": True,
        "overrides": [
            {
                "employee_id": eid,
                "base_salary": "50000.00",
                "vacation_deduction": "50000.00",
                "holiday_pay_payout": "60000.00",
            }
        ],
    }

    # Draft 1 succeeds; accidental Draft 2 without allow_duplicate is already blocked.
    d1 = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer", json=june_payload)
    assert d1.status_code == 201, d1.text
    d2_default = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer", json=june_payload)
    assert d2_default.status_code == 409

    # Even if a second draft IS created with allow_duplicate=True before Draft 1 posts,
    # posting Draft 2 MUST be refused (even with allow_duplicate=True on /bokfor!).
    d2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={**june_payload, "allow_duplicate": True},
    )
    assert d2.status_code == 201, d2.text

    p1 = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{d1.json()['id']}/bokfor")
    assert p1.status_code == 200, p1.text

    p2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{d2.json()['id']}/bokfor",
        json={"allow_duplicate": True},
    )
    assert p2.status_code == 409, p2.text
    assert p2.json()["code"] == "payroll_run_conflict"
    assert "feriepenger" in p2.json()["detail"].lower()
    assert "allerede utbetalt" in p2.json()["detail"].lower()


# --- Bug #23: Mid-month start / end proration + clear warning --------------------------


def test_mid_month_start_and_end_prorates_salary_with_warning(client: TestClient) -> None:
    """Employees starting or leaving mid-month are prorated by calendar days with a warning."""
    cid = _create_company(client, email="delmaned-audit@example.no")
    starter_id = _add_employee(
        client,
        cid,
        full_name="Maren Starter",
        fnr=TENOR_FNR_1,
        employee_number="1",
        start_date=f"{HIST_CURR}-03-16",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": HIST_CURR, "prosent": "30.00"},
    )
    leaver_id = _add_employee(
        client,
        cid,
        full_name="Per Slutter",
        fnr=TENOR_FNR_2,
        employee_number="2",
        start_date=f"{HIST_CURR}-01-01",
        end_date=f"{HIST_CURR}-03-15",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": HIST_CURR, "prosent": "30.00"},
    )

    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": HIST_CURR, "month": 3, "payday": f"{HIST_CURR}-03-25"},
    )
    assert prev.status_code == 200, prev.text
    body = prev.json()
    by_emp = {int(ln["employee_id"]): ln for ln in body["lines"]}
    # March has 31 days: Mar 16..31 = 16/31 -> 25 806.45 kr; Mar 1..15 = 15/31 -> 24 193.55 kr.
    assert Decimal(by_emp[starter_id]["base_salary"]) == Decimal("25806.45")
    assert Decimal(by_emp[leaver_id]["base_salary"]) == Decimal("24193.55")
    assert Decimal(body["total_gross"]) == Decimal("50000.00")
    assert any(
        "Maren Starter" in w and "startet midt i måneden" in w and "16 av 31" in w
        for w in body["warnings"]
    )
    assert any(
        "Per Slutter" in w and "sluttet midt i måneden" in w and "15 av 31" in w
        for w in body["warnings"]
    )

    # Explicit base_salary override is respected without overriding user input.
    prev_ov = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={
            "year": HIST_CURR,
            "month": 3,
            "payday": f"{HIST_CURR}-03-25",
            "overrides": [{"employee_id": starter_id, "base_salary": "27000.00"}],
        },
    )
    assert prev_ov.status_code == 200, prev_ov.text
    ov_by_emp = {int(ln["employee_id"]): ln for ln in prev_ov.json()["lines"]}
    assert Decimal(ov_by_emp[starter_id]["base_salary"]) == Decimal("27000.00")


# --- Bug #24: Former employees with unpaid holiday pay in June settlement --------------


def test_june_settlement_includes_leavers_with_balance_and_warns_without_balance(
    client: TestClient,
) -> None:
    """Leavers owed holiday pay are included in June; leavers without accrual get warned."""
    # Scenario A: Leaver accrued holiday pay in HIST_PREV, left in March HIST_CURR, inactive.
    cid_a = _create_company(client, email="sluttet-med-saldo@example.no", orgnr="910000012")
    active_id = _add_employee(
        client,
        cid_a,
        full_name="Aktiv Ansatt",
        fnr=TENOR_FNR_1,
        employee_number="1",
        start_date=f"{HIST_PREV}-01-01",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": HIST_PREV, "prosent": "30.00"},
    )
    leaver_id = _add_employee(
        client,
        cid_a,
        full_name="Sluttet Med Saldo",
        fnr=TENOR_FNR_2,
        employee_number="2",
        start_date=f"{HIST_PREV}-01-01",
        end_date=f"{HIST_CURR}-03-31",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": HIST_PREV, "prosent": "30.00"},
    )
    nov = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/lonn/kjoringer",
        json={"year": HIST_PREV, "month": 11, "payday": f"{HIST_PREV}-11-25"},
    )
    assert nov.status_code == 201, nov.text
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid_a}/lonn/kjoringer/{nov.json()['id']}/bokfor"
        ).status_code
        == 200
    )

    # Mark leaver as inactive as employers commonly do after end_date.
    deact = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid_a}/lonn/ansatte/{leaver_id}",
        json={"is_active": False},
    )
    assert deact.status_code == 200, deact.text

    june_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/lonn/kjoringer/forhandsvis",
        json={
            "year": HIST_CURR,
            "month": 6,
            "payday": f"{HIST_CURR}-06-25",
            "is_june_settlement": True,
        },
    )
    assert june_a.status_code == 200, june_a.text
    body_a = june_a.json()
    lines_a = {int(ln["employee_id"]): ln for ln in body_a["lines"]}
    assert active_id in lines_a
    assert leaver_id in lines_a
    # Leaver gets 0 base salary, 0 vacation deduction, and 12 % of 50 000 = 6 000 kr holiday pay!
    assert lines_a[leaver_id]["base_salary"] == "0.00"
    assert lines_a[leaver_id]["vacation_deduction"] == "0.00"
    assert lines_a[leaver_id]["holiday_pay_payout"] == "6000.00"
    assert lines_a[leaver_id]["net_pay"] == "6000.00"
    assert any(
        "Sluttet Med Saldo" in w and "utestående feriepenger" in w for w in body_a["warnings"]
    )

    # Scenario B: Leaver left before June with NO prior-year runs in Myntos -> explicit warning!
    cid_b = _create_company(client, email="sluttet-uten-saldo@example.no", orgnr="910000047")
    _add_employee(
        client,
        cid_b,
        full_name="Aktiv B",
        fnr=TENOR_FNR_1,
        employee_number="1",
        start_date=f"{HIST_CURR}-01-01",
    )
    _add_employee(
        client,
        cid_b,
        full_name="Sluttet Uten Saldo",
        fnr=TENOR_FNR_2,
        employee_number="2",
        start_date=f"{HIST_CURR}-01-01",
        end_date=f"{HIST_CURR}-03-31",
    )
    june_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/lonn/kjoringer/forhandsvis",
        json={
            "year": HIST_CURR,
            "month": 6,
            "payday": f"{HIST_CURR}-06-25",
            "is_june_settlement": True,
        },
    )
    assert june_b.status_code == 200, june_b.text
    assert any(
        "Sluttet Uten Saldo" in w and f"{HIST_CURR}-03-31" in w and "feriepenger" in w
        for w in june_b.json()["warnings"]
    )


# --- Bug #25: Over-60 holiday pay supplement starts in earning year turning 59 ---------


def test_over_60_feriepenger_supplement_accrues_in_earning_year_turning_59(
    client: TestClient,
) -> None:
    """Employee born 1967 turns 59 in 2026 (60 in 2027) -> earns +2.3 % in 2026 up to 6G."""
    # Unit check on 6G cap in 2026 for someone born 1967 (turns 59 in 2026).
    rate = feriepenger.effective_feriepenger_rate(
        Decimal("0.1200"), birth_date=date(1967, 11, 20), year=2026
    )
    assert rate == Decimal("0.1430")
    cap_res = feriepenger.compute_feriepenger_accrual(
        Decimal("100000.00"),
        rate=rate,
        ytd_feriepenger_basis=Decimal("800000.00"),
        year=2026,
    )
    assert cap_res.supplement_basis_used == Decimal("19294.00")
    assert cap_res.base_amount == Decimal("12000.00")
    assert cap_res.supplement_amount == Decimal("443.76")

    # End-to-end payroll preview in 2026 for employee born 1967 vs 1968.
    cid = _create_company(client, email="ferie59@example.no")
    e59 = _add_employee(
        client,
        cid,
        full_name="Født 1967",
        fnr=TENOR_FNR_1,
        employee_number="1",
        start_date="2026-01-01",
        birth_date="1967-08-10",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    e58 = _add_employee(
        client,
        cid,
        full_name="Født 1968",
        fnr=TENOR_FNR_2,
        employee_number="2",
        start_date="2026-01-01",
        birth_date="1968-08-10",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2026, "month": 4, "payday": "2026-04-25"},
    )
    assert prev.status_code == 200, prev.text
    lines = {int(ln["employee_id"]): ln for ln in prev.json()["lines"]}
    assert lines[e59]["feriepenger_rate"] == "0.1430"
    assert lines[e59]["feriepenger_accrued"] == "7150.00"
    assert lines[e58]["feriepenger_rate"] == "0.1200"
    assert lines[e58]["feriepenger_accrued"] == "6000.00"


# --- Bugs #6 (timelister transfer) & #27 (preserve tax overrides + unlock on delete) ---


def test_timesheet_transfer_reuses_draft_preserves_tax_overrides_and_unlocks_on_delete(
    client: TestClient,
) -> None:
    """Repeated transfers reuse one draft, keep tax overrides, and draft delete unlocks hours."""
    cid = _create_company(client, email="timeliste-lonn-audit@example.no")
    emp1 = _add_employee(
        client,
        cid,
        full_name="Kari Fastlønn",
        fnr=TENOR_FNR_1,
        employee_number="1",
        start_date=f"{HIST_CURR}-01-01",
        monthly_salary="65000.00",
        card={"skattekort_type": "prosentkort", "year": HIST_CURR, "prosent": "30.00"},
    )
    emp2 = _add_employee(
        client,
        cid,
        full_name="Ola Fastlønn",
        fnr=TENOR_FNR_2,
        employee_number="2",
        start_date=f"{HIST_CURR}-01-01",
        monthly_salary="65000.00",
        card={"skattekort_type": "prosentkort", "year": HIST_CURR, "prosent": "30.00"},
    )

    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": "P1", "name": "Prosjekt 1", "default_hourly_rate": "1000.00"},
    )
    assert proj.status_code == 201, proj.text
    proj_id = int(proj.json()["id"])

    # Create a May draft with explicit manual tax overrides on emp1 (extra + target on emp2).
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": HIST_CURR,
            "month": 5,
            "payday": f"{HIST_CURR}-05-25",
            "overrides": [
                {"employee_id": emp1, "extra_tax_amount": "1500.00"},
                {"employee_id": emp2, "target_forskuddstrekk": "25000.00"},
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    run_id = int(draft.json()["id"])

    # Submit & approve overtime periods for BOTH employees in May.
    def _approve_overtime(eid: int, day: str, start: str, end: str) -> int:
        entry = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/registreringer",
            json={
                "project_id": proj_id,
                "employee_id": eid,
                "worked_on": day,
                "hours": "4.00",
                "entry_kind": "overtid_50",
                "activity": "Overtid",
            },
        )
        assert entry.status_code == 201, entry.text
        sub = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/timelister/perioder",
            json={"employee_id": eid, "period_start": start, "period_end": end},
        )
        assert sub.status_code == 201, sub.text
        pid = int(sub.json()["id"])
        app = write(
            client, "POST", f"/api/v1/companies/{cid}/timer/timelister/perioder/{pid}/godkjenn"
        )
        assert app.status_code == 200, app.text
        return pid

    p1 = _approve_overtime(emp1, f"{HIST_CURR}-05-05", f"{HIST_CURR}-05-04", f"{HIST_CURR}-05-10")
    p2 = _approve_overtime(emp2, f"{HIST_CURR}-05-12", f"{HIST_CURR}-05-11", f"{HIST_CURR}-05-17")

    # Transfer BOTH periods with empty body {} (just like timelister.myntos.no «Overfør til lønn»).
    # Both MUST reuse the existing May draft (no duplicate runs, no doubled monthly salaries)!
    tr1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{p1}/overfor-lonn",
        json={},
    )
    assert tr1.status_code == 200, tr1.text
    assert tr1.json()["payroll_run_id"] == run_id
    assert tr1.json()["created_new_draft"] is False

    tr2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{p2}/overfor-lonn",
        json={},
    )
    assert tr2.status_code == 200, tr2.text
    assert tr2.json()["payroll_run_id"] == run_id
    assert tr2.json()["created_new_draft"] is False

    # Still only ONE May payroll run, AND both manual tax overrides are preserved intact!
    runs = client.get(f"/api/v1/companies/{cid}/lonn/kjoringer").json()
    assert len(runs) == 1
    lines = {int(ln["employee_id"]): ln for ln in runs[0]["lines"]}
    # Gross = 65 000 + 2 400 = 67 400 -> 30 % statutory = 20 220.
    # emp1 keeps extra_tax_override_amount = 1 500 -> forskuddstrekk = 21 720.
    assert lines[emp1]["gross_salary"] == "67400.00"
    assert lines[emp1]["extra_tax_override_amount"] == "1500.00"
    assert lines[emp1]["extra_forskuddstrekk"] == "1500.00"
    assert lines[emp1]["forskuddstrekk"] == "21720.00"
    # emp2 keeps target_forskuddstrekk_override = 25 000 -> forskuddstrekk = 25 000.
    assert lines[emp2]["gross_salary"] == "67400.00"
    assert lines[emp2]["target_forskuddstrekk_override"] == "25000.00"
    assert lines[emp2]["forskuddstrekk"] == "25000.00"
    assert lines[emp2]["extra_forskuddstrekk"] == "4780.00"

    # Deleting the draft payroll run MUST unlock both timesheet periods and entries!
    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}")
    assert deleted.status_code == 204, deleted.text

    periods = {
        int(p["id"]): p
        for p in client.get(f"/api/v1/companies/{cid}/timer/timelister/perioder").json()
    }
    assert periods[p1]["status"] == "godkjent"
    assert periods[p1]["payroll_run_id"] is None
    assert periods[p2]["status"] == "godkjent"
    assert periods[p2]["payroll_run_id"] is None

    # Entries are unlocked (payroll_run_id is None) and periods can be re-transferred cleanly!
    entries = client.get(f"/api/v1/companies/{cid}/timer/registreringer").json()
    assert all(e["payroll_run_id"] is None for e in entries)

    tr1_again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{p1}/overfor-lonn",
        json={},
    )
    assert tr1_again.status_code == 200, tr1_again.text
    assert tr1_again.json()["created_new_draft"] is True
    new_run_id = int(tr1_again.json()["payroll_run_id"])

    tr2_again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{p2}/overfor-lonn",
        json={},
    )
    assert tr2_again.status_code == 200, tr2_again.text
    assert tr2_again.json()["created_new_draft"] is False
    assert tr2_again.json()["payroll_run_id"] == new_run_id
    assert len(client.get(f"/api/v1/companies/{cid}/lonn/kjoringer").json()) == 1


def test_timesheet_transfer_after_posted_month_creates_zero_base_supplementary_draft(
    client: TestClient,
) -> None:
    """Transferring late overtime after a month is posted never duplicates fixed monthly salary."""
    cid = _create_company(client, email="etterslep-timer@example.no")
    emp1 = _add_employee(
        client,
        cid,
        full_name="Kari Etterslep",
        fnr=TENOR_FNR_1,
        employee_number="1",
        start_date=f"{HIST_CURR}-01-01",
        monthly_salary="65000.00",
        card={"skattekort_type": "prosentkort", "year": HIST_CURR, "prosent": "30.00"},
    )
    emp2 = _add_employee(
        client,
        cid,
        full_name="Ola Etterslep",
        fnr=TENOR_FNR_2,
        employee_number="2",
        start_date=f"{HIST_CURR}-01-01",
        monthly_salary="65000.00",
        card={"skattekort_type": "prosentkort", "year": HIST_CURR, "prosent": "30.00"},
    )

    # Post ordinary May payroll for both employees.
    may = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": HIST_CURR, "month": 5, "payday": f"{HIST_CURR}-05-25"},
    )
    assert may.status_code == 201, may.text
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{may.json()['id']}/bokfor"
        ).status_code
        == 200
    )

    proj_id = int(
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/prosjekter",
            json={"code": "P2", "name": "Prosjekt 2", "default_hourly_rate": "1000.00"},
        ).json()["id"]
    )
    for eid, day in ((emp1, f"{HIST_CURR}-05-28"), (emp2, f"{HIST_CURR}-05-29")):
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/timer/registreringer",
                json={
                    "project_id": proj_id,
                    "employee_id": eid,
                    "worked_on": day,
                    "hours": "2.00",
                    "entry_kind": "overtid_50",
                    "activity": "Overtid",
                },
            ).status_code
            == 201
        )
    p1 = int(
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/timelister/perioder",
            json={
                "employee_id": emp1,
                "period_start": f"{HIST_CURR}-05-25",
                "period_end": f"{HIST_CURR}-05-31",
            },
        ).json()["id"]
    )
    p2 = int(
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/timelister/perioder",
            json={
                "employee_id": emp2,
                "period_start": f"{HIST_CURR}-05-25",
                "period_end": f"{HIST_CURR}-05-31",
            },
        ).json()["id"]
    )
    for pid in (p1, p2):
        assert (
            write(
                client, "POST", f"/api/v1/companies/{cid}/timer/timelister/perioder/{pid}/godkjenn"
            ).status_code
            == 200
        )

    t1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{p1}/overfor-lonn",
        json={},
    )
    assert t1.status_code == 200, t1.text
    supp_id = int(t1.json()["payroll_run_id"])
    assert t1.json()["created_new_draft"] is True

    t2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{p2}/overfor-lonn",
        json={},
    )
    assert t2.status_code == 200, t2.text
    assert int(t2.json()["payroll_run_id"]) == supp_id
    assert t2.json()["created_new_draft"] is False

    supp = client.get(f"/api/v1/companies/{cid}/lonn/kjoringer/{supp_id}").json()
    # Only 2h * 600 = 1 200 kr overtime each -> 2 400 kr total, ZERO duplicate fixed salary!
    assert supp["total_gross"] == "2400.00"
    assert all(ln["base_salary"] == "0.00" for ln in supp["lines"])
    # And the supplementary overtime draft posts cleanly!
    post_supp = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{supp_id}/bokfor")
    assert post_supp.status_code == 200, post_supp.text
