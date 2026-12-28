"""Add opt-in EEA proactive deadline email preferences to ``notification_preference``.

Extends ``notification_preference`` with:
- ``deadline_email_enabled`` (bool, default ``false``): opt-in switch for
  receiving proactive statutory deadline reminders via EEA document mail
  (``EEA_DOC_MAIL_*``), separate from mobile push switches.
- ``deadline_email_stages`` (varchar(80), default ``reminder_7d,reminder_24h``):
  editable CSV of reminder stages among ``deliverable``, ``reminder_7d``,
  ``reminder_24h``, and ``reminder_6h``.

**What it infers:** pre-existing ``notification_preference`` rows receive the
quiet default stage schedule ``reminder_7d,reminder_24h`` so users who later
opt in get sensible 7-day and evening-before reminders without extra setup.

**What it refuses to guess:** consent to receive proactive email reminders.
``deadline_email_enabled`` strictly defaults to ``false`` for every existing
and newly created user until explicitly switched on.

Revision ID: c7d8e9f0a167
Revises: b6c7d8e9f066
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c7d8e9f0a167"
down_revision: str | Sequence[str] | None = "b6c7d8e9f066"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def upgrade() -> None:
    existing = _existing_columns("notification_preference")
    add_enabled = "deadline_email_enabled" not in existing
    add_stages = "deadline_email_stages" not in existing
    if add_enabled or add_stages:
        with op.batch_alter_table("notification_preference") as batch:
            if add_enabled:
                batch.add_column(
                    sa.Column(
                        "deadline_email_enabled",
                        sa.Boolean(),
                        nullable=False,
                        server_default=sa.false(),
                    )
                )
            if add_stages:
                batch.add_column(
                    sa.Column(
                        "deadline_email_stages",
                        sa.String(length=80),
                        nullable=False,
                        server_default="reminder_7d,reminder_24h",
                    )
                )


def downgrade() -> None:
    existing = _existing_columns("notification_preference")
    as_sql = op.get_context().as_sql
    drop_stages = "deadline_email_stages" in existing or as_sql
    drop_enabled = "deadline_email_enabled" in existing or as_sql
    if drop_stages or drop_enabled:
        with op.batch_alter_table("notification_preference") as batch:
            if drop_stages:
                batch.drop_column("deadline_email_stages")
            if drop_enabled:
                batch.drop_column("deadline_email_enabled")
