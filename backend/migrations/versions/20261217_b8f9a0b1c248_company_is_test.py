"""Add ``is_test`` column to ``company`` for Fiken-style test companies (*testforetak*).

Marks practice/sandbox companies explicitly on the ``company`` table so every
external transmission (Altinn, Skatteetaten, Peppol/EHF, customer emails, live
PSD2 Open Banking, inbound ``@myntos.no`` mail, webhooks, and billing) fails
closed on test books, issued test invoices receive non-statutory ``TEST-``
references and watermarked PDFs, and deletion removes test companies immediately
without a five-year bokføringsloven § 13 lock.

Infers ``is_test = TRUE`` **only** for companies already tagged in
``sandbox_company`` (created through ``/utvikler/``). Refuses to guess about
any other historical company row: every non-sandbox row keeps ``is_test = FALSE``.

Revision ID: b8f9a0b1c248
Revises: a7e8f9a0b147
Create Date: 2026-12-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b8f9a0b1c248"
down_revision = "a7e8f9a0b147"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "company",
        sa.Column("is_test", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # Existing developer sandboxes created under /utvikler/ are explicitly
    # synthetic practice books; unifying them under company.is_test guarantees
    # they inherit every external-send block automatically.
    op.execute(
        sa.text(
            "UPDATE company SET is_test = TRUE WHERE id IN (SELECT company_id FROM sandbox_company)"
        )
    )


def downgrade() -> None:
    op.drop_column("company", "is_test")
