"""Add ``company.logo_layout`` for user-selectable PDF logo header layouts.

Lets each company choose how its uploaded logo is arranged with the seller's
name on newly rendered invoice, credit note, quote, packing slip, and payment
reminder PDFs: ``side_by_side`` (logo, divider, name), ``stacked`` (logo above
full-size name), ``compact_name`` (larger logo alone at top with the legal
seller name above the address), or ``none`` (no logo on PDFs; text-only
letterhead, while the logo stays visible in the company selector).

**What it infers:** existing companies start on ``side_by_side`` (the compact
horizontal masthead default), backfilled via a temporary server default that is
dropped again immediately so the model carries the only default.

**What it refuses to guess:** whether an existing company with a wide wordmark
logo prefers ``stacked`` or ``compact_name`` — owners and members can switch at
any time under ``/faktura/#logo`` or ``/organisasjon/#logo``, and already
issued PDFs keep their archived bytes untouched.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "y3a4b5c6d713"
down_revision: str | Sequence[str] | None = "x2f3a4b5c612"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "company",
        sa.Column(
            "logo_layout", sa.String(length=32), nullable=False, server_default="side_by_side"
        ),
    )
    with op.batch_alter_table("company") as batch:
        batch.alter_column("logo_layout", server_default=None)


def downgrade() -> None:
    with op.batch_alter_table("company") as batch:
        batch.drop_column("logo_layout")
