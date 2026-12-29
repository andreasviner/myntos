"""Regression tests for Pass-4 audit of be-app-db-storage."""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, Request

from myntos import ext
from myntos import main as main_module
from myntos.api.errors.handlers import approval_held_handler
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.approvals import ApprovalHeld
from myntos.core import i18n
from myntos.core.config import get_settings
from myntos.domain.server_errors import recorder

# --- ext.py plugin priority precedence & disables_ki_backend --------------------


async def test_ext_single_winner_dispatchers_prefer_higher_priority_plugin() -> None:
    """Higher-priority plugins override lower-priority base plugins across all dispatchers."""
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    today = date(2026, 6, 1)
    dummy_db: Any = object()
    dummy_storage: Any = object()
    calls: list[str] = []

    base_window = ext.OperatorKiAnalysisWindow(
        total=1, by_kind={}, by_status={}, tokens_total=10, tokens_charged=10
    )
    override_window = ext.OperatorKiAnalysisWindow(
        total=9, by_kind={}, by_status={}, tokens_total=90, tokens_charged=90
    )

    class _BasePlugin(ext.BaseMyntosPlugin):
        name = "test-base"
        priority = 0

        async def analyze_mottak_document(
            self, db: Any, storage: Any, *, company_id: int, mail_id: int, level: str | None = None
        ) -> bool:
            del db, storage, company_id, mail_id, level
            calls.append("base")
            return True

        def invoice_drafting_config(self) -> tuple[bool, int] | None:
            return (True, 1000)

        def interpret_mail_pdf(
            self, text: str, *, today: date, title: str, own_orgnr: str | None
        ) -> ext.MailPdfReading | None:
            del text, today, title, own_orgnr
            return ext.MailPdfReading(seller_name="Base Seller")

        async def classify_autopost_line(
            self, db: Any, company_id: int, *, system: str, prompt: str, max_tokens: int
        ) -> str | None:
            del db, company_id, system, prompt, max_tokens
            return "base-line"

        async def complete_structured_extraction(
            self, db: Any, company_id: int, *, system: str, prompt: str, max_tokens: int = 2400
        ) -> str | None:
            del db, company_id, system, prompt, max_tokens
            return "base-extract"

        async def operator_tier_counts(
            self, db: Any, *, active_companies: int, now: datetime
        ) -> tuple[ext.OperatorTierCount, ...] | None:
            del db, active_companies, now
            return (ext.OperatorTierCount(code="base", name="Base", companies=1, canceling=0),)

        async def operator_ki_analysis_stats(
            self, db: Any, *, now: datetime
        ) -> ext.OperatorKiAnalysisSnapshot | None:
            del db, now
            return ext.OperatorKiAnalysisSnapshot(
                last_24h=base_window,
                last_7d=base_window,
                last_30d=base_window,
                tokens_total=10,
                tokens_charged=10,
                failures_by_code={},
                dropped_paragraphs=0,
                dyp_reports=0,
                revisor_reports=0,
            )

    class _OverridePlugin(ext.BaseMyntosPlugin):
        name = "test-override"
        priority = 50

        async def analyze_mottak_document(
            self, db: Any, storage: Any, *, company_id: int, mail_id: int, level: str | None = None
        ) -> bool:
            del db, storage, company_id, mail_id, level
            calls.append("override")
            return True

        def invoice_drafting_config(self) -> tuple[bool, int] | None:
            return (True, 4000)

        def interpret_mail_pdf(
            self, text: str, *, today: date, title: str, own_orgnr: str | None
        ) -> ext.MailPdfReading | None:
            del text, today, title, own_orgnr
            return ext.MailPdfReading(seller_name="Override Seller")

        async def classify_autopost_line(
            self, db: Any, company_id: int, *, system: str, prompt: str, max_tokens: int
        ) -> str | None:
            del db, company_id, system, prompt, max_tokens
            return "override-line"

        async def complete_structured_extraction(
            self, db: Any, company_id: int, *, system: str, prompt: str, max_tokens: int = 2400
        ) -> str | None:
            del db, company_id, system, prompt, max_tokens
            return "override-extract"

        async def operator_tier_counts(
            self, db: Any, *, active_companies: int, now: datetime
        ) -> tuple[ext.OperatorTierCount, ...] | None:
            del db, active_companies, now
            return (
                ext.OperatorTierCount(code="override", name="Override", companies=5, canceling=0),
            )

        async def operator_ki_analysis_stats(
            self, db: Any, *, now: datetime
        ) -> ext.OperatorKiAnalysisSnapshot | None:
            del db, now
            return ext.OperatorKiAnalysisSnapshot(
                last_24h=override_window,
                last_7d=override_window,
                last_30d=override_window,
                tokens_total=90,
                tokens_charged=90,
                failures_by_code={},
                dropped_paragraphs=0,
                dyp_reports=0,
                revisor_reports=0,
            )

    class _PassthroughPlugin(ext.BaseMyntosPlugin):
        name = "test-passthrough"
        priority = 100

    ext.clear_plugins()
    try:
        ext.register_plugin(_BasePlugin())
        ext.register_plugin(_OverridePlugin())
        ext.register_plugin(_PassthroughPlugin())

        assert (
            await ext.analyze_mottak_document(dummy_db, dummy_storage, company_id=1, mail_id=2)
            is True
        )
        assert calls == ["override"]
        assert ext.invoice_drafting_config() == (True, 4000)
        reading = ext.interpret_mail_pdf("txt", today=today, title="t", own_orgnr=None)
        assert reading is not None and reading.seller_name == "Override Seller"
        assert (
            await ext.classify_autopost_line(dummy_db, 1, system="s", prompt="p") == "override-line"
        )
        assert (
            await ext.complete_structured_extraction(dummy_db, 1, system="s", prompt="p")
            == "override-extract"
        )
        tiers = await ext.operator_tier_counts(dummy_db, active_companies=5, now=now)
        assert [t.code for t in tiers] == ["override"]
        stats = await ext.operator_ki_analysis_stats(dummy_db, now=now)
        assert stats.tokens_total == 90
    finally:
        ext.clear_plugins()


async def test_ext_has_custom_ki_backend_respects_disables_ki_backend_flag() -> None:
    """When any plugin sets disables_ki_backend=True, has_custom_ki_backend returns False."""
    called = False

    class _CustomBackendPlugin(ext.BaseMyntosPlugin):
        name = "test-custom-backend"
        priority = 0

        async def has_custom_ki_backend(self, db: Any, company_id: int) -> bool:
            del db, company_id
            nonlocal called
            called = True
            return True

    class _DisableBackendPlugin(ext.BaseMyntosPlugin):
        name = "test-disable-backend"
        priority = 50
        disables_ki_backend = True

    dummy_db: Any = object()
    ext.clear_plugins()
    try:
        ext.register_plugin(_CustomBackendPlugin())
        assert await ext.has_custom_ki_backend(dummy_db, 1) is True
        assert called is True

        called = False
        ext.register_plugin(_DisableBackendPlugin())
        assert await ext.has_custom_ki_backend(dummy_db, 1) is False
        assert called is False
    finally:
        ext.clear_plugins()


def test_ext_load_and_register_plugin_rollback_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing entry point or plugin hook must not leave partial plugins or latch discovery."""

    class _GoodPlugin(ext.BaseMyntosPlugin):
        name = "test-good"

    class _BrokenRegisterPlugin(ext.BaseMyntosPlugin):
        name = "test-broken-register"

        def register_models(self) -> None:
            raise RuntimeError("broken models")

    class _FakeEP:
        def __init__(self, name: str, loader: Any) -> None:
            self.name = name
            self._loader = loader

        def load(self) -> Any:
            return self._loader

    ext.clear_plugins()
    try:
        # 1. register_plugin rolls back on register_models failure.
        with pytest.raises(RuntimeError, match="broken models"):
            ext.register_plugin(_BrokenRegisterPlugin())
        assert ext.loaded_plugins() == ()

        # 2. load_plugins rolls back both _plugins and _discovered on partial failure.
        ext.clear_plugins()
        broken_eps = [
            _FakeEP("a-good", _GoodPlugin),
            _FakeEP("b-bad", lambda: "not-a-plugin"),
        ]
        monkeypatch.setattr(importlib.metadata, "entry_points", lambda *, group: broken_eps)

        with pytest.raises(TypeError, match="did not resolve to a MyntosPlugin"):
            ext.load_plugins()

        # Calling load_plugins() again must re-attempt discovery rather than returning
        # the half-loaded _GoodPlugin from the failed attempt.
        with pytest.raises(TypeError, match="did not resolve to a MyntosPlugin"):
            ext.load_plugins()

        # Once the bad entry point is fixed, discovery succeeds cleanly.
        monkeypatch.setattr(
            importlib.metadata,
            "entry_points",
            lambda *, group: [_FakeEP("a-good", _GoodPlugin)],
        )
        loaded = ext.load_plugins()
        assert [p.name for p in loaded] == ["test-good"]
    finally:
        ext.clear_plugins()


# --- main.py non-leader disposal & cancelled shutdown handler restore -----------


async def test_acquire_background_leader_lock_disposes_engine_if_non_leader_close_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-leader lock cleanup must dispose lock_engine even if conn.close fails."""
    monkeypatch.setenv("MYNTOS_BACKGROUND_TASKS", "auto")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://user:pass@db.internal:5432/myntos")
    get_settings.cache_clear()
    monkeypatch.setattr(main_module, "_is_reload_process", lambda: False)

    fake_conn = AsyncMock()
    fake_conn.execution_options = AsyncMock(return_value=fake_conn)
    fake_conn.scalar = AsyncMock(return_value=False)
    fake_conn.close = AsyncMock(side_effect=RuntimeError("close failed"))

    fake_engine = AsyncMock()
    fake_engine.connect = AsyncMock(return_value=fake_conn)
    fake_engine.dispose = AsyncMock()

    monkeypatch.setattr(main_module, "create_async_engine", lambda *_a, **_kw: fake_engine)

    try:
        run_sweeps, lock = await main_module._acquire_background_leader_lock(use_real_engine=True)
        assert run_sweeps is False
        assert lock is None
    finally:
        get_settings.cache_clear()

    fake_conn.close.assert_awaited_once()
    fake_engine.dispose.assert_awaited_once()


async def test_lifespan_restores_loop_exception_handler_when_shutdown_is_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even if cancellation interrupts shutdown awaits, the original loop handler is restored."""
    loop = asyncio.get_running_loop()
    original_handler = loop.get_exception_handler()

    async def _fake_acquire(*, use_real_engine: bool) -> tuple[bool, object]:
        del use_real_engine
        return False, None

    async def _idle_loop(*_args: object, **_kwargs: object) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(main_module, "_acquire_background_leader_lock", _fake_acquire)
    monkeypatch.setattr(recorder, "store_regularly", _idle_loop)
    monkeypatch.setattr(
        recorder,
        "store_pending",
        AsyncMock(side_effect=asyncio.CancelledError()),
    )
    monkeypatch.setattr(main_module, "close_cached_stores", AsyncMock())
    monkeypatch.setattr(main_module, "dispose_engine", AsyncMock())

    class _DummySession:
        async def __aenter__(self) -> _DummySession:
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def execute(self, _stmt: object) -> None:
            return None

    app = FastAPI()
    app.dependency_overrides[get_import_sessions] = lambda: _DummySession

    with pytest.raises(asyncio.CancelledError):
        async with main_module.lifespan(app):
            assert loop.get_exception_handler() is not original_handler

    assert loop.get_exception_handler() is original_handler


# --- Brand-aware approval_held_handler & OpenAPI ApprovalPendingResponse --------


async def test_approval_held_handler_and_openapi_use_active_brand_name() -> None:
    """202 approval_pending detail and OpenAPI schema example honor ext.brand().name."""

    class _CustomBrandPlugin(ext.BaseMyntosPlugin):
        name = "test-custom-brand"
        priority = 50

        def brand_config(self) -> ext.BrandConfig:
            return ext.BrandConfig(
                name="Acme Books",
                legal_entity="Acme Books AS",
                website_url="https://acme.example",
                public_api_url="https://api.acme.example",
            )

    req = Request({"type": "http", "method": "POST", "path": "/api/v1/companies/1/parties"})
    stub_approval: Any = SimpleNamespace(
        id=7,
        company_id=1,
        expires_at=datetime(2026, 12, 31, 12, 0, tzinfo=UTC),
    )
    exc = ApprovalHeld(stub_approval)

    ext.clear_plugins()
    try:
        # Default brand preserves Myntos wording in both Norwegian and English.
        tok = i18n._current_lang.set("nb")
        try:
            default_nb = json.loads(bytes((await approval_held_handler(req, exc)).body))
        finally:
            i18n._current_lang.reset(tok)
        assert "Godkjenning i Myntos." in default_nb["detail"]

        tok = i18n._current_lang.set("en")
        try:
            default_en = json.loads(bytes((await approval_held_handler(req, exc)).body))
        finally:
            i18n._current_lang.reset(tok)
        assert "Approvals in Myntos." in default_en["detail"]

        # Brand override replaces Myntos in both runtime 202 detail and OpenAPI example.
        ext.register_plugin(_CustomBrandPlugin())
        tok = i18n._current_lang.set("nb")
        try:
            branded_nb = json.loads(bytes((await approval_held_handler(req, exc)).body))
        finally:
            i18n._current_lang.reset(tok)
        assert "Godkjenning i Acme Books." in branded_nb["detail"]
        assert "Myntos" not in branded_nb["detail"]

        tok = i18n._current_lang.set("en")
        try:
            branded_en = json.loads(bytes((await approval_held_handler(req, exc)).body))
        finally:
            i18n._current_lang.reset(tok)
        assert "Approvals in Acme Books." in branded_en["detail"]
        assert "Myntos" not in branded_en["detail"]

        schema = main_module.create_app().openapi()
        example = schema["components"]["schemas"]["ApprovalPendingResponse"]["example"]
        assert "Godkjenning i Acme Books." in example["detail"]
        assert "Myntos" not in example["detail"]
    finally:
        ext.clear_plugins()
