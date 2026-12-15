"""Add per-account OCR KID format, fixed length, and modulus columns to ``company_bank_account``.

Norwegian bank OCR agreements (DNB, SpareBank 1, Nordea, Nets / Mastercard Payment
Services) configure fixed KID lengths (typically up to three fixed lengths between
4 and 25 digits) and a check-digit scheme (MOD10 or MOD11). Storing those settings
on each ``company_bank_account`` lets Myntos generate automatic KIDs that match the
company's bank agreement out of the box (fixed or variable length, date+invoice or
invoice-only format, MOD10 or MOD11) and warn before issue when a manually typed
KID disagrees with the account's OCR agreement.

**What it infers:** every pre-existing ``company_bank_account`` row receives
``ocr_kid_format = 'dato_faktura'``, ``ocr_kid_length = NULL`` (variable length),
and ``ocr_kid_modulus = 'mod10'``, which matches Myntos's previous default KID
generator byte-for-byte.

**What it refuses to guess:** whether an existing company's OCR agreement requires
a specific fixed KID length, invoice-only format, or MOD11 check digit. Owners
configure those explicitly per bank account under ``/organisasjon/#selskap``.

Revision ID: k1a2b3c4d531
Revises: j0f1a2b3c430
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "k1a2b3c4d531"
down_revision: str | Sequence[str] | None = "j0f1a2b3c430"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def upgrade() -> None:
    existing = _existing_columns("company_bank_account")
    missing_format = "ocr_kid_format" not in existing
    missing_length = "ocr_kid_length" not in existing
    missing_modulus = "ocr_kid_modulus" not in existing
    if missing_format or missing_length or missing_modulus:
        with op.batch_alter_table("company_bank_account") as batch:
            if missing_format:
                batch.add_column(
                    sa.Column(
                        "ocr_kid_format",
                        sa.String(length=24),
                        nullable=False,
                        server_default="dato_faktura",
                    )
                )
            if missing_length:
                batch.add_column(
                    sa.Column(
                        "ocr_kid_length",
                        sa.Integer(),
                        nullable=True,
                    )
                )
            if missing_modulus:
                batch.add_column(
                    sa.Column(
                        "ocr_kid_modulus",
                        sa.String(length=8),
                        nullable=False,
                        server_default="mod10",
                    )
                )


def downgrade() -> None:
    as_sql = op.get_context().as_sql
    existing = set() if as_sql else _existing_columns("company_bank_account")
    drop_format = as_sql or "ocr_kid_format" in existing
    drop_length = as_sql or "ocr_kid_length" in existing
    drop_modulus = as_sql or "ocr_kid_modulus" in existing
    if drop_format or drop_length or drop_modulus:
        with op.batch_alter_table("company_bank_account") as batch:
            if drop_modulus:
                batch.drop_column("ocr_kid_modulus")
            if drop_length:
                batch.drop_column("ocr_kid_length")
            if drop_format:
                batch.drop_column("ocr_kid_format")
