"""Pass-5 regression tests for ``be-auth-agent-keys`` (MCP employee/timer/shift/vacation hardening).

Covers the ``be-timer-ansattportal`` cross-part handoff and sibling MCP employee handlers:
1. ``get_my_week`` catches ``TimerError`` (``InvalidTimerDataError`` on dates outside
   1900..2150) directly inside ``mcp_employee`` and rejects non-string ``week_date``.
2. ``get_my_week`` sets ``locked`` accurately across all three lock conditions:
   ``invoiced_document_id is not None``, ``payroll_run_id is not None``, and
   ``worked_on in week.locked_dates`` (while leaving unlocked / submitted / out-of-range
   entries in the same week ``locked=False``).
3. ``get_my_shifts`` enforces vaktplan date bounds (1900..2150) before computing
   ``d_from + timedelta(days=28)``, preventing ``OverflowError`` on dates near
   ``date.max`` (e.g. ``9999-12-20``) and rejecting non-string date arguments.
4. ``get_my_vacation_balance`` enforces ``year`` in ``2000..2150`` consistently whether
   or not an ``Employee`` profile is linked, catches ``ValueError`` and ``FravaerError``
   directly inside ``mcp_employee``, and permits valid years up to ``2150``.
5. ``log_my_hours`` rejects non-string ``worked_on`` / ``started_at`` cleanly and
   catches out-of-range ``worked_on`` as ``timer_error``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import date
from typing import Any
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.auth.agent_keys import KeyAccess
from myntos.auth.oauth_mcp import mcp_employee
from myntos.core.config import get_settings
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.fravaer.errors import InvalidAbsenceDataError
from myntos.domain.identity.models import AgentKey, CompanyMembership, User
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import PayrollRun
from myntos.domain.timer.models import TimeEntry
from tests.conftest import agent_header, register, write


@pytest.fixture(autouse=True)
def _payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _make_session_factory(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _setup_company_with_project(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "999000010",
    name: str = "Pass5 MCP Timer AS",
) -> tuple[int, int]:
    me = register(client, email=email, full_name="Pass5 Eier")
    org_id = int(me["memberships"][0]["organization_id"])
    comp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "vat_registered": True,
        },
    )
    assert comp.status_code == 201, comp.text
    cid = int(comp.json()["id"])
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-access",
            json={"enabled": True},
        ).status_code
        == 200
    )
    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "P-500",
            "name": "Pass5 Prosjekt",
            "default_hourly_rate": "1000.00",
            "default_tax_code": "3",
        },
    )
    assert proj.status_code == 201, proj.text
    return cid, int(proj.json()["id"])


def _mcp_call(
    client: TestClient,
    headers: dict[str, str],
    *,
    tool_name: str,
    arguments: dict[str, Any],
    req_id: int = 1,
) -> dict[str, Any]:
    resp = client.post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return dict(resp.json()["result"])


def _call_employee_tool_direct(
    database_url: str,
    *,
    company_id: int,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    async def _run() -> dict[str, Any]:
        engine, factory = _make_session_factory(database_url)
        try:
            async with factory() as db:
                company = await db.scalar(select(Company).where(Company.id == company_id))
                assert company is not None
                key = await db.scalar(
                    select(AgentKey)
                    .where(AgentKey.company_id == company_id)
                    .order_by(AgentKey.id.desc())
                )
                assert key is not None
                user = await db.scalar(select(User).where(User.id == key.user_id))
                assert user is not None
                membership = await db.scalar(
                    select(CompanyMembership).where(
                        CompanyMembership.company_id == company_id,
                        CompanyMembership.user_id == user.id,
                    )
                )
                assert membership is not None
                access = KeyAccess(
                    key=key,
                    user=user,
                    role=membership.role,
                    company_name=company.name,
                )
                res = await mcp_employee._call_employee_mcp_tool(
                    db,
                    access=access,
                    company=company,
                    membership=membership,
                    tool_name=tool_name,
                    arguments=arguments,
                )
                assert res is not None
                return res
        finally:
            await engine.dispose()

    return asyncio.run(_run())


def _link_owner_as_employee(client: TestClient, cid: int, *, email: str) -> int:
    me = client.get("/api/v1/auth/me").json()
    user_id = int(me["user"]["id"])
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={
            "full_name": "Pass5 Eier",
            "fnr": "26829398612",
            "email": email,
        },
    )
    assert emp.status_code == 201, emp.text
    emp_id = int(emp.json()["id"])
    linked = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/bruker",
        json={"user_id": user_id},
    )
    assert linked.status_code == 200, linked.text
    return emp_id


# --- 1. get_my_week catches TimerError on out-of-range dates & rejects non-string dates ---


def test_mcp_get_my_week_catches_timer_error_and_validates_week_date(
    client: TestClient,
    database_url: str,
) -> None:
    cid, _ = _setup_company_with_project(client, email="pass5-week-err@example.no")
    hdr = agent_header(client, cid, scopes=("read", "write"))

    for bad_date in ("0001-01-01", "1899-12-31", "2151-01-01", "9999-12-31"):
        http_res = _mcp_call(
            client,
            hdr,
            tool_name="get_my_week",
            arguments={"week_date": bad_date},
        )
        assert http_res["isError"] is True, http_res
        assert http_res["structuredContent"]["error"] == "timer_error"
        assert "1900" in http_res["structuredContent"]["detail"]
        assert "2150" in http_res["structuredContent"]["detail"]

        # Direct call proves TimerError is caught inside mcp_employee (never propagates).
        direct_res = _call_employee_tool_direct(
            database_url,
            company_id=cid,
            tool_name="get_my_week",
            arguments={"week_date": bad_date},
        )
        assert direct_res["isError"] is True, direct_res
        assert direct_res["structuredContent"]["error"] == "timer_error"

    for bad_type in (False, 20260406, ["2026-04-06"], "   ", "not-a-date"):
        res = _call_employee_tool_direct(
            database_url,
            company_id=cid,
            tool_name="get_my_week",
            arguments={"week_date": bad_type},
        )
        assert res["isError"] is True, res
        assert res["structuredContent"]["error"] == "invalid_date"


# --- 2. get_my_week reports locked=True for invoiced, payroll-transferred, and locked-period ---


def test_mcp_get_my_week_locked_flag_covers_invoiced_payroll_and_locked_dates(
    client: TestClient,
    database_url: str,
) -> None:
    cid, pid = _setup_company_with_project(client, email="pass5-week-lock@example.no")
    hdr = agent_header(client, cid, scopes=("read", "write"))

    # Create a customer so we can invoice one entry via the real billing endpoint.
    cust = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"name": "Kunde Pass5 AS", "party_type": "kunde"},
    )
    assert cust.status_code == 201, cust.text
    cust_id = int(cust.json()["id"])

    # Week 15 of 2026: Mon 2026-04-06 .. Fri 2026-04-10.
    mon = "2026-04-06"  # Locked by approved partial-week TimesheetPeriod (Mon..Tue)
    wed = "2026-04-08"  # Locked by payroll_run_id (with NO TimesheetPeriod / NO invoice)
    thu = "2026-04-09"  # Locked by invoiced_document_id (with NO TimesheetPeriod / NO payroll)
    fri = "2026-04-10"  # Unlocked entry in the same week

    entry_ids: dict[str, int] = {}
    for label, day in (("mon", mon), ("wed", wed), ("thu", thu), ("fri", fri)):
        logged = _mcp_call(
            client,
            hdr,
            tool_name="log_my_hours",
            arguments={
                "project_id": pid,
                "worked_on": day,
                "duration": "2:00",
                "activity": "Utvikling",
                "description": f"Dag {label}",
            },
        )
        assert logged["isError"] is False, logged
        entry_ids[label] = int(logged["structuredContent"]["id"])

    # Submit Mon..Tue period -> status='innsendt' is NOT yet locked.
    submitted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/perioder",
        json={"period_start": mon, "period_end": "2026-04-07"},
    )
    assert submitted.status_code == 201, submitted.text
    period_id = int(submitted.json()["id"])

    week_before_approve = _mcp_call(
        client, hdr, tool_name="get_my_week", arguments={"week_date": mon}
    )
    assert week_before_approve["isError"] is False, week_before_approve
    by_id_before = {
        e["id"]: e for d in week_before_approve["structuredContent"]["days"] for e in d["entries"]
    }
    assert by_id_before[entry_ids["mon"]]["locked"] is False

    # Approve Mon..Tue period -> Mon is now in week.locked_dates (without invoice or payroll_run).
    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/godkjenn",
        json={},
    )
    assert approved.status_code == 200, approved.text

    # Invoice Thu entry via real project billing endpoint -> sets invoiced_document_id.
    billed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={"party_id": cust_id, "entry_ids": [entry_ids["thu"]]},
    )
    assert billed.status_code == 201, billed.text

    # Stamp Wed entry directly with a PayrollRun (no TimesheetPeriod, no invoice).
    async def _attach_payroll_run() -> None:
        engine, factory = _make_session_factory(database_url)
        try:
            async with factory() as db:
                run = PayrollRun(
                    company_id=cid,
                    year=2026,
                    month=4,
                    period="2026-04",
                    payday=date(2026, 4, 25),
                )
                db.add(run)
                await db.flush()
                wed_entry = await db.scalar(
                    select(TimeEntry).where(
                        TimeEntry.id == entry_ids["wed"],
                        TimeEntry.company_id == cid,
                    )
                )
                assert wed_entry is not None
                wed_entry.payroll_run_id = run.id
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(_attach_payroll_run())

    week_after = _mcp_call(client, hdr, tool_name="get_my_week", arguments={"week_date": mon})
    assert week_after["isError"] is False, week_after
    by_id = {e["id"]: e for d in week_after["structuredContent"]["days"] for e in d["entries"]}
    assert by_id[entry_ids["mon"]]["locked"] is True  # locked_dates (approved period)
    assert by_id[entry_ids["wed"]]["locked"] is True  # payroll_run_id
    assert by_id[entry_ids["thu"]]["locked"] is True  # invoiced_document_id
    assert by_id[entry_ids["fri"]]["locked"] is False  # unlocked day in same week


# --- 3. get_my_shifts enforces vaktplan 1900..2150 bounds & prevents OverflowError ---


def test_mcp_get_my_shifts_validates_date_bounds_and_avoids_overflow(
    client: TestClient,
    database_url: str,
) -> None:
    cid, _ = _setup_company_with_project(client, email="pass5-shifts@example.no")
    hdr = agent_header(client, cid, scopes=("read",))

    # Previously date_from="9999-12-20" with omitted date_to crashed with OverflowError.
    for bad_args in (
        {"date_from": "9999-12-20"},
        {"date_from": "1899-12-31"},
        {"date_from": "2026-04-01", "date_to": "2151-01-01"},
        {"date_from": "2026-04-01", "date_to": "1899-12-31"},
        {"date_from": False},
        {"date_from": 20260406},
        {"date_from": "2026-04-01", "date_to": 20260410},
    ):
        direct_res = _call_employee_tool_direct(
            database_url,
            company_id=cid,
            tool_name="get_my_shifts",
            arguments=bad_args,
        )
        assert direct_res["isError"] is True, (bad_args, direct_res)
        assert direct_res["structuredContent"]["error"] == "invalid_date"

        http_res = _mcp_call(client, hdr, tool_name="get_my_shifts", arguments=bad_args)
        assert http_res["isError"] is True, (bad_args, http_res)
        assert http_res["structuredContent"]["error"] == "invalid_date"

    # Upper valid boundary 2150-12-20 with omitted date_to succeeds cleanly (no overflow).
    edge_ok = _mcp_call(
        client,
        hdr,
        tool_name="get_my_shifts",
        arguments={"date_from": "2150-12-20"},
    )
    assert edge_ok["isError"] is False, edge_ok


# --- 4. get_my_vacation_balance enforces 2000..2150 & catches FravaerError / ValueError ---


def test_mcp_get_my_vacation_balance_year_bounds_and_fravaer_error(
    client: TestClient,
    database_url: str,
) -> None:
    email = "pass5-vac@example.no"
    cid, _ = _setup_company_with_project(client, email=email)
    hdr = agent_header(client, cid, scopes=("read",))

    # Before linking an Employee profile: year=1999 must still be rejected consistently.
    for bad_year in (1999, 1900, 2151, "not-a-year", True):
        direct_unlinked = _call_employee_tool_direct(
            database_url,
            company_id=cid,
            tool_name="get_my_vacation_balance",
            arguments={"year": bad_year},
        )
        assert direct_unlinked["isError"] is True, (bad_year, direct_unlinked)
        assert direct_unlinked["structuredContent"]["error"] == "invalid_params"

    # Link an Employee profile so fravaer_service.get_vacation_balances actually runs.
    _link_owner_as_employee(client, cid, email=email)

    for bad_year in (1999, 1900, 2151, "abc"):
        http_res = _mcp_call(
            client,
            hdr,
            tool_name="get_my_vacation_balance",
            arguments={"year": bad_year},
        )
        assert http_res["isError"] is True, (bad_year, http_res)
        assert http_res["structuredContent"]["error"] == "invalid_params"

    # Years up to 2150 match REST GET /ansatt/ferie and fravaer_service.
    valid_2120 = _mcp_call(
        client,
        hdr,
        tool_name="get_my_vacation_balance",
        arguments={"year": 2120},
    )
    assert valid_2120["isError"] is False, valid_2120
    assert valid_2120["structuredContent"]["year"] == 2120
    assert valid_2120["structuredContent"]["has_employee_profile"] is True

    # Any FravaerError raised by fravaer_service is caught directly inside mcp_employee.
    async def _raise_fravaer(*_args: Any, **_kwargs: Any) -> Any:
        raise InvalidAbsenceDataError("simuler feil i ferieberegning")

    with patch.object(fravaer_service, "get_vacation_balances", side_effect=_raise_fravaer):
        caught = _call_employee_tool_direct(
            database_url,
            company_id=cid,
            tool_name="get_my_vacation_balance",
            arguments={"year": 2026},
        )
    assert caught["isError"] is True, caught
    assert caught["structuredContent"]["error"] == "fravaer_error"
    assert "ferieberegning" in caught["structuredContent"]["detail"]


# --- 5. log_my_hours rejects non-string date/clock inputs and catches out-of-range dates ---


def test_mcp_log_my_hours_rejects_non_string_dates_and_out_of_range_worked_on(
    client: TestClient,
    database_url: str,
) -> None:
    cid, pid = _setup_company_with_project(client, email="pass5-log-err@example.no")
    _ = agent_header(client, cid, scopes=("read", "write"))

    bad_worked_on = _call_employee_tool_direct(
        database_url,
        company_id=cid,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": 20260406,
            "duration": "1:00",
            "activity": "Utvikling",
        },
    )
    assert bad_worked_on["isError"] is True
    assert bad_worked_on["structuredContent"]["error"] == "invalid_params"

    bad_clock = _call_employee_tool_direct(
        database_url,
        company_id=cid,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": "2026-04-06",
            "started_at": 20260406,
            "ended_at": "09:00",
            "activity": "Utvikling",
        },
    )
    assert bad_clock["isError"] is True
    assert bad_clock["structuredContent"]["error"] == "invalid_params"

    out_of_range = _call_employee_tool_direct(
        database_url,
        company_id=cid,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": "1899-12-31",
            "duration": "1:00",
            "activity": "Utvikling",
        },
    )
    assert out_of_range["isError"] is True
    assert out_of_range["structuredContent"]["error"] == "timer_error"
