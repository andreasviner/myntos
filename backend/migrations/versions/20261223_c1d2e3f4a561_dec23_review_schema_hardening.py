"""Add per-year tax cards, party.is_business, quote fingerprint, and widen 12 money columns.

1. Creates ``employee_tax_card`` keyed by ``(employee_id, year)`` and backfills
   existing ``employee.skattekort_*`` snapshots where ``skattekort_year`` is set
   so fetching next year's tax card in December never overwrites the current
   year's card.
2. Adds nullable ``party.is_business`` so customers without an organisation
   number can explicitly record whether they are businesses or private consumers
   for the 1 January 2027 mandatory B2B e-invoice rule.
3. Adds nullable ``quote.accepted_fingerprint`` storing the SHA-256 content
   digest agreed by the customer at acceptance time.
4. Widens the remaining 12 narrower ``Numeric(14, 2)`` / ``Numeric(18, 2)``
   monetary columns to ``Numeric(38, 2)`` to match ORM ``MONEY`` definitions.

Revision ID: c1d2e3f4a561
Revises: b0c1d2e3f460
Create Date: 2026-12-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c1d2e3f4a561"
down_revision = "b0c1d2e3f460"
branch_labels = None
depends_on = None

_NEW_MONEY = sa.Numeric(precision=38, scale=2)
_MONEY_14 = sa.Numeric(precision=14, scale=2)
_MONEY_18 = sa.Numeric(precision=18, scale=2)

# (table_name, column_name, old_type, nullable)
_WIDEN_COLUMNS: tuple[tuple[str, str, sa.Numeric, bool], ...] = (
    ("farm_tax_card", "jordbruk_inngaaende_saldo", _MONEY_18, False),
    ("farm_tax_card", "jordbruk_overfoert_fra_drift", _MONEY_18, False),
    ("farm_tax_card", "toemmer_inngaaende_saldo", _MONEY_18, False),
    ("farm_tax_card", "toemmer_overfoert_fra_skogbruk", _MONEY_18, False),
    ("farm_tax_card", "jordbruksfradrag_grunnlag_overstyrt", _MONEY_18, True),
    ("skattemelding_grunnlag", "fremfoert_underskudd", _MONEY_14, True),
    ("skattemelding_grunnlag", "inngaaende_egenkapital_overstyring", _MONEY_14, True),
    ("bank_connected_account", "booked_balance", _MONEY_14, True),
    ("bank_connected_account", "available_balance", _MONEY_14, True),
    ("budget_line", "amount", _MONEY_18, False),
    ("bank_payment_instruction", "amount", _MONEY_14, False),
    ("bank_payment_instruction", "cost_amount", _MONEY_14, True),
)


def upgrade() -> None:
    op.create_table(
        "employee_tax_card",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "employee_id",
            sa.Integer(),
            sa.ForeignKey("employee.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column(
            "skattekort_type",
            sa.String(length=16),
            nullable=False,
            server_default="mangler",
        ),
        sa.Column("skattekort_tabell", sa.String(length=16), nullable=True),
        sa.Column("skattekort_prosent", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("skattekort_frikort_belop", _NEW_MONEY, nullable=True),
        sa.Column(
            "skattekort_frikort_brukt",
            _NEW_MONEY,
            nullable=False,
            server_default="0.00",
        ),
        sa.Column("skattekort_source", sa.String(length=16), nullable=True),
        sa.Column("skattekort_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("skattekort_identifikator", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("employee_id", "year", name="uq_employee_tax_card_employee_year"),
        sa.CheckConstraint(
            "skattekort_type IN ('mangler', 'tabellkort', 'prosentkort', 'frikort', 'kildeskatt')",
            name="skattekort_type",
        ),
        sa.CheckConstraint(
            "skattekort_prosent IS NULL OR (skattekort_prosent >= 0 AND skattekort_prosent <= 100)",
            name="skattekort_prosent",
        ),
        sa.CheckConstraint(
            "skattekort_frikort_brukt >= 0",
            name="frikort_brukt",
        ),
    )
    op.create_index(
        "ix_employee_tax_card_company_year",
        "employee_tax_card",
        ["company_id", "year"],
    )

    if not op.get_context().as_sql:
        bind = op.get_bind()
        bind.execute(
            sa.text(
                """
                INSERT INTO employee_tax_card (
                    company_id,
                    employee_id,
                    year,
                    skattekort_type,
                    skattekort_tabell,
                    skattekort_prosent,
                    skattekort_frikort_belop,
                    skattekort_frikort_brukt,
                    skattekort_source,
                    skattekort_fetched_at,
                    skattekort_identifikator,
                    created_at,
                    updated_at
                )
                SELECT
                    company_id,
                    id,
                    skattekort_year,
                    skattekort_type,
                    skattekort_tabell,
                    skattekort_prosent,
                    skattekort_frikort_belop,
                    skattekort_frikort_brukt,
                    skattekort_source,
                    skattekort_fetched_at,
                    skattekort_identifikator,
                    created_at,
                    updated_at
                FROM employee
                WHERE skattekort_year IS NOT NULL
                """
            )
        )

    with op.batch_alter_table("party") as batch_op:
        batch_op.add_column(sa.Column("is_business", sa.Boolean(), nullable=True))

    with op.batch_alter_table("quote") as batch_op:
        batch_op.add_column(sa.Column("accepted_fingerprint", sa.String(length=64), nullable=True))

    # Group column widenings by table so SQLite recreates each table at most once.
    by_table: dict[str, list[tuple[str, sa.Numeric, bool]]] = {}
    for table_name, col_name, old_type, nullable in _WIDEN_COLUMNS:
        by_table.setdefault(table_name, []).append((col_name, old_type, nullable))

    for table_name, cols in by_table.items():
        with op.batch_alter_table(table_name) as batch_op:
            for col_name, old_type, nullable in cols:
                batch_op.alter_column(
                    col_name,
                    existing_type=old_type,
                    type_=_NEW_MONEY,
                    existing_nullable=nullable,
                )


def downgrade() -> None:
    by_table: dict[str, list[tuple[str, sa.Numeric, bool]]] = {}
    for table_name, col_name, old_type, nullable in _WIDEN_COLUMNS:
        by_table.setdefault(table_name, []).append((col_name, old_type, nullable))

    for table_name, cols in reversed(list(by_table.items())):
        with op.batch_alter_table(table_name) as batch_op:
            for col_name, old_type, nullable in cols:
                batch_op.alter_column(
                    col_name,
                    existing_type=_NEW_MONEY,
                    type_=old_type,
                    existing_nullable=nullable,
                )

    with op.batch_alter_table("quote") as batch_op:
        batch_op.drop_column("accepted_fingerprint")

    with op.batch_alter_table("party") as batch_op:
        batch_op.drop_column("is_business")

    op.drop_index("ix_employee_tax_card_company_year", table_name="employee_tax_card")
    op.drop_table("employee_tax_card")
