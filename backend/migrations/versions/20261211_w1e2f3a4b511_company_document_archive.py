"""Add the company document archive (``company_document``).

One new table for files a company keeps beside its books (a loan agreement, a
signed contract, a lease), each optionally filed under a customer or supplier
(``party``), a loan (``company_loan``) and a contract (``company_contract``).

Infers nothing and backfills nothing: the table starts empty, and no existing
bilag, contract or loan is moved into it. A bilag stays on its voucher, where
it cannot be deleted; this archive is for what has no voucher.

Every link is ``ON DELETE SET NULL``, so deleting a customer, loan or contract
leaves its documents in the archive, unfiled, instead of deleting the rows and
leaving their stored files behind with nothing naming them. The uploader is
``SET NULL`` too and is detached on account erasure without a tombstone
(docs/gdpr.md). The company link cascades, and the purge of deleted books
removes the stored files first (``closure._stored_keys``).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "w1e2f3a4b511"
down_revision: str | Sequence[str] | None = "v0d1e2f3a410"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "company_document",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE", name="fk_co_doc_company"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column(
            "party_id",
            sa.Integer(),
            sa.ForeignKey("party.id", ondelete="SET NULL", name="fk_co_doc_party"),
            nullable=True,
        ),
        sa.Column(
            "loan_id",
            sa.Integer(),
            sa.ForeignKey("company_loan.id", ondelete="SET NULL", name="fk_co_doc_loan"),
            nullable=True,
        ),
        sa.Column(
            "contract_id",
            sa.Integer(),
            sa.ForeignKey("company_contract.id", ondelete="SET NULL", name="fk_co_doc_contract"),
            nullable=True,
        ),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "uploaded_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL", name="fk_co_doc_uploaded_by"),
            nullable=True,
        ),
        sa.CheckConstraint("byte_size > 0", name="byte_size_pos"),
        sa.UniqueConstraint("storage_key", name="uq_company_document_storage_key"),
    )
    op.create_index("ix_co_doc_company_uploaded", "company_document", ["company_id", "uploaded_at"])
    op.create_index("ix_company_document_party_id", "company_document", ["party_id"])
    op.create_index("ix_company_document_loan_id", "company_document", ["loan_id"])
    op.create_index("ix_company_document_contract_id", "company_document", ["contract_id"])


def downgrade() -> None:
    op.drop_index("ix_company_document_contract_id", table_name="company_document")
    op.drop_index("ix_company_document_loan_id", table_name="company_document")
    op.drop_index("ix_company_document_party_id", table_name="company_document")
    op.drop_index("ix_co_doc_company_uploaded", table_name="company_document")
    op.drop_table("company_document")
