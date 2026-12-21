"""Add bank account kinds (1960 broker/foreign accounts) and securities ledger transactions.

Extends three areas of the schema:

1. ``company_bank_account``: widens ``account`` from ``VARCHAR(11)`` to
   ``VARCHAR(64)`` and adds ``account_kind`` (``VARCHAR(24)``, default
   ``"norsk_bank"``) so companies can register brokerage cash accounts (such as
   Nordnet, DNB Markets, Pareto, Saxo, IBKR), foreign bank accounts (IBAN +
   currency), and other deposit/client accounts alongside standard 11-digit
   Norwegian bank accounts, automatically backed by ``1960``-series GL accounts.
2. ``owned_security``: adds optional ``broker_account_number`` (default cash GL
   account such as ``"1960"``) and ``book_value_adjustment`` (cumulative
   accounting write-downs/write-ups kept distinct from tax acquisition cost).
3. ``security_transaction``: immutable event log linking every buy, sell,
   dividend, and fair-value adjustment to its posted ``VERD`` journal voucher
   (``transaction_pk``) and any linked reversal (``reversal_transaction_pk``).

**What it infers:** every pre-existing ``company_bank_account`` row was
validated as an 11-digit Norwegian kontonummer and receives
``account_kind = "norsk_bank"``. Every pre-existing ``owned_security`` row
receives ``book_value_adjustment = 0.00`` and ``broker_account_number = NULL``.

**What it refuses to guess:** historical ``owned_security`` rows do not get
synthetic ``security_transaction`` rows invented from flat summary columns,
and no existing GL accounts are renamed or reclassified.

Revision ID: c9a0b1c2d349
Revises: b8f9a0b1c248
Create Date: 2026-12-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c9a0b1c2d349"
down_revision = "b8f9a0b1c248"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("company_bank_account") as batch_op:
        batch_op.alter_column(
            "account",
            existing_type=sa.String(length=11),
            type_=sa.String(length=64),
            existing_nullable=False,
        )
        batch_op.add_column(
            sa.Column(
                "account_kind",
                sa.String(length=24),
                nullable=False,
                server_default="norsk_bank",
            )
        )

    with op.batch_alter_table("owned_security") as batch_op:
        batch_op.add_column(sa.Column("broker_account_number", sa.String(length=32), nullable=True))
        batch_op.add_column(
            sa.Column(
                "book_value_adjustment",
                sa.Numeric(precision=14, scale=2),
                nullable=False,
                server_default="0.00",
            )
        )

    op.create_table(
        "security_transaction",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=24), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("price_per_unit", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("gross_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("fee_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("withholding_tax", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("cost_basis_delta", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "book_value_adjustment_delta",
            sa.Numeric(precision=14, scale=2),
            nullable=False,
            server_default="0.00",
        ),
        sa.Column("realized_gain_loss", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("payment_account_number", sa.String(length=32), nullable=True),
        sa.Column("counter_account_number", sa.String(length=32), nullable=True),
        sa.Column("transaction_pk", sa.Integer(), nullable=True),
        sa.Column("reversal_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            ondelete="CASCADE",
            name="fk_security_tx_company",
        ),
        sa.ForeignKeyConstraint(
            ["security_id"],
            ["owned_security.id"],
            ondelete="CASCADE",
            name="fk_security_tx_security",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_pk"],
            ["gl_transaction.id"],
            ondelete="SET NULL",
            name="fk_security_tx_voucher",
        ),
        sa.ForeignKeyConstraint(
            ["reversal_transaction_pk"],
            ["gl_transaction.id"],
            ondelete="SET NULL",
            name="fk_security_tx_rev_voucher",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            ondelete="SET NULL",
            name="fk_security_tx_created_by",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_security_transaction"),
    )
    op.create_index(
        "ix_security_transaction_company_date",
        "security_transaction",
        ["company_id", "event_date"],
    )
    op.create_index(
        "ix_security_transaction_security",
        "security_transaction",
        ["security_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_security_transaction_security", table_name="security_transaction")
    op.drop_index("ix_security_transaction_company_date", table_name="security_transaction")
    op.drop_table("security_transaction")

    with op.batch_alter_table("owned_security") as batch_op:
        batch_op.drop_column("book_value_adjustment")
        batch_op.drop_column("broker_account_number")

    with op.batch_alter_table("company_bank_account") as batch_op:
        batch_op.drop_column("account_kind")
        batch_op.alter_column(
            "account",
            existing_type=sa.String(length=64),
            type_=sa.String(length=11),
            existing_nullable=False,
        )
