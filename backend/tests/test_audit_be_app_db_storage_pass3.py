"""Regression tests for Pass-3 audit of be-app-db-storage."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa

from myntos import main as main_module
from myntos.api.files import file_response
from myntos.core.config import get_settings
from myntos.db.verify_schema import _check_alembic_targets
from myntos.db.verify_schema import main as verify_schema_main

# --- db/verify_schema.py savepoint isolation & CLI validation -------------------


def _write_mini_alembic_dir(root: Path, *, revision: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    versions = root / "migrations" / "versions"
    versions.mkdir(parents=True, exist_ok=True)
    (root / "alembic.ini").write_text("[alembic]\nscript_location = migrations\n", encoding="utf-8")
    (root / "migrations" / "env.py").write_text("", encoding="utf-8")
    (versions / f"{revision}.py").write_text(
        f'revision = "{revision}"\ndown_revision = None\ndef upgrade() -> None:\n    pass\n',
        encoding="utf-8",
    )
    return root


def test_verify_schema_isolates_missing_version_table_in_savepoint(tmp_path: Path) -> None:
    """A missing version table in target 1 must use a savepoint and not abort target 2."""
    dir_missing = _write_mini_alembic_dir(tmp_path / "chain1", revision="rev_chain1")
    dir_valid = _write_mini_alembic_dir(tmp_path / "chain2", revision="rev_chain2")

    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as setup_conn:
            setup_conn.execute(
                sa.text("CREATE TABLE alembic_version_two (version_num VARCHAR(32) NOT NULL)")
            )
            setup_conn.execute(
                sa.text("INSERT INTO alembic_version_two (version_num) VALUES ('rev_chain2')")
            )

        with engine.connect() as real_conn:
            # Start an active transaction like fetch_live_columns() does on PostgreSQL.
            real_conn.execute(sa.text("SELECT 1"))
            assert real_conn.in_transaction()

            # Simulate PostgreSQL's strict aborted-transaction semantics: any failed
            # execute() outside a savepoint permanently poisons the transaction until rollback.
            savepoint_depth = 0
            tx_aborted = False

            class _PgStrictConnectionProxy:
                def in_transaction(self) -> bool:
                    return real_conn.in_transaction()

                def begin_nested(self) -> AbstractContextManager[Any]:
                    @contextmanager
                    def _sp() -> Any:
                        nonlocal savepoint_depth
                        savepoint_depth += 1
                        try:
                            with real_conn.begin_nested() as nested:
                                yield nested
                        finally:
                            savepoint_depth -= 1

                    return _sp()

                def execute(self, stmt: Any, *args: Any, **kwargs: Any) -> Any:
                    nonlocal tx_aborted
                    if tx_aborted:
                        raise RuntimeError(
                            "InFailedSQLTransactionError: current transaction is aborted"
                        )
                    try:
                        return real_conn.execute(stmt, *args, **kwargs)
                    except Exception:
                        if savepoint_depth == 0:
                            tx_aborted = True
                        raise

            proxy: Any = _PgStrictConnectionProxy()
            mismatches = _check_alembic_targets(
                proxy,
                [
                    (dir_missing, "alembic_version_missing"),
                    (dir_valid, "alembic_version_two"),
                ],
            )
            assert len(mismatches) == 1
            assert "alembic_version_missing" in mismatches[0]
            assert not tx_aborted
            # Subsequent queries on the enclosing connection still succeed.
            assert proxy.execute(sa.text("SELECT 1")).scalar() == 1
    finally:
        engine.dispose()


def test_verify_schema_cli_rejects_non_string_fingerprint_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    deployed_json = tmp_path / "deployed.json"
    deployed_json.write_text(json.dumps({"rev_a": 12345}), encoding="utf-8")
    versions_dir = tmp_path / "versions"
    versions_dir.mkdir()

    assert verify_schema_main(["--check-immutable", str(deployed_json), str(versions_dir)]) == 2
    assert "string digests" in capsys.readouterr().err


# --- main.py leader lock cancellation cleanup & log level guard -----------------


async def test_acquire_background_leader_lock_cleans_up_on_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancelling startup while awaiting the advisory lock must close conn and dispose engine."""
    monkeypatch.setenv("MYNTOS_BACKGROUND_TASKS", "auto")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://user:pass@db.internal:5432/myntos")
    get_settings.cache_clear()
    monkeypatch.setattr(main_module, "_is_reload_process", lambda: False)

    fake_conn = AsyncMock()
    fake_conn.execution_options = AsyncMock(return_value=fake_conn)
    fake_conn.scalar = AsyncMock(side_effect=asyncio.CancelledError())
    fake_conn.close = AsyncMock()

    fake_engine = AsyncMock()
    fake_engine.connect = AsyncMock(return_value=fake_conn)
    fake_engine.dispose = AsyncMock()

    monkeypatch.setattr(main_module, "create_async_engine", lambda *_a, **_kw: fake_engine)

    try:
        with pytest.raises(asyncio.CancelledError):
            await main_module._acquire_background_leader_lock(use_real_engine=True)
    finally:
        get_settings.cache_clear()

    fake_conn.close.assert_awaited_once()
    fake_engine.dispose.assert_awaited_once()


def test_log_our_own_falls_back_to_info_for_non_integer_logging_attributes() -> None:
    """Settings like LOG_LEVEL=basic_format must not crash create_app() with TypeError."""
    logger_name = "myntos_pass3_log_level_test"
    test_logger = logging.getLogger(logger_name)
    original_handlers = list(test_logger.handlers)
    original_level = test_logger.level
    try:
        main_module._log_our_own("basic_format", extra_loggers=(logger_name,))
        assert test_logger.level == logging.INFO
        own_handler = next(
            h for h in test_logger.handlers if isinstance(h, main_module._MyntosStreamHandler)
        )
        assert own_handler.level == logging.INFO
    finally:
        test_logger.handlers[:] = original_handlers
        test_logger.setLevel(original_level)


# --- api/files.py ASCII header & padded protected header hardening --------------


def test_file_response_rejects_non_ascii_media_type_and_padded_extra_headers() -> None:
    """Non-ASCII media types/headers and padded protected headers must not crash or bypass."""
    resp = file_response(
        b"%PDF-1.7",
        media_type="application/pdf; name=\u2603",
        filename="faktura.pdf",
        disposition="inline",
        extra_headers={
            " Content-Security-Policy ": "default-src *",
            " Content-Type": "text/html",
            "X-Unicode-Value": "verdi-\u2603",
            "X-Unicode-Key-\u00e5": "ok",
            "Cache-Control": "private, no-store",
        },
    )
    assert resp.media_type == "application/octet-stream"
    assert resp.headers["content-type"] == "application/octet-stream"
    assert resp.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert resp.headers["cache-control"] == "private, no-store"
    assert "x-unicode-value" not in resp.headers
    assert all(k.isascii() and v.isascii() for k, v in resp.headers.items())
