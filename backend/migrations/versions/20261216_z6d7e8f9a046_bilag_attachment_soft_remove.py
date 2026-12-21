"""Add audit-trailed soft-remove columns to ``bilag_attachment``.

Adds nullable ``removed_at``, ``removed_by_user_id`` (FK ``app_user.id``,
``ON DELETE SET NULL``), and ``removed_reason`` (255 chars) so a file
accidentally attached to a posted voucher can be hidden from active views,
duplicate checks and AI reading while remaining untouched in Postgres and R2
for the five-year retention period under bokføringsloven § 13.

Refuses to guess anything about historical rows: every existing attachment
starts with ``removed_at = NULL`` (active).

Revision ID: z6d7e8f9a046
Revises: y5c6d7e8f945
Create Date: 2026-12-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "z6d7e8f9a046"
down_revision = "y5c6d7e8f945"
branch_labels = None
depends_on = None


_REMOVED_BY_FK = "fk_bilag_attachment_removed_by_user_id_app_user"


def _existing_columns(table: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def _existing_foreign_keys(table: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    return {
        str(fk["name"])
        for fk in sa.inspect(op.get_bind()).get_foreign_keys(table)
        if fk.get("name")
    }


def upgrade() -> None:
    cols = _existing_columns("bilag_attachment")
    fks = _existing_foreign_keys("bilag_attachment")

    with op.batch_alter_table("bilag_attachment") as batch:
        if "removed_at" not in cols:
            batch.add_column(sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True))
        if "removed_by_user_id" not in cols:
            batch.add_column(sa.Column("removed_by_user_id", sa.Integer(), nullable=True))
        if _REMOVED_BY_FK not in fks:
            batch.create_foreign_key(
                op.f(_REMOVED_BY_FK),
                "app_user",
                ["removed_by_user_id"],
                ["id"],
                ondelete="SET NULL",
            )
        if "removed_reason" not in cols:
            batch.add_column(sa.Column("removed_reason", sa.String(length=255), nullable=True))


def downgrade() -> None:
    cols = _existing_columns("bilag_attachment")
    fks = _existing_foreign_keys("bilag_attachment")
    as_sql = op.get_context().as_sql

    with op.batch_alter_table("bilag_attachment") as batch:
        if "removed_reason" in cols or as_sql:
            batch.drop_column("removed_reason")
        if _REMOVED_BY_FK in fks or as_sql:
            batch.drop_constraint(op.f(_REMOVED_BY_FK), type_="foreignkey")
        if "removed_by_user_id" in cols or as_sql:
            batch.drop_column("removed_by_user_id")
        if "removed_at" in cols or as_sql:
            batch.drop_column("removed_at")
