"""Regression tests for be-amelding audit pass 2 findings.

Covers:
1. Post-I/O live authorization re-verification (User, UserSession, AgentKey,
   CompanyMembership role, CompanySecurityPolicy mandatory 2FA, open non-test
   Company, unchanged orgnr) and canonical ``User -> Company FOR NO KEY UPDATE``
   locking across ``submit`` (both post-Maskinporten and post-R2-upload),
   ``poll_a03_feedback`` (including Dialogporten pending branch & orphan blob
   cleanup), ``get_submission_xml`` (unmasked fnr PII gate),
   ``fetch_and_reconcile_a07``, ``import_a07_from_skatteetaten`` (including
   ``dry_run=True``), and ``import_a07_from_file`` (PDF subprocess isolation).
2. PostgreSQL ``int32`` (``1..2_147_483_647``) bounds in both service lookups
   (``get_submission``, ``withdraw_filed_elsewhere``,
   ``render_sammenstilling_for_employee``) and FastAPI route path parameters.
3. A07 import PII leak fix (unvalidated 11-digit fnr in ``virksomhet_orgnr``
   never returned in ``A07ImportResult`` and scrubbed in orgnr mismatch errors),
   A07 row-bomb DoS cap, and NUL/C0/fnr scrubbing in A03/A07 DB fields.
4. Huge-exponent (``Decimal("0E+30")``, ``Decimal("1E+30")``) & non-finite
   ``Decimal`` guards across ``elsewhere``, ``xmlwriter``, ``jsonwriter``,
   ``reconcile``, and ``a07_import``.
5. Whitespace/newline ``occupation_code`` validation in ``builder``,
   ``xmlwriter``, ``jsonwriter``, and ``a07_import``, closed-company refusal in
   ``withdraw_filed_elsewhere`` / ``sync_elsewhere_from_a07_months``, and
   boolean-as-int month/year rejection.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from myntos.amelding import (
    a07_import,
    builder,
    elsewhere,
    jsonwriter,
    reconcile,
    sammenstilling,
    service,
    xmlwriter,
)
from myntos.amelding._post_io import MAX_PG_INT32, AmeldingPostIoCaller
from myntos.amelding.errors import (
    AmeldingNotFoundError,
    AmeldingNotReadyError,
    InvalidAmeldingDataError,
)
from myntos.amelding.models import AmeldingReconciliation, AmeldingStatus, AmeldingSubmission
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.db.base import Base
from myntos.db.models import load_all_core_models
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.bilag import text as bilag_text
from myntos.domain.identity.access import Permission
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AgentKeyStoppedError,
    NotForAgentKeysError,
    PermissionDeniedError,
    TwoFactorRequiredError,
)
from myntos.domain.identity.models import (
    AgentKey,
    CompanyMembership,
    Organization,
    OrganizationRole,
    User,
    UserSession,
)
from myntos.domain.ledger.models import Company
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.integrations.altinn import dialogporten
from myntos.integrations.skatteetaten import amelding as ske_amelding
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import write
from tests.test_amelding import _seed_employer_with_posted_run
from tests.test_audit_be_amelding_pass1 import (
    COMPANY_ORGNR,
    TENOR_FNR_1,
    UNDERENHET_ORGNR,
    _make_writer_payload,
)


async def _open_db(tmp_path: Path) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    load_all_core_models()
    db_file = tmp_path / "audit_amelding_pass2.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    install_sqlite_savepoint_support(engine)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _seed_actor_context(
    db: AsyncSession,
    *,
    settings: Settings,
) -> tuple[Company, User, CompanyMembership, UserSession, AmeldingPostIoCaller]:
    now = utc_now()
    user = User(
        email=f"audit-p2-{uuid.uuid4().hex[:8]}@example.no",
        full_name="Audit Bruker",
        password_hash="x",
        is_active=True,
    )
    db.add(user)
    org = Organization(name="Audit Org P2", slug=f"audit-org-p2-{uuid.uuid4().hex[:6]}")
    db.add(org)
    await db.flush()
    company = Company(
        organization_id=org.id,
        name="Audit Pass2 AS",
        orgnr=COMPANY_ORGNR,
        agent_access_enabled=True,
    )
    db.add(company)
    await db.flush()
    membership = CompanyMembership(
        company_id=company.id,
        user_id=user.id,
        role=OrganizationRole.OWNER,
    )
    db.add(membership)
    session = UserSession(
        user_id=user.id,
        token_hash=uuid.uuid4().hex + uuid.uuid4().hex,
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(days=7),
    )
    db.add(session)
    await db.flush()
    await lonn_service.upsert_settings(
        db,
        company=company,
        underenhet_orgnr=UNDERENHET_ORGNR,
        aga_zone="1",
        user_id=user.id,
    )
    emp = await lonn_service.create_employee(
        db,
        company=company,
        full_name="Kari Audit",
        fnr=TENOR_FNR_1,
        settings=settings,
    )
    await lonn_service.create_employment(
        db,
        company=company,
        employee_id=emp.id,
        start_date=date(2026, 1, 1),
        monthly_salary=Decimal("50000.00"),
        arbeidsforhold_id="AF-P2-1",
        occupation_code="2512104",
    )
    await db.flush()
    caller = AmeldingPostIoCaller(
        membership_id=membership.id,
        user_id=user.id,
        session_id=session.id,
        required_permission=Permission.LEDGER_WRITE,
    )
    return company, user, membership, session, caller


# --- Finding 1: Post-I/O live auth/session/key/membership/2FA/closed re-verification ----


@pytest.mark.anyio
async def test_submit_reverify_blocks_revoked_session_2fa_demotion_key_and_mid_r2_revoke(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """submit refuses revoked sessions, mid-flight 2FA, demotion, revoked keys, and R2 revoke."""
    key = Fernet.generate_key().decode("ascii")
    cfg = Settings(
        payroll_pii_encryption_key=key,
        maskinporten_client_id="mp-p2",
        maskinporten_jwk="{}",
        skatteetaten_amelding_api_base_url="https://amelding.test",
    )
    storage = LocalDocumentStorage(tmp_path / "blobs")
    engine, factory = await _open_db(tmp_path)
    try:
        async with factory() as db:
            co, user, mem, sess, caller = await _seed_actor_context(db, settings=cfg)
            await db.commit()
            co_id, user_id, mem_id, sess_id = co.id, user.id, mem.id, sess.id

            async def _approved(*_a: Any, **_kw: Any) -> Any:
                return SimpleNamespace(external_ref="sys-p2")

            submit_calls = 0

            async def _fake_submit(*_a: Any, **_kw: Any) -> ske_amelding.AmeldingSubmitReceipt:
                nonlocal submit_calls
                submit_calls += 1
                return ske_amelding.AmeldingSubmitReceipt(
                    forsendelses_id="f-p2",
                    dialog_id=str(uuid.uuid4()),
                    status=AmeldingStatus.SENDT.value,
                )

            monkeypatch.setattr(systemuser_service, "approved_for_resource", _approved)
            monkeypatch.setattr(ske_amelding, "submit_amelding", _fake_submit)

            # 1a. Session revoked during Maskinporten token call -> 401, no UTKAST or send.
            class _RevokeSessionTok:
                async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
                    async with factory() as other_db:
                        s_row = await other_db.scalar(
                            select(UserSession).where(UserSession.id == sess_id)
                        )
                        assert s_row is not None
                        s_row.revoked_at = utc_now()
                        await other_db.commit()
                    return "tok-revoked"

            monkeypatch.setattr(service, "get_token_provider", _RevokeSessionTok)
            with pytest.raises(HTTPException) as exc_401:
                await service.submit(
                    db,
                    storage,
                    company=co,
                    year=2026,
                    month=3,
                    user_id=user_id,
                    settings=cfg,
                    caller_access=caller,
                )
            assert exc_401.value.status_code == 401
            assert submit_calls == 0

            # Restore session and test mandatory 2FA enabled during Maskinporten call.
            async with factory() as fix_db:
                s_row = await fix_db.scalar(select(UserSession).where(UserSession.id == sess_id))
                assert s_row is not None
                s_row.revoked_at = None
                await fix_db.commit()

            class _Enable2FaTok:
                async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
                    async with factory() as other_db:
                        other_db.add(
                            CompanySecurityPolicy(
                                company_id=co_id,
                                require_2fa_all=True,
                                require_2fa_accountants=True,
                                updated_at=utc_now(),
                            )
                        )
                        await other_db.commit()
                    return "tok-2fa"

            monkeypatch.setattr(service, "get_token_provider", _Enable2FaTok)
            with pytest.raises(TwoFactorRequiredError):
                await service.submit(
                    db,
                    storage,
                    company=co,
                    year=2026,
                    month=3,
                    user_id=user_id,
                    settings=cfg,
                    caller_access=caller,
                )
            assert submit_calls == 0

            # Disable 2FA policy and test member demoted to VIEWER during Maskinporten call.
            async with factory() as fix_db:
                pol = await fix_db.scalar(
                    select(CompanySecurityPolicy).where(CompanySecurityPolicy.company_id == co_id)
                )
                assert pol is not None
                pol.require_2fa_all = False
                pol.require_2fa_accountants = False
                await fix_db.commit()

            class _DemoteTok:
                async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
                    async with factory() as other_db:
                        m_row = await other_db.scalar(
                            select(CompanyMembership).where(CompanyMembership.id == mem_id)
                        )
                        assert m_row is not None
                        m_row.role = OrganizationRole.VIEWER
                        await other_db.commit()
                    return "tok-demote"

            monkeypatch.setattr(service, "get_token_provider", _DemoteTok)
            with pytest.raises(PermissionDeniedError):
                await service.submit(
                    db,
                    storage,
                    company=co,
                    year=2026,
                    month=3,
                    user_id=user_id,
                    settings=cfg,
                    caller_access=caller,
                )
            assert submit_calls == 0

            # Restore OWNER and test agent key revoked mid-flight.
            async with factory() as fix_db:
                m_row = await fix_db.scalar(
                    select(CompanyMembership).where(CompanyMembership.id == mem_id)
                )
                assert m_row is not None
                m_row.role = OrganizationRole.OWNER
                now_ak = utc_now()
                ak = AgentKey(
                    company_id=co_id,
                    user_id=user_id,
                    name="Key P2",
                    scopes="read write post",
                    approval_scopes="",
                    connection_key_hash=uuid.uuid4().hex + uuid.uuid4().hex,
                    connection_key_expires_at=now_ak + timedelta(hours=1),
                    created_at=now_ak,
                    expires_at=now_ak + timedelta(days=365),
                )
                fix_db.add(ak)
                await fix_db.commit()
                ak_id = ak.id

            key_caller = AmeldingPostIoCaller(
                membership_id=mem_id,
                user_id=user_id,
                agent_key_id=ak_id,
                required_permission=Permission.LEDGER_WRITE,
            )

            class _RevokeKeyTok:
                async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
                    async with factory() as other_db:
                        k_row = await other_db.scalar(select(AgentKey).where(AgentKey.id == ak_id))
                        assert k_row is not None
                        k_row.revoked_at = utc_now()
                        await other_db.commit()
                    return "tok-key-revoked"

            monkeypatch.setattr(service, "get_token_provider", _RevokeKeyTok)
            with pytest.raises(AgentKeyStoppedError):
                await service.submit(
                    db,
                    storage,
                    company=co,
                    year=2026,
                    month=3,
                    user_id=user_id,
                    settings=cfg,
                    caller_access=key_caller,
                )
            assert submit_calls == 0

            # 1b. Session revoked during R2 XML upload (post-UTKAST, pre-Skatteetaten POST)
            #     -> aborts before submit_amelding, resets UTKAST row, and deletes orphan XML blob.
            class _OkTok:
                async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
                    return "tok-ok"

            monkeypatch.setattr(service, "get_token_provider", _OkTok)
            saved_keys: list[str] = []
            orig_save = storage.save

            async def _revoking_save(*args: Any, **kwargs: Any) -> str:
                saved = await orig_save(*args, **kwargs)
                saved_keys.append(saved)
                async with factory() as other_db:
                    s_row = await other_db.scalar(
                        select(UserSession).where(UserSession.id == sess_id)
                    )
                    assert s_row is not None
                    s_row.revoked_at = utc_now()
                    await other_db.commit()
                return saved

            monkeypatch.setattr(storage, "save", _revoking_save)
            with pytest.raises(HTTPException) as exc_r2:
                await service.submit(
                    db,
                    storage,
                    company=co,
                    year=2026,
                    month=3,
                    user_id=user_id,
                    settings=cfg,
                    caller_access=caller,
                )
            assert exc_r2.value.status_code == 401
            assert submit_calls == 0
            assert len(saved_keys) == 1
            # Uploaded XML blob with plaintext fnr MUST be cleaned up, and UTKAST reset.
            assert not (tmp_path / "blobs" / saved_keys[0]).exists()
            rows = list(
                await db.scalars(
                    select(AmeldingSubmission).where(AmeldingSubmission.company_id == co_id)
                )
            )
            assert len(rows) == 1
            assert rows[0].status == AmeldingStatus.FEILET.value
            assert rows[0].submitted_at is None
            assert rows[0].a02_xml_storage_key is None
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_poll_a03_and_get_submission_xml_enforce_post_io_guards_and_sanitization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """poll_a03 refuses closed/revoked callers (cleaning blobs); xml refuses post-I/O revoke."""
    key = Fernet.generate_key().decode("ascii")
    cfg = Settings(
        payroll_pii_encryption_key=key,
        maskinporten_client_id="mp-p2",
        maskinporten_jwk="{}",
        skatteetaten_amelding_api_base_url="https://amelding.test",
    )
    storage = LocalDocumentStorage(tmp_path / "blobs")
    engine, factory = await _open_db(tmp_path)
    try:
        async with factory() as db:
            co, user, mem, sess, caller = await _seed_actor_context(db, settings=cfg)
            xml_key = await storage.save(
                content=f"<melding>{TENOR_FNR_1}</melding>".encode(),
                filename="amelding.xml",
                content_type="application/xml",
            )
            sub = AmeldingSubmission(
                company_id=co.id,
                year=2026,
                month=3,
                period="2026-03",
                status=AmeldingStatus.SENDT.value,
                idempotency_key=str(uuid.uuid4()),
                forsendelses_id="f-p2-a03",
                dialog_id="019c27bc-1111-7222-8333-444444444444",
                opplysningspliktig_orgnr=COMPANY_ORGNR,
                virksomhet_orgnr=UNDERENHET_ORGNR,
                a02_xml_storage_key=xml_key,
            )
            db.add(sub)
            await db.commit()
            co_id, user_id, sess_id, sub_id = co.id, user.id, sess.id, sub.id

            # 1. get_submission_xml refuses agent key caller and post-I/O user deactivation.
            agent_caller = AmeldingPostIoCaller(
                membership_id=mem.id,
                user_id=user_id,
                agent_key_id=1,
                human_only=True,
            )
            with pytest.raises(NotForAgentKeysError):
                await service.get_submission_xml(
                    db, storage, company=co, amelding_id=sub_id, caller_access=agent_caller
                )

            orig_load = storage.load

            async def _deactivating_load(k: str) -> bytes:
                data = await orig_load(k)
                async with factory() as other_db:
                    u_row = await other_db.scalar(select(User).where(User.id == user_id))
                    assert u_row is not None
                    u_row.is_active = False
                    await other_db.commit()
                return data

            monkeypatch.setattr(storage, "load", _deactivating_load)
            human_caller = AmeldingPostIoCaller(
                membership_id=mem.id,
                user_id=user_id,
                session_id=sess_id,
                human_only=True,
            )
            with pytest.raises(AccountDisabledError):
                await service.get_submission_xml(
                    db, storage, company=co, amelding_id=sub_id, caller_access=human_caller
                )

            # Re-activate user for A03 poll checks.
            async with factory() as fix_db:
                u_row = await fix_db.scalar(select(User).where(User.id == user_id))
                assert u_row is not None
                u_row.is_active = True
                await fix_db.commit()

            async def _approved(*_a: Any, **_kw: Any) -> Any:
                return SimpleNamespace(external_ref="sys-p2")

            class _OkTok:
                async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
                    return "tok-ok"

            monkeypatch.setattr(systemuser_service, "approved_for_resource", _approved)
            monkeypatch.setattr(service, "get_token_provider", _OkTok)

            # 2. Dialogporten pending (not has_feedback) branch checks live session post-I/O.
            async def _pending_dialog_revoking_session(*_a: Any, **_kw: Any) -> Any:
                async with factory() as other_db:
                    s_row = await other_db.scalar(
                        select(UserSession).where(UserSession.id == sess_id)
                    )
                    assert s_row is not None
                    s_row.revoked_at = utc_now()
                    await other_db.commit()
                return SimpleNamespace(
                    party=f"urn:altinn:organization:identifier-no:{COMPANY_ORGNR}",
                    transmissions=(),
                )

            monkeypatch.setattr(dialogporten, "get_dialog", _pending_dialog_revoking_session)
            with pytest.raises(HTTPException) as exc_dp:
                await service.poll_a03_feedback(
                    db,
                    storage,
                    company=co,
                    amelding_id=sub_id,
                    settings=cfg,
                    caller_access=caller,
                )
            assert exc_dp.value.status_code == 401

            # Restore session; test NUL/fnr sanitization on A03 persistence.
            async with factory() as fix_db:
                s_row = await fix_db.scalar(select(UserSession).where(UserSession.id == sess_id))
                assert s_row is not None
                s_row.revoked_at = None
                await fix_db.commit()

            async def _accepted_dialog(*_a: Any, **_kw: Any) -> Any:
                return SimpleNamespace(
                    party=f"urn:altinn:organization:identifier-no:{COMPANY_ORGNR}",
                    transmissions=(
                        SimpleNamespace(
                            id="019e1687-1111-7222-8333-666666666666",
                            related_transmission_id="f-p2-a03",
                            type="Rejection",
                            created_at=utc_now(),
                            attachments=(),
                        ),
                    ),
                )

            async def _dirty_a03(*_a: Any, **_kw: Any) -> ske_amelding.A03Feedback:
                return ske_amelding.A03Feedback(
                    forsendelses_id="f-p2-a03",
                    status=AmeldingStatus.AVVIST.value,
                    status_code=f"avvist\x00 {TENOR_FNR_1}",
                    payment=ske_amelding.A03PaymentInfo(kontonummer="76940524802\x00"),
                    messages=(
                        {
                            "alvorlighetsgrad": "avvisning\x00",
                            "kode": "F1\x00",
                            "beskrivelse": f"Feil\x00 på {TENOR_FNR_1}",
                        },
                    ),
                    raw_bytes=b'{"status":"avvist"}',
                )

            monkeypatch.setattr(dialogporten, "get_dialog", _accepted_dialog)
            monkeypatch.setattr(ske_amelding, "fetch_a03_feedback", _dirty_a03)
            updated = await service.poll_a03_feedback(
                db, storage, company=co, amelding_id=sub_id, settings=cfg, caller_access=caller
            )
            assert updated.status == AmeldingStatus.AVVIST.value
            assert "\x00" not in (updated.a03_status_code or "")
            assert TENOR_FNR_1 not in (updated.a03_status_code or "")
            assert "\x00" not in (updated.error_message or "")
            assert TENOR_FNR_1 not in (updated.error_message or "")
            assert updated.betaling_kontonummer == "76940524802"
            assert updated.a03_messages is not None
            assert "\x00" not in updated.a03_messages[0]["beskrivelse"]
            assert TENOR_FNR_1 not in updated.a03_messages[0]["beskrivelse"]

            # 3. Company closed during A03 fetch fails closed (404) & cleans up orphan A03 blob.
            a03_saved: list[str] = []
            orig_save = storage.save

            async def _closing_a03_save(*args: Any, **kwargs: Any) -> str:
                saved = await orig_save(*args, **kwargs)
                a03_saved.append(saved)
                async with factory() as other_db:
                    c_row = await other_db.scalar(select(Company).where(Company.id == co_id))
                    assert c_row is not None
                    c_row.closed_at = utc_now()
                    await other_db.commit()
                return saved

            monkeypatch.setattr(storage, "save", _closing_a03_save)
            with pytest.raises(AmeldingNotFoundError):
                await service.poll_a03_feedback(
                    db, storage, company=co, amelding_id=sub_id, settings=cfg, caller_access=caller
                )
            assert len(a03_saved) == 1
            assert not (tmp_path / "blobs" / a03_saved[0]).exists()
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_a07_reconcile_and_import_enforce_post_io_guards_including_dry_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """fetch_and_reconcile_a07 and import_a07 (incl. dry_run and PDF) enforce post-I/O checks."""
    key = Fernet.generate_key().decode("ascii")
    cfg = Settings(
        payroll_pii_encryption_key=key,
        maskinporten_client_id="mp-p2",
        maskinporten_jwk="{}",
        skatteetaten_amelding_api_base_url="https://amelding.test",
    )
    engine, factory = await _open_db(tmp_path)
    try:
        async with factory() as db:
            co, user, _mem, sess, caller = await _seed_actor_context(db, settings=cfg)
            await db.commit()
            co_id, user_id, sess_id = co.id, user.id, sess.id

            async def _approved(*_a: Any, **_kw: Any) -> Any:
                return SimpleNamespace(external_ref="sys-p2")

            class _OkTok:
                async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
                    return "tok-ok"

            monkeypatch.setattr(systemuser_service, "approved_for_resource", _approved)
            monkeypatch.setattr(service, "get_token_provider", _OkTok)
            monkeypatch.setattr(a07_import, "get_token_provider", _OkTok)

            # 1. fetch_and_reconcile_a07 sanitizes NUL/fnr in reference & sync note.
            async def _a07_dirty_ref(*_a: Any, **_kw: Any) -> ske_amelding.A07Report:
                return ske_amelding.A07Report(
                    reference=f"A07\x00-{TENOR_FNR_1}",
                    sum_gross=Decimal("0.00"),
                    sum_forskuddstrekk=Decimal("0.00"),
                    sum_aga=Decimal("0.00"),
                    sum_aga_basis=Decimal("0.00"),
                    months=(
                        ske_amelding.A07MonthlyRow(
                            period="2026-01",
                            gross=Decimal("0.00"),
                            forskuddstrekk=Decimal("0.00"),
                            aga=Decimal("0.00"),
                            aga_basis=Decimal("0.00"),
                        ),
                    ),
                    raw={},
                )

            monkeypatch.setattr(ske_amelding, "fetch_a07_reconciliation", _a07_dirty_ref)
            _, rec_row, synced = await service.fetch_and_reconcile_a07(
                db,
                company=co,
                year=2026,
                month_from=1,
                month_to=1,
                user_id=user_id,
                settings=cfg,
                today=date(2026, 4, 10),
                caller_access=caller,
            )
            assert "\x00" not in (rec_row.a07_reference or "")
            assert TENOR_FNR_1 not in (rec_row.a07_reference or "")
            assert len(synced) == 1
            assert "\x00" not in (synced[0].filed_elsewhere_note or "")
            assert TENOR_FNR_1 not in (synced[0].filed_elsewhere_note or "")
            await db.commit()

            # 2. import_a07_from_skatteetaten(dry_run=True) refuses session revoked mid-fetch.
            async def _a07_detailed_revoking(
                *_a: Any, **_kw: Any
            ) -> ske_amelding.A07DetailedReport:
                async with factory() as other_db:
                    s_row = await other_db.scalar(
                        select(UserSession).where(UserSession.id == sess_id)
                    )
                    assert s_row is not None
                    s_row.revoked_at = utc_now()
                    await other_db.commit()
                return ske_amelding.A07DetailedReport(
                    reference="A07-DRY",
                    opplysningspliktig_orgnr=COMPANY_ORGNR,
                    virksomhet_orgnr=UNDERENHET_ORGNR,
                    aga_zone="1",
                    year=2026,
                    month_from=1,
                    month_to=3,
                    sum_gross=Decimal("0.00"),
                    sum_forskuddstrekk=Decimal("0.00"),
                    sum_aga=Decimal("0.00"),
                    sum_aga_basis=Decimal("0.00"),
                    recipients=(),
                    months=(),
                    safe_raw={},
                )

            monkeypatch.setattr(ske_amelding, "fetch_a07_detailed", _a07_detailed_revoking)
            with pytest.raises(HTTPException) as exc_dry:
                await a07_import.import_a07_from_skatteetaten(
                    db,
                    company=co,
                    year=2026,
                    month_from=1,
                    month_to=3,
                    dry_run=True,
                    user_id=user_id,
                    settings=cfg,
                    caller_access=caller,
                )
            assert exc_dry.value.status_code == 401

            # 3. import_a07_from_file (PDF, dry_run=True) refuses orgnr changed mid-subprocess.
            async with factory() as fix_db:
                s_row = await fix_db.scalar(select(UserSession).where(UserSession.id == sess_id))
                assert s_row is not None
                s_row.revoked_at = None
                await fix_db.commit()

            async def _mutating_pdf_extract(*_a: Any, **_kw: Any) -> bilag_text.ExtractedText:
                async with factory() as other_db:
                    c_row = await other_db.scalar(select(Company).where(Company.id == co_id))
                    assert c_row is not None
                    c_row.orgnr = "915933149"
                    await other_db.commit()
                return bilag_text.ExtractedText(
                    text=(
                        f"A-melding oppsummering\nOrg.nr: {COMPANY_ORGNR}\n"
                        "Kalendermåned: 2026-02\nBruttolønn: 50 000,00\n"
                    ),
                    page_count=1,
                )

            monkeypatch.setattr(bilag_text, "extract_text_isolated", _mutating_pdf_extract)
            with pytest.raises(AmeldingNotReadyError, match="organisasjonsnummer"):
                await a07_import.import_a07_from_file(
                    db,
                    company=co,
                    raw_bytes=b"%PDF-1.4 dummy",
                    dry_run=True,
                    user_id=user_id,
                    settings=cfg,
                    caller_access=caller,
                )
            # No extra reconciliation row persisted from failed dry-run.
            rec_count = len(
                list(
                    await db.scalars(
                        select(AmeldingReconciliation).where(
                            AmeldingReconciliation.company_id == co_id
                        )
                    )
                )
            )
            assert rec_count == 1
    finally:
        await engine.dispose()


# --- Finding 2: PG int32 bounds (service & FastAPI path params) -------------------------


@pytest.mark.anyio
async def test_service_pg_int32_bounds_and_closed_company_withdraw(tmp_path: Path) -> None:
    """Out-of-range PG int32 IDs fail closed (404); closed company refuses withdraw/sync."""
    key = Fernet.generate_key().decode("ascii")
    cfg = Settings(payroll_pii_encryption_key=key)
    engine, factory = await _open_db(tmp_path)
    try:
        async with factory() as db:
            co, user, _, _, _ = await _seed_actor_context(db, settings=cfg)
            row = await elsewhere.record_filed_elsewhere(
                db,
                company=co,
                year=2026,
                month=2,
                filed_on=date(2026, 3, 2),
                total_gross=Decimal("0.00"),
                total_forskuddstrekk=Decimal("0.00"),
                total_aga=Decimal("0.00"),
                user_id=user.id,
                today=date(2026, 4, 10),
            )
            await db.commit()

            for bad_id in (0, -5, MAX_PG_INT32 + 1, 2**63):
                with pytest.raises(AmeldingNotFoundError):
                    await service.get_submission(db, co, bad_id)
                with pytest.raises(AmeldingNotFoundError):
                    await elsewhere.withdraw_filed_elsewhere(
                        db,
                        company=co,
                        amelding_id=bad_id,
                        user_id=user.id,
                        confirm_not_filed_at_skatteetaten=True,
                    )
                with pytest.raises(EmployeeNotFoundError):
                    await sammenstilling.render_sammenstilling_for_employee(
                        db, company=co, year=2026, employee_id=bad_id
                    )

            # Closed company refuses withdraw_filed_elsewhere & sync_elsewhere_from_a07_months.
            co.closed_at = utc_now()
            await db.commit()
            with pytest.raises(AmeldingNotFoundError):
                await elsewhere.withdraw_filed_elsewhere(
                    db,
                    company=co,
                    amelding_id=row.id,
                    user_id=user.id,
                    confirm_not_filed_at_skatteetaten=True,
                )
            with pytest.raises(AmeldingNotFoundError):
                await elsewhere.sync_elsewhere_from_a07_months(
                    db,
                    company=co,
                    months=(
                        ske_amelding.A07MonthlyRow(
                            period="2026-01",
                            gross=Decimal("0.00"),
                            forskuddstrekk=Decimal("0.00"),
                            aga=Decimal("0.00"),
                            aga_basis=Decimal("0.00"),
                        ),
                    ),
                    a07_reference="REF",
                    user_id=user.id,
                    today=date(2026, 4, 10),
                )
    finally:
        await engine.dispose()


def test_api_routes_reject_pg_int32_overflow_path_ids(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Path parameters enforce PG int32 bounds (1..2_147_483_647) with 422 instead of 500."""
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    try:
        cid, _ = _seed_employer_with_posted_run(client)
        overflow = MAX_PG_INT32 + 1
        assert (
            client.get(f"/api/v1/companies/{cid}/amelding/innsendinger/{overflow}").status_code
            == 422
        )
        assert client.get(f"/api/v1/companies/{cid}/amelding/innsendinger/0").status_code == 422
        assert (
            client.get(f"/api/v1/companies/{cid}/amelding/innsendinger/{overflow}/xml").status_code
            == 422
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/amelding/innsendinger/{overflow}/oppdater",
            ).status_code
            == 422
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/amelding/innsendinger/{overflow}/angre",
                json={"confirm_not_filed_at_skatteetaten": True},
            ).status_code
            == 422
        )
        assert (
            client.get(
                f"/api/v1/companies/{cid}/amelding/sammenstilling/{overflow}/pdf?year=2026"
            ).status_code
            == 422
        )
    finally:
        get_settings.cache_clear()


# --- Findings 3, 4 & 5: PII scrub, DoS cap, huge-exponent Decimal, & occupation_code ----


@pytest.mark.anyio
async def test_a07_import_pii_scrub_dos_cap_and_decimal_bounds(tmp_path: Path) -> None:
    """Invalid fnr in virksomhet_orgnr never leaks; row-bomb & non-finite Decimals refused."""
    key = Fernet.generate_key().decode("ascii")
    cfg = Settings(payroll_pii_encryption_key=key)
    engine, factory = await _open_db(tmp_path)
    try:
        async with factory() as db:
            co, user, _, _, _ = await _seed_actor_context(db, settings=cfg)
            await db.commit()

            # 1. 11-digit fnr masquerading as virksomhet_orgnr MUST NOT leak in result.
            fnr_in_virk = ske_amelding.A07DetailedReport(
                reference=f"A07-{TENOR_FNR_1}",
                opplysningspliktig_orgnr=COMPANY_ORGNR,
                virksomhet_orgnr=TENOR_FNR_1,
                aga_zone="1",
                year=2026,
                month_from=1,
                month_to=3,
                sum_gross=Decimal("0.00"),
                sum_forskuddstrekk=Decimal("0.00"),
                sum_aga=Decimal("0.00"),
                sum_aga_basis=Decimal("0.00"),
                recipients=(),
                months=(),
                safe_raw={},
            )
            res = await a07_import.apply_a07_report(
                db,
                company=co,
                report=fnr_in_virk,
                source="fil",
                dry_run=True,
                save_reconciliation=False,
                settings=cfg,
            )
            assert res.virksomhet_orgnr is None
            assert TENOR_FNR_1 not in (res.a07_reference or "")
            assert all(TENOR_FNR_1 not in w for w in res.warnings)

            # 2. 11-digit fnr in opplysningspliktig_orgnr mismatch is scrubbed from error message.
            fnr_in_opp = ske_amelding.A07DetailedReport(
                reference="A07-OPP",
                opplysningspliktig_orgnr=TENOR_FNR_1,
                virksomhet_orgnr=UNDERENHET_ORGNR,
                aga_zone="1",
                year=2026,
                month_from=1,
                month_to=3,
                sum_gross=Decimal("0.00"),
                sum_forskuddstrekk=Decimal("0.00"),
                sum_aga=Decimal("0.00"),
                sum_aga_basis=Decimal("0.00"),
                recipients=(),
                months=(),
                safe_raw={},
            )
            with pytest.raises(InvalidAmeldingDataError) as opp_exc:
                await a07_import.apply_a07_report(
                    db,
                    company=co,
                    report=fnr_in_opp,
                    source="fil",
                    dry_run=True,
                    settings=cfg,
                )
            assert TENOR_FNR_1 not in str(opp_exc.value)

            # 3. Row-bomb recipient count above MAX_A07_RECIPIENTS is rejected upfront.
            dummy_rec = ske_amelding.A07ImportedRecipient(
                fnr=TENOR_FNR_1,
                full_name="Test",
                employments=(),
                gross_total=Decimal("0.00"),
                feriepenger_basis=Decimal("0.00"),
                forskuddstrekk=Decimal("0.00"),
                otp_amount=Decimal("0.00"),
            )
            bomb_report = ske_amelding.A07DetailedReport(
                reference="BOMB",
                opplysningspliktig_orgnr=COMPANY_ORGNR,
                virksomhet_orgnr=UNDERENHET_ORGNR,
                aga_zone="1",
                year=2026,
                month_from=1,
                month_to=3,
                sum_gross=Decimal("0.00"),
                sum_forskuddstrekk=Decimal("0.00"),
                sum_aga=Decimal("0.00"),
                sum_aga_basis=Decimal("0.00"),
                recipients=(dummy_rec,) * (a07_import.MAX_A07_RECIPIENTS + 1),
                months=(),
                safe_raw={},
            )
            with pytest.raises(InvalidAmeldingDataError, match="for mange"):
                await a07_import.apply_a07_report(
                    db, company=co, report=bomb_report, source="fil", dry_run=True, settings=cfg
                )

            # 4. Huge-exponent Decimal("0E+30") rejected cleanly instead of InvalidOperation 500.
            for huge in (Decimal("0E+30"), Decimal("1E+30"), Decimal("NaN")):
                with pytest.raises(InvalidAmeldingDataError):
                    await elsewhere.record_filed_elsewhere(
                        db,
                        company=co,
                        year=2026,
                        month=2,
                        filed_on=date(2026, 3, 2),
                        total_gross=huge,
                        user_id=user.id,
                        today=date(2026, 4, 10),
                    )
                with pytest.raises(InvalidAmeldingDataError):
                    await elsewhere.sync_elsewhere_from_a07_months(
                        db,
                        company=co,
                        months=(
                            ske_amelding.A07MonthlyRow(
                                period="2026-02",
                                gross=huge,
                                forskuddstrekk=Decimal("0.00"),
                                aga=Decimal("0.00"),
                                aga_basis=Decimal("0.00"),
                            ),
                        ),
                        a07_reference="REF",
                        user_id=user.id,
                        today=date(2026, 4, 10),
                    )

            # 5. Trailing-newline occupation_code is cleaned on A07 import (never stored with \n).
            nl_rec = ske_amelding.A07ImportedRecipient(
                fnr="08866995401",
                full_name="Per Newline",
                employments=(
                    ske_amelding.A07ImportedEmployment(
                        arbeidsforhold_id="AF-NL-1",
                        employment_type="ordinaertArbeidsforhold",
                        start_date=date(2026, 1, 1),
                        end_date=None,
                        end_reason=None,
                        occupation_code="2512104\n",
                        fte_percent=Decimal("100.0000"),
                        hours_per_week=Decimal("37.5000"),
                        remuneration_type="fastloenn",
                        working_time_scheme="ikkeSkift",
                    ),
                ),
                gross_total=Decimal("0.00"),
                feriepenger_basis=Decimal("0.00"),
                forskuddstrekk=Decimal("0.00"),
                otp_amount=Decimal("0.00"),
            )
            nl_report = ske_amelding.A07DetailedReport(
                reference="NL-1",
                opplysningspliktig_orgnr=COMPANY_ORGNR,
                virksomhet_orgnr=UNDERENHET_ORGNR,
                aga_zone="1",
                year=2026,
                month_from=1,
                month_to=3,
                sum_gross=Decimal("0.00"),
                sum_forskuddstrekk=Decimal("0.00"),
                sum_aga=Decimal("0.00"),
                sum_aga_basis=Decimal("0.00"),
                recipients=(nl_rec,),
                months=(),
                safe_raw={},
            )
            nl_res = await a07_import.apply_a07_report(
                db,
                company=co,
                report=nl_report,
                source="fil",
                dry_run=True,
                save_reconciliation=False,
                settings=cfg,
            )
            assert nl_res.recipients[0].employments[0].occupation_code == "2512104"
            assert nl_res.recipients[0].employments[0].fte_percent == Decimal("100.00")
            assert nl_res.recipients[0].employments[0].hours_per_week == Decimal("37.50")
    finally:
        await engine.dispose()


def test_writers_and_reconcile_reject_extreme_decimals_bad_occupation_and_bool_months() -> None:
    """xmlwriter, jsonwriter, and reconcile guard non-finite/huge decimals, bad yrke, and bools."""
    for bad_dec in (Decimal("0E+30"), Decimal("1E+30"), Decimal("NaN"), Decimal("Infinity")):
        bad_payload = _make_writer_payload(forskuddstrekk=bad_dec, payday_amount=Decimal("0.00"))
        with pytest.raises(InvalidAmeldingDataError):
            xmlwriter.build_a02_xml(bad_payload, meldings_id="bad-dec-1")
        with pytest.raises(InvalidAmeldingDataError):
            jsonwriter.build_a02_json(bad_payload, meldings_id="bad-dec-1")
        with pytest.raises(InvalidAmeldingDataError):
            reconcile.compare_figures(
                year=2026,
                month_from=1,
                month_to=12,
                source="a07",
                a07_reference=None,
                reported_gross=bad_dec,
                reported_forskuddstrekk=Decimal("0.00"),
                reported_aga=Decimal("0.00"),
                reported_aga_basis=Decimal("0.00"),
                ledger=reconcile.LedgerPayrollTotals(
                    account_5000_gross=Decimal("0.00"),
                    account_2600_forskuddstrekk=Decimal("0.00"),
                    account_2770_aga=Decimal("0.00"),
                ),
            )

    # Whitespace-only or invalid occupation_code is rejected by both writers.
    base = _make_writer_payload()
    bad_af = builder.AmeldingArbeidsforhold(
        arbeidsforhold_id="AF-1",
        employment_type="ordinaertArbeidsforhold",
        start_date=date(2026, 1, 1),
        end_date=None,
        end_reason=None,
        occupation_code="   ",
        fte_percent=Decimal("100.00"),
        hours_per_week=Decimal("37.50"),
        remuneration_type="fastloenn",
        working_time_scheme="ikkeSkift",
    )
    bad_rec = builder.AmeldingInntektsmottaker(
        employee_id=1,
        full_name="Kari Audit",
        fnr_masked="268293 *****",
        fnr_plain=TENOR_FNR_1,
        arbeidsforhold=(bad_af,),
        inntekter=base.inntektsmottakere[0].inntekter,
        forskuddstrekk=Decimal("-1000.00"),
        extra_forskuddstrekk=Decimal("0.00"),
        gross_total=Decimal("50000.00"),
        holiday_pay_payout=Decimal("0.00"),
        otp_amount=Decimal("0.00"),
    )
    bad_occ_payload = builder.AmeldingPayload(**{**base.__dict__, "inntektsmottakere": (bad_rec,)})
    with pytest.raises(InvalidAmeldingDataError, match="yrkeskode"):
        xmlwriter.build_a02_xml(bad_occ_payload, meldings_id="bad-occ-1")
    with pytest.raises(InvalidAmeldingDataError, match="yrkeskode"):
        jsonwriter.build_a02_json(bad_occ_payload, meldings_id="bad-occ-1")

    # Boolean values must never pass month validation.
    with pytest.raises(InvalidAmeldingDataError):
        reconcile.validate_reconciliation_period(2026, True, 12)
