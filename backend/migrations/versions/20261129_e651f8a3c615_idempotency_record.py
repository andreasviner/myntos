"""Add ``idempotency_record`` table for safe ``Idempotency-Key`` retries.

Revision ID: e651f8a3c615
Revises: d540e7f2b504
Create Date: 2026-11-29 14:55:00.000000

Purely additive table storing scoped 24-hour idempotency replay outcomes for
authenticated state-changing requests (POST/PUT/PATCH) that opt in with an
``Idempotency-Key`` header. Infers nothing from existing rows and touches no
accounting tables.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e651f8a3c615"
down_revision = "d540e7f2b504"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "idempotency_record",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("actor_key", sa.String(length=64), nullable=False),
        sa.Column("company_scope", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("method", sa.String(length=10), nullable=False),
        sa.Column("path", sa.String(length=512), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False, server_default="in_progress"),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("content_type", sa.String(length=128), nullable=True),
        sa.Column("location", sa.String(length=512), nullable=True),
        sa.Column("response_body", sa.LargeBinary(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('in_progress', 'completed')",
            name="state_valid",
        ),
        sa.UniqueConstraint(
            "actor_key",
            "company_scope",
            "method",
            "path",
            "idempotency_key",
            name="uq_idempotency_scope_key",
        ),
    )
    op.create_index("ix_idempotency_record_expires_at", "idempotency_record", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_idempotency_record_expires_at", table_name="idempotency_record")
    op.drop_table("idempotency_record")
