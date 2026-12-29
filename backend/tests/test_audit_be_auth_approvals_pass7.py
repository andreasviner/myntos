"""Pass-7 deep-audit regression tests for ``be-auth-approvals``.

Covers every security, DoS, FD-cleanup, and TOCTOU fix from Pass 7:
- ``approvals.hold()`` enforces bounded raw wire streaming BEFORE invoking
  Starlette's ``MultiPartParser`` on chunked ``multipart/form-data`` requests
  lacking ``Content-Length`` (preventing unbounded disk spooling DoS) and
  closes cached ``FormData`` upload handles deterministically in ``finally:``.
- ``compute_target_fingerprint`` receives held multipart ``form`` fields so
  ``POST /bank/kontoutskrifter/csv`` and ``POST /bank/pdf`` render clear
  Norwegian Bokmål «Gjelder» bank-account targets and detect post-hold
  ``PATCH /betalinger/bankkonto/{id}/hovedbokskonto`` (``key_write``) mutations
  with HTTP 409 ``approval_target_changed``.
- ``POST /amelding/import-a07/fil`` renders Norwegian Bokmål «Gjelder» targets
  and snapshots ``PayrollSettings``, ``Employee`` / ``Employment`` rows,
  ``AmeldingSubmission`` rows, and uploaded file SHA-256 so post-hold
  ``PUT /lonn/innstillinger`` or ``POST /amelding/annet-program`` mutations
  trigger HTTP 409 ``approval_target_changed``.
- ``POST /verdipapirer/csv/importer`` renders Norwegian Bokmål «Gjelder»
  summaries and snapshots the resolved default brokerage cash account
  (``1960`` / ``1920``) plus company ``OwnedSecurity`` rows and unreversed
  transactions so post-hold ``PATCH /verdipapirer/{id}`` or ``POST /kontoplan``
  mutations trigger HTTP 409 ``approval_target_changed``.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

import pytest
from fastapi import FastAPI, File, Form, UploadFile
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.datastructures import FormData
from starlette.requests import Request as StarletteRequest

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import approvals
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.identity.errors import ApprovalTooLargeError
from myntos.domain.identity.models import AgentApproval, AgentKey, AgentKeyScope
from myntos.domain.ledger.models import CompanyBankAccount
from tests.conftest import write
from tests.test_agent_approvals import PDF_BYTES, _approve, _asking, _books

THIS_YEAR = utc_now().year
_ORGNR_A = "910000004"
_ORGNR_B = "974760673"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _run_db[T](client: TestClient, coro_fn: Callable[[AsyncSession], Awaitable[T]]) -> T:
    factory = _sessions(client)

    async def _go() -> T:
        async with factory() as db:
            res = await coro_fn(db)
            await db.commit()
            return res

    return asyncio.run(_go())


def _issue_write_ask_post_header(
    client: TestClient, company_id: int, *, name: str
) -> dict[str, str]:
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": name, "scopes": ["read", "write"], "approval_scopes": ["post"]},
    )
    assert made.status_code == 201, made.text
    tok = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": made.json()["connection_key"]},
    )
    assert tok.status_code == 200, tok.text
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


# --- 1. Bounded chunked multipart reading & deterministic FormData cleanup ----


def test_hold_bounds_chunked_multipart_upload_and_closes_form_data(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Chunked multipart uploads without Content-Length stop early; held FormData is closed."""
    books = _books(client)
    cid = int(books["id"])
    _ = _asking(client, cid)
    app = client.app
    assert isinstance(app, FastAPI)

    mini = FastAPI()

    @mini.post("/api/v1/companies/{company_id}/bank/kontoutskrifter/csv")
    async def _csv_ep(
        company_id: int,
        file: Annotated[UploadFile, File()],
        bank_account_id: Annotated[int, Form()],
    ) -> dict[str, Any]:
        return {"company_id": company_id, "bank_account_id": bank_account_id, "name": file.filename}

    form_route = next(
        r
        for r in mini.routes
        if isinstance(r, APIRoute)
        and r.path == "/api/v1/companies/{company_id}/bank/kontoutskrifter/csv"
    )

    boundary = b"----pass7chunked"
    part_header = (
        b"--"
        + boundary
        + b'\r\nContent-Disposition: form-data; name="file"; filename="huge.csv"\r\n'
        + b"Content-Type: text/csv\r\n\r\n"
    )
    part_footer = b"\r\n--" + boundary + b"--\r\n"

    # (a) Oversized chunked multipart upload (no Content-Length) aborts mid-stream.
    monkeypatch.setenv("AGENT_APPROVAL_MAX_BYTES", "2048")
    get_settings.cache_clear()
    try:
        chunks_sent = 0

        async def _huge_receive() -> dict[str, Any]:
            nonlocal chunks_sent
            chunks_sent += 1
            if chunks_sent == 1:
                return {"type": "http.request", "body": part_header, "more_body": True}
            if chunks_sent <= 25:
                return {"type": "http.request", "body": b"X" * 1024, "more_body": True}
            if chunks_sent == 26:
                return {"type": "http.request", "body": part_footer, "more_body": False}
            return {"type": "http.request", "body": b"", "more_body": False}

        req = StarletteRequest(
            {
                "type": "http",
                "method": "POST",
                "path": f"/api/v1/companies/{cid}/bank/kontoutskrifter/csv",
                "query_string": b"",
                "headers": [(b"content-type", b"multipart/form-data; boundary=" + boundary)],
                "route": form_route,
                "path_params": {"company_id": str(cid)},
                "app": app,
            },
            receive=_huge_receive,
        )

        async def _call_hold(db: AsyncSession) -> None:
            key = await db.scalar(select(AgentKey).where(AgentKey.company_id == cid))
            assert key is not None
            await approvals.hold(req, db, key, scope=AgentKeyScope.POST, label="importere csv")

        with pytest.raises(ApprovalTooLargeError):
            _run_db(client, _call_hold)
        # Aborted immediately once wire limit (2048 + 4096) was crossed, never read chunks 8..26!
        assert chunks_sent <= 8
    finally:
        get_settings.cache_clear()

    # (b) Valid multipart upload closes its FormData handle before raising ApprovalHeld.
    closed_calls = 0
    orig_close = FormData.close

    async def _tracked_close(self: FormData) -> None:
        nonlocal closed_calls
        closed_calls += 1
        await orig_close(self)

    monkeypatch.setattr(FormData, "close", _tracked_close)
    valid_body = (
        b"--"
        + boundary
        + b'\r\nContent-Disposition: form-data; name="bank_account_id"\r\n\r\n1\r\n'
        + b"--"
        + boundary
        + b'\r\nContent-Disposition: form-data; name="file"; filename="ok.csv"\r\n'
        + b"Content-Type: text/csv\r\n\r\nDato;Belop\n2026-01-01;100\n\r\n"
        + b"--"
        + boundary
        + b"--\r\n"
    )
    sent_once = False

    async def _valid_receive() -> dict[str, Any]:
        nonlocal sent_once
        if not sent_once:
            sent_once = True
            return {"type": "http.request", "body": valid_body, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    valid_req = StarletteRequest(
        {
            "type": "http",
            "method": "POST",
            "path": f"/api/v1/companies/{cid}/bank/kontoutskrifter/csv",
            "query_string": b"",
            "headers": [(b"content-type", b"multipart/form-data; boundary=" + boundary)],
            "route": form_route,
            "path_params": {"company_id": str(cid)},
            "app": app,
        },
        receive=_valid_receive,
    )

    async def _call_hold_valid(db: AsyncSession) -> None:
        key = await db.scalar(select(AgentKey).where(AgentKey.company_id == cid))
        assert key is not None
        await approvals.hold(valid_req, db, key, scope=AgentKeyScope.POST, label="importere csv")

    with pytest.raises(approvals.ApprovalHeld):
        _run_db(client, _call_hold_valid)
    assert closed_calls == 1

    # (c) Live HTTP urlencoded POST to a Form/File route must return clean 422
    # (never crash with 500 RuntimeError("Stream consumed") because FastAPI already
    # parsed request._form before calling get_caller -> approvals.hold).
    hdr = _issue_write_ask_post_header(client, cid, name="FormUrlencAgent")
    urlenc = client.post(
        f"/api/v1/companies/{cid}/bank/kontoutskrifter/csv",
        data={"bank_account_id": "1"},
        headers=hdr,
    )
    assert urlenc.status_code == 422, urlenc.text


# --- 2. Bank CSV & PDF statement imports: target card + GL mapping TOCTOU -----


def test_bank_csv_and_pdf_statement_imports_show_target_and_detect_gl_mapping_toctou(
    client: TestClient,
) -> None:
    """Mutating ``CompanyBankAccount.ledger_account_number`` blocks CSV/PDF statement imports."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="BankImportAgent")

    # Ensure GL account 1921 exists and fetch the company's bank account id.
    add_1921 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "1921", "description": "Sparekonto"},
    )
    assert add_1921.status_code in (200, 201, 409), add_1921.text

    async def _get_or_seed_ba(db: AsyncSession) -> int:
        ba = await db.scalar(
            select(CompanyBankAccount)
            .where(CompanyBankAccount.company_id == cid)
            .order_by(CompanyBankAccount.id.asc())
        )
        if ba is None:
            ba = CompanyBankAccount(
                company_id=cid,
                account="12345678903",
                label="Driftskonto",
                ledger_account_number="1920",
                is_primary=True,
            )
            db.add(ba)
            await db.flush()
        return ba.id

    ba_id = _run_db(client, _get_or_seed_ba)

    csv_bytes = b"Dato;Forklaring;Ut;Inn\n15.03.2026;Testleverandor;500,00;\n"
    held_csv = client.post(
        f"/api/v1/companies/{cid}/bank/kontoutskrifter/csv",
        data={"bank_account_id": str(ba_id)},
        files={"file": ("utskrift.csv", csv_bytes, "text/csv")},
        headers=hdr,
    )
    assert held_csv.status_code == 202, held_csv.text
    csv_aid = int(held_csv.json()["approval_id"])

    held_pdf_explicit = client.post(
        f"/api/v1/companies/{cid}/bank/pdf",
        data={"bank_account_id": str(ba_id)},
        files={"file": ("utskrift.pdf", PDF_BYTES, "application/pdf")},
        headers=hdr,
    )
    assert held_pdf_explicit.status_code == 202, held_pdf_explicit.text
    pdf_aid = int(held_pdf_explicit.json()["approval_id"])

    held_pdf_auto = client.post(
        f"/api/v1/companies/{cid}/bank/pdf",
        files={"file": ("utskrift-auto.pdf", PDF_BYTES, "application/pdf")},
        headers=hdr,
    )
    assert held_pdf_auto.status_code == 202, held_pdf_auto.text
    pdf_auto_aid = int(held_pdf_auto.json()["approval_id"])

    # Verify Norwegian «Gjelder» card summaries render cleanly without em dashes.
    csv_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{csv_aid}").json()
    assert any(
        "Kontoutskrift (CSV)" in line and "1920" in line and "\u2014" not in line
        for line in csv_card["target"]
    ), csv_card["target"]

    pdf_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{pdf_aid}").json()
    assert any(
        "Kontoutskrift (PDF)" in line and "1920" in line and "\u2014" not in line
        for line in pdf_card["target"]
    ), pdf_card["target"]

    pdf_auto_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{pdf_auto_aid}").json()
    assert any(
        "Kontoutskrift (PDF)" in line and "konto leses fra filen" in line
        for line in pdf_auto_card["target"]
    ), pdf_auto_card["target"]

    # Confirm all three stored 64-char SHA-256 target fingerprints.
    async def _fps(db: AsyncSession) -> list[str | None]:
        rows = list(
            await db.scalars(
                select(AgentApproval).where(AgentApproval.id.in_([csv_aid, pdf_aid, pdf_auto_aid]))
            )
        )
        return [r.target_fingerprint for r in rows]

    fps = _run_db(client, _fps)
    assert len(fps) == 3 and all(fp is not None and len(fp) == 64 for fp in fps)

    # Agent mutates CompanyBankAccount.ledger_account_number via direct key_write!
    patched = client.patch(
        f"/api/v1/companies/{cid}/betalinger/bankkonto/{ba_id}/hovedbokskonto",
        json={"ledger_account_number": "1921"},
        headers=hdr,
    )
    assert patched.status_code == 200, patched.text

    # Every waiting CSV/PDF import card now warns of drift and refuses approval with 409!
    for aid in (csv_aid, pdf_aid, pdf_auto_aid):
        card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid}").json()
        assert any("Advarsel:" in line for line in card["target"]), (aid, card["target"])
        res = _approve(client, cid, aid, files=[f["id"] for f in card["files"]])
        assert res.status_code == 409, (aid, res.text)
        assert res.json()["code"] == "approval_target_changed"


# --- 3. A07 file import: target card + payroll settings / submission TOCTOU ---


def test_amelding_import_a07_file_shows_target_and_detects_payroll_and_submission_toctou(
    client: TestClient,
) -> None:
    """``POST /amelding/import-a07/fil`` shows targets and blocks post-hold payroll edits."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="A07FileAgent")

    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={"underenhet_orgnr": _ORGNR_A},
        ).status_code
        == 200
    )

    dummy_a07 = json.dumps({"melding": {"opplysningspliktig": {"orgnr": _ORGNR_A}}}).encode("utf-8")
    held1 = client.post(
        f"/api/v1/companies/{cid}/amelding/import-a07/fil"
        f"?year={THIS_YEAR}&month_from=1&month_to=3&dry_run=false",
        files={"file": ("a07.json", dummy_a07, "application/json")},
        headers=hdr,
    )
    assert held1.status_code == 202, held1.text
    aid1 = int(held1.json()["approval_id"])

    card1 = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid1}").json()
    assert any(
        "A07-import fra fil" in line
        and str(THIS_YEAR) in line
        and "1 til 3" in line
        and "importerer ansatte og arbeidsforhold" in line
        and "\u2014" not in line
        for line in card1["target"]
    ), card1["target"]

    # Case A: Agent mutates PayrollSettings.underenhet_orgnr via direct key_write.
    assert (
        client.put(
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={"underenhet_orgnr": _ORGNR_B},
            headers=hdr,
        ).status_code
        == 200
    )
    res1 = _approve(client, cid, aid1, files=[f["id"] for f in card1["files"]])
    assert res1.status_code == 409, res1.text
    assert res1.json()["code"] == "approval_target_changed"

    # Case B: Hold a fresh A07 file import (omitted year), then mark a month annet_program.
    held2 = client.post(
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=false",
        files={"file": ("a07.json", dummy_a07, "application/json")},
        headers=hdr,
    )
    assert held2.status_code == 202, held2.text
    aid2 = int(held2.json()["approval_id"])
    card2 = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid2}").json()
    assert any("A07-import fra fil" in line for line in card2["target"])

    marked = client.post(
        f"/api/v1/companies/{cid}/amelding/annet-program",
        json={
            "year": THIS_YEAR - 1,
            "month": 12,
            "filed_on": f"{THIS_YEAR - 1}-12-20",
        },
        headers=hdr,
    )
    assert marked.status_code in (200, 201), marked.text

    res2 = _approve(client, cid, aid2, files=[f["id"] for f in card2["files"]])
    assert res2.status_code == 409, res2.text
    assert res2.json()["code"] == "approval_target_changed"


# --- 4. Verdipapirer CSV import: target card + security & cash-account TOCTOU -


def test_verdipapirer_csv_import_shows_target_and_detects_security_and_cash_account_toctou(
    client: TestClient,
) -> None:
    """``POST /verdipapirer/csv/importer`` blocks post-hold security or cash-account edits."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="VerdCsvAgent")

    created_sec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "Equinor ASA",
            "isin": "NO0010096985",
            "country_code": "NO",
            "account_code": "1350",
            "broker_account_number": "1920",
            "fritaksmetoden_eligible": True,
        },
    )
    assert created_sec.status_code == 201, created_sec.text
    sec_id = int(created_sec.json()["id"])

    payload = {
        "rows": [
            {
                "row_index": 1,
                "event_kind": "kjop",
                "event_date": f"{THIS_YEAR}-03-10",
                "security_id": sec_id,
                "security_name": "Equinor ASA",
                "isin": "NO0010096985",
                "quantity": "10",
                "gross_amount": "2800.00",
                "fee_amount": "29.00",
            },
            {
                "row_index": 2,
                "event_kind": "utbytte",
                "event_date": f"{THIS_YEAR}-03-20",
                "security_id": sec_id,
                "security_name": "Equinor ASA",
                "isin": "NO0010096985",
                "gross_amount": "150.00",
            },
        ],
        "create_missing_securities": False,
    }

    held1 = client.post(
        f"/api/v1/companies/{cid}/verdipapirer/csv/importer",
        json=payload,
        headers=hdr,
    )
    assert held1.status_code == 202, held1.text
    aid1 = int(held1.json()["approval_id"])

    card1 = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid1}").json()
    assert any(
        "Verdipapirimport fra CSV" in line
        and "2 transaksjoner" in line
        and "Equinor ASA" in line
        and "\u2014" not in line
        for line in card1["target"]
    ), card1["target"]

    # Case A: Agent flips fritaksmetoden_eligible via direct PATCH /verdipapirer/{sec_id}.
    patched_sec = client.patch(
        f"/api/v1/companies/{cid}/verdipapirer/{sec_id}",
        json={"fritaksmetoden_eligible": False},
        headers=hdr,
    )
    assert patched_sec.status_code == 200, patched_sec.text

    card1_after = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid1}").json()
    assert any("Advarsel:" in line for line in card1_after["target"]), card1_after["target"]

    res1 = _approve(client, cid, aid1)
    assert res1.status_code == 409, res1.text
    assert res1.json()["code"] == "approval_target_changed"

    # Case B: Hold fresh CSV import (no explicit cash_account_code), then add account 1960 via
    # direct POST /kontoplan (changing default brokerage cash account from 1920 to 1960!).
    held2 = client.post(
        f"/api/v1/companies/{cid}/verdipapirer/csv/importer",
        json=payload,
        headers=hdr,
    )
    assert held2.status_code == 202, held2.text
    aid2 = int(held2.json()["approval_id"])

    add_1960 = client.post(
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "1960", "description": "Meglerkonto"},
        headers=hdr,
    )
    assert add_1960.status_code == 201, add_1960.text
    acct_1960_id = next(int(a["id"]) for a in add_1960.json()["accounts"] if a["number"] == "1960")
    mark_bank = client.patch(
        f"/api/v1/companies/{cid}/kontoplan/{acct_1960_id}",
        json={"is_bank_account": True},
        headers=hdr,
    )
    assert mark_bank.status_code == 200, mark_bank.text

    res2 = _approve(client, cid, aid2)
    assert res2.status_code == 409, res2.text
    assert res2.json()["code"] == "approval_target_changed"
