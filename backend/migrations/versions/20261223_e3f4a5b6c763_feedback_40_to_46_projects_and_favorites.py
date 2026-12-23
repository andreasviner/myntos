"""Add user favorite nav paths and invoice project/dimension links (feedback #40, #44, #46).

1. Adds nullable ``app_user.favorite_nav_paths`` (JSON list of allowlisted
   in-app navigation paths) so each user's pinned Favorites bar persists across
   browsers and devices without storing any company-specific data on the user
   account.
2. Adds nullable ``sales_document.project_id`` (FK ``time_project.id``,
   ``ON DELETE SET NULL``, indexed) and ``sales_document.dimension_value_ids``
   (JSON list of ``dimension_value.id`` integers) so sales invoices and credit
   notes link directly to projects and stamp SAF-T analytical dimensions onto
   their posted revenue voucher lines.
3. Adds nullable ``recurring_invoice.project_id`` and
   ``recurring_invoice.dimension_value_ids`` so recurring invoice templates
   carry project and dimension allocations onto generated drafts and issued
   invoices.

**What it infers:** nothing. Every new column starts ``NULL`` on pre-existing
rows.

**What it refuses to guess:**
- Which navigation shortcuts any existing user wants pinned (empty by default).
- Which ``time_project`` or analytical dimensions a historical invoice belonged
  to (free-text ``project_reference`` on existing invoices is not coerced into
  a foreign key).

Revision ID: e3f4a5b6c763
Revises: d2e3f4a5b662
Create Date: 2026-12-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e3f4a5b6c763"
down_revision = "d2e3f4a5b662"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("app_user") as batch_op:
        batch_op.add_column(sa.Column("favorite_nav_paths", sa.Text(), nullable=True))

    with op.batch_alter_table("sales_document") as batch_op:
        batch_op.add_column(sa.Column("project_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("dimension_value_ids", sa.Text(), nullable=True))
        batch_op.create_foreign_key(
            "fk_sales_document_project_id",
            "time_project",
            ["project_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_sales_document_project_id", ["project_id"])

    with op.batch_alter_table("recurring_invoice") as batch_op:
        batch_op.add_column(sa.Column("project_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("dimension_value_ids", sa.Text(), nullable=True))
        batch_op.create_foreign_key(
            "fk_recurring_invoice_project_id",
            "time_project",
            ["project_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("recurring_invoice") as batch_op:
        batch_op.drop_constraint("fk_recurring_invoice_project_id", type_="foreignkey")
        batch_op.drop_column("dimension_value_ids")
        batch_op.drop_column("project_id")

    with op.batch_alter_table("sales_document") as batch_op:
        batch_op.drop_index("ix_sales_document_project_id")
        batch_op.drop_constraint("fk_sales_document_project_id", type_="foreignkey")
        batch_op.drop_column("dimension_value_ids")
        batch_op.drop_column("project_id")

    with op.batch_alter_table("app_user") as batch_op:
        batch_op.drop_column("favorite_nav_paths")
