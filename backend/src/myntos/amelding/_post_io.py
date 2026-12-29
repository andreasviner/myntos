"""Post-I/O canonical locking, live authorization guards, PG int32 & text bounds for A-melding.

Every A-melding operation that calls :func:`~myntos.db.session.release_db_before_io`
before Maskinporten, Dialogporten, Skatteetaten, object-storage, or isolated PDF
subprocess I/O re-verifies live caller and company state afterwards via
:func:`verify_amelding_post_io_access`:

- Acquires canonical ``User -> Company FOR NO KEY UPDATE`` locks when ``lock=True``.
- Re-verifies with ``execution_options(populate_existing=True)`` that the user is
  still active and not erased, the browser/bearer session is still live (or, for
  an approved agent-key replay, that company API access, key role permission, and
  the key itself are still active and unrevoked), the company membership still
  exists and holds the required permission, mandatory company 2FA policy is still
  satisfied, the company is still open (``closed_at IS NULL``) and (when required)
  non-test, and ``company.orgnr`` has not changed mid-flight.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.amelding.errors import AmeldingNotFoundError, AmeldingNotReadyError
from myntos.auth.company_2fa import assert_company_2fa_satisfied
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.auth.sessions import is_live as session_is_live
from myntos.core.clock import as_utc, utc_now
from myntos.core.i18n import current_language
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AgentAccessDisabledError,
    AgentKeyStoppedError,
    NotForAgentKeysError,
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
from myntos.integrations._http_safety import scrub_fnr_text

MAX_PG_INT32 = 2_147_483_647


def is_valid_pg_int32(value: int) -> bool:
    """Return True when ``value`` is a positive signed 32-bit PostgreSQL ``INT4`` id."""
    return not isinstance(value, bool) and 1 <= value <= MAX_PG_INT32


def clean_db_text(
    value: str | None,
    *,
    max_len: int,
    scrub_fnr: bool = False,
) -> str | None:
    """Strip NUL/C0 control bytes, normalize line breaks, optionally scrub fnr, and cap length."""
    if value is None:
        return None
    cleaned = strip_illegal_xml_chars(value).replace("\r", " ").replace("\n", " ").strip()
    if not cleaned:
        return None
    if scrub_fnr:
        cleaned = scrub_fnr_text(cleaned, limit=max_len + 32).strip()
    return cleaned[:max_len].strip() or None


@dataclass(frozen=True)
class AmeldingPostIoCaller:
    """Immutable caller identity captured pre-I/O for post-I/O live auth re-verification."""

    membership_id: int
    user_id: int
    session_id: int | None = None
    agent_key_id: int | None = None
    is_integration_key: bool = False
    required_permission: Permission = Permission.LEDGER_WRITE
    human_only: bool = False


async def verify_amelding_post_io_access(
    db: AsyncSession,
    *,
    company_id: int,
    feature: str,
    expected_orgnr: str | None = None,
    require_non_test: bool = True,
    caller_access: AmeldingPostIoCaller | None = None,
    lock: bool = True,
    orgnr_changed_detail: str = (
        "Selskapets organisasjonsnummer ble endret under henting av A07. Prøv igjen."
    ),
) -> Company:
    """Lock ``User -> Company FOR NO KEY UPDATE`` (when ``lock=True``) and re-verify live access."""
    if (
        caller_access is not None
        and caller_access.human_only
        and caller_access.agent_key_id is not None
    ):
        raise NotForAgentKeysError("dette kan ikke gjøres med en API-nøkkel")

    fresh_user: User | None = None
    fresh_session: UserSession | None = None
    if caller_access is not None:
        user_stmt = (
            select(User)
            .where(User.id == caller_access.user_id)
            .execution_options(populate_existing=True)
        )
        if lock:
            user_stmt = user_stmt.with_for_update(key_share=True)
        fresh_user = await db.scalar(user_stmt)
        if fresh_user is None or not fresh_user.is_active or fresh_user.deleted_at is not None:
            if caller_access.agent_key_id is not None:
                raise AgentKeyStoppedError("nøkkelen er stoppet, så det den ba om kan ikke kjøres")
            raise AccountDisabledError("kontoen er deaktivert")

        if caller_access.agent_key_id is None and caller_access.session_id is not None:
            live_session = await db.scalar(
                select(UserSession)
                .where(
                    UserSession.id == caller_access.session_id,
                    UserSession.user_id == fresh_user.id,
                )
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
        raise AmeldingNotFoundError("finner ikke selskapet")

    if caller_access is not None:
        assert fresh_user is not None  # noqa: S101
        fresh_membership = await db.scalar(
            select(CompanyMembership)
            .where(
                CompanyMembership.id == caller_access.membership_id,
                CompanyMembership.company_id == fresh_company.id,
                CompanyMembership.user_id == fresh_user.id,
            )
            .execution_options(populate_existing=True)
        )
        if fresh_membership is None:
            raise CompanyNotFoundError("finner ikke selskapet")
        require_permission(fresh_membership.role, caller_access.required_permission)

        # Refresh any cached CompanySecurityPolicy before evaluating mandatory 2FA
        # so enabling 2FA mid-I/O cannot be masked by the pre-I/O identity map.
        await db.scalar(
            select(CompanySecurityPolicy)
            .where(CompanySecurityPolicy.company_id == fresh_company.id)
            .execution_options(populate_existing=True)
        )
        await assert_company_2fa_satisfied(db, fresh_company, fresh_user, session=fresh_session)

        if caller_access.agent_key_id is not None:
            if caller_access.is_integration_key:
                raise NotForAgentKeysError("dette kan ikke gjøres med en API-nøkkel")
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
        raise AmeldingNotReadyError(orgnr_changed_detail)
    return fresh_company
