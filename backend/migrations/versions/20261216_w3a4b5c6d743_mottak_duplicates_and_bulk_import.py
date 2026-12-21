"""Add duplicate-detection columns and bulk-import override for Mottatt.

Infers nothing for existing rows: all new duplicate-pointer columns and the
temporary ``bulk_import_until`` override stay NULL until populated by future
inbound emails or explicit user actions. Refuses to backfill historical
duplicate links retroactively.

Revision ID: w3a4b5c6d743
Revises: v2f3a4b5c642
Create Date: 2026-12-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "w3a4b5c6d743"
down_revision = "v2f3a4b5c642"
branch_labels = None
depends_on = None

_INBOX_TABLE = "company_inbox_address"
_MAIL_TABLE = "incoming_mail_document"
_SHA_INDEX = "ix_incoming_mail_company_sha256"
_BODY_FP_INDEX = "ix_incoming_mail_company_body_fp"


def _existing_columns(bind: sa.engine.Connection, table: str) -> set[str]:
    return {col["name"] for col in sa.inspect(bind).get_columns(table)}


def _existing_indexes(bind: sa.engine.Connection, table: str) -> set[str]:
    return {idx["name"] for idx in sa.inspect(bind).get_indexes(table) if idx.get("name")}


def upgrade() -> None:
    as_sql = op.get_context().as_sql
    bind = None if as_sql else op.get_bind()

    inbox_cols = set() if bind is None else _existing_columns(bind, _INBOX_TABLE)
    if "bulk_import_until" not in inbox_cols:
        op.add_column(
            _INBOX_TABLE,
            sa.Column("bulk_import_until", sa.DateTime(timezone=True), nullable=True),
        )

    mail_cols = set() if bind is None else _existing_columns(bind, _MAIL_TABLE)
    mail_indexes = set() if bind is None else _existing_indexes(bind, _MAIL_TABLE)

    if bind is not None and bind.dialect.name == "sqlite":
        with op.batch_alter_table(_MAIL_TABLE) as batch_op:
            if "body_fingerprint" not in mail_cols:
                batch_op.add_column(sa.Column("body_fingerprint", sa.String(64), nullable=True))
            if "possible_duplicate_of_mail_id" not in mail_cols:
                batch_op.add_column(
                    sa.Column("possible_duplicate_of_mail_id", sa.Integer(), nullable=True)
                )
                batch_op.create_foreign_key(
                    op.f("fk_incoming_mail_dup_mail"),
                    _MAIL_TABLE,
                    ["possible_duplicate_of_mail_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if "possible_duplicate_of_voucher_id" not in mail_cols:
                batch_op.add_column(
                    sa.Column("possible_duplicate_of_voucher_id", sa.Integer(), nullable=True)
                )
                batch_op.create_foreign_key(
                    op.f("fk_incoming_mail_dup_voucher"),
                    "gl_transaction",
                    ["possible_duplicate_of_voucher_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if "possible_duplicate_reason" not in mail_cols:
                batch_op.add_column(
                    sa.Column("possible_duplicate_reason", sa.String(64), nullable=True)
                )
    else:
        if "body_fingerprint" not in mail_cols:
            op.add_column(_MAIL_TABLE, sa.Column("body_fingerprint", sa.String(64), nullable=True))
        if "possible_duplicate_of_mail_id" not in mail_cols:
            op.add_column(
                _MAIL_TABLE,
                sa.Column(
                    "possible_duplicate_of_mail_id",
                    sa.Integer(),
                    sa.ForeignKey(
                        "incoming_mail_document.id",
                        name="fk_incoming_mail_dup_mail",
                        ondelete="SET NULL",
                    ),
                    nullable=True,
                ),
            )
        if "possible_duplicate_of_voucher_id" not in mail_cols:
            op.add_column(
                _MAIL_TABLE,
                sa.Column(
                    "possible_duplicate_of_voucher_id",
                    sa.Integer(),
                    sa.ForeignKey(
                        "gl_transaction.id",
                        name="fk_incoming_mail_dup_voucher",
                        ondelete="SET NULL",
                    ),
                    nullable=True,
                ),
            )
        if "possible_duplicate_reason" not in mail_cols:
            op.add_column(
                _MAIL_TABLE,
                sa.Column("possible_duplicate_reason", sa.String(64), nullable=True),
            )

    if _SHA_INDEX not in mail_indexes:
        op.create_index(_SHA_INDEX, _MAIL_TABLE, ["company_id", "sha256"])
    if _BODY_FP_INDEX not in mail_indexes:
        op.create_index(_BODY_FP_INDEX, _MAIL_TABLE, ["company_id", "body_fingerprint"])


def downgrade() -> None:
    as_sql = op.get_context().as_sql
    bind = None if as_sql else op.get_bind()

    mail_cols = (
        {
            "body_fingerprint",
            "possible_duplicate_of_mail_id",
            "possible_duplicate_of_voucher_id",
            "possible_duplicate_reason",
        }
        if bind is None
        else _existing_columns(bind, _MAIL_TABLE)
    )
    mail_indexes = (
        {_SHA_INDEX, _BODY_FP_INDEX} if bind is None else _existing_indexes(bind, _MAIL_TABLE)
    )

    if _BODY_FP_INDEX in mail_indexes:
        op.drop_index(_BODY_FP_INDEX, table_name=_MAIL_TABLE)
    if _SHA_INDEX in mail_indexes:
        op.drop_index(_SHA_INDEX, table_name=_MAIL_TABLE)

    if bind is not None and bind.dialect.name == "sqlite":
        with op.batch_alter_table(_MAIL_TABLE) as batch_op:
            for col in (
                "possible_duplicate_reason",
                "possible_duplicate_of_voucher_id",
                "possible_duplicate_of_mail_id",
                "body_fingerprint",
            ):
                if col in mail_cols:
                    batch_op.drop_column(col)
    else:
        for col in (
            "possible_duplicate_reason",
            "possible_duplicate_of_voucher_id",
            "possible_duplicate_of_mail_id",
            "body_fingerprint",
        ):
            if col in mail_cols:
                op.drop_column(_MAIL_TABLE, col)

    inbox_cols = {"bulk_import_until"} if bind is None else _existing_columns(bind, _INBOX_TABLE)
    if "bulk_import_until" in inbox_cols:
        op.drop_column(_INBOX_TABLE, "bulk_import_until")
