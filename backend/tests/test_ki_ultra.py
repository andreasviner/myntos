"""The «Ultra» KI level (Google Cloud Vertex AI EU) and «KI Ekspert» plan.

Verifies the hard EU residency guard, accurate reasoning + ephemeral-cache NOK
cost accounting, Pro/Ekspert-only plan gating, KI Ekspert section 5-1 monthly
invoicing, and graceful fallback on Vertex AI refusals.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from myntos.domain.ki import service as ki_service
from myntos.integrations import loynd, vertex
from tests.conftest import write
from tests.test_ki_levels import FREE_MODEL, LINE, Wire, _answer, install_wire
from tests.test_ki_subscriptions import billing_setup as billing_setup


def _enable_vertex(monkeypatch: pytest.MonkeyPatch, *, location: str = "eu") -> None:
    monkeypatch.setenv("VERTEX_AI_API_KEY", "AQ.test-vertex-key")
    monkeypatch.setenv("VERTEX_AI_PROJECT_ID", "myntos-test-123")
    monkeypatch.setenv("VERTEX_AI_LOCATION", location)
    monkeypatch.setenv("VERTEX_AI_MODEL", "google/gemini-4-neon")
    monkeypatch.setenv("VERTEX_AI_REASONING_EFFORT", "low")
    get_settings.cache_clear()


class VertexAndLoyndWire:
    """Intercepts both Løynd and Vertex AI EU requests without touching the network."""

    def __init__(self, loynd_wire: Wire) -> None:
        self.loynd = loynd_wire
        self.vertex_requests: list[tuple[httpx.Request, dict[str, Any]]] = []
        self.vertex_response: httpx.Response | None = None
        self.vertex_stream_frames: list[str] | None = None
        self.vertex_stream_handler: Callable[[dict[str, Any]], httpx.Response] | None = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        if "aiplatform" in (request.url.host or ""):
            body = json.loads(request.content)
            self.vertex_requests.append((request, body))
            if body.get("stream") and self.vertex_stream_handler is not None:
                return self.vertex_stream_handler(body)
            if body.get("stream") and self.vertex_stream_frames is not None:
                return httpx.Response(
                    200,
                    text="\n\n".join(self.vertex_stream_frames) + "\n\n",
                    headers={"content-type": "text/event-stream"},
                )
            if self.vertex_response is not None:
                return self.vertex_response
            return httpx.Response(
                200,
                json={
                    "model": "google/gemini-4-neon",
                    "choices": [{"message": {"content": LINE}}],
                    "usage": {
                        "prompt_tokens": 100_000,
                        "prompt_tokens_details": {"cached_tokens": 50_000},
                        "completion_tokens": 10_000,
                        "completion_tokens_details": {"reasoning_tokens": 40_000},
                        "total_tokens": 150_000,
                    },
                },
            )
        return self.loynd.handle(request)


@pytest.fixture
def dual_wire(monkeypatch: pytest.MonkeyPatch) -> Iterator[VertexAndLoyndWire]:
    base = install_wire(monkeypatch)
    base.answers["high"] = _answer(LINE, prompt_tokens=1000, completion_tokens=100)
    combined = VertexAndLoyndWire(base)
    real = httpx.AsyncClient

    def client(**options: Any) -> httpx.AsyncClient:
        options.setdefault("transport", httpx.MockTransport(combined.handle))
        return real(**options)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    yield combined
    get_settings.cache_clear()


# --- Pure EU residency & token-accounting guards ------------------------------------


@pytest.mark.parametrize("loc", ["eu", "europe-west1", "europe-west4", "europe-north1"])
def test_eu_locations_are_accepted(loc: str) -> None:
    assert vertex.is_eu_location(loc) is True


@pytest.mark.parametrize("loc", ["global", "us-central1", "us", "asia-east1", "", "eu/../../us"])
def test_non_eu_locations_are_rejected(loc: str, monkeypatch: pytest.MonkeyPatch) -> None:
    assert vertex.is_eu_location(loc) is False
    _enable_vertex(monkeypatch, location=loc)
    assert vertex.is_configured() is False
    with pytest.raises(ValueError):
        vertex.endpoint_url()
    get_settings.cache_clear()


def test_vertex_endpoint_uses_eu_rep_host_and_x_goog_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_vertex(monkeypatch, location="eu")
    assert vertex.is_configured() is True
    assert vertex.endpoint_url() == (
        "https://aiplatform.eu.rep.googleapis.com/v1/projects/myntos-test-123"
        "/locations/eu/endpoints/openapi/chat/completions"
    )
    headers = vertex.auth_headers()
    assert headers["x-goog-api-key"] == "AQ.test-vertex-key"
    assert "Authorization" not in headers
    get_settings.cache_clear()


def test_vertex_usage_counts_separate_reasoning_tokens_without_double_counting() -> None:
    # Vertex AI layout: total = prompt + completion + reasoning
    prompt, cached, output = vertex.extract_usage(
        {
            "prompt_tokens": 100,
            "prompt_tokens_details": {"cached_tokens": 40},
            "completion_tokens": 10,
            "completion_tokens_details": {"reasoning_tokens": 60},
            "total_tokens": 170,
        }
    )
    assert (prompt, cached, output) == (100, 40, 70)

    # OpenAI-style layout: total = prompt + completion (reasoning already inside completion)
    prompt2, cached2, output2 = vertex.extract_usage(
        {
            "prompt_tokens": 100,
            "completion_tokens": 70,
            "completion_tokens_details": {"reasoning_tokens": 60},
            "total_tokens": 170,
        }
    )
    assert (prompt2, cached2, output2) == (100, 0, 70)


def test_vertex_cost_nok_discounts_ephemeral_ram_cache_hits_and_bills_reasoning() -> None:
    # 50k uncached @ 36.30/M = 1.815 NOK
    # 50k cached   @  1.82/M = 0.091 NOK
    # 50k output (10k text + 40k reasoning) @ 181.50/M = 9.075 NOK
    # Total = 10.981000 NOK
    cost = vertex.cost_nok(
        prompt_tokens=100_000,
        cached_prompt_tokens=50_000,
        output_tokens=50_000,
    )
    assert cost == Decimal("10.981000")


# --- Model routing, streaming & refusal fallback ------------------------------------


async def test_ultra_level_calls_vertex_eu_without_search_or_grounding(
    dual_wire: VertexAndLoyndWire, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_vertex(monkeypatch)
    model = loynd.Model(loynd.Level.ULTRA)

    result = await model.complete(system="s", prompt="p", max_tokens=16)

    assert result == LINE
    assert not model.fell_back
    assert model.level is loynd.Level.ULTRA
    assert model.answered_model == "google/gemini-4-neon"
    assert model.answered_location == "vertex-eu"
    assert len(dual_wire.vertex_requests) == 1
    req, payload = dual_wire.vertex_requests[0]
    assert req.url.host == "aiplatform.eu.rep.googleapis.com"
    assert req.headers["x-goog-api-key"] == "AQ.test-vertex-key"
    assert "search" not in payload
    assert "tools" not in payload
    assert payload["reasoning_effort"] == "low"
    assert await model.cost_nok() == Decimal("10.981000")
    assert dual_wire.loynd.models() == []


async def test_ultra_stream_captures_final_usage_and_reasoning_tokens(
    dual_wire: VertexAndLoyndWire, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_vertex(monkeypatch)
    usage_frame = {
        "choices": [],
        "usage": {
            "prompt_tokens": 1000,
            "completion_tokens": 5,
            "completion_tokens_details": {"reasoning_tokens": 95},
            "total_tokens": 1100,
        },
    }
    dual_wire.vertex_stream_frames = [
        f"data: {json.dumps({'choices': [{'delta': {'content': 'Hei '}}]})}",
        f"data: {json.dumps({'choices': [{'delta': {'content': 'verden'}}]})}",
        f"data: {json.dumps(usage_frame)}",
        "data: [DONE]",
    ]
    model = loynd.Model(loynd.Level.ULTRA)
    pieces = [p async for p in model.stream(system="s", prompt="p")]

    assert "".join(pieces) == "Hei verden"
    assert model.usage.prompt_tokens == 1000
    assert model.usage.completion_tokens == 100
    assert dual_wire.vertex_requests[0][1]["stream_options"] == {"include_usage": True}


@pytest.mark.parametrize("code", [401, 403, 429, 503])
async def test_ultra_refusal_falls_back_to_free_with_zero_cost(
    dual_wire: VertexAndLoyndWire, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    _enable_vertex(monkeypatch)
    dual_wire.vertex_response = httpx.Response(code, json={"error": {"message": "limit"}})
    model = loynd.Model(loynd.Level.ULTRA)

    assert await model.complete(system="s", prompt="p") == LINE
    assert model.fell_back is True
    assert model.level is loynd.Level.FREE
    assert await model.cost_nok() == Decimal("0.000000")
    assert dual_wire.loynd.models() == [FREE_MODEL]


# --- Plan gating (Pro & Ekspert only) & KI Ekspert invoicing ------------------------


def test_ultra_is_blocked_on_pluss_and_unlocked_on_pro_and_ekspert(
    client: TestClient,
    billing_setup: tuple[dict[str, Any], dict[str, Any]],
    dual_wire: VertexAndLoyndWire,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_vertex(monkeypatch)
    _, buyer = billing_setup

    # 1) Activate KI Pluss -> Ultra stays unavailable and falls back to Smart.
    pluss = write(
        client,
        "PUT",
        f"/api/v1/companies/{buyer['id']}/ki/abonnement",
        json={"plan": "pluss", "terms_accepted": True},
    )
    assert pluss.status_code == 200, pluss.text
    ki_pluss = client.get(f"/api/v1/companies/{buyer['id']}/ki").json()
    assert [row["available"] for row in ki_pluss["levels"]] == [True, True, True, False]

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{buyer['id']}/faktura/linjeforslag",
        json={"text": "10 timer rådgivning", "level": "ultra"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ki_level"] == "thinking"
    assert body["warnings"][0] == ki_service.ULTRA_PLAN_REQUIRED
    assert dual_wire.vertex_requests == []
    assert dual_wire.loynd.models() == ["high"]

    # 2) Upgrade to KI Pro -> Ultra becomes available and routes to Vertex AI EU.
    pro = write(
        client,
        "PUT",
        f"/api/v1/companies/{buyer['id']}/ki/abonnement",
        json={"plan": "pro", "terms_accepted": True},
    )
    assert pro.status_code == 200, pro.text
    ki_pro = client.get(f"/api/v1/companies/{buyer['id']}/ki").json()
    assert [row["available"] for row in ki_pro["levels"]] == [True, True, True, True]

    resp_pro = write(
        client,
        "POST",
        f"/api/v1/companies/{buyer['id']}/faktura/linjeforslag",
        json={"text": "10 timer rådgivning", "level": "ultra"},
    )
    assert resp_pro.status_code == 200, resp_pro.text
    assert resp_pro.json()["ki_level"] == "ultra"
    assert resp_pro.json()["warnings"] == []
    assert len(dual_wire.vertex_requests) == 1

    # 3) Upgrade to KI Ekspert (1999 kr/md ex MVA) -> difference invoice + 40x budget + Ultra.
    ekspert = write(
        client,
        "PUT",
        f"/api/v1/companies/{buyer['id']}/ki/abonnement",
        json={"plan": "ekspert", "terms_accepted": True},
    )
    assert ekspert.status_code == 200, ekspert.text
    ek_body = ekspert.json()
    assert ek_body["subscription"]["plan"] == "ekspert"
    assert ek_body["subscription"]["plan_name"] == "KI Ekspert"
    assert ek_body["subscription"]["quota_label"] == "80× ukekvote"  # noqa: RUF001
    assert ek_body["subscription"]["price_excl_vat"] == "1999.00"
    assert ek_body["subscription"]["price_incl_vat"] == "2498.75"
    assert ek_body["invoice"] is not None
    # Upgraded from 399.00 billed to 1999.00 -> 1600.00 ex MVA difference (2000.00 incl MVA).
    assert ek_body["invoice"]["amount_excl_vat"] == "1600.00"
    assert ek_body["invoice"]["amount_incl_vat"] == "2000.00"

    ki_ek = client.get(f"/api/v1/companies/{buyer['id']}/ki").json()
    assert [row["available"] for row in ki_ek["levels"]] == [True, True, True, True]
    # 10.981 NOK used out of 375.00 NOK weekly budget -> 97 % remaining.
    assert ki_ek["weekly"]["remaining_percent"] == 97


async def test_ultra_stream_events_requests_include_thoughts_and_separates_thinking(
    dual_wire: VertexAndLoyndWire, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_vertex(monkeypatch)
    frame1 = json.dumps({"choices": [{"delta": {"content": "<think>Vurderer RF-1086."}}]})
    frame2 = json.dumps({"choices": [{"delta": {"content": "</think>\nFristen er 31. januar."}}]})
    dual_wire.vertex_stream_frames = [
        f"data: {frame1}",
        f"data: {frame2}",
        "data: [DONE]",
    ]
    model = loynd.Model(loynd.Level.ULTRA)
    chunks = [chunk async for chunk in model.stream_events(system="s", prompt="p")]

    assert "".join(c.text for c in chunks if c.kind == "reasoning") == "Vurderer RF-1086."
    assert "".join(c.text for c in chunks if c.kind == "content") == "Fristen er 31. januar."
    assert len(dual_wire.vertex_requests) == 1
    sent_payload = dual_wire.vertex_requests[0][1]
    assert "reasoning_effort" not in sent_payload
    assert sent_payload["extra_body"] == {
        "google": {
            "thinking_config": {
                "include_thoughts": True,
                "thinking_level": "LOW",
            },
            "thought_tag_marker": "think",
        }
    }


async def test_ultra_stream_events_retries_with_reasoning_effort_if_vertex_rejects_extra_body(
    dual_wire: VertexAndLoyndWire, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_vertex(monkeypatch)

    def respond(body: dict[str, Any]) -> httpx.Response:
        if "extra_body" in body:
            return httpx.Response(400, json={"error": {"message": "Unknown name extra_body"}})
        frames = [
            f"data: {json.dumps({'choices': [{'delta': {'content': 'Svar uten tanker'}}]})}",
            "data: [DONE]",
        ]
        return httpx.Response(
            200,
            text="\n\n".join(frames) + "\n\n",
            headers={"content-type": "text/event-stream"},
        )

    dual_wire.vertex_stream_handler = respond
    model = loynd.Model(loynd.Level.ULTRA)
    chunks = [chunk async for chunk in model.stream_events(system="s", prompt="p")]

    assert "".join(c.text for c in chunks if c.kind == "content") == "Svar uten tanker"
    assert not model.fell_back
    assert model.level is loynd.Level.ULTRA
    assert len(dual_wire.vertex_requests) == 2
    assert "extra_body" in dual_wire.vertex_requests[0][1]
    assert "extra_body" not in dual_wire.vertex_requests[1][1]
    assert dual_wire.vertex_requests[1][1]["reasoning_effort"] == "low"
