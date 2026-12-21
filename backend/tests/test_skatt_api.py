"""The ID-porten login that authorizes a submission.

What these tests are really guarding is that a *government* authorization cannot
be obtained by accident: not from a Myntos session alone, not from a replayed
callback URL, not for a different user, and not at an assurance level below the
one Skatteetaten requires. Each of those is a single ``if`` in the route, and
each would be silently absent if nothing asserted it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.api.v1 import skatt as skatt_endpoints
from myntos.auth.idporten.client import GovernmentLogin, IdPortenError
from myntos.auth.idporten.vault import (
    TokenVaultError,
    VaultNotConfiguredError,
    open_sealed,
    seal,
)
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from tests.conftest import PASSWORD, register

PID = "08866995401"
KEY = Fernet.generate_key().decode()


# --- The vault -------------------------------------------------------------------


def test_a_sealed_token_comes_back_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """The round trip, which is the only thing the rest of the flow relies on."""
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", KEY)
    get_settings.cache_clear()
    blob = seal("government-token")
    assert blob != b"government-token"
    assert open_sealed(blob) == "government-token"
    get_settings.cache_clear()


def test_no_key_means_no_storage_rather_than_plaintext(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing key disables the feature; it never falls back to storing it raw.

    This is the whole security posture of the module in one assertion. A helpful
    fallback here would put credentials that authorize filing a tax return into
    a readable column.
    """
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", "")
    get_settings.cache_clear()
    with pytest.raises(VaultNotConfiguredError):
        seal("government-token")
    get_settings.cache_clear()


def test_a_token_sealed_under_another_key_is_an_error_not_a_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rotating the key invalidates in-flight logins, and says so.

    Returning ``None`` would look exactly like "not logged in", which would send
    somebody hunting through the auth flow for a key change.
    """
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", KEY)
    get_settings.cache_clear()
    blob = seal("government-token")
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    with pytest.raises(TokenVaultError):
        open_sealed(blob)
    get_settings.cache_clear()


# --- An unconfigured deployment --------------------------------------------------


def test_status_needs_a_myntos_login(client: TestClient) -> None:
    """The government login is an addition to being signed in, not an alternative."""
    assert client.get("/api/v1/skatt/status").status_code == 401


def test_an_unconfigured_deployment_says_unavailable(client: TestClient) -> None:
    """The frontend must not offer a login it cannot finish.

    Reported rather than 500 or an empty answer: "we do not do this here" is a
    different thing from "you are not logged in", and the UI renders them
    differently.
    """
    register(client)
    body = client.get("/api/v1/skatt/status").json()
    assert body == {
        "available": False,
        "logged_in": False,
        "purposes": [],
        "pid": None,
        "acr": None,
        "expires_at": None,
        # The durable link is reported whatever the deployment does with
        # ID-porten today: turning the feature off does not un-prove what
        # somebody already showed.
        "linked": False,
        "linked_name": None,
        "linked_at": None,
    }


def test_starting_a_login_that_cannot_finish_is_refused_up_front(
    client: TestClient,
) -> None:
    """503 before the redirect, not a failure after BankID.

    Sending somebody through a real authentication and then failing wastes an
    action they cannot undo, and teaches them the product is broken.
    """
    register(client)
    response = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
    assert response.status_code == 503


# --- A configured deployment -----------------------------------------------------


class StubIdPorten:
    """ID-porten, as much of it as these routes touch."""

    def __init__(self) -> None:
        self.login = GovernmentLogin(
            access_token="government-token",
            expires_at=utc_now() + timedelta(minutes=30),
            pid=PID,
            acr="idporten-loa-high",
            subject="subject-1",
            refresh_token=None,
        )
        self.error: Exception | None = None
        self.seen: dict[str, Any] = {}

    async def authorization_url(
        self,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
        ui_locales: str = "nb",
        scope: str | None = None,
    ) -> str:
        self.seen["state"] = state
        self.seen["nonce"] = nonce
        self.seen["code_challenge"] = code_challenge
        self.seen["ui_locales"] = ui_locales
        self.seen["scope"] = scope
        return f"https://test.idporten.no/authorize?state={state}"

    async def exchange_code(self, *, code: str, code_verifier: str, nonce: str) -> GovernmentLogin:
        self.seen["code"] = code
        self.seen["code_verifier"] = code_verifier
        if self.error is not None:
            raise self.error
        return self.login


@pytest.fixture
def idporten(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubIdPorten]:
    """A configured government login, with ID-porten itself stubbed."""
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", KEY)
    get_settings.cache_clear()
    stub = StubIdPorten()
    monkeypatch.setattr(skatt_endpoints, "get_client", lambda: stub)
    monkeypatch.setattr(skatt_endpoints, "is_configured", lambda *a, **k: True)
    yield stub
    get_settings.cache_clear()


def _start(client: TestClient) -> str:
    """Begin a login and return the ``state`` it parked."""
    response = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
    assert response.status_code == 303, response.text
    location = str(response.headers["location"])
    assert location.startswith("https://test.idporten.no/authorize")
    return location.split("state=")[1]


def test_a_started_login_redirects_to_idporten_with_pkce(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """State, nonce and a PKCE challenge all have to reach ID-porten."""
    register(client)
    _start(client)
    assert idporten.seen["state"]
    assert idporten.seen["nonce"]
    assert idporten.seen["code_challenge"]
    # Distinct values, not one token reused for three purposes.
    assert idporten.seen["state"] != idporten.seen["nonce"]


def test_a_completed_login_is_usable_and_names_the_person(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """The point of the whole flow: an authorization the submission code can use."""
    register(client)
    state = _start(client)
    response = client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "https://app.example/organisasjon/"

    body = client.get("/api/v1/skatt/status").json()
    assert body["available"] is True
    assert body["logged_in"] is True
    assert body["pid"] == f"{PID[:6]} *****"
    assert body["acr"] == "idporten-loa-high"


def test_the_status_endpoint_never_returns_the_token(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """Nothing outside the server has any use for it.

    Asserted on the serialised body rather than the model, because a field added
    later would leak through the response before anybody re-read the schema.
    """
    register(client)
    state = _start(client)
    client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )
    raw = client.get("/api/v1/skatt/status").text
    assert "government-token" not in raw


def test_a_replayed_callback_is_refused(client: TestClient, idporten: StubIdPorten) -> None:
    """The attempt is single use, stamped before the code is exchanged."""
    register(client)
    state = _start(client)
    url = f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}"
    assert client.get(url, follow_redirects=False).status_code == 303
    replay = client.get(url, follow_redirects=False)
    assert replay.headers["location"].endswith("error=innlogging_utlopt")


def test_a_login_finished_in_another_browser_stores_nothing(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """The authorize URL is a link anybody can be sent.

    Started by one account and finished by somebody else, it would put the
    second person's ID-porten login, and with it their companies and their
    right to file, on the first account.
    """
    register(client)
    state = _start(client)
    starter = client.cookies.get("myntos_session")
    client.cookies.clear()
    register(client, "ola@example.no", full_name="Ola Nordmann")

    response = client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )

    assert response.headers["location"].endswith("error=innlogging_annen_nettleser")
    assert client.get("/api/v1/skatt/status").json()["logged_in"] is False
    client.cookies.clear()
    started = client.get("/api/v1/skatt/status", headers={"Authorization": f"Bearer {starter}"})
    assert started.json()["logged_in"] is False


def test_a_login_finished_signed_in_as_somebody_else_stores_nothing(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """The browser that started it, but no longer signed in as the account that did."""
    register(client)
    state = _start(client)
    starter = client.cookies.get("myntos_session")
    register(client, "ola@example.no", full_name="Ola Nordmann")

    response = client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )

    assert response.headers["location"].endswith("error=innlogging_annen_konto")
    assert client.get("/api/v1/skatt/status").json()["logged_in"] is False
    client.cookies.clear()
    started = client.get("/api/v1/skatt/status", headers={"Authorization": f"Bearer {starter}"})
    assert started.json()["logged_in"] is False


def test_an_unknown_state_is_refused(client: TestClient, idporten: StubIdPorten) -> None:
    """A callback nobody started cannot produce an authorization."""
    register(client)
    response = client.get(
        "/api/v1/skatt/idporten/callback?code=auth-code&state=never-issued",
        follow_redirects=False,
    )
    assert response.headers["location"].endswith("error=innlogging_utlopt")


def test_too_low_an_assurance_level_stores_nothing(
    client: TestClient, idporten: StubIdPorten, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Skatteetaten requires high, and the check is on what was *reached*.

    A MinID login returns a perfectly valid token at a level that may not file
    anything. Storing it would push the failure to submission time, where the
    person has already reviewed a melding and pressed send.
    """
    monkeypatch.setenv("IDPORTEN_ACR_VALUES", "idporten-loa-high")
    get_settings.cache_clear()
    register(client)
    idporten.login = GovernmentLogin(
        access_token="government-token",
        expires_at=utc_now() + timedelta(minutes=30),
        pid=PID,
        acr="idporten-loa-substantial",
        subject="subject-1",
        refresh_token=None,
    )
    state = _start(client)
    response = client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )
    assert response.headers["location"].endswith("error=for_lav_sikkerhet")
    assert client.get("/api/v1/skatt/status").json()["logged_in"] is False


def test_a_failed_exchange_reports_our_own_error_code(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """ID-porten's text is never reflected into our page."""
    register(client)
    state = _start(client)
    idporten.error = IdPortenError("token endpoint said something detailed")
    response = client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )
    location = response.headers["location"]
    assert location.endswith("error=innlogging_feilet")
    assert "detailed" not in location


def test_a_refusal_is_not_reported_as_a_cancelled_login(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """An unregistered scope is our fault, and must not read as the user's.

    ID-porten refuses the whole authorization request when any requested scope
    is not on the client, and answers by redirecting here with
    ``error=invalid_scope``. Reporting that as "innloggingen ble avbrutt" tells
    the person to try again at something that cannot work, and tells whoever
    has to fix it to look at the wrong thing entirely.
    """
    register(client)
    state = _start(client)
    response = client.get(
        "/api/v1/skatt/idporten/callback"
        f"?state={state}&error=invalid_scope&error_description=Scope+altinn%3Aenduser+not+registered",
        follow_redirects=False,
    )
    location = response.headers["location"]
    assert location.endswith("error=innlogging_ikke_mulig")
    # ID-porten's own wording names scopes and client ids. It belongs in the
    # log, not on a page in front of a customer.
    assert "altinn" not in location
    assert "Scope" not in location


def test_a_failure_returns_to_where_the_login_started(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """The success path always honoured redirect_to; the failure path did not.

    Somebody who pressed "Bekreft selskapet" on /organisasjon/ was dropped on a
    different page holding a message about something they had not done.
    """
    register(client)
    started = client.get(
        "/api/v1/skatt/idporten/start?redirect_to=/organisasjon/%23selskap",
        follow_redirects=False,
    )
    state = started.headers["location"].split("state=")[1]
    # ID-porten returns ``state`` on a refusal too, which is the only reason a
    # failure can find its way back to the page the login started from.
    response = client.get(
        f"/api/v1/skatt/idporten/callback?error=access_denied&state={state}",
        follow_redirects=False,
    )
    # The fragment stays last, or the browser keeps it and drops the query.
    assert response.headers["location"] == (
        "https://app.example/organisasjon/?error=innlogging_avbrutt#selskap"
    )


def test_a_cancelled_login_is_not_an_error_page(client: TestClient, idporten: StubIdPorten) -> None:
    """ID-porten returns ``error`` when the person backs out. Ordinary, not broken."""
    register(client)
    _start(client)
    response = client.get(
        "/api/v1/skatt/idporten/callback?error=access_denied", follow_redirects=False
    )
    assert response.headers["location"].endswith("error=innlogging_avbrutt")


def test_one_user_s_authorization_is_not_another_s(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """The token belongs to the person who authorized it, not to the deployment.

    A regnskapsforer's colleague signing in must not inherit a government login
    somebody else completed - that would be filing in a name nobody consented
    to.
    """
    register(client, "kari@example.no")
    state = _start(client)
    client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )
    assert client.get("/api/v1/skatt/status").json()["logged_in"] is True

    client.cookies.clear()
    register(client, "ola@example.no", organization_name="Ola AS")
    assert client.get("/api/v1/skatt/status").json()["logged_in"] is False


def test_an_expired_token_is_not_a_login(client: TestClient, idporten: StubIdPorten) -> None:
    """ID-porten's own expiry is respected rather than re-decided locally."""
    register(client)
    idporten.login = GovernmentLogin(
        access_token="government-token",
        expires_at=utc_now() - timedelta(seconds=1),
        pid=PID,
        acr="idporten-loa-high",
        subject="subject-1",
        refresh_token=None,
    )
    state = _start(client)
    client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )
    assert client.get("/api/v1/skatt/status").json()["logged_in"] is False


def test_a_crafted_redirect_target_is_dropped(client: TestClient, idporten: StubIdPorten) -> None:
    """Otherwise the callback is an open redirect on our own domain."""
    register(client)
    response = client.get(
        "/api/v1/skatt/idporten/start?redirect_to=https://evil.example",
        follow_redirects=False,
    )
    state = response.headers["location"].split("state=")[1]
    done = client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )
    assert done.headers["location"] == "https://app.example/organisasjon/"


def test_a_site_relative_redirect_target_is_kept(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """The legitimate use: back to the melding the person was working on."""
    register(client)
    response = client.get(
        "/api/v1/skatt/idporten/start?redirect_to=/skatt/mva/2025-1",
        follow_redirects=False,
    )
    state = response.headers["location"].split("state=")[1]
    done = client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )
    assert done.headers["location"] == "https://app.example/skatt/mva/2025-1"


def test_the_stored_token_is_not_readable_in_the_database(
    client: TestClient, idporten: StubIdPorten, database_url: str
) -> None:
    """The reason the column exists at all is that this holds.

    Read straight out of the table rather than through the vault: the assertion
    is about what a database dump would contain.
    """
    import sqlalchemy as sa

    register(client)
    state = _start(client)
    client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )
    engine = sa.create_engine(database_url.replace("sqlite+aiosqlite", "sqlite"))
    with engine.connect() as connection:
        stored = connection.execute(
            sa.text("SELECT sealed_token FROM government_login_attempt")
        ).scalar_one()
    engine.dispose()
    assert stored is not None
    assert b"government-token" not in stored
    assert open_sealed(stored) == "government-token"


def test_the_origin_check_does_not_block_the_callback(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """ID-porten sends a cross-site top-level GET with no Origin we control.

    A GET is a safe method so the CSRF guard does not apply, and this asserts it
    stays that way - tightening the guard to all methods would break the flow in
    a way only a live login would reveal.
    """
    register(client)
    state = _start(client)
    response = client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        headers={"Origin": "https://test.idporten.no"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "https://app.example/organisasjon/"


# --- Mobile ID-porten flow (Bearer -> ASWebAuthenticationSession / Custom Tabs) --


def _register_bearer(client: TestClient, email: str = "mobil@example.no") -> str:
    register(client, email, organization_name="Mobil AS", password=PASSWORD)
    client.cookies.clear()
    login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": PASSWORD, "issue_bearer_token": True},
    )
    assert login.status_code == 200, login.text
    token = login.json()["session_token"]
    assert isinstance(token, str) and token
    client.cookies.clear()
    return token


def test_mobile_idporten_happy_path_completes_without_web_session_cookie(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """A Bearer-authenticated mobile client completes ID-porten in an auth sheet."""
    bearer = _register_bearer(client)
    headers = {"Authorization": f"Bearer {bearer}"}

    started = client.post("/api/v1/skatt/idporten/mobile/start", headers=headers)
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["callback_url"] == "myntos://idporten/callback"
    assert "/api/v1/skatt/idporten/mobile/launch?t=" in body["launch_url"]

    # Simulated ASWebAuthenticationSession: no web session cookie, only the launch URL.
    client.cookies.clear()
    launch_path = body["launch_url"].split("/api/v1/skatt/idporten/mobile/launch", 1)[1]
    launched = client.get(
        f"/api/v1/skatt/idporten/mobile/launch{launch_path}",
        follow_redirects=False,
    )
    assert launched.status_code == 303
    location = str(launched.headers["location"])
    assert location.startswith("https://test.idporten.no/authorize?state=")
    state = location.split("state=")[1]

    # Browser sheet now carries the flow-binding cookie, still with no web session cookie.
    done = client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )
    assert done.status_code == 303
    assert done.headers["location"] == "myntos://idporten/callback?status=ok"

    # Mobile app checks status with Bearer token and has a live ID-porten login.
    client.cookies.clear()
    status_resp = client.get("/api/v1/skatt/status", headers=headers)
    assert status_resp.status_code == 200
    status_body = status_resp.json()
    assert status_body["logged_in"] is True
    assert status_body["pid"] == "088669 *****"
    assert status_body["linked"] is True


def test_mobile_idporten_launch_ticket_is_single_use_and_tamper_proof(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """Launch tickets cannot be replayed or forged."""
    bearer = _register_bearer(client, "replay@example.no")
    started = client.post(
        "/api/v1/skatt/idporten/mobile/start",
        headers={"Authorization": f"Bearer {bearer}"},
    )
    assert started.status_code == 200
    launch_path = started.json()["launch_url"].split("/api/v1/skatt/idporten/mobile/launch", 1)[1]

    first = client.get(f"/api/v1/skatt/idporten/mobile/launch{launch_path}", follow_redirects=False)
    assert first.status_code == 303
    assert str(first.headers["location"]).startswith("https://test.idporten.no/authorize")

    replay = client.get(
        f"/api/v1/skatt/idporten/mobile/launch{launch_path}",
        follow_redirects=False,
    )
    assert replay.status_code == 303
    assert replay.headers["location"] == "myntos://idporten/callback?error=innlogging_utlopt"

    tampered = client.get(
        "/api/v1/skatt/idporten/mobile/launch?t=AAAAAAAAAAAAAAAAAAAA",
        follow_redirects=False,
    )
    assert tampered.status_code == 303
    assert tampered.headers["location"] == "myntos://idporten/callback?error=innlogging_utlopt"


def test_mobile_idporten_launch_malformed_ticket_redirects_without_server_error(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """Missing, short, or overlong launch tickets redirect cleanly and never log 422s to /drift/."""
    from myntos.domain.server_errors.recorder import RECORDER

    cases = [
        "/api/v1/skatt/idporten/mobile/launch",
        "/api/v1/skatt/idporten/mobile/launch?t=",
        "/api/v1/skatt/idporten/mobile/launch?t=invalid",
        f"/api/v1/skatt/idporten/mobile/launch?t={'A' * 2049}",
    ]
    for url in cases:
        response = client.get(url, follow_redirects=False)
        assert response.status_code == 303, url
        assert response.headers["location"] == "myntos://idporten/callback?error=innlogging_utlopt"

    assert RECORDER.take() == []


def test_mobile_idporten_callback_still_enforces_flow_cookie_and_cancel_redirect(
    client: TestClient, idporten: StubIdPorten
) -> None:
    """Missing browser flow cookie is rejected; user cancel redirects back to mobile scheme."""
    bearer = _register_bearer(client, "flow@example.no")
    headers = {"Authorization": f"Bearer {bearer}"}

    started = client.post("/api/v1/skatt/idporten/mobile/start", headers=headers)
    launch_path = started.json()["launch_url"].split("/api/v1/skatt/idporten/mobile/launch", 1)[1]
    launched = client.get(
        f"/api/v1/skatt/idporten/mobile/launch{launch_path}", follow_redirects=False
    )
    state = str(launched.headers["location"]).split("state=")[1]

    # Cancel inside the same auth sheet redirects cleanly to the mobile scheme.
    cancelled = client.get(
        f"/api/v1/skatt/idporten/callback?error=user_cancel&state={state}",
        follow_redirects=False,
    )
    assert cancelled.status_code == 303
    assert cancelled.headers["location"] == "myntos://idporten/callback?error=innlogging_avbrutt"

    # Drop the flow cookie and attempt to finish a fresh mobile flow from another browser.
    started2 = client.post("/api/v1/skatt/idporten/mobile/start", headers=headers)
    launch_path2 = started2.json()["launch_url"].split("/api/v1/skatt/idporten/mobile/launch", 1)[1]
    launched2 = client.get(
        f"/api/v1/skatt/idporten/mobile/launch{launch_path2}", follow_redirects=False
    )
    state2 = str(launched2.headers["location"]).split("state=")[1]
    client.cookies.clear()
    wrong_browser = client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state2}",
        follow_redirects=False,
    )
    assert wrong_browser.status_code == 303
    assert (
        wrong_browser.headers["location"]
        == "myntos://idporten/callback?error=innlogging_annen_nettleser"
    )
    assert client.get("/api/v1/skatt/status", headers=headers).json()["logged_in"] is False


def test_mobile_idporten_start_refuses_unconfigured_deployment(client: TestClient) -> None:
    bearer = _register_bearer(client, "unconf@example.no")
    response = client.post(
        "/api/v1/skatt/idporten/mobile/start",
        headers={"Authorization": f"Bearer {bearer}"},
    )
    assert response.status_code == 503


def test_idporten_error_callback_consumes_attempt_and_blocks_replay(
    client: TestClient,
    idporten: StubIdPorten,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Error callbacks consume the attempt once so replaying state cannot spam ERROR logs."""
    register(client, "replay-err@example.no")
    started = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
    assert started.status_code == 303
    state = idporten.seen["state"]

    with caplog.at_level("ERROR", logger="myntos.api.v1.skatt"):
        first = client.get(
            f"/api/v1/skatt/idporten/callback?state={state}&error=server_error",
            follow_redirects=False,
        )
        assert first.status_code == 303
        assert "error=innlogging_ikke_mulig" in first.headers["location"]
        assert len(caplog.records) == 1

        # Replaying the exact same state + flow cookie must NOT log at ERROR again.
        replay = client.get(
            f"/api/v1/skatt/idporten/callback?state={state}&error=server_error",
            follow_redirects=False,
        )
        assert replay.status_code == 303
        assert "error=innlogging_avbrutt" in replay.headers["location"]
        assert len(caplog.records) == 1
