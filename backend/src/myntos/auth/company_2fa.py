"""Batch evaluation of mandatory company 2FA policies (SEC-02)."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.auth.passkeys import PRIVILEGED_2FA_ROLES, has_active_passkey
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.models import CompanyMembership, User, UserTotp
from myntos.domain.ledger.models import Company


async def non_2fa_compliant_company_ids(
    db: AsyncSession,
    companies: Sequence[tuple[Company, CompanyMembership]],
    user: User,
) -> set[int]:
    """Return IDs of companies in ``companies`` where ``user`` fails mandatory 2FA.

    Loads every ``CompanySecurityPolicy`` row in one batch query and only checks
    the caller's own 2FA factors once when at least one company requires 2FA for
    their role. Used by ``GET /api/v1/companies`` so password-only sessions can
    still render the company switcher and reach 2FA setup without exposing books
    or banking metadata from 2FA-locked companies.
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
