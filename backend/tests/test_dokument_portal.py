"""Comprehensive tests for Batch 1F:
- EEA outbound document email client (#69): strict separation from Cloudflare
- Customer invoice & quote portal (/vis-dokument/), read receipts & online quote acceptance
- Pakkseddel / Følgeseddel pure-Python A4 PDF generator
- Invoice extra PDF/image attachments
- Customer groups & atomic mass draft invoicing
- Scheduled auto-purring plans & runner respecting Norwegian 14-day and inkassosats rules
- Debt-collection (inkasso) JSON + Norwegian CSV hand-off bundle
- Cross-company 404 isolation and OpenAPI/key-scope guardrails.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from decimal import Decimal
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos.api.deps import (
    KEY_SCOPE_EXTENSION,
    KEY_SEND_EXTENSION,
    get_document_storage,
    get_mailer,
    get_working_files,
)
from myntos.api.openapi import generate_operation_id
from myntos.api.v1 import dokument_portal
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.db.session import get_session
from myntos.domain.faktura import portal_models
from myntos.domain.faktura.payments import today_in_norway
from myntos.domain.faktura.portal_models import (
    AutoPurringPlan,
    CustomerGroup,
    CustomerGroupMember,
    DocumentEmailLog,
    DocumentShareLink,
    InvoiceExtraAttachment,
)
from myntos.domain.ledger.models import Journal, Transaction
from myntos.main import create_app
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.working import LocalWorkingStore
from tests.conftest import (
    TEST_ORIGIN,
    RecordingMailer,
    agent_header,
    register,
    verify_latest_email,
    write,
)
from tests.test_faktura_api import create_draft, issue, make_company
from tests.test_faktura_pdf import XREF_ENTRY, content_streams

TODAY = today_in_norway()
THIS_YEAR = TODAY.year
ORGNR_A = "910000004"
ORGNR_B = "910000012"
CUSTOMER_ORGNR_1 = "915933149"
CUSTOMER_ORGNR_2 = "982463718"
MINIMAL_PDF = b"%PDF-1.4\n1 0 obj <<>> endobj\ntrailer <<>>\n%%EOF\n"


@pytest.fixture
def portal_client(
    tmp_path: Path, outbox: RecordingMailer, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    """Isolated FastAPI TestClient with ``dokument_portal.router`` mounted and all
    new tables created on a fresh SQLite database.
    """
    for var in (
        "EEA_DOC_MAIL_SMTP_HOST",
        "EEA_DOC_MAIL_SMTP_PORT",
        "EEA_DOC_MAIL_SMTP_USERNAME",
        "EEA_DOC_MAIL_SMTP_PASSWORD",
        "EEA_DOC_MAIL_SMTP_FROM",
        "EEA_DOC_MAIL_FROM",
        "EEA_DOC_MAIL_SMTP_USE_TLS",
        "EEA_DOC_MAIL_HTTP_URL",
        "EEA_DOC_MAIL_HTTP_API_KEY",
        "EEA_DOC_MAIL_API_KEY",
        "EEA_DOC_MAIL_HTTP_FROM",
    ):
        monkeypatch.delenv(var, raising=False)

    # Ensure portal_models are registered on Base.metadata before create_all.
    _ = portal_models.DocumentShareLink.__table__

    db_path = tmp_path / "portal-test.db"
    sync_engine = sa.create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(sync_engine)
    sync_engine.dispose()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)

    @sa.event.listens_for(engine.sync_engine, "connect")
    def _enable_fks(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app = create_app()
    app.dependency_overrides[get_session] = override_session
    storage = LocalDocumentStorage(tmp_path / "bilag")
    app.dependency_overrides[get_document_storage] = lambda: storage
    working = LocalWorkingStore(tmp_path / "working")
    app.dependency_overrides[get_working_files] = lambda: working
    app.dependency_overrides[get_mailer] = lambda: outbox
    app.dependency_overrides[get_import_sessions] = lambda: session_factory

    with TestClient(app, base_url=TEST_ORIGIN) as test_client:
        yield test_client
    engine.sync_engine.dispose()


def _setup_company(
    client: TestClient,
    *,
    email: str = "portal@example.no",
    orgnr: str = ORGNR_A,
    name: str = "Fjord Leveranse AS",
    verify_email: bool = True,
) -> tuple[int, int]:
    session = register(client, email, full_name="Kari Nordmann")
    if verify_email:
        verify_latest_email(client, email=email)
    org_id = int(session["memberships"][0]["organization_id"])
    company = make_company(
        client,
        org_id,
        orgnr=orgnr,
        name=name,
        first_financial_year=(TODAY - timedelta(days=60)).year,
    )
    return org_id, int(company["id"])


def _create_party(
    client: TestClient,
    company_id: int,
    *,
    name: str,
    party_type: str = "kunde",
    orgnr: str | None = CUSTOMER_ORGNR_1,
    city: str = "Oslo",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "party_type": party_type,
        "name": name,
        "address_line": "Storgata 10",
        "postal_code": "0155",
        "city": city,
    }
    if orgnr is not None:
        payload["orgnr"] = orgnr
    resp = write(client, "POST", f"/api/v1/companies/{company_id}/parties", json=payload)
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _issue_invoice(
    client: TestClient,
    company_id: int,
    *,
    party_id: int | None = None,
    buyer_name: str = "Nordlys Kunde AS",
    days_overdue: int | None = None,
    language: str = "nb",
    lines: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    due = (
        TODAY - timedelta(days=days_overdue)
        if days_overdue is not None
        else TODAY + timedelta(days=14)
    )
    delivery = min(TODAY, due - timedelta(days=14)) if days_overdue is not None else TODAY
    overrides: dict[str, Any] = {
        "delivery_date": delivery.isoformat(),
        "delivery_place": "Oslo Lager",
        "due_date": due.isoformat(),
        "language": language,
        "buyer_reference": "PROSJEKT-42",
        "order_reference": "ORD-900",
    }
    if party_id is not None:
        overrides["party_id"] = party_id
    else:
        overrides["buyer_name"] = buyer_name
        overrides["buyer_is_business"] = False
    if lines is not None:
        overrides["lines"] = lines
    draft = create_draft(client, company_id, **overrides)
    issued = issue(client, company_id, draft["id"])
    assert issued.status_code == 201, issued.text
    body: dict[str, Any] = issued.json()
    return body


def _create_quote(
    client: TestClient,
    company_id: int,
    *,
    buyer_name: str = "Fjord Design AS",
    language: str = "nb",
    valid_until: str | None = None,
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/tilbud",
        json={
            "kind": "tilbud",
            "buyer_name": buyer_name,
            "buyer_orgnr": CUSTOMER_ORGNR_1,
            "buyer_address_line": "Bryggen 5",
            "buyer_postal_code": "5003",
            "buyer_city": "Bergen",
            "issue_date": TODAY.isoformat(),
            "valid_until": valid_until or (TODAY + timedelta(days=14)).isoformat(),
            "delivery_date": (TODAY + timedelta(days=21)).isoformat(),
            "language": language,
            "intro_text": "Takk for hyggelig forespørsel.",
            "terms_text": "14 dagers betalingsfrist etter levering.",
            "lines": [
                {
                    "description": "Rådgivning og oppsett",
                    "quantity": "10",
                    "unit": "time",
                    "unit_price": "1200.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _run_db(client: TestClient, coro_fn: Any) -> Any:
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def runner() -> Any:
        gen = override()
        session = await gen.__anext__()
        result = await coro_fn(session)
        with contextlib.suppress(StopAsyncIteration):
            await gen.__anext__()
        return result

    assert client.portal is not None
    return client.portal.call(runner)


# --- 1. Schema & Identifier Length Guardrails -------------------------------------------


def test_portal_models_respect_pg_63_byte_limit_and_gdpr_user_fks() -> None:
    """Every table, constraint, FK, and index stays <= 63 bytes, and all user FKs SET NULL."""
    models = (
        DocumentShareLink,
        DocumentEmailLog,
        CustomerGroup,
        CustomerGroupMember,
        InvoiceExtraAttachment,
        AutoPurringPlan,
    )
    for model in models:
        table = model.__table__
        assert isinstance(table, sa.Table)
        assert len(table.name) <= 63, table.name
        for constraint in table.constraints:
            if isinstance(constraint.name, str):
                assert len(constraint.name) <= 63, (
                    f"{table.name}: constraint {constraint.name} is {len(constraint.name)} chars"
                )
        for index in table.indexes:
            assert index.name is not None and len(index.name) <= 63, (
                f"{table.name}: index {index.name} exceeds 63 chars"
            )
        for fk in table.foreign_keys:
            if fk.column.table.name == "app_user":
                assert fk.parent.nullable is True, f"{table.name}.{fk.parent.name} must be nullable"
                assert fk.ondelete == "SET NULL", (
                    f"{table.name}.{fk.parent.name} must use ON DELETE SET NULL"
                )


# --- 2. Share Links, Read Receipts, PDF & Revocation ------------------------------------


def test_share_link_lifecycle_read_receipts_and_revocation(portal_client: TestClient) -> None:
    _, cid = _setup_company(portal_client, email="share-inv@example.no")
    draft = create_draft(portal_client, cid)

    # Draft invoices cannot be shared until issued.
    draft_resp = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "faktura", "sales_document_id": draft["id"]},
    )
    assert draft_resp.status_code == 422
    assert draft_resp.json()["code"] == "invalid_portal_request"

    issued = _issue_invoice(portal_client, cid)
    created = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={
            "document_kind": "faktura",
            "sales_document_id": issued["id"],
            "expires_in_days": 30,
        },
    )
    assert created.status_code == 201, created.text
    link_body = created.json()
    raw_token = link_body["token"]
    assert raw_token
    assert f"/vis-dokument/#token={raw_token}" in link_body["portal_url"]
    assert link_body["view_count"] == 0
    assert link_body["first_viewed_at"] is None
    assert link_body["is_active"] is True

    # Verify DB stores only SHA-256 hash, never raw token.
    async def fetch_hash(db: AsyncSession) -> str:
        row = await db.scalar(
            select(DocumentShareLink).where(DocumentShareLink.id == link_body["id"])
        )
        assert row is not None
        return row.token_hash

    stored_hash = _run_db(portal_client, fetch_hash)
    assert stored_hash != raw_token
    assert len(stored_hash) == 64

    # Public customer read records read receipt and exposes KID/bank/payment status safely.
    first_view = portal_client.get(f"/api/v1/vis-dokument/{raw_token}")
    assert first_view.status_code == 200, first_view.text
    view_json = first_view.json()
    assert view_json["document_kind"] == "faktura"
    assert view_json["document_number"] == issued["document_number"]
    assert view_json["payment_status"] == "ubetalt"
    assert view_json["seller_bank_account"] is not None
    assert view_json["payment_reference"] == issued["payment_reference"]
    assert view_json["view_count"] == 1
    assert view_json["first_viewed_at"] is not None
    assert view_json["can_respond"] is False
    # Never leaks internal company_id or user data in public portal response.
    assert "company_id" not in view_json
    assert "created_by_user_id" not in view_json

    # Second open increments view_count while preserving first_viewed_at.
    second_view = portal_client.get(f"/api/v1/vis-dokument/{raw_token}")
    assert second_view.status_code == 200
    assert second_view.json()["view_count"] == 2
    assert second_view.json()["first_viewed_at"] == view_json["first_viewed_at"]

    # Company list reflects read receipts without re-exposing the raw token.
    listed = portal_client.get(f"/api/v1/companies/{cid}/utsendelse/delingslenker")
    assert listed.status_code == 200
    assert listed.json()[0]["view_count"] == 2
    assert "token" not in listed.json()[0]

    # Public PDF download works and carries security headers.
    pdf_resp = portal_client.get(f"/api/v1/vis-dokument/{raw_token}/pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.headers["x-content-type-options"] == "nosniff"
    assert pdf_resp.content.startswith(b"%PDF-1.4\n")

    # Trying to accept/decline an invoice link fails with 409.
    bad_reply = portal_client.post(
        f"/api/v1/vis-dokument/{raw_token}/svar",
        json={"action": "aksepter", "signer_name": "Kunde"},
    )
    assert bad_reply.status_code == 409
    assert bad_reply.json()["code"] == "quote_response_not_allowed"

    # Revoking stops public access immediately.
    revoked = write(
        portal_client,
        "DELETE",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker/{link_body['id']}",
    )
    assert revoked.status_code == 204
    after_revoke = portal_client.get(f"/api/v1/vis-dokument/{raw_token}")
    assert after_revoke.status_code == 400
    assert after_revoke.json()["code"] == "share_link_inactive"

    # Unknown token returns 404.
    unknown = portal_client.get("/api/v1/vis-dokument/nonexistent-token-abc")
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "share_link_not_found"


def test_expired_share_link_is_rejected(portal_client: TestClient) -> None:
    _, cid = _setup_company(portal_client, email="share-exp@example.no")
    issued = _issue_invoice(portal_client, cid)
    created = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "faktura", "sales_document_id": issued["id"], "expires_in_days": 1},
    ).json()

    async def expire_link(db: AsyncSession) -> None:
        row = await db.scalar(
            select(DocumentShareLink).where(DocumentShareLink.id == created["id"])
        )
        assert row is not None
        row.expires_at = utc_now() - timedelta(minutes=5)

    _run_db(portal_client, expire_link)
    resp = portal_client.get(f"/api/v1/vis-dokument/{created['token']}")
    assert resp.status_code == 400
    assert resp.json()["code"] == "share_link_inactive"


# --- 3. Public Quote Acceptance & Decline -----------------------------------------------


def test_public_quote_accept_and_decline_updates_quote_atomically(
    portal_client: TestClient,
) -> None:
    _, cid = _setup_company(portal_client, email="quote-portal@example.no")
    quote_accept = _create_quote(portal_client, cid, buyer_name="Aksept Kunde AS")
    quote_decline = _create_quote(portal_client, cid, buyer_name="Avslag Kunde AS")

    link_ok = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "tilbud", "quote_id": quote_accept["id"]},
    ).json()
    link_no = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "tilbud", "quote_id": quote_decline["id"]},
    ).json()

    # Open quote via public link: can_respond is True, no bank/KID leaked.
    pub_q = portal_client.get(f"/api/v1/vis-dokument/{link_ok['token']}")
    assert pub_q.status_code == 200
    assert pub_q.json()["can_respond"] is True
    assert pub_q.json()["seller_bank_account"] is None

    # Customer accepts online with the quote's current content_fingerprint.
    accepted = portal_client.post(
        f"/api/v1/vis-dokument/{link_ok['token']}/svar",
        json={
            "action": "aksepter",
            "signer_name": "Ola Kjøper",
            "expected_fingerprint": pub_q.json()["content_fingerprint"],
        },
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "akseptert"
    assert accepted.json()["can_respond"] is False
    assert accepted.json()["accepted_by_name"] == "Ola Kjøper"
    assert accepted.json()["accepted_at"] is not None

    # Quote table itself reflects acceptance atomically.
    company_quote = portal_client.get(f"/api/v1/companies/{cid}/tilbud/{quote_accept['id']}").json()
    assert company_quote["status"] == "akseptert"
    assert company_quote["accepted_at"] is not None

    # Re-answering an accepted quote is refused (409).
    second_answer = portal_client.post(
        f"/api/v1/vis-dokument/{link_ok['token']}/svar",
        json={"action": "avsla", "signer_name": "Ola Kjøper"},
    )
    assert second_answer.status_code == 409
    assert second_answer.json()["code"] == "quote_response_not_allowed"

    # Second quote: customer declines with reason using bokmål "avslå".
    declined = portal_client.post(
        f"/api/v1/vis-dokument/{link_no['token']}/svar",
        json={
            "action": "avslå",
            "signer_name": "Ingrid Innkjøper",
            "comment": "Valgte en annen leveranseplan",
        },
    )
    assert declined.status_code == 200, declined.text
    assert declined.json()["status"] == "avslatt"
    assert declined.json()["declined_reason"] == "Valgte en annen leveranseplan"
    company_q2 = portal_client.get(f"/api/v1/companies/{cid}/tilbud/{quote_decline['id']}").json()
    assert company_q2["status"] == "avslatt"

    # Quote PDF downloads via token cleanly.
    q_pdf = portal_client.get(f"/api/v1/vis-dokument/{link_ok['token']}/pdf")
    assert q_pdf.status_code == 200
    assert q_pdf.content.startswith(b"%PDF-1.4\n")


# --- 4. Pakkseddel / Følgeseddel PDF ----------------------------------------------------


def test_pakkseddel_pdf_for_invoice_and_quote_with_and_without_prices(
    portal_client: TestClient,
) -> None:
    _, cid = _setup_company(portal_client, email="pakkseddel@example.no")
    inv = _issue_invoice(
        portal_client,
        cid,
        buyer_name="Lager Mottaker AS",
        lines=[
            {
                "description": "Industripalle eik",
                "quantity": "12",
                "unit_price": "450.00",
                "tax_code": "3",
                "unit_code": "EA",
            }
        ],
    )

    # Default pakkseddel omits prices and prints signature line + control box.
    resp_no_price = portal_client.get(
        f"/api/v1/companies/{cid}/utsendelse/faktura/{inv['id']}/pakkseddel.pdf"
    )
    assert resp_no_price.status_code == 200
    assert resp_no_price.headers["content-type"] == "application/pdf"
    pdf_bytes = resp_no_price.content
    assert pdf_bytes.startswith(b"%PDF-1.4\n")
    assert XREF_ENTRY.search(pdf_bytes) is not None
    text = content_streams(pdf_bytes).decode("cp1252")
    assert "PAKKSEDDEL" in text
    assert "Industripalle eik" in text
    assert "Signatur mottaker" in text
    assert "450,00" not in text

    # With vis_priser=true, prices are included.
    resp_with_price = portal_client.get(
        f"/api/v1/companies/{cid}/utsendelse/faktura/{inv['id']}/pakkseddel.pdf",
        params={"vis_priser": "true"},
    )
    assert resp_with_price.status_code == 200
    priced_text = content_streams(resp_with_price.content).decode("cp1252")
    assert "450,00" in priced_text
    assert "5 400,00" in priced_text

    # English quote pakkseddel renders "PACKING SLIP".
    quote_en = _create_quote(portal_client, cid, buyer_name="Nordic Exports Ltd", language="en")
    resp_q = portal_client.get(
        f"/api/v1/companies/{cid}/utsendelse/tilbud/{quote_en['id']}/pakkseddel.pdf"
    )
    assert resp_q.status_code == 200
    q_text = content_streams(resp_q.content).decode("cp1252")
    assert "PACKING SLIP" in q_text
    assert "Receiver signature:" in q_text


# --- 5. Invoice Extra Attachments -------------------------------------------------------


def test_invoice_extra_attachments_upload_portal_download_and_delete(
    portal_client: TestClient,
) -> None:
    _, cid = _setup_company(portal_client, email="vedlegg@example.no")
    inv = _issue_invoice(portal_client, cid)

    # Invalid file bytes rejected with 422.
    bad = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{inv['id']}/vedlegg",
        files={"file": ("script.exe", b"MZ\x90\x00notapdf", "application/octet-stream")},
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "invalid_invoice_attachment"

    # Valid PDF upload succeeds.
    uploaded = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{inv['id']}/vedlegg",
        files={"file": ("timeliste-mars.pdf", MINIMAL_PDF, "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    att = uploaded.json()
    assert att["filename"] == "timeliste-mars.pdf"
    assert att["content_type"] == "application/pdf"
    assert att["size_bytes"] == len(MINIMAL_PDF)

    # Company download returns exact bytes.
    dl = portal_client.get(
        f"/api/v1/companies/{cid}/utsendelse/faktura/{inv['id']}/vedlegg/{att['id']}"
    )
    assert dl.status_code == 200
    assert dl.content == MINIMAL_PDF

    # Public portal exposes and downloads the extra attachment too.
    share = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "faktura", "sales_document_id": inv["id"]},
    ).json()
    pub = portal_client.get(f"/api/v1/vis-dokument/{share['token']}").json()
    assert len(pub["extra_attachments"]) == 1
    assert pub["extra_attachments"][0]["filename"] == "timeliste-mars.pdf"

    pub_dl = portal_client.get(f"/api/v1/vis-dokument/{share['token']}/vedlegg/{att['id']}")
    assert pub_dl.status_code == 200
    assert pub_dl.content == MINIMAL_PDF

    # Delete removes the extra attachment cleanly.
    deleted = write(
        portal_client,
        "DELETE",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{inv['id']}/vedlegg/{att['id']}",
    )
    assert deleted.status_code == 204
    listed = portal_client.get(
        f"/api/v1/companies/{cid}/utsendelse/faktura/{inv['id']}/vedlegg"
    ).json()
    assert listed == []


# --- 6. Customer Groups & Mass Draft Invoicing ------------------------------------------


def test_customer_groups_and_atomic_mass_draft_invoicing(portal_client: TestClient) -> None:
    _, cid = _setup_company(portal_client, email="mass-inv@example.no")
    c1 = _create_party(portal_client, cid, name="Medlem Alfa AS", orgnr=CUSTOMER_ORGNR_1)
    c2 = _create_party(portal_client, cid, name="Medlem Beta AS", orgnr=CUSTOMER_ORGNR_2)
    sup = _create_party(
        portal_client, cid, name="Leverandør Gamma AS", party_type="leverandor", orgnr=None
    )

    created = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper",
        json={
            "name": "Årsmedlemmer",
            "description": "Fast årlig kontingent",
            "default_payment_terms_days": 21,
        },
    )
    assert created.status_code == 201, created.text
    group_id = created.json()["id"]

    # Duplicate name refused with 409.
    dup = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper",
        json={"name": "årsmedlemmer"},
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "duplicate_customer_group"

    # Empty group cannot be mass-invoiced.
    empty_mass = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper/{group_id}/massefakturer",
        json={
            "lines": [
                {
                    "description": "Medlemskontingent 2026",
                    "quantity": "1",
                    "unit_price": "2000.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert empty_mass.status_code == 422

    # Adding a supplier is refused (422).
    bad_member = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper/{group_id}/medlemmer",
        json={"party_ids": [sup["id"]]},
    )
    assert bad_member.status_code == 422

    # Add both customers.
    added = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper/{group_id}/medlemmer",
        json={"party_ids": [c1["id"], c2["id"]]},
    )
    assert added.status_code == 200
    assert added.json()["member_count"] == 2

    # Mass invoice creates 2 draft invoices, never auto-issues, posts 0 ledger vouchers.
    mass_resp = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper/{group_id}/massefakturer",
        json={
            "order_reference": "KONTINGENT-2026",
            "lines": [
                {
                    "description": "Årlig vedlikeholdsavtale",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert mass_resp.status_code == 201, mass_resp.text
    body = mass_resp.json()
    assert body["draft_count"] == 2
    assert Decimal(body["total_gross"]) == Decimal("2500.00")
    expected_due = (TODAY + timedelta(days=21)).isoformat()
    for draft in body["drafts"]:
        assert draft["status"] == "utkast"
        assert draft["due_date"] == expected_due
        assert Decimal(draft["gross_total"]) == Decimal("1250.00")

    # Verify zero ledger vouchers were posted.
    async def count_vouchers(db: AsyncSession) -> int:
        rows = list(
            await db.scalars(
                select(Transaction)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(Journal.company_id == cid)
            )
        )
        return len(rows)

    assert _run_db(portal_client, count_vouchers) == 0

    # Remove one member and delete group.
    rm = write(
        portal_client,
        "DELETE",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper/{group_id}/medlemmer/{c2['id']}",
    )
    assert rm.status_code == 204
    got = portal_client.get(f"/api/v1/companies/{cid}/utsendelse/kundegrupper/{group_id}").json()
    assert got["member_count"] == 1


# --- 7. Auto-Purring Plans & Inkasso Export Bundle --------------------------------------


def test_auto_purring_plan_respects_14_day_law_and_inkasso_export(
    portal_client: TestClient,
) -> None:
    _, cid = _setup_company(portal_client, email="autopurring@example.no")

    # Default plan before any save.
    default_plan = portal_client.get(f"/api/v1/companies/{cid}/utsendelse/purreplan").json()
    assert default_plan["enabled"] is False
    assert default_plan["reminder_days_after_due"] == 7
    assert default_plan["purring_days_after_due"] == 15
    assert default_plan["inkassovarsel_days_after_due"] == 30

    # Violating 14-day statutory threshold for purring is rejected (422).
    too_early = write(
        portal_client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={
            "enabled": True,
            "reminder_days_after_due": 5,
            "purring_days_after_due": 10,
            "inkassovarsel_days_after_due": 25,
            "include_default_interest": True,
            "auto_email_via_eea": False,
        },
    )
    assert too_early.status_code == 422

    # Violating 14-day spacing between purring and inkassovarsel is rejected (422).
    too_close = write(
        portal_client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={
            "enabled": True,
            "reminder_days_after_due": 7,
            "purring_days_after_due": 15,
            "inkassovarsel_days_after_due": 22,
            "include_default_interest": True,
            "auto_email_via_eea": False,
        },
    )
    assert too_close.status_code == 422

    # Valid statutory plan saves cleanly.
    saved = write(
        portal_client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={
            "enabled": True,
            "reminder_days_after_due": 7,
            "purring_days_after_due": 15,
            "inkassovarsel_days_after_due": 30,
            "include_default_interest": True,
            "auto_email_via_eea": False,
        },
    )
    assert saved.status_code == 200
    assert saved.json()["enabled"] is True

    # Issue 3 overdue invoices across all three escalation stages.
    inv_8d = _issue_invoice(portal_client, cid, buyer_name="Kunde 8 dager", days_overdue=8)
    inv_18d = _issue_invoice(portal_client, cid, buyer_name="Kunde 18 dager", days_overdue=18)
    inv_35d = _issue_invoice(portal_client, cid, buyer_name="=CMD|Kunde 35 dager", days_overdue=35)

    # Progressive escalation: an older overdue invoice with zero prior reminders
    # must start at purring rather than jumping straight to inkassovarsel.
    initial_preview = portal_client.get(f"/api/v1/companies/{cid}/utsendelse/purreplan/forfalte")
    assert initial_preview.status_code == 200, initial_preview.text
    initial_by_id = {item["document_id"]: item for item in initial_preview.json()["items"]}
    assert initial_by_id[inv_35d["id"]]["recommended_kind"] == "purring"

    # Once inv_35d has a prior notice (sent 20 days ago), inkassovarsel becomes due.
    prior_notice = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_35d['id']}/purringer",
        json={
            "kind": "betalingspaminnelse",
            "sent_date": (TODAY - timedelta(days=20)).isoformat(),
        },
    )
    assert prior_notice.status_code == 201, prior_notice.text

    preview = portal_client.get(f"/api/v1/companies/{cid}/utsendelse/purreplan/forfalte")
    assert preview.status_code == 200, preview.text
    items_by_id = {item["document_id"]: item for item in preview.json()["items"]}
    assert items_by_id[inv_8d["id"]]["recommended_kind"] == "betalingspaminnelse"
    assert Decimal(items_by_id[inv_8d["id"]]["fee_amount"]) == Decimal("0.00")
    assert items_by_id[inv_18d["id"]]["recommended_kind"] == "purring"
    assert Decimal(items_by_id[inv_18d["id"]]["fee_amount"]) > Decimal("0.00")
    assert Decimal(items_by_id[inv_18d["id"]]["interest_amount"]) > Decimal("0.00")
    assert items_by_id[inv_35d["id"]]["recommended_kind"] == "inkassovarsel"
    assert Decimal(items_by_id[inv_35d["id"]]["fee_amount"]) > Decimal("0.00")

    # Execute the auto-purring run.
    run_resp = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
        json={},
    )
    assert run_resp.status_code == 201, run_resp.text
    run_body = run_resp.json()
    assert run_body["created_count"] == 3
    created_by_doc = {row["document_id"]: row for row in run_body["created"]}
    # Informal reminder has no voucher; formal purring & inkassovarsel post vouchers!
    assert created_by_doc[inv_8d["id"]]["voucher_no"] is None
    assert created_by_doc[inv_18d["id"]]["voucher_no"] is not None
    assert created_by_doc[inv_35d["id"]]["voucher_no"] is not None

    # Running again immediately creates 0 duplicates.
    run_again = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
        json={},
    )
    assert run_again.status_code == 201
    assert run_again.json()["created_count"] == 0

    # Inkasso hand-off export includes principal, fees, interest, history & formula-safe CSV.
    inkasso = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/inkasso/eksport",
        json={"document_ids": [inv_18d["id"], inv_35d["id"]]},
    )
    assert inkasso.status_code == 200, inkasso.text
    bundle = inkasso.json()
    assert bundle["case_count"] == 2
    assert Decimal(bundle["total_fees"]) > Decimal("0.00")
    assert Decimal(bundle["total_claim"]) > Decimal(bundle["total_principal"])
    cases_by_id = {c["document_id"]: c for c in bundle["cases"]}
    # inv_18d has purring only -> missing inkassovarsel warning!
    assert cases_by_id[inv_18d["id"]]["has_inkassovarsel"] is False
    assert cases_by_id[inv_18d["id"]]["ready_for_inkasso"] is False
    # inv_35d has inkassovarsel sent today -> deadline 14 days ahead, not yet passed!
    assert cases_by_id[inv_35d["id"]]["has_inkassovarsel"] is True
    assert cases_by_id[inv_35d["id"]]["ready_for_inkasso"] is False
    assert len(cases_by_id[inv_35d["id"]]["reminders"]) == 2
    # CSV uses UTF-8 BOM, semicolon delimiter, and neutralizes leading '=' formula!
    csv_text = bundle["csv_content"]
    assert csv_text.startswith("\ufeffFakturanr;Kundenavn;")
    assert "'=CMD|Kunde 35 dager" in csv_text


# --- 8. EEA Outbound Document Email (#69) -----------------------------------------------


def test_eea_doc_mail_never_falls_back_to_cloudflare_and_returns_503(
    portal_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even when Cloudflare account mail env vars ARE set, EEA doc mail fails closed (503)."""
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "cf-account-123")
    monkeypatch.setenv("CLOUDFLARE_EMAIL_TOKEN", "cf-secret-token")
    monkeypatch.setenv("MAIL_FROM", "noreply@myntos.no")

    _, cid = _setup_company(portal_client, email="eea-off@example.no")
    inv = _issue_invoice(portal_client, cid)

    status_resp = portal_client.get(f"/api/v1/companies/{cid}/utsendelse/epost/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["configured"] is False
    assert status_resp.json()["provider"] == "none"
    assert status_resp.json()["uses_cloudflare"] is False
    assert "EEA_DOC_MAIL" not in status_resp.json()["guidance"]
    assert ".env" not in status_resp.json()["guidance"]

    send_resp = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": inv["id"],
            "recipient_email": "kunde@example.no",
        },
    )
    assert send_resp.status_code == 503, send_resp.text
    assert send_resp.json()["code"] == "document_mail_not_configured"
    detail = send_resp.json()["detail"]
    assert "midlertidig utilgjengelig" in detail
    assert "EEA_DOC_MAIL" not in detail
    assert ".env" not in detail
    assert "installasjonen" not in detail


def test_eea_doc_mail_smtp_success_and_failure_audit_log(
    portal_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-relay.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USERNAME", "faktura-user")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PASSWORD", "hemmelig")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USE_TLS", "true")

    captured: list[EmailMessage] = []

    def fake_smtp(message: EmailMessage, _settings: doc_mail.EeaDocMailSettings) -> None:
        captured.append(message)

    monkeypatch.setattr(doc_mail, "_deliver_smtp", fake_smtp)

    _, cid = _setup_company(portal_client, email="eea-smtp@example.no")
    inv = _issue_invoice(portal_client, cid)
    # Attach an extra PDF so we confirm both invoice PDF + extra attachment travel in the MIME mail.
    att_resp = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{inv['id']}/vedlegg",
        files={"file": ("spesifikasjon.pdf", MINIMAL_PDF, "application/pdf")},
    )
    assert att_resp.status_code == 201

    st = portal_client.get(f"/api/v1/companies/{cid}/utsendelse/epost/status").json()
    assert st["configured"] is True
    assert st["provider"] == "smtp"

    sent = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": inv["id"],
            "recipient_email": "regnskap@kunde.no",
            "message": "Vedlagt finner du faktura og spesifikasjon.",
        },
    )
    assert sent.status_code == 201, sent.text
    sent_body = sent.json()
    assert sent_body["log"]["status"] == "sendt"
    assert sent_body["log"]["recipient_email"] == "regnskap@kunde.no"
    assert "/vis-dokument/#token=" in (sent_body["portal_url"] or "")
    assert len(captured) == 1
    msg = captured[0]
    assert msg["To"] == "regnskap@kunde.no"
    filenames = [part.get_filename() for part in msg.iter_attachments()]
    assert len(filenames) == 2
    assert "spesifikasjon.pdf" in filenames

    # Now simulate an SMTP transport failure and confirm audit log records status="feilet".
    def failing_smtp(_message: EmailMessage, _settings: doc_mail.EeaDocMailSettings) -> None:
        raise OSError("connection refused by EEA relay")

    monkeypatch.setattr(doc_mail, "_deliver_smtp", failing_smtp)
    failed = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": inv["id"],
            "recipient_email": "feil@kunde.no",
        },
    )
    assert failed.status_code == 201
    assert failed.json()["log"]["status"] == "feilet"
    assert "connection refused" in (failed.json()["log"]["error_message"] or "")

    # Audit log returns both rows newest first.
    logs = portal_client.get(f"/api/v1/companies/{cid}/utsendelse/epost/logg").json()
    assert len(logs) == 2
    assert logs[0]["status"] == "feilet"
    assert logs[1]["status"] == "sendt"


def test_eea_doc_mail_http_relay_transport(
    portal_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EEA_DOC_MAIL_HTTP_URL", "https://mail-relay.eea.example/v1/send")
    monkeypatch.setenv("EEA_DOC_MAIL_HTTP_API_KEY", "eea-relay-key-999")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "dokument@myntos-eea.no")

    requests_seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        return httpx.Response(202, json={"queued": True})

    monkeypatch.setattr(
        doc_mail,
        "_http_client",
        lambda _timeout: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    _, cid = _setup_company(portal_client, email="eea-http@example.no")
    quote = _create_quote(portal_client, cid)

    st = portal_client.get(f"/api/v1/companies/{cid}/utsendelse/epost/status").json()
    assert st["configured"] is True
    assert st["provider"] == "http"

    resp = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "tilbud",
            "document_ref_id": quote["id"],
            "recipient_email": "innkjop@fjord.no",
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["log"]["status"] == "sendt"
    assert len(requests_seen) == 1
    assert requests_seen[0].headers["authorization"] == "Bearer eea-relay-key-999"

    # Emailing a draft quote automatically marks it "sendt".
    updated_quote = portal_client.get(f"/api/v1/companies/{cid}/tilbud/{quote['id']}").json()
    assert updated_quote["status"] == "sendt"


# --- 9. Cross-Company 404 Isolation & Agent Key Scope Guardrails ------------------------


def test_cross_company_isolation_returns_404_everywhere(portal_client: TestClient) -> None:
    org_id, cid_a = _setup_company(
        portal_client, email="iso-portal@example.no", orgnr=ORGNR_A, name="Selskap A AS"
    )
    cid_b = int(make_company(portal_client, org_id, orgnr=ORGNR_B, name="Selskap B AS")["id"])

    party_a = _create_party(portal_client, cid_a, name="Kunde A AS", orgnr=CUSTOMER_ORGNR_1)
    inv_a = _issue_invoice(portal_client, cid_a, party_id=party_a["id"], days_overdue=20)
    quote_a = _create_quote(portal_client, cid_a)
    link_a = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid_a}/utsendelse/delingslenker",
        json={"document_kind": "faktura", "sales_document_id": inv_a["id"]},
    ).json()
    att_a = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid_a}/utsendelse/faktura/{inv_a['id']}/vedlegg",
        files={"file": ("a.pdf", MINIMAL_PDF, "application/pdf")},
    ).json()
    grp_a = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid_a}/utsendelse/kundegrupper",
        json={"name": "Gruppe A"},
    ).json()

    # Every Company B call naming Company A's ids must return 404 (never 403 or 200).
    checks = [
        write(
            portal_client,
            "POST",
            f"/api/v1/companies/{cid_b}/utsendelse/delingslenker",
            json={"document_kind": "faktura", "sales_document_id": inv_a["id"]},
        ),
        write(
            portal_client,
            "DELETE",
            f"/api/v1/companies/{cid_b}/utsendelse/delingslenker/{link_a['id']}",
        ),
        portal_client.get(
            f"/api/v1/companies/{cid_b}/utsendelse/faktura/{inv_a['id']}/pakkseddel.pdf"
        ),
        portal_client.get(
            f"/api/v1/companies/{cid_b}/utsendelse/tilbud/{quote_a['id']}/pakkseddel.pdf"
        ),
        portal_client.get(
            f"/api/v1/companies/{cid_b}/utsendelse/faktura/{inv_a['id']}/vedlegg/{att_a['id']}"
        ),
        portal_client.get(f"/api/v1/companies/{cid_b}/utsendelse/kundegrupper/{grp_a['id']}"),
        write(
            portal_client,
            "POST",
            f"/api/v1/companies/{cid_b}/utsendelse/kundegrupper/{grp_a['id']}/medlemmer",
            json={"party_ids": [party_a["id"]]},
        ),
        write(
            portal_client,
            "POST",
            f"/api/v1/companies/{cid_b}/utsendelse/inkasso/eksport",
            json={"document_ids": [inv_a["id"]]},
        ),
    ]
    for resp in checks:
        assert resp.status_code == 404, (
            f"Expected 404 for cross-company access, got {resp.status_code}: {resp.text[:200]}"
        )


def test_agent_key_send_email_holds_for_approval_and_openapi_is_clean(
    portal_client: TestClient,
) -> None:
    _, cid = _setup_company(portal_client, email="agent-send@example.no")
    inv = _issue_invoice(portal_client, cid)
    hdr = agent_header(portal_client, cid, scopes=("read", "write", "post"))

    # Even a key with all scopes must wait for human approval on key_send email route.
    held = portal_client.post(
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        headers={**hdr, "Myntos-Note": "Send%20faktura%20til%20kunde"},
        json={
            "document_kind": "faktura",
            "document_ref_id": inv["id"],
            "recipient_email": "kunde@example.no",
        },
    )
    assert held.status_code == 202, held.text
    assert held.json()["code"] == "approval_pending"

    # Verify OpenAPI route metadata for every route in dokument_portal.router.
    op_id_re = re.compile(r"^[a-z0-9_]+$")
    seen_ids: set[str] = set()
    routes = [
        context.original_route
        for context in iter_route_contexts(dokument_portal.router.routes)
        if isinstance(context.original_route, APIRoute)
    ]
    assert len(routes) == 29
    for route in routes:
        extra = route.openapi_extra or {}
        path = route.path
        op_id = generate_operation_id(route)
        assert op_id not in seen_ids, f"duplicate operationId {op_id}"
        assert op_id_re.match(op_id) and len(op_id) <= 65, op_id
        seen_ids.add(op_id)
        doc = (route.description or "").strip()
        assert len(doc) >= 80, f"under-documented route {path}: {len(doc)} chars"
        if path.startswith("/vis-dokument/"):
            assert KEY_SCOPE_EXTENSION not in extra
        else:
            assert extra.get(KEY_SCOPE_EXTENSION) in {"read", "write", "post"}
            if path.endswith("/epost/send"):
                assert extra.get(KEY_SEND_EXTENSION) is True


def test_english_invoice_portal_view_email_localization_and_pdf_attachments(
    portal_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Findings 5 & 8: English portal subtitle, email labels, IBAN/BIC, and PDF attachments."""
    from myntos.domain.ledger.models import CompanyBankAccount

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-relay.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USERNAME", "faktura-user")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PASSWORD", "hemmelig")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USE_TLS", "true")

    captured: list[EmailMessage] = []
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda msg, _s: captured.append(msg))

    _, cid = _setup_company(portal_client, email="en-portal@example.no")

    # Add IBAN/BIC to the company's main bank account so English/EUR email prints them.
    async def set_iban_bic(db: AsyncSession) -> None:
        acct = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid)
        )
        assert acct is not None
        acct.iban = "NO9386011117947"
        acct.bic = "DNBANOKKXXX"

    _run_db(portal_client, set_iban_bic)

    # Create draft in English + EUR with manual rate, attach a supporting PDF before issuing.
    draft = create_draft(
        portal_client,
        cid,
        buyer_name="Acme UK Ltd",
        buyer_is_business=False,
        language="en",
        currency_code="EUR",
        exchange_rate="11.500000",
        exchange_rate_date=TODAY.isoformat(),
        delivery_date=TODAY.isoformat(),
        delivery_place="London",
        due_date=(TODAY + timedelta(days=14)).isoformat(),
    )
    up = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{draft['id']}/vedlegg",
        files={"file": ("timesheet.pdf", MINIMAL_PDF, "application/pdf")},
    )
    assert up.status_code == 201, up.text
    issued_res = issue(portal_client, cid, draft["id"])
    assert issued_res.status_code == 201, issued_res.text
    inv = issued_res.json()

    # Direct invoice PDF download includes "Attachments: timesheet.pdf".
    dl_pdf = portal_client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}/pdf")
    assert dl_pdf.status_code == 200
    assert b"Attachments: timesheet.pdf" in dl_pdf.content

    # Share link public portal view returns English subtitle "Invoice" and PDF with Attachments.
    link = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "faktura", "sales_document_id": inv["id"]},
    ).json()
    pub = portal_client.get(f"/api/v1/vis-dokument/{link['token']}")
    assert pub.status_code == 200, pub.text
    assert pub.json()["document_subtitle"] == "Invoice"
    assert pub.json()["language"] == "en"
    pub_pdf = portal_client.get(f"/api/v1/vis-dokument/{link['token']}/pdf")
    assert pub_pdf.status_code == 200
    assert b"Attachments: timesheet.pdf" in pub_pdf.content

    # Outbound email uses English labels, lang='en', IBAN/BIC, and English sign-off.
    sent = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": inv["id"],
            "recipient_email": "ap@acme.example.co.uk",
        },
    )
    assert sent.status_code == 201, sent.text
    assert len(captured) == 1
    msg = captured[0]
    assert msg["Subject"].startswith(f"Invoice {inv['document_number']} from ")
    plain = msg.get_body(preferencelist=("plain",))
    html_part = msg.get_body(preferencelist=("html",))
    assert plain is not None and html_part is not None
    plain_text = plain.get_content()
    html_text = html_part.get_content()
    assert "Amount: EUR" in plain_text
    assert "Due date:" in plain_text
    assert "IBAN: NO93 8601 1117 947" in plain_text
    assert "BIC/SWIFT: DNBANOKKXXX" in plain_text
    assert "View and download the document here:" in plain_text
    assert "Best regards," in plain_text
    assert "Med vennlig hilsen" not in plain_text
    assert '<html lang="en">' in html_text
    assert "Open document" in html_text

    # Attached invoice PDF inside the email also lists Attachments: timesheet.pdf.
    att_parts = list(msg.iter_attachments())
    invoice_pdf_part = next(p for p in att_parts if p.get_filename() != "timesheet.pdf")
    assert b"Attachments: timesheet.pdf" in invoice_pdf_part.get_content()

    # English credit note uses subtitle "Credit note" in public portal.
    cn = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={"note": "Full refund"},
    )
    assert cn.status_code == 201, cn.text
    cn_link = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "faktura", "sales_document_id": cn.json()["id"]},
    ).json()
    cn_pub = portal_client.get(f"/api/v1/vis-dokument/{cn_link['token']}")
    assert cn_pub.status_code == 200
    assert cn_pub.json()["document_subtitle"] == "Credit note"
