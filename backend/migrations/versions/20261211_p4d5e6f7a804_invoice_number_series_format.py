"""Add configurable YYYY-XXXX invoice numbering format and per-year series counters.

Adds ``number_format`` (``'year_sequence'`` or ``'sequential'``) to
``sales_document_series`` and creates ``sales_document_year_series`` to hold
per-year monotonic counters for ``YYYY-XXXX`` document numbers (e.g.
``2026-0001``, ``2026-0002``, resetting to ``2027-0001`` each calendar year) in
compliance with bokføringsforskriften § 5-1-3.

**What it infers:** every existing row in ``sales_document_series`` keeps
``number_format = 'sequential'`` so companies with an active invoice series
continue their current numbering without interruption. Defensively, if any
company already has issued ``sales_document`` rows without a
``sales_document_series`` row, a ``'sequential'`` row is created at
``max(numeric document_number) + 1`` (or ``1`` if none are purely numeric).
Companies that have not yet started a series, including all newly created
companies, default to ``'year_sequence'`` (``YYYY-XXXX``).

**What it refuses to guess:** on downgrade, how to fold active per-year
``YYYY-XXXX`` counters in ``sales_document_year_series`` back into a single
continuous integer counter. Downgrade raises if any row in
``sales_document_year_series`` has advanced past ``1``.

Revision ID: p4d5e6f7a804
Revises: o3c4d5e6f703
Create Date: 2026-12-11 10:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "p4d5e6f7a804"
down_revision: str | Sequence[str] | None = "o3c4d5e6f703"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FORMAT_CHECK = "number_format_is_valid"


def _sqlite() -> bool:
    return op.get_context().dialect.name == "sqlite"


def upgrade() -> None:
    bind = op.get_bind()

    # 1. Existing rows in sales_document_series keep 'sequential' so live series
    #    continue unbroken without shifting format unasked.
    with op.batch_alter_table("sales_document_series") as batch:
        batch.add_column(
            sa.Column(
                "number_format",
                sa.String(length=24),
                nullable=False,
                server_default="sequential",
            )
        )
        batch.create_check_constraint(
            _FORMAT_CHECK,
            "number_format IN ('sequential', 'year_sequence')",
        )

    # 2. Defensively preserve 'sequential' for any company that somehow has
    #    issued documents without a series row.
    missing_rows = bind.execute(
        sa.text(
            "SELECT DISTINCT d.company_id "
            "FROM sales_document d "
            "LEFT JOIN sales_document_series s ON s.company_id = d.company_id "
            "WHERE d.status = 'utstedt' AND s.id IS NULL"
        )
    ).fetchall()
    for (company_id,) in missing_rows:
        issued = bind.execute(
            sa.text(
                "SELECT document_number FROM sales_document "
                "WHERE company_id = :cid AND status = 'utstedt' AND document_number IS NOT NULL"
            ),
            {"cid": company_id},
        ).fetchall()
        nums = [int(row[0]) for row in issued if row[0] and str(row[0]).isdigit()]
        next_num = max(nums) + 1 if nums else 1
        bind.execute(
            sa.text(
                "INSERT INTO sales_document_series (company_id, number_format, next_number) "
                "VALUES (:cid, 'sequential', :nxt)"
            ),
            {"cid": company_id, "nxt": next_num},
        )

    # 3. Future inserts (new companies) default to 'year_sequence' (YYYY-XXXX)
    #    while all existing rows retain 'sequential'.
    if _sqlite():
        with op.batch_alter_table("sales_document_series") as batch:
            batch.alter_column(
                "number_format",
                existing_type=sa.String(length=24),
                existing_nullable=False,
                server_default="year_sequence",
            )
    else:
        op.alter_column(
            "sales_document_series",
            "number_format",
            existing_type=sa.String(length=24),
            existing_nullable=False,
            server_default="year_sequence",
        )

    # 4. Per-year counter table for YYYY-XXXX series.
    op.create_table(
        "sales_document_year_series",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey(
                "company.id",
                name="fk_sales_document_year_series_company_id_company",
                ondelete="CASCADE",
            ),
            nullable=False,
        ),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("next_number", sa.Integer(), nullable=False, server_default="1"),
        sa.UniqueConstraint(
            "company_id",
            "year",
            name="uq_sales_document_year_series_company_year",
        ),
        sa.CheckConstraint(
            "year >= 1900 AND year <= 9999",
            name="year_is_four_digits",
        ),
        sa.CheckConstraint(
            "next_number > 0",
            name="year_next_number_is_positive",
        ),
    )


def downgrade() -> None:
    bind = op.get_bind()
    active_year_rows = bind.execute(
        sa.text("SELECT COUNT(*) FROM sales_document_year_series WHERE next_number > 1")
    ).scalar_one()
    if active_year_rows:
        raise RuntimeError(
            f"Cannot downgrade p4d5e6f7a804: {active_year_rows} sales_document_year_series "
            "row(s) have issued YYYY-XXXX numbers that cannot be collapsed into a single "
            "integer series without guessing."
        )

    op.drop_table("sales_document_year_series")
    with op.batch_alter_table("sales_document_series") as batch:
        batch.drop_constraint(_FORMAT_CHECK, type_="check")
        batch.drop_column("number_format")
