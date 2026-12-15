"""Add ``feriepenger_adjustment`` for year-to-date holiday pay accrual corrections.

Stores per-employee feriepenger and accrued-AGA adjustment rows posted to the
``LONN`` journal when a company changes holiday-pay rates for already-posted
runs in an open income year (e.g. from 10.2 % to 0 % for an owner-manager or
from 10.2 % to 12.0 % after switching to 5 weeks' holiday).

Infers nothing and backfills nothing: the table starts empty, and no existing
posted payroll run or voucher is altered. Each row references its balanced
``gl_transaction`` (``ON DELETE RESTRICT``) and ``employee`` (``ON DELETE
RESTRICT``), while ``created_by_user_id`` uses ``ON DELETE SET NULL`` and keeps
a GDPR actor tombstone via ``erasure.is_named_by_records`` (bokføringsloven § 13).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "x2f3a4b5c612"
down_revision: str | Sequence[str] | None = "w1e2f3a4b511"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "feriepenger_adjustment",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE", name="fk_fp_adj_company"),
            nullable=False,
        ),
        sa.Column(
            "employee_id",
            sa.Integer(),
            sa.ForeignKey("employee.id", ondelete="RESTRICT", name="fk_fp_adj_employee"),
            nullable=False,
        ),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=False),
        sa.Column("feriepenger_basis", sa.Numeric(38, 2), nullable=False),
        sa.Column("previous_accrued", sa.Numeric(38, 2), nullable=False),
        sa.Column("new_rate", sa.Numeric(6, 4), nullable=False),
        sa.Column("new_accrued", sa.Numeric(38, 2), nullable=False),
        sa.Column("feriepenger_delta", sa.Numeric(38, 2), nullable=False),
        sa.Column("aga_rate", sa.Numeric(6, 4), nullable=False),
        sa.Column("aga_feriepenger_delta", sa.Numeric(38, 2), nullable=False),
        sa.Column(
            "transaction_pk",
            sa.Integer(),
            sa.ForeignKey("gl_transaction.id", ondelete="RESTRICT", name="fk_fp_adj_tx"),
            nullable=False,
        ),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL", name="fk_fp_adj_created_by"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("year BETWEEN 2020 AND 2100", name="year"),
        sa.CheckConstraint("new_rate >= 0 AND new_rate <= 0.3000", name="new_rate"),
    )
    op.create_index("ix_fp_adj_company_year", "feriepenger_adjustment", ["company_id", "year"])
    op.create_index(
        "ix_fp_adj_company_emp_year",
        "feriepenger_adjustment",
        ["company_id", "employee_id", "year"],
    )
    op.create_index("ix_fp_adj_tx", "feriepenger_adjustment", ["transaction_pk"])


def downgrade() -> None:
    op.drop_index("ix_fp_adj_tx", table_name="feriepenger_adjustment")
    op.drop_index("ix_fp_adj_company_emp_year", table_name="feriepenger_adjustment")
    op.drop_index("ix_fp_adj_company_year", table_name="feriepenger_adjustment")
    op.drop_table("feriepenger_adjustment")
