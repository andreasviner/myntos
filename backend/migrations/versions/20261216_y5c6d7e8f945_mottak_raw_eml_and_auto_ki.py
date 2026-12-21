"""Add raw .eml retention, email sent_at, and automatic Mottatt KI analysis columns.

Infers default automatic Mottatt KI analysis (enabled at the free Lite tier) on
existing company inboxes and leaves ``raw_eml_storage_key``, ``raw_eml_sha256``,
``sent_at``, and ``ai_analyzed_at`` NULL for historical items. Refuses to guess
original RFC 5322 ``Date`` headers or reconstruct raw ``.eml`` files for past mail.

Revision ID: y5c6d7e8f945
Revises: x4b5c6d7e844
Create Date: 2026-12-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "y5c6d7e8f945"
down_revision = "x4b5c6d7e844"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str, *, default_offline: bool) -> bool:
    if op.get_context().as_sql:
        return default_offline
    inspector = sa.inspect(op.get_bind())
    return any(col["name"] == column for col in inspector.get_columns(table))


def upgrade() -> None:
    if not _has_column("company_inbox_address", "auto_analyze_enabled", default_offline=False):
        op.add_column(
            "company_inbox_address",
            sa.Column(
                "auto_analyze_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
        )
    if not _has_column("company_inbox_address", "auto_analyze_level", default_offline=False):
        op.add_column(
            "company_inbox_address",
            sa.Column(
                "auto_analyze_level",
                sa.String(length=16),
                nullable=False,
                server_default="free",
            ),
        )
    if not _has_column("incoming_mail_document", "sent_at", default_offline=False):
        op.add_column(
            "incoming_mail_document",
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        )
    if not _has_column("incoming_mail_document", "raw_eml_storage_key", default_offline=False):
        op.add_column(
            "incoming_mail_document",
            sa.Column("raw_eml_storage_key", sa.String(length=512), nullable=True),
        )
    if not _has_column("incoming_mail_document", "raw_eml_sha256", default_offline=False):
        op.add_column(
            "incoming_mail_document",
            sa.Column("raw_eml_sha256", sa.String(length=64), nullable=True),
        )
    if not _has_column("incoming_mail_document", "ai_suggestion_json", default_offline=False):
        op.add_column(
            "incoming_mail_document",
            sa.Column("ai_suggestion_json", sa.Text(), nullable=True),
        )
    if not _has_column("incoming_mail_document", "ai_analyzed_at", default_offline=False):
        op.add_column(
            "incoming_mail_document",
            sa.Column("ai_analyzed_at", sa.DateTime(timezone=True), nullable=True),
        )
    if not _has_column("incoming_mail_document", "ai_analyzed_level", default_offline=False):
        op.add_column(
            "incoming_mail_document",
            sa.Column("ai_analyzed_level", sa.String(length=16), nullable=True),
        )


def downgrade() -> None:
    for table, column in (
        ("incoming_mail_document", "ai_analyzed_level"),
        ("incoming_mail_document", "ai_analyzed_at"),
        ("incoming_mail_document", "ai_suggestion_json"),
        ("incoming_mail_document", "raw_eml_sha256"),
        ("incoming_mail_document", "raw_eml_storage_key"),
        ("incoming_mail_document", "sent_at"),
        ("company_inbox_address", "auto_analyze_level"),
        ("company_inbox_address", "auto_analyze_enabled"),
    ):
        if _has_column(table, column, default_offline=True):
            op.drop_column(table, column)
