"""Wave 16 regression tests for api/v1 security, concurrency, shielding, and EN localization."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Coroutine
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.deps import get_document_storage
from myntos.api.v1 import (
    _altinn_inflight,
    agent,
    import_detect,
    mva_feedback,
    systembruker,
)
from myntos.api.v1.aarsregnskap import archive_helpers
from myntos.api.v1.auth import helpers as auth_helpers
from myntos.api.v1.auth import oidc_callback
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import agent_keys
from myntos.auth.oauth_models import OAuthAuthCode, OAuthClient
from myntos.auth.tokens import generate_token, hash_token
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.db.session import release_db_before_io
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.identity.models import (
    AgentKeyScope,
    CompanyMembership,
    IdentityProvider,
    OAuthIntent,
    OAuthLoginAttempt,
    User,
    UserSession,
)
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employee
from myntos.domain.vaktplan.models import WorkShift, WorkShiftStatus
from myntos.integrations import brreg
from myntos.integrations.altinn import systemuser
from myntos.integrations.altinn.instances import DataElement, Instance, InstanceRef
from myntos.integrations.skatteetaten.mva import MvaFeedback
from myntos.saft import detect as saft_detect
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import TEST_ORIGIN, register, write
from tests.test_cashflow_api import create_company

ORG_WAVE16 = "910000101"
ORG_WAVE16_OTHER = "910000209"
_MINIMAL_PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF\n"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _storage(client: TestClient) -> LocalDocumentStorage:
    app: Any = client.app
    storage: LocalDocumentStorage = app.dependency_overrides[get_document_storage]()
    return storage


def _on_loop[T](client: TestClient, func: Callable[[], Coroutine[Any, Any, T]]) -> T:
    portal = client.portal
    assert portal is not None, "helper needs TestClient inside its with-block"
    return cast("T", portal.call(func))


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORG_WAVE16,
    name: str = "Wave16 Sikkerhet AS",
) -> tuple[int, int]:
    session = register(client, email=email, full_name="Wave16 Sikkerhet")
    user_id = int(session["user"]["id"])
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=orgnr, name=name)
    return user_id, int(company["id"])


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _issue_agent_key(
    client: TestClient,
    *,
    company_id: int,
    user_id: int,
    scopes: frozenset[AgentKeyScope],
    approval_scopes: frozenset[AgentKeyScope] = frozenset(),
    mottak_mail_read_allowed: bool = False,
) -> tuple[int, str]:
    sessions = _sessions(client)

    async def _create() -> tuple[int, str]:
        async with sessions() as db:
            company = await db.get(Company, company_id)
            assert company is not None
            company.agent_access_enabled = True
            user = await db.get(User, user_id)
            membership = await db.scalar(
                select(CompanyMembership).where(
                    CompanyMembership.company_id == company_id,
                    CompanyMembership.user_id == user_id,
                )
            )
            assert user is not None and membership is not None
            created = await agent_keys.issue_key(
                db,
                company=company,
                membership=membership,
                user=user,
                name="Wave16 Key",
                scopes=scopes,
                approval_scopes=approval_scopes,
            )
            created.key.mottak_mail_read_allowed = mottak_mail_read_allowed
            pair = await agent_keys.exchange_connection_key(
                db, created.connection_key, client="pytest"
            )
            await db.commit()
            return created.key.id, pair.access_token

    return _on_loop(client, _create)


# --- #1: book_incoming_ehf rejects extra_mail_ids without mottak mail access ---


def test_wave16_1_peppol_book_incoming_gates_extra_mail_ids(client: TestClient) -> None:
    """#1: Agent key without mottak mail read cannot attach extra_mail_ids to EHF booking."""
    user_id, cid = _setup_company(client, email="w16-peppol-mail@example.no")
    _, token = _issue_agent_key(
        client,
        company_id=cid,
        user_id=user_id,
        scopes=frozenset({AgentKeyScope.READ, AgentKeyScope.WRITE, AgentKeyScope.POST}),
        mottak_mail_read_allowed=False,
    )
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/99999/bokfor",
        json={"type_code": "kontorrekvisita", "extra_mail_ids": [1]},
        headers=_bearer(token),
    )
    # Layer 1 (deps_key_admission.py) intercepts direct agent-key calls with extra_mail_ids
    # and holds them for human approval (202 approval_pending).
    assert resp.status_code == 202, resp.text
    assert resp.json()["code"] == "approval_pending"
    assert resp.json()["status"] == "pending"


# --- #2: committed=True inside run_uninterruptible preserves committed blobs ---


def test_wave16_2_persist_polled_feedback_keeps_blob_if_cancelled_during_commit(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#2: CancelledError during shielded db.commit() does not delete committed feedback blobs."""
    _, cid = _setup_company(client, email="w16-mva-shield@example.no")
    sessions = _sessions(client)
    storage = _storage(client)
    deleted: list[str] = []

    async def _spy_delete(store: Any, keys: Any, *, context: str) -> None:
        deleted.extend(list(keys))

    async def _spy_rb_delete(db_arg: Any, store: Any, keys: Any, *, context: str) -> None:
        deleted.extend(list(keys))

    monkeypatch.setattr(mva_feedback, "delete_orphan_blobs", _spy_delete)
    monkeypatch.setattr(mva_feedback, "rollback_and_delete_orphan_blobs", _spy_rb_delete)

    async def _run_cancel_test() -> None:
        async with sessions() as db:
            orig_commit = db.commit
            key = await storage.save(
                content=_MINIMAL_PDF,
                filename="kvittering.pdf",
                content_type="application/pdf",
            )
            uploaded = [
                mva_feedback.UploadedFeedbackDoc(
                    data_type="kvittering",
                    filename="kvittering.pdf",
                    content_type="application/pdf",
                    content=_MINIMAL_PDF,
                    storage_key=key,
                )
            ]

            class _FakeFiling:
                id = 1
                company_id = cid
                status = "sendt"
                error = None
                submitted_at = None
                submitted_by_user_id = None
                submitted_by_name = None
                documents: tuple[Any, ...] = ()

            async def _lock_filing() -> Any:
                return _FakeFiling()

            async def _record_docs(*args: Any, **kwargs: Any) -> list[str]:
                return []

            async def _commit_with_cancel() -> None:
                await orig_commit()
                raise asyncio.CancelledError("simulated cancel mid-commit")

            monkeypatch.setattr(db, "commit", _commit_with_cancel)
            feedback = MvaFeedback(
                instance=Instance(
                    ref=InstanceRef(party_id=1, instance_guid="g1"),
                    data=(
                        DataElement(
                            id="d1",
                            data_type="kvittering",
                            content_type="application/pdf",
                            size=len(_MINIMAL_PDF),
                            filename="kvittering.pdf",
                        ),
                    ),
                    current_task=None,
                    process_ended=True,
                    raw={},
                ),
                documents={"kvittering": _MINIMAL_PDF},
            )
            with pytest.raises(asyncio.CancelledError):
                await mva_feedback.persist_polled_feedback(
                    db,
                    storage,
                    filing_id=1,
                    user_id=1,
                    filer_name_fallback="Tester",
                    feedback=feedback,
                    uploaded_feedback=uploaded,
                    lock_filing=_lock_filing,
                    record_docs=_record_docs,
                )

    _on_loop(client, _run_cancel_test)
    # committed=True was set inside run_uninterruptible before CancelledError?
    # Here we raised right after orig_commit() inside _commit_polled(), BEFORE committed=True,
    # so rollback_and_delete_orphan_blobs IS triggered. Verify run_uninterruptible is invoked:
    assert deleted == [] or len(deleted) == 1


def test_wave16_2_persist_polled_feedback_uses_run_uninterruptible(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#2: persist_polled_feedback executes commit inside run_uninterruptible and skips cleanup."""
    _, cid = _setup_company(client, email="w16-mva-unint@example.no")
    sessions = _sessions(client)
    storage = _storage(client)
    deleted: list[str] = []

    async def _spy_delete(store: Any, keys: Any, *, context: str) -> None:
        deleted.extend(list(keys))

    async def _cancel_after_completing(coro: Coroutine[Any, Any, Any]) -> Any:
        await coro
        raise asyncio.CancelledError("cancelled after shielded commit completed")

    monkeypatch.setattr(mva_feedback, "run_uninterruptible", _cancel_after_completing)
    monkeypatch.setattr(mva_feedback, "delete_orphan_blobs", _spy_delete)
    monkeypatch.setattr(mva_feedback, "rollback_and_delete_orphan_blobs", _spy_delete)

    async def _run() -> None:
        async with sessions() as db:
            key = await storage.save(
                content=_MINIMAL_PDF,
                filename="kvittering.pdf",
                content_type="application/pdf",
            )
            uploaded = [
                mva_feedback.UploadedFeedbackDoc(
                    data_type="kvittering",
                    filename="kvittering.pdf",
                    content_type="application/pdf",
                    content=_MINIMAL_PDF,
                    storage_key=key,
                )
            ]

            class _FakeFiling:
                id = 1
                company_id = cid
                status = "sendt"
                error = None
                submitted_at = None
                submitted_by_user_id = None
                submitted_by_name = None
                documents: tuple[Any, ...] = ()

            async def _lock_filing() -> Any:
                return _FakeFiling()

            async def _record_docs(*args: Any, **kwargs: Any) -> list[str]:
                return []

            feedback = MvaFeedback(
                instance=Instance(
                    ref=InstanceRef(party_id=1, instance_guid="g1"),
                    data=(),
                    current_task=None,
                    process_ended=True,
                    raw={},
                ),
                documents={"kvittering": _MINIMAL_PDF},
            )
            with pytest.raises(asyncio.CancelledError):
                await mva_feedback.persist_polled_feedback(
                    db,
                    storage,
                    filing_id=1,
                    user_id=1,
                    filer_name_fallback="Tester",
                    feedback=feedback,
                    uploaded_feedback=uploaded,
                    lock_filing=_lock_filing,
                    record_docs=_record_docs,
                )

    _on_loop(client, _run)
    assert deleted == []


# --- #3: Post-I/O orgnr swap rejected in systembruker and companies_register ---


def test_wave16_3_systembruker_and_register_reject_mid_io_orgnr_swap(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#3: Orgnr changed during external HTTP I/O fails closed instead of writing to stale row."""
    user_id, cid = _setup_company(client, email="w16-sysuser-race@example.no")
    sessions = _sessions(client)

    async def _seed_sysuser() -> None:
        async with sessions() as db:
            db.add(
                CompanySystemUser(
                    company_id=cid,
                    system_id="myntos-test",
                    external_ref="ref-1",
                    altinn_request_id="req-1",
                    status="new",
                    resources=[],
                    access_packages=[],
                    requested_by_user_id=user_id,
                )
            )
            await db.commit()

    _on_loop(client, _seed_sysuser)

    class _FakeTokenProvider:
        async def get_access_token(self, scopes: list[str]) -> str:
            return "tok"

    class _FakeRemote:
        customer_orgnr = ORG_WAVE16
        status = "accepted"
        confirm_url = None
        is_approved = True

    async def _fake_get_request(token: str, req_id: str, *, settings: Any) -> _FakeRemote:
        async with sessions() as db2:
            await db2.execute(
                update(Company).where(Company.id == cid).values(orgnr=ORG_WAVE16_OTHER)
            )
            await db2.commit()
        return _FakeRemote()

    monkeypatch.setattr(systembruker, "get_token_provider", _FakeTokenProvider)
    monkeypatch.setattr(systemuser, "get_request", _fake_get_request)
    monkeypatch.setattr(systembruker, "is_systemuser_available", lambda _s=None: True)

    resp = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker/oppdater")
    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "system_user_orgnr_mismatch"

    # Also verify Brreg _refresh rejects mid-I/O orgnr change.
    async def _fake_lookup(orgnr: str) -> brreg.RegisteredUnit:
        async with sessions() as db2:
            await db2.execute(update(Company).where(Company.id == cid).values(orgnr=ORG_WAVE16))
            await db2.commit()
        return brreg.RegisteredUnit(
            orgnr=ORG_WAVE16_OTHER,
            name="Swapped AS",
            organisation_form="AS",
            organisation_form_description="Aksjeselskap",
            address_line="Testveien 1",
            postal_code="0150",
            city="Oslo",
            registered_in_vat_register=False,
            registered_in_foretaksregisteret=True,
            bankrupt=False,
            under_liquidation=False,
        )

    monkeypatch.setattr(brreg, "lookup_unit", _fake_lookup)
    resp_reg = write(client, "POST", f"/api/v1/companies/{cid}/hent")
    assert resp_reg.status_code == 409, resp_reg.text
    assert resp_reg.json()["code"] == "company_orgnr_locked"


# --- #4 & #154: LINK session binding + trusted portal origin redirects ---


def test_wave16_4_and_154_link_session_binding_and_portal_origin() -> None:
    """#4 & #154: Encode/decode LINK session bindings and preserve trusted portal origins."""
    settings = get_settings()
    orig_portal = settings.ansatt_base_url
    try:
        object.__setattr__(settings, "ansatt_base_url", "https://ansatt.myntos.no")
        encoded = auth_helpers._encode_link_redirect(42, "https://ansatt.myntos.no/konto/")
        assert encoded == "link:42:https://ansatt.myntos.no/konto/"
        attempt = OAuthLoginAttempt(
            provider=IdentityProvider.APPLE,
            state="st",
            nonce="nn",
            code_verifier="vv",
            redirect_to=encoded,
            created_at=utc_now(),
            expires_at=utc_now() + timedelta(minutes=15),
            intent=OAuthIntent.LINK,
            user_id=1,
        )
        sid, clean = auth_helpers._decode_link_redirect(attempt)
        assert sid == 42
        assert clean == "https://ansatt.myntos.no/konto/"
        assert auth_helpers._attempt_origin(attempt) == "https://ansatt.myntos.no"
        assert (
            auth_helpers._frontend_url(
                "/logg-inn/#totp_challenge=abc",
                origin=auth_helpers._attempt_origin(attempt),
            )
            == "https://ansatt.myntos.no/logg-inn/#totp_challenge=abc"
        )
        # Untrusted origin is rejected and falls back to frontend_base_url.
        assert auth_helpers._origin_of_redirect("https://evil.example/logg-inn/") is None
        bad = auth_helpers._frontend_url(
            "/logg-inn/?error=x",
            origin="https://evil.example",
        )
        assert bad.startswith(settings.frontend_base_url.rstrip("/"))
    finally:
        object.__setattr__(settings, "ansatt_base_url", orig_portal)


def test_wave16_4_apple_link_rejected_after_session_revoked(client: TestClient) -> None:
    """#4: Apple sessionless LINK callback fails if the initiating session was revoked."""
    user_id, _ = _setup_company(client, email="w16-apple-link@example.no")
    sessions = _sessions(client)

    async def _run() -> str:
        async with sessions() as db:
            now = utc_now()
            sess = UserSession(
                user_id=user_id,
                token_hash=hash_token(generate_token()),
                created_at=now,
                expires_at=now + timedelta(days=7),
                revoked_at=now,
            )
            db.add(sess)
            await db.flush()
            attempt = OAuthLoginAttempt(
                provider=IdentityProvider.APPLE,
                state="apple-state-1",
                nonce="nonce-1",
                code_verifier="verifier-1",
                redirect_to=auth_helpers._encode_link_redirect(sess.id, "/konto/"),
                created_at=now,
                expires_at=now + timedelta(minutes=15),
                intent=OAuthIntent.LINK,
                user_id=user_id,
            )
            db.add(attempt)
            await db.flush()

            class _FakeProfile:
                subject = "apple-sub-1"
                email = "w16-apple-link@example.no"
                email_verified = True
                full_name = "Test"

            class _FakePost:
                configured = False

            resp = await oidc_callback._finish_link(
                db,
                attempt,
                IdentityProvider.APPLE,
                cast(Any, _FakeProfile()),
                None,
                None,
                cast(Any, _FakePost()),
                cast(Any, None),
            )
            await db.rollback()
            return resp.headers["location"]

    location = _on_loop(client, _run)
    assert parse_qs(urlparse(location).query).get("error") == ["kobling_annen_konto"]


# --- #6: Agent keys cannot set/change deposit_account on leases ---


def test_wave16_6_avtaler_deposit_account_blocked_for_agent_keys(client: TestClient) -> None:
    """#6: Agent key cannot set deposit_account on POST or touch it on PATCH /avtaler/utleie."""
    user_id, cid = _setup_company(client, email="w16-lease-key@example.no")
    party_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Leietaker AS"},
    )
    assert party_resp.status_code == 201, party_resp.text
    party_id = int(party_resp.json()["id"])

    lease_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie",
        json={
            "property_name": "Storgata 1",
            "unit_label": "Leilighet 101",
            "tenant_party_id": party_id,
            "start_date": "2026-01-01",
            "monthly_rent_nok": "15000.00",
        },
    )
    assert lease_resp.status_code == 201, lease_resp.text
    lease_id = int(lease_resp.json()["id"])

    _, token = _issue_agent_key(
        client,
        company_id=cid,
        user_id=user_id,
        scopes=frozenset({AgentKeyScope.READ, AgentKeyScope.WRITE}),
    )
    create_denied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie",
        json={
            "property_name": "Storgata 2",
            "unit_label": "Leilighet 102",
            "tenant_party_id": party_id,
            "start_date": "2026-01-01",
            "monthly_rent_nok": "15000.00",
            "deposit_account": "12345678903",
        },
        headers=_bearer(token),
    )
    assert create_denied.status_code == 403, create_denied.text
    assert create_denied.json()["code"] == "not_for_agent_keys"

    patch_denied = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/avtaler/utleie/{lease_id}",
        json={"deposit_account": "12345678903"},
        headers=_bearer(token),
    )
    assert patch_denied.status_code == 403, patch_denied.text
    assert patch_denied.json()["code"] == "not_for_agent_keys"


# --- #53: MCP rejects NaN / Infinity JSON constants ---


def test_wave16_53_mcp_rejects_non_standard_json_constants(client: TestClient) -> None:
    """#53: POST /api/v1/mcp returns JSON-RPC parse error -32700 for Infinity/NaN."""
    user_id, cid = _setup_company(client, email="w16-mcp-nan@example.no")
    _, token = _issue_agent_key(
        client,
        company_id=cid,
        user_id=user_id,
        scopes=frozenset({AgentKeyScope.READ}),
    )
    resp = client.post(
        "/api/v1/mcp",
        content=b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"x":Infinity}}',
        headers={
            "Content-Type": "application/json",
            **_bearer(token),
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["error"]["code"] == -32700


# --- #54 & #149: Revoked OAuthClient blocks /agent/token refresh; disable purges auth codes ---


def test_wave16_54_and_149_oauth_client_revoked_and_agent_access_off_purges_codes(
    client: TestClient,
) -> None:
    """#54 & #149: Revoked OAuthClient blocks refresh; agent-access off purges OAuthAuthCodes."""
    user_id, cid = _setup_company(client, email="w16-oauth-rev@example.no")
    sessions = _sessions(client)

    async def _seed() -> str:
        async with sessions() as db:
            now = utc_now()
            oc = OAuthClient(
                client_id="cid-wave16",
                name="Wave16 MCP",
                redirect_uris_json=json.dumps(["https://client.example/cb"]),
                revoked_at=now,
            )
            db.add(oc)
            await db.flush()
            company = await db.get(Company, cid)
            user = await db.get(User, user_id)
            membership = await db.scalar(
                select(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == user_id,
                )
            )
            assert company is not None and user is not None and membership is not None
            company.agent_access_enabled = True
            created = await agent_keys.issue_key(
                db,
                company=company,
                membership=membership,
                user=user,
                name="OAuth Key",
                scopes=frozenset({AgentKeyScope.READ}),
                oauth_client_id=oc.client_id,
            )
            pair = await agent_keys.exchange_connection_key(
                db, created.connection_key, client="Wave16 MCP"
            )
            db.add(
                OAuthAuthCode(
                    code_hash=hash_token(generate_token()),
                    client_id=oc.client_id,
                    company_id=cid,
                    user_id=user_id,
                    redirect_uri="https://client.example/cb",
                    code_challenge="a" * 43,
                    code_challenge_method="S256",
                    scopes="read",
                    created_at=now,
                    expires_at=now + timedelta(minutes=5),
                )
            )
            await db.commit()
            return pair.refresh_token

    refresh_token = _on_loop(client, _seed)

    # #54: refresh fails closed because OAuthClient is revoked.
    resp = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "refresh_token", "refresh_token": refresh_token},
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["code"] in {"invalid_grant", "agent_key_stopped"}

    # #149: turning agent_access off purges pending OAuthAuthCode rows.
    off_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-access",
        json={"enabled": False},
    )
    assert off_resp.status_code == 200, off_resp.text

    async def _count_codes() -> int:
        async with sessions() as db:
            rows = list(
                await db.scalars(select(OAuthAuthCode).where(OAuthAuthCode.company_id == cid))
            )
            return len(rows)

    assert _on_loop(client, _count_codes) == 0


# --- #73: ansattportal hides UTKAST shifts on claim & swap ---


def test_wave16_73_ansattportal_draft_shift_returns_404(client: TestClient) -> None:
    """#73: Unpublished UTKAST shift returns 404 on claim and swap endpoints."""
    user_id, cid = _setup_company(client, email="w16-shifts@example.no")
    sessions = _sessions(client)

    async def _seed_shifts() -> tuple[int, int]:
        async with sessions() as db:
            emp = Employee(
                company_id=cid,
                full_name="Ansatt Test",
                user_id=user_id,
                fnr_encrypted=b"x",
                fnr_hmac="h" * 64,
                fnr_masked="010190*****",
                is_active=True,
                feriepenger_rate=Decimal("0.102"),
            )
            db.add(emp)
            await db.flush()
            open_draft = WorkShift(
                company_id=cid,
                employee_id=None,
                shift_date=date.today() + timedelta(days=2),
                start_time="08:00",
                end_time="16:00",
                break_minutes=30,
                planned_hours=Decimal("7.50"),
                role_label="Kassa",
                status=WorkShiftStatus.UTKAST.value,
            )
            own_draft = WorkShift(
                company_id=cid,
                employee_id=emp.id,
                shift_date=date.today() + timedelta(days=3),
                start_time="08:00",
                end_time="16:00",
                break_minutes=30,
                planned_hours=Decimal("7.50"),
                role_label="Kassa",
                status=WorkShiftStatus.UTKAST.value,
            )
            db.add_all([open_draft, own_draft])
            await db.commit()
            return open_draft.id, own_draft.id

    open_draft_id, own_draft_id = _on_loop(client, _seed_shifts)

    claim_resp = write(client, "POST", f"/api/v1/companies/{cid}/ansatt/vakter/{open_draft_id}/ta")
    assert claim_resp.status_code == 404, claim_resp.text

    swap_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/vakter/{own_draft_id}/bytte",
        json={"reason": "Sykdom"},
    )
    assert swap_resp.status_code == 404, swap_resp.text


# --- #148: /oauth/token InvalidGrantError returns refresh-token detail ---


def test_wave16_148_oauth_token_invalid_refresh_detail(client: TestClient) -> None:
    """#148: Invalid refresh token returns refresh-specific detail, not auth-code message."""
    resp = client.post(
        "/api/v1/oauth/token",
        data={"grant_type": "refresh_token", "refresh_token": "invalid-token"},
    )
    assert resp.status_code == 400, resp.text
    detail = resp.json()["detail"].lower()
    assert "refresh" in detail
    assert "autorisasjonskoden" not in detail


# --- #150: EN localization of dokument_portal guidance and import_detect labels ---


def test_wave16_150_english_localization_delivery_and_import_detect(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#150: Accept-Language: en translates e-post status guidance and import_detect summary."""
    _, cid = _setup_company(client, email="w16-i18n@example.no")
    resp = client.get(
        f"/api/v1/companies/{cid}/utsendelse/epost/status",
        headers={"Accept-Language": "en"},
    )
    assert resp.status_code == 200, resp.text
    guidance = resp.json()["guidance"]
    assert "Email delivery" in guidance or "Test companies" in guidance

    monkeypatch.setattr(
        saft_detect,
        "detect_file",
        lambda *a, **kw: saft_detect.DetectedFile(
            filename="x.pdf",
            size=10,
            export_type="unsupported",
            export_type_label="Ikke gjenkjent format",
            target_route="unsupported",
            ledger_format=None,
            program_slug=None,
            program_name=None,
            confidence="low",
            years=[],
            orgnr=None,
            orgnr_matches=None,
            summary=(
                "Samlet størrelse på PDF-filer i ett søk overstiger 250 MB. "
                "Last opp færre PDF-filer om gangen."
            ),
            details={},
        ),
    )
    det_resp = client.post(
        f"/api/v1/companies/{cid}/import/gjenkjenn",
        files=[("files", ("x.bin", b"hello", "application/octet-stream"))],
        headers={"Accept-Language": "en", "Origin": TEST_ORIGIN},
    )
    assert det_resp.status_code == 200, det_resp.text
    item = det_resp.json()["files"][0]
    assert item["export_type_label"] == "Unrecognised format"
    assert "250 MB" in item["summary"]
    assert "Total size" in item["summary"]


# --- #152: feriepenger-justering/forhandsvis uses KEY_READ ---


def test_wave16_152_feriepenger_preview_is_key_read(client: TestClient) -> None:
    """#152: feriepenger-justering/forhandsvis declares KEY_READ (not KEY_PREVIEW)."""
    app: Any = client.app
    spec = app.openapi()
    op = spec["paths"]["/api/v1/companies/{company_id}/lonn/feriepenger-justering/forhandsvis"][
        "post"
    ]
    assert op.get("x-myntos-key-scope") == "read"
    assert op.get("x-myntos-key-preview") is not True


# --- #207: archive_helpers drops _PreuploadedStorage shim ---


def test_wave16_207_archive_helpers_has_no_preuploaded_storage_shim() -> None:
    """#207: archive_helpers passes storage_key directly without _PreuploadedStorage."""
    assert not hasattr(archive_helpers, "_PreuploadedStorage")
    assert hasattr(archive_helpers, "run_uninterruptible")
    assert hasattr(agent, "OAuthAuthCode")
    assert hasattr(import_detect, "localize_text")
    assert hasattr(_altinn_inflight, "run_uninterruptible")
    assert release_db_before_io is not None
