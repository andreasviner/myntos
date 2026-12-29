"""Mandatory company 2FA policy storage, evaluation, and session verification (SEC-02)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.passkey_models import CompanySecurityPolicy, PasskeyCredential
from myntos.core.clock import utc_now
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import TwoFactorRequiredError
from myntos.domain.identity.models import (
    CompanyMembership,
    IdentityProvider,
    OrganizationRole,
    User,
    UserIdentity,
    UserSession,
    UserTotp,
)
from myntos.domain.ledger.models import Company

PRIVILEGED_2FA_ROLES: Final[frozenset[OrganizationRole]] = frozenset(
    {
        OrganizationRole.REVISOR,
        OrganizationRole.REGNSKAPSFORER,
        OrganizationRole.ADMIN,
        OrganizationRole.OWNER,
    }
)


@dataclass(frozen=True)
class TwoFactorCompliance:
    """Result of evaluating one user (and optional session) against a company's 2FA policy."""

    company_id: int
    user_id: int
    role: str | None
    policy_require_2fa_all: bool
    policy_require_2fa_accountants: bool
    required: bool
    compliant: bool
    has_totp: bool
    has_passkey: bool
    is_bankid: bool
    session_mfa_verified: bool = True


@dataclass(frozen=True)
class CompanyTwoFactorSummary:
    """Aggregated 2FA policy compliance counts across every member of a company."""

    total_members: int
    required_members: int
    compliant_required_members: int
    non_compliant_required_members: int


async def has_active_passkey(db: AsyncSession, user_id: int) -> bool:
    """Return True if ``user_id`` holds at least one non-revoked passkey."""
    found = await db.scalar(
        select(PasskeyCredential.id)
        .where(
            PasskeyCredential.user_id == user_id,
            PasskeyCredential.revoked_at.is_(None),
        )
        .limit(1)
    )
    return found is not None


async def get_company_security_policy(
    db: AsyncSession, *, company: Company
) -> CompanySecurityPolicy | None:
    """Load the company's security policy, or ``None`` if using defaults (both False)."""
    row: CompanySecurityPolicy | None = await db.scalar(
        select(CompanySecurityPolicy).where(CompanySecurityPolicy.company_id == company.id)
    )
    return row


async def upsert_company_security_policy(
    db: AsyncSession,
    *,
    company: Company,
    require_2fa_all: bool,
    require_2fa_accountants: bool,
    updated_by_user_id: int | None,
) -> CompanySecurityPolicy:
    """Create or update the mandatory 2FA policy for ``company``."""
    row = await get_company_security_policy(db, company=company)
    now = utc_now()
    if row is None:
        candidate = CompanySecurityPolicy(
            company_id=company.id,
            require_2fa_all=require_2fa_all,
            require_2fa_accountants=require_2fa_accountants,
            updated_by_user_id=updated_by_user_id,
            updated_at=now,
        )
        try:
            async with db.begin_nested():
                db.add(candidate)
                await db.flush()
            return candidate
        except IntegrityError:
            row = await db.scalar(
                select(CompanySecurityPolicy)
                .where(CompanySecurityPolicy.company_id == company.id)
                .execution_options(populate_existing=True)
            )
            if row is None:
                raise
    row.require_2fa_all = require_2fa_all
    row.require_2fa_accountants = require_2fa_accountants
    row.updated_by_user_id = updated_by_user_id
    row.updated_at = now
    await db.flush()
    return row


async def evaluate_company_2fa_compliance(
    db: AsyncSession,
    company: Company,
    user: User,
    *,
    session: UserSession | None = None,
) -> TwoFactorCompliance:
    """Evaluate whether ``user`` (and ``session``, if present) satisfies mandatory 2FA.

    A user satisfies enrolled-factor 2FA if they have confirmed TOTP, at least
    one active WebAuthn passkey, or sign in exclusively with Norwegian BankID.
    When ``session`` is provided (browser/bearer login session), that session
    must ALSO carry ``session.mfa_verified_at`` (verified via passkey, TOTP,
    BankID, or in-session 2FA enrollment) so owning a passkey never lets a
    password-only login bypass mandatory 2FA.
    """
    policy = await get_company_security_policy(db, company=company)
    req_all = bool(policy.require_2fa_all) if policy is not None else False
    req_acc = bool(policy.require_2fa_accountants) if policy is not None else False

    membership = await db.scalar(
        select(CompanyMembership).where(
            CompanyMembership.company_id == company.id,
            CompanyMembership.user_id == user.id,
        )
    )
    role = membership.role if membership is not None else None
    required = req_all or (req_acc and role in PRIVILEGED_2FA_ROLES)

    totp_id = await db.scalar(
        select(UserTotp.id).where(UserTotp.user_id == user.id, UserTotp.confirmed_at.is_not(None))
    )
    has_totp = totp_id is not None
    has_pk = await has_active_passkey(db, user.id)
    is_bankid = await identity_service.is_bankid_account(db, user.id)
    has_factor = has_totp or has_pk or is_bankid
    session_mfa_verified = True if session is None else (session.mfa_verified_at is not None)
    satisfied = has_factor and session_mfa_verified

    return TwoFactorCompliance(
        company_id=company.id,
        user_id=user.id,
        role=role.value if role is not None else None,
        policy_require_2fa_all=req_all,
        policy_require_2fa_accountants=req_acc,
        required=required,
        compliant=(not required) or satisfied,
        has_totp=has_totp,
        has_passkey=has_pk,
        is_bankid=is_bankid,
        session_mfa_verified=session_mfa_verified,
    )


async def assert_company_2fa_satisfied(
    db: AsyncSession,
    company: Company,
    user: User,
    *,
    session: UserSession | None = None,
) -> None:
    """Raise :class:`TwoFactorRequiredError` if ``company`` mandates 2FA and caller fails it.

    Fast path: returns immediately when the company has no active 2FA policy.
    """
    policy = await get_company_security_policy(db, company=company)
    if policy is None or not (policy.require_2fa_all or policy.require_2fa_accountants):
        return
    compliance = await evaluate_company_2fa_compliance(db, company, user, session=session)
    if compliance.required and not compliance.compliant:
        if (
            session is not None
            and (compliance.has_totp or compliance.has_passkey or compliance.is_bankid)
            and not compliance.session_mfa_verified
        ):
            raise TwoFactorRequiredError(
                "selskapet krever tofaktorautentisering (TOTP, passnøkkel eller BankID), "
                "men denne innloggingen ble gjort uten tofaktor. Logg ut og logg inn på nytt "
                "med passnøkkel, TOTP eller BankID."
            )
        raise TwoFactorRequiredError(
            "selskapet krever tofaktorautentisering (TOTP, passnøkkel eller BankID) "
            "før du kan åpne regnskapet. Sett opp 2FA under «Din konto»."
        )


async def summarize_company_2fa_compliance(
    db: AsyncSession, company: Company
) -> CompanyTwoFactorSummary:
    """Summarize mandatory 2FA compliance across every active member of ``company``."""
    policy = await get_company_security_policy(db, company=company)
    req_all = bool(policy.require_2fa_all) if policy is not None else False
    req_acc = bool(policy.require_2fa_accountants) if policy is not None else False

    memberships = list(
        await db.scalars(
            select(CompanyMembership).where(CompanyMembership.company_id == company.id)
        )
    )
    if not memberships:
        return CompanyTwoFactorSummary(0, 0, 0, 0)

    user_ids = [m.user_id for m in memberships]
    totp_users = set(
        (
            await db.scalars(
                select(UserTotp.user_id).where(
                    UserTotp.user_id.in_(user_ids),
                    UserTotp.confirmed_at.is_not(None),
                )
            )
        ).all()
    )
    passkey_users = set(
        (
            await db.scalars(
                select(PasskeyCredential.user_id)
                .where(
                    PasskeyCredential.user_id.in_(user_ids),
                    PasskeyCredential.revoked_at.is_(None),
                )
                .distinct()
            )
        ).all()
    )
    bankid_users = set(
        (
            await db.scalars(
                select(UserIdentity.user_id)
                .where(
                    UserIdentity.user_id.in_(user_ids),
                    UserIdentity.provider == IdentityProvider.BANKID,
                )
                .distinct()
            )
        ).all()
    )

    required_count = 0
    compliant_required = 0
    for m in memberships:
        is_req = req_all or (req_acc and m.role in PRIVILEGED_2FA_ROLES)
        if not is_req:
            continue
        required_count += 1
        has_factor = (
            m.user_id in totp_users or m.user_id in passkey_users or m.user_id in bankid_users
        )
        if has_factor:
            compliant_required += 1

    return CompanyTwoFactorSummary(
        total_members=len(memberships),
        required_members=required_count,
        compliant_required_members=compliant_required,
        non_compliant_required_members=required_count - compliant_required,
    )


async def non_2fa_compliant_company_ids(
    db: AsyncSession,
    companies: Sequence[tuple[Company, CompanyMembership]],
    user: User,
    *,
    session: UserSession | None = None,
) -> set[int]:
    """Return IDs of companies in ``companies`` where ``user`` fails mandatory 2FA.

    Loads every ``CompanySecurityPolicy`` row in one batch query and only checks
    the caller's own 2FA factors once when at least one company requires 2FA for
    their role. Used by ``GET /api/v1/companies`` and ``GET /api/v1/klienter``
    so password-only sessions can still render the company switcher and reach
    2FA setup without exposing books or banking metadata from 2FA-locked companies.
    """
    if not companies:
        return set()

    company_ids = [company.id for company, _ in companies]
    policies = {
        policy.company_id: policy
        for policy in await db.scalars(
            select(CompanySecurityPolicy).where(CompanySecurityPolicy.company_id.in_(company_ids))
        )
    }
    requiring_ids: set[int] = set()
    for company, membership in companies:
        policy = policies.get(company.id)
        if policy is None:
            continue
        if policy.require_2fa_all or (
            policy.require_2fa_accountants and membership.role in PRIVILEGED_2FA_ROLES
        ):
            requiring_ids.add(company.id)

    if not requiring_ids:
        return set()

    if session is not None and session.mfa_verified_at is None:
        return requiring_ids

    has_totp = (
        await db.scalar(
            select(UserTotp.id).where(
                UserTotp.user_id == user.id,
                UserTotp.confirmed_at.is_not(None),
            )
        )
        is not None
    )
    if (
        has_totp
        or await has_active_passkey(db, user.id)
        or await identity_service.is_bankid_account(db, user.id)
    ):
        return set()
    return requiring_ids
