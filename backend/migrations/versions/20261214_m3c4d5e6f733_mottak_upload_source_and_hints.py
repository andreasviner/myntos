"""Add upload source and deterministic receipt hint columns to ``incoming_mail_document``.

Supports two bank-first booking capabilities in ``Mottatt`` and ``Bankavstemming``:
1. Direct receipt/PDF drop-off into ``Mottatt`` (``source_kind = 'opplasting'``)
   so uploaded items are clearly marked as trusted company-member uploads with
   zero fake SPF/DKIM warnings while sharing the append-only retention table.
2. Deterministic local metadata hints (NOK gross amount, document date, vendor
   name, invoice number, KID, and credit-note indicator) extracted on ingest
   without AI or network calls, enabling fast ranking of unhandled ``Mottatt``
   receipts against unmatched bank statement lines.

**What it infers:** every pre-existing ``incoming_mail_document`` row receives
``source_kind = 'epost'`` and ``hint_is_credit_note = false``, because prior
rows arrived exclusively through the ``@myntos.no`` inbound email webhook.

**What it refuses to guess:** ``hint_gross_amount``, ``hint_date``,
``hint_vendor``, ``hint_invoice_number``, and ``hint_kid`` remain ``NULL`` on
pre-existing rows rather than fabricating amounts or dates without re-reading
archived files during migration.

Revision ID: m3c4d5e6f733
Revises: l2b3c4d5e632
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "m3c4d5e6f733"
down_revision: str | Sequence[str] | None = "l2b3c4d5e632"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def upgrade() -> None:
    existing = _existing_columns("incoming_mail_document")
    columns_to_add: list[sa.Column[object]] = []
    if "source_kind" not in existing:
        columns_to_add.append(
            sa.Column(
                "source_kind",
                sa.String(length=16),
                nullable=False,
                server_default="epost",
            )
        )
    if "hint_gross_amount" not in existing:
        columns_to_add.append(
            sa.Column("hint_gross_amount", sa.Numeric(precision=14, scale=2), nullable=True)
        )
    if "hint_date" not in existing:
        columns_to_add.append(sa.Column("hint_date", sa.Date(), nullable=True))
    if "hint_vendor" not in existing:
        columns_to_add.append(sa.Column("hint_vendor", sa.String(length=255), nullable=True))
    if "hint_invoice_number" not in existing:
        columns_to_add.append(
            sa.Column("hint_invoice_number", sa.String(length=128), nullable=True)
        )
    if "hint_kid" not in existing:
        columns_to_add.append(sa.Column("hint_kid", sa.String(length=64), nullable=True))
    if "hint_is_credit_note" not in existing:
        columns_to_add.append(
            sa.Column(
                "hint_is_credit_note",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
    if columns_to_add:
        with op.batch_alter_table("incoming_mail_document") as batch:
            for col in columns_to_add:
                batch.add_column(col)


def downgrade() -> None:
    as_sql = op.get_context().as_sql
    existing = set() if as_sql else _existing_columns("incoming_mail_document")
    to_drop = [
        name
        for name in (
            "hint_is_credit_note",
            "hint_kid",
            "hint_invoice_number",
            "hint_vendor",
            "hint_date",
            "hint_gross_amount",
            "source_kind",
        )
        if as_sql or name in existing
    ]
    if to_drop:
        with op.batch_alter_table("incoming_mail_document") as batch:
            for name in to_drop:
                batch.drop_column(name)
