"""ORM models for mobile push devices, per-user preferences, and delivery deduplication.

Every table here belongs to the *person*, never to the company's retained books
(``docs/gdpr.md``):

- :class:`PushDevice` holds the phone's push tokens keyed by
  ``(user_id, installation_id)``. It is separate from ``biometric_device``
  because push registration runs automatically on launch for every account
  (including BankID accounts) without password/TOTP step-up.
- :class:`NotificationPreference` stores the person's master switch, category
  toggles, and iOS Time-Sensitive preference.
- :class:`NotificationCompanyMute` lets a multi-company user silence individual
  companies without disabling notifications for the rest of their account.
- :class:`NotificationDeliveryLog` enforces at-most-once delivery per
  ``dedupe_key`` across process restarts and concurrent sweeps, storing zero
  message text, amounts, or PII.

All four tables are explicitly deleted on GDPR account erasure
(``domain/identity/erasure.py``) so tombstoned users never retain push tokens
or notification preferences.
"""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base


class PushPlatform(enum.StrEnum):
    IOS = "ios"
    ANDROID = "android"


class ApnsEnvironment(enum.StrEnum):
    PRODUCTION = "production"
    SANDBOX = "sandbox"


class NotificationCategory(enum.StrEnum):
    INCOMING_INVOICES = "incoming_invoices"
    DEADLINES = "deadlines"
    UNPAID_INVOICES = "unpaid_invoices"
    SUPPLIER_DUE = "supplier_due_reminders"
    APPROVALS = "approvals"
    MVA_THRESHOLD = "mva_threshold"


ALLOWED_SUPPLIER_DUE_HOURS: tuple[int, ...] = (48, 24, 6, 0)
DEFAULT_SUPPLIER_DUE_HOURS_CSV = "48,24,6,0"

ALLOWED_DEADLINE_STAGES: tuple[str, ...] = (
    "deliverable",
    "reminder_7d",
    "reminder_24h",
    "reminder_6h",
)
DEFAULT_DEADLINE_STAGES_CSV = "deliverable,reminder_7d,reminder_24h,reminder_6h"

DEFAULT_DEADLINE_EMAIL_STAGES: tuple[str, ...] = ("reminder_7d", "reminder_24h")
DEFAULT_DEADLINE_EMAIL_STAGES_CSV = "reminder_7d,reminder_24h"

ALLOWED_UNPAID_INVOICE_STAGES: tuple[str, ...] = ("overdue_3d", "overdue_14d")
DEFAULT_UNPAID_INVOICE_STAGES_CSV = "overdue_3d,overdue_14d"


class DeliveryStatus(enum.StrEnum):
    SENT = "sent"
    SKIPPED_UNCONFIGURED = "skipped_unconfigured"
    FAILED = "failed"


class PushDevice(Base):
    """One mobile installation registered to receive push notifications for a user."""

    __tablename__ = "push_device"
    __table_args__ = (
        UniqueConstraint("user_id", "installation_id", name="uq_push_device_user_install"),
        CheckConstraint("platform IN ('ios', 'android')", name="platform"),
        CheckConstraint(
            "apns_environment IN ('production', 'sandbox')",
            name="apns_environment",
        ),
        Index("ix_push_device_user_active", "user_id", "is_active"),
        Index("ix_push_device_expo_token", "expo_push_token"),
        Index("ix_push_device_native_token", "native_push_token"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    installation_id: Mapped[str] = mapped_column(String(128))
    platform: Mapped[str] = mapped_column(String(16))
    device_name: Mapped[str] = mapped_column(String(120), default="")
    expo_push_token: Mapped[str | None] = mapped_column(String(255))
    native_push_token: Mapped[str | None] = mapped_column(String(512))
    apns_environment: Mapped[str] = mapped_column(
        String(16), default=ApnsEnvironment.PRODUCTION.value
    )
    app_version: Mapped[str | None] = mapped_column(String(32))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class NotificationPreference(Base):
    """Per-user push notification switches (created lazily with sensible defaults)."""

    __tablename__ = "notification_preference"
    __table_args__ = (UniqueConstraint("user_id", name="uq_notification_preference_user"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    incoming_invoices: Mapped[bool] = mapped_column(Boolean, default=True)
    deadlines: Mapped[bool] = mapped_column(Boolean, default=True)
    unpaid_invoices: Mapped[bool] = mapped_column(Boolean, default=True)
    supplier_due_reminders: Mapped[bool] = mapped_column(Boolean, default=True)
    approvals: Mapped[bool] = mapped_column(Boolean, default=True)
    mva_threshold: Mapped[bool] = mapped_column(Boolean, default=True)
    time_sensitive_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    supplier_due_hours: Mapped[str] = mapped_column(
        String(32), default=DEFAULT_SUPPLIER_DUE_HOURS_CSV
    )
    deadline_stages: Mapped[str] = mapped_column(String(80), default=DEFAULT_DEADLINE_STAGES_CSV)
    unpaid_invoice_stages: Mapped[str] = mapped_column(
        String(48), default=DEFAULT_UNPAID_INVOICE_STAGES_CSV
    )
    deadline_email_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )
    deadline_email_stages: Mapped[str] = mapped_column(
        String(80),
        default=DEFAULT_DEADLINE_EMAIL_STAGES_CSV,
        server_default=DEFAULT_DEADLINE_EMAIL_STAGES_CSV,
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class NotificationCompanyMute(Base):
    """Marks a company as muted for push notifications for one user."""

    __tablename__ = "notification_company_mute"
    __table_args__ = (
        UniqueConstraint("user_id", "company_id", name="uq_notif_company_mute_user_co"),
        Index("ix_notif_company_mute_company", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class NotificationDeliveryLog(Base):
    """At-most-once deduplication ledger for dispatched push notifications (zero PII)."""

    __tablename__ = "notification_delivery_log"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_notif_delivery_log_dedupe_key"),
        Index("ix_notif_delivery_log_user_sent", "user_id", "sent_at"),
        Index("ix_notif_delivery_log_sent_at", "sent_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(200))
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    company_id: Mapped[int | None] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    category: Mapped[str] = mapped_column(String(40))
    event_type: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(24), default=DeliveryStatus.SENT.value)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
