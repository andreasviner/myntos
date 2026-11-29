"""Add per-company bank rules table (``bank_rule``) for posting suggestions.

Creates ``bank_rule`` strictly scoped to one company (``company_id`` FK with
``ON DELETE CASCADE``). Each rule stores safe regex-free substring filters
(``match_text``, ``match_counterparty``), direction (``inn`` / ``ut`` /
``begge``), optional Decimal amount bounds, priority order, and the target
cash-flow category, optional VAT code override, optional party (``SET NULL``),
optional dimension value ids (JSON/JSONB list), and optional description
template.

``created_by_user_id`` is ``ON DELETE SET NULL`` and does not trigger a GDPR
tombstone, because bank rules are mutable operational configuration that never
post vouchers on their own (posted vouchers carry their own author on
``gl_transaction.created_by_user_id``).

**What it infers:** nothing. Existing companies start with zero bank rules until
a member adds rules or applies the built-in starter templates explicitly.

**What it refuses to guess:** synthesising bank rules from historical vouchers
or imported statements. Past postings may reflect one-off categorisations or
different VAT registrations, so creating automatic suggestions without the
company's explicit setup would propose misleading postings.

Revision ID: e4b9a2f71c38
Revises: e4b7c1a92f63
Create Date: 2026-11-29 03:10:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e4b9a2f71c38"
down_revision: str | Sequence[str] | None = "e4b7c1a92f63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(38, 2)
_JSON_LIST = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "bank_rule",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("match_text", sa.String(length=200), nullable=True),
        sa.Column("match_counterparty", sa.String(length=200), nullable=True),
        sa.Column("min_amount", MONEY, nullable=True),
        sa.Column("max_amount", MONEY, nullable=True),
        sa.Column("type_code", sa.String(length=64), nullable=False),
        sa.Column("tax_code", sa.String(length=32), nullable=True),
        sa.Column("party_id", sa.Integer(), nullable=True),
        sa.Column("dimension_value_ids", _JSON_LIST, nullable=False),
        sa.Column("description_template", sa.String(length=255), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["party_id"], ["party.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
        sa.CheckConstraint("priority >= 0", name="priority_non_negative"),
        sa.CheckConstraint("direction IN ('inn', 'ut', 'begge')", name="valid_direction"),
        sa.CheckConstraint("min_amount IS NULL OR min_amount >= 0", name="min_amount_non_negative"),
        sa.CheckConstraint("max_amount IS NULL OR max_amount >= 0", name="max_amount_non_negative"),
        sa.CheckConstraint(
            "min_amount IS NULL OR max_amount IS NULL OR max_amount >= min_amount",
            name="max_gte_min_amount",
        ),
    )
    op.create_index(
        "ix_bank_rule_company_priority",
        "bank_rule",
        ["company_id", "priority", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_bank_rule_company_priority", table_name="bank_rule")
    op.drop_table("bank_rule")
