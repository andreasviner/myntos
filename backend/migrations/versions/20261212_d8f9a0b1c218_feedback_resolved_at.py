"""Add ``feedback.resolved_at`` to record when feedback / bug reports are marked done.

``feedback.changed_at`` moves on every status change (including ``read``,
``planned``, and ``declined``) and whenever an operator adds or edits a reply,
so it cannot measure how long a bug report took to solve once closed or replied
to later. Adding a dedicated nullable ``resolved_at`` timestamp records the
exact UTC instant an item transitions to ``done``, preserves it across later
replies or duplicate ``done`` saves, and clears it if the item is reopened or
declined.

Feedback remains anonymous by construction: the column is a plain UTC timestamp
with no foreign key and no sender identity (docs/feedback.md).

**What it infers:** nothing. Every pre-existing ``feedback`` row keeps
``resolved_at`` as ``NULL``.

**What it refuses to guess:** when a pre-existing ``done`` item was actually
solved. Copying ``changed_at`` into ``resolved_at`` would misreport post-close
replies or status edits as solve times.

Revision ID: d8f9a0b1c218
Revises: c7e8f9a0b117
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d8f9a0b1c218"
down_revision: str | Sequence[str] | None = "c7e8f9a0b117"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def upgrade() -> None:
    if "resolved_at" not in _existing_columns("feedback"):
        with op.batch_alter_table("feedback") as batch:
            batch.add_column(sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    if "resolved_at" in _existing_columns("feedback") or op.get_context().as_sql:
        with op.batch_alter_table("feedback") as batch:
            batch.drop_column("resolved_at")
