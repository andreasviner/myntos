"""Purpose-scoped ID-porten logins, concurrent tokens, legacy compatibility, and approval checks."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.api.v1 import aarsregnskap as aarsregnskap_api
from myntos.api.v1 import skatt as skatt_endpoints
from myntos.auth.idporten.client import (
    GovernmentLogin,
    IdPortenClient,
    IdPortenPurpose,
    IdPortenScopeNotConfiguredError,
    required_scopes_for,
    resolve_scope_for_purpose,
    satisfied_purposes,
)
from myntos.auth.idporten.vault import seal
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.integrations.altinn import authorized_parties as parties_module
from myntos.integrations.altinn import tokens as tokens_module
from myntos.integrations.altinn.instances import AppInstanceClient
from myntos.integrations.skatteetaten import mva as mva_module
from tests.conftest import PASSWORD, agent_header, register, write
from tests.test_altinn_authorized_parties import StubAltinn
from tests.test_confirmed_ownership import MINE, PARTIES

KEY = Fernet.generate_key().decode()
PID = "08866995401"
FULL_SCOPES = (
    "profile "
    "altinn:accessmanagement/authorizedparties "
    "altinn:clientdelegations/myclients.read "
    "skatteetaten:mvameldingvalidering "
    "skatteetaten:formueinntekt/skattemelding "
    "altinn:instances.read "
    "altinn:instances.write"
)


class _PurposeStubIdPorten:
    """Stub ID-porten client that records every requested scope and echoes it on callback."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.returned_scope: str | None = None
        self.acr: str = "idporten-loa-high"
        self.token_counter = 0

    async def authorization_url(
        self,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
        ui_locales: str = "nb",
        scope: str | None = None,
    ) -> str:
        self.calls.append(
            {
                "state": state,
                "nonce": nonce,
                "code_challenge": code_challenge,
                "ui_locales": ui_locales,
                "scope": scope,
            }
        )
        return f"https://test.idporten.no/authorize?state={state}"

    async def exchange_code(self, *, code: str, code_verifier: str, nonce: str) -> GovernmentLogin:
        del code, code_verifier, nonce
        self.token_counter += 1
        return GovernmentLogin(
            access_token=f"gov-token-{self.token_counter}",
            expires_at=utc_now() + timedelta(minutes=30),
            pid=PID,
            acr=self.acr,
            subject="subject-purpose",
            refresh_token=None,
            scope=self.returned_scope,
        )


@pytest.fixture
def purpose_env(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[_PurposeStubIdPorten, StubAltinn]]:
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", KEY)
    monkeypatch.setenv("IDPORTEN_SCOPES", FULL_SCOPES)
    monkeypatch.setenv(
        "ALTINN_MVA_APP_URL", "https://skd.apps.tt02.altinn.no/skd/mva-melding-innsending-v1"
    )
    monkeypatch.setenv("SKATTEETATEN_MVA_API_BASE_URL", "https://idporten-api-test.sits.no")
    monkeypatch.setenv("SKATTEETATEN_API_BASE_URL", "https://api-test.sits.no")
    monkeypatch.setenv("SKATTEETATEN_IDPORTEN_API_BASE_URL", "https://idporten-api-test.sits.no")
    monkeypatch.setenv(
        "ALTINN_SKATTEMELDING_APP_URL",
        "https://skd.apps.tt02.altinn.no/skd/formueinntekt-skattemelding-v2",
    )
    monkeypatch.setenv(
        "ALTINN_AARSREGNSKAP_APP_URL",
        "https://brg.apps.tt02.altinn.no/brg/aarsregnskap-vanlig-202406",
    )
    get_settings.cache_clear()

    idp = _PurposeStubIdPorten()
    altinn = StubAltinn()
    altinn.payload = PARTIES
    monkeypatch.setattr(skatt_endpoints, "get_client", lambda: idp)
    monkeypatch.setattr(skatt_endpoints, "is_configured", lambda *a, **k: True)
    monkeypatch.setattr(aarsregnskap_api, "idporten_is_configured", lambda *a, **k: True)
    monkeypatch.setattr(
        parties_module,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(altinn)),
    )
    monkeypatch.setattr(
        tokens_module,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(altinn)),
    )
    yield idp, altinn
    get_settings.cache_clear()


def _complete_login(client: TestClient, *, purpose: IdPortenPurpose | None = None) -> None:
    url = "/api/v1/skatt/idporten/start"
    if purpose is not None:
        url += f"?purpose={purpose}"
    started = client.get(url, follow_redirects=False)
    assert started.status_code == 303, started.text
    location = str(started.headers["location"])
    assert location.startswith("https://test.idporten.no/authorize?state="), location
    state = location.split("state=")[1]
    done = client.get(
        f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )
    assert done.status_code == 303, done.text
    assert "error=" not in str(done.headers["location"]), done.headers["location"]


# --- Scope resolution unit tests --------------------------------------------------


def test_resolve_scope_for_each_purpose_is_strictly_minimal() -> None:
    full = Settings(idporten_scopes=FULL_SCOPES)

    identitet = resolve_scope_for_purpose("identitet", full).split()
    assert identitet == ["openid", "profile"]

    bekreft = resolve_scope_for_purpose("bekreft", full).split()
    assert bekreft == ["openid", "altinn:accessmanagement/authorizedparties", "profile"]
    assert "altinn:instances.read" not in bekreft
    assert "altinn:instances.write" not in bekreft
    assert not any(s.startswith("skatteetaten:") for s in bekreft)

    klienter = resolve_scope_for_purpose("klienter", full).split()
    assert klienter == [
        "openid",
        "altinn:clientdelegations/myclients.read",
        "profile",
        "altinn:accessmanagement/authorizedparties",
    ]

    aarsregnskap = resolve_scope_for_purpose("aarsregnskap", full).split()
    assert aarsregnskap == ["openid", "altinn:instances.read", "altinn:instances.write", "profile"]
    assert not any(s.startswith("skatteetaten:") for s in aarsregnskap)

    mva = resolve_scope_for_purpose("mva", full).split()
    assert mva == [
        "openid",
        "skatteetaten:mvameldingvalidering",
        "altinn:instances.read",
        "altinn:instances.write",
        "profile",
    ]
    assert "skatteetaten:formueinntekt/skattemelding" not in mva
    assert "altinn:accessmanagement/authorizedparties" not in mva

    skattemelding = resolve_scope_for_purpose("skattemelding", full).split()
    assert skattemelding == [
        "openid",
        "skatteetaten:formueinntekt/skattemelding",
        "altinn:instances.read",
        "altinn:instances.write",
        "profile",
    ]
    assert "skatteetaten:mvameldingvalidering" not in skattemelding
    assert "altinn:accessmanagement/authorizedparties" not in skattemelding

    # Omitted purpose keeps full configured scopes for legacy callers.
    legacy = resolve_scope_for_purpose(None, full).split()
    assert set(legacy) == {"openid", *FULL_SCOPES.split()}

    # Minimal unit-test setup with empty IDPORTEN_SCOPES still produces required scopes.
    minimal = Settings(idporten_scopes="")
    assert resolve_scope_for_purpose("identitet", minimal).split() == ["openid"]
    assert resolve_scope_for_purpose("bekreft", minimal).split() == [
        "openid",
        "altinn:accessmanagement/authorizedparties",
    ]


def test_resolve_scope_fails_fast_when_required_scope_not_configured() -> None:
    narrow = Settings(idporten_scopes="profile altinn:accessmanagement/authorizedparties")
    assert resolve_scope_for_purpose("bekreft", narrow).split() == [
        "openid",
        "altinn:accessmanagement/authorizedparties",
        "profile",
    ]
    with pytest.raises(IdPortenScopeNotConfiguredError, match="skatteetaten:mvameldingvalidering"):
        resolve_scope_for_purpose("mva", narrow)


async def test_idporten_client_authorization_url_honours_scope_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = IdPortenClient(
        client_id="cid",
        redirect_uri="https://api.example/callback",
        well_known_url="https://test.idporten.no/.well-known/openid-configuration",
        scope="openid " + FULL_SCOPES,
        acr_values="idporten-loa-high",
        client_secret="secret",
    )

    async def fake_metadata() -> dict[str, Any]:
        return {
            "authorization_endpoint": "https://test.idporten.no/authorize",
            "token_endpoint": "https://test.idporten.no/token",
            "jwks_uri": "https://test.idporten.no/jwks",
            "issuer": "https://test.idporten.no",
        }

    monkeypatch.setattr(client, "_get_metadata", fake_metadata)

    narrow_url = await client.authorization_url(
        state="s1",
        nonce="n1",
        code_challenge="c1",
        scope="openid altinn:accessmanagement/authorizedparties profile",
    )
    params = parse_qs(urlparse(narrow_url).query)
    assert params["scope"] == ["openid altinn:accessmanagement/authorizedparties profile"]

    default_url = await client.authorization_url(state="s2", nonce="n2", code_challenge="c2")
    default_params = parse_qs(urlparse(default_url).query)
    assert default_params["scope"] == ["openid " + FULL_SCOPES]


def test_satisfied_purposes_handles_explicit_and_legacy_none_scopes() -> None:
    assert satisfied_purposes({"openid"}) == ["identitet"]
    assert satisfied_purposes(set(required_scopes_for("bekreft"))) == ["identitet", "bekreft"]
    assert satisfied_purposes(set(required_scopes_for("mva"))) == [
        "identitet",
        "mva",
        "aarsregnskap",
    ]
    # Legacy row with granted_scope=None: all configured purposes (or all when unconfigured).
    assert satisfied_purposes(
        None, configured_scopes={"altinn:accessmanagement/authorizedparties"}
    ) == [
        "identitet",
        "bekreft",
    ]
    assert satisfied_purposes(None, configured_scopes=set()) == [
        "identitet",
        "bekreft",
        "klienter",
        "mva",
        "skattemelding",
        "aarsregnskap",
    ]


# --- End-to-end purpose isolation & coexistence -----------------------------------


def test_bekreft_token_confirms_company_but_cannot_file_mva_skattemelding_or_aarsregnskap(
    client: TestClient,
    purpose_env: tuple[_PurposeStubIdPorten, StubAltinn],
) -> None:
    idp, _ = purpose_env
    session = register(client, "purpose@example.no")
    org_id = session["memberships"][0]["organization_id"]
    last_year = date.today().year - 1
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": MINE,
            "name": "Nordmann Consulting AS",
            "first_financial_year": last_year,
            "vat_registered": True,
            "organisation_form": "AS",
        },
    ).json()
    cid = company["id"]

    # 1. Start a bekreft login: only openid + authorizedparties + profile are requested.
    _complete_login(client, purpose="bekreft")
    assert idp.calls[-1]["scope"] == "openid altinn:accessmanagement/authorizedparties profile"

    # 2. Status reflects bekreft & identitet, NOT mva/skattemelding/aarsregnskap.
    status_bekreft = client.get("/api/v1/skatt/status?purpose=bekreft").json()
    assert status_bekreft["logged_in"] is True
    assert status_bekreft["purposes"] == ["identitet", "bekreft"]

    status_mva = client.get("/api/v1/skatt/status?purpose=mva").json()
    assert status_mva["logged_in"] is False
    assert status_mva["purposes"] == ["identitet", "bekreft"]

    # 3. bekreft token works for authorized-parties and POST /companies/{id}/bekreft.
    parties = client.get("/api/v1/skatt/altinn/authorized-parties")
    assert parties.status_code == 200, parties.text
    confirmed = write(client, "POST", f"/api/v1/companies/{cid}/bekreft")
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["verified"] is True

    # 4. Same bekreft-only token is refused (409 without code) on MVA, skattemelding, årsregnskap.
    mva_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/termin/kontroll",
        json={"aar": last_year, "termin": 1},
    )
    assert mva_res.status_code == 409, mva_res.text
    assert "code" not in mva_res.json()

    sm_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/hent-fjoraret",
        json={"aar": last_year},
    )
    assert sm_res.status_code == 409, sm_res.text
    assert "code" not in sm_res.json()

    # Årsregnskap overview reports id_porten_logged_in=False with a bekreft-only token.
    aar_overview = client.get(f"/api/v1/companies/{cid}/aarsregnskap?aar={last_year}").json()
    assert aar_overview["id_porten_logged_in"] is False

    # Close the year and save draft fields so årsregnskap reaches the ID-porten check.
    ib = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "lines": [
                {"account_number": "1920", "debit": "30000.00", "credit": "0.00"},
                {"account_number": "2000", "debit": "0.00", "credit": "30000.00"},
            ],
        },
    )
    assert ib.status_code == 201, ib.text
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning",
        json={"aar": last_year, "skattekostnad": "0.00", "bekreftet": True},
    )
    assert closed.status_code == 201, closed.text
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={
            "aar": last_year,
            "approval_date": f"{last_year + 1}-04-15",
            "confirming_representative": "Kari Nordmann",
            "contact_email": "kari@example.no",
        },
    )
    aar_now = client.get(f"/api/v1/companies/{cid}/aarsregnskap?aar={last_year}").json()
    assert aar_now["blocked"] is False, aar_now["findings"]
    aar_send = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/send",
        json={
            "aar": last_year,
            "aarsresultat": aar_now["aarsresultat"],
            "sum_eiendeler": aar_now["sum_eiendeler"],
            "bekreftet": True,
        },
    )
    assert aar_send.status_code == 409, aar_send.text
    assert "code" not in aar_send.json()

    # Once an aarsregnskap-scoped login is completed, overview flips to True.
    _complete_login(client, purpose="aarsregnskap")
    assert (
        client.get(f"/api/v1/companies/{cid}/aarsregnskap?aar={last_year}").json()[
            "id_porten_logged_in"
        ]
        is True
    )


def test_concurrent_purpose_tokens_coexist_and_legacy_rows_stay_usable(
    client: TestClient,
    purpose_env: tuple[_PurposeStubIdPorten, StubAltinn],
    database_url: str,
) -> None:
    idp, _ = purpose_env
    register(client, "coexist@example.no")

    # Mint a bekreft token first, then an mva token second.
    _complete_login(client, purpose="bekreft")
    _complete_login(client, purpose="mva")
    assert idp.calls[-1]["scope"] == (
        "openid skatteetaten:mvameldingvalidering "
        "altinn:instances.read altinn:instances.write profile"
    )

    # Both bekreft and mva remain live simultaneously; skattemelding is still False.
    overall = client.get("/api/v1/skatt/status").json()
    assert overall["logged_in"] is True
    assert overall["purposes"] == ["identitet", "bekreft", "mva", "aarsregnskap"]
    assert client.get("/api/v1/skatt/status?purpose=bekreft").json()["logged_in"] is True
    assert client.get("/api/v1/skatt/status?purpose=mva").json()["logged_in"] is True
    assert client.get("/api/v1/skatt/status?purpose=aarsregnskap").json()["logged_in"] is True
    assert client.get("/api/v1/skatt/status?purpose=skattemelding").json()["logged_in"] is False

    # Legacy row (granted_scope IS NULL) satisfies every configured purpose.
    engine = sa.create_engine(database_url.replace("sqlite+aiosqlite", "sqlite"))
    with engine.begin() as conn:
        user_id = conn.execute(sa.text("SELECT id FROM app_user")).scalar_one()
        conn.execute(sa.text("DELETE FROM government_login_attempt"))
        now = utc_now()
        conn.execute(
            sa.text(
                "INSERT INTO government_login_attempt "
                "(user_id, state, nonce, code_verifier, created_at, expires_at, consumed_at, "
                "sealed_token, token_expires_at, sealed_pid, acr, requested_scope, granted_scope) "
                "VALUES (:uid, 'legacy-s', 'legacy-n', 'verifier', :now, :exp, :now, "
                ":tok, :texp, :spid, 'idporten-loa-high', NULL, NULL)"
            ),
            {
                "uid": user_id,
                "now": now,
                "exp": now + timedelta(minutes=10),
                "tok": seal("legacy-full-token"),
                "texp": now + timedelta(minutes=30),
                "spid": seal(PID),
            },
        )
    engine.dispose()

    legacy_status = client.get("/api/v1/skatt/status?purpose=skattemelding").json()
    assert legacy_status["logged_in"] is True
    assert legacy_status["purposes"] == [
        "identitet",
        "bekreft",
        "klienter",
        "mva",
        "skattemelding",
        "aarsregnskap",
    ]


def test_missing_scope_in_config_fails_fast_on_start_and_mobile_start(
    client: TestClient,
    purpose_env: tuple[_PurposeStubIdPorten, StubAltinn],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    idp, _ = purpose_env
    monkeypatch.setenv("IDPORTEN_SCOPES", "profile altinn:accessmanagement/authorizedparties")
    get_settings.cache_clear()

    register(client, "missingscope@example.no", password=PASSWORD)
    resp = client.get(
        "/api/v1/skatt/idporten/start?purpose=mva&redirect_to=/mva/",
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "https://app.example/mva/?error=innlogging_ikke_mulig"
    assert idp.calls == []

    # Mobile start refuses with 503 (localized in EN too).
    client.cookies.clear()
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "missingscope@example.no", "password": PASSWORD, "issue_bearer_token": True},
    )
    bearer = login.json()["session_token"]
    mobile_refused = client.post(
        "/api/v1/skatt/idporten/mobile/start",
        json={"purpose": "mva"},
        headers={"Authorization": f"Bearer {bearer}", "Accept-Language": "en"},
    )
    assert mobile_refused.status_code == 503
    assert "not configured for this purpose" in mobile_refused.json()["detail"]

    # Mobile start with a configured purpose passes narrowed scope on launch.
    mobile_ok = client.post(
        "/api/v1/skatt/idporten/mobile/start",
        json={"purpose": "bekreft"},
        headers={"Authorization": f"Bearer {bearer}"},
    )
    assert mobile_ok.status_code == 200, mobile_ok.text
    launch_path = mobile_ok.json()["launch_url"].split("/api/v1/skatt/idporten/mobile/launch", 1)[1]
    launched = client.get(
        f"/api/v1/skatt/idporten/mobile/launch{launch_path}",
        follow_redirects=False,
    )
    assert launched.status_code == 303
    assert idp.calls[-1]["scope"] == "openid altinn:accessmanagement/authorizedparties profile"


# --- Agent approval pre-check with purpose-scoped ID-porten logins ----------------


def test_agent_approval_rejects_wrong_purpose_login_and_accepts_matching_purpose(
    client: TestClient,
    purpose_env: tuple[_PurposeStubIdPorten, StubAltinn],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _ = purpose_env
    session = register(client, "approvals-purpose@example.no")
    org_id = session["memberships"][0]["organization_id"]
    last_year = date.today().year - 1
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": MINE,
            "name": "Approval Purpose AS",
            "first_financial_year": last_year,
            "vat_registered": True,
            "organisation_form": "AS",
        },
    ).json()
    cid = company["id"]
    key_hdr = agent_header(client, cid, scopes=("read", "write", "post"))

    # Hold one MVA check and one skattemelding prior-year fetch via agent key.
    mva_held = client.post(
        f"/api/v1/companies/{cid}/mva/termin/kontroll",
        json={"aar": last_year, "termin": 1},
        headers=key_hdr,
    )
    assert mva_held.status_code == 202, mva_held.text
    mva_waiting = client.get(mva_held.headers["Location"], headers=key_hdr).json()
    assert mva_waiting["needs_id_porten"] is True
    assert mva_waiting["id_porten_purpose"] == "mva"

    sm_held = client.post(
        f"/api/v1/companies/{cid}/skattemelding/hent-fjoraret",
        json={"aar": last_year},
        headers=key_hdr,
    )
    assert sm_held.status_code == 202, sm_held.text
    sm_waiting = client.get(sm_held.headers["Location"], headers=key_hdr).json()
    assert sm_waiting["needs_id_porten"] is True
    assert sm_waiting["id_porten_purpose"] == "skattemelding"

    # With a bekreft-only login, BOTH approvals refuse with 409 id_porten_login_required.
    _complete_login(client, purpose="bekreft")
    for waiting in (mva_waiting, sm_waiting):
        refused = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/godkjenninger/{waiting['id']}/godkjenn",
            json={"files": []},
        )
        assert refused.status_code == 409, refused.text
        assert refused.json()["code"] == "id_porten_login_required"
        assert (
            client.get(f"/api/v1/companies/{cid}/godkjenninger/{waiting['id']}").json()["status"]
            == "pending"
        )

    # Stub MVA validation transport so approving with an mva-scoped login completes end-to-end.
    valid_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<valideringsresultat xmlns="no:skatteetaten:fastsetting:avgift:mva:'
        b'valideringsresultat:v1">'
        b"<status>ingen avvik</status>"
        b"</valideringsresultat>"
    )

    def mva_transport(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, content=valid_xml)

    monkeypatch.setattr(
        mva_module,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(mva_transport)),
    )
    monkeypatch.setattr(
        mva_module,
        "build_client",
        lambda settings=None: mva_module.MvaMeldingClient(
            validation_base_url="https://idporten-api-test.sits.no",
            app=AppInstanceClient("https://skd.apps.tt02.altinn.no/skd/mva-melding-innsending-v1"),
        ),
    )

    # Mint an mva-scoped login: MVA approval succeeds, skattemelding approval is STILL refused!
    _complete_login(client, purpose="mva")
    sm_still_refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{sm_waiting['id']}/godkjenn",
        json={"files": []},
    )
    assert sm_still_refused.status_code == 409, sm_still_refused.text
    assert sm_still_refused.json()["code"] == "id_porten_login_required"

    mva_approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{mva_waiting['id']}/godkjenn",
        json={"files": []},
    )
    assert mva_approved.status_code == 200, mva_approved.text
    assert mva_approved.json()["status"] == "done"
    assert mva_approved.json()["result"]["status"] == "validert"

    # Also verify årsregnskap approval exposes id_porten_purpose="aarsregnskap"
    # and rejects a bekreft-only login.
    aar_held = client.post(
        f"/api/v1/companies/{cid}/aarsregnskap/send",
        json={
            "aar": last_year,
            "aarsresultat": 0,
            "sum_eiendeler": 0,
            "bekreftet": True,
        },
        headers=key_hdr,
    )
    assert aar_held.status_code == 202, aar_held.text
    aar_waiting = client.get(aar_held.headers["Location"], headers=key_hdr).json()
    assert aar_waiting["needs_id_porten"] is True
    assert aar_waiting["id_porten_purpose"] == "aarsregnskap"


async def test_exchange_code_captures_granted_scope_from_token_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from myntos.auth.idporten import client as idp_client_module

    client = IdPortenClient(
        client_id="cid",
        redirect_uri="https://api.example/callback",
        well_known_url="https://test.idporten.no/.well-known/openid-configuration",
        scope="openid " + FULL_SCOPES,
        acr_values="idporten-loa-high",
        client_secret="secret",
    )

    async def fake_metadata() -> dict[str, Any]:
        return {
            "authorization_endpoint": "https://test.idporten.no/authorize",
            "token_endpoint": "https://test.idporten.no/token",
            "jwks_uri": "https://test.idporten.no/jwks",
            "issuer": "https://test.idporten.no",
        }

    async def fake_verify(id_token: str, *, nonce: str) -> dict[str, Any]:
        del id_token, nonce
        return {"sub": "sub-1", "pid": PID, "acr": "idporten-loa-high", "name": "Kari"}

    def token_handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(
            200,
            json={
                "access_token": "tok-123",
                "id_token": "fake-jwt",
                "expires_in": 1800,
                "scope": "openid altinn:accessmanagement/authorizedparties",
            },
        )

    monkeypatch.setattr(client, "_get_metadata", fake_metadata)
    monkeypatch.setattr(client, "_verify_id_token", fake_verify)
    monkeypatch.setattr(
        idp_client_module,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(token_handler)),
    )

    login = await client.exchange_code(code="c", code_verifier="v", nonce="n")
    assert login.scope == "openid altinn:accessmanagement/authorizedparties"
