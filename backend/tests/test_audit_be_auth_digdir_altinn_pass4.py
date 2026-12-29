"""Pass 4 security & reliability regression tests for ``be-auth-digdir-altinn``."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from myntos.auth import digdir_key, signing_keys
from myntos.auth.idporten.client import IdPortenClient, IdPortenError
from myntos.auth.signing_keys import SigningKeyError, load_signing_key_material
from myntos.core.clock import utc_now


@pytest.fixture(scope="module")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def ec_key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def _rsa_pub_jwk(key: rsa.RSAPrivateKey, **extra: Any) -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    doc.update(extra)
    return doc


def _ec_pub_jwk(key: ec.EllipticCurvePrivateKey, **extra: Any) -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key()))
    doc.update(extra)
    return doc


# --- 1. IdPortenClient._find_key: strict RSA / RS256 / key_ops filtering ---------


def test_idporten_find_key_filters_kty_alg_and_key_ops(
    rsa_key: rsa.RSAPrivateKey,
    ec_key: ec.EllipticCurvePrivateKey,
) -> None:
    ec_same_kid = _ec_pub_jwk(ec_key, kid="k1", use="sig")
    oct_same_kid = {"kty": "oct", "k": "c2VjcmV0", "kid": "k1", "use": "sig"}
    wrong_alg = _rsa_pub_jwk(rsa_key, kid="k1", use="sig", alg="RS384")
    wrong_ops_sign = _rsa_pub_jwk(rsa_key, kid="k1", use="sig", alg="RS256", key_ops=["sign"])
    malformed_ops = _rsa_pub_jwk(rsa_key, kid="k1", use="sig", alg="RS256", key_ops="verify")
    valid_rsa = _rsa_pub_jwk(rsa_key, kid="k1", use="sig", alg="RS256", key_ops=["verify"])

    # When only incompatible keys match the kid, _find_key returns None.
    bad_jwks = {"keys": [ec_same_kid, oct_same_kid, wrong_alg, wrong_ops_sign, malformed_ops]}
    assert IdPortenClient._find_key(bad_jwks, "k1") is None

    # Incompatible same-kid entries are skipped so a subsequent valid RSA/RS256 key still matches.
    mixed_jwks = {
        "keys": [ec_same_kid, oct_same_kid, wrong_alg, wrong_ops_sign, malformed_ops, valid_rsa]
    }
    found = IdPortenClient._find_key(mixed_jwks, "k1")
    assert found is not None
    assert found.key_id == "k1"

    # Keys omitting optional alg and key_ops remain accepted.
    minimal_rsa = _rsa_pub_jwk(rsa_key, kid="k2")
    found_minimal = IdPortenClient._find_key({"keys": [minimal_rsa]}, "k2")
    assert found_minimal is not None
    assert found_minimal.key_id == "k2"


# --- 2. IdPortenClient._verify_id_token: catch TypeError / ValueError ------------


@pytest.mark.asyncio
@pytest.mark.parametrize("raised_exc", [TypeError("non-RSA key"), ValueError("invalid key bytes")])
async def test_idporten_verify_id_token_wraps_decode_type_and_value_errors(
    monkeypatch: pytest.MonkeyPatch,
    rsa_key: rsa.RSAPrivateKey,
    raised_exc: Exception,
) -> None:
    idp = IdPortenClient(
        client_id="cid",
        redirect_uri="https://app.example/cb",
        well_known_url="https://test.idporten.no/.well-known/openid-configuration",
        scope="openid",
        acr_values="idporten-loa-high",
        client_secret="sec",
    )

    async def fake_meta() -> dict[str, Any]:
        return {
            "issuer": "https://test.idporten.no",
            "authorization_endpoint": "https://login.test.idporten.no/authorize",
            "token_endpoint": "https://test.idporten.no/token",
            "jwks_uri": "https://test.idporten.no/jwks",
        }

    async def fake_jwks(*, refresh: bool = False) -> dict[str, Any]:
        del refresh
        return {"keys": [_rsa_pub_jwk(rsa_key, kid="k1", use="sig", alg="RS256")]}

    def broken_decode(*args: Any, **kwargs: Any) -> dict[str, Any]:
        del args, kwargs
        raise raised_exc

    monkeypatch.setattr(idp, "_get_metadata", fake_meta)
    monkeypatch.setattr(idp, "_get_jwks", fake_jwks)
    monkeypatch.setattr(jwt, "decode", broken_decode)

    token = jwt.encode(
        {
            "iss": "https://test.idporten.no",
            "aud": "cid",
            "sub": "sub-1",
            "pid": "08866995401",
            "acr": "idporten-loa-high",
            "nonce": "n1",
            "iat": int(utc_now().timestamp()),
            "exp": int((utc_now() + timedelta(minutes=5)).timestamp()),
        },
        rsa_key,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    with pytest.raises(IdPortenError, match="id_token failed verification"):
        await idp._verify_id_token(token, nonce="n1")


@pytest.mark.asyncio
async def test_idporten_verify_id_token_non_rsa_key_object_never_leaks_type_error(
    monkeypatch: pytest.MonkeyPatch,
    rsa_key: rsa.RSAPrivateKey,
    ec_key: ec.EllipticCurvePrivateKey,
) -> None:
    idp = IdPortenClient(
        client_id="cid",
        redirect_uri="https://app.example/cb",
        well_known_url="https://test.idporten.no/.well-known/openid-configuration",
        scope="openid",
        acr_values="idporten-loa-high",
        client_secret="sec",
    )

    async def fake_meta() -> dict[str, Any]:
        return {
            "issuer": "https://test.idporten.no",
            "authorization_endpoint": "https://login.test.idporten.no/authorize",
            "token_endpoint": "https://test.idporten.no/token",
            "jwks_uri": "https://test.idporten.no/jwks",
        }

    async def fake_jwks(*, refresh: bool = False) -> dict[str, Any]:
        del refresh
        return {"keys": []}

    monkeypatch.setattr(idp, "_get_metadata", fake_meta)
    monkeypatch.setattr(idp, "_get_jwks", fake_jwks)
    monkeypatch.setattr(
        idp,
        "_find_key",
        lambda _jwks, _kid: SimpleNamespace(key=ec_key.public_key()),
    )

    token = jwt.encode(
        {
            "iss": "https://test.idporten.no",
            "aud": "cid",
            "sub": "sub-1",
            "pid": "08866995401",
            "acr": "idporten-loa-high",
            "nonce": "n1",
            "iat": int(utc_now().timestamp()),
            "exp": int((utc_now() + timedelta(minutes=5)).timestamp()),
        },
        rsa_key,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    with pytest.raises(IdPortenError, match="id_token failed verification"):
        await idp._verify_id_token(token, nonce="n1")


# --- 3. signing_keys._from_pem & digdir_key: UnsupportedAlgorithm handling --------


def test_signing_keys_from_pem_catches_unsupported_algorithm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def raise_unsupported(raw: bytes, password: bytes | None = None) -> Any:
        del raw, password
        raise UnsupportedAlgorithm("unsupported OID")

    monkeypatch.setattr(signing_keys, "load_pem_private_key", raise_unsupported)
    dummy_pem = b"".join(
        [b"-----BEGIN ", b"PRIVATE KEY-----\nAAAA\n-----END ", b"PRIVATE KEY-----\n"]
    )
    with pytest.raises(SigningKeyError, match="neither a JWK document nor an unencrypted PEM"):
        load_signing_key_material(
            dummy_pem,
            kid="portal-kid",
            source="test.pem",
        )


def test_digdir_key_show_unregistered_handles_unsupported_algorithm(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cryptography.hazmat.primitives import serialization

    pem_path = tmp_path / "unsupported.pem"
    pem_path.write_bytes(
        b"".join([b"-----BEGIN ", b"PRIVATE KEY-----\nAAAA\n-----END ", b"PRIVATE KEY-----\n"])
    )

    def raise_unsupported(raw: bytes, password: bytes | None = None) -> Any:
        del raw, password
        raise UnsupportedAlgorithm("unsupported OID")

    monkeypatch.setattr(serialization, "load_pem_private_key", raise_unsupported)
    assert digdir_key._show_unregistered(pem_path) == 1
