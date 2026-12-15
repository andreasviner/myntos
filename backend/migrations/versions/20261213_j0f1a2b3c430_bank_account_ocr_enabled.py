"""Add ``company_bank_account.ocr_enabled`` flag for per-account Nets OCR/KID agreements.

Norwegian banks reject domestic KID/OCR payments to any recipient bank account
that does not hold an active Nets OCR agreement (returning ``INVALID_OCR`` /
``No valid OCR agreement was found``). Tracking OCR support per bank account
lets outgoing invoices (manual, recurring, and automated billing) default to
automatic KID only when the chosen seller bank account actually has an active
OCR agreement.

**What it infers:** every pre-existing ``company_bank_account`` row receives
``ocr_enabled = false`` so Myntos stops stamping automatic KID references onto
invoices whose seller bank account has not opted into an OCR agreement.

**What it refuses to guess:** which existing companies actually hold an active
Nets OCR/KID agreement with their bank. Companies that have one enable
``ocr_enabled`` explicitly per bank account under company settings
(``/organisasjon/#selskap``).

Revision ID: j0f1a2b3c430
Revises: i9e0f1a2b329
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "j0f1a2b3c430"
down_revision: str | Sequence[str] | None = "i9e0f1a2b329"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def upgrade() -> None:
    if "ocr_enabled" not in _existing_columns("company_bank_account"):
        with op.batch_alter_table("company_bank_account") as batch:
            batch.add_column(
                sa.Column(
                    "ocr_enabled",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.false(),
                )
            )


def downgrade() -> None:
    as_sql = op.get_context().as_sql
    if as_sql or "ocr_enabled" in _existing_columns("company_bank_account"):
        with op.batch_alter_table("company_bank_account") as batch:
            batch.drop_column("ocr_enabled")
