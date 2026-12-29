"""Wave 12 regression tests for api/v1 cancellation-safety, lock-free I/O, and R2 atomicity."""

from __future__ import annotations

import asyncio
import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aarsregnskap.errors import AarsregnskapNotSubmittableError
from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingStatus
from myntos.aksjonaer import service as aksjonaer_service
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus
from myntos.api.deps import Caller, CompanyContext, get_document_storage
from myntos.api.v1 import (
    _altinn_inflight,
    approvals,
    approvals_render,
    companies_register,
    peppol,
    peppol_helpers,
    systembruker,
)
from myntos.api.v1.aarsregnskap import archive_helpers as aarsregnskap_archive_helpers
from myntos.api.v1.aarsregnskap import prepare_submit as aarsregnskap_prepare_submit
from myntos.api.v1.aarsregnskap import signing_archive as aarsregnskap_signing_archive
from myntos.api.v1.aksjonaer import prefill_docs as aksjonaer_prefill_docs
from myntos.api.v1.bank import pdf_statements
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import approvals as auth_approvals
from myntos.core.clock import utc_now
from myntos.db.session import release_db_before_io
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalFile,
    AgentApprovalKind,
    AgentApprovalStatus,
    AgentKey,
    CompanyMembership,
    User,
)
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.models import (
    PeppolRegistration,
    PeppolTransmission,
    TransmissionStatus,
)
from myntos.domain.webhooks import service as webhook_service
from myntos.integrations import ademico, brreg
from myntos.integrations.aarsregnskap import InstanceStatusResult
from myntos.integrations.altinn import systemregister, systemuser
from myntos.integrations.altinn.tokens import AltinnToken
from myntos.integrations.skatteetaten import aksjonaer as ske_aksjonaer
from myntos.skattemelding.models import SkattemeldingAttachment
from myntos.storage.base import ObjectNotFoundError
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write
from tests.test_cashflow_api import create_company

ORG_WAVE12 = "910000101"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _storage(client: TestClient) -> LocalDocumentStorage:
    app: Any = client.app
    storage: LocalDocumentStorage = app.dependency_overrides[get_document_storage]()
    return storage


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORG_WAVE12,
    name: str = "Wave12 Sikkerhet AS",
) -> int:
    session = register(client, email=email, full_name="Wave12 Sikkerhet")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=orgnr, name=name)
    return int(company["id"])


async def _mark_company_verified(
    sessions: async_sessionmaker[AsyncSession], company_id: int
) -> None:
    async with sessions() as db:
        await db.execute(
            update(Company)
            .where(Company.id == company_id)
            .values(
                verified_at=utc_now(),
                address_line="Storgata 1",
                postal_code="0155",
                city="OSLO",
            )
        )
        await db.commit()


# --- #1: Årsregnskap stale __signing_inflight__ guard + /status non-ended clear ---


def test_aarsregnskap_stale_signing_inflight_blocks_changed_hash_until_status_confirms_not_ended(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#1: Stale __signing_inflight__ blocks changed hash; /status(False) clears it."""
    cid = _setup_company(client, email="wave12-aars-stale@example.no")
    sessions = _sessions(client)
    stale_marker = _altinn_inflight.make_signing_inflight_marker(
        now=utc_now() - timedelta(minutes=20)
    )
    active_marker = _altinn_inflight.make_signing_inflight_marker(now=utc_now())

    async def _seed() -> tuple[int, int]:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            stale_row = await aarsregnskap_service.create_filing(
                db,
                company=company,
                year=2025,
                status=AarsregnskapFilingStatus.LAAST.value,
                auth_method="systembruker",
                altinn_instance_id="50012345/aaaaaaaa-bbbb-4ccc-dddd-eeeeeeeeeee1",
                hovedskjema_data_id="h-1",
                underskjema_data_id="u-1",
                altinn_portal_url="https://brg.apps.altinn.no/instance/1",
                content_hash="old-content-hash",
                aarsresultat=Decimal("1000"),
                sum_eiendeler=Decimal("5000"),
                sum_egenkapital=Decimal("4000"),
                fastsettelsedato=date(2026, 5, 1),
                bekreftende_representant="Ola Nordmann",
                hovedskjema_xml="<hoved/>",
                underskjema_xml="<under/>",
                validation_issues=[],
                findings=[],
                created_by_user_id=None,
                locked_at=utc_now() - timedelta(minutes=25),
                error=stale_marker,
            )
            active_row = await aarsregnskap_service.create_filing(
                db,
                company=company,
                year=2024,
                status=AarsregnskapFilingStatus.LAAST.value,
                auth_method="systembruker",
                altinn_instance_id="50012345/aaaaaaaa-bbbb-4ccc-dddd-eeeeeeeeeee2",
                hovedskjema_data_id="h-2",
                underskjema_data_id="u-2",
                altinn_portal_url="https://brg.apps.altinn.no/instance/2",
                content_hash="active-hash",
                aarsresultat=Decimal("1000"),
                sum_eiendeler=Decimal("5000"),
                sum_egenkapital=Decimal("4000"),
                fastsettelsedato=date(2025, 5, 1),
                bekreftende_representant="Ola Nordmann",
                hovedskjema_xml="<hoved/>",
                underskjema_xml="<under/>",
                validation_issues=[],
                findings=[],
                created_by_user_id=None,
                locked_at=utc_now() - timedelta(minutes=1),
                error=active_marker,
            )
            await db.commit()
            return stale_row.id, active_row.id

    stale_id, active_id = asyncio.run(_seed())

    async def _guard(year: int, content_hash: str) -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            await aarsregnskap_prepare_submit._guard_active_filing(
                db, company=company, year=year, content_hash=content_hash, lock=False
            )

    # Stale __signing_inflight__ on LAAST MUST block duplicate prepare even on changed hash.
    with pytest.raises(AarsregnskapNotSubmittableError):
        asyncio.run(_guard(2025, "completely-different-hash"))

    # Stub Altinn /status returning process_ended=False.
    class _FakeClient:
        async def fetch_status(self, ref: Any, *, token: str) -> InstanceStatusResult:
            del token
            return InstanceStatusResult(
                ref=ref,
                process_ended=False,
                current_task="Task_Sign",
                artifacts=(),
            )

    async def _fake_login(*_args: Any, **_kwargs: Any) -> tuple[Any, str]:
        return (None, "idporten-token")

    async def _fake_exchange(_token: str) -> AltinnToken:
        return AltinnToken(value="altinn-token", usable_until=utc_now() + timedelta(minutes=5))

    monkeypatch.setattr(
        aarsregnskap_signing_archive, "_require_app_url", lambda: "https://brg.test"
    )
    monkeypatch.setattr(aarsregnskap_signing_archive, "_call_government_login_for", _fake_login)
    monkeypatch.setattr(
        aarsregnskap_signing_archive, "_call_exchange_id_porten_token", _fake_exchange
    )
    monkeypatch.setattr(
        aarsregnskap_signing_archive, "_call_client_for", lambda _url: _FakeClient()
    )

    # Active (<10m) in-flight marker must NOT be cleared by status(process_ended=False).
    resp_active = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{active_id}/status",
    )
    assert resp_active.status_code == 200, resp_active.text

    async def _get_error(fid: int) -> str | None:
        async with sessions() as db:
            row = await db.get(AarsregnskapFiling, fid)
            assert row is not None
            return row.error

    assert asyncio.run(_get_error(active_id)) == active_marker

    # Stale (>10m) in-flight marker IS cleared once Altinn confirms process_ended=False.
    resp_stale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{stale_id}/status",
    )
    assert resp_stale.status_code == 200, resp_stale.text
    assert resp_stale.json()["status"] == "laast"
    assert asyncio.run(_get_error(stale_id)) is None

    # After Altinn confirmed not ended, preparing a fresh filing with changed hash succeeds.
    asyncio.run(_guard(2025, "completely-different-hash"))


# --- #2: approvals.approve uninterruptible post-replay commit ---


def test_approvals_post_replay_outcome_commit_survives_cancellation(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#2: Client cancel during post-replay commit finishes DONE update & wipes file bytes."""
    cid = _setup_company(client, email="wave12-approvals@example.no")
    sessions = _sessions(client)

    async def _seed_approval() -> tuple[int, int, int]:
        async with sessions() as db:
            user = await db.scalar(select(User).where(User.email == "wave12-approvals@example.no"))
            company = await db.get(Company, cid)
            assert user is not None and company is not None
            company.agent_access_enabled = True
            now = utc_now()
            key = AgentKey(
                company_id=cid,
                user_id=user.id,
                name="Wave12 key",
                scopes="read",
                approval_scopes="write",
                connection_key_hash="wave12-hash-0001",
                connection_key_expires_at=now + timedelta(hours=1),
                expires_at=now + timedelta(days=30),
            )
            db.add(key)
            await db.flush()
            approval = AgentApproval(
                company_id=cid,
                key_id=key.id,
                kind=AgentApprovalKind.REQUEST,
                status=AgentApprovalStatus.PENDING,
                scope="write",
                label="Wave12 test approval",
                method="POST",
                path=f"/api/v1/companies/{cid}/parties",
                query="",
                content_type="application/json",
                body=b'{"name": "Test"}',
                expires_at=utc_now() + timedelta(hours=1),
            )
            db.add(approval)
            await db.flush()
            attachment = AgentApprovalFile(
                approval_id=approval.id,
                field="file",
                filename="receipt.pdf",
                content_type="application/pdf",
                size=10,
                content=b"%PDF-1.4\n",
                attach=True,
            )
            db.add(attachment)
            await db.commit()
            return approval.id, attachment.id, user.id

    approval_id, file_id, user_id = asyncio.run(_seed_approval())

    entered_commit = asyncio.Event()
    orig_commit = approvals_render.commit_approval_outcome

    async def _slow_commit(*args: Any, **kwargs: Any) -> None:
        entered_commit.set()
        await asyncio.sleep(0.05)
        await orig_commit(*args, **kwargs)

    async def _fake_run(_app: Any, _claimed: Any) -> auth_approvals.Outcome:
        return auth_approvals.Outcome(
            ok=True,
            status=201,
            result=json.dumps({"body": {"id": 99}}),
        )

    monkeypatch.setattr(auth_approvals, "run", _fake_run)
    monkeypatch.setattr(approvals, "_commit_approval_outcome", _slow_commit)

    async def _exercise() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            user = await db.get(User, user_id)
            membership = await db.scalar(
                select(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == user_id,
                )
            )
            assert company is not None and user is not None and membership is not None
            context = CompanyContext(company=company, membership=membership, agent_key=None)
            caller = Caller(session=None, key=None, user=user)

            class _FakeReq:
                app = client.app

            task = asyncio.create_task(
                approvals.approve(
                    approval_id=approval_id,
                    payload=approvals.ApproveRequest(files=[file_id]),
                    request=_FakeReq(),  # type: ignore[arg-type]
                    context=context,
                    caller=caller,
                    user=user,
                    db=db,
                )
            )
            wait_entered = asyncio.create_task(entered_commit.wait())
            done, _pending = await asyncio.wait(
                {task, wait_entered}, timeout=30.0, return_when=asyncio.FIRST_COMPLETED
            )
            if not entered_commit.is_set():
                wait_entered.cancel()
                if task in done:
                    task.result()  # re-raise early failure instead of hanging
                raise AssertionError("approvals.approve never reached _commit_approval_outcome")
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        # Verify in a brand-new session that DONE, result_status, and wiped bytes committed!
        async with sessions() as verify_db:
            persisted = await verify_db.get(AgentApproval, approval_id)
            persisted_file = await verify_db.get(AgentApprovalFile, file_id)
            assert persisted is not None and persisted_file is not None
            assert persisted.status is AgentApprovalStatus.DONE
            assert persisted.result_status == 201
            assert persisted_file.content is None

    asyncio.run(_exercise())


# --- #3: Peppol send cancellation, post-send commit, and lock-free refresh ---


def _seed_peppol_invoice(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    *,
    email: str,
) -> tuple[int, int]:
    cid = _setup_company(client, email=email)
    asyncio.run(_mark_company_verified(sessions, cid))

    async def _register_local() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            await peppol_service.record_registration(
                db,
                company=company,
                registration=None,
                remote_company_id="ademico-le-w12",
                remote_registration_id="ademico-reg-w12",
                verified=True,
                receiving_enabled=False,
            )
            await db.commit()

    asyncio.run(_register_local())
    ba = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "12345678903", "label": "Driftskonto"},
    )
    assert ba.status_code == 201, ba.text
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"name": "Kunde AS", "party_type": "kunde", "orgnr": "910000128"},
    )
    assert party.status_code == 201, party.text
    party_id = int(party.json()["id"])

    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": party_id,
            "issue_date": "2026-03-10",
            "due_date": "2026-03-24",
            "delivery_date": "2026-03-10",
            "delivery_place": "Oslo",
            "lines": [
                {
                    "description": "Konsulenttjenester",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert inv.status_code == 201, inv.text
    inv_id = int(inv.json()["id"])
    issued = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{inv_id}/utsted")
    assert issued.status_code in (200, 201), issued.text
    return cid, inv_id


def test_peppol_send_cancellation_marks_uncertain_and_post_send_commits_before_webhook(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#3: BaseException mid-send marks uncertain; post-send commits before schedule_event."""
    sessions = _sessions(client)
    cid, inv_id = _seed_peppol_invoice(client, sessions, email="wave12-peppol-send@example.no")
    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    async def _cancel_send(*_args: Any, **_kwargs: Any) -> Any:
        raise asyncio.CancelledError

    monkeypatch.setattr(ademico, "send", _cancel_send)

    async def _run_cancelled_send() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert company is not None and membership is not None
            context = CompanyContext(company=company, membership=membership, agent_key=None)
            with pytest.raises(asyncio.CancelledError):
                await peppol.send_faktura(
                    document_id=inv_id,
                    request=None,  # type: ignore[arg-type]
                    background=BackgroundTasks(),
                    context=context,
                    db=db,
                )

        async with sessions() as verify_db:
            tx = await verify_db.scalar(
                select(PeppolTransmission).where(PeppolTransmission.document_pk == inv_id)
            )
            assert tx is not None
            assert tx.status == TransmissionStatus.PENDING
            assert tx.failure_category == "send_uncertain"
            assert tx.remote_document_id.startswith("uncertain-")

    asyncio.run(_run_cancelled_send())

    # Now verify post-send commit survives a failure in webhook_service.schedule_event.
    cid2, inv_id2 = _seed_peppol_invoice(client, sessions, email="wave12-peppol-webhook@example.no")

    async def _ok_send(*_args: Any, **_kwargs: Any) -> ademico.Sent:
        return ademico.Sent(
            id="ademico-tx-real-42",
            delivery=ademico.Delivery(
                status="delivered", failure_category=None, failure_message=None
            ),
        )

    async def _boom_webhook(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("webhook scheduling failed")

    monkeypatch.setattr(ademico, "send", _ok_send)
    monkeypatch.setattr(webhook_service, "schedule_event", _boom_webhook)

    async def _run_post_send_webhook_fail() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid2)
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid2)
            )
            assert company is not None and membership is not None
            context = CompanyContext(company=company, membership=membership, agent_key=None)
            with pytest.raises(RuntimeError, match="webhook scheduling failed"):
                await peppol.send_faktura(
                    document_id=inv_id2,
                    request=None,  # type: ignore[arg-type]
                    background=BackgroundTasks(),
                    context=context,
                    db=db,
                )

        async with sessions() as verify_db:
            tx = await verify_db.scalar(
                select(PeppolTransmission).where(PeppolTransmission.document_pk == inv_id2)
            )
            assert tx is not None
            assert tx.remote_document_id == "ademico-tx-real-42"
            assert tx.status == TransmissionStatus.DELIVERED

    asyncio.run(_run_post_send_webhook_fail())


def test_peppol_refresh_releases_db_before_io_and_never_downgrades_delivered(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#3: refresh_faktura_transmission releases DB before HTTP and preserves DELIVERED."""
    sessions = _sessions(client)
    cid, inv_id = _seed_peppol_invoice(client, sessions, email="wave12-peppol-refresh@example.no")
    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    async def _seed_pending() -> int:
        async with sessions() as db:
            tx = PeppolTransmission(
                company_id=cid,
                document_pk=inv_id,
                remote_document_id="ademico-tx-pending-99",
                recipient="0192:910000128",
                status=TransmissionStatus.PENDING,
                sent_at=utc_now(),
            )
            db.add(tx)
            await db.commit()
            return tx.id

    tx_id = asyncio.run(_seed_pending())
    tx_state_during_http: list[bool] = []

    async def _run_refresh() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert company is not None and membership is not None
            context = CompanyContext(company=company, membership=membership, agent_key=None)

            async def _fake_delivery(remote_id: str) -> ademico.Delivery:
                assert remote_id == "ademico-tx-pending-99"
                tx_state_during_http.append(db.in_transaction())
                # Simulate a concurrent webhook marking the transmission DELIVERED mid-poll.
                async with sessions() as other_db:
                    await other_db.execute(
                        update(PeppolTransmission)
                        .where(PeppolTransmission.id == tx_id)
                        .values(status=TransmissionStatus.DELIVERED)
                    )
                    await other_db.commit()
                return ademico.Delivery(
                    status="pending", failure_category=None, failure_message=None
                )

            monkeypatch.setattr(ademico, "delivery", _fake_delivery)
            resp = await peppol.refresh_faktura_transmission(
                document_id=inv_id, context=context, db=db
            )
            await db.commit()
            assert resp.status == TransmissionStatus.DELIVERED

    asyncio.run(_run_refresh())
    assert tx_state_during_http == [False]


# --- #13: Skattemelding attachment delete order + PDF statement rollback order ---


def test_skattemelding_delete_attachment_commits_db_before_r2_delete(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#13: DB deletion is committed before R2 storage.delete runs; R2 error still returns 204."""
    cid = _setup_company(client, email="wave12-skatt-att@example.no")
    sessions = _sessions(client)
    storage = _storage(client)

    uploaded = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/2025/vedlegg",
        files={
            "file": (
                "vedlegg.pdf",
                b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n",
                "application/pdf",
            )
        },
    )
    assert uploaded.status_code == 201, uploaded.text
    att_id = int(uploaded.json()["id"])

    row_visible_during_r2_delete: list[bool] = []

    async def _spying_delete(key: str) -> None:
        async with sessions() as check_db:
            still_exists = (await check_db.get(SkattemeldingAttachment, att_id)) is not None
            row_visible_during_r2_delete.append(still_exists)
        raise RuntimeError(f"transient R2 delete outage for {key}")

    monkeypatch.setattr(storage, "delete", _spying_delete)

    deleted = write(
        client, "DELETE", f"/api/v1/companies/{cid}/skattemelding/2025/vedlegg/{att_id}"
    )
    assert deleted.status_code == 204, deleted.text
    assert row_visible_during_r2_delete == [False]


def test_pdf_statement_import_releases_db_before_save_and_rolls_back_before_orphan_delete(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#13: import_pdf_statement releases DB before save and rolls back before deleting orphan."""
    cid = _setup_company(client, email="wave12-pdf-stmt@example.no")
    sessions = _sessions(client)
    storage = _storage(client)

    ba_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "12345678903", "label": "Driftskonto"},
    )
    assert ba_resp.status_code == 201, ba_resp.text
    ba_id = int(ba_resp.json()["id"])

    events: list[str] = []
    orig_release = release_db_before_io
    orig_save = storage.save
    orig_delete = storage.delete

    async def _track_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        events.append("release_db_before_io")
        return await orig_release(db, commit_dirty=commit_dirty)

    saved_keys: list[str] = []

    async def _track_save(*, content: bytes, filename: str, content_type: str) -> str:
        events.append("storage.save")
        key = await orig_save(content=content, filename=filename, content_type=content_type)
        saved_keys.append(key)
        return key

    async def _track_delete(key: str) -> None:
        events.append("storage.delete")
        await orig_delete(key)

    monkeypatch.setattr(pdf_statements, "release_db_before_io", _track_release)
    monkeypatch.setattr(storage, "save", _track_save)
    monkeypatch.setattr(storage, "delete", _track_delete)

    orig_rollback = AsyncSession.rollback
    orig_flush = AsyncSession.flush
    flush_calls = 0

    async def _failing_flush(self: AsyncSession, *args: Any, **kwargs: Any) -> None:
        nonlocal flush_calls
        if saved_keys:
            flush_calls += 1
            if flush_calls == 1:
                raise IntegrityError("INSERT INTO bank_statement_files", {}, Exception("dup"))
        await orig_flush(self, *args, **kwargs)

    async def _track_rollback(self: AsyncSession) -> None:
        if saved_keys:
            events.append("db.rollback")
        await orig_rollback(self)

    monkeypatch.setattr(AsyncSession, "flush", _failing_flush)
    monkeypatch.setattr(AsyncSession, "rollback", _track_rollback)

    tx_json = json.dumps(
        [
            {
                "booking_date": "2026-01-10",
                "direction": "inn",
                "amount": "1500.00",
                "currency": "NOK",
                "counterparty_name": "Kunde",
            }
        ]
    )
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/pdf",
        data={"bank_account_id": str(ba_id), "transactions_json": tx_json},
        files={"file": ("kontoutskrift.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "bank_statement_conflict"
    assert saved_keys
    assert events.index("release_db_before_io") < events.index("storage.save")
    assert events.index("db.rollback") < events.index("storage.delete")
    # Verify the orphan blob was actually removed from storage.
    with pytest.raises(ObjectNotFoundError):
        asyncio.run(storage.load(saved_keys[0]))
    del sessions


# --- #14: companies_register, systembruker, peppol, aksjonaer/prefill_docs ---


def _dummy_unit(orgnr: str) -> brreg.RegisteredUnit:
    return brreg.RegisteredUnit(
        orgnr=orgnr,
        name="Wave12 Register AS",
        organisation_form="AS",
        organisation_form_description="Aksjeselskap",
        address_line="Storgata 2",
        postal_code="0155",
        city="OSLO",
        registered_in_vat_register=True,
        registered_in_foretaksregisteret=True,
        bankrupt=False,
        under_liquidation=False,
        under_forced_liquidation=False,
        municipality="OSLO",
        municipality_number="0301",
        country="Norge",
        postal_address_line=None,
        postal_address_postal_code=None,
        postal_address_city=None,
        industry_code="62.010",
        industry_description="Programmeringstjenester",
        secondary_industries=(),
        website=None,
        phone=None,
        mobile=None,
        email=None,
        established_on="2020-01-01",
        registered_on="2020-01-10",
        registered_in_foretaksregisteret_on="2020-01-10",
        registered_in_vat_register_on="2020-02-01",
        last_submitted_annual_accounts="2024",
        parent_orgnr=None,
        in_group=False,
        employees=2,
        language="Bokmål",
        sector_code="2100",
        sector_description="Private aksjeselskaper",
        capital=None,
        purpose=(),
        activity=(),
        former_names=(),
        registered_in_frivillighetsregisteret=False,
        registered_in_stiftelsesregisteret=False,
        is_subunit=False,
    )


def test_companies_register_releases_db_and_fetches_roles_before_mutating_company(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#14: companies_register._refresh completes lookup_unit + fetch_roles before DB writes."""
    cid = _setup_company(client, email="wave12-brreg@example.no")
    trace: list[str] = []
    orig_release = release_db_before_io
    orig_refresh = ledger_service.refresh_company_from_register

    async def _track_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        trace.append("release")
        return await orig_release(db, commit_dirty=commit_dirty)

    async def _fake_lookup(orgnr: str) -> brreg.RegisteredUnit:
        trace.append("lookup_unit")
        return _dummy_unit(orgnr)

    async def _fake_roles(_orgnr: str, **_kwargs: Any) -> list[brreg.Role]:
        trace.append("fetch_roles")
        return []

    async def _track_refresh(*args: Any, **kwargs: Any) -> list[str]:
        trace.append("refresh_company_from_register")
        return await orig_refresh(*args, **kwargs)

    monkeypatch.setattr(companies_register, "release_db_before_io", _track_release)
    monkeypatch.setattr(brreg, "lookup_unit", _fake_lookup)
    monkeypatch.setattr(brreg, "fetch_roles", _fake_roles)
    monkeypatch.setattr(ledger_service, "refresh_company_from_register", _track_refresh)

    resp = write(client, "POST", f"/api/v1/companies/{cid}/hent")
    assert resp.status_code == 200, resp.text
    assert trace == ["release", "lookup_unit", "fetch_roles", "refresh_company_from_register"]


def test_systembruker_refresh_commits_approval_before_brreg_and_releases_db(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#14: refresh_system_user_status releases DB before Altinn and commits before Brreg."""
    cid = _setup_company(client, email="wave12-sysuser@example.no")
    sessions = _sessions(client)

    async def _seed_req() -> int:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            row = await systemuser_service.record_request(
                db,
                company=company,
                system_id="938193045_myntos",
                external_ref=f"myntos:{cid}",
                altinn_request_id="req-w12-001",
                status="New",
                resources=(systemregister.AKSJONAERREGISTER_RESOURCE,),
                access_packages=(),
                confirm_url="https://am.ui.altinn.no/confirm/w12",
                requested_by_user_id=None,
            )
            await db.commit()
            return row.id

    row_id = asyncio.run(_seed_req())
    monkeypatch.setattr(systembruker, "is_systemuser_available", lambda _s: True)
    monkeypatch.setattr(systemregister, "system_id", lambda _s: "938193045_myntos")

    class _FakeTokens:
        async def get_access_token(self, *_args: Any, **_kwargs: Any) -> str:
            return "mp-tok"

    monkeypatch.setattr(systembruker, "get_token_provider", _FakeTokens)

    async def _fake_get_request(*_args: Any, **_kwargs: Any) -> systemuser.SystemUserRequest:
        return systemuser.SystemUserRequest(
            id="req-w12-001",
            external_ref=f"myntos:{cid}",
            system_id="938193045_myntos",
            customer_orgnr=ORG_WAVE12,
            status="Accepted",
            confirm_url="https://am.ui.altinn.no/confirm/w12",
        )

    monkeypatch.setattr(systemuser, "get_request", _fake_get_request)

    state_before_brreg: list[tuple[bool, str]] = []

    async def _spy_brreg_refresh(*_args: Any, **_kwargs: Any) -> Any:
        async with sessions() as check_db:
            comp = await check_db.get(Company, cid)
            su = await check_db.get(CompanySystemUser, row_id)
            assert comp is not None and su is not None
            state_before_brreg.append((comp.is_verified, su.status))
        raise brreg.BrregError("simulated Brreg outage")

    monkeypatch.setattr(systembruker, "refresh_company_register", _spy_brreg_refresh)

    resp = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker/oppdater")
    assert resp.status_code == 200, resp.text
    assert resp.json()["approved"] is True
    assert resp.json()["company_verified"] is True
    assert state_before_brreg == [(True, "accepted")]


def test_peppol_set_receiving_commits_entity_before_set_receiving_conflict(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#14: ParticipantConflictError in set_receiving never rolls back the new Ademico entity."""
    cid = _setup_company(client, email="wave12-peppol-recv@example.no")
    sessions = _sessions(client)
    asyncio.run(_mark_company_verified(sessions, cid))
    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    release_calls = 0
    orig_release = release_db_before_io

    async def _track_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        nonlocal release_calls
        release_calls += 1
        return await orig_release(db, commit_dirty=commit_dirty)

    monkeypatch.setattr(peppol_helpers, "release_db_before_io", _track_release)

    async def _not_found(_orgnr: str) -> None:
        return None

    async def _created(**_kwargs: Any) -> ademico.RemoteEntity:
        return ademico.RemoteEntity(
            legal_entity_id="le-new-w12",
            peppol_registration_id="reg-new-w12",
            orgnr=ORG_WAVE12,
            receiving_enabled=False,
            publish_in_directory=False,
            registration_date=None,
        )

    reg_committed_before_set_receiving: list[bool] = []

    async def _conflict_set_receiving(*_args: Any, **_kwargs: Any) -> None:
        async with sessions() as check_db:
            existing = await check_db.scalar(
                select(PeppolRegistration).where(PeppolRegistration.company_id == cid)
            )
            reg_committed_before_set_receiving.append(existing is not None)
        raise ademico.ParticipantConflictError("conflict", ["already registered elsewhere"])

    monkeypatch.setattr(ademico, "find_legal_entity", _not_found)
    monkeypatch.setattr(ademico, "create_legal_entity", _created)
    monkeypatch.setattr(ademico, "set_receiving", _conflict_set_receiving)

    resp = write(client, "PUT", f"/api/v1/companies/{cid}/peppol/mottak", json={"enabled": True})
    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "receiving_conflict"
    assert release_calls >= 1
    assert reg_committed_before_set_receiving == [True]

    # Confirm the local registration stayed committed with receiving_enabled=False.
    async def _check_saved() -> PeppolRegistration | None:
        async with sessions() as check_db:
            row: PeppolRegistration | None = await check_db.scalar(
                select(PeppolRegistration).where(PeppolRegistration.company_id == cid)
            )
            return row

    saved = asyncio.run(_check_saved())
    assert saved is not None
    assert saved.remote_company_id == "le-new-w12"
    assert saved.receiving_enabled is False


def test_aksjonaer_prefill_and_register_release_db_before_http(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#14: aksjonaer/prefill_docs releases DB before Brreg and Skatteetaten HTTP."""
    cid = _setup_company(client, email="wave12-aksj-prefill@example.no")
    sessions = _sessions(client)

    release_events: list[str] = []
    orig_release = release_db_before_io

    async def _track_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        release_events.append("release")
        return await orig_release(db, commit_dirty=commit_dirty)

    monkeypatch.setattr(aksjonaer_prefill_docs, "release_db_before_io", _track_release)

    async def _fake_lookup(orgnr: str) -> brreg.RegisteredUnit:
        release_events.append("brreg_lookup")
        return _dummy_unit(orgnr)

    async def _fake_roles(_orgnr: str, **_kwargs: Any) -> list[brreg.Role]:
        return []

    monkeypatch.setattr(brreg, "lookup_unit", _fake_lookup)
    monkeypatch.setattr(brreg, "fetch_roles", _fake_roles)

    reg_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/hent-fra-register",
        json={"aar": 2025, "opprett_aksjeklasse": False},
    )
    assert reg_resp.status_code == 200, reg_resp.text
    assert release_events == ["release", "brreg_lookup"]

    # Now verify fetch_aksjonaer_prefill releases DB before Maskinporten + Skatteetaten HTTP.
    release_events.clear()

    async def _seed_approved_sysuser() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            row = await systemuser_service.record_request(
                db,
                company=company,
                system_id="938193045_myntos",
                external_ref=f"myntos:{cid}",
                altinn_request_id="req-prefill-w12",
                status="Accepted",
                resources=(systemregister.AKSJONAERREGISTER_RESOURCE,),
                access_packages=(),
                confirm_url=None,
                requested_by_user_id=None,
            )
            await systemuser_service.update_status(db, row, status="Accepted", confirm_url=None)
            await db.commit()

    asyncio.run(_seed_approved_sysuser())
    monkeypatch.setattr(aksjonaer_prefill_docs, "is_submission_available", lambda _s: True)

    class _FakeTokenProvider:
        async def get_access_token(self, *_args: Any, **_kwargs: Any) -> str:
            release_events.append("maskinporten")
            return "tok"

    async def _fake_prefill(*_args: Any, **_kwargs: Any) -> tuple[str, list[Any]]:
        release_events.append("ske_prefill")
        return ("ingen", [])

    monkeypatch.setattr(aksjonaer_prefill_docs, "_call_get_token_provider", _FakeTokenProvider)
    monkeypatch.setattr(ske_aksjonaer, "fetch_all_prefill", _fake_prefill)

    prefill_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/prefill",
        json={"aar": 2025},
    )
    assert prefill_resp.status_code == 409, prefill_resp.text
    assert prefill_resp.json()["code"] == "aksjonaer_prefill_not_found"
    assert release_events == ["release", "maskinporten", "ske_prefill"]


# --- #15: Multi-document R2 pre-upload outside DB tx + orphan cleanup ---


def test_aarsregnskap_archive_preuploads_outside_db_tx_and_cleans_orphans_on_db_fail(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#15: archive_aarsregnskap_documents uploads all blobs outside DB tx & cleans orphans."""
    cid = _setup_company(client, email="wave12-aars-archive@example.no")
    sessions = _sessions(client)
    storage = _storage(client)

    async def _seed_filing() -> int:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            row = await aarsregnskap_service.create_filing(
                db,
                company=company,
                year=2025,
                status=AarsregnskapFilingStatus.SIGNERT.value,
                auth_method="id_porten",
                altinn_instance_id="50012345/bbbbbbbb-bbbb-4ccc-dddd-eeeeeeeeeee9",
                hovedskjema_data_id="h-9",
                underskjema_data_id="u-9",
                altinn_portal_url="https://brg.apps.altinn.no/instance/9",
                content_hash="hash-9",
                aarsresultat=Decimal("1000"),
                sum_eiendeler=Decimal("5000"),
                sum_egenkapital=Decimal("4000"),
                fastsettelsedato=date(2026, 5, 1),
                bekreftende_representant="Ola Nordmann",
                hovedskjema_xml="<hoved/>",
                underskjema_xml="<under/>",
                validation_issues=[],
                findings=[],
                created_by_user_id=None,
            )
            await db.commit()
            return row.id

    filing_id = asyncio.run(_seed_filing())

    in_tx_during_save: list[bool] = []
    saved_keys: list[str] = []
    deleted_keys: list[str] = []
    orig_save = storage.save
    orig_delete = storage.delete
    orig_archive = aarsregnskap_service.archive_document

    async def _run() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None

            async def _spy_save(*, content: bytes, filename: str, content_type: str) -> str:
                in_tx_during_save.append(db.in_transaction())
                key = await orig_save(content=content, filename=filename, content_type=content_type)
                saved_keys.append(key)
                return key

            async def _spy_delete(key: str) -> None:
                deleted_keys.append(key)
                await orig_delete(key)

            calls = 0

            async def _fail_second_archive(*args: Any, **kwargs: Any) -> Any:
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise RuntimeError("simulated DB failure on 2nd document")
                return await orig_archive(*args, **kwargs)

            monkeypatch.setattr(storage, "save", _spy_save)
            monkeypatch.setattr(storage, "delete", _spy_delete)
            monkeypatch.setattr(aarsregnskap_service, "archive_document", _fail_second_archive)

            specs = [
                aarsregnskap_archive_helpers.AarsregnskapArchiveSpec(
                    document_type="hovedskjema",
                    filename="hoved.xml",
                    content_type="application/xml",
                    content=b"<hoved>1</hoved>",
                ),
                aarsregnskap_archive_helpers.AarsregnskapArchiveSpec(
                    document_type="kvittering_pdf",
                    filename="kvittering.pdf",
                    content_type="application/pdf",
                    content=b"%PDF-1.4\n%%EOF\n",
                ),
            ]
            await aarsregnskap_archive_helpers.archive_aarsregnskap_documents(
                db,
                storage,
                company=company,
                filing_id=filing_id,
                specs=specs,
                mark_receipt_status=True,
            )

        async with sessions() as check_db:
            comp = await check_db.get(Company, cid)
            assert comp is not None
            reloaded = await aarsregnskap_service.get_filing(check_db, comp, filing_id)
            assert reloaded.status == AarsregnskapFilingStatus.SIGNERT.value
            assert reloaded.documents == []

    asyncio.run(_run())
    assert in_tx_during_save == [False, False]
    assert len(saved_keys) == 2
    assert set(deleted_keys) == set(saved_keys)


def test_aksjonaer_archive_preuploads_outside_db_tx_and_cleans_orphans_on_store_fail(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#15: RF-1086 pre-uploads XMLs outside DB tx and cleans up orphans when DB persist fails."""
    cid = _setup_company(client, email="wave12-aksj-archive@example.no")
    sessions = _sessions(client)
    storage = _storage(client)

    sc_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser",
        json={
            "code": "01",
            "name": "Ordinære aksjer",
            "opening_year": 2024,
            "opening_shares": 100,
            "opening_par_value": "300.00",
            "opening_share_capital": "30000.00",
            "opening_paid_in_capital": "30000.00",
        },
    )
    assert sc_resp.status_code == 201, sc_resp.text
    sc_id = int(sc_resp.json()["id"])

    sh_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer",
        json={
            "kind": "selskap",
            "name": "Holding AS",
            "orgnr": "910000128",
            "address": "Storgata 1",
            "postal_code": "0155",
            "city": "OSLO",
            "country_code": "NO",
            "opening_holdings": {str(sc_id): 100},
        },
    )
    assert sh_resp.status_code == 201, sh_resp.text

    async def _approve_sysuser() -> None:
        async with sessions() as db:
            await db.execute(
                update(Company).where(Company.id == cid).values(organisation_form="AS")
            )
            company = await db.get(Company, cid)
            assert company is not None
            row = await systemuser_service.record_request(
                db,
                company=company,
                system_id="938193045_myntos",
                external_ref=f"myntos:{cid}",
                altinn_request_id="req-send-w12",
                status="Accepted",
                resources=(systemregister.AKSJONAERREGISTER_RESOURCE,),
                access_packages=(),
                confirm_url=None,
                requested_by_user_id=None,
            )
            await systemuser_service.update_status(db, row, status="Accepted", confirm_url=None)
            await db.commit()

    asyncio.run(_approve_sysuser())

    from myntos.api.v1.aksjonaer import filing as aksjonaer_filing_mod

    monkeypatch.setattr(aksjonaer_filing_mod, "is_submission_available", lambda _s: True)
    monkeypatch.setattr(ske_aksjonaer, "base_url", lambda _s: "https://ske.test")

    class _FakeTokenProvider:
        async def get_access_token(self, *_args: Any, **_kwargs: Any) -> str:
            return "tok"

    monkeypatch.setattr(aksjonaer_filing_mod, "_call_get_token_provider", _FakeTokenProvider)

    def _ske_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/2025/1086H"):
            return httpx.Response(
                200, json={"hovedskjemaId": "11111111-2222-3333-4444-555555555555"}
            )
        if request.url.path.endswith("/1086U"):
            return httpx.Response(200, content=b"")
        if request.url.path.endswith("/bekreft"):
            return httpx.Response(
                200,
                json={
                    "oppgavegiversLeveranseReferanse": "SKE-W12-REF",
                    "dialogId": "22222222-3333-4444-5555-666666666666",
                    "forsendelseId": "33333333-4444-5555-6666-777777777777",
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        ske_aksjonaer,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(_ske_handler)),
    )

    saved_keys: list[str] = []
    deleted_keys: list[str] = []
    orig_save = storage.save
    orig_delete = storage.delete

    async def _spy_save(*, content: bytes, filename: str, content_type: str) -> str:
        key = await orig_save(content=content, filename=filename, content_type=content_type)
        saved_keys.append(key)
        return key

    async def _spy_delete(key: str) -> None:
        deleted_keys.append(key)
        await orig_delete(key)

    async def _crashing_store(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("simulated DB archive crash")

    monkeypatch.setattr(storage, "save", _spy_save)
    monkeypatch.setattr(storage, "delete", _spy_delete)
    monkeypatch.setattr(aksjonaer_service, "store_filing_document", _crashing_store)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": 2025, "share_class_id": sc_id, "bekreftet": True},
    )
    assert res.status_code == 200, res.text
    assert res.json()["status"] == AksjonaerFilingStatus.BEKREFTET.value
    assert res.json()["leveranse_referanse"] == "SKE-W12-REF"
    assert len(saved_keys) == 2
    assert set(deleted_keys) == set(saved_keys)

    async def _verify_confirmed() -> AksjonaerFiling | None:
        async with sessions() as check_db:
            row: AksjonaerFiling | None = await check_db.scalar(
                select(AksjonaerFiling).where(AksjonaerFiling.company_id == cid)
            )
            return row

    persisted = asyncio.run(_verify_confirmed())
    assert persisted is not None
    assert persisted.status == AksjonaerFilingStatus.BEKREFTET.value
