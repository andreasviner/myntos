"""Pass 2 security & reliability regression tests for ``be-auth-digdir-altinn``."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any, cast

import httpx
import jwt
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import saft_innlesing, skatt_helpers
from myntos.api.v1 import skatt as skatt_api
from myntos.api.v1 import systembruker as systembruker_api
from myntos.auth.idporten import client as idp_client_mod
from myntos.auth.idporten.client import IdPortenClient, IdPortenError
from myntos.auth.idporten.vault import seal
from myntos.auth.maskinporten import client as mp_client_mod
from myntos.auth.maskinporten.client import JwtGrantTokenProvider, MaskinportenError
from myntos.auth.signing_keys import SigningKey
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.identity.models import CompanyMembership, OrganizationRole
from myntos.domain.ledger.models import Company
from myntos.integrations import _http_safety
from myntos.integrations.altinn import (
    authorized_parties,
    client_delegations,
    systemregister,
    systemuser,
)
from myntos.integrations.altinn import tokens as altinn_tokens
from tests.conftest import register, write

ORGNR = "910000004"
PID = "08866995401"
VAULT_KEY = Fernet.generate_key().decode()


@pytest.fixture(scope="module")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = cast(FastAPI, client.app)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[
        saft_innlesing.get_import_sessions
    ]()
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


# --- 1. _http_safety: discovery SSRF hardening ------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://127.0.0.1/token",
        "https://169.254.169.254/latest/meta-data/",
        "https://[::1]/token",
        "https://[::ffff:127.0.0.1]/token",
        "https://10.0.0.1/token",
        "https://100.64.0.1/token",
        "https://127.1/token",
        "https://0177.0.0.1/token",
        "https://localhost/token",
        "https://metadata.internal/token",
        "https://redis/token",
        "https://127.0\u30020.1/token",
        "https://user:pass@idporten.no/token",
        "http://test.idporten.no/token",
    ],
)
def test_discovery_endpoint_ssrf_blocks_private_internal_and_downgraded_urls(bad_url: str) -> None:
    well_known = "https://idporten.no/.well-known/openid-configuration"
    assert _http_safety.normalize_discovery_endpoint_url(bad_url, well_known_url=well_known) is None


def test_discovery_endpoint_allows_public_subdomains_strips_ws_and_scopes_http_stubs() -> None:
    wk_https = "https://idporten.no/.well-known/openid-configuration"
    assert (
        _http_safety.normalize_discovery_endpoint_url(
            "  https://login.idporten.no/authorize  ",
            well_known_url=wk_https,
        )
        == "https://login.idporten.no/authorize"
    )

    wk_http = "http://localhost:9999/.well-known/oauth-authorization-server"
    assert (
        _http_safety.normalize_discovery_endpoint_url(
            "http://localhost:9999/token",
            well_known_url=wk_http,
        )
        == "http://localhost:9999/token"
    )
    # Even a local HTTP stub cannot redirect outbound token requests to metadata/external hosts.
    assert (
        _http_safety.normalize_discovery_endpoint_url(
            "http://169.254.169.254/latest/meta-data/",
            well_known_url=wk_http,
        )
        is None
    )
    assert (
        _http_safety.normalize_discovery_endpoint_url(
            "http://evil.example/token",
            well_known_url=wk_http,
        )
        is None
    )


# --- 2. idporten/client: JWKS resilience, blank kid, cache validation, FNR scrub --


@pytest.mark.asyncio
async def test_idporten_jwks_tolerates_unrelated_bad_key_enforces_sig_use_and_rejects_bad_shape(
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

    # Unrelated unsupported key and same-kid enc key do NOT break lookup of valid sig key.
    jwks = {"keys": [unrelated_unsupported, pub_enc_same_kid, pub_sig, pub_unknown_use]}
    found = IdPortenClient._find_key(jwks, "k-good")
    assert found is not None
    assert found.key_id == "k-good"
    assert IdPortenClient._find_key(jwks, "k-weird") is None

    # Blank / whitespace kid in id_token header is rejected before JWKS lookup.
    idp = IdPortenClient(
        client_id="cid",
        redirect_uri="https://app.example/cb",
        well_known_url="https://test.idporten.no/.well-known/openid-configuration",
        scope="openid",
        acr_values="idporten-loa-high",
        client_secret="sec",
    )
    blank_kid_token = jwt.encode(
        {
            "iss": "https://test.idporten.no",
            "aud": "cid",
            "sub": "sub-1",
            "pid": PID,
            "acr": "idporten-loa-high",
            "nonce": "n1",
            "iat": int(utc_now().timestamp()),
            "exp": int((utc_now() + timedelta(minutes=5)).timestamp()),
        },
        rsa_key,
        algorithm="RS256",
        headers={"kid": "   "},
    )
    with pytest.raises(IdPortenError, match="no key id"):
        await idp._verify_id_token(blank_kid_token, nonce="n1")

    # _get_jwks must NOT cache malformed JSON object missing "keys" list.
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": "https://test.idporten.no",
                    "authorization_endpoint": "  https://login.test.idporten.no/authorize  ",
                    "token_endpoint": "  https://test.idporten.no/token  ",
                    "jwks_uri": "  https://test.idporten.no/jwks  ",
                },
            )
        calls += 1
        if calls == 1:
            return httpx.Response(200, json={"error": "transient"})
        return httpx.Response(200, json={"keys": [pub_sig]})

    monkeypatch.setattr(
        idp_client_mod,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    meta = await idp._get_metadata()
    assert meta["authorization_endpoint"] == "https://login.test.idporten.no/authorize"
    assert meta["token_endpoint"] == "https://test.idporten.no/token"
    assert meta["jwks_uri"] == "https://test.idporten.no/jwks"

    with pytest.raises(IdPortenError, match="malformed"):
        await idp._get_jwks()
    # Second call re-fetches instead of serving the cached broken payload.
    good_jwks = await idp._get_jwks()
    assert len(good_jwks["keys"]) == 1
    assert calls == 2

    # _token_error scrubs 11-digit fødselsnummer from error_description.
    err_resp = httpx.Response(
        400,
        json={"error": "invalid_grant", "error_description": f"rejected for user {PID}"},
    )
    detail = idp_client_mod._token_error(err_resp)
    assert PID not in detail
    assert "[fnr]" in detail


@pytest.mark.asyncio
async def test_idporten_metadata_rejects_https_ssrf_to_private_ip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        idp_client_mod,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200,
                    json={
                        "issuer": "https://test.idporten.no",
                        "authorization_endpoint": "https://login.test.idporten.no/authorize",
                        "token_endpoint": "https://169.254.169.254/token",
                        "jwks_uri": "https://test.idporten.no/jwks",
                    },
                )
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
    with pytest.raises(IdPortenError, match="invalid 'token_endpoint'"):
        await idp._get_metadata()


# --- 3. maskinporten/client: SSRF, empty consumer_org/external_ref ----------------


@pytest.mark.asyncio
async def test_maskinporten_rejects_https_ssrf_and_blank_consumer_or_external_ref(
    monkeypatch: pytest.MonkeyPatch,
    rsa_key: rsa.RSAPrivateKey,
) -> None:
    provider = JwtGrantTokenProvider(
        client_id="cid",
        signing_key=SigningKey(key=rsa_key, kid="k1"),
        well_known_url="https://test.maskinporten.no/.well-known/oauth-authorization-server",
        default_consumer_org=ORGNR,
    )

    with pytest.raises(MaskinportenError, match="consumer_org must not be empty"):
        await provider.get_access_token(["altinn:instances.read"], consumer_org="   ")
    with pytest.raises(MaskinportenError, match="external_ref must not be empty"):
        await provider.get_access_token(
            ["altinn:instances.read"], systemuser_org=ORGNR, external_ref="   "
        )

    monkeypatch.setattr(
        mp_client_mod,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200,
                    json={
                        "issuer": "https://test.maskinporten.no/",
                        "token_endpoint": "https://127.0.0.1/token",
                    },
                )
            )
        ),
    )
    with pytest.raises(MaskinportenError, match="invalid 'token_endpoint'"):
        await provider._get_metadata()


# --- 4. altinn/tokens: far-future exp clamp & cache key normalization -------------


@pytest.mark.asyncio
async def test_altinn_tokens_clamps_far_future_exp_and_normalizes_cache_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Far-future valid Unix epoch (year 2286) is clamped to <= 24h instead of 260 years.
    far_future_jwt = jwt.encode({"exp": 9_999_999_999}, "x" * 32)
    usable = altinn_tokens._expiry_of(far_future_jwt)
    assert usable <= utc_now() + timedelta(hours=24)

    exchanges = 0

    class _Provider:
        async def get_access_token(
            self,
            scopes: Any,
            *,
            consumer_org: str | None = None,
            systemuser_org: str | None = None,
            external_ref: str | None = None,
        ) -> str:
            del scopes, consumer_org, systemuser_org, external_ref
            return "mp-token"

    valid_jwt = jwt.encode({"exp": int((utc_now() + timedelta(minutes=10)).timestamp())}, "x" * 32)

    def exchange_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal exchanges
        exchanges += 1
        return httpx.Response(200, text=f'"{valid_jwt}"')

    monkeypatch.setattr(
        altinn_tokens,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(exchange_handler)),
    )
    source = altinn_tokens.MachineTokenSource(token_provider=_Provider())
    t1 = await source.get_token(systemuser_org=f" {ORGNR} ", external_ref=" ref-1 ")
    t2 = await source.get_token(systemuser_org=ORGNR, external_ref="ref-1")
    assert t1 == t2
    assert exchanges == 1


# --- 5. altinn/authorized_parties: strict 9-digit orgnr prevents FNR leak ---------


def test_authorized_parties_never_treats_11_digit_fnr_as_organization() -> None:
    malformed_party = authorized_parties._party(
        {
            "partyId": 999,
            "name": "Person Feilfelt",
            "organizationNumber": PID,  # 11-digit fødselsnummer in wrong field
            "personId": PID,
            "type": "Person",
            "isDeleted": False,
            "onlyHierarchyElementWithNoAccess": False,
        }
    )
    assert malformed_party.orgnr is None
    assert malformed_party.is_organization is False
    assert skatt_helpers._reportable([malformed_party], claimed=set()) == []

    short_party = authorized_parties._party(
        {"partyId": 1000, "name": "Short", "organizationNumber": "12345"}
    )
    assert short_party.orgnr is None
    assert short_party.is_organization is False


# --- 6. altinn/client_delegations: _same_origin_next hardening --------------------


def test_client_delegations_same_origin_next_blocks_c1_whitespace_and_unrelated_paths() -> None:
    base = "https://platform.altinn.no"
    assert client_delegations._same_origin_next(base, "/accessmanagement/p2\u0085x") is None
    assert client_delegations._same_origin_next(base, "/accessmanagement/p2\u2028x") is None
    assert client_delegations._same_origin_next(base, "/accessmanagement/p 2") is None
    # Same origin but different Altinn API path is refused so bearer token stays scoped.
    assert (
        client_delegations._same_origin_next(
            base, "https://platform.altinn.no/authentication/api/v1/exchange"
        )
        is None
    )
    # Explicit default port 443 on same origin and /accessmanagement/ path is accepted.
    assert (
        client_delegations._same_origin_next(
            base, "https://platform.altinn.no:443/accessmanagement/api/v1/next?p=2"
        )
        == "https://platform.altinn.no:443/accessmanagement/api/v1/next?p=2"
    )


# --- 7. api/v1/systembruker: post-I/O caller membership & role TOCTOU -------------


def test_systembruker_create_and_refresh_block_caller_demoted_or_removed_during_io(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = register(client, "sysuser-toctou@example.no")
    org_id = session["memberships"][0]["organization_id"]
    uid = int(session["user"]["id"])
    created_co = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "TOCTOU Sysbruker AS",
            "first_financial_year": utc_now().year,
        },
    )
    assert created_co.status_code == 201, created_co.text
    cid = int(created_co.json()["id"])
    sessions = _sessions(client)

    class _FakeTokenProvider:
        async def get_access_token(self, scopes: list[str]) -> str:
            del scopes
            return "tok"

    monkeypatch.setattr(systembruker_api, "get_token_provider", _FakeTokenProvider)
    monkeypatch.setattr(systembruker_api, "is_systemuser_available", lambda _s=None: True)
    monkeypatch.setenv("ALTINN_VENDOR_ORGNR", "938193045")
    monkeypatch.setenv("ALTINN_SYSTEM_NAME", "myntos")
    get_settings.cache_clear()

    try:
        # Case A: Caller demoted to viewer mid-I/O on POST -> 403, no row saved.
        async def _create_while_demoting(
            token: str,
            *,
            customer_orgnr: str,
            external_ref: str,
            resources: tuple[str, ...],
            settings: Any = None,
            suppress_error_codes: frozenset[str] = frozenset(),
        ) -> systemuser.SystemUserRequest:
            del token, resources, settings, suppress_error_codes
            async with sessions() as db2:
                await db2.execute(
                    update(CompanyMembership)
                    .where(
                        CompanyMembership.company_id == cid,
                        CompanyMembership.user_id == uid,
                    )
                    .values(role=OrganizationRole.VIEWER)
                )
                await db2.commit()
            return systemuser.SystemUserRequest(
                id="req-demoted-create",
                status="New",
                customer_orgnr=customer_orgnr,
                system_id="938193045_myntos",
                external_ref=external_ref,
                confirm_url="https://am.ui.tt02.altinn.no/confirm",
            )

        monkeypatch.setattr(systemuser, "request_system_user", _create_while_demoting)
        res_create = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/altinn/systembruker",
            json={"resources": [systemregister.FRISTER_RESOURCE]},
        )
        assert res_create.status_code == 403, res_create.text

        async def _count_sysusers(db: AsyncSession) -> int:
            return len(
                list(
                    await db.scalars(
                        select(CompanySystemUser).where(CompanySystemUser.company_id == cid)
                    )
                )
            )

        assert _in_app(client, _count_sysusers) == 0

        # Restore owner role and create a legitimate pending system-user request.
        async def _restore_owner_and_seed(db: AsyncSession) -> None:
            await db.execute(
                update(CompanyMembership)
                .where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == uid,
                )
                .values(role=OrganizationRole.OWNER)
            )
            db.add(
                CompanySystemUser(
                    company_id=cid,
                    system_id="938193045_myntos",
                    external_ref="myntos-ref-1",
                    altinn_request_id="req-toctou-refresh",
                    status="new",
                    resources=[systemregister.FRISTER_RESOURCE],
                    access_packages=[],
                    confirm_url="https://am.ui.tt02.altinn.no/confirm",
                    requested_by_user_id=uid,
                )
            )

        _in_app(client, _restore_owner_and_seed)

        # Case B: Caller membership deleted mid-I/O on POST /oppdater -> 404, unverified, still new.
        async def _get_while_removing_member(
            token: str, req_id: str, *, settings: Any = None
        ) -> systemuser.SystemUserRequest:
            del token, settings
            async with sessions() as db2:
                await db2.execute(
                    delete(CompanyMembership).where(
                        CompanyMembership.company_id == cid,
                        CompanyMembership.user_id == uid,
                    )
                )
                await db2.commit()
            return systemuser.SystemUserRequest(
                id=req_id,
                status="Accepted",
                customer_orgnr=ORGNR,
                system_id="938193045_myntos",
                external_ref="myntos-ref-1",
                confirm_url=None,
            )

        monkeypatch.setattr(systemuser, "get_request", _get_while_removing_member)
        res_refresh = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker/oppdater")
        assert res_refresh.status_code == 404, res_refresh.text

        async def _check_unverified(db: AsyncSession) -> tuple[bool, str]:
            comp = await db.get(Company, cid)
            row = await db.scalar(
                select(CompanySystemUser).where(CompanySystemUser.company_id == cid)
            )
            assert comp is not None and row is not None
            return comp.is_verified, row.status

        assert _in_app(client, _check_unverified) == (False, "new")
    finally:
        get_settings.cache_clear()


# --- 8. api/v1/skatt_helpers: stored ACR enforcement & C1 redirect filter ---------


def test_skatt_active_attempts_enforces_required_acr_and_rejects_c1_redirects(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY)
    monkeypatch.setenv("IDPORTEN_ACR_VALUES", "idporten-loa-high")
    get_settings.cache_clear()
    monkeypatch.setattr(skatt_api, "is_configured", lambda *a, **k: True)

    try:
        # C1 control characters and Unicode line separators rejected in _safe_redirect_path.
        assert skatt_helpers._safe_redirect_path("/organisasjon/\x85evil") is None
        assert skatt_helpers._safe_redirect_path("/organisasjon/\u2028evil") is None
        assert skatt_helpers._safe_redirect_path("/organisasjon/\x9fevil") is None
        assert skatt_helpers._safe_redirect_path("/organisasjon/#altinn") == "/organisasjon/#altinn"

        register(client, "acr-floor@example.no")
        now = utc_now()
        engine = sa.create_engine(database_url.replace("sqlite+aiosqlite", "sqlite"))
        with engine.begin() as conn:
            uid = conn.execute(sa.text("SELECT id FROM app_user")).scalar_one()
            conn.execute(
                sa.text(
                    "INSERT INTO government_login_attempt "
                    "(user_id, state, nonce, code_verifier, created_at, expires_at, "
                    "consumed_at, sealed_token, token_expires_at, sealed_pid, acr, "
                    "requested_scope, granted_scope) "
                    "VALUES (:uid, 'low-acr-s', 'low-acr-n', 'verifier', :now, :exp, :now, "
                    ":tok, :texp, :spid, 'idporten-loa-substantial', 'openid', 'openid')"
                ),
                {
                    "uid": uid,
                    "now": now,
                    "exp": now + timedelta(minutes=10),
                    "tok": seal("low-loa-token"),
                    "texp": now + timedelta(minutes=30),
                    "spid": seal(PID),
                },
            )
        engine.dispose()

        # A stored lower-ACR attempt must NOT count as a live login when loa-high is required.
        status_resp = client.get("/api/v1/skatt/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["logged_in"] is False
        assert status_resp.json()["purposes"] == []
    finally:
        get_settings.cache_clear()
