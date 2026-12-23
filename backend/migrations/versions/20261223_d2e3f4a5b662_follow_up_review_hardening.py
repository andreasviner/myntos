"""Add session 2FA method, holiday-pay split, attestering account, and recurring anchor_day.

1. Adds nullable ``user_session.auth_method`` and ``user_session.mfa_verified_at`` so
   mandatory company 2FA policies verify how the active session actually signed in
   instead of only checking whether the user owns a passkey or TOTP device.
2. Adds nullable ``payroll_run_line.holiday_pay_prior_year_part`` and
   ``holiday_pay_same_year_part`` so explicit prior-year vs. same-year holiday-pay
   attribution is persisted permanently on each posted payroll run line.
3. Adds nullable ``attestering_request.approved_bank_account`` so two-person bill
   approvals bind to the supplier bank account reviewed by the approvers.
4. Adds nullable ``recurring_invoice.anchor_day`` (1..31) so monthly recurring
   invoices starting on the 29th-31st return to the intended day after shorter months.

**What it infers:** nothing. Every column starts ``NULL`` on pre-existing rows.

**What it refuses to guess:**
- Whether a pre-existing session signed in with 2FA (``auth_method`` and
  ``mfa_verified_at`` stay ``NULL`` until fresh authentication or 2FA verification).
- Whether an existing recurring invoice currently scheduled on the 28th originally
  started on the 28th, 29th, 30th, or 31st.
- Which bank account was shown during historical approvals before this column existed.
- Explicit prior/same-year holiday-pay splits on historical payroll lines (derived
  from posted accruals as before when ``NULL``).

Revision ID: d2e3f4a5b662
Revises: c1d2e3f4a561
Create Date: 2026-12-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d2e3f4a5b662"
down_revision = "c1d2e3f4a561"
branch_labels = None
depends_on = None

_AMOUNT = sa.Numeric(precision=38, scale=2)


def upgrade() -> None:
    with op.batch_alter_table("user_session") as batch_op:
        batch_op.add_column(sa.Column("auth_method", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("mfa_verified_at", sa.DateTime(timezone=True), nullable=True))

    with op.batch_alter_table("payroll_run_line") as batch_op:
        batch_op.add_column(sa.Column("holiday_pay_prior_year_part", _AMOUNT, nullable=True))
        batch_op.add_column(sa.Column("holiday_pay_same_year_part", _AMOUNT, nullable=True))
        batch_op.create_check_constraint(
            "hp_prior_part",
            "holiday_pay_prior_year_part IS NULL OR holiday_pay_prior_year_part >= 0",
        )
        batch_op.create_check_constraint(
            "hp_same_part",
            "holiday_pay_same_year_part IS NULL OR holiday_pay_same_year_part >= 0",
        )

    with op.batch_alter_table("attestering_request") as batch_op:
        batch_op.add_column(sa.Column("approved_bank_account", sa.String(length=64), nullable=True))

    with op.batch_alter_table("recurring_invoice") as batch_op:
        batch_op.add_column(sa.Column("anchor_day", sa.Integer(), nullable=True))
        batch_op.create_check_constraint(
            "anchor_day_range",
            "anchor_day IS NULL OR (anchor_day >= 1 AND anchor_day <= 31)",
        )


def downgrade() -> None:
    with op.batch_alter_table("recurring_invoice") as batch_op:
        batch_op.drop_constraint("anchor_day_range", type_="check")
        batch_op.drop_column("anchor_day")

    with op.batch_alter_table("attestering_request") as batch_op:
        batch_op.drop_column("approved_bank_account")

    with op.batch_alter_table("payroll_run_line") as batch_op:
        batch_op.drop_constraint("hp_same_part", type_="check")
        batch_op.drop_constraint("hp_prior_part", type_="check")
        batch_op.drop_column("holiday_pay_same_year_part")
        batch_op.drop_column("holiday_pay_prior_year_part")

    with op.batch_alter_table("user_session") as batch_op:
        batch_op.drop_column("mfa_verified_at")
        batch_op.drop_column("auth_method")
