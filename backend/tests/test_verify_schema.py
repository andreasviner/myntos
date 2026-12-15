"""Tests for deploy-time live schema verification and applied-migration immutability."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

from myntos.db.base import Base
from myntos.db.models import load_all_core_models
from myntos.db.verify_schema import (
    find_mutated_migrations,
    find_schema_drift,
    fingerprint_migration_source,
    fingerprint_migrations_dir,
    main,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _build_migrated_sqlite() -> tuple[sa.Engine, str]:
    """Run all core migrations against an in-memory SQLite DB and stamp alembic_version."""
    load_all_core_models()
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    script = ScriptDirectory.from_config(config)
    heads = list(script.get_heads())
    assert len(heads) == 1
    head = heads[0]

    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        context = MigrationContext.configure(conn, opts={"target_metadata": Base.metadata})
        with Operations.context(context):
            for revision in reversed(list(script.walk_revisions())):
                revision.module.upgrade()
        conn.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(
            sa.text("INSERT INTO alembic_version (version_num) VALUES (:head)"),
            {"head": head},
        )
    return engine, head


def test_verify_schema_passes_on_fully_migrated_database() -> None:
    engine, _ = _build_migrated_sqlite()
    try:
        with engine.connect() as conn:
            drift = find_schema_drift(
                conn,
                Base.metadata,
                alembic_targets=[(BACKEND_ROOT, "alembic_version")],
            )
            assert drift.ok, drift.format_report()
            assert drift.table_count == len(Base.metadata.tables)
            assert drift.column_count > 0
    finally:
        engine.dispose()


def test_verify_schema_catches_missing_column_even_when_alembic_is_at_head() -> None:
    """Reproduces the exact in-place migration edit failure mode.

    If an already-applied revision is edited in place to add a new column,
    ``alembic_version`` still equals ``head`` while the live database lacks the
    column. ``find_schema_drift`` must fail loudly.
    """
    engine, _ = _build_migrated_sqlite()
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("ALTER TABLE party DROP COLUMN default_order_reference"))
        with engine.connect() as conn:
            drift = find_schema_drift(
                conn,
                Base.metadata,
                alembic_targets=[(BACKEND_ROOT, "alembic_version")],
            )
            assert not drift.ok
            assert "party.default_order_reference" in drift.missing_columns
            assert not drift.alembic_mismatches
            assert "party.default_order_reference" in drift.format_report()
    finally:
        engine.dispose()


def test_verify_schema_catches_missing_table_and_stale_alembic_version() -> None:
    engine, _ = _build_migrated_sqlite()
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("DROP TABLE feedback"))
            conn.execute(sa.text("UPDATE alembic_version SET version_num = 'y3a4b5c6d713'"))
        with engine.connect() as conn:
            drift = find_schema_drift(
                conn,
                Base.metadata,
                alembic_targets=[(BACKEND_ROOT, "alembic_version")],
            )
            assert not drift.ok
            assert "feedback" in drift.missing_tables
            assert len(drift.alembic_mismatches) == 1
    finally:
        engine.dispose()


def test_verify_schema_checks_nullability_and_extra_not_null_columns() -> None:
    meta = sa.MetaData()
    sa.Table(
        "sample",
        meta,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("required_name", sa.String(64), nullable=False),
        sa.Column("optional_note", sa.String(64), nullable=True),
    )

    engine = sa.create_engine("sqlite://")
    try:
        # 1. Exact match + an extra nullable legacy column (allowed).
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "CREATE TABLE sample ("
                    "id INTEGER NOT NULL PRIMARY KEY, "
                    "required_name VARCHAR(64) NOT NULL, "
                    "optional_note VARCHAR(64), "
                    "legacy_summary VARCHAR(300))"
                )
            )
        with engine.connect() as conn:
            assert find_schema_drift(conn, meta).ok

        # 2. Nullability mismatch + extra NOT NULL column without default (blocked).
        with engine.begin() as conn:
            conn.execute(sa.text("DROP TABLE sample"))
            conn.execute(
                sa.text(
                    "CREATE TABLE sample ("
                    "id INTEGER NOT NULL PRIMARY KEY, "
                    "required_name VARCHAR(64), "
                    "optional_note VARCHAR(64) NOT NULL, "
                    "orphan_required VARCHAR(64) NOT NULL)"
                )
            )
        with engine.connect() as conn:
            drift = find_schema_drift(conn, meta)
            assert not drift.ok
            assert any("sample.required_name" in item for item in drift.nullability_mismatches)
            assert any("sample.optional_note" in item for item in drift.nullability_mismatches)
            assert "sample.orphan_required" in drift.unexpected_not_null_columns
    finally:
        engine.dispose()


def test_migration_fingerprint_ignores_docstrings_comments_formatting_and_downgrade() -> None:
    original = '''"""Original docstring with an em dash — and explanation."""

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "z4b5c6d7e814"
down_revision: str | Sequence[str] | None = "y3a4b5c6d713"


def upgrade() -> None:
    """Add column."""
    # Original comment.
    op.add_column(
        "party", sa.Column("default_buyer_reference", sa.String(length=128), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("party", "default_buyer_reference")
'''

    reformatted = '''"""Edited docstring with a colon: cleaned up by ruff."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "z4b5c6d7e814"
down_revision = "y3a4b5c6d713"


def upgrade():
    # Different comment and wrapped formatting.
    op.add_column(
        "party",
        sa.Column(
            "default_buyer_reference",
            sa.String(length=128),
            nullable=True,
        ),
    )


def downgrade() -> None:
    with op.batch_alter_table("party") as batch:
        batch.drop_column("default_buyer_reference")
'''

    rev1, fp1 = fingerprint_migration_source(original)
    rev2, fp2 = fingerprint_migration_source(reformatted)
    assert rev1 == "z4b5c6d7e814"
    assert rev2 == "z4b5c6d7e814"
    assert fp1 == fp2


def test_migration_immutability_catches_in_place_edit_and_deletion(tmp_path: Path) -> None:
    deployed_dir = tmp_path / "deployed"
    local_dir = tmp_path / "local"
    deployed_dir.mkdir()
    local_dir.mkdir()

    v1 = """revision: str = "rev_one"
down_revision = None
def upgrade() -> None:
    op.add_column("party", sa.Column("a", sa.String(64), nullable=True))
"""
    v2_original = """revision: str = "rev_two"
down_revision = "rev_one"
def upgrade() -> None:
    op.add_column("party", sa.Column("b", sa.String(64), nullable=True))
"""
    v2_mutated = """revision: str = "rev_two"
down_revision = "rev_one"
def upgrade() -> None:
    op.add_column("party", sa.Column("b", sa.String(64), nullable=True))
    op.add_column("party", sa.Column("c", sa.String(64), nullable=True))
"""
    v3_new = """revision: str = "rev_three"
down_revision = "rev_two"
def upgrade() -> None:
    op.add_column("party", sa.Column("c", sa.String(64), nullable=True))
"""

    (deployed_dir / "20261211_rev_one_init.py").write_text(v1, encoding="utf-8")
    (deployed_dir / "20261211_rev_two_part1.py").write_text(v2_original, encoding="utf-8")

    # Adding rev_three without touching rev_one or rev_two passes.
    (local_dir / "20261211_rev_one_init.py").write_text(v1, encoding="utf-8")
    (local_dir / "20261211_rev_two_part1.py").write_text(v2_original, encoding="utf-8")
    (local_dir / "20261211_rev_three_part2.py").write_text(v3_new, encoding="utf-8")

    deployed_fps = fingerprint_migrations_dir(deployed_dir)
    assert find_mutated_migrations(deployed_fps, fingerprint_migrations_dir(local_dir)) == []

    # Mutating rev_two in place (even under a renamed filename!) is caught.
    (local_dir / "20261211_rev_two_part1.py").unlink()
    (local_dir / "20261211_rev_two_expanded.py").write_text(v2_mutated, encoding="utf-8")
    violations = find_mutated_migrations(deployed_fps, fingerprint_migrations_dir(local_dir))
    assert len(violations) == 1
    assert "rev_two" in violations[0]

    # Deleting rev_one is also caught.
    (local_dir / "20261211_rev_one_init.py").unlink()
    violations = find_mutated_migrations(deployed_fps, fingerprint_migrations_dir(local_dir))
    assert len(violations) == 2
    assert any("rev_one" in item and "deleted" in item for item in violations)


def test_migration_fingerprint_rejects_duplicate_revisions(tmp_path: Path) -> None:
    script = 'revision = "dup123"\ndef upgrade() -> None:\n    pass\n'
    (tmp_path / "a.py").write_text(script, encoding="utf-8")
    (tmp_path / "b.py").write_text(script, encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate Alembic revision"):
        fingerprint_migrations_dir(tmp_path)


def test_verify_schema_cli_immutability_roundtrip(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    deployed_dir = tmp_path / "deployed"
    local_dir = tmp_path / "local"
    deployed_dir.mkdir()
    local_dir.mkdir()

    base = 'revision = "r1"\ndef upgrade():\n    op.add_column("t", sa.Column("a", sa.Integer))\n'
    (deployed_dir / "r1.py").write_text(base, encoding="utf-8")
    (local_dir / "r1.py").write_text(base, encoding="utf-8")

    assert main(["--fingerprint-migrations", str(deployed_dir)]) == 0
    captured = capsys.readouterr()
    deployed_json = tmp_path / "deployed.json"
    deployed_json.write_text(captured.out, encoding="utf-8")
    assert json.loads(captured.out).keys() == {"r1"}

    assert main(["--check-immutable", str(deployed_json), str(local_dir)]) == 0
    capsys.readouterr()

    # Mutate local r1 -> CLI returns exit code 1.
    (local_dir / "r1.py").write_text(
        'revision = "r1"\ndef upgrade():\n    op.add_column("t", sa.Column("b", sa.Integer))\n',
        encoding="utf-8",
    )
    assert main(["--check-immutable", str(deployed_json), str(local_dir)]) == 1
    err = capsys.readouterr().err
    assert "r1" in err
