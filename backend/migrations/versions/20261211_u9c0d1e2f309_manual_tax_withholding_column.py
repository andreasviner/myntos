"""Add opt-in manual tax withholding column toggle and target total tax override.

Adds two columns supporting a direct per-run total withholding tax input
(«Skattetrekk denne måneden (kr)») strictly enforcing skattebetalingsloven § 5-5
(cannot withhold less than the official skattekort):

- ``payroll_settings.show_manual_tax_withholding`` (``Boolean``, non-null,
  ``server_default=false``): opt-in company toggle showing the direct
  «Skattetrekk denne måneden (kr)» column in payroll run tables (hidden by
  default so routine runs stay clean and skattekort-driven).
- ``payroll_run_line.target_forskuddstrekk_override`` (``Numeric(38, 2)``,
  nullable, ``>= 0``): persisted per-run target total withholding in NOK so
  draft edits preserve and allow clearing the chosen target amount cleanly.

**What it infers:** every existing ``payroll_settings`` row defaults to
``show_manual_tax_withholding = false`` (matching previous UI behavior), and
every existing ``payroll_run_line`` row receives ``NULL`` for
``target_forskuddstrekk_override``, leaving all historical payroll runs, GL
postings, and A-meldinger untouched.

**What it refuses to guess:** on downgrade, how to preserve enabled manual
withholding column toggles or recorded per-run target withholding overrides once
those columns are removed. Downgrade raises if any company has
``show_manual_tax_withholding = true`` or any ``payroll_run_line`` has a
non-null ``target_forskuddstrekk_override``.

Revision ID: u9c0d1e2f309
Revises: t8b9c0d1e208
Create Date: 2026-12-11 13:35:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "u9c0d1e2f309"
down_revision: str | Sequence[str] | None = "t8b9c0d1e208"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_AMOUNT = sa.Numeric(38, 2)
_LINE_TARGET_TAX_CHECK = "target_forskuddstrekk_override"


def upgrade() -> None:
    with op.batch_alter_table("payroll_settings") as batch:
        batch.add_column(
            sa.Column(
                "show_manual_tax_withholding",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )

    with op.batch_alter_table("payroll_run_line") as batch:
        batch.add_column(sa.Column("target_forskuddstrekk_override", _AMOUNT, nullable=True))
        batch.create_check_constraint(
            _LINE_TARGET_TAX_CHECK,
            "target_forskuddstrekk_override IS NULL OR target_forskuddstrekk_override >= 0",
        )


def downgrade() -> None:
    bind = op.get_bind()
    settings_count = bind.execute(
        sa.text("SELECT COUNT(*) FROM payroll_settings WHERE show_manual_tax_withholding IS TRUE")
    ).scalar_one()
    if settings_count:
        raise RuntimeError(
            f"Cannot downgrade u9c0d1e2f309: {settings_count} payroll_settings row(s) have "
            "show_manual_tax_withholding enabled."
        )

    line_count = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM payroll_run_line WHERE target_forskuddstrekk_override IS NOT NULL"
        )
    ).scalar_one()
    if line_count:
        raise RuntimeError(
            f"Cannot downgrade u9c0d1e2f309: {line_count} payroll_run_line row(s) record "
            "target_forskuddstrekk_override values that would be lost."
        )

    with op.batch_alter_table("payroll_run_line") as batch:
        batch.drop_constraint(_LINE_TARGET_TAX_CHECK, type_="check")
        batch.drop_column("target_forskuddstrekk_override")

    with op.batch_alter_table("payroll_settings") as batch:
        batch.drop_column("show_manual_tax_withholding")
