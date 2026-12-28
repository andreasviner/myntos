"""Add optional alphanumeric prefix to invoice number series.

Extends ``sales_document_series`` with ``prefix`` (``String(16)``, default
``''``, check constraint ``length(prefix) <= 9``) so a company can prepend an
optional custom alphanumeric prefix such as ``INV-`` or ``FAK-`` to its
``year_sequence`` (e.g. ``INV-2026-0001``) or ``sequential`` (e.g.
``FAK-1001``) invoice numbers before issuing its first document under
bokføringsforskriften § 5-1-3.

**What it infers:** every existing row in ``sales_document_series`` receives
``prefix = ''`` (empty string), preserving every existing company's exact
invoice numbering without altering past or future document numbers.

**What it refuses to guess:**
- Never infers a prefix from previously imported or issued
  ``sales_document.document_number`` values; companies keep ``prefix = ''``
  unless explicitly configured before their first issued document.
- On downgrade, refuses to drop the ``prefix`` column if any row in
  ``sales_document_series`` has a non-empty ``prefix``, because silently
  dropping an active custom prefix would alter future invoice numbers
  mid-series.

Revision ID: d8e9f0a1b268
Revises: c7d8e9f0a167
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d8e9f0a1b268"
down_revision: str | Sequence[str] | None = "c7d8e9f0a167"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PREFIX_CHECK = "prefix_length"


def upgrade() -> None:
    with op.batch_alter_table("sales_document_series") as batch:
        batch.add_column(
            sa.Column(
                "prefix",
                sa.String(length=16),
                nullable=False,
                server_default="",
            )
        )
        batch.create_check_constraint(
            _PREFIX_CHECK,
            "length(prefix) <= 9",
        )


def downgrade() -> None:
    if not op.get_context().as_sql:
        bind = op.get_bind()
        customized = bind.execute(
            sa.text("SELECT COUNT(*) FROM sales_document_series WHERE prefix != ''")
        ).scalar_one()
        if customized:
            raise RuntimeError(
                f"Cannot downgrade d8e9f0a1b268: {customized} sales_document_series row(s) "
                "use a custom invoice number prefix that cannot be dropped without "
                "silently changing future invoice numbers."
            )

    with op.batch_alter_table("sales_document_series") as batch:
        batch.drop_constraint(_PREFIX_CHECK, type_="check")
        batch.drop_column("prefix")
