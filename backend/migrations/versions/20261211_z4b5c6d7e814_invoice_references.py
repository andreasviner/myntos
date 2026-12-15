"""Party invoice references: customer default buyer reference and «Krever referanse».

On ``party`` (customers' invoicing settings):

1. ``default_buyer_reference`` (``String(128)``, nullable): the customer's
   standing «Deres referanse» (EN 16931 BT-10), copied onto new invoice drafts
   that carry no reference of their own.
2. ``reference_required`` (``Boolean``, not null): when true, an invoice to the
   customer cannot be issued without «Deres referanse» or a PO number, because
   the buyer's accounts payable rejects it otherwise.

**What it infers:** every existing party starts with no default buyer reference
and ``reference_required = false``, which is exactly how invoicing behaved
before the columns existed. The backfill uses a temporary server default that
is dropped again so the model carries the only default.

**What it refuses to guess:** which customers require a buyer reference or PO
number on issued invoices.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "z4b5c6d7e814"
down_revision: str | Sequence[str] | None = "y3a4b5c6d713"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "party", sa.Column("default_buyer_reference", sa.String(length=128), nullable=True)
    )
    op.add_column(
        "party",
        sa.Column("reference_required", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    with op.batch_alter_table("party") as batch:
        batch.alter_column("reference_required", server_default=None)


def downgrade() -> None:
    with op.batch_alter_table("party") as batch:
        batch.drop_column("reference_required")
        batch.drop_column("default_buyer_reference")
