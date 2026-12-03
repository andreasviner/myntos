"""Store optional model thinking traces on saved KI chat messages.

Adds nullable ``ki_chat_message.thinking`` (``TEXT``) so assistant replies from
reasoning models (and conversations moved from the front-page assistant into
``/ki/``) preserve their collapsible thinking trace across page reloads and
thread switches. Never fed back into prompt history.

**What it infers:** nothing. Existing chat messages receive ``NULL``.

**What it refuses to guess:** historical reasoning traces that were discarded
before this revision.

Revision ID: b8c9d0e1f208
Revises: a7b8c9d0e107
Create Date: 2026-12-02 11:45:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b8c9d0e1f208"
down_revision: str | Sequence[str] | None = "a7b8c9d0e107"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ki_chat_message", sa.Column("thinking", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("ki_chat_message", "thinking")
