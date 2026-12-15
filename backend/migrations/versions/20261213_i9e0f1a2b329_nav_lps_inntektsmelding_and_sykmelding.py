"""NAV LPS Inntektsmelding & Sykmelding integration tables and draft columns.

Extends ``inntektsmelding_draft`` for live NAV Maskinporten LPS submissions
across Sykepenger, Foreldrepenger, and Sykdom i familien (K9) APIs:
- widens ``ytelse`` from ``VARCHAR(24)`` to ``VARCHAR(32)`` and adds
  ``pleiepenger_livets_sluttfase`` and ``opplaeringspenger``;
- extends ``status`` with ``sendt_nav``, ``godkjent_nav``, and ``avvist_nav``;
- adds NAV reference/submission metadata, contact fields, ``aarsak_innsending``,
  encrypted JSON columns for change reasons, naturalytelser, and refund changes,
  and ``nav_ainntekt_avg``;
- creates company-scoped ``nav_forespoersel`` and ``nav_sykmelding`` tables
  using keyed ``fnr_hmac`` + ``fnr_masked`` (zero plaintext national IDs) and
  encrypted sensitive text columns.

**What it infers:** every pre-existing ``inntektsmelding_draft`` row receives
``aarsak_innsending = 'Ny'`` (initial submission) and ``NULL`` in all new
live-NAV tracking columns, preserving its existing ``utkast`` / ``klar`` /
``sendt_manuelt`` status unchanged.

**What it refuses to guess:** which historical drafts or absence records match
external NAV forespørsel UUIDs, NAV sykmelding UUIDs, contact phone numbers,
or NAV A-inntekt averages. Those are populated only when a user explicitly
syncs from NAV or submits an inntektsmelding.

Revision ID: i9e0f1a2b329
Revises: h8d9e0f1a228
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "i9e0f1a2b329"
down_revision: str | Sequence[str] | None = "h8d9e0f1a228"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_YTELSE_CHECK = (
    "ytelse IN ('sykepenger', 'foreldrepenger', 'svangerskapspenger', "
    "'pleiepenger', 'omsorgspenger')"
)
_NEW_YTELSE_CHECK = (
    "ytelse IN ('sykepenger', 'foreldrepenger', 'svangerskapspenger', "
    "'pleiepenger', 'pleiepenger_livets_sluttfase', 'opplaeringspenger', 'omsorgspenger')"
)
_OLD_STATUS_CHECK = "status IN ('utkast', 'klar', 'sendt_manuelt')"
_NEW_STATUS_CHECK = (
    "status IN ('utkast', 'klar', 'sendt_manuelt', 'sendt_nav', 'godkjent_nav', 'avvist_nav')"
)
_AARSAK_CHECK = "aarsak_innsending IN ('Ny', 'Endring')"
_NAV_API_CHECK = (
    "nav_ytelse_api IS NULL OR nav_ytelse_api IN ('sykepenger', 'foreldrepenger', 'sif')"
)
_AINNTEKT_CHECK = "nav_ainntekt_avg IS NULL OR nav_ainntekt_avg >= 0"
_SUBMITTED_BY_FK = "fk_im_draft_submitted_by"


def _existing_tables() -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return set(sa.inspect(bind).get_table_names())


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


def _existing_foreign_keys(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {
        str(fk["name"]) for fk in sa.inspect(bind).get_foreign_keys(table_name) if fk.get("name")
    }


def _existing_indexes(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(ix["name"]) for ix in sa.inspect(bind).get_indexes(table_name) if ix.get("name")}


def upgrade() -> None:
    tables = _existing_tables()
    cols = _existing_columns("inntektsmelding_draft")
    checks = _existing_check_constraints("inntektsmelding_draft")
    fks = _existing_foreign_keys("inntektsmelding_draft")
    indexes = _existing_indexes("inntektsmelding_draft")
    as_sql = op.get_context().as_sql

    old_ytelse_name = (
        "ck_inntektsmelding_draft_ytelse"
        if "ck_inntektsmelding_draft_ytelse" in checks or as_sql
        else ("ytelse" if "ytelse" in checks else None)
    )
    old_status_name = (
        "ck_inntektsmelding_draft_status"
        if "ck_inntektsmelding_draft_status" in checks or as_sql
        else ("status" if "status" in checks else None)
    )

    with op.batch_alter_table("inntektsmelding_draft") as batch:
        batch.alter_column(
            "ytelse",
            existing_type=sa.String(length=24),
            type_=sa.String(length=32),
            existing_nullable=False,
        )
        if "nav_forespoersel_id" not in cols:
            batch.add_column(sa.Column("nav_forespoersel_id", sa.String(length=64), nullable=True))
        if "nav_innsending_id" not in cols:
            batch.add_column(sa.Column("nav_innsending_id", sa.String(length=64), nullable=True))
        if "nav_ytelse_api" not in cols:
            batch.add_column(sa.Column("nav_ytelse_api", sa.String(length=20), nullable=True))
        if "nav_status" not in cols:
            batch.add_column(sa.Column("nav_status", sa.String(length=32), nullable=True))
        if "nav_error_code" not in cols:
            batch.add_column(sa.Column("nav_error_code", sa.String(length=64), nullable=True))
        if "nav_error_message" not in cols:
            batch.add_column(sa.Column("nav_error_message", sa.Text(), nullable=True))
        if "contact_name" not in cols:
            batch.add_column(sa.Column("contact_name", sa.String(length=120), nullable=True))
        if "contact_phone" not in cols:
            batch.add_column(sa.Column("contact_phone", sa.String(length=32), nullable=True))
        if "aarsak_innsending" not in cols:
            batch.add_column(
                sa.Column(
                    "aarsak_innsending",
                    sa.String(length=16),
                    nullable=False,
                    server_default="Ny",
                )
            )
        if "endring_aarsaker_json" not in cols:
            batch.add_column(sa.Column("endring_aarsaker_json", sa.Text(), nullable=True))
        if "naturalytelser_json" not in cols:
            batch.add_column(sa.Column("naturalytelser_json", sa.Text(), nullable=True))
        if "refusjon_endringer_json" not in cols:
            batch.add_column(sa.Column("refusjon_endringer_json", sa.Text(), nullable=True))
        if "submitted_to_nav_at" not in cols:
            batch.add_column(
                sa.Column("submitted_to_nav_at", sa.DateTime(timezone=True), nullable=True)
            )
        if "submitted_by_user_id" not in cols:
            batch.add_column(sa.Column("submitted_by_user_id", sa.Integer(), nullable=True))
        if "nav_status_checked_at" not in cols:
            batch.add_column(
                sa.Column("nav_status_checked_at", sa.DateTime(timezone=True), nullable=True)
            )
        if "nav_ainntekt_avg" not in cols:
            batch.add_column(
                sa.Column("nav_ainntekt_avg", sa.Numeric(precision=38, scale=2), nullable=True)
            )
        if _SUBMITTED_BY_FK not in fks:
            batch.create_foreign_key(
                _SUBMITTED_BY_FK,
                "app_user",
                ["submitted_by_user_id"],
                ["id"],
                ondelete="SET NULL",
            )
        if old_ytelse_name is not None:
            batch.drop_constraint(op.f(old_ytelse_name), type_="check")
        batch.create_check_constraint("ytelse", _NEW_YTELSE_CHECK)
        if old_status_name is not None:
            batch.drop_constraint(op.f(old_status_name), type_="check")
        batch.create_check_constraint("status", _NEW_STATUS_CHECK)
        if "ck_inntektsmelding_draft_aarsak" not in checks:
            batch.create_check_constraint("aarsak", _AARSAK_CHECK)
        if "ck_inntektsmelding_draft_nav_api" not in checks:
            batch.create_check_constraint("nav_api", _NAV_API_CHECK)
        if "ck_inntektsmelding_draft_ainntekt" not in checks:
            batch.create_check_constraint("ainntekt", _AINNTEKT_CHECK)

    if "ix_im_draft_company_nav_ref" not in indexes:
        op.create_index(
            "ix_im_draft_company_nav_ref",
            "inntektsmelding_draft",
            ["company_id", "nav_forespoersel_id"],
            unique=False,
        )

    if "nav_forespoersel" not in tables:
        op.create_table(
            "nav_forespoersel",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("company_id", sa.Integer(), nullable=False),
            sa.Column("employee_id", sa.Integer(), nullable=True),
            sa.Column("api_family", sa.String(length=20), nullable=False),
            sa.Column("nav_forespoersel_id", sa.String(length=64), nullable=False),
            sa.Column("nav_loepenr", sa.Integer(), nullable=True),
            sa.Column("underenhet_orgnr", sa.String(length=9), nullable=False),
            sa.Column("fnr_hmac", sa.String(length=64), nullable=True),
            sa.Column(
                "fnr_masked",
                sa.String(length=16),
                nullable=False,
                server_default="****** *****",
            ),
            sa.Column("ytelse", sa.String(length=32), nullable=False),
            sa.Column("nav_ytelse_raw", sa.String(length=48), nullable=True),
            sa.Column("forespoersel_type", sa.String(length=32), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("first_absence_day", sa.Date(), nullable=True),
            sa.Column("inntektsdato", sa.Date(), nullable=True),
            sa.Column("periods_json", sa.Text(), nullable=True),
            sa.Column("egenmeldinger_json", sa.Text(), nullable=True),
            sa.Column("nav_inntektsmelding_id", sa.String(length=64), nullable=True),
            sa.Column("draft_id", sa.Integer(), nullable=True),
            sa.Column("nav_created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint(
                "api_family IN ('sykepenger', 'foreldrepenger', 'sif')",
                name=op.f("ck_nav_forespoersel_api_family"),
            ),
            sa.ForeignKeyConstraint(
                ["company_id"],
                ["company.id"],
                name="fk_nav_foresp_company",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["employee_id"],
                ["employee.id"],
                name="fk_nav_foresp_employee",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["draft_id"],
                ["inntektsmelding_draft.id"],
                name="fk_nav_foresp_draft",
                ondelete="SET NULL",
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_nav_forespoersel")),
            sa.UniqueConstraint(
                "company_id",
                "api_family",
                "nav_forespoersel_id",
                name="uq_nav_foresp_company_ref",
            ),
        )
        op.create_index(
            "ix_nav_foresp_company_status",
            "nav_forespoersel",
            ["company_id", "status"],
            unique=False,
        )
        op.create_index(
            "ix_nav_foresp_company_emp",
            "nav_forespoersel",
            ["company_id", "employee_id"],
            unique=False,
        )
        op.create_index(
            "ix_nav_foresp_company_api_lope",
            "nav_forespoersel",
            ["company_id", "api_family", "nav_loepenr"],
            unique=False,
        )

    if "nav_sykmelding" not in tables:
        op.create_table(
            "nav_sykmelding",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("company_id", sa.Integer(), nullable=False),
            sa.Column("employee_id", sa.Integer(), nullable=True),
            sa.Column("absence_record_id", sa.Integer(), nullable=True),
            sa.Column("nav_sykmelding_id", sa.String(length=64), nullable=False),
            sa.Column("nav_loepenr", sa.Integer(), nullable=True),
            sa.Column("underenhet_orgnr", sa.String(length=9), nullable=False),
            sa.Column("fnr_hmac", sa.String(length=64), nullable=True),
            sa.Column(
                "fnr_masked",
                sa.String(length=16),
                nullable=False,
                server_default="****** *****",
            ),
            sa.Column("employee_name", sa.Text(), nullable=True),
            sa.Column(
                "status",
                sa.String(length=32),
                nullable=False,
                server_default="SENDT",
            ),
            sa.Column("start_date", sa.Date(), nullable=False),
            sa.Column("end_date", sa.Date(), nullable=False),
            sa.Column(
                "degree_percent",
                sa.Numeric(precision=5, scale=2),
                nullable=False,
                server_default="100.00",
            ),
            sa.Column("periods_json", sa.Text(), nullable=True),
            sa.Column("egenmeldinger_json", sa.Text(), nullable=True),
            sa.Column("followup_note", sa.Text(), nullable=True),
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint(
                "end_date >= start_date",
                name=op.f("ck_nav_sykmelding_date_order"),
            ),
            sa.CheckConstraint(
                "degree_percent > 0 AND degree_percent <= 100",
                name=op.f("ck_nav_sykmelding_degree_pct"),
            ),
            sa.ForeignKeyConstraint(
                ["company_id"],
                ["company.id"],
                name="fk_nav_sykm_company",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["employee_id"],
                ["employee.id"],
                name="fk_nav_sykm_employee",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["absence_record_id"],
                ["absence_record.id"],
                name="fk_nav_sykm_absence",
                ondelete="SET NULL",
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_nav_sykmelding")),
            sa.UniqueConstraint(
                "company_id",
                "nav_sykmelding_id",
                name="uq_nav_sykm_company_ref",
            ),
        )
        op.create_index(
            "ix_nav_sykm_company_dates",
            "nav_sykmelding",
            ["company_id", "start_date", "end_date"],
            unique=False,
        )
        op.create_index(
            "ix_nav_sykm_company_emp",
            "nav_sykmelding",
            ["company_id", "employee_id"],
            unique=False,
        )
        op.create_index(
            "ix_nav_sykm_company_lope",
            "nav_sykmelding",
            ["company_id", "nav_loepenr"],
            unique=False,
        )


def downgrade() -> None:
    as_sql = op.get_context().as_sql
    tables = _existing_tables()

    if as_sql or "nav_sykmelding" in tables:
        op.drop_index("ix_nav_sykm_company_lope", table_name="nav_sykmelding")
        op.drop_index("ix_nav_sykm_company_emp", table_name="nav_sykmelding")
        op.drop_index("ix_nav_sykm_company_dates", table_name="nav_sykmelding")
        op.drop_table("nav_sykmelding")

    if as_sql or "nav_forespoersel" in tables:
        op.drop_index("ix_nav_foresp_company_api_lope", table_name="nav_forespoersel")
        op.drop_index("ix_nav_foresp_company_emp", table_name="nav_forespoersel")
        op.drop_index("ix_nav_foresp_company_status", table_name="nav_forespoersel")
        op.drop_table("nav_forespoersel")

    op.execute(
        sa.text(
            "DELETE FROM inntektsmelding_draft "
            "WHERE status IN ('sendt_nav', 'godkjent_nav', 'avvist_nav') "
            "OR ytelse IN ('pleiepenger_livets_sluttfase', 'opplaeringspenger')"
        )
    )
    if as_sql or "ix_im_draft_company_nav_ref" in _existing_indexes("inntektsmelding_draft"):
        op.drop_index("ix_im_draft_company_nav_ref", table_name="inntektsmelding_draft")

    with op.batch_alter_table("inntektsmelding_draft") as batch:
        batch.drop_constraint(op.f("ck_inntektsmelding_draft_ainntekt"), type_="check")
        batch.drop_constraint(op.f("ck_inntektsmelding_draft_nav_api"), type_="check")
        batch.drop_constraint(op.f("ck_inntektsmelding_draft_aarsak"), type_="check")
        batch.drop_constraint(op.f("ck_inntektsmelding_draft_status"), type_="check")
        batch.create_check_constraint("status", _OLD_STATUS_CHECK)
        batch.drop_constraint(op.f("ck_inntektsmelding_draft_ytelse"), type_="check")
        batch.create_check_constraint("ytelse", _OLD_YTELSE_CHECK)
        batch.drop_column("nav_ainntekt_avg")
        batch.drop_column("nav_status_checked_at")
        batch.drop_column("submitted_by_user_id")
        batch.drop_column("submitted_to_nav_at")
        batch.drop_column("refusjon_endringer_json")
        batch.drop_column("naturalytelser_json")
        batch.drop_column("endring_aarsaker_json")
        batch.drop_column("aarsak_innsending")
        batch.drop_column("contact_phone")
        batch.drop_column("contact_name")
        batch.drop_column("nav_error_message")
        batch.drop_column("nav_error_code")
        batch.drop_column("nav_status")
        batch.drop_column("nav_ytelse_api")
        batch.drop_column("nav_innsending_id")
        batch.drop_column("nav_forespoersel_id")
        batch.alter_column(
            "ytelse",
            existing_type=sa.String(length=32),
            type_=sa.String(length=24),
            existing_nullable=False,
        )
