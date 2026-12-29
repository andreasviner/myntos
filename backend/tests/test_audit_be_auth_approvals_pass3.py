"""Pass-3 deep-audit regression tests for ``be-auth-approvals``.

Covers every security, TOCTOU, and correctness fix from Pass 3:
- ``validate_approve_authorization`` enforces non-empty ``approval.scope`` and
  verifies ``approval.key`` holds every required scope in
  ``scope_set | approval_scope_set`` BEFORE claiming ``RUNNING`` or mutating
  ``AgentKey.psd2_read_allowed`` / ``mottak_mail_read_allowed``.
- ``approval_targets._is_allowed_employee_target_path`` rejects ``//`` and
  dot-segments (``.`` / ``..``).
- Bounded file/attachment counts in ``approvals.hold`` (``MAX_APPROVAL_FILES``)
  and ``POST .../godkjenninger/{id}/vedlegg`` (``MAX_APPROVAL_ATTACHMENTS``) so
  approvals cannot be bricked past ``ApproveRequest.files`` ``max_length=500``
  or used for synchronous replay amplification.
- ``approvals.settle_filings`` skips already-expired and ``key_stopped``
  ``FILING`` requests and ignores non-filed (``feilet``) filings.
- ``_snap_recurring_invoice`` covers invoice content fields (``note``,
  ``buyer_reference``), fallback ``company.invoice_bcc_email``, and midnight
  escalation on ``POST .../faste-fakturaer/{id}/kjor`` from draft-only to live
  ``auto_send`` issuing/dispatch.
- ``POST .../betalinger/splitt-bilag`` renders Norwegian voucher + bank-line
  targets on ``/godkjenning/`` and detects post-hold voucher reversal or bank
  line matching via ``approval_target_changed``.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Any

import pytest
import sqlalchemy as sa
from fastapi import FastAPI, File, UploadFile
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import Request as StarletteRequest

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import approval_fingerprints, approval_targets, approvals
from myntos.core.clock import utc_now
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.identity.errors import ApprovalTooLargeError
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalKind,
    AgentApprovalStatus,
    AgentKey,
    AgentKeyScope,
    FilingType,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.mva.models import FilingStatus
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus
from tests.conftest import agent_header, insert_mva_filing, verify_latest_email, write
from tests.test_agent_approvals import PDF_BYTES, _approve, _asking, _books, _pay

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


# --- 1. Empty scope / missing key scope blocked before RUNNING / key mutation -


def test_approve_blocks_empty_scope_and_missing_key_scope_before_mutating_key(
    client: TestClient,
    database_url: str,
) -> None:
    """``approve()`` must refuse empty ``approval.scope`` and scopes the key lacks."""
    books = _books(client)
    cid = int(books["id"])

    # Make a read-only key (scopes=["read"], approval_scopes=[]), plus an asking key.
    read_hdr = agent_header(client, cid, scopes=("read",))
    held_post = _pay(client, cid, _asking(client, cid)).json()
    approval_empty_scope = int(held_post["approval_id"])

    # Also hold a PSD2 read on the read-only key, then point its path at a POST route
    # (simulating a route whose declared scope was upgraded to ``post`` while waiting).
    psd2_held = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/oversikt",
        headers=read_hdr,
    )
    assert psd2_held.status_code == 202, psd2_held.text
    approval_missing_scope = int(psd2_held.json()["approval_id"])

    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_approval SET scope = '', is_psd2 = 1 WHERE id = :id"),
                {"id": approval_empty_scope},
            )
            conn.execute(
                sa.text(
                    "UPDATE agent_approval SET method = 'POST', path = :p, is_psd2 = 1 "
                    "WHERE id = :id"
                ),
                {"p": f"/api/v1/companies/{cid}/cashflow", "id": approval_missing_scope},
            )

        r_empty = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/godkjenninger/{approval_empty_scope}/godkjenn",
            json={"files": [], "allow_psd2_future": True},
        )
        assert r_empty.status_code == 403, r_empty.text
        assert r_empty.json()["code"] == "not_for_agent_keys"

        r_missing = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/godkjenninger/{approval_missing_scope}/godkjenn",
            json={"files": [], "allow_psd2_future": True},
        )
        assert r_missing.status_code == 403, r_missing.text
        assert r_missing.json()["code"] == "missing_scope"

        with engine.connect() as conn:
            for aid in (approval_empty_scope, approval_missing_scope):
                st = conn.execute(
                    sa.text("SELECT status FROM agent_approval WHERE id = :id"),
                    {"id": aid},
                ).scalar_one()
                assert st == "pending"
            psd2_flags = (
                conn.execute(
                    sa.text("SELECT psd2_read_allowed FROM agent_key WHERE company_id = :cid"),
                    {"cid": cid},
                )
                .scalars()
                .all()
            )
            assert all(not flag for flag in psd2_flags)
    finally:
        engine.dispose()


def test_allowed_employee_target_path_rejects_traversal_and_double_slashes() -> None:
    """``_is_allowed_employee_target_path`` must fail closed on ``//`` and dot-segments."""
    company = Company(id=7, organization_id=1, orgnr="910000004", name="Test AS")
    assert approval_targets._is_allowed_employee_target_path(
        company, "/api/v1/companies/7/ansatt/utlegg/1/vedlegg"
    )
    assert approval_targets._is_allowed_employee_target_path(
        company, "/api/v1/companies/7/timelister/meg/registreringer/5"
    )
    assert not approval_targets._is_allowed_employee_target_path(
        company, "/api/v1/companies/7/ansatt/../cashflow"
    )
    assert not approval_targets._is_allowed_employee_target_path(
        company, "/api/v1/companies/7/ansatt/./utlegg/1"
    )
    assert not approval_targets._is_allowed_employee_target_path(
        company, "/api/v1/companies/7//ansatt/utlegg/1"
    )
    assert not approval_targets._is_allowed_employee_target_path(
        company, "/api/v1/companies/70/ansatt/utlegg/1"
    )


# --- 2. File & attachment count caps in hold() and add_attachment() -----------


def test_add_attachment_and_hold_enforce_file_count_caps(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neither ``add_attachment`` nor ``hold`` may store unbounded tiny files."""
    books = _books(client)
    cid = int(books["id"])
    header = _asking(client, cid)
    held = _pay(client, cid, header).json()
    aid = int(held["approval_id"])

    monkeypatch.setattr(approvals, "MAX_APPROVAL_ATTACHMENTS", 2)
    for idx in range(2):
        ok = client.post(
            f"/api/v1/companies/{cid}/godkjenninger/{aid}/vedlegg",
            files={"file": (f"k{idx}.pdf", PDF_BYTES, "application/pdf")},
            headers=header,
        )
        assert ok.status_code == 201, ok.text

    third = client.post(
        f"/api/v1/companies/{cid}/godkjenninger/{aid}/vedlegg",
        files={"file": ("k2.pdf", PDF_BYTES, "application/pdf")},
        headers=header,
    )
    assert third.status_code == 413, third.text
    assert third.json()["code"] == "approval_too_large"

    # Also verify hold() enforces MAX_APPROVAL_FILES on multi-file multipart uploads.
    mini = FastAPI()

    @mini.post("/api/v1/companies/{company_id}/mottak/last-opp")
    async def _multi_ep(
        company_id: int,
        files: Annotated[list[UploadFile], File()],
    ) -> dict[str, Any]:
        return {"company_id": company_id, "count": len(files)}

    multi_route = next(
        r
        for r in mini.routes
        if isinstance(r, APIRoute) and r.path == "/api/v1/companies/{company_id}/mottak/last-opp"
    )
    boundary = b"----myntospass3"
    body_parts = (
        b"".join(
            b"--"
            + boundary
            + b'\r\nContent-Disposition: form-data; name="files"; filename="f'
            + str(i).encode()
            + b'.pdf"\r\nContent-Type: application/pdf\r\n\r\n'
            + PDF_BYTES
            + b"\r\n"
            for i in range(3)
        )
        + b"--"
        + boundary
        + b"--\r\n"
    )

    sent = False

    async def _receive() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body_parts, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    req = StarletteRequest(
        {
            "type": "http",
            "method": "POST",
            "path": f"/api/v1/companies/{cid}/mottak/last-opp",
            "query_string": b"",
            "headers": [
                (b"content-type", b"multipart/form-data; boundary=" + boundary),
                (b"content-length", str(len(body_parts)).encode("ascii")),
            ],
            "route": multi_route,
            "path_params": {"company_id": str(cid)},
            "app": client.app,
        },
        receive=_receive,
    )
    monkeypatch.setattr(approvals, "MAX_APPROVAL_FILES", 2)

    async def _call_hold(db: AsyncSession) -> None:
        key = await db.scalar(select(AgentKey).where(AgentKey.company_id == cid))
        assert key is not None
        await approvals.hold(req, db, key, scope=AgentKeyScope.WRITE, label="laste opp")

    with pytest.raises(ApprovalTooLargeError):
        _run_db(client, _call_hold)


# --- 3. settle_filings skips expired/stopped rows & ignores failed filings ----


def test_settle_filings_skips_expired_and_key_stopped_and_ignores_failed_filings(
    client: TestClient,
    database_url: str,
) -> None:
    """Expired/key-stopped filing approvals never turn DONE; failed filings never settle."""
    books = _books(client)
    cid = int(books["id"])

    hdr_live = agent_header(client, cid, scopes=("read",))
    hdr_stop = agent_header(client, cid, scopes=("read",))

    live_mva = client.post(
        f"/api/v1/companies/{cid}/godkjenninger/innsending",
        json={"type": "mva_melding", "aar": PRIOR_YEAR, "termin": 1},
        headers=hdr_live,
    ).json()
    exp_mva = client.post(
        f"/api/v1/companies/{cid}/godkjenninger/innsending",
        json={"type": "mva_melding", "aar": PRIOR_YEAR, "termin": 2},
        headers=hdr_live,
    ).json()
    stopped_mva = client.post(
        f"/api/v1/companies/{cid}/godkjenninger/innsending",
        json={"type": "mva_melding", "aar": PRIOR_YEAR, "termin": 1},
        headers=hdr_stop,
    ).json()

    # Revoke hdr_stop's key (newest key) and expire exp_mva.
    keys = client.get(f"/api/v1/companies/{cid}/agent-keys").json()
    stop_key_id = max(int(k["id"]) for k in keys)
    assert write(
        client, "DELETE", f"/api/v1/companies/{cid}/agent-keys/{stop_key_id}"
    ).status_code in (
        200,
        204,
    )

    # Insert a FAILED MVA filing with submitted_at set for termin 1 -> must NOT settle live_mva!
    failed_mva_id = insert_mva_filing(
        client, cid, year=PRIOR_YEAR, index=1, status=FilingStatus.FEILET.value
    )
    # Insert a real SENDT MVA filing for termin 2 -> must NOT settle exp_mva (already expired)!
    sent_t2_id = insert_mva_filing(
        client, cid, year=PRIOR_YEAR, index=2, status=FilingStatus.SENDT.value
    )

    # Also seed a live skattemelding approval + a FAILED SkattemeldingFiling with submitted_at.
    async def _seed_skatt(db: AsyncSession) -> int:
        key_id = min(int(k["id"]) for k in keys)
        now = utc_now()
        req_row = AgentApproval(
            company_id=cid,
            key_id=key_id,
            kind=AgentApprovalKind.FILING,
            status=AgentApprovalStatus.PENDING,
            scope="",
            label=f"at du sender skattemeldingen for {PRIOR_YEAR}",
            method="",
            path="",
            query="",
            filing_type=FilingType.SKATTEMELDING.value,
            filing_year=PRIOR_YEAR,
            created_at=now,
            expires_at=now + timedelta(days=14),
            files=[],
        )
        db.add(req_row)
        db.add(
            SkattemeldingFiling(
                company_id=cid,
                year=PRIOR_YEAR,
                status=SkattemeldingStatus.FEILET.value,
                melding_id="MELD-1",
                partsnummer="910000004",
                request_xml="<xml/>",
                content_hash="a" * 64,
                answers="{}",
                has_auditor=False,
                aarsresultat=Decimal("0.00"),
                skattemessig_resultat=Decimal("0.00"),
                findings="[]",
                validation_status="ok",
                validation_xml="<ok/>",
                validated_at=now,
                submitted_at=now,
            )
        )
        await db.flush()
        return req_row.id

    skatt_req_id = _run_db(client, _seed_skatt)

    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    try:
        now_iso = utc_now().isoformat(sep=" ")
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE agent_approval SET created_at = '2020-01-01 00:00:00', "
                    "expires_at = '2020-01-15 00:00:00' WHERE id = :id"
                ),
                {"id": exp_mva["id"]},
            )
            conn.execute(
                sa.text("UPDATE mva_filing SET submitted_at = :now WHERE id IN (:f1, :f2)"),
                {"now": now_iso, "f1": failed_mva_id, "f2": sent_t2_id},
            )

        # Failed filings must NOT settle live_mva/skatt_req_id; expired exp_mva stays expired.
        assert (
            client.get(f"/api/v1/companies/{cid}/godkjenninger/{live_mva['id']}").json()["status"]
            == "pending"
        )
        assert (
            client.get(f"/api/v1/companies/{cid}/godkjenninger/{skatt_req_id}").json()["status"]
            == "pending"
        )
        assert (
            client.get(f"/api/v1/companies/{cid}/godkjenninger/{exp_mva['id']}").json()["status"]
            == "expired"
        )

        # Now actually send termin 1: live_mva becomes DONE, but stopped_mva stays key_stopped!
        sent_t1_id = insert_mva_filing(
            client, cid, year=PRIOR_YEAR, index=1, status=FilingStatus.SENDT.value
        )
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE mva_filing SET submitted_at = :now WHERE id = :id"),
                {"now": now_iso, "id": sent_t1_id},
            )

        assert (
            client.get(f"/api/v1/companies/{cid}/godkjenninger/{live_mva['id']}").json()["status"]
            == "done"
        )
        assert (
            client.get(f"/api/v1/companies/{cid}/godkjenninger/{stopped_mva['id']}").json()[
                "status"
            ]
            == "key_stopped"
        )
    finally:
        engine.dispose()


# --- 4. Recurring invoice fingerprint: content fields, BCC fallback, /kjor ----


def test_recurring_invoice_fingerprint_detects_bcc_fallback_note_and_kjor_midnight(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Editing note, company BCC fallback, or crossing midnight on /kjor flips fingerprint."""
    books = _books(client)
    verify_latest_email(client)
    cid = int(books["id"])

    # Configure company reply-to email and complete recurring setup.
    setup = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={"email": "faktura@klient.no", "complete_recurring_setup": True},
    )
    assert setup.status_code == 200, setup.text

    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Abonnent AS", "email": "abonnent@example.no"},
    )
    assert party.status_code == 201, party.text
    party_id = int(party.json()["id"])

    today = date(THIS_YEAR, 5, 10)
    tomorrow = today + timedelta(days=1)
    monkeypatch.setattr(approval_fingerprints, "oslo_today", lambda: today)

    tpl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": party_id,
            "title": "Månedlig drift",
            "interval": "maanedlig",
            "next_issue_date": tomorrow.isoformat(),
            "payment_terms_days": 14,
            "note": "Opprinnelig tekst",
            "buyer_reference": "REF-A",
            "automation_mode": "auto_send",
            "delivery_channel": "epost",
            "recipient_email": "abonnent@example.no",
            "lines": [
                {
                    "description": "Driftsavtale",
                    "quantity": "1",
                    "unit_price": "5000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert tpl.status_code == 201, tpl.text
    rid = int(tpl.json()["id"])

    async def _fp() -> str | None:
        async with _sessions(client)() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            return await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                f"/api/v1/companies/{cid}/faste-fakturaer/{rid}/kjor",
            )

    fp0 = asyncio.run(_fp())
    assert fp0 is not None

    # 1. Editing note flips fingerprint.
    edit1 = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faste-fakturaer/{rid}",
        json={"note": "Endret tekst på faktura"},
    )
    assert edit1.status_code == 200, edit1.text
    fp1 = asyncio.run(_fp())
    assert fp1 != fp0

    # 2. Changing company.invoice_bcc_email (fallback when template.bcc_email is None) flips fp.
    edit_bcc = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={"invoice_bcc_email": "kopi@ekstern.no"},
    )
    assert edit_bcc.status_code == 200, edit_bcc.text
    fp2 = asyncio.run(_fp())
    assert fp2 != fp1

    # 3. Crossing midnight from today (draft-only) to tomorrow (live issue+send) flips fp!
    monkeypatch.setattr(approval_fingerprints, "oslo_today", lambda: tomorrow)
    fp3 = asyncio.run(_fp())
    assert fp3 != fp2

    # 4. Once already due (tomorrow -> day after), fingerprint stays stable (no false invalidation).
    monkeypatch.setattr(approval_fingerprints, "oslo_today", lambda: tomorrow + timedelta(days=1))
    assert asyncio.run(_fp()) == fp3


# --- 5. /betalinger/splitt-bilag target description & TOCTOU fingerprint ------


def test_splitt_bilag_target_description_and_toctou_fingerprint(client: TestClient) -> None:
    """``POST .../betalinger/splitt-bilag`` shows targets and blocks post-hold voucher reversal."""
    books = _books(client)
    cid = int(books["id"])
    writer = agent_header(client, cid, scopes=("read", "write", "post"))
    ask_write = _asking(client, cid, post="all")

    voucher = _pay(client, cid, writer).json()
    voucher_id = int(voucher["id"])

    async def _seed_bank_lines(db: AsyncSession) -> tuple[int, int]:
        ba = await db.scalar(select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid))
        assert ba is not None
        bf = BankStatementFile(
            company_id=cid,
            filename="utskrift.csv",
            content_type="text/csv",
            byte_size=128,
            sha256="1" * 64,
            camt_version="csv",
            storage_key="test/utskrift.csv",
        )
        db.add(bf)
        await db.flush()
        stmt = BankStatement(
            company_id=cid,
            file_id=bf.id,
            bank_account_id=ba.id,
            statement_ref="STMT-1",
            from_date=date(THIS_YEAR, 3, 1),
            to_date=date(THIS_YEAR, 3, 31),
            opening_balance=Decimal("10000.00"),
            closing_balance=Decimal("8750.00"),
        )
        db.add(stmt)
        await db.flush()
        l1 = BankStatementLine(
            company_id=cid,
            statement_id=stmt.id,
            bank_account_id=ba.id,
            dedup_key="fp-split-1",
            booking_date=date(THIS_YEAR, 3, 14),
            amount=Decimal("750.00"),
            direction=CashFlowDirection.UT,
            counterparty_name="Clas Ohlson Del 1",
        )
        l2 = BankStatementLine(
            company_id=cid,
            statement_id=stmt.id,
            bank_account_id=ba.id,
            dedup_key="fp-split-2",
            booking_date=date(THIS_YEAR, 3, 14),
            amount=Decimal("500.00"),
            direction=CashFlowDirection.UT,
            counterparty_name="Clas Ohlson Del 2",
        )
        db.add_all([l1, l2])
        await db.flush()
        return l1.id, l2.id

    line1_id, line2_id = _run_db(client, _seed_bank_lines)

    held = client.post(
        f"/api/v1/companies/{cid}/betalinger/splitt-bilag",
        json={"voucher_id": voucher_id, "line_ids": [line1_id, line2_id]},
        headers=ask_write,
    )
    assert held.status_code == 202, held.text
    approval_id = int(held.json()["approval_id"])

    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}").json()
    joined = "\n".join(card["target"])
    assert "Kontorrekvisita" in joined
    assert "Clas Ohlson Del 1" in joined
    assert "Clas Ohlson Del 2" in joined

    # Reversing the voucher while the split approval waits must trigger 409 approval_target_changed!
    rev = client.post(
        f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal",
        json={"reason": "Feilføring"},
        headers=writer,
    )
    assert rev.status_code == 201, rev.text

    refused = _approve(client, cid, approval_id, files=[])
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"
