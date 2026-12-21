"""Add ``commerce_oauth_attempt`` table for single-use browser-bound connector OAuth flows.

Replaces stateless signed OAuth ``state`` tokens for third-party commerce
connectors (Shopify, Stripe Connect, Zettle, SumUp) with single-use server-side
attempts keyed by ``state_hash`` (SHA-256 digest of a cryptographic random
``state`` value), bound to the initiating ``(company_id, user_id)`` and browser
flow cookie.

**What it infers:** nothing. The table starts empty on upgrade because OAuth
attempts are ephemeral (15-minute TTL) and any pre-existing in-flight flow is
simply restarted.

**What it refuses to guess:** never backfills or mutates existing
``commerce_connection`` rows on upgrade or downgrade.

Revision ID: e7f8a9b0c157
Revises: d6e7f8a9b056
Create Date: 2026-12-20
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "e7f8a9b0c157"
down_revision = "d6e7f8a9b056"
branch_labels = None
depends_on = None

_TABLE = "commerce_oauth_attempt"
_JSON_TYPE = sa.JSON().with_variant(JSONB(), "postgresql")


def _has_table(name: str) -> bool:
    if op.get_context().as_sql:
        return False
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if _has_table(_TABLE):
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("state_hash", sa.String(64), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=True),
        sa.Column("config_json", _JSON_TYPE, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("state_hash", name="uq_commerce_oauth_attempt_state_hash"),
        sa.CheckConstraint("expires_at > created_at", name="expires_after_creation"),
    )
    op.create_index("ix_commerce_oauth_attempt_expires_at", _TABLE, ["expires_at"])
    op.create_index("ix_commerce_oauth_attempt_company_user", _TABLE, ["company_id", "user_id"])


def downgrade() -> None:
    if not op.get_context().as_sql and not _has_table(_TABLE):
        return
    op.drop_index("ix_commerce_oauth_attempt_company_user", table_name=_TABLE)
    op.drop_index("ix_commerce_oauth_attempt_expires_at", table_name=_TABLE)
    op.drop_table(_TABLE)
