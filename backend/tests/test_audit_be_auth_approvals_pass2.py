"""Pass-2 deep-audit regression tests for ``be-auth-approvals``.

Covers every security, TOCTOU, concurrency, and handoff fix from Pass 2:
- Handoff #2: ``approvals._received_body`` calls ``await request.json()`` when
  ``raw_body is None`` (converting ``RecursionError`` to ``RequestValidationError``),
  and ``hold()`` enforces ``agent_approval_max_bytes`` eagerly on chunked
  ``multipart/form-data`` sent to JSON routes and chunked
  ``application/x-www-form-urlencoded`` sent to form/file routes.
- Demoted ``viewer`` (or ``ansatt``) blocked in ``approve()`` BEFORE claiming
  ``RUNNING`` or mutating ``AgentKey.psd2_read_allowed`` / ``mottak_mail_read_allowed``;
  routes without ``x-myntos-key-scope`` fail closed before mutating ``AgentKey``.
- ``decline()`` refuses ``expired`` and ``key_stopped`` approvals with 409
  ``approval_not_pending``; ``forget_files()`` spares ``RUNNING`` files even if
  the key is revoked mid-replay; demoted ``ansatt`` does not settle ``FILING`` rows.
- TOCTOU fingerprint coverage for:
  - ``TravelClaimItem.tax_code`` / ``account_number`` swaps with identical ``gross_amount``,
  - ``NavRefundClaim.aga_refund_amount`` mutations,
  - ``POST .../fravaer/registreringer/{absence_id}/nav-refusjon`` salary & AGA zone drift,
  - ``DividendDecision.decision_date`` and ``DividendPayout`` mutations.
- ``approvals.run()`` refuses non-canonical/traversal attachment target IDs.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Any

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from fastapi import FastAPI, File, Form, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import Request as StarletteRequest

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import approvals
from myntos.auth.approval_fingerprints import compute_target_fingerprint
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.fravaer.models import AbsenceKind, AbsenceRecord, AbsenceStatus
from myntos.domain.identity.errors import ApprovalTooLargeError
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalKind,
    AgentApprovalStatus,
    AgentKey,
    AgentKeyScope,
    FilingType,
)
from myntos.domain.laan.models import DividendDecision, DividendPayout, DividendStatus
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employment, NavRefundClaim, NavRefundKind, PayrollSettings
from myntos.domain.reise.models import ClaimType, TravelClaim, TravelClaimItem
from tests.conftest import (
    PASSWORD,
    insert_mva_filing,
    join_company,
    login_with_password,
    write,
)
from tests.test_agent_approvals import PDF_BYTES, _asking, _books, _pay
from tests.test_fravaer import FNR_YOUNG, _setup_employee

THIS_YEAR = utc_now().year
PRIOR_YEAR = THIS_YEAR - 1


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _run_db(client: TestClient, coro_fn: Any) -> Any:
    factory = _sessions(client)

    async def _go() -> Any:
        async with factory() as db:
            res = await coro_fn(db)
            await db.commit()
            return res

    return asyncio.run(_go())


# --- 1. Handoff #2 + bounded chunked reads on mismatched Content-Types --------


def test_received_body_direct_recursion_error_and_chunked_content_type_caps(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``_received_body`` catches ``RecursionError``; ``hold()`` bounds mismatched streams."""

    class _FakeRoute:
        body_field = None

    class _FakeRequest:
        def __init__(self) -> None:
            self.headers = {"content-type": "application/json"}

        async def body(self) -> bytes:
            return b"[[[]]]"

        async def json(self) -> Any:
            raise RecursionError("depth")

    with pytest.raises(RequestValidationError) as exc_info:
        asyncio.run(approvals._received_body(_FakeRequest(), _FakeRoute()))  # type: ignore[arg-type]
    assert exc_info.value.errors()[0]["type"] == "json_invalid"

    # Verify hold() caps chunked multipart/form-data on a JSON route and chunked
    # application/x-www-form-urlencoded on a File/Form route before reading extra chunks.
    books = _books(client)
    cid = int(books["id"])
    _ = _asking(client, cid)
    app = client.app
    assert isinstance(app, FastAPI)

    class _JsonBody(BaseModel):
        amount: str

    mini = FastAPI()

    @mini.post("/api/v1/companies/{company_id}/cashflow")
    async def _json_ep(company_id: int, body: _JsonBody) -> dict[str, Any]:
        return {"company_id": company_id, "amount": body.amount}

    @mini.post("/api/v1/companies/{company_id}/mva/importer-xml")
    async def _form_ep(
        company_id: int,
        file: Annotated[UploadFile, File()],
        note: Annotated[str | None, Form()] = None,
    ) -> dict[str, Any]:
        return {"company_id": company_id, "filename": file.filename, "note": note}

    json_route = next(
        r
        for r in mini.routes
        if isinstance(r, APIRoute) and r.path == "/api/v1/companies/{company_id}/cashflow"
    )
    form_route = next(
        r
        for r in mini.routes
        if isinstance(r, APIRoute) and r.path == "/api/v1/companies/{company_id}/mva/importer-xml"
    )

    monkeypatch.setenv("AGENT_APPROVAL_MAX_BYTES", "2048")
    get_settings.cache_clear()
    try:
        for target_route, path_str, ctype in (
            (json_route, f"/api/v1/companies/{cid}/cashflow", b"multipart/form-data; boundary=x"),
            (
                form_route,
                f"/api/v1/companies/{cid}/mva/importer-xml",
                b"application/x-www-form-urlencoded",
            ),
        ):
            chunks_sent = 0

            async def _receive() -> dict[str, Any]:
                nonlocal chunks_sent
                chunks_sent += 1
                if chunks_sent <= 10:
                    return {"type": "http.request", "body": b"a" * 1024, "more_body": True}
                return {"type": "http.request", "body": b"", "more_body": False}

            req = StarletteRequest(
                {
                    "type": "http",
                    "method": "POST",
                    "path": path_str,
                    "query_string": b"",
                    "headers": [(b"content-type", ctype)],
                    "route": target_route,
                    "path_params": {"company_id": str(cid)},
                    "app": app,
                },
                receive=_receive,
            )

            async def _call_hold(db: AsyncSession, r: StarletteRequest = req) -> None:
                key = await db.scalar(select(AgentKey).where(AgentKey.company_id == cid))
                assert key is not None
                await approvals.hold(
                    r,
                    db,
                    key,
                    scope=AgentKeyScope.POST,
                    label="test",
                )

            with pytest.raises(ApprovalTooLargeError):
                _run_db(client, _call_hold)
            # Stopped on chunk 3 (3072 > 2048), never buffered chunks 4..10!
            assert chunks_sent == 3
    finally:
        get_settings.cache_clear()


# --- 2. Demoted viewer/employee & closed-route authorization in approve() -----


def test_demoted_viewer_cannot_approve_stale_post_psd2_or_grant_psd2_future(
    client: TestClient,
) -> None:
    """Demoting a member to ``viewer`` blocks stale ``post`` approvals before mutating key."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})

    join_company(client, cid, email="ola-viewer@example.no", role="member")
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Ola-key", "scopes": ["read", "write"], "approval_scopes": ["post"]},
    )
    assert made.status_code == 201, made.text
    ola_key_id = int(made.json()["key"]["id"])
    tok = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": made.json()["connection_key"]},
    )
    assert tok.status_code == 200, tok.text
    ola_hdr = {"Authorization": f"Bearer {tok.json()['access_token']}"}

    # Hold a POST cashflow approval (post scope) + simulate a held POST PSD2 approval.
    held = _pay(client, cid, ola_hdr)
    assert held.status_code == 202, held.text
    approval_id = int(held.json()["approval_id"])

    async def _mark_psd2(db: AsyncSession) -> None:
        row = await db.get(AgentApproval, approval_id)
        assert row is not None
        row.is_psd2 = True

    _run_db(client, _mark_psd2)

    # Owner demotes Ola from member -> viewer (still has AGENT_KEY_CREATE & LEDGER_READ!).
    assert login_with_password(client, "kari@example.no", PASSWORD).status_code == 200
    members = client.get(f"/api/v1/companies/{cid}/members").json()
    ola_uid = next(int(m["user_id"]) for m in members if m["email"] == "ola-viewer@example.no")
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/members/{ola_uid}",
            json={"role": "viewer"},
        ).status_code
        == 200
    )

    # Demoted viewer tries approving the stale POST approval with allow_psd2_future=True.
    assert login_with_password(client, "ola-viewer@example.no", PASSWORD).status_code == 200
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": [], "allow_psd2_future": True},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "permission_denied"

    async def _inspect(db: AsyncSession) -> tuple[AgentApprovalStatus, bool]:
        app_row = await db.get(AgentApproval, approval_id)
        key_row = await db.get(AgentKey, ola_key_id)
        assert app_row is not None and key_row is not None
        return app_row.status, bool(key_row.psd2_read_allowed)

    st, psd2_flag = _run_db(client, _inspect)
    assert st is AgentApprovalStatus.PENDING
    assert psd2_flag is False


def test_demoted_employee_cannot_approve_stale_books_write_or_settle_filings(
    client: TestClient,
) -> None:
    """Demoted ``ansatt`` cannot approve stale books writes or settle legacy filing rows."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})

    join_company(client, cid, email="ola-emp@example.no", role="member")
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Ola-emp-key", "scopes": ["read"], "approval_scopes": ["write", "post"]},
    )
    assert made.status_code == 201, made.text
    ola_key_id = int(made.json()["key"]["id"])
    tok = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": made.json()["connection_key"]},
    )
    assert tok.status_code == 200, tok.text
    ola_hdr = {"Authorization": f"Bearer {tok.json()['access_token']}"}

    # Hold a books write (creating a party has target_fingerprint=None).
    held_party = client.post(
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Testkunde AS"},
        headers=ola_hdr,
    )
    assert held_party.status_code == 202, held_party.text
    party_approval_id = int(held_party.json()["approval_id"])

    # Also seed a pending MVA FILING approval for Ola's key and a submitted MvaFiling.
    insert_mva_filing(client, cid, year=PRIOR_YEAR, index=1, status="annet_program")

    async def _seed_filing_req(db: AsyncSession) -> int:
        now = utc_now()
        row = AgentApproval(
            company_id=cid,
            key_id=ola_key_id,
            kind=AgentApprovalKind.FILING,
            status=AgentApprovalStatus.PENDING,
            scope="",
            label=f"at du sender mva-meldingen for 1. termin {PRIOR_YEAR}",
            method="",
            path="",
            query="",
            filing_type=FilingType.MVA_MELDING.value,
            filing_year=PRIOR_YEAR,
            filing_period=1,
            created_at=now,
            expires_at=now + timedelta(days=14),
            files=[],
        )
        db.add(row)
        await db.flush()
        return row.id

    filing_approval_id = _run_db(client, _seed_filing_req)

    # Demote Ola to ansatt (no LEDGER_READ, still has AGENT_KEY_CREATE and WRITE for own routes).
    assert login_with_password(client, "kari@example.no", PASSWORD).status_code == 200
    members = client.get(f"/api/v1/companies/{cid}/members").json()
    ola_uid = next(int(m["user_id"]) for m in members if m["email"] == "ola-emp@example.no")
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/members/{ola_uid}",
            json={"role": "ansatt"},
        ).status_code
        == 200
    )

    assert login_with_password(client, "ola-emp@example.no", PASSWORD).status_code == 200
    # 1. Approving stale books WRITE must return 403 permission_denied before claiming RUNNING.
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{party_approval_id}/godkjenn",
        json={"files": []},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "permission_denied"

    # 2. Reading /godkjenninger as demoted ansatt must NOT settle the legacy FILING row.
    seen = client.get(f"/api/v1/companies/{cid}/godkjenninger/{filing_approval_id}")
    assert seen.status_code == 200, seen.text
    assert seen.json()["status"] == "pending"


def test_approve_fails_closed_when_route_has_no_agent_key_scope(
    client: TestClient,
    database_url: str,
) -> None:
    """An approval pointing at a human-only route fails closed before claiming or mutating key."""
    books = _books(client)
    cid = int(books["id"])
    header = _asking(client, cid)
    held = _pay(client, cid, header).json()
    approval_id = int(held["approval_id"])

    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    try:
        # Point approval at a real OpenAPI route that is closed to agent keys (PUT /agent-access).
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE agent_approval SET method = 'PUT', path = :p, is_psd2 = 1 "
                    "WHERE id = :id"
                ),
                {"p": f"/api/v1/companies/{cid}/agent-access", "id": approval_id},
            )
        refused = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
            json={"files": [], "allow_psd2_future": True},
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == "not_for_agent_keys"

        with engine.connect() as conn:
            st = conn.execute(
                sa.text("SELECT status FROM agent_approval WHERE id = :id"),
                {"id": approval_id},
            ).scalar_one()
        assert st == "pending"
    finally:
        engine.dispose()


# --- 3. decline() on expired/key_stopped + forget_files() on RUNNING+revoked -


def test_decline_refuses_expired_and_key_stopped_and_forget_files_spares_running_revoked(
    client: TestClient,
    database_url: str,
) -> None:
    """``decline()`` rejects expired/stopped rows; ``forget_files`` spares ``RUNNING`` files."""
    books = _books(client)
    cid = int(books["id"])
    header = _asking(client, cid)
    held_exp = _pay(client, cid, header).json()
    held_stopped = _pay(client, cid, header).json()
    held_running = _pay(client, cid, header).json()

    attached = client.post(
        f"/api/v1/companies/{cid}/godkjenninger/{held_running['approval_id']}/vedlegg",
        files={"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")},
        headers=header,
    )
    assert attached.status_code == 201, attached.text

    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    try:
        # Expire held_exp and mark held_running as RUNNING.
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE agent_approval SET created_at = '2020-01-01 00:00:00', "
                    "expires_at = '2020-01-15 00:00:00' WHERE id = :id"
                ),
                {"id": held_exp["approval_id"]},
            )
            conn.execute(
                sa.text("UPDATE agent_approval SET status = 'running' WHERE id = :id"),
                {"id": held_running["approval_id"]},
            )

        # Declining expired approval must return 409 approval_not_pending.
        r_exp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/godkjenninger/{held_exp['approval_id']}/avvis",
            json={"note": "sent"},
        )
        assert r_exp.status_code == 409, r_exp.text
        assert r_exp.json()["code"] == "approval_not_pending"

        # Stop the key: declining held_stopped must return 409 approval_not_pending.
        keys = client.get(f"/api/v1/companies/{cid}/agent-keys").json()
        revoke_resp = write(client, "DELETE", f"/api/v1/companies/{cid}/agent-keys/{keys[0]['id']}")
        assert revoke_resp.status_code in (200, 204)

        r_stopped = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/godkjenninger/{held_stopped['approval_id']}/avvis",
            json={"note": "stoppet"},
        )
        assert r_stopped.status_code == 409, r_stopped.text
        assert r_stopped.json()["code"] == "approval_not_pending"

        # Listing triggers forget_files(): RUNNING bytes must survive even if key is revoked.
        assert client.get(f"/api/v1/companies/{cid}/godkjenninger").status_code == 200
        with engine.connect() as conn:
            content = conn.execute(
                sa.text("SELECT content FROM agent_approval_file WHERE approval_id = :id"),
                {"id": held_running["approval_id"]},
            ).scalar_one()
        assert content == PDF_BYTES
    finally:
        engine.dispose()


# --- 4. TOCTOU fingerprints: TravelClaim, NavRefund, Absence, Dividend -------


def test_toctou_fingerprints_for_travel_claim_nav_refund_absence_and_dividend(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover tax_code/account on TravelClaim, AGA on NavRefund, Absence salary, Dividend payouts."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    try:
        books = _books(client)
        cid = int(books["id"])
        emp_id = _setup_employee(
            client,
            cid,
            full_name="Ola Nordmann",
            fnr=FNR_YOUNG,
            monthly_salary="50000.00",
        )

        async def _fp(path: str, body: dict[str, Any] | None = None) -> str | None:
            async with _sessions(client)() as db:
                comp = await db.get(Company, cid)
                assert comp is not None
                return await compute_target_fingerprint(
                    db,
                    client.app,
                    comp,
                    "POST",
                    path,
                    body=json.dumps(body).encode("utf-8") if body is not None else None,
                )

        # (A) TravelClaim: editing tax_code ("0" -> "1") or account_number with same gross_amount.
        async def _seed_claim(db: AsyncSession) -> tuple[int, int]:
            claim = TravelClaim(
                company_id=cid,
                claim_number=1,
                claim_type=ClaimType.UTLEGG.value,
                claimant_name="Ola Nordmann",
                title="Hotell og reise",
                total_amount=Decimal("2500.00"),
                tax_free_amount=Decimal("2500.00"),
                taxable_amount=Decimal("0.00"),
            )
            item = TravelClaimItem(
                company_id=cid,
                line_no=1,
                item_kind="utlegg",
                occurred_on=date(THIS_YEAR, 3, 10),
                description="Middag",
                gross_amount=Decimal("2500.00"),
                tax_code="0",
                account_number="7350",
                tax_free_amount=Decimal("2500.00"),
                taxable_amount=Decimal("0.00"),
            )
            claim.items.append(item)
            db.add(claim)
            await db.flush()
            return claim.id, item.id

        claim_id, item_id = _run_db(client, _seed_claim)
        claim_path = f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor"
        fp_claim_0 = asyncio.run(_fp(claim_path, {}))
        assert fp_claim_0 is not None

        async def _swap_claim_tax(db: AsyncSession) -> None:
            it = await db.get(TravelClaimItem, item_id)
            assert it is not None
            it.tax_code = "1"

        _run_db(client, _swap_claim_tax)
        fp_claim_1 = asyncio.run(_fp(claim_path, {}))
        assert fp_claim_1 != fp_claim_0

        async def _swap_claim_acct(db: AsyncSession) -> None:
            it = await db.get(TravelClaimItem, item_id)
            assert it is not None
            it.account_number = "7140"

        _run_db(client, _swap_claim_acct)
        assert asyncio.run(_fp(claim_path, {})) != fp_claim_1

        # (B) NavRefundClaim: mutating aga_refund_amount flips fingerprint.
        async def _seed_nav(db: AsyncSession) -> int:
            nav = NavRefundClaim(
                company_id=cid,
                employee_id=emp_id,
                kind=NavRefundKind.SYKEPENGER.value,
                period_from=date(THIS_YEAR, 2, 1),
                period_to=date(THIS_YEAR, 2, 20),
                booked_date=date(THIS_YEAR, 2, 20),
                refund_amount=Decimal("20000.00"),
                feriepenger_refund_amount=Decimal("0.00"),
                aga_rate=Decimal("0.1410"),
                aga_refund_amount=Decimal("2820.00"),
            )
            db.add(nav)
            await db.flush()
            return nav.id

        nav_id = _run_db(client, _seed_nav)
        nav_path = f"/api/v1/companies/{cid}/lonn/nav-refusjon/{nav_id}/utbetalt"
        fp_nav_0 = asyncio.run(_fp(nav_path, {}))
        assert fp_nav_0 is not None

        async def _bump_nav_aga(db: AsyncSession) -> None:
            row = await db.get(NavRefundClaim, nav_id)
            assert row is not None
            row.aga_refund_amount = Decimal("3000.00")

        _run_db(client, _bump_nav_aga)
        assert asyncio.run(_fp(nav_path, {})) != fp_nav_0

        # (C) AbsenceRecord /nav-refusjon: editing employee salary or AGA zone flips fingerprint.
        async def _seed_absence(db: AsyncSession) -> int:
            ab = AbsenceRecord(
                company_id=cid,
                employee_id=emp_id,
                kind=AbsenceKind.SYKEMELDING.value,
                status=AbsenceStatus.GODKJENT.value,
                start_date=date(THIS_YEAR, 3, 1),
                end_date=date(THIS_YEAR, 3, 31),
                workdays=Decimal("22.00"),
                degree_percent=Decimal("100.00"),
                employer_period_days=16,
                nav_period_days=15,
            )
            db.add(ab)
            await db.flush()
            return ab.id

        abs_id = _run_db(client, _seed_absence)
        abs_path = f"/api/v1/companies/{cid}/fravaer/registreringer/{abs_id}/nav-refusjon"
        fp_abs_0 = asyncio.run(_fp(abs_path, {}))
        assert fp_abs_0 is not None

        async def _bump_salary(db: AsyncSession) -> None:
            emp_rel = await db.scalar(
                select(Employment).where(
                    Employment.company_id == cid, Employment.employee_id == emp_id
                )
            )
            assert emp_rel is not None
            emp_rel.monthly_salary = Decimal("62000.00")

        _run_db(client, _bump_salary)
        fp_abs_1 = asyncio.run(_fp(abs_path, {}))
        assert fp_abs_1 != fp_abs_0

        async def _change_aga_zone(db: AsyncSession) -> None:
            ps = await db.scalar(select(PayrollSettings).where(PayrollSettings.company_id == cid))
            if ps is None:
                db.add(PayrollSettings(company_id=cid, aga_zone="5"))
            else:
                ps.aga_zone = "5"

        _run_db(client, _change_aga_zone)
        assert asyncio.run(_fp(abs_path, {})) != fp_abs_1

        # (D) DividendDecision: changing decision_date or adding a payout flips fingerprint.
        async def _seed_dividend(db: AsyncSession) -> int:
            dec = DividendDecision(
                company_id=cid,
                fiscal_year=PRIOR_YEAR,
                decision_date=date(THIS_YEAR, 4, 1),
                kind="tilleggsutbytte",
                total_amount=Decimal("100000.00"),
                status=DividendStatus.UTKAST.value,
            )
            db.add(dec)
            await db.flush()
            return dec.id

        div_id = _run_db(client, _seed_dividend)
        div_path = f"/api/v1/companies/{cid}/utbytte/{div_id}/avsett"
        fp_div_0 = asyncio.run(_fp(div_path, {}))
        assert fp_div_0 is not None

        async def _edit_div_date(db: AsyncSession) -> None:
            dec = await db.get(DividendDecision, div_id)
            assert dec is not None
            dec.decision_date = date(THIS_YEAR, 5, 1)

        _run_db(client, _edit_div_date)
        fp_div_1 = asyncio.run(_fp(div_path, {}))
        assert fp_div_1 != fp_div_0

        async def _add_div_payout(db: AsyncSession) -> None:
            db.add(
                DividendPayout(
                    company_id=cid,
                    decision_id=div_id,
                    paid_on=date(THIS_YEAR, 5, 2),
                    amount=Decimal("40000.00"),
                )
            )

        _run_db(client, _add_div_payout)
        assert asyncio.run(_fp(div_path, {})) != fp_div_1
    finally:
        get_settings.cache_clear()


# --- 5. run() refuses non-canonical/traversal attachment target IDs ----------


def test_run_rejects_non_canonical_attachment_target_id() -> None:
    """``approvals.run`` must never interpolate traversal or non-int IDs into attachment paths."""
    calls: list[str] = []

    async def fake_app(scope: Any, receive: Any, send: Any) -> None:
        del receive
        calls.append(scope["path"])
        await send(
            {
                "type": "http.response.start",
                "status": 201,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": b'{"id": "../99/evil"}'})

    claimed = approvals.Claimed(
        replay=approvals.Replay(
            approval_id=7,
            key_id=1,
            company_id=1,
            method="POST",
            path="/api/v1/companies/1/cashflow",
        ),
        company_id=1,
        method="POST",
        path="/api/v1/companies/1/cashflow",
        query="",
        content_type="application/json",
        body=b"{}",
        form=None,
        form_files=[],
        attachments=[("kvittering.pdf", PDF_BYTES, "application/pdf")],
        attachments_route="/api/v1/companies/{company_id}/cashflow/{id}/dokument",
    )

    outcome = asyncio.run(approvals.run(fake_app, claimed))
    assert outcome.ok is True
    assert calls == ["/api/v1/companies/1/cashflow"]
    result_data = json.loads(outcome.result)
    assert result_data["attachments"][0]["body"]["code"] == "attachment_target_missing"
