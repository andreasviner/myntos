"""Add deferred tax column, securities & formue tables, and skattemelding attachments/async jobs.

Extends ``financial_year_event`` with ``deferred_tax`` (AS closing deferred-tax
change on 1070/2120/8320) and creates four company-scoped tables:

- ``owned_security``: company securities register (shares, fund units, bonds)
  with historical acquisition cost, dividends received, realized gains/losses,
  and AS fritaksmetoden eligibility (skatteloven § 2-38).
- ``formue_valuation``: annual tax-wealth (skattemessig formuesverdi) overrides
  for real estate, shares, and other assets whose formue value differs from
  accounting book value.
- ``skattemelding_attachment``: queued PDF attachments (``skattemelding-vedlegg``)
  uploaded to Altinn alongside the skattemelding envelope.
- ``skattemelding_validation_job``: persisted asynchronous Skatteetaten
  validation jobs for skattemelding payloads above 10 MB.

Explicit short constraint names keep every database identifier well inside
PostgreSQL's 63-byte limit.

**What it infers:** nothing. Existing closing events keep ``deferred_tax`` as
``NULL``, and NS 4102 deferred-tax accounts (1070, 2120, 8320) are created on
demand when first used during AS year-end closing.

**What it refuses to guess:** reconstructing deferred-tax temporary differences
from historical closed years, inferring owned security portfolios or
fritaksmetoden eligibility from balance totals on 1350/1810, or guessing tax
formuesverdi for real estate and shares from accounting book values.

Revision ID: c430d6e1a403
Revises: b420e5d9c302
Create Date: 2026-11-29 11:50:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "c430d6e1a403"
down_revision: str | Sequence[str] | None = "b420e5d9c302"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(38, 2)
QUANTITY = sa.Numeric(18, 6)
JSON_COL = sa.JSON().with_variant(JSONB, "postgresql")


def upgrade() -> None:
    with op.batch_alter_table("financial_year_event") as batch_op:
        batch_op.add_column(sa.Column("deferred_tax", MONEY, nullable=True))

    op.create_table(
        "owned_security",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("security_type", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("orgnr", sa.String(length=9), nullable=True),
        sa.Column("isin", sa.String(length=32), nullable=True),
        sa.Column("country_code", sa.String(length=2), nullable=False),
        sa.Column("quantity", QUANTITY, nullable=False),
        sa.Column("acquisition_cost", MONEY, nullable=False),
        sa.Column("account_code", sa.String(length=32), nullable=False),
        sa.Column("fritaksmetoden_eligible", sa.Boolean(), nullable=False),
        sa.Column("acquired_on", sa.Date(), nullable=True),
        sa.Column("disposed_on", sa.Date(), nullable=True),
        sa.Column("realized_gain_loss", MONEY, nullable=False),
        sa.Column("dividends_received", MONEY, nullable=False),
        sa.Column("note", sa.String(length=1000), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_owned_security_company", "owned_security", ["company_id"])

    op.create_table(
        "formue_valuation",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("tax_year", sa.Integer(), nullable=False),
        sa.Column("asset_kind", sa.String(length=32), nullable=False),
        sa.Column("security_id", sa.Integer(), nullable=True),
        sa.Column("fixed_asset_id", sa.Integer(), nullable=True),
        sa.Column("label", sa.String(length=255), nullable=False),
        sa.Column("kommune_nr", sa.String(length=4), nullable=True),
        sa.Column("gnr_bnr", sa.String(length=64), nullable=True),
        sa.Column("book_value", MONEY, nullable=False),
        sa.Column("formue_value", MONEY, nullable=False),
        sa.Column("note", sa.String(length=1000), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["security_id"], ["owned_security.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["fixed_asset_id"], ["fixed_asset.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
    )
    op.create_index(
        "ix_formue_valuation_company_year", "formue_valuation", ["company_id", "tax_year"]
    )

    op.create_table(
        "skattemelding_attachment",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("bilag_attachment_id", sa.Integer(), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_key"),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["bilag_attachment_id"],
            ["bilag_attachment.id"],
            name="fk_skatt_attach_bilag",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
    )
    op.create_index(
        "ix_skatt_attach_company_year", "skattemelding_attachment", ["company_id", "year"]
    )

    op.create_table(
        "skattemelding_validation_job",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("melding_id", sa.String(length=64), nullable=False),
        sa.Column("partsnummer", sa.BigInteger(), nullable=False),
        sa.Column("request_xml", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("answers", JSON_COL, nullable=False),
        sa.Column("has_auditor", sa.Boolean(), nullable=False),
        sa.Column("forhaandsfastsetting", sa.Boolean(), nullable=False),
        sa.Column("aarsresultat", MONEY, nullable=False),
        sa.Column("skattemessig_resultat", MONEY, nullable=False),
        sa.Column("findings", JSON_COL, nullable=False),
        sa.Column("filing_id", sa.Integer(), nullable=True),
        sa.Column("error", sa.String(length=1000), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "job_id", name="uq_skatt_val_job_company_job"),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["filing_id"],
            ["skattemelding_filing.id"],
            name="fk_skatt_val_job_filing",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
    )
    op.create_index(
        "ix_skatt_val_job_company_year",
        "skattemelding_validation_job",
        ["company_id", "year"],
    )


def downgrade() -> None:
    op.drop_index("ix_skatt_val_job_company_year", table_name="skattemelding_validation_job")
    op.drop_table("skattemelding_validation_job")

    op.drop_index("ix_skatt_attach_company_year", table_name="skattemelding_attachment")
    op.drop_table("skattemelding_attachment")

    op.drop_index("ix_formue_valuation_company_year", table_name="formue_valuation")
    op.drop_table("formue_valuation")

    op.drop_index("ix_owned_security_company", table_name="owned_security")
    op.drop_table("owned_security")

    with op.batch_alter_table("financial_year_event") as batch_op:
        batch_op.drop_column("deferred_tax")
