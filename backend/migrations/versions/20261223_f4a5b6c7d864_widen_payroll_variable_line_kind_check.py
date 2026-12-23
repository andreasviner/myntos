"""Widen ``payroll_variable_line.kind`` CHECK constraint for board fees, freelancers, and kaar.

``PayrollVariableLine`` in ``domain/lonn/models.py`` added ``styrehonorar``,
``frilanser``, and ``kaar`` alongside the original six kinds, but the database
CHECK constraint created in ``b420e5d9c302`` was never widened. Saving a payroll
draft with any of those three kinds therefore failed at the database layer.

This migration replaces ``ck_payroll_variable_line_kind`` so all nine
``PayrollVariableKind`` values are permitted on both PostgreSQL and SQLite.

**What it infers:** nothing. Existing rows in ``payroll_variable_line`` are
untouched and already satisfy the widened CHECK constraint.

**What it refuses to guess:**
- Never rewrites or deletes any existing ``payroll_variable_line`` row on
  upgrade or downgrade. Downgrading while ``styrehonorar``, ``frilanser``, or
  ``kaar`` rows exist is intentionally refused by the tighter CHECK constraint
  rather than mutating payroll history.

Revision ID: f4a5b6c7d864
Revises: e3f4a5b6c763
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f4a5b6c7d864"
down_revision: str | Sequence[str] | None = "e3f4a5b6c763"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "payroll_variable_line"
_DEFAULT_CHECK_NAME = "ck_payroll_variable_line_kind"
_OLD_KIND_CHECK = "kind IN ('timelonn', 'overtid', 'bonus', 'provisjon', 'tillegg', 'trekk')"
_NEW_KIND_CHECK = (
    "kind IN ('timelonn', 'overtid', 'bonus', 'provisjon', 'tillegg', 'trekk', "
    "'styrehonorar', 'frilanser', 'kaar')"
)


def _kind_check_names() -> list[str]:
    """Return existing CHECK constraint name(s) restricting ``payroll_variable_line.kind``."""
    if op.get_context().as_sql:
        return [_DEFAULT_CHECK_NAME]
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(_TABLE):
        return []
    names: list[str] = []
    for ck in inspector.get_check_constraints(_TABLE):
        name = ck.get("name")
        sqltext = (ck.get("sqltext") or "").lower()
        if not name:
            continue
        if name in (_DEFAULT_CHECK_NAME, "kind") or ("kind" in sqltext and "timelonn" in sqltext):
            names.append(str(name))
    return names


def _replace_kind_check(expression: str) -> None:
    existing_names = _kind_check_names()
    with op.batch_alter_table(_TABLE) as batch_op:
        for ck_name in existing_names:
            batch_op.drop_constraint(op.f(ck_name), type_="check")
        batch_op.create_check_constraint("kind", expression)


def upgrade() -> None:
    _replace_kind_check(_NEW_KIND_CHECK)


def downgrade() -> None:
    _replace_kind_check(_OLD_KIND_CHECK)
