"""Widen invoice and recurring-invoice note columns from VARCHAR(1000) to TEXT.

Monthly billing often attaches a multi-line daily work log or specification in
the free-text note field (easily 20-30+ lines and well above 1 000 characters),
which the PDF renderer flows cleanly onto page 2+ when it no longer fits on
page 1.

**What it infers:** every existing value in ``sales_document.note`` and
``recurring_invoice.note`` is preserved verbatim; widening ``VARCHAR(1000)`` to
``TEXT`` is lossless on both PostgreSQL and SQLite.

**What it refuses to guess:** on downgrade, how to shorten any stored invoice or
recurring-invoice note that exceeds 1 000 characters. Downgrade raises if any
row in ``sales_document`` or ``recurring_invoice`` has ``LENGTH(note) > 1000``.

Revision ID: q5e6f7a8b905
Revises: p4d5e6f7a804
Create Date: 2026-12-11 11:15:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "q5e6f7a8b905"
down_revision: str | Sequence[str] | None = "p4d5e6f7a804"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("sales_document") as batch:
        batch.alter_column(
            "note",
            existing_type=sa.String(length=1000),
            type_=sa.Text(),
            existing_nullable=True,
        )
    with op.batch_alter_table("recurring_invoice") as batch:
        batch.alter_column(
            "note",
            existing_type=sa.String(length=1000),
            type_=sa.Text(),
            existing_nullable=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    checks = (
        (
            "sales_document",
            sa.text(
                "SELECT COUNT(*) FROM sales_document WHERE note IS NOT NULL AND LENGTH(note) > 1000"
            ),
        ),
        (
            "recurring_invoice",
            sa.text(
                "SELECT COUNT(*) FROM recurring_invoice "
                "WHERE note IS NOT NULL AND LENGTH(note) > 1000"
            ),
        ),
    )
    for table, stmt in checks:
        oversized = bind.execute(stmt).scalar()
        if oversized:
            raise RuntimeError(
                f"Cannot narrow {table}.note back to VARCHAR(1000): "
                f"{oversized} row(s) exceed 1000 characters."
            )

    with op.batch_alter_table("recurring_invoice") as batch:
        batch.alter_column(
            "note",
            existing_type=sa.Text(),
            type_=sa.String(length=1000),
            existing_nullable=True,
        )
    with op.batch_alter_table("sales_document") as batch:
        batch.alter_column(
            "note",
            existing_type=sa.Text(),
            type_=sa.String(length=1000),
            existing_nullable=True,
        )
