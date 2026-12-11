"""Add voluntary extra tax withholding columns to employee and payroll_run_line.

Implements Norwegian voluntary extra withholding («frivillig ekstra
skattetrekk», skattebetalingsloven § 5-5 andre ledd) strictly separate from the
official Skatteetaten tax card snapshot so automatic skattekort fetches never
overwrite employee requests:

- ``employee.extra_tax_amount`` (``Numeric(38, 2)``, nullable, ``>= 0``):
  standing fixed NOK extra withholding per payroll run.
- ``employee.extra_tax_min_percent`` (``Numeric(6, 2)``, nullable, ``> 0`` and
  ``<= 100``): standing voluntary minimum/target tax rate in percent.
- ``payroll_run_line.extra_forskuddstrekk`` (``Numeric(38, 2)``, non-null,
  ``server_default='0.00'``, ``>= 0``): exact extra NOK withheld above the
  statutory skattekort amount (while ``forskuddstrekk`` remains the combined
  total for GL 2600, Skatteetaten payment, and A-melding).
- ``payroll_run_line.extra_tax_override_amount`` (``Numeric(38, 2)``, nullable,
  ``>= 0``) and ``payroll_run_line.extra_tax_override_min_percent``
  (``Numeric(6, 2)``, nullable, ``>= 0`` and ``<= 100``): persisted per-run
  override inputs (``NULL`` = inherit standing setting, ``0.00`` = explicitly
  disabled for this run, ``> 0`` = explicit override) so draft edits preserve
  per-run adjustments cleanly.

**What it infers:** every existing row in ``employee`` receives ``NULL`` for
``extra_tax_amount`` and ``extra_tax_min_percent`` (no standing voluntary extra
withholding), and every existing row in ``payroll_run_line`` receives
``extra_forskuddstrekk = 0.00`` and ``NULL`` for the per-run override columns,
preserving all historical payroll runs, GL entries, and A-meldinger untouched.

**What it refuses to guess:** on downgrade, how to preserve active standing
voluntary extra tax settings on employees or recorded extra withholding on
payroll lines once those columns are dropped. Downgrade raises if any employee
has a non-null extra tax setting or any payroll run line records non-zero
``extra_forskuddstrekk`` or a per-run override.

Revision ID: t8b9c0d1e208
Revises: s7a8b9c0d107
Create Date: 2026-12-11 13:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "t8b9c0d1e208"
down_revision: str | Sequence[str] | None = "s7a8b9c0d107"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_AMOUNT = sa.Numeric(38, 2)
_PERCENT = sa.Numeric(6, 2)

_EMP_EXTRA_AMT_CHECK = "extra_tax_amount"
_EMP_EXTRA_PCT_CHECK = "extra_tax_min_percent"
_LINE_EXTRA_TAX_CHECK = "extra_forskuddstrekk"
_LINE_OV_AMT_CHECK = "extra_tax_override_amount"
_LINE_OV_PCT_CHECK = "extra_tax_override_min_percent"


def upgrade() -> None:
    with op.batch_alter_table("employee") as batch:
        batch.add_column(sa.Column("extra_tax_amount", _AMOUNT, nullable=True))
        batch.add_column(sa.Column("extra_tax_min_percent", _PERCENT, nullable=True))
        batch.create_check_constraint(
            _EMP_EXTRA_AMT_CHECK,
            "extra_tax_amount IS NULL OR extra_tax_amount >= 0",
        )
        batch.create_check_constraint(
            _EMP_EXTRA_PCT_CHECK,
            "extra_tax_min_percent IS NULL OR "
            "(extra_tax_min_percent > 0 AND extra_tax_min_percent <= 100)",
        )

    with op.batch_alter_table("payroll_run_line") as batch:
        batch.add_column(
            sa.Column(
                "extra_forskuddstrekk",
                _AMOUNT,
                nullable=False,
                server_default="0.00",
            )
        )
        batch.add_column(sa.Column("extra_tax_override_amount", _AMOUNT, nullable=True))
        batch.add_column(sa.Column("extra_tax_override_min_percent", _PERCENT, nullable=True))
        batch.create_check_constraint(
            _LINE_EXTRA_TAX_CHECK,
            "extra_forskuddstrekk >= 0",
        )
        batch.create_check_constraint(
            _LINE_OV_AMT_CHECK,
            "extra_tax_override_amount IS NULL OR extra_tax_override_amount >= 0",
        )
        batch.create_check_constraint(
            _LINE_OV_PCT_CHECK,
            "extra_tax_override_min_percent IS NULL OR "
            "(extra_tax_override_min_percent >= 0 AND extra_tax_override_min_percent <= 100)",
        )


def downgrade() -> None:
    bind = op.get_bind()
    emp_count = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM employee "
            "WHERE extra_tax_amount IS NOT NULL OR extra_tax_min_percent IS NOT NULL"
        )
    ).scalar_one()
    if emp_count:
        raise RuntimeError(
            f"Cannot downgrade t8b9c0d1e208: {emp_count} employee row(s) have voluntary extra "
            "tax withholding settings that cannot be dropped without losing employee requests."
        )

    line_count = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM payroll_run_line "
            "WHERE extra_forskuddstrekk > 0 "
            "OR extra_tax_override_amount IS NOT NULL "
            "OR extra_tax_override_min_percent IS NOT NULL"
        )
    ).scalar_one()
    if line_count:
        raise RuntimeError(
            f"Cannot downgrade t8b9c0d1e208: {line_count} payroll_run_line row(s) record "
            "voluntary extra tax withholding or overrides that would be lost."
        )

    with op.batch_alter_table("payroll_run_line") as batch:
        batch.drop_constraint(_LINE_OV_PCT_CHECK, type_="check")
        batch.drop_constraint(_LINE_OV_AMT_CHECK, type_="check")
        batch.drop_constraint(_LINE_EXTRA_TAX_CHECK, type_="check")
        batch.drop_column("extra_tax_override_min_percent")
        batch.drop_column("extra_tax_override_amount")
        batch.drop_column("extra_forskuddstrekk")

    with op.batch_alter_table("employee") as batch:
        batch.drop_constraint(_EMP_EXTRA_PCT_CHECK, type_="check")
        batch.drop_constraint(_EMP_EXTRA_AMT_CHECK, type_="check")
        batch.drop_column("extra_tax_min_percent")
        batch.drop_column("extra_tax_amount")
