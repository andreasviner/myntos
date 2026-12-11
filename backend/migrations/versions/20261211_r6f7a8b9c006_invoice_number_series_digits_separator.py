"""Add configurable digit width and separator to invoice number series.

Extends ``sales_document_series`` with three formatting columns so companies can
customise both numbering modes without altering already-issued documents
(bokføringsforskriften § 5-1-3):

- ``year_digits`` (2..6, default 4): minimum zero-padded digit width for the
  per-year sequence in ``year_sequence`` mode (e.g. ``2026-001``, ``2026-0001``,
  ``2026-00001``).
- ``year_separator`` (``'-'`` or ``''``, default ``'-'``): separator between the
  leading four-digit year and sequence number (e.g. ``2026-0001`` vs
  ``20260001``).
- ``sequential_digits`` (1..6, default 1): minimum zero-padded digit width for
  ``sequential`` mode, where ``1`` means plain unpadded integers (``1, 2, 3``)
  and ``2..6`` zero-pads (e.g. ``0001, 0002``).

**What it infers:** every existing row in ``sales_document_series`` receives
``year_digits = 4``, ``year_separator = '-'``, and ``sequential_digits = 1``,
preserving the exact formatting of existing ``YYYY-XXXX`` and sequential series
without changing a single future document number.

**What it refuses to guess:** on downgrade, how to preserve customised digit
widths or separators once the columns are dropped. Downgrade raises if any
company has set ``year_digits != 4``, ``year_separator != '-'``, or
``sequential_digits != 1``.

Revision ID: r6f7a8b9c006
Revises: q5e6f7a8b905
Create Date: 2026-12-11 11:45:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "r6f7a8b9c006"
down_revision: str | Sequence[str] | None = "q5e6f7a8b905"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_YEAR_DIGITS_CHECK = "year_digits_range"
_YEAR_SEPARATOR_CHECK = "year_separator_is_valid"
_SEQUENTIAL_DIGITS_CHECK = "sequential_digits_range"


def upgrade() -> None:
    with op.batch_alter_table("sales_document_series") as batch:
        batch.add_column(
            sa.Column(
                "year_digits",
                sa.Integer(),
                nullable=False,
                server_default="4",
            )
        )
        batch.add_column(
            sa.Column(
                "year_separator",
                sa.String(length=4),
                nullable=False,
                server_default="-",
            )
        )
        batch.add_column(
            sa.Column(
                "sequential_digits",
                sa.Integer(),
                nullable=False,
                server_default="1",
            )
        )
        batch.create_check_constraint(
            _YEAR_DIGITS_CHECK,
            "year_digits >= 2 AND year_digits <= 6",
        )
        batch.create_check_constraint(
            _YEAR_SEPARATOR_CHECK,
            "year_separator IN ('-', '')",
        )
        batch.create_check_constraint(
            _SEQUENTIAL_DIGITS_CHECK,
            "sequential_digits >= 1 AND sequential_digits <= 6",
        )


def downgrade() -> None:
    bind = op.get_bind()
    customized = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM sales_document_series "
            "WHERE year_digits != 4 OR year_separator != '-' OR sequential_digits != 1"
        )
    ).scalar_one()
    if customized:
        raise RuntimeError(
            f"Cannot downgrade r6f7a8b9c006: {customized} sales_document_series row(s) "
            "use customised digit width or separator settings that cannot be dropped "
            "without silently changing future invoice numbers."
        )

    with op.batch_alter_table("sales_document_series") as batch:
        batch.drop_constraint(_SEQUENTIAL_DIGITS_CHECK, type_="check")
        batch.drop_constraint(_YEAR_SEPARATOR_CHECK, type_="check")
        batch.drop_constraint(_YEAR_DIGITS_CHECK, type_="check")
        batch.drop_column("sequential_digits")
        batch.drop_column("year_separator")
        batch.drop_column("year_digits")
