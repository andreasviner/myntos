"""Tests for Passkeys (WebAuthn FIDO2), Mandatory 2FA Policy (#19),
OAuth 2.1 + PKCE (S256), Streamable HTTP Remote MCP Server, and
Developer Sandbox Companies (#54).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import struct
from datetime import date
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from fastapi.testclient import TestClient

from myntos.auth import (
    oauth_models,  # noqa: F401 - register tables
    passkey_models,  # noqa: F401 - register tables
)
from myntos.auth.oauth_mcp import compute_pkce_s256_challenge
from myntos.auth.passkeys import (
    COSE_ALG_ES256,
    COSE_ALG_RS256,
    b64url_encode,
    cose_key_to_public_key_pem,
    decode_cbor,
)
from tests.conftest import (
    PASSWORD,
    TEST_ORIGIN,
    agent_header,
    join_company,
    register,
    write,
)


def setup_company(
    client: TestClient, *, orgnr: str = "999000010", name: str = "Test Selskap AS"
) -> int:
    me = client.get("/api/v1/auth/me").json()
    org_id = int(me["memberships"][0]["organization_id"])
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "vat_registered": True,
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


# --- Minimal CBOR encoder for generating real WebAuthn test fixtures ----------


def _cbor_head(major: int, value: int) -> bytes:
    if value < 24:
        return bytes([(major << 5) | value])
    if value < 256:
        return bytes([(major << 5) | 24, value])
    if value < 65536:
        return bytes([(major << 5) | 25]) + struct.pack(">H", value)
    return bytes([(major << 5) | 26]) + struct.pack(">I", value)


def _encode_cbor(obj: Any) -> bytes:
    if isinstance(obj, bool):
        return b"\xf5" if obj else b"\xf4"
    if isinstance(obj, int):
        if obj >= 0:
            return _cbor_head(0, obj)
        return _cbor_head(1, -1 - obj)
    if isinstance(obj, bytes):
        return _cbor_head(2, len(obj)) + obj
    if isinstance(obj, str):
        raw = obj.encode("utf-8")
        return _cbor_head(3, len(raw)) + raw
    if isinstance(obj, list):
        return _cbor_head(4, len(obj)) + b"".join(_encode_cbor(v) for v in obj)
    if isinstance(obj, dict):
        return _cbor_head(5, len(obj)) + b"".join(
            _encode_cbor(k) + _encode_cbor(v) for k, v in obj.items()
        )
    raise TypeError(f"unsupported CBOR test type: {type(obj)}")


def _make_es256_attestation(
    *,
    private_key: ec.EllipticCurvePrivateKey,
    rp_id: str,
    credential_id: bytes,
    sign_count: int = 0,
) -> bytes:
    nums = private_key.public_key().public_numbers()
    x_bytes = nums.x.to_bytes(32, "big")
    y_bytes = nums.y.to_bytes(32, "big")
    cose_key = _encode_cbor(
        {
            1: 2,  # kty: EC2
            3: COSE_ALG_ES256,  # alg: ES256 (-7)
            -1: 1,  # crv: P-256
            -2: x_bytes,
            -3: y_bytes,
        }
    )
    rp_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
    flags = bytes([0x45])  # UP (0x01) | UV (0x04) | AT (0x40)
    counter = struct.pack(">I", sign_count)
    aaguid = b"\x00" * 16
    cred_len = struct.pack(">H", len(credential_id))
    auth_data = rp_hash + flags + counter + aaguid + cred_len + credential_id + cose_key
    return _encode_cbor({"fmt": "none", "attStmt": {}, "authData": auth_data})


def _make_assertion(
    *,
    private_key: ec.EllipticCurvePrivateKey,
    rp_id: str,
    challenge: str,
    origin: str,
    sign_count: int = 1,
) -> tuple[str, str, str]:
    client_data_bytes = json.dumps(
        {"type": "webauthn.get", "challenge": challenge, "origin": origin}
    ).encode("utf-8")
    rp_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
    auth_data = rp_hash + bytes([0x05]) + struct.pack(">I", sign_count)  # UP | UV
    signed_payload = auth_data + hashlib.sha256(client_data_bytes).digest()
    sig = private_key.sign(signed_payload, ec.ECDSA(hashes.SHA256()))
    return b64url_encode(client_data_bytes), b64url_encode(auth_data), b64url_encode(sig)


@pytest.fixture
def feature_client(client: TestClient) -> TestClient:
    """Return the standard test client (passkeys + oauth_mcp routers are wired in router.py)."""
    return client


# --- 1. Passkeys (WebAuthn FIDO2) & Mandatory 2FA Policy ----------------------


def test_cbor_and_cose_rs256_decoding_and_verification() -> None:
    rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nums = rsa_priv.public_key().public_numbers()
    n_bytes = nums.n.to_bytes((nums.n.bit_length() + 7) // 8, "big")
    e_bytes = nums.e.to_bytes((nums.e.bit_length() + 7) // 8, "big")
    raw_cbor = _encode_cbor({1: 3, 3: COSE_ALG_RS256, -1: n_bytes, -2: e_bytes})
    decoded, offset = decode_cbor(raw_cbor)
    assert offset == len(raw_cbor)
    pem, alg = cose_key_to_public_key_pem(decoded)
    assert alg == COSE_ALG_RS256
    assert pem.startswith("-----BEGIN PUBLIC KEY-----")

    # Verify real RS256 WebAuthn signature roundtrip
    from myntos.auth.passkeys import verify_webauthn_signature

    auth_data = hashlib.sha256(b"testserver").digest() + bytes([0x05]) + struct.pack(">I", 1)
    client_data = b'{"type":"webauthn.get","challenge":"abc","origin":"https://testserver"}'
    sig = rsa_priv.sign(
        auth_data + hashlib.sha256(client_data).digest(),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    assert verify_webauthn_signature(
        public_key_pem=pem,
        algorithm=COSE_ALG_RS256,
        authenticator_data=auth_data,
        client_data_json=client_data,
        signature=sig,
    )


def _verify_email(client: TestClient, *, email: str | None = None) -> None:
    from myntos.api.deps import get_mailer
    from tests.conftest import RecordingMailer

    outbox: RecordingMailer = client.app.dependency_overrides[get_mailer]()  # type: ignore[attr-defined]
    marker = "/bekreft-epost/#token="
    for mail in reversed(outbox.sent):
        if email is not None and mail.to.lower() != email.lower():
            continue
        if marker in mail.text:
            token = mail.text.split(marker, maxsplit=1)[1].split()[0]
            resp = write(client, "POST", "/api/v1/auth/email/verify", json={"token": token})
            assert resp.status_code == 204, resp.text
            return


def test_passkey_webauthn_es256_registration_and_login_flow(feature_client: TestClient) -> None:
    register(feature_client, email="passkey@example.no", full_name="Passnøkkel Bruker")
    _verify_email(feature_client)

    # 1. Begin registration (requires re-authentication, SEC-06)
    begin = write(
        feature_client,
        "POST",
        "/api/v1/account/passkeys/register/begin",
        json={"password": PASSWORD},
    )
    assert begin.status_code == 200, begin.text
    opts = begin.json()
    challenge = opts["challenge"]
    rp_id = opts["rp"]["id"]
    assert rp_id == "testserver"

    # 2. Generate real NIST P-256 key pair & WebAuthn attestationObject
    priv = ec.generate_private_key(ec.SECP256R1())
    cred_id_bytes = secrets.token_bytes(32)
    cred_id_b64 = b64url_encode(cred_id_bytes)
    att_obj = _make_es256_attestation(
        private_key=priv, rp_id=rp_id, credential_id=cred_id_bytes, sign_count=0
    )
    client_data = json.dumps(
        {"type": "webauthn.create", "challenge": challenge, "origin": TEST_ORIGIN}
    ).encode("utf-8")

    # Wrong origin rejected
    bad_origin_cd = json.dumps(
        {"type": "webauthn.create", "challenge": challenge, "origin": "https://evil.example"}
    ).encode("utf-8")
    bad_orig = write(
        feature_client,
        "POST",
        "/api/v1/account/passkeys/register/finish",
        json={
            "credential_id": cred_id_b64,
            "client_data_json": b64url_encode(bad_origin_cd),
            "attestation_object": b64url_encode(att_obj),
            "device_name": "Evil Key",
        },
    )
    assert bad_orig.status_code == 401

    # Valid registration succeeds
    fin = write(
        feature_client,
        "POST",
        "/api/v1/account/passkeys/register/finish",
        json={
            "credential_id": cred_id_b64,
            "client_data_json": b64url_encode(client_data),
            "attestation_object": b64url_encode(att_obj),
            "device_name": "MacBook Pro Touch ID",
            "transports": ["internal", "hybrid"],
        },
    )
    assert fin.status_code == 201, fin.text
    passkey_id = fin.json()["id"]
    assert fin.json()["algorithm"] == COSE_ALG_ES256

    # Replaying consumed registration challenge fails
    replay = write(
        feature_client,
        "POST",
        "/api/v1/account/passkeys/register/finish",
        json={
            "credential_id": cred_id_b64,
            "client_data_json": b64url_encode(client_data),
            "attestation_object": b64url_encode(att_obj),
            "device_name": "Replay",
        },
    )
    assert replay.status_code == 400

    # List passkeys
    listed = feature_client.get("/api/v1/account/passkeys")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["device_name"] == "MacBook Pro Touch ID"

    # 3. Passwordless login from a fresh anonymous client
    anon = TestClient(feature_client.app, base_url=TEST_ORIGIN)
    l_begin = anon.post(
        "/api/v1/auth/passkeys/login/begin",
        json={"email": "passkey@example.no"},
        headers={"Origin": TEST_ORIGIN},
    )
    assert l_begin.status_code == 200, l_begin.text
    l_opts = l_begin.json()
    # Unauthenticated begin_login must never enumerate credential IDs (SEC-21).
    assert l_opts["allowCredentials"] == []

    # Bad signature rejected and consumes the challenge (SEC-21)
    cd_b64, ad_b64, sig_b64 = _make_assertion(
        private_key=priv,
        rp_id=l_opts["rpId"],
        challenge=l_opts["challenge"],
        origin=TEST_ORIGIN,
        sign_count=5,
    )
    wrong_key = ec.generate_private_key(ec.SECP256R1())
    _, _, wrong_sig = _make_assertion(
        private_key=wrong_key,
        rp_id=l_opts["rpId"],
        challenge=l_opts["challenge"],
        origin=TEST_ORIGIN,
        sign_count=5,
    )
    bad_login = anon.post(
        "/api/v1/auth/passkeys/login/finish",
        json={
            "credential_id": cred_id_b64,
            "client_data_json": cd_b64,
            "authenticator_data": ad_b64,
            "signature": wrong_sig,
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert bad_login.status_code == 401

    # Fresh challenge for valid assertion (failed attempt consumed the previous challenge)
    l_opts_ok = anon.post(
        "/api/v1/auth/passkeys/login/begin",
        json={"email": "passkey@example.no"},
        headers={"Origin": TEST_ORIGIN},
    ).json()
    cd_b64, ad_b64, sig_b64 = _make_assertion(
        private_key=priv,
        rp_id=l_opts_ok["rpId"],
        challenge=l_opts_ok["challenge"],
        origin=TEST_ORIGIN,
        sign_count=5,
    )

    # Valid assertion logs in and sets working session cookie
    ok_login = anon.post(
        "/api/v1/auth/passkeys/login/finish",
        json={
            "credential_id": cred_id_b64,
            "client_data_json": cd_b64,
            "authenticator_data": ad_b64,
            "signature": sig_b64,
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert ok_login.status_code == 200, ok_login.text
    assert ok_login.json()["email"] == "passkey@example.no"
    me = anon.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "passkey@example.no"

    # Cloned / non-increasing sign_count (<= 5) rejected on next login
    l2 = anon.post(
        "/api/v1/auth/passkeys/login/begin",
        json={"email": "passkey@example.no"},
        headers={"Origin": TEST_ORIGIN},
    ).json()
    cd2, ad2, sig2 = _make_assertion(
        private_key=priv,
        rp_id=l2["rpId"],
        challenge=l2["challenge"],
        origin=TEST_ORIGIN,
        sign_count=5,  # must be > 5
    )
    cloned = anon.post(
        "/api/v1/auth/passkeys/login/finish",
        json={
            "credential_id": cred_id_b64,
            "client_data_json": cd2,
            "authenticator_data": ad2,
            "signature": sig2,
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert cloned.status_code == 401

    # Revoke passkey -> future logins fail
    revoked = write(feature_client, "DELETE", f"/api/v1/account/passkeys/{passkey_id}")
    assert revoked.status_code == 204
    assert feature_client.get("/api/v1/account/passkeys").json() == []


def test_mandatory_2fa_policy_and_compliance(feature_client: TestClient) -> None:
    register(feature_client, email="owner2fa@example.no", full_name="Eier")
    company_id = setup_company(feature_client)

    # Add a plain member (join_company signs feature_client in as member)
    join_company(feature_client, company_id, email="member2fa@example.no", role="member")
    # Verify plain member is refused PUT 2fa-policy (403)
    assert (
        write(
            feature_client,
            "PUT",
            f"/api/v1/companies/{company_id}/sikkerhet/2fa-policy",
            json={"require_2fa_all": True, "require_2fa_accountants": True},
        ).status_code
        == 403
    )
    # Sign back in as the owner
    login = write(
        feature_client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "owner2fa@example.no", "password": PASSWORD},
    )
    assert login.status_code == 200, login.text

    # Default policy: both False -> compliant
    p0 = feature_client.get(f"/api/v1/companies/{company_id}/sikkerhet/2fa-policy")
    assert p0.status_code == 200
    assert p0.json()["require_2fa_all"] is False
    assert p0.json()["require_2fa_accountants"] is False
    assert p0.json()["caller_compliance"]["compliant"] is True

    # Require 2FA for accountants/revisor/admin/owner
    p1 = write(
        feature_client,
        "PUT",
        f"/api/v1/companies/{company_id}/sikkerhet/2fa-policy",
        json={"require_2fa_all": False, "require_2fa_accountants": True},
    )
    assert p1.status_code == 200
    body1 = p1.json()
    assert body1["caller_compliance"]["required"] is True
    assert body1["caller_compliance"]["compliant"] is False
    assert body1["members_summary"]["total_members"] == 2
    assert body1["members_summary"]["required_members"] == 1
    assert body1["members_summary"]["non_compliant_required_members"] == 1

    # Register a passkey for owner -> owner becomes compliant!
    _verify_email(feature_client, email="owner2fa@example.no")
    opts = write(
        feature_client,
        "POST",
        "/api/v1/account/passkeys/register/begin",
        json={"password": PASSWORD},
    ).json()
    priv = ec.generate_private_key(ec.SECP256R1())
    cred_id = secrets.token_bytes(32)
    att = _make_es256_attestation(private_key=priv, rp_id=opts["rp"]["id"], credential_id=cred_id)
    cd = json.dumps(
        {"type": "webauthn.create", "challenge": opts["challenge"], "origin": TEST_ORIGIN}
    ).encode("utf-8")
    assert (
        write(
            feature_client,
            "POST",
            "/api/v1/account/passkeys/register/finish",
            json={
                "credential_id": b64url_encode(cred_id),
                "client_data_json": b64url_encode(cd),
                "attestation_object": b64url_encode(att),
                "device_name": "YubiKey 5",
            },
        ).status_code
        == 201
    )

    p2 = feature_client.get(f"/api/v1/companies/{company_id}/sikkerhet/2fa-policy").json()
    assert p2["caller_compliance"]["has_passkey"] is True
    assert p2["caller_compliance"]["compliant"] is True
    assert p2["members_summary"]["non_compliant_required_members"] == 0

    # Agent key can GET 2FA policy (KEY_READ) but cannot PUT (human-only -> 403)
    key_headers = agent_header(feature_client, company_id, scopes=("read", "write"))
    assert (
        feature_client.get(
            f"/api/v1/companies/{company_id}/sikkerhet/2fa-policy",
            headers=key_headers,
        ).status_code
        == 200
    )
    assert (
        feature_client.put(
            f"/api/v1/companies/{company_id}/sikkerhet/2fa-policy",
            json={"require_2fa_all": False, "require_2fa_accountants": False},
            headers=key_headers,
        ).status_code
        == 403
    )


# --- 2. OAuth 2.1 + PKCE (S256) & Streamable HTTP Remote MCP Server -----------


def test_oauth_pkce_flow_and_remote_mcp_server(feature_client: TestClient) -> None:
    register(feature_client, email="dev@example.no", full_name="Utvikler")
    company_id = setup_company(feature_client)
    # Turn on agent access on company
    assert (
        write(
            feature_client,
            "PUT",
            f"/api/v1/companies/{company_id}/agent-access",
            json={"enabled": True},
        ).status_code
        == 200
    )

    # Seed one voucher so MCP tools have live data
    assert (
        write(
            feature_client,
            "POST",
            f"/api/v1/companies/{company_id}/cashflow",
            json={
                "type_code": "salg_hoy_sats",
                "occurred_on": "2026-04-01",
                "gross_amount": "25000.00",
                "description": "MCP testinntekt",
            },
        ).status_code
        == 201
    )

    # RFC 8414 + RFC 9207 metadata
    meta = feature_client.get("/api/v1/oauth/metadata")
    assert meta.status_code == 200
    assert meta.json()["code_challenge_methods_supported"] == ["S256"]
    assert meta.json()["mcp_endpoint"].endswith("/api/v1/mcp")
    assert meta.json()["authorization_response_iss_parameter_supported"] is True

    # Reject insecure non-loopback HTTP redirect URI
    bad_client = write(
        feature_client,
        "POST",
        "/api/v1/oauth/clients",
        json={"name": "Bad App", "redirect_uris": ["http://evil.example/cb"]},
    )
    assert bad_client.status_code == 400

    # Register valid OAuth client
    reg_client = write(
        feature_client,
        "POST",
        "/api/v1/oauth/clients",
        json={
            "name": "Claude Desktop MCP",
            "redirect_uris": ["http://localhost:8765/callback"],
        },
    )
    assert reg_client.status_code == 201, reg_client.text
    client_id = reg_client.json()["client_id"]
    assert client_id.startswith("myntos_oc_")

    # Generate PKCE S256 verifier + challenge
    verifier = "a" * 64
    challenge = compute_pkce_s256_challenge(verifier)

    # Unregistered redirect_uri refused
    bad_auth = write(
        feature_client,
        "POST",
        "/api/v1/oauth/authorize",
        json={
            "client_id": client_id,
            "company_id": company_id,
            "redirect_uri": "http://localhost:9999/other",
            "scopes": ["read", "write"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
    )
    assert bad_auth.status_code == 400

    # Valid authorize issues code
    auth_res = write(
        feature_client,
        "POST",
        "/api/v1/oauth/authorize",
        json={
            "client_id": client_id,
            "company_id": company_id,
            "redirect_uri": "http://localhost:8765/callback",
            "scopes": ["read", "write"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "xyz123",
        },
    )
    assert auth_res.status_code == 200, auth_res.text
    code = auth_res.json()["code"]
    assert auth_res.json()["state"] == "xyz123"

    # Wrong PKCE verifier rejected AND atomically consumes the code (SEC-17)
    bad_ver = feature_client.post(
        "/api/v1/oauth/token",
        json={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": "http://localhost:8765/callback",
            "code_verifier": "b" * 64,
        },
    )
    assert bad_ver.status_code == 400
    assert bad_ver.json()["code"] == "invalid_pkce_verifier"

    # Re-trying the same code even with the right verifier fails (consumed on PKCE mismatch)
    spent_after_bad_pkce = feature_client.post(
        "/api/v1/oauth/token",
        json={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": "http://localhost:8765/callback",
            "code_verifier": verifier,
        },
    )
    assert spent_after_bad_pkce.status_code == 400

    # Mint a fresh authorization code and exchange with the matching PKCE verifier
    auth_res2 = write(
        feature_client,
        "POST",
        "/api/v1/oauth/authorize",
        json={
            "client_id": client_id,
            "company_id": company_id,
            "redirect_uri": "http://localhost:8765/callback",
            "scopes": ["read", "write"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "xyz456",
        },
    )
    assert auth_res2.status_code == 200, auth_res2.text
    code = auth_res2.json()["code"]

    # Correct PKCE verifier exchanges for real myntos_at_ + myntos_rt_ pair!
    tok = feature_client.post(
        "/api/v1/oauth/token",
        json={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": "http://localhost:8765/callback",
            "code_verifier": verifier,
        },
    )
    assert tok.status_code == 200, tok.text
    tokens = tok.json()
    access_token = tokens["access_token"]
    refresh_token = tokens["refresh_token"]
    assert access_token.startswith("myntos_at_")
    assert refresh_token.startswith("myntos_rt_")
    assert tokens["company_id"] == company_id

    # Replaying code fails
    replay_tok = feature_client.post(
        "/api/v1/oauth/token",
        json={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": "http://localhost:8765/callback",
            "code_verifier": verifier,
        },
    )
    assert replay_tok.status_code == 400

    # Refresh token rotation on /oauth/token works
    refreshed = feature_client.post(
        "/api/v1/oauth/token",
        json={"grant_type": "refresh_token", "refresh_token": refresh_token},
    )
    assert refreshed.status_code == 200, refreshed.text
    access_token = refreshed.json()["access_token"]
    mcp_headers = {"Authorization": f"Bearer {access_token}"}

    # --- Remote MCP JSON-RPC 2.0 tests ---
    # Missing bearer -> 401
    assert (
        feature_client.post(
            "/api/v1/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        ).status_code
        == 401
    )

    # initialize + ping + notifications/initialized + tools/list
    init_r = feature_client.post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        headers=mcp_headers,
    )
    assert init_r.status_code == 200
    assert init_r.json()["result"]["serverInfo"]["name"] == "myntos-mcp"

    notif = feature_client.post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers=mcp_headers,
    )
    assert notif.status_code == 202

    ping_r = feature_client.post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
        headers=mcp_headers,
    )
    assert ping_r.json()["result"] == {}

    tools_r = feature_client.post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        headers=mcp_headers,
    )
    tool_names = {t["name"] for t in tools_r.json()["result"]["tools"]}
    from myntos.auth.oauth_mcp import ACCOUNTING_MCP_TOOLS, EMPLOYEE_MCP_TOOLS

    assert tool_names == {t["name"] for t in (*ACCOUNTING_MCP_TOOLS, *EMPLOYEE_MCP_TOOLS)}

    # Call each tool!
    ov = feature_client.post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "get_company_overview", "arguments": {"year": 2026}},
        },
        headers=mcp_headers,
    ).json()["result"]
    assert ov["isError"] is False
    assert ov["structuredContent"]["company_id"] == company_id
    assert ov["structuredContent"]["total_in"] == "25000.00"

    # Cross-company override attempt via tool argument is blocked!
    cross = feature_client.post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "list_vouchers",
                "arguments": {"company_id": company_id + 999},
            },
        },
        headers=mcp_headers,
    ).json()["result"]
    assert cross["isError"] is True
    assert cross["structuredContent"]["error"] == "company_scope_violation"

    # list_vouchers, get_resultat_balanse, list_deadlines, search_kontohjelp
    for req_id, name, args in [
        (6, "list_vouchers", {"year": 2026}),
        (7, "get_resultat_balanse", {"year": 2026}),
        (8, "list_deadlines", {}),
        (9, "search_kontohjelp", {"query": "kontorrekvisita"}),
    ]:
        res = feature_client.post(
            "/api/v1/mcp",
            json={
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": args},
            },
            headers=mcp_headers,
        ).json()["result"]
        assert res["isError"] is False, (name, res)
        assert res["structuredContent"]["company_id"] == company_id

    # create_invoice_draft (direct write scope)
    draft_r = feature_client.post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "create_invoice_draft",
                "arguments": {
                    "buyer_name": "Kunde Via MCP AS",
                    "lines": [
                        {
                            "description": "Utvikling",
                            "quantity": "4",
                            "unit_price": "1500.00",
                            "tax_code": "3",
                        }
                    ],
                },
            },
        },
        headers=mcp_headers,
    ).json()["result"]
    assert draft_r["isError"] is False, draft_r
    assert draft_r["structuredContent"]["status"] == "utkast"
    assert draft_r["structuredContent"]["payable"] == "7500.00"

    # list_invoices sees the new draft
    inv_r = feature_client.post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "list_invoices", "arguments": {"status": "utkast"}},
        },
        headers=mcp_headers,
    ).json()["result"]
    assert inv_r["structuredContent"]["count"] == 1

    # Approval-gated key CANNOT bypass approval gate via MCP create_invoice_draft!
    approval_headers = agent_header(
        feature_client, company_id, scopes=("read",), approval_scopes=("write",)
    )
    gated = feature_client.post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {
                "name": "create_invoice_draft",
                "arguments": {
                    "buyer_name": "Blocked AS",
                    "lines": [{"description": "Test", "quantity": "1", "unit_price": "100.00"}],
                },
            },
        },
        headers=approval_headers,
    ).json()["result"]
    assert gated["isError"] is True
    assert gated["structuredContent"]["error"] == "approval_required"

    # Revoke OAuth client
    assert write(feature_client, "DELETE", f"/api/v1/oauth/clients/{client_id}").status_code == 204
    assert feature_client.get("/api/v1/oauth/clients").json() == []


# --- 3. Developer Sandbox Companies -------------------------------------------


def test_developer_sandbox_create_reset_delete_and_protection(
    feature_client: TestClient,
) -> None:
    register(feature_client, email="sandbox@example.no", full_name="Sandkasse Utvikler")
    real_company_id = setup_company(feature_client)

    # Real company CANNOT be reset or deleted via /sandbox!
    assert (
        write(feature_client, "POST", f"/api/v1/sandbox/{real_company_id}/nullstill").status_code
        == 404
    )
    assert write(feature_client, "DELETE", f"/api/v1/sandbox/{real_company_id}").status_code == 404

    # Create sandbox company
    created = write(
        feature_client,
        "POST",
        "/api/v1/sandbox",
        json={"name": "Min API-sandkasse AS", "template": "as_demo"},
    )
    assert created.status_code == 201, created.text
    sb = created.json()
    sb_id = sb["company_id"]
    assert sb["orgnr"].startswith("999")
    assert sb["agent_access_enabled"] is True

    # Verify deterministic demo data: 3 parties, 2 products, 5 cashflow vouchers, 2 invoice drafts
    parties = feature_client.get(f"/api/v1/companies/{sb_id}/parties").json()
    products = feature_client.get(f"/api/v1/companies/{sb_id}/produkter").json()
    vouchers = feature_client.get(f"/api/v1/companies/{sb_id}/cashflow").json()
    invoices = feature_client.get(f"/api/v1/companies/{sb_id}/faktura").json()
    assert len(parties) == 3
    assert len(products) == 2
    assert len(vouchers) == 5
    assert len(invoices) == 2

    # Add an extra voucher, then reset sandbox -> returns to exact 5 clean demo vouchers!
    assert (
        write(
            feature_client,
            "POST",
            f"/api/v1/companies/{sb_id}/cashflow",
            json={
                "type_code": "kontorrekvisita",
                "occurred_on": date.today().isoformat(),
                "gross_amount": "999.00",
                "description": "Midlertidig testbilag",
            },
        ).status_code
        == 201
    )
    assert len(feature_client.get(f"/api/v1/companies/{sb_id}/cashflow").json()) == 6

    reset_r = write(feature_client, "POST", f"/api/v1/sandbox/{sb_id}/nullstill")
    assert reset_r.status_code == 200, reset_r.text
    assert reset_r.json()["last_reset_at"] is not None
    assert len(feature_client.get(f"/api/v1/companies/{sb_id}/cashflow").json()) == 5
    assert len(feature_client.get(f"/api/v1/companies/{sb_id}/faktura").json()) == 2

    # Another user cannot see, reset, or delete this sandbox (404)
    other = TestClient(feature_client.app, base_url=TEST_ORIGIN)
    register(other, email="otherdev@example.no", full_name="Annen Utvikler")
    assert other.get("/api/v1/sandbox").json() == []
    assert write(other, "POST", f"/api/v1/sandbox/{sb_id}/nullstill").status_code == 404
    assert write(other, "DELETE", f"/api/v1/sandbox/{sb_id}").status_code == 404

    # Delete sandbox cleanly
    del_r = write(feature_client, "DELETE", f"/api/v1/sandbox/{sb_id}")
    assert del_r.status_code == 204, del_r.text
    assert feature_client.get("/api/v1/sandbox").json() == []


# --- 4. Claude / Remote MCP RFC 9728, RFC 8414, RFC 7591 & Form Token Flow ----


def test_claude_remote_mcp_oauth_discovery_dcr_form_token_and_protocol_negotiation(
    feature_client: TestClient,
) -> None:
    """End-to-end simulation of Claude connecting to /api/v1/mcp without manual setup."""
    import base64
    from urllib.parse import urlparse

    register(feature_client, email="claude-mcp@example.no", full_name="Claude Bruker")
    company_id = setup_company(feature_client, orgnr="999000010", name="Claude Regnskap AS")
    assert (
        write(
            feature_client,
            "PUT",
            f"/api/v1/companies/{company_id}/agent-access",
            json={"enabled": True},
        ).status_code
        == 200
    )

    # 1. Unauthenticated POST & GET /api/v1/mcp both advertise RFC 9728 resource_metadata
    anon = TestClient(feature_client.app, base_url=TEST_ORIGIN)
    probe_post = anon.post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
    )
    assert probe_post.status_code == 401
    assert (
        probe_post.headers["www-authenticate"]
        == f'Bearer resource_metadata="{TEST_ORIGIN}/.well-known/oauth-protected-resource"'
    )

    probe_get = anon.get("/api/v1/mcp")
    assert probe_get.status_code == 401
    assert (
        probe_get.headers["www-authenticate"]
        == f'Bearer resource_metadata="{TEST_ORIGIN}/.well-known/oauth-protected-resource"'
    )

    # 2. RFC 9728 Protected Resource Metadata (root and subpath variants)
    for prm_path in (
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/api/v1/mcp",
    ):
        prm = anon.get(prm_path)
        assert prm.status_code == 200, (prm_path, prm.text)
        body = prm.json()
        assert body["resource"] == f"{TEST_ORIGIN}/api/v1/mcp"
        assert body["authorization_servers"] == [TEST_ORIGIN]
        assert body["bearer_methods_supported"] == ["header"]
        assert body["scopes_supported"] == ["read", "write", "post"]

    # 3. RFC 8414 + RFC 9207 Authorization Server Metadata (root, subpath, OIDC, /oauth/metadata)
    as_meta_root = anon.get("/.well-known/oauth-authorization-server")
    as_meta_sub = anon.get("/.well-known/oauth-authorization-server/api/v1/mcp")
    as_meta_oidc = anon.get("/.well-known/openid-configuration")
    as_meta_v1 = anon.get("/api/v1/oauth/metadata")
    assert as_meta_root.status_code == 200
    assert as_meta_root.json() == as_meta_sub.json() == as_meta_oidc.json() == as_meta_v1.json()
    meta = as_meta_root.json()
    assert meta["issuer"] == TEST_ORIGIN
    assert meta["authorization_endpoint"].endswith("/oauth-godkjenn/")
    assert meta["token_endpoint"] == f"{TEST_ORIGIN}/api/v1/oauth/token"
    assert meta["registration_endpoint"] == f"{TEST_ORIGIN}/api/v1/oauth/register"
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["token_endpoint_auth_methods_supported"] == ["none"]
    assert meta["authorization_response_iss_parameter_supported"] is True

    # 4. Legacy MCP 2025-03-26 fallback GET /authorize redirects to /oauth-godkjenn/ (never 404)
    fallback_qs = (
        "response_type=code&client_id=myntos_oc_test"
        "&redirect_uri=https%3A%2F%2Fclaude.ai%2Fapi%2Fmcp%2Fauth_callback"
        "&code_challenge=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        "&code_challenge_method=S256&state=st1"
    )
    auth_redirect = anon.get(f"/authorize?{fallback_qs}", follow_redirects=False)
    assert auth_redirect.status_code == 302
    assert auth_redirect.headers["location"].endswith(f"/oauth-godkjenn/?{fallback_qs}")
    assert auth_redirect.headers["cross-origin-opener-policy"] == "same-origin-allow-popups"

    # 5. RFC 7591 Dynamic Client Registration (Claude's exact registration payload + extra fields)
    claude_cb = "https://claude.ai/api/mcp/auth_callback"
    dcr = anon.post(
        urlparse(meta["registration_endpoint"]).path,
        json={
            "client_name": "claudeai",
            "redirect_uris": [claude_cb],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "client_uri": "https://claude.ai",
        },
    )
    assert dcr.status_code == 201, dcr.text
    dcr_body = dcr.json()
    dcr_client_id = dcr_body["client_id"]
    assert dcr_client_id.startswith("myntos_oc_")
    assert dcr_body["client_name"] == "claudeai"
    assert dcr_body["redirect_uris"] == [claude_cb]
    assert dcr_body["token_endpoint_auth_method"] == "none"
    assert isinstance(dcr_body["client_id_issued_at"], int)

    # Unowned DCR client must not clutter a user's manual /oauth/clients list or be revocable there
    assert feature_client.get("/api/v1/oauth/clients").json() == []
    del_dcr = write(feature_client, "DELETE", f"/api/v1/oauth/clients/{dcr_client_id}")
    assert del_dcr.status_code == 404

    # 6. Human consent page verifies DCR client and issues PKCE S256 auth code
    info = feature_client.get(
        "/api/v1/oauth/authorize/info",
        params={"client_id": dcr_client_id, "redirect_uri": claude_cb},
    )
    assert info.status_code == 200, info.text
    assert info.json()["client_name"] == "claudeai"
    assert info.json()["redirect_uri"] == claude_cb
    assert info.json()["issuer"] == meta["issuer"]

    verifier = "c" * 64
    challenge = compute_pkce_s256_challenge(verifier)
    consent = write(
        feature_client,
        "POST",
        "/api/v1/oauth/authorize",
        json={
            "client_id": dcr_client_id,
            "company_id": company_id,
            "redirect_uri": claude_cb,
            "scopes": ["read"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "claude-state-1",
        },
    )
    assert consent.status_code == 200, consent.text
    assert consent.json()["issuer"] == meta["issuer"]
    auth_code = consent.json()["code"]

    # 7. Claude exchanges auth code via application/x-www-form-urlencoded + RFC 8707 resource
    tok_resp = anon.post(
        "/api/v1/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": dcr_client_id,
            "code": auth_code,
            "redirect_uri": claude_cb,
            "code_verifier": verifier,
            "resource": f"{TEST_ORIGIN}/api/v1/mcp",
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert tok_resp.status_code == 200, tok_resp.text
    assert tok_resp.headers["cache-control"] == "no-store"
    assert tok_resp.headers["pragma"] == "no-cache"
    tok_body = tok_resp.json()
    access_token = tok_body["access_token"]
    refresh_token = tok_body["refresh_token"]
    assert access_token.startswith("myntos_at_")
    assert refresh_token.startswith("myntos_rt_")
    assert tok_body["company_id"] == company_id

    # 8. MCP initialize negotiates newer protocol versions (2025-11-25, 2025-06-18)
    mcp_headers = {"Authorization": f"Bearer {access_token}"}
    for proto in ("2025-11-25", "2025-06-18", "2025-03-26"):
        init_res = anon.post(
            "/api/v1/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": proto},
            },
            headers=mcp_headers,
        )
        assert init_res.status_code == 200, init_res.text
        assert init_res.json()["result"]["protocolVersion"] == proto

    # 9. Generic JSON-RPC notifications return 202 Accepted
    notif = anon.post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}},
        headers=mcp_headers,
    )
    assert notif.status_code == 202

    # 10. Authenticated GET /api/v1/mcp returns 405 with Allow: POST (stateless Streamable HTTP)
    authed_get = anon.get("/api/v1/mcp", headers=mcp_headers)
    assert authed_get.status_code == 405
    assert authed_get.headers["allow"] == "POST"

    # 11. Invalid/expired Bearer token gets 401 with RFC 9728 resource_metadata + invalid_token
    bad_bearer = {"Authorization": "Bearer myntos_at_invalid_token_value"}
    for method in ("GET", "POST"):
        bad_mcp = anon.request(
            method,
            "/api/v1/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"} if method == "POST" else None,
            headers=bad_bearer,
        )
        assert bad_mcp.status_code == 401
        assert 'error="invalid_token"' in bad_mcp.headers["www-authenticate"]
        assert (
            f'resource_metadata="{TEST_ORIGIN}/.well-known/oauth-protected-resource"'
            in bad_mcp.headers["www-authenticate"]
        )

    # 12. Form-urlencoded refresh token rotation with HTTP Basic Auth client_id fallback
    basic = base64.b64encode(f"{dcr_client_id}:".encode()).decode("ascii")
    ref_resp = anon.post(
        "/api/v1/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "resource": f"{TEST_ORIGIN}/api/v1/mcp",
        },
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": f"Basic {basic}",
        },
    )
    assert ref_resp.status_code == 200, ref_resp.text
    assert ref_resp.json()["access_token"].startswith("myntos_at_")


def test_oauth_dcr_token_hardening_https_upgrade_and_pruning(
    feature_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify DCR validation, rate limits, RFC 6749/8707 errors, HTTPS upgrade, and pruning."""
    from datetime import timedelta

    from sqlalchemy import select, update

    from myntos.api.v1.saft_innlesing import get_import_sessions
    from myntos.auth import oauth_mcp, rate_limit
    from myntos.auth.oauth_models import OAuthClient
    from myntos.core.clock import utc_now
    from myntos.core.config import get_settings
    from myntos.main import create_app

    anon = TestClient(feature_client.app, base_url=TEST_ORIGIN)

    # DCR rejects non-loopback HTTP redirect URI with RFC 7591 invalid_redirect_uri
    bad_uri = anon.post(
        "/api/v1/oauth/register",
        json={"client_name": "Evil", "redirect_uris": ["http://evil.example/cb"]},
    )
    assert bad_uri.status_code == 400
    assert bad_uri.json()["error"] == "invalid_redirect_uri"

    # DCR rejects confidential auth methods since Myntos only issues public PKCE clients
    bad_auth = anon.post(
        "/api/v1/oauth/register",
        json={
            "client_name": "Secret Client",
            "redirect_uris": ["https://app.example/cb"],
            "token_endpoint_auth_method": "client_secret_post",
        },
    )
    assert bad_auth.status_code == 400
    assert bad_auth.json()["error"] == "invalid_client_metadata"

    # Token endpoint returns RFC 6749 error codes for unsupported grant_type and bad resource
    bad_grant = anon.post(
        "/api/v1/oauth/token",
        data={"grant_type": "client_credentials"},
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert bad_grant.status_code == 400
    assert bad_grant.json()["error"] == "unsupported_grant_type"

    bad_resource = anon.post(
        "/api/v1/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": "myntos_rt_dummy",
            "resource": "https://evil.example/api/v1/mcp",
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert bad_resource.status_code == 400
    assert bad_resource.json()["error"] == "invalid_target"

    # Per-IP DCR rate limit
    rate_limit.reset_auth_rate_limits()
    monkeypatch.setenv("OAUTH_DCR_MAX_PER_IP_PER_HOUR", "2")
    get_settings.cache_clear()
    try:
        r1 = anon.post(
            "/api/v1/oauth/register",
            json={"client_name": "Client 1", "redirect_uris": ["https://a.example/cb"]},
        )
        r2 = anon.post(
            "/api/v1/oauth/register",
            json={"client_name": "Client 2", "redirect_uris": ["https://b.example/cb"]},
        )
        r3 = anon.post(
            "/api/v1/oauth/register",
            json={"client_name": "Client 3", "redirect_uris": ["https://c.example/cb"]},
        )
        assert r1.status_code == 201
        assert r2.status_code == 201
        assert r3.status_code == 429
        stale_client_id = r1.json()["client_id"]
        fresh_client_id = r2.json()["client_id"]
    finally:
        monkeypatch.delenv("OAUTH_DCR_MAX_PER_IP_PER_HOUR", raising=False)
        get_settings.cache_clear()
        rate_limit.reset_auth_rate_limits()

    # Pruning deletes stale (>30d) unused DCR clients while keeping recent ones
    sessions = feature_client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert feature_client.portal is not None

    async def age_and_prune() -> tuple[int, bool, bool]:
        async with sessions() as db:
            await db.execute(
                update(OAuthClient)
                .where(OAuthClient.client_id == stale_client_id)
                .values(created_at=utc_now() - timedelta(days=31))
            )
            await db.commit()
        async with sessions() as db:
            pruned = await oauth_mcp.prune_unused_dynamic_oauth_clients(db)
            await db.commit()
            stale_left = (
                await db.scalar(select(OAuthClient).where(OAuthClient.client_id == stale_client_id))
                is not None
            )
            fresh_left = (
                await db.scalar(select(OAuthClient).where(OAuthClient.client_id == fresh_client_id))
                is not None
            )
            return pruned, stale_left, fresh_left

    pruned_count, stale_exists, fresh_exists = feature_client.portal.call(age_and_prune)
    assert pruned_count >= 1
    assert stale_exists is False
    assert fresh_exists is True

    # Behind Caddy in production without --proxy-headers (base_url=http://api.myntos.no),
    # metadata and WWW-Authenticate still advertise https://api.myntos.no.
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://prod:secret@db.internal/myntos")
    monkeypatch.setenv("FRONTEND_BASE_URL", "https://myntos.no")
    monkeypatch.setenv("CORS_ORIGINS", '["https://myntos.no"]')
    get_settings.cache_clear()
    try:
        prod_client = TestClient(create_app(), base_url="http://api.myntos.no")
        prod_as = prod_client.get("/.well-known/oauth-authorization-server")
        assert prod_as.status_code == 200
        assert prod_as.json()["issuer"] == "https://api.myntos.no"
        assert prod_as.json()["token_endpoint"] == "https://api.myntos.no/api/v1/oauth/token"
        assert (
            prod_as.json()["registration_endpoint"] == "https://api.myntos.no/api/v1/oauth/register"
        )
        assert prod_as.json()["authorization_endpoint"] == "https://myntos.no/oauth-godkjenn/"
        assert prod_as.json()["authorization_response_iss_parameter_supported"] is True

        prod_prm = prod_client.get("/.well-known/oauth-protected-resource")
        assert prod_prm.status_code == 200
        assert prod_prm.json()["resource"] == "https://api.myntos.no/api/v1/mcp"
        assert prod_prm.json()["authorization_servers"] == ["https://api.myntos.no"]

        prod_401 = prod_client.post("/api/v1/mcp", json={})
        assert prod_401.status_code == 401
        assert (
            prod_401.headers["www-authenticate"]
            == 'Bearer resource_metadata="https://api.myntos.no/.well-known/oauth-protected-resource"'
        )
    finally:
        for var in ("ENVIRONMENT", "DATABASE_URL", "FRONTEND_BASE_URL", "CORS_ORIGINS"):
            monkeypatch.delenv(var, raising=False)
        get_settings.cache_clear()


def test_mcp_project_reports_permissions_and_gbp_draft(feature_client: TestClient) -> None:
    """MCP exposes agent permissions, project profitability, dimension P&L, and GBP drafts."""
    register(feature_client, email="mcp-proj@example.no", full_name="Prosjekt Leder")
    company_id = setup_company(feature_client, name="Rådgivning AS")

    # Create PROSJEKT dimension + value
    dim_r = write(
        feature_client,
        "POST",
        f"/api/v1/companies/{company_id}/dimensjoner",
        json={"code": "PROSJEKT", "description": "Prosjekt"},
    )
    assert dim_r.status_code == 201, dim_r.text
    dim_id = dim_r.json()[0]["id"]
    val_r = write(
        feature_client,
        "POST",
        f"/api/v1/companies/{company_id}/dimensjoner/{dim_id}/verdier",
        json={"value": "P-UK", "description": "UK Advisory"},
    )
    assert val_r.status_code == 201, val_r.text
    dim_value_id = val_r.json()[0]["values"][0]["id"]

    # Create UK customer and UK subcontractor
    cust = write(
        feature_client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": "kunde",
            "name": "London Defence Client Ltd",
            "address_line": "10 Whitehall",
            "postal_code": "SW1A 2DY",
            "city": "London",
            "country": "GB",
        },
    ).json()
    supplier = write(
        feature_client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": "UK Subcontractor Ltd", "country": "GB"},
    ).json()

    # Create consulting project linked to PROSJEKT dimension
    proj = write(
        feature_client,
        "POST",
        f"/api/v1/companies/{company_id}/timer/prosjekter",
        json={
            "code": "P-UK",
            "name": "UK Advisory",
            "party_id": cust["id"],
            "dimension_value_id": dim_value_id,
            "default_hourly_rate": "1800.00",
            "default_tax_code": "52",
            "budget_amount_nok": "100000.00",
        },
    ).json()
    project_id = proj["id"]

    # Log 10 billable hours + 2 500 NOK travel rebill outlay
    assert (
        write(
            feature_client,
            "POST",
            f"/api/v1/companies/{company_id}/timer/registreringer",
            json={
                "project_id": project_id,
                "worked_on": "2026-06-10",
                "hours": "10.00",
                "activity": "Rådgivning",
            },
        ).status_code
        == 201
    )
    assert (
        write(
            feature_client,
            "POST",
            f"/api/v1/companies/{company_id}/timer/viderefakturering",
            json={
                "project_id": project_id,
                "description": "Fly og hotell London",
                "cost_amount": "2500.00",
                "markup_percent": "0.00",
                "tax_code": "52",
            },
        ).status_code
        == 201
    )

    # Book a UK subcontractor invoice in GBP (1000 GBP * 13.50 = 13 500 NOK) tagged to project
    bill_r = write(
        feature_client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "UK-2026-01",
            "invoice_date": "2026-06-12",
            "due_date": "2026-06-26",
            "currency": "GBP",
            "exchange_rate": "13.5000",
            "lines": [
                {
                    "type_code": "datakostnad",
                    "gross_amount": "1000.00",
                    "tax_code": "0",
                    "dimension_value_ids": [dim_value_id],
                }
            ],
        },
    )
    assert bill_r.status_code == 201, bill_r.text

    # Issue a read+write agent key (NO post scope!)
    mcp_headers = agent_header(
        feature_client, company_id, scopes=("read", "write"), approval_scopes=()
    )

    def call_tool(req_id: int, name: str, args: dict[str, Any]) -> dict[str, Any]:
        r = feature_client.post(
            "/api/v1/mcp",
            json={
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": args},
            },
            headers=mcp_headers,
        )
        assert r.status_code == 200, r.text
        res_obj: dict[str, Any] = r.json()["result"]
        return res_obj

    # 1. Inspect permissions: can read & draft, cannot post or send
    perm = call_tool(1, "get_agent_permissions", {})
    assert perm["isError"] is False, perm
    p_data = perm["structuredContent"]
    assert p_data["scopes"] == ["read", "write"]
    assert p_data["capabilities"]["can_read_books"] is True
    assert p_data["capabilities"]["can_prepare_drafts_directly"] is True
    assert p_data["capabilities"]["can_post_directly"] is False
    assert p_data["capabilities"]["can_send_invoices_or_filings_directly"] is False
    assert p_data["mcp_tools"]["posting_tools"] == []
    assert p_data["mcp_tools"]["sending_tools"] == []

    # 2. list_projects
    listed = call_tool(2, "list_projects", {"active_only": True})
    assert listed["isError"] is False, listed
    assert listed["structuredContent"]["count"] == 1
    assert listed["structuredContent"]["projects"][0]["code"] == "P-UK"

    # 3. get_project_report (single project + all projects)
    rep = call_tool(3, "get_project_report", {"project_id": project_id})
    assert rep["isError"] is False, rep
    row = rep["structuredContent"]["projects"][0]
    assert row["project_code"] == "P-UK"
    assert row["unbilled_wip_nok"] == "20500.00"  # 10h*1800 + 2500 outlay
    assert row["rebill_expenses_cost_nok"] == "2500.00"
    assert row["gl_dimension_expenses_nok"] == "13500.00"  # 1000 GBP * 13.50
    assert row["total_cost_nok"] == "16000.00"
    assert row["gross_margin_nok"] == "4500.00"

    rep_all = call_tool(4, "get_project_report", {})
    assert rep_all["isError"] is False
    assert rep_all["structuredContent"]["summary"]["total_cost_nok"] == "16000.00"

    # 4. get_dimension_report (PROSJEKT)
    dim_rep = call_tool(5, "get_dimension_report", {"year": 2026, "dimension_code": "PROSJEKT"})
    assert dim_rep["isError"] is False, dim_rep
    assert dim_rep["structuredContent"]["count"] == 1
    assert dim_rep["structuredContent"]["dimensions"][0]["rows"][0]["costs"] == "13500.00"

    # 5. create_invoice_draft in GBP (editable draft only: never issued or sent)
    gbp_draft = call_tool(
        6,
        "create_invoice_draft",
        {
            "party_id": cust["id"],
            "currency_code": "GBP",
            "exchange_rate": "13.50",
            "language": "en",
            "project_reference": "P-UK",
            "lines": [
                {
                    "description": "Advisory services June 2026",
                    "quantity": "10",
                    "unit_price": "150.00",
                    "tax_code": "52",
                }
            ],
        },
    )
    assert gbp_draft["isError"] is False, gbp_draft
    gd = gbp_draft["structuredContent"]
    assert gd["status"] == "utkast"
    assert gd["currency_code"] == "GBP"
    assert gd["language"] == "en"
    assert gd["buyer_country"] == "GB"
    assert gd["project_reference"] == "P-UK"
    assert gd["payable"] == "1500.00"
