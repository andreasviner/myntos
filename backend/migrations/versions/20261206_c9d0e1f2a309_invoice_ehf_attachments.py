"""Track EHF embedding state and optional description on invoice attachments.

Adds two columns to ``invoice_extra_attachment``:

- ``description`` (``VARCHAR(255)``, nullable): optional human-readable label
  written to UBL ``cac:AdditionalDocumentReference/cbc:DocumentDescription``.
- ``included_in_ehf`` (``BOOLEAN``, not null, server default ``false``): stamped
  ``true`` when an attachment is embedded into ``sales_document.ehf_xml`` at
  invoice issue time, locking it against later deletion so the stored attachment
  list stays faithful to the frozen electronic sales document.

**What it infers:** ``included_in_ehf = false`` and ``description = NULL`` for
every historical row, because Myntos did not embed extra invoice attachments in
EHF XML prior to this revision.

**What it refuses to guess:** descriptions for previously uploaded attachments.

Revision ID: c9d0e1f2a309
Revises: b8c9d0e1f208
Create Date: 2026-12-06 01:15:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9d0e1f2a309"
down_revision: str | Sequence[str] | None = "b8c9d0e1f208"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "invoice_extra_attachment",
        sa.Column("description", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "invoice_extra_attachment",
        sa.Column(
            "included_in_ehf",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("invoice_extra_attachment", "included_in_ehf")
    op.drop_column("invoice_extra_attachment", "description")
