"""Pass-6 deep-audit regression tests for ``be-identity-accounts``."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import agent_keys
from myntos.auth.oauth_models import OAuthAuthCode, OAuthClient
from myntos.auth.passwords import verified as orig_verified
from myntos.auth.tokens import hash_token
from myntos.core.clock import utc_now
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.identity import biometric_service, email_tokens
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import (
    InvalidBiometricDeviceError,
    InvalidEmailTokenError,
    InvalidFullNameError,
    ReauthenticationRequiredError,
)
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    BiometricDevice,
    BiometricLoginChallenge,
    BiometricPlatform,
    CompanyMembership,
    EmailTokenPurpose,
    IdempotencyRecord,
    IdentityProvider,
    OrganizationRole,
    User,
    UserEmailToken,
    UserIdentity,
    UserSession,
)
from myntos.domain.identity.service import passwords as passwords_mod
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.integrations import brreg
from myntos.integrations.brreg import RegisteredUnit, RegisterUnavailableError
from tests.conftest import PASSWORD, register, write
from tests.test_biometric_auth import _generate_p256_pair, _sign_der
from tests.test_cashflow_api import create_company

KARI = "kari@example.no"
OLA = "ola@example.no"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = cast(FastAPI, client.app)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _in_app(client: TestClient, fn: Any) -> Any:
    sessions = _sessions(client)
    assert client.portal is not None

    async def runner() -> Any:
        async with sessions() as db:
            res = await fn(db)
            await db.commit()
            return res

    return client.portal.call(runner)


def test_biometric_revocation_and_challenge_obey_canonical_lock_order(
    client: TestClient,
) -> None:
    """Biometric revoke, bulk revoke, challenge, and verify lock User -> Device -> Challenge."""
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    priv, spki_b64, _ = _generate_p256_pair()
    sessions = _sessions(client)

    async def exercise(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None

        enrolled = await biometric_service.enroll_device(
            db,
            user,
            device_name="iPhone 16 Pro",
            platform=BiometricPlatform.IOS,
            public_key_spki=spki_b64,
        )
        await db.commit()

        # Track SQL statements executed by each operation so we prove canonical
        # lock ordering (app_user FOR UPDATE -> biometric_device -> challenge).
        executed: list[str] = []
        sync_engine = db.get_bind()

        def record_sql(
            _conn: Any, _cursor: Any, statement: str, *_args: Any, **_kwargs: Any
        ) -> None:
            executed.append(" ".join(statement.split()))

        sa.event.listen(sync_engine, "before_cursor_execute", record_sql)
        try:
            # 1. issue_login_challenge acquires User lock before Device lookup and Challenge write.
            executed.clear()
            chal = await biometric_service.issue_login_challenge(
                db, device_key_id=enrolled.device_key_id
            )
            await db.commit()
            user_idx = next(i for i, sql in enumerate(executed) if "FROM app_user" in sql)
            insert_idx = next(
                i
                for i, sql in enumerate(executed)
                if "INSERT INTO biometric_login_challenge" in sql
            )
            assert user_idx < insert_idx

            # 2. revoke_device locks User -> Device (UPDATE revoked_at) -> DELETE challenges.
            executed.clear()
            await biometric_service.revoke_device(db, user_id=uid, device_id=enrolled.device.id)
            await db.commit()
            user_idx = next(i for i, sql in enumerate(executed) if "FROM app_user" in sql)
            dev_upd_idx = next(
                i for i, sql in enumerate(executed) if "UPDATE biometric_device" in sql
            )
            chal_del_idx = next(
                i
                for i, sql in enumerate(executed)
                if "DELETE FROM biometric_login_challenge" in sql
            )
            assert user_idx < dev_upd_idx < chal_del_idx

            # Challenge was deleted and verification against revoked device fails.
            remaining = await db.scalar(
                select(BiometricLoginChallenge.id).where(
                    BiometricLoginChallenge.device_id == enrolled.device.id
                )
            )
            assert remaining is None
            sig = _sign_der(priv, device_key_id=enrolled.device_key_id, nonce=chal.nonce)
            with pytest.raises(InvalidBiometricDeviceError):
                await biometric_service.verify_login_challenge(
                    db,
                    device_key_id=enrolled.device_key_id,
                    challenge_token=chal.challenge_token,
                    signature=sig,
                )

            # 3. revoke_all_devices locks User -> UPDATE biometric_device -> DELETE challenges.
            enrolled2 = await biometric_service.enroll_device(
                db,
                user,
                device_name="Pixel 9",
                platform=BiometricPlatform.ANDROID,
                public_key_spki=spki_b64,
            )
            await biometric_service.issue_login_challenge(db, device_key_id=enrolled2.device_key_id)
            await db.commit()

            executed.clear()
            count = await biometric_service.revoke_all_devices(db, uid)
            await db.commit()
            assert count == 1
            user_idx = next(i for i, sql in enumerate(executed) if "FROM app_user" in sql)
            dev_upd_idx = next(
                i for i, sql in enumerate(executed) if "UPDATE biometric_device" in sql
            )
            chal_del_idx = next(
                i
                for i, sql in enumerate(executed)
                if "DELETE FROM biometric_login_challenge" in sql
            )
            assert user_idx < dev_upd_idx < chal_del_idx

            # 4. Revocation right before verify_login_challenge reloads device fails closed.
            enrolled3 = await biometric_service.enroll_device(
                db,
                user,
                device_name="iPad Pro",
                platform=BiometricPlatform.IOS,
                public_key_spki=spki_b64,
            )
            chal3 = await biometric_service.issue_login_challenge(
                db, device_key_id=enrolled3.device_key_id
            )
            await db.commit()

            async with sessions() as side:
                await biometric_service.revoke_device(
                    side, user_id=uid, device_id=enrolled3.device.id
                )
                await side.commit()

            with pytest.raises(InvalidBiometricDeviceError):
                await biometric_service.verify_login_challenge(
                    db,
                    device_key_id=enrolled3.device_key_id,
                    challenge_token=chal3.challenge_token,
                    signature=_sign_der(
                        priv, device_key_id=enrolled3.device_key_id, nonce=chal3.nonce
                    ),
                )
            still_revoked = await db.scalar(
                select(BiometricDevice.revoked_at).where(BiometricDevice.id == enrolled3.device.id)
            )
            assert still_revoked is not None
        finally:
            sa.event.remove(sync_engine, "before_cursor_execute", record_sql)

    _in_app(client, exercise)


def test_revoke_other_sessions_retires_switch_and_reset_links_but_preserves_verify_and_release(
    client: TestClient,
) -> None:
    """POST /account/sessions/revoke-others retires change_email, reset_password & switch links."""
    # Part A: Password account with live RESET_PASSWORD, CHANGE_EMAIL, VERIFY_EMAIL & idempotency.
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])

    async def seed_password_tokens(db: AsyncSession) -> tuple[str, str, str]:
        user = await db.get(User, uid)
        assert user is not None
        reset_link = await email_tokens.issue_link(db, user, EmailTokenPurpose.RESET_PASSWORD)
        change_link = await email_tokens.request_email_change(
            db, user, new_email="kari-new@example.no"
        )
        assert change_link is not None
        verify_link = await email_tokens.issue_link(db, user, EmailTokenPurpose.VERIFY_EMAIL)
        now = utc_now()
        db.add(
            IdempotencyRecord(
                actor_key=f"user:{uid}",
                company_scope=0,
                method="POST",
                path="/api/v1/organizations",
                idempotency_key="revoke-others-idem-key",
                request_hash="a" * 64,
                state="completed",
                status_code=201,
                content_type="application/json",
                response_body=b"{}",
                created_at=now,
                expires_at=now + timedelta(hours=1),
            )
        )
        await db.flush()
        return reset_link.token, change_link.token, verify_link.token

    reset_tok, change_tok, verify_tok = _in_app(client, seed_password_tokens)

    res = write(client, "POST", "/api/v1/account/sessions/revoke-others")
    assert res.status_code == 204

    async def assert_password_tokens(db: AsyncSession) -> None:
        # Both RESET_PASSWORD and CHANGE_EMAIL must be retired and new_email scrubbed.
        with pytest.raises(InvalidEmailTokenError):
            await email_tokens.reset_password(
                db, token=reset_tok, new_password="NyttSterktPassord!2026"
            )
        with pytest.raises(InvalidEmailTokenError):
            await email_tokens.confirm_email_change(db, token=change_tok)
        change_row = await db.scalar(
            select(UserEmailToken).where(UserEmailToken.token_hash == hash_token(change_tok))
        )
        assert change_row is not None
        assert change_row.consumed_at is not None
        assert change_row.new_email is None

        # Cached idempotency records for this user were cleared.
        idem_left = await db.scalar(
            select(IdempotencyRecord.id).where(IdempotencyRecord.actor_key == f"user:{uid}")
        )
        assert idem_left is None

        # VERIFY_EMAIL must remain usable.
        verified_user = await email_tokens.verify_email(db, token=verify_tok)
        assert verified_user.email_verified is True

    _in_app(client, assert_password_tokens)

    # Part B: BankID account with live SWITCH_TO_PASSWORD and RELEASE_UNCONFIRMED_EMAIL links.
    async def convert_to_bankid_and_seed_links(db: AsyncSession) -> tuple[str, str]:
        user = await db.get(User, uid)
        assert user is not None
        user.password_hash = None
        user.email_verified_at = None
        db.add(
            UserIdentity(
                user_id=uid,
                provider=IdentityProvider.BANKID,
                subject="bankid-sub-revoke-others",
                email_at_provider=None,
            )
        )
        await db.flush()
        switch_link = await email_tokens.request_switch_to_email(db, user)
        release_link = await email_tokens.issue_link(
            db, user, EmailTokenPurpose.RELEASE_UNCONFIRMED_EMAIL
        )
        return switch_link.token, release_link.token

    switch_tok, release_tok = _in_app(client, convert_to_bankid_and_seed_links)

    res2 = write(client, "POST", "/api/v1/account/sessions/revoke-others")
    assert res2.status_code == 204

    async def assert_bankid_links(db: AsyncSession) -> None:
        # SWITCH_TO_PASSWORD must be neutralized by signing out all other devices.
        with pytest.raises(InvalidEmailTokenError):
            await email_tokens.complete_switch_to_email(
                db, token=switch_tok, new_password="NyttSterktPassord!2026"
            )
        # RELEASE_UNCONFIRMED_EMAIL must remain valid so a squatter cannot block release.
        released = await email_tokens.release_unconfirmed_bankid_email(db, token=release_tok)
        assert email_tokens.is_released_placeholder_email(released.email)

    _in_app(client, assert_bankid_links)


def test_role_change_clears_sticky_psd2_mottak_flags_and_revokes_pending_oauth_codes(
    client: TestClient,
) -> None:
    """Downgrading a member clears books-only key flags and invalidates pending OAuth codes."""
    owner_sess = register(client, KARI, full_name="Kari Eier")
    owner_uid = int(owner_sess["user"]["id"])
    company = create_company(client, owner_sess["memberships"][0]["organization_id"])
    cid = int(company["id"])

    write(client, "POST", "/api/v1/auth/logout")
    member_sess = register(client, OLA, full_name="Ola Medlem")
    member_uid = int(member_sess["user"]["id"])

    async def setup_member_keys_and_oauth(db: AsyncSession) -> tuple[int, str, str]:
        comp = await db.get(Company, cid)
        assert comp is not None
        comp.agent_access_enabled = True
        member = await db.get(User, member_uid)
        assert member is not None
        membership = await identity_service.grant_company_access(
            db, company_id=cid, user_id=member_uid, role=OrganizationRole.MEMBER
        )
        issued = await agent_keys.issue_key(
            db,
            company=comp,
            membership=membership,
            user=member,
            name="Ola agent",
            scopes=frozenset({AgentKeyScope.READ, AgentKeyScope.WRITE}),
        )
        issued.key.psd2_read_allowed = True
        issued.key.mottak_mail_read_allowed = True

        oauth_client = OAuthClient(
            client_id="myntos_oc_pass6_role_test",
            name="Test MCP",
            redirect_uris_json='["https://client.example.no/cb"]',
            created_by_user_id=member_uid,
            created_at=utc_now(),
        )
        db.add(oauth_client)
        await db.flush()

        now = utc_now()
        code1 = "myntos_ac_member_to_viewer"
        code2 = "myntos_ac_viewer_to_ansatt"
        db.add(
            OAuthAuthCode(
                code_hash=hash_token(code1),
                client_id=oauth_client.client_id,
                user_id=member_uid,
                company_id=cid,
                redirect_uri="https://client.example.no/cb",
                scopes="read write",
                code_challenge="a" * 43,
                code_challenge_method="S256",
                created_at=now,
                expires_at=now + timedelta(minutes=5),
            )
        )
        await db.flush()
        return issued.key.id, code1, code2

    key_id, code1, code2 = _in_app(client, setup_member_keys_and_oauth)

    # 1. Downgrade MEMBER -> VIEWER (both retain AGENT_KEY_CREATE & LEDGER_READ):
    #    pending OAuthAuthCode from MEMBER must be revoked; books-reading flags stay valid.
    async def downgrade_to_viewer(db: AsyncSession) -> None:
        owner_mem = await identity_service.get_company_membership(
            db, company_id=cid, user_id=owner_uid
        )
        target_mem = await identity_service.get_company_membership(
            db, company_id=cid, user_id=member_uid
        )
        await identity_service.change_member_role(
            db, actor=owner_mem, target=target_mem, role=OrganizationRole.VIEWER
        )
        remaining_code1 = await db.scalar(
            select(OAuthAuthCode.id).where(OAuthAuthCode.code_hash == hash_token(code1))
        )
        assert remaining_code1 is None

        key_row = await db.scalar(select(AgentKey).where(AgentKey.id == key_id))
        assert key_row is not None
        assert key_row.psd2_read_allowed is True
        assert key_row.mottak_mail_read_allowed is True

        # Mint another pending OAuthAuthCode as VIEWER before downgrading to zero-books EMPLOYEE.
        now = utc_now()
        db.add(
            OAuthAuthCode(
                code_hash=hash_token(code2),
                client_id="myntos_oc_pass6_role_test",
                user_id=member_uid,
                company_id=cid,
                redirect_uri="https://client.example.no/cb",
                scopes="read",
                code_challenge="b" * 43,
                code_challenge_method="S256",
                created_at=now,
                expires_at=now + timedelta(minutes=5),
            )
        )
        await db.flush()

    _in_app(client, downgrade_to_viewer)

    # 2. Downgrade VIEWER -> EMPLOYEE (ansatt, zero-books, still carries AGENT_KEY_CREATE):
    #    must revoke pending OAuthAuthCode AND clear psd2_read_allowed / mottak_mail_read_allowed.
    async def downgrade_to_employee_and_repromote(db: AsyncSession) -> None:
        owner_mem = await identity_service.get_company_membership(
            db, company_id=cid, user_id=owner_uid
        )
        target_mem = await identity_service.get_company_membership(
            db, company_id=cid, user_id=member_uid
        )
        await identity_service.change_member_role(
            db, actor=owner_mem, target=target_mem, role=OrganizationRole.EMPLOYEE
        )
        remaining_code2 = await db.scalar(
            select(OAuthAuthCode.id).where(OAuthAuthCode.code_hash == hash_token(code2))
        )
        assert remaining_code2 is None

        key_row = await db.scalar(
            select(AgentKey).where(AgentKey.id == key_id).execution_options(populate_existing=True)
        )
        assert key_row is not None
        assert key_row.psd2_read_allowed is False
        assert key_row.mottak_mail_read_allowed is False

        # Re-promoting back to MEMBER must NOT silently resurrect PSD2/Mottatt bypasses.
        await identity_service.change_member_role(
            db, actor=owner_mem, target=target_mem, role=OrganizationRole.MEMBER
        )
        key_after = await db.scalar(
            select(AgentKey).where(AgentKey.id == key_id).execution_options(populate_existing=True)
        )
        assert key_after is not None
        assert key_after.psd2_read_allowed is False
        assert key_after.mottak_mail_read_allowed is False

    _in_app(client, downgrade_to_employee_and_repromote)


def test_confirm_identity_rejects_session_revoked_before_or_during_argon2(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """confirm_identity rejects a session revoked either before check or during Argon2."""
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    sessions = _sessions(client)

    async def exercise(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        user_session = await db.scalar(select(UserSession).where(UserSession.user_id == uid))
        assert user_session is not None
        sid = user_session.id

        # 1. Revoke the session concurrently while Argon2 password verification is running.
        async def verified_with_session_revoke(raw: str, stored: str | None) -> bool:
            ok = await orig_verified(raw, stored)
            async with sessions() as side:
                await side.execute(
                    sa.update(UserSession).where(UserSession.id == sid).values(revoked_at=utc_now())
                )
                await side.commit()
            return ok

        monkeypatch.setattr(passwords_mod, "verified", verified_with_session_revoke)
        try:
            with pytest.raises(ReauthenticationRequiredError):
                await identity_service.confirm_identity(
                    db, user, password=PASSWORD, session=user_session, action="slette kontoen"
                )
        finally:
            monkeypatch.setattr(passwords_mod, "verified", orig_verified)

        # 2. Already-revoked session is also rejected immediately on recent-login paths.
        with pytest.raises(ReauthenticationRequiredError):
            await identity_service.confirm_identity(
                db,
                user,
                password=None,
                session=user_session,
                action="slette selskapet",
                or_recent_login=True,
            )

        # 3. Passwordless account with an expired/revoked session is rejected too.
        user.password_hash = None
        await db.flush()
        with pytest.raises(ReauthenticationRequiredError):
            await identity_service.confirm_identity(
                db,
                user,
                password=None,
                session=user_session,
                action="bytte til BankID",
            )

    _in_app(client, exercise)


def test_refresh_company_rechecks_agent_key_psd2_after_brreg_io_and_brreg_rejects_blank_fields(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /companies/{id}/hent hides PSD2 bank_name if psd2_read_allowed is revoked mid-I/O."""
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    company = create_company(
        client, session["memberships"][0]["organization_id"], orgnr="984851006"
    )
    cid = int(company["id"])
    sessions = _sessions(client)

    # Add a bank account + PSD2 connection and mint an agent key with psd2_read_allowed=True.
    async def setup_psd2_and_key(db: AsyncSession) -> tuple[int, str]:
        comp = await db.get(Company, cid)
        assert comp is not None
        comp.agent_access_enabled = True
        acct = CompanyBankAccount(
            company_id=cid,
            account="12345678903",
            is_primary=True,
        )
        db.add(acct)
        await db.flush()
        consent = BankConsent(
            company_id=cid,
            provider="ztl",
            bank_account_id=acct.id,
            status=BankConsentStatus.AKTIV.value,
            valid_days=180,
            bank_name="DNB Bedrift Hemmelig",
        )
        db.add(consent)
        await db.flush()
        db.add(
            BankConnectedAccount(
                company_id=cid,
                consent_id=consent.id,
                company_bank_account_id=acct.id,
                provider="ztl",
                external_account_id="ext-acct-pass6",
                name="DNB Bedrift Hemmelig",
            )
        )
        user = await db.get(User, uid)
        assert user is not None
        membership = await db.scalar(
            select(CompanyMembership).where(
                CompanyMembership.company_id == cid, CompanyMembership.user_id == uid
            )
        )
        assert membership is not None
        issued = await agent_keys.issue_key(
            db,
            company=comp,
            membership=membership,
            user=user,
            name="Brreg Key",
            scopes=frozenset({AgentKeyScope.READ, AgentKeyScope.WRITE}),
        )
        issued.key.psd2_read_allowed = True
        pair = await agent_keys.exchange_connection_key(
            db, issued.connection_key, client="pytest-agent"
        )
        return issued.key.id, pair.access_token

    key_id, access_token = _in_app(client, setup_psd2_and_key)

    async def fake_lookup_unit(orgnr: str) -> RegisteredUnit:
        # Simulate the owner revoking psd2_read_allowed while Brreg HTTP is in flight.
        async with sessions() as side:
            await side.execute(
                sa.update(AgentKey).where(AgentKey.id == key_id).values(psd2_read_allowed=False)
            )
            await side.commit()
        return RegisteredUnit(
            orgnr=orgnr,
            name="Test Selskap AS",
            organisation_form="AS",
            organisation_form_description="Aksjeselskap",
            address_line="Storgata 1",
            postal_code="0150",
            city="OSLO",
            registered_in_vat_register=True,
            registered_in_foretaksregisteret=True,
            bankrupt=False,
            under_liquidation=False,
        )

    async def fake_fetch_roles(orgnr: str, *, parent_orgnr: str | None = None) -> list[Any]:
        del orgnr, parent_orgnr
        return []

    monkeypatch.setattr(brreg, "lookup_unit", fake_lookup_unit)
    monkeypatch.setattr(brreg, "fetch_roles", fake_fetch_roles)

    write(client, "POST", "/api/v1/auth/logout")
    resp = client.post(
        f"/api/v1/companies/{cid}/hent",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["roles"] == []
    assert len(body["company"]["bank_accounts"]) == 1
    assert body["company"]["bank_accounts"][0]["bank_name"] is None

    # brreg._unit_from must reject blank/whitespace organisasjonsnummer or navn and trim valid ones.
    for bad in (
        {"organisasjonsnummer": "", "navn": "Gyldig AS"},
        {"organisasjonsnummer": "   ", "navn": "Gyldig AS"},
        {"organisasjonsnummer": "984851006", "navn": ""},
        {"organisasjonsnummer": "984851006", "navn": "   \t\n  "},
    ):
        with pytest.raises(RegisterUnavailableError):
            brreg._unit_from(bad)

    trimmed = brreg._unit_from({"organisasjonsnummer": " 984851006 ", "navn": " Test AS "})
    assert trimmed.orgnr == "984851006"
    assert trimmed.name == "Test AS"


def test_organization_and_name_sanitization_blocks_c0_c1_del_nul_and_unicode_line_breaks(
    client: TestClient,
) -> None:
    """Handoff: org & identity name helpers sanitize/reject NUL, C0/C1/DEL, and line breaks."""
    from myntos.domain.identity.service.common import _clean_name

    # 1. _clean_name strips C0 (incl. NUL), DEL, C1 (0x80-0x9F incl. NEL), and LS/PS.
    assert _clean_name("Kari\x00\x07\x7f\x85\x9b\u2028\u2029Nordmann") == "Kari Nordmann"
    assert _clean_name("\x00\x1f\x7f\x80\x85\x9f\u2028\u2029   ") is None

    # 2. validate_full_name rejects C1 controls and Unicode line/paragraph separators.
    for bad_name in (
        "Kari\x00Nordmann",
        "Kari\x85Nordmann",
        "Kari\x9bNordmann",
        "Kari\u2028Nordmann",
        "Kari\u2029Nordmann",
    ):
        with pytest.raises(InvalidFullNameError):
            identity_service.validate_full_name(bad_name)

    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    org_id = int(session["memberships"][0]["organization_id"])

    # 3. HTTP POST/PATCH /organizations reject NUL, C0/C1/DEL, and Unicode line breaks with 422.
    for bad_org in (
        "Acme\x00AS",
        "Acme\x85AS",
        "Acme\x9bAS",
        "Acme\u2028AS",
        "Acme\u2029AS",
        "Acme AS\u2028",
        "\x00\x85\u2028",
    ):
        assert (
            write(client, "POST", "/api/v1/organizations", json={"name": bad_org}).status_code
            == 422
        )
        assert (
            write(
                client, "PATCH", f"/api/v1/organizations/{org_id}", json={"name": bad_org}
            ).status_code
            == 422
        )

    # 4. Domain helpers sanitize non-auth callers and refuse control-only organization names.
    async def exercise_domain(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None

        org = await identity_service.create_organization(
            db, name="  Nord\x00\x85\x9b\u2028\u2029Regnskap AS  ", owner=user
        )
        assert org.name == "Nord Regnskap AS"

        identity_service.rename_organization(org, "Sør\x00\x7f\x85\u2029Byrå AS")
        assert org.name == "Sør Byrå AS"

        with pytest.raises(InvalidFullNameError):
            await identity_service.create_organization(
                db, name="\x00\x1f\x7f\x85\x9f\u2028\u2029", owner=user
            )
        with pytest.raises(InvalidFullNameError):
            identity_service.rename_organization(org, "\x00\x85\u2028")

        assert (
            identity_service.default_organization_name("Kari\x00\x85\u2028Nordmann", KARI)
            == "Kari Nordmann (privat)"
        )

        # Control-only organization_name at password signup falls back cleanly to placeholder.
        _u2, org2 = await identity_service.register_with_password(
            db,
            email="ctrl-org@example.no",
            full_name="Ola Nordmann",
            password=PASSWORD,
            organization_name="\x00\x85\u2028\u2029",
        )
        assert org2.name == "Ola Nordmann (privat)"
        assert org2.name_is_placeholder is True

        # Biometric device_name also strips C1 / Unicode line breaks.
        _priv, spki_b64, _ = _generate_p256_pair()
        enrolled = await biometric_service.enroll_device(
            db,
            user,
            device_name="iPhone\x00\x85\x9b\u202816",
            platform=BiometricPlatform.IOS,
            public_key_spki=spki_b64,
        )
        assert enrolled.device.device_name == "iPhone 16"

    _in_app(client, exercise_domain)
