"""Add ``app_user.preferred_language`` for Norwegian Bokmål (``nb``) and English (``en``).

Stores the signed-in person's chosen UI, email, and AI response language across
devices and Myntos portals (``myntos.no``, ``ansatt.myntos.no``,
``timelister.myntos.no``). Bounded by a CHECK constraint to ``('nb', 'en')``.

**What it infers:** nothing. Existing accounts default to ``'nb'`` (Norwegian
Bokmål), which was the only supported interface language prior to this change.

**What it refuses to guess:** which existing users prefer English. A user switches
explicitly via the header switcher or ``PATCH /api/v1/account/preferences``.

Revision ID: e5f6a7b8c905
Revises: d4e5f6a7b804
Create Date: 2026-12-01 12:15:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5f6a7b8c905"
down_revision: str | None = "d4e5f6a7b804"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("app_user") as batch:
        batch.add_column(
            sa.Column(
                "preferred_language",
                sa.String(length=8),
                nullable=False,
                server_default="nb",
            )
        )
        batch.create_check_constraint(
            "valid_preferred_language",
            "preferred_language IN ('nb', 'en')",
        )


def downgrade() -> None:
    with op.batch_alter_table("app_user") as batch:
        batch.drop_constraint("valid_preferred_language", type_="check")
        batch.drop_column("preferred_language")
