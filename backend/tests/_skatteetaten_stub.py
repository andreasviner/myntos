"""Shared stubs for Skatteetaten APIs that go through a systembruker. No network."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from types import ModuleType
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.config import get_settings
from myntos.domain.altinn import dialoger as dialoger_domain
from myntos.domain.frister import service as frister_service
from myntos.domain.skatt import krav as krav_domain
from tests.conftest import register, write

ORGNR = "910000004"
SIBLING_ORGNR = "910000012"


class RecordingTokenProvider:
    """Fake Maskinporten provider recording scopes, orgnr, and external_ref."""

    def __init__(self, bearer: str = "stub-mp-value", *, fail: bool = False) -> None:
        self.token = bearer
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    async def get_access_token(
        self,
        scopes: Sequence[str],
        *,
        consumer_org: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> str:
        self.calls.append(
            {
                "scopes": list(scopes),
                "consumer_org": consumer_org,
                "systemuser_org": systemuser_org,
                "external_ref": external_ref,
            }
        )
        if self.fail:
            raise MaskinportenError("stub maskinporten failure")
        return self.token


def configure_env(
    monkeypatch: pytest.MonkeyPatch,
    *,
    fail_token: bool = False,
    platform_url: str = "https://platform.tt02.altinn.no",
) -> RecordingTokenProvider:
    monkeypatch.setenv("MASKINPORTEN_CLIENT_ID", "test-mp-client")
    monkeypatch.setenv("MASKINPORTEN_JWK", '{"kty":"RSA","kid":"test"}')
    monkeypatch.setenv("SKATTEETATEN_API_BASE_URL", "https://api-test.sits.no")
    monkeypatch.setenv("ALTINN_PLATFORM_BASE_URL", platform_url)
    get_settings.cache_clear()

    provider = RecordingTokenProvider(fail=fail_token)
    monkeypatch.setattr(frister_service, "get_token_provider", lambda: provider)
    monkeypatch.setattr(krav_domain, "get_token_provider", lambda: provider)
    monkeypatch.setattr(dialoger_domain, "get_token_provider", lambda: provider)
    return provider


def create_company(
    client: TestClient,
    *,
    orgnr: str = ORGNR,
    name: str = "Fjordferje AS",
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = register(client)
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "vat_registered": vat_registered,
            "organisation_form": "AS",
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


Answer = httpx.Response | Callable[[httpx.Request], httpx.Response]


def answer_by_endpoint(
    monkeypatch: pytest.MonkeyPatch, module: ModuleType, answers: dict[str, Answer]
) -> list[httpx.Request]:
    """Serve ``answers`` by the last path segment, and return the requests as they come in."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        answer = answers[request.url.path.rsplit("/", 1)[-1]]
        if isinstance(answer, httpx.Response):
            return httpx.Response(
                answer.status_code, content=answer.content, headers=answer.headers
            )
        return answer(request)

    monkeypatch.setattr(
        module, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    return seen


def refusal(status: int, code: str | None = None) -> httpx.Response:
    """An error in Skatteetaten's ``Feil`` format, or a bare one without a body."""
    if code is None:
        return httpx.Response(status, text="<html>not json</html>")
    return httpx.Response(
        status,
        json={"kode": code, "melding": "UPSTREAM_TEXT_NOT_FOR_LOGS", "korrelasjonsid": "c-1"},
    )
