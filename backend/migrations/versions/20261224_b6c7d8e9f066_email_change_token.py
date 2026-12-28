"""Add ``change_email`` purpose check and ``new_email`` column on ``user_email_token``.

Supports two-step verified self-service email address changes:

1. Adds nullable ``user_email_token.new_email`` (``VARCHAR(320)``) storing the
   normalised target address for ``change_email`` tokens while remaining
   ``NULL`` for all other token purposes.
2. Adds check constraint ``ck_user_email_token_purpose_valid`` (replacing any
   pre-existing ``purpose`` check constraint if present) allowing
   ``'change_email'`` alongside ``'verify_email'``, ``'reset_password'``,
   ``'switch_to_password'``, ``'bankid_notice'``, and
   ``'release_unconfirmed_email'``.

**What it infers:** nothing. Pre-existing ``user_email_token`` rows receive
``new_email = NULL`` because none of the five earlier token purposes targets a
second email address.

**What it refuses to guess:**
- Any pending destination email address for pre-existing token rows.
- Downgrading deletes any ``purpose = 'change_email'`` rows before dropping
  ``new_email`` and the ``purpose_valid`` check constraint rather than
  rewriting them into another token purpose.

Revision ID: b6c7d8e9f066
Revises: a5b6c7d8e965
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b6c7d8e9f066"
down_revision: str | Sequence[str] | None = "a5b6c7d8e965"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "user_email_token"
_PURPOSE_CHECK_NAME = "purpose_valid"
_PURPOSE_CHECK_EXPR = (
    "purpose IN ("
    "'verify_email', 'reset_password', 'switch_to_password', "
    "'bankid_notice', 'release_unconfirmed_email', 'change_email'"
    ")"
)


def _existing_purpose_checks(bind: sa.Connection) -> list[str]:
    """Return existing check constraint names on ``user_email_token.purpose``."""
    inspector = sa.inspect(bind)
    if not inspector.has_table(_TABLE):
        return []
    names: list[str] = []
    for ck in inspector.get_check_constraints(_TABLE):
        name = ck.get("name")
        sqltext = (ck.get("sqltext") or "").lower()
        if name and "purpose" in sqltext:
            names.append(str(name))
    return names


def _sqlite() -> bool:
    return op.get_context().dialect.name == "sqlite"


def upgrade() -> None:
    as_sql = op.get_context().as_sql
    bind = None if as_sql else op.get_bind()
    prior_checks = [] if bind is None else _existing_purpose_checks(bind)

    if _sqlite():
        # Drop and recreate the composite index explicitly around SQLite's table
        # rebuild so index metadata stays deterministic across upgrade/downgrade.
        op.drop_index("ix_user_email_token_user_purpose", table_name=_TABLE, if_exists=True)
        with op.batch_alter_table(_TABLE, recreate="always") as batch_op:
            for ck_name in prior_checks:
                batch_op.drop_constraint(op.f(ck_name), type_="check")
            batch_op.add_column(sa.Column("new_email", sa.String(length=320), nullable=True))
            batch_op.create_check_constraint(_PURPOSE_CHECK_NAME, _PURPOSE_CHECK_EXPR)
        op.create_index(
            "ix_user_email_token_user_purpose",
            _TABLE,
            ["user_id", "purpose", "created_at"],
        )
        return

    with op.batch_alter_table(_TABLE) as batch_op:
        for ck_name in prior_checks:
            batch_op.drop_constraint(op.f(ck_name), type_="check")
        batch_op.add_column(sa.Column("new_email", sa.String(length=320), nullable=True))
        batch_op.create_check_constraint(_PURPOSE_CHECK_NAME, _PURPOSE_CHECK_EXPR)


def downgrade() -> None:
    # Remove email-change token rows before dropping new_email and the purpose check.
    op.execute(sa.text("DELETE FROM user_email_token WHERE purpose = 'change_email'"))

    if _sqlite():
        op.drop_index("ix_user_email_token_user_purpose", table_name=_TABLE, if_exists=True)
        with op.batch_alter_table(_TABLE, recreate="always") as batch_op:
            batch_op.drop_constraint(_PURPOSE_CHECK_NAME, type_="check")
            batch_op.drop_column("new_email")
        op.create_index(
            "ix_user_email_token_user_purpose",
            _TABLE,
            ["user_id", "purpose", "created_at"],
        )
        return

    with op.batch_alter_table(_TABLE) as batch_op:
        batch_op.drop_constraint(_PURPOSE_CHECK_NAME, type_="check")
        batch_op.drop_column("new_email")
