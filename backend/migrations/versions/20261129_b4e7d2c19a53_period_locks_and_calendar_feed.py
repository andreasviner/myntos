"""Add monthly period locks (period_lock, period_lock_event) and iCal feed (company_calendar_feed).

Creates three strictly company-scoped tables:

1. ``period_lock``: current lock status per ``(company_id, year, month)``.
   ``locked_at IS NOT NULL`` indicates the month is locked; unlocking clears
   ``locked_at`` and records ``unlocked_at``, ``unlocked_by_user_id`` and the
   mandatory ``reason``.
2. ``period_lock_event``: immutable append-only history of every monthly lock
   and unlock with actor and written reason.
3. ``company_calendar_feed``: per-company revocable iCal (``.ics``) deadline
   subscription feed storing only the SHA-256 digest of a 256-bit opaque token.

**What it infers:** nothing. All existing companies start with no monthly
period locks (financial year locks in ``financial_year.closed_at`` continue
unchanged) and no calendar subscription feed enabled.

**What it refuses to guess:** locking past months retroactively from filed MVA
periods (locking a month is an explicit decision by an admin or owner) or
pre-provisioning unauthenticated calendar URLs before a company opts in.

Revision ID: b4e7d2c19a53
Revises: e7b4c9a21f63
Create Date: 2026-11-29 00:40:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b4e7d2c19a53"
down_revision: str | Sequence[str] | None = "e7b4c9a21f63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "period_lock",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("month", sa.Integer(), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "locked_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("unlocked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "unlocked_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("reason", sa.String(length=1000), nullable=True),
        sa.UniqueConstraint("company_id", "year", "month", name="uq_period_lock_company_ym"),
        sa.CheckConstraint("month BETWEEN 1 AND 12", name="month_is_valid"),
        sa.CheckConstraint("year BETWEEN 2000 AND 2100", name="year_is_valid"),
    )
    op.create_index("ix_period_lock_company_year", "period_lock", ["company_id", "year"])

    op.create_table(
        "period_lock_event",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("month", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("reason", sa.String(length=1000), nullable=True),
        sa.CheckConstraint("month BETWEEN 1 AND 12", name="month_is_valid"),
        sa.CheckConstraint("year BETWEEN 2000 AND 2100", name="year_is_valid"),
    )
    op.create_index(
        "ix_period_lock_event_company", "period_lock_event", ["company_id", "occurred_at"]
    )

    op.create_table(
        "company_calendar_feed",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("company_id", name="uq_company_calendar_feed_company_id"),
        sa.UniqueConstraint("token_hash", name="uq_company_calendar_feed_token_hash"),
    )


def downgrade() -> None:
    op.drop_table("company_calendar_feed")
    op.drop_index("ix_period_lock_event_company", table_name="period_lock_event")
    op.drop_table("period_lock_event")
    op.drop_index("ix_period_lock_company_year", table_name="period_lock")
    op.drop_table("period_lock")
