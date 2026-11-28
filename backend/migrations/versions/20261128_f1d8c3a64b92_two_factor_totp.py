"""Add two-factor authentication (TOTP + recovery codes) tables for password accounts.

Adds three identity tables supporting RFC 6238 TOTP and single-use recovery
codes:

- ``user_totp``: one row per user holding the Fernet-encrypted TOTP secret
  (``secret_encrypted``), ``confirmed_at`` (NULL until the user confirms their
  authenticator app with a valid code), and ``last_used_step`` (monotonic
  30-second window counter preventing code replay).
- ``user_recovery_code``: single-use backup codes stored strictly as SHA-256
  digests (``code_hash``) with ``consumed_at``.
- ``totp_login_challenge``: short-lived (5-minute) login challenge tokens
  stored as SHA-256 digests with a 5-attempt cap so password login never issues
  a session cookie before the second factor succeeds.

**What it infers:** nothing about existing accounts. All three tables start
empty, so existing password, Google, Microsoft and BankID accounts continue
signing in unchanged until an individual password user opts in on ``/konto/``.

**What it refuses to guess:** which accounts should have two-factor
authentication enabled, or any encryption key or seed for existing users.

Revision ID: f1d8c3a64b92
Revises: f4c8d1a93b12
Create Date: 2026-11-28 20:15:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f1d8c3a64b92"
down_revision: str | Sequence[str] | None = "f4c8d1a93b12"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_totp",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("secret_encrypted", sa.LargeBinary(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_step", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_user_totp_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_totp")),
        sa.UniqueConstraint("user_id", name="uq_user_totp_user_id"),
    )

    op.create_table(
        "user_recovery_code",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_user_recovery_code_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_recovery_code")),
        sa.UniqueConstraint("user_id", "code_hash", name="uq_user_recovery_code_user_code"),
    )
    op.create_index("ix_user_recovery_code_user_id", "user_recovery_code", ["user_id"])

    op.create_table(
        "totp_login_challenge",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "issue_bearer_token",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_totp_login_challenge_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_totp_login_challenge")),
        sa.UniqueConstraint("token_hash", name="uq_totp_login_challenge_token_hash"),
    )
    op.create_index("ix_totp_login_challenge_user_id", "totp_login_challenge", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_totp_login_challenge_user_id", table_name="totp_login_challenge")
    op.drop_table("totp_login_challenge")

    op.drop_index("ix_user_recovery_code_user_id", table_name="user_recovery_code")
    op.drop_table("user_recovery_code")

    op.drop_table("user_totp")
