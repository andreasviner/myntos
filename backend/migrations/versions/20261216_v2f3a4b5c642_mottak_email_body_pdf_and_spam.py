"""Add email-body PDF flag, spam status, and 30-day spam expiry to ``incoming_mail_document``.

Supports rendering attachment-less HTML/plain-text payment receipts into A4 PDFs
on ingest and quarantining unconfirmed HTML/text-only emails in a 30-day
``Søppelpost`` (``status = 'spam'``) inbox that auto-purges in daily maintenance
unless the user rescues the email to ``Mottatt``:

- Widens the ``incoming_mail_document.status`` check constraint to allow
  ``'spam'`` alongside ``'ny'``, ``'bokfort'``, and ``'avvist'``.
- Adds ``rendered_from_body`` (``BOOLEAN NOT NULL DEFAULT false``) to distinguish
  rendered email-body PDFs from original file attachments.
- Adds ``spam_expires_at`` (``TIMESTAMPTZ NULL``) and index
  ``ix_incoming_mail_spam_expires`` on ``(status, spam_expires_at)`` so daily
  maintenance purges expired spam rows and their stored PDFs efficiently.

**What it infers:** every pre-existing ``incoming_mail_document`` row receives
``rendered_from_body = false`` and ``spam_expires_at = NULL``, because all prior
rows were validated file attachments or direct uploads stored permanently in
Mottatt.

**What it refuses to guess:** never marks any pre-existing row as ``spam`` or
schedules any previously accepted document for automatic deletion.

Revision ID: v2f3a4b5c642
Revises: u1e2f3a4b541
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "v2f3a4b5c642"
down_revision: str | Sequence[str] | None = "u1e2f3a4b541"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "incoming_mail_document"
_SPAM_INDEX = "ix_incoming_mail_spam_expires"
_OLD_STATUS_EXPR = "status IN ('ny', 'bokfort', 'avvist')"
_NEW_STATUS_EXPR = "status IN ('ny', 'bokfort', 'avvist', 'spam')"
_STATUS_CHECK_NAME = "mottak_mail_status"
_OLD_STATUS_ENUM = sa.Enum(
    "ny", "bokfort", "avvist", name=_STATUS_CHECK_NAME, native_enum=False, length=16
)
_NEW_STATUS_ENUM = sa.Enum(
    "ny", "bokfort", "avvist", "spam", name=_STATUS_CHECK_NAME, native_enum=False, length=16
)


def _sqlite() -> bool:
    return op.get_context().dialect.name == "sqlite"


def _existing_columns(bind: sa.Connection) -> set[str]:
    inspector = sa.inspect(bind)
    if not inspector.has_table(_TABLE):
        return set()
    return {str(col["name"]) for col in inspector.get_columns(_TABLE)}


def _existing_indexes(bind: sa.Connection) -> set[str]:
    inspector = sa.inspect(bind)
    if not inspector.has_table(_TABLE):
        return set()
    return {str(idx["name"]) for idx in inspector.get_indexes(_TABLE) if idx.get("name")}


def _status_check_names(bind: sa.Connection) -> list[str]:
    """Find any existing check constraint restricting ``incoming_mail_document.status``."""
    inspector = sa.inspect(bind)
    if not inspector.has_table(_TABLE):
        return []
    names: list[str] = []
    for ck in inspector.get_check_constraints(_TABLE):
        name = ck.get("name")
        sqltext = (ck.get("sqltext") or "").lower()
        if name and (
            "mottak_mail_status" in name.lower() or ("status" in sqltext and "bokfort" in sqltext)
        ):
            names.append(str(name))
    return names


def upgrade() -> None:
    as_sql = op.get_context().as_sql
    bind = None if as_sql else op.get_bind()
    existing_cols = set() if bind is None else _existing_columns(bind)
    existing_idxs = set() if bind is None else _existing_indexes(bind)
    check_names = [_STATUS_CHECK_NAME] if bind is None else _status_check_names(bind)

    if _sqlite():
        # SQLite rebuilds the table on batch_alter_table; drop/recreate check
        # constraint and add the new columns in one batch pass.
        op.drop_index("ix_incoming_mail_company_status", table_name=_TABLE, if_exists=True)
        op.drop_index("ix_incoming_mail_company_received", table_name=_TABLE, if_exists=True)
        op.drop_index(_SPAM_INDEX, table_name=_TABLE, if_exists=True)
        with op.batch_alter_table(_TABLE, recreate="always") as batch:
            for ck_name in check_names:
                batch.drop_constraint(op.f(ck_name), type_="check")
            batch.alter_column(
                "status",
                existing_type=_OLD_STATUS_ENUM,
                type_=_NEW_STATUS_ENUM,
                existing_nullable=False,
                existing_server_default="ny",
            )
            if "rendered_from_body" not in existing_cols:
                batch.add_column(
                    sa.Column(
                        "rendered_from_body",
                        sa.Boolean(),
                        nullable=False,
                        server_default=sa.false(),
                    )
                )
            if "spam_expires_at" not in existing_cols:
                batch.add_column(
                    sa.Column("spam_expires_at", sa.DateTime(timezone=True), nullable=True)
                )
        op.create_index("ix_incoming_mail_company_status", _TABLE, ["company_id", "status"])
        op.create_index("ix_incoming_mail_company_received", _TABLE, ["company_id", "received_at"])
        op.create_index(_SPAM_INDEX, _TABLE, ["status", "spam_expires_at"])
        return

    for ck_name in check_names:
        op.drop_constraint(op.f(ck_name), _TABLE, type_="check")
    op.create_check_constraint(op.f(_STATUS_CHECK_NAME), _TABLE, _NEW_STATUS_EXPR)

    if "rendered_from_body" not in existing_cols:
        op.add_column(
            _TABLE,
            sa.Column(
                "rendered_from_body",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )
    if "spam_expires_at" not in existing_cols:
        op.add_column(
            _TABLE,
            sa.Column("spam_expires_at", sa.DateTime(timezone=True), nullable=True),
        )
    if _SPAM_INDEX not in existing_idxs:
        op.create_index(_SPAM_INDEX, _TABLE, ["status", "spam_expires_at"])


def downgrade() -> None:
    as_sql = op.get_context().as_sql
    bind = None if as_sql else op.get_bind()
    existing_cols = (
        {"rendered_from_body", "spam_expires_at"} if bind is None else _existing_columns(bind)
    )
    check_names = [_STATUS_CHECK_NAME] if bind is None else _status_check_names(bind)

    # Demote any spam rows to avvist before tightening the status check constraint.
    op.execute(sa.text("UPDATE incoming_mail_document SET status = 'avvist' WHERE status = 'spam'"))

    if _sqlite():
        op.drop_index("ix_incoming_mail_company_status", table_name=_TABLE, if_exists=True)
        op.drop_index("ix_incoming_mail_company_received", table_name=_TABLE, if_exists=True)
        op.drop_index(_SPAM_INDEX, table_name=_TABLE, if_exists=True)
        with op.batch_alter_table(_TABLE, recreate="always") as batch:
            for ck_name in check_names:
                batch.drop_constraint(op.f(ck_name), type_="check")
            batch.alter_column(
                "status",
                existing_type=_NEW_STATUS_ENUM,
                type_=_OLD_STATUS_ENUM,
                existing_nullable=False,
                existing_server_default="ny",
            )
            if "spam_expires_at" in existing_cols:
                batch.drop_column("spam_expires_at")
            if "rendered_from_body" in existing_cols:
                batch.drop_column("rendered_from_body")
        op.create_index("ix_incoming_mail_company_status", _TABLE, ["company_id", "status"])
        op.create_index("ix_incoming_mail_company_received", _TABLE, ["company_id", "received_at"])
        return

    op.drop_index(_SPAM_INDEX, table_name=_TABLE, if_exists=True)
    if "spam_expires_at" in existing_cols:
        op.drop_column(_TABLE, "spam_expires_at")
    if "rendered_from_body" in existing_cols:
        op.drop_column(_TABLE, "rendered_from_body")
    for ck_name in check_names:
        op.drop_constraint(op.f(ck_name), _TABLE, type_="check")
    op.create_check_constraint(op.f(_STATUS_CHECK_NAME), _TABLE, _OLD_STATUS_EXPR)
