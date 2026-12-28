"""Keep duty apart from freight on customs declarations, and store the VAT basis.

Import VAT is calculated from the customs value plus duty and other charges due
at import (merverdiavgiftsloven § 4-11 first paragraph). ``customs_declaration``
had one amount for «frakt og toll» and calculated VAT from the value alone.

Columns added to ``customs_declaration``:
- ``import_charges_nok``: ``Numeric(38, 2)``, nullable. The share of
  ``freight_duty_nok`` that is duty and other import charges. ``NULL`` means that
  nobody has said how much it is.
- ``vat_basis_nok``: ``Numeric(38, 2)``, nullable. What the VAT is calculated
  from. ``NULL`` while the share above is unknown.
- ``vat_basis_given``: the file or the person gave the complete basis.

**What it infers:**
- A declaration with no freight or duty amount has no charges, so its basis is
  the value.
- A declaration that is already booked was booked with the value as its basis.
  That is what its voucher says, so that is what is stored. No voucher and no VAT
  amount is changed.

**What it refuses to guess:** how much of an existing «frakt og toll» amount above
zero is duty. Those declarations keep ``NULL``, and the person is asked before they
can be booked.

Revision ID: a1b2c3d4e571
Revises: f0a1b2c3d470
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1b2c3d4e571"
down_revision: str | Sequence[str] | None = "f0a1b2c3d470"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "customs_declaration"
_CHARGES_CHECK = "charges_within_total"
_CHARGES_EXPR = (
    "import_charges_nok IS NULL OR "
    "(import_charges_nok >= 0 AND import_charges_nok <= freight_duty_nok)"
)
_BASIS_CHECK = "basis_non_neg"
_BASIS_EXPR = "vat_basis_nok IS NULL OR vat_basis_nok >= 0"


def upgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch_op:
        batch_op.add_column(sa.Column("import_charges_nok", sa.Numeric(38, 2), nullable=True))
        batch_op.add_column(sa.Column("vat_basis_nok", sa.Numeric(38, 2), nullable=True))
        batch_op.add_column(
            sa.Column("vat_basis_given", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.create_check_constraint(_CHARGES_CHECK, _CHARGES_EXPR)
        batch_op.create_check_constraint(_BASIS_CHECK, _BASIS_EXPR)

    op.execute(
        "UPDATE customs_declaration SET import_charges_nok = 0, vat_basis_nok = customs_value_nok "
        "WHERE freight_duty_nok = 0"
    )
    op.execute(
        "UPDATE customs_declaration SET vat_basis_nok = customs_value_nok "
        "WHERE freight_duty_nok <> 0 AND status <> 'registrert'"
    )


def downgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch_op:
        batch_op.drop_constraint(_BASIS_CHECK, type_="check")
        batch_op.drop_constraint(_CHARGES_CHECK, type_="check")
        batch_op.drop_column("vat_basis_given")
        batch_op.drop_column("vat_basis_nok")
        batch_op.drop_column("import_charges_nok")
