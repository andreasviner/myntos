"""Support flexible loans, loan expansions, and configurable interest accounts.

Shareholder loans («gjeld til eier») and flexible credit facilities often have
sporadic top-ups and repayments with no fixed monthly schedule or regular
interest, and may use account ``8159 Annen rentekostnad`` or ``8130``
(group company loans) rather than hardcoded ``8150``.

This migration makes ``company_loan.term_months`` and
``company_loan.first_payment_date`` nullable when ``repayment_type = 'fleksibelt'``,
relaxes the principal check to allow ``principal_amount >= 0`` for flexible loans,
adds ``company_loan.interest_account_number`` (default ``'8150'``), and adds
``settlement_mode`` (default ``'bank'``) plus nullable
``interest_account_number`` on ``company_loan_event`` so capitalized
(``kapitalisert``) and accrued (``paalopt``) interest events are tracked
explicitly alongside bank-paid events.

**What it infers:** every pre-existing ``company_loan`` row uses
``interest_account_number = '8150'`` and every pre-existing
``company_loan_event`` row uses ``settlement_mode = 'bank'``, because prior
versions hardcoded ``8150`` and bank payment for all loan postings.

**What it refuses to guess:** ``company_loan_event.interest_account_number``
stays ``NULL`` on pre-existing event rows (drawdowns and zero-interest
repayments never touched an interest account, and historical rows can be
inspected on their linked ``gl_transaction``).

Revision ID: f0b1c2d3e420
Revises: e9a0b1c2d319
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f0b1c2d3e420"
down_revision: str | Sequence[str] | None = "e9a0b1c2d319"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_PRINCIPAL_CHECK = "principal_amount > 0"
_NEW_PRINCIPAL_CHECK = (
    "(repayment_type = 'fleksibelt' AND principal_amount >= 0) "
    "OR (repayment_type <> 'fleksibelt' AND principal_amount > 0)"
)
_OLD_TERM_CHECK = "term_months >= 1 AND term_months <= 600"
_NEW_TERM_CHECK = (
    "(repayment_type = 'fleksibelt' AND term_months IS NULL) "
    "OR (repayment_type <> 'fleksibelt' AND term_months >= 1 AND term_months <= 600)"
)
_NEW_FIRST_PAY_CHECK = "repayment_type = 'fleksibelt' OR first_payment_date IS NOT NULL"


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def _existing_check_constraints(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {
        str(c["name"]) for c in sa.inspect(bind).get_check_constraints(table_name) if c.get("name")
    }


def _pick_constraint(checks: set[str], prefixed: str, bare: str) -> str | None:
    if prefixed in checks or op.get_context().as_sql:
        return prefixed
    if bare in checks:
        return bare
    return None


def upgrade() -> None:
    loan_cols = _existing_columns("company_loan")
    loan_checks = _existing_check_constraints("company_loan")

    old_principal = _pick_constraint(
        loan_checks, "ck_company_loan_positive_principal", "positive_principal"
    )
    old_term = _pick_constraint(loan_checks, "ck_company_loan_valid_term", "valid_term")

    with op.batch_alter_table("company_loan") as batch:
        if "interest_account_number" not in loan_cols:
            batch.add_column(
                sa.Column(
                    "interest_account_number",
                    sa.String(length=32),
                    nullable=False,
                    server_default="8150",
                )
            )
        batch.alter_column("term_months", existing_type=sa.Integer(), nullable=True)
        batch.alter_column("first_payment_date", existing_type=sa.Date(), nullable=True)
        if old_principal is not None:
            batch.drop_constraint(op.f(old_principal), type_="check")
        if old_term is not None:
            batch.drop_constraint(op.f(old_term), type_="check")
        if "ck_company_loan_valid_principal" not in loan_checks:
            batch.create_check_constraint("valid_principal", _NEW_PRINCIPAL_CHECK)
        batch.create_check_constraint("valid_term", _NEW_TERM_CHECK)
        if "ck_company_loan_valid_first_pay" not in loan_checks:
            batch.create_check_constraint("valid_first_pay", _NEW_FIRST_PAY_CHECK)

    event_cols = _existing_columns("company_loan_event")
    with op.batch_alter_table("company_loan_event") as batch:
        if "settlement_mode" not in event_cols:
            batch.add_column(
                sa.Column(
                    "settlement_mode",
                    sa.String(length=24),
                    nullable=False,
                    server_default="bank",
                )
            )
        if "interest_account_number" not in event_cols:
            batch.add_column(
                sa.Column("interest_account_number", sa.String(length=32), nullable=True)
            )


def downgrade() -> None:
    with op.batch_alter_table("company_loan_event") as batch:
        batch.drop_column("interest_account_number")
        batch.drop_column("settlement_mode")

    op.execute(sa.text("DELETE FROM company_loan WHERE repayment_type = 'fleksibelt'"))
    with op.batch_alter_table("company_loan") as batch:
        batch.drop_constraint(op.f("ck_company_loan_valid_first_pay"), type_="check")
        batch.drop_constraint(op.f("ck_company_loan_valid_term"), type_="check")
        batch.drop_constraint(op.f("ck_company_loan_valid_principal"), type_="check")
        batch.alter_column("first_payment_date", existing_type=sa.Date(), nullable=False)
        batch.alter_column("term_months", existing_type=sa.Integer(), nullable=False)
        batch.create_check_constraint("positive_principal", _OLD_PRINCIPAL_CHECK)
        batch.create_check_constraint("valid_term", _OLD_TERM_CHECK)
        batch.drop_column("interest_account_number")
