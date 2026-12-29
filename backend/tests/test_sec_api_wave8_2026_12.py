"""Wave 8 security and contract regression tests for FastAPI v1 routes (December 2026)."""

from __future__ import annotations

import asyncio
import inspect
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import approvals as approvals_api
from myntos.api.v1 import approvals_render
from myntos.api.v1.open_banking_ztl.schemas import CancelPsd2InstructionRequest
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import oslo_today, utc_now
from myntos.core.config import get_settings
from myntos.domain.bank.payment_models import BankPaymentInstruction
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
)
from myntos.domain.identity.models import AgentApprovalFile
from tests.conftest import agent_header, register, write
from tests.test_cashflow_api import create_company

ORG_A = "910000012"
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _setup_company(client: TestClient, *, email: str) -> int:
    session = register(client, email=email, full_name="Wave8 Sikkerhet")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORG_A, name="Wave8 Sikkerhet AS")
    return int(company["id"])


def test_add_attachment_locks_approval_and_rejects_decided_or_oversized_races(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Item 20: add_attachment locks AgentApproval FOR UPDATE after streaming upload bytes."""
    lock_src = inspect.getsource(approvals_render.lock_approval_for_update)
    assert ".with_for_update()" in lock_src
    assert "populate_existing=True" in lock_src

    cid = _setup_company(client, email="wave8-attach-race@example.no")
    ask_headers = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))

    def _hold_cashflow() -> int:
        held = client.post(
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": "salg_hoy_sats",
                "occurred_on": oslo_today().isoformat(),
                "gross_amount": "500.00",
                "description": "Wave8 vedleggs-race",
            },
            headers=ask_headers,
        )
        assert held.status_code == 202, held.text
        return int(held.json()["approval_id"])

    engine = sa.create_engine(database_url.replace("sqlite+aiosqlite", "sqlite"))
    orig_read = approvals_render.read_and_validate_attachment

    try:
        # 1. Approval transitions to DECLINED while upload bytes are being streamed.
        decided_id = _hold_cashflow()

        async def _read_then_decline(*args: Any, **kwargs: Any) -> tuple[bytes, str]:
            result = await orig_read(*args, **kwargs)
            with engine.begin() as conn:
                conn.execute(
                    sa.text("UPDATE agent_approval SET status = 'declined' WHERE id = :id"),
                    {"id": decided_id},
                )
            return result

        monkeypatch.setattr(approvals_api, "_read_and_validate_attachment", _read_then_decline)
        res_decided = client.post(
            f"/api/v1/companies/{cid}/godkjenninger/{decided_id}/vedlegg",
            files={"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")},
            headers=ask_headers,
        )
        assert res_decided.status_code == 409, res_decided.text
        assert res_decided.json()["code"] == "approval_not_pending"

        async def _file_count(approval_id: int) -> int:
            async with _sessions(client)() as db:
                rows = list(
                    await db.scalars(
                        select(AgentApprovalFile).where(
                            AgentApprovalFile.approval_id == approval_id
                        )
                    )
                )
                return len(rows)

        assert asyncio.run(_file_count(decided_id)) == 0

        # 2. Concurrent upload consumes remaining agent_approval_max_bytes during stream.
        quota_id = _hold_cashflow()
        max_bytes = get_settings().agent_approval_max_bytes

        async def _read_then_fill_quota(*args: Any, **kwargs: Any) -> tuple[bytes, str]:
            result = await orig_read(*args, **kwargs)
            with engine.begin() as conn:
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_approval_file "
                        "(approval_id, field, attach, filename, content_type, size, content, "
                        "created_at) "
                        "VALUES (:aid, 'file', 1, 'other.pdf', 'application/pdf', :sz, :data, :ts)"
                    ),
                    {"aid": quota_id, "sz": max_bytes, "data": b"x", "ts": utc_now().isoformat()},
                )
            return result

        monkeypatch.setattr(approvals_api, "_read_and_validate_attachment", _read_then_fill_quota)
        res_quota = client.post(
            f"/api/v1/companies/{cid}/godkjenninger/{quota_id}/vedlegg",
            files={"file": ("extra.pdf", PDF_BYTES, "application/pdf")},
            headers=ask_headers,
        )
        assert res_quota.status_code == 413, res_quota.text
        assert res_quota.json()["code"] == "approval_too_large"
        # Only the competing file exists; the rejected upload was NOT appended.
        assert asyncio.run(_file_count(quota_id)) == 1
    finally:
        engine.dispose()


def test_email_log_api_hides_negative_staged_document_ref_id(client: TestClient) -> None:
    """Item 14: GET /utsendelse/epost/logg never leaks negative internal document_ref_id."""
    cid = _setup_company(client, email="wave8-epostlogg@example.no")

    async def _seed_logs() -> None:
        now = utc_now()
        async with _sessions(client)() as db:
            db.add_all(
                [
                    DocumentEmailLog(
                        company_id=cid,
                        document_kind=DocumentEmailKind.PURRING,
                        document_ref_id=-42,
                        recipient_email="kunde@example.no",
                        subject="Purring på faktura 1001",
                        status=DocumentEmailStatus.SENDT,
                        sent_at=now,
                    ),
                    DocumentEmailLog(
                        company_id=cid,
                        document_kind=DocumentEmailKind.FAKTURA,
                        document_ref_id=7,
                        recipient_email="kunde@example.no",
                        subject="Faktura 1001",
                        status=DocumentEmailStatus.SENDT,
                        sent_at=now,
                    ),
                ]
            )
            await db.commit()

    asyncio.run(_seed_logs())

    res = client.get(f"/api/v1/companies/{cid}/utsendelse/epost/logg")
    assert res.status_code == 200, res.text
    rows = res.json()
    by_kind = {row["document_kind"]: row for row in rows}

    assert by_kind["purring"]["document_ref_id"] is None
    assert by_kind["purring"]["staged_sales_document_id"] == 42
    assert by_kind["faktura"]["document_ref_id"] == 7
    assert by_kind["faktura"]["staged_sales_document_id"] is None


def test_cancel_psd2_route_forwards_confirm_dismiss_unconfirmed(
    client: TestClient,
) -> None:
    """Item 2: POST .../betalinger/{id}/avbryt forwards confirm_dismiss_unconfirmed end-to-end."""
    default_req = CancelPsd2InstructionRequest(callback_url="https://app.example/cb")
    assert default_req.confirm_dismiss_unconfirmed is False

    cid = _setup_company(client, email="wave8-ztl-dismiss@example.no")
    now = utc_now()

    async def _seed_unknown_instruction() -> int:
        async with _sessions(client)() as db:
            row = BankPaymentInstruction(
                company_id=cid,
                provider="ztl",
                kind="domestic",
                external_payment_id=None,
                end_to_end_id="E2E-WAVE8-UNKNOWN",
                source_account="12345678903",
                source_currency="NOK",
                creditor_name="Leverandor AS",
                creditor_account="98765432100",
                creditor_country="NO",
                amount=Decimal("100.00"),
                currency="NOK",
                due_date=date(2026, 6, 1),
                status="Unknown",
                created_at=now,
                updated_at=now,
            )
            db.add(row)
            await db.commit()
            return int(row.id)

    instr_id = asyncio.run(_seed_unknown_instruction())

    # Without confirm_dismiss_unconfirmed=True -> 409 open_banking_conflict.
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr_id}/avbryt",
        json={"callback_url": "https://app.example/cb"},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "open_banking_conflict"

    # With confirm_dismiss_unconfirmed=True -> 200 DismissedLocally & Cancelled.
    dismissed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr_id}/avbryt",
        json={
            "callback_url": "https://app.example/cb",
            "confirm_dismiss_unconfirmed": True,
        },
    )
    assert dismissed.status_code == 200, dismissed.text
    body = dismissed.json()
    assert body["cancellation_request_status"] == "DismissedLocally"
    assert body["instruction"]["status"] == "Cancelled"
    assert body["instruction"]["status_reason"] == "OperatorDismissedUnconfirmed"
