"""Post-I/O canonical locking and live authorization guards for skatt_ekstra routes.

External Altinn, Norges Bank FX, object-storage, and heavy worker-thread parsing
calls release the database connection via
:func:`~myntos.db.session.release_db_before_io`. Routes pass a callback built by
:func:`make_post_io_company_verifier` into domain functions so post-I/O phases
acquire canonical ``User -> Company FOR NO KEY UPDATE`` locks (when mutating)
and re-verify live user, session, agent key, company membership, permission,
mandatory 2FA, open company status, non-test status, and orgnr with
``populate_existing=True`` before reading sensitive results or committing writes.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.deps import CompanyContext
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
from myntos.domain.ledger.errors import CompanyNotFoundError, CompanyOrgnrLockedError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.test_company import require_non_test_company

ORGNR_CHANGED_DETAIL = "organisasjonsnummeret ble endret underveis. Prøv igjen."


async def verify_company_after_io(
    db: AsyncSession,
    *,
    company_id: int,
    membership_id: int,
    user_id: int,
    session_id: int | None,
    agent_key_id: int | None,
    permission: Permission = Permission.LEDGER_WRITE,
    lock: bool = True,
    require_non_test: bool = False,
    feature: str = "",
    expected_orgnr: str | None = None,
) -> Company:
    """Re-verify live auth & open company post-I/O, optionally locking ``User -> Company``."""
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
    if expected_orgnr is not None and fresh_company.orgnr != expected_orgnr:
        raise CompanyOrgnrLockedError(ORGNR_CHANGED_DETAIL)
    return fresh_company


def make_post_io_company_verifier(
    context: CompanyContext,
    user: User,
    *,
    permission: Permission = Permission.LEDGER_WRITE,
    require_non_test: bool = False,
    feature: str = "",
    expected_orgnr: str | None = None,
) -> Callable[[AsyncSession, bool], Awaitable[Company]]:
    """Build a post-I/O callback capturing the caller's scalar IDs before DB release."""
    company_id = context.company.id
    membership_id = context.membership.id
    user_id = user.id
    session_id = context.session.id if context.session is not None else None
    agent_key_id = context.agent_key.id if context.agent_key is not None else None

    async def _verify(db: AsyncSession, lock: bool) -> Company:
        return await verify_company_after_io(
            db,
            company_id=company_id,
            membership_id=membership_id,
            user_id=user_id,
            session_id=session_id,
            agent_key_id=agent_key_id,
            permission=permission,
            lock=lock,
            require_non_test=require_non_test,
            feature=feature,
            expected_orgnr=expected_orgnr,
        )

    return _verify
