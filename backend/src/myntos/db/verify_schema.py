"""Verify that a live database matches the ORM models and migration history.

Why this exists: ``alembic upgrade head`` exits 0 with no work done whenever
``alembic_version`` already records the target revision ID. If a previously
deployed migration is edited in place (reusing the same revision ID), or if a
service is restarted without running new migrations, ``alembic upgrade head``
and ``GET /api/v1/health`` both look green while live queries crash with
``UndefinedColumnError`` or ``UndefinedTableError``.

Two independent checks close that hole:

1. **Live schema parity** (:func:`find_schema_drift`): compares every table and
   column registered on ``Base.metadata`` (core + any installed plugins) against
   the actual live database schema in a single ``information_schema.columns``
   round-trip on PostgreSQL (or ``sa.inspect`` on SQLite), plus checks that
   every configured Alembic chain has a single head matching the live
   ``alembic_version*`` table.
2. **Applied migration immutability** (:func:`fingerprint_migrations_dir` /
   :func:`find_mutated_migrations`): fingerprints the executable AST of each
   migration's upgrade logic (ignoring comments, formatting, docstrings, type
   annotations, and ``downgrade()``) so deploy scripts and CI refuse edits to
   already-applied revisions before syncing code to production.

CLI usage::

    # Verify live DB schema (and optional Alembic head chains)
    python -m myntos.db.verify_schema --alembic-dir . --alembic-dir ../plugin:alembic_version_plugin

    # Emit JSON {revision: sha256} fingerprints for a migrations/versions directory
    python -m myntos.db.verify_schema --fingerprint-migrations migrations/versions

    # Compare deployed fingerprints (JSON file or '-' for stdin) against local versions
    python -m myntos.db.verify_schema --check-immutable deployed.json migrations/versions
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import hashlib
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from myntos import ext
from myntos.core.config import get_settings
from myntos.db.base import Base
from myntos.db.models import load_all_core_models
from myntos.db.session import is_pooled_database_url

_SAFE_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]*\Z")


@dataclass(frozen=True)
class LiveColumn:
    """Column nullability, default presence, and numeric precision/scale from a live DB."""

    nullable: bool
    has_default: bool
    numeric_precision: int | None = None
    numeric_scale: int | None = None


@dataclass(frozen=True)
class SchemaDrift:
    """Every runtime-breaking mismatch between ORM metadata and a live database."""

    table_count: int
    column_count: int
    missing_tables: tuple[str, ...] = ()
    missing_columns: tuple[str, ...] = ()
    nullability_mismatches: tuple[str, ...] = ()
    type_mismatches: tuple[str, ...] = ()
    unexpected_not_null_columns: tuple[str, ...] = ()
    alembic_mismatches: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not (
            self.missing_tables
            or self.missing_columns
            or self.nullability_mismatches
            or self.type_mismatches
            or self.unexpected_not_null_columns
            or self.alembic_mismatches
        )

    def format_report(self) -> str:
        if self.ok:
            return (
                f"Schema verified: {self.table_count} tables, "
                f"{self.column_count} columns match the live database."
            )
        lines = ["Live database schema does NOT match the current ORM models:"]
        if self.alembic_mismatches:
            lines.append("  Alembic version mismatches:")
            lines.extend(f"    - {item}" for item in self.alembic_mismatches)
        if self.missing_tables:
            lines.append("  Missing tables:")
            lines.extend(f"    - {name}" for name in self.missing_tables)
        if self.missing_columns:
            lines.append("  Missing columns:")
            lines.extend(f"    - {name}" for name in self.missing_columns)
        if self.nullability_mismatches:
            lines.append("  Nullability mismatches:")
            lines.extend(f"    - {item}" for item in self.nullability_mismatches)
        if self.type_mismatches:
            lines.append("  Numeric precision/scale mismatches (DB column narrower than model):")
            lines.extend(f"    - {item}" for item in self.type_mismatches)
        if self.unexpected_not_null_columns:
            lines.append("  Extra NOT NULL columns without default (would break INSERTs):")
            lines.extend(f"    - {item}" for item in self.unexpected_not_null_columns)
        lines.append(
            "Hint: Never edit an already-applied migration in place: create a new "
            "Alembic revision and run migrations before restarting the service."
        )
        return "\n".join(lines)


def fetch_live_columns(connection: Connection) -> dict[str, dict[str, LiveColumn]]:
    """Read live table/column metadata in one query on PostgreSQL or via inspect on SQLite."""
    live: dict[str, dict[str, LiveColumn]] = {}
    if connection.dialect.name == "postgresql":
        rows = connection.execute(
            sa.text(
                "SELECT table_name, column_name, is_nullable, column_default, "
                "data_type, numeric_precision, numeric_scale "
                "FROM information_schema.columns "
                "WHERE table_schema = current_schema()"
            )
        ).all()
        for (
            table_name,
            column_name,
            is_nullable,
            column_default,
            data_type,
            numeric_precision,
            numeric_scale,
        ) in rows:
            is_numeric = str(data_type or "").lower() in {"numeric", "decimal"}
            live.setdefault(str(table_name), {})[str(column_name)] = LiveColumn(
                nullable=(str(is_nullable).upper() == "YES"),
                has_default=(column_default is not None),
                numeric_precision=(
                    int(numeric_precision) if is_numeric and numeric_precision is not None else None
                ),
                numeric_scale=(
                    int(numeric_scale) if is_numeric and numeric_scale is not None else None
                ),
            )
        return live

    inspector = sa.inspect(connection)
    for table_name in inspector.get_table_names():
        table_cols: dict[str, LiveColumn] = {}
        for col in inspector.get_columns(table_name):
            col_type = col.get("type")
            precision: int | None = None
            scale: int | None = None
            if isinstance(col_type, sa.Numeric) and col_type.precision is not None:
                precision = int(col_type.precision)
                scale = int(col_type.scale) if col_type.scale is not None else 0
            table_cols[str(col["name"])] = LiveColumn(
                nullable=bool(col.get("nullable", True)),
                has_default=(col.get("default") is not None),
                numeric_precision=precision,
                numeric_scale=scale,
            )
        live[table_name] = table_cols
    return live


def _check_alembic_targets(
    connection: Connection,
    alembic_targets: Sequence[tuple[Path, str]],
) -> list[str]:
    mismatches: list[str] = []
    for alembic_dir, version_table in alembic_targets:
        if not _SAFE_IDENTIFIER.match(version_table):
            mismatches.append(f"{alembic_dir}: invalid version table name {version_table!r}")
            continue
        ini_path = alembic_dir / "alembic.ini"
        if not ini_path.is_file():
            mismatches.append(f"{alembic_dir}: missing alembic.ini")
            continue
        cfg = Config(str(ini_path))
        script_loc = cfg.get_main_option("script_location") or "migrations"
        script_path = Path(script_loc)
        if not script_path.is_absolute():
            script_path = (alembic_dir / script_path).resolve()
        cfg.set_main_option("script_location", str(script_path))
        script = ScriptDirectory.from_config(cfg)
        heads = list(script.get_heads())
        if len(heads) != 1:
            mismatches.append(
                f"{alembic_dir} ({version_table}): expected 1 Alembic head, found {heads}"
            )
            continue
        expected_head = heads[0]
        try:
            version_col: sa.ColumnClause[str] = sa.column("version_num", sa.String)
            version_stmt = sa.select(version_col).select_from(sa.table(version_table))
            # Isolate each probe in a SAVEPOINT when already in a transaction so
            # a missing/unreadable version table on PostgreSQL never aborts the
            # enclosing transaction for subsequent --alembic-dir chains or callers.
            if connection.in_transaction():
                with connection.begin_nested():
                    current_rows = connection.execute(version_stmt).scalars().all()
            else:
                current_rows = connection.execute(version_stmt).scalars().all()
        except Exception as exc:
            mismatches.append(
                f"{alembic_dir} ({version_table}): could not read version table "
                f"({type(exc).__name__})"
            )
            continue
        current = [str(row) for row in current_rows]
        if current != [expected_head]:
            mismatches.append(
                f"{alembic_dir} ({version_table}): live DB at {current or ['<empty>']}, "
                f"expected head {expected_head!r}"
            )
    return mismatches


def find_schema_drift(
    connection: Connection,
    metadata: sa.MetaData,
    *,
    alembic_targets: Sequence[tuple[Path, str]] = (),
) -> SchemaDrift:
    """Compare declared SQLAlchemy metadata (and Alembic heads) against ``connection``."""
    live = fetch_live_columns(connection)
    missing_tables: list[str] = []
    missing_columns: list[str] = []
    nullability_mismatches: list[str] = []
    type_mismatches: list[str] = []
    unexpected_not_null_columns: list[str] = []

    total_columns = 0
    for table_name, table in sorted(metadata.tables.items()):
        total_columns += len(table.columns)
        live_cols = live.get(table_name)
        if live_cols is None:
            missing_tables.append(table_name)
            continue

        declared_names: set[str] = set()
        for column in table.columns:
            declared_names.add(column.name)
            live_col = live_cols.get(column.name)
            if live_col is None:
                missing_columns.append(f"{table_name}.{column.name}")
                continue
            expected_nullable = bool(column.nullable)
            if expected_nullable != live_col.nullable:
                nullability_mismatches.append(
                    f"{table_name}.{column.name} "
                    f"(model nullable={expected_nullable}, db nullable={live_col.nullable})"
                )
            if isinstance(column.type, sa.Numeric) and column.type.precision is not None:
                model_p = int(column.type.precision)
                model_s = int(column.type.scale) if column.type.scale is not None else 0
                if live_col.numeric_precision is not None:
                    live_p = live_col.numeric_precision
                    live_s = live_col.numeric_scale or 0
                    if (
                        live_p < model_p
                        or live_s < model_s
                        or (live_p - live_s) < (model_p - model_s)
                    ):
                        type_mismatches.append(
                            f"{table_name}.{column.name} "
                            f"(model Numeric({model_p}, {model_s}), "
                            f"db Numeric({live_p}, {live_s}))"
                        )

        for live_col_name, live_col in sorted(live_cols.items()):
            if (
                live_col_name not in declared_names
                and not live_col.nullable
                and not live_col.has_default
            ):
                unexpected_not_null_columns.append(f"{table_name}.{live_col_name}")

    alembic_mismatches = _check_alembic_targets(connection, alembic_targets)

    return SchemaDrift(
        table_count=len(metadata.tables),
        column_count=total_columns,
        missing_tables=tuple(missing_tables),
        missing_columns=tuple(missing_columns),
        nullability_mismatches=tuple(nullability_mismatches),
        type_mismatches=tuple(type_mismatches),
        unexpected_not_null_columns=tuple(unexpected_not_null_columns),
        alembic_mismatches=tuple(alembic_mismatches),
    )


async def verify_async_connection(
    connection: AsyncConnection,
    *,
    alembic_targets: Sequence[tuple[Path, str]] = (),
    load_models: bool = True,
) -> SchemaDrift:
    """Run :func:`find_schema_drift` on an open async connection."""
    if load_models:
        load_all_core_models()
        ext.load_plugins()
    return await connection.run_sync(
        lambda sync_conn: find_schema_drift(
            sync_conn,
            Base.metadata,
            alembic_targets=alembic_targets,
        )
    )


# ---------------------------------------------------------------------------
# Applied-migration AST immutability fingerprinting
# ---------------------------------------------------------------------------


def _is_docstring_stmt(stmt: ast.stmt) -> bool:
    return (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, str)
    )


_TYPING_ONLY_MODULES = frozenset({"__future__", "typing", "typing_extensions", "collections.abc"})


def _is_typing_only_import(stmt: ast.stmt) -> bool:
    if isinstance(stmt, ast.ImportFrom):
        return stmt.module in _TYPING_ONLY_MODULES
    if isinstance(stmt, ast.Import):
        return all(alias.name in _TYPING_ONLY_MODULES for alias in stmt.names)
    return False


class _UpgradeNormalizer(ast.NodeTransformer):
    """Strip formatting-only syntax (docstrings, type annotations, ``downgrade``).

    Reformatting an old migration with ``ruff format`` or fixing a docstring
    typo does not change what ``upgrade()`` executes on a database; altering
    DDL, SQL backfills, helper functions, or ``down_revision`` does.
    """

    def visit_Module(self, node: ast.Module) -> ast.AST:
        body: list[ast.stmt] = []
        for idx, stmt in enumerate(node.body):
            if idx == 0 and _is_docstring_stmt(stmt):
                continue
            if _is_typing_only_import(stmt):
                continue
            if (
                isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef))
                and stmt.name == "downgrade"
            ):
                continue
            visited = self.visit(stmt)
            if isinstance(visited, ast.stmt):
                body.append(visited)
        return ast.Module(body=body, type_ignores=[])

    def _normalize_function(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef
    ) -> ast.FunctionDef | ast.AsyncFunctionDef:
        node.returns = None
        for arg in (
            *node.args.posonlyargs,
            *node.args.args,
            *node.args.kwonlyargs,
        ):
            arg.annotation = None
        if node.args.vararg is not None:
            node.args.vararg.annotation = None
        if node.args.kwarg is not None:
            node.args.kwarg.annotation = None
        new_body: list[ast.stmt] = []
        for idx, stmt in enumerate(node.body):
            if idx == 0 and _is_docstring_stmt(stmt):
                continue
            visited = self.visit(stmt)
            if isinstance(visited, ast.stmt):
                new_body.append(visited)
        node.body = new_body or [ast.Pass()]
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        return self._normalize_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        return self._normalize_function(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        new_body: list[ast.stmt] = []
        for idx, stmt in enumerate(node.body):
            if idx == 0 and _is_docstring_stmt(stmt):
                continue
            visited = self.visit(stmt)
            if isinstance(visited, ast.stmt):
                new_body.append(visited)
        node.body = new_body or [ast.Pass()]
        return node

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        # Normalize ``revision: str = "abc"`` and ``revision = "abc"`` identically.
        if node.value is None:
            return ast.Pass()
        visited_value = self.visit(node.value)
        if not isinstance(visited_value, ast.expr):
            return ast.Pass()
        return ast.Assign(targets=[node.target], value=visited_value)


def _extract_revision_id(tree: ast.Module) -> str | None:
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id == "revision"
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)
                ):
                    return stmt.value.value
        elif (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.target.id == "revision"
            and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str)
        ):
            return stmt.value.value
    return None


def fingerprint_migration_source(source: str) -> tuple[str | None, str]:
    """Return ``(revision_id, sha256)`` for one migration module's upgrade AST."""
    tree = ast.parse(source)
    revision_id = _extract_revision_id(tree)
    normalized = _UpgradeNormalizer().visit(tree)
    dumped = ast.dump(normalized, include_attributes=False)
    digest = hashlib.sha256(dumped.encode("utf-8")).hexdigest()
    return revision_id, digest


def fingerprint_migrations_dir(versions_dir: Path) -> dict[str, str]:
    """Return ``{revision_id: sha256}`` for every migration script in ``versions_dir``."""
    fingerprints: dict[str, str] = {}
    if not versions_dir.is_dir():
        return fingerprints
    for path in sorted(versions_dir.glob("*.py")):
        if path.name == "__init__.py":
            continue
        revision_id, digest = fingerprint_migration_source(path.read_text(encoding="utf-8"))
        if revision_id is None:
            continue
        if revision_id in fingerprints:
            raise ValueError(
                f"Duplicate Alembic revision {revision_id!r} found in {versions_dir} ({path.name})"
            )
        fingerprints[revision_id] = digest
    return fingerprints


def find_mutated_migrations(
    deployed: Mapping[str, str],
    local: Mapping[str, str],
) -> list[str]:
    """Report any already-deployed migration revision that was modified or deleted locally."""
    violations: list[str] = []
    for revision_id, deployed_digest in sorted(deployed.items()):
        local_digest = local.get(revision_id)
        if local_digest is None:
            violations.append(
                f"Revision {revision_id!r} is already deployed, but was deleted locally."
            )
        elif local_digest != deployed_digest:
            violations.append(
                f"Revision {revision_id!r} is already deployed, but its upgrade logic changed "
                f"locally (deployed={deployed_digest[:12]}, local={local_digest[:12]})."
            )
    return violations


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def _parse_alembic_arg(raw: str) -> tuple[Path, str]:
    if ":" in raw:
        dir_part, table_part = raw.rsplit(":", 1)
        return Path(dir_part).resolve(), table_part
    return Path(raw).resolve(), "alembic_version"


async def _run_live_check(alembic_targets: Sequence[tuple[Path, str]]) -> int:
    load_all_core_models()
    ext.load_plugins()
    url = get_settings().database_url
    connect_args: dict[str, object] = (
        {"statement_cache_size": 0}
        if not url.strip().lower().startswith("sqlite") and is_pooled_database_url(url)
        else {}
    )
    engine = create_async_engine(url, connect_args=connect_args)
    try:
        async with engine.connect() as conn:
            drift = await verify_async_connection(
                conn,
                alembic_targets=alembic_targets,
                load_models=False,
            )
    finally:
        await engine.dispose()

    stream = sys.stdout if drift.ok else sys.stderr
    print(drift.format_report(), file=stream)
    return 0 if drift.ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m myntos.db.verify_schema",
        description="Verify live DB schema parity and applied-migration immutability.",
    )
    parser.add_argument(
        "--alembic-dir",
        action="append",
        default=[],
        metavar="DIR[:VERSION_TABLE]",
        help="Also verify this Alembic directory has a single head matching VERSION_TABLE.",
    )
    parser.add_argument(
        "--fingerprint-migrations",
        metavar="VERSIONS_DIR",
        help="Print JSON {revision: sha256} fingerprints for VERSIONS_DIR and exit.",
    )
    parser.add_argument(
        "--check-immutable",
        nargs=2,
        metavar=("DEPLOYED_JSON", "LOCAL_VERSIONS_DIR"),
        help="Verify no revision in DEPLOYED_JSON ('-' for stdin) changed in LOCAL_VERSIONS_DIR.",
    )
    args = parser.parse_args(argv)

    if args.fingerprint_migrations is not None:
        fps = fingerprint_migrations_dir(Path(args.fingerprint_migrations))
        print(json.dumps(fps, sort_keys=True))
        return 0

    if args.check_immutable is not None:
        deployed_src, local_dir = args.check_immutable
        raw = (
            sys.stdin.read()
            if deployed_src == "-"
            else Path(deployed_src).read_text(encoding="utf-8")
        )
        deployed = json.loads(raw) if raw.strip() else {}
        if not isinstance(deployed, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in deployed.items()
        ):
            print(
                "error: deployed migration fingerprints must be a JSON object of string digests",
                file=sys.stderr,
            )
            return 2
        try:
            local = fingerprint_migrations_dir(Path(local_dir))
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        violations = find_mutated_migrations(deployed, local)
        if violations:
            print("ERROR: Already-deployed Alembic migration(s) were modified:", file=sys.stderr)
            for item in violations:
                print(f"  - {item}", file=sys.stderr)
            print(
                "Never edit an applied migration in place (alembic upgrade head will skip it!). "
                "Restore the deployed revision and add a new migration revision instead.",
                file=sys.stderr,
            )
            return 1
        print(
            f"Migration immutability OK: {len(deployed)} deployed revision(s) unchanged "
            f"({len(local)} total locally)."
        )
        return 0

    targets = [_parse_alembic_arg(raw) for raw in args.alembic_dir]
    return asyncio.run(_run_live_check(targets))


if __name__ == "__main__":
    raise SystemExit(main())
