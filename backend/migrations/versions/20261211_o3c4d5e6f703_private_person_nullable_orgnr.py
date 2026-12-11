"""Allow private individuals without a Norwegian organisasjonsnummer.

Relaxes ``company.orgnr`` and ``sales_document.seller_orgnr`` to be nullable so
private individuals (``organisation_form = "PRIVAT"``, ``orgnr IS NULL``) can
use invoicing (with 0 % VAT, recurring templates, mass invoicing, KID, PDF,
shareable links, payment tracking, and reminders) and optional simple
bookkeeping without registering a business in Enhetsregisteret.

Schema changes:
1. ``company.orgnr`` becomes nullable, and check constraint
   ``orgnr_is_nine_digits`` becomes ``orgnr IS NULL OR length(orgnr) = 9``.
2. Partial indexes ``uq_company_open_orgnr`` and ``ix_company_verified_orgnr``
   explicitly add ``AND orgnr IS NOT NULL`` so multiple private-person profiles
   (or deleted books) in the same account never collide.
3. ``sales_document.seller_orgnr`` becomes nullable so issued invoices and
   credit notes snapshot ``NULL`` for private sellers without inventing a dummy
   number.

**What it infers:** nothing. Every existing ``company`` and ``sales_document``
row retains its exact 9-digit ``orgnr`` / ``seller_orgnr`` and
``organisation_form``.

**What it refuses to guess:** on downgrade, what 9-digit orgnr to assign to any
private-person company or sales document whose ``orgnr`` / ``seller_orgnr`` is
``NULL``. Downgrade raises explicitly if any such rows exist rather than
fabricating placeholder numbers.

On SQLite, altering nullability or check constraints rebuilds the table and
does not reliably carry partial-index WHERE predicates across (see
``f4a9d2c63b18``), so ``uq_company_open_orgnr``, ``ix_company_verified_orgnr``,
and ``ix_sales_document_credits`` are restored explicitly afterwards.

Revision ID: o3c4d5e6f703
Revises: n2b3c4d5e602
Create Date: 2026-12-11 09:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "o3c4d5e6f703"
down_revision: str | Sequence[str] | None = "n2b3c4d5e602"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OPEN_ORGNR_INDEX = "uq_company_open_orgnr"
_VERIFIED_ORGNR_INDEX = "ix_company_verified_orgnr"
_CREDITS_INDEX = "ix_sales_document_credits"

_OLD_OPEN = "closed_at IS NULL"
_NEW_OPEN = "closed_at IS NULL AND orgnr IS NOT NULL"
_OLD_VERIFIED = "verified_at IS NOT NULL AND closed_at IS NULL"
_NEW_VERIFIED = "verified_at IS NOT NULL AND closed_at IS NULL AND orgnr IS NOT NULL"


def _sqlite() -> bool:
    return op.get_context().dialect.name == "sqlite"


def _orgnr_check_names(bind: sa.Connection) -> list[str]:
    """Find any existing check constraint enforcing ``length(orgnr) = 9`` on ``company``."""
    inspector = sa.inspect(bind)
    names: list[str] = []
    for ck in inspector.get_check_constraints("company"):
        name = ck.get("name")
        sqltext = (ck.get("sqltext") or "").lower()
        if name and ("orgnr" in name.lower() or "length(orgnr)" in sqltext):
            names.append(name)
    return names


def _recreate_company_indexes(*, with_not_null: bool) -> None:
    open_where = _NEW_OPEN if with_not_null else _OLD_OPEN
    verified_where = _NEW_VERIFIED if with_not_null else _OLD_VERIFIED
    op.drop_index(_OPEN_ORGNR_INDEX, table_name="company", if_exists=True)
    op.drop_index(_VERIFIED_ORGNR_INDEX, table_name="company", if_exists=True)
    op.create_index(
        _OPEN_ORGNR_INDEX,
        "company",
        ["organization_id", "orgnr"],
        unique=True,
        postgresql_where=sa.text(open_where),
        sqlite_where=sa.text(open_where),
    )
    op.create_index(
        _VERIFIED_ORGNR_INDEX,
        "company",
        ["orgnr"],
        postgresql_where=sa.text(verified_where),
        sqlite_where=sa.text(verified_where),
    )


def upgrade() -> None:
    bind = op.get_bind()
    check_names = _orgnr_check_names(bind)

    if _sqlite():
        op.drop_index(_OPEN_ORGNR_INDEX, table_name="company", if_exists=True)
        op.drop_index(_VERIFIED_ORGNR_INDEX, table_name="company", if_exists=True)
        with op.batch_alter_table("company", recreate="always") as batch:
            for ck_name in check_names:
                batch.drop_constraint(op.f(ck_name), type_="check")
            batch.alter_column("orgnr", existing_type=sa.String(length=9), nullable=True)
            batch.create_check_constraint(
                "orgnr_is_nine_digits",
                "orgnr IS NULL OR length(orgnr) = 9",
            )
        _recreate_company_indexes(with_not_null=True)

        op.drop_index(_CREDITS_INDEX, table_name="sales_document", if_exists=True)
        with op.batch_alter_table("sales_document", recreate="always") as batch:
            batch.alter_column("seller_orgnr", existing_type=sa.String(length=9), nullable=True)
        op.create_index(_CREDITS_INDEX, "sales_document", ["credits_document_pk"])
    else:
        for ck_name in check_names:
            op.drop_constraint(op.f(ck_name), "company", type_="check")
        op.alter_column("company", "orgnr", existing_type=sa.String(length=9), nullable=True)
        op.create_check_constraint(
            "orgnr_is_nine_digits",
            "company",
            "orgnr IS NULL OR length(orgnr) = 9",
        )
        _recreate_company_indexes(with_not_null=True)
        op.alter_column(
            "sales_document",
            "seller_orgnr",
            existing_type=sa.String(length=9),
            nullable=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    null_companies = bind.execute(
        sa.text("SELECT COUNT(*) FROM company WHERE orgnr IS NULL")
    ).scalar_one()
    null_docs = bind.execute(
        sa.text("SELECT COUNT(*) FROM sales_document WHERE seller_orgnr IS NULL")
    ).scalar_one()
    if null_companies or null_docs:
        raise RuntimeError(
            "Cannot downgrade o3c4d5e6f703 while private-person rows with NULL orgnr exist "
            f"(company: {null_companies}, sales_document: {null_docs})."
        )

    check_names = _orgnr_check_names(bind)
    if _sqlite():
        op.drop_index(_OPEN_ORGNR_INDEX, table_name="company", if_exists=True)
        op.drop_index(_VERIFIED_ORGNR_INDEX, table_name="company", if_exists=True)
        with op.batch_alter_table("company", recreate="always") as batch:
            for ck_name in check_names:
                batch.drop_constraint(op.f(ck_name), type_="check")
            batch.alter_column("orgnr", existing_type=sa.String(length=9), nullable=False)
            batch.create_check_constraint("orgnr_is_nine_digits", "length(orgnr) = 9")
        _recreate_company_indexes(with_not_null=False)

        op.drop_index(_CREDITS_INDEX, table_name="sales_document", if_exists=True)
        with op.batch_alter_table("sales_document", recreate="always") as batch:
            batch.alter_column("seller_orgnr", existing_type=sa.String(length=9), nullable=False)
        op.create_index(_CREDITS_INDEX, "sales_document", ["credits_document_pk"])
    else:
        for ck_name in check_names:
            op.drop_constraint(op.f(ck_name), "company", type_="check")
        op.alter_column("company", "orgnr", existing_type=sa.String(length=9), nullable=False)
        op.create_check_constraint(
            "orgnr_is_nine_digits",
            "company",
            "length(orgnr) = 9",
        )
        _recreate_company_indexes(with_not_null=False)
        op.alter_column(
            "sales_document",
            "seller_orgnr",
            existing_type=sa.String(length=9),
            nullable=False,
        )
