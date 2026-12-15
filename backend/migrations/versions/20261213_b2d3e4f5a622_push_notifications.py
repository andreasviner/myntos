"""Add mobile push notification tables (devices, preferences, company mutes, delivery log).

Creates four account-owned tables to support opt-in iOS and Android push
notifications for incoming invoices, statutory legal-document deadlines,
approvals, and PSD2 unpaid sales invoices:

- ``push_device``: per-installation mobile push tokens (separate from
  ``biometric_device`` because push registration works for all accounts,
  including BankID accounts, without password/TOTP step-up).
- ``notification_preference``: per-user master switch, category toggles, and
  iOS Time-Sensitive preference.
- ``notification_company_mute``: optional per-company mute rows for
  multi-company accounts.
- ``notification_delivery_log``: zero-PII deduplication log keyed by
  ``dedupe_key`` so restarts and periodic sweeps never double-notify.

**What it infers:** nothing. All four tables start empty; missing
``notification_preference`` rows fall back to defaults in application code
until a user customises their settings.

**What it refuses to guess:** existing users' push tokens or device
preferences. Phones register their own installation ID and push token only
after the user grants OS notification permission.

Revision ID: b2d3e4f5a622
Revises: a1c2d3e4f521
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b2d3e4f5a622"
down_revision: str | Sequence[str] | None = "a1c2d3e4f521"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(name: str) -> bool:
    if op.get_context().as_sql:
        return False
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _table_exists("push_device"):
        op.create_table(
            "push_device",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("installation_id", sa.String(length=128), nullable=False),
            sa.Column("platform", sa.String(length=16), nullable=False),
            sa.Column("device_name", sa.String(length=120), nullable=False),
            sa.Column("expo_push_token", sa.String(length=255), nullable=True),
            sa.Column("native_push_token", sa.String(length=512), nullable=True),
            sa.Column("apns_environment", sa.String(length=16), nullable=False),
            sa.Column("app_version", sa.String(length=32), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint(
                "platform IN ('ios', 'android')",
                name="platform",
            ),
            sa.CheckConstraint(
                "apns_environment IN ('production', 'sandbox')",
                name="apns_environment",
            ),
            sa.ForeignKeyConstraint(
                ["user_id"],
                ["app_user.id"],
                name="fk_push_device_user_id_app_user",
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id", name="pk_push_device"),
            sa.UniqueConstraint("user_id", "installation_id", name="uq_push_device_user_install"),
        )
        op.create_index("ix_push_device_user_active", "push_device", ["user_id", "is_active"])
        op.create_index("ix_push_device_expo_token", "push_device", ["expo_push_token"])
        op.create_index("ix_push_device_native_token", "push_device", ["native_push_token"])

    if not _table_exists("notification_preference"):
        op.create_table(
            "notification_preference",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("incoming_invoices", sa.Boolean(), nullable=False),
            sa.Column("deadlines", sa.Boolean(), nullable=False),
            sa.Column("unpaid_invoices", sa.Boolean(), nullable=False),
            sa.Column("approvals", sa.Boolean(), nullable=False),
            sa.Column("time_sensitive_enabled", sa.Boolean(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["user_id"],
                ["app_user.id"],
                name="fk_notification_preference_user_id_app_user",
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id", name="pk_notification_preference"),
            sa.UniqueConstraint("user_id", name="uq_notification_preference_user"),
        )

    if not _table_exists("notification_company_mute"):
        op.create_table(
            "notification_company_mute",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("company_id", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["company_id"],
                ["company.id"],
                name="fk_notification_company_mute_company_id_company",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["user_id"],
                ["app_user.id"],
                name="fk_notification_company_mute_user_id_app_user",
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id", name="pk_notification_company_mute"),
            sa.UniqueConstraint("user_id", "company_id", name="uq_notif_company_mute_user_co"),
        )
        op.create_index(
            "ix_notif_company_mute_company", "notification_company_mute", ["company_id"]
        )

    if not _table_exists("notification_delivery_log"):
        op.create_table(
            "notification_delivery_log",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("dedupe_key", sa.String(length=200), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("company_id", sa.Integer(), nullable=True),
            sa.Column("category", sa.String(length=40), nullable=False),
            sa.Column("event_type", sa.String(length=60), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False),
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["company_id"],
                ["company.id"],
                name="fk_notification_delivery_log_company_id_company",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["user_id"],
                ["app_user.id"],
                name="fk_notification_delivery_log_user_id_app_user",
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id", name="pk_notification_delivery_log"),
            sa.UniqueConstraint("dedupe_key", name="uq_notif_delivery_log_dedupe_key"),
        )
        op.create_index(
            "ix_notif_delivery_log_user_sent", "notification_delivery_log", ["user_id", "sent_at"]
        )
        op.create_index("ix_notif_delivery_log_sent_at", "notification_delivery_log", ["sent_at"])


def downgrade() -> None:
    if _table_exists("notification_delivery_log") or op.get_context().as_sql:
        op.drop_index("ix_notif_delivery_log_sent_at", table_name="notification_delivery_log")
        op.drop_index("ix_notif_delivery_log_user_sent", table_name="notification_delivery_log")
        op.drop_table("notification_delivery_log")
    if _table_exists("notification_company_mute") or op.get_context().as_sql:
        op.drop_index("ix_notif_company_mute_company", table_name="notification_company_mute")
        op.drop_table("notification_company_mute")
    if _table_exists("notification_preference") or op.get_context().as_sql:
        op.drop_table("notification_preference")
    if _table_exists("push_device") or op.get_context().as_sql:
        op.drop_index("ix_push_device_native_token", table_name="push_device")
        op.drop_index("ix_push_device_expo_token", table_name="push_device")
        op.drop_index("ix_push_device_user_active", table_name="push_device")
        op.drop_table("push_device")
