"""Regression tests for be-gdpr-closure-erasure Pass 8 audit fixes.

Covers:
1. ``closure.close_company`` reloading ``CompanyMembership`` with
   ``populate_existing=True`` under ``Company FOR UPDATE`` so a concurrent
   co-owner demoting the caller during Argon2 reauthentication cannot be masked
   by the stale ``OWNER`` membership loaded earlier by ``CurrentCompany``.
2. ``closure.close_company`` and ``closure.reopen_company`` refreshing any
   pre-loaded ``CompanySecurityPolicy`` and ``UserSession`` in the SQLAlchemy
   identity map under ``Company FOR UPDATE`` so an in-place policy ``UPDATE``
   (``False -> True``) or concurrent session MFA drop cannot bypass mandatory
   2FA on ``POST /companies/{id}/sletting`` or ``POST /companies/slettede/{id}/gjenapne``.
3. ``erasure.plan_erasure`` using ``populate_existing=True`` so ``erase_account``
   never evaluates company fate against a stale cached ``CompanyMembership.role``
   when a member was concurrently promoted to sole owner.
4. ``erasure.strip_personal_data`` deleting unauthorized pending
   ``OrganizationInvitation`` rows (deactivated inviter, insufficient role,
   closed or missing company) rather than clearing ``invited_by_user_id = None``
   so GDPR erasure or PITR scrubbing can never resurrect invitations rejected by
   ``_inviter_can_still_grant``, while preserving valid invitations sent by an
   active authorized member.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.auth.tokens import hash_token
from myntos.core.clock import utc_now
from myntos.domain.identity import closure, erasure, pitr_ledger, pitr_scrub
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import (
    ErasureBlockedError,
    InvalidInvitationError,
    TwoFactorRequiredError,
)
from myntos.domain.identity.models import (
    CompanyMembership,
    OrganizationInvitation,
    OrganizationRole,
    User,
    UserSession,
    UserTotp,
)
from myntos.domain.ledger.models import Company
from tests.conftest import PASSWORD, join_company, login_with_password, register, write
from tests.test_cashflow_api import create_company, record

KARI = "kari.audit8@example.no"
OLA = "ola.audit8@example.no"
MALLORY = "mallory.audit8@example.no"
PER = "per.audit8@example.no"


def _sessions(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]


def _storage(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]


def _run(client: TestClient, coro_factory: Any) -> Any:
    portal = client.portal
    assert portal is not None
    return portal.call(coro_factory)


def _sign_in(client: TestClient, email: str) -> None:
    write(client, "POST", "/api/v1/auth/logout")
    resp = login_with_password(client, email, PASSWORD)
    assert resp.status_code == 200, resp.text


# --- 1. Concurrent demotion during Argon2 on POST /companies/{id}/sletting --


def test_close_company_blocks_caller_demoted_during_argon2_despite_cached_membership(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = register(client, KARI, full_name="Kari Eier")
    kari_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    company = create_company(client, org_id, name="Demoteringsvern AS")
    cid = int(company["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="150.00").status_code == 201
    join_company(client, cid, email=OLA, role="owner", full_name="Ola Medeier")
    _sign_in(client, KARI)

    sessions = _sessions(client)
    real_confirm = identity_service.confirm_identity

    async def _confirm_with_concurrent_demotion(*args: Any, **kwargs: Any) -> None:
        # Simulate a co-owner demoting Kari from OWNER -> MEMBER while
        # confirm_identity runs Argon2, AFTER CurrentCompany already loaded
        # Kari's OWNER membership into this request's SQLAlchemy identity map.
        async with sessions() as other_db:
            await other_db.execute(
                update(CompanyMembership)
                .where(CompanyMembership.company_id == cid, CompanyMembership.user_id == kari_id)
                .values(role=OrganizationRole.MEMBER)
            )
            await other_db.commit()
        await real_confirm(*args, **kwargs)

    monkeypatch.setattr(identity_service, "confirm_identity", _confirm_with_concurrent_demotion)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/sletting",
        json={"password": PASSWORD, "company_name": "Demoteringsvern AS"},
    )
    assert res.status_code == 403, res.text
    assert res.json()["code"] == "permission_denied"

    async def _assert_still_open() -> None:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None and comp.closed_at is None

    _run(client, _assert_still_open)


# --- 2. Concurrent UPDATE False->True on existing CompanySecurityPolicy -----


def test_close_company_blocks_existing_2fa_policy_flipped_true_during_argon2(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = register(client, KARI, full_name="Kari PolicyUpdate")
    org_id = int(reg["memberships"][0]["organization_id"])
    company = create_company(client, org_id, name="Policy Oppdater AS")
    cid = int(company["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="200.00").status_code == 201
    sessions = _sessions(client)

    async def _seed_disabled_policy() -> None:
        async with sessions() as db:
            db.add(
                CompanySecurityPolicy(
                    company_id=cid,
                    require_2fa_all=False,
                    require_2fa_accountants=False,
                )
            )
            await db.commit()

    _run(client, _seed_disabled_policy)

    real_confirm = identity_service.confirm_identity

    async def _confirm_with_policy_flip(*args: Any, **kwargs: Any) -> None:
        # Update the EXISTING policy row (already cached in db's identity map
        # by CurrentCompany) from False -> True while Argon2 runs.
        async with sessions() as other_db:
            await other_db.execute(
                update(CompanySecurityPolicy)
                .where(CompanySecurityPolicy.company_id == cid)
                .values(require_2fa_all=True, require_2fa_accountants=True)
            )
            await other_db.commit()
        await real_confirm(*args, **kwargs)

    monkeypatch.setattr(identity_service, "confirm_identity", _confirm_with_policy_flip)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/sletting",
        json={"password": PASSWORD, "company_name": "Policy Oppdater AS"},
    )
    assert res.status_code == 403, res.text
    assert res.json()["code"] == "two_factor_required"

    async def _assert_still_open() -> None:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None and comp.closed_at is None

    _run(client, _assert_still_open)


def test_reopen_company_blocks_existing_2fa_policy_flipped_true_and_stale_mfa_session(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = register(client, KARI, full_name="Kari GjenapnePolicy")
    kari_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    company = create_company(client, org_id, name="Gjenapne Policy AS")
    cid = int(company["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="200.00").status_code == 201
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/sletting",
        json={"password": PASSWORD, "company_name": "Gjenapne Policy AS"},
    )
    assert closed.status_code == 200, closed.text

    sessions = _sessions(client)

    async def _seed_disabled_policy() -> None:
        async with sessions() as db:
            db.add(
                CompanySecurityPolicy(
                    company_id=cid,
                    require_2fa_all=False,
                    require_2fa_accountants=False,
                )
            )
            await db.commit()

    _run(client, _seed_disabled_policy)

    real_get_closed = closure.get_closed

    async def _get_closed_with_policy_flip(*args: Any, **kwargs: Any) -> Any:
        result = await real_get_closed(*args, **kwargs)
        # Update the EXISTING policy row (already cached by deps.py idempotency
        # pre-check) from False -> True before reopen_company acquires locks.
        async with sessions() as other_db:
            await other_db.execute(
                update(CompanySecurityPolicy)
                .where(CompanySecurityPolicy.company_id == cid)
                .values(require_2fa_all=True, require_2fa_accountants=True)
            )
            await other_db.commit()
        return result

    monkeypatch.setattr(closure, "get_closed", _get_closed_with_policy_flip)

    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/slettede/{cid}/gjenapne",
        headers={"Idempotency-Key": "audit8-reopen-policy-flip"},
    )
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["code"] == "two_factor_required"

    monkeypatch.setattr(closure, "get_closed", real_get_closed)

    # Also verify a stale cached session.mfa_verified_at is refreshed from DB.
    async def _verify_stale_session_mfa_drop() -> None:
        async with sessions() as db:
            db.add(
                UserTotp(
                    user_id=kari_id,
                    secret_encrypted=b"enc-secret",
                    confirmed_at=utc_now(),
                )
            )
            sess = await db.scalar(
                select(UserSession).where(
                    UserSession.user_id == kari_id, UserSession.revoked_at.is_(None)
                )
            )
            assert sess is not None
            sess.mfa_verified_at = utc_now()
            await db.commit()
            sess_id = sess.id

        async with sessions() as db:
            comp = await db.get(Company, cid)
            sess = await db.get(UserSession, sess_id)
            assert comp is not None and sess is not None and sess.mfa_verified_at is not None
            # Concurrent session drops mfa_verified_at (e.g. TOTP disabled).
            async with sessions() as other_db:
                await other_db.execute(
                    update(UserSession)
                    .where(UserSession.id == sess_id)
                    .values(mfa_verified_at=None)
                )
                await other_db.commit()
            with pytest.raises(TwoFactorRequiredError):
                await closure.reopen_company(db, comp, user_id=kari_id, session=sess)
            await db.rollback()

    _run(client, _verify_stale_session_mfa_drop)


# --- 3. Stale cached CompanyMembership in erasure.plan_erasure --------------


def test_erase_account_refuses_when_cached_member_was_concurrently_promoted_to_sole_owner(
    client: TestClient,
) -> None:
    reg = register(client, OLA, full_name="Ola Opprinnelig")
    ola_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    company = create_company(client, org_id, name="Overdratt AS")
    cid = int(company["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="175.00").status_code == 201
    kari = join_company(client, cid, email=KARI, role="member", full_name="Kari BlirEier")
    kari_id = int(kari["user"]["id"])
    sessions = _sessions(client)

    async def _exercise() -> None:
        async with sessions() as db:
            kari_row = await db.get(User, kari_id)
            assert kari_row is not None
            # Pre-load Kari's MEMBER membership into db's identity map via plan_erasure.
            pre_plan = await erasure.plan_erasure(db, kari_row)
            assert pre_plan.blocked is False

            # Concurrently promote Kari to sole OWNER and remove Ola.
            async with sessions() as other_db:
                await other_db.execute(
                    update(CompanyMembership)
                    .where(
                        CompanyMembership.company_id == cid, CompanyMembership.user_id == kari_id
                    )
                    .values(role=OrganizationRole.OWNER)
                )
                await other_db.execute(
                    delete(CompanyMembership).where(
                        CompanyMembership.company_id == cid, CompanyMembership.user_id == ola_id
                    )
                )
                await other_db.commit()

            # Re-planning inside erase_account must refresh CompanyMembership from DB
            # and refuse erasure rather than orphaning the company.
            with pytest.raises(ErasureBlockedError):
                await erasure.erase_account(db, kari_row, record_ledger=False)
            await db.rollback()

    _run(client, _exercise)


# --- 4. Erasure / PITR scrub never resurrects unauthorized invitations ------


def test_erasure_deletes_deactivated_and_unauthorized_pending_invites_and_keeps_valid_ones(
    client: TestClient,
    tmp_path: Path,
) -> None:
    reg = register(client, KARI, full_name="Kari Inviterer")
    kari_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    company_a = create_company(client, org_id, orgnr="984851006", name="Selskap A AS")
    cid_a = int(company_a["id"])
    company_b = create_company(client, org_id, orgnr="923609016", name="Selskap B AS")
    cid_b = int(company_b["id"])
    ola_session = join_company(client, cid_a, email=OLA, role="owner", full_name="Ola Medeier")
    ola_id = int(ola_session["user"]["id"])

    sessions = _sessions(client)
    storage = _storage(client)
    now = utc_now()

    # Case A: Active ADMIN Kari has:
    # - a VALID pending MEMBER invite on Company A (should survive with invited_by_user_id=None)
    # - an UNAUTHORIZED pending OWNER invite on Company A (ADMIN cannot grant OWNER -> deleted)
    # - a STALE pending MEMBER invite on Company B where Kari is only VIEWER (-> deleted)
    # - a LEGACY pending invite with company_id=None (-> deleted)
    valid_token = "audit8-valid-member-token"
    unauth_owner_token = "audit8-unauth-owner-token"
    viewer_co_token = "audit8-viewer-co-token"
    legacy_token = "audit8-legacy-null-co-token"

    async def _exercise_active_user() -> None:
        async with sessions() as db:
            db.add(CompanyMembership(company_id=cid_b, user_id=ola_id, role=OrganizationRole.OWNER))
            await db.execute(
                update(CompanyMembership)
                .where(CompanyMembership.company_id == cid_a, CompanyMembership.user_id == kari_id)
                .values(role=OrganizationRole.ADMIN)
            )
            await db.execute(
                update(CompanyMembership)
                .where(CompanyMembership.company_id == cid_b, CompanyMembership.user_id == kari_id)
                .values(role=OrganizationRole.VIEWER)
            )
            db.add_all(
                [
                    OrganizationInvitation(
                        organization_id=org_id,
                        company_id=cid_a,
                        email=PER,
                        role=OrganizationRole.MEMBER,
                        token_hash=hash_token(valid_token),
                        invited_by_user_id=kari_id,
                        created_at=now,
                        expires_at=now + timedelta(days=7),
                    ),
                    OrganizationInvitation(
                        organization_id=org_id,
                        company_id=cid_a,
                        email=MALLORY,
                        role=OrganizationRole.OWNER,
                        token_hash=hash_token(unauth_owner_token),
                        invited_by_user_id=kari_id,
                        created_at=now,
                        expires_at=now + timedelta(days=7),
                    ),
                    OrganizationInvitation(
                        organization_id=org_id,
                        company_id=cid_b,
                        email="other@example.no",
                        role=OrganizationRole.MEMBER,
                        token_hash=hash_token(viewer_co_token),
                        invited_by_user_id=kari_id,
                        created_at=now,
                        expires_at=now + timedelta(days=7),
                    ),
                    OrganizationInvitation(
                        organization_id=org_id,
                        company_id=None,
                        email="legacy@example.no",
                        role=OrganizationRole.MEMBER,
                        token_hash=hash_token(legacy_token),
                        invited_by_user_id=kari_id,
                        created_at=now,
                        expires_at=now + timedelta(days=7),
                    ),
                ]
            )
            await db.commit()

        async with sessions() as db:
            # Before erasure, the unauthorized OWNER invite is blocked by _inviter_can_still_grant.
            with pytest.raises(InvalidInvitationError):
                await identity_service.describe_invitation(db, token=unauth_owner_token)
            kari_row = await db.get(User, kari_id)
            assert kari_row is not None
            await erasure.erase_account(db, kari_row, storage=storage, record_ledger=False)
            await db.commit()

        async with sessions() as db:
            # Valid invite stays valid with inviter_name=None.
            desc = await identity_service.describe_invitation(db, token=valid_token)
            assert desc.email == PER
            assert desc.inviter_name is None

            # All three unauthorized/stale invites were deleted, never resurrected.
            for tok in (unauth_owner_token, viewer_co_token, legacy_token):
                row = await db.scalar(
                    select(OrganizationInvitation).where(
                        OrganizationInvitation.token_hash == hash_token(tok)
                    )
                )
                assert row is None
                with pytest.raises(InvalidInvitationError):
                    await identity_service.describe_invitation(db, token=tok)

    _run(client, _exercise_active_user)

    # Case B: Deactivated OWNER's pending invitation is deleted by PITR scrub,
    # never resurrected by clearing invited_by_user_id=None.
    deactivated_token = "audit8-deactivated-owner-token"
    store = pitr_ledger.LocalErasureLedgerStore(tmp_path / "ledger-deact", include_prefix=False)

    async def _exercise_deactivated_user() -> None:
        async with sessions() as db:
            ola_row = await db.scalar(select(User).where(User.email == OLA))
            assert ola_row is not None
            ola_id = ola_row.id
            # Create a second live owner (Per) so Ola can be erased cleanly, or
            # even if blocked, PITR scrub strips personal data.
            per_user = User(email=PER, full_name="Per Medeier", is_active=True)
            db.add(per_user)
            await db.flush()
            db.add(
                CompanyMembership(
                    company_id=cid_a, user_id=per_user.id, role=OrganizationRole.OWNER
                )
            )
            db.add(
                OrganizationInvitation(
                    organization_id=org_id,
                    company_id=cid_a,
                    email=MALLORY,
                    role=OrganizationRole.OWNER,
                    token_hash=hash_token(deactivated_token),
                    invited_by_user_id=ola_id,
                    created_at=now,
                    expires_at=now + timedelta(days=7),
                )
            )
            # Deactivate Ola -> Mallory's invitation is immediately rejected.
            ola_row.is_active = False
            await db.commit()

        async with sessions() as db:
            with pytest.raises(InvalidInvitationError):
                await identity_service.describe_invitation(db, token=deactivated_token)

        await pitr_ledger.record_user_erasure(user_id=ola_id, keeps_name=False, ledger_store=store)
        report = await pitr_scrub.scrub_database(sessions, ledger_store=store, apply=True)
        assert len(report.actions) == 1

        async with sessions() as db:
            row = await db.scalar(
                select(OrganizationInvitation).where(
                    OrganizationInvitation.token_hash == hash_token(deactivated_token)
                )
            )
            assert row is None
            with pytest.raises(InvalidInvitationError):
                await identity_service.describe_invitation(db, token=deactivated_token)

    _run(client, _exercise_deactivated_user)
