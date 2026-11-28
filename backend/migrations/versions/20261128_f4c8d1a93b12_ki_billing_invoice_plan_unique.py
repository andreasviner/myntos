"""Include plan in KiBillingInvoice uniqueness so mid-month upgrades can be invoiced.

Switching to a higher-priced KI plan mid-month immediately unlocks a larger
weekly quota and must issue a section 5-1 upgrade-difference invoice for the
running period rather than granting the higher tier for free. Replacing the
unique constraint ``(company_id, period_start, period_end)`` with
``(company_id, period_start, period_end, plan)`` allows one invoice per plan
tier within a billing cycle while keeping each tier idempotent.

**What it infers:** existing ``ki_billing_invoice`` rows already satisfy the
wider unique key ``(company_id, period_start, period_end, plan)`` because they
were unique on ``(company_id, period_start, period_end)``.

**What it refuses to guess:** historical mid-month plan changes that occurred
before this migration (no retroactive upgrade invoices are generated).

Revision ID: f4c8d1a93b12
Revises: e7a2b5c91d04
Create Date: 2026-11-28 21:30:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "f4c8d1a93b12"
down_revision: str | Sequence[str] | None = "e7a2b5c91d04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("ki_billing_invoice") as batch_op:
        batch_op.drop_constraint("uq_ki_billing_invoice_period", type_="unique")
        batch_op.create_unique_constraint(
            "uq_ki_billing_invoice_period_plan",
            ["company_id", "period_start", "period_end", "plan"],
        )


def downgrade() -> None:
    with op.batch_alter_table("ki_billing_invoice") as batch_op:
        batch_op.drop_constraint("uq_ki_billing_invoice_period_plan", type_="unique")
        batch_op.create_unique_constraint(
            "uq_ki_billing_invoice_period",
            ["company_id", "period_start", "period_end"],
        )
