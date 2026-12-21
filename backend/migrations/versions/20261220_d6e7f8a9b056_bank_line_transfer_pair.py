"""Add ``bank_line_transfer_pair`` table for internal transfers between own bank accounts.

Supports reconciling paired outgoing and incoming movements across two
``company_bank_account`` rows belonging to the same company (either linked to a
single balanced ``kontooverforing`` voucher when their GL accounts differ, or
reconciled directly with ``transaction_pk IS NULL`` when both bank accounts
share the same GL account and the net ledger effect is ``0.00 kr``).

**What it infers:** nothing. Existing reconciled and unmatched bank lines are
left completely untouched.

**What it refuses to guess:** never auto-pairs existing unmatched bank lines
during migration; users explicitly confirm internal transfers on ``/bank/`` or
via the API.

Revision ID: d6e7f8a9b056
Revises: c5d6e7f8a955
Create Date: 2026-12-20
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d6e7f8a9b056"
down_revision = "c5d6e7f8a955"
branch_labels = None
depends_on = None

_TABLE = "bank_line_transfer_pair"


def _has_table(name: str) -> bool:
    if op.get_context().as_sql:
        return False
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if _has_table(_TABLE):
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "from_line_id",
            sa.Integer(),
            sa.ForeignKey("bank_statement_line.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "to_line_id",
            sa.Integer(),
            sa.ForeignKey("bank_statement_line.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "transaction_pk",
            sa.Integer(),
            sa.ForeignKey("gl_transaction.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "matched_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.UniqueConstraint("from_line_id", name="uq_bank_transfer_from_line"),
        sa.UniqueConstraint("to_line_id", name="uq_bank_transfer_to_line"),
        sa.CheckConstraint("from_line_id != to_line_id", name="ck_bank_transfer_distinct_lines"),
    )
    op.create_index("ix_bank_transfer_company", _TABLE, ["company_id"])
    op.create_index("ix_bank_transfer_tx", _TABLE, ["transaction_pk"])


def downgrade() -> None:
    if not op.get_context().as_sql and not _has_table(_TABLE):
        return
    op.drop_index("ix_bank_transfer_tx", table_name=_TABLE)
    op.drop_index("ix_bank_transfer_company", table_name=_TABLE)
    op.drop_table(_TABLE)
