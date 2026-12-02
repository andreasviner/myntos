"""Anonymous, PII-redacted log of questions asked to Myntos's AIs: ``ki_question_log``.

For ``myntos.domain.ki_questions`` and the operator's page ``/drift/``
(``docs/operator.md``). Records user prompts asked across all Myntos AI
surfaces (frontpage router, KI-chat, contextual help drawer, employee portals,
invoice drafting, and bilag descriptions/follow-ups) after stripping PII
(company name, user name, party names, emails, orgnrs, national IDs, bank
accounts/IBANs, phone numbers, URLs, and monetary amounts).

Like ``server_error`` and ``feedback``, the table deliberately holds **no**
``company_id``, **no** ``user_id``, **no** IP address, and **no** foreign keys,
so GDPR account/company erasure has nothing to delete here and rows expire
automatically after 30 days.

**What it infers:** nothing. The table starts empty.

**What it refuses to guess:** historical questions asked before this revision.
Saved ``ki_chat_message`` rows belong strictly to each company's books and are
never backfilled into the operator's anonymous question log.

Revision ID: a7b8c9d0e107
Revises: f6a7b8c9d006
Create Date: 2026-12-02 10:45:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7b8c9d0e107"
down_revision: str | None = "f6a7b8c9d006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ki_question_log",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("surface", sa.String(length=32), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=True),
        sa.Column("route_href", sa.String(length=120), nullable=True),
        sa.Column("ki_level", sa.String(length=16), nullable=True),
        sa.Column("ki_used", sa.Boolean(), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column("redacted", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ki_question_log_created_at", "ki_question_log", ["created_at"])
    op.create_index(
        "ix_ki_question_log_surface_created_at",
        "ki_question_log",
        ["surface", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_ki_question_log_surface_created_at", table_name="ki_question_log")
    op.drop_index("ix_ki_question_log_created_at", table_name="ki_question_log")
    op.drop_table("ki_question_log")
