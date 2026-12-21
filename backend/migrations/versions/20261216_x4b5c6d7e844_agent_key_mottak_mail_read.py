"""Add per-key Mottatt email-read opt-in flag on agent keys and approvals.

Infers ``mottak_mail_read_allowed = false`` for all existing agent keys and
``is_mottak_mail = false`` for historical approvals (fail-closed default).
Refuses to grant automatic email-reading access to any previously issued key.

Revision ID: x4b5c6d7e844
Revises: w3a4b5c6d743
Create Date: 2026-12-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "x4b5c6d7e844"
down_revision = "w3a4b5c6d743"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str, *, default_offline: bool) -> bool:
    if op.get_context().as_sql:
        return default_offline
    inspector = sa.inspect(op.get_bind())
    return any(col["name"] == column for col in inspector.get_columns(table))


def upgrade() -> None:
    if not _has_column("agent_key", "mottak_mail_read_allowed", default_offline=False):
        op.add_column(
            "agent_key",
            sa.Column(
                "mottak_mail_read_allowed",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )
    if not _has_column("agent_approval", "is_mottak_mail", default_offline=False):
        op.add_column(
            "agent_approval",
            sa.Column(
                "is_mottak_mail",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )


def downgrade() -> None:
    if _has_column("agent_approval", "is_mottak_mail", default_offline=True):
        op.drop_column("agent_approval", "is_mottak_mail")
    if _has_column("agent_key", "mottak_mail_read_allowed", default_offline=True):
        op.drop_column("agent_key", "mottak_mail_read_allowed")
