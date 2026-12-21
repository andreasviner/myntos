"""Mobile OAuth (Google/Microsoft PKCE handoff) and native Sign in with Apple tests."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from collections.abc import Iterator
from datetime import timedelta
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from myntos.api.v1 import auth as auth_endpoints
from myntos.auth.oidc import AppleIdentityVerifier, OidcClient, OidcProfile
from myntos.auth.oidc import client as oidc_client_mod
from myntos.core.clock import utc_now
from myntos.domain.identity.models import IdentityProvider
from tests.conftest import PASSWORD, TEST_ORIGIN, RecordingMailer, register


def _pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .decode("ascii")
        .rstrip("=")
    )
    return verifier, challenge


class StubMobileProvider:
    asserts_email = True

    def __init__(self, code: str = "google") -> None:
        self.code = code
        self.profile = OidcProfile(
            subject=f"{code}-mobile-sub-1",
            email="mobil@gmail.com",
            email_verified=True,
            full_name="Kari Mobil",
        )
        self.expected_nonce: str | None = None

    async def authorization_url(self, *, state: str, nonce: str, code_challenge: str) -> str:
        self.expected_nonce = nonce
        assert code_challenge
        return f"https://{self.code}.test/authorize?state={state}"

    async def exchange_code(self, *, code: str, code_verifier: str, nonce: str) -> OidcProfile:
        assert code_verifier
        assert nonce == self.expected_nonce
        return self.profile


@pytest.fixture
def stub_provider(client: TestClient) -> Iterator[StubMobileProvider]:
    stub = StubMobileProvider()
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._client_for] = lambda: cast(OidcClient, stub)
    yield stub
    app.dependency_overrides.pop(auth_endpoints._client_for, None)


def _start_mobile(client: TestClient, challenge: str, provider: str = "google") -> str:
    resp = client.get(
        f"/api/v1/auth/{provider}/start",
        params={"mobile_challenge": challenge},
        follow_redirects=False,
    )
    assert resp.status_code == 303, resp.text
    location = resp.headers["location"]
    assert location.startswith(f"https://{provider}.test/authorize")
    return str(parse_qs(urlparse(location).query)["state"][0])


def test_mobile_google_oauth_pkce_roundtrip(
    client: TestClient, stub_provider: StubMobileProvider
) -> None:
    register(client, email="mobil@gmail.com", password=PASSWORD, full_name="Kari Mobil")
    client.post("/api/v1/auth/logout", headers={"Origin": TEST_ORIGIN})

    verifier, challenge = _pkce_pair()
    state = _start_mobile(client, challenge, provider="google")

    callback = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "google-auth-code", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 303
    location = callback.headers["location"]
    assert location.startswith("myntos://auth/callback#code=")
    # No web session cookie may leak into the in-app auth sheet.
    assert "myntos_session" not in callback.cookies

    exchange_code = parse_qs(urlparse(location).fragment)["code"][0]

    # Exchange with the matching PKCE verifier mints a Bearer session.
    exchanged = client.post(
        "/api/v1/auth/mobile/exchange",
        json={"code": exchange_code, "code_verifier": verifier, "issue_bearer_token": True},
        headers={"User-Agent": "MyntosMobile/1.0 (iOS)"},
    )
    assert exchanged.status_code == 200, exchanged.text
    body = exchanged.json()
    assert body["session_token"]
    assert body["user"]["email"] == "mobil@gmail.com"
    assert body["user"]["providers"] == ["google"]
    assert len(body["memberships"]) == 1

    # Single-use: replaying the code must fail.
    replay = client.post(
        "/api/v1/auth/mobile/exchange",
        json={"code": exchange_code, "code_verifier": verifier},
    )
    assert replay.status_code == 401


def test_mobile_oauth_refuses_unregistered_account_without_creating_user(
    client: TestClient, stub_provider: StubMobileProvider
) -> None:
    """Mobile OAuth must never register new accounts or organizations on-device."""
    stub_provider.profile = OidcProfile(
        subject="google-mobile-unregistered-sub",
        email="ukjent.mobil@gmail.com",
        email_verified=True,
        full_name="Ukjent Mobil",
    )
    _, challenge = _pkce_pair()
    state = _start_mobile(client, challenge, provider="google")

    callback = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "google-auth-code", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 303
    assert callback.headers["location"] == "myntos://auth/callback?error=no_linked_account"
    assert "myntos_session" not in callback.cookies

    # Verify the address was not registered in the database.
    reg = register(client, email="ukjent.mobil@gmail.com", password=PASSWORD)
    assert reg["user"]["email"] == "ukjent.mobil@gmail.com"


def test_mobile_oauth_succeeds_without_flow_cookie_and_binds_via_pkce(
    client: TestClient, stub_provider: StubMobileProvider
) -> None:
    """iOS ASWebAuthenticationSession can drop redirect Set-Cookie on first visit; PKCE binds it."""
    register(client, email="mobil@gmail.com", password=PASSWORD, full_name="Kari Mobil")
    client.post("/api/v1/auth/logout", headers={"Origin": TEST_ORIGIN})

    verifier, challenge = _pkce_pair()
    state = _start_mobile(client, challenge, provider="google")

    # Simulate iOS dropping the __Host-myntos_flow_* cookie from the 303 /start response.
    client.cookies.clear()

    callback = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "google-auth-code", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 303
    location = callback.headers["location"]
    assert location.startswith("myntos://auth/callback#code="), location
    assert "myntos_session" not in callback.cookies

    exchange_code = parse_qs(urlparse(location).fragment)["code"][0]
    exchanged = client.post(
        "/api/v1/auth/mobile/exchange",
        json={"code": exchange_code, "code_verifier": verifier, "issue_bearer_token": True},
        headers={"User-Agent": "MyntosMobile/1.0 (iOS)"},
    )
    assert exchanged.status_code == 200, exchanged.text
    assert exchanged.json()["session_token"]


def test_mobile_oauth_provider_error_logs_to_drift_without_flow_cookie_once(
    client: TestClient, stub_provider: StubMobileProvider
) -> None:
    """A verified mobile provider error reaches /drift/ even without flow cookie, at most once."""
    from myntos.domain.server_errors.recorder import RECORDER

    RECORDER.take()
    _, challenge = _pkce_pair()
    state = _start_mobile(client, challenge, provider="google")
    client.cookies.clear()

    first = client.get(
        "/api/v1/auth/google/callback",
        params={"error": "server_error", "state": state},
        follow_redirects=False,
    )
    assert first.status_code == 303
    assert first.headers["location"] == "myntos://auth/callback?error=innlogging_avbrutt"
    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert "refused authorization" in recorded[0].template

    # Replaying the consumed state must not record a second /drift/ error.
    replay = client.get(
        "/api/v1/auth/google/callback",
        params={"error": "server_error", "state": state},
        follow_redirects=False,
    )
    assert replay.status_code == 303
    assert RECORDER.take() == []


def test_mobile_oauth_wrong_pkce_verifier_burns_code(
    client: TestClient, stub_provider: StubMobileProvider
) -> None:
    register(client, email="mobil@gmail.com", password=PASSWORD, full_name="Kari Mobil")
    client.post("/api/v1/auth/logout", headers={"Origin": TEST_ORIGIN})

    verifier, challenge = _pkce_pair()
    wrong_verifier, _ = _pkce_pair()
    state = _start_mobile(client, challenge, provider="google")

    callback = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "google-auth-code", "state": state},
        follow_redirects=False,
    )
    exchange_code = parse_qs(urlparse(callback.headers["location"]).fragment)["code"][0]

    bad = client.post(
        "/api/v1/auth/mobile/exchange",
        json={"code": exchange_code, "code_verifier": wrong_verifier},
    )
    assert bad.status_code == 401

    # Even the real verifier is rejected now because the stolen code was burned.
    after = client.post(
        "/api/v1/auth/mobile/exchange",
        json={"code": exchange_code, "code_verifier": verifier},
    )
    assert after.status_code == 401


def test_mobile_oauth_cancel_redirects_to_app_scheme(
    client: TestClient, stub_provider: StubMobileProvider
) -> None:
    _, challenge = _pkce_pair()
    state = _start_mobile(client, challenge, provider="google")

    callback = client.get(
        "/api/v1/auth/google/callback",
        params={"error": "access_denied", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 303
    assert callback.headers["location"] == "myntos://auth/callback?error=innlogging_avbrutt"


def test_mobile_oauth_rejects_invalid_pkce_challenge(
    client: TestClient, stub_provider: StubMobileProvider
) -> None:
    resp = client.get(
        "/api/v1/auth/google/start",
        params={"mobile_challenge": "too-short"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "myntos://auth/callback?error=innlogging_ikke_mulig"


def test_mobile_oauth_enforces_totp_2fa(
    client: TestClient,
    stub_provider: StubMobileProvider,
    outbox: RecordingMailer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cryptography.fernet import Fernet

    from myntos.auth.totp import totp_code
    from myntos.core.config import get_settings

    monkeypatch.setenv("TOTP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()

    register(client, email="mobil@gmail.com", password=PASSWORD)
    # Confirm email address using the mailed verification link so Google login
    # links to the existing account without reclaiming/wiping TOTP.
    assert outbox.sent
    body_text = outbox.sent[-1].text
    verify_token = body_text.split("#token=", maxsplit=1)[1].split()[0]
    verified = client.post("/api/v1/auth/email/verify", json={"token": verify_token})
    assert verified.status_code == 204, verified.text

    # Enable TOTP on the verified account.
    setup = client.post(
        "/api/v1/account/totp/setup",
        json={"password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    )
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    confirm = client.post(
        "/api/v1/account/totp/confirm",
        json={"code": totp_code(secret)},
        headers={"Origin": TEST_ORIGIN},
    )
    assert confirm.status_code == 200, confirm.text
    client.post("/api/v1/auth/logout", headers={"Origin": TEST_ORIGIN})

    # Mobile Google login must redirect with #totp_challenge=...
    _, challenge2 = _pkce_pair()
    s2 = _start_mobile(client, challenge2)
    cb2 = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "c2", "state": s2},
        follow_redirects=False,
    )
    assert cb2.status_code == 303
    assert cb2.headers["location"].startswith("myntos://auth/callback#totp_challenge=")
    totp_token = parse_qs(urlparse(cb2.headers["location"]).fragment)["totp_challenge"][0]

    # Finish 2FA using a recovery code -> receives Bearer session_token.
    recovery = confirm.json()["recovery_codes"][0]
    done = client.post(
        "/api/v1/auth/login/totp",
        json={"challenge_token": totp_token, "code": recovery},
    )
    assert done.status_code == 200, done.text
    assert done.json()["session_token"]


# --- Native Sign in with Apple (real RS256 JWT + JWKS verification) -------------


def _rsa_keypair() -> tuple[rsa.RSAPrivateKey, dict[str, Any]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk_dict = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk_dict["kid"] = "apple-test-kid-1"
    jwk_dict["use"] = "sig"
    jwk_dict["alg"] = "RS256"
    return private_key, {"keys": [jwk_dict]}


def _sign_apple_jwt(
    private_key: rsa.RSAPrivateKey,
    *,
    sub: str,
    raw_nonce: str,
    email: str | None = "ola@privaterelay.appleid.com",
    email_verified: bool | str = "true",
    aud: str = "no.myntos.app",
    iss: str = "https://appleid.apple.com",
    exp_delta: timedelta = timedelta(minutes=10),
    kid: str = "apple-test-kid-1",
) -> str:
    now = utc_now()
    claims: dict[str, Any] = {
        "iss": iss,
        "aud": aud,
        "sub": sub,
        "iat": int(now.timestamp()),
        "exp": int((now + exp_delta).timestamp()),
        "nonce": hashlib.sha256(raw_nonce.encode("utf-8")).hexdigest(),
        "email_verified": email_verified,
    }
    if email is not None:
        claims["email"] = email
    return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": kid})


def test_apple_native_existing_and_returning_signin_and_refuses_unknown(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    private_key, jwks = _rsa_keypair()
    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json=jwks))
    monkeypatch.setattr(oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=transport))

    verifier = AppleIdentityVerifier(audience="no.myntos.app")
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._apple_verifier] = lambda: verifier
    try:
        # Unknown Apple account must be refused with 403 no_linked_account and create no user.
        unknown_nonce = secrets.token_urlsafe(32)
        unknown_token = _sign_apple_jwt(
            private_key,
            sub="001234.unknown-apple.0001",
            raw_nonce=unknown_nonce,
            email="ukjent.apple@privaterelay.appleid.com",
            email_verified="true",
        )
        refused = client.post(
            "/api/v1/auth/apple/native",
            json={
                "identity_token": unknown_token,
                "raw_nonce": unknown_nonce,
                "full_name": "Ukjent Apple",
                "issue_bearer_token": True,
            },
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == "no_linked_account"

        # English localization returns the translated refusal detail.
        unknown_nonce_en = secrets.token_urlsafe(32)
        unknown_token_en = _sign_apple_jwt(
            private_key,
            sub="001234.unknown-apple.0002",
            raw_nonce=unknown_nonce_en,
            email="ukjent.apple.en@privaterelay.appleid.com",
            email_verified="true",
        )
        refused_en = client.post(
            "/api/v1/auth/apple/native",
            headers={"Accept-Language": "en"},
            json={
                "identity_token": unknown_token_en,
                "raw_nonce": unknown_nonce_en,
                "issue_bearer_token": True,
            },
        )
        assert refused_en.status_code == 403, refused_en.text
        assert refused_en.json()["code"] == "no_linked_account"
        assert "No account is linked" in refused_en.json()["detail"]

        # Existing account with matching verified email links Apple and signs in.
        existing = register(
            client,
            email="ola.apple@privaterelay.appleid.com",
            password=PASSWORD,
            full_name="Ola Apple",
        )
        client.post("/api/v1/auth/logout", headers={"Origin": TEST_ORIGIN})

        raw_nonce = secrets.token_urlsafe(32)
        token = _sign_apple_jwt(
            private_key,
            sub="001234.apple-user-sub.5678",
            raw_nonce=raw_nonce,
            email="ola.apple@privaterelay.appleid.com",
            email_verified="true",
        )
        res = client.post(
            "/api/v1/auth/apple/native",
            json={
                "identity_token": token,
                "raw_nonce": raw_nonce,
                "full_name": "Ola Apple",
                "issue_bearer_token": True,
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["session_token"]
        assert body["user"]["id"] == existing["user"]["id"]
        assert body["user"]["email"] == "ola.apple@privaterelay.appleid.com"
        assert body["user"]["full_name"] == "Ola Apple"
        assert body["user"]["email_verified"] is True
        assert body["user"]["providers"] == [IdentityProvider.APPLE.value]

        # Returning sign-in with known sub succeeds even if Apple omits email & name.
        raw_nonce2 = secrets.token_urlsafe(32)
        token2 = _sign_apple_jwt(
            private_key,
            sub="001234.apple-user-sub.5678",
            raw_nonce=raw_nonce2,
            email=None,
        )
        res2 = client.post(
            "/api/v1/auth/apple/native",
            json={"identity_token": token2, "raw_nonce": raw_nonce2},
        )
        assert res2.status_code == 200, res2.text
        assert res2.json()["user"]["id"] == body["user"]["id"]
    finally:
        app.dependency_overrides.pop(auth_endpoints._apple_verifier, None)


def test_apple_native_rejects_bad_nonce_and_audience(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    private_key, jwks = _rsa_keypair()
    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json=jwks))
    monkeypatch.setattr(oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=transport))

    verifier = AppleIdentityVerifier(audience="no.myntos.app")
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._apple_verifier] = lambda: verifier
    try:
        raw_nonce = secrets.token_urlsafe(32)
        token = _sign_apple_jwt(private_key, sub="apple-sub-bad", raw_nonce=raw_nonce)

        # Wrong raw_nonce must fail closed with 401.
        wrong_nonce = client.post(
            "/api/v1/auth/apple/native",
            json={"identity_token": token, "raw_nonce": secrets.token_urlsafe(32)},
        )
        assert wrong_nonce.status_code == 401

        # Wrong audience must fail closed with 401.
        wrong_aud_token = _sign_apple_jwt(
            private_key, sub="apple-sub-aud", raw_nonce=raw_nonce, aud="com.evil.app"
        )
        wrong_aud = client.post(
            "/api/v1/auth/apple/native",
            json={"identity_token": wrong_aud_token, "raw_nonce": raw_nonce},
        )
        assert wrong_aud.status_code == 401
    finally:
        app.dependency_overrides.pop(auth_endpoints._apple_verifier, None)


def test_apple_web_form_post_signin_and_client_secret(client: TestClient) -> None:
    from cryptography.hazmat.primitives.asymmetric import ec

    from myntos.auth.oidc.apple import make_apple_client_secret, parse_apple_form_user

    # 1. Verify ES256 client_secret JWT structure and signature.
    ec_key = ec.generate_private_key(ec.SECP256R1())
    secret_jwt = make_apple_client_secret(
        team_id="Y5XXV88MV9",
        client_id="no.myntos.web",
        key_id="ABC123DEFG",
        private_key=ec_key,
    )
    header = jwt.get_unverified_header(secret_jwt)
    assert header["alg"] == "ES256"
    assert header["kid"] == "ABC123DEFG"
    claims = jwt.decode(
        secret_jwt,
        ec_key.public_key(),
        algorithms=["ES256"],
        audience="https://appleid.apple.com",
        issuer="Y5XXV88MV9",
    )
    assert claims["sub"] == "no.myntos.web"

    # 2. Verify Apple first-login user JSON parser.
    assert (
        parse_apple_form_user('{"name":{"firstName":"Kari","lastName":"Nordmann"}}')
        == "Kari Nordmann"
    )
    assert parse_apple_form_user("not-json") is None

    # 3. Verify full web start -> cross-site POST /api/v1/auth/apple/callback flow.
    stub = StubMobileProvider(code="apple")
    stub.profile = OidcProfile(
        subject="001234.apple-web-sub.9999",
        email="kari.web@privaterelay.appleid.com",
        email_verified=True,
        full_name=None,
    )
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._client_for] = lambda: cast(OidcClient, stub)
    app.dependency_overrides[auth_endpoints._apple_web_client] = lambda: cast(OidcClient, stub)
    try:
        start = client.get("/api/v1/auth/apple/start", follow_redirects=False)
        assert start.status_code == 303, start.text
        state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]

        callback = client.post(
            "/api/v1/auth/apple/callback",
            data={
                "code": "apple-auth-code",
                "state": state,
                "user": json.dumps({"name": {"firstName": "Kari", "lastName": "Appleweb"}}),
            },
            # Real Apple form_post arrives with Origin: https://appleid.apple.com!
            headers={"Origin": "https://appleid.apple.com"},
            follow_redirects=False,
        )
        assert callback.status_code == 303, callback.text
        assert callback.headers["location"] == "https://app.example/nytt-selskap/"

        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        body = me.json()
        assert body["user"]["email"] == "kari.web@privaterelay.appleid.com"
        assert body["user"]["full_name"] == "Kari Appleweb"
        assert body["user"]["providers"] == ["apple"]
    finally:
        app.dependency_overrides.pop(auth_endpoints._client_for, None)
        app.dependency_overrides.pop(auth_endpoints._apple_web_client, None)
