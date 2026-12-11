"""Add optional JSON ``details`` metadata column to ``share_event``.

Stores structured Skatteetaten RF-1086 restructuring (omorganisering) metadata
and optional ``HH:MM:SS`` same-day event ordering on ``share_event`` rows:
counterparty / parent orgnr, ISIN, share class, shares, and par value for
skattefri fusjon, fisjon, trekantfusjon, trekantfisjon, and utfisjonering
(Posts 10, 12, 15, 18, 24, 26, 29, and 30).

**What it infers:** ``NULL`` on historical rows created before this revision.
**What it refuses to guess:** historical restructuring counterparty metadata.

Revision ID: m1a2b3c4d501
Revises: c9d0e1f2a309
Create Date: 2026-12-10 09:45:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "m1a2b3c4d501"
down_revision: str | Sequence[str] | None = "c9d0e1f2a309"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON_DOC = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    bind = op.get_bind()
    existing_cols = {col["name"] for col in sa.inspect(bind).get_columns("share_event")}
    if "details" not in existing_cols:
        op.add_column("share_event", sa.Column("details", _JSON_DOC, nullable=True))


def downgrade() -> None:
    op.drop_column("share_event", "details")
