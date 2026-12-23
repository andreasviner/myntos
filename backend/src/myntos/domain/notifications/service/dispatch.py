"""Recipient eligibility, deduplicated push dispatch, test pushes, and log retention."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.i18n import normalize_language
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger.models import Company
from myntos.domain.notifications import transport
from myntos.domain.notifications.models import (
    DeliveryStatus,
    NotificationCategory,
    NotificationCompanyMute,
    NotificationDeliveryLog,
    NotificationPreference,
    PushDevice,
)
from myntos.domain.notifications.transport import PushPayload, brand_display_name

from ._common import (
    _DELIVERY_LOG_RETENTION_DAYS,
    TestPushResult,
    _category_enabled,
    _Recipient,
)


async def _eligible_company_recipients(
    db: AsyncSession,
    company_id: int,
    *,
    category: NotificationCategory,
    required_permission: Permission = Permission.LEDGER_READ,
    exclude_user_id: int | None = None,
    only_user_ids: set[int] | None = None,
) -> list[_Recipient]:
    """Resolve active company members who have push enabled for ``category``."""
    company_open = await db.scalar(
        select(Company.id).where(Company.id == company_id, Company.closed_at.is_(None))
    )
    if company_open is None:
        return []

    membership_stmt = (
        select(CompanyMembership, User)
        .join(User, User.id == CompanyMembership.user_id)
        .where(
            CompanyMembership.company_id == company_id,
            User.is_active.is_(True),
            User.deleted_at.is_(None),
        )
    )
    if exclude_user_id is not None:
        membership_stmt = membership_stmt.where(User.id != exclude_user_id)
    if only_user_ids is not None:
        if not only_user_ids:
            return []
        membership_stmt = membership_stmt.where(User.id.in_(only_user_ids))

    rows = (await db.execute(membership_stmt)).all()
    users_by_id: dict[int, User] = {}
    for membership, user in rows:
        try:
            role = OrganizationRole(membership.role)
        except ValueError:
            continue
        # Employee (ansatt) accounts have zero access to company books and must
        # never receive company invoice, deadline, or approval notifications.
        if not has_permission(role, required_permission):
            continue
        users_by_id[user.id] = user

    if not users_by_id:
        return []

    candidate_ids = list(users_by_id.keys())
    muted_ids = {
        int(uid)
        for uid in await db.scalars(
            select(NotificationCompanyMute.user_id).where(
                NotificationCompanyMute.company_id == company_id,
                NotificationCompanyMute.user_id.in_(candidate_ids),
            )
        )
    }
    prefs_by_user = {
        row.user_id: row
        for row in await db.scalars(
            select(NotificationPreference).where(NotificationPreference.user_id.in_(candidate_ids))
        )
    }
    devices_by_user: dict[int, list[PushDevice]] = {}
    for device in await db.scalars(
        select(PushDevice).where(
            PushDevice.user_id.in_(candidate_ids),
            PushDevice.is_active.is_(True),
        )
    ):
        devices_by_user.setdefault(device.user_id, []).append(device)

    recipients: list[_Recipient] = []
    for uid, user in users_by_id.items():
        if uid in muted_ids:
            continue
        devices = devices_by_user.get(uid)
        if not devices:
            continue
        prefs = prefs_by_user.get(uid)
        if not _category_enabled(prefs, category):
            continue
        recipients.append(_Recipient(user=user, prefs=prefs, devices=devices))
    return recipients


async def _claim_dedupe_key(
    db: AsyncSession,
    *,
    dedupe_key: str,
    user_id: int,
    company_id: int | None,
    category: NotificationCategory,
    event_type: str,
) -> NotificationDeliveryLog | None:
    """Insert a delivery log row atomically; return ``None`` if already delivered."""
    existing = await db.scalar(
        select(NotificationDeliveryLog.id).where(NotificationDeliveryLog.dedupe_key == dedupe_key)
    )
    if existing is not None:
        return None

    log_row = NotificationDeliveryLog(
        dedupe_key=dedupe_key[:200],
        user_id=user_id,
        company_id=company_id,
        category=category.value,
        event_type=event_type[:60],
        status=DeliveryStatus.SENT.value,
        sent_at=utc_now(),
    )
    try:
        async with db.begin_nested():
            db.add(log_row)
            await db.flush()
    except IntegrityError:
        return None
    return log_row


async def dispatch_to_recipient(
    db: AsyncSession,
    *,
    user_id: int,
    company_id: int | None,
    devices: Sequence[PushDevice],
    payload: PushPayload,
    category: NotificationCategory,
    dedupe_key: str,
    settings: Settings | None = None,
) -> DeliveryStatus | None:
    """Send ``payload`` to ``devices`` at most once per ``dedupe_key``.

    Returns ``None`` when ``dedupe_key`` was already sent previously.
    """
    if not devices:
        return None
    log_row = await _claim_dedupe_key(
        db,
        dedupe_key=dedupe_key,
        user_id=user_id,
        company_id=company_id,
        category=category,
        event_type=payload.event_type,
    )
    if log_row is None:
        return None

    cfg = settings or get_settings()
    sent_any = False
    unconfigured_only = True
    transient_failure = False
    invalid_device_ids: list[int] = []

    for device in devices:
        outcome = await transport.send_to_device(device, payload, settings=cfg)
        if outcome.sent:
            sent_any = True
            unconfigured_only = False
        elif outcome.invalid_token:
            unconfigured_only = False
            invalid_device_ids.append(device.id)
        elif outcome.error not in {"not_configured", "disabled"}:
            unconfigured_only = False
            transient_failure = True

    if invalid_device_ids:
        await db.execute(
            update(PushDevice)
            .where(PushDevice.id.in_(invalid_device_ids))
            .values(is_active=False, updated_at=utc_now())
        )

    if sent_any:
        log_row.status = DeliveryStatus.SENT.value
        return DeliveryStatus.SENT
    if unconfigured_only:
        # Remove the dedupe row when transport is simply disabled/unconfigured
        # so enabling push later does not lose upcoming alerts.
        await db.delete(log_row)
        await db.flush()
        return DeliveryStatus.SKIPPED_UNCONFIGURED
    if transient_failure:
        # Release the dedupe claim on transient push gateway failures (5xx,
        # timeouts, network faults) so the next sweep retries active devices.
        await db.delete(log_row)
        await db.flush()
        return DeliveryStatus.FAILED

    log_row.status = DeliveryStatus.FAILED.value
    await db.flush()
    return DeliveryStatus.FAILED


async def send_test_notification(
    db: AsyncSession,
    user: User,
    *,
    time_sensitive: bool = False,
    settings: Settings | None = None,
) -> TestPushResult:
    """Send a single immediate test notification to this user's active devices."""
    cfg = settings or get_settings()
    devices = list(
        await db.scalars(
            select(PushDevice).where(
                PushDevice.user_id == user.id,
                PushDevice.is_active.is_(True),
            )
        )
    )
    if not devices:
        return TestPushResult(attempted=0, sent=0, failed=0, reason="no_active_devices")

    prefs = await db.scalar(
        select(NotificationPreference).where(NotificationPreference.user_id == user.id)
    )
    allow_ts = time_sensitive and (True if prefs is None else bool(prefs.time_sensitive_enabled))
    lang = normalize_language(user.preferred_language)
    brand = brand_display_name()
    if lang == "en":
        title = f"Test notification from {brand}"
        body = (
            "Time-sensitive notifications are working on this device."
            if allow_ts
            else "Push notifications are active and working on this device."
        )
    else:
        title = f"Testvarsel fra {brand}"
        body = (
            "Tidssensitive varsler fungerer på denne enheten."
            if allow_ts
            else "Push-varsler er aktive og fungerer på denne enheten."
        )
    payload = PushPayload(
        title=title,
        body=body,
        category="test",
        event_type="test_push",
        channel_id="urgent_deadlines" if allow_ts else "general",
        time_sensitive=allow_ts,
        data={"type": "test_push", "route": "/notification-settings"},
    )

    sent = 0
    failed = 0
    last_error: str | None = None
    invalid_ids: list[int] = []
    for device in devices:
        outcome = await transport.send_to_device(device, payload, settings=cfg)
        if outcome.sent:
            sent += 1
        else:
            failed += 1
            last_error = outcome.error
            if outcome.invalid_token:
                invalid_ids.append(device.id)

    if invalid_ids:
        await db.execute(
            update(PushDevice)
            .where(PushDevice.id.in_(invalid_ids))
            .values(is_active=False, updated_at=utc_now())
        )
        await db.flush()

    return TestPushResult(
        attempted=len(devices),
        sent=sent,
        failed=failed,
        reason=None if sent > 0 else last_error,
    )


async def prune_old_delivery_logs(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    retention_days: int = _DELIVERY_LOG_RETENTION_DAYS,
) -> int:
    """Delete delivery deduplication logs older than ``retention_days`` (> 1 year)."""
    cutoff = (now or utc_now()) - timedelta(days=retention_days)
    result = await db.execute(
        delete(NotificationDeliveryLog).where(NotificationDeliveryLog.sent_at < cutoff)
    )
    return int(getattr(result, "rowcount", 0) or 0)
