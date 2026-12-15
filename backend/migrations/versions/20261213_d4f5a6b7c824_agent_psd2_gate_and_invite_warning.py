"""Add external-AI invite warning preference and per-key PSD2 bank-access gate.

Extends three identity tables:
- ``app_user.hide_agent_invite_warning`` (bool, default false): remembers when
  a user dismisses the external-AI data-training warning shown when inviting
  an agent. Never suppresses PSD2 bank-access approval warnings.
- ``agent_key.psd2_read_allowed`` (bool, default false): whether the key's
  person explicitly granted ongoing automatic access to PSD2 Open Banking bank
  details until disabled.
- ``agent_approval.is_psd2`` (bool, default false): marks waiting approval
  requests that access PSD2 bank details (directly or via PSD2-synced bank
  statements / live-balance forecasts).

**What it infers:** every pre-existing account starts with the external-AI
invite warning visible (``false``), every pre-existing agent key starts without
ongoing PSD2 bank access (``false``) so live PSD2 reads require explicit human
approval first, and historical approval rows default to ``is_psd2 = false``.

**What it refuses to guess:** never assumes that an existing API key was meant
to have ongoing automatic access to live PSD2 banking history without an
explicit confirmation from its owner.

Revision ID: d4f5a6b7c824
Revises: c3e4f5a6b723
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4f5a6b7c824"
down_revision: str | Sequence[str] | None = "c3e4f5a6b723"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def upgrade() -> None:
    if "hide_agent_invite_warning" not in _existing_columns("app_user"):
        with op.batch_alter_table("app_user") as batch:
            batch.add_column(
                sa.Column(
                    "hide_agent_invite_warning",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.false(),
                )
            )
    if "psd2_read_allowed" not in _existing_columns("agent_key"):
        with op.batch_alter_table("agent_key") as batch:
            batch.add_column(
                sa.Column(
                    "psd2_read_allowed",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.false(),
                )
            )
    if "is_psd2" not in _existing_columns("agent_approval"):
        with op.batch_alter_table("agent_approval") as batch:
            batch.add_column(
                sa.Column(
                    "is_psd2",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.false(),
                )
            )


def downgrade() -> None:
    as_sql = op.get_context().as_sql
    if as_sql or "is_psd2" in _existing_columns("agent_approval"):
        with op.batch_alter_table("agent_approval") as batch:
            batch.drop_column("is_psd2")
    if as_sql or "psd2_read_allowed" in _existing_columns("agent_key"):
        with op.batch_alter_table("agent_key") as batch:
            batch.drop_column("psd2_read_allowed")
    if as_sql or "hide_agent_invite_warning" in _existing_columns("app_user"):
        with op.batch_alter_table("app_user") as batch:
            batch.drop_column("hide_agent_invite_warning")
