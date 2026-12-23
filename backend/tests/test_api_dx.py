"""End-to-end tests for Myntos API developer experience (DX) and freedom guarantees.

Covers:
- OpenAPI 3.1 craftsmanship: short ASCII ``operationId``s, ``securitySchemes``,
  ``x-tagGroups``, shared ``ErrorResponse`` / ``ApprovalPendingResponse``, rich
  per-route docs, and accurate per-operation security/response metadata.
- Machine-readable discovery: ``GET /api/v1/meta/errors``,
  ``GET /api/v1/webhooks/events``, and upgraded ``GET /api/v1/agent/me``.
- HTTP ergonomics: ``X-Request-Id`` echo/generation, ``X-RateLimit-*`` + 429
  ``Retry-After``, and CORS ``Access-Control-Expose-Headers``.
- Universal opt-in ``Idempotency-Key`` (201 replay, 202 approval replay across
  access-token rotation, 409 conflict, error release, unsupported routes, and
  per-company isolation).
- Direct single-resource GETs (``bilag/{voucher_id}``, ``parties/{party_pk}``,
  ``produkter/{product_id}``) and rich collection filters across ``parties``,
  ``faktura``, ``cashflow``, ``bilag``, and ``kontoplan``.
- Atomic batch manual voucher posting (``POST .../manuelt-bilag/batch``):
  all-or-nothing savepoint rollback with ``failed_index`` and approval holds.
- Live outbound webhook dispatch across business events + manual delivery retry.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.api.errors import _STATUS_BY_ERROR
from myntos.api.v1 import webhooks as webhooks_api
from myntos.auth import agent_keys
from myntos.auth import idempotency as idempotency_auth
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.webhooks import service as webhook_service
from myntos.main import create_app
from tests.conftest import agent_header, agent_tokens, connection_key, register, write

THIS_YEAR = utc_now().year
ORGNR_A = "910000004"
ORGNR_B = "910000012"
CUSTOMER_ORGNR = "915933149"


def _create_company(
    client: TestClient,
    org_id: int,
    *,
    orgnr: str = ORGNR_A,
    name: str = "API DX Test AS",
    first_financial_year: int = THIS_YEAR,
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": first_financial_year,
            "address_line": "Storgata 12",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _setup(
    client: TestClient,
    *,
    email: str = "api-dx@example.no",
    first_financial_year: int = THIS_YEAR,
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email, full_name="Utvikler Test")
    org_id = session["memberships"][0]["organization_id"]
    return session, _create_company(client, org_id, first_financial_year=first_financial_year)


# --- 1. OpenAPI 3.1 Craftsmanship & Discovery ---------------------------------------


def test_openapi_31_metadata_security_schemes_tag_groups_and_operation_ids() -> None:
    schema = create_app().openapi()

    info = schema["info"]
    assert info["contact"]["email"] == "kontakt@myntos.no"
    assert info["license"]["name"] == "Elastic License 2.0"
    assert info["x-myntos-developer-portal"] == "https://myntos.no/api/"
    assert info["x-myntos-llms-txt"] == "https://myntos.no/llms.txt"

    components = schema["components"]
    schemes = components["securitySchemes"]
    assert {"AgentBearer", "IntegrationKey", "SessionCookie", "OperatorBearer"} <= set(schemes)
    assert "ErrorResponse" in components["schemas"]
    assert "ApprovalPendingResponse" in components["schemas"]
    assert {
        "X-Request-Id",
        "X-RateLimit-Limit",
        "X-RateLimit-Remaining",
        "X-RateLimit-Reset",
        "Idempotency-Replayed",
    } <= set(components["headers"])
    assert {"IdempotencyKey", "MyntosNote"} <= set(components["parameters"])

    # Every tag used on any operation must appear in both top-level tags and x-tagGroups.
    used_tags: set[str] = set()
    seen_op_ids: set[str] = set()
    op_id_re = re.compile(r"^[a-z0-9_]+$")

    for path, methods in schema["paths"].items():
        for method, op in methods.items():
            if method not in {"get", "post", "put", "patch", "delete"}:
                continue
            op_id = op.get("operationId", "")
            assert op_id, f"missing operationId on {method.upper()} {path}"
            assert op_id not in seen_op_ids, f"duplicate operationId {op_id}"
            assert op_id_re.match(op_id), f"non-ASCII operationId {op_id}"
            assert len(op_id) <= 65, f"overlong operationId {op_id} ({len(op_id)})"
            seen_op_ids.add(op_id)

            desc = (op.get("description") or "").strip()
            assert len(desc) >= 80, (
                f"under-documented route {method.upper()} {path}: {len(desc)} chars"
            )
            used_tags.update(op.get("tags") or [])

            # Public routes carry empty security list; key-enabled routes declare 429 & AgentBearer.
            scope = op.get("x-myntos-key-scope")
            if scope == "none":
                assert op.get("security") == [], f"{method.upper()} {path} should have security=[]"
            elif scope in {"read", "write", "post"}:
                assert {"AgentBearer": [scope]} in (op.get("security") or [])
                assert "429" in op.get("responses", {})
                if scope in {"write", "post"} and not op.get("x-myntos-key-preview"):
                    assert "202" in op.get("responses", {})

    documented_tags = {t["name"]: t.get("description", "") for t in schema.get("tags", [])}
    missing_tag_docs = used_tags - set(documented_tags)
    assert not missing_tag_docs, f"tags missing descriptions: {sorted(missing_tag_docs)}"
    for tag in used_tags:
        assert len(documented_tags[tag].strip()) >= 15

    grouped_tags = {tag for group in schema.get("x-tagGroups", []) for tag in group.get("tags", [])}
    missing_group_tags = used_tags - grouped_tags
    assert not missing_group_tags, f"tags missing from x-tagGroups: {sorted(missing_group_tags)}"


def test_meta_errors_and_webhooks_events_catalogs_are_public_and_complete(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    err_resp = client.get("/api/v1/meta/errors")
    assert err_resp.status_code == 200, err_resp.text
    err_body = err_resp.json()
    assert err_body["count"] == len(err_body["errors"])
    assert err_body["count"] >= len(_STATUS_BY_ERROR)
    envelope = err_body["envelope"]
    assert "Norwegian Bokmål" in envelope["detail"]
    assert "Accept-Language: en" in envelope["detail"]
    assert "X-Myntos-Language: en" in envelope["detail"]
    assert "snake_case" in envelope["code"]
    by_code = {item["code"]: item for item in err_body["errors"]}
    assert by_code["approval_pending"]["http_status"] == 202
    assert by_code["idempotency_conflict"]["http_status"] == 409
    assert by_code["agent_rate_limited"]["http_status"] == 429
    assert by_code["not_for_agent_keys"]["http_status"] == 403

    # Single-language brand overrides omit the English opt-in clause.
    from myntos import ext

    monkeypatch.setattr(ext, "brand", lambda: ext.BrandConfig(supported_languages=("nb",)))
    nb_only_resp = client.get("/api/v1/meta/errors")
    assert nb_only_resp.status_code == 200, nb_only_resp.text
    nb_only_detail = nb_only_resp.json()["envelope"]["detail"]
    assert "Norwegian Bokmål" in nb_only_detail
    assert "Accept-Language: en" not in nb_only_detail

    ev_resp = client.get("/api/v1/webhooks/events")
    assert ev_resp.status_code == 200, ev_resp.text
    ev_body = ev_resp.json()
    returned_events = [item["event_type"] for item in ev_body["events"]]
    assert returned_events == list(webhook_service.WEBHOOK_EVENTS)
    assert len(returned_events) == 12
    assert "HMAC-SHA256" in ev_body["signature_algorithm"]
    assert ev_body["signature_header"] == "X-Myntos-Signature"


def test_agent_me_exposes_permissions_rate_limit_and_company_features(
    client: TestClient,
) -> None:
    _, company = _setup(client, email="agent-me@example.no")
    cid = company["id"]
    hdr = agent_header(client, cid, scopes=("read", "write"), approval_scopes=("post",))

    me = client.get("/api/v1/agent/me", headers=hdr)
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["company_id"] == cid
    assert body["key_kind"] == "agent"
    assert body["rate_limit_per_minute"] == get_settings().agent_key_requests_per_minute
    assert "ledger:read" in body["permissions"]
    assert "ledger:write" in body["permissions"]
    assert body["scopes"] == ["read", "write"]
    assert body["approval_scopes"] == ["post"]
    assert body["company_features"] == {
        "vat_registered": True,
        "landbruk": False,
        "ki_enabled": True,
        "custom_ki_backend": False,
        "is_test": False,
    }


# --- 2. HTTP Ergonomics: X-Request-Id, X-RateLimit-*, CORS Expose-Headers -----------


def test_request_id_echo_generation_and_cors_expose_headers(client: TestClient) -> None:
    auto = client.get("/api/v1/health")
    assert auto.status_code == 200
    assert auto.headers["X-Request-Id"].startswith("req_")

    echoed = client.get("/api/v1/health", headers={"X-Request-Id": "trace-abc-123.45"})
    assert echoed.headers["X-Request-Id"] == "trace-abc-123.45"

    # Invalid characters (spaces) must not be reflected back verbatim.
    sanitized = client.get("/api/v1/health", headers={"X-Request-Id": "bad id with spaces"})
    assert sanitized.headers["X-Request-Id"].startswith("req_")

    # CORS preflight from allowed origin exposes developer headers.
    origin = get_settings().cors_origins[0]
    preflight = client.options(
        "/api/v1/health",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization, Idempotency-Key, X-Request-Id",
        },
    )
    assert preflight.status_code == 200
    exposed = {
        h.strip().lower()
        for h in preflight.headers.get("access-control-expose-headers", "").split(",")
        if h.strip()
    }
    # FastAPI's CORSMiddleware sends Access-Control-Expose-Headers on actual responses.
    actual = client.get("/api/v1/health", headers={"Origin": origin})
    exposed |= {
        h.strip().lower()
        for h in actual.headers.get("access-control-expose-headers", "").split(",")
        if h.strip()
    }
    assert {
        "x-request-id",
        "x-ratelimit-limit",
        "x-ratelimit-remaining",
        "x-ratelimit-reset",
        "idempotency-replayed",
        "retry-after",
    } <= exposed


def test_rate_limit_headers_and_429_retry_after(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, company = _setup(client, email="ratelimit@example.no")
    hdr = agent_header(client, company["id"], scopes=("read",))

    monkeypatch.setenv("AGENT_KEY_REQUESTS_PER_MINUTE", "3")
    get_settings.cache_clear()
    agent_keys._requests.clear()
    try:
        first = client.get("/api/v1/agent/me", headers=hdr)
        assert first.status_code == 200
        assert first.headers["X-RateLimit-Limit"] == "3"
        assert first.headers["X-RateLimit-Remaining"] == "2"
        assert int(first.headers["X-RateLimit-Reset"]) >= 1

        second = client.get("/api/v1/agent/me", headers=hdr)
        assert second.status_code == 200
        assert second.headers["X-RateLimit-Remaining"] == "1"

        third = client.get("/api/v1/agent/me", headers=hdr)
        assert third.status_code == 200
        assert third.headers["X-RateLimit-Remaining"] == "0"

        fourth = client.get("/api/v1/agent/me", headers=hdr)
        assert fourth.status_code == 429
        assert fourth.json()["code"] == "agent_rate_limited"
        assert int(fourth.headers["Retry-After"]) >= 1
        assert fourth.headers["X-RateLimit-Limit"] == "3"
        assert fourth.headers["X-RateLimit-Remaining"] == "0"
    finally:
        monkeypatch.delenv("AGENT_KEY_REQUESTS_PER_MINUTE", raising=False)
        get_settings.cache_clear()
        agent_keys._requests.clear()


# --- 3. Universal Opt-In Idempotency-Key --------------------------------------------


def test_idempotency_key_replays_201_detects_409_and_releases_on_error(
    client: TestClient,
) -> None:
    _, company = _setup(client, email="idem-basic@example.no")
    cid = company["id"]
    payload = {"party_type": "kunde", "name": "Idempotent Kunde AS", "orgnr": CUSTOMER_ORGNR}

    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json=payload,
        headers={"Idempotency-Key": "create-party-001"},
    )
    assert first.status_code == 201, first.text
    assert "Idempotency-Replayed" not in first.headers

    # Exact replay returns the cached 201 and does not duplicate the customer.
    replay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json=payload,
        headers={"Idempotency-Key": "create-party-001"},
    )
    assert replay.status_code == 201, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert replay.json() == first.json()

    listed = client.get(f"/api/v1/companies/{cid}/parties")
    assert len(listed.json()) == 1

    # Different payload with the same key returns 409 idempotency_conflict.
    conflict = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Annen Kunde AS"},
        headers={"Idempotency-Key": "create-party-001"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "idempotency_conflict"

    # Invalid Idempotency-Key header returns 422.
    bad_hdr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Bad Header AS"},
        headers={"Idempotency-Key": "has spaces not allowed"},
    )
    assert bad_hdr.status_code == 422
    assert bad_hdr.json()["code"] == "invalid_idempotency_key"

    # Error response (>=400) releases the key so retrying after fixing works.
    failed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Feil Orgnr AS", "orgnr": "123456789"},
        headers={"Idempotency-Key": "retry-after-fix-001"},
    )
    assert failed.status_code == 422

    fixed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Rettet Kunde AS"},
        headers={"Idempotency-Key": "retry-after-fix-001"},
    )
    assert fixed.status_code == 201, fixed.text
    assert "Idempotency-Replayed" not in fixed.headers

    # Secret-minting routes refuse Idempotency-Key so raw secrets are never cached.
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-access",
        json={"enabled": True, "acknowledged": True},
    )
    unsupported = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Bot", "scopes": ["read"]},
        headers={"Idempotency-Key": "never-cache-secret"},
    )
    assert unsupported.status_code == 422
    assert unsupported.json()["code"] == "idempotency_not_supported"


def test_idempotency_key_replays_202_approval_across_token_rotation(
    client: TestClient,
) -> None:
    _, company = _setup(client, email="idem-approval@example.no")
    cid = company["id"]
    ck = connection_key(client, cid, scopes=("read",), approval_scopes=("write",))
    tokens = agent_tokens(client, ck)
    access_1 = tokens["access_token"]
    refresh_1 = tokens["refresh_token"]

    payload = {"party_type": "kunde", "name": "Godkjenningskunde AS"}
    first = client.post(
        f"/api/v1/companies/{cid}/parties",
        json=payload,
        headers={
            "Authorization": f"Bearer {access_1}",
            "Idempotency-Key": "approval-retry-001",
            "Myntos-Note": "Ny%20kunde",
        },
    )
    assert first.status_code == 202, first.text
    assert first.json()["code"] == "approval_pending"
    approval_id = first.json()["approval_id"]

    # Rotate access token as an agent does every 15 minutes.
    refreshed = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "refresh_token", "refresh_token": refresh_1},
    )
    assert refreshed.status_code == 200, refreshed.text
    access_2 = refreshed.json()["access_token"]

    # Replaying with the new access token and the same Idempotency-Key returns the same 202.
    replay = client.post(
        f"/api/v1/companies/{cid}/parties",
        json=payload,
        headers={
            "Authorization": f"Bearer {access_2}",
            "Idempotency-Key": "approval-retry-001",
            "Myntos-Note": "Ny%20kunde",
        },
    )
    assert replay.status_code == 202, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert replay.json()["approval_id"] == approval_id

    approvals = client.get(f"/api/v1/companies/{cid}/godkjenninger").json()
    assert len(approvals) == 1


def test_idempotency_key_isolated_across_companies_and_prunes_expired(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, company_a = _setup(client, email="idem-multi@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company_b = _create_company(client, org_id, orgnr=ORGNR_B, name="Klient B AS")

    resp_a = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/parties",
        json={"party_type": "kunde", "name": "Kunde i A"},
        headers={"Idempotency-Key": "shared-key-1"},
    )
    assert resp_a.status_code == 201

    resp_b = write(
        client,
        "POST",
        f"/api/v1/companies/{company_b['id']}/parties",
        json={"party_type": "kunde", "name": "Kunde i B"},
        headers={"Idempotency-Key": "shared-key-1"},
    )
    assert resp_b.status_code == 201
    assert "Idempotency-Replayed" not in resp_b.headers
    assert resp_b.json()["name"] == "Kunde i B"

    # Simulate expiry after 25 hours: same key is accepted fresh after prune.
    future = utc_now() + timedelta(hours=25)
    monkeypatch.setattr(idempotency_auth, "utc_now", lambda: future)
    fresh = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/parties",
        json={"party_type": "kunde", "name": "Ny kunde etter utløp"},
        headers={"Idempotency-Key": "shared-key-1"},
    )
    assert fresh.status_code == 201
    assert "Idempotency-Replayed" not in fresh.headers


# --- 4. Direct Single-Resource Lookups & Rich Collection Filters --------------------


def test_single_resource_lookups_for_bilag_party_and_product(client: TestClient) -> None:
    _, company = _setup(client, email="single-get@example.no")
    cid = company["id"]
    key_hdr = agent_header(client, cid, scopes=("read",))

    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Direkte Kunde AS", "orgnr": CUSTOMER_ORGNR},
    ).json()
    product = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={"name": "Utviklingstime", "unit": "time", "unit_price": "1400.00", "tax_code": "3"},
    ).json()
    voucher = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-04-10",
            "gross_amount": "1250.00",
            "description": "Kontorutstyr",
        },
    ).json()

    got_party = client.get(f"/api/v1/companies/{cid}/parties/{party['id']}", headers=key_hdr)
    assert got_party.status_code == 200, got_party.text
    assert got_party.json()["name"] == "Direkte Kunde AS"

    got_product = client.get(f"/api/v1/companies/{cid}/produkter/{product['id']}", headers=key_hdr)
    assert got_product.status_code == 200, got_product.text
    assert got_product.json()["name"] == "Utviklingstime"

    got_voucher = client.get(f"/api/v1/companies/{cid}/bilag/{voucher['id']}", headers=key_hdr)
    assert got_voucher.status_code == 200, got_voucher.text
    assert got_voucher.json()["id"] == voucher["id"]
    assert got_voucher.json()["description"] == "Kontorutstyr"
    assert len(got_voucher.json()["lines"]) >= 2

    assert client.get(f"/api/v1/companies/{cid}/parties/999999", headers=key_hdr).status_code == 404
    assert (
        client.get(f"/api/v1/companies/{cid}/produkter/999999", headers=key_hdr).status_code == 404
    )
    assert client.get(f"/api/v1/companies/{cid}/bilag/999999", headers=key_hdr).status_code == 404


def test_rich_collection_filtering_across_parties_faktura_cashflow_bilag_kontoplan(
    client: TestClient,
) -> None:
    today = utc_now().date()
    overdue_issue = today - timedelta(days=25)
    _, company = _setup(client, email="filters@example.no", first_financial_year=overdue_issue.year)
    cid = company["id"]

    # --- Parties filters (sok, orgnr with spaces, limit, offset) ---
    p_alpha = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Alpha Bygg AS",
            "orgnr": CUSTOMER_ORGNR,
            "address_line": "Byggveien 1",
            "postal_code": "0150",
            "city": "Oslo",
        },
    ).json()
    p_beta = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Beta Design AS",
            "address_line": "Designgata 2",
            "postal_code": "5003",
            "city": "Bergen",
        },
    ).json()
    p_sup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Gamma Strøm AS", "city": "Trondheim"},
    ).json()

    assert [p["id"] for p in client.get(f"/api/v1/companies/{cid}/parties?sok=bergen").json()] == [
        p_beta["id"]
    ]
    assert [
        p["id"]
        for p in client.get(
            f"/api/v1/companies/{cid}/parties",
            params={"orgnr": f"{CUSTOMER_ORGNR[:3]} {CUSTOMER_ORGNR[3:6]} {CUSTOMER_ORGNR[6:]}"},
        ).json()
    ] == [p_alpha["id"]]
    assert len(client.get(f"/api/v1/companies/{cid}/parties?limit=2&offset=0").json()) == 2
    assert len(client.get(f"/api/v1/companies/{cid}/parties?limit=2&offset=2").json()) == 1

    # --- Faktura filters (party_id, document_type, payment_state, overdue_only, fra/til, sok) ---
    inv_overdue = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": p_alpha["id"],
            "buyer_is_business": True,
            "delivery_date": overdue_issue.isoformat(),
            "delivery_place": "Oslo",
            "issue_date": overdue_issue.isoformat(),
            "due_date": (today - timedelta(days=10)).isoformat(),
            "buyer_reference": "REF-OVERDUE",
            "lines": [
                {
                    "description": "Konsulentarbeid",
                    "quantity": "1",
                    "unit_price": "5000.00",
                    "tax_code": "3",
                }
            ],
        },
    ).json()
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/faktura/{inv_overdue['id']}/utsted"
        ).status_code
        == 201
    )

    paid_day = today.isoformat()
    inv_paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": p_beta["id"],
            "buyer_is_business": False,
            "delivery_date": paid_day,
            "delivery_place": "Bergen",
            "issue_date": paid_day,
            "due_date": (today + timedelta(days=14)).isoformat(),
            "buyer_reference": "REF-PAID",
            "lines": [
                {
                    "description": "Designpakke",
                    "quantity": "1",
                    "unit_price": "2000.00",
                    "tax_code": "3",
                }
            ],
        },
    ).json()
    issued_paid = write(
        client, "POST", f"/api/v1/companies/{cid}/faktura/{inv_paid['id']}/utsted"
    ).json()
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{inv_paid['id']}/innbetalinger",
            json={"paid_on": paid_day, "amount": issued_paid["gross_total"]},
        ).status_code
        == 201
    )

    credit_note = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_overdue['id']}/kreditnota",
        json={"note": "Feilfakturert"},
    ).json()

    assert [
        d["id"]
        for d in client.get(
            f"/api/v1/companies/{cid}/faktura", params={"document_type": "kreditnota"}
        ).json()
    ] == [credit_note["id"]]
    assert [
        d["id"]
        for d in client.get(
            f"/api/v1/companies/{cid}/faktura", params={"payment_state": "betalt"}
        ).json()
    ] == [inv_paid["id"]]
    assert [
        d["id"]
        for d in client.get(
            f"/api/v1/companies/{cid}/faktura", params={"party_id": p_beta["id"]}
        ).json()
    ] == [inv_paid["id"]]
    assert [
        d["id"]
        for d in client.get(f"/api/v1/companies/{cid}/faktura", params={"sok": "REF-PAID"}).json()
    ] == [inv_paid["id"]]
    assert [
        d["id"]
        for d in client.get(
            f"/api/v1/companies/{cid}/faktura",
            params={
                "fra": paid_day,
                "til": paid_day,
                "party_id": p_beta["id"],
            },
        ).json()
    ] == [inv_paid["id"]]
    assert (
        client.get(
            f"/api/v1/companies/{cid}/faktura",
            params={"fra": f"{THIS_YEAR - 2}-01-01", "til": f"{THIS_YEAR - 2}-12-31"},
        ).json()
        == []
    )

    # Issue a second genuinely unpaid overdue invoice to verify overdue_only=true.
    inv_still_overdue = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": p_beta["id"],
            "buyer_is_business": False,
            "delivery_date": (today - timedelta(days=20)).isoformat(),
            "delivery_place": "Bergen",
            "issue_date": (today - timedelta(days=20)).isoformat(),
            "due_date": (today - timedelta(days=5)).isoformat(),
            "lines": [
                {
                    "description": "Forfalt",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    ).json()
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/faktura/{inv_still_overdue['id']}/utsted"
        ).status_code
        == 201
    )
    assert [
        d["id"]
        for d in client.get(
            f"/api/v1/companies/{cid}/faktura", params={"overdue_only": "true"}
        ).json()
    ] == [inv_still_overdue["id"]]

    # Create a draft to verify exclude_credited=true hides credit notes and
    # fully credited invoices while keeping drafts and active/paid invoices.
    inv_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": p_beta["id"],
            "buyer_is_business": False,
            "delivery_date": today.isoformat(),
            "delivery_place": "Bergen",
            "lines": [
                {
                    "description": "Utkast",
                    "quantity": "1",
                    "unit_price": "500.00",
                    "tax_code": "3",
                }
            ],
        },
    ).json()
    excluded_ids = {
        d["id"]
        for d in client.get(
            f"/api/v1/companies/{cid}/faktura", params={"exclude_credited": "true"}
        ).json()
    }
    assert excluded_ids == {inv_draft["id"], inv_still_overdue["id"], inv_paid["id"]}
    assert inv_overdue["id"] not in excluded_ids
    assert credit_note["id"] not in excluded_ids

    # Combining document_type=faktura with exclude_credited=true also keeps
    # non-credited invoices (including drafts) and drops credited invoices.
    excluded_faktura_ids = {
        d["id"]
        for d in client.get(
            f"/api/v1/companies/{cid}/faktura",
            params={"document_type": "faktura", "exclude_credited": "true"},
        ).json()
    }
    assert excluded_faktura_ids == {inv_draft["id"], inv_still_overdue["id"], inv_paid["id"]}

    # --- Cashflow filters (direction, fra/til, party_id, sok, include_reversed) ---
    cf_out = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-05",
            "gross_amount": "800.00",
            "description": "Strømregning mars",
            "party_id": p_sup["id"],
        },
    ).json()
    cf_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-06",
            "gross_amount": "500.00",
            "description": "Feilført beløp",
        },
    ).json()
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/cashflow/{cf_rev['id']}/reversal"
        ).status_code
        == 201
    )

    assert [
        c["id"]
        for c in client.get(
            f"/api/v1/companies/{cid}/cashflow",
            params={"direction": "ut", "party_id": p_sup["id"]},
        ).json()
    ] == [cf_out["id"]]
    assert [
        c["id"]
        for c in client.get(
            f"/api/v1/companies/{cid}/cashflow",
            params={"sok": "strømregning"},
        ).json()
    ] == [cf_out["id"]]
    no_rev_ids = {
        c["id"]
        for c in client.get(
            f"/api/v1/companies/{cid}/cashflow",
            params={
                "fra": f"{THIS_YEAR}-03-01",
                "til": f"{THIS_YEAR}-03-31",
                "include_reversed": "false",
            },
        ).json()
    }
    assert cf_out["id"] in no_rev_ids
    assert cf_rev["id"] not in no_rev_ids

    # --- Bilag filters (limit, fra_dato, til_dato) ---
    bilag_march = client.get(
        f"/api/v1/companies/{cid}/bilag",
        params={
            "aar": THIS_YEAR,
            "fra_dato": f"{THIS_YEAR}-03-01",
            "til_dato": f"{THIS_YEAR}-03-31",
            "limit": 1,
        },
    ).json()
    assert len(bilag_march["vouchers"]) == 1
    assert bilag_march["total_count"] >= 3

    # --- Kontoplan filters (klasse, sok, active_only) ---
    kp_class3 = client.get(
        f"/api/v1/companies/{cid}/kontoplan",
        params={"aar": THIS_YEAR, "klasse": 3, "active_only": "true"},
    ).json()
    assert kp_class3["accounts"]
    assert all(acc["number"].startswith("3") and acc["is_active"] for acc in kp_class3["accounts"])
    kp_search = client.get(
        f"/api/v1/companies/{cid}/kontoplan",
        params={"aar": THIS_YEAR, "sok": "1920"},
    ).json()
    assert any(acc["number"] == "1920" for acc in kp_search["accounts"])
    assert all(
        "1920" in acc["number"] or "1920" in acc["description"] for acc in kp_search["accounts"]
    )


# --- 5. Atomic Batch Manual Voucher Posting -----------------------------------------


def test_manual_voucher_batch_success_atomic_rollback_and_approval_hold(
    client: TestClient,
) -> None:
    _, company = _setup(client, email="manual-batch@example.no")
    cid = company["id"]

    # 1) Atomic rollback when index 1 fails validation: zero vouchers committed.
    bad_batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag/batch",
        json={
            "vouchers": [
                {
                    "occurred_on": f"{THIS_YEAR}-05-31",
                    "description": "Gyldig bilag i feilende batch",
                    "explanation": "Skal rulles tilbake når bilag nummer to feiler.",
                    "lines": [
                        {"account_number": "6810", "debit": "1000.00"},
                        {"account_number": "6800", "credit": "1000.00"},
                    ],
                },
                {
                    "occurred_on": f"{THIS_YEAR}-05-31",
                    "description": "Ubalansert bilag",
                    "explanation": "Debet og kredit stemmer ikke her.",
                    "lines": [
                        {"account_number": "6810", "debit": "1000.00"},
                        {"account_number": "6800", "credit": "500.00"},
                    ],
                },
            ]
        },
    )
    assert bad_batch.status_code == 422, bad_batch.text
    bad_body = bad_batch.json()
    assert bad_body["code"] == "invalid_manual_voucher"
    assert bad_body["failed_index"] == 1
    assert any(f["code"] == "ubalanse" for f in bad_body["findings"])

    listed_after_fail = client.get(
        f"/api/v1/companies/{cid}/manuelt-bilag", params={"aar": THIS_YEAR}
    ).json()
    assert listed_after_fail["entries"] == []

    # 2) Valid batch commits all vouchers atomically.
    ok_batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag/batch",
        json={
            "vouchers": [
                {
                    "occurred_on": f"{THIS_YEAR}-05-31",
                    "description": "Omklassifisering mai del 1",
                    "explanation": "Flytter programvarekostnad fra kontorrekvisita til 6810.",
                    "lines": [
                        {"account_number": "6810", "debit": "2400.00"},
                        {"account_number": "6800", "credit": "2400.00"},
                    ],
                },
                {
                    "occurred_on": f"{THIS_YEAR}-05-31",
                    "description": "Omklassifisering mai del 2",
                    "explanation": "Flytter strømkostnad til riktig driftskonto 6340.",
                    "lines": [
                        {"account_number": "6340", "debit": "3000.00"},
                        {"account_number": "6300", "credit": "3000.00"},
                    ],
                },
            ]
        },
    )
    assert ok_batch.status_code == 201, ok_batch.text
    ok_body = ok_batch.json()
    assert ok_body["count"] == 2
    assert len(ok_body["vouchers"]) == 2
    assert ok_body["vouchers"][0]["voucher_no"] != ok_body["vouchers"][1]["voucher_no"]

    # 3) Approval hold when agent key has approval_scopes=("post",).
    key_hdr = agent_header(client, cid, scopes=("read", "write"), approval_scopes=("post",))
    held = client.post(
        f"/api/v1/companies/{cid}/manuelt-bilag/batch",
        json={
            "vouchers": [
                {
                    "occurred_on": f"{THIS_YEAR}-06-30",
                    "description": "Agent-batch til godkjenning",
                    "explanation": "Foreslått av agent for godkjenning.",
                    "lines": [
                        {"account_number": "6810", "debit": "500.00"},
                        {"account_number": "6800", "credit": "500.00"},
                    ],
                }
            ]
        },
        headers={**key_hdr, "Myntos-Note": "Agent-batch"},
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]

    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "done"
    assert approved.json()["result_status"] == 201


# --- 6. Live Outbound Webhook Dispatch & Manual Delivery Retry ----------------------


def test_live_outbound_webhooks_fire_across_business_events_and_support_retry(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WEBHOOK_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()

    _, company = _setup(client, email="live-wh@example.no")
    cid = company["id"]

    captured: list[tuple[str, dict[str, Any], httpx.Request]] = []
    next_status = {"code": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append((request.headers["X-Myntos-Event"], body, request))
        return httpx.Response(next_status["code"], json={"ok": next_status["code"] < 300})

    monkeypatch.setattr(webhooks_api, "_default_transport", lambda: httpx.MockTransport(handler))
    from myntos.domain.webhooks import delivery as webhook_delivery

    monkeypatch.setattr(webhook_delivery, "WEBHOOK_RETRY_BACKOFF_SECONDS", (0.0,))

    created_ep = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Live ERP Hook",
            "url": "https://hooks.example.com/live",
            "events": list(webhook_service.WEBHOOK_EVENTS),
        },
    )
    assert created_ep.status_code == 201, created_ep.text
    secret = created_ep.json()["signing_secret"]
    wid = created_ep.json()["endpoint"]["id"]

    # 1) Issue, pay, and credit a sales invoice ->
    #    faktura.utstedt, faktura.betalt, faktura.kreditert
    today = utc_now().date()
    today_iso = today.isoformat()
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "buyer_name": "Kunde AS",
            "buyer_is_business": False,
            "buyer_address_line": "Storgata 1",
            "buyer_postal_code": "0155",
            "buyer_city": "Oslo",
            "delivery_date": today_iso,
            "delivery_place": "Oslo",
            "lines": [
                {
                    "description": "Tjeneste",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    ).json()
    issued = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{draft['id']}/utsted").json()
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{draft['id']}/innbetalinger",
            json={"paid_on": today_iso, "amount": issued["gross_total"]},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{draft['id']}/kreditnota",
            json={"note": "Retur"},
        ).status_code
        == 201
    )

    # 2) Cashflow payment + manual batch -> bilag.bokfort
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": "varekjop",
                "occurred_on": today_iso,
                "gross_amount": "500.00",
                "description": "Kontorrekvisita",
            },
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/manuelt-bilag/batch",
            json={
                "vouchers": [
                    {
                        "occurred_on": today_iso,
                        "description": "Batch webhook-test",
                        "explanation": "Tester at batch sender bilag.bokfort webhook.",
                        "lines": [
                            {"account_number": "6810", "debit": "400.00"},
                            {"account_number": "6800", "credit": "400.00"},
                        ],
                    }
                ]
            },
        ).status_code
        == 201
    )

    # 3) Supplier invoice post + pay -> leverandorfaktura.bokfort, leverandorfaktura.betalt
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Leverandør AS"},
    ).json()
    sup_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "LEV-100",
            "invoice_date": today_iso,
            "due_date": (today + timedelta(days=14)).isoformat(),
            "type_code": "varekjop",
            "gross_amount": "1250.00",
            "description": "Varekjøp",
        },
    )
    assert sup_inv.status_code == 201, sup_inv.text
    sup_id = sup_inv.json()["id"]
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/leverandorfakturaer/{sup_id}/betalinger",
            json={"paid_on": today_iso, "amount": "1250.00"},
        ).status_code
        == 201
    )

    # 4) Period lock -> periodelas.endret
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas",
            json={"aar": THIS_YEAR, "maaned": 1},
        ).status_code
        == 200
    )

    fired_events = [ev for ev, _, _ in captured]
    for expected_event in (
        "faktura.utstedt",
        "faktura.betalt",
        "faktura.kreditert",
        "bilag.bokfort",
        "leverandorfaktura.bokfort",
        "leverandorfaktura.betalt",
        "periodelas.endret",
    ):
        assert expected_event in fired_events, f"missing live webhook event {expected_event}"

    # Verify HMAC signatures and strictly non-PII payload schema on every captured delivery.
    for ev_name, body, req in captured:
        ts = int(req.headers["X-Myntos-Timestamp"])
        sig = req.headers["X-Myntos-Signature"]
        assert webhook_service.verify_signature(secret, ts, req.content, sig), ev_name
        assert set(body.keys()) == {
            "company_id",
            "event_id",
            "event_type",
            "occurred_at",
            "resource_id",
            "resource_type",
        }
        assert body["company_id"] == cid

    # Verify resource_id from bilag.bokfort is directly fetchable via GET .../bilag/{voucher_id}.
    bilag_body = next(body for ev, body, _ in captured if ev == "bilag.bokfort")
    fetched_voucher = client.get(f"/api/v1/companies/{cid}/bilag/{bilag_body['resource_id']}")
    assert fetched_voucher.status_code == 200

    # 5) Failed delivery -> manual retry via send-pa-nytt succeeds and increments attempts.
    next_status["code"] = 502
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas-opp",
            json={"aar": THIS_YEAR, "maaned": 1, "begrunnelse": "Rette bilag i januar"},
        ).status_code
        == 200
    )
    deliveries = client.get(f"/api/v1/companies/{cid}/webhooks/{wid}/leveringer").json()
    failed_row = next(d for d in deliveries if d["status"] == "failed")
    assert failed_row["attempts"] == webhook_delivery.WEBHOOK_AUTO_RETRY_MAX_ATTEMPTS
    assert failed_row["http_status"] == 502

    # Agent keys cannot call retry endpoint.
    key_hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    refused = client.post(
        f"/api/v1/companies/{cid}/webhooks/{wid}/leveringer/{failed_row['id']}/send-pa-nytt",
        headers=key_hdr,
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == "not_for_agent_keys"

    # Human retry succeeds once receiver returns 200.
    next_status["code"] = 200
    retried = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks/{wid}/leveringer/{failed_row['id']}/send-pa-nytt",
    )
    assert retried.status_code == 200, retried.text
    retried_body = retried.json()
    assert retried_body["status"] == "delivered"
    assert retried_body["http_status"] == 200
    assert retried_body["attempts"] == webhook_delivery.WEBHOOK_AUTO_RETRY_MAX_ATTEMPTS + 1
