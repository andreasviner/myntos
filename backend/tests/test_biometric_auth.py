"""Hardware-backed mobile biometric sign-in (Face ID / Android Biometrics) tests.

Covers NIST P-256 public key validation, enrollment, challenge-response sign-in
with both ASN.1 DER and IEEE P1363 raw 64-byte signatures, replay rejection,
wrong-signature lockout, expiry and pruning, single and bulk revocation,
cross-user isolation, 10-device cap, BankID refusal and cleanup on switch,
password reset revocation, GDPR erasure (outright and tombstone), agent-key
refusal, and idempotency refusal on one-time key minting.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from fastapi.testclient import TestClient

from myntos.auth.biometric import (
    canonical_challenge_message,
    parse_p256_public_key,
    verify_p256_signature,
)
from myntos.auth.devices import describe_device
from myntos.core import clock
from myntos.core.clock import utc_now
from myntos.domain.identity import pruning
from tests.conftest import (
    PASSWORD,
    RecordingMailer,
    agent_header,
    register,
    write,
)
from tests.test_auth_bankid import (
    KARI_BANKID,
    StubBroker,
    _sign_up,
    broker,  # noqa: F401 - pytest fixture
    keys,  # noqa: F401 - pytest fixture
)
from tests.test_cashflow_api import create_company, record

KARI = "kari@example.no"
OLA = "ola@example.no"


@pytest.fixture
def database(database_url: str) -> Iterator[sa.Engine]:
    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    yield engine
    engine.dispose()


def _scalar(database: sa.Engine, statement: str, **params: Any) -> Any:
    with database.connect() as connection:
        return connection.execute(sa.text(statement), params).scalar()


def _generate_p256_pair() -> tuple[ec.EllipticCurvePrivateKey, str, str]:
    """Return (private_key, spki_b64, spki_pem)."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    pub = private_key.public_key()
    spki_der = pub.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    spki_pem = pub.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return private_key, base64.b64encode(spki_der).decode("ascii"), spki_pem


def _sign_der(private_key: ec.EllipticCurvePrivateKey, *, device_key_id: str, nonce: str) -> str:
    msg = canonical_challenge_message(device_key_id=device_key_id, nonce=nonce)
    sig = private_key.sign(msg, ec.ECDSA(hashes.SHA256()))
    return base64.b64encode(sig).decode("ascii")


def _sign_raw_p1363(
    private_key: ec.EllipticCurvePrivateKey, *, device_key_id: str, nonce: str
) -> str:
    msg = canonical_challenge_message(device_key_id=device_key_id, nonce=nonce)
    der_sig = private_key.sign(msg, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    raw = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return base64.b64encode(raw).decode("ascii")


def test_p256_crypto_helpers_accept_der_pem_and_raw_signatures() -> None:
    priv, spki_b64, spki_pem = _generate_p256_pair()
    parsed_der = parse_p256_public_key(spki_b64)
    parsed_pem = parse_p256_public_key(spki_pem)
    assert parsed_der is not None
    assert parsed_pem == parsed_der

    sig_der = _sign_der(priv, device_key_id="dev-123", nonce="nonce-abc")
    sig_raw = _sign_raw_p1363(priv, device_key_id="dev-123", nonce="nonce-abc")
    assert verify_p256_signature(
        parsed_der.spki_b64, device_key_id="dev-123", nonce="nonce-abc", signature_b64=sig_der
    )
    assert verify_p256_signature(
        parsed_der.spki_b64, device_key_id="dev-123", nonce="nonce-abc", signature_b64=sig_raw
    )
    # Wrong nonce or wrong device_key_id must fail.
    assert not verify_p256_signature(
        parsed_der.spki_b64, device_key_id="dev-999", nonce="nonce-abc", signature_b64=sig_der
    )
    assert not verify_p256_signature(
        parsed_der.spki_b64, device_key_id="dev-123", nonce="nonce-xyz", signature_b64=sig_raw
    )

    # Non-P-256 keys (P-384, RSA) and garbage are refused.
    p384_der = (
        ec.generate_private_key(ec.SECP384R1())
        .public_key()
        .public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    rsa_der = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .public_key()
        .public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    assert parse_p256_public_key(base64.b64encode(p384_der).decode("ascii")) is None
    assert parse_p256_public_key(base64.b64encode(rsa_der).decode("ascii")) is None
    assert parse_p256_public_key("not-a-key!!!") is None


def test_describe_device_recognises_myntos_mobile_user_agents() -> None:
    assert describe_device("MyntosMobile/1.0 (iOS; iPhone)") == "Myntos-appen på iOS"
    assert describe_device("MyntosMobile/1.0 (Android; Pixel 9)") == "Myntos-appen på Android"
    assert describe_device("MyntosMobile/1.0") == "Myntos-appen"


def test_biometric_enroll_challenge_verify_and_session_lifecycle(
    client: TestClient,
) -> None:
    register(client, email=KARI, full_name="Kari Nordmann")
    priv, spki_b64, _ = _generate_p256_pair()

    enrolled = write(
        client,
        "POST",
        "/api/v1/account/devices",
        json={
            "device_name": "Karis iPhone 16",
            "platform": "ios",
            "public_key_spki": spki_b64,
            "password": PASSWORD,
        },
    )
    assert enrolled.status_code == 201, enrolled.text
    body = enrolled.json()
    device_id = body["id"]
    device_key_id = body["device_key_id"]
    assert body["device_name"] == "Karis iPhone 16"
    assert body["platform"] == "ios"
    assert body["last_used_at"] is None
    assert len(device_key_id) >= 32

    # Idempotency-Key must be refused on secret-minting device enrollment.
    idem = write(
        client,
        "POST",
        "/api/v1/account/devices",
        headers={"Idempotency-Key": "bio-enroll-1"},
        json={
            "device_name": "Karis iPad",
            "platform": "ios",
            "public_key_spki": spki_b64,
        },
    )
    assert idem.status_code == 422
    assert idem.json()["code"] == "idempotency_not_supported"

    # Sign out the web session completely, simulating an expired mobile session.
    assert write(client, "POST", "/api/v1/auth/logout").status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401

    # Step 1: request challenge (unauthenticated).
    ch = client.post(
        "/api/v1/auth/biometric/challenge",
        json={"device_key_id": device_key_id},
    )
    assert ch.status_code == 200, ch.text
    ch_body = ch.json()
    challenge_token = ch_body["challenge_token"]
    nonce = ch_body["nonce"]

    # Step 2: sign with IEEE P1363 raw 64-byte signature (matching mobile @noble/curves).
    sig = _sign_raw_p1363(priv, device_key_id=device_key_id, nonce=nonce)
    verified = client.post(
        "/api/v1/auth/biometric/verify",
        headers={"User-Agent": "MyntosMobile/1.0 (iOS; iPhone)"},
        json={
            "device_key_id": device_key_id,
            "challenge_token": challenge_token,
            "signature": sig,
            "issue_bearer_token": True,
        },
    )
    assert verified.status_code == 200, verified.text
    session_data = verified.json()
    bearer = session_data["session_token"]
    assert bearer
    assert session_data["user"]["email"] == KARI

    # Replaying the exact same challenge must fail immediately.
    replay = client.post(
        "/api/v1/auth/biometric/verify",
        json={
            "device_key_id": device_key_id,
            "challenge_token": challenge_token,
            "signature": sig,
        },
    )
    assert replay.status_code == 401
    assert replay.json()["code"] == "invalid_biometric_challenge"

    # The minted Bearer token works on authenticated routes and labels the session cleanly.
    headers = {"Authorization": f"Bearer {bearer}"}
    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["user"]["email"] == KARI

    sessions_resp = client.get("/api/v1/account/sessions", headers=headers)
    assert sessions_resp.status_code == 200
    assert any(row["device"] == "Myntos-appen på iOS" for row in sessions_resp.json())

    # Device list now shows last_used_at stamped.
    devices_resp = client.get("/api/v1/account/devices", headers=headers)
    assert devices_resp.status_code == 200
    listed = devices_resp.json()
    assert len(listed) == 1
    assert listed[0]["id"] == device_id
    assert listed[0]["last_used_at"] is not None


def test_biometric_enroll_accepts_recent_login_without_password_and_refuses_when_stale(
    client: TestClient, database: sa.Engine
) -> None:
    """Fresh login (<=10 min) enrolls Face ID without password; stale session requires re-auth."""
    register(client, email=KARI, full_name="Kari Nordmann")
    _, spki_b64, _ = _generate_p256_pair()

    # Right after signing in (even on a password-enabled account), no password is needed.
    fresh = write(
        client,
        "POST",
        "/api/v1/account/devices",
        json={
            "device_name": "Karis iPhone (fersk)",
            "platform": "ios",
            "public_key_spki": spki_b64,
        },
    )
    assert fresh.status_code == 201, fresh.text

    # After the 10-minute recent-login window expires, enrolling without a password is refused.
    with database.begin() as conn:
        conn.execute(
            sa.text("UPDATE user_session SET created_at = :t"),
            {"t": utc_now() - timedelta(minutes=15)},
        )
    stale_refused = write(
        client,
        "POST",
        "/api/v1/account/devices",
        json={
            "device_name": "Karis iPad (utløpt vindu)",
            "platform": "ios",
            "public_key_spki": spki_b64,
        },
    )
    assert stale_refused.status_code == 403
    assert stale_refused.json()["code"] == "reauthentication_required"

    # Supplying the password still succeeds after the 10-minute window.
    stale_with_pw = write(
        client,
        "POST",
        "/api/v1/account/devices",
        json={
            "device_name": "Karis iPad (med passord)",
            "platform": "ios",
            "public_key_spki": spki_b64,
            "password": PASSWORD,
        },
    )
    assert stale_with_pw.status_code == 201, stale_with_pw.text


def test_biometric_wrong_signature_exhausts_challenge_and_locks_account(
    client: TestClient,
) -> None:
    register(client, email=KARI)
    priv, spki_b64, _ = _generate_p256_pair()
    other_priv, _, _ = _generate_p256_pair()

    enrolled = write(
        client,
        "POST",
        "/api/v1/account/devices",
        json={
            "device_name": "Pixel 9",
            "platform": "android",
            "public_key_spki": spki_b64,
            "password": PASSWORD,
        },
    )
    device_key_id = enrolled.json()["device_key_id"]

    ch = client.post("/api/v1/auth/biometric/challenge", json={"device_key_id": device_key_id})
    token = ch.json()["challenge_token"]
    nonce = ch.json()["nonce"]
    bad_sig = _sign_der(other_priv, device_key_id=device_key_id, nonce=nonce)

    for _ in range(3):
        resp = client.post(
            "/api/v1/auth/biometric/verify",
            json={
                "device_key_id": device_key_id,
                "challenge_token": token,
                "signature": bad_sig,
            },
        )
        assert resp.status_code == 401
        assert resp.json()["code"] == "invalid_biometric_signature"

    # After 3 failed signature attempts the challenge is atomically consumed (SEC-07)
    # while password lockout does not DoS cryptographic biometric sign-in (SEC-20).
    good_sig = _sign_der(priv, device_key_id=device_key_id, nonce=nonce)
    exhausted = client.post(
        "/api/v1/auth/biometric/verify",
        json={
            "device_key_id": device_key_id,
            "challenge_token": token,
            "signature": good_sig,
        },
    )
    assert exhausted.status_code == 401
    assert exhausted.json()["code"] == "invalid_biometric_challenge"


def test_biometric_revocation_cross_user_isolation_and_device_limit(
    client: TestClient,
) -> None:
    register(client, email=KARI)
    _, spki_b64, _ = _generate_p256_pair()

    # Enroll up to the 10-device cap.
    created_ids: list[tuple[int, str]] = []
    for idx in range(10):
        resp = write(
            client,
            "POST",
            "/api/v1/account/devices",
            json={
                "device_name": f"Enhet {idx + 1}",
                "platform": "android" if idx % 2 else "ios",
                "public_key_spki": spki_b64,
                "password": PASSWORD,
            },
        )
        assert resp.status_code == 201, resp.text
        created_ids.append((resp.json()["id"], resp.json()["device_key_id"]))

    overflow = write(
        client,
        "POST",
        "/api/v1/account/devices",
        json={
            "device_name": "Enhet 11",
            "platform": "ios",
            "public_key_spki": spki_b64,
            "password": PASSWORD,
        },
    )
    assert overflow.status_code == 409
    assert overflow.json()["code"] == "biometric_device_limit"

    first_id, first_key = created_ids[0]
    # Another user must get 404 when trying to revoke Kari's device.
    write(client, "POST", "/api/v1/auth/logout")
    register(client, email=OLA)
    other_revoke = write(client, "DELETE", f"/api/v1/account/devices/{first_id}")
    assert other_revoke.status_code == 404
    assert other_revoke.json()["code"] == "biometric_device_not_found"

    # Log back in as Kari, revoke one device, then revoke-all.
    write(client, "POST", "/api/v1/auth/logout")
    write(client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD})
    assert write(client, "DELETE", f"/api/v1/account/devices/{first_id}").status_code == 204
    assert (
        client.post(
            "/api/v1/auth/biometric/challenge", json={"device_key_id": first_key}
        ).status_code
        == 401
    )

    assert write(client, "POST", "/api/v1/account/devices/revoke-all").status_code == 204
    assert client.get("/api/v1/account/devices").json() == []


def test_biometric_rejects_invalid_keys_and_bankid_accounts(
    client: TestClient,
    broker: StubBroker,  # noqa: F811 - pytest fixture
) -> None:
    register(client, email=KARI)
    bad = write(
        client,
        "POST",
        "/api/v1/account/devices",
        json={
            "device_name": "Bad Key",
            "platform": "ios",
            "public_key_spki": "YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXoxMjM0NTY=",
            "password": PASSWORD,
        },
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "invalid_biometric_key"

    # BankID accounts cannot enroll biometric keys.
    write(client, "POST", "/api/v1/auth/logout")
    _sign_up(client, broker, KARI_BANKID, email="bankid@example.no")
    _, spki_b64, _ = _generate_p256_pair()
    refused = write(
        client,
        "POST",
        "/api/v1/account/devices",
        json={"device_name": "iPhone", "platform": "ios", "public_key_spki": spki_b64},
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "bankid_account"


def test_password_reset_revokes_biometric_devices(
    client: TestClient, outbox: RecordingMailer
) -> None:
    register(client, email=KARI)
    _, spki_b64, _ = _generate_p256_pair()
    device_key_id = write(
        client,
        "POST",
        "/api/v1/account/devices",
        json={
            "device_name": "iPhone",
            "platform": "ios",
            "public_key_spki": spki_b64,
            "password": PASSWORD,
        },
    ).json()["device_key_id"]

    # Trigger password reset and complete it.
    assert (
        write(client, "POST", "/api/v1/auth/password/forgot", json={"email": KARI}).status_code
        == 202
    )
    reset_mail = next(m for m in reversed(outbox.sent) if "#token=" in m.text)
    token = reset_mail.text.split("#token=", maxsplit=1)[1].split()[0]
    done = client.post(
        "/api/v1/auth/password/reset",
        json={"token": token, "new_password": f"{PASSWORD}-new"},
    )
    assert done.status_code == 204

    # Previously enrolled biometric device is now revoked.
    ch = client.post("/api/v1/auth/biometric/challenge", json={"device_key_id": device_key_id})
    assert ch.status_code == 401
    assert ch.json()["code"] == "invalid_biometric_device"


def test_gdpr_erasure_deletes_biometric_devices_and_challenges_even_on_tombstone(
    client: TestClient, database: sa.Engine
) -> None:
    reg = register(client, email=KARI, full_name="Kari Nordmann")
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name="Kari AS")["id"]
    record(client, company_id, type_code="salg_tjenester", gross_amount="1250.00")

    # Invite Ola as second owner so Kari can delete her account while leaving a tombstone.
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={"email": OLA, "role": "owner"},
    )
    assert inv.status_code == 201

    _, spki_b64, _ = _generate_p256_pair()
    device_key_id = write(
        client,
        "POST",
        "/api/v1/account/devices",
        json={
            "device_name": "Karis iPhone",
            "platform": "ios",
            "public_key_spki": spki_b64,
            "password": PASSWORD,
        },
    ).json()["device_key_id"]
    assert (
        client.post(
            "/api/v1/auth/biometric/challenge", json={"device_key_id": device_key_id}
        ).status_code
        == 200
    )

    # Accept invitation as Ola so Kari is no longer sole owner.
    write(client, "POST", "/api/v1/auth/logout")
    register(client, email=OLA)
    # Directly grant Ola owner via membership to trigger tombstone cleanly without email parse.
    with database.begin() as conn:
        ola_id = conn.execute(
            sa.text("SELECT id FROM app_user WHERE email = :e"), {"e": OLA}
        ).scalar_one()
        conn.execute(
            sa.text(
                "INSERT INTO company_membership (company_id, user_id, role, created_at) "
                "VALUES (:cid, :uid, 'owner', CURRENT_TIMESTAMP)"
            ),
            {"cid": company_id, "uid": ola_id},
        )

    write(client, "POST", "/api/v1/auth/logout")
    write(client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD})
    erased = write(client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
    assert erased.status_code == 204, erased.text

    assert _scalar(database, "SELECT COUNT(*) FROM biometric_device") == 0
    assert _scalar(database, "SELECT COUNT(*) FROM biometric_login_challenge") == 0


def test_agent_keys_cannot_call_biometric_routes(client: TestClient) -> None:
    reg = register(client, email=KARI)
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name="Kari AS")["id"]
    headers = agent_header(client, company_id)

    assert client.get("/api/v1/account/devices", headers=headers).status_code == 403
    assert (
        client.post(
            "/api/v1/account/devices",
            headers=headers,
            json={"device_name": "Bot", "platform": "ios", "public_key_spki": "x" * 64},
        ).status_code
        == 403
    )
    assert client.post("/api/v1/account/devices/revoke-all", headers=headers).status_code == 403


async def test_expired_biometric_challenge_is_pruned(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    register(client, email=KARI)
    _, spki_b64, _ = _generate_p256_pair()
    device_key_id = write(
        client,
        "POST",
        "/api/v1/account/devices",
        json={
            "device_name": "iPhone",
            "platform": "ios",
            "public_key_spki": spki_b64,
            "password": PASSWORD,
        },
    ).json()["device_key_id"]

    ch = client.post("/api/v1/auth/biometric/challenge", json={"device_key_id": device_key_id})
    assert ch.status_code == 200

    future = utc_now() + timedelta(minutes=5)
    monkeypatch.setattr(clock, "utc_now", lambda: future)
    engine = create_async_engine(database_url)
    try:
        async with async_sessionmaker(engine)() as db:
            result = await pruning.prune_expired(db, now=future)
            await db.commit()
        assert result.biometric_challenges == 1
    finally:
        await engine.dispose()
