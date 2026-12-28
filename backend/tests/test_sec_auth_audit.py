"""Focused regression tests for auth/core/API infrastructure security audit fixes."""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos.api.deps_cookies import _flow_cookie, started_here
from myntos.api.deps_key_admission import resolve_effective_key_scope
from myntos.api.key_scopes import key_write
from myntos.auth import agent_keys, idempotency, passkeys
from myntos.auth.approval_fingerprints import compute_target_fingerprint
from myntos.auth.idporten.client import IdPortenClient, IdPortenError
from myntos.auth.oauth_mcp import (
    compute_pkce_s256_challenge,
    handle_mcp_jsonrpc,
    verify_pkce_s256,
)
from myntos.auth.oidc.apple import AppleIdentityVerifier, load_apple_private_key
from myntos.auth.oidc.client import (
    OidcClient,
    OidcError,
    ProviderConfig,
    ProviderNotConfiguredError,
)
from myntos.auth.oidc.providers import bankid_profile
from myntos.auth.passkey_models import PasskeyCredential
from myntos.auth.passkeys import COSE_ALG_ES256, b64url_encode
from myntos.auth.tokens import hash_token, tokens_equal
from myntos.core import clock
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.security import origin_allowed_for_path
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import RecurringInterval
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    IdempotencyRecord,
)
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.models import Company, PartyType
from myntos.domain.leverandor import credit_note_offset
from myntos.domain.leverandor import service as leverandor_service
from tests.conftest import (
    PASSWORD,
    TEST_ORIGIN,
    agent_header,
    agent_tokens,
    connection_key,
    register,
    write,
)
from tests.test_agent_psd2_gate import CAMT_MARCH, _seed_ztl_statement
from tests.test_bank_api import ACCOUNT, YEAR
from tests.test_cashflow_api import create_company
from tests.test_passkeys_oauth_mcp import (
    _make_assertion,
    _make_es256_attestation,
    _verify_email,
)


def _setup_company(
    client: TestClient, *, orgnr: str = "910000012", name: str = "Sec Audit AS"
) -> int:
    me = client.get("/api/v1/auth/me").json()
    org_id = int(me["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=orgnr, name=name)
    return int(company["id"])


async def _make_db_session(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


# --- 1. Passkey login enumeration oracle & registration limit race ---------------


def test_passkey_login_does_not_enumerate_existing_vs_missing_emails(client: TestClient) -> None:
    """Attacker holding their own passkey must not distinguish existing vs unknown emails."""
    register(client, email="victim-pk@example.no", full_name="Victim User")
    _verify_email(client, email="victim-pk@example.no")

    attacker = TestClient(client.app, base_url=TEST_ORIGIN)
    register(attacker, email="attacker-pk@example.no", full_name="Attacker User")
    _verify_email(attacker, email="attacker-pk@example.no")

    # Register attacker's own passkey.
    begin_reg = write(
        attacker, "POST", "/api/v1/account/passkeys/register/begin", json={"password": PASSWORD}
    )
    assert begin_reg.status_code == 200, begin_reg.text
    opts = begin_reg.json()
    priv = ec.generate_private_key(ec.SECP256R1())
    cred_id = secrets.token_bytes(32)
    cred_id_b64 = b64url_encode(cred_id)
    att_obj = _make_es256_attestation(
        private_key=priv, rp_id=opts["rp"]["id"], credential_id=cred_id
    )
    cd = json.dumps(
        {"type": "webauthn.create", "challenge": opts["challenge"], "origin": TEST_ORIGIN}
    ).encode("utf-8")
    fin_reg = write(
        attacker,
        "POST",
        "/api/v1/account/passkeys/register/finish",
        json={
            "credential_id": cred_id_b64,
            "client_data_json": b64url_encode(cd),
            "attestation_object": b64url_encode(att_obj),
            "device_name": "Attacker Key",
        },
    )
    assert fin_reg.status_code == 201, fin_reg.text

    # Probe an existing email vs a nonexistent email using attacker's credential_id + wrong sig.
    wrong_priv = ec.generate_private_key(ec.SECP256R1())
    outcomes: list[tuple[int, str, str]] = []
    for probe_email in ("victim-pk@example.no", "definitely-missing-999@example.no"):
        anon = TestClient(client.app, base_url=TEST_ORIGIN)
        b = anon.post(
            "/api/v1/auth/passkeys/login/begin",
            json={"email": probe_email},
            headers={"Origin": TEST_ORIGIN},
        )
        assert b.status_code == 200
        l_opts = b.json()
        assert l_opts["allowCredentials"] == []
        cd_b64, ad_b64, bad_sig = _make_assertion(
            private_key=wrong_priv,
            rp_id=l_opts["rpId"],
            challenge=l_opts["challenge"],
            origin=TEST_ORIGIN,
            sign_count=1,
        )
        res = anon.post(
            "/api/v1/auth/passkeys/login/finish",
            json={
                "credential_id": cred_id_b64,
                "client_data_json": cd_b64,
                "authenticator_data": ad_b64,
                "signature": bad_sig,
            },
            headers={"Origin": TEST_ORIGIN},
        )
        outcomes.append((res.status_code, res.json()["code"], res.json()["detail"]))

    assert outcomes[0] == outcomes[1]
    assert outcomes[0][0] == 401

    # Valid assertion against a challenge started with victim's email behaves identically
    # to one started with a nonexistent email (discoverable passkeys authenticate the key owner).
    valid_outcomes: list[tuple[int, str]] = []
    for idx, probe_email in enumerate(
        ("victim-pk@example.no", "definitely-missing-999@example.no"), start=2
    ):
        anon = TestClient(client.app, base_url=TEST_ORIGIN)
        l_opts = anon.post(
            "/api/v1/auth/passkeys/login/begin",
            json={"email": probe_email},
            headers={"Origin": TEST_ORIGIN},
        ).json()
        cd_b64, ad_b64, sig = _make_assertion(
            private_key=priv,
            rp_id=l_opts["rpId"],
            challenge=l_opts["challenge"],
            origin=TEST_ORIGIN,
            sign_count=idx,
        )
        res = anon.post(
            "/api/v1/auth/passkeys/login/finish",
            json={
                "credential_id": cred_id_b64,
                "client_data_json": cd_b64,
                "authenticator_data": ad_b64,
                "signature": sig,
            },
            headers={"Origin": TEST_ORIGIN},
        )
        valid_outcomes.append((res.status_code, res.json()["email"]))

    assert valid_outcomes == [
        (200, "attacker-pk@example.no"),
        (200, "attacker-pk@example.no"),
    ]


@pytest.mark.asyncio
async def test_passkey_finish_registration_enforces_cap_on_concurrent_challenges(
    client: TestClient, database_url: str
) -> None:
    """Two concurrent begin_registration challenges at count 14 cannot register 16 passkeys."""
    session = register(client, email="pk-cap@example.no", full_name="Cap User")
    _verify_email(client, email="pk-cap@example.no")
    user_id = int(session["user"]["id"])

    engine, sessions = await _make_db_session(database_url)
    try:
        async with sessions() as db:
            for idx in range(passkeys.MAX_PASSKEYS_PER_USER - 1):
                db.add(
                    PasskeyCredential(
                        user_id=user_id,
                        credential_id=b64url_encode(f"seed-cred-{idx}".encode()),
                        public_key_pem="-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----",
                        algorithm=COSE_ALG_ES256,
                        sign_count=0,
                        device_name=f"Seed {idx}",
                        transports="internal",
                        created_at=utc_now(),
                    )
                )
            await db.commit()
    finally:
        await engine.dispose()

    b1 = write(
        client, "POST", "/api/v1/account/passkeys/register/begin", json={"password": PASSWORD}
    )
    b2 = write(
        client, "POST", "/api/v1/account/passkeys/register/begin", json={"password": PASSWORD}
    )
    assert b1.status_code == 200 and b2.status_code == 200

    def _finish_payload(opts: dict[str, Any], name: str) -> dict[str, Any]:
        priv = ec.generate_private_key(ec.SECP256R1())
        cid = secrets.token_bytes(32)
        att = _make_es256_attestation(private_key=priv, rp_id=opts["rp"]["id"], credential_id=cid)
        cd = json.dumps(
            {"type": "webauthn.create", "challenge": opts["challenge"], "origin": TEST_ORIGIN}
        ).encode("utf-8")
        return {
            "credential_id": b64url_encode(cid),
            "client_data_json": b64url_encode(cd),
            "attestation_object": b64url_encode(att),
            "device_name": name,
        }

    f1 = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/finish",
        json=_finish_payload(b1.json(), "Key 15"),
    )
    assert f1.status_code == 201, f1.text

    f2 = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/finish",
        json=_finish_payload(b2.json(), "Key 16"),
    )
    assert f2.status_code == 409, f2.text
    assert f2.json()["code"] == "passkey_limit"


# --- 2. Refresh token stale sibling retirement -----------------------------------


def test_stale_sibling_refresh_token_triggers_immediate_reuse_stop(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retiring a stale unspent sibling must NOT grant it a fresh 30 s replay grace window."""
    register(client, email="sibling-rt@example.no", full_name="Sibling Owner")
    cid = _setup_company(client)
    t0 = utc_now()
    monkeypatch.setattr(clock, "utc_now", lambda: t0)
    monkeypatch.setattr(agent_keys, "utc_now", lambda: t0)

    initial = agent_tokens(client, connection_key(client, cid))
    rt0 = initial["refresh_token"]

    # Two concurrent refreshes within the 30 s grace window create two sibling refresh tokens.
    r1 = client.post(
        "/api/v1/agent/token", json={"grant_type": "refresh_token", "refresh_token": rt0}
    )
    r2 = client.post(
        "/api/v1/agent/token", json={"grant_type": "refresh_token", "refresh_token": rt0}
    )
    assert r1.status_code == 200 and r2.status_code == 200
    rt_a = r1.json()["refresh_token"]
    rt_b = r2.json()["refresh_token"]

    # Advance 2 minutes (> 30 s grace) and rotate rt_a, which retires stale sibling rt_b.
    t1 = t0 + timedelta(minutes=2)
    monkeypatch.setattr(clock, "utc_now", lambda: t1)
    monkeypatch.setattr(agent_keys, "utc_now", lambda: t1)
    r3 = client.post(
        "/api/v1/agent/token", json={"grant_type": "refresh_token", "refresh_token": rt_a}
    )
    assert r3.status_code == 200, r3.text

    # Replaying retired sibling rt_b within 1 s must immediately stop the key!
    t2 = t1 + timedelta(seconds=1)
    monkeypatch.setattr(clock, "utc_now", lambda: t2)
    monkeypatch.setattr(agent_keys, "utc_now", lambda: t2)
    replay_stale = client.post(
        "/api/v1/agent/token", json={"grant_type": "refresh_token", "refresh_token": rt_b}
    )
    assert replay_stale.status_code == 400, replay_stale.text
    assert replay_stale.json()["code"] == "refresh_token_reused"


# --- 3. Portal CORS / CSRF trailing-slash & double-slash bypass ------------------


def test_portal_origin_blocks_trailing_and_double_slash_auth_paths() -> None:
    cfg = Settings(
        cors_origins=["https://myntos.no"],
        frontend_base_url="https://myntos.no",
        ansatt_base_url="https://ansatt.myntos.no",
        timelister_base_url="https://timelister.myntos.no",
    )
    for portal in ("https://ansatt.myntos.no", "https://timelister.myntos.no"):
        for bypass_path in (
            "/api/v1/auth/password/",
            "/api/v1/auth/password///",
            "/api/v1/auth//password",
            "/api/v1/auth/bankid/link/",
            "/api/v1/auth/google/link/",
            "/api/v1/auth/email-change/confirm/",
            "/api/v1/auth/switch-to-email/confirm/",
            "/api/v1/auth/email/release/",
        ):
            assert not origin_allowed_for_path(portal, bypass_path, cfg, method="POST"), (
                f"Expected portal {portal} to be blocked on {bypass_path}"
            )
            assert not origin_allowed_for_path(portal, bypass_path, cfg), (
                f"Expected portal {portal} to be blocked on {bypass_path} without method"
            )
        assert origin_allowed_for_path(portal, "/api/v1/auth/me", cfg, method="GET")
        assert origin_allowed_for_path(portal, "/api/v1/auth/login/", cfg, method="POST")


# --- 4. PSD2 / Mottatt-mail idempotency replay bypass after revocation -----------


@pytest.mark.asyncio
async def test_idempotency_does_not_replay_cached_200_when_approval_hold_now_required(
    client: TestClient, database_url: str
) -> None:
    """After revoking mottak_mail_read_allowed, replaying a cached 200 key must hold 202."""
    register(client, email="idem-mottak@example.no", full_name="Idem Eier")
    cid = _setup_company(client)

    enabled = write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    assert enabled.status_code == 200, enabled.text
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Mottak Key", "scopes": ["read", "write"]},
    )
    assert created.status_code == 201, created.text
    key_id = int(created.json()["key"]["id"])
    tokens = agent_tokens(client, created.json()["connection_key"])
    hdr = {"Authorization": f"Bearer {tokens['access_token']}"}

    # Upload a minimal valid PDF to Mottatt inbox so we have a real mail_id to dismiss.
    minimal_pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
    up = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/last-opp",
        files=[("files", ("kvittering.pdf", minimal_pdf, "application/pdf"))],
    )
    assert up.status_code == 201, up.text
    mail_id = int(up.json()[0]["id"])

    # Enable mottak-epost access on the key.
    enable_mail = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/mottak-epost",
        json={"allowed": True},
    )
    assert enable_mail.status_code == 200, enable_mail.text

    # Run a mottak-mail write with Idempotency-Key -> caches a 200 OK response directly.
    idem_key = "mottak-dismiss-revoke-test-1"
    dismiss_url = f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/avvis"
    first = client.post(dismiss_url, headers={**hdr, "Idempotency-Key": idem_key})
    assert first.status_code == 200, first.text

    # Revoke mottak_mail_read_allowed directly (simulating revocation without manual purge).
    engine, sessions = await _make_db_session(database_url)
    try:
        async with sessions() as db:
            await db.execute(
                update(AgentKey).where(AgentKey.id == key_id).values(mottak_mail_read_allowed=False)
            )
            await db.commit()
    finally:
        await engine.dispose()

    # Replaying the exact same Idempotency-Key must NOT replay the cached 200; it must hold 202!
    replayed = client.post(dismiss_url, headers={**hdr, "Idempotency-Key": idem_key})
    assert replayed.status_code == 202, replayed.text
    assert replayed.json()["code"] == "approval_pending"
    assert replayed.headers.get("Idempotency-Replayed") is None

    # A second retry while still needing approval cleanly replays the 202 (no duplicate card).
    retry_202 = client.post(dismiss_url, headers={**hdr, "Idempotency-Key": idem_key})
    assert retry_202.status_code == 202, retry_202.text
    assert retry_202.headers.get("Idempotency-Replayed") == "true"

    # Also verify idempotency.purge_for_key deletes that key's records.
    engine2, sessions2 = await _make_db_session(database_url)
    try:
        async with sessions2() as db:
            removed = await idempotency.purge_for_key(db, key_id=key_id)
            await db.commit()
            assert removed >= 1
            remaining = await db.scalar(
                select(IdempotencyRecord.id).where(IdempotencyRecord.actor_key == f"key:{key_id}")
            )
            assert remaining is None
    finally:
        await engine2.dispose()


# --- 5. post_when_body fails closed on oversized/invalid Content-Length ----------


@pytest.mark.asyncio
async def test_resolve_effective_key_scope_fails_closed_on_oversized_or_bad_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeRoute:
        openapi_extra = key_write(
            "oppdater",
            post_when_body="book_settlement",
            post_label="bokføre oppgjør",
        )

    monkeypatch.setenv("AGENT_APPROVAL_MAX_BYTES", "64")
    get_settings.cache_clear()
    try:
        req_bad_cl = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/v1/test",
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", b"not-a-number"),
                ],
                "query_string": b"",
            }
        )
        scope, label = await resolve_effective_key_scope(req_bad_cl, _FakeRoute())
        assert scope is AgentKeyScope.POST
        assert label == "bokføre oppgjør"

        big_body = json.dumps({"book_settlement": True, "pad": "x" * 128}).encode("utf-8")

        async def _receive_big() -> dict[str, Any]:
            return {"type": "http.request", "body": big_body, "more_body": False}

        req_big = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/v1/test",
                "headers": [(b"content-type", b"application/json")],
                "query_string": b"",
            },
            receive=_receive_big,
        )
        scope_big, _ = await resolve_effective_key_scope(req_big, _FakeRoute())
        assert scope_big is AgentKeyScope.POST
    finally:
        get_settings.cache_clear()


# --- 6. ID-porten & BankID blank acr_values + OIDC/Apple azp & curve checks ------


def _rsa_key_and_jwks(kid: str = "k1") -> tuple[rsa.RSAPrivateKey, dict[str, Any]]:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key()))
    pub_jwk["kid"] = kid
    pub_jwk["use"] = "sig"
    pub_jwk["alg"] = "RS256"
    return priv, {"keys": [pub_jwk]}


@pytest.mark.asyncio
async def test_idporten_blank_acr_falls_back_to_loa_high_and_checks_azp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priv, jwks = _rsa_key_and_jwks()
    client = IdPortenClient(
        client_id="myntos-idp",
        redirect_uri="https://api.myntos.no/cb",
        well_known_url="https://idporten.test/.well-known/openid-configuration",
        scope="openid",
        acr_values="   ",
        client_secret="sec",
    )
    now_ts = int(utc_now().timestamp())

    async def fake_meta() -> dict[str, Any]:
        return {"issuer": "https://idporten.test"}

    async def fake_jwks(*, refresh: bool = False) -> dict[str, Any]:
        del refresh
        return jwks

    monkeypatch.setattr(client, "_get_metadata", fake_meta)
    monkeypatch.setattr(client, "_get_jwks", fake_jwks)

    low_loa = jwt.encode(
        {
            "iss": "https://idporten.test",
            "aud": "myntos-idp",
            "sub": "sub-1",
            "iat": now_ts,
            "exp": now_ts + 300,
            "nonce": "n1",
            "acr": "idporten-loa-substantial",
        },
        priv,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    with pytest.raises(IdPortenError, match="idporten-loa-high"):
        await client._verify_id_token(low_loa, nonce="n1")

    bad_azp = jwt.encode(
        {
            "iss": "https://idporten.test",
            "aud": ["myntos-idp", "other-client"],
            "azp": "other-client",
            "sub": "sub-1",
            "iat": now_ts,
            "exp": now_ts + 300,
            "nonce": "n1",
            "acr": "idporten-loa-high",
        },
        priv,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    with pytest.raises(IdPortenError, match="azp"):
        await client._verify_id_token(bad_azp, nonce="n1")

    non_ascii_nonce = jwt.encode(
        {
            "iss": "https://idporten.test",
            "aud": "myntos-idp",
            "sub": "sub-1",
            "iat": now_ts,
            "exp": now_ts + 300,
            "nonce": "æøå",
            "acr": "idporten-loa-high",
        },
        priv,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    with pytest.raises(IdPortenError, match="nonce"):
        await client._verify_id_token(non_ascii_nonce, nonce="n1")


def test_bankid_blank_acr_env_still_enforces_default_substantial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BANKID_ACR_VALUES", "   ")
    get_settings.cache_clear()
    try:
        with pytest.raises(OidcError, match="does not satisfy"):
            bankid_profile(
                {
                    "sub": "bankid-sub",
                    "name": "Ola Nordmann",
                    "identityscheme": "nobankid-oidc",
                    "acr": "urn:grn:authn:no:vipps",
                }
            )
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_oidc_and_apple_verify_azp_blank_nonce_non_ascii_and_p256_curve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priv, jwks = _rsa_key_and_jwks()
    now_ts = int(utc_now().timestamp())

    oidc_c = OidcClient(
        ProviderConfig(
            code="google",
            label="Google",
            scope="openid email",
            client_id="cid-myntos",
            client_secret="sec",
            redirect_uri="https://api.myntos.no/cb",
            well_known_url="https://idp.test/.well-known/openid-configuration",
        )
    )

    async def fake_meta(*, log_error: bool = True) -> dict[str, Any]:
        del log_error
        return {"issuer": "https://idp.test"}

    async def fake_jwks(*, refresh: bool = False) -> dict[str, Any]:
        del refresh
        return jwks

    monkeypatch.setattr(oidc_c, "_get_metadata", fake_meta)
    monkeypatch.setattr(oidc_c, "_get_jwks", fake_jwks)

    multi_aud_no_azp = jwt.encode(
        {
            "iss": "https://idp.test",
            "aud": ["cid-myntos", "evil-app"],
            "sub": "u1",
            "iat": now_ts,
            "exp": now_ts + 300,
            "nonce": "good-nonce",
        },
        priv,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    with pytest.raises(OidcError, match="azp"):
        await oidc_c._verify_id_token(multi_aud_no_azp, nonce="good-nonce")

    non_ascii_tok = jwt.encode(
        {
            "iss": "https://idp.test",
            "aud": "cid-myntos",
            "sub": "u1",
            "iat": now_ts,
            "exp": now_ts + 300,
            "nonce": "æøå-nonce",
        },
        priv,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    with pytest.raises(OidcError, match="nonce"):
        await oidc_c._verify_id_token(non_ascii_tok, nonce="good-nonce")

    apple_v = AppleIdentityVerifier(audience="no.myntos.app", issuer="https://apple.test")
    monkeypatch.setattr(apple_v, "_get_jwks", fake_jwks)

    with pytest.raises(OidcError, match="non-empty nonce"):
        await apple_v.verify(identity_token="irrelevant", raw_nonce="   ")

    apple_bad_azp = jwt.encode(
        {
            "iss": "https://apple.test",
            "aud": ["no.myntos.app", "other.app"],
            "azp": "other.app",
            "sub": "a1",
            "iat": now_ts,
            "exp": now_ts + 300,
            "nonce": hashlib.sha256(b"raw-n").hexdigest(),
        },
        priv,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    with pytest.raises(OidcError, match="azp"):
        await apple_v.verify(identity_token=apple_bad_azp, raw_nonce="raw-n")

    p384 = ec.generate_private_key(ec.SECP384R1())
    p384_pem = p384.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    with pytest.raises(ProviderNotConfiguredError, match="P-256"):
        load_apple_private_key(key_material=p384_pem)


# --- 7. Non-ASCII compare_digest safety ------------------------------------------


def test_non_ascii_compare_digest_helpers_never_raise_typeerror() -> None:
    assert tokens_equal("æøå", "ascii") is False
    assert tokens_equal("æøå", "æøå") is True
    assert verify_pkce_s256("a" * 43, "æøå-challenge") is False

    state = "test-flow-state"
    cookie_name = _flow_cookie(hash_token(state))
    req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/cb",
            "headers": [(b"cookie", f"{cookie_name}=\xc3\xa6\xc3\xb8".encode("latin-1"))],
        }
    )
    assert started_here(req, state) is False


# --- 8. OAuth 2.1 exchange 2FA re-check & revoke_oauth_client cleanup ------------


@pytest.mark.asyncio
async def test_oauth_exchange_rechecks_company_2fa_and_revoke_clears_flags_and_idem(
    client: TestClient, database_url: str
) -> None:
    register(client, email="oauth-2fa@example.no", full_name="OAuth 2FA Eier")
    cid = _setup_company(client)
    enabled = write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    assert enabled.status_code == 200, enabled.text

    created_client = write(
        client,
        "POST",
        "/api/v1/oauth/clients",
        json={"name": "2FA Test Client", "redirect_uris": ["http://localhost:8765/cb"]},
    )
    assert created_client.status_code == 201, created_client.text
    client_id = created_client.json()["client_id"]

    verifier = "v" * 48
    challenge = compute_pkce_s256_challenge(verifier)

    # First: mint a live OAuth key, set psd2/mottak flags + idempotency row, and revoke client.
    auth_live = write(
        client,
        "POST",
        "/api/v1/oauth/authorize",
        json={
            "client_id": client_id,
            "company_id": cid,
            "redirect_uri": "http://localhost:8765/cb",
            "scopes": ["read"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
    )
    assert auth_live.status_code == 200, auth_live.text
    exch_live = client.post(
        "/api/v1/oauth/token",
        json={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": auth_live.json()["code"],
            "redirect_uri": "http://localhost:8765/cb",
            "code_verifier": verifier,
        },
    )
    assert exch_live.status_code == 200, exch_live.text

    engine, sessions = await _make_db_session(database_url)
    try:
        async with sessions() as db:
            child_key = await db.scalar(
                select(AgentKey).where(AgentKey.oauth_client_id == client_id)
            )
            assert child_key is not None
            child_key_id = child_key.id
            child_key.psd2_read_allowed = True
            child_key.mottak_mail_read_allowed = True
            db.add(
                IdempotencyRecord(
                    actor_key=f"key:{child_key_id}",
                    company_scope=cid,
                    method="POST",
                    path=f"/api/v1/companies/{cid}/parties",
                    idempotency_key="oauth-revoke-idem",
                    request_hash="a" * 64,
                    state="completed",
                    status_code=201,
                    response_body=b"{}",
                    created_at=utc_now(),
                    expires_at=utc_now() + timedelta(hours=1),
                )
            )
            await db.commit()
    finally:
        await engine.dispose()

    del_client = write(client, "DELETE", f"/api/v1/oauth/clients/{client_id}")
    assert del_client.status_code == 204, del_client.text

    engine2, sessions2 = await _make_db_session(database_url)
    try:
        async with sessions2() as db:
            revoked_key = await db.get(AgentKey, child_key_id)
            assert revoked_key is not None
            assert revoked_key.revoked_at is not None
            assert revoked_key.psd2_read_allowed is False
            assert revoked_key.mottak_mail_read_allowed is False
            leftover = await db.scalar(
                select(IdempotencyRecord.id).where(
                    IdempotencyRecord.actor_key == f"key:{child_key_id}"
                )
            )
            assert leftover is None
    finally:
        await engine2.dispose()

    # Second: authorize a new client BEFORE mandatory 2FA, turn on 2FA, then exchange -> 403!
    client2 = write(
        client,
        "POST",
        "/api/v1/oauth/clients",
        json={"name": "2FA Policy Client", "redirect_uris": ["http://localhost:8765/cb"]},
    )
    assert client2.status_code == 201, client2.text
    client2_id = client2.json()["client_id"]
    auth_res = write(
        client,
        "POST",
        "/api/v1/oauth/authorize",
        json={
            "client_id": client2_id,
            "company_id": cid,
            "redirect_uri": "http://localhost:8765/cb",
            "scopes": ["read"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
    )
    assert auth_res.status_code == 200, auth_res.text
    code = auth_res.json()["code"]

    policy_on = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/sikkerhet/2fa-policy",
        json={"require_2fa_all": True, "require_2fa_accountants": True},
    )
    assert policy_on.status_code == 200, policy_on.text

    exch = client.post(
        "/api/v1/oauth/token",
        json={
            "grant_type": "authorization_code",
            "client_id": client2_id,
            "code": code,
            "redirect_uri": "http://localhost:8765/cb",
            "code_verifier": verifier,
        },
    )
    assert exch.status_code == 403, exch.text
    assert exch.json()["code"] == "two_factor_required"


# --- 9. Integration key last_used_at not updated on unauthorized IP refusal ------


@pytest.mark.asyncio
async def test_integration_key_last_used_at_not_updated_on_ip_refusal(
    client: TestClient, database_url: str
) -> None:
    register(client, email="ik-ip@example.no", full_name="IK Eier")
    cid = _setup_company(client)
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/integrasjonsnokler",
        json={"name": "Faktura-server", "purpose": "faktura", "allowed_ips": ["198.51.100.10"]},
    )
    assert created.status_code == 201, created.text
    secret = created.json()["secret"]
    key_id = int(created.json()["key"]["id"])

    for _ in range(get_settings().agent_key_refusals_before_suspension):
        res = client.get(
            f"/api/v1/companies/{cid}/faktura",
            headers={"Authorization": f"Bearer {secret}"},
        )
        assert res.status_code == 403

    engine, sessions = await _make_db_session(database_url)
    try:
        async with sessions() as db:
            row = await db.get(AgentKey, key_id)
            assert row is not None
            assert row.revoked_at is not None
            assert row.last_used_at is None
    finally:
        await engine.dispose()


# --- 10. MCP TypeError does not leak internal exception details ------------------


@pytest.mark.asyncio
async def test_mcp_tools_call_does_not_leak_raw_typeerror_message(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    register(client, email="mcp-typeerr@example.no", full_name="MCP Eier")
    cid = _setup_company(client)
    hdr = agent_header(client, cid, scopes=("read",))
    token = hdr["Authorization"].removeprefix("Bearer ")

    async def _boom(*args: Any, **kwargs: Any) -> dict[str, Any]:
        del args, kwargs
        raise TypeError("_internal_secret_helper() got an unexpected keyword argument 'secret'")

    monkeypatch.setattr("myntos.auth.oauth_mcp.mcp_server._call_mcp_tool", _boom)

    engine, sessions = await _make_db_session(database_url)
    try:
        async with sessions() as db:
            access = await agent_keys.resolve_access_token(db, token)
            resp = await handle_mcp_jsonrpc(
                db,
                payload={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "get_company_overview", "arguments": {}},
                },
                access=access,
            )
            assert resp is not None
            structured = resp["result"]["structuredContent"]
            assert structured["error"] == "invalid_arguments"
            assert "_internal_secret_helper" not in structured["detail"]
            assert structured["detail"] == "ugyldige parametere i forespørselen"
    finally:
        await engine.dispose()


# --- 11. Supplier credit-note offset & recurring-invoice TOCTOU fingerprints -----


@pytest.mark.asyncio
async def test_credit_note_offset_reversal_fingerprint_hashes_credit_note_application(
    client: TestClient, database_url: str
) -> None:
    """TOCTOU snapshot on /leverandorfakturaer/avregninger/{application_id}/reversering hashes
    SupplierCreditNoteApplication and detects reversal."""
    register(client, email="cn-fp@example.no", full_name="CN Eier")
    cid = _setup_company(client)

    engine, sessions = await _make_db_session(database_url)
    try:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            supplier = await party_service.create_party(
                db,
                company=company,
                party_type=PartyType.LEVERANDOR,
                name="Leverandør AS",
                orgnr="987654325",
            )
            inv = await leverandor_service.register_supplier_invoice(
                db,
                company=company,
                party_id=supplier.id,
                invoice_number="INV-100",
                invoice_date=date(2026, 3, 1),
                due_date=date(2026, 3, 31),
                description="Kontorrekvisita",
                is_credit_note=False,
                lines=[
                    leverandor_service.SupplierInvoiceLineInput(
                        type_code="varekjop",
                        gross_amount=Decimal("1250.00"),
                        tax_code="1",
                        description="Varer",
                    )
                ],
            )
            cn = await leverandor_service.register_supplier_invoice(
                db,
                company=company,
                party_id=supplier.id,
                invoice_number="CN-100",
                invoice_date=date(2026, 3, 5),
                due_date=date(2026, 3, 5),
                description="Retur",
                is_credit_note=True,
                lines=[
                    leverandor_service.SupplierInvoiceLineInput(
                        type_code="varekjop",
                        gross_amount=Decimal("500.00"),
                        tax_code="1",
                        description="Retur varer",
                    )
                ],
            )
            applied = await credit_note_offset.apply_credit_note(
                db,
                company=company,
                credit_note_id=cn.id,
                supplier_invoice_id=inv.id,
                applied_date=date(2026, 3, 6),
                applied_amount=Decimal("500.00"),
            )
            app_id = applied.application.id
            await db.flush()

            path = f"/api/v1/companies/{cid}/leverandorfakturaer/avregninger/{app_id}/reversering"
            fp_before = await compute_target_fingerprint(db, client.app, company, "POST", path)
            assert fp_before is not None

            await credit_note_offset.reverse_credit_note_application(
                db,
                company=company,
                application_id=app_id,
                reason="Feilføring test",
            )
            await db.flush()
            fp_after = await compute_target_fingerprint(db, client.app, company, "POST", path)
            assert fp_after is not None
            assert fp_after != fp_before
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_recurring_invoice_fingerprint_detects_party_email_and_address_mutation(
    client: TestClient, database_url: str
) -> None:
    session = register(client, email="rec-fp@example.no", full_name="Rec Eier")
    org_id = int(session["memberships"][0]["organization_id"])
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000012",
            "name": "Rec FP AS",
            "first_financial_year": 2026,
            "vat_registered": True,
            "bank_account": ACCOUNT,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
        },
    )
    assert created.status_code == 201, created.text
    cid = int(created.json()["id"])

    engine, sessions = await _make_db_session(database_url)
    try:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            company.email = "faktura@recfp.no"
            company.recurring_setup_completed_at = utc_now()
            await db.flush()
            customer = await party_service.create_party(
                db,
                company=company,
                party_type=PartyType.KUNDE,
                name="Kunde AS",
                orgnr="987654325",
                email="faktura@kunde.no",
                address_line="Storgata 1",
                postal_code="0155",
                city="Oslo",
            )
            tpl = await recurring_service.create_recurring(
                db,
                company=company,
                title="Månedlig avtale",
                party_id=customer.id,
                interval=RecurringInterval.MAANEDLIG,
                next_issue_date=date(2026, 4, 1),
                lines=[
                    faktura_service.LineInput(
                        description="Drift",
                        quantity=Decimal("1"),
                        unit_price=Decimal("5000.00"),
                        tax_code="3",
                    )
                ],
            )
            await db.flush()

            path = f"/api/v1/companies/{cid}/faste-fakturaer/{tpl.id}/generer"
            fp1 = await compute_target_fingerprint(db, client.app, company, "POST", path)
            assert fp1 is not None

            customer.email = "attacker@evil.example"
            await db.flush()
            fp2 = await compute_target_fingerprint(db, client.app, company, "POST", path)
            assert fp2 is not None and fp2 != fp1

            customer.address_line = "Endret gate 99"
            await db.flush()
            fp3 = await compute_target_fingerprint(db, client.app, company, "POST", path)
            assert fp3 is not None and fp3 != fp2
    finally:
        await engine.dispose()


# --- 12. Dynamic PSD2 gate covers statement import dedup oracle ------------------


def test_psd2_gate_holds_statement_imports_when_company_has_ztl_statements(
    client: TestClient,
) -> None:
    session = register(client, email="psd2-import-gate@example.no", full_name="PSD2 Eier")
    org_id = int(session["memberships"][0]["organization_id"])
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000012",
            "name": "Bank Import Gate AS",
            "first_financial_year": YEAR,
            "vat_registered": True,
            "bank_account": ACCOUNT,
        },
    )
    assert created.status_code == 201, created.text
    cid = int(created.json()["id"])

    _seed_ztl_statement(client, company_id=cid)
    hdr = agent_header(client, cid, scopes=("read", "write", "post"))

    held = client.post(
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": ("camt053_mars.xml", CAMT_MARCH, "application/xml")},
        headers=hdr,
    )
    assert held.status_code == 202, held.text
    assert held.json()["code"] == "approval_pending"
    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{held.json()['approval_id']}").json()
    assert card["is_psd2"] is True
