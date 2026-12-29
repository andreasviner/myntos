"""Post-I/O canonical locking, live authorization guards, and PG int32 bounds for ZTL routes.

Open Banking / ZTL routes release the database session via
:func:`~myntos.db.session.release_db_before_io` before external ZTL, Norges Bank,
or object-storage I/O. Every route that performs external I/O re-verifies live
caller state afterwards using ``execution_options(populate_existing=True)`` and
canonical ``User -> Company FOR NO KEY UPDATE`` locks (for writes/pre-payment
reservations) so a user whose session or agent key was revoked, whose PSD2 read
access was disabled, whose membership was demoted or removed, whose company was
closed, or whose company enabled mandatory 2FA mid-flight cannot initiate bank
payments, mutate PSD2 state, or read refreshed external bank data.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import HTTPException, Path, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.deps import CurrentCompany
from myntos.auth import approvals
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
    NotForAgentKeysError,
    PermissionDeniedError,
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
PgIdPath = Annotated[int, Path(ge=1, le=MAX_PG_INT32)]
PostIoVerifyFn = Callable[[bool], Awaitable[None]]


@dataclass(frozen=True)
class PostIoActor:
    """Immutable caller identity captured before releasing the DB connection for I/O."""

    company_id: int
    membership_id: int
    user_id: int
    session_id: int | None
    agent_key_id: int | None
    is_integration_key: bool
    is_psd2_replay: bool


def capture_post_io_actor(request: Request, context: CurrentCompany) -> PostIoActor:
    """Snapshot caller and company IDs before external I/O so post-I/O checks never lazy-load."""
    replay = request.scope.get(approvals.REPLAY_SCOPE)
    is_psd2_replay = isinstance(replay, approvals.Replay) and replay.is_psd2
    return PostIoActor(
        company_id=context.company.id,
        membership_id=context.membership.id,
        user_id=context.membership.user_id,
        session_id=context.session.id if context.session is not None else None,
        agent_key_id=context.agent_key.id if context.agent_key is not None else None,
        is_integration_key=bool(context.agent_key is not None and context.agent_key.is_integration),
        is_psd2_replay=is_psd2_replay,
    )


async def reverify_caller_after_io(
    db: AsyncSession,
    *,
    actor: PostIoActor,
    permission: Permission,
    lock: bool = True,
    require_psd2_access: bool = False,
    human_only: bool = False,
    require_non_test: bool = True,
    feature: str = "Automatisk bankkobling (PSD2)",
) -> tuple[Company, CompanyMembership, User]:
    """Re-verify live user, session/key, membership, 2FA, and open company after I/O.

    When ``lock=True``, acquires canonical ``User -> Company FOR NO KEY UPDATE``
    locks ahead of any bank/payment/onboarding/ledger mutations.
    """
    if human_only and actor.agent_key_id is not None:
        raise NotForAgentKeysError(
            "denne handlingen krever en innlogget bruker og er ikke tilgjengelig for API-nøkler"
        )

    user_stmt = (
        select(User).where(User.id == actor.user_id).execution_options(populate_existing=True)
    )
    if lock:
        user_stmt = user_stmt.with_for_update(key_share=True)
    fresh_user = await db.scalar(user_stmt)
    if fresh_user is None or not fresh_user.is_active or fresh_user.deleted_at is not None:
        if actor.agent_key_id is not None:
            raise AgentKeyStoppedError("nøkkelen er stoppet, så det den ba om kan ikke kjøres")
        raise AccountDisabledError("kontoen er deaktivert")

    fresh_session: UserSession | None = None
    if actor.agent_key_id is None and actor.session_id is not None:
        live_session = await db.scalar(
            select(UserSession)
            .where(UserSession.id == actor.session_id, UserSession.user_id == fresh_user.id)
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
        .where(Company.id == actor.company_id, Company.closed_at.is_(None))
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
            CompanyMembership.id == actor.membership_id,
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

    if actor.agent_key_id is not None:
        if actor.is_integration_key:
            raise NotForAgentKeysError(
                "denne handlingen krever en innlogget bruker og er ikke tilgjengelig for API-nøkler"
            )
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
                AgentKey.id == actor.agent_key_id,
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
        if require_psd2_access and not actor.is_psd2_replay and not fresh_key.psd2_read_allowed:
            raise PermissionDeniedError(
                "Nøkkelen har ikke tilgang til PSD2-kontoer eller samtykker."
            )

    if require_non_test:
        require_non_test_company(fresh_company, feature=feature)

    return fresh_company, fresh_membership, fresh_user


def make_post_io_verifier(
    db: AsyncSession,
    request: Request,
    context: CurrentCompany,
    *,
    permission: Permission,
    require_psd2_access: bool = False,
    human_only: bool = False,
    require_non_test: bool = True,
    feature: str = "Automatisk bankkobling (PSD2)",
) -> PostIoVerifyFn:
    """Build a reusable post-I/O live-caller verifier bound to the request's actor snapshot."""
    actor = capture_post_io_actor(request, context)

    async def _verify(lock: bool = True) -> None:
        await reverify_caller_after_io(
            db,
            actor=actor,
            permission=permission,
            lock=lock,
            require_psd2_access=require_psd2_access,
            human_only=human_only,
            require_non_test=require_non_test,
            feature=feature,
        )

    return _verify


def make_human_post_io_verifier(
    db: AsyncSession,
    request: Request,
    context: CurrentCompany,
    *,
    permission: Permission = Permission.ORGANIZATION_MANAGE,
    require_non_test: bool = True,
) -> PostIoVerifyFn:
    """Shorthand post-I/O verifier for strictly human-only PSD2 mutation routes."""
    return make_post_io_verifier(
        db,
        request,
        context,
        permission=permission,
        human_only=True,
        require_non_test=require_non_test,
    )
