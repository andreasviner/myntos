"""Pass-1 deep-audit regression tests for ``be-auth-approvals``.

Covers every security and correctness fix from Pass 1:
- Query-string ``#`` preservation & protocol-relative path rejection in ``approvals._send``
  (plus empty multipart form replay and case-insensitive JSON parsing).
- Demoted ``revisor`` (and disabled ``agent_access_enabled``) blocked in ``approve()``
  and ``add_attachment()`` BEFORE claiming ``RUNNING`` or mutating ``psd2_read_allowed`` /
  ``mottak_mail_read_allowed``.
- Fail-closed route resolution in ``approve()`` when an approval path does not match a
  live OpenAPI operation.
- TOCTOU fingerprint coverage for:
  - A-melding ``Employee.fnr_hmac`` swaps (same ``fnr_masked``),
  - NAV Inntektsmelding ``Employee.fnr_hmac`` swaps,
  - Reminder email (``purring``) invalidated when the parent invoice is paid,
  - MVA filing ``settlement_transaction_pk`` changes,
  - Sales invoice ``InvoiceExtraAttachment.description`` / ``sha256`` changes.
- Pending list pagination no longer starved by newer ``key_stopped`` / ``expired`` rows.
- ``GET .../godkjenninger/{id}/fil`` refuses expired/stopped approvals with 404 even
  before ``forget_files()`` runs; ``forget_files()`` does not wipe ``RUNNING`` files.
- Bounded streaming body cap in ``hold()`` for chunked requests without ``Content-Length``.
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import Request as StarletteRequest

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import approvals
from myntos.auth.approval_fingerprints import compute_target_fingerprint
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.identity.errors import ApprovalTooLargeError
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalFile,
    AgentApprovalStatus,
    AgentKey,
)
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employee
from myntos.domain.mva.models import MvaFiling
from myntos.integrations.altinn import systemregister
from tests.conftest import (
    PASSWORD,
    agent_header,
    insert_mva_filing,
    insert_system_user,
    join_company,
    login_with_password,
    write,
)
from tests.test_agent_approvals import PDF_BYTES, _approve, _asking, _books, _pay
from tests.test_faktura_api import create_draft, issue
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


# --- 1. Replay query '#' preservation, path safety, empty form, JSON case ----


def test_send_preserves_literal_hash_in_query_and_rejects_protocol_relative_path() -> None:
    """``_send`` must not drop ``#...`` query fragments or accept ``//host`` paths."""
    seen: list[tuple[str, bytes, str | None]] = []

    async def fake_app(scope: Any, receive: Any, send: Any) -> None:
        del receive
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        seen.append((scope["path"], scope["query_string"], headers.get("content-type")))
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"Application/JSON; charset=utf-8")],
            }
        )
        await send({"type": "http.response.body", "body": b'{"ok": true}'})

    replay = approvals.Replay(
        approval_id=1,
        key_id=1,
        company_id=1,
        method="POST",
        path="/api/v1/companies/1/mva/importer-xml",
    )

    async def _exercise() -> approvals._Answer:
        # 1. Literal '#' in query must survive intact into ASGI scope['query_string'].
        ans = await approvals._send(
            fake_app,
            replay,
            method="POST",
            path="/api/v1/companies/1/mva/importer-xml",
            query="book_settlement=true&dry_run=false&x=1#&dry_run=true",
        )
        # 2. Empty multipart form (fields={}, files=None) must not replay stale boundary header.
        await approvals._send(
            fake_app,
            replay,
            method="POST",
            path="/api/v1/companies/1/mva/importer-xml",
            content_type="multipart/form-data; boundary=stale-boundary",
            fields={},
            files=None,
        )
        # 3. Protocol-relative path must be refused.
        with pytest.raises(ValueError, match="origin-form"):
            await approvals._send(
                fake_app,
                replay,
                method="POST",
                path="//evil.example/api/v1/companies/1/cashflow",
            )
        return ans

    answer = asyncio.run(_exercise())
    assert answer.parsed() == {"ok": True}
    assert seen[0][0] == "/api/v1/companies/1/mva/importer-xml"
    assert seen[0][1] == b"book_settlement=true&dry_run=false&x=1#&dry_run=true"
    assert seen[1][2] != "multipart/form-data; boundary=stale-boundary"


# --- 2. Demoted revisor / disabled agent access cannot mutate key flags ------


def test_demoted_revisor_cannot_approve_or_grant_psd2_future_or_attach(
    client: TestClient,
) -> None:
    """Demoting a member to ``revisor`` must block ``approve()`` before mutating ``AgentKey``."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})

    # Invite Ola as member; Ola creates a key and queues a PSD2 read + a cashflow payment.
    join_company(client, cid, email="ola-rev@example.no", role="member")
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Ola-agent", "scopes": ["read", "write"], "approval_scopes": ["post"]},
    )
    assert made.status_code == 201, made.text
    ola_key_id = int(made.json()["key"]["id"])
    tok = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": made.json()["connection_key"]},
    )
    assert tok.status_code == 200, tok.text
    ola_key_hdr = {"Authorization": f"Bearer {tok.json()['access_token']}"}

    psd2_held = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/oversikt",
        headers=ola_key_hdr,
    )
    assert psd2_held.status_code == 202, psd2_held.text
    psd2_approval_id = int(psd2_held.json()["approval_id"])

    pay_held = _pay(client, cid, ola_key_hdr)
    assert pay_held.status_code == 202, pay_held.text
    pay_approval_id = int(pay_held.json()["approval_id"])

    # Owner demotes Ola from member to revisor (revisor has LEDGER_READ but no AGENT_KEY_CREATE).
    assert login_with_password(client, "kari@example.no", PASSWORD).status_code == 200
    members = client.get(f"/api/v1/companies/{cid}/members").json()
    ola_user_id = next(int(m["user_id"]) for m in members if m["email"] == "ola-rev@example.no")
    demote = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/members/{ola_user_id}",
        json={"role": "revisor"},
    )
    assert demote.status_code == 200, demote.text

    # Sign back in as Ola (now revisor) and try to approve with allow_psd2_future=True.
    assert login_with_password(client, "ola-rev@example.no", PASSWORD).status_code == 200
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{psd2_approval_id}/godkjenn",
        json={"files": [], "allow_psd2_future": True},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "permission_denied"

    # Also cannot attach new receipt bytes to a waiting approval once demoted to revisor.
    attach_refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{pay_approval_id}/vedlegg",
        files={"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")},
    )
    assert attach_refused.status_code == 403, attach_refused.text

    # Verify DB: approval is still PENDING (never claimed RUNNING) and psd2_read_allowed is False!
    async def _inspect(db: AsyncSession) -> tuple[AgentApprovalStatus, bool]:
        app_row = await db.get(AgentApproval, psd2_approval_id)
        key_row = await db.get(AgentKey, ola_key_id)
        assert app_row is not None and key_row is not None
        return app_row.status, bool(key_row.psd2_read_allowed)

    st, psd2_flag = _run_db(client, _inspect)
    assert st is AgentApprovalStatus.PENDING
    assert psd2_flag is False


def test_approve_refuses_when_agent_access_disabled_or_route_unresolved(
    client: TestClient,
    database_url: str,
) -> None:
    """``approve()`` must fail closed if agent access is disabled or path matches no route."""
    books = _books(client)
    cid = int(books["id"])
    header = _asking(client, cid)
    held_unmatched = _pay(client, cid, header).json()
    held_disabled = _pay(client, cid, header).json()

    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    try:
        # 1. Corrupt path on held_unmatched so it matches no OpenAPI operation.
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_approval SET path = :p WHERE id = :id"),
                {
                    "p": f"/api/v1/companies/{cid}/does-not-exist",
                    "id": held_unmatched["approval_id"],
                },
            )
        refused_route = _approve(client, cid, held_unmatched["approval_id"], files=[])
        assert refused_route.status_code == 403, refused_route.text
        assert refused_route.json()["code"] == "not_for_agent_keys"

        # 2. Disable company.agent_access_enabled directly and try approving held_disabled.
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE company SET agent_access_enabled = 0 WHERE id = :cid"),
                {"cid": cid},
            )
        refused_disabled = _approve(client, cid, held_disabled["approval_id"], files=[])
        assert refused_disabled.status_code == 403, refused_disabled.text
        assert refused_disabled.json()["code"] == "agent_access_disabled"

        with engine.connect() as conn:
            st1 = conn.execute(
                sa.text("SELECT status FROM agent_approval WHERE id = :id"),
                {"id": held_unmatched["approval_id"]},
            ).scalar_one()
            st2 = conn.execute(
                sa.text("SELECT status FROM agent_approval WHERE id = :id"),
                {"id": held_disabled["approval_id"]},
            ).scalar_one()
        assert st1 == "pending"
        assert st2 == "pending"
    finally:
        engine.dispose()


# --- 3. TOCTOU fingerprint fixes (fnr_hmac, purring settlement, MVA, extra att) ---


def test_amelding_and_inntektsmelding_fingerprints_detect_fnr_swap_same_mask(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Changing an employee's fnr_hmac (same DDMMYY mask) must flip A-melding & NAV fingerprints."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("MASKINPORTEN_CLIENT_ID", "test-mp-client")
    monkeypatch.setenv("MASKINPORTEN_JWK", '{"kty":"RSA","kid":"k1"}')
    get_settings.cache_clear()

    books = _books(client)
    cid = int(books["id"])
    insert_system_user(
        client,
        cid,
        resources=(systemregister.NAV_SYKEPENGER_INNTEKTSMELDING_RESOURCE,),
        external_ref="myntos-fnr-toctou",
    )
    emp_id = _setup_employee(
        client,
        cid,
        full_name="Kari Nordmann",
        fnr=FNR_YOUNG,
        monthly_salary="50000.00",
    )
    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "sykepenger",
            "first_absence_day": f"{THIS_YEAR}-04-01",
            "overridden_monthly_income": "50000.00",
            "employer_requests_refund": True,
            "refund_amount_monthly": "50000.00",
            "nav_forespoersel_id": "11111111-2222-4333-8444-555555555599",
            "contact_phone": "40000000",
        },
    )
    assert draft_resp.status_code == 201, draft_resp.text
    draft_id = int(draft_resp.json()["id"])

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

    am_path = f"/api/v1/companies/{cid}/amelding/send"
    am_body = {"year": THIS_YEAR, "month": 4}
    im_path = f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/send"

    am_before = asyncio.run(_fp(am_path, am_body))
    im_before = asyncio.run(_fp(im_path, {}))
    assert am_before is not None and im_before is not None

    # Mutate fnr_hmac while keeping fnr_masked identical (same birth date, different personnummer).
    async def _swap_fnr_hmac(db: AsyncSession) -> None:
        emp = await db.scalar(select(Employee).where(Employee.id == emp_id))
        assert emp is not None
        emp.fnr_hmac = "f" * 64

    _run_db(client, _swap_fnr_hmac)

    assert asyncio.run(_fp(am_path, am_body)) != am_before
    assert asyncio.run(_fp(im_path, {})) != im_before
    get_settings.cache_clear()


def test_purring_email_fingerprint_flips_when_invoice_paid_and_extra_att_description_flips(
    client: TestClient,
) -> None:
    """Paying an invoice invalidates queued reminders; editing attachment desc flips invoice fp."""
    books = _books(client)
    cid = int(books["id"])

    draft = create_draft(client, cid, due_date=(utc_now().date() - timedelta(days=20)).isoformat())
    doc_id = int(draft["id"])

    # Attach an extra PDF on the draft and verify editing description flips the fingerprint.
    att_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{doc_id}/vedlegg",
        files={"file": ("timeliste.pdf", PDF_BYTES, "application/pdf")},
        data={"description": "Opprinnelig timeliste"},
    )
    assert att_resp.status_code == 201, att_resp.text
    att_id = int(att_resp.json()["id"])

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

    issue_path = f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted"
    fp_before_desc = asyncio.run(_fp(issue_path))
    assert fp_before_desc is not None

    async def _edit_desc(db: AsyncSession) -> None:
        att = await db.get(InvoiceExtraAttachment, att_id)
        assert att is not None
        att.description = "Endret beskrivelse"

    _run_db(client, _edit_desc)
    assert asyncio.run(_fp(issue_path)) != fp_before_desc

    # Issue the invoice, create a reminder (purring), hold a reminder email, then pay the invoice.
    issued = issue(client, cid, doc_id)
    assert issued.status_code == 201, issued.text
    issued_data = issued.json()
    rem = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{doc_id}/purringer",
        json={"kind": "betalingspaminnelse", "sent_date": utc_now().date().isoformat()},
    )
    assert rem.status_code == 201, rem.text
    rem_id = int(rem.json()["id"])

    key_hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    held = client.post(
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        headers=key_hdr,
        json={
            "document_kind": "purring",
            "document_ref_id": rem_id,
            "recipient_email": "kunde@example.no",
        },
    )
    assert held.status_code == 202, held.text
    approval_id = int(held.json()["approval_id"])

    # Customer pays the invoice in full while the reminder email waits for approval.
    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{doc_id}/innbetalinger",
        json={
            "paid_on": utc_now().date().isoformat(),
            "amount": str(issued_data["gross_total"]),
        },
    )
    assert paid.status_code == 201, paid.text

    # Approving the stale reminder email MUST be refused with 409 approval_target_changed!
    refused = _approve(client, cid, approval_id, files=[])
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"

    # Also verify MvaFiling.settlement_transaction_pk mutation flips _snap_filing.
    filing_id = insert_mva_filing(client, cid, year=PRIOR_YEAR, index=1, status="annet_program")
    angre_path = f"/api/v1/companies/{cid}/mva/innsendinger/{filing_id}/angre"
    fp_mva_before = asyncio.run(_fp(angre_path, {"reverse_settlement": True}))
    assert fp_mva_before is not None

    voucher = _pay(client, cid, key_hdr).json()

    async def _set_settlement_pk(db: AsyncSession) -> None:
        f = await db.get(MvaFiling, filing_id)
        assert f is not None
        f.settlement_transaction_pk = int(voucher["id"])

    _run_db(client, _set_settlement_pk)
    assert asyncio.run(_fp(angre_path, {"reverse_settlement": True})) != fp_mva_before


# --- 4. Pending pagination starvation, expired file 404, forget_files RUNNING -


def test_pending_list_not_starved_by_stopped_keys_and_file_refused_when_stopped(
    client: TestClient,
) -> None:
    """Newer ``key_stopped`` rows must not hide live pending rows under ``status=pending``."""
    books = _books(client)
    cid = int(books["id"])

    # Key B creates 1 live pending approval FIRST (older).
    key_b_hdr = _asking(client, cid)
    live = _pay(client, cid, key_b_hdr).json()
    live_id = int(live["approval_id"])

    # Key A creates 3 newer pending approvals with an attached PDF, then Key A is revoked.
    key_a_hdr = _asking(client, cid)
    stopped_ids: list[int] = []
    for _ in range(3):
        h = _pay(client, cid, key_a_hdr).json()
        stopped_ids.append(int(h["approval_id"]))
    added = client.post(
        f"/api/v1/companies/{cid}/godkjenninger/{stopped_ids[0]}/vedlegg",
        files={"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")},
        headers=key_a_hdr,
    )
    assert added.status_code == 201, added.text
    file_id = int(added.json()["files"][0]["id"])

    all_keys = client.get(f"/api/v1/companies/{cid}/agent-keys").json()
    key_a_id = max(int(k["id"]) for k in all_keys)
    revoke = write(client, "DELETE", f"/api/v1/companies/{cid}/agent-keys/{key_a_id}")
    assert revoke.status_code in (200, 204), revoke.text

    # Before list_approvals / forget_files ever runs, GET .../fil on stopped key MUST return 404!
    file_resp = client.get(
        f"/api/v1/companies/{cid}/godkjenninger/{stopped_ids[0]}/fil?id={file_id}"
    )
    assert file_resp.status_code == 404, file_resp.text

    # Requesting status=pending&limit=1 MUST return Key B's live pending approval (not []).
    pending = client.get(f"/api/v1/companies/{cid}/godkjenninger?status=pending&limit=1").json()
    assert [int(item["id"]) for item in pending] == [live_id]


def test_forget_files_does_not_wipe_running_approval_files(
    client: TestClient,
    database_url: str,
) -> None:
    """``forget_files`` must spare ``RUNNING`` approvals while replay is in flight."""
    books = _books(client)
    cid = int(books["id"])
    header = _asking(client, cid)
    held = _pay(client, cid, header).json()
    approval_id = int(held["approval_id"])
    added = client.post(
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/vedlegg",
        files={"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")},
        headers=header,
    )
    assert added.status_code == 201, added.text

    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_approval SET status = 'running' WHERE id = :id"),
                {"id": approval_id},
            )

        # Listing triggers forget_files(db, company_id=cid).
        listed = client.get(f"/api/v1/companies/{cid}/godkjenninger")
        assert listed.status_code == 200, listed.text

        async def _file_bytes(db: AsyncSession) -> bytes | None:
            return await db.scalar(
                select(AgentApprovalFile.content).where(
                    AgentApprovalFile.approval_id == approval_id
                )
            )

        assert _run_db(client, _file_bytes) == PDF_BYTES
    finally:
        engine.dispose()


# --- 5. Bounded body streaming in hold() without Content-Length --------------


def test_read_body_bounded_stops_early_on_oversized_chunked_stream() -> None:
    """``_read_body_bounded`` must raise ``ApprovalTooLargeError`` before reading extra chunks."""
    chunks_sent = 0

    async def receive() -> dict[str, Any]:
        nonlocal chunks_sent
        chunks_sent += 1
        if chunks_sent <= 10:
            return {"type": "http.request", "body": b"x" * 1024, "more_body": True}
        return {"type": "http.request", "body": b"", "more_body": False}

    req = StarletteRequest(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/companies/1/cashflow",
            "query_string": b"",
            "headers": [(b"content-type", b"application/json")],
        },
        receive=receive,
    )

    with pytest.raises(ApprovalTooLargeError):
        asyncio.run(approvals._read_body_bounded(req, max_bytes=2048, message="for stor"))

    # Stopped immediately on chunk 3 (3072 > 2048), never read chunks 4..10!
    assert chunks_sent == 3
