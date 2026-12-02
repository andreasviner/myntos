"""Add ``biometric_device`` and ``biometric_login_challenge`` tables for mobile Face ID.

Revision ID: f762b9c4d726
Revises: e651f8a3c615
Create Date: 2026-11-29 22:05:00.000000

Purely additive identity tables for hardware-backed mobile biometric sign-in on
iOS (Face ID / Touch ID) and Android (BiometricPrompt). Stores only the public
NIST P-256 SPKI key, a coarse device label, and hashed opaque identifiers — no
biometric templates ever leave the device. Infers nothing from existing rows
and touches no accounting tables.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "f762b9c4d726"
down_revision = "e651f8a3c615"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "biometric_device",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("key_id_hash", sa.String(length=64), nullable=False),
        sa.Column("device_name", sa.String(length=120), nullable=False),
        sa.Column("platform", sa.String(length=16), nullable=False),
        sa.Column("public_key_spki", sa.Text(), nullable=False),
        sa.Column("public_key_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("key_id_hash", name="uq_biometric_device_key_id_hash"),
    )
    op.create_index("ix_biometric_device_user_id", "biometric_device", ["user_id"])

    op.create_table(
        "biometric_login_challenge",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "device_id",
            sa.Integer(),
            sa.ForeignKey("biometric_device.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("nonce", sa.String(length=64), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("token_hash", name="uq_biometric_login_challenge_token_hash"),
        sa.CheckConstraint(
            "expires_at > created_at",
            name="expires_after_creation",
        ),
    )
    op.create_index(
        "ix_biometric_login_challenge_device_id", "biometric_login_challenge", ["device_id"]
    )
    op.create_index(
        "ix_biometric_login_challenge_user_id", "biometric_login_challenge", ["user_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_biometric_login_challenge_user_id", table_name="biometric_login_challenge")
    op.drop_index("ix_biometric_login_challenge_device_id", table_name="biometric_login_challenge")
    op.drop_table("biometric_login_challenge")
    op.drop_index("ix_biometric_device_user_id", table_name="biometric_device")
    op.drop_table("biometric_device")
