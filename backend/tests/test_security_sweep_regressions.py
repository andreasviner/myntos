"""Security regression tests for permission ordering, ZTL path validation, redirects, and limits."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from myntos.api.v1.auth.helpers import _frontend_url, _safe_redirect_path
from myntos.auth import rate_limit
from myntos.core.config import get_settings
from myntos.domain.bank.errors import InvalidOpenBankingRequestError
from myntos.integrations.ztl.errors import _safe_country_code, _safe_path_segment
from tests.conftest import PASSWORD, join_company, register, write


def test_viewer_cannot_exhaust_company_invitation_rate_limit(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Denied invitations from a viewer must not burn the company's hourly invitation quota."""
    monkeypatch.setenv("INVITATION_MAX_PER_COMPANY_PER_HOUR", "2")
    monkeypatch.setenv("INVITATION_MAX_PER_USER_PER_HOUR", "10")
    monkeypatch.setenv("INVITATION_UNVERIFIED_MAX_PER_HOUR", "10")
    get_settings.cache_clear()

    owner = register(client, "owner-rl@example.no", full_name="Eier")
    org_id = owner["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "name": "Kvote AS", "orgnr": "314067630"},
    )
    assert created.status_code == 201
    company_id = created.json()["id"]

    # Invite a viewer (uses 1 of 2 company quota slots) and switch session to the viewer.
    join_company(client, company_id, email="leser-rl@example.no", role="viewer", full_name="Leser")

    # Viewer repeatedly attempts to invite colleagues — must get 403 and consume 0 quota.
    for idx in range(5):
        denied = write(
            client,
            "POST",
            f"/api/v1/companies/{company_id}/invitations",
            json={"email": f"spam-{idx}@example.no", "role": "member"},
        )
        assert denied.status_code == 403

    # Sign back in as owner; remaining company quota slot must still be available.
    relogin = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "owner-rl@example.no", "password": PASSWORD},
    )
    assert relogin.status_code == 200

    invite_second = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={"email": "kollega-rl@example.no", "role": "member"},
    )
    assert invite_second.status_code == 201


@pytest.mark.parametrize("bad_code", ["..", ".", "N1", "NOR", "", "N/", "12"])
def test_ztl_safe_country_code_rejects_non_alpha2(bad_code: str) -> None:
    """ZTL path country codes must strictly match ISO 3166-1 alpha-2."""
    with pytest.raises(InvalidOpenBankingRequestError):
        _safe_country_code(bad_code)


def test_ztl_safe_country_code_normalizes_valid_codes() -> None:
    assert _safe_country_code("no") == "NO"
    assert _safe_country_code(" se ") == "SE"


@pytest.mark.parametrize(
    "bad_segment",
    ["", "   ", ".", "..", "a/b", "a\\b", "../secret", "id\nnewline", "id\x00null"],
)
def test_ztl_safe_path_segment_rejects_traversal_and_control_chars(bad_segment: str) -> None:
    """Dynamic ZTL path segments must reject dot traversal, slashes, and control chars."""
    with pytest.raises(InvalidOpenBankingRequestError):
        _safe_path_segment(bad_segment, label="transaksjons-ID")


def test_ztl_safe_path_segment_preserves_opaque_ids() -> None:
    # Real ZTL encrypted transaction IDs use `enc!!...` and URL-safe symbols.
    encoded = _safe_path_segment("enc!!abc-123_XYZ+foo=bar", label="transaksjons-ID")
    assert encoded == "enc%21%21abc-123_XYZ%2Bfoo%3Dbar"


def test_cross_border_requirements_rejects_dot_traversal_country_code(client: TestClient) -> None:
    """`mottakerland=..` must be rejected by FastAPI validation before reaching ZTL."""
    owner = register(client, "ztl-cc@example.no", full_name="Eier")
    org_id = owner["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "name": "Valuta AS", "orgnr": "311124226"},
    )
    assert created.status_code == 201
    company_id = created.json()["id"]

    res = client.get(
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/valuta-krav",
        params={"mottakerland": ".."},
    )
    assert res.status_code == 422


def test_safe_redirect_path_and_frontend_url_normalize_uppercase_scheme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Uppercase scheme on a trusted portal origin must normalize instead of producing garbage."""
    monkeypatch.setenv("FRONTEND_BASE_URL", "https://myntos.no")
    monkeypatch.setenv("TIMELISTER_BASE_URL", "https://timelister.myntos.no")
    get_settings.cache_clear()

    safe = _safe_redirect_path("HTTPS://timelister.myntos.no/uke/?a=1")
    assert safe == "https://timelister.myntos.no/uke/?a=1"
    assert _frontend_url("HTTPS://timelister.myntos.no/uke/") == "https://timelister.myntos.no/uke/"
    assert _safe_redirect_path("HTTPS://evil.example/phish") is None
    assert _frontend_url("HTTPS://evil.example/phish") == "https://myntos.no/"


def test_inbound_email_webhook_enforces_pre_body_ip_rate_limit(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inbound email webhook must reject IP floods before reading bodies or touching DB."""
    monkeypatch.setattr(rate_limit, "_INBOUND_EMAIL_WEBHOOK_MAX_PER_IP_PER_MINUTE", 2)

    statuses = [
        client.post("/api/v1/webhooks/inbound-email", content=b"raw").status_code for _ in range(3)
    ]
    # First 2 reach handler (503 unconfigured); 3rd is shed by pre-body limiter with 429.
    assert statuses[:2] == [503, 503]
    assert statuses[2] == 429


def test_public_token_endpoints_enforce_pre_db_ip_rate_limit(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Public unauthenticated token routes must shed IP floods before hitting PostgreSQL."""
    monkeypatch.setattr(rate_limit, "_PUBLIC_TOKEN_MAX_PER_IP_PER_MINUTE", 2)

    assert client.get("/api/v1/vis-dokument/nonexistent-token-abc").status_code == 404
    assert client.get("/api/v1/vis-dokument/nonexistent-token-abc").status_code == 404
    assert client.get("/api/v1/vis-dokument/nonexistent-token-abc").status_code == 429
