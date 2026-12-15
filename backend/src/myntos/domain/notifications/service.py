"""Push notification device registration, preferences, event dispatch, and sweeps.

Service functions that belong to HTTP requests flush and let the request
lifecycle commit, matching the rest of Myntos. Background triggers and the
periodic deadline sweep open their own short sessions and commit per step so a
single push failure never rolls back accounting writes.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, cast
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

if TYPE_CHECKING:
    from fastapi import BackgroundTasks, Request

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.i18n import normalize_language
from myntos.domain.attestering.models import (
    AttesteringRequest,
    AttesteringRule,
    RequiredApproverRole,
)
from myntos.domain.bank.payment_models import BankConsent, BankConsentStatus
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger.models import Company, FinancialYear
from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.models import MvaSecondNaering
from myntos.domain.mva.periods import PeriodType, parse_period_type
from myntos.domain.notifications import deadlines as deadline_rules
from myntos.domain.notifications import transport
from myntos.domain.notifications.errors import InvalidPushDeviceError, PushCompanyNotFoundError
from myntos.domain.notifications.models import (
    ALLOWED_DEADLINE_STAGES,
    ALLOWED_SUPPLIER_DUE_HOURS,
    ALLOWED_UNPAID_INVOICE_STAGES,
    DEFAULT_DEADLINE_STAGES_CSV,
    DEFAULT_SUPPLIER_DUE_HOURS_CSV,
    DEFAULT_UNPAID_INVOICE_STAGES_CSV,
    ApnsEnvironment,
    DeliveryStatus,
    NotificationCategory,
    NotificationCompanyMute,
    NotificationDeliveryLog,
    NotificationPreference,
    PushDevice,
    PushPlatform,
)
from myntos.domain.notifications.transport import PushPayload, brand_display_name

logger = logging.getLogger(__name__)

_INSTALLATION_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_EXPO_TOKEN_RE = re.compile(r"^(ExponentPushToken|ExpoPushToken)\[[A-Za-z0-9_.\-:=+/]{8,200}\]$")
_NATIVE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.\-:=+/]{16,512}$")

_FIRST_SWEEP_DELAY_SECONDS = 90
_DELIVERY_LOG_RETENTION_DAYS = 400
_PENDING_PUSH_TASKS: set[asyncio.Task[object]] = set()


async def _user_has_active_device(db: AsyncSession, user_id: int) -> bool:
    row = await db.scalar(
        select(PushDevice.id)
        .where(PushDevice.user_id == user_id, PushDevice.is_active.is_(True))
        .limit(1)
    )
    return row is not None


async def _company_has_active_device(db: AsyncSession, company_id: int) -> bool:
    row = await db.scalar(
        select(PushDevice.id)
        .join(CompanyMembership, CompanyMembership.user_id == PushDevice.user_id)
        .where(
            CompanyMembership.company_id == company_id,
            PushDevice.is_active.is_(True),
        )
        .limit(1)
    )
    return row is not None


def _resolve_sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    from myntos.api.v1.saft_innlesing import get_import_sessions

    provider = request.app.dependency_overrides.get(get_import_sessions, get_import_sessions)
    return cast(async_sessionmaker[AsyncSession], provider())


async def schedule_incoming_invoice_push(
    db: AsyncSession,
    request: Request,
    background: BackgroundTasks,
    *,
    company_id: int,
    channel: str,
    document_id: int,
    is_credit_note: bool = False,
    count: int = 1,
) -> None:
    """Commit and queue an incoming-invoice push only if the company has an active device."""
    if not await _company_has_active_device(db, company_id):
        return
    await db.commit()
    background.add_task(
        notify_incoming_invoice_bg,
        _resolve_sessions(request),
        company_id=company_id,
        channel=channel,
        document_id=document_id,
        is_credit_note=is_credit_note,
        count=count,
    )


async def schedule_attestering_push(
    db: AsyncSession,
    request: Request,
    background: BackgroundTasks,
    *,
    company_id: int,
    request_id: int,
    exclude_user_id: int | None = None,
) -> None:
    """Commit and queue an attestering push only if the company has an active device."""
    if not await _company_has_active_device(db, company_id):
        return
    await db.commit()
    background.add_task(
        notify_attestering_bg,
        _resolve_sessions(request),
        company_id=company_id,
        request_id=request_id,
        exclude_user_id=exclude_user_id,
    )


async def schedule_agent_approval_push(
    db: AsyncSession,
    request: Request,
    background: BackgroundTasks,
    *,
    user_id: int,
    company_id: int,
    approval_id: int,
) -> None:
    """Commit and queue an agent-approval push only if the key owner has an active device."""
    if not await _user_has_active_device(db, user_id):
        return
    await db.commit()
    background.add_task(
        notify_agent_approval_bg,
        _resolve_sessions(request),
        user_id=user_id,
        company_id=company_id,
        approval_id=approval_id,
    )


async def dispatch_agent_approval_task(
    db: AsyncSession,
    request: Request,
    *,
    user_id: int,
    company_id: int,
    approval_id: int,
) -> None:
    """Spawn a fire-and-forget push task after ``hold_for_approval`` commits."""
    if not await _user_has_active_device(db, user_id):
        return
    task: asyncio.Task[object] = asyncio.create_task(
        notify_agent_approval_bg(
            _resolve_sessions(request),
            user_id=user_id,
            company_id=company_id,
            approval_id=approval_id,
        )
    )
    _PENDING_PUSH_TASKS.add(task)
    task.add_done_callback(_PENDING_PUSH_TASKS.discard)


@dataclass(frozen=True)
class PreferencesSnapshot:
    enabled: bool
    incoming_invoices: bool
    deadlines: bool
    unpaid_invoices: bool
    supplier_due_reminders: bool
    approvals: bool
    time_sensitive_enabled: bool
    supplier_due_hours: list[int]
    deadline_stages: list[str]
    unpaid_invoice_stages: list[str]
    muted_company_ids: list[int]
    psd2_company_ids: list[int]
    has_active_psd2: bool
    active_device_count: int
    push_configured: bool


@dataclass(frozen=True)
class TestPushResult:
    attempted: int
    sent: int
    failed: int
    reason: str | None = None


@dataclass(frozen=True)
class SweepSummary:
    companies_checked: int = 0
    notifications_sent: int = 0
    notifications_skipped: int = 0
    notifications_failed: int = 0
    unpaid_companies_checked: int = 0
    unpaid_notifications_sent: int = 0
    supplier_due_companies_checked: int = 0
    supplier_due_notifications_sent: int = 0


_ACTIVE_CONSENT_STATUSES: tuple[str, ...] = (
    BankConsentStatus.AKTIV.value,
    BankConsentStatus.UTLOP_SNART.value,
)
_UTC = ZoneInfo("UTC")


def parse_supplier_due_hours(raw: str | None) -> list[int]:
    """Parse stored CSV of reminder hours, preserving canonical descending order."""
    if raw is None:
        return list(ALLOWED_SUPPLIER_DUE_HOURS)
    selected: set[int] = set()
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        try:
            val = int(cleaned)
        except ValueError:
            continue
        if val in ALLOWED_SUPPLIER_DUE_HOURS:
            selected.add(val)
    return [h for h in ALLOWED_SUPPLIER_DUE_HOURS if h in selected]


def serialize_supplier_due_hours(hours: Sequence[int]) -> str:
    """Validate and canonically serialize a user's selected due-date reminder hours."""
    selected: set[int] = set()
    for h in hours:
        if h not in ALLOWED_SUPPLIER_DUE_HOURS:
            raise InvalidPushDeviceError(
                "Ugyldig påminnelsestidspunkt. Tillatte verdier er 48, 24, 6 og 0 timer."
            )
        selected.add(h)
    return ",".join(str(h) for h in ALLOWED_SUPPLIER_DUE_HOURS if h in selected)


def parse_deadline_stages(raw: str | None) -> list[str]:
    """Parse stored CSV of statutory deadline stages in canonical order."""
    if raw is None:
        return list(ALLOWED_DEADLINE_STAGES)
    selected = {part.strip() for part in raw.split(",") if part.strip() in ALLOWED_DEADLINE_STAGES}
    return [stage for stage in ALLOWED_DEADLINE_STAGES if stage in selected]


def serialize_deadline_stages(stages: Sequence[str]) -> str:
    """Validate and canonically serialize selected statutory deadline stages."""
    selected: set[str] = set()
    for stage in stages:
        cleaned = stage.strip()
        if cleaned not in ALLOWED_DEADLINE_STAGES:
            raise InvalidPushDeviceError("Ugyldig fristpåminnelse valgt.")
        selected.add(cleaned)
    return ",".join(stage for stage in ALLOWED_DEADLINE_STAGES if stage in selected)


def parse_unpaid_invoice_stages(raw: str | None) -> list[str]:
    """Parse stored CSV of unpaid outgoing invoice reminder stages in canonical order."""
    if raw is None:
        return list(ALLOWED_UNPAID_INVOICE_STAGES)
    selected = {
        part.strip() for part in raw.split(",") if part.strip() in ALLOWED_UNPAID_INVOICE_STAGES
    }
    return [stage for stage in ALLOWED_UNPAID_INVOICE_STAGES if stage in selected]


def serialize_unpaid_invoice_stages(stages: Sequence[str]) -> str:
    """Validate and canonically serialize selected unpaid-invoice reminder stages."""
    selected: set[str] = set()
    for stage in stages:
        cleaned = stage.strip()
        if cleaned not in ALLOWED_UNPAID_INVOICE_STAGES:
            raise InvalidPushDeviceError("Ugyldig påminnelsessteg for ubetalte fakturaer.")
        selected.add(cleaned)
    return ",".join(stage for stage in ALLOWED_UNPAID_INVOICE_STAGES if stage in selected)


@dataclass(frozen=True)
class _Recipient:
    user: User
    prefs: NotificationPreference | None
    devices: list[PushDevice]

    @property
    def allow_time_sensitive(self) -> bool:
        return True if self.prefs is None else bool(self.prefs.time_sensitive_enabled)


def _category_enabled(prefs: NotificationPreference | None, category: NotificationCategory) -> bool:
    if prefs is None:
        return True
    if not prefs.enabled:
        return False
    return bool(getattr(prefs, category.value, True))


def _sanitize_device_name(raw: str | None, platform: PushPlatform) -> str:
    cleaned = " ".join((raw or "").split()).strip()
    if not cleaned:
        return "iPhone" if platform is PushPlatform.IOS else "Android"
    return cleaned[:120]


def _validate_tokens(
    *,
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
    if native is not None and not _NATIVE_TOKEN_RE.match(native):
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
    return {int(cid) for cid, role in rows if has_permission(role, Permission.LEDGER_READ)}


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
        muted_company_ids=muted_ids,
        psd2_company_ids=psd2_company_ids,
        has_active_psd2=bool(psd2_company_ids),
        active_device_count=device_count,
        push_configured=cfg.push_transport_configured,
    )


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
    time_sensitive_enabled: bool | None = None,
    supplier_due_hours: list[int] | None = None,
    deadline_stages: list[str] | None = None,
    unpaid_invoice_stages: list[str] | None = None,
    muted_company_ids: list[int] | None = None,
    settings: Settings | None = None,
) -> PreferencesSnapshot:
    """Partially update this user's push notification preferences and company mutes."""
    # Validate custom cadence lists up front before creating/mutating any DB row.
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

    prefs = await db.scalar(
        select(NotificationPreference).where(NotificationPreference.user_id == user.id)
    )
    now = utc_now()
    if prefs is None:
        prefs = NotificationPreference(user_id=user.id, updated_at=now)
        db.add(prefs)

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
    if time_sensitive_enabled is not None:
        prefs.time_sensitive_enabled = time_sensitive_enabled
    if serialized_due_hours is not None:
        prefs.supplier_due_hours = serialized_due_hours
    if serialized_deadline_stages is not None:
        prefs.deadline_stages = serialized_deadline_stages
    if serialized_unpaid_stages is not None:
        prefs.unpaid_invoice_stages = serialized_unpaid_stages
    prefs.updated_at = now

    if muted_company_ids is not None:
        requested = {int(cid) for cid in muted_company_ids}
        member_ids = await _active_member_company_ids(db, user.id)
        if not requested.issubset(member_ids):
            # Same 404 semantics as company-scoped routes so foreign IDs cannot be probed.
            raise PushCompanyNotFoundError("Fant ikke selskapet.")

        existing = {
            int(cid)
            for cid in await db.scalars(
                select(NotificationCompanyMute.company_id).where(
                    NotificationCompanyMute.user_id == user.id
                )
            )
        }
        to_remove = existing - requested
        to_add = requested - existing
        if to_remove:
            await db.execute(
                delete(NotificationCompanyMute).where(
                    NotificationCompanyMute.user_id == user.id,
                    NotificationCompanyMute.company_id.in_(to_remove),
                )
            )
        for cid in sorted(to_add):
            db.add(NotificationCompanyMute(user_id=user.id, company_id=cid, created_at=now))

    await db.flush()
    return await get_preferences(db, user, settings=settings)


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
        expo_push_token=expo_push_token,
        native_push_token=native_push_token,
    )
    clean_name = _sanitize_device_name(device_name, platform)
    clean_version = (app_version or "").strip()[:32] or None
    now = utc_now()

    # Clear stale bindings on *other* accounts holding the same physical device token.
    token_filters = []
    if expo is not None:
        token_filters.append(PushDevice.expo_push_token == expo)
    if native is not None:
        token_filters.append(PushDevice.native_push_token == native)
    if token_filters:
        await db.execute(
            delete(PushDevice).where(
                PushDevice.user_id != user.id,
                or_(*token_filters),
            )
        )

    device = await db.scalar(
        select(PushDevice).where(
            PushDevice.user_id == user.id,
            PushDevice.installation_id == install,
        )
    )
    if device is None:
        device = PushDevice(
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
        db.add(device)
    else:
        device.platform = platform.value
        device.device_name = clean_name
        if expo is not None:
            device.expo_push_token = expo
        if native is not None:
            device.native_push_token = native
        device.apns_environment = apns_environment.value
        device.app_version = clean_version
        device.is_active = True
        device.last_seen_at = now
        device.updated_at = now

    await db.flush()
    return device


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
    if not install:
        return False
    result = await db.execute(
        delete(PushDevice).where(
            PushDevice.user_id == user.id,
            PushDevice.installation_id == install,
        )
    )
    return int(getattr(result, "rowcount", 0) or 0) > 0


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

    log_row.status = DeliveryStatus.FAILED.value
    await db.flush()
    return DeliveryStatus.FAILED


def _incoming_invoice_payload(
    *,
    company_id: int,
    channel: str,
    document_id: int,
    is_credit_note: bool,
    count: int,
    language: str,
) -> PushPayload:
    lang = normalize_language(language)
    brand = brand_display_name()
    route = (
        f"/innkommende/ehf/{document_id}"
        if channel == "ehf"
        else f"/innkommende/epost/{document_id}"
        if count == 1
        else "/innkommende"
    )
    if lang == "en":
        if is_credit_note:
            title = "New credit note received"
            body = f"A new incoming credit note is waiting in Incoming. Open {brand} to review."
        elif count > 1:
            title = f"{count} new invoices received"
            body = f"New incoming attachments are waiting in Incoming. Open {brand} to review."
        else:
            title = "New invoice received"
            body = (
                f"A new incoming invoice is waiting in Incoming. Open {brand} to review and book."
            )
    elif is_credit_note:
        title = "Ny kreditnota mottatt"
        body = f"En ny innkommende kreditnota venter i Innkommende. Åpne {brand} for å se den."
    elif count > 1:
        title = f"{count} nye fakturaer mottatt"
        body = f"Nye vedlegg venter i Innkommende. Åpne {brand} for å gjennomgå og bokføre."
    else:
        title = "Ny faktura mottatt"
        body = f"En ny innkommende faktura venter i Innkommende. Åpne {brand} for å bokføre."

    return PushPayload(
        title=title,
        body=body,
        category=NotificationCategory.INCOMING_INVOICES.value,
        event_type=f"incoming_{channel}",
        channel_id="invoices",
        time_sensitive=False,
        data={
            "type": f"incoming_{channel}",
            "company_id": company_id,
            "route": route,
            "document_id": document_id,
        },
    )


async def notify_incoming_invoice(
    db: AsyncSession,
    *,
    company_id: int,
    channel: str,
    document_id: int,
    is_credit_note: bool = False,
    count: int = 1,
    settings: Settings | None = None,
) -> int:
    """Push-notify eligible members when an incoming EHF or e-mail invoice arrives."""
    recipients = await _eligible_company_recipients(
        db,
        company_id,
        category=NotificationCategory.INCOMING_INVOICES,
    )
    sent = 0
    for rec in recipients:
        payload = _incoming_invoice_payload(
            company_id=company_id,
            channel=channel,
            document_id=document_id,
            is_credit_note=is_credit_note,
            count=count,
            language=rec.user.preferred_language,
        )
        dedupe_key = f"user:{rec.user.id}:incoming:{company_id}:{channel}:{document_id}"
        status = await dispatch_to_recipient(
            db,
            user_id=rec.user.id,
            company_id=company_id,
            devices=rec.devices,
            payload=payload,
            category=NotificationCategory.INCOMING_INVOICES,
            dedupe_key=dedupe_key,
            settings=settings,
        )
        if status is DeliveryStatus.SENT:
            sent += 1
    return sent


async def notify_incoming_invoice_bg(
    sessions: async_sessionmaker[AsyncSession],
    *,
    company_id: int,
    channel: str,
    document_id: int,
    is_credit_note: bool = False,
    count: int = 1,
) -> None:
    """Fire-and-forget background wrapper for incoming invoice push notifications."""
    try:
        async with sessions() as db:
            await notify_incoming_invoice(
                db,
                company_id=company_id,
                channel=channel,
                document_id=document_id,
                is_credit_note=is_credit_note,
                count=count,
            )
            await db.commit()
    except Exception as exc:
        logger.warning(
            "Incoming invoice push dispatch failed for company %d: %s",
            company_id,
            type(exc).__name__,
        )


def _attestering_payload(*, company_id: int, request_id: int, language: str) -> PushPayload:
    lang = normalize_language(language)
    brand = brand_display_name()
    if lang == "en":
        title = "Approval required"
        body = f"A new bill or expense claim is waiting for your approval in {brand}."
    else:
        title = "Venter på attestering"
        body = f"Et nytt bilag eller utlegg venter på din attestering i {brand}."
    return PushPayload(
        title=title,
        body=body,
        category=NotificationCategory.APPROVALS.value,
        event_type="attestering_request",
        channel_id="approvals",
        time_sensitive=False,
        data={
            "type": "attestering_request",
            "company_id": company_id,
            "route": "/alerts",
            "request_id": request_id,
        },
    )


async def notify_attestering_request(
    db: AsyncSession,
    *,
    company_id: int,
    request_id: int,
    exclude_user_id: int | None = None,
    settings: Settings | None = None,
) -> int:
    """Notify eligible approvers when a supplier invoice or travel claim awaits approval."""
    req = await db.scalar(
        select(AttesteringRequest).where(
            AttesteringRequest.id == request_id,
            AttesteringRequest.company_id == company_id,
        )
    )
    if req is None:
        return 0

    rule: AttesteringRule | None = None
    if req.matched_rule_id is not None:
        rule = await db.scalar(
            select(AttesteringRule).where(
                AttesteringRule.id == req.matched_rule_id,
                AttesteringRule.company_id == company_id,
            )
        )

    only_users: set[int] | None = (
        {rule.approver_user_id} if rule is not None and rule.approver_user_id is not None else None
    )
    required_role = rule.required_role if rule is not None else RequiredApproverRole.ADMIN.value
    required_perm = (
        Permission.ORGANIZATION_MANAGE
        if required_role in {RequiredApproverRole.ADMIN.value, RequiredApproverRole.OWNER.value}
        else Permission.LEDGER_WRITE
    )
    recipients = await _eligible_company_recipients(
        db,
        company_id,
        category=NotificationCategory.APPROVALS,
        required_permission=required_perm,
        exclude_user_id=exclude_user_id,
        only_user_ids=only_users,
    )
    sent = 0
    for rec in recipients:
        payload = _attestering_payload(
            company_id=company_id,
            request_id=request_id,
            language=rec.user.preferred_language,
        )
        dedupe_key = f"user:{rec.user.id}:attestering:{company_id}:{request_id}"
        status = await dispatch_to_recipient(
            db,
            user_id=rec.user.id,
            company_id=company_id,
            devices=rec.devices,
            payload=payload,
            category=NotificationCategory.APPROVALS,
            dedupe_key=dedupe_key,
            settings=settings,
        )
        if status is DeliveryStatus.SENT:
            sent += 1
    return sent


async def notify_attestering_bg(
    sessions: async_sessionmaker[AsyncSession],
    *,
    company_id: int,
    request_id: int,
    exclude_user_id: int | None = None,
) -> None:
    """Background wrapper for attestering approval push notifications."""
    try:
        async with sessions() as db:
            await notify_attestering_request(
                db,
                company_id=company_id,
                request_id=request_id,
                exclude_user_id=exclude_user_id,
            )
            await db.commit()
    except Exception as exc:
        logger.warning(
            "Attestering push dispatch failed for company %d: %s",
            company_id,
            type(exc).__name__,
        )


def _agent_approval_payload(
    *,
    company_id: int,
    approval_id: int,
    language: str,
    allow_time_sensitive: bool,
) -> PushPayload:
    lang = normalize_language(language)
    brand = brand_display_name()
    if lang == "en":
        title = "Approval requested"
        body = f"An AI agent or integration is waiting for your approval in {brand}."
    else:
        title = "Godkjenning venter"
        body = f"En KI-agent eller integrasjon venter på din godkjenning i {brand}."
    return PushPayload(
        title=title,
        body=body,
        category=NotificationCategory.APPROVALS.value,
        event_type="agent_approval",
        channel_id="approvals",
        time_sensitive=allow_time_sensitive,
        data={
            "type": "agent_approval",
            "company_id": company_id,
            "route": "/alerts",
            "approval_id": approval_id,
        },
    )


async def notify_agent_approval(
    db: AsyncSession,
    *,
    user_id: int,
    company_id: int,
    approval_id: int,
    settings: Settings | None = None,
) -> int:
    """Notify the owner of an AI agent key when a held action needs human sign-off."""
    recipients = await _eligible_company_recipients(
        db,
        company_id,
        category=NotificationCategory.APPROVALS,
        only_user_ids={user_id},
    )
    sent = 0
    for rec in recipients:
        payload = _agent_approval_payload(
            company_id=company_id,
            approval_id=approval_id,
            language=rec.user.preferred_language,
            allow_time_sensitive=rec.allow_time_sensitive,
        )
        dedupe_key = f"user:{rec.user.id}:agent_approval:{company_id}:{approval_id}"
        status = await dispatch_to_recipient(
            db,
            user_id=rec.user.id,
            company_id=company_id,
            devices=rec.devices,
            payload=payload,
            category=NotificationCategory.APPROVALS,
            dedupe_key=dedupe_key,
            settings=settings,
        )
        if status is DeliveryStatus.SENT:
            sent += 1
    return sent


async def notify_agent_approval_bg(
    sessions: async_sessionmaker[AsyncSession],
    *,
    user_id: int,
    company_id: int,
    approval_id: int,
) -> None:
    """Background wrapper for AI agent approval push notifications."""
    try:
        async with sessions() as db:
            await notify_agent_approval(
                db,
                user_id=user_id,
                company_id=company_id,
                approval_id=approval_id,
            )
            await db.commit()
    except Exception as exc:
        logger.warning(
            "Agent approval push dispatch failed for company %d: %s",
            company_id,
            type(exc).__name__,
        )


def _unpaid_invoice_payload(
    *,
    company_id: int,
    sales_document_id: int,
    days_overdue: int,
    language: str,
    allow_time_sensitive: bool,
) -> PushPayload:
    lang = normalize_language(language)
    brand = brand_display_name()
    is_urgent = days_overdue >= 14 and allow_time_sensitive
    if lang == "en":
        title = "Unpaid invoice past due"
        body = (
            f"An issued sales invoice is still unpaid {days_overdue} days after due date. "
            f"Open {brand} to follow up or send a reminder."
        )
    else:
        title = "Ubetalt faktura over forfall"
        body = (
            f"En utgående faktura er fortsatt ubetalt {days_overdue} dager etter forfall. "
            f"Åpne {brand} for å følge opp eller sende purring."
        )
    return PushPayload(
        title=title,
        body=body,
        category=NotificationCategory.UNPAID_INVOICES.value,
        event_type="unpaid_invoice",
        channel_id="invoices",
        time_sensitive=is_urgent,
        data={
            "type": "unpaid_invoice",
            "company_id": company_id,
            "route": f"/faktura/{sales_document_id}",
            "document_id": sales_document_id,
        },
    )


async def notify_unpaid_invoice(
    db: AsyncSession,
    *,
    company_id: int,
    sales_document_id: int,
    days_overdue: int,
    stage: str,
    settings: Settings | None = None,
) -> int:
    """Push-notify eligible members when PSD2 sync confirms an overdue invoice is unpaid."""
    recipients = await _eligible_company_recipients(
        db,
        company_id,
        category=NotificationCategory.UNPAID_INVOICES,
    )
    sent = 0
    for rec in recipients:
        allowed_stages = parse_unpaid_invoice_stages(
            DEFAULT_UNPAID_INVOICE_STAGES_CSV
            if rec.prefs is None
            else rec.prefs.unpaid_invoice_stages
        )
        if stage not in allowed_stages:
            continue
        payload = _unpaid_invoice_payload(
            company_id=company_id,
            sales_document_id=sales_document_id,
            days_overdue=days_overdue,
            language=rec.user.preferred_language,
            allow_time_sensitive=rec.allow_time_sensitive,
        )
        dedupe_key = f"user:{rec.user.id}:unpaid:{company_id}:{sales_document_id}:{stage}"
        status = await dispatch_to_recipient(
            db,
            user_id=rec.user.id,
            company_id=company_id,
            devices=rec.devices,
            payload=payload,
            category=NotificationCategory.UNPAID_INVOICES,
            dedupe_key=dedupe_key,
            settings=settings,
        )
        if status is DeliveryStatus.SENT:
            sent += 1
    return sent


def _unplanned_bill_payload(
    *,
    company_id: int,
    source: str,
    bill_id: int,
    due_date: date,
    hours_before: int,
    route: str,
    language: str,
    allow_time_sensitive: bool,
) -> PushPayload:
    lang = normalize_language(language)
    brand = brand_display_name()
    due_nb = due_date.strftime("%d.%m.%Y")
    due_en = due_date.isoformat()
    is_urgent = hours_before in {6, 0} and allow_time_sensitive
    channel_id = "urgent_deadlines" if hours_before in {6, 0} else "invoices"

    if lang == "en":
        if hours_before == 48:
            title = "Invoice due in 48 hours"
            body = (
                f"No payment is scheduled for an incoming invoice due {due_en}. "
                f"Open {brand} to schedule payment."
            )
        elif hours_before == 24:
            title = "Invoice due tomorrow"
            body = (
                f"No payment is scheduled for an incoming invoice due {due_en}. "
                f"Open {brand} to review and pay."
            )
        elif hours_before == 6:
            title = "Invoice due in 6 hours"
            body = (
                f"Urgent: no payment is scheduled for an invoice due today ({due_en}). "
                f"Open {brand} to pay before bank cutoff."
            )
        else:
            title = "Invoice due now"
            body = (
                f"Urgent: payment deadline reached today ({due_en}) with no payment scheduled. "
                f"Open {brand} immediately."
            )
    elif hours_before == 48:
        title = "Faktura forfaller om 48 timer"
        body = (
            f"Ingen betaling er planlagt for en innkommende faktura med forfall {due_nb}. "
            f"Åpne {brand} for å planlegge betaling."
        )
    elif hours_before == 24:
        title = "Faktura forfaller i morgen"
        body = (
            f"Ingen betaling er planlagt for en innkommende faktura med forfall {due_nb}. "
            f"Åpne {brand} for å se og betale."
        )
    elif hours_before == 6:
        title = "6 timer til betalingsfrist"
        body = (
            f"Haster: ingen betaling er planlagt for en faktura som forfaller i dag ({due_nb}). "
            f"Åpne {brand} før bankens frist."
        )
    else:
        title = "Faktura forfaller nå"
        body = (
            f"Haster: forfallsdato ({due_nb}) er nådd uten planlagt betaling. "
            f"Åpne {brand} for å betale."
        )

    return PushPayload(
        title=title,
        body=body,
        category=NotificationCategory.SUPPLIER_DUE.value,
        event_type=f"supplier_due_{hours_before}h",
        channel_id=channel_id,
        time_sensitive=is_urgent,
        data={
            "type": f"supplier_due_{hours_before}h",
            "company_id": company_id,
            "route": route,
            "source": source,
            "bill_id": bill_id,
        },
    )


async def notify_unplanned_bill_due(
    db: AsyncSession,
    *,
    company_id: int,
    source: str,
    bill_id: int,
    due_date: date,
    hours_before: int,
    route: str,
    settings: Settings | None = None,
) -> int:
    """Push-notify eligible members when an incoming/supplier bill nears due without payment."""
    recipients = await _eligible_company_recipients(
        db,
        company_id,
        category=NotificationCategory.SUPPLIER_DUE,
    )
    sent = 0
    for rec in recipients:
        selected_hours = parse_supplier_due_hours(
            DEFAULT_SUPPLIER_DUE_HOURS_CSV if rec.prefs is None else rec.prefs.supplier_due_hours
        )
        if hours_before not in selected_hours:
            continue
        payload = _unplanned_bill_payload(
            company_id=company_id,
            source=source,
            bill_id=bill_id,
            due_date=due_date,
            hours_before=hours_before,
            route=route,
            language=rec.user.preferred_language,
            allow_time_sensitive=rec.allow_time_sensitive,
        )
        dedupe_key = f"user:{rec.user.id}:bill_due:{company_id}:{source}:{bill_id}:{hours_before}h"
        status = await dispatch_to_recipient(
            db,
            user_id=rec.user.id,
            company_id=company_id,
            devices=rec.devices,
            payload=payload,
            category=NotificationCategory.SUPPLIER_DUE,
            dedupe_key=dedupe_key,
            settings=settings,
        )
        if status is DeliveryStatus.SENT:
            sent += 1
    return sent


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


def _mva_period_types_for_company(
    company: Company, second: MvaSecondNaering | None
) -> dict[str | None, PeriodType]:
    main_cat = naering_module.main_category(company)
    if main_cat is Meldingskategori.OMVENDT_AVGIFTSPLIKT:
        main_pt = PeriodType.TRE_MAANEDER
    else:
        main_pt = parse_period_type(company.vat_period_type)

    if second is None:
        return {None: main_pt}

    second_pt = parse_period_type(second.period_type)
    second_cat = (
        Meldingskategori.ALMINNELIG
        if main_cat is Meldingskategori.PRIMAERNAERING
        else Meldingskategori.PRIMAERNAERING
    )
    return {
        None: main_pt,
        main_cat.value: main_pt,
        second_cat.value: second_pt,
    }


async def sweep_deadlines(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> SweepSummary:
    """Evaluate statutory legal-document notifications for all companies with active devices."""
    cfg = settings or get_settings()
    if not cfg.push_notifications_enabled:
        return SweepSummary()

    # Fast-path: zero active push devices means zero deadline work needed.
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
        return SweepSummary()

    # Filter out users who disabled master or deadlines switch globally.
    prefs_by_user = {
        row.user_id: row
        for row in await db.scalars(
            select(NotificationPreference).where(
                NotificationPreference.user_id.in_(active_user_ids)
            )
        )
    }
    deadline_user_ids = [
        uid
        for uid in active_user_ids
        if _category_enabled(prefs_by_user.get(uid), NotificationCategory.DEADLINES)
    ]
    if not deadline_user_ids:
        return SweepSummary()

    # Find every open company that at least one eligible (non-employee) push user belongs to.
    membership_rows = (
        await db.execute(
            select(CompanyMembership.company_id, CompanyMembership.role)
            .join(Company, Company.id == CompanyMembership.company_id)
            .where(
                CompanyMembership.user_id.in_(deadline_user_ids),
                Company.closed_at.is_(None),
            )
        )
    ).all()
    company_ids = sorted(
        {int(cid) for cid, role_str in membership_rows if _role_has_ledger_read(role_str)}
    )
    if not company_ids:
        return SweepSummary()

    companies = list(
        await db.scalars(
            select(Company).where(Company.id.in_(company_ids), Company.closed_at.is_(None))
        )
    )
    if not companies:
        return SweepSummary()

    current = now or utc_now()
    today_oslo = current.astimezone(deadline_rules.OSLO_TZ).date()

    # Constant-query batch computation of every company's deadlines and delivery state.
    from myntos.domain.frister import service as frister_service

    frister_by_company = await frister_service.for_companies(db, companies, today_oslo)

    # Batch-load supplemental facts for exact ``first_deliverable_at`` calculation.
    second_by_company = {
        row.company_id: row
        for row in await db.scalars(
            select(MvaSecondNaering).where(MvaSecondNaering.company_id.in_(company_ids))
        )
    }
    closed_years_by_company: dict[int, dict[int, datetime]] = {}
    for fy in await db.scalars(
        select(FinancialYear).where(
            FinancialYear.company_id.in_(company_ids),
            FinancialYear.closed_at.is_not(None),
        )
    ):
        if fy.closed_at is not None:
            closed_years_by_company.setdefault(fy.company_id, {})[fy.year] = fy.closed_at

    payroll_posted_by_company: dict[int, dict[tuple[int, int], datetime]] = {}
    payroll_rows = (
        await db.execute(
            select(
                PayrollRun.company_id,
                PayrollRun.year,
                PayrollRun.month,
                func.min(PayrollRun.posted_at),
            )
            .where(
                PayrollRun.company_id.in_(company_ids),
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRun.posted_at.is_not(None),
            )
            .group_by(PayrollRun.company_id, PayrollRun.year, PayrollRun.month)
        )
    ).all()
    for cid, yr, mo, first_posted in payroll_rows:
        if first_posted is not None:
            payroll_posted_by_company.setdefault(int(cid), {})[(int(yr), int(mo))] = first_posted

    sent_count = 0
    skipped_count = 0
    failed_count = 0

    for company in companies:
        frister = frister_by_company.get(company.id)
        if frister is None or not frister.frister:
            continue
        ctx = deadline_rules.CompanyDeadlineContext(
            company_id=company.id,
            wound_up_on=company.wound_up_on,
            mva_period_types=_mva_period_types_for_company(
                company, second_by_company.get(company.id)
            ),
            year_closed_at=closed_years_by_company.get(company.id, {}),
            payroll_posted_at=payroll_posted_by_company.get(company.id, {}),
        )
        due_items: list[deadline_rules.DueDeadlineNotification] = []
        for frist in frister.frister:
            due_items.extend(deadline_rules.evaluate_due_for_frist(frist, ctx, now=current))
        if not due_items:
            continue

        recipients = await _eligible_company_recipients(
            db,
            company.id,
            category=NotificationCategory.DEADLINES,
        )
        if not recipients:
            continue

        for item in due_items:
            for rec in recipients:
                selected_stages = parse_deadline_stages(
                    DEFAULT_DEADLINE_STAGES_CSV if rec.prefs is None else rec.prefs.deadline_stages
                )
                if item.stage.value not in selected_stages:
                    continue
                payload = deadline_rules.build_deadline_payload(
                    item,
                    language=rec.user.preferred_language,
                    now=current,
                    allow_time_sensitive=rec.allow_time_sensitive,
                )
                dedupe_key = f"user:{rec.user.id}:{item.event_key}"
                status = await dispatch_to_recipient(
                    db,
                    user_id=rec.user.id,
                    company_id=company.id,
                    devices=rec.devices,
                    payload=payload,
                    category=NotificationCategory.DEADLINES,
                    dedupe_key=dedupe_key,
                    settings=cfg,
                )
                if status is DeliveryStatus.SENT:
                    sent_count += 1
                elif status is DeliveryStatus.FAILED:
                    failed_count += 1
                else:
                    skipped_count += 1

    return SweepSummary(
        companies_checked=len(companies),
        notifications_sent=sent_count,
        notifications_skipped=skipped_count,
        notifications_failed=failed_count,
    )


def _role_has_ledger_read(role_str: str) -> bool:
    try:
        role = OrganizationRole(role_str)
    except ValueError:
        return False
    return has_permission(role, Permission.LEDGER_READ)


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


async def sweep_once(
    sessions: async_sessionmaker[AsyncSession],
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> SweepSummary:
    """Run one deadline, PSD2 unpaid-invoice, and unplanned-bill notification sweep."""
    from myntos.domain.notifications import psd2_planned_payments, psd2_unpaid

    current = now or utc_now()
    async with sessions() as db:
        # Commit each sweep independently so a failure in a later sweep can
        # never roll back delivery deduplication logs already sent earlier.
        deadline_summary = await sweep_deadlines(db, now=current, settings=settings)
        await db.commit()
        unpaid_summary = await psd2_unpaid.sweep_unpaid_invoices(
            db,
            now=current,
            settings=settings,
        )
        await db.commit()
        bill_summary = await psd2_planned_payments.sweep_unplanned_bills(
            db,
            now=current,
            settings=settings,
        )
        await db.commit()
        return SweepSummary(
            companies_checked=max(
                deadline_summary.companies_checked,
                unpaid_summary.companies_checked,
                bill_summary.supplier_due_companies_checked,
            ),
            notifications_sent=(
                deadline_summary.notifications_sent
                + unpaid_summary.notifications_sent
                + bill_summary.supplier_due_notifications_sent
            ),
            notifications_skipped=(
                deadline_summary.notifications_skipped + unpaid_summary.notifications_skipped
            ),
            notifications_failed=(
                deadline_summary.notifications_failed + unpaid_summary.notifications_failed
            ),
            unpaid_companies_checked=unpaid_summary.companies_checked,
            unpaid_notifications_sent=unpaid_summary.notifications_sent,
            supplier_due_companies_checked=bill_summary.supplier_due_companies_checked,
            supplier_due_notifications_sent=bill_summary.supplier_due_notifications_sent,
        )


async def sweep_regularly(
    sessions_factory: Callable[[], async_sessionmaker[AsyncSession]]
    | async_sessionmaker[AsyncSession],
) -> None:
    """Periodic background task evaluating statutory deadline notifications."""
    interval = get_settings().notification_sweep_interval_seconds
    if interval <= 0:
        return

    await asyncio.sleep(_FIRST_SWEEP_DELAY_SECONDS)
    while True:
        interval = get_settings().notification_sweep_interval_seconds
        if interval <= 0:
            return
        try:
            sessions = (
                sessions_factory()
                if callable(sessions_factory)
                and not isinstance(sessions_factory, async_sessionmaker)
                else sessions_factory
            )
            summary = await sweep_once(sessions)
            if summary.notifications_sent or summary.notifications_failed:
                logger.info(
                    "Notification sweep checked %d companies: sent=%d failed=%d",
                    summary.companies_checked,
                    summary.notifications_sent,
                    summary.notifications_failed,
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "Notification deadline sweep failed: %s",
                type(exc).__name__,
                exc_info=True,
            )
        await asyncio.sleep(interval)
