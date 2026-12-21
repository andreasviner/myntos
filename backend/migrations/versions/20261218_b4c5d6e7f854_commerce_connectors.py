"""Add ``commerce_connection`` and ``commerce_event`` tables for 3rd-party connectors.

Stores company-scoped webshop, payment-provider, and POS integrations (Stripe,
Shopify, WooCommerce, Vipps MobilePay, Klarna, Zettle, SumUp, and signed generic
webhooks) together with their deduplicated canonical commerce events awaiting or
linked to immutable vouchers in journal ``BILAG``.

**What it infers:** both tables start empty on upgrade because no live third-party
commerce connectors existed before this revision.

**What it refuses to guess:** never attempts to backfill past manual CSV imports
from ``gl_transaction`` into ``commerce_event``, and never alters existing posted
vouchers on upgrade or downgrade.

Revision ID: b4c5d6e7f854
Revises: a3b4c5d6e753
Create Date: 2026-12-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "b4c5d6e7f854"
down_revision = "a3b4c5d6e753"
branch_labels = None
depends_on = None

_JSON_TYPE = sa.JSON().with_variant(JSONB(), "postgresql")


def _existing_tables() -> set[str]:
    if op.get_context().as_sql:
        return set()
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    tables = _existing_tables()

    if "commerce_connection" not in tables:
        op.create_table(
            "commerce_connection",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "company_id",
                sa.Integer(),
                sa.ForeignKey("company.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("public_id", sa.String(48), nullable=False),
            sa.Column("provider", sa.String(40), nullable=False),
            sa.Column("display_name", sa.String(120), nullable=False),
            sa.Column("status", sa.String(24), nullable=False, server_default="active"),
            sa.Column("auth_mode", sa.String(24), nullable=False, server_default="api_key"),
            sa.Column("credentials_encrypted", sa.Text(), nullable=True),
            sa.Column("webhook_secret_encrypted", sa.Text(), nullable=True),
            sa.Column("webhook_secret_prefix", sa.String(20), nullable=True),
            sa.Column("config_json", _JSON_TYPE, nullable=False),
            sa.Column("auto_post", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("sync_interval_minutes", sa.Integer(), nullable=False, server_default="360"),
            sa.Column("sync_cursor", sa.String(255), nullable=True),
            sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_sync_status", sa.String(24), nullable=True),
            sa.Column("last_error_code", sa.String(64), nullable=True),
            sa.Column("last_error_message", sa.String(255), nullable=True),
            sa.Column(
                "created_by_user_id",
                sa.Integer(),
                sa.ForeignKey("app_user.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint(
                "status IN ('active', 'paused', 'error', 'pending_oauth')",
                name="status_valid",
            ),
            sa.CheckConstraint(
                "auth_mode IN ('api_key', 'oauth2', 'webhook')",
                name="auth_mode_valid",
            ),
            sa.CheckConstraint(
                "sync_interval_minutes >= 0",
                name="sync_interval_nonneg",
            ),
        )
        op.create_index(
            "ix_commerce_connection_public_id",
            "commerce_connection",
            ["public_id"],
            unique=True,
        )
        op.create_index(
            "ix_commerce_connection_company_provider",
            "commerce_connection",
            ["company_id", "provider"],
        )
        op.create_index(
            "ix_commerce_connection_company_status",
            "commerce_connection",
            ["company_id", "status"],
        )

    if "commerce_event" not in tables:
        op.create_table(
            "commerce_event",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "company_id",
                sa.Integer(),
                sa.ForeignKey("company.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "connection_id",
                sa.Integer(),
                sa.ForeignKey("commerce_connection.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("provider", sa.String(40), nullable=False),
            sa.Column("external_event_id", sa.String(160), nullable=False),
            sa.Column("event_kind", sa.String(24), nullable=False),
            sa.Column("event_date", sa.Date(), nullable=False),
            sa.Column("reference", sa.String(64), nullable=False, server_default=""),
            sa.Column("description", sa.String(255), nullable=False, server_default=""),
            sa.Column("currency", sa.String(8), nullable=False, server_default="NOK"),
            sa.Column("gross_sales", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
            sa.Column("refunds", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
            sa.Column("fees", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
            sa.Column("net_amount", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
            sa.Column("transaction_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("canonical_payload", _JSON_TYPE, nullable=False),
            sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
            sa.Column("needs_review", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("warnings_json", _JSON_TYPE, nullable=False),
            sa.Column(
                "booked_voucher_id",
                sa.Integer(),
                sa.ForeignKey("gl_transaction.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("booked_voucher_no", sa.String(40), nullable=True),
            sa.Column("booked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "booked_by_user_id",
                sa.Integer(),
                sa.ForeignKey("app_user.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("auto_booked", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("error_message", sa.String(255), nullable=True),
            sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "company_id",
                "connection_id",
                "external_event_id",
                name="uq_commerce_event_dedupe",
            ),
            sa.CheckConstraint(
                "event_kind IN ('settlement', 'daily_sales')",
                name="kind_valid",
            ),
            sa.CheckConstraint(
                "status IN ('pending', 'needs_review', 'booked', 'ignored', 'error')",
                name="status_valid",
            ),
        )
        op.create_index(
            "ix_commerce_event_company_status_date",
            "commerce_event",
            ["company_id", "status", "event_date"],
        )
        op.create_index(
            "ix_commerce_event_connection_date",
            "commerce_event",
            ["connection_id", "event_date"],
        )


def downgrade() -> None:
    offline = op.get_context().as_sql
    tables = _existing_tables()
    if offline or "commerce_event" in tables:
        op.drop_table("commerce_event")
    if offline or "commerce_connection" in tables:
        op.drop_table("commerce_connection")
