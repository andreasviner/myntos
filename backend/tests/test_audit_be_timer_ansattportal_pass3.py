"""Regression tests for Pass 3 audit of ``be-timer-ansattportal``."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.api.files import read_upload_capped as orig_read_upload_capped
from myntos.api.v1.ansattportal import claims as ansatt_claims
from myntos.core.config import get_settings
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import Attachment as BilagAttachment
from myntos.domain.faktura.service import validation as faktura_validation
from myntos.domain.lonn.models import Employee
from myntos.domain.reise.models import TravelClaim
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.models import Project
from myntos.integrations import norgesbank
from tests.conftest import register, write

THIS_YEAR = date.today().year


@asynccontextmanager
async def _open_session(database_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(database_url)
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with sessions() as db:
            yield db
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
def _payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _new_client(base_client: TestClient) -> TestClient:
    return TestClient(base_client.app, base_url=str(base_client.base_url))


def _setup_company(owner_client: TestClient, *, email: str, orgnr: str) -> tuple[int, int]:
    session = register(
        owner_client,
        email=email,
        full_name="Ola Eier",
        organization_name="Audit Pass3 Holding AS",
    )
    org_id = int(session["memberships"][0]["organization_id"])
    owner_uid = int(session["user"]["id"])
    res = write(
        owner_client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "Audit Timer Pass3 AS",
            "first_financial_year": THIS_YEAR,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": True,
            "bank_account": "12345678903",
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"]), owner_uid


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
        json={"full_name": full_name, "fnr": fnr, "email": email},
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
    return emp


def _create_customer(owner_client: TestClient, company_id: int) -> int:
    res = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": "kunde",
            "name": "Pass3 Kunde AS",
            "orgnr": "915933149",
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


def _create_project(
    owner_client: TestClient,
    company_id: int,
    *,
    code: str,
    name: str,
    party_id: int | None = None,
    default_tax_code: str = "3",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": code,
        "name": name,
        "default_hourly_rate": "1000.00",
        "default_tax_code": default_tax_code,
    }
    if party_id is not None:
        payload["party_id"] = party_id
    res = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/timer/prosjekter",
        json=payload,
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


def test_attach_own_claim_receipt_blocks_reassignment_and_r2_upload_unlink(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding 1: both HTTP upload reassignment and R2 upload unlink return 404 & roll back."""
    cid, _ = _setup_company(client, email="owner-att3@audit.no", orgnr="910000004")
    emp1 = _create_employee(
        client, cid, full_name="Kari En", fnr="26829398612", email="kari1@audit.no"
    )
    emp2 = _create_employee(
        client, cid, full_name="Per To", fnr="08866995401", email="per2@audit.no"
    )
    emp1_client, _ = _invite_ansatt(
        client,
        cid,
        email="kari1@audit.no",
        full_name="Kari En",
        employee_id=int(emp1["id"]),
        portal="ansatt",
    )

    # Create, approve, and book two claims for Kari En
    claim_ids: list[int] = []
    for title in ("Togbillett 1", "Togbillett 2"):
        c_res = write(
            emp1_client,
            "POST",
            f"/api/v1/companies/{cid}/ansatt/utlegg",
            json={
                "claim_type": "utlegg",
                "title": title,
                "items": [
                    {
                        "item_kind": "utlegg",
                        "occurred_on": f"{THIS_YEAR}-05-14",
                        "description": "Vy",
                        "gross_amount": "150.00",
                    }
                ],
            },
        )
        assert c_res.status_code == 201, c_res.text
        cl_id = int(c_res.json()["id"])
        assert (
            write(client, "POST", f"/api/v1/companies/{cid}/reise/{cl_id}/godkjenn").status_code
            == 200
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/reise/{cl_id}/bokfor",
                json={"posting_date": f"{THIS_YEAR}-05-14"},
            ).status_code
            == 200
        )
        claim_ids.append(cl_id)

    # 1a. Reassign claim_ids[0] to emp2 during HTTP upload -> stale identity map must NOT pass
    async def _reassign_during_http_upload(*args: Any, **kwargs: Any) -> bytes:
        data = await orig_read_upload_capped(*args, **kwargs)
        async with _open_session(database_url) as sep_db:
            await sep_db.execute(
                update(TravelClaim)
                .where(TravelClaim.id == claim_ids[0], TravelClaim.company_id == cid)
                .values(employee_id=int(emp2["id"]))
            )
            await sep_db.commit()
        return data

    monkeypatch.setattr(ansatt_claims, "read_upload_capped", _reassign_during_http_upload)
    r1 = write(
        emp1_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg/{claim_ids[0]}/vedlegg",
        files={"file": ("kvittering1.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
    )
    assert r1.status_code == 404, r1.text
    assert r1.json()["code"] == "travel_claim_not_found"

    # 1b. Unlink emp1 during R2 prepare_attachment inside reise_service.attach_receipt
    monkeypatch.setattr(ansatt_claims, "read_upload_capped", orig_read_upload_capped)
    orig_prepare = bilag_service.prepare_attachment
    uploaded_keys: list[str] = []
    deleted_keys: list[str] = []

    async def _unlink_during_r2_upload(storage: Any, *args: Any, **kwargs: Any) -> Any:
        prepared = await orig_prepare(storage, *args, **kwargs)
        uploaded_keys.append(prepared.storage_key)

        orig_delete = storage.delete

        async def _spy_delete(key: str) -> None:
            deleted_keys.append(key)
            await orig_delete(key)

        monkeypatch.setattr(storage, "delete", _spy_delete)

        async with _open_session(database_url) as sep_db:
            await sep_db.execute(
                update(Employee)
                .where(Employee.id == int(emp1["id"]), Employee.company_id == cid)
                .values(user_id=None)
            )
            await sep_db.commit()
        return prepared

    monkeypatch.setattr(bilag_service, "prepare_attachment", _unlink_during_r2_upload)
    r2 = write(
        emp1_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg/{claim_ids[1]}/vedlegg",
        files={"file": ("kvittering2.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
    )
    assert r2.status_code == 404, r2.text
    assert r2.json()["code"] == "travel_claim_not_found"
    assert uploaded_keys and deleted_keys == uploaded_keys

    # Confirm zero Attachment rows persisted for claim_ids[1]
    async def _count_attachments() -> int:
        async with _open_session(database_url) as db:
            return int(
                await db.scalar(
                    select(func.count())
                    .select_from(BilagAttachment)
                    .where(BilagAttachment.company_id == cid)
                )
                or 0
            )

    assert asyncio.run(_count_attachments()) == 0


def test_clock_get_and_stop_consistent_with_start_for_linked_and_prelink_employees(
    client: TestClient,
) -> None:
    """Finding 2: GET/stop stempling matches start_clock across linked & pre-link clocks."""
    cid, owner_uid = _setup_company(client, email="owner-clk3@audit.no", orgnr="910000012")
    proj = _create_project(client, cid, code="P-CLK3", name="Klokke Synk")

    # 2a. Owner linked to an Employee starts clock via /timelister/meg (employee_id=emp.id)
    owner_emp = _create_employee(
        client,
        cid,
        full_name="Ola Eier",
        fnr="08866995401",
        email="owner-clk3@audit.no",
        user_id=owner_uid,
    )
    t0 = (datetime.now(tz=UTC) - timedelta(hours=1)).isoformat()
    st1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/stempling/start",
        json={"project_id": proj["id"], "activity": "Analyse", "started_at": t0},
    )
    assert st1.status_code == 201, st1.text

    # GET /timer/stempling (employee_id=None) must find the linked owner's running clock!
    got1 = client.get(f"/api/v1/companies/{cid}/timer/stempling")
    assert got1.status_code == 200, got1.text
    assert got1.json()["clock"] is not None
    assert got1.json()["clock"]["employee_id"] == owner_emp["id"]

    # POST /timer/stempling/stopp (employee_id=None) must stop it cleanly (not 404)!
    stop1 = write(client, "POST", f"/api/v1/companies/{cid}/timer/stempling/stopp", json={})
    assert stop1.status_code == 201, stop1.text
    assert stop1.json()["employee_id"] == owner_emp["id"]

    # 2b. Contractor starts pre-link clock, gets linked, manager inspects & stops via ?employee_id
    emp_client, kari_uid = _invite_ansatt(
        client, cid, email="kari-clk3@audit.no", full_name="Kari Prelink"
    )
    st2 = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/stempling/start",
        json={"project_id": proj["id"], "activity": "Utvikling", "started_at": t0},
    )
    assert st2.status_code == 201, st2.text

    kari_emp = _create_employee(
        client,
        cid,
        full_name="Kari Prelink",
        fnr="26829398612",
        email="kari-clk3@audit.no",
        user_id=kari_uid,
    )

    got2 = client.get(f"/api/v1/companies/{cid}/timer/stempling?employee_id={kari_emp['id']}")
    assert got2.status_code == 200, got2.text
    assert got2.json()["clock"] is not None
    assert got2.json()["clock"]["activity"] == "Utvikling"

    stop2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/stempling/stopp",
        json={"employee_id": kari_emp["id"]},
    )
    assert stop2.status_code == 201, stop2.text
    assert stop2.json()["employee_id"] == kari_emp["id"]
    assert stop2.json()["user_id"] == kari_uid

    # 2c. Starting a clock for an unlinked colleague must NOT show up on owner's clock
    colleague = _create_employee(
        client, cid, full_name="Per Kollega", fnr="15859210020", email="per-clk3@audit.no"
    )
    st3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/stempling/start",
        json={
            "project_id": proj["id"],
            "activity": "Kollega-jobb",
            "employee_id": colleague["id"],
            "started_at": t0,
        },
    )
    assert st3.status_code == 201, st3.text
    owner_status = client.get(f"/api/v1/companies/{cid}/timer/stempling")
    assert owner_status.status_code == 200
    assert owner_status.json()["clock"] is None


def test_fx_billing_refreshes_project_after_release_db_before_io(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding 3: project tax_code/name changes during FX I/O are picked up on draft invoice."""
    cid, _ = _setup_company(client, email="owner-fx3@audit.no", orgnr="910000020")
    party_id = _create_customer(client, cid)
    proj = _create_project(
        client,
        cid,
        code="P-FX3",
        name="Gammelt Navn",
        party_id=party_id,
        default_tax_code="3",
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/registreringer",
            json={
                "project_id": proj["id"],
                "worked_on": f"{THIS_YEAR}-05-10",
                "hours": "2.00",
                "activity": "Rådgivning",
            },
        ).status_code
        == 201
    )

    async def _mutate_project_during_fx(currency: str, *, on: date) -> norgesbank.Rate:
        async with _open_session(database_url) as sep_db:
            await sep_db.execute(
                update(Project)
                .where(Project.id == int(proj["id"]), Project.company_id == cid)
                .values(default_tax_code="0", name="Oppdatert Eksportprosjekt")
            )
            await sep_db.commit()
        return norgesbank.Rate(
            currency_code=currency,
            quoted_on=on,
            kroner_per_unit=Decimal("10.00"),
        )

    monkeypatch.setattr(faktura_validation, "lookup_exchange_rate", _mutate_project_during_fx)
    billed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{proj['id']}/fakturer",
        json={"currency_code": "EUR"},
    )
    assert billed.status_code == 201, billed.text
    body = billed.json()
    # Tax code changed from "3" (25% VAT) to "0" (0% VAT) during FX lookup -> vat_total must be 0!
    assert body["vat_total"] == "0.00"
    assert body["project_name"] == "Oppdatert Eksportprosjekt"

    doc = client.get(f"/api/v1/companies/{cid}/faktura/{body['document_id']}").json()
    assert "Oppdatert Eksportprosjekt" in doc["note"]
    assert doc["lines"][0]["tax_code"] == "0"
    assert "Oppdatert Eksportprosjekt" in doc["lines"][0]["description"]


def test_update_project_acquires_for_update_lock(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding 4: update_project locks the Project row FOR UPDATE."""
    cid, _ = _setup_company(client, email="owner-upd3@audit.no", orgnr="910000039")
    proj = _create_project(client, cid, code="P-UPD3", name="Lås Test")

    calls: list[bool] = []
    real_get_project = timer_service.get_project

    async def _spy_get_project(*args: Any, **kwargs: Any) -> Project:
        calls.append(bool(kwargs.get("for_update", False)))
        return await real_get_project(*args, **kwargs)

    monkeypatch.setattr(timer_service, "get_project", _spy_get_project)
    res = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timer/prosjekter/{proj['id']}",
        json={"name": "Låst Oppdatert"},
    )
    assert res.status_code == 200, res.text
    assert calls and calls[0] is True


def test_team_weekly_overview_includes_deactivated_employees_with_week_activity(
    client: TestClient, database_url: str
) -> None:
    """Finding 5: deactivated staff with hours/periods or membership stay visible in team view."""
    cid, _ = _setup_company(client, email="owner-team3@audit.no", orgnr="910000047")
    proj = _create_project(client, cid, code="P-TM3", name="Team Historikk")

    # 1. Linked employee logs hours & submits week, then is marked is_active=False
    kari_emp = _create_employee(
        client, cid, full_name="Kari Sluttet", fnr="26829398612", email="kari-tm3@audit.no"
    )
    kari_client, kari_uid = _invite_ansatt(
        client,
        cid,
        email="kari-tm3@audit.no",
        full_name="Kari Sluttet",
        employee_id=int(kari_emp["id"]),
    )
    week_monday = date(THIS_YEAR, 4, 6)
    while week_monday.weekday() != 0:
        week_monday += timedelta(days=1)
    week_sunday = week_monday + timedelta(days=6)

    assert (
        write(
            kari_client,
            "POST",
            f"/api/v1/companies/{cid}/timelister/meg/registreringer",
            json={
                "project_id": proj["id"],
                "worked_on": week_monday.isoformat(),
                "hours": "7.50",
                "activity": "Overlevering",
            },
        ).status_code
        == 201
    )
    assert (
        write(
            kari_client,
            "POST",
            f"/api/v1/companies/{cid}/timelister/meg/perioder",
            json={
                "period_start": week_monday.isoformat(),
                "period_end": week_sunday.isoformat(),
            },
        ).status_code
        == 201
    )

    # 2. Unlinked employee logs hours & submits week, then is marked is_active=False
    per_emp = _create_employee(
        client, cid, full_name="Per Historisk", fnr="08866995401", email="per-tm3@audit.no"
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/registreringer",
            json={
                "project_id": proj["id"],
                "employee_id": per_emp["id"],
                "worked_on": week_monday.isoformat(),
                "hours": "5.00",
                "activity": "Arkiv",
            },
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/timelister/perioder",
            json={
                "employee_id": per_emp["id"],
                "period_start": week_monday.isoformat(),
                "period_end": week_sunday.isoformat(),
            },
        ).status_code
        == 201
    )

    # 3. Unlinked employee with ZERO entries/periods marked is_active=False should stay hidden
    idle_emp = _create_employee(
        client, cid, full_name="Inaktiv Uten Timer", fnr="15859210020", email="idle-tm3@audit.no"
    )

    async def _deactivate_employees() -> None:
        async with _open_session(database_url) as db:
            await db.execute(
                update(Employee)
                .where(
                    Employee.company_id == cid,
                    Employee.id.in_([int(kari_emp["id"]), int(per_emp["id"]), int(idle_emp["id"])]),
                )
                .values(is_active=False)
            )
            await db.commit()

    asyncio.run(_deactivate_employees())

    team = client.get(
        f"/api/v1/companies/{cid}/timer/timelister/team?dato={week_monday.isoformat()}"
    )
    assert team.status_code == 200, team.text
    tbody = team.json()
    assert tbody["total_hours"] == "12.50"
    assert tbody["submitted_count"] == 2

    kari_row = next(m for m in tbody["members"] if m["user_id"] == kari_uid)
    assert kari_row["employee_id"] == kari_emp["id"]
    assert kari_row["total_worked_hours"] == "7.50"
    assert kari_row["period_status"] == "innsendt"

    per_row = next(m for m in tbody["members"] if m["employee_id"] == per_emp["id"])
    assert per_row["total_worked_hours"] == "5.00"
    assert per_row["period_status"] == "innsendt"

    assert not any(m["employee_id"] == idle_emp["id"] for m in tbody["members"])
