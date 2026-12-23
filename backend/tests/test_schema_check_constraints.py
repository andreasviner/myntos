"""Verify that every SQLAlchemy model CHECK constraint matches a freshly migrated database.

Why this exists: tests normally build tables with ``Base.metadata.create_all``,
so widening a ``CheckConstraint`` on a model without a matching Alembic
migration silently passes the test suite while breaking production inserts (as
happened with ``payroll_variable_line.kind`` for ``styrehonorar``, ``frilanser``,
and ``kaar``).

Running the complete Alembic migration chain from scratch on an isolated
temporary SQLite database and comparing all inspected CHECK constraints against
``Base.metadata.create_all`` guarantees that model and migration constraints
never drift apart.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.exc import IntegrityError

from myntos.core.config import get_settings
from myntos.db.base import Base
from myntos.db.models import load_all_core_models

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _normalize_check_sql(sql: str) -> str:
    return re.sub(r"\s+", " ", sql.strip())


def _alembic_config() -> Config:
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    return cfg


def _collect_check_constraints(
    engine: sa.Engine, table_names: list[str]
) -> dict[str, dict[str, str]]:
    with engine.connect() as conn:
        inspector = sa.inspect(conn)
        result: dict[str, dict[str, str]] = {}
        for table_name in table_names:
            result[table_name] = {
                str(ck["name"]): _normalize_check_sql(str(ck["sqltext"]))
                for ck in inspector.get_check_constraints(table_name)
            }
        return result


def test_migrated_database_check_constraints_match_all_models_and_roundtrip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every CHECK constraint in Base.metadata matches a DB built via Alembic from scratch."""
    load_all_core_models()
    cfg = _alembic_config()
    heads = list(ScriptDirectory.from_config(cfg).get_heads())
    assert len(heads) == 1, f"Expected a single Alembic head, got {heads}"

    db_path = tmp_path / "migrated_schema.db"
    async_url = f"sqlite+aiosqlite:///{db_path}"
    sync_url = f"sqlite:///{db_path}"

    monkeypatch.setenv("DATABASE_URL", async_url)
    get_settings.cache_clear()
    try:
        # 1. Run the full Alembic migration chain from empty DB to head.
        command.upgrade(cfg, "head")

        # 2. Build the reference schema directly from ORM models in memory.
        model_engine = sa.create_engine("sqlite://")
        migrated_engine = sa.create_engine(sync_url)
        try:
            Base.metadata.create_all(model_engine)
            table_names = sorted(Base.metadata.tables)

            model_checks = _collect_check_constraints(model_engine, table_names)
            migrated_checks = _collect_check_constraints(migrated_engine, table_names)

            total_checks = sum(len(checks) for checks in model_checks.values())
            assert total_checks >= 380, f"Unexpectedly few model CHECK constraints: {total_checks}"

            diffs: list[str] = []
            for table_name in table_names:
                expected = model_checks[table_name]
                actual = migrated_checks[table_name]
                if expected == actual:
                    continue
                for name in sorted(set(expected) | set(actual)):
                    if expected.get(name) != actual.get(name):
                        diffs.append(
                            f"{table_name}.{name}:\n"
                            f"  model:    {expected.get(name)!r}\n"
                            f"  migrated: {actual.get(name)!r}"
                        )
            assert not diffs, "Model vs. migrated DB CHECK constraint drift:\n" + "\n".join(diffs)

            # 3. Verify payroll_variable_line indexes survived batch_alter_table and the
            #    CHECK constraint accepts styrehonorar, frilanser, and kaar while rejecting
            #    unknown kinds.
            with migrated_engine.connect() as conn:
                idx_names = {
                    str(ix["name"])
                    for ix in sa.inspect(conn).get_indexes("payroll_variable_line")
                    if ix.get("name")
                }
                assert "ix_payroll_var_line_company_run" in idx_names
                assert "ix_payroll_var_line_run_line" in idx_names

            with migrated_engine.begin() as conn:
                conn.execute(sa.text("PRAGMA foreign_keys = OFF"))
                for row_id, kind in enumerate(("styrehonorar", "frilanser", "kaar"), start=1):
                    conn.execute(
                        sa.text(
                            "INSERT INTO payroll_variable_line ("
                            "id, company_id, payroll_run_id, payroll_run_line_id, employee_id, "
                            "kind, description, amount, feriepenger_eligible, is_net_deduction, "
                            "aga_liable, taxable"
                            ") VALUES ("
                            ":id, 1, 1, 1, 1, :kind, :desc, 1000.00, 0, 0, 1, 1"
                            ")"
                        ),
                        {"id": row_id, "kind": kind, "desc": f"Test {kind}"},
                    )
                with pytest.raises(IntegrityError):
                    conn.execute(
                        sa.text(
                            "INSERT INTO payroll_variable_line ("
                            "id, company_id, payroll_run_id, payroll_run_line_id, employee_id, "
                            "kind, description, amount, feriepenger_eligible, is_net_deduction, "
                            "aga_liable, taxable"
                            ") VALUES ("
                            "99, 1, 1, 1, 1, 'ugyldig_art', 'Invalid', 1000.00, 0, 0, 1, 1"
                            ")"
                        )
                    )
                # Remove test rows before exercising downgrade back to the tighter CHECK.
                conn.execute(sa.text("DELETE FROM payroll_variable_line"))
        finally:
            model_engine.dispose()
            migrated_engine.dispose()

        # 4. Verify downgrade past both f4a5b6c7d864 and a9b0c1d2e359 (travel_claim_item
        #    trip metadata) and re-upgrade to head succeeds cleanly.
        command.downgrade(cfg, "f8a9b0c1d258")
        command.upgrade(cfg, "head")

        # Confirm CHECK constraints still match after roundtrip.
        re_model = sa.create_engine("sqlite://")
        re_migrated = sa.create_engine(sync_url)
        try:
            Base.metadata.create_all(re_model)
            table_names = sorted(Base.metadata.tables)
            assert _collect_check_constraints(re_migrated, table_names) == (
                _collect_check_constraints(re_model, table_names)
            )
        finally:
            re_model.dispose()
            re_migrated.dispose()
    finally:
        get_settings.cache_clear()
