"""Add ``requested_scope`` and ``granted_scope`` to ``government_login_attempt``.

Purpose-scoped ID-porten logins request only the scopes needed for the user's
current task (for example, confirming a company only requests
``altinn:accessmanagement/authorizedparties`` and never requests filing or
instance-write scopes). Recording both the scopes asked of ID-porten and the
scopes returned on the token response lets endpoints and approval checks verify
that a live token actually holds the scopes required for the target purpose,
while letting concurrent tokens for different purposes coexist cleanly.

**What it infers:** nothing. Pre-existing rows keep ``requested_scope`` and
``granted_scope`` as ``NULL``; runtime lookup treats ``granted_scope IS NULL``
as a legacy full-scope login so in-flight logins survive a rolling deploy.

**What it refuses to guess:** which scopes were configured or granted when a
pre-existing row was created. Backfilling ``IDPORTEN_SCOPES`` from the current
environment could misattribute scopes added after the token was minted.

Revision ID: a1c2d3e4f521
Revises: f0b1c2d3e420
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1c2d3e4f521"
down_revision: str | Sequence[str] | None = "f0b1c2d3e420"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def upgrade() -> None:
    existing = _existing_columns("government_login_attempt")
    missing_requested = "requested_scope" not in existing
    missing_granted = "granted_scope" not in existing
    if missing_requested or missing_granted:
        with op.batch_alter_table("government_login_attempt") as batch:
            if missing_requested:
                batch.add_column(sa.Column("requested_scope", sa.String(length=512), nullable=True))
            if missing_granted:
                batch.add_column(sa.Column("granted_scope", sa.String(length=512), nullable=True))


def downgrade() -> None:
    existing = _existing_columns("government_login_attempt")
    drop_requested = "requested_scope" in existing or op.get_context().as_sql
    drop_granted = "granted_scope" in existing or op.get_context().as_sql
    if drop_requested or drop_granted:
        with op.batch_alter_table("government_login_attempt") as batch:
            if drop_granted:
                batch.drop_column("granted_scope")
            if drop_requested:
                batch.drop_column("requested_scope")
