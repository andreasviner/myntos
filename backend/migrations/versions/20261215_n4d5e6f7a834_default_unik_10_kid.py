"""Switch default OCR KID format for new and inactive accounts to fixed 10-digit ``unik``.

Norwegian banks (DNB, SpareBank 1, Nordea, Nets / Mastercard Payment Services)
require fixed KID lengths in OCR contracts, and fixed 10 digits with Modulus 10
is the single most common Norwegian standard. Using ``unik`` (unique non-pattern
opaque digits, never starting with ``0``) also avoids revealing invoice numbers,
dates, or invoice volume on customer bills while giving 900 million combinations.

**What it infers:** every pre-existing ``company_bank_account`` row whose OCR
agreement is **not enabled** (``ocr_enabled = false``) and that still carries
the untouched legacy default (``ocr_kid_format = 'dato_faktura'``,
``ocr_kid_length IS NULL``, ``ocr_kid_modulus = 'mod10'``) is updated to
``ocr_kid_format = 'unik'`` and ``ocr_kid_length = 10``. Newly inserted rows
default to ``'unik'`` and ``10`` at the database level as well.

**What it refuses to guess:** every bank account with ``ocr_enabled = true``
(an active OCR contract with the bank) and every account where an owner already
customized the format, length, or modulus is left untouched, so no existing
bank OCR agreement can break with ``INVALID_OCR``.

Revision ID: n4d5e6f7a834
Revises: m3c4d5e6f733
Create Date: 2026-12-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "n4d5e6f7a834"
down_revision: str | Sequence[str] | None = "m3c4d5e6f733"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("company_bank_account") as batch:
        batch.alter_column(
            "ocr_kid_format",
            existing_type=sa.String(length=24),
            existing_nullable=False,
            server_default="unik",
        )
        batch.alter_column(
            "ocr_kid_length",
            existing_type=sa.Integer(),
            existing_nullable=True,
            server_default="10",
        )

    bank_accounts = sa.table(
        "company_bank_account",
        sa.column("ocr_enabled", sa.Boolean()),
        sa.column("ocr_kid_format", sa.String(length=24)),
        sa.column("ocr_kid_length", sa.Integer()),
        sa.column("ocr_kid_modulus", sa.String(length=8)),
    )
    op.execute(
        bank_accounts.update()
        .where(
            bank_accounts.c.ocr_enabled.is_(False),
            bank_accounts.c.ocr_kid_format == "dato_faktura",
            bank_accounts.c.ocr_kid_length.is_(None),
            bank_accounts.c.ocr_kid_modulus == "mod10",
        )
        .values(ocr_kid_format="unik", ocr_kid_length=10)
    )


def downgrade() -> None:
    with op.batch_alter_table("company_bank_account") as batch:
        batch.alter_column(
            "ocr_kid_format",
            existing_type=sa.String(length=24),
            existing_nullable=False,
            server_default="dato_faktura",
        )
        batch.alter_column(
            "ocr_kid_length",
            existing_type=sa.Integer(),
            existing_nullable=True,
            server_default=None,
        )
