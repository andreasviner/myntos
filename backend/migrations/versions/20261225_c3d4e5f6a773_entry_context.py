"""Add internal booking context tables for vouchers and sales documents.

Creates ``voucher_context`` (1:1 with ``gl_transaction``) and
``sales_document_context`` (1:1 with ``sales_document``) to preserve internal
human-written notes («Internt notat»), user prompt text, AI-written notes,
clarification choices, and field-level manual edits for downstream analysis and
review without altering statutory ``voucher_explanation`` documentation checks
or customer-facing ``sales_document.note`` content.

**What it infers:** nothing.

**What it refuses to guess:** historical notes, prompts, choices, or manual
edit history for vouchers and invoices created before this migration.

Revision ID: c3d4e5f6a773
Revises: b2c3d4e5f672
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c3d4e5f6a773"
down_revision: str | Sequence[str] | None = "b2c3d4e5f672"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "voucher_context",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("transaction_pk", sa.Integer(), nullable=False),
        sa.Column("entry_source", sa.String(32), nullable=False),
        sa.Column("ki_level", sa.String(16), nullable=True),
        sa.Column("ki_model", sa.String(80), nullable=True),
        sa.Column("ki_model_revision", sa.String(80), nullable=True),
        sa.Column("human_note", sa.Text(), nullable=True),
        sa.Column("user_prompt", sa.Text(), nullable=True),
        sa.Column("ki_note", sa.Text(), nullable=True),
        sa.Column("choices_json", _JSON, nullable=False),
        sa.Column("was_manually_edited", sa.Boolean(), nullable=False),
        sa.Column("edited_fields_json", _JSON, nullable=False),
        sa.Column("ki_overrides_json", _JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_voucher_context"),
        sa.UniqueConstraint("transaction_pk", name="uq_voucher_context_transaction_pk"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_voucher_context_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_pk"],
            ["gl_transaction.id"],
            name="fk_voucher_context_transaction",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_voucher_context_company_id", "voucher_context", ["company_id"])

    op.create_table(
        "sales_document_context",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("sales_document_id", sa.Integer(), nullable=False),
        sa.Column("entry_source", sa.String(32), nullable=False),
        sa.Column("ki_level", sa.String(16), nullable=True),
        sa.Column("ki_model", sa.String(80), nullable=True),
        sa.Column("ki_model_revision", sa.String(80), nullable=True),
        sa.Column("human_note", sa.Text(), nullable=True),
        sa.Column("user_prompt", sa.Text(), nullable=True),
        sa.Column("ki_note", sa.Text(), nullable=True),
        sa.Column("choices_json", _JSON, nullable=False),
        sa.Column("was_manually_edited", sa.Boolean(), nullable=False),
        sa.Column("edited_fields_json", _JSON, nullable=False),
        sa.Column("ki_overrides_json", _JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_sales_document_context"),
        sa.UniqueConstraint(
            "sales_document_id", name="uq_sales_document_context_sales_document_id"
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_sales_doc_ctx_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["sales_document_id"],
            ["sales_document.id"],
            name="fk_sales_doc_ctx_sales_document",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_sales_document_context_company_id",
        "sales_document_context",
        ["company_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_sales_document_context_company_id", table_name="sales_document_context")
    op.drop_table("sales_document_context")
    op.drop_index("ix_voucher_context_company_id", table_name="voucher_context")
    op.drop_table("voucher_context")
