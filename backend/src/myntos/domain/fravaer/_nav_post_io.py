"""Post-I/O live auth, session, agent-key, membership, and open-company guard for NAV LPS.

Every live NAV LPS call releases the database session before calling
Maskinporten and NAV over HTTP (``release_db_before_io``). Before committing any
post-I/O mutation or returning freshly fetched sensitive NAV data, this module
re-acquires canonical locks (``User FOR UPDATE`` -> ``Company FOR NO KEY
UPDATE``) and re-verifies that:

- the company is still open (``closed_at IS NULL``), non-test, and still holds
  the same ``orgnr`` used to authenticate the request;
- the human user and browser/bearer session are still active and unrevoked (or,
  for an approved agent-key replay, that company API access, key role
  permission, and the key itself remain active and unrevoked); and
- the caller's ``CompanyMembership`` still exists and grants the required
  permission.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.sessions import is_live as session_is_live
from myntos.core.clock import as_utc, utc_now
from myntos.core.i18n import current_language
from myntos.domain.fravaer.errors import NavInntektsmeldingStateError
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AgentAccessDisabledError,
    AgentKeyStoppedError,
)
from myntos.domain.identity.models import AgentKey, CompanyMembership, User, UserSession
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.test_company import require_non_test_company


@dataclass(frozen=True)
class NavPostIoCaller:
    """Caller identity captured pre-I/O for post-I/O live access re-verification."""

    membership_id: int
    user_id: int
    session_id: int | None = None
    agent_key_id: int | None = None
    required_permission: Permission = Permission.LEDGER_WRITE


async def verify_nav_post_io_access(
    db: AsyncSession,
    *,
    company_id: int,
    feature: str,
    expected_orgnr: str | None = None,
    caller_access: NavPostIoCaller | None = None,
    lock_company: bool = True,
) -> Company:
    """Lock ``User -> Company`` and re-verify open company and live caller access after I/O."""
    if (
        caller_access is not None
        and caller_access.agent_key_id is None
        and caller_access.session_id is not None
    ):
        locked_user = await db.scalar(
            select(User)
            .where(User.id == caller_access.user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
            raise AccountDisabledError("kontoen er deaktivert")
        live_session = await db.scalar(
            select(UserSession)
            .where(
                UserSession.id == caller_access.session_id,
                UserSession.user_id == locked_user.id,
            )
            .execution_options(populate_existing=True)
        )
        if live_session is None or not session_is_live(live_session, now=utc_now()):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Not signed in." if current_language() == "en" else "ikke innlogget",
                headers={"WWW-Authenticate": "Bearer"},
            )

    company_stmt = (
        select(Company)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if lock_company:
        company_stmt = company_stmt.with_for_update(key_share=True)
    fresh_company = await db.scalar(company_stmt)
    if fresh_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    require_non_test_company(fresh_company, feature=feature)
    if expected_orgnr is not None and (fresh_company.orgnr or "").strip() != expected_orgnr:
        raise NavInntektsmeldingStateError(
            "Selskapets organisasjonsnummer ble endret under oppslaget mot NAV. Prøv igjen."
        )

    if caller_access is not None:
        fresh_membership = await db.scalar(
            select(CompanyMembership)
            .join(User, User.id == CompanyMembership.user_id)
            .where(
                CompanyMembership.id == caller_access.membership_id,
                CompanyMembership.company_id == fresh_company.id,
                CompanyMembership.user_id == caller_access.user_id,
                User.is_active.is_(True),
                User.deleted_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
        if fresh_membership is None:
            raise CompanyNotFoundError("finner ikke selskapet")
        require_permission(fresh_membership.role, caller_access.required_permission)
        if caller_access.agent_key_id is not None:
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
                    AgentKey.id == caller_access.agent_key_id,
                    AgentKey.company_id == fresh_company.id,
                    AgentKey.user_id == fresh_membership.user_id,
                    AgentKey.revoked_at.is_(None),
                )
                .execution_options(populate_existing=True)
            )
            if fresh_key is None or (
                fresh_key.expires_at is not None and as_utc(fresh_key.expires_at) <= utc_now()
            ):
                raise AgentKeyStoppedError("nøkkelen er stoppet, så det den ba om kan ikke kjøres")

    return fresh_company
