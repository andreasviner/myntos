"""Store validated Analyse chart requests on saved KI chat messages.

Adds ``ki_chat_message.charts`` (JSON / JSONB, defaulting to ``[]``) so
assistant answers in ``/ki/`` can attach graphs backed by the same dataset
pipeline as ``/analyse/``. Only the compact validated request specs
(``datasett``, ``visning``, ``fra``, ``til``, ``sammenlign``, ``topp``) are
stored; the figures are hydrated live from the ledger on every read, matching
``ki_report.body``.

**What it infers:** nothing. Existing chat messages had no structured charts
and receive an empty list ``[]``.

**What it refuses to guess:** retrofitting charts onto older text-only chat
replies.

Revision ID: a9c4e2b71f38
Revises: f4c8a1d3e920
Create Date: 2026-11-28 23:20:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a9c4e2b71f38"
down_revision: str | Sequence[str] | None = "f4c8a1d3e920"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON_DOC = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    bind = op.get_bind()
    default_expr = sa.text("'[]'::jsonb") if bind.dialect.name == "postgresql" else sa.text("'[]'")
    op.add_column(
        "ki_chat_message",
        sa.Column("charts", _JSON_DOC, nullable=False, server_default=default_expr),
    )


def downgrade() -> None:
    op.drop_column("ki_chat_message", "charts")
