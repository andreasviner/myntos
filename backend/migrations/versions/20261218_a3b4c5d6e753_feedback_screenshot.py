"""Add optional screenshot attachment metadata columns on ``feedback``.

Supports voluntary screenshot uploads/pastes on feedback submissions while
preserving strict anonymity (zero user/company/IP columns or foreign keys).
All screenshots are stripped of EXIF/metadata in an isolated subprocess,
stored encrypted in the EEA document store, never sent over outbound email,
and deleted together with the feedback row on withdrawal or retention purge.

**What it infers:** every existing ``feedback`` row receives ``NULL`` for
``screenshot_storage_key``, ``screenshot_content_type``, and
``screenshot_byte_size`` because no prior submissions carried screenshots.

**What it refuses to guess:** never invents storage keys or content types on
upgrade, and on downgrade refuses to drop the columns if any feedback row
currently references a stored screenshot.

Revision ID: a3b4c5d6e753
Revises: f2d3e4f5a652
Create Date: 2026-12-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a3b4c5d6e753"
down_revision = "f2d3e4f5a652"
branch_labels = None
depends_on = None

_TABLE = "feedback"
_COLUMNS = (
    ("screenshot_storage_key", sa.String(255)),
    ("screenshot_content_type", sa.String(64)),
    ("screenshot_byte_size", sa.Integer()),
)


def _existing_columns(table: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    cols = _existing_columns(_TABLE)
    missing = [(name, col_type) for name, col_type in _COLUMNS if name not in cols]
    if not missing:
        return
    with op.batch_alter_table(_TABLE) as batch:
        for name, col_type in missing:
            batch.add_column(sa.Column(name, col_type, nullable=True))


def downgrade() -> None:
    cols = _existing_columns(_TABLE)
    if not op.get_context().as_sql and "screenshot_storage_key" in cols:
        bind = op.get_bind()
        attached = bind.execute(
            sa.text("SELECT COUNT(*) FROM feedback WHERE screenshot_storage_key IS NOT NULL")
        ).scalar_one()
        if attached:
            raise RuntimeError(
                f"Cannot downgrade a3b4c5d6e753: {attached} feedback row(s) still reference "
                "stored screenshots."
            )
    present = (
        [name for name, _ in _COLUMNS if name in cols]
        if not op.get_context().as_sql
        else [name for name, _ in _COLUMNS]
    )
    if not present:
        return
    with op.batch_alter_table(_TABLE) as batch:
        for name in reversed(present):
            batch.drop_column(name)
