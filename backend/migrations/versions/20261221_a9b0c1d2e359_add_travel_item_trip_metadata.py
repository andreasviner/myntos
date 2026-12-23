"""Add optional trip timestamps, odometer, tracking source, and project link to travel_claim_item.

Supports Skatteetaten-compliant GPS and manual mileage logs (``kjorebok`` and
``reiseregning``) with per-trip start/end timestamps, optional odometer
readings, ``tracking_source`` (``manual`` | ``gps``), and optional ``project_id``
linkage without breaking any existing API or ledger consumer.

Revision ID: a9b0c1d2e359
Revises: f8a9b0c1d258
Create Date: 2026-12-21
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a9b0c1d2e359"
down_revision = "f8a9b0c1d258"
branch_labels = None
depends_on = None

_ODOMETER = sa.Numeric(precision=12, scale=1)


def upgrade() -> None:
    with op.batch_alter_table("travel_claim_item") as batch_op:
        batch_op.add_column(sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("odometer_start", _ODOMETER, nullable=True))
        batch_op.add_column(sa.Column("odometer_end", _ODOMETER, nullable=True))
        batch_op.add_column(
            sa.Column(
                "tracking_source",
                sa.String(length=16),
                nullable=False,
                server_default="manual",
            )
        )
        batch_op.add_column(sa.Column("project_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_travel_item_project",
            "time_project",
            ["project_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_travel_item_project", ["project_id"], unique=False)
        batch_op.create_check_constraint(
            "trip_time_order",
            "started_at IS NULL OR ended_at IS NULL OR ended_at >= started_at",
        )
        batch_op.create_check_constraint(
            "odo_start_nn",
            "odometer_start IS NULL OR odometer_start >= 0",
        )
        batch_op.create_check_constraint(
            "odo_end_nn",
            "odometer_end IS NULL OR odometer_end >= 0",
        )
        batch_op.create_check_constraint(
            "odo_order",
            "odometer_start IS NULL OR odometer_end IS NULL OR odometer_end >= odometer_start",
        )
        batch_op.create_check_constraint(
            "tracking_src",
            "tracking_source IN ('manual', 'gps')",
        )


def downgrade() -> None:
    with op.batch_alter_table("travel_claim_item") as batch_op:
        batch_op.drop_constraint(op.f("ck_travel_claim_item_tracking_src"), type_="check")
        batch_op.drop_constraint(op.f("ck_travel_claim_item_odo_order"), type_="check")
        batch_op.drop_constraint(op.f("ck_travel_claim_item_odo_end_nn"), type_="check")
        batch_op.drop_constraint(op.f("ck_travel_claim_item_odo_start_nn"), type_="check")
        batch_op.drop_constraint(op.f("ck_travel_claim_item_trip_time_order"), type_="check")
        batch_op.drop_index("ix_travel_item_project")
        batch_op.drop_constraint("fk_travel_item_project", type_="foreignkey")
        batch_op.drop_column("project_id")
        batch_op.drop_column("tracking_source")
        batch_op.drop_column("odometer_end")
        batch_op.drop_column("odometer_start")
        batch_op.drop_column("ended_at")
        batch_op.drop_column("started_at")
