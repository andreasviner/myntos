"""Per-company custom AI backend: CRUD, encryption, SSRF, connection test, and runtime routing."""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.v1 import ki_backend as ki_backend_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import get_settings
from myntos.domain.ki import backend as ki_backend
from myntos.domain.ki import service as ki_service
from myntos.domain.ki.models import KiCustomBackend, KiWeeklyUsage
from myntos.integrations import loynd
from tests.conftest import PASSWORD, agent_header, register, write
from tests.test_cashflow_api import create_company
from tests.test_ki_levels import FREE_MODEL, _answer, install_wire


@pytest.fixture
def backend_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("KI_BACKEND_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _create_books(client: TestClient, *, orgnr: str = "910000004", name: str = "Fjord AS") -> int:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=orgnr, name=name)
    return int(company["id"])


def _openai_ok(
    text: str, *, model: str = "qwen2.5:14b", prompt_tokens: int = 100
) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-custom",
            "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}}],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": 12,
                "total_tokens": prompt_tokens + 12,
            },
        },
    )


# --- URL resolution & SSRF validation ------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://api.loynd.no", "https://api.loynd.no/v1/chat/completions"),
        ("https://api.loynd.no/", "https://api.loynd.no/v1/chat/completions"),
        ("https://api.loynd.no/v1", "https://api.loynd.no/v1/chat/completions"),
        ("https://openrouter.ai/api/v1", "https://openrouter.ai/api/v1/chat/completions"),
        (
            "https://generativelanguage.googleapis.com/v1beta/openai",
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        ),
        (
            "https://ki.mittselskap.no/v1/chat/completions",
            "https://ki.mittselskap.no/v1/chat/completions",
        ),
    ],
)
def test_resolve_chat_completions_url_handles_common_shapes(raw: str, expected: str) -> None:
    assert ki_backend.resolve_chat_completions_url(raw) == expected


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://ki.mittselskap.no",
        "https://localhost:11434",
        "https://127.0.0.1:8000",
        "https://192.168.1.50",
        "https://10.0.0.5",
        "https://169.254.169.254",
        "https://100.64.0.1",
        "https://user:pass@ki.mittselskap.no",
        "https://ki.mittselskap.no/?token=abc",
        "https://internal",
    ],
)
def test_put_rejects_insecure_and_ssrf_urls(
    client: TestClient, backend_key: str, bad_url: str
) -> None:
    del backend_key
    company_id = _create_books(client)
    res = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": False,
            "provider": "custom",
            "base_url": bad_url,
            "medium_model": "qwen2.5:14b",
        },
    )
    assert res.status_code == 422, res.text
    assert res.json()["code"] == "invalid_ki_backend_url"


# --- Permissions, agent key closure & fail-closed encryption -------------------------


def test_agent_key_is_blocked_from_all_custom_backend_routes(
    client: TestClient, backend_key: str
) -> None:
    del backend_key
    company_id = _create_books(client)
    headers = agent_header(client, company_id)

    for method, suffix in (
        ("GET", ""),
        ("PUT", ""),
        ("POST", "/test"),
        ("DELETE", ""),
    ):
        res = write(
            client,
            method,
            f"/api/v1/companies/{company_id}/ki/backend{suffix}",
            json={},
            headers=headers,
        )
        assert res.status_code == 403, f"{method} {suffix}: {res.text}"
        assert res.json()["code"] == "not_for_agent_keys"


def test_saving_secret_fails_closed_without_encryption_key(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in (
        "KI_BACKEND_ENCRYPTION_KEY",
        "WEBHOOK_ENCRYPTION_KEY",
        "TOTP_ENCRYPTION_KEY",
        "GOVERNMENT_TOKEN_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    get_settings.cache_clear()
    try:
        company_id = _create_books(client)
        status_res = client.get(f"/api/v1/companies/{company_id}/ki/backend")
        assert status_res.status_code == 200
        assert status_res.json()["available"] is False

        res = write(
            client,
            "PUT",
            f"/api/v1/companies/{company_id}/ki/backend",
            json={
                "enabled": False,
                "provider": "loynd",
                "api_key": "loynd_sk_secret_value_1234",
                "medium_model": "medium",
            },
        )
        assert res.status_code == 503
        assert res.json()["code"] == "ki_backend_not_available"
    finally:
        get_settings.cache_clear()


# --- Validation, privacy consent & encrypted storage ---------------------------------


def test_loynd_preset_consent_encryption_and_secret_preservation(
    client: TestClient, backend_key: str
) -> None:
    del backend_key
    company_id = _create_books(client)
    raw_key = "loynd_sk_my_very_secret_key_9988"

    # Enabling without privacy_acknowledged is refused.
    no_consent = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": True,
            "provider": "loynd",
            "api_key": raw_key,
            "medium_model": "medium",
            "smart_model": "high",
            "privacy_acknowledged": False,
        },
    )
    assert no_consent.status_code == 422
    assert no_consent.json()["code"] == "ki_backend_privacy_consent_required"

    # Enabling Løynd against api.loynd.no without a key is refused.
    no_key = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": True,
            "provider": "loynd",
            "medium_model": "medium",
            "privacy_acknowledged": True,
        },
    )
    assert no_key.status_code == 422
    assert no_key.json()["code"] == "invalid_ki_backend_config"

    # Save with Løynd preset: base_url defaults to https://api.loynd.no.
    saved = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": True,
            "provider": "loynd",
            "api_key": raw_key,
            "medium_model": "medium",
            "smart_model": "high",
            "extra_body": {"temperature": 0.1},
            "extra_headers": {"X-Custom-Tenant": "secret-header-token"},
            "timeout_seconds": 90,
            "privacy_acknowledged": True,
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["enabled"] is True
    assert body["provider"] == "loynd"
    assert body["base_url"] == "https://api.loynd.no"
    assert body["has_api_key"] is True
    assert body["api_key_hint"] == "loynd_…9988"
    assert raw_key not in saved.text
    assert "secret-header-token" not in saved.text
    assert body["extra_header_names"] == ["X-Custom-Tenant"]
    assert body["resolved_urls"] == {
        "medium": "https://api.loynd.no/v1/chat/completions",
        "thinking": "https://api.loynd.no/v1/chat/completions",
    }

    # Updating only the model name preserves the encrypted API key & headers and
    # does not require re-sending privacy_acknowledged while URLs are unchanged.
    updated = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": True,
            "provider": "loynd",
            "base_url": "https://api.loynd.no",
            "medium_model": "mistral-medium-latest",
            "smart_model": "high",
            "extra_body": {"temperature": 0.1},
            "privacy_acknowledged": False,
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["has_api_key"] is True
    assert updated.json()["api_key_hint"] == "loynd_…9988"
    assert updated.json()["extra_header_names"] == ["X-Custom-Tenant"]

    # Changing the URL while enabled requires fresh privacy_acknowledged.
    url_changed = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": True,
            "provider": "custom",
            "base_url": "https://ki.mittselskap.no",
            "medium_model": "qwen2.5:14b",
            "privacy_acknowledged": False,
        },
    )
    assert url_changed.status_code == 422
    assert url_changed.json()["code"] == "ki_backend_privacy_consent_required"

    # Clearing keys and headers works cleanly.
    cleared = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": False,
            "provider": "custom",
            "base_url": "https://ki.mittselskap.no",
            "clear_api_key": True,
            "clear_extra_headers": True,
            "medium_model": "qwen2.5:14b",
        },
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["has_api_key"] is False
    assert cleared.json()["api_key_hint"] is None
    assert cleared.json()["extra_header_names"] == []


def test_forbidden_extra_body_and_headers_are_rejected(
    client: TestClient, backend_key: str
) -> None:
    del backend_key
    company_id = _create_books(client)

    bad_body = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": False,
            "provider": "custom",
            "base_url": "https://ki.mittselskap.no",
            "medium_model": "qwen2.5:14b",
            "extra_body": {"messages": [{"role": "user", "content": "hijack"}]},
        },
    )
    assert bad_body.status_code == 422
    assert bad_body.json()["code"] == "invalid_ki_backend_config"

    bad_header = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": False,
            "provider": "custom",
            "base_url": "https://ki.mittselskap.no",
            "medium_model": "qwen2.5:14b",
            "extra_headers": {"Host": "evil.example"},
        },
    )
    assert bad_header.status_code == 422
    assert bad_header.json()["code"] == "invalid_ki_backend_config"


# --- Runtime routing, quota bypass, per-tier URLs & graceful fallback ----------------


def test_custom_backend_unlocks_medium_and_smart_without_plan_or_loynd_key(
    client: TestClient, backend_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    del backend_key
    # Built-in Løynd is completely unconfigured.
    monkeypatch.delenv("LOYND_KEY", raising=False)
    get_settings.cache_clear()

    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("authorization"),
                "cf": request.headers.get("cf-access-client-id"),
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        model = seen[-1]["body"]["model"]
        return _openai_ok(f"Svar fra egen modell ({model})", model=model)

    monkeypatch.setattr(ki_backend, "_default_transport", lambda: httpx.MockTransport(handler))

    company_id = _create_books(client)
    saved = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": True,
            "provider": "custom",
            "base_url": "https://ki-medium.mittselskap.no/v1",
            "api_key": "sk-medium-shared-key",
            "medium_model": "qwen2.5:14b",
            "smart_model": "qwen3:32b",
            "smart_base_url": "https://ki-smart.mittselskap.no",
            "smart_api_key": "sk-smart-dedicated-key",
            "extra_body": {"temperature": None, "reasoning_effort": "medium"},
            "extra_headers": {"CF-Access-Client-Id": "cf-id-123"},
            "privacy_acknowledged": True,
        },
    )
    assert saved.status_code == 200, saved.text

    # GET /ki reports Medium & Smart available without any Myntos KI subscription.
    ki_res = client.get(f"/api/v1/companies/{company_id}/ki")
    assert ki_res.status_code == 200, ki_res.text
    ki_body = ki_res.json()
    assert ki_body["model_available"] is True
    assert ki_body["custom_backend"] == {
        "enabled": True,
        "provider": "custom",
        "levels": ["medium", "thinking"],
    }
    levels = {row["level"]: row["available"] for row in ki_body["levels"]}
    assert levels == {"free": False, "medium": True, "thinking": True, "ultra": False}

    # Chat at Medium routes to ki-medium with shared key; temperature stripped, no Løynd "search".
    thread = write(client, "POST", f"/api/v1/companies/{company_id}/ki/samtaler", json={}).json()
    m_turn = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/ki/samtaler/{thread['id']}/meldinger",
        json={"content": "Hva er resultatet i år?", "level": "medium"},
    )
    assert m_turn.status_code == 200, m_turn.text
    assert m_turn.json()["ki_level"] == "medium"
    assert m_turn.json()["notices"] == []
    assert "qwen2.5:14b" in m_turn.json()["assistant_message"]["content"]

    assert seen[0]["url"] == "https://ki-medium.mittselskap.no/v1/chat/completions"
    assert seen[0]["auth"] == "Bearer sk-medium-shared-key"
    assert seen[0]["cf"] == "cf-id-123"
    assert "temperature" not in seen[0]["body"]
    assert "search" not in seen[0]["body"]
    assert seen[0]["body"]["reasoning_effort"] == "medium"

    # Chat at Smart routes to dedicated Smart URL with Smart key.
    s_turn = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/ki/samtaler/{thread['id']}/meldinger",
        json={"content": "Analyser kostnadene våre.", "level": "thinking"},
    )
    assert s_turn.status_code == 200, s_turn.text
    assert s_turn.json()["ki_level"] == "thinking"
    assert seen[1]["url"] == "https://ki-smart.mittselskap.no/v1/chat/completions"
    assert seen[1]["auth"] == "Bearer sk-smart-dedicated-key"
    assert seen[1]["body"]["model"] == "qwen3:32b"

    # Verify zero Myntos weekly quota rows were written.
    import asyncio

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _weekly_count() -> int:
        async with sessions() as db:
            rows = (
                await db.scalars(
                    select(KiWeeklyUsage).where(KiWeeklyUsage.company_id == company_id)
                )
            ).all()
            return len(rows)

    assert asyncio.run(_weekly_count()) == 0


def test_custom_backend_failure_falls_back_to_builtin_free_unless_free_overridden(
    client: TestClient, backend_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    del backend_key
    wire = install_wire(monkeypatch)
    wire.answers[FREE_MODEL] = _answer("Svar fra innebygd gratis Løynd")

    def failing_custom(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, json={"error": "upstream down"})

    monkeypatch.setattr(
        ki_backend, "_default_transport", lambda: httpx.MockTransport(failing_custom)
    )

    company_id = _create_books(client)
    write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": True,
            "provider": "custom",
            "base_url": "https://ki.mittselskap.no",
            "medium_model": "qwen2.5:14b",
            "privacy_acknowledged": True,
        },
    )
    thread = write(client, "POST", f"/api/v1/companies/{company_id}/ki/samtaler", json={}).json()
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/ki/samtaler/{thread['id']}/meldinger",
        json={"content": "Hei?", "level": "medium"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["ki_level"] == "free"
    assert ki_service.CUSTOM_REFUSED in res.json()["notices"]
    assert res.json()["assistant_message"]["content"] == "Svar fra innebygd gratis Løynd"

    # Now override `free_model` as well -> built-in Løynd must NEVER be called on failure!
    write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": True,
            "provider": "custom",
            "base_url": "https://ki.mittselskap.no",
            "medium_model": "qwen2.5:14b",
            "free_model": "qwen2.5:7b",
            "privacy_acknowledged": True,
        },
    )
    calls_before = len(wire.sent)
    res_no_leak = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/ki/samtaler/{thread['id']}/meldinger",
        json={"content": "Hei igjen?", "level": "medium"},
    )
    assert res_no_leak.status_code == 502
    assert len(wire.sent) == calls_before


# --- Connection test endpoint, DNS rebinding & redirect protection -------------------


def test_connection_test_probes_draft_reuses_stored_key_and_reports_errors(
    client: TestClient, backend_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    del backend_key
    company_id = _create_books(client)

    # Save an API key first while disabled.
    write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": False,
            "provider": "loynd",
            "api_key": "loynd_sk_saved_secret_7777",
            "medium_model": "medium",
            "smart_model": "high",
        },
    )

    seen_bodies: list[dict[str, Any]] = []

    def probe_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_bodies.append(body)
        assert request.headers.get("authorization") == "Bearer loynd_sk_saved_secret_7777"
        if body["model"] == "medium":
            return _openai_ok("OK", model="mistral-medium-2508")
        return httpx.Response(404, json={"error": "model not found"})

    monkeypatch.setattr(
        ki_backend_api, "_default_transport", lambda: httpx.MockTransport(probe_handler)
    )

    # Draft test leaves api_key blank -> reuses stored encrypted key; Løynd sends search=False.
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/ki/backend/test",
        json={
            "provider": "loynd",
            "base_url": "https://api.loynd.no",
            "medium_model": "medium",
            "smart_model": "missing-model",
        },
    )
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["ok"] is False
    assert len(payload["results"]) == 2
    assert payload["results"][0]["level"] == "medium"
    assert payload["results"][0]["ok"] is True
    assert payload["results"][0]["answered_model"] == "mistral-medium-2508"
    assert payload["results"][1]["level"] == "thinking"
    assert payload["results"][1]["ok"] is False
    assert payload["results"][1]["http_status"] == 404
    assert "404" in payload["results"][1]["detail"]
    assert seen_bodies[0]["search"] is False


@pytest.mark.asyncio
async def test_dns_rebinding_and_redirect_are_blocked() -> None:
    def evil_dns(_host: str, _port: int) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))]

    called = False

    def should_not_run(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return _openai_ok("nope")

    target = loynd.CustomEndpointConfig(
        chat_url="https://rebind.example.no/v1/chat/completions",
        model="qwen2.5:14b",
        transport=httpx.MockTransport(should_not_run),
        resolver=evil_dns,
    )
    model = loynd.Model(loynd.Level.MEDIUM, custom=target)
    with pytest.raises(loynd.LoyndUnavailableError):
        await model.complete(system="sys", prompt="hi", max_tokens=8)
    assert called is False

    # HTTP 302 redirect is refused rather than followed.
    redirect_target = loynd.CustomEndpointConfig(
        chat_url="https://redirect.example.no/v1/chat/completions",
        model="qwen2.5:14b",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(302, headers={"Location": "http://169.254.169.254/"})
        ),
    )
    model2 = loynd.Model(loynd.Level.MEDIUM, custom=redirect_target)
    with pytest.raises(loynd.LoyndUnavailableError):
        await model2.complete(system="sys", prompt="hi", max_tokens=8)


def test_delete_resets_backend_and_closing_company_disables_it(
    client: TestClient, backend_key: str
) -> None:
    del backend_key
    company_id = _create_books(client)
    write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": True,
            "provider": "custom",
            "base_url": "https://ki.mittselskap.no",
            "api_key": "sk-test-secret-1234",
            "medium_model": "qwen2.5:14b",
            "privacy_acknowledged": True,
        },
    )

    deleted = write(client, "DELETE", f"/api/v1/companies/{company_id}/ki/backend")
    assert deleted.status_code == 204
    after = client.get(f"/api/v1/companies/{company_id}/ki/backend").json()
    assert after["configured"] is False
    assert after["enabled"] is False
    assert after["has_api_key"] is False

    # Re-enable and post a voucher so the company enters 5-year retention on close
    # (instead of immediate purge) -> KiCustomBackend.enabled must flip to False.
    write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/ki/backend",
        json={
            "enabled": True,
            "provider": "custom",
            "base_url": "https://ki.mittselskap.no",
            "medium_model": "qwen2.5:14b",
            "privacy_acknowledged": True,
        },
    )
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": "2026-04-15",
            "gross_amount": "500.00",
            "description": "Kontorrekvisita",
        },
    )
    assert posted.status_code == 201, posted.text
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/sletting",
        json={"company_name": "Fjord AS", "password": PASSWORD},
    )
    assert closed.status_code == 200, closed.text

    import asyncio

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _is_enabled() -> bool:
        async with sessions() as db:
            row = await db.scalar(
                select(KiCustomBackend).where(KiCustomBackend.company_id == company_id)
            )
            assert row is not None
            return bool(row.enabled)

    assert asyncio.run(_is_enabled()) is False
