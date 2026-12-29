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
from myntos.db.session import release_db_before_io, run_uninterruptible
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
    logger,
)


def snapshot_devices(devices: Sequence[PushDevice]) -> list[PushDevice]:
    """Copy plain scalar fields of ``PushDevice`` rows into detached instances.

    Prevents ``MissingGreenlet`` lazy reloads across per-recipient commits or
    session release around external APNs/Expo HTTP I/O.
    """
    return [
        PushDevice(
            id=d.id,
            user_id=d.user_id,
            installation_id=d.installation_id,
            platform=d.platform,
            device_name=d.device_name,
            expo_push_token=d.expo_push_token,
            native_push_token=d.native_push_token,
            apns_environment=d.apns_environment,
            app_version=d.app_version,
            is_active=d.is_active,
        )
        for d in devices
    ]


async def _deactivate_stale_devices(
    db: AsyncSession,
    *,
    user_id: int,
    stale_devices: Sequence[tuple[int, str, str | None, str | None]],
) -> None:
    """Deactivate rejected push devices only if owned by ``user_id`` and token unchanged.

    Prevents a slow APNs/Expo invalid-token response from clobbering a newer
    push token registered concurrently while the HTTP call was in flight.
    """
    now = utc_now()
    for dev_id, provider, failed_expo, failed_native in stale_devices:
        stmt = update(PushDevice).where(
            PushDevice.id == dev_id,
            PushDevice.user_id == user_id,
        )
        if provider == "apns":
            stmt = stmt.where(PushDevice.native_push_token == failed_native)
        elif provider == "expo":
            stmt = stmt.where(PushDevice.expo_push_token == failed_expo)
        else:
            stmt = stmt.where(
                PushDevice.expo_push_token == failed_expo,
                PushDevice.native_push_token == failed_native,
            )
        await db.execute(stmt.values(is_active=False, updated_at=now))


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
    key = dedupe_key[:200]
    existing = await db.scalar(
        select(NotificationDeliveryLog.id).where(NotificationDeliveryLog.dedupe_key == key)
    )
    if existing is not None:
        return None

    log_row = NotificationDeliveryLog(
        dedupe_key=key,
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

    # Snapshot IDs and device scalars BEFORE committing so sessions with
    # expire_on_commit=True never trigger MissingGreenlet lazy reloads.
    log_row_id = log_row.id
    device_snaps = [(d.id, d) for d in snapshot_devices(devices)]

    # Claim dedupe row and commit BEFORE outbound APNs/Expo HTTP I/O so no DB
    # connection or unique-index lock is held across external push calls, and a
    # later company's error/cancellation can never roll back already-sent dedupe
    # rows and cause duplicate pushes.
    if not db.in_nested_transaction():
        await db.commit()

    await release_db_before_io(db)

    cfg = settings or get_settings()
    sent_any = False
    unconfigured_only = True
    transient_failure = False
    stale_devices: list[tuple[int, str, str | None, str | None]] = []

    try:
        for dev_id, dev_snap in device_snaps:
            outcome = await transport.send_to_device(dev_snap, payload, settings=cfg)
            if outcome.sent:
                sent_any = True
                unconfigured_only = False
            elif outcome.invalid_token:
                unconfigured_only = False
                stale_devices.append(
                    (dev_id, outcome.provider, dev_snap.expo_push_token, dev_snap.native_push_token)
                )
            elif outcome.error not in {"not_configured", "disabled"}:
                unconfigured_only = False
                transient_failure = True
    except BaseException:

        async def _cleanup_aborted() -> None:
            await db.rollback()
            if stale_devices:
                await _deactivate_stale_devices(db, user_id=user_id, stale_devices=stale_devices)
            if not sent_any:
                reloaded = await db.scalar(
                    select(NotificationDeliveryLog)
                    .where(
                        NotificationDeliveryLog.id == log_row_id,
                        NotificationDeliveryLog.user_id == user_id,
                    )
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if reloaded is not None:
                    await db.delete(reloaded)
            if not db.in_nested_transaction():
                await db.commit()
            else:
                await db.flush()

        try:
            await run_uninterruptible(_cleanup_aborted())
        except Exception:
            logger.warning(
                "Could not clean up aborted push delivery log %d for user %d",
                log_row_id,
                user_id,
                exc_info=True,
            )
        raise

    async def _finalize() -> DeliveryStatus:
        if stale_devices:
            await _deactivate_stale_devices(db, user_id=user_id, stale_devices=stale_devices)
        reloaded = await db.scalar(
            select(NotificationDeliveryLog)
            .where(
                NotificationDeliveryLog.id == log_row_id,
                NotificationDeliveryLog.user_id == user_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if sent_any:
            if reloaded is not None:
                reloaded.status = DeliveryStatus.SENT.value
            result_status = DeliveryStatus.SENT
        elif unconfigured_only:
            # Remove the dedupe row when transport is simply disabled/unconfigured
            # so enabling push later does not lose upcoming alerts.
            if reloaded is not None:
                await db.delete(reloaded)
            result_status = DeliveryStatus.SKIPPED_UNCONFIGURED
        elif transient_failure:
            # Release the dedupe claim on transient push gateway failures (5xx,
            # timeouts, network faults) so the next sweep retries active devices.
            if reloaded is not None:
                await db.delete(reloaded)
            result_status = DeliveryStatus.FAILED
        else:
            if reloaded is not None:
                reloaded.status = DeliveryStatus.FAILED.value
            result_status = DeliveryStatus.FAILED

        if not db.in_nested_transaction():
            await db.commit()
        else:
            await db.flush()
        return result_status

    return await run_uninterruptible(_finalize())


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

    user_id = user.id
    device_snaps = [(d.id, d) for d in snapshot_devices(devices)]
    await release_db_before_io(db)

    sent = 0
    failed = 0
    last_error: str | None = None
    stale_devices: list[tuple[int, str, str | None, str | None]] = []
    for dev_id, dev_snap in device_snaps:
        outcome = await transport.send_to_device(dev_snap, payload, settings=cfg)
        if outcome.sent:
            sent += 1
        else:
            failed += 1
            last_error = outcome.error
            if outcome.invalid_token:
                stale_devices.append(
                    (dev_id, outcome.provider, dev_snap.expo_push_token, dev_snap.native_push_token)
                )

    if stale_devices:

        async def _deactivate_invalid() -> None:
            await _deactivate_stale_devices(db, user_id=user_id, stale_devices=stale_devices)
            if not db.in_nested_transaction():
                await db.commit()
            else:
                await db.flush()

        await run_uninterruptible(_deactivate_invalid())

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
