"""Regression tests for Pass-2 audit of be-app-db-storage."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError

from myntos import ext
from myntos import main as main_module
from myntos.api.errors.handlers import validation_error_handler
from myntos.api.files import file_response
from myntos.api.v1 import client_errors
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import get_settings
from myntos.db.session import database_engine_kwargs
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.notifications import service as notifications_service
from myntos.domain.server_errors import recorder
from myntos.domain.status import service as status_service
from myntos.domain.webhooks import service as webhook_service
from myntos.integrations import peppol_sync, ztl_sync
from myntos.saft import jobs
from myntos.storage.r2 import host_header
from myntos.storage.sigv4 import EMPTY_PAYLOAD_HASH, canonical_query, canonical_request

# --- api/files.py security hardening --------------------------------------------


def test_file_response_blocks_content_type_override_and_control_char_extra_headers() -> None:
    """extra_headers must not override Content-Type or inject CRLF control chars."""
    resp = file_response(
        b"%PDF-1.7",
        media_type="application/pdf",
        filename="faktura.pdf",
        disposition="inline",
        extra_headers={
            "Content-Type": "text/html",
            "content-type": "image/svg+xml",
            "X-Bad-Value": "ok\r\nX-Injected: yes",
            "X-Bad\nKey": "1",
            "Cache-Control": "private, no-store",
        },
    )
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.headers["content-disposition"] == 'inline; filename="faktura.pdf"'
    assert resp.headers["cache-control"] == "private, no-store"
    assert "x-bad-value" not in resp.headers
    assert "x-injected" not in resp.headers
    assert "x-bad\nkey" not in resp.headers


@pytest.mark.parametrize(
    "active_mime",
    [
        "text/xsl",
        "application/xslt+xml",
        "application/mathml+xml",
        "application/rss+xml",
        "application/atom+xml",
        "application/rdf+xml; charset=utf-8",
    ],
)
def test_file_response_downgrades_xml_family_and_xsl_inline_to_attachment(
    active_mime: str,
) -> None:
    resp = file_response(
        b"<xml/>",
        media_type=active_mime,
        filename="feed.xml",
        disposition="inline",
    )
    assert resp.headers["content-disposition"].startswith("attachment; "), active_mime


# --- api/openapi.py contract accuracy -------------------------------------------


def test_openapi_omits_idempotency_key_on_multipart_only_routes() -> None:
    """Multipart-only upload routes reject Idempotency-Key (422) and must not advertise it."""
    schema = main_module.create_app().openapi()
    idemp_ref = "#/components/parameters/IdempotencyKey"

    multipart_routes_checked = 0
    for path, methods in schema["paths"].items():
        for method, op in methods.items():
            if method not in {"post", "put", "patch"} or not isinstance(op, dict):
                continue
            rb = op.get("requestBody")
            content = rb.get("content") if isinstance(rb, dict) else None
            if (
                isinstance(content, dict)
                and content
                and all(ct.lower().startswith("multipart/") for ct in content)
            ):
                multipart_routes_checked += 1
                refs = {p.get("$ref") for p in op.get("parameters", []) if isinstance(p, dict)}
                assert idemp_ref not in refs, f"{method.upper()} {path} advertised Idempotency-Key"

    assert multipart_routes_checked >= 20

    # Regular JSON write routes still advertise Idempotency-Key.
    parties_post = schema["paths"]["/api/v1/companies/{company_id}/parties"]["post"]
    parties_refs = {
        p.get("$ref") for p in parties_post.get("parameters", []) if isinstance(p, dict)
    }
    assert idemp_ref in parties_refs


def test_openapi_documents_mcp_with_agent_bearer_security() -> None:
    """GET and POST /api/v1/mcp authenticate exclusively with AgentBearer, not SessionCookie."""
    schema = main_module.create_app().openapi()
    for method in ("get", "post"):
        op = schema["paths"]["/api/v1/mcp"][method]
        assert op["security"] == [{"AgentBearer": []}]


# --- main.py lifespan cleanup, path regex anchors & SQLite URL normalization ----


async def test_lifespan_cleans_up_tasks_leader_lock_and_loop_handler_on_startup_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A mid-startup failure in lifespan must cancel spawned tasks, close lock, and restore loop."""
    loop = asyncio.get_running_loop()
    original_handler = loop.get_exception_handler()

    fake_lock = AsyncMock()
    spawned_tasks: list[asyncio.Task[object]] = []

    async def _fake_acquire(*, use_real_engine: bool) -> tuple[bool, object]:
        del use_real_engine
        return True, fake_lock

    async def _idle_loop(*_args: object, **_kwargs: object) -> None:
        await asyncio.sleep(60)

    def _resume_stub(*_args: object, **_kwargs: object) -> asyncio.Task[object]:
        t: asyncio.Task[object] = loop.create_task(_idle_loop())
        spawned_tasks.append(t)
        return t

    class _FailingPlugin(ext.BaseMyntosPlugin):
        name = "test-failing-startup"

        def start_lifespan_tasks(
            self, ctx: ext.PluginLifespanContext
        ) -> tuple[tuple[str, asyncio.Task[object], bool], ...]:
            del ctx
            raise RuntimeError("plugin startup boom")

    monkeypatch.setattr(main_module, "_acquire_background_leader_lock", _fake_acquire)
    monkeypatch.setattr(recorder, "store_regularly", _idle_loop)
    monkeypatch.setattr(recorder, "store_pending", AsyncMock())
    monkeypatch.setattr(main_module, "_purge_daily", _idle_loop)
    monkeypatch.setattr(jobs, "resume_in_background", _resume_stub)
    monkeypatch.setattr(peppol_sync, "sweep_regularly", _idle_loop)
    monkeypatch.setattr(ztl_sync, "sweep_regularly", _idle_loop)
    monkeypatch.setattr(koblinger_sync, "sweep_regularly", _idle_loop)
    monkeypatch.setattr(recurring_service, "sweep_regularly", _idle_loop)
    monkeypatch.setattr(mass_service, "sweep_regularly", _idle_loop)
    monkeypatch.setattr(notifications_service, "sweep_regularly", _idle_loop)
    monkeypatch.setattr(webhook_service, "sweep_regularly", _idle_loop)
    monkeypatch.setattr(status_service, "record_regularly", _idle_loop)
    monkeypatch.setattr(ext, "loaded_plugins", lambda: (_FailingPlugin(),))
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
    # Override import sessions so lifespan skips hitting the default Postgres engine.
    app.dependency_overrides[get_import_sessions] = lambda: _DummySession

    with pytest.raises(RuntimeError, match="plugin startup boom"):
        async with main_module.lifespan(app):
            pass  # pragma: no cover

    fake_lock.close.assert_awaited_once()
    assert all(task.done() for task in spawned_tasks)
    assert loop.get_exception_handler() is original_handler


def test_main_body_limit_regexes_reject_trailing_newline() -> None:
    """Body-limit regexes use \\Z so URL-decoded %0A never matches an elevated limit."""
    assert main_module._IMPORT_UPLOAD_PATH.match("/api/v1/companies/1/saft/innlesing")
    assert not main_module._IMPORT_UPLOAD_PATH.match("/api/v1/companies/1/saft/innlesing\n")
    assert main_module._SAFT_UPLOAD_PATHS.match("/api/v1/companies/1/inngaende-balanse/saft")
    assert not main_module._SAFT_UPLOAD_PATHS.match("/api/v1/companies/1/inngaende-balanse/saft\n")
    assert not main_module._MCP_PATH.match("/api/v1/mcp\n")
    assert not main_module._INBOUND_EMAIL_WEBHOOK_PATH.match("/api/v1/webhooks/inbound-email\n")
    assert not main_module._FEEDBACK_SCREENSHOT_PATH.match(
        "/api/v1/tilbakemeldinger/abc/skjermbilde\n"
    )
    assert not main_module._ADEMICO_WEBHOOK_PATH.match("/api/v1/webhooks/ademico\n")
    assert not main_module._ZTL_WEBHOOK_PATH.match("/api/v1/webhooks/ztl\n")
    assert not main_module._CONNECTOR_WEBHOOK_PATH.match("/api/v1/webhooks/koblinger/abc\n")


async def test_sqlite_url_normalization_handles_case_and_whitespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kwargs = database_engine_kwargs("  SQLite+aiosqlite:///./local.db  ")
    assert "pool_size" not in kwargs
    assert "max_overflow" not in kwargs
    assert "pool_timeout" not in kwargs

    monkeypatch.setenv("MYNTOS_BACKGROUND_TASKS", "auto")
    monkeypatch.setenv("DATABASE_URL", "  SQLite+aiosqlite:///./local.db  ")
    get_settings.cache_clear()
    monkeypatch.setattr(main_module, "_is_reload_process", lambda: False)
    try:
        run_sweeps, lock = await main_module._acquire_background_leader_lock(use_real_engine=True)
        assert run_sweeps is True
        assert lock is None
    finally:
        get_settings.cache_clear()


# --- api/errors/handlers.py 422 fallback hardening ------------------------------


async def test_validation_error_handler_handles_non_utf8_loc_and_unserializable_ctx() -> None:
    """Corrupt loc bytes or unserializable ctx values must return 422, never 500."""
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/login",
        "headers": [],
        "query_string": b"",
    }
    request = Request(scope)
    exc = RequestValidationError(
        errors=[
            {
                "type": "value_error",
                "loc": ("body", b"\xff\xfe"),
                "msg": "Bad payload",
                "input": b"\xff\xfe",
                "ctx": {"error": object(), "fn": lambda: 1},
            }
        ]
    )
    resp = await validation_error_handler(request, exc)
    assert resp.status_code == 422


# --- api/v1/client_errors.py multi-slash normalization --------------------------


def test_client_errors_collapses_repeated_slashes_in_page_and_frames() -> None:
    assert client_errors._sanitize_page("///faktura///42//") == "/faktura/{id}/"
    assert client_errors._sanitize_page("/faktura/42/") == "/faktura/{id}/"

    frames = client_errors._sanitize_frames(
        [
            {"file": "///_astro//app.ABCD1234.js", "line": 12, "function": "submit"},
            {"file": "/_astro/app.ABCD1234.js", "line": 12, "function": "bad@email.no"},
        ],
        page="/faktura/{id}/",
    )
    assert frames == [
        {"file": "/_astro/app.ABCD1234.js", "line": 12, "function": "submit", "code": None},
        {"file": "/_astro/app.ABCD1234.js", "line": 12, "function": "<anonymous>", "code": None},
    ]


# --- storage/r2.py & storage/sigv4.py -------------------------------------------


def test_host_header_brackets_ipv6_endpoints_matching_wire_host() -> None:
    for raw_url in ("http://[::1]:9000/b/k", "https://[::1]/b/k", "http://[::1]:80/b/k"):
        url = httpx.URL(raw_url)
        wire_host = httpx.Request("GET", raw_url).headers["host"]
        assert host_header(url) == wire_host


def test_sigv4_canonical_query_sorts_by_encoded_key_and_collapses_header_spaces() -> None:
    # Unencoded '!' (0x21) < '-' (0x2D), while percent-encoded '%21' (0x25) < '-' (0x2D);
    # unencoded '~' (0x7E) > 'z' (0x7A), while '!' encodes to '%21' < '0'.
    # Test a case where raw order differs from encoded order:
    # 'a!b' -> 'a%21b' ('%' = 0x25), 'a$b' -> 'a%24b', 'a-b' -> 'a-b' ('-' = 0x2D).
    # And 'a{b' ('{' = 0x7B > 'a' = 0x61) encodes to 'a%7Bb' ('%' = 0x25 < 'a' = 0x61).
    assert canonical_query({"aa": "1", "a{": "2"}) == "a%7B=2&aa=1"

    canon = canonical_request(
        method="PUT",
        path="/bucket/key",
        query="",
        headers={
            "content-type": "  text/plain;   charset=utf-8  ",
            "host": "example.com",
        },
        signed_headers=["content-type", "host"],
        content_hash=EMPTY_PAYLOAD_HASH,
    )
    assert "content-type:text/plain; charset=utf-8\n" in canon
