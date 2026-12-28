"""Shared push-recipient company eligibility helper for PSD2 notification sweeps."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger.models import Company
from myntos.domain.notifications.models import (
    NotificationCompanyMute,
    NotificationPreference,
    PushDevice,
)


def role_has_ledger_read(role_str: str) -> bool:
    """Return True when ``role_str`` is a valid role holding ``Permission.LEDGER_READ``."""
    try:
        role = OrganizationRole(role_str)
    except ValueError:
        return False
    return has_permission(role, Permission.LEDGER_READ)


async def eligible_company_ids_for_push(
    db: AsyncSession,
    *,
    is_enabled: Callable[[NotificationPreference | None], bool],
) -> list[int]:
    """Return open, non-test company IDs with at least one unmuted push recipient."""
    active_user_ids = list(
        await db.scalars(
            select(PushDevice.user_id)
            .join(User, User.id == PushDevice.user_id)
            .where(
                PushDevice.is_active.is_(True),
                User.is_active.is_(True),
                User.deleted_at.is_(None),
            )
            .distinct()
        )
    )
    if not active_user_ids:
        return []

    prefs_by_user = {
        row.user_id: row
        for row in await db.scalars(
            select(NotificationPreference).where(
                NotificationPreference.user_id.in_(active_user_ids)
            )
        )
    }
    eligible_user_ids = [uid for uid in active_user_ids if is_enabled(prefs_by_user.get(uid))]
    if not eligible_user_ids:
        return []

    muted_pairs = {
        (int(uid), int(cid))
        for uid, cid in (
            await db.execute(
                select(
                    NotificationCompanyMute.user_id,
                    NotificationCompanyMute.company_id,
                ).where(NotificationCompanyMute.user_id.in_(eligible_user_ids))
            )
        ).all()
    }

    membership_rows = (
        await db.execute(
            select(
                CompanyMembership.company_id,
                CompanyMembership.user_id,
                CompanyMembership.role,
            )
            .join(Company, Company.id == CompanyMembership.company_id)
            .where(
                CompanyMembership.user_id.in_(eligible_user_ids),
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
            )
        )
    ).all()

    return sorted(
        {
            int(cid)
            for cid, uid, role_str in membership_rows
            if role_has_ledger_read(role_str) and (int(uid), int(cid)) not in muted_pairs
        }
    )
