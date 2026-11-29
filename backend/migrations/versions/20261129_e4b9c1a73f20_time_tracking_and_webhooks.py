"""Time tracking, projects, re-invoicing, and outbound webhooks.

Creates five strictly company-scoped tables:

1. ``time_project``: projects with optional customer (``party.id``) and
   accounting dimension value (``dimension_value.id``) links, default hourly
   rate, default sales VAT code, and optional hour budget.
2. ``time_entry``: daily decimal hours logged against a project, locked
   against edits/deletes/double-billing once ``invoiced_document_id`` points at
   a ``sales_document`` (``ON DELETE SET NULL`` releases entries if a draft
   invoice is discarded).
3. ``project_rebill_expense``: billable outlays optionally referencing a posted
   ``gl_transaction``, with exact decimal cost amount and markup percentage.
4. ``webhook_endpoint``: company-owned HTTPS webhook endpoints storing Fernet-
   encrypted HMAC-SHA256 signing secrets and subscribed closed-set event names.
5. ``webhook_delivery``: delivery history carrying strictly non-PII event
   metadata, HTTP status, attempt count, and error codes.

**What it infers:**

- Nothing. All five tables start empty.

**What it refuses to guess:**

- Existing accounting dimensions (``dimension_value``) are not converted into
  time-tracking projects, existing vouchers are not marked for re-invoicing,
  and no outbound webhook endpoints are created automatically.

Revision ID: e4b9c1a73f20
Revises: e4b9a2f71c38
Create Date: 2026-11-29 03:15:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "e4b9c1a73f20"
down_revision: str | Sequence[str] | None = "e4b9a2f71c38"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "time_project",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column(
            "party_id",
            sa.Integer(),
            sa.ForeignKey("party.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "dimension_value_id",
            sa.Integer(),
            sa.ForeignKey("dimension_value.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("default_hourly_rate", sa.Numeric(38, 2), nullable=False),
        sa.Column("default_tax_code", sa.String(length=16), nullable=False),
        sa.Column("budget_hours", sa.Numeric(10, 2), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("company_id", "code", name="uq_time_project_company_id"),
        sa.CheckConstraint("default_hourly_rate >= 0", name="rate_non_negative"),
        sa.CheckConstraint("budget_hours IS NULL OR budget_hours > 0", name="budget_positive"),
    )
    op.create_index("ix_time_project_company_active", "time_project", ["company_id", "active"])

    op.create_table(
        "time_entry",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("time_project.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("worked_on", sa.Date(), nullable=False),
        sa.Column("hours", sa.Numeric(10, 2), nullable=False),
        sa.Column("hourly_rate", sa.Numeric(38, 2), nullable=False),
        sa.Column("billable", sa.Boolean(), nullable=False),
        sa.Column("activity", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False),
        sa.Column(
            "invoiced_document_id",
            sa.Integer(),
            sa.ForeignKey("sales_document.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("invoiced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("hours > 0 AND hours <= 24", name="hours_range"),
        sa.CheckConstraint("hourly_rate >= 0", name="rate_non_negative"),
    )
    op.create_index(
        "ix_time_entry_company_project_date",
        "time_entry",
        ["company_id", "project_id", "worked_on"],
    )
    op.create_index(
        "ix_time_entry_company_invoiced",
        "time_entry",
        ["company_id", "invoiced_document_id"],
    )

    op.create_table(
        "project_rebill_expense",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("time_project.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "transaction_pk",
            sa.Integer(),
            sa.ForeignKey("gl_transaction.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("description", sa.String(length=500), nullable=False),
        sa.Column("cost_amount", sa.Numeric(38, 2), nullable=False),
        sa.Column("markup_percent", sa.Numeric(9, 2), nullable=False),
        sa.Column("tax_code", sa.String(length=16), nullable=False),
        sa.Column(
            "invoiced_document_id",
            sa.Integer(),
            sa.ForeignKey("sales_document.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("invoiced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("cost_amount > 0", name="cost_positive"),
        sa.CheckConstraint("markup_percent >= 0", name="markup_non_negative"),
    )
    op.create_index(
        "ix_project_rebill_company_project",
        "project_rebill_expense",
        ["company_id", "project_id"],
    )

    op.create_table(
        "webhook_endpoint",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=False),
        sa.Column(
            "events",
            sa.JSON().with_variant(JSONB(), "postgresql"),
            nullable=False,
        ),
        sa.Column("secret_encrypted", sa.LargeBinary(), nullable=False),
        sa.Column("secret_prefix", sa.String(length=16), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_webhook_endpoint_company_active",
        "webhook_endpoint",
        ["company_id", "active"],
    )

    op.create_table(
        "webhook_delivery",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "endpoint_id",
            sa.Integer(),
            sa.ForeignKey("webhook_endpoint.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("event_id", sa.String(length=36), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('queued', 'delivered', 'failed')", name="status_valid"),
        sa.CheckConstraint("attempts >= 0", name="attempts_non_negative"),
    )
    op.create_index(
        "ix_webhook_delivery_endpoint_created",
        "webhook_delivery",
        ["endpoint_id", "created_at"],
    )
    op.create_index(
        "ix_webhook_delivery_company_created",
        "webhook_delivery",
        ["company_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_webhook_delivery_company_created", table_name="webhook_delivery")
    op.drop_index("ix_webhook_delivery_endpoint_created", table_name="webhook_delivery")
    op.drop_table("webhook_delivery")

    op.drop_index("ix_webhook_endpoint_company_active", table_name="webhook_endpoint")
    op.drop_table("webhook_endpoint")

    op.drop_index("ix_project_rebill_company_project", table_name="project_rebill_expense")
    op.drop_table("project_rebill_expense")

    op.drop_index("ix_time_entry_company_invoiced", table_name="time_entry")
    op.drop_index("ix_time_entry_company_project_date", table_name="time_entry")
    op.drop_table("time_entry")

    op.drop_index("ix_time_project_company_active", table_name="time_project")
    op.drop_table("time_project")
