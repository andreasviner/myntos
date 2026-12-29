"""Pass 8 security & resilience regression tests for ``be-auth-sessions``.

Covers:
1. ``load_apple_private_key`` catching ``TypeError`` (encrypted PEM) and
   ``UnsupportedAlgorithm`` as ``ProviderMisconfiguredError`` so an encrypted or
   unsupported Apple ``.p8`` key never crashes ``GET /api/v1/auth/providers``
   (HTTP 500 for every user) or ``GET /api/v1/auth/apple/start``.
2. ``biometric.parse_p256_public_key``, ``biometric.verify_p256_signature``, and
   ``passkeys.verify_webauthn_signature`` catching ``UnsupportedAlgorithm`` on
   valid ASN.1 SPKI payloads carrying unsupported algorithm OIDs so
   ``POST /api/v1/account/devices`` answers 422 ``invalid_biometric_key``
   instead of unhandled HTTP 500.
3. ``OidcClient`` and ``AppleIdentityVerifier`` skipping non-RSA / non-RS256 /
   non-verify JWKS entries in ``_find_key`` and catching ``TypeError`` /
   ``ValueError`` around ``jwt.decode`` so an EC/``oct`` JWK matching an
   incoming ``kid`` never triggers an unhandled HTTP 500 on
   ``POST /api/v1/auth/apple/native`` or OIDC callbacks.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

import httpx
import jwt
import pytest
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient

from myntos.auth import biometric, passkeys
from myntos.auth.oidc import (
    AppleIdentityVerifier,
    OidcClient,
    OidcError,
    ProviderConfig,
    ProviderMisconfiguredError,
    reset_clients,
)
from myntos.auth.oidc import apple as apple_mod
from myntos.auth.oidc import client as oidc_client_mod
from myntos.auth.oidc.apple import load_apple_private_key
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from tests.conftest import PASSWORD, register, write

# Valid ASN.1 SubjectPublicKeyInfo (45 bytes -> 60 base64 chars, passing schema
# min_length) carrying an unrecognized algorithm OID (1.2.3.4.5), causing
# cryptography's load_der_public_key / load_pem_public_key to raise
# UnsupportedAlgorithm rather than ValueError or TypeError.
_UNKNOWN_OID_SPKI_DER = bytes.fromhex("302b300606042a030405032100") + (b"\x01" * 32)
_UNKNOWN_OID_SPKI_B64 = base64.b64encode(_UNKNOWN_OID_SPKI_DER).decode("ascii")
_UNKNOWN_OID_SPKI_PEM = (
    "-----BEGIN PUBLIC KEY-----\n" + _UNKNOWN_OID_SPKI_B64 + "\n-----END PUBLIC KEY-----\n"
)


@pytest.fixture(scope="module")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def ec_key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def _oidc_config() -> ProviderConfig:
    return ProviderConfig(
        code="google",
        label="Google",
        scope="openid email",
        client_id="cid-pass8",
        client_secret="csec-pass8",
        redirect_uri="https://api.myntos.no/api/v1/auth/google/callback",
        well_known_url="https://idp.example.no/.well-known/openid-configuration",
    )


def _discovery() -> dict[str, Any]:
    return {
        "issuer": "https://idp.example.no",
        "authorization_endpoint": "https://idp.example.no/authorize",
        "token_endpoint": "https://idp.example.no/token",
        "jwks_uri": "https://idp.example.no/jwks",
    }


# --- 1. Encrypted / unsupported Apple PEM key handling ------------------------


def test_load_apple_private_key_converts_encrypted_pem_and_unsupported_algorithm(
    ec_key: ec.EllipticCurvePrivateKey,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    encrypted_pem = ec_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.BestAvailableEncryption(b"top-secret"),
    ).decode("ascii")

    with pytest.raises(ProviderMisconfiguredError, match="unencrypted PEM"):
        load_apple_private_key(key_material=encrypted_pem)

    def _raise_unsupported(*_args: object, **_kwargs: object) -> object:
        raise UnsupportedAlgorithm("test-unsupported")

    monkeypatch.setattr(serialization, "load_pem_private_key", _raise_unsupported)
    with pytest.raises(ProviderMisconfiguredError, match="unencrypted PEM"):
        load_apple_private_key(
            key_material="-----BEGIN PRIVATE KEY-----\nZm9v\n-----END PRIVATE KEY-----"
        )


def test_encrypted_apple_key_does_not_break_auth_providers_or_leak_on_start(
    client: TestClient,
    ec_key: ec.EllipticCurvePrivateKey,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Encrypted APPLE_PRIVATE_KEY omits Apple from /auth/providers and answers 503 on /start."""
    encrypted_pem = ec_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.BestAvailableEncryption(b"top-secret"),
    ).decode("ascii")
    monkeypatch.setenv("APPLE_CLIENT_ID", "no.myntos.web")
    monkeypatch.setenv("APPLE_TEAM_ID", "TEAM123456")
    monkeypatch.setenv("APPLE_KEY_ID", "KEY1234567")
    monkeypatch.setenv("APPLE_REDIRECT_URI", "https://api.myntos.no/api/v1/auth/apple/callback")
    monkeypatch.setenv("APPLE_PRIVATE_KEY", encrypted_pem)
    get_settings.cache_clear()
    reset_clients()
    try:
        providers_resp = client.get("/api/v1/auth/providers")
        assert providers_resp.status_code == 200, providers_resp.text
        codes = [p["code"] for p in providers_resp.json()["providers"]]
        assert "apple" not in codes

        start_resp = client.get("/api/v1/auth/apple/start", follow_redirects=False)
        assert start_resp.status_code == 503
        detail = start_resp.json()["detail"]
        assert "Apple" in detail
        assert "encrypted" not in detail.lower()
        assert "password" not in detail.lower()
    finally:
        get_settings.cache_clear()
        reset_clients()


# --- 2. UnsupportedAlgorithm SPKI handling in biometric & passkeys ------------


def test_biometric_and_passkeys_handle_unsupported_algorithm_spki_without_raising() -> None:
    assert biometric.parse_p256_public_key(_UNKNOWN_OID_SPKI_B64) is None
    assert biometric.parse_p256_public_key(_UNKNOWN_OID_SPKI_PEM) is None
    assert (
        biometric.verify_p256_signature(
            _UNKNOWN_OID_SPKI_B64,
            device_key_id="dev-1234567890123456",
            nonce="nonce-value",
            signature_b64=base64.b64encode(b"\x01" * 64).decode("ascii"),
        )
        is False
    )
    assert (
        passkeys.verify_webauthn_signature(
            public_key_pem=_UNKNOWN_OID_SPKI_PEM,
            algorithm=passkeys.COSE_ALG_ES256,
            authenticator_data=b"\x00" * 37,
            client_data_json=b"{}",
            signature=b"\x01" * 64,
        )
        is False
    )


def test_biometric_device_enroll_rejects_unsupported_oid_spki_with_422(
    client: TestClient,
) -> None:
    register(client, email="bio-oid@example.no", full_name="Bio User")
    resp = write(
        client,
        "post",
        "/api/v1/account/devices",
        json={
            "device_name": "iPhone 16",
            "platform": "ios",
            "public_key_spki": _UNKNOWN_OID_SPKI_B64,
            "password": PASSWORD,
        },
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "invalid_biometric_key"


# --- 3. Non-RSA / non-RS256 JWKS filtering & jwt.decode TypeError defence -----


def test_oidc_and_apple_find_key_skip_non_rsa_non_rs256_and_non_verify_entries(
    rsa_key: rsa.RSAPrivateKey,
    ec_key: ec.EllipticCurvePrivateKey,
) -> None:
    rsa_sig = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_key.public_key()))
    rsa_sig["kid"] = "k-shared"
    rsa_sig["use"] = "sig"
    rsa_sig["alg"] = "RS256"

    ec_same_kid = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(ec_key.public_key()))
    ec_same_kid["kid"] = "k-shared"
    ec_same_kid["use"] = "sig"
    ec_same_kid["alg"] = "ES256"

    ec_only = dict(ec_same_kid, kid="k-ec-only")
    oct_only = {"kty": "oct", "kid": "k-oct-only", "use": "sig", "k": "c2VjcmV0"}
    rsa_wrong_alg = dict(rsa_sig, kid="k-rs512", alg="RS512")
    rsa_encrypt_ops = dict(rsa_sig, kid="k-enc-ops", key_ops=["encrypt"])
    rsa_bad_ops = dict(rsa_sig, kid="k-bad-ops", key_ops="verify")
    rsa_verify_ops = dict(rsa_sig, kid="k-verify-ops", key_ops=["verify"])

    jwks = {
        "keys": [
            ec_same_kid,
            rsa_sig,
            ec_only,
            oct_only,
            rsa_wrong_alg,
            rsa_encrypt_ops,
            rsa_bad_ops,
            rsa_verify_ops,
        ]
    }

    for finder in (OidcClient._find_key, AppleIdentityVerifier._find_key):
        matched = finder(jwks, "k-shared")
        assert matched is not None
        assert isinstance(matched.key, rsa.RSAPublicKey)

        assert finder(jwks, "k-ec-only") is None
        assert finder(jwks, "k-oct-only") is None
        assert finder(jwks, "k-rs512") is None
        assert finder(jwks, "k-enc-ops") is None
        assert finder(jwks, "k-bad-ops") is None
        assert finder(jwks, "k-verify-ops") is not None


@pytest.mark.asyncio
async def test_oidc_and_apple_verify_never_leak_type_error_on_ec_jwk(
    rsa_key: rsa.RSAPrivateKey,
    ec_key: ec.EllipticCurvePrivateKey,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ec_jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(ec_key.public_key()))
    ec_jwk["kid"] = "k-ec"
    ec_jwk["use"] = "sig"
    jwks = {"keys": [ec_jwk]}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/jwks") or req.url.path.endswith("/keys"):
            return httpx.Response(200, json=jwks)
        return httpx.Response(200, json=_discovery())

    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    now = int(utc_now().timestamp())
    raw_nonce = "raw-nonce-1234567890"
    hashed_nonce = hashlib.sha256(raw_nonce.encode("utf-8")).hexdigest()
    token = jwt.encode(
        {
            "iss": "https://appleid.apple.com",
            "aud": "no.myntos.app",
            "sub": "apple-sub-1",
            "nonce": hashed_nonce,
            "iat": now,
            "exp": now + 300,
        },
        rsa_key,
        algorithm="RS256",
        headers={"kid": "k-ec"},
    )

    # 1. Rejected cleanly via _find_key skipping non-RSA entries.
    verifier = AppleIdentityVerifier(audience="no.myntos.app")
    with pytest.raises(OidcError, match="unknown key"):
        await verifier.verify(identity_token=token, raw_nonce=raw_nonce)

    oidc = OidcClient(_oidc_config())
    with pytest.raises(OidcError, match="unknown key"):
        await oidc._verify_id_token(token, nonce=hashed_nonce)

    # 2. Defense-in-depth: even if _find_key returns an EC PyJWK directly,
    # jwt.decode TypeError is translated to OidcError rather than escaping.
    ec_pyjwk = jwt.PyJWK.from_dict(ec_jwk)
    monkeypatch.setattr(verifier, "_find_key", staticmethod(lambda _j, _k: ec_pyjwk))
    with pytest.raises(OidcError, match="failed verification"):
        await verifier.verify(identity_token=token, raw_nonce=raw_nonce)

    monkeypatch.setattr(oidc, "_find_key", staticmethod(lambda _j, _k: ec_pyjwk))
    with pytest.raises(OidcError, match="failed verification"):
        await oidc._verify_id_token(token, nonce=hashed_nonce)


def test_apple_native_endpoint_returns_401_not_500_when_kid_targets_ec_jwk(
    client: TestClient,
    rsa_key: rsa.RSAPrivateKey,
    ec_key: ec.EllipticCurvePrivateKey,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ec_jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(ec_key.public_key()))
    ec_jwk["kid"] = "k-ec-apple"
    ec_jwk["use"] = "sig"

    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"keys": [ec_jwk]}))
        ),
    )
    apple_mod.reset_apple_verifier()
    try:
        now = int(utc_now().timestamp())
        raw_nonce = "mobile-raw-nonce-123456"
        forged_token = jwt.encode(
            {
                "iss": "https://appleid.apple.com",
                "aud": "no.myntos.app",
                "sub": "apple-sub-forged",
                "nonce": hashlib.sha256(raw_nonce.encode("utf-8")).hexdigest(),
                "iat": now,
                "exp": now + 300,
            },
            rsa_key,
            algorithm="RS256",
            headers={"kid": "k-ec-apple"},
        )
        resp = client.post(
            "/api/v1/auth/apple/native",
            json={"identity_token": forged_token, "raw_nonce": raw_nonce},
        )
        assert resp.status_code == 401, resp.text
        assert resp.json()["code"] == "invalid_credentials"
    finally:
        apple_mod.reset_apple_verifier()
