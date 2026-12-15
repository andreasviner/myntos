"""Index ``bilag_attachment`` on ``(company_id, sha256)`` for duplicate checks.

Adds a non-unique composite index ``ix_bilag_attachment_company_sha256`` so
checking whether an uploaded PDF or image digest already exists in a company's
bilag archive stays indexed as the archive grows.

**What it infers:** nothing. Every existing ``bilag_attachment`` row already
stores its 64-character lowercase SHA-256 digest.

**What it refuses to guess:** whether duplicate uploads are intentional or
accidental. The index is intentionally non-unique because one PDF (for example
a lease, contract, or partial-payment invoice) can legitimately document more
than one voucher; duplicate detection warns the user without blocking posting.

Revision ID: c7e8f9a0b117
Revises: b6d7e8f9a016
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c7e8f9a0b117"
down_revision: str | Sequence[str] | None = "b6d7e8f9a016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "ix_bilag_attachment_company_sha256"


def _existing_indexes(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(idx["name"]) for idx in sa.inspect(bind).get_indexes(table_name) if idx.get("name")}


def upgrade() -> None:
    if INDEX_NAME not in _existing_indexes("bilag_attachment"):
        op.create_index(INDEX_NAME, "bilag_attachment", ["company_id", "sha256"], unique=False)


def downgrade() -> None:
    if INDEX_NAME in _existing_indexes("bilag_attachment") or op.get_context().as_sql:
        op.drop_index(INDEX_NAME, table_name="bilag_attachment")
