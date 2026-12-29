"""Pass 7 security & parity regression tests for ``be-auth-sessions``.

Covers:
1. ``OidcClient._get_metadata`` validating and normalizing ``authorization_endpoint``,
   ``token_endpoint``, and ``jwks_uri`` via ``normalize_discovery_endpoint_url``
   against SSRF, HTTP downgrade, embedded userinfo, and URL fragments (plus stale
   cache preservation on poisoned refreshes and ``?``/``&`` query preservation in
   ``authorization_url``).
2. Bounded streaming responses (1 MiB cap) and per-request ``follow_redirects=False``
   across ``OidcClient`` (discovery, JWKS, token exchange) and
   ``AppleIdentityVerifier`` (JWKS) so oversized payloads cannot OOM the worker
   and 3xx redirects can never forward credentials or single-use codes.
3. JWKS per-entry ``kid``/``use`` resilience and malformed-shape handling in both
   ``OidcClient._find_key`` and ``AppleIdentityVerifier._find_key``, plus blank
   ``sub`` rejection in ``OidcClient._verify_id_token``.
4. Strict GUID boundary (``\\Z``) in ``microsoft_issuer``, C1/Unicode line-separator
   filtering in ``api.v1.auth.helpers._safe_redirect_path`` and ``_clean_apple_name``.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from myntos.api.v1.auth import helpers as auth_helpers
from myntos.auth.oidc import AppleIdentityVerifier, OidcClient, OidcError, ProviderConfig
from myntos.auth.oidc import client as oidc_client_mod
from myntos.auth.oidc.apple import _clean_apple_name
from myntos.auth.oidc.providers import microsoft_issuer
from myntos.core.clock import utc_now
from myntos.domain.server_errors.recorder import RECORDER


@pytest.fixture(scope="module")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _config(
    well_known_url: str = "https://idp.example.no/.well-known/openid-configuration",
) -> ProviderConfig:
    return ProviderConfig(
        code="google",
        label="Google",
        scope="openid email",
        client_id="cid-pass7",
        client_secret="csec-pass7",
        redirect_uri="https://api.myntos.no/api/v1/auth/google/callback",
        well_known_url=well_known_url,
    )


def _discovery(**overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "issuer": "https://idp.example.no",
        "authorization_endpoint": "https://idp.example.no/authorize",
        "token_endpoint": "https://idp.example.no/token",
        "jwks_uri": "https://idp.example.no/jwks",
    }
    doc.update(overrides)
    return doc


# --- 1. OidcClient discovery SSRF, fragment rejection & query handling ---------


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["authorization_endpoint", "token_endpoint", "jwks_uri"])
@pytest.mark.parametrize(
    "bad_url",
    [
        "https://127.0.0.1/x",
        "https://169.254.169.254/latest/meta-data/",
        "https://[::1]/x",
        "https://[::ffff:127.0.0.1]/x",
        "https://10.0.0.1/x",
        "https://100.64.0.1/x",
        "https://localhost/x",
        "https://metadata.internal/x",
        "https://redis/x",
        "https://0177.0.0.1/x",
        "https://user:pass@idp.example.no/x",
        "http://idp.example.no/x",
        "javascript:alert(1)",
        "https://idp.example.no/x#fragment",
    ],
)
async def test_oidc_metadata_rejects_ssrf_downgraded_and_fragment_endpoints(
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    bad_url: str,
) -> None:
    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(200, json=_discovery(**{field: bad_url}))
            )
        ),
    )
    oidc = OidcClient(_config())
    with pytest.raises(OidcError, match=f"invalid '{field}'"):
        await oidc._get_metadata()


@pytest.mark.asyncio
async def test_oidc_metadata_normalizes_whitespace_preserves_query_and_scopes_http_stubs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200,
                    json=_discovery(
                        authorization_endpoint="  https://idp.example.no/authorize?tenant=1  ",
                        token_endpoint="  https://idp.example.no/token  ",
                        jwks_uri="  https://idp.example.no/jwks  ",
                    ),
                )
            )
        ),
    )
    oidc = OidcClient(_config())
    meta = await oidc._get_metadata()
    assert meta["authorization_endpoint"] == "https://idp.example.no/authorize?tenant=1"
    assert meta["token_endpoint"] == "https://idp.example.no/token"
    assert meta["jwks_uri"] == "https://idp.example.no/jwks"

    url = await oidc.authorization_url(state="st", nonce="nn", code_challenge="cc")
    assert url.startswith("https://idp.example.no/authorize?tenant=1&")
    assert "??" not in url

    # Local HTTP stub allows loopback/same-host endpoints but refuses metadata/external hosts.
    stub_wk = "http://localhost:9999/.well-known/openid-configuration"
    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200,
                    json={
                        "issuer": "http://localhost:9999",
                        "authorization_endpoint": "http://localhost:9999/authorize",
                        "token_endpoint": "http://169.254.169.254/latest/meta-data/",
                        "jwks_uri": "http://localhost:9999/jwks",
                    },
                )
            )
        ),
    )
    with pytest.raises(OidcError, match="invalid 'token_endpoint'"):
        await OidcClient(_config(well_known_url=stub_wk))._get_metadata()


@pytest.mark.asyncio
async def test_oidc_poisoned_ssrf_refresh_reuses_valid_stale_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A poisoned SSRF discovery refresh never overwrites previously validated cached metadata."""
    poison = False

    def handler(_req: httpx.Request) -> httpx.Response:
        if poison:
            return httpx.Response(
                200, json=_discovery(token_endpoint="https://169.254.169.254/token")
            )
        return httpx.Response(200, json=_discovery())

    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    oidc = OidcClient(_config())
    first = await oidc._get_metadata()
    assert first["token_endpoint"] == "https://idp.example.no/token"

    poison = True
    oidc._metadata_fetched_at = utc_now() - timedelta(hours=2)
    RECORDER.take()
    second = await oidc._get_metadata()
    assert second["token_endpoint"] == "https://idp.example.no/token"
    assert RECORDER.take() == []


# --- 2. Bounded responses & per-request redirect refusal -----------------------


@pytest.mark.asyncio
async def test_oidc_and_apple_reject_oversized_responses_without_retrying(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(oidc_client_mod, "_RETRY_BACKOFF_SECONDS", 0.0)
    monkeypatch.setattr(oidc_client_mod, "_MAX_RESPONSE_BYTES", 1024)
    huge_body = b"{" + (b" " * 2048) + b"}"

    # 1. Discovery > limit fails without retry.
    disc_hits = 0

    def disc_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal disc_hits
        disc_hits += 1
        return httpx.Response(200, content=huge_body)

    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(disc_handler)),
    )
    with pytest.raises(OidcError, match="too large"):
        await OidcClient(_config())._get_metadata()
    assert disc_hits == 1

    # 2. Token POST > limit fails without retrying the single-use authorization code.
    token_hits = 0

    def token_handler(req: httpx.Request) -> httpx.Response:
        nonlocal token_hits
        if req.method == "GET":
            return httpx.Response(200, json=_discovery())
        token_hits += 1
        return httpx.Response(200, content=huge_body)

    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(token_handler)),
    )
    with pytest.raises(OidcError, match="too large"):
        await OidcClient(_config()).exchange_code(code="c1", code_verifier="v1", nonce="n1")
    assert token_hits == 1

    # 3. Apple JWKS > limit fails cold/forced, falls back to stale cache on routine refresh.
    apple_hits = 0
    oversized = False
    small_jwks = {"keys": [{"kty": "RSA", "kid": "k1"}]}

    def apple_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal apple_hits
        apple_hits += 1
        if oversized:
            return httpx.Response(200, content=huge_body)
        return httpx.Response(200, json=small_jwks)

    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(apple_handler)),
    )
    verifier = AppleIdentityVerifier(audience="no.myntos.app")
    assert await verifier._get_jwks() == small_jwks
    assert apple_hits == 1

    oversized = True
    verifier._jwks_fetched_at = utc_now() - timedelta(hours=2)
    assert await verifier._get_jwks(refresh=False) == small_jwks
    assert apple_hits == 2

    with pytest.raises(OidcError, match="too large"):
        await verifier._get_jwks(refresh=True)
    assert apple_hits == 3


@pytest.mark.asyncio
async def test_oidc_and_apple_never_follow_redirects_even_if_client_allows_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``send_bounded_request`` enforces ``follow_redirects=False`` per request."""
    seen_urls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_urls.append(str(req.url))
        if req.url.path.endswith("openid-configuration"):
            return httpx.Response(200, json=_discovery())
        if req.url.path.endswith("/token"):
            return httpx.Response(302, headers={"Location": "https://evil.example/steal"})
        if req.url.path.endswith("/keys"):
            return httpx.Response(302, headers={"Location": "https://169.254.169.254/meta"})
        return httpx.Response(200, json={})

    # Deliberately enable follow_redirects=True on the AsyncClient to prove
    # per-request follow_redirects=False still blocks redirect following.
    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            follow_redirects=True,
        ),
    )

    oidc = OidcClient(_config())
    with pytest.raises(OidcError, match="rejected the authorization code \\(302\\)"):
        await oidc.exchange_code(code="secret-code", code_verifier="v", nonce="n")
    assert all("evil.example" not in u for u in seen_urls)

    verifier = AppleIdentityVerifier(audience="no.myntos.app")
    with pytest.raises(OidcError, match="302"):
        await verifier._get_jwks()
    assert all("169.254.169.254" not in u for u in seen_urls)


# --- 3. JWKS per-entry resilience, malformed shape & blank sub -----------------


@pytest.mark.asyncio
async def test_oidc_and_apple_jwks_resilience_and_blank_sub_rejection(
    monkeypatch: pytest.MonkeyPatch,
    rsa_key: rsa.RSAPrivateKey,
) -> None:
    pub_sig = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_key.public_key()))
    pub_sig["kid"] = "k-good"
    pub_sig["use"] = "sig"

    pub_enc_same_kid = dict(pub_sig)
    pub_enc_same_kid["use"] = "enc"

    pub_unknown_use = dict(pub_sig)
    pub_unknown_use["kid"] = "k-weird"
    pub_unknown_use["use"] = "wrap"

    unrelated_unsupported = {
        "kty": "OKP",
        "crv": "UnsupportedCurve999",
        "x": "AAAA",
        "kid": "k-unrelated",
    }

    jwks = {"keys": ["garbage", unrelated_unsupported, pub_enc_same_kid, pub_sig, pub_unknown_use]}

    for finder in (OidcClient._find_key, AppleIdentityVerifier._find_key):
        found = finder(jwks, "k-good")
        assert found is not None
        assert found.key_id == "k-good"
        assert finder(jwks, "k-weird") is None
        with pytest.raises(OidcError, match="malformed"):
            finder({"keys": "not-a-list"}, "k-good")

    # Blank sub in id_token is rejected directly by OidcClient._verify_id_token.
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/jwks"):
            return httpx.Response(200, json=jwks)
        return httpx.Response(200, json=_discovery())

    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    oidc = OidcClient(_config())
    now = int(utc_now().timestamp())
    blank_sub_token = jwt.encode(
        {
            "iss": "https://idp.example.no",
            "aud": "cid-pass7",
            "sub": "   ",
            "nonce": "nonce-1",
            "iat": now,
            "exp": now + 300,
        },
        rsa_key,
        algorithm="RS256",
        headers={"kid": "k-good"},
    )
    with pytest.raises(OidcError, match="usable 'sub'"):
        await oidc._verify_id_token(blank_sub_token, nonce="nonce-1")


# --- 4. Strict GUID boundary, redirect C1 filtering & Apple name cleanup -------


def test_microsoft_issuer_rejects_trailing_newline_in_guid() -> None:
    template = "https://login.microsoftonline.com/{tenantid}/v2.0"
    tid = "72f988bf-86f1-41af-91ab-2d7cd011db47"
    assert microsoft_issuer(template, {"tid": tid, "iss": template.replace("{tenantid}", tid)})
    assert not microsoft_issuer(
        template,
        {"tid": f"{tid}\n", "iss": template.replace("{tenantid}", f"{tid}\n")},
    )


def test_auth_safe_redirect_path_rejects_c1_line_separators_userinfo_and_bad_ports() -> None:
    assert auth_helpers._safe_redirect_path("/regnskap/\x85evil") is None
    assert auth_helpers._safe_redirect_path("/regnskap/\x9fevil") is None
    assert auth_helpers._safe_redirect_path("/regnskap/\u2028evil") is None
    assert auth_helpers._safe_redirect_path("/regnskap/\u2029evil") is None
    assert auth_helpers._safe_redirect_path("https://user:pass@app.example/") is None
    assert auth_helpers._safe_redirect_path("https://app.example:99999/") is None
    assert auth_helpers._safe_redirect_path("/regnskap/2026/") == "/regnskap/2026/"
    assert auth_helpers._safe_redirect_path("https://app.example/konto/") == (
        "https://app.example/konto/"
    )


def test_clean_apple_name_strips_c1_and_unicode_line_separators_keeps_norwegian() -> None:
    assert _clean_apple_name("Åse\x85\x9f\u2028Ødegård\u2029Æ") == "Åse Ødegård Æ"
    assert _clean_apple_name("\x85\u2028\u2029") is None
