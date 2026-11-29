"""Add purchase and expense approval flow tables (attestering).

Creates three strictly company-scoped tables (``attestering_rule``,
``attestering_request``, ``attestering_step``; ``company_id NOT NULL`` with
``ON DELETE CASCADE``) supporting configurable purchase/expense approval rules
and single- or two-person (segregation-of-duties) approval workflows for
supplier invoices (``leverandorfaktura``) and travel/expense claims (``reise``):

- ``attestering_rule``: prioritized rules matching document kind, optional
  ``Decimal`` amount range, optional supplier ``party_id`` (``SET NULL``),
  and optional ``dimension_value_id`` (``SET NULL``), specifying minimum role
  (``owner``, ``admin``, ``accountant``, ``member``), optional designated
  approver (``approver_user_id`` ``SET NULL``), two-person requirement
  (``require_two_approvers``), and optional payment blocking
  (``block_payment_until_approved``).
- ``attestering_request``: tracks one approval request per supplier invoice or
  travel claim, its matched rule (``SET NULL``), amount snapshot, status
  (``venter``, ``delvis_godkjent``, ``godkjent``, ``avvist``, ``trukket``),
  required/completed approval counts, requester (``SET NULL``), timestamps,
  and optional note.
- ``attestering_step``: immutable per-step human approval or rejection records
  (``step_no`` 1 or 2, ``action`` ``godkjent`` or ``avvist``, ``actor_user_id``
  ``SET NULL``, comment, timestamp) cascading from ``attestering_request``.

All actor FKs use ``ON DELETE SET NULL``. On GDPR account erasure,
``attestering_rule`` actor columns are detached without triggering a tombstone,
whereas ``attestering_request.requested_by_user_id`` and
``attestering_step.actor_user_id`` trigger a user tombstone so the financial
approval audit trail remains answerable (see ``docs/gdpr.md``).

**What it infers:** nothing. Existing companies start with zero approval rules
and zero approval requests, so existing supplier-invoice payments remain
unblocked until an admin or owner explicitly adds a blocking rule.

**What it refuses to guess:** synthetic approval rules or retroactive approval
requests for historical supplier invoices or travel claims. Internal control
thresholds and two-person approval policies are company-specific governance
decisions that must be configured explicitly by an administrator or owner.

Revision ID: f1a8b3d24e91
Revises: e9b4c7a12f80
Create Date: 2026-11-29 04:39:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f1a8b3d24e91"
down_revision: str | Sequence[str] | None = "e9b4c7a12f80"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(38, 2)


def upgrade() -> None:
    op.create_table(
        "attestering_rule",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("document_kind", sa.String(length=24), nullable=False),
        sa.Column("min_amount", MONEY, nullable=True),
        sa.Column("max_amount", MONEY, nullable=True),
        sa.Column("party_id", sa.Integer(), nullable=True),
        sa.Column("dimension_value_id", sa.Integer(), nullable=True),
        sa.Column("required_role", sa.String(length=24), nullable=False),
        sa.Column("approver_user_id", sa.Integer(), nullable=True),
        sa.Column("require_two_approvers", sa.Boolean(), nullable=False),
        sa.Column("block_payment_until_approved", sa.Boolean(), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["party_id"], ["party.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["dimension_value_id"], ["dimension_value.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["approver_user_id"], ["app_user.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
        sa.CheckConstraint("priority >= 0", name="priority_non_negative"),
        sa.CheckConstraint(
            "document_kind IN ('alle', 'leverandorfaktura', 'reise')",
            name="valid_document_kind",
        ),
        sa.CheckConstraint(
            "required_role IN ('owner', 'admin', 'accountant', 'member')",
            name="valid_required_role",
        ),
        sa.CheckConstraint("min_amount IS NULL OR min_amount >= 0", name="min_amount_non_negative"),
        sa.CheckConstraint("max_amount IS NULL OR max_amount >= 0", name="max_amount_non_negative"),
        sa.CheckConstraint(
            "min_amount IS NULL OR max_amount IS NULL OR max_amount >= min_amount",
            name="max_gte_min_amount",
        ),
    )
    op.create_index(
        "ix_attestering_rule_company_priority",
        "attestering_rule",
        ["company_id", "priority", "id"],
    )

    op.create_table(
        "attestering_request",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("document_kind", sa.String(length=24), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("matched_rule_id", sa.Integer(), nullable=True),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("required_approvals", sa.Integer(), nullable=False),
        sa.Column("approvals_count", sa.Integer(), nullable=False),
        sa.Column("requested_by_user_id", sa.Integer(), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["matched_rule_id"], ["attestering_rule.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["requested_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "document_kind IN ('leverandorfaktura', 'reise')",
            name="valid_doc_kind",
        ),
        sa.CheckConstraint(
            "status IN ('venter', 'delvis_godkjent', 'godkjent', 'avvist', 'trukket')",
            name="valid_status",
        ),
        sa.CheckConstraint("required_approvals IN (1, 2)", name="valid_req_approvals"),
        sa.CheckConstraint(
            "approvals_count >= 0 AND approvals_count <= required_approvals",
            name="valid_approvals_cnt",
        ),
        sa.CheckConstraint("amount >= 0", name="non_negative_amount"),
    )
    op.create_index(
        "ix_attestering_req_company_status",
        "attestering_request",
        ["company_id", "status", "requested_at"],
    )
    op.create_index(
        "ix_attestering_req_company_doc",
        "attestering_request",
        ["company_id", "document_kind", "document_id"],
    )

    op.create_table(
        "attestering_step",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("request_id", sa.Integer(), nullable=False),
        sa.Column("step_no", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("acted_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["request_id"], ["attestering_request.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["app_user.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("request_id", "step_no", name="uq_attestering_step_req_no"),
        sa.CheckConstraint("step_no IN (1, 2)", name="valid_step_no"),
        sa.CheckConstraint("action IN ('godkjent', 'avvist')", name="valid_action"),
    )
    op.create_index("ix_attestering_step_request", "attestering_step", ["request_id", "step_no"])
    op.create_index("ix_attestering_step_company", "attestering_step", ["company_id"])


def downgrade() -> None:
    op.drop_index("ix_attestering_step_company", table_name="attestering_step")
    op.drop_index("ix_attestering_step_request", table_name="attestering_step")
    op.drop_table("attestering_step")
    op.drop_index("ix_attestering_req_company_doc", table_name="attestering_request")
    op.drop_index("ix_attestering_req_company_status", table_name="attestering_request")
    op.drop_table("attestering_request")
    op.drop_index("ix_attestering_rule_company_priority", table_name="attestering_rule")
    op.drop_table("attestering_rule")
