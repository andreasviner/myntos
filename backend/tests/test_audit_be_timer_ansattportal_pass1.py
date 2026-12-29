"""Regression tests for Pass 1 audit of ``be-timer-ansattportal``."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from tests.conftest import register, write

THIS_YEAR = date.today().year


@pytest.fixture(autouse=True)
def _payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _new_client(base_client: TestClient) -> TestClient:
    return TestClient(base_client.app, base_url=str(base_client.base_url))


def _setup_company(owner_client: TestClient, *, email: str, orgnr: str) -> int:
    session = register(
        owner_client,
        email=email,
        full_name="Ola Eier",
        organization_name="Audit Holding AS",
    )
    org_id = int(session["memberships"][0]["organization_id"])
    res = write(
        owner_client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "Audit Timer AS",
            "first_financial_year": THIS_YEAR,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": True,
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


def _invite_ansatt(
    owner_client: TestClient,
    company_id: int,
    *,
    email: str,
    full_name: str,
    employee_id: int | None = None,
    portal: str = "timelister",
) -> tuple[TestClient, int]:
    inv_res = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={
            "email": email,
            "role": "ansatt",
            "full_name": full_name,
            "employee_id": employee_id,
            "portal": portal,
        },
    )
    assert inv_res.status_code == 201, inv_res.text
    parsed = urlparse(inv_res.json()["invite_url"])
    token = parse_qs(parsed.fragment or parsed.query)["token"][0]
    emp_client = _new_client(owner_client)
    reg = register(
        emp_client,
        email=email,
        full_name=full_name,
        organization_name=f"{full_name} privat",
    )
    acc = write(emp_client, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert acc.status_code == 200, acc.text
    return emp_client, int(reg["user"]["id"])


def _create_employee(
    owner_client: TestClient,
    company_id: int,
    *,
    full_name: str,
    fnr: str,
    email: str,
    user_id: int | None = None,
) -> dict[str, Any]:
    res = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte",
        json={
            "full_name": full_name,
            "fnr": fnr,
            "email": email,
        },
    )
    assert res.status_code == 201, res.text
    emp: dict[str, Any] = res.json()
    if user_id is not None:
        linked = write(
            owner_client,
            "PUT",
            f"/api/v1/companies/{company_id}/lonn/ansatte/{emp['id']}/bruker",
            json={"user_id": user_id},
        )
        assert linked.status_code == 200, linked.text
        emp = linked.json()
        assert emp["user_id"] == user_id
    return emp


def _create_project(
    owner_client: TestClient,
    company_id: int,
    *,
    code: str,
    name: str,
    party_id: int | None = None,
    billing_type: str = "timepris",
    fixed_price_amount: str | None = None,
    default_hourly_rate: str = "1000.00",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": code,
        "name": name,
        "default_hourly_rate": default_hourly_rate,
        "billing_type": billing_type,
    }
    if party_id is not None:
        payload["party_id"] = party_id
    if fixed_price_amount is not None:
        payload["fixed_price_amount"] = fixed_price_amount
    res = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/timer/prosjekter",
        json=payload,
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


def test_claim_open_shift_with_dimension_value_and_shift_date_bounds(client: TestClient) -> None:
    """Claiming an open shift with a department dimension must not trigger MissingGreenlet."""
    cid = _setup_company(client, email="owner-shift@audit.no", orgnr="910000004")

    # Create an AVDELING dimension + value
    dim_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVD", "description": "Avdeling"},
    )
    assert dim_res.status_code == 201, dim_res.text
    dim_id = next(int(d["id"]) for d in dim_res.json() if d["code"] == "AVD")
    val_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "10", "description": "Kjøkken"},
    )
    assert val_res.status_code == 201, val_res.text
    dim_val_id = int(next(d for d in val_res.json() if int(d["id"]) == dim_id)["values"][0]["id"])

    emp = _create_employee(
        client,
        cid,
        full_name="Kari Vakt",
        fnr="26829398612",
        email="kari-vakt@audit.no",
    )
    emp_client, _ = _invite_ansatt(
        client,
        cid,
        email="kari-vakt@audit.no",
        full_name="Kari Vakt",
        employee_id=int(emp["id"]),
        portal="ansatt",
    )

    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    sh = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/vaktplan/vakter",
        json={
            "employee_id": None,
            "dimension_value_id": dim_val_id,
            "shift_date": tomorrow,
            "start_time": "08:00",
            "end_time": "16:00",
            "break_minutes": 30,
            "role_label": "Kokk",
        },
    )
    assert sh.status_code == 201, sh.text
    shift_id = int(sh.json()["id"])
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/vaktplan/publiser",
            json={"shift_ids": [shift_id]},
        ).status_code
        == 200
    )

    claimed = write(emp_client, "POST", f"/api/v1/companies/{cid}/ansatt/vakter/{shift_id}/ta")
    assert claimed.status_code == 200, claimed.text
    body = claimed.json()
    assert body["is_mine"] is True
    assert body["is_open"] is False
    assert body["department_label"] == "10 Kjøkken"

    # Extreme date and inverted date range on list_own_shifts return 422, not 500 OverflowError
    overflow_res = emp_client.get(f"/api/v1/companies/{cid}/ansatt/vakter?fra=9999-12-20")
    assert overflow_res.status_code == 422, overflow_res.text

    inverted_res = emp_client.get(
        f"/api/v1/companies/{cid}/ansatt/vakter?fra={THIS_YEAR}-06-10&til={THIS_YEAR}-06-01"
    )
    assert inverted_res.status_code == 422, inverted_res.text


def test_unlinked_entry_cannot_bypass_approved_employee_period(client: TestClient) -> None:
    """Moving, creating, or deleting unlinked entries cannot bypass a linked employee's lock."""
    cid = _setup_company(client, email="owner-lock@audit.no", orgnr="915933149")
    proj = _create_project(client, cid, code="P-LOCK", name="Lås Prosjekt")
    emp_client, emp_uid = _invite_ansatt(
        client, cid, email="kari-lock@audit.no", full_name="Kari Lås"
    )

    # 1. While still a contractor (unlinked), log entry E1 on week 10 Monday
    e1_res = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer",
        json={
            "project_id": proj["id"],
            "worked_on": f"{THIS_YEAR}-03-02",
            "hours": "4.00",
            "activity": "Utvikling",
        },
    )
    assert e1_res.status_code == 201, e1_res.text
    e1_id = int(e1_res.json()["id"])

    # 2. Link Kari to a payroll Employee row and log + approve Week 11 (Mar 9..15)
    emp = _create_employee(
        client,
        cid,
        full_name="Kari Lås",
        fnr="26829398612",
        email="kari-lock@audit.no",
        user_id=emp_uid,
    )
    e2_res = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer",
        json={
            "project_id": proj["id"],
            "worked_on": f"{THIS_YEAR}-03-10",
            "hours": "7.50",
            "activity": "Utvikling",
        },
    )
    assert e2_res.status_code == 201, e2_res.text

    sub = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/perioder",
        json={
            "period_start": f"{THIS_YEAR}-03-09",
            "period_end": f"{THIS_YEAR}-03-15",
        },
    )
    assert sub.status_code == 201, sub.text
    period_id = int(sub.json()["id"])
    app = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/godkjenn",
    )
    assert app.status_code == 200, app.text

    # 3. Attempting to move pre-link unlinked entry E1 INTO the approved week must return 409!
    moved = write(
        emp_client,
        "PATCH",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer/{e1_id}",
        json={"worked_on": f"{THIS_YEAR}-03-11"},
    )
    assert moved.status_code == 409, moved.text
    assert moved.json()["code"] == "timesheet_period_locked"

    # 4. Also verify creating a new entry inside the locked week is refused (409)
    blocked = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer",
        json={
            "project_id": proj["id"],
            "worked_on": f"{THIS_YEAR}-03-12",
            "hours": "1.00",
            "activity": "Ekstra",
        },
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "timesheet_period_locked"
    assert emp["id"] is not None


def test_extreme_decimals_and_out_of_range_dates_return_422(client: TestClient) -> None:
    """Extreme Decimal exponents and pre-1900/overflow dates must return 422, never 500."""
    cid = _setup_company(client, email="owner-bounds@audit.no", orgnr="910000004")
    proj = _create_project(client, cid, code="P-BND", name="Grense Prosjekt")
    emp = _create_employee(
        client,
        cid,
        full_name="Ola Grense",
        fnr="08866995401",
        email="ola-grense@audit.no",
    )

    # duration="1e100" previously crashed hours_to_seconds with InvalidOperation (500)
    r_dur = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": proj["id"],
            "worked_on": f"{THIS_YEAR}-05-05",
            "duration": "1e100",
            "activity": "Test",
        },
    )
    assert r_dur.status_code == 422, r_dur.text

    # Extreme decimal on project default_hourly_rate and budget_hours
    r_proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "P-HUGE",
            "name": "Enormt Prosjekt",
            "default_hourly_rate": "1e50",
        },
    )
    assert r_proj.status_code == 422, r_proj.text

    r_budget = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "P-HBUD",
            "name": "Enormt Budsjett",
            "budget_hours": "100000000.00",
        },
    )
    assert r_budget.status_code == 422, r_budget.text

    # Extreme decimal on flexitime_opening_hours
    r_flex = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/timer/ansatt-innstillinger/{emp['id']}",
        json={"flexitime_opening_hours": "1e30"},
    )
    assert r_flex.status_code == 422, r_flex.text

    # Pre-1583 date on worked_on must be rejected (422) so holidays cannot be poisoned
    r_old = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": proj["id"],
            "worked_on": "1500-01-01",
            "hours": "2.00",
            "activity": "Gammelt",
        },
    )
    assert r_old.status_code == 422, r_old.text

    # Weekly views and copy_previous_week reject extreme dates cleanly with 422
    assert (
        client.get(f"/api/v1/companies/{cid}/timelister/meg/uke?dato=1500-01-01").status_code == 422
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/timelister/meg/uke?dato=9999-12-31").status_code == 422
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/timer/timelister/uke?dato=1500-01-01").status_code
        == 422
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/timer/timelister/team?dato=9999-12-31").status_code
        == 422
    )
    r_copy = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/kopier-forrige-uke",
        json={"target_date": "0001-01-01"},
    )
    assert r_copy.status_code == 422, r_copy.text


def test_pre_link_contractor_stopwatch_pause_resume_stop_and_no_duplicate(
    client: TestClient,
) -> None:
    """Linking an Employee mid-stopwatch must still allow pause/resume/stop and block duplicates."""
    cid = _setup_company(client, email="owner-clk@audit.no", orgnr="910000012")
    proj = _create_project(client, cid, code="P-CLK", name="Klokke Prosjekt")
    emp_client, emp_uid = _invite_ansatt(
        client, cid, email="kari-clk@audit.no", full_name="Kari Klokke"
    )

    started_at = (datetime.now(tz=UTC) - timedelta(hours=1)).isoformat()
    st = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/stempling/start",
        json={
            "project_id": proj["id"],
            "activity": "Konsulent",
            "started_at": started_at,
        },
    )
    assert st.status_code == 201, st.text

    # Now link user to an Employee while stopwatch is running!
    emp = _create_employee(
        client,
        cid,
        full_name="Kari Klokke",
        fnr="26829398612",
        email="kari-clk@audit.no",
        user_id=emp_uid,
    )

    # Starting a second stopwatch must be refused (409 active_clock_exists)
    dup = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/stempling/start",
        json={"project_id": proj["id"], "activity": "Duplikat"},
    )
    assert dup.status_code == 409, dup.text
    assert dup.json()["code"] == "active_clock_exists"

    # Pause, resume, and stop must find and operate on the running pre-link stopwatch
    paused = write(emp_client, "POST", f"/api/v1/companies/{cid}/timelister/meg/stempling/pause")
    assert paused.status_code == 200, paused.text
    assert paused.json()["is_paused"] is True

    resumed = write(
        emp_client, "POST", f"/api/v1/companies/{cid}/timelister/meg/stempling/gjenoppta"
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["is_paused"] is False

    stopped = write(
        emp_client, "POST", f"/api/v1/companies/{cid}/timelister/meg/stempling/stopp", json={}
    )
    assert stopped.status_code == 201, stopped.text
    entry_id = int(stopped.json()["id"])

    # Verify manager view sees the stopped entry linked to the employee
    entries = client.get(
        f"/api/v1/companies/{cid}/timer/registreringer?employee_id={emp['id']}"
    ).json()
    assert any(int(e["id"]) == entry_id for e in entries)


def test_deactivated_project_can_still_be_billed_for_hours_and_akonto(client: TestClient) -> None:
    """Finishing and deactivating a project must not block billing remaining hours or a-konto."""
    cid = _setup_company(client, email="owner-bill@audit.no", orgnr="910000020")
    cust = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Avslutningskunde AS", "orgnr": "915933149"},
    )
    assert cust.status_code == 201, cust.text
    party_id = int(cust.json()["id"])

    # 1. Timepris project: log hours, deactivate, then invoice unbilled hours
    p_time = _create_project(client, cid, code="P-END", name="Avsluttet Time", party_id=party_id)
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/registreringer",
            json={
                "project_id": p_time["id"],
                "worked_on": f"{THIS_YEAR}-04-10",
                "hours": "3.00",
                "activity": "Sluttleveranse",
            },
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/timer/prosjekter/{p_time['id']}",
            json={"active": False},
        ).status_code
        == 200
    )
    billed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{p_time['id']}/fakturer",
        json={},
    )
    assert billed.status_code == 201, billed.text
    assert billed.json()["billed_entry_count"] == 1

    # 2. Fastpris project: deactivate, then issue final a-konto draft
    p_fixed = _create_project(
        client,
        cid,
        code="P-FIXEND",
        name="Avsluttet Fastpris",
        party_id=party_id,
        billing_type="fastpris",
        fixed_price_amount="50000.00",
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/timer/prosjekter/{p_fixed['id']}",
            json={"active": False},
        ).status_code
        == 200
    )
    akonto = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{p_fixed['id']}/akonto-faktura",
        json={"percent": "50.00"},
    )
    assert akonto.status_code == 201, akonto.text
    assert akonto.json()["net_total"] == "25000.00"


def test_straddling_week_locked_flag_is_per_day(client: TestClient) -> None:
    """In a month-straddling week, only entries inside approved dates should report locked=True."""
    cid = _setup_company(client, email="owner-strad@audit.no", orgnr="910000039")
    proj = _create_project(client, cid, code="P-STR", name="Månedsskifte")
    emp = _create_employee(
        client, cid, full_name="Per Skifte", fnr="08866995401", email="per-skifte@audit.no"
    )
    emp_client, _ = _invite_ansatt(
        client,
        cid,
        email="per-skifte@audit.no",
        full_name="Per Skifte",
        employee_id=int(emp["id"]),
    )

    # ISO week 14 of 2026: Mon 2026-03-30 .. Sun 2026-04-05 (straddles March & April)
    mar_entry = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer",
        json={
            "project_id": proj["id"],
            "worked_on": "2026-03-30",
            "hours": "7.50",
            "activity": "Mars",
        },
    )
    assert mar_entry.status_code == 201, mar_entry.text
    mar_id = int(mar_entry.json()["id"])

    apr_entry = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer",
        json={
            "project_id": proj["id"],
            "worked_on": "2026-04-02",
            "hours": "7.50",
            "activity": "April",
        },
    )
    assert apr_entry.status_code == 201, apr_entry.text
    apr_id = int(apr_entry.json()["id"])

    # Submit and approve March only (2026-03-01 .. 2026-03-31)
    mar_sub = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/perioder",
        json={"period_start": "2026-03-01", "period_end": "2026-03-31"},
    )
    assert mar_sub.status_code == 201, mar_sub.text
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/timelister/perioder/{mar_sub.json()['id']}/godkjenn",
        ).status_code
        == 200
    )

    wk1 = emp_client.get(f"/api/v1/companies/{cid}/timelister/meg/uke?dato=2026-03-31").json()
    locked_by_id = {int(e["id"]): bool(e["locked"]) for d in wk1["days"] for e in d["entries"]}
    assert locked_by_id[mar_id] is True
    assert locked_by_id[apr_id] is False

    # Now submit April (innsendt, NOT approved yet): March must STILL stay locked=True!
    apr_sub = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/perioder",
        json={"period_start": "2026-04-01", "period_end": "2026-04-30"},
    )
    assert apr_sub.status_code == 201, apr_sub.text

    wk2 = emp_client.get(f"/api/v1/companies/{cid}/timelister/meg/uke?dato=2026-03-31").json()
    locked_by_id_2 = {int(e["id"]): bool(e["locked"]) for d in wk2["days"] for e in d["entries"]}
    assert locked_by_id_2[mar_id] is True
    assert locked_by_id_2[apr_id] is False


def test_rejected_contractor_period_resubmit_after_link_and_team_settings(
    client: TestClient,
) -> None:
    """Rejected contractor period can be resubmitted after linking, and team view reads settings."""
    cid = _setup_company(client, email="owner-team@audit.no", orgnr="910000047")
    proj = _create_project(client, cid, code="P-TM", name="Team Prosjekt")
    emp_client, emp_uid = _invite_ansatt(
        client, cid, email="kari-team@audit.no", full_name="Kari Team"
    )

    # Log hours as contractor and submit week
    assert (
        write(
            emp_client,
            "POST",
            f"/api/v1/companies/{cid}/timelister/meg/registreringer",
            json={
                "project_id": proj["id"],
                "worked_on": f"{THIS_YEAR}-02-09",
                "hours": "6.00",
                "activity": "Design",
            },
        ).status_code
        == 201
    )
    sub = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/perioder",
        json={"period_start": f"{THIS_YEAR}-02-09", "period_end": f"{THIS_YEAR}-02-15"},
    )
    assert sub.status_code == 201, sub.text
    period_id = int(sub.json()["id"])

    # Manager rejects the contractor period
    rej = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/avvis",
        json={"reason": "Mangler detaljert beskrivelse"},
    )
    assert rej.status_code == 200, rej.text

    # Link Kari to an Employee and save custom normal_hours_per_week = 30.00
    emp = _create_employee(
        client,
        cid,
        full_name="Kari Team",
        fnr="26829398612",
        email="kari-team@audit.no",
        user_id=emp_uid,
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/timer/ansatt-innstillinger/{emp['id']}",
            json={"normal_hours_per_week": "30.00"},
        ).status_code
        == 200
    )

    # Team overview BEFORE resubmission still sees the avvist contractor period + 30.00h setting
    team_before = client.get(
        f"/api/v1/companies/{cid}/timer/timelister/team?dato={THIS_YEAR}-02-10"
    ).json()
    kari_row = next(m for m in team_before["members"] if m["user_id"] == emp_uid)
    assert kari_row["normal_hours_per_week"] == "30.00"
    assert kari_row["period_status"] == "avvist"

    # Kari resubmits the rejected week after employee linking -> promotes & succeeds!
    resub = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/perioder",
        json={"period_start": f"{THIS_YEAR}-02-09", "period_end": f"{THIS_YEAR}-02-15"},
    )
    assert resub.status_code == 201, resub.text
    assert resub.json()["status"] == "innsendt"
    assert resub.json()["hours"]["total_worked_hours"] == "6.00"


def test_attach_receipt_fast_fail_409_and_colleague_404(client: TestClient) -> None:
    """Attaching a receipt to an unbooked own claim fails fast (409); colleague gets 404."""
    cid = _setup_company(client, email="owner-claim@audit.no", orgnr="910000055")
    emp1_client, _ = _invite_ansatt(
        client, cid, email="ansatt1@audit.no", full_name="Ansatt En", portal="ansatt"
    )
    emp2_client, _ = _invite_ansatt(
        client, cid, email="ansatt2@audit.no", full_name="Ansatt To", portal="ansatt"
    )

    created = write(
        emp1_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg",
        json={
            "claim_type": "utlegg",
            "title": "Parkering",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": f"{THIS_YEAR}-03-15",
                    "description": "P-hus",
                    "gross_amount": "120.00",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    claim_id = int(created.json()["id"])

    # Owner of draft claim gets 409 claim_not_bookable immediately
    r_own = write(
        emp1_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg/{claim_id}/vedlegg",
        files={"file": ("kvittering.pdf", b"%PDF-1.4\n", "application/pdf")},
    )
    assert r_own.status_code == 409, r_own.text
    assert r_own.json()["code"] == "claim_not_bookable"

    # Colleague gets 404 travel_claim_not_found (never leaks claim status)
    r_other = write(
        emp2_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg/{claim_id}/vedlegg",
        files={"file": ("kvittering.pdf", b"%PDF-1.4\n", "application/pdf")},
    )
    assert r_other.status_code == 404, r_other.text
    assert r_other.json()["code"] == "travel_claim_not_found"
