"""Add ``saft_import.account_mappings`` column and ``saft_account_mapping`` table.

Records user-chosen or auto-proposed source-account mappings (e.g. Fiken
``1920:01`` -> ``1920`` and ``1920:02`` -> ``1921``) on staged imports before
posting, and persists confirmed mappings per company on posting so subsequent
imports and parallel-run SAF-T comparisons stay consistent even when a company
opened at zero or opened a bank account mid-year.

Refuses to guess anything about historical imports: existing ``saft_import``
rows keep ``account_mappings = NULL``, and no historical rows are synthesized
in ``saft_account_mapping`` (the existing standing-IB fallback in
``voucher_import.account_map`` continues to cover older imports).

Revision ID: d0b1c2d3e450
Revises: c9a0b1c2d349
Create Date: 2026-12-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d0b1c2d3e450"
down_revision = "c9a0b1c2d349"
branch_labels = None
depends_on = None


def _existing_tables() -> set[str]:
    if op.get_context().as_sql:
        return set()
    return set(sa.inspect(op.get_bind()).get_table_names())


def _existing_columns(table: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    cols = _existing_columns("saft_import")
    if "account_mappings" not in cols:
        with op.batch_alter_table("saft_import") as batch:
            batch.add_column(
                sa.Column(
                    "account_mappings",
                    sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
                    nullable=True,
                )
            )

    tables = _existing_tables()
    if "saft_account_mapping" not in tables:
        op.create_table(
            "saft_account_mapping",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "company_id",
                sa.Integer(),
                sa.ForeignKey("company.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("source_account_id", sa.String(length=64), nullable=False),
            sa.Column("target_account_number", sa.String(length=32), nullable=False),
            sa.Column("description", sa.String(length=255), nullable=True),
            sa.Column(
                "is_bank_account",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column("source_software", sa.String(length=255), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "company_id",
                "source_account_id",
                name="uq_saft_account_mapping_company_source",
            ),
        )
        op.create_index(
            "ix_saft_account_mapping_company_id",
            "saft_account_mapping",
            ["company_id"],
        )


def downgrade() -> None:
    tables = _existing_tables()
    as_sql = op.get_context().as_sql
    if "saft_account_mapping" in tables or as_sql:
        op.drop_index("ix_saft_account_mapping_company_id", table_name="saft_account_mapping")
        op.drop_table("saft_account_mapping")

    cols = _existing_columns("saft_import")
    if "account_mappings" in cols or as_sql:
        with op.batch_alter_table("saft_import") as batch:
            batch.drop_column("account_mappings")
