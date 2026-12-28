"""Add nullable external prior-turnover columns on ``company`` for MVA threshold tracking.

Allows mid-year migrating businesses (starting in Myntos with only opening
balances and no individual prior sales vouchers) to record self-attested
taxable turnover from their previous accounting system so the rolling 12-month
50 000 kr / 140 000 kr MVA registration tracker (merverdiavgiftsloven § 2-1)
can warn before crossing the statutory threshold.

Columns added to ``company``:
- ``external_prior_turnover_amount``: ``Numeric(14, 2)``, nullable, with check
  constraint ``external_prior_turnover_amount IS NULL OR external_prior_turnover_amount >= 0``.
- ``external_prior_turnover_as_of``: ``Date``, nullable.
- ``external_prior_turnover_note``: ``String(255)``, nullable.

**What it infers:** nothing. Every existing company starts with all three
columns set to ``NULL`` so rolling 12-month turnover continues to reflect
posted ledger entries only.

**What it refuses to guess:**
- Prior-system taxable turnover for existing companies from opening balances
  (opening balances do not distinguish taxable turnover from exempt sales or
  prior-year balances, and silently fabricating turnover could trigger wrong
  VAT registration advice).
- Whether imported pre-registration sales on accounts ``3200``-``3999`` or
  with SAF-T code ``6`` were actually taxable turnover; those remain
  unchanged in the ledger and are surfaced diagnostically for explicit review.

Revision ID: f0a1b2c3d470
Revises: e9f0a1b2c369
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f0a1b2c3d470"
down_revision: str | Sequence[str] | None = "e9f0a1b2c369"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK_NAME = "external_prior_turnover_non_negative"
_CHECK_EXPR = "external_prior_turnover_amount IS NULL OR external_prior_turnover_amount >= 0"


def upgrade() -> None:
    with op.batch_alter_table("company") as batch_op:
        batch_op.add_column(
            sa.Column(
                "external_prior_turnover_amount",
                sa.Numeric(precision=14, scale=2),
                nullable=True,
            )
        )
        batch_op.add_column(sa.Column("external_prior_turnover_as_of", sa.Date(), nullable=True))
        batch_op.add_column(
            sa.Column("external_prior_turnover_note", sa.String(length=255), nullable=True)
        )
        batch_op.create_check_constraint(_CHECK_NAME, _CHECK_EXPR)


def downgrade() -> None:
    with op.batch_alter_table("company") as batch_op:
        batch_op.drop_constraint(_CHECK_NAME, type_="check")
        batch_op.drop_column("external_prior_turnover_note")
        batch_op.drop_column("external_prior_turnover_as_of")
        batch_op.drop_column("external_prior_turnover_amount")
