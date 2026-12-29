"""Post-I/O canonical locking and live authorization guards for skattemelding writes.

External Skatteetaten, Altinn, and object-storage calls release the database
connection via :func:`~myntos.db.session.release_db_before_io` before network
I/O. Every mutating route calls :func:`lock_company_for_skattemelding_write`
after I/O to acquire canonical ``User -> Company FOR NO KEY UPDATE`` locks and
re-verify live user, session, agent key, company membership, mandatory 2FA,
open non-test company status, orgnr, and organisation form before committing.
"""

from __future__ import annotations

from fastapi import HTTPException, status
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
from myntos.domain.ledger.errors import CompanyNotFoundError, CompanyOrgnrLockedError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.skattemelding import service
from myntos.skattemelding.errors import SkattemeldingChangedError

MAX_PG_INT32 = 2_147_483_647

_ORGNR_CHANGED_DETAIL = (
    "organisasjonsnummeret ble endret mens oppslaget mot Skatteetaten pågikk. Prøv igjen."
)


def is_valid_pg_int32(value: int) -> bool:
    """Return True when ``value`` is a positive signed 32-bit PostgreSQL ``INT4`` id."""
    return 1 <= value <= MAX_PG_INT32


async def _load_and_verify_skattemelding_write(
    db: DbSession,
    *,
    company_id: int,
    membership_id: int,
    user_id: int,
    session_id: int | None,
    agent_key_id: int | None,
    feature: str,
    lock: bool,
    require_non_test: bool = True,
    expected_orgnr: str | None = None,
    expected_is_enk: bool | None = None,
) -> tuple[Company, CompanyMembership, User]:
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
    require_permission(fresh_membership.role, Permission.LEDGER_WRITE)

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
    if expected_orgnr is not None and fresh_company.orgnr != expected_orgnr:
        raise CompanyOrgnrLockedError(_ORGNR_CHANGED_DETAIL)
    if expected_is_enk is not None and service.is_enk(fresh_company) != expected_is_enk:
        raise SkattemeldingChangedError(
            "regnskapet for året er endret etter kontrollen; kontroller skattemeldingen på nytt"
        )
    return fresh_company, fresh_membership, fresh_user


async def lock_company_for_skattemelding_write(
    db: DbSession,
    *,
    company_id: int,
    membership_id: int,
    user_id: int,
    session_id: int | None,
    agent_key_id: int | None,
    feature: str,
    require_non_test: bool = True,
    expected_orgnr: str | None = None,
    expected_is_enk: bool | None = None,
) -> tuple[Company, CompanyMembership, User]:
    """Lock ``User -> Company FOR NO KEY UPDATE`` and re-verify live write authorization."""
    return await _load_and_verify_skattemelding_write(
        db,
        company_id=company_id,
        membership_id=membership_id,
        user_id=user_id,
        session_id=session_id,
        agent_key_id=agent_key_id,
        feature=feature,
        lock=True,
        require_non_test=require_non_test,
        expected_orgnr=expected_orgnr,
        expected_is_enk=expected_is_enk,
    )


async def verify_company_for_skattemelding_write(
    db: DbSession,
    *,
    company_id: int,
    membership_id: int,
    user_id: int,
    session_id: int | None,
    agent_key_id: int | None,
    feature: str,
    require_non_test: bool = True,
    expected_orgnr: str | None = None,
    expected_is_enk: bool | None = None,
) -> tuple[Company, CompanyMembership, User]:
    """Unlocked ``populate_existing`` re-verification between chained external HTTP calls."""
    return await _load_and_verify_skattemelding_write(
        db,
        company_id=company_id,
        membership_id=membership_id,
        user_id=user_id,
        session_id=session_id,
        agent_key_id=agent_key_id,
        feature=feature,
        lock=False,
        require_non_test=require_non_test,
        expected_orgnr=expected_orgnr,
        expected_is_enk=expected_is_enk,
    )
