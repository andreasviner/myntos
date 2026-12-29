"""Regression tests for Pass 2 audit of ``be-timer-ansattportal``."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.api.files import read_upload_capped as orig_read_upload_capped
from myntos.api.v1.ansattportal import claims as ansatt_claims
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.service import validation as faktura_validation
from myntos.domain.identity.models import User
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employee
from myntos.domain.timer import entries as timer_entries
from myntos.domain.timer import project_dimension
from myntos.domain.timer import self_service as timer_self_service
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.errors import ProjectNotFoundError, TimeEntryNotFoundError
from myntos.domain.timer.models import Project, ProjectMilestoneInvoice
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write

THIS_YEAR = date.today().year
OVER_INT32 = 2_147_483_648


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
        organization_name="Audit Holding AS",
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
            "name": "Audit Timer Pass2 AS",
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
            "name": "Fjord Kunde AS",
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
    billing_type: str = "timepris",
    fixed_price_amount: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": code,
        "name": name,
        "default_hourly_rate": "1000.00",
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


def test_reassign_entries_for_redated_invoice_moves_project_milestone(
    client: TestClient, database_url: str, tmp_path: Any
) -> None:
    """Handoff #1: reassign_entries_for_redated_invoice also updates ProjectMilestoneInvoice."""
    cid, owner_uid = _setup_company(client, email="owner-ms@audit.no", orgnr="910000004")
    party_id = _create_customer(client, cid)
    proj = _create_project(
        client,
        cid,
        code="P-MS",
        name="Fastpris Milestein",
        party_id=party_id,
        billing_type="fastpris",
        fixed_price_amount="100000.00",
    )

    akonto = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{proj['id']}/akonto-faktura",
        json={"percent": "50.00", "delivery_date": date.today().isoformat()},
    )
    assert akonto.status_code == 201, akonto.text
    doc1_id = int(akonto.json()["document_id"])
    ms_id = int(akonto.json()["milestone_id"])

    # Issue original invoice, create a replacement draft + issue it, credit original,
    # and reassign via reassign_entries_for_redated_invoice (as etterfakturering does).
    storage = LocalDocumentStorage(tmp_path)

    async def _run_reassignment() -> int:
        async with _open_session(database_url) as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            assert company is not None
            doc1 = await faktura_service.issue(
                db, storage, company=company, document_pk=doc1_id, user_id=owner_uid
            )
            repl_draft = await faktura_service.create_draft(
                db,
                company=company,
                party_pk=party_id,
                delivery_date=date.today(),
                delivery_place="Oslo",
                project_id=int(proj["id"]),
                lines=[
                    faktura_service.LineInput(
                        description="A-konto erstatning",
                        quantity=Decimal("1"),
                        unit_code="EA",
                        unit_price=Decimal("50000.00"),
                        tax_code="3",
                    )
                ],
            )
            doc2 = await faktura_service.issue(
                db, storage, company=company, document_pk=repl_draft.id, user_id=owner_uid
            )
            await faktura_service.credit_note(
                db,
                storage,
                company=company,
                document_pk=doc1.id,
                note="Etterfakturering",
                user_id=owner_uid,
                release_time_entries=False,
            )
            await timer_entries.reassign_entries_for_redated_invoice(
                db,
                company_id=cid,
                from_document_id=doc1.id,
                to_document_id=doc2.id,
                invoiced_at=doc2.issued_at,
            )
            await db.commit()

            ms_row = await db.scalar(
                select(ProjectMilestoneInvoice).where(ProjectMilestoneInvoice.id == ms_id)
            )
            assert ms_row is not None
            assert ms_row.sales_document_id == doc2.id
            return doc2.id

    doc2_id = asyncio.run(_run_reassignment())

    # Remaining contract value must stay 50 000.00 (not reopen to 100 000.00!)
    prof = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{proj['id']}/lonnsomhet")
    assert prof.status_code == 200, prof.text
    assert prof.json()["remaining_contract_value_nok"] == "50000.00"
    assert prof.json()["milestone_invoices"][0]["sales_document_id"] == doc2_id


def test_pg_int32_guards_across_timer_and_ansattportal(
    client: TestClient, database_url: str
) -> None:
    """Handoff #2 + systemic INT32 guards prevent PostgreSQL DataError 500 on huge/<=0 IDs."""
    cid, _ = _setup_company(client, email="owner-int32@audit.no", orgnr="910000012")
    party_id = _create_customer(client, cid)
    proj = _create_project(client, cid, code="P-I32", name="Int32 Prosjekt", party_id=party_id)
    emp = _create_employee(
        client, cid, full_name="Kari Grense", fnr="26829398612", email="kari-i32@audit.no"
    )
    emp_client, _ = _invite_ansatt(
        client,
        cid,
        email="kari-i32@audit.no",
        full_name="Kari Grense",
        employee_id=int(emp["id"]),
        portal="ansatt",
    )

    # Direct domain guard in resolve_project_dimension_ids (handoff #2)
    async def _check_dim_ids() -> None:
        async with _open_session(database_url) as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            assert company is not None
            for bad_id in (0, -1, OVER_INT32):
                with pytest.raises(ProjectNotFoundError):
                    await project_dimension.resolve_project_dimension_ids(
                        db, company=company, project_id=bad_id
                    )

    asyncio.run(_check_dim_ids())

    # Manager /timer endpoints
    assert (
        client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{OVER_INT32}/oversikt").status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{OVER_INT32}/lonnsomhet").status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/prosjekter/{OVER_INT32}/akonto-faktura",
            json={"percent": "10.00"},
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/timer/registreringer?project_id={OVER_INT32}"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/timer/registreringer?employee_id={OVER_INT32}"
        ).status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/timer/registreringer?offset={OVER_INT32}").status_code
        == 422
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/timer/registreringer/{OVER_INT32}",
            json={"activity": "X"},
        ).status_code
        == 404
    )
    assert (
        write(
            client, "DELETE", f"/api/v1/companies/{cid}/timer/viderefakturering/{OVER_INT32}"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/timer/viderefakturering?offset={OVER_INT32}"
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/prosjekter/{proj['id']}/fakturer",
            json={"entry_ids": [OVER_INT32]},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/prosjekter/{proj['id']}/fakturer",
            json={"entry_ids": [], "expense_ids": [OVER_INT32]},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/timer/prosjekter/{proj['id']}/medlemmer",
            json={"restrict_members": True, "user_ids": [OVER_INT32]},
        ).status_code
        == 422
    )
    assert (
        write(
            client, "DELETE", f"/api/v1/companies/{cid}/timer/aktiviteter/{OVER_INT32}"
        ).status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/timer/ansatt-innstillinger/{OVER_INT32}").status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/timer/stempling?employee_id={OVER_INT32}").status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/stempling/stopp",
            json={"clock_id": OVER_INT32},
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/timer/timelister/perioder?employee_id={OVER_INT32}"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/timer/timelister/perioder?offset={OVER_INT32}"
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/timelister/perioder/{OVER_INT32}/godkjenn",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/timelister/perioder/{OVER_INT32}/overfor-lonn",
            json={},
        ).status_code
        == 404
    )

    # Create + approve a period to verify payroll_run_id=OVER_INT32 -> 404 payroll_run_not_found
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/registreringer",
            json={
                "project_id": proj["id"],
                "employee_id": emp["id"],
                "worked_on": f"{THIS_YEAR}-05-05",
                "hours": "7.50",
                "activity": "Utvikling",
            },
        ).status_code
        == 201
    )
    sub = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder",
        json={
            "employee_id": emp["id"],
            "period_start": f"{THIS_YEAR}-05-04",
            "period_end": f"{THIS_YEAR}-05-10",
        },
    )
    assert sub.status_code == 201, sub.text
    period_id = int(sub.json()["id"])
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/godkjenn",
        ).status_code
        == 200
    )
    r_pr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/overfor-lonn",
        json={"payroll_run_id": OVER_INT32},
    )
    assert r_pr.status_code == 404, r_pr.text
    assert r_pr.json()["code"] == "payroll_run_not_found"

    # Employee self-service /timelister/meg & /ansatt & /min-lonn endpoints
    assert (
        write(
            emp_client,
            "POST",
            f"/api/v1/companies/{cid}/timelister/meg/registreringer",
            json={
                "project_id": OVER_INT32,
                "worked_on": f"{THIS_YEAR}-05-12",
                "hours": "2.00",
                "activity": "Test",
            },
        ).status_code
        == 404
    )
    assert (
        emp_client.get(
            f"/api/v1/companies/{cid}/min-lonn/lonnsslipper/{OVER_INT32}/pdf"
        ).status_code
        == 404
    )
    assert (
        write(
            emp_client, "POST", f"/api/v1/companies/{cid}/ansatt/vakter/{OVER_INT32}/ta"
        ).status_code
        == 404
    )
    assert (
        write(
            emp_client,
            "POST",
            f"/api/v1/companies/{cid}/ansatt/vakter/{OVER_INT32}/bytte",
            json={"reason": "Syk"},
        ).status_code
        == 404
    )
    assert (
        write(
            emp_client, "DELETE", f"/api/v1/companies/{cid}/ansatt/fravaer/{OVER_INT32}"
        ).status_code
        == 404
    )
    assert (
        write(
            emp_client, "DELETE", f"/api/v1/companies/{cid}/ansatt/utlegg/{OVER_INT32}"
        ).status_code
        == 404
    )
    assert (
        write(
            emp_client,
            "POST",
            f"/api/v1/companies/{cid}/ansatt/utlegg/{OVER_INT32}/vedlegg",
            files={"file": ("kvittering.pdf", b"%PDF-1.4\n", "application/pdf")},
        ).status_code
        == 404
    )


def test_closed_company_lock_blocks_timer_writes(client: TestClient, database_url: str) -> None:
    """Concurrently closed companies must fail with CompanyNotFoundError (404) under lock."""
    cid, owner_uid = _setup_company(client, email="owner-closed@audit.no", orgnr="910000020")

    async def _run_closed() -> None:
        async with _open_session(database_url) as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            user = await db.scalar(select(User).where(User.id == owner_uid))
            assert company is not None and user is not None
            await db.execute(update(Company).where(Company.id == cid).values(closed_at=utc_now()))
            await db.flush()

            with pytest.raises(CompanyNotFoundError):
                await timer_service.create_project(db, company=company, user=user, name="Lukket")

            with pytest.raises(CompanyNotFoundError):
                await timer_self_service.submit_self_timesheet_period(
                    db,
                    company=company,
                    user=user,
                    period_start=date(THIS_YEAR, 4, 1),
                    period_end=date(THIS_YEAR, 4, 7),
                )
            await db.rollback()

    asyncio.run(_run_closed())


def test_linked_user_cannot_start_duplicate_unlinked_stopwatch(client: TestClient) -> None:
    """A user linked to an Employee cannot open a second clock with employee_id=None."""
    cid, owner_uid = _setup_company(client, email="owner-dupclk@audit.no", orgnr="910000039")
    proj = _create_project(client, cid, code="P-CLK2", name="Klokke 2")
    _create_employee(
        client,
        cid,
        full_name="Ola Eier",
        fnr="08866995401",
        email="owner-dupclk@audit.no",
        user_id=owner_uid,
    )

    # Start stopwatch through self-service (attaches employee_id automatically)
    st1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/stempling/start",
        json={"project_id": proj["id"], "activity": "Arbeid"},
    )
    assert st1.status_code == 201, st1.text

    # Attempting to start another stopwatch via manager endpoint with employee_id=None -> 409
    st2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/stempling/start",
        json={"project_id": proj["id"], "activity": "Duplikat", "employee_id": None},
    )
    assert st2.status_code == 409, st2.text
    assert st2.json()["code"] == "active_clock_exists"


def test_owner_check_under_lock_and_receipt_upload_unlink_toctou(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ownership is re-verified under TimeEntry FOR UPDATE and after upload I/O."""
    cid, owner_uid = _setup_company(client, email="owner-toctou@audit.no", orgnr="910000047")
    proj = _create_project(client, cid, code="P-TOC", name="TOCTOU Prosjekt")
    emp = _create_employee(
        client, cid, full_name="Kari Toc", fnr="26829398612", email="kari-toc@audit.no"
    )
    emp_client, emp_uid = _invite_ansatt(
        client,
        cid,
        email="kari-toc@audit.no",
        full_name="Kari Toc",
        employee_id=int(emp["id"]),
        portal="ansatt",
    )

    # 1. Verify owner_check parameter on update_time_entry & delete_time_entry rejects mismatch
    entry_res = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer",
        json={
            "project_id": proj["id"],
            "worked_on": f"{THIS_YEAR}-05-14",
            "hours": "2.00",
            "activity": "Test",
        },
    )
    assert entry_res.status_code == 201, entry_res.text
    entry_id = int(entry_res.json()["id"])

    async def _check_owner_lock() -> None:
        async with _open_session(database_url) as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            assert company is not None
            with pytest.raises(TimeEntryNotFoundError):
                await timer_entries.update_time_entry(
                    db,
                    company=company,
                    entry_id=entry_id,
                    activity="Hacked",
                    owner_check=lambda _e: False,
                )
            with pytest.raises(TimeEntryNotFoundError):
                await timer_entries.delete_time_entry(
                    db,
                    company=company,
                    entry_id=entry_id,
                    owner_check=lambda _e: False,
                )
            await db.rollback()

    asyncio.run(_check_owner_lock())

    # 2. Verify attach_own_claim_receipt rejects 404 if Employee is unlinked during upload I/O
    claim_res = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg",
        json={
            "claim_type": "utlegg",
            "title": "Bussbillett",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": f"{THIS_YEAR}-05-14",
                    "description": "Buss",
                    "gross_amount": "45.00",
                }
            ],
        },
    )
    assert claim_res.status_code == 201, claim_res.text
    claim_id = int(claim_res.json()["id"])
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn").status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor",
            json={"posting_date": f"{THIS_YEAR}-05-14"},
        ).status_code
        == 200
    )

    async def _unlink_during_upload(*args: Any, **kwargs: Any) -> bytes:
        data = await orig_read_upload_capped(*args, **kwargs)
        async with _open_session(database_url) as sep_db:
            await sep_db.execute(
                update(Employee)
                .where(Employee.id == int(emp["id"]), Employee.company_id == cid)
                .values(user_id=None)
            )
            await sep_db.commit()
        return data

    monkeypatch.setattr(ansatt_claims, "read_upload_capped", _unlink_during_upload)
    att_res = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg/{claim_id}/vedlegg",
        files={"file": ("kvittering.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
    )
    assert att_res.status_code == 404, att_res.text
    assert att_res.json()["code"] == "travel_claim_not_found"
    assert owner_uid > 0 and emp_uid > 0


def test_ensure_project_dimension_recovers_from_concurrent_duplicate(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_ensure_project_dimension_type recovers if a concurrent request created PROSJEKT first."""
    cid, _ = _setup_company(client, email="owner-dim@audit.no", orgnr="910000055")

    async def _run_dim_race() -> None:
        async with _open_session(database_url) as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            assert company is not None

            real_create = dimension_service.create_dimension
            called = False

            async def _racing_create(session: Any, **kwargs: Any) -> Any:
                nonlocal called
                called = True
                # Simulate concurrent transaction creating PROSJEKT right before us
                await real_create(session, **kwargs)
                raise dimension_service.DuplicateDimensionError("concurrent duplicate")

            monkeypatch.setattr(dimension_service, "create_dimension", _racing_create)
            dim = await project_dimension._ensure_project_dimension_type(db, company)
            assert called is True
            assert dim.code == "PROSJEKT"
            await db.commit()

    asyncio.run(_run_dim_race())


def test_fx_billing_validates_before_external_norges_bank_io_and_get_access_readonly(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FX billing must reject invalid date range / nothing-to-invoice before Norges Bank I/O."""
    cid, _ = _setup_company(client, email="owner-fx@audit.no", orgnr="910000063")
    party_id = _create_customer(client, cid)
    proj = _create_project(client, cid, code="P-FX", name="FX Prosjekt", party_id=party_id)

    async def _forbid_network(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("lookup_exchange_rate should not be called on 422/409")

    monkeypatch.setattr(faktura_validation, "lookup_exchange_rate", _forbid_network)

    r_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{proj['id']}/fakturer",
        json={
            "currency_code": "EUR",
            "date_from": f"{THIS_YEAR}-06-10",
            "date_to": f"{THIS_YEAR}-06-01",
        },
    )
    assert r_inv.status_code == 422, r_inv.text

    r_empty = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{proj['id']}/fakturer",
        json={"currency_code": "EUR"},
    )
    assert r_empty.status_code == 409, r_empty.text
    assert r_empty.json()["code"] == "nothing_to_invoice"

    # Verify GET .../medlemmer works cleanly without acquiring FOR UPDATE
    captured_for_update: list[bool] = []
    real_get_project = timer_service.get_project

    async def _spy_get_project(*args: Any, **kwargs: Any) -> Project:
        captured_for_update.append(bool(kwargs.get("for_update", False)))
        return await real_get_project(*args, **kwargs)

    monkeypatch.setattr(timer_service, "get_project", _spy_get_project)
    r_mem = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{proj['id']}/medlemmer")
    assert r_mem.status_code == 200, r_mem.text
    assert captured_for_update == [False]
    assert (date.today() + timedelta(days=1)) > date.today()
