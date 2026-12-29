"""Post-I/O canonical locking, live authorization guards, and PG int32 path bounds.

Connector create/verify, test, OAuth callback, and sync routes release the
database session via :func:`~myntos.db.session.release_db_before_io` before
external provider HTTP calls. Every such route re-verifies live caller state
after I/O using ``execution_options(populate_existing=True)`` and canonical
``User -> Company FOR NO KEY UPDATE`` locks so a user whose session or agent
key was revoked, whose membership was demoted/removed, whose company closed,
or whose company enabled mandatory 2FA mid-flight cannot mutate state or read
refreshed external account data.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import HTTPException, Path, status
from sqlalchemy import select

from myntos.api.deps import DbSession
from myntos.auth.company_2fa import assert_company_2fa_satisfied
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.auth.sessions import is_live as session_is_live
from myntos.core.clock import as_utc, utc_now
from myntos.core.i18n import current_language
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AgentAccessDisabledError,
    AgentKeyStoppedError,
)
from myntos.domain.identity.models import (
    AgentKey,
    CompanyMembership,
    User,
    UserSession,
)
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.test_company import require_non_test_company

MAX_PG_INT32 = 2_147_483_647
ConnectionIdPath = Annotated[int, Path(ge=1, le=MAX_PG_INT32)]
EventIdPath = Annotated[int, Path(ge=1, le=MAX_PG_INT32)]


async def reverify_caller_after_io(
    db: DbSession,
    *,
    company_id: int,
    membership_id: int,
    user_id: int,
    session_id: int | None,
    agent_key_id: int | None,
    permission: Permission,
    lock: bool = True,
    require_non_test: bool = True,
    feature: str = "tredjepartstilkoblinger",
) -> tuple[Company, CompanyMembership, User]:
    """Re-verify live user, session/key, membership, 2FA, and open company after I/O.

    When ``lock=True``, acquires canonical ``User -> Company FOR NO KEY UPDATE``
    locks ahead of any ``CommerceConnection`` or ``CommerceEvent`` writes.
    """
    user_stmt = select(User).where(User.id == user_id).execution_options(populate_existing=True)
    if lock:
        user_stmt = user_stmt.with_for_update(key_share=True)
    fresh_user = await db.scalar(user_stmt)
    if fresh_user is None or not fresh_user.is_active or fresh_user.deleted_at is not None:
        if agent_key_id is not None:
            raise AgentKeyStoppedError("nøkkelen er stoppet, så det den ba om kan ikke kjøres")
        raise AccountDisabledError("kontoen er deaktivert")

    fresh_session: UserSession | None = None
    if agent_key_id is None and session_id is not None:
        live_session = await db.scalar(
            select(UserSession)
            .where(UserSession.id == session_id, UserSession.user_id == fresh_user.id)
            .execution_options(populate_existing=True)
        )
        if live_session is None or not session_is_live(live_session, now=utc_now()):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Not signed in." if current_language() == "en" else "ikke innlogget",
                headers={"WWW-Authenticate": "Bearer"},
            )
        fresh_session = live_session

    company_stmt = (
        select(Company)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if lock:
        company_stmt = company_stmt.with_for_update(key_share=True)
    fresh_company = await db.scalar(company_stmt)
    if fresh_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")

    fresh_membership = await db.scalar(
        select(CompanyMembership)
        .where(
            CompanyMembership.id == membership_id,
            CompanyMembership.company_id == fresh_company.id,
            CompanyMembership.user_id == fresh_user.id,
        )
        .execution_options(populate_existing=True)
    )
    if fresh_membership is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    require_permission(fresh_membership.role, permission)

    # Refresh any cached CompanySecurityPolicy before evaluating mandatory 2FA
    # so enabling 2FA mid-I/O cannot be masked by the pre-I/O identity map.
    await db.scalar(
        select(CompanySecurityPolicy)
        .where(CompanySecurityPolicy.company_id == fresh_company.id)
        .execution_options(populate_existing=True)
    )
    await assert_company_2fa_satisfied(db, fresh_company, fresh_user, session=fresh_session)

    if agent_key_id is not None:
        if not fresh_company.agent_access_enabled:
            raise AgentAccessDisabledError(
                "nøkler for KI-agenter og API er ikke slått på for dette selskapet. "
                "Slå på API-tilgang under Innstillinger for selskapet → Tilgang først."
            )
        if not has_permission(fresh_membership.role, Permission.AGENT_KEY_CREATE):
            raise AgentKeyStoppedError("nøkkelen er stoppet, så det den ba om kan ikke kjøres")
        fresh_key = await db.scalar(
            select(AgentKey)
            .where(
                AgentKey.id == agent_key_id,
                AgentKey.company_id == fresh_company.id,
                AgentKey.user_id == fresh_user.id,
                AgentKey.revoked_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
        if fresh_key is None or (
            fresh_key.expires_at is not None and as_utc(fresh_key.expires_at) <= utc_now()
        ):
            raise AgentKeyStoppedError("nøkkelen er stoppet, så det den ba om kan ikke kjøres")

    if require_non_test:
        require_non_test_company(fresh_company, feature=feature)

    return fresh_company, fresh_membership, fresh_user
