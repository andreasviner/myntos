"""Add ``account_mapping`` to ``aarsregnskap_draft`` and create ``skattemelding_grunnlag``.

Supports:
1. Per-company custom Brønnøysund RR-0002-U account-to-line mapping on
   ``aarsregnskap_draft.account_mapping`` (inherited automatically into
   subsequent years when the new year's draft has no custom mapping yet).
2. Prior-year skattemelding carry-forward values on ``skattemelding_grunnlag``:
   ``fremfoert_underskudd``, ``midlertidige_forskjeller``,
   ``inngaaende_egenkapital_overstyring``, and ``source_info``.

**What it infers:** empty JSON object ``{}`` for ``account_mapping`` on existing
``aarsregnskap_draft`` rows (preserving standard NS 4102 Brønnøysund mapping).
**What it refuses to guess:** historical tax loss carryforwards, temporary
differences, or prior-year opening equity overrides.

Revision ID: n2b3c4d5e602
Revises: m1a2b3c4d501
Create Date: 2026-12-10 10:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "n2b3c4d5e602"
down_revision: str | Sequence[str] | None = "m1a2b3c4d501"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON_DOC = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
_MONEY = sa.Numeric(14, 2)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    draft_cols = {col["name"] for col in inspector.get_columns("aarsregnskap_draft")}
    if "account_mapping" not in draft_cols:
        op.add_column(
            "aarsregnskap_draft",
            sa.Column("account_mapping", _JSON_DOC, nullable=False, server_default=sa.text("'{}'")),
        )

    existing_tables = set(inspector.get_table_names())
    if "skattemelding_grunnlag" not in existing_tables:
        op.create_table(
            "skattemelding_grunnlag",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "company_id",
                sa.Integer(),
                sa.ForeignKey("company.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("year", sa.Integer(), nullable=False),
            sa.Column("fremfoert_underskudd", _MONEY, nullable=True),
            sa.Column(
                "midlertidige_forskjeller",
                _JSON_DOC,
                nullable=False,
                server_default=sa.text("'[]'"),
            ),
            sa.Column("inngaaende_egenkapital_overstyring", _MONEY, nullable=True),
            sa.Column(
                "source_info",
                _JSON_DOC,
                nullable=False,
                server_default=sa.text("'{}'"),
            ),
            sa.Column(
                "updated_by_user_id",
                sa.Integer(),
                sa.ForeignKey("app_user.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.UniqueConstraint(
                "company_id",
                "year",
                name="uq_skattemelding_grunnlag_company_year",
            ),
        )
        op.create_index(
            "ix_skattemelding_grunnlag_company_year",
            "skattemelding_grunnlag",
            ["company_id", "year"],
        )


def downgrade() -> None:
    op.drop_index("ix_skattemelding_grunnlag_company_year", table_name="skattemelding_grunnlag")
    op.drop_table("skattemelding_grunnlag")
    op.drop_column("aarsregnskap_draft", "account_mapping")
