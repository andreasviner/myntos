"""Comprehensive tests for Batch 1C: employee timelister, stempling, approval, payroll transfer
and full project accounting (prosjektregnskap, WIP, profitability, CSV export, a-konto).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.timer import models as timer_models
from tests.conftest import agent_header, register, write

THIS_YEAR = utc_now().year
ORGNR_A = "910000004"
ORGNR_B = "910000012"
CUSTOMER_ORGNR = "915933149"
TENOR_FNR_1 = "26829398612"
TENOR_FNR_2 = "08866995401"


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    from myntos.core.config import get_settings

    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORGNR_A,
    name: str = "Prosjekt AS",
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email, full_name="Kari Leder")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": THIS_YEAR,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert created.status_code == 201, created.text
    return session, created.json()


def _create_customer(client: TestClient, company_id: int, name: str = "Kunde AS") -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": "kunde",
            "name": name,
            "orgnr": CUSTOMER_ORGNR,
            "address_line": "Kundegata 10",
            "postal_code": "0150",
            "city": "Oslo",
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _create_employee_with_employment(
    client: TestClient,
    company_id: int,
    *,
    full_name: str = "Ola Utvikler",
    fnr: str = TENOR_FNR_1,
    monthly_salary: str = "55000.00",
    salary_type: str = "fastloenn",
) -> dict[str, Any]:
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte",
        json={"full_name": full_name, "fnr": fnr, "employee_number": "101"},
    )
    assert emp.status_code == 201, emp.text
    emp_body: dict[str, Any] = emp.json()
    emp_id = emp_body["id"]

    card = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/lonn/ansatte/{emp_id}/skattekort",
        json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "30.00"},
    )
    assert card.status_code == 200, card.text

    af = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={
            "start_date": f"{THIS_YEAR}-01-01",
            "monthly_salary": monthly_salary,
            "hours_per_week": "37.50",
            "salary_type": salary_type,
        },
    )
    assert af.status_code == 201, af.text
    return emp_body


def _create_project(
    client: TestClient,
    company_id: int,
    **kwargs: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "Standardprosjekt",
        "default_hourly_rate": "1200.00",
        "default_tax_code": "3",
    }
    payload.update(kwargs)
    resp = write(client, "POST", f"/api/v1/companies/{company_id}/timer/prosjekter", json=payload)
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


# --- 1. Schema guardrail: PostgreSQL 63-byte limit & GDPR SET NULL -------------------


def test_timer_models_respect_pg_63_byte_limit_and_gdpr_user_fks() -> None:
    timer_tables = {
        timer_models.Project.__tablename__,
        timer_models.TimeEntry.__tablename__,
        timer_models.ProjectRebillExpense.__tablename__,
        timer_models.EmployeeTimeSettings.__tablename__,
        timer_models.ActiveClockIn.__tablename__,
        timer_models.TimesheetPeriod.__tablename__,
        timer_models.ProjectMilestoneInvoice.__tablename__,
    }
    for table_name in timer_tables:
        table = Base.metadata.tables[table_name]
        assert len(table.name) <= 63
        for constraint in table.constraints:
            if isinstance(constraint.name, str):
                assert len(constraint.name) <= 63, f"{table_name}: {constraint.name}"
        for idx in table.indexes:
            if isinstance(idx.name, str):
                assert len(idx.name) <= 63, f"{table_name}: {idx.name}"
        for fk in table.foreign_keys:
            if fk.column.table.name == "app_user":
                assert fk.parent.nullable, f"{table_name}.{fk.parent.name} must be nullable"
                assert fk.ondelete == "SET NULL", (
                    f"{table_name}.{fk.parent.name} must use ON DELETE SET NULL"
                )


# --- 2. Employee settings & live stempling (clock-in / clock-out) --------------------


def test_employee_settings_and_live_stempling_with_breaks(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    _, company = _setup_company(client, email="stempling@example.no")
    cid = company["id"]
    emp = _create_employee_with_employment(client, cid)
    emp_id = emp["id"]
    proj = _create_project(client, cid, code="ST-1", name="Stemplingprosjekt")

    # Default settings before persistence inherit 37.50 h/week from employment.
    default_s = client.get(f"/api/v1/companies/{cid}/timer/ansatt-innstillinger/{emp_id}")
    assert default_s.status_code == 200, default_s.text
    assert default_s.json()["normal_hours_per_week"] == "37.50"
    assert default_s.json()["internal_cost_rate"] == "0.00"
    assert default_s.json()["is_persisted"] is False

    # Upsert custom rates & opening flexitime.
    saved_s = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/timer/ansatt-innstillinger/{emp_id}",
        json={
            "normal_hours_per_week": "37.50",
            "internal_cost_rate": "620.00",
            "hourly_wage_rate": "350.00",
            "overtime_50_rate": "525.00",
            "overtime_100_rate": "700.00",
            "flexitime_opening_hours": "4.50",
        },
    )
    assert saved_s.status_code == 200, saved_s.text
    assert saved_s.json()["is_persisted"] is True
    assert saved_s.json()["internal_cost_rate"] == "620.00"
    assert saved_s.json()["flexitime_opening_hours"] == "4.50"

    # Initially no active clock.
    idle = client.get(f"/api/v1/companies/{cid}/timer/stempling?employee_id={emp_id}")
    assert idle.status_code == 200
    assert idle.json()["clock"] is None

    # Stopping when no clock is active returns 404 active_clock_not_found.
    no_stop = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/stempling/stopp",
        json={"employee_id": emp_id},
    )
    assert no_stop.status_code == 404
    assert no_stop.json()["code"] == "active_clock_not_found"

    # Start clock at explicit timestamp (08:00 UTC = 10:00 Oslo CEST).
    t_start = datetime(THIS_YEAR, 5, 4, 8, 0, 0, tzinfo=UTC)
    started = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/stempling/start",
        json={
            "project_id": proj["id"],
            "employee_id": emp_id,
            "activity": "Utvikling",
            "description": "Backend API",
            "entry_kind": "normal",
            "started_at": t_start.isoformat(),
        },
    )
    assert started.status_code == 201, started.text
    assert started.json()["project_code"] == "ST-1"

    # Starting a second clock for same employee refuses with 409 active_clock_exists.
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/stempling/start",
        json={
            "project_id": proj["id"],
            "employee_id": emp_id,
            "activity": "Møte",
        },
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "active_clock_exists"

    # Pause exceeding elapsed duration is rejected with 422.
    bad_break = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/stempling/stopp",
        json={
            "employee_id": emp_id,
            "ended_at": datetime(THIS_YEAR, 5, 4, 9, 0, 0, tzinfo=UTC).isoformat(),
            "break_minutes": 60,
        },
    )
    assert bad_break.status_code == 422
    assert bad_break.json()["code"] == "invalid_timer_data"

    # Stop at 12:15 UTC (4h 15m elapsed) minus 30 min break = exact 3.75 hours!
    t_end = datetime(THIS_YEAR, 5, 4, 12, 15, 0, tzinfo=UTC)
    stopped = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/stempling/stopp",
        json={
            "employee_id": emp_id,
            "ended_at": t_end.isoformat(),
            "break_minutes": 30,
        },
    )
    assert stopped.status_code == 201, stopped.text
    entry = stopped.json()
    assert entry["hours"] == "3.75"
    assert entry["break_minutes"] == 30
    assert entry["worked_on"] == f"{THIS_YEAR}-05-04"
    assert entry["employee_id"] == emp_id
    assert entry["employee_name"] == "Ola Utvikler"
    assert entry["entry_kind"] == "normal"

    # Active clock is now cleared.
    after = client.get(f"/api/v1/companies/{cid}/timer/stempling?employee_id={emp_id}")
    assert after.status_code == 200
    assert after.json()["clock"] is None


# --- 3. Weekly grid, flexitime, approval, locking & 1-click payroll transfer ---------


def test_weekly_flexitime_approval_locking_and_payroll_transfer_end_to_end(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    _, company = _setup_company(client, email="timeliste@example.no")
    cid = company["id"]
    emp = _create_employee_with_employment(
        client,
        cid,
        full_name="Lise Timelønn",
        fnr=TENOR_FNR_1,
        monthly_salary="0.00",
        salary_type="timeloenn",
    )
    emp_id = emp["id"]
    proj = _create_project(client, cid, code="TL-1", name="Kundeoppdrag")

    # Opening flexitime +5.00 h, hourly wage 300 kr, ot50 450 kr, ot100 600 kr.
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/timer/ansatt-innstillinger/{emp_id}",
        json={
            "normal_hours_per_week": "37.50",
            "internal_cost_rate": "500.00",
            "hourly_wage_rate": "300.00",
            "overtime_50_rate": "450.00",
            "overtime_100_rate": "600.00",
            "flexitime_opening_hours": "5.00",
        },
    )

    # Find a Monday in May of THIS_YEAR.
    may_first = date(THIS_YEAR, 5, 1)
    monday = may_first + (date(THIS_YEAR, 5, 8) - date(THIS_YEAR, 5, 1))  # safe shift
    monday = date(THIS_YEAR, 5, 1)
    while monday.weekday() != 0:
        monday = date.fromordinal(monday.toordinal() + 1)
    sunday = date.fromordinal(monday.toordinal() + 6)

    def _log(offset: int, hours: str, kind: str, act: str = "Arbeid") -> dict[str, Any]:
        r = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/registreringer",
            json={
                "project_id": proj["id"],
                "employee_id": emp_id,
                "worked_on": date.fromordinal(monday.toordinal() + offset).isoformat(),
                "hours": hours,
                "entry_kind": kind,
                "activity": act,
            },
        )
        assert r.status_code == 201, r.text
        body: dict[str, Any] = r.json()
        return body

    # Mon: 9.00 normal (+1.50 flex)
    mon_entry = _log(0, "9.00", "normal")
    # Tue: 7.50 normal (0.00 flex)
    _log(1, "7.50", "normal")
    # Wed: 5.00 normal + 2.50 avspasering (-2.50 flex, NO double subtraction!)
    _log(2, "5.00", "normal")
    _log(2, "2.50", "avspasering", "Avspasering")
    # Thu: 7.50 normal + 2.00 overtid_50 (0.00 flex; overtime is paid, not flex)
    _log(3, "7.50", "normal")
    _log(3, "2.00", "overtid_50", "Kveldsovertid")
    # Fri: 7.50 avspasering (-7.50 flex)
    _log(4, "7.50", "avspasering", "Fridag avspasering")
    # Sat: 3.00 overtid_100 + 2.00 kveld_helg (0.00 flex)
    _log(5, "3.00", "overtid_100", "Helgevakt")
    _log(5, "2.00", "kveld_helg", "Helgetillegg")

    # Verify weekly «Min uke» grid and running flexitime balance.
    week = client.get(
        f"/api/v1/companies/{cid}/timer/timelister/uke?dato={monday.isoformat()}&employee_id={emp_id}"
    )
    assert week.status_code == 200, week.text
    wbody = week.json()
    assert wbody["week_start"] == monday.isoformat()
    assert wbody["week_end"] == sunday.isoformat()
    assert wbody["normal_hours"] == "29.00"
    assert wbody["overtime_50_hours"] == "2.00"
    assert wbody["overtime_100_hours"] == "3.00"
    assert wbody["evening_weekend_hours"] == "2.00"
    assert wbody["avspasering_hours"] == "10.00"
    assert wbody["total_worked_hours"] == "36.00"
    assert wbody["delta_vs_normal_hours"] == "-1.50"
    # +1.50 + 0 - 2.50 + 0 - 7.50 = -8.50; + 5.00 opening = -3.50
    assert wbody["week_flex_delta_hours"] == "-8.50"
    assert wbody["flexitime_balance_hours"] == "-3.50"

    # Invite a regular member: can submit, CANNOT approve/reject/transfer (403).
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "member-tl@example.no", "role": "member"},
    )
    token = inv.json()["invite_url"].split("token=", maxsplit=1)[1]
    member = TestClient(client.app, base_url=str(client.base_url))
    register(member, "member-tl@example.no", full_name="Per Medlem")
    write(member, "POST", "/api/v1/auth/invitations/accept", json={"token": token})

    # Member submits the week period.
    submitted = write(
        member,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder",
        json={
            "employee_id": emp_id,
            "period_start": monday.isoformat(),
            "period_end": sunday.isoformat(),
        },
    )
    assert submitted.status_code == 201, submitted.text
    period_id = submitted.json()["id"]
    assert submitted.json()["status"] == "innsendt"

    # Member cannot approve or reject (403 permission_denied).
    assert (
        write(
            member,
            "POST",
            f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/godkjenn",
        ).status_code
        == 403
    )
    assert (
        write(
            member,
            "POST",
            f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/avvis",
            json={"reason": "Prøver å avvise selv"},
        ).status_code
        == 403
    )

    # Manager rejects with written reason -> unlocks entries for editing.
    rejected = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/avvis",
        json={"reason": "Vennligst sjekk mandagstimer"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "avvist"
    assert rejected.json()["rejection_reason"] == "Vennligst sjekk mandagstimer"

    # Employee can edit entry while avvist, then re-submit.
    edited = write(
        member,
        "PATCH",
        f"/api/v1/companies/{cid}/timer/registreringer/{mon_entry['id']}",
        json={"hours": "8.50"},
    )
    assert edited.status_code == 200, edited.text

    resubmitted = write(
        member,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder",
        json={
            "employee_id": emp_id,
            "period_start": monday.isoformat(),
            "period_end": sunday.isoformat(),
        },
    )
    assert resubmitted.status_code == 201, resubmitted.text
    assert resubmitted.json()["id"] == period_id
    assert resubmitted.json()["status"] == "innsendt"

    # Manager approves -> period locked!
    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/godkjenn",
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "godkjent"
    assert approved.json()["approved_at"] is not None

    # Locking check: editing, deleting, or adding entries inside the approved period returns 409!
    lock_edit = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timer/registreringer/{mon_entry['id']}",
        json={"hours": "8.00"},
    )
    assert lock_edit.status_code == 409
    assert lock_edit.json()["code"] == "timesheet_period_locked"

    lock_del = write(
        client,
        "DELETE",
        f"/api/v1/companies/{cid}/timer/registreringer/{mon_entry['id']}",
    )
    assert lock_del.status_code == 409
    assert lock_del.json()["code"] == "timesheet_period_locked"

    lock_add = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": proj["id"],
            "employee_id": emp_id,
            "worked_on": monday.isoformat(),
            "hours": "1.00",
            "activity": "Etterregistrering",
        },
    )
    assert lock_add.status_code == 409
    assert lock_add.json()["code"] == "timesheet_period_locked"

    # 1-click transfer approved timesheet into a NEW draft PayrollRun for May.
    # Hours: 28.50 normal * 300 = 8550, 2.00 ot50 * 450 = 900, 3.00 ot100 * 600 = 1800,
    # 2.00 kveld_helg * 450 = 900 -> total 12150.00 kr!
    transferred = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/overfor-lonn",
        json={"year": THIS_YEAR, "month": 5},
    )
    assert transferred.status_code == 200, transferred.text
    tbody = transferred.json()
    assert tbody["created_new_draft"] is True
    assert tbody["transferred_entry_count"] == 9
    assert tbody["total_transferred_amount"] == "12150.00"
    assert len(tbody["variable_lines"]) == 4
    kinds = [vl["kind"] for vl in tbody["variable_lines"]]
    assert kinds == ["timelonn", "overtid", "overtid", "tillegg"]
    run_id = tbody["payroll_run_id"]

    # Double-transfer is refused atomically with 409 timesheet_already_transferred!
    twice = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/overfor-lonn",
        json={"payroll_run_id": run_id},
    )
    assert twice.status_code == 409
    assert twice.json()["code"] == "timesheet_already_transferred"

    # Rejecting an already transferred period is also refused with 409!
    rej_after = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/avvis",
        json={"reason": "For sent"},
    )
    assert rej_after.status_code == 409
    assert rej_after.json()["code"] == "timesheet_already_transferred"

    # Verify the draft PayrollRun can be posted cleanly into the general ledger!
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor",
    )
    assert posted.status_code == 200, posted.text
    pbody = posted.json()
    assert pbody["status"] == "bokfort"
    assert Decimal(pbody["total_gross"]) == Decimal("12150.00")
    assert len(pbody["lines"][0]["variable_lines"]) == 4


def test_transfer_into_existing_draft_payroll_run_for_fixed_salary_employee(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    _, company = _setup_company(client, email="existing-draft@example.no")
    cid = company["id"]
    # Fixed salary 65 000 kr / 162.50 h = exactly 400.00 kr/h -> ot50 = 600.00 kr/h!
    emp = _create_employee_with_employment(
        client,
        cid,
        full_name="Fastlønn Ansatt",
        fnr=TENOR_FNR_2,
        monthly_salary="65000.00",
        salary_type="fastloenn",
    )
    emp_id = emp["id"]
    proj = _create_project(client, cid, code="FL-1", name="Fastlønnprosjekt")

    # Create an existing draft payroll run for June.
    draft_run = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 6, "payday": f"{THIS_YEAR}-06-25"},
    )
    assert draft_run.status_code == 201, draft_run.text
    run_id = draft_run.json()["id"]
    assert Decimal(draft_run.json()["total_gross"]) == Decimal("65000.00")

    # Log normal hours + 4h overtid_50 for fixed-salary employee (no hourly_wage_rate set).
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": proj["id"],
            "employee_id": emp_id,
            "worked_on": f"{THIS_YEAR}-06-02",
            "hours": "7.50",
            "entry_kind": "normal",
            "activity": "Drift",
        },
    )
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": proj["id"],
            "employee_id": emp_id,
            "worked_on": f"{THIS_YEAR}-06-03",
            "hours": "4.00",
            "entry_kind": "overtid_50",
            "activity": "Utrulling",
        },
    )
    sub = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder",
        json={
            "employee_id": emp_id,
            "period_start": f"{THIS_YEAR}-06-01",
            "period_end": f"{THIS_YEAR}-06-07",
        },
    )
    assert sub.status_code == 201
    pid = sub.json()["id"]
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/timer/timelister/perioder/{pid}/godkjenn"
        ).status_code
        == 200
    )

    # Transfer into the existing draft run: transfers ONLY 4h overtime (4 * 600 = 2400 kr),
    # NOT normal hours, and recalculates draft gross to 65000 + 2400 = 67400 kr!
    tr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{pid}/overfor-lonn",
        json={"payroll_run_id": run_id},
    )
    assert tr.status_code == 200, tr.text
    assert tr.json()["created_new_draft"] is False
    assert tr.json()["total_transferred_amount"] == "2400.00"
    assert len(tr.json()["variable_lines"]) == 1
    assert tr.json()["variable_lines"][0]["kind"] == "overtid"
    assert tr.json()["variable_lines"][0]["rate"] == "600.00"

    runs = client.get(f"/api/v1/companies/{cid}/lonn/kjoringer").json()
    updated_run = next(r for r in runs if r["id"] == run_id)
    assert Decimal(updated_run["total_gross"]) == Decimal("67400.00")
    assert len(updated_run["lines"][0]["variable_lines"]) == 1

    # Posting the updated draft succeeds cleanly!
    posted = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert posted.status_code == 200, posted.text
    assert posted.json()["status"] == "bokfort"


# --- 4. Project profitability, GL dimension costs, sub-projects, fastpris & CSV ------


def test_project_profitability_gl_dimension_subprojects_and_csv_export(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    _, company = _setup_company(client, email="prosjekt@example.no")
    cid = company["id"]
    customer = _create_customer(client, cid, "Nordic Industri AS")
    emp = _create_employee_with_employment(client, cid, full_name="Siri Senior", fnr=TENOR_FNR_1)
    emp_id = emp["id"]

    # Set internal cost rate = 600.00 kr/h.
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/timer/ansatt-innstillinger/{emp_id}",
        json={
            "normal_hours_per_week": "37.50",
            "internal_cost_rate": "600.00",
            "flexitime_opening_hours": "0.00",
        },
    )

    # Create SAF-T dimension PROSJ / 100.
    dim_r = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "PROSJ", "description": "Prosjekt"},
    )
    dim_id = next(d["id"] for d in dim_r.json() if d["code"] == "PROSJ")
    val_r = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "100", "description": "Plattform"},
    )
    dim_val_id = next(d for d in val_r.json() if d["id"] == dim_id)["values"][0]["id"]

    # Create parent timepris project with NOK cost budget 15 000 kr and dimension link.
    parent = _create_project(
        client,
        cid,
        code="PR-1",
        name="Plattformutvikling",
        party_id=customer["id"],
        dimension_value_id=dim_val_id,
        default_hourly_rate="1200.00",
        budget_hours="50.00",
        budget_amount_nok="15000.00",
    )
    pid = parent["id"]

    # 1) Log 10h billable (12 000 kr) -> create draft invoice -> ISSUE invoice!
    e_billed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "employee_id": emp_id,
            "worked_on": f"{THIS_YEAR}-04-02",
            "hours": "10.00",
            "activity": "Arkitektur",
        },
    ).json()
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={
            "entry_ids": [e_billed["id"]],
            "include_expenses": False,
            "delivery_date": f"{THIS_YEAR}-04-02",
            "due_date": f"{THIS_YEAR}-04-19",
        },
    ).json()
    # Fill delivery_place required by bokføringsforskriften § 5-1 before issuing.
    patch_draft = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['document_id']}",
        json={"delivery_place": "Oslo"},
    )
    assert patch_draft.status_code == 200, patch_draft.text
    issued = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{draft['document_id']}/utsted",
        json={"issue_date": f"{THIS_YEAR}-04-05"},
    )
    assert issued.status_code == 201, issued.text

    # 2) Log 4h unbilled billable (4 800 kr WIP) + 2h non-billable (0 rev, 1 200 kr labor cost).
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "employee_id": emp_id,
            "worked_on": f"{THIS_YEAR}-04-10",
            "hours": "4.00",
            "activity": "Utvikling",
        },
    )
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "employee_id": emp_id,
            "worked_on": f"{THIS_YEAR}-04-11",
            "hours": "2.00",
            "billable": False,
            "activity": "Intern koordinering",
        },
    )

    # 3) Post TWO GL expense vouchers tagged with PROSJ/100:
    #    - Voucher 1 (1000 kr net / 1120 kr gross 12 % travel) is also added as a rebill
    #      outlay (+20 % markup = 1200 kr WIP) and must NOT be double-counted in GL cost.
    #    - Voucher 2 (3750 kr gross 25 % -> 3000 kr net on 6xxx) counts in gl_dimension_expenses.
    v_rebill = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "reise",
            "occurred_on": f"{THIS_YEAR}-04-12",
            "gross_amount": "1120.00",
            "description": "Togbillett kunde",
            "dimension_value_ids": [dim_val_id],
        },
    )
    assert v_rebill.status_code == 201, v_rebill.text
    v_direct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "datakostnad",
            "occurred_on": f"{THIS_YEAR}-04-13",
            "gross_amount": "3750.00",
            "description": "Skylisens plattform",
            "dimension_value_ids": [dim_val_id],
        },
    )
    assert v_direct.status_code == 201, v_direct.text

    rebill = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/viderefakturering",
        json={
            "project_id": pid,
            "transaction_pk": v_rebill.json()["id"],
            "description": "Togbillett kunde",
            "cost_amount": "1000.00",
            "markup_percent": "20.00",
        },
    )
    assert rebill.status_code == 201, rebill.text

    # Inspect live project profitability!
    prof_r = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/lonnsomhet")
    assert prof_r.status_code == 200, prof_r.text
    prof = prof_r.json()
    assert prof["billed_revenue_nok"] == "12000.00"
    assert prof["unbilled_wip_nok"] == "6000.00"  # 4800 hours + 1200 rebill
    assert prof["total_revenue_nok"] == "18000.00"
    assert prof["internal_labor_cost_nok"] == "9600.00"  # (10 + 4 + 2) * 600
    assert prof["rebill_expenses_cost_nok"] == "1000.00"
    assert prof["gl_dimension_expenses_nok"] == "3000.00"  # v_rebill excluded, v_direct net 3000
    assert prof["direct_expenses_nok"] == "4000.00"
    assert prof["total_cost_nok"] == "13600.00"
    assert prof["gross_margin_nok"] == "4400.00"
    assert prof["gross_margin_percent"] == "24.44"
    assert prof["budget_nok_remaining"] == "1400.00"  # 15000 - 13600

    # Create a sub-project with formula-injection name to test BOTH rollup & CSV defence!
    child = _create_project(
        client,
        cid,
        code="PR-1-SUB",
        name="=SUM(A1) Drift",
        parent_project_id=pid,
        default_hourly_rate="1000.00",
    )
    assert child["parent_project_id"] == pid
    assert child["parent_project_code"] == "PR-1"

    # Circular parent reference refused (422).
    circ = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}",
        json={"parent_project_id": child["id"]},
    )
    assert circ.status_code == 422
    assert circ.json()["code"] == "invalid_timer_data"

    # Log 5h on child (5 000 kr WIP, 3 000 kr labor cost).
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": child["id"],
            "employee_id": emp_id,
            "worked_on": f"{THIS_YEAR}-04-14",
            "hours": "5.00",
            "activity": "Drift",
        },
    )
    rollup = client.get(
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/lonnsomhet?include_subprojects=true"
    )
    assert rollup.status_code == 200, rollup.text
    rbody = rollup.json()
    assert rbody["sub_project_count"] == 1
    assert rbody["total_hours"] == "21.00"
    assert rbody["total_revenue_nok"] == "23000.00"  # 18000 + 5000
    assert rbody["internal_labor_cost_nok"] == "12600.00"  # 9600 + 3000
    assert rbody["gross_margin_nok"] == "6400.00"

    # CSV export: UTF-8 BOM, semicolon, comma decimals, formula-injection neutralized!
    csv_r = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/lonnsomhet.csv")
    assert csv_r.status_code == 200, csv_r.text
    assert csv_r.headers["content-type"].startswith("text/csv")
    raw_bytes = csv_r.content
    assert raw_bytes.startswith(b"\xef\xbb\xbf")
    text = raw_bytes.decode("utf-8-sig")
    assert "Prosjektlønnsomhet" in text
    assert "PR-1;Plattformutvikling;" in text
    assert "18000,00;9600,00;4000,00;13600,00;4400,00;24,44" in text
    assert "PR-1-SUB;'=SUM(A1) Drift;" in text
    assert "SUM;Totalt alle prosjekter;" in text


def test_fixed_price_wip_and_akonto_milestone_invoicing(client: TestClient) -> None:
    _, company = _setup_company(client, email="fastpris@example.no")
    cid = company["id"]
    customer = _create_customer(client, cid, "Fastpris Kunde AS")

    fp = _create_project(
        client,
        cid,
        code="FP-1",
        name="Nettbutikk fastpris",
        party_id=customer["id"],
        billing_type="fastpris",
        fixed_price_amount="200000.00",
        progress_percent="50.00",
    )
    pid = fp["id"]
    assert fp["billing_type"] == "fastpris"
    assert fp["fixed_price_amount"] == "200000.00"
    assert fp["progress_percent"] == "50.00"

    # At 50 % progress with 0 billed -> WIP = 100 000.00 kr.
    p0 = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/lonnsomhet").json()
    assert p0["billed_revenue_nok"] == "0.00"
    assert p0["unbilled_wip_nok"] == "100000.00"
    assert p0["remaining_contract_value_nok"] == "200000.00"

    # Create 30 % a-konto draft (= 60 000 kr net, 75 000 kr incl 25 % VAT).
    m1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/akonto-faktura",
        json={
            "percent": "30.00",
            "description": "A-konto oppstart 30 %",
            "delivery_date": f"{THIS_YEAR}-05-10",
            "due_date": f"{THIS_YEAR}-05-24",
        },
    )
    assert m1.status_code == 201, m1.text
    m1_body = m1.json()
    assert m1_body["status"] == "utkast"
    assert m1_body["net_total"] == "60000.00"
    assert m1_body["gross_total"] == "75000.00"
    assert m1_body["remaining_contract_value_nok"] == "140000.00"

    # Issue the first a-konto invoice -> billed_revenue = 60 000, WIP = 100 000 - 60 000 = 40 000!
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{m1_body['document_id']}/utsted",
            json={"issue_date": f"{THIS_YEAR}-05-10"},
        ).status_code
        == 201
    )
    p1 = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/lonnsomhet").json()
    assert p1["billed_revenue_nok"] == "60000.00"
    assert p1["unbilled_wip_nok"] == "40000.00"
    assert p1["total_revenue_nok"] == "100000.00"
    assert p1["remaining_contract_value_nok"] == "140000.00"

    # Billing 80 % (160 000 > 140 000 remaining) is refused with 422 milestone_exceeds_contract.
    over = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/akonto-faktura",
        json={"percent": "80.00"},
    )
    assert over.status_code == 422
    assert over.json()["code"] == "milestone_exceeds_contract"

    # Bill exact remaining 140 000 kr with update_progress=True -> progress updates to 100 %!
    m2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/akonto-faktura",
        json={"amount_nok": "140000.00", "update_progress": True},
    )
    assert m2.status_code == 201, m2.text
    assert m2.json()["remaining_contract_value_nok"] == "0.00"
    assert m2.json()["progress_percent"] == "100.00"

    # Discarding the unissued draft m2 automatically restores remaining contract value to 140 000!
    assert (
        write(
            client, "DELETE", f"/api/v1/companies/{cid}/faktura/{m2.json()['document_id']}"
        ).status_code
        == 204
    )
    p2 = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/lonnsomhet").json()
    assert p2["remaining_contract_value_nok"] == "140000.00"

    # Explicit override allow_exceed_contract=True allows billing above contract value.
    override_m = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/akonto-faktura",
        json={"amount_nok": "150000.00", "allow_exceed_contract": True},
    )
    assert override_m.status_code == 201, override_m.text
    assert override_m.json()["remaining_contract_value_nok"] == "-10000.00"


# --- 5. Cross-company isolation & agent key approval gates ---------------------------


def test_cross_company_isolation_and_agent_key_gates(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    _, comp_a = _setup_company(client, email="iso-a@example.no", orgnr=ORGNR_A, name="Selskap A")
    cid_a = comp_a["id"]
    emp_a = _create_employee_with_employment(client, cid_a, fnr=TENOR_FNR_1)
    proj_a = _create_project(
        client,
        cid_a,
        code="A-1",
        name="Hemmelig A",
        billing_type="fastpris",
        fixed_price_amount="100000.00",
    )
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/timer/registreringer",
        json={
            "project_id": proj_a["id"],
            "employee_id": emp_a["id"],
            "worked_on": f"{THIS_YEAR}-05-05",
            "hours": "7.50",
            "activity": "Arbeid",
        },
    )
    period_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/timer/timelister/perioder",
        json={
            "employee_id": emp_a["id"],
            "period_start": f"{THIS_YEAR}-05-04",
            "period_end": f"{THIS_YEAR}-05-10",
        },
    ).json()
    clock_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/timer/stempling/start",
        json={"project_id": proj_a["id"], "employee_id": emp_a["id"], "activity": "Klokke"},
    ).json()

    # Second separate user + company B.
    client_b = TestClient(client.app, base_url=str(client.base_url))
    _, comp_b = _setup_company(client_b, email="iso-b@example.no", orgnr=ORGNR_B, name="Selskap B")
    cid_b = comp_b["id"]

    # Every single sub-resource of company A must answer 404 when queried under company B!
    assert (
        client_b.get(
            f"/api/v1/companies/{cid_b}/timer/ansatt-innstillinger/{emp_a['id']}"
        ).status_code
        == 404
    )
    assert (
        write(
            client_b,
            "PUT",
            f"/api/v1/companies/{cid_b}/timer/ansatt-innstillinger/{emp_a['id']}",
            json={"normal_hours_per_week": "37.50", "internal_cost_rate": "500.00"},
        ).status_code
        == 404
    )
    assert (
        client_b.get(
            f"/api/v1/companies/{cid_b}/timer/stempling?employee_id={emp_a['id']}"
        ).status_code
        == 404
    )
    assert (
        write(
            client_b,
            "POST",
            f"/api/v1/companies/{cid_b}/timer/stempling/stopp",
            json={"clock_id": clock_a["id"]},
        ).status_code
        == 404
    )
    assert (
        client_b.get(
            f"/api/v1/companies/{cid_b}/timer/timelister/uke?employee_id={emp_a['id']}"
        ).status_code
        == 404
    )
    assert (
        write(
            client_b,
            "POST",
            f"/api/v1/companies/{cid_b}/timer/timelister/perioder/{period_a['id']}/godkjenn",
        ).status_code
        == 404
    )
    assert (
        write(
            client_b,
            "POST",
            f"/api/v1/companies/{cid_b}/timer/timelister/perioder/{period_a['id']}/avvis",
            json={"reason": "Ikke mitt selskap"},
        ).status_code
        == 404
    )
    assert (
        write(
            client_b,
            "POST",
            f"/api/v1/companies/{cid_b}/timer/timelister/perioder/{period_a['id']}/overfor-lonn",
        ).status_code
        == 404
    )
    assert (
        client_b.get(
            f"/api/v1/companies/{cid_b}/timer/prosjekter/{proj_a['id']}/lonnsomhet"
        ).status_code
        == 404
    )
    assert (
        write(
            client_b,
            "POST",
            f"/api/v1/companies/{cid_b}/timer/prosjekter/{proj_a['id']}/akonto-faktura",
            json={"percent": "10.00"},
        ).status_code
        == 404
    )

    # Agent key on company A: read works directly, key_post (godkjenn) holds for approval (202).
    hdr = agent_header(client, cid_a, scopes=("read",), approval_scopes=("write", "post"))
    assert (
        client.get(
            f"/api/v1/companies/{cid_a}/timer/prosjekter/{proj_a['id']}/lonnsomhet",
            headers=hdr,
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid_a}/timer/prosjekter/lonnsomhet.csv",
            headers=hdr,
        ).status_code
        == 200
    )
    held = client.post(
        f"/api/v1/companies/{cid_a}/timer/timelister/perioder/{period_a['id']}/godkjenn",
        headers=hdr,
    )
    assert held.status_code == 202, held.text
    assert held.json()["code"] == "approval_pending"
