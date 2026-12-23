"""Add target_fingerprint column to agent_approval to prevent TOCTOU approval mutations.

Stores the 64-character SHA-256 hex digest of a held mutating request's target
record(s) at hold time so ``POST .../godkjenninger/{approval_id}/godkjenn``
refuses replay with HTTP 409 ``approval_target_changed`` if the underlying
document (such as a draft invoice or quote) was edited between hold and
approval.

Existing historical rows keep ``target_fingerprint = NULL`` because the
target's historical state at the moment an older approval was created cannot be
reconstructed from current tables and is never guessed.

Revision ID: b0c1d2e3f460
Revises: a9b0c1d2e359
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b0c1d2e3f460"
down_revision = "a9b0c1d2e359"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("agent_approval") as batch_op:
        batch_op.add_column(sa.Column("target_fingerprint", sa.String(length=64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("agent_approval") as batch_op:
        batch_op.drop_column("target_fingerprint")
