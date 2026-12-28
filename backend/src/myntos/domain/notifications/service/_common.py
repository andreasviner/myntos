"""Shared constants, dataclasses, CSV parsers, and helpers for push notifications."""

from __future__ import annotations

import asyncio
import logging
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast
from zoneinfo import ZoneInfo

from myntos.domain.bank.payment_models import BankConsentStatus
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import OrganizationRole, User
from myntos.domain.notifications.errors import InvalidPushDeviceError
from myntos.domain.notifications.models import (
    ALLOWED_DEADLINE_STAGES,
    ALLOWED_SUPPLIER_DUE_HOURS,
    ALLOWED_UNPAID_INVOICE_STAGES,
    DEFAULT_DEADLINE_EMAIL_STAGES,
    NotificationCategory,
    NotificationPreference,
    PushDevice,
)

logger = logging.getLogger("myntos.domain.notifications.service")

_INSTALLATION_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_EXPO_TOKEN_RE = re.compile(r"^(ExponentPushToken|ExpoPushToken)\[[A-Za-z0-9_.\-:=+/]{8,200}\]$")
# Forbid '/' and '..' so native device tokens can never alter outbound URL paths.
_NATIVE_TOKEN_RE = re.compile(r"^(?!.*\.\.)[A-Za-z0-9_.\-:=+]{16,512}$")

_FIRST_SWEEP_DELAY_SECONDS = 90
_DELIVERY_LOG_RETENTION_DAYS = 400
_PENDING_PUSH_TASKS: set[asyncio.Task[object]] = set()

_ACTIVE_CONSENT_STATUSES: tuple[str, ...] = (
    BankConsentStatus.AKTIV.value,
    BankConsentStatus.UTLOP_SNART.value,
)
_UTC = ZoneInfo("UTC")


def _pkg_attr[T](name: str, default: T) -> T:
    """Resolve ``name`` through the package namespace so monkeypatches on ``service`` apply."""
    pkg = sys.modules.get("myntos.domain.notifications.service")
    if pkg is None:
        return default
    return cast(T, getattr(pkg, name, default))


@dataclass(frozen=True)
class PreferencesSnapshot:
    enabled: bool
    incoming_invoices: bool
    deadlines: bool
    unpaid_invoices: bool
    supplier_due_reminders: bool
    approvals: bool
    mva_threshold: bool
    time_sensitive_enabled: bool
    supplier_due_hours: list[int]
    deadline_stages: list[str]
    unpaid_invoice_stages: list[str]
    deadline_email_enabled: bool
    deadline_email_stages: list[str]
    deadline_email_configured: bool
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
    deadline_email_companies_checked: int = 0
    deadline_emails_sent: int = 0
    deadline_emails_skipped: int = 0
    deadline_emails_failed: int = 0


@dataclass(frozen=True)
class _Recipient:
    user: User
    prefs: NotificationPreference | None
    devices: list[PushDevice]

    @property
    def allow_time_sensitive(self) -> bool:
        return True if self.prefs is None else bool(self.prefs.time_sensitive_enabled)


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


def parse_deadline_email_stages(raw: str | None) -> list[str]:
    """Parse stored CSV of proactive deadline email stages in canonical order."""
    if raw is None:
        return list(DEFAULT_DEADLINE_EMAIL_STAGES)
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


def _category_enabled(prefs: NotificationPreference | None, category: NotificationCategory) -> bool:
    if prefs is None:
        return True
    if not prefs.enabled:
        return False
    return bool(getattr(prefs, category.value, True))


def _role_has_ledger_read(role_str: str) -> bool:
    try:
        role = OrganizationRole(role_str)
    except ValueError:
        return False
    return has_permission(role, Permission.LEDGER_READ)
