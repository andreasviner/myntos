"""Pass 1 security & reliability regression tests for ``be-auth-digdir-altinn``."""

from __future__ import annotations

import gzip
import json
import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import jwt
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import skatt as skatt_endpoints
from myntos.api.v1 import systembruker as systembruker_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import _digdir_check_filings, digdir_check, digdir_key
from myntos.auth.idporten import client as idp_client_mod
from myntos.auth.idporten import testid
from myntos.auth.idporten.client import GovernmentLogin, IdPortenClient, IdPortenError
from myntos.auth.maskinporten import client as mp_client_mod
from myntos.auth.maskinporten.client import JwtGrantTokenProvider, MaskinportenError
from myntos.auth.signing_keys import SigningKey, check_key_file_age, load_signing_key
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.identity.models import User, UserGovernmentIdentity
from myntos.domain.ledger.models import Company
from myntos.integrations import _http_safety
from myntos.integrations.altinn import (
    authorized_parties,
    client_delegations,
    systemregister,
    systemuser,
)
from myntos.integrations.altinn import tokens as altinn_tokens
from tests.conftest import PASSWORD, register, write

ORGNR = "910000004"
ORGNR_OTHER = "910000012"
PID = "08866995401"
VAULT_KEY = Fernet.generate_key().decode()


@pytest.fixture(scope="module")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = cast(FastAPI, client.app)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _in_app(client: TestClient, fn: Any) -> Any:
    sessions = _sessions(client)
    assert client.portal is not None

    async def runner() -> Any:
        async with sessions() as db:
            res = await fn(db)
            await db.commit()
            return res

    return client.portal.call(runner)


def _gzip_bomb(size: int = 2048) -> tuple[bytes, dict[str, str]]:
    return gzip.compress(b"A" * size), {"Content-Encoding": "gzip"}


# --- 1. _http_safety --------------------------------------------------------------


def test_scrub_fnr_text_never_leaks_partial_fnr_across_limit_boundary() -> None:
    # FNR starts at index 10 and straddles limit=20 (digits 0..9 before cut, digit 10 at 20).
    text = f"feil for: {PID} detaljer"
    scrubbed = _http_safety.scrub_fnr_text(text, limit=20)
    assert PID[:10] not in scrubbed
    assert "[fnr]" in scrubbed
    assert len(scrubbed) <= 20

    # A 12-digit KID straddling the limit is NOT falsely mangled into [fnr].
    kid_text = "kid-ref:  123456789012 rest"
    assert "[fnr]" not in _http_safety.scrub_fnr_text(kid_text, limit=21)
    assert _http_safety.scrub_fnr_text("anything", limit=0) == ""


@pytest.mark.asyncio
async def test_send_bounded_request_disables_redirects_even_on_permissive_client() -> None:
    seen_hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://evil.example/steal"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
    ) as client:
        resp = await _http_safety.send_bounded_request(
            client,
            "GET",
            "https://trusted.example/resource",
            max_bytes=1024,
            headers={"Authorization": "Bearer secret-token"},
        )
    assert resp.status_code == 302
    assert seen_hosts == ["trusted.example"]


# --- 2. signing_keys & digdir_key -------------------------------------------------


def test_signing_keys_whitespace_jwk_kid_falls_back_and_naive_now_works(
    tmp_path: Path, rsa_key: rsa.RSAPrivateKey
) -> None:
    doc = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_key))
    doc["kid"] = "   "
    path = tmp_path / "blank-kid.jwk.json"
    path.write_text(json.dumps(doc), encoding="utf-8")

    loaded = load_signing_key(path, kid="portal-kid")
    assert loaded.kid == "portal-kid"

    status = check_key_file_age(path, client="maskinporten", now=datetime(2026, 12, 28, 12, 0))
    assert status.age_days >= 0


def test_digdir_key_generate_sets_0600_and_refuses_symlink_or_existing(tmp_path: Path) -> None:
    target = tmp_path / "new-key.pem"
    assert digdir_key._generate(target) == 0
    mode = stat.S_IMODE(os.stat(target).st_mode)
    assert mode == 0o600
    # Refuses existing file.
    assert digdir_key._generate(target) == 1

    # Refuses dangling symlink (O_EXCL + O_NOFOLLOW).
    dangling = tmp_path / "dangling.pem"
    dangling.symlink_to(tmp_path / "nonexistent-target.pem")
    assert digdir_key._generate(dangling) == 1
    assert not (tmp_path / "nonexistent-target.pem").exists()


def test_digdir_key_show_never_claims_weak_key_is_fine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    weak = rsa.generate_private_key(public_exponent=65537, key_size=1024)  # noqa: S505
    weak_path = tmp_path / "weak.pem"
    weak_path.write_bytes(weak.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    monkeypatch.setattr(
        digdir_key,
        "get_settings",
        lambda: Settings(maskinporten_jwk_path=weak_path, maskinporten_kid=None),
    )
    assert digdir_key._show("maskinporten") == 1
    captured = capsys.readouterr()
    assert "The key itself is fine" not in captured.out


# --- 3. _digdir_check_filings & testid --------------------------------------------


@pytest.mark.asyncio
async def test_digdir_check_filings_guards_require_actual_test_hostnames() -> None:
    login = GovernmentLogin(
        access_token="tok",
        expires_at=utc_now() + timedelta(minutes=5),
        pid="12869599229",
        acr="idporten-loa-high",
        subject="sub",
        refresh_token=None,
    )
    report_f = digdir_check.Report()
    await _digdir_check_filings.check_skattemelding_validation(
        Settings(skatteetaten_idporten_api_base_url="https://api.skatteetaten.no/?x=sits.no"),
        report_f,
        login,
        ORGNR,
        2026,
        last_day=datetime(2026, 7, 1, tzinfo=UTC).date(),
        skattemelding_client_builder=lambda _s: object(),
    )
    assert report_f.failed is True

    report_s = digdir_check.Report()
    await _digdir_check_filings.submit_skattemelding(
        Settings(altinn_skattemelding_app_url="https://skd.apps.altinn.no/skd/app?x=.tt02."),
        report_s,
        login,
        ORGNR,
        2026,
        b"<xml/>",
        save_to=None,
        skattemelding_client_builder=lambda _s: object(),
    )
    assert report_s.failed is True


def test_testid_rejects_unicode_digits_and_prefix_spoofed_redirect() -> None:
    assert testid.is_synthetic("١٢٨٦٩٥٩٩٢٢٩") is False
    resp = httpx.Response(
        302,
        headers={"Location": "http://127.0.0.1:8000/callback.evil.com?code=abc&state=s1"},
    )
    with pytest.raises(IdPortenError, match="did not complete"):
        testid._code_from(resp, redirect_uri="http://127.0.0.1:8000/callback", state="s1")


# --- 4. idporten/client & maskinporten/client ------------------------------------


@pytest.mark.asyncio
async def test_idporten_client_bounds_responses_validates_discovery_and_clamps_expires(
    monkeypatch: pytest.MonkeyPatch, rsa_key: rsa.RSAPrivateKey
) -> None:
    bomb, bomb_hdrs = _gzip_bomb(1024)
    monkeypatch.setattr(idp_client_mod, "_MAX_RESPONSE_BYTES", 128)
    monkeypatch.setattr(
        idp_client_mod,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(200, content=bomb, headers=bomb_hdrs)
            )
        ),
    )
    idp = IdPortenClient(
        client_id="cid",
        redirect_uri="https://app.example/cb",
        well_known_url="https://test.idporten.no/.well-known/openid-configuration",
        scope="openid",
        acr_values="idporten-loa-high",
        client_secret="sec",
    )
    with pytest.raises(IdPortenError, match="too large"):
        await idp._get_metadata()

    # Discovery with javascript: authorization_endpoint is refused.
    monkeypatch.setattr(idp_client_mod, "_MAX_RESPONSE_BYTES", 1024 * 1024)
    monkeypatch.setattr(
        idp_client_mod,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200,
                    json={
                        "issuer": "https://test.idporten.no",
                        "authorization_endpoint": "javascript:alert(1)",
                        "token_endpoint": "https://test.idporten.no/token",
                        "jwks_uri": "https://test.idporten.no/jwks",
                    },
                )
            )
        ),
    )
    with pytest.raises(IdPortenError, match="invalid 'authorization_endpoint'"):
        await idp._get_metadata()

    # Overflowing expires_in is clamped cleanly instead of raising OverflowError.
    assert idp_client_mod._bounded_lifetime(10**18) == timedelta(hours=24)
    assert idp_client_mod._bounded_lifetime(True) == timedelta(0)
    assert idp_client_mod._bounded_lifetime(-10) == timedelta(0)

    # _find_key skips keys explicitly marked use="enc".
    pub = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_key.public_key()))
    pub["kid"] = "k-enc"
    pub["use"] = "enc"
    assert IdPortenClient._find_key({"keys": [pub]}, "k-enc") is None


@pytest.mark.asyncio
async def test_maskinporten_client_bounds_responses_validates_discovery_and_inputs(
    monkeypatch: pytest.MonkeyPatch, rsa_key: rsa.RSAPrivateKey
) -> None:
    sk = SigningKey(key=rsa_key, kid="k1")
    provider = JwtGrantTokenProvider(
        client_id="cid",
        signing_key=sk,
        well_known_url="https://test.maskinporten.no/.well-known/oauth-authorization-server",
    )

    with pytest.raises(MaskinportenError, match="at least one scope"):
        await provider.get_access_token(["   "])
    with pytest.raises(MaskinportenError, match="systemuser_org"):
        await provider.get_access_token(["altinn:instances.read"], systemuser_org="   ")

    # Gzip bomb on discovery is rejected.
    bomb, bomb_hdrs = _gzip_bomb(1024)
    monkeypatch.setattr(mp_client_mod, "_MAX_RESPONSE_BYTES", 128)
    monkeypatch.setattr(
        mp_client_mod,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(200, content=bomb, headers=bomb_hdrs)
            )
        ),
    )
    with pytest.raises(MaskinportenError, match="too large"):
        await provider._get_metadata()

    # Non-HTTPS token_endpoint is rejected when well_known_url is https://.
    monkeypatch.setattr(mp_client_mod, "_MAX_RESPONSE_BYTES", 1024 * 1024)
    monkeypatch.setattr(
        mp_client_mod,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200,
                    json={
                        "issuer": "https://test.maskinporten.no/",
                        "token_endpoint": "http://169.254.169.254/token",
                    },
                )
            )
        ),
    )
    with pytest.raises(MaskinportenError, match="invalid 'token_endpoint'"):
        await provider._get_metadata()

    # Overflowing expires_in and FNR scrubbing in _error_summary.
    assert mp_client_mod._bounded_lifetime(10**18) == timedelta(hours=24)
    assert mp_client_mod._bounded_lifetime(True) == timedelta(0)
    err_resp = httpx.Response(
        400,
        json={"error": "invalid_grant", "error_description": f"failed for {PID} " + ("x" * 500)},
    )
    summary = mp_client_mod._error_summary(err_resp)
    assert PID not in summary
    assert "[fnr]" in summary
    assert len(summary) <= 300


# --- 5. Altinn integrations -------------------------------------------------------


@pytest.mark.asyncio
async def test_altinn_tokens_rejects_non_jwt_with_two_dots_and_handles_exp_overflow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for bad in ('"Error. Please retry."', '"aaa.bbb.ccc\\r\\nX-Evil: 1"', "aaa.bbb.ccc\r\nX: 1"):
        monkeypatch.setattr(
            altinn_tokens,
            "_client",
            lambda b=bad: httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=b))
            ),
        )
        with pytest.raises(altinn_tokens.AltinnAuthError):
            await altinn_tokens.exchange_token("mp-tok", plane="maskinporten")

    # Overflowing exp does not raise; falls back to immediate expiry (not cached).
    overflow_jwt = jwt.encode({"exp": 10**18}, "x" * 32)
    usable = altinn_tokens._expiry_of(overflow_jwt)
    assert usable <= utc_now() + timedelta(seconds=5)


def test_authorized_parties_caps_subunit_recursion_depth() -> None:
    node: dict[str, Any] = {"partyId": 100, "name": "Leaf AS", "organizationNumber": ORGNR}
    for i in range(40):
        node = {
            "partyId": i,
            "name": f"Level {i} AS",
            "organizationNumber": ORGNR,
            "subunits": [node],
        }
    parsed = authorized_parties._party(node)
    flat = list(authorized_parties.flatten([parsed]))
    assert len(flat) == authorized_parties._MAX_SUBUNIT_DEPTH + 1


def test_client_delegations_same_origin_next_blocks_control_chars_and_userinfo() -> None:
    base = "https://platform.altinn.no"
    assert client_delegations._same_origin_next(base, "/next\r\nX-Evil: 1") is None
    assert (
        client_delegations._same_origin_next(base, "https://user:pass@platform.altinn.no/next")
        is None
    )
    assert (
        client_delegations._same_origin_next(base, "https://platform.altinn.no:8443/next") is None
    )
    # Case-insensitive scheme/host match on same origin is accepted.
    assert (
        client_delegations._same_origin_next(base, "HTTPS://PLATFORM.ALTINN.NO/accessmanagement/p2")
        == "HTTPS://PLATFORM.ALTINN.NO/accessmanagement/p2"
    )


@pytest.mark.asyncio
async def test_systemregister_rejects_traversal_system_id() -> None:
    bad_settings = Settings(
        altinn_vendor_orgnr=ORGNR,
        altinn_system_name="../other",
        altinn_system_redirect_url="https://myntos.no/organisasjon/",
        maskinporten_client_id="cid",
    )
    with pytest.raises(systemregister.SystemRegisterError, match="invalid system_id"):
        await systemregister.get_system("tok", settings=bad_settings)
    with pytest.raises(systemregister.SystemRegisterError, match="invalid system_id"):
        await systemregister.update_system("tok", settings=bad_settings, payload={"id": "x"})


@pytest.mark.asyncio
async def test_systemuser_handles_null_json_fields_and_validates_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(
        altinn_vendor_orgnr="938193045",
        altinn_system_name="myntos",
        altinn_system_redirect_url="https://myntos.no/organisasjon/",
        altinn_platform_base_url="https://platform.tt02.altinn.no",
        maskinporten_client_id="cid",
    )
    # JSON null fields never become literal "None".
    req = systemuser._request_from(
        {
            "id": "req-123",
            "status": None,
            "partyOrgNo": None,
            "systemId": None,
            "externalRef": None,
            "confirmUrl": None,
        }
    )
    assert req.id == "req-123"
    assert req.status == ""
    assert req.customer_orgnr == ""
    assert req.system_id == ""
    assert req.external_ref == ""
    assert req.confirm_url is None

    # Missing or null id is rejected cleanly.
    with pytest.raises(systemuser.SystemUserError, match="without an id"):
        systemuser._request_from({"id": None, "status": "New"})

    # Whitespace-only external_ref and invalid orgnr rejected before HTTP.
    with pytest.raises(systemuser.SystemUserError, match="external_ref"):
        await systemuser.request_system_user(
            "tok",
            customer_orgnr=ORGNR,
            external_ref="   ",
            resources=(systemregister.FRISTER_RESOURCE,),
            settings=cfg,
        )
    with pytest.raises(systemuser.SystemUserError, match="organisasjonsnummer"):
        await systemuser.request_system_user(
            "tok",
            customer_orgnr="not-9-digits",
            external_ref="myntos-1",
            resources=(systemregister.FRISTER_RESOURCE,),
            settings=cfg,
        )


# --- 6. api/v1/systembruker.py ----------------------------------------------------


def test_systembruker_create_rejects_mid_io_orgnr_swap_and_deduplicates_resources(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = register(client, "sysuser-pass1@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created_co = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Pass1 Sysbruker AS",
            "first_financial_year": utc_now().year,
        },
    )
    assert created_co.status_code == 201, created_co.text
    cid = int(created_co.json()["id"])
    sessions = _sessions(client)

    class _FakeTokenProvider:
        async def get_access_token(self, scopes: list[str]) -> str:
            return "tok"

    seen_resources: list[tuple[str, ...]] = []
    swap_orgnr = [False]

    async def _fake_request_system_user(
        token: str,
        *,
        customer_orgnr: str,
        external_ref: str,
        resources: tuple[str, ...],
        settings: Any = None,
        suppress_error_codes: frozenset[str] = frozenset(),
    ) -> systemuser.SystemUserRequest:
        del token, settings, suppress_error_codes
        seen_resources.append(resources)
        if swap_orgnr[0]:
            async with sessions() as db2:
                await db2.execute(
                    update(Company).where(Company.id == cid).values(orgnr=ORGNR_OTHER)
                )
                await db2.commit()
        return systemuser.SystemUserRequest(
            id=f"req-{len(seen_resources)}",
            status="New",
            customer_orgnr=customer_orgnr,
            system_id="938193045_myntos",
            external_ref=external_ref,
            confirm_url="https://am.ui.tt02.altinn.no/confirm",
        )

    monkeypatch.setattr(systembruker_api, "get_token_provider", _FakeTokenProvider)
    monkeypatch.setattr(systemuser, "request_system_user", _fake_request_system_user)
    monkeypatch.setattr(systembruker_api, "is_systemuser_available", lambda _s=None: True)
    monkeypatch.setenv("ALTINN_VENDOR_ORGNR", "938193045")
    monkeypatch.setenv("ALTINN_SYSTEM_NAME", "myntos")
    get_settings.cache_clear()

    # 1. Duplicate resources are deduplicated before sending to Altinn and persisting.
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/altinn/systembruker",
        json={
            "resources": [
                systemregister.FRISTER_RESOURCE,
                systemregister.FRISTER_RESOURCE,
                systemregister.KRAV_OG_BETALINGER_RESOURCE,
            ]
        },
    )
    assert ok.status_code == 201, ok.text
    assert seen_resources[-1] == (
        systemregister.FRISTER_RESOURCE,
        systemregister.KRAV_OG_BETALINGER_RESOURCE,
    )
    assert ok.json()["system_user"]["resources"] == [
        systemregister.FRISTER_RESOURCE,
        systemregister.KRAV_OG_BETALINGER_RESOURCE,
    ]

    # 2. Mid-I/O orgnr swap fails closed with 409 and stores no new row.
    swap_orgnr[0] = True
    swapped = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/altinn/systembruker",
        json={"resources": [systemregister.FRISTER_RESOURCE]},
    )
    assert swapped.status_code == 409, swapped.text
    assert swapped.json()["code"] == "system_user_orgnr_mismatch"

    async def _count_rows(db: AsyncSession) -> int:
        rows = list(
            await db.scalars(select(CompanySystemUser).where(CompanySystemUser.company_id == cid))
        )
        return len(rows)

    assert _in_app(client, _count_rows) == 1

    # 3. Refresh rejects mismatched external_ref returned by Altinn.
    async def _restore_orgnr(db: AsyncSession) -> None:
        await db.execute(update(Company).where(Company.id == cid).values(orgnr=ORGNR))

    _in_app(client, _restore_orgnr)

    async def _mismatched_get_request(
        token: str, req_id: str, *, settings: Any = None
    ) -> systemuser.SystemUserRequest:
        del token, settings
        return systemuser.SystemUserRequest(
            id=req_id,
            status="Accepted",
            customer_orgnr=ORGNR,
            system_id="938193045_myntos",
            external_ref="wrong-external-ref",
            confirm_url=None,
        )

    monkeypatch.setattr(systemuser, "get_request", _mismatched_get_request)
    refreshed = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker/oppdater")
    assert refreshed.status_code == 502, refreshed.text
    assert refreshed.json()["code"] == "system_user_remote"
    get_settings.cache_clear()


# --- 7. api/v1/skatt.py & skatt_mobile.py -----------------------------------------


class _StubIdp:
    def __init__(self, *, acr: str = "idporten-loa-high") -> None:
        self.acr = acr
        self.exchange_calls = 0

    async def authorization_url(
        self,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
        ui_locales: str = "nb",
        scope: str | None = None,
    ) -> str:
        del nonce, code_challenge, ui_locales, scope
        return f"https://test.idporten.no/authorize?state={state}"

    async def exchange_code(self, *, code: str, code_verifier: str, nonce: str) -> GovernmentLogin:
        del code, code_verifier, nonce
        self.exchange_calls += 1
        return GovernmentLogin(
            access_token="gov-token",
            expires_at=utc_now() + timedelta(minutes=30),
            pid=PID,
            acr=self.acr,
            subject="sub-1",
            refresh_token=None,
            name="Kari Nordmann",
        )


def test_skatt_callback_blank_acr_env_still_enforces_loa_high(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY)
    monkeypatch.setenv("IDPORTEN_ACR_VALUES", "   ")
    get_settings.cache_clear()
    stub = _StubIdp(acr="idporten-loa-substantial")
    monkeypatch.setattr(skatt_endpoints, "get_client", lambda: stub)
    monkeypatch.setattr(skatt_endpoints, "is_configured", lambda *a, **k: True)

    try:
        register(client, "blank-acr@example.no")
        started = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
        assert started.status_code == 303
        state = str(started.headers["location"]).split("state=")[1]
        done = client.get(
            f"/api/v1/skatt/idporten/callback?code=c&state={state}",
            follow_redirects=False,
        )
        assert done.status_code == 303
        assert done.headers["location"].endswith("error=for_lav_sikkerhet")
        assert client.get("/api/v1/skatt/status").json()["logged_in"] is False
        assert client.get("/api/v1/skatt/status").json()["linked"] is False
    finally:
        get_settings.cache_clear()


def test_mobile_idporten_rejects_deactivated_user_on_launch_and_callback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY)
    get_settings.cache_clear()
    stub = _StubIdp(acr="idporten-loa-high")
    monkeypatch.setattr(skatt_endpoints, "get_client", lambda: stub)
    monkeypatch.setattr(skatt_endpoints, "is_configured", lambda *a, **k: True)

    try:
        # Case A: deactivated before /mobile/launch.
        reg_a = register(client, "mob-deact-launch@example.no", password=PASSWORD)
        uid_a = int(reg_a["user"]["id"])
        client.cookies.clear()
        tok_a = client.post(
            "/api/v1/auth/login",
            json={
                "email": "mob-deact-launch@example.no",
                "password": PASSWORD,
                "issue_bearer_token": True,
            },
        ).json()["session_token"]
        client.cookies.clear()
        started_a = client.post(
            "/api/v1/skatt/idporten/mobile/start",
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert started_a.status_code == 200
        launch_q_a = started_a.json()["launch_url"].split(
            "/api/v1/skatt/idporten/mobile/launch", 1
        )[1]

        async def _deactivate_a(db: AsyncSession) -> None:
            await db.execute(update(User).where(User.id == uid_a).values(is_active=False))

        _in_app(client, _deactivate_a)
        res_a = client.get(
            f"/api/v1/skatt/idporten/mobile/launch{launch_q_a}",
            follow_redirects=False,
        )
        assert res_a.status_code == 303
        assert res_a.headers["location"] == "myntos://idporten/callback?error=innlogging_utlopt"

        # Case B: deactivated after /mobile/launch but before /idporten/callback.
        reg_b = register(client, "mob-deact-cb@example.no", password=PASSWORD)
        uid_b = int(reg_b["user"]["id"])
        client.cookies.clear()
        tok_b = client.post(
            "/api/v1/auth/login",
            json={
                "email": "mob-deact-cb@example.no",
                "password": PASSWORD,
                "issue_bearer_token": True,
            },
        ).json()["session_token"]
        client.cookies.clear()
        started_b = client.post(
            "/api/v1/skatt/idporten/mobile/start",
            headers={"Authorization": f"Bearer {tok_b}"},
        )
        launch_q_b = started_b.json()["launch_url"].split(
            "/api/v1/skatt/idporten/mobile/launch", 1
        )[1]
        launched_b = client.get(
            f"/api/v1/skatt/idporten/mobile/launch{launch_q_b}",
            follow_redirects=False,
        )
        assert launched_b.status_code == 303
        state_b = str(launched_b.headers["location"]).split("state=")[1]

        async def _deactivate_b(db: AsyncSession) -> None:
            await db.execute(update(User).where(User.id == uid_b).values(is_active=False))

        _in_app(client, _deactivate_b)
        cb_b = client.get(
            f"/api/v1/skatt/idporten/callback?code=auth-code&state={state_b}",
            follow_redirects=False,
        )
        assert cb_b.status_code == 303
        assert cb_b.headers["location"] == "myntos://idporten/callback?error=innlogging_annen_konto"
        assert stub.exchange_calls == 0

        async def _has_gov_link(db: AsyncSession) -> bool:
            return (
                await db.scalar(
                    select(UserGovernmentIdentity).where(UserGovernmentIdentity.user_id == uid_b)
                )
                is not None
            )

        assert _in_app(client, _has_gov_link) is False
    finally:
        get_settings.cache_clear()
