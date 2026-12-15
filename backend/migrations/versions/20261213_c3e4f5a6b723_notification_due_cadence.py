"""Add customizable reminder cadence and unplanned supplier bill due-date preferences.

Extends ``notification_preference`` with:
- ``supplier_due_reminders`` (bool, default true): toggle PSD2-backed alerts
  when an incoming/supplier bill approaches its due date without a planned
  payment in the system.
- ``supplier_due_hours`` (varchar(32), default ``48,24,6,0``): editable list
  of hours before the 15:00 Oslo payment cutoff at which the user wants to be
  reminded.
- ``deadline_stages`` (varchar(80), default ``deliverable,reminder_7d,reminder_24h,reminder_6h``):
  editable subset of statutory legal-document reminder stages.
- ``unpaid_invoice_stages`` (varchar(48), default ``overdue_3d,overdue_14d``):
  editable subset of overdue outgoing invoice reminder stages.

**What it infers:** pre-existing ``notification_preference`` rows receive the
default reminder schedules so existing users immediately gain full cadence
controls without losing their prior toggles.

**What it refuses to guess:** custom reduced cadences; users customize their
preferred intervals directly from the mobile app's notification settings.

Revision ID: c3e4f5a6b723
Revises: b2d3e4f5a622
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3e4f5a6b723"
down_revision: str | Sequence[str] | None = "b2d3e4f5a622"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def upgrade() -> None:
    existing = _existing_columns("notification_preference")
    add_supplier_due = "supplier_due_reminders" not in existing
    add_due_hours = "supplier_due_hours" not in existing
    add_deadline_stages = "deadline_stages" not in existing
    add_unpaid_stages = "unpaid_invoice_stages" not in existing
    if add_supplier_due or add_due_hours or add_deadline_stages or add_unpaid_stages:
        with op.batch_alter_table("notification_preference") as batch:
            if add_supplier_due:
                batch.add_column(
                    sa.Column(
                        "supplier_due_reminders",
                        sa.Boolean(),
                        nullable=False,
                        server_default=sa.true(),
                    )
                )
            if add_due_hours:
                batch.add_column(
                    sa.Column(
                        "supplier_due_hours",
                        sa.String(length=32),
                        nullable=False,
                        server_default="48,24,6,0",
                    )
                )
            if add_deadline_stages:
                batch.add_column(
                    sa.Column(
                        "deadline_stages",
                        sa.String(length=80),
                        nullable=False,
                        server_default="deliverable,reminder_7d,reminder_24h,reminder_6h",
                    )
                )
            if add_unpaid_stages:
                batch.add_column(
                    sa.Column(
                        "unpaid_invoice_stages",
                        sa.String(length=48),
                        nullable=False,
                        server_default="overdue_3d,overdue_14d",
                    )
                )


def downgrade() -> None:
    existing = _existing_columns("notification_preference")
    as_sql = op.get_context().as_sql
    drop_unpaid = "unpaid_invoice_stages" in existing or as_sql
    drop_deadline = "deadline_stages" in existing or as_sql
    drop_hours = "supplier_due_hours" in existing or as_sql
    drop_supplier = "supplier_due_reminders" in existing or as_sql
    if drop_unpaid or drop_deadline or drop_hours or drop_supplier:
        with op.batch_alter_table("notification_preference") as batch:
            if drop_unpaid:
                batch.drop_column("unpaid_invoice_stages")
            if drop_deadline:
                batch.drop_column("deadline_stages")
            if drop_hours:
                batch.drop_column("supplier_due_hours")
            if drop_supplier:
                batch.drop_column("supplier_due_reminders")
