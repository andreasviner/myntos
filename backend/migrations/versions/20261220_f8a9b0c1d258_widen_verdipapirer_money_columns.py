"""Widen verdipapirer money columns from Numeric(14, 2) to Numeric(38, 2).

Aligns the seven monetary columns added in ``c9a0b1c2d349`` on
``owned_security`` and ``security_transaction`` with the ORM ``MONEY`` column
type (``Numeric(38, 2)``) used across the rest of Myntos.

Infers nothing: this is a lossless precision widening with zero data changes.
Refuses to narrow values during downgrade if any stored amount exceeds
``Numeric(14, 2)``.

Revision ID: f8a9b0c1d258
Revises: e7f8a9b0c157
Create Date: 2026-12-20
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "f8a9b0c1d258"
down_revision = "e7f8a9b0c157"
branch_labels = None
depends_on = None

_OLD_MONEY = sa.Numeric(precision=14, scale=2)
_NEW_MONEY = sa.Numeric(precision=38, scale=2)

_SECURITY_TX_COLUMNS: tuple[tuple[str, str | None], ...] = (
    ("gross_amount", None),
    ("fee_amount", None),
    ("withholding_tax", None),
    ("cost_basis_delta", None),
    ("book_value_adjustment_delta", "0.00"),
    ("realized_gain_loss", None),
)


def upgrade() -> None:
    with op.batch_alter_table("owned_security") as batch_op:
        batch_op.alter_column(
            "book_value_adjustment",
            existing_type=_OLD_MONEY,
            type_=_NEW_MONEY,
            existing_nullable=False,
            existing_server_default="0.00",
        )

    with op.batch_alter_table("security_transaction") as batch_op:
        for col_name, server_default in _SECURITY_TX_COLUMNS:
            batch_op.alter_column(
                col_name,
                existing_type=_OLD_MONEY,
                type_=_NEW_MONEY,
                existing_nullable=False,
                existing_server_default=server_default,
            )


def downgrade() -> None:
    if not op.get_context().as_sql:
        bind = op.get_bind()
        limit = 1_000_000_000_000  # Numeric(14, 2) max magnitude is 999,999,999,999.99
        sec_overflow = bind.execute(
            sa.text(
                "SELECT COUNT(*) FROM owned_security WHERE ABS(book_value_adjustment) >= :limit"
            ),
            {"limit": limit},
        ).scalar_one()
        tx_overflow = bind.execute(
            sa.text(
                "SELECT COUNT(*) FROM security_transaction WHERE "
                "ABS(gross_amount) >= :limit OR ABS(fee_amount) >= :limit OR "
                "ABS(withholding_tax) >= :limit OR ABS(cost_basis_delta) >= :limit OR "
                "ABS(book_value_adjustment_delta) >= :limit OR ABS(realized_gain_loss) >= :limit"
            ),
            {"limit": limit},
        ).scalar_one()
        if sec_overflow or tx_overflow:
            raise RuntimeError(
                "Cannot downgrade f8a9b0c1d258: stored verdipapirer amounts exceed Numeric(14, 2) "
                f"(owned_security={sec_overflow}, security_transaction={tx_overflow})."
            )

    with op.batch_alter_table("security_transaction") as batch_op:
        for col_name, server_default in _SECURITY_TX_COLUMNS:
            batch_op.alter_column(
                col_name,
                existing_type=_NEW_MONEY,
                type_=_OLD_MONEY,
                existing_nullable=False,
                existing_server_default=server_default,
            )

    with op.batch_alter_table("owned_security") as batch_op:
        batch_op.alter_column(
            "book_value_adjustment",
            existing_type=_NEW_MONEY,
            type_=_OLD_MONEY,
            existing_nullable=False,
            existing_server_default="0.00",
        )
