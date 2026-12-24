"""Add party.email, make employment.occupation_code nullable, and protect stock history FK.

1. Adds nullable ``party.email`` so customers (and suppliers) can store an
   optional billing/contact e-mail address used as default for invoices, quotes,
   and automatic payment reminders.
2. Makes ``employment.occupation_code`` nullable (dropping the misleading
   application default ``1120105`` which maps to "Fylkesmann/statsforvalter" in
   SSB's 7-digit STYRK-98 Yrkeskatalogen) so missing occupation codes stay
   explicitly unset until chosen rather than fabricating a wrong code.
3. Changes ``lager_movement.product_id`` foreign key ``fk_lager_mov_product``
   from ``ON DELETE CASCADE`` to ``ON DELETE RESTRICT`` so deleting a product
   can never destroy posted stock movement history backing inventory valuation.

**What it infers:** nothing. Existing ``party.email`` rows start ``NULL``;
existing ``employment.occupation_code`` values are left untouched; existing
``lager_movement`` rows remain intact.

**What it refuses to guess:**
- Customer e-mail addresses from historical free-text or email logs (backfilling
  an old recipient without user confirmation could revive an outdated address).
- Whether an existing employment with ``occupation_code = '1120105'`` was
  entered intentionally or inherited the old default; existing rows are never
  rewritten automatically and must be reviewed by the company.
- Downgrading ``employment.occupation_code`` to ``NOT NULL`` while ``NULL`` rows
  exist is intentionally refused rather than inventing an occupation code.

Revision ID: a5b6c7d8e965
Revises: f4a5b6c7d864
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a5b6c7d8e965"
down_revision: str | Sequence[str] | None = "f4a5b6c7d864"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MOVEMENT_TABLE = "lager_movement"
_DEFAULT_PRODUCT_FK = "fk_lager_mov_product"


def _product_fk_names() -> list[str]:
    """Return existing FK name(s) linking ``lager_movement.product_id`` to ``product.id``."""
    if op.get_context().as_sql:
        return [_DEFAULT_PRODUCT_FK]
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(_MOVEMENT_TABLE):
        return []
    names: list[str] = []
    for fk in inspector.get_foreign_keys(_MOVEMENT_TABLE):
        constrained = fk.get("constrained_columns") or []
        referred = fk.get("referred_table")
        name = fk.get("name")
        if name and constrained == ["product_id"] and referred == "product":
            names.append(str(name))
    return names


def _replace_product_fk(ondelete: str) -> None:
    existing_names = _product_fk_names()
    with op.batch_alter_table(_MOVEMENT_TABLE) as batch_op:
        for fk_name in existing_names:
            batch_op.drop_constraint(fk_name, type_="foreignkey")
        batch_op.create_foreign_key(
            _DEFAULT_PRODUCT_FK,
            "product",
            ["product_id"],
            ["id"],
            ondelete=ondelete,
        )


def upgrade() -> None:
    with op.batch_alter_table("party") as batch_op:
        batch_op.add_column(sa.Column("email", sa.String(length=255), nullable=True))

    with op.batch_alter_table("employment") as batch_op:
        batch_op.alter_column(
            "occupation_code",
            existing_type=sa.String(length=7),
            nullable=True,
            server_default=None,
        )

    _replace_product_fk("RESTRICT")


def downgrade() -> None:
    _replace_product_fk("CASCADE")

    with op.batch_alter_table("employment") as batch_op:
        batch_op.alter_column(
            "occupation_code",
            existing_type=sa.String(length=7),
            nullable=False,
        )

    with op.batch_alter_table("party") as batch_op:
        batch_op.drop_column("email")
