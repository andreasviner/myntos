"""Federated sign-in, with the providers themselves stubbed.

The stub replaces exactly one thing: the two network calls to the provider.
Everything else (the ``state``/``nonce``/PKCE round trip, the single-use
attempt row, account linking, session issuance) is the real code path, because
that is where the interesting mistakes live.

The parts a stub cannot check (ID-token signature, issuer, audience) are
covered by the pure tests at the bottom, which exercise the issuer and profile
rules directly. Verifying a real signature would mean minting our own tokens
and re-implementing the verifier in the test.
"""

from collections.abc import Iterator
from datetime import timedelta
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.api.v1 import auth as auth_endpoints
from myntos.auth.oidc import (
    AppleIdentityVerifier,
    OidcClient,
    OidcError,
    OidcProfile,
    ProviderConfig,
)
from myntos.auth.oidc import client as oidc_client_mod
from myntos.auth.oidc.providers import (
    GOOGLE_ISSUERS,
    microsoft_issuer,
    microsoft_profile,
    microsoft_well_known,
)
from myntos.core.clock import utc_now
from myntos.domain.server_errors.recorder import RECORDER
from tests.conftest import (
    PASSWORD,
    TEST_ORIGIN,
    RecordingMailer,
    invite_to_company,
    register,
    write,
)

MICROSOFT_TEMPLATE = "https://login.microsoftonline.com/{tenantid}/v2.0"
TENANT = "72f988bf-86f1-41af-91ab-2d7cd011db47"


class StubProvider:
    """Stands in for a provider's authorization and token endpoints."""

    # Google and Microsoft both carry an address. BankID, which does not, is
    # tested against a stub broker instead, in test_auth_bankid.py.
    asserts_email = True

    def __init__(self, code: str = "google") -> None:
        self.code = code
        self.profile = OidcProfile(
            subject=f"{code}-sub-1",
            email="kari@gmail.com",
            email_verified=True,
            full_name="Kari Nordmann",
        )
        self.expected_nonce: str | None = None
        self.exchanges: list[str] = []
        self.fail_exchange = False

    async def authorization_url(self, *, state: str, nonce: str, code_challenge: str) -> str:
        self.expected_nonce = nonce
        assert code_challenge  # PKCE challenge must be present
        return f"https://{self.code}.test/authorize?state={state}"

    async def exchange_code(self, *, code: str, code_verifier: str, nonce: str) -> OidcProfile:
        self.exchanges.append(code)
        if self.fail_exchange:
            raise OidcError("simulated failure")
        # The backend must send back the verifier and nonce belonging to the
        # attempt that started the flow.
        assert code_verifier
        assert nonce == self.expected_nonce
        return self.profile


@pytest.fixture
def provider(client: TestClient) -> Iterator[StubProvider]:
    stub = StubProvider()
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._client_for] = lambda: cast(OidcClient, stub)
    yield stub
    app.dependency_overrides.pop(auth_endpoints._client_for, None)


def _start(client: TestClient, provider: str = "google", **params: str) -> str:
    """Begin the flow and return the ``state`` the backend generated."""
    response = client.get(f"/api/v1/auth/{provider}/start", params=params, follow_redirects=False)
    assert response.status_code == 303, response.text
    location = response.headers["location"]
    state: str = parse_qs(urlparse(location).query)["state"][0]
    return state


def _callback(client: TestClient, provider: str = "google", **params: str) -> Any:
    return client.get(f"/api/v1/auth/{provider}/callback", params=params, follow_redirects=False)


# --- The flow ---------------------------------------------------------------------


def test_first_login_creates_account_and_organization(
    client: TestClient, provider: StubProvider
) -> None:
    state = _start(client)
    callback = _callback(client, code="auth-code", state=state)
    assert callback.status_code == 303
    assert callback.headers["location"] == "https://app.example/registrert/#ny-konto=google"

    body = client.get("/api/v1/auth/me").json()
    assert body["user"]["email"] == "kari@gmail.com"
    # The provider verified the address, so there is nothing left to confirm.
    assert body["user"]["email_verified"] is True
    # No password: this account can only be reached through the provider so far.
    assert body["user"]["has_password"] is False
    assert body["user"]["providers"] == ["google"]
    # Signing in federated still lands you in an organization.
    assert len(body["memberships"]) == 1
    assert body["memberships"][0]["role"] == "owner"


def test_second_login_reuses_the_same_account(client: TestClient, provider: StubProvider) -> None:
    _callback(client, code="code-1", state=_start(client))
    first_user_id = client.get("/api/v1/auth/me").json()["user"]["id"]
    client.cookies.clear()

    # Same account at the provider, different email there: the subject is what
    # identifies the account, so this must not create a second one.
    provider.profile = OidcProfile(
        subject="google-sub-1",
        email="kari.nordmann@gmail.com",
        email_verified=True,
        full_name="Kari Nordmann",
    )
    second = _callback(client, code="code-2", state=_start(client))
    # Returning sign-ins never carry `#ny-konto=`, so conversions are never
    # double-counted when an existing user signs back in.
    assert second.headers["location"] == "https://app.example/"

    body = client.get("/api/v1/auth/me").json()
    assert body["user"]["id"] == first_user_id
    assert body["user"]["email"] == "kari@gmail.com"
    assert len(body["memberships"]) == 1


def _confirm_address(client: TestClient, outbox: RecordingMailer) -> None:
    """Follow the confirmation link that signing up mailed."""
    marker = "https://app.example/bekreft-epost/#token="
    token = outbox.sent[-1].text.split(marker, maxsplit=1)[1].split()[0]
    confirmed = write(client, "POST", "/api/v1/auth/email/verify", json={"token": token})
    assert confirmed.status_code == 204, confirmed.text


def test_a_provider_links_to_an_existing_password_account(
    client: TestClient, provider: StubProvider, outbox: RecordingMailer
) -> None:
    """One account, two ways in, not two accounts."""
    registered = register(client, "kari@gmail.com", organization_name="Fjord Regnskap AS")
    _confirm_address(client, outbox)
    client.cookies.clear()

    _callback(client, code="auth-code", state=_start(client))
    body = client.get("/api/v1/auth/me").json()

    assert body["user"]["id"] == registered["user"]["id"]
    assert body["user"]["has_password"] is True
    assert body["user"]["providers"] == ["google"]
    assert (
        body["memberships"][0]["organization_id"] == registered["memberships"][0]["organization_id"]
    )

    # And the password still works afterwards.
    client.cookies.clear()
    relogin = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "kari@gmail.com", "password": PASSWORD},
    )
    assert relogin.status_code == 200


def test_a_verified_provider_takes_an_unconfirmed_account_back_from_whoever_made_it(
    client: TestClient, provider: StubProvider
) -> None:
    """Signing up as somebody's address must not be a way into their books later.

    Nobody confirmed the address, so the password is the squatter's. When the
    owner arrives with a provider that vouches for the address, the account
    becomes theirs alone: the password goes, and so does every session.
    """
    squatter = TestClient(client.app, base_url=TEST_ORIGIN)
    registered = register(squatter, "kari@gmail.com")

    _callback(client, code="auth-code", state=_start(client))
    body = client.get("/api/v1/auth/me").json()

    assert body["user"]["id"] == registered["user"]["id"]
    assert body["user"]["has_password"] is False
    assert body["user"]["providers"] == ["google"]
    assert squatter.get("/api/v1/auth/me").status_code == 401
    squatter.cookies.clear()
    relogin = write(
        squatter,
        "POST",
        "/api/v1/auth/login",
        json={"email": "kari@gmail.com", "password": PASSWORD},
    )
    assert relogin.status_code == 401


def test_unverified_email_cannot_take_over_an_existing_account(
    client: TestClient, provider: StubProvider
) -> None:
    """The account-takeover case, refused. This is nOAuth.

    If an unverified provider email were trusted, anyone able to set another
    person's address on an account at the provider could sign in as them.
    """
    register(client, "kari@gmail.com")
    client.cookies.clear()

    provider.profile = OidcProfile(
        subject="attacker-sub",
        email="kari@gmail.com",
        email_verified=False,
        full_name="Ikke Kari",
    )
    callback = _callback(client, code="auth-code", state=_start(client))
    assert callback.status_code == 303
    assert "error=unverified_provider_email" in callback.headers["location"]
    # No session was issued.
    assert client.get("/api/v1/auth/me").status_code == 401


def test_unverified_email_still_gets_its_own_new_account(
    client: TestClient, provider: StubProvider
) -> None:
    """Nothing to take over, so nothing to refuse.

    Microsoft never asserts email verification unless ``xms_edov`` is switched
    on, and refusing here would block those users entirely while buying no
    security: the address is not attached to anything. The account is recorded
    as unverified, which is the honest state.
    """
    provider.profile = OidcProfile(
        subject="ny-sub",
        email="ingen@example.no",
        email_verified=False,
        full_name="Ingen Nordmann",
    )
    callback = _callback(client, code="auth-code", state=_start(client))
    assert callback.status_code == 303

    body = client.get("/api/v1/auth/me").json()
    assert body["user"]["email"] == "ingen@example.no"
    assert body["user"]["email_verified"] is False


def test_taking_an_address_back_with_a_reset_keeps_the_squatter_out(
    client: TestClient, provider: StubProvider, outbox: RecordingMailer
) -> None:
    """A provider that does not vouch for an address can still make the account.

    The owner takes it back with a reset link. The provider login the squatter
    made it with is matched on its subject, never on the address, so it has to
    go with the reset or it is a way straight back in.
    """
    provider.profile = OidcProfile(
        subject="squatter-sub",
        email="kari@example.no",
        email_verified=False,
        full_name="Kari Nordmann",
    )
    _callback(client, code="auth-code", state=_start(client))
    client.cookies.clear()

    owner = TestClient(client.app, base_url=TEST_ORIGIN)
    write(owner, "POST", "/api/v1/auth/password/forgot", json={"email": "kari@example.no"})
    marker = "https://app.example/nytt-passord/#token="
    token = outbox.sent[-1].text.split(marker, maxsplit=1)[1].split()[0]
    reset = write(
        owner,
        "POST",
        "/api/v1/auth/password/reset",
        json={"token": token, "new_password": "et-helt-annet-langt-passord"},
    )
    assert reset.status_code == 204, reset.text

    again = _callback(client, code="auth-code", state=_start(client))

    assert again.headers["location"].endswith("error=unverified_provider_email")
    assert client.get("/api/v1/auth/me").status_code == 401


def test_callback_is_single_use(client: TestClient, provider: StubProvider) -> None:
    """Replaying the callback URL must not mint a second session."""
    state = _start(client)
    assert _callback(client, code="auth-code", state=state).status_code == 303
    client.cookies.clear()

    replay = _callback(client, code="auth-code", state=state)
    assert "error=innlogging_utlopt" in replay.headers["location"]
    assert client.get("/api/v1/auth/me").status_code == 401
    # The code was never exchanged a second time.
    assert provider.exchanges == ["auth-code"]


def test_a_login_finished_in_another_browser_signs_nobody_in(
    client: TestClient, provider: StubProvider
) -> None:
    """The callback URL is a link, and whoever started the flow holds it.

    Opened in somebody else's browser, it signed that browser into the
    starter's account, and whatever they did next was the starter's to read.
    """
    from myntos.domain.server_errors.recorder import RECORDER

    RECORDER.take()
    state = _start(client)
    victim = TestClient(client.app, base_url=TEST_ORIGIN)

    response = _callback(victim, code="auth-code", state=state)

    assert response.headers["location"].endswith("error=innlogging_annen_nettleser")
    assert victim.get("/api/v1/auth/me").status_code == 401
    assert provider.exchanges == []
    # Flow-cookie mismatches on real web attempts reach /drift/ without PII.
    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert "flow cookie" in recorded[0].template
    # And the link is spent: the starter cannot use it afterwards either.
    again = _callback(client, code="auth-code", state=state)
    assert again.headers["location"].endswith("error=innlogging_utlopt")


def test_unknown_state_is_rejected(client: TestClient, provider: StubProvider) -> None:
    # A callback the backend never started: no attempt row, so no exchange.
    response = _callback(client, code="auth-code", state="fabricated-state")
    assert "error=innlogging_utlopt" in response.headers["location"]
    assert provider.exchanges == []


def test_an_attempt_cannot_be_completed_with_a_different_provider(
    client: TestClient, provider: StubProvider
) -> None:
    """A state issued for Google must not be redeemable at Microsoft's callback."""
    state = _start(client, "google")
    response = _callback(client, "microsoft", code="auth-code", state=state)
    assert "error=innlogging_utlopt" in response.headers["location"]
    assert provider.exchanges == []
    assert client.get("/api/v1/auth/me").status_code == 401


def test_user_declining_at_the_provider_lands_on_the_login_page(
    client: TestClient, provider: StubProvider
) -> None:
    response = _callback(client, error="access_denied")
    assert response.status_code == 303
    assert "error=innlogging_avbrutt" in response.headers["location"]


def test_failed_token_exchange_does_not_sign_anyone_in(
    client: TestClient, provider: StubProvider
) -> None:
    provider.fail_exchange = True
    response = _callback(client, code="auth-code", state=_start(client))
    assert "error=innlogging_feilet" in response.headers["location"]
    assert client.get("/api/v1/auth/me").status_code == 401


def test_relative_redirect_is_honoured(client: TestClient, provider: StubProvider) -> None:
    state = _start(client, "google", redirect_to="/regnskap/2026/")
    callback = _callback(client, code="auth-code", state=state)
    assert callback.headers["location"] == "https://app.example/regnskap/2026/"


@pytest.mark.parametrize("hostile", ["https://evil.example/", "//evil.example/", "/\\evil.example"])
def test_absolute_redirect_is_discarded(
    client: TestClient, provider: StubProvider, hostile: str
) -> None:
    """No open redirect: the sign-in link must not be able to point elsewhere.

    It would be a redirect that fires at the exact moment a fresh session
    cookie is set, from our own domain.
    """
    state = _start(client, "google", redirect_to=hostile)
    callback = _callback(client, code="auth-code", state=state)
    assert callback.headers["location"] == "https://app.example/registrert/#ny-konto=google"


def test_federated_signin_does_not_need_an_origin_header(
    client: TestClient, provider: StubProvider
) -> None:
    # The whole flow is GET navigation from the provider's domain, so the
    # origin check must not apply to it.
    state = _start(client)
    callback = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "auth-code", "state": state},
        headers={"Origin": "https://accounts.google.test"},
        follow_redirects=False,
    )
    assert callback.status_code == 303
    assert client.get("/api/v1/auth/me").status_code == 200


def test_a_federated_account_can_take_up_an_invitation_to_a_company(
    client: TestClient, provider: StubProvider
) -> None:
    """Signing in with Google is a way to *have* an account, not to be invited.

    The invitation is to one company, so what the invitee gets is a company
    membership at the invited role, and their own (empty) account alongside it.
    """
    owner = register(client, "kari@example.no", organization_name="Fjord Regnskap AS")
    organization_id = owner["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": organization_id,
            "orgnr": "910000004",
            "name": "Klient En AS",
        },
    )
    assert created.status_code == 201, created.text
    company_id = created.json()["id"]
    token = invite_to_company(client, company_id, email="kari@gmail.com", role="admin")

    invitee = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    _callback(invitee, code="auth-code", state=_start(invitee))
    accepted = write(invitee, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert accepted.status_code == 200

    # The books they were asked to help with, at the role they were asked at,
    # and nothing of the account that asked them.
    theirs = invitee.get("/api/v1/companies").json()
    assert [(company["id"], company["role"]) for company in theirs] == [(company_id, "admin")]
    assert organization_id not in {
        membership["organization_id"] for membership in accepted.json()["memberships"]
    }


# --- Provider rules (pure) ---------------------------------------------------------


def test_google_accepts_both_spellings_of_its_issuer() -> None:
    assert {"https://accounts.google.com", "accounts.google.com"} == GOOGLE_ISSUERS


def test_microsoft_issuer_resolves_the_tenant_template() -> None:
    claims = {"tid": TENANT, "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0"}
    assert microsoft_issuer(MICROSOFT_TEMPLATE, claims)


@pytest.mark.parametrize(
    "claims",
    [
        # Issuer from a different tenant than the token claims.
        {"tid": TENANT, "iss": "https://login.microsoftonline.com/other/v2.0"},
        # No tenant at all.
        {"iss": "https://login.microsoftonline.com/anything/v2.0"},
        # A tid that is not a GUID: the guard that stops a crafted value from
        # rewriting the rest of the issuer URL.
        {
            "tid": "evil.example/v2.0#",
            "iss": "https://login.microsoftonline.com/evil.example/v2.0#/v2.0",
        },
        # The unresolved template itself must never match.
        {"tid": TENANT, "iss": MICROSOFT_TEMPLATE},
    ],
)
def test_microsoft_issuer_rejects_a_mismatch(claims: dict[str, Any]) -> None:
    assert not microsoft_issuer(MICROSOFT_TEMPLATE, claims)


def test_microsoft_single_tenant_issuer_is_plain_equality() -> None:
    concrete = f"https://login.microsoftonline.com/{TENANT}/v2.0"
    assert microsoft_issuer(concrete, {"iss": concrete})
    assert not microsoft_issuer(concrete, {"iss": "https://login.microsoftonline.com/x/v2.0"})


def test_microsoft_email_is_unverified_without_xms_edov() -> None:
    """Entra ID never sends email_verified; absence must not read as verified."""
    profile = microsoft_profile({"sub": "abc", "email": "kari@firma.no", "name": "Kari"})
    assert profile.email_verified is False
    assert profile.email == "kari@firma.no"


def test_microsoft_email_is_verified_with_xms_edov() -> None:
    profile = microsoft_profile({"sub": "abc", "email": "kari@firma.no", "xms_edov": True})
    assert profile.email_verified is True


def test_microsoft_falls_back_to_preferred_username() -> None:
    """Work accounts frequently carry the address there and not in 'email'."""
    profile = microsoft_profile({"sub": "abc", "preferred_username": "kari@firma.no"})
    assert profile.email == "kari@firma.no"


def test_microsoft_without_any_address_is_refused() -> None:
    with pytest.raises(OidcError):
        microsoft_profile({"sub": "abc", "preferred_username": "kari"})


def test_microsoft_well_known_follows_the_tenant() -> None:
    assert microsoft_well_known("common").startswith(
        "https://login.microsoftonline.com/common/v2.0/"
    )
    assert TENANT in microsoft_well_known(TENANT)


# --- OIDC transport resilience & stale-cache fallback ------------------------------


def _apple_test_config() -> ProviderConfig:
    return ProviderConfig(
        code="apple",
        label="Apple",
        scope="name email",
        client_id="no.myntos.web",
        client_secret="test-secret",
        redirect_uri="https://api.myntos.no/api/v1/auth/apple/callback",
        well_known_url="https://appleid.apple.com/.well-known/openid-configuration",
        authorization_params={"response_mode": "form_post"},
        send_pkce=False,
    )


_APPLE_DISCOVERY: dict[str, Any] = {
    "issuer": "https://appleid.apple.com",
    "authorization_endpoint": "https://appleid.apple.com/auth/authorize",
    "token_endpoint": "https://appleid.apple.com/auth/token",
    "jwks_uri": "https://appleid.apple.com/auth/keys",
}


async def test_oidc_discovery_retries_once_on_transient_connect_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A single CDN edge connect timeout retries cleanly without recording an ERROR."""
    monkeypatch.setattr(oidc_client_mod, "_RETRY_BACKOFF_SECONDS", 0.0)
    attempts = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectTimeout("timed out", request=request)
        return httpx.Response(200, json=_APPLE_DISCOVERY)

    monkeypatch.setattr(
        oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    )

    RECORDER.take()
    oidc = OidcClient(_apple_test_config())
    url = await oidc.authorization_url(state="st-1", nonce="nn-1", code_challenge="cc-1")

    assert attempts == 2
    assert url.startswith("https://appleid.apple.com/auth/authorize?")
    assert RECORDER.take() == []


async def test_oidc_discovery_reuses_stale_cache_when_refresh_times_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hourly metadata refresh failures fall back to cached metadata for up to 24 hours."""
    monkeypatch.setattr(oidc_client_mod, "_RETRY_BACKOFF_SECONDS", 0.0)
    calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, json=_APPLE_DISCOVERY)
        raise httpx.ConnectTimeout("timed out", request=request)

    monkeypatch.setattr(
        oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    )

    oidc = OidcClient(_apple_test_config())
    first = await oidc.authorization_url(state="st-1", nonce="nn-1", code_challenge="cc-1")
    assert first.startswith("https://appleid.apple.com/auth/authorize?")

    # Simulate TTL expiry (2 hours old, still inside the 24-hour stale fallback window).
    oidc._metadata_fetched_at = utc_now() - timedelta(hours=2)
    RECORDER.take()

    second = await oidc.authorization_url(state="st-2", nonce="nn-2", code_challenge="cc-2")
    assert second.startswith("https://appleid.apple.com/auth/authorize?")
    assert calls == 3  # 1 initial + 2 failed refresh attempts
    assert RECORDER.take() == []


async def test_oidc_cold_cache_outage_raises_and_records_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real outages with no cached metadata still fail visibly and reach /drift/."""
    monkeypatch.setattr(oidc_client_mod, "_RETRY_BACKOFF_SECONDS", 0.0)
    calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectTimeout("timed out", request=request)

    monkeypatch.setattr(
        oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    )

    RECORDER.take()
    oidc = OidcClient(_apple_test_config())
    with pytest.raises(OidcError, match="could not reach apple"):
        await oidc.authorization_url(state="st-1", nonce="nn-1", code_challenge="cc-1")

    assert calls == 2
    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert "fetch failed" in recorded[0].template


async def test_oidc_jwks_stale_fallback_applies_only_to_routine_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Routine TTL refresh may reuse cached JWKS; forced key-rotation refresh must fail."""
    monkeypatch.setattr(oidc_client_mod, "_RETRY_BACKOFF_SECONDS", 0.0)
    jwks_doc: dict[str, Any] = {"keys": [{"kty": "RSA", "kid": "k1"}]}
    fail_jwks = False

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/keys"):
            if fail_jwks:
                raise httpx.ConnectTimeout("timed out", request=request)
            return httpx.Response(200, json=jwks_doc)
        return httpx.Response(200, json=_APPLE_DISCOVERY)

    monkeypatch.setattr(
        oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    )

    oidc = OidcClient(_apple_test_config())
    assert await oidc._get_jwks() == jwks_doc

    fail_jwks = True
    oidc._jwks_fetched_at = utc_now() - timedelta(hours=2)
    RECORDER.take()
    assert await oidc._get_jwks(refresh=False) == jwks_doc
    assert RECORDER.take() == []

    # Forced refresh (unknown kid) must never hide a key-rotation fetch failure.
    with pytest.raises(OidcError, match="could not reach apple"):
        await oidc._get_jwks(refresh=True)
    assert len(RECORDER.take()) == 1


async def test_oidc_token_exchange_retries_connect_timeout_not_read_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /token retries once when TCP never connected, never after ReadTimeout."""
    monkeypatch.setattr(oidc_client_mod, "_RETRY_BACKOFF_SECONDS", 0.0)
    post_calls = 0

    def _connect_then_reject(request: httpx.Request) -> httpx.Response:
        nonlocal post_calls
        if request.method == "GET":
            return httpx.Response(200, json=_APPLE_DISCOVERY)
        post_calls += 1
        if post_calls == 1:
            raise httpx.ConnectTimeout("connect timed out", request=request)
        return httpx.Response(400, json={"error": "invalid_grant"})

    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(_connect_then_reject)),
    )
    oidc = OidcClient(_apple_test_config())
    with pytest.raises(OidcError, match="rejected the authorization code"):
        await oidc.exchange_code(code="c1", code_verifier="v1", nonce="n1")
    assert post_calls == 2

    read_calls = 0

    def _read_timeout(request: httpx.Request) -> httpx.Response:
        nonlocal read_calls
        if request.method == "GET":
            return httpx.Response(200, json=_APPLE_DISCOVERY)
        read_calls += 1
        raise httpx.ReadTimeout("read timed out", request=request)

    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(_read_timeout)),
    )
    with pytest.raises(OidcError, match="could not reach apple"):
        await oidc.exchange_code(code="c2", code_verifier="v2", nonce="n2")
    assert read_calls == 1


async def test_apple_verifier_jwks_retries_and_falls_back_on_routine_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Native Sign in with Apple JWKS retries transient errors and honors stale fallback."""
    monkeypatch.setattr(oidc_client_mod, "_RETRY_BACKOFF_SECONDS", 0.0)
    jwks_doc: dict[str, Any] = {"keys": [{"kty": "RSA", "kid": "apple-1"}]}
    calls = 0
    always_fail = False

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if always_fail or calls == 1:
            raise httpx.ConnectTimeout("timed out", request=request)
        return httpx.Response(200, json=jwks_doc)

    monkeypatch.setattr(
        oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    )

    RECORDER.take()
    verifier = AppleIdentityVerifier(audience="no.myntos.app")
    assert await verifier._get_jwks() == jwks_doc
    assert calls == 2
    assert RECORDER.take() == []

    always_fail = True
    verifier._jwks_fetched_at = utc_now() - timedelta(hours=2)
    assert await verifier._get_jwks(refresh=False) == jwks_doc
    assert RECORDER.take() == []

    with pytest.raises(OidcError, match="could not reach Apple"):
        await verifier._get_jwks(refresh=True)
    assert len(RECORDER.take()) == 1


async def test_oidc_warm_metadata_is_silent_in_error_recorder_on_startup_blip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Startup discovery prefetch warms the cache when healthy and warns only on blip."""
    monkeypatch.setattr(oidc_client_mod, "_RETRY_BACKOFF_SECONDS", 0.0)

    def _fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    monkeypatch.setattr(
        oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_fail))
    )
    RECORDER.take()
    oidc = OidcClient(_apple_test_config())
    assert await oidc.warm_metadata() is False
    assert RECORDER.take() == []

    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=_APPLE_DISCOVERY))
        ),
    )
    assert await oidc.warm_metadata() is True
    assert oidc._metadata == _APPLE_DISCOVERY
