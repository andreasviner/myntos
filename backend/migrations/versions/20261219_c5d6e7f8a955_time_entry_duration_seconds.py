"""Add exact integer ``duration_seconds`` column on ``time_entry``.

Stores exact entry duration in seconds (``1..86400``) alongside the legacy
2-decimal ``hours`` column so non-terminating durations such as ``1:20``
(80 minutes = 4 800 s = 4/3 h) never lose precision across reports, weekly
summaries, payroll transfer, or draft invoices (GitHub issue #55).

**What it infers:** every pre-existing ``time_entry`` row receives
``duration_seconds = CAST(ROUND(hours * 3600) AS INTEGER)``. Because every
legacy 2-decimal hour is a multiple of ``0.01 h = 36 s``, this backfill is
exact and leaves all historical hours and invoiced totals unchanged.

**What it refuses to guess:** never attempts to guess sub-decimal minutes on
historical rows (for example turning a legacy ``1.33`` row into ``1:20`` /
``4800 s``), because a legacy ``1.33`` entry could have been entered literally
and already billed. On downgrade, refuses to drop ``duration_seconds`` if any
row carries precision beyond 2-decimal ``hours``
(``duration_seconds <> CAST(ROUND(hours * 3600) AS INTEGER)``).

Revision ID: c5d6e7f8a955
Revises: b4c5d6e7f854
Create Date: 2026-12-19
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c5d6e7f8a955"
down_revision = "b4c5d6e7f854"
branch_labels = None
depends_on = None

_TABLE = "time_entry"
_COLUMN = "duration_seconds"
_CHECK_NAME = "duration_seconds_range"
_CHECK_EXPR = "duration_seconds > 0 AND duration_seconds <= 86400"


def _existing_columns(table: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    cols = _existing_columns(_TABLE)
    if _COLUMN not in cols:
        with op.batch_alter_table(_TABLE) as batch:
            batch.add_column(sa.Column(_COLUMN, sa.Integer(), nullable=True))

    op.execute(
        sa.text(
            "UPDATE time_entry "
            "SET duration_seconds = CAST(ROUND(hours * 3600) AS INTEGER) "
            "WHERE duration_seconds IS NULL"
        )
    )

    if _COLUMN not in cols or op.get_context().as_sql:
        with op.batch_alter_table(_TABLE) as batch:
            batch.alter_column(_COLUMN, existing_type=sa.Integer(), nullable=False)
            batch.create_check_constraint(_CHECK_NAME, _CHECK_EXPR)


def downgrade() -> None:
    cols = _existing_columns(_TABLE)
    if not op.get_context().as_sql and _COLUMN in cols:
        bind = op.get_bind()
        precise_rows = bind.execute(
            sa.text(
                "SELECT COUNT(*) FROM time_entry "
                "WHERE duration_seconds <> CAST(ROUND(hours * 3600) AS INTEGER)"
            )
        ).scalar_one()
        if precise_rows:
            raise RuntimeError(
                f"Cannot downgrade c5d6e7f8a955: {precise_rows} time_entry row(s) store "
                "exact duration_seconds precision that cannot be represented in 2-decimal hours."
            )
    if _COLUMN in cols or op.get_context().as_sql:
        with op.batch_alter_table(_TABLE) as batch:
            batch.drop_constraint(_CHECK_NAME, type_="check")
            batch.drop_column(_COLUMN)
