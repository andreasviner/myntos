"""Add optional ``fra_aar`` start year column to ``saft_import``.

Records the optional start year chosen on ``POST /companies/{id}/saft/innlesing``
so multi-year imports (such as Fiken's complete export or portable dumps) skip
earlier financial years consistently during both background review and posting,
including after a server restart.

Refuses to guess anything about historical rows: every existing import keeps
``fra_aar = NULL`` (no start-year filter applied).

Revision ID: a7e8f9a0b147
Revises: z6d7e8f9a046
Create Date: 2026-12-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a7e8f9a0b147"
down_revision = "z6d7e8f9a046"
branch_labels = None
depends_on = None


def _existing_columns(table: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    cols = _existing_columns("saft_import")
    if "fra_aar" not in cols:
        with op.batch_alter_table("saft_import") as batch:
            batch.add_column(sa.Column("fra_aar", sa.Integer(), nullable=True))


def downgrade() -> None:
    cols = _existing_columns("saft_import")
    as_sql = op.get_context().as_sql
    if "fra_aar" in cols or as_sql:
        with op.batch_alter_table("saft_import") as batch:
            batch.drop_column("fra_aar")
