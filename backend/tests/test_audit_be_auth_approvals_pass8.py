"""Pass-8 deep-audit regression tests for ``be-auth-approvals``.

Covers every security, hold/replay parity, target-rendering, and TOCTOU fix from Pass 8:
- ``approvals.is_json_content_type`` matches FastAPI 0.135's strict
  ``email.message.Message`` rule (``application/json`` and ``application/*+json``
  only) in both ``_received_body`` and ``approvals_render.body_of``, refusing
  ``text/foo+json`` with 422 at hold time and avoiding mis-parsing
  ``text/plain; x=json`` on approval cards.
- Corrupt / boundary-less ``multipart/form-data`` requests in ``approvals.hold()``
  raise HTTP 422 ``RequestValidationError`` instead of unhandled ``MultiPartException``
  HTTP 500s.
- ``POST .../mottak/godkjente-avsendere`` (``always_approve=True``) renders the
  Norwegian Bokmål target (including verified Søppelpost rescue count), redacts
  ``target`` from agent keys lacking ``mottak_mail_read_allowed`` (closing a
  Søppelpost oracle), and detects newly arrived verified spam emails between hold
  and approval with HTTP 409 ``approval_target_changed``.
- ``POST .../mottak/masseimport`` (``always_approve=True``) renders its window
  summary and detects concurrent inbox ``sender_policy`` / status changes.
- ``POST .../bank/kontoutskrifter`` (CAMT.053 XML) renders account/period/line
  targets and detects post-hold ``CompanyBankAccount.ledger_account_number``
  mutations with HTTP 409 ``approval_target_changed``.
- ``POST .../verdipapirer/csv/importer`` snapshots ``cash_account_is_bank`` so
  toggling ``is_bank_account`` on an explicit brokerage cash account between hold
  and approval triggers HTTP 409 ``approval_target_changed``.
- ``PUT .../faste-fakturaer/oppsett`` (``always_approve=True``),
  ``PUT .../faktura/nummerserie``, ``POST .../utvidet/migrering/faktura-startnummer``,
  ``POST .../saft/bilag``, ``POST .../utvidet/migrering/bilag-zip``,
  ``POST .../utvidet/migrering/fakturaer-csv``, and
  ``POST .../utvidet/migrering/utgifter-csv`` render Norwegian Bokmål targets
  (zero em dashes) and detect post-hold state mutations with HTTP 409
  ``approval_target_changed``.
"""

from __future__ import annotations

import asyncio
import io
import zipfile
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, Any

import pytest
from fastapi import FastAPI, File, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import Request as StarletteRequest

from myntos.api.v1.approvals_render import body_of
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import approvals
from myntos.core.clock import utc_now
from myntos.domain.identity.models import AgentApproval, AgentKey, AgentKeyScope
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.saft.models import SaftAccountMapping
from tests.conftest import write
from tests.test_agent_approvals import PDF_BYTES, _approve, _asking, _books

THIS_YEAR = utc_now().year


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


def _camt053_xml(account: str, *, stmt_id: str = "STMT-P8-01") -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt>'
        f"<GrpHdr><MsgId>{stmt_id}</MsgId>"
        f"<CreDtTm>{THIS_YEAR}-04-01T06:00:00+02:00</CreDtTm></GrpHdr>"
        f"<Stmt><Id>{stmt_id}</Id><CreDtTm>{THIS_YEAR}-04-01T06:00:00+02:00</CreDtTm>"
        f"<FrToDt><FrDtTm>{THIS_YEAR}-03-01T00:00:00+01:00</FrDtTm>"
        f"<ToDtTm>{THIS_YEAR}-03-31T23:59:59+02:00</ToDtTm></FrToDt>"
        f"<Acct><Id><Othr><Id>{account}</Id></Othr></Id><Ccy>NOK</Ccy></Acct>"
        "<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp>"
        '<Amt Ccy="NOK">1000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd>'
        f"<Dt><Dt>{THIS_YEAR}-03-01</Dt></Dt></Bal>"
        "<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp>"
        '<Amt Ccy="NOK">1500.00</Amt><CdtDbtInd>CRDT</CdtDbtInd>'
        f"<Dt><Dt>{THIS_YEAR}-03-31</Dt></Dt></Bal>"
        '<Ntry><NtryRef>1</NtryRef><Amt Ccy="NOK">500.00</Amt><CdtDbtInd>CRDT</CdtDbtInd>'
        f"<Sts>BOOK</Sts><BookgDt><Dt>{THIS_YEAR}-03-10</Dt></BookgDt>"
        f"<ValDt><Dt>{THIS_YEAR}-03-10</Dt></ValDt><AcctSvcrRef>REF-P8-001</AcctSvcrRef>"
        "<BkTxCd><Domn><Cd>PMNT</Cd><Fmly><Cd>RCDT</Cd>"
        "<SubFmlyCd>DMCT</SubFmlyCd></Fmly></Domn></BkTxCd>"
        "<NtryDtls><TxDtls><RmtInf><Ustrd>Innbetaling</Ustrd></RmtInf></TxDtls></NtryDtls>"
        "</Ntry></Stmt></BkToCstmrStmt></Document>"
    ).encode()


def _minimal_zip(filename: str = "bilag-1.pdf", content: bytes = PDF_BYTES) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(filename, content)
    return buf.getvalue()


# --- 1. JSON content-type parity & corrupt multipart 422 ---------------------


def test_json_content_type_matching_and_corrupt_multipart_422_at_hold(
    client: TestClient,
) -> None:
    """Only ``application/json`` / ``application/*+json`` parse as JSON; bad multipart is 422."""
    assert approvals.is_json_content_type("application/json") is True
    assert approvals.is_json_content_type("APPLICATION/JSON; charset=utf-8") is True
    assert approvals.is_json_content_type("application/merge-patch+json; charset=utf-8") is True
    assert approvals.is_json_content_type("text/foo+json") is False
    assert approvals.is_json_content_type("text/plain; x=json") is False
    assert approvals.is_json_content_type("application/foo/bar+json") is False
    assert approvals.is_json_content_type("") is False
    assert approvals.is_json_content_type(None) is False

    # body_of() must NOT mis-render text/plain; x=json as JSON.
    fake_approval = AgentApproval(
        company_id=1,
        key_id=1,
        scope="write",
        label="test",
        method="POST",
        path="/api/v1/companies/1/faktura",
        content_type="text/plain; x=json",
        body=b'{"not_json_media_type": 1}',
    )
    assert body_of(fake_approval) == {"_raw_body": '{"not_json_media_type": 1}'}

    # text/foo+json sent to a JSON route must be refused 422 at hold time (never held as 202).
    books = _books(client)
    cid = int(books["id"])
    hdr = _asking(client, cid)
    bad_ct = client.post(
        f"/api/v1/companies/{cid}/parties",
        content=b'{"name":"Bad Media Type AS","party_type":"kunde"}',
        headers={**hdr, "Content-Type": "text/foo+json"},
    )
    assert bad_ct.status_code == 422, bad_ct.text

    # Corrupt multipart (missing boundary) over HTTP returns 400 (never held 202 or 500).
    bad_mp = client.post(
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        content=b"not-a-valid-multipart-body",
        headers={**hdr, "Content-Type": "multipart/form-data"},
    )
    assert bad_mp.status_code == 400, bad_mp.text

    # Without "app" in ASGI scope, Starlette raises raw MultiPartException; hold() maps it to 422.
    mini = FastAPI()

    @mini.post("/api/v1/companies/{company_id}/bank/kontoutskrifter")
    async def _upload(company_id: int, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
        return {"company_id": company_id, "filename": file.filename}

    upload_route = next(
        r
        for r in mini.routes
        if isinstance(r, APIRoute)
        and r.path == "/api/v1/companies/{company_id}/bank/kontoutskrifter"
    )

    async def _run_corrupt(db: AsyncSession) -> None:
        key = await db.scalar(select(AgentKey).where(AgentKey.company_id == cid))
        assert key is not None
        sent = False

        async def _recv() -> dict[str, Any]:
            nonlocal sent
            data = b"" if sent else b"not-a-valid-multipart-body"
            sent = True
            return {"type": "http.request", "body": data, "more_body": False}

        scope: dict[str, Any] = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": f"/api/v1/companies/{cid}/bank/kontoutskrifter",
            "raw_path": f"/api/v1/companies/{cid}/bank/kontoutskrifter".encode(),
            "query_string": b"",
            "headers": [(b"content-type", b"multipart/form-data")],
            "route": upload_route,
            "path_params": {"company_id": str(cid)},
        }
        req = StarletteRequest(scope, receive=_recv)
        with pytest.raises(RequestValidationError):
            await approvals.hold(
                req,
                db,
                key=key,
                scope=AgentKeyScope.POST,
                label="importere en kontoutskrift",
            )

    _run_db(client, _run_corrupt)


# --- 2. Mottak godkjente-avsendere & masseimport (always_approve) ------------


def test_mottak_allowed_sender_and_masseimport_targets_toctou_and_redaction(
    client: TestClient,
) -> None:
    """``godkjente-avsendere`` & ``masseimport`` show targets, redact spam, and detect TOCTOU."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="MottakApprovalAgent")

    # Ensure inbox exists and seed 1 verified SPAM email from receipts@stripe.com.
    inbox_resp = client.get(f"/api/v1/companies/{cid}/mottak/epost-innstillinger")
    assert inbox_resp.status_code == 200, inbox_resp.text

    def _insert_verified_spam(msg_id: str, sha: str) -> None:
        async def _seed(db: AsyncSession) -> None:
            db.add(
                IncomingMailDocument(
                    company_id=cid,
                    message_id=msg_id,
                    attachment_index=0,
                    sender_email="receipts@stripe.com",
                    envelope_from="receipts@stripe.com",
                    recipient_address="bilag@myntos.no",
                    subject="Stripe receipt",
                    filename="receipt.pdf",
                    content_type="application/pdf",
                    byte_size=len(PDF_BYTES),
                    sha256=sha,
                    storage_key=f"test/{sha}.pdf",
                    status=MailDocumentStatus.SPAM,
                    spf_result="pass",
                    dkim_result="pass",
                    dmarc_result="pass",
                    received_at=datetime.now(UTC),
                )
            )

        _run_db(client, _seed)

    _insert_verified_spam("<spam-p8-1@stripe.com>", "1" * 64)

    # Hold always_approve POST .../mottak/godkjente-avsendere.
    held1 = client.post(
        f"/api/v1/companies/{cid}/mottak/godkjente-avsendere",
        json={"sender": "receipts@stripe.com", "move_spam_to_inbox": True},
        headers=hdr,
    )
    assert held1.status_code == 202, held1.text
    aid1 = int(held1.json()["approval_id"])

    # Human sees Norwegian Bokmål target with verified Søppelpost count (zero em dashes).
    human_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid1}").json()
    assert any(
        "Godkjent avsender i Innboks: receipts@stripe.com" in line
        and "henter 1 e-post fra Søppelpost" in line
        and "\u2014" not in line
        for line in human_card["target"]
    ), human_card["target"]

    # Unapproved agent key (mottak_mail_read_allowed=False) MUST NOT see target / spam count.
    agent_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid1}", headers=hdr).json()
    assert agent_card["target"] == [], agent_card["target"]

    # A second verified SPAM email arrives before the human approves -> 409 TOCTOU refusal!
    _insert_verified_spam("<spam-p8-2@stripe.com>", "2" * 64)
    res1 = _approve(client, cid, aid1)
    assert res1.status_code == 409, res1.text
    assert res1.json()["code"] == "approval_target_changed"

    # Also test POST .../mottak/masseimport (always_approve=True): target + sender_policy TOCTOU.
    held2 = client.post(
        f"/api/v1/companies/{cid}/mottak/masseimport",
        json={"enabled": True, "hours": 12},
        headers=hdr,
    )
    assert held2.status_code == 202, held2.text
    aid2 = int(held2.json()["approval_id"])
    card2 = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid2}").json()
    assert any(
        "Masseimport i Innboks: slå på uten timegrense i 12 timer" in line and "\u2014" not in line
        for line in card2["target"]
    ), card2["target"]

    changed = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/mottak/epost-innstillinger",
        json={"sender_policy": "kun_godkjente"},
    )
    assert changed.status_code == 200, changed.text
    res2 = _approve(client, cid, aid2)
    assert res2.status_code == 409, res2.text
    assert res2.json()["code"] == "approval_target_changed"


# --- 3. CAMT.053 bank statement import target + TOCTOU -----------------------


def test_bank_camt053_import_shows_target_and_detects_bank_account_toctou(
    client: TestClient,
) -> None:
    """``POST /bank/kontoutskrifter`` renders CAMT.053 target and blocks bank GL mutations."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="CamtAgent")

    acct_no = "12345678903"
    ba_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": acct_no, "label": "Driftskonto"},
    )
    assert ba_resp.status_code == 201, ba_resp.text
    ba_id = next(
        int(row["id"]) for row in ba_resp.json()["bank_accounts"] if row["account"] == acct_no
    )

    xml_bytes = _camt053_xml(acct_no)
    held = client.post(
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": ("mars.xml", xml_bytes, "application/xml")},
        headers=hdr,
    )
    assert held.status_code == 202, held.text
    aid = int(held.json()["approval_id"])

    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid}").json()
    assert any(
        "Kontoutskrift (camt.053)" in line
        and "1234.56.78903" in line
        and "1 linje" in line
        and "\u2014" not in line
        for line in card["target"]
    ), card["target"]

    # Create 1921 and re-point bank account GL via direct key_write before human approves.
    assert (
        client.post(
            f"/api/v1/companies/{cid}/kontoplan",
            json={"number": "1921", "description": "Driftskonto 2"},
            headers=hdr,
        ).status_code
        == 201
    )
    repoint = client.patch(
        f"/api/v1/companies/{cid}/betalinger/bankkonto/{ba_id}/hovedbokskonto",
        json={"ledger_account_number": "1921"},
        headers=hdr,
    )
    assert repoint.status_code == 200, repoint.text

    res = _approve(client, cid, aid, files=[f["id"] for f in card["files"]])
    assert res.status_code == 409, res.text
    assert res.json()["code"] == "approval_target_changed"


# --- 4. Verdipapirer explicit cash_account_code is_bank_account toggle -------


def test_verdipapirer_csv_import_detects_explicit_cash_account_is_bank_flag_toggle(
    client: TestClient,
) -> None:
    """Toggling ``is_bank_account`` on the chosen brokerage cash account triggers 409."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="VerdBankFlagAgent")

    add_1960 = client.post(
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "1960", "description": "Meglerkonto"},
        headers=hdr,
    )
    assert add_1960.status_code == 201, add_1960.text
    acct_1960_id = next(int(a["id"]) for a in add_1960.json()["accounts"] if a["number"] == "1960")
    assert (
        client.patch(
            f"/api/v1/companies/{cid}/kontoplan/{acct_1960_id}",
            json={"is_bank_account": True},
            headers=hdr,
        ).status_code
        == 200
    )

    sec_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "DNB Bank ASA",
            "isin": "NO0010161896",
            "country_code": "NO",
            "account_code": "1350",
            "broker_account_number": "1960",
            "fritaksmetoden_eligible": True,
        },
    )
    assert sec_resp.status_code == 201, sec_resp.text
    sec_id = int(sec_resp.json()["id"])

    held = client.post(
        f"/api/v1/companies/{cid}/verdipapirer/csv/importer",
        json={
            "rows": [
                {
                    "row_index": 1,
                    "event_kind": "kjop",
                    "event_date": f"{THIS_YEAR}-03-10",
                    "security_id": sec_id,
                    "security_name": "DNB Bank ASA",
                    "isin": "NO0010161896",
                    "quantity": "5",
                    "gross_amount": "1000.00",
                }
            ],
            "cash_account_code": "1960",
            "create_missing_securities": False,
        },
        headers=hdr,
    )
    assert held.status_code == 202, held.text
    aid = int(held.json()["approval_id"])

    # Flip is_bank_account to False via direct key_write between hold and approve.
    assert (
        client.patch(
            f"/api/v1/companies/{cid}/kontoplan/{acct_1960_id}",
            json={"is_bank_account": False},
            headers=hdr,
        ).status_code
        == 200
    )

    res = _approve(client, cid, aid)
    assert res.status_code == 409, res.text
    assert res.json()["code"] == "approval_target_changed"


# --- 5. Recurring setup & § 5-1-3 invoice number series ----------------------


def test_recurring_setup_and_invoice_number_series_targets_and_toctou(
    client: TestClient,
) -> None:
    """``faste-fakturaer/oppsett``, ``nummerserie``, and ``faktura-startnummer`` detect TOCTOU."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="SeriesSetupAgent")

    # 5a. PUT .../faste-fakturaer/oppsett (always_approve=True)
    held_setup = client.put(
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@firma.no",
            "invoice_bcc_email": "arkiv@firma.no",
            "recurring_default_channel": "epost",
        },
        headers=hdr,
    )
    assert held_setup.status_code == 202, held_setup.text
    aid_setup = int(held_setup.json()["approval_id"])
    card_setup = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_setup}").json()
    assert any(
        "Oppsett for faste fakturaer" in line
        and "faktura@firma.no" in line
        and "\u2014" not in line
        for line in card_setup["target"]
    ), card_setup["target"]

    # Mutate company email before human approves -> 409 TOCTOU.
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}",
            json={"email": "ny@firma.no"},
        ).status_code
        == 200
    )
    res_setup = _approve(client, cid, aid_setup)
    assert res_setup.status_code == 409, res_setup.text
    assert res_setup.json()["code"] == "approval_target_changed"

    # 5b. PUT .../faktura/nummerserie and POST .../utvidet/migrering/faktura-startnummer
    held_series = client.put(
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "sequential", "next_number": 500},
        headers=hdr,
    )
    assert held_series.status_code == 202, held_series.text
    aid_series = int(held_series.json()["approval_id"])
    card_series = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_series}").json()
    assert any(
        "Fakturanummerering" in line and "\u2014" not in line for line in card_series["target"]
    ), card_series["target"]

    held_start = client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/faktura-startnummer",
        json={"start_number": 600},
        headers=hdr,
    )
    assert held_start.status_code == 202, held_start.text
    aid_start = int(held_start.json()["approval_id"])
    card_start = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_start}").json()
    assert any(
        "Fakturanummerering" in line and "600" in line and "\u2014" not in line
        for line in card_start["target"]
    ), card_start["target"]

    # Advance series via human PUT /faktura/nummerserie -> both held requests must refuse 409!
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faktura/nummerserie",
            json={"number_format": "sequential", "next_number": 100},
        ).status_code
        == 200
    )
    for aid in (aid_series, aid_start):
        res = _approve(client, cid, aid)
        assert res.status_code == 409, res.text
        assert res.json()["code"] == "approval_target_changed"


# --- 6. SAF-T bilag & migration bulk imports ---------------------------------


def test_saft_bilag_and_migration_bulk_imports_show_targets_and_detect_toctou(
    client: TestClient,
) -> None:
    """``saft/bilag``, ``bilag-zip``, ``fakturaer-csv``, and ``utgifter-csv`` detect TOCTOU."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="BulkMigrationAgent")

    # 6a. POST .../utvidet/migrering/bilag-zip (dry_run=false)
    held_zip = client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/bilag-zip?software=Fiken&dry_run=false",
        files={"file": ("bilag.zip", _minimal_zip(), "application/zip")},
        headers=hdr,
    )
    assert held_zip.status_code == 202, held_zip.text
    aid_zip = int(held_zip.json()["approval_id"])
    card_zip = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_zip}").json()
    assert any(
        "Import av bilagsvedlegg fra ZIP fra Fiken" in line and "\u2014" not in line
        for line in card_zip["target"]
    ), card_zip["target"]

    # Post a voucher between hold and approval -> 409 TOCTOU.
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "direction": "out",
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-15",
            "gross_amount": "250.00",
            "description": "Papir",
            "tax_code": "0",
        },
    )
    assert posted.status_code == 201, posted.text
    res_zip = _approve(client, cid, aid_zip, files=[f["id"] for f in card_zip["files"]])
    assert res_zip.status_code == 409, res_zip.text
    assert res_zip.json()["code"] == "approval_target_changed"

    # 6b. POST .../utvidet/migrering/fakturaer-csv?mode=utstedt&dry_run=false
    sales_csv = (
        b"fakturanr;kunde;dato;forfall;beskrivelse;belop\n"
        b"1;Kunde AS;2026-03-01;2026-03-15;Konsulent;1000\n"
    )
    held_sales = client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/fakturaer-csv?mode=utstedt&dry_run=false",
        files={"file": ("salg.csv", sales_csv, "text/csv")},
        headers=hdr,
    )
    assert held_sales.status_code == 202, held_sales.text
    aid_sales = int(held_sales.json()["approval_id"])
    card_sales = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_sales}").json()
    assert any(
        "Import av salgsfakturaer fra CSV/Excel (utsteder fakturaer)" in line
        and "\u2014" not in line
        for line in card_sales["target"]
    ), card_sales["target"]

    # Agent creates a customer Party via direct key_write between hold and approve -> 409 TOCTOU.
    assert (
        client.post(
            f"/api/v1/companies/{cid}/parties",
            json={"name": "Kunde AS", "party_type": "kunde"},
            headers=hdr,
        ).status_code
        == 201
    )
    res_sales = _approve(client, cid, aid_sales, files=[f["id"] for f in card_sales["files"]])
    assert res_sales.status_code == 409, res_sales.text
    assert res_sales.json()["code"] == "approval_target_changed"

    # 6c. POST .../utvidet/migrering/utgifter-csv?default_status=ubetalt&dry_run=false
    exp_csv = (
        b"dato;leverandor;beskrivelse;kategori;belop\n"
        b"2026-03-02;Leverandor AS;Programvare;Programvare;500\n"
    )
    held_exp = client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/utgifter-csv?default_status=ubetalt&dry_run=false",
        files={"file": ("utgifter.csv", exp_csv, "text/csv")},
        headers=hdr,
    )
    assert held_exp.status_code == 202, held_exp.text
    aid_exp = int(held_exp.json()["approval_id"])
    card_exp = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_exp}").json()
    assert any(
        "Import av utgifter og leverandørfakturaer fra CSV/Excel" in line
        and "2400" in line
        and "\u2014" not in line
        for line in card_exp["target"]
    ), card_exp["target"]

    assert (
        client.post(
            f"/api/v1/companies/{cid}/parties",
            json={"name": "Leverandor AS", "party_type": "leverandor"},
            headers=hdr,
        ).status_code
        == 201
    )
    res_exp = _approve(client, cid, aid_exp, files=[f["id"] for f in card_exp["files"]])
    assert res_exp.status_code == 409, res_exp.text
    assert res_exp.json()["code"] == "approval_target_changed"

    # 6d. POST .../saft/bilag
    held_saft = client.post(
        f"/api/v1/companies/{cid}/saft/bilag",
        files={"file": ("saft.xml", b"<AuditFile/>", "application/xml")},
        data={"til": f"{THIS_YEAR}-03-31"},
        headers=hdr,
    )
    assert held_saft.status_code == 202, held_saft.text
    aid_saft = int(held_saft.json()["approval_id"])
    card_saft = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_saft}").json()
    assert any(
        "SAF-T bilagsimport til IMPORT-journalen" in line
        and f"31.03.{THIS_YEAR}" in line
        and "\u2014" not in line
        for line in card_saft["target"]
    ), card_saft["target"]

    # Insert a SaftAccountMapping between hold and approval -> 409 TOCTOU.
    async def _add_saft_mapping(db: AsyncSession) -> None:
        db.add(
            SaftAccountMapping(
                company_id=cid,
                source_account_id="6800",
                target_account_number="6800",
                description="Kontorrekvisita",
                is_bank_account=False,
            )
        )

    _run_db(client, _add_saft_mapping)
    res_saft = _approve(client, cid, aid_saft, files=[f["id"] for f in card_saft["files"]])
    assert res_saft.status_code == 409, res_saft.text
    assert res_saft.json()["code"] == "approval_target_changed"
