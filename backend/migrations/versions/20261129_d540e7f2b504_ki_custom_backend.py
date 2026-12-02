"""Add ki_custom_backend table for per-company custom AI backend configuration.

Creates the company-scoped ``ki_custom_backend`` table so an owner or
administrator can connect their own OpenAI-compatible AI endpoint (Løynd API
key, Løynd on-prem, Ollama, vLLM, llama.cpp, or another provider) for «Medium»
and «Smart» (and optionally «Gratis» in Advanced settings) without a Myntos KI
subscription plan.

Secrets (API keys and custom HTTP headers) are stored strictly as Fernet
ciphertext (``LargeBinary``); only short masked hints and header names are stored
for display. ``company_id`` uses ``ON DELETE CASCADE`` and
``updated_by_user_id`` uses ``ON DELETE SET NULL`` per docs/gdpr.md.

**What it infers:** nothing. Existing companies have no row and continue using
Myntos's built-in Løynd configuration unchanged.

**What it refuses to guess:** custom AI endpoints, model names, or privacy
consent for any existing company.

Revision ID: d540e7f2b504
Revises: c430d6e1a403
Create Date: 2026-11-29 14:15:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "d540e7f2b504"
down_revision: str | Sequence[str] | None = "c430d6e1a403"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_COL = sa.JSON().with_variant(JSONB, "postgresql")


def upgrade() -> None:
    op.create_table(
        "ki_custom_backend",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("provider", sa.String(length=32), nullable=False, server_default="custom"),
        sa.Column("base_url", sa.String(length=500), nullable=True),
        sa.Column("api_key_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("api_key_hint", sa.String(length=24), nullable=True),
        sa.Column("medium_model", sa.String(length=160), nullable=True),
        sa.Column("medium_base_url", sa.String(length=500), nullable=True),
        sa.Column("medium_api_key_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("medium_api_key_hint", sa.String(length=24), nullable=True),
        sa.Column("smart_model", sa.String(length=160), nullable=True),
        sa.Column("smart_base_url", sa.String(length=500), nullable=True),
        sa.Column("smart_api_key_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("smart_api_key_hint", sa.String(length=24), nullable=True),
        sa.Column("free_model", sa.String(length=160), nullable=True),
        sa.Column("free_base_url", sa.String(length=500), nullable=True),
        sa.Column("free_api_key_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("free_api_key_hint", sa.String(length=24), nullable=True),
        sa.Column("extra_body", JSON_COL, nullable=False, server_default=sa.text("'{}'")),
        sa.Column("extra_headers_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("extra_header_names", JSON_COL, nullable=False, server_default=sa.text("'[]'")),
        sa.Column("timeout_seconds", sa.Integer(), nullable=True),
        sa.Column("privacy_acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by_user_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", name="uq_ki_custom_backend_company_id"),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
    )


def downgrade() -> None:
    op.drop_table("ki_custom_backend")
