"""User push notification preferences, company mutes, and mobile device registration."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core import doc_mail
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.bank.payment_models import BankConsent
from myntos.domain.identity.models import CompanyMembership, User
from myntos.domain.ledger.models import Company
from myntos.domain.notifications.errors import InvalidPushDeviceError, PushCompanyNotFoundError
from myntos.domain.notifications.models import (
    DEFAULT_DEADLINE_EMAIL_STAGES_CSV,
    DEFAULT_DEADLINE_STAGES_CSV,
    DEFAULT_SUPPLIER_DUE_HOURS_CSV,
    DEFAULT_UNPAID_INVOICE_STAGES_CSV,
    ApnsEnvironment,
    NotificationCompanyMute,
    NotificationPreference,
    PushDevice,
    PushPlatform,
)
from myntos.domain.notifications.transport import _APNS_DEVICE_TOKEN_RE

from ._common import (
    _ACTIVE_CONSENT_STATUSES,
    _EXPO_TOKEN_RE,
    _INSTALLATION_ID_RE,
    _NATIVE_TOKEN_RE,
    _UTC,
    PreferencesSnapshot,
    _role_has_ledger_read,
    parse_deadline_email_stages,
    parse_deadline_stages,
    parse_supplier_due_hours,
    parse_unpaid_invoice_stages,
    serialize_deadline_stages,
    serialize_supplier_due_hours,
    serialize_unpaid_invoice_stages,
)


def _reject_control_chars(raw: str | None) -> None:
    if raw is not None and any(
        ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw if ch not in "\t\n\r"
    ):
        raise InvalidPushDeviceError("feltet inneholder ugyldige tegn")


def _sanitize_device_name(raw: str | None, platform: PushPlatform) -> str:
    _reject_control_chars(raw)
    cleaned = " ".join((raw or "").split()).strip()
    if not cleaned:
        return "iPhone" if platform is PushPlatform.IOS else "Android"
    return cleaned[:120]


def _validate_tokens(
    *,
    platform: PushPlatform,
    expo_push_token: str | None,
    native_push_token: str | None,
) -> tuple[str | None, str | None]:
    expo = (expo_push_token or "").strip() or None
    native = (native_push_token or "").strip() or None
    if expo is None and native is None:
        raise InvalidPushDeviceError(
            "Minst ett gyldig push-token (expo_push_token eller native_push_token) må oppgis."
        )
    if expo is not None and not _EXPO_TOKEN_RE.match(expo):
        raise InvalidPushDeviceError("Ugyldig format på Expo push-token.")
    if native is not None:
        if not _NATIVE_TOKEN_RE.match(native):
            raise InvalidPushDeviceError("Ugyldig format på enhetstoken.")
        if platform is PushPlatform.IOS and not _APNS_DEVICE_TOKEN_RE.match(native):
            raise InvalidPushDeviceError("Ugyldig format på enhetstoken.")
    return expo, native


async def _active_member_company_ids(
    db: AsyncSession, user_id: int, *, require_ledger_read: bool = False
) -> set[int]:
    rows = (
        await db.execute(
            select(CompanyMembership.company_id, CompanyMembership.role)
            .join(Company, Company.id == CompanyMembership.company_id)
            .where(
                CompanyMembership.user_id == user_id,
                Company.closed_at.is_(None),
            )
        )
    ).all()
    if not require_ledger_read:
        return {int(cid) for cid, _ in rows}
    return {int(cid) for cid, role in rows if _role_has_ledger_read(role)}


async def _active_psd2_company_ids(
    db: AsyncSession, company_ids: set[int], *, now: datetime | None = None
) -> list[int]:
    if not company_ids:
        return []
    ref = now or utc_now()
    ref_utc = ref.replace(tzinfo=_UTC) if ref.tzinfo is None else ref.astimezone(_UTC)
    consents = list(
        await db.scalars(
            select(BankConsent).where(
                BankConsent.company_id.in_(sorted(company_ids)),
                BankConsent.status.in_(_ACTIVE_CONSENT_STATUSES),
                BankConsent.revoked_at.is_(None),
            )
        )
    )
    active: set[int] = set()
    for consent in consents:
        if consent.expires_at is not None:
            exp = (
                consent.expires_at.replace(tzinfo=_UTC)
                if consent.expires_at.tzinfo is None
                else consent.expires_at.astimezone(_UTC)
            )
            if exp <= ref_utc:
                continue
        active.add(int(consent.company_id))
    return sorted(active)


async def get_preferences(
    db: AsyncSession,
    user: User,
    *,
    settings: Settings | None = None,
) -> PreferencesSnapshot:
    """Return this user's push notification settings, falling back to defaults."""
    cfg = settings or get_settings()
    prefs = await db.scalar(
        select(NotificationPreference).where(NotificationPreference.user_id == user.id)
    )
    member_company_ids = await _active_member_company_ids(db, user.id)
    books_company_ids = await _active_member_company_ids(db, user.id, require_ledger_read=True)
    psd2_company_ids = await _active_psd2_company_ids(db, books_company_ids)
    muted_rows = list(
        await db.scalars(
            select(NotificationCompanyMute.company_id).where(
                NotificationCompanyMute.user_id == user.id
            )
        )
    )
    muted_ids = sorted(int(cid) for cid in muted_rows if int(cid) in member_company_ids)
    device_count = int(
        await db.scalar(
            select(func.count(PushDevice.id)).where(
                PushDevice.user_id == user.id,
                PushDevice.is_active.is_(True),
            )
        )
        or 0
    )
    return PreferencesSnapshot(
        enabled=True if prefs is None else bool(prefs.enabled),
        incoming_invoices=True if prefs is None else bool(prefs.incoming_invoices),
        deadlines=True if prefs is None else bool(prefs.deadlines),
        unpaid_invoices=True if prefs is None else bool(prefs.unpaid_invoices),
        supplier_due_reminders=True if prefs is None else bool(prefs.supplier_due_reminders),
        approvals=True if prefs is None else bool(prefs.approvals),
        mva_threshold=True if prefs is None else bool(prefs.mva_threshold),
        time_sensitive_enabled=True if prefs is None else bool(prefs.time_sensitive_enabled),
        supplier_due_hours=parse_supplier_due_hours(
            DEFAULT_SUPPLIER_DUE_HOURS_CSV if prefs is None else prefs.supplier_due_hours
        ),
        deadline_stages=parse_deadline_stages(
            DEFAULT_DEADLINE_STAGES_CSV if prefs is None else prefs.deadline_stages
        ),
        unpaid_invoice_stages=parse_unpaid_invoice_stages(
            DEFAULT_UNPAID_INVOICE_STAGES_CSV if prefs is None else prefs.unpaid_invoice_stages
        ),
        deadline_email_enabled=False if prefs is None else bool(prefs.deadline_email_enabled),
        deadline_email_stages=parse_deadline_email_stages(
            DEFAULT_DEADLINE_EMAIL_STAGES_CSV if prefs is None else prefs.deadline_email_stages
        ),
        deadline_email_configured=doc_mail.is_eea_doc_mail_configured(),
        muted_company_ids=muted_ids,
        psd2_company_ids=psd2_company_ids,
        has_active_psd2=bool(psd2_company_ids),
        active_device_count=device_count,
        push_configured=cfg.push_transport_configured,
    )


def _apply_preference_updates(
    prefs: NotificationPreference,
    *,
    enabled: bool | None,
    incoming_invoices: bool | None,
    deadlines: bool | None,
    unpaid_invoices: bool | None,
    supplier_due_reminders: bool | None,
    approvals: bool | None,
    mva_threshold: bool | None,
    time_sensitive_enabled: bool | None,
    serialized_due_hours: str | None,
    serialized_deadline_stages: str | None,
    serialized_unpaid_stages: str | None,
    deadline_email_enabled: bool | None,
    serialized_deadline_email_stages: str | None,
    now: datetime,
) -> None:
    if enabled is not None:
        prefs.enabled = enabled
    if incoming_invoices is not None:
        prefs.incoming_invoices = incoming_invoices
    if deadlines is not None:
        prefs.deadlines = deadlines
    if unpaid_invoices is not None:
        prefs.unpaid_invoices = unpaid_invoices
    if supplier_due_reminders is not None:
        prefs.supplier_due_reminders = supplier_due_reminders
    if approvals is not None:
        prefs.approvals = approvals
    if mva_threshold is not None:
        prefs.mva_threshold = mva_threshold
    if time_sensitive_enabled is not None:
        prefs.time_sensitive_enabled = time_sensitive_enabled
    if serialized_due_hours is not None:
        prefs.supplier_due_hours = serialized_due_hours
    if serialized_deadline_stages is not None:
        prefs.deadline_stages = serialized_deadline_stages
    if serialized_unpaid_stages is not None:
        prefs.unpaid_invoice_stages = serialized_unpaid_stages
    if deadline_email_enabled is not None:
        prefs.deadline_email_enabled = deadline_email_enabled
    if serialized_deadline_email_stages is not None:
        prefs.deadline_email_stages = serialized_deadline_email_stages
    prefs.updated_at = now


# Avoid turning repeated identical device registrations into a PostgreSQL
# write/row-lock hotspot: only bump ``last_seen_at`` once every five minutes
# when no token or device metadata changed (same principle as ``auth.sessions``).
_DEVICE_LAST_SEEN_REFRESH = timedelta(minutes=5)


def _device_tokens_changed(
    device: PushDevice,
    *,
    expo_push_token: str | None,
    native_push_token: str | None,
) -> bool:
    if expo_push_token is not None and device.expo_push_token != expo_push_token:
        return True
    return native_push_token is not None and device.native_push_token != native_push_token


def _device_needs_update(
    device: PushDevice,
    *,
    platform: PushPlatform,
    device_name: str,
    expo_push_token: str | None,
    native_push_token: str | None,
    apns_environment: ApnsEnvironment,
    app_version: str | None,
    now: datetime,
) -> bool:
    if _device_tokens_changed(
        device,
        expo_push_token=expo_push_token,
        native_push_token=native_push_token,
    ):
        return True
    if (
        device.platform != platform.value
        or device.device_name != device_name
        or device.apns_environment != apns_environment.value
        or device.app_version != app_version
        or not device.is_active
    ):
        return True
    return (now - as_utc(device.last_seen_at)) >= _DEVICE_LAST_SEEN_REFRESH


def _apply_device_update(
    device: PushDevice,
    *,
    platform: PushPlatform,
    device_name: str,
    expo_push_token: str | None,
    native_push_token: str | None,
    apns_environment: ApnsEnvironment,
    app_version: str | None,
    now: datetime,
) -> None:
    platform_changed = device.platform != platform.value
    apns_env_changed = device.apns_environment != apns_environment.value
    device.platform = platform.value
    device.device_name = device_name
    if platform_changed:
        # Never carry tokens across iOS/Android platform changes (e.g. an
        # Android FCM token kept on an iOS row would fail APNs validation and
        # deactivate the device).
        device.expo_push_token = expo_push_token
        device.native_push_token = native_push_token
    else:
        if expo_push_token is not None:
            device.expo_push_token = expo_push_token
        if native_push_token is not None:
            device.native_push_token = native_push_token
        elif apns_env_changed and platform is PushPlatform.IOS:
            # An APNs token from the other environment (sandbox vs production)
            # is always rejected by Apple with BadDeviceToken.
            device.native_push_token = None
    device.apns_environment = apns_environment.value
    device.app_version = app_version
    device.is_active = True
    device.last_seen_at = now
    device.updated_at = now


async def update_preferences(
    db: AsyncSession,
    user: User,
    *,
    enabled: bool | None = None,
    incoming_invoices: bool | None = None,
    deadlines: bool | None = None,
    unpaid_invoices: bool | None = None,
    supplier_due_reminders: bool | None = None,
    approvals: bool | None = None,
    mva_threshold: bool | None = None,
    time_sensitive_enabled: bool | None = None,
    supplier_due_hours: list[int] | None = None,
    deadline_stages: list[str] | None = None,
    unpaid_invoice_stages: list[str] | None = None,
    deadline_email_enabled: bool | None = None,
    deadline_email_stages: list[str] | None = None,
    muted_company_ids: list[int] | None = None,
    settings: Settings | None = None,
) -> PreferencesSnapshot:
    """Partially update this user's push notification preferences and company mutes."""
    # Validate custom cadence lists and company memberships up front before mutating any DB row.
    serialized_due_hours = (
        serialize_supplier_due_hours(supplier_due_hours) if supplier_due_hours is not None else None
    )
    serialized_deadline_stages = (
        serialize_deadline_stages(deadline_stages) if deadline_stages is not None else None
    )
    serialized_unpaid_stages = (
        serialize_unpaid_invoice_stages(unpaid_invoice_stages)
        if unpaid_invoice_stages is not None
        else None
    )
    serialized_deadline_email_stages = (
        serialize_deadline_stages(deadline_email_stages)
        if deadline_email_stages is not None
        else None
    )
    requested_mutes: set[int] | None = None
    if muted_company_ids is not None:
        requested_mutes = {int(cid) for cid in muted_company_ids}
        member_ids = await _active_member_company_ids(db, user.id)
        if not requested_mutes.issubset(member_ids):
            # Same 404 semantics as company-scoped routes so foreign IDs cannot be probed.
            raise PushCompanyNotFoundError("Fant ikke selskapet.")

    now = utc_now()
    prefs = await db.scalar(
        select(NotificationPreference).where(NotificationPreference.user_id == user.id)
    )
    if prefs is None:
        candidate = NotificationPreference(user_id=user.id, updated_at=now)
        _apply_preference_updates(
            candidate,
            enabled=enabled,
            incoming_invoices=incoming_invoices,
            deadlines=deadlines,
            unpaid_invoices=unpaid_invoices,
            supplier_due_reminders=supplier_due_reminders,
            approvals=approvals,
            mva_threshold=mva_threshold,
            time_sensitive_enabled=time_sensitive_enabled,
            serialized_due_hours=serialized_due_hours,
            serialized_deadline_stages=serialized_deadline_stages,
            serialized_unpaid_stages=serialized_unpaid_stages,
            deadline_email_enabled=deadline_email_enabled,
            serialized_deadline_email_stages=serialized_deadline_email_stages,
            now=now,
        )
        try:
            async with db.begin_nested():
                db.add(candidate)
                await db.flush()
        except IntegrityError:
            # Concurrent first-time PATCH raced on uq_notification_preference_user;
            # reload the winning row and merge only this request's fields onto it.
            prefs = await db.scalar(
                select(NotificationPreference).where(NotificationPreference.user_id == user.id)
            )
            if prefs is None:
                raise
            _apply_preference_updates(
                prefs,
                enabled=enabled,
                incoming_invoices=incoming_invoices,
                deadlines=deadlines,
                unpaid_invoices=unpaid_invoices,
                supplier_due_reminders=supplier_due_reminders,
                approvals=approvals,
                mva_threshold=mva_threshold,
                time_sensitive_enabled=time_sensitive_enabled,
                serialized_due_hours=serialized_due_hours,
                serialized_deadline_stages=serialized_deadline_stages,
                serialized_unpaid_stages=serialized_unpaid_stages,
                deadline_email_enabled=deadline_email_enabled,
                serialized_deadline_email_stages=serialized_deadline_email_stages,
                now=now,
            )
    else:
        _apply_preference_updates(
            prefs,
            enabled=enabled,
            incoming_invoices=incoming_invoices,
            deadlines=deadlines,
            unpaid_invoices=unpaid_invoices,
            supplier_due_reminders=supplier_due_reminders,
            approvals=approvals,
            mva_threshold=mva_threshold,
            time_sensitive_enabled=time_sensitive_enabled,
            serialized_due_hours=serialized_due_hours,
            serialized_deadline_stages=serialized_deadline_stages,
            serialized_unpaid_stages=serialized_unpaid_stages,
            deadline_email_enabled=deadline_email_enabled,
            serialized_deadline_email_stages=serialized_deadline_email_stages,
            now=now,
        )

    if requested_mutes is not None:
        existing = {
            int(cid)
            for cid in await db.scalars(
                select(NotificationCompanyMute.company_id).where(
                    NotificationCompanyMute.user_id == user.id
                )
            )
        }
        to_remove = existing - requested_mutes
        to_add = requested_mutes - existing
        if to_remove:
            await db.execute(
                delete(NotificationCompanyMute).where(
                    NotificationCompanyMute.user_id == user.id,
                    NotificationCompanyMute.company_id.in_(to_remove),
                )
            )
        for cid in sorted(to_add):
            try:
                async with db.begin_nested():
                    db.add(NotificationCompanyMute(user_id=user.id, company_id=cid, created_at=now))
                    await db.flush()
            except IntegrityError:
                already = await db.scalar(
                    select(NotificationCompanyMute.id).where(
                        NotificationCompanyMute.user_id == user.id,
                        NotificationCompanyMute.company_id == cid,
                    )
                )
                if already is None:
                    raise

    await db.flush()
    return await get_preferences(db, user, settings=settings)


_MAX_DEVICES_PER_USER = 20


async def _prune_excess_devices(db: AsyncSession, user_id: int) -> None:
    """Keep at most ``_MAX_DEVICES_PER_USER`` push devices per user (newest active first)."""
    overflow_ids = list(
        await db.scalars(
            select(PushDevice.id)
            .where(PushDevice.user_id == user_id)
            .order_by(
                PushDevice.is_active.desc(),
                PushDevice.last_seen_at.desc(),
                PushDevice.id.desc(),
            )
            .offset(_MAX_DEVICES_PER_USER)
        )
    )
    if overflow_ids:
        await db.execute(
            delete(PushDevice).where(
                PushDevice.user_id == user_id,
                PushDevice.id.in_(overflow_ids),
            )
        )


async def register_device(
    db: AsyncSession,
    user: User,
    *,
    installation_id: str,
    platform: PushPlatform,
    device_name: str | None = None,
    expo_push_token: str | None = None,
    native_push_token: str | None = None,
    apns_environment: ApnsEnvironment = ApnsEnvironment.PRODUCTION,
    app_version: str | None = None,
) -> PushDevice:
    """Create or update a mobile push device registration for ``user``.

    Reassigning a phone to a new Myntos account (e.g. after an offline logout)
    removes the previous account's binding for the exact same push token so
    notifications never leak across accounts on a shared device.
    """
    install = installation_id.strip()
    if not _INSTALLATION_ID_RE.match(install):
        raise InvalidPushDeviceError("Ugyldig enhets-ID (installation_id).")

    expo, native = _validate_tokens(
        platform=platform,
        expo_push_token=expo_push_token,
        native_push_token=native_push_token,
    )
    clean_name = _sanitize_device_name(device_name, platform)
    _reject_control_chars(app_version)
    clean_version = (app_version or "").strip()[:32] or None
    now = utc_now()

    token_filters = []
    if expo is not None:
        token_filters.append(PushDevice.expo_push_token == expo)
    if native is not None:
        token_filters.append(PushDevice.native_push_token == native)

    detached_duplicates = False

    async def _detach_duplicate_tokens() -> None:
        nonlocal detached_duplicates
        if detached_duplicates or not token_filters:
            return
        # Remove any other registration holding the same physical push token:
        # both on other accounts (prevents cross-account notification leakage on
        # shared devices) and on older installations of this same user (prevents
        # duplicate alerts after app reinstall).
        await db.execute(
            delete(PushDevice).where(
                or_(
                    PushDevice.user_id != user.id,
                    PushDevice.installation_id != install,
                ),
                or_(*token_filters),
            )
        )
        detached_duplicates = True

    attempt = 0
    while True:
        device = await db.scalar(
            select(PushDevice).where(
                PushDevice.user_id == user.id,
                PushDevice.installation_id == install,
            )
        )
        if device is not None:
            if not _device_needs_update(
                device,
                platform=platform,
                device_name=clean_name,
                expo_push_token=expo,
                native_push_token=native,
                apns_environment=apns_environment,
                app_version=clean_version,
                now=now,
            ):
                # Identical active registration within the 5-minute refresh
                # window: return without dirtying the row or acquiring a
                # PostgreSQL row lock.
                return device
            if not device.is_active or _device_tokens_changed(
                device,
                expo_push_token=expo,
                native_push_token=native,
            ):
                await _detach_duplicate_tokens()
            _apply_device_update(
                device,
                platform=platform,
                device_name=clean_name,
                expo_push_token=expo,
                native_push_token=native,
                apns_environment=apns_environment,
                app_version=clean_version,
                now=now,
            )
            await db.flush()
            await _prune_excess_devices(db, user.id)
            return device

        # Clear stale bindings on other accounts or old installations holding
        # the same physical device token before inserting a new row (outside the
        # savepoint so a concurrent-insert retry preserves the detachment).
        await _detach_duplicate_tokens()

        candidate = PushDevice(
            user_id=user.id,
            installation_id=install,
            platform=platform.value,
            device_name=clean_name,
            expo_push_token=expo,
            native_push_token=native,
            apns_environment=apns_environment.value,
            app_version=clean_version,
            is_active=True,
            last_seen_at=now,
            created_at=now,
            updated_at=now,
        )
        try:
            async with db.begin_nested():
                db.add(candidate)
                await db.flush()
            await _prune_excess_devices(db, user.id)
            return candidate
        except IntegrityError:
            # Concurrent PUT /account/notifications/devices calls race on
            # uq_push_device_user_install when the same installation registers
            # in parallel (e.g. launch + push-token rotation listener or retry
            # bursts). Savepoint rollback preserves the outer token-detachment
            # DELETE; the next iteration loads and updates the winning row.
            if attempt >= 2:
                raise
            attempt += 1


async def list_devices(db: AsyncSession, user: User) -> list[PushDevice]:
    """List this user's registered push devices (newest first)."""
    rows = await db.scalars(
        select(PushDevice)
        .where(PushDevice.user_id == user.id)
        .order_by(PushDevice.last_seen_at.desc(), PushDevice.id.desc())
    )
    return list(rows)


async def unregister_device(db: AsyncSession, user: User, *, installation_id: str) -> bool:
    """Remove a push device binding for ``user`` (idempotent on sign-out)."""
    install = installation_id.strip()
    if not _INSTALLATION_ID_RE.match(install):
        return False
    result = await db.execute(
        delete(PushDevice).where(
            PushDevice.user_id == user.id,
            PushDevice.installation_id == install,
        )
    )
    return int(getattr(result, "rowcount", 0) or 0) > 0
