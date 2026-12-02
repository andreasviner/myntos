"""Add terms-acceptance audit columns to ``ki_subscription``.

Revision ID: f7a3c9e2d418
Revises: f762b9c4d726
Create Date: 2026-11-29 22:35:00.000000

Adds nullable ``terms_accepted_at`` and ``terms_version`` columns to
``ki_subscription`` so every subscription activation or plan change records
when an owner explicitly confirmed the agreement and which published version
of ``/vilkar/#ki-planer`` applied (ehandelsloven §§ 11-12).

Infers nothing and refuses to guess for any pre-existing rows: existing
subscriptions keep ``NULL`` in both columns until the owner next confirms a
plan change.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "f7a3c9e2d418"
down_revision = "f762b9c4d726"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ki_subscription",
        sa.Column("terms_accepted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "ki_subscription",
        sa.Column("terms_version", sa.String(length=32), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("ki_subscription", "terms_version")
    op.drop_column("ki_subscription", "terms_accepted_at")
