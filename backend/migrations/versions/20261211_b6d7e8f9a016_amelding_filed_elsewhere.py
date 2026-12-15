"""A-melding filed elsewhere («Sendt fra et annet program») and A07 sync audit columns.

Adds ``annet_program`` and ``opphevet`` to ``amelding_submission.status`` plus
five nullable columns so companies migrating to Myntos mid-year (or verifying
previous filings via Skatteetaten's A07 avstemmingsrapport) can record
previously submitted monthly A-meldinger without re-submitting them from Myntos:

1. ``filed_elsewhere_on`` (``Date``, nullable): the date the other program or
   Altinn submission was filed.
2. ``filed_elsewhere_source`` (``String(32)``, nullable, ``'manuell'`` or
   ``'a07'``): whether the statement was entered manually by a user or synced
   from Skatteetaten's official A07 report.
3. ``filed_elsewhere_note`` (``String(500)``, nullable): optional short note
   such as the previous payroll program name or A07 reference.
4. ``withdrawn_at`` (``DateTime(timezone=True)``, nullable) and
   ``withdrawn_by_user_id`` (``ForeignKey('app_user.id', ondelete='SET NULL')``,
   nullable): audit trail when a person takes back an ``annet_program``
   statement (moving the row to ``opphevet``).

**What it infers:** nothing. Every existing ``amelding_submission`` row keeps
its current status and NULL values in all five new columns.

**What it refuses to guess:** which historical months were filed from another
program before this migration. Existing A07 reconciliation snapshots are read
live by the deadline calculator, and new ``annet_program`` rows are created
only when a user explicitly records them or fetches/imports A07.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b6d7e8f9a016"
down_revision: str | Sequence[str] | None = "a5c6d7e8f915"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_STATUS_CHECK = "status IN ('utkast', 'sendt', 'godkjent', 'avvist', 'feilet')"
_NEW_STATUS_CHECK = (
    "status IN ('utkast', 'sendt', 'godkjent', 'avvist', 'feilet', 'annet_program', 'opphevet')"
)
_SOURCE_CHECK = "filed_elsewhere_source IS NULL OR filed_elsewhere_source IN ('manuell', 'a07')"
_WITHDRAWN_FK = "fk_amelding_submission_withdrawn_by_user_id_app_user"


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {col["name"] for col in sa.inspect(bind).get_columns(table_name)}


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


def upgrade() -> None:
    cols = _existing_columns("amelding_submission")
    checks = _existing_check_constraints("amelding_submission")
    fks = _existing_foreign_keys("amelding_submission")

    # Drop the old status check constraint under whichever name the dialect stored.
    old_status_name = (
        "ck_amelding_submission_status"
        if "ck_amelding_submission_status" in checks or op.get_context().as_sql
        else ("status" if "status" in checks else None)
    )

    with op.batch_alter_table("amelding_submission") as batch:
        if "filed_elsewhere_on" not in cols:
            batch.add_column(sa.Column("filed_elsewhere_on", sa.Date(), nullable=True))
        if "filed_elsewhere_source" not in cols:
            batch.add_column(
                sa.Column("filed_elsewhere_source", sa.String(length=32), nullable=True)
            )
        if "filed_elsewhere_note" not in cols:
            batch.add_column(
                sa.Column("filed_elsewhere_note", sa.String(length=500), nullable=True)
            )
        if "withdrawn_at" not in cols:
            batch.add_column(sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True))
        if "withdrawn_by_user_id" not in cols:
            batch.add_column(sa.Column("withdrawn_by_user_id", sa.Integer(), nullable=True))
        if _WITHDRAWN_FK not in fks:
            batch.create_foreign_key(
                op.f(_WITHDRAWN_FK),
                "app_user",
                ["withdrawn_by_user_id"],
                ["id"],
                ondelete="SET NULL",
            )
        if old_status_name is not None:
            batch.drop_constraint(op.f(old_status_name), type_="check")
        batch.create_check_constraint("status", _NEW_STATUS_CHECK)
        if "ck_amelding_submission_filed_elsewhere_source" not in checks:
            batch.create_check_constraint("filed_elsewhere_source", _SOURCE_CHECK)


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM amelding_submission WHERE status IN ('annet_program', 'opphevet')")
    )
    with op.batch_alter_table("amelding_submission") as batch:
        batch.drop_constraint(op.f("ck_amelding_submission_filed_elsewhere_source"), type_="check")
        batch.drop_constraint(op.f("ck_amelding_submission_status"), type_="check")
        batch.create_check_constraint("status", _OLD_STATUS_CHECK)
        batch.drop_column("withdrawn_by_user_id")
        batch.drop_column("withdrawn_at")
        batch.drop_column("filed_elsewhere_note")
        batch.drop_column("filed_elsewhere_source")
        batch.drop_column("filed_elsewhere_on")
