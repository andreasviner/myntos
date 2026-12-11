"""Add public status tables and widen sensitive text columns for AES-256-GCM encryption.

Creates two zero-PII operational tables:
- ``status_check``: periodic automated readiness snapshots (90-day retention)
  driving the daily uptime bars on ``GET /api/v1/status`` and ``/status/``.
- ``status_incident``: public service notices, outages, and scheduled
  maintenance published by the operator via ``/drift/``.

Also widens five sensitive ``VARCHAR(N)`` columns to ``TEXT`` so transparent
AES-256-GCM field encryption (``myntos:enc:v1:...``) never overflows column
length limits:
- ``employee.bank_account`` (``VARCHAR(11)`` -> ``TEXT``)
- ``employee.address_line`` (``VARCHAR(255)`` -> ``TEXT``)
- ``absence_record.notes`` (``VARCHAR(1000)`` -> ``TEXT``)
- ``absence_record.rejection_reason`` (``VARCHAR(500)`` -> ``TEXT``)
- ``inntektsmelding_draft.income_basis_note`` (``VARCHAR(500)`` -> ``TEXT``)

Existing plaintext rows are left untouched by this migration and remain
readable with zero downtime; new writes are encrypted automatically when an
encryption key is configured, and existing rows can be backfilled via
``uv run python -m myntos.core.reencrypt_data --apply``. Nothing is guessed or
backfilled inside DDL.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v0d1e2f3a410"
down_revision: str | Sequence[str] | None = "u9c0d1e2f309"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_type() -> sa.types.TypeEngine[object]:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "status_check",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("overall", sa.String(length=16), nullable=False),
        sa.Column("db_ok", sa.Boolean(), nullable=False),
        sa.Column("db_latency_ms", sa.Integer(), nullable=True),
        sa.Column("storage_ok", sa.Boolean(), nullable=False),
        sa.Column("components", _json_type(), nullable=False),
        sa.CheckConstraint(
            "overall IN ('operational', 'degraded', 'outage')",
            name="status_check_overall",
        ),
    )
    op.create_index("ix_status_check_checked_at", "status_check", ["checked_at"])

    op.create_table(
        "status_incident",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("impact", sa.String(length=16), nullable=False),
        sa.Column("affected_components", _json_type(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('investigating', 'identified', 'monitoring', 'resolved', 'scheduled')",
            name="status_incident_status",
        ),
        sa.CheckConstraint(
            "impact IN ('none', 'minor', 'major', 'maintenance')",
            name="status_incident_impact",
        ),
    )
    op.create_index("ix_status_incident_started_at", "status_incident", ["started_at"])
    op.create_index("ix_status_incident_status", "status_incident", ["status"])

    with op.batch_alter_table("employee") as batch_op:
        batch_op.alter_column(
            "bank_account",
            existing_type=sa.String(length=11),
            type_=sa.Text(),
            existing_nullable=True,
        )
        batch_op.alter_column(
            "address_line",
            existing_type=sa.String(length=255),
            type_=sa.Text(),
            existing_nullable=True,
        )

    with op.batch_alter_table("absence_record") as batch_op:
        batch_op.alter_column(
            "notes",
            existing_type=sa.String(length=1000),
            type_=sa.Text(),
            existing_nullable=True,
        )
        batch_op.alter_column(
            "rejection_reason",
            existing_type=sa.String(length=500),
            type_=sa.Text(),
            existing_nullable=True,
        )

    with op.batch_alter_table("inntektsmelding_draft") as batch_op:
        batch_op.alter_column(
            "income_basis_note",
            existing_type=sa.String(length=500),
            type_=sa.Text(),
            existing_nullable=True,
        )


def downgrade() -> None:
    with op.batch_alter_table("inntektsmelding_draft") as batch_op:
        batch_op.alter_column(
            "income_basis_note",
            existing_type=sa.Text(),
            type_=sa.String(length=500),
            existing_nullable=True,
        )

    with op.batch_alter_table("absence_record") as batch_op:
        batch_op.alter_column(
            "rejection_reason",
            existing_type=sa.Text(),
            type_=sa.String(length=500),
            existing_nullable=True,
        )
        batch_op.alter_column(
            "notes",
            existing_type=sa.Text(),
            type_=sa.String(length=1000),
            existing_nullable=True,
        )

    with op.batch_alter_table("employee") as batch_op:
        batch_op.alter_column(
            "address_line",
            existing_type=sa.Text(),
            type_=sa.String(length=255),
            existing_nullable=True,
        )
        batch_op.alter_column(
            "bank_account",
            existing_type=sa.Text(),
            type_=sa.String(length=11),
            existing_nullable=True,
        )

    op.drop_index("ix_status_incident_status", table_name="status_incident")
    op.drop_index("ix_status_incident_started_at", table_name="status_incident")
    op.drop_table("status_incident")

    op.drop_index("ix_status_check_checked_at", table_name="status_check")
    op.drop_table("status_check")
