"""Timelister & Ansattportal separation, zero-books role, and employee KI thread scope.

Revision ID: b2c3d4e5f602
Revises: a1b2c3d4e501
Create Date: 2026-11-30 21:15:00.000000

What this migration infers and what it refuses to guess:
- ``ki_chat_thread.scope`` is backfilled to ``'books'`` for all pre-existing
  rows because every prior chat thread was created on the accounting ``/ki/``
  surface over the company's ledger.
- ``time_project.restrict_members`` defaults to ``false`` so all pre-existing
  projects remain open for logging by existing members unless an administrator
  explicitly restricts project membership.
- ``time_active_clock.paused_seconds`` defaults to ``0`` and ``paused_at`` to
  ``NULL`` (existing active stopwatches were running without pause tracking).
- ``timesheet_period.employee_id`` becomes nullable and ``user_id`` is added as
  nullable so invited contractors/time-loggers without a payroll ``Employee``
  row can submit weekly timesheets. Existing rows keep their ``employee_id``
  and leave ``user_id`` as ``NULL`` rather than guessing which user account
  owned historical employee periods.
- ``organization_invitation.employee_id`` and ``portal`` are added as nullable
  and left ``NULL`` for pre-existing invitations rather than guessing a target
  employee row or portal.
- Adds ``time_project_member`` (optional per-project access allow-list) and
  ``time_activity_preset`` (reusable activity chips).
- Widens ``ki_chat_action.action_type`` check constraint to allow
  ``'registrer_timer'`` for confirm-before-creating time-entry proposals inside
  private employee KI chat threads.
- The new ``OrganizationRole.EMPLOYEE`` (``'ansatt'``) value requires no DDL
  change because ``role`` columns are plain ``VARCHAR(32)`` without a native
  PostgreSQL enum.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b2c3d4e5f602"
down_revision: str | None = "a1b2c3d4e501"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. OrganizationInvitation: optional employee auto-link & portal hint
    with op.batch_alter_table("organization_invitation") as batch:
        batch.add_column(sa.Column("employee_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("portal", sa.String(length=24), nullable=True))
        batch.create_foreign_key(
            "fk_org_inv_employee",
            "employee",
            ["employee_id"],
            ["id"],
            ondelete="SET NULL",
        )

    # 2. KiChatThread: explicit books vs. private employee scope boundary
    with op.batch_alter_table("ki_chat_thread") as batch:
        batch.add_column(
            sa.Column(
                "scope",
                sa.String(length=16),
                nullable=False,
                server_default="books",
            )
        )
        batch.create_check_constraint("scope_valid", "scope IN ('books', 'employee')")
        batch.create_index(
            "ix_ki_chat_thread_scope_user",
            ["company_id", "scope", "created_by_user_id", "updated_at"],
        )

    # 3. Project: optional project member restriction flag
    with op.batch_alter_table("time_project") as batch:
        batch.add_column(
            sa.Column(
                "restrict_members",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            )
        )

    # 4. ActiveClockIn: pause/resume support
    with op.batch_alter_table("time_active_clock") as batch:
        batch.add_column(sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(
            sa.Column(
                "paused_seconds",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )
        batch.create_check_constraint("paused_seconds_nn", "paused_seconds >= 0")

    # 5. TimesheetPeriod: nullable employee_id + user_id for contractors without payroll row
    with op.batch_alter_table("timesheet_period") as batch:
        batch.alter_column("employee_id", existing_type=sa.Integer(), nullable=True)
        batch.add_column(sa.Column("user_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_ts_period_user",
            "app_user",
            ["user_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index(
            "ix_ts_period_company_user",
            ["company_id", "user_id", "period_start"],
        )

    # 6. ProjectMember: explicit allow-list when Project.restrict_members is True
    op.create_table(
        "time_project_member",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name="fk_time_proj_member_company", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["time_project.id"],
            name="fk_time_proj_member_project",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app_user.id"], name="fk_time_proj_member_user", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_time_project_member"),
        sa.UniqueConstraint(
            "company_id",
            "project_id",
            "user_id",
            name="uq_time_proj_member_co_proj_u",
        ),
    )
    op.create_index(
        "ix_time_proj_member_co_user",
        "time_project_member",
        ["company_id", "user_id"],
    )

    # 7. TimeActivityPreset: reusable activity presets per company or project
    op.create_table(
        "time_activity_preset",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column(
            "default_billable",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("sort_order >= 0", name="sort_order_nn"),
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name="fk_time_act_preset_company", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["time_project.id"],
            name="fk_time_act_preset_project",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_time_activity_preset"),
    )
    op.create_index(
        "ix_time_act_preset_co_proj",
        "time_activity_preset",
        ["company_id", "project_id"],
    )

    # 8. KiChatActionRecord: allow confirm-before-creating 'registrer_timer' proposals
    with op.batch_alter_table("ki_chat_action") as batch:
        batch.drop_constraint(op.f("ck_ki_chat_action_type_valid"), type_="check")
        batch.create_check_constraint(
            "type_valid",
            "action_type IN ('utkast_faktura', 'utkast_tilbud', "
            "'utkast_manuelt_bilag', 'utkast_kontantstrom', 'registrer_timer')",
        )


def downgrade() -> None:
    with op.batch_alter_table("ki_chat_action") as batch:
        batch.drop_constraint(op.f("ck_ki_chat_action_type_valid"), type_="check")
        batch.create_check_constraint(
            "type_valid",
            "action_type IN ('utkast_faktura', 'utkast_tilbud', "
            "'utkast_manuelt_bilag', 'utkast_kontantstrom')",
        )

    op.drop_index("ix_time_act_preset_co_proj", table_name="time_activity_preset")
    op.drop_table("time_activity_preset")

    op.drop_index("ix_time_proj_member_co_user", table_name="time_project_member")
    op.drop_table("time_project_member")

    with op.batch_alter_table("timesheet_period") as batch:
        batch.drop_index("ix_ts_period_company_user")
        batch.drop_constraint("fk_ts_period_user", type_="foreignkey")
        batch.drop_column("user_id")
        batch.alter_column("employee_id", existing_type=sa.Integer(), nullable=False)

    with op.batch_alter_table("time_active_clock") as batch:
        batch.drop_constraint("paused_seconds_nn", type_="check")
        batch.drop_column("paused_seconds")
        batch.drop_column("paused_at")

    with op.batch_alter_table("time_project") as batch:
        batch.drop_column("restrict_members")

    with op.batch_alter_table("ki_chat_thread") as batch:
        batch.drop_index("ix_ki_chat_thread_scope_user")
        batch.drop_constraint("scope_valid", type_="check")
        batch.drop_column("scope")

    with op.batch_alter_table("organization_invitation") as batch:
        batch.drop_constraint("fk_org_inv_employee", type_="foreignkey")
        batch.drop_column("portal")
        batch.drop_column("employee_id")
