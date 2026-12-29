"""Wave 16 security, concurrency, MCP, approvals, and EN localization regression tests.

Covers all 19 assigned `#630`/`#631` items (`#640`):
- `#1`: Fail-closed dynamic `mottak_mail` gate for `extra_mail_ids` on EHF booking +
  target descriptions & TOCTOU fingerprints in `_approval_targets_ops`/`_approval_fingerprints_ops`.
- `#5`: Bounded `Decimal` exponent/length/finiteness in MCP `_parse_decimal_arg` &
  `canonical_decimal`.
- `#20`: Exact EN entries for `attestering/service/rules.py` owner-rule guards.
- `#51`: `own_shift` / `_is_owned_employee_target` hide `utkast` (own) and non-`publisert` (open).
- `#52`: Body target descriptions & TOCTOU snapshots for `skattekort/hent`,
  `bankkobling/valuta/valider`, and `bankkobling/samtykke`.
- `#53`: MCP `OverflowError`, non-standard JSON constants, and bounded `year`/`int64`/limit args.
- `#54`: `OAuthClient FOR UPDATE` in OAuth lifecycle + `agent_keys.refresh()` revoked-client gate.
- `#55`: `mcp_idempotency` + `mcp_mottak` always run `on_rollback()` even when DB rollback fails.
- `#56`: Sandbox reset deletes `StockMovement` before `Product`, cleans `BankStatementFile` blobs,
  and locks `Organization`/`Company FOR UPDATE`.
- `#61`-`#64` & `#204`: EN regex precedence, dotted/spaced format captures, missing warnings/status
  translations, embedded NB terms & recursive inner error tails, and obsolete regex removal.
- `#145`: `idempotency.is_forbidden_path` excludes live BankID SCA cancel/refresh routes.
- `#146`: `approvals._send` percent-encodes decoded paths containing `?`/`#`/`%`.
- `#147`: MCP `tools/list` hides write tools for `viewer`.
- `#153` & `#210`: `parse_accept_language` rejects `q=nan`/`q=inf`; `i18n_audit` inspects list 422
  `detail`; dead `core.i18n.SUPPORTED_LANGUAGES` removed.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request
from starlette.types import Receive, Scope, Send

from myntos.api.deps_key_admission import _dynamic_mottak_mail_label
from myntos.auth import agent_keys, approval_fingerprints, approval_targets, approvals, idempotency
from myntos.auth._approval_targets_extra import TargetRecordMissingError, own_shift
from myntos.auth.oauth_mcp import (
    mcp_accounting,
    mcp_idempotency,
    mcp_server,
    mcp_tools,
)
from myntos.auth.oauth_mcp import oauth as oauth_service
from myntos.auth.oauth_mcp import sandbox as sandbox_service
from myntos.auth.oauth_mcp.mcp_mottak import call_mottak_mcp_tool
from myntos.auth.oauth_models import OAuthClient
from myntos.core import error_messages_en, i18n
from myntos.core.clock import utc_now
from myntos.core.i18n_audit import audit_english_json_payload, looks_like_untranslated_norwegian
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.bank.models import BankStatementFile
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.identity.errors import AgentKeyStoppedError
from myntos.domain.identity.models import (
    AgentApproval,
    AgentKey,
    AgentKeyScope,
    CompanyMembership,
    OrganizationRole,
    User,
)
from myntos.domain.lager.models import MovementKind, StockMovement, Warehouse
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.lonn.models import Employee
from myntos.domain.mottak.models import IncomingMailDocument
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.domain.produkter.models import Product
from myntos.domain.vaktplan.models import WorkShift, WorkShiftStatus
from myntos.storage.base import DocumentStorage
from tests.conftest import register, write


def _setup_company(client: TestClient, *, email: str, orgnr: str = "910000012") -> int:
    session = register(client, email, full_name="Wave16 Test")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Wave16 {email}"},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def _minimal_pdf() -> bytes:
    return b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class _MemoryStorage(DocumentStorage):
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.deleted: list[str] = []

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        del filename, content_type
        key = f"w16-doc-{len(self.blobs) + 1}.pdf"
        self.blobs[key] = content
        return key

    async def load(self, key: str) -> bytes:
        return self.blobs[key]

    async def save_derived(self, key: str, *, content: bytes, content_type: str) -> None:
        del content_type
        self.blobs[key] = content

    async def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.blobs.pop(key, None)


def _make_session_factory(database_url: str) -> tuple[Any, async_sessionmaker[Any]]:
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


# --- #1: Dynamic mottak_mail gate + extra_mail_ids targets/fingerprints on EHF booking ---


@pytest.mark.asyncio
async def test_wave16_01_dynamic_mottak_mail_label_fail_closed() -> None:
    """``_dynamic_mottak_mail_label`` fails closed on extra_mail_ids or malformed bodies."""

    class _FakeRoute:
        path = "/api/v1/companies/{company_id}/peppol/innkommende/{incoming_id}/bokfor"

    def _build_request(body: bytes, *, headers: list[tuple[bytes, bytes]] | None = None) -> Request:
        sent = False

        async def _receive() -> dict[str, Any]:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.request", "body": b"", "more_body": False}

        scope: dict[str, Any] = {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/companies/1/peppol/innkommende/5/bokfor",
            "headers": headers or [(b"content-type", b"application/json")],
            "route": _FakeRoute(),
        }
        return Request(scope, _receive)

    assert (
        await _dynamic_mottak_mail_label(_build_request(b'{"type_code":"kontorrekvisita"}')) is None
    )
    assert await _dynamic_mottak_mail_label(_build_request(b'{"extra_mail_ids":[]}')) is None
    assert await _dynamic_mottak_mail_label(_build_request(b'{"extra_mail_ids":null}')) is None
    assert await _dynamic_mottak_mail_label(_build_request(b'{"extra_mail_ids":[42]}')) is not None
    assert await _dynamic_mottak_mail_label(_build_request(b"{bad json")) is not None
    assert (
        await _dynamic_mottak_mail_label(
            _build_request(
                b"{}",
                headers=[
                    (b"content-type", b"application/json"),
                    (b"content-length", b"not-a-number"),
                ],
            )
        )
        is not None
    )


@pytest.mark.asyncio
async def test_wave16_01_ehf_booking_extra_mail_ids_held_with_targets_and_fingerprint(
    client: TestClient,
    database_url: str,
) -> None:
    """Direct-post key without mottak_mail access is held 202 when EHF includes extra_mail_ids."""
    cid = _setup_company(client, email="w16-01@example.no")
    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            company.agent_access_enabled = True
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db.get(User, membership.user_id)
            assert user is not None

            issued = await agent_keys.issue_key(
                db,
                company=company,
                membership=membership,
                user=user,
                name="Direct Post No Mail",
                scopes=frozenset({AgentKeyScope.READ, AgentKeyScope.WRITE, AgentKeyScope.POST}),
                approval_scopes=frozenset(),
            )
            pair = await agent_keys.exchange_connection_key(
                db, issued.connection_key, client="w16-test"
            )
            access_token = pair.access_token

            mail_doc = IncomingMailDocument(
                company_id=cid,
                message_id="<w16-01@example.no>",
                attachment_index=0,
                storage_key="w16/mottak/extra-receipt.pdf",
                filename="extra-receipt.pdf",
                content_type="application/pdf",
                byte_size=123,
                sha256=hashlib.sha256(b"extra").hexdigest(),
                sender_email="vendor@example.no",
                envelope_from="vendor@example.no",
                recipient_address="bilag@example.no",
                subject="Vedlegg fra e-post",
                received_at=utc_now(),
            )
            db.add(mail_doc)
            ehf_doc = PeppolIncomingDocument(
                company_id=cid,
                transmission_id="w16-tx-01",
                status=IncomingStatus.NY,
                document_type=IncomingDocumentType.FAKTURA,
                seller_name="Test Leverandor AS",
                seller_orgnr="987654321",
                seller_peppol_id="0192:987654321",
                invoice_number="INV-W16-1",
                issue_date=date(2026, 3, 10),
                due_date=date(2026, 3, 24),
                currency="NOK",
                net_amount=Decimal("1000.00"),
                vat_amount=Decimal("250.00"),
                gross_amount=Decimal("1250.00"),
                ehf_xml="<Invoice/>",
                ehf_sha256=hashlib.sha256(b"<Invoice/>").hexdigest(),
                received_at=utc_now(),
            )
            db.add(ehf_doc)
            await db.commit()
            mail_id = mail_doc.id
            ehf_id = ehf_doc.id

        # Booking with extra_mail_ids must pause for approval with is_mottak_mail=True
        resp = client.post(
            f"/api/v1/companies/{cid}/peppol/innkommende/{ehf_id}/bokfor",
            headers={"Authorization": f"Bearer {access_token}"},
            json={
                "type_code": "kontorrekvisita",
                "occurred_on": "2026-03-10",
                "gross_amount": "1250.00",
                "description": "Kontorutstyr",
                "extra_mail_ids": [mail_id],
            },
        )
        assert resp.status_code == 202, resp.text
        approval_id = int(resp.json()["approval_id"])

        async with sessions() as db:
            approval = await db.get(AgentApproval, approval_id)
            assert approval is not None
            assert approval.is_mottak_mail is True
            assert approval.target_fingerprint is not None
            company = await db.get(Company, cid)
            assert company is not None
            lines = await approval_targets.describe(
                db,
                client.app,
                company,
                "POST",
                approval.path,
                body=approval.body,
            )
            assert any("Tilleggsvedlegg:" in ln for ln in lines), lines

            # Mutating the extra_mail_id row must change the fingerprint.
            mail_row = await db.get(IncomingMailDocument, mail_id)
            assert mail_row is not None
            mail_row.subject = "Endret emne"
            await db.commit()
            fp_after = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                company,
                "POST",
                approval.path,
                body=approval.body,
            )
            assert fp_after != approval.target_fingerprint
    finally:
        await engine.dispose()


# --- #5 & #53: MCP bounded Decimal exponent, OverflowError & int bounds ---


def test_wave16_05_53_mcp_decimal_and_int_parsers_reject_dos_and_overflow() -> None:
    """MCP decimal/int/JSON parsers reject huge exponents, NaN, Infinity, and int64 overflow."""
    for bad_dec in (
        "1e999999999",
        "1e-999999999",
        "0e999999999",
        "NaN",
        "Infinity",
        "-Infinity",
        "1" * 65,
        10**100,
        float("inf"),
        float("nan"),
        True,
    ):
        with pytest.raises(ValueError):
            mcp_accounting._parse_decimal_arg(bad_dec, "quantity")

    for bad_canon in (
        Decimal("1e999999999"),
        Decimal("1e-999999999"),
        Decimal("NaN"),
        Decimal("Infinity"),
    ):
        with pytest.raises(ValueError):
            mcp_idempotency.canonical_decimal(bad_canon)

    assert mcp_idempotency.canonical_decimal(Decimal("1250.50")) == "1250.5"
    assert mcp_idempotency.canonical_decimal(Decimal("0.00")) == "0"

    for bad_int in (
        float("inf"),
        float("-inf"),
        float("nan"),
        1.5,
        True,
        10**30,
        -(10**30),
        "9" * 40,
    ):
        with pytest.raises(ValueError):
            mcp_idempotency.parse_mcp_int_arg(bad_int, "party_id", min_value=1)

    with pytest.raises(ValueError):
        mcp_idempotency.parse_mcp_year_arg(999999, default=2026)
    with pytest.raises(ValueError):
        mcp_idempotency.parse_mcp_year_arg(1800, default=2026)
    assert mcp_idempotency.parse_mcp_year_arg(2026, default=2025) == 2026

    for token in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(ValueError):
            json.loads(token, parse_constant=mcp_idempotency.reject_nonstandard_json_constant)


@pytest.mark.asyncio
async def test_wave16_05_53_mcp_tools_return_structured_error_on_dos_and_overflow(
    client: TestClient,
    database_url: str,
) -> None:
    """MCP tools return structured ``isError=True`` instead of OOM or 500 OverflowError."""
    cid = _setup_company(client, email="w16-05@example.no")
    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            company.agent_access_enabled = True
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db.get(User, membership.user_id)
            assert user is not None
            issued = await agent_keys.issue_key(
                db,
                company=company,
                membership=membership,
                user=user,
                name="MCP DoS Test",
                scopes=frozenset({AgentKeyScope.READ, AgentKeyScope.WRITE}),
            )
            key = await db.get(AgentKey, issued.key.id)
            assert key is not None
            await db.commit()
            access = agent_keys.KeyAccess(
                key=key,
                user=user,
                role=membership.role,
                company_name=company.name,
            )

            # #5: create_invoice_draft with 1e999999999 returns invalid_params fast
            res_oom = await mcp_accounting._call_accounting_mcp_tool(
                db,
                access=access,
                company=company,
                membership=membership,
                tool_name="create_invoice_draft",
                arguments={
                    "buyer_name": "Kunde AS",
                    "lines": [
                        {"description": "Test", "quantity": "1e999999999", "unit_price": "10"}
                    ],
                },
            )
            assert res_oom is not None and res_oom["isError"] is True
            assert res_oom["structuredContent"]["error"] == "invalid_params"

            # #53: handle_mcp_jsonrpc catches OverflowError and bounded year/limit/id
            rpc_year = await mcp_server.handle_mcp_jsonrpc(
                db,
                access=access,
                payload={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "get_company_overview", "arguments": {"year": 10**30}},
                },
            )
            assert rpc_year is not None
            assert rpc_year["result"]["isError"] is True

            await db.refresh(key)
            await db.refresh(user)
            rpc_vat = await mcp_server.handle_mcp_jsonrpc(
                db,
                access=access,
                payload={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "get_vat_summary", "arguments": {"year": float("inf")}},
                },
            )
            assert rpc_vat is not None
            assert rpc_vat["result"]["isError"] is True

            await db.refresh(key)
            await db.refresh(user)

            async def _boom(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
                raise OverflowError("cannot convert float infinity to integer")

            with patch.object(mcp_server, "_call_mcp_tool", side_effect=_boom):
                rpc_ovf = await mcp_server.handle_mcp_jsonrpc(
                    db,
                    access=access,
                    payload={
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "get_company_overview", "arguments": {}},
                    },
                )
            assert rpc_ovf is not None
            assert rpc_ovf["result"]["isError"] is True
            assert rpc_ovf["result"]["structuredContent"]["error"] == "invalid_arguments"
            assert "infinity" not in rpc_ovf["result"]["structuredContent"]["detail"].lower()
    finally:
        await engine.dispose()


# --- #51: own_shift & _is_owned_employee_target status filters ---


@pytest.mark.asyncio
async def test_wave16_51_own_shift_hides_utkast_and_avlyst_shifts(
    client: TestClient,
    database_url: str,
) -> None:
    """Employee approval helpers hide unpublished utkast and avlyst open shifts."""
    cid = _setup_company(client, email="w16-51@example.no")
    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user_id = membership.user_id

            emp = Employee(
                company_id=cid,
                user_id=user_id,
                full_name="Ansatt En",
                fnr_encrypted=b"enc",
                fnr_hmac="a" * 64,
                fnr_masked="010190*****",
                is_active=True,
            )
            db.add(emp)
            await db.flush()

            own_draft = WorkShift(
                company_id=cid,
                employee_id=emp.id,
                shift_date=date(2026, 4, 1),
                start_time="08:00",
                end_time="16:00",
                planned_hours=Decimal("7.50"),
                role_label="",
                status=WorkShiftStatus.UTKAST.value,
            )
            own_pub = WorkShift(
                company_id=cid,
                employee_id=emp.id,
                shift_date=date(2026, 4, 2),
                start_time="08:00",
                end_time="16:00",
                planned_hours=Decimal("7.50"),
                role_label="",
                status=WorkShiftStatus.PUBLISERT.value,
            )
            open_draft = WorkShift(
                company_id=cid,
                employee_id=None,
                shift_date=date(2026, 4, 3),
                start_time="08:00",
                end_time="16:00",
                planned_hours=Decimal("7.50"),
                role_label="",
                status=WorkShiftStatus.UTKAST.value,
            )
            open_cancelled = WorkShift(
                company_id=cid,
                employee_id=None,
                shift_date=date(2026, 4, 4),
                start_time="08:00",
                end_time="16:00",
                planned_hours=Decimal("7.50"),
                role_label="",
                status=WorkShiftStatus.AVLYST.value,
            )
            open_pub = WorkShift(
                company_id=cid,
                employee_id=None,
                shift_date=date(2026, 4, 5),
                start_time="08:00",
                end_time="16:00",
                planned_hours=Decimal("7.50"),
                role_label="",
                status=WorkShiftStatus.PUBLISERT.value,
            )
            db.add_all([own_draft, own_pub, open_draft, open_cancelled, open_pub])
            await db.commit()

            bytte_draft_path = f"/api/v1/companies/{cid}/ansatt/vakter/{own_draft.id}/bytte"
            bytte_pub_path = f"/api/v1/companies/{cid}/ansatt/vakter/{own_pub.id}/bytte"
            ta_draft_path = f"/api/v1/companies/{cid}/ansatt/vakter/{open_draft.id}/ta"
            ta_cancel_path = f"/api/v1/companies/{cid}/ansatt/vakter/{open_cancelled.id}/ta"
            ta_pub_path = f"/api/v1/companies/{cid}/ansatt/vakter/{open_pub.id}/ta"

            with pytest.raises(TargetRecordMissingError):
                await own_shift(db, company, bytte_draft_path, own_draft.id, user_id=user_id)
            assert (
                await approval_fingerprints._is_owned_employee_target(
                    db, company, "shift_id", bytte_draft_path, own_draft.id, user_id=user_id
                )
                is False
            )

            desc_own = await own_shift(db, company, bytte_pub_path, own_pub.id, user_id=user_id)
            assert "02.04.2026" in desc_own
            assert (
                await approval_fingerprints._is_owned_employee_target(
                    db, company, "shift_id", bytte_pub_path, own_pub.id, user_id=user_id
                )
                is True
            )

            for hidden_shift, hidden_path in (
                (open_draft, ta_draft_path),
                (open_cancelled, ta_cancel_path),
            ):
                with pytest.raises(TargetRecordMissingError):
                    await own_shift(db, company, hidden_path, hidden_shift.id, user_id=user_id)
                assert (
                    await approval_fingerprints._is_owned_employee_target(
                        db, company, "shift_id", hidden_path, hidden_shift.id, user_id=user_id
                    )
                    is False
                )

            desc_open = await own_shift(db, company, ta_pub_path, open_pub.id, user_id=user_id)
            assert "05.04.2026" in desc_open
            assert (
                await approval_fingerprints._is_owned_employee_target(
                    db, company, "shift_id", ta_pub_path, open_pub.id, user_id=user_id
                )
                is True
            )
    finally:
        await engine.dispose()


# --- #52: Body target descriptions & TOCTOU snapshots for 3 key_send routes ---


@pytest.mark.asyncio
async def test_wave16_52_key_send_body_targets_and_snapshots(
    client: TestClient,
    database_url: str,
) -> None:
    """Three body-addressed key_send routes emit Norwegian targets and sensitive fingerprints."""
    cid = _setup_company(client, email="w16-52@example.no")
    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            emp = Employee(
                company_id=cid,
                full_name="Kari Nordmann",
                fnr_encrypted=b"enc",
                fnr_hmac="b" * 64,
                fnr_masked="020290*****",
                is_active=True,
            )
            ba = CompanyBankAccount(company_id=cid, account="12345678903", is_primary=True)
            consent = BankConsent(
                company_id=cid,
                provider="ztl",
                bic="DNBANOKKXXX",
                bank_name="DNB",
                status=BankConsentStatus.AKTIV.value,
                valid_days=180,
            )
            db.add_all([emp, ba, consent])
            await db.flush()
            conn = BankConnectedAccount(
                company_id=cid,
                consent_id=consent.id,
                provider="ztl",
                external_account_id="ext-acct-1",
                name="Driftskonto",
                bban="12345678903",
                bic="DNBANOKKXXX",
                country="NO",
            )
            db.add(conn)
            await db.commit()

            # 1. POST .../lonn/skattekort/hent
            sk_path = f"/api/v1/companies/{cid}/lonn/skattekort/hent"
            sk_body = json.dumps({"year": 2026, "employee_ids": [emp.id]}).encode()
            sk_targets = await approval_targets.describe(
                db, client.app, company, "POST", sk_path, body=sk_body
            )
            assert sk_targets and "Kari Nordmann" in sk_targets[0] and "2026" in sk_targets[0]
            sk_fp1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, company, "POST", sk_path, body=sk_body
            )
            assert sk_fp1 is not None
            emp.is_active = False
            await db.commit()
            sk_fp2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, company, "POST", sk_path, body=sk_body
            )
            assert sk_fp2 != sk_fp1

            # 2. POST .../betalinger/bankkobling/valuta/valider
            fx_path = f"/api/v1/companies/{cid}/betalinger/bankkobling/valuta/valider"
            fx_body = json.dumps(
                {
                    "connected_account_id": conn.id,
                    "consent_id": consent.id,
                    "item": {
                        "creditor_name": "Berlin GmbH",
                        "creditor_account": "DE89370400440532013000",
                        "amount": "1500.00",
                        "currency": "EUR",
                        "creditor_country": "DE",
                    },
                }
            ).encode()
            fx_targets = await approval_targets.describe(
                db, client.app, company, "POST", fx_path, body=fx_body
            )
            assert any("Berlin GmbH" in t and "1500.00 EUR" in t for t in fx_targets), fx_targets
            assert any("Driftskonto" in t for t in fx_targets), fx_targets
            assert any("DNB" in t for t in fx_targets), fx_targets
            fx_fp1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, company, "POST", fx_path, body=fx_body
            )
            assert fx_fp1 is not None
            consent.status = BankConsentStatus.TILBAKEKALT.value
            await db.commit()
            fx_fp2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, company, "POST", fx_path, body=fx_body
            )
            assert fx_fp2 != fx_fp1

            # 3. POST .../betalinger/bankkobling/samtykke
            sam_path = f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke"
            sam_body = json.dumps(
                {
                    "provider": "ztl",
                    "bic": "DNBANOKKXXX",
                    "valid_days": 180,
                    "redirect_uri": "https://myntos.no/bank",
                    "bank_account_id": ba.id,
                }
            ).encode()
            sam_targets = await approval_targets.describe(
                db, client.app, company, "POST", sam_path, body=sam_body
            )
            assert any("Open Banking-samtykke" in t and "DNBANOKKXXX" in t for t in sam_targets)
            assert any("1234.56.78903" in t for t in sam_targets)
            sam_fp = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, company, "POST", sam_path, body=sam_body
            )
            assert sam_fp is not None
    finally:
        await engine.dispose()


# --- #54: OAuthClient FOR UPDATE & revoked client blocked in agent_keys.refresh ---


@pytest.mark.asyncio
async def test_wave16_54_agent_keys_refresh_blocks_revoked_oauth_client(
    client: TestClient,
    database_url: str,
) -> None:
    """``agent_keys.refresh`` refuses refresh tokens whose ``OAuthClient`` is revoked (SEC-17)."""
    cid = _setup_company(client, email="w16-54@example.no")
    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            company.agent_access_enabled = True
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db.get(User, membership.user_id)
            assert user is not None

            oauth_client = await oauth_service.register_oauth_client(
                db,
                user,
                name="Wave16 OAuth Client",
                redirect_uris=["https://app.example.no/cb"],
            )
            issued = await agent_keys.issue_key(
                db,
                company=company,
                membership=membership,
                user=user,
                name="OAuth Child Key",
                scopes=frozenset({AgentKeyScope.READ}),
                oauth_client_id=oauth_client.client_id,
            )
            pair = await agent_keys.exchange_connection_key(
                db, issued.connection_key, client="w16-oauth"
            )
            refresh_tok = pair.refresh_token
            await db.commit()

            # Simulate a revoked OAuthClient whose child AgentKey row is still unrevoked
            # (or raced during revocation): agent_keys.refresh must fail closed.
            row = await db.scalar(
                select(OAuthClient).where(OAuthClient.client_id == oauth_client.client_id)
            )
            assert row is not None
            row.revoked_at = utc_now()
            await db.commit()

            with pytest.raises(AgentKeyStoppedError, match="OAuth-klienten er tilbakekalt"):
                await agent_keys.refresh(db, refresh_tok, client="w16-oauth")
    finally:
        await engine.dispose()


# --- #55: MCP idempotency & mottak always clean orphan R2 blobs even if rollback fails ---


@pytest.mark.asyncio
async def test_wave16_55_mcp_idempotency_runs_on_rollback_even_when_db_rollback_fails(
    client: TestClient,
    database_url: str,
) -> None:
    """Unkeyed & keyed ``run_idempotent_mcp_tool`` invoke ``on_rollback`` if DB rollback raises."""
    cid = _setup_company(client, email="w16-55@example.no")
    engine, sessions = _make_session_factory(database_url)
    try:
        for raw_key in (None, "w16-idem-key-55"):
            cleaned: list[str] = []

            async with sessions() as db:
                membership = await db.scalar(
                    select(CompanyMembership).where(CompanyMembership.company_id == cid)
                )
                assert membership is not None

                async def _failing_execute() -> dict[str, Any]:
                    raise RuntimeError("upload boom")

                async def _on_rollback(sink: list[str] = cleaned) -> None:
                    sink.append("cleaned")

                async def _failing_rollback() -> None:
                    raise RuntimeError("db connection lost")

                with (
                    patch.object(db, "rollback", side_effect=_failing_rollback),
                    pytest.raises(RuntimeError, match="db connection lost"),
                ):
                    await mcp_idempotency.run_idempotent_mcp_tool(
                        db,
                        company_id=cid,
                        user_id=membership.user_id,
                        tool_name="upload_to_mottak",
                        raw_idempotency_key=raw_key,
                        canonical_request={"n": 1},
                        execute=_failing_execute,
                        ok_fn=mcp_accounting._mcp_tool_ok,
                        err_fn=mcp_accounting._mcp_tool_err,
                        commit_claim_before_execute=True,
                        on_rollback=_on_rollback,
                    )
                assert cleaned == ["cleaned"], f"on_rollback skipped for raw_key={raw_key!r}"

        # Direct mottak test: even if db.rollback raises on commit failure, R2 blobs are deleted.
        mem_storage = _MemoryStorage()
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            company.agent_access_enabled = True
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db.get(User, membership.user_id)
            assert user is not None
            issued = await agent_keys.issue_key(
                db,
                company=company,
                membership=membership,
                user=user,
                name="MCP Mottak Cleanup",
                scopes=frozenset({AgentKeyScope.READ, AgentKeyScope.WRITE}),
            )
            key = await db.get(AgentKey, issued.key.id)
            assert key is not None
            access = agent_keys.KeyAccess(
                key=key, user=user, role=membership.role, company_name=company.name
            )
            await db.commit()

            async def _boom_commit() -> None:
                raise RuntimeError("commit failed")

            async def _boom_rollback() -> None:
                raise RuntimeError("rollback also failed")

            pdf_b64 = base64.b64encode(_minimal_pdf()).decode("ascii")
            with (
                patch.object(db, "commit", side_effect=_boom_commit),
                patch.object(db, "rollback", side_effect=_boom_rollback),
                pytest.raises(RuntimeError, match="rollback also failed"),
            ):
                await call_mottak_mcp_tool(
                    db,
                    access=access,
                    company=company,
                    membership=membership,
                    tool_name="upload_to_mottak",
                    arguments={
                        "files": [{"filename": "kvittering.pdf", "content_base64": pdf_b64}]
                    },
                    ok_fn=mcp_accounting._mcp_tool_ok,
                    err_fn=mcp_accounting._mcp_tool_err,
                    storage=mem_storage,
                )
            assert len(mem_storage.deleted) >= 1
            assert mem_storage.blobs == {}
    finally:
        await engine.dispose()


# --- #56: Sandbox reset clears StockMovement before Product & collects BankStatementFile blobs ---


@pytest.mark.asyncio
async def test_wave16_56_sandbox_reset_deletes_stock_movements_and_statement_blobs(
    client: TestClient,
    database_url: str,
) -> None:
    """Sandbox reset deletes StockMovement before Product and cleans BankStatementFile blobs."""
    _setup_company(client, email="w16-56@example.no")
    engine, sessions = _make_session_factory(database_url)
    mem_storage = _MemoryStorage()
    try:
        async with sessions() as db:
            user = await db.scalar(select(User).where(User.email == "w16-56@example.no"))
            assert user is not None
            summary = await sandbox_service.create_sandbox_company(db, user, name="W16 Sandbox")
            await db.commit()
            sb_cid = summary.company_id

            product = await db.scalar(select(Product).where(Product.company_id == sb_cid))
            assert product is not None
            wh = Warehouse(company_id=sb_cid, code="HOVED", name="Hovedlager", is_default=True)
            db.add(wh)
            await db.flush()
            mov = StockMovement(
                company_id=sb_cid,
                warehouse_id=wh.id,
                product_id=product.id,
                movement_kind=MovementKind.MOTTAK.value,
                quantity_delta=Decimal("5.000"),
                unit_cost=Decimal("100.00"),
                moved_on=date(2026, 3, 1),
            )
            stmt_key = await mem_storage.save(
                content=b"<Document/>", filename="stmt.xml", content_type="application/xml"
            )
            stmt_file = BankStatementFile(
                company_id=sb_cid,
                filename="stmt.xml",
                content_type="application/xml",
                camt_version="camt.053.001.08",
                sha256=hashlib.sha256(b"<Document/>").hexdigest(),
                byte_size=11,
                storage_key=stmt_key,
            )
            db.add_all([mov, stmt_file])
            await db.commit()

            reset_summary = await sandbox_service.reset_sandbox_company(
                db, user, company_id=sb_cid, storage=mem_storage
            )
            assert reset_summary.last_reset_at is not None
            assert stmt_key in mem_storage.deleted
            assert stmt_key not in mem_storage.blobs
            remaining_movs = list(
                await db.scalars(select(StockMovement).where(StockMovement.company_id == sb_cid))
            )
            assert remaining_movs == []
    finally:
        await engine.dispose()


# --- #145: Idempotency forbids live BankID SCA cancel/refresh routes ---


def test_wave16_145_idempotency_forbids_live_sca_routes() -> None:
    """BankID SCA cancel and consent-refresh routes are never cached in ``idempotency_record``."""
    assert idempotency.is_forbidden_path(
        "/api/v1/companies/12/betalinger/bankkobling/betalinger/99/avbryt"
    )
    assert idempotency.is_forbidden_path(
        "/api/v1/companies/12/betalinger/bankkobling/samtykke/7/oppdater"
    )
    assert idempotency.is_forbidden_path("/api/v1/companies/12/betalinger/bankkobling/samtykke")
    assert not idempotency.is_forbidden_path(
        "/api/v1/companies/12/betalinger/bankkobling/betalinger/99/bokfor"
    )


# --- #146: Approval replay escapes ?, #, % in decoded path ---


@pytest.mark.asyncio
async def test_wave16_146_approval_send_escapes_reserved_path_chars() -> None:
    """``approvals._send`` percent-encodes decoded path segments containing ``?``, ``#``, ``%``."""
    captured: dict[str, Any] = {}

    async def _capture_app(scope: Scope, receive: Receive, send: Send) -> None:
        del receive
        captured["path"] = scope["path"]
        captured["query_string"] = scope["query_string"]
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": b'{"ok":true}'})

    replay = approvals.Replay(approval_id=1, key_id=2, company_id=3, method="POST", path="/x")
    weird_path = "/api/v1/companies/3/items/a?b#c%20d e"
    ans = await approvals._send(
        _capture_app,
        replay,
        method="POST",
        path=weird_path,
        query="dry_run=true",
        content=b"{}",
        content_type="application/json",
    )
    assert ans.status == 200
    assert captured["path"] == weird_path
    assert captured["query_string"] == b"dry_run=true"


# --- #147: MCP tools/list excludes write tools for viewer ---


def test_wave16_147_mcp_tools_for_viewer_excludes_write_tools() -> None:
    """``_tools_for_role(VIEWER)`` hides ``create_invoice_draft`` and ``upload_to_mottak``."""
    viewer_names = {t["name"] for t in mcp_tools._tools_for_role(OrganizationRole.VIEWER)}
    assert "get_company_overview" in viewer_names
    assert "list_vouchers" in viewer_names
    assert "create_invoice_draft" not in viewer_names
    assert "upload_to_mottak" not in viewer_names

    member_names = {t["name"] for t in mcp_tools._tools_for_role(OrganizationRole.MEMBER)}
    assert "create_invoice_draft" in member_names
    assert "upload_to_mottak" in member_names


# --- #153 & #210: i18n Accept-Language NaN/Inf, list 422 audit, dead constant ---


def test_wave16_153_210_i18n_qvalue_and_list_detail_audit_and_cleanup() -> None:
    """Accept-Language rejects NaN/Inf; i18n_audit scans 422 lists; dead const removed."""
    assert i18n.parse_accept_language("en;q=nan, nb;q=0.5") == "nb"
    assert i18n.parse_accept_language("en;q=inf, nb;q=0.5") == "nb"
    assert i18n.parse_accept_language("en;q=-inf") is None
    assert i18n.parse_accept_language("en;q=1.5, nb;q=0.5") == "nb"
    assert i18n.parse_accept_language("en;q=0.9, nb;q=0.8") == "en"
    assert not hasattr(i18n, "SUPPORTED_LANGUAGES")

    payload = {
        "detail": [
            {
                "type": "value_error",
                "loc": ["body", "notes"],
                "msg": "Value error, feltet kan ikke være tomt og må fylles ut før innsending",
            }
        ]
    }
    leaks = audit_english_json_payload(payload)
    assert leaks >= 1


# --- #20, #61, #62, #63, #64, #204 + Wave 16 peer EN batches (#643, #650, #651, #658) ---


def test_wave16_en_localization_fixes_and_peer_batches() -> None:
    """Verify every Wave 16 EN localization fix and peer EN batch produces leak-free English."""
    reported: list[str] = []

    def _spy(text: str, *, source: str, code: str | None = None) -> bool:
        del source, code
        reported.append(text)
        return True

    cases: list[tuple[str, str]] = [
        # #20
        (
            "bare eier kan opprette, endre eller slette attesteringsregler som krever eier",
            "Only an owner",
        ),
        (
            "bare eier kan sette høyere eller lik prioritet som en aktiv eier-regel",
            "active owner approval rule",
        ),
        # #61: aarsregnskap no longer shadows non-aarsregnskap fields
        ("begrunnelsen kan være høyst 500 tegn", "The reason may be at most 500 characters."),
        ("Begrunnelsen kan være høyst 500 tegn.", "The explanation can be at most 500 characters."),
        ("regelnavnet kan være høyst 120 tegn", "The rule name can be at most 120 characters."),
        ("scenarionavn kan være høyst 64 tegn", "Scenario name can be at most 64 characters."),
        (
            "regnskapsprinsipper kan være høyst 8000 tegn",
            "regnskapsprinsipper can be at most 8000 characters.",
        ),
        # #62: IPv4, dotted dates/accounts/decimals, space-separated thousands
        (
            "integrasjonsnøkkelen kan ikke brukes fra adressen 192.0.2.42. En eier kan lage en ny "
            "nøkkel med riktig adresse under Innstillinger for selskapet → Integrasjoner i Myntos.",
            "192.0.2.42",
        ),
        (
            "kravet har trekkpliktig del på 12 345,00 kr og kan ikke utbetales direkte her uten "
            "forskuddstrekk, arbeidsgiveravgift og A-melding. Koble kravet til en lønnskjøring "
            "under Lønn for å utbetale det.",
            "12 345,00 NOK",
        ),
        (
            "Selskapet er oppløst, og regnskapet slutter 31.12.2026. Dette er selskapets siste "
            "regnskapsår: ingen nye år åpnes etter at det er avsluttet.",
            "31.12.2026",
        ),
        (
            "Regnskapsåret 2026 varer til 31.12.2026. Et år avsluttes etter at det er over, "
            "ellers låses det mens det fortsatt skjer ting.",
            "31.12.2026",
        ),
        (
            "Negative midlertidige forskjeller gir en beregnet utsatt skattefordel på "
            "12 345,00 kr (22 %). Etter NRS 8 kan små foretak la være å balanseføre "
            "utsatt skattefordel, så konto 1070 settes til 0,00 kr.",
            "12 345,00 NOK",
        ),
        (
            "Konto 2060 Privatkonto har en saldo på 100.00. Et aksjeselskap har ingen privatkonto: "
            "penger tatt ut til en aksjonær er lån (aksjeloven § 8-7) eller utbytte (§ 8-1), "
            "og bør føres om. Saldoen står urørt ved avslutningen.",
            "100.00",
        ),
        (
            "Konto 1920 Driftskonto er bankkontoen 1234.56.78903. Be en administrator eller eier "
            "merke den som bankkonto under Kontoplan, så regner oversikten pengene der med i "
            "banken.",
            "1234.56.78903",
        ),
        (
            "1920 Driftskonto er bankkontoen 1234.56.78903. Merk konto 1920 som bankkonto under "
            "Kontoplan, så regner oversikten pengene der med i banken. Bilagene blir stående på "
            "kontoen. Vil regnskapsføreren heller ha saldoen på 1920 Bankinnskudd, endre kontoen "
            "på linja til 1920.",
            "1234.56.78903",
        ),
        (
            "Sammenlignet fra 01.01.2026 til 31.03.2026. Inngående balanse er holdt utenfor på "
            "begge sider.",
            "31.03.2026",
        ),
        # #63: warnings & status_melding
        ("Linje 3: hoppet over (ugyldig dato «abc»)", "Line 3: skipped"),
        ("Linje 3: hoppet over (beløp er 0,00 eller mangler)", "amount is 0.00 or missing"),
        ("Linje 3: hoppet over (beløp mangler eller er 0,00)", "amount is 0.00 or missing"),
        (
            "Linje 3: hoppet over (negativ kreditering/innbetaling -45.50 kr)",
            "negative credit/payment -45.50 NOK",
        ),
        (
            "14.03.2026: 10.50 t overstiger alminnelig arbeidstid 9 t/dag (aml. § 10-4).",
            "9 h/day",
        ),
        (
            "Uke 11: 42.00 t overstiger alminnelig arbeidstid 40 t/uke (aml. § 10-4).",
            "40 h/week",
        ),
        (
            "Altinn Dialogporten krever 9-sifret organisasjonsnummer og er ikke tilgjengelig "
            "for privatperson uten org.nr.",
            "9-digit organisation number",
        ),
        (
            "Altinn Dialogporten er ikke satt opp i denne installasjonen.",
            "not configured",
        ),
        (
            "Selskapet må ha en godkjent Altinn-systembruker for å hente meldinger og "
            "kvitteringer fra Altinn. Sett opp systembrukeren under Innstillinger for selskapet.",
            "approved Altinn system user",
        ),
        (
            "Klarte ikke å hente meldinger fra Altinn Dialogporten akkurat nå.",
            "Could not fetch messages",
        ),
        (
            "Linje 4: transaksjon med status 'pending' ble hoppet over.",
            "transaction with status",
        ),
        (
            "Linje 4: rad med utbetalingsstatus 'FAILED' ble hoppet over.",
            "payout status",
        ),
        (
            "Kassamanko på 50.00 kr føres til debet på konto 7790 (Kassedifferanse, mva-kode 0).",
            "Cash shortage of 50.00 NOK",
        ),
        # #64: mixed NB+EN fixes & recursive inner tails
        (
            "konto 3000 er en inntektskonto, og typen du valgte føres på en kostnadskonto",
            "an income account, while the selected entry type must post to an expense account",
        ),
        (
            "ugyldig år for sammenstillingsoppgave: 1800",
            "Invalid year for annual income statement: 1800.",
        ),
        (
            "ugyldig år for avstemming: 1800",
            "Invalid year for reconciliation: 1800.",
        ),
        (
            "Utenlandsbetaling krever selskapets fullstendige adresse "
            "(gateadresse, postnummer, poststed). Legg inn selskapets adresse under "
            "Innstillinger → Selskap før du sender betalingen.",
            "street address, postal code, city",
        ),
        (
            "Inngående saldo for jordbrukskonto (50 000,00 kr) kunne ikke lagres automatisk "
            "på skattekortet: Regnskapsåret 2024 er avsluttet.",
            "Financial year 2024 is closed.",
        ),
        (
            "ugyldig virksomhetsnummer (underenhet): regnskapsåret 2024 er avsluttet.",
            "Financial year 2024 is closed.",
        ),
        # #204: exact duplicate email still translates via _EXACT_EN
        (
            "det finnes allerede en konto med denne e-postadressen.",
            "already exists",
        ),
        # Peer batches #643, #650, #651, #658
        (
            "Innstillinger for automatisk bokføring ble endret underveis",
            "Automatic posting settings were changed",
        ),
        (
            "en linje kan ha bare en verdi for «Avdeling». "
            "Er beløpet delt mellom to, før det som to linjer",
            "A line can only have one value for 'Avdeling'.",
        ),
        (
            "nøkkelen har ikke tilgang til å koble e-post fra Innboks til innkommende EHF",
            "link Inbox emails to incoming EHF",
        ),
        (
            "kan bare be om bytte på en publisert vakt",
            "published shift",
        ),
        (
            "Ugyldig organisasjonsnummer for orgnr.",
            "Invalid organisation number for orgnr.",
        ),
        (
            "2 budsjett er knyttet til verdier i «Avdeling», så den kan ikke slettes. "
            "Slett budsjettene eller deaktiver dimensjonen i stedet",
            "2 budget(s) are linked to values in 'Avdeling'",
        ),
        # #660 (w16-finance)
        (
            "Forskuddsskatt for 2026 (1. termin) er allerede bokført (bilag 2026-10). "
            "Reverser bilaget først dersom du skal bokføre på nytt.",
            "Advance tax for 2026 (term 1) is already booked (voucher 2026-10).",
        ),
        (
            "Skatteoppgjør for 2025 er allerede bokført (bilag 2026-12). "
            "Reverser bilaget først dersom du skal bokføre på nytt.",
            "Tax settlement for 2025 is already booked (voucher 2026-12).",
        ),
        (
            "Konto 2700/2710/2711 har uavklart saldo på 1 500,00 kr som ikke stemmer med "
            "åpne mva-terminer per 31.03.2026.",
            "unexplained balance of 1 500,00 kr",
        ),
        # #661 (w16-mva-skatt)
        (
            "Organisasjonsnummeret ble endret under synkronisering mot Altinn. Prøv igjen.",
            "organisation number changed",
        ),
        (
            "startdatoen for primærnæring kan ikke flyttes etter termin 1, som allerede er "
            "sendt eller merket som sendt fra et annet program",
            "cannot be moved past termin 1",
        ),
        (
            "bilag 2026-5 er datert 2026-04-01, som er etter oppgjørsdatoen 2026-03-31",
            "after the settlement date 2026-03-31",
        ),
        (
            "mva-kode 1 har sats 25 % på 2026-03-01, ikke 15 %",
            "VAT code 1 has rate 25% on 2026-03-01, not 15%.",
        ),
        # #664 (w16-filings)
        (
            "Note 2 (lønnskostnader) (1 000 000 000 000 000) overstiger "
            "Brønnøysundregistrenes maksgrense på 15 siffer (999 999 999 999 999) i RR-0002-U.",
            "Note 2 (payroll expenses)",
        ),
        (
            "RR-0002-filene gjelder ulike organisasjonsnumre (910000012 og 987654321).",
            "910000012 and 987654321",
        ),
        (
            "Aksjonæren «Ola Nordmann» får negativ aksjebeholdning (-10) etter hendelsen "
            "2026-03-01. Kontroller rekkefølgen og tidspunktet for hendelsene.",
            "negative holding (-10)",
        ),
        (
            "Midlertidig forskjell «Jordbruk» beregnes allerede fra aktiv jordbrukskonto "
            "og ble ikke talt dobbelt.",
            "active agricultural equalisation account",
        ),
        # #665 (w16-commerce)
        (
            "EHF-sendingen pågår fortsatt. Vent noen minutter før du avklarer den manuelt.",
            "still in progress",
        ),
        (
            "Betalingen har status «InProgress» hos banken og kan ikke erstattes før "
            "den er kansellert eller utløpt.",
            "status 'InProgress' at the bank",
        ),
    ]

    with patch.object(error_messages_en, "report_untranslated_text", side_effect=_spy):
        for nb, expected_fragment in cases:
            out = error_messages_en.localize_text(nb, language="en")
            assert out != nb, f"Not translated: {nb!r}"
            assert expected_fragment in out, f"{expected_fragment!r} missing from {out!r}"
            assert not looks_like_untranslated_norwegian(out), f"NB leak in {out!r}"
            assert "\u2014" not in out

    assert reported == [], f"Unexpected untranslated reports: {reported}"
