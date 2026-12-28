"""Two-factor authentication (TOTP + recovery codes) unit and API tests.

Covers RFC 4226 / RFC 6238 vectors, encrypted-at-rest storage, setup/confirm,
two-step login challenge, replay rejection, wrong-code lockout, single-use
recovery codes, regeneration, disabling, BankID refusal and cleanup on switch,
passwordless account refusal, password reset preserving 2FA, GDPR erasure
(outright and tombstone), agent-key refusal, and secret non-logging.
"""

from __future__ import annotations

import base64
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.auth.totp import (
    hotp,
    normalise_recovery_code,
    time_step,
    totp_code,
    verify_totp,
)
from myntos.core import clock
from myntos.core.config import get_settings
from myntos.domain.identity import totp_service
from tests.conftest import (
    PASSWORD,
    TEST_ORIGIN,
    RecordingMailer,
    agent_header,
    login_with_password,
    register,
    write,
)
from tests.test_auth_bankid import (
    KARI_BANKID,
    StubBroker,
    _link,
    _sign_up,
    broker,  # noqa: F401 - pytest fixture
    keys,  # noqa: F401 - pytest fixture
)
from tests.test_cashflow_api import create_company, record

KARI = "kari@example.no"


@pytest.fixture
def totp_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Configure a fresh Fernet key for encrypting TOTP secrets at rest."""
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("TOTP_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


@pytest.fixture
def database(database_url: str) -> Iterator[sa.Engine]:
    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    yield engine
    engine.dispose()


def scalar(database: sa.Engine, statement: str, **params: Any) -> Any:
    with database.connect() as connection:
        return connection.execute(sa.text(statement), params).scalar()


def run(database: sa.Engine, statement: str, **params: Any) -> None:
    with database.begin() as connection:
        connection.execute(sa.text(statement), params)


def _verify_email_from_outbox(client: TestClient) -> None:
    """Confirm the latest pending email verification link from the test outbox (SEC-08)."""
    from myntos.api.deps import get_mailer

    outbox = cast(RecordingMailer, client.app.dependency_overrides[get_mailer]())  # type: ignore[attr-defined]
    marker = "/bekreft-epost/#token="
    for mail in reversed(outbox.sent):
        if marker in mail.text:
            token = mail.text.split(marker, maxsplit=1)[1].split()[0]
            resp = write(client, "POST", "/api/v1/auth/email/verify", json={"token": token})
            assert resp.status_code in (204, 400), resp.text
            return


def _enable_totp(
    client: TestClient,
    *,
    password: str = PASSWORD,
    now: datetime | None = None,
) -> tuple[str, list[str]]:
    """Run setup + confirm for the signed-in account and return (secret, recovery_codes)."""
    _verify_email_from_outbox(client)
    setup = write(client, "POST", "/api/v1/account/totp/setup", json={"password": password})
    assert setup.status_code == 200, setup.text
    secret: str = setup.json()["secret"]
    code = totp_code(secret, now=now)
    confirmed = write(client, "POST", "/api/v1/account/totp/confirm", json={"code": code})
    assert confirmed.status_code == 200, confirmed.text
    codes: list[str] = confirmed.json()["recovery_codes"]
    return secret, codes


# --- RFC 4226 / RFC 6238 crypto vectors -----------------------------------------


def test_hotp_matches_rfc_4226_appendix_d_vectors() -> None:
    secret = b"12345678901234567890"
    expected = [
        "755224",
        "287082",
        "359152",
        "969429",
        "338314",
        "254676",
        "287922",
        "162583",
        "399871",
        "520489",
    ]
    assert [hotp(secret, counter) for counter in range(10)] == expected


def test_totp_matches_rfc_6238_appendix_b_sha1_vectors() -> None:
    secret_b32 = base64.b32encode(b"12345678901234567890").decode("ascii")
    # RFC 6238 Appendix B lists 8-digit SHA-1 outputs; their last 6 digits are
    # the 6-digit TOTP codes for the same timestamps.
    vectors = [
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
        (20000000000, "353130"),
    ]
    for ts, expected in vectors:
        instant = datetime.fromtimestamp(ts, tz=UTC)
        assert totp_code(secret_b32, now=instant) == expected


def test_verify_totp_handles_skew_and_monotonic_replay_protection() -> None:
    secret_b32 = base64.b32encode(b"12345678901234567890").decode("ascii")
    base = datetime(2026, 11, 28, 12, 0, 15, tzinfo=UTC)
    step = time_step(base)

    prev_code = totp_code(secret_b32, now=base - timedelta(seconds=30))
    curr_code = totp_code(secret_b32, now=base)
    next_code = totp_code(secret_b32, now=base + timedelta(seconds=30))
    too_old = totp_code(secret_b32, now=base - timedelta(seconds=60))
    too_new = totp_code(secret_b32, now=base + timedelta(seconds=60))

    assert verify_totp(secret_b32, prev_code, now=base) == step - 1
    assert verify_totp(secret_b32, curr_code, now=base) == step
    assert verify_totp(secret_b32, f"{curr_code[:3]} {curr_code[3:]}", now=base) == step
    assert verify_totp(secret_b32, next_code, now=base) == step + 1
    assert verify_totp(secret_b32, too_old, now=base) is None
    assert verify_totp(secret_b32, too_new, now=base) is None

    # Replay protection: same step and earlier steps are rejected once `step` was used.
    assert verify_totp(secret_b32, curr_code, now=base, last_used_step=step) is None
    assert verify_totp(secret_b32, prev_code, now=base, last_used_step=step) is None
    assert verify_totp(secret_b32, next_code, now=base, last_used_step=step) == step + 1


# --- Unconfigured deployment fails closed ---------------------------------------


def test_unconfigured_totp_key_fails_closed(client: TestClient) -> None:
    register(client, KARI)
    _verify_email_from_outbox(client)
    status_res = client.get("/api/v1/account/totp")
    assert status_res.status_code == 200
    assert status_res.json() == {
        "available": False,
        "enabled": False,
        "pending": False,
        "confirmed_at": None,
        "recovery_codes_remaining": 0,
        "can_enable": False,
    }

    setup = write(client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
    assert setup.status_code == 503
    assert setup.json()["code"] == "totp_not_available"


# --- Setup, confirmation, encrypted storage, and non-TOTP login -----------------


def test_setup_encrypts_secret_and_unconfirmed_setup_does_not_block_login(
    client: TestClient,
    totp_key: str,
    database: sa.Engine,
) -> None:
    register(client, KARI)
    _verify_email_from_outbox(client)

    # Setup requires confirming the current password.
    missing_pw = write(client, "POST", "/api/v1/account/totp/setup", json={})
    assert missing_pw.status_code == 403
    assert missing_pw.json()["code"] == "reauthentication_required"

    wrong_pw = write(
        client, "POST", "/api/v1/account/totp/setup", json={"password": "feil-passord"}
    )
    assert wrong_pw.status_code == 403
    assert wrong_pw.json()["code"] == "reauthentication_failed"

    setup = write(client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
    assert setup.status_code == 200, setup.text
    body = setup.json()
    secret = body["secret"]
    assert len(secret) == 32
    assert body["otpauth_uri"].startswith(
        f"otpauth://totp/Myntos:{KARI}?secret={secret}&issuer=Myntos"
    )
    assert body["digits"] == 6
    assert body["period"] == 30

    # Secret must be Fernet-encrypted at rest, never stored in plaintext.
    stored_blob = scalar(database, "SELECT secret_encrypted FROM user_totp")
    assert isinstance(stored_blob, bytes)
    assert secret.encode("ascii") not in stored_blob

    status_before = client.get("/api/v1/account/totp").json()
    assert status_before["available"] is True
    assert status_before["enabled"] is False
    assert status_before["pending"] is True

    # Unconfirmed TOTP setup must NOT require authenticator-app TOTP (falls back
    # to default email OTP for verified password accounts, with totp_enabled=False).
    other = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    step1_login = write(
        other, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
    )
    assert step1_login.status_code == 200
    assert step1_login.json()["totp_required"] is True
    assert step1_login.json()["method"] == "email"
    completed_login = login_with_password(other, KARI, PASSWORD)
    assert completed_login.status_code == 200
    assert completed_login.json()["user"]["totp_enabled"] is False

    # Wrong confirmation code returns 422 (never 401 while signed in) and counts toward lockout.
    bad_confirm = write(client, "POST", "/api/v1/account/totp/confirm", json={"code": "000000"})
    assert bad_confirm.status_code == 422
    assert bad_confirm.json()["code"] == "totp_confirmation_failed"
    assert client.get("/api/v1/auth/me").status_code == 200

    # Valid code activates 2FA and returns 8 unique single-use recovery codes.
    confirmed = write(
        client, "POST", "/api/v1/account/totp/confirm", json={"code": totp_code(secret)}
    )
    assert confirmed.status_code == 200, confirmed.text
    codes = confirmed.json()["recovery_codes"]
    assert len(codes) == 8
    assert len(set(codes)) == 8
    assert all(len(c) == 11 and c[5] == "-" for c in codes)

    # Recovery codes are stored only as SHA-256 digests.
    hashes = list(
        database.connect().execute(sa.text("SELECT code_hash FROM user_recovery_code")).scalars()
    )
    assert len(hashes) == 8
    assert all(len(h) == 64 for h in hashes)
    for code in codes:
        assert code not in hashes
        assert normalise_recovery_code(code) not in hashes

    status_after = client.get("/api/v1/account/totp").json()
    assert status_after["enabled"] is True
    assert status_after["pending"] is False
    assert status_after["recovery_codes_remaining"] == 8
    assert status_after["confirmed_at"] is not None
    assert client.get("/api/v1/auth/me").json()["user"]["totp_enabled"] is True

    # Cannot start setup again while already enabled.
    again = write(client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
    assert again.status_code == 409
    assert again.json()["code"] == "totp_already_enabled"


# --- Two-step login, replay rejection, challenge cap, and account lockout -------


def test_login_totp_flow_and_replay_rejection(
    client: TestClient,
    totp_key: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    t0 = datetime(2026, 11, 28, 12, 0, 10, tzinfo=UTC)
    current_time = [t0]
    monkeypatch.setattr(clock, "utc_now", lambda: current_time[0])
    monkeypatch.setattr(totp_service, "utc_now", lambda: current_time[0])

    register(client, KARI)
    _verify_email_from_outbox(client)
    with caplog.at_level(logging.DEBUG):
        secret, recovery_codes = _enable_totp(client, now=t0)
        write(client, "POST", "/api/v1/auth/logout")
        client.cookies.clear()

        # Step 1 returns a challenge and issues NO session cookie.
        step1 = write(
            client,
            "POST",
            "/api/v1/auth/login",
            json={"email": KARI, "password": PASSWORD, "issue_bearer_token": True},
        )
        assert step1.status_code == 200, step1.text
        challenge = step1.json()
        assert challenge["totp_required"] is True
        assert challenge["challenge_token"]
        assert client.cookies.get("myntos_session") is None
        assert client.get("/api/v1/auth/me").status_code == 401

        # Replaying the exact code just used for confirmation in step t0 is rejected!
        replay_confirm = write(
            client,
            "POST",
            "/api/v1/auth/login/totp",
            json={
                "challenge_token": challenge["challenge_token"],
                "code": totp_code(secret, now=t0),
            },
        )
        assert replay_confirm.status_code == 401
        assert replay_confirm.json()["code"] == "invalid_totp_code"

        # Advance 30 seconds to the next time step -> code succeeds.
        t1 = t0 + timedelta(seconds=30)
        current_time[0] = t1
        code_t1 = totp_code(secret, now=t1)
        step2 = write(
            client,
            "POST",
            "/api/v1/auth/login/totp",
            json={"challenge_token": challenge["challenge_token"], "code": code_t1},
        )
        assert step2.status_code == 200, step2.text
        assert step2.json()["user"]["email"] == KARI
        assert step2.json()["session_token"]
        assert client.cookies.get("myntos_session")
        assert client.get("/api/v1/auth/me").status_code == 200

        # Reusing the spent challenge token fails.
        spent = write(
            client,
            "POST",
            "/api/v1/auth/login/totp",
            json={"challenge_token": challenge["challenge_token"], "code": code_t1},
        )
        assert spent.status_code == 401
        assert spent.json()["code"] == "invalid_totp_challenge"

        # Starting a new login in the SAME 30s window t1 and replaying code_t1 is rejected!
        write(client, "POST", "/api/v1/auth/logout")
        client.cookies.clear()
        step1_b = write(
            client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
        )
        challenge_b = step1_b.json()["challenge_token"]
        replayed = write(
            client,
            "POST",
            "/api/v1/auth/login/totp",
            json={"challenge_token": challenge_b, "code": code_t1},
        )
        assert replayed.status_code == 401
        assert replayed.json()["code"] == "invalid_totp_code"

    # Security invariant: neither secret, TOTP code, nor recovery code ever appears in logs.
    assert secret not in caplog.text
    assert code_t1 not in caplog.text
    for rc in recovery_codes:
        assert rc not in caplog.text


def test_wrong_totp_codes_trigger_account_lockout_even_across_challenges(
    client: TestClient,
    totp_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Password step 1 must not reset failed_login_attempts when TOTP is enabled."""
    t0 = datetime(2026, 11, 28, 13, 0, 10, tzinfo=UTC)
    current_time = [t0]
    monkeypatch.setattr(clock, "utc_now", lambda: current_time[0])
    monkeypatch.setattr(totp_service, "utc_now", lambda: current_time[0])

    register(client, KARI)
    _verify_email_from_outbox(client)
    secret, _ = _enable_totp(client, now=t0)
    write(client, "POST", "/api/v1/auth/logout")
    client.cookies.clear()

    # LOGIN_MAX_FAILED_ATTEMPTS is 3 in conftest. Fail twice on challenge 1...
    c1 = write(
        client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
    ).json()["challenge_token"]
    for _ in range(2):
        r = write(
            client,
            "POST",
            "/api/v1/auth/login/totp",
            json={"challenge_token": c1, "code": "111111"},
        )
        assert r.status_code == 401
        assert r.json()["code"] == "invalid_totp_code"

    # ...start a fresh challenge with the correct password, and fail once more -> locked!
    c2 = write(
        client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
    ).json()["challenge_token"]
    third = write(
        client, "POST", "/api/v1/auth/login/totp", json={"challenge_token": c2, "code": "222222"}
    )
    assert third.status_code == 401
    assert third.json()["code"] == "invalid_totp_code"

    # Now even the valid code on c2 and a new password login are both locked (429).
    current_time[0] = t0 + timedelta(seconds=30)
    locked_totp = write(
        client,
        "POST",
        "/api/v1/auth/login/totp",
        json={"challenge_token": c2, "code": totp_code(secret, now=current_time[0])},
    )
    assert locked_totp.status_code == 429
    assert locked_totp.json()["code"] == "account_locked"

    locked_login = write(
        client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
    )
    assert locked_login.status_code == 429
    assert locked_login.json()["code"] == "account_locked"


def test_challenge_expires_after_five_minutes_and_caps_at_five_attempts(
    client: TestClient,
    totp_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOGIN_MAX_FAILED_ATTEMPTS", "20")
    get_settings.cache_clear()
    t0 = datetime(2026, 11, 28, 14, 0, 10, tzinfo=UTC)
    current_time = [t0]
    monkeypatch.setattr(clock, "utc_now", lambda: current_time[0])
    monkeypatch.setattr(totp_service, "utc_now", lambda: current_time[0])

    register(client, KARI)
    _verify_email_from_outbox(client)
    secret, _ = _enable_totp(client, now=t0)
    write(client, "POST", "/api/v1/auth/logout")
    client.cookies.clear()

    # Five wrong guesses exhaust the challenge even before account lockout.
    c1 = write(
        client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
    ).json()["challenge_token"]
    for _ in range(5):
        r = write(
            client,
            "POST",
            "/api/v1/auth/login/totp",
            json={"challenge_token": c1, "code": "000000"},
        )
        assert r.status_code == 401
        assert r.json()["code"] == "invalid_totp_code"

    current_time[0] = t0 + timedelta(seconds=30)
    exhausted = write(
        client,
        "POST",
        "/api/v1/auth/login/totp",
        json={"challenge_token": c1, "code": totp_code(secret, now=current_time[0])},
    )
    assert exhausted.status_code == 401
    assert exhausted.json()["code"] == "invalid_totp_challenge"

    # A fresh challenge past its 5-minute lifetime is rejected as expired.
    c2 = write(
        client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
    ).json()["challenge_token"]
    current_time[0] = current_time[0] + timedelta(minutes=6)
    expired = write(
        client,
        "POST",
        "/api/v1/auth/login/totp",
        json={"challenge_token": c2, "code": totp_code(secret, now=current_time[0])},
    )
    assert expired.status_code == 401
    assert expired.json()["code"] == "invalid_totp_challenge"


def test_missing_or_wrong_encryption_key_at_login_fails_closed(
    client: TestClient,
    totp_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    register(client, KARI)
    _verify_email_from_outbox(client)
    secret, _ = _enable_totp(client)
    write(client, "POST", "/api/v1/auth/logout")
    client.cookies.clear()

    c = write(
        client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
    ).json()["challenge_token"]

    # Rotate to a different Fernet key -> decryption fails closed with 503, never bypassing 2FA.
    monkeypatch.setenv("TOTP_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    res = write(
        client,
        "POST",
        "/api/v1/auth/login/totp",
        json={"challenge_token": c, "code": totp_code(secret)},
    )
    assert res.status_code == 503
    assert res.json()["code"] == "totp_not_available"
    assert client.get("/api/v1/auth/me").status_code == 401


# --- Recovery codes: single-use & regeneration; disable -------------------------


def test_recovery_code_is_single_use_and_regeneration_invalidates_old_codes(
    client: TestClient,
    totp_key: str,
) -> None:
    register(client, KARI)
    _verify_email_from_outbox(client)
    _, codes = _enable_totp(client)
    first_code, second_code = codes[0], codes[1]

    write(client, "POST", "/api/v1/auth/logout")
    client.cookies.clear()

    # Log in with recovery code in lowercase without hyphen -> succeeds.
    c1 = write(
        client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
    ).json()["challenge_token"]
    ok = write(
        client,
        "POST",
        "/api/v1/auth/login/totp",
        json={"challenge_token": c1, "code": first_code.replace("-", "").lower()},
    )
    assert ok.status_code == 200, ok.text
    assert client.get("/api/v1/account/totp").json()["recovery_codes_remaining"] == 7

    # Reusing the spent recovery code is rejected.
    write(client, "POST", "/api/v1/auth/logout")
    client.cookies.clear()
    c2 = write(
        client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
    ).json()["challenge_token"]
    reused = write(
        client, "POST", "/api/v1/auth/login/totp", json={"challenge_token": c2, "code": first_code}
    )
    assert reused.status_code == 401
    assert reused.json()["code"] == "invalid_totp_code"

    # Log in with second recovery code to test regeneration.
    ok2 = write(
        client, "POST", "/api/v1/auth/login/totp", json={"challenge_token": c2, "code": second_code}
    )
    assert ok2.status_code == 200
    assert client.get("/api/v1/account/totp").json()["recovery_codes_remaining"] == 6

    # Regenerating requires confirming password AND a valid 2FA/recovery code (SEC-19).
    bad_pw = write(
        client, "POST", "/api/v1/account/totp/recovery-codes", json={"password": "feil-passord"}
    )
    assert bad_pw.status_code == 403
    assert bad_pw.json()["code"] == "reauthentication_failed"

    missing_code = write(
        client, "POST", "/api/v1/account/totp/recovery-codes", json={"password": PASSWORD}
    )
    assert missing_code.status_code == 401
    assert missing_code.json()["code"] == "invalid_totp_code"

    regen = write(
        client,
        "POST",
        "/api/v1/account/totp/recovery-codes",
        json={"password": PASSWORD, "code": codes[3]},
    )
    assert regen.status_code == 200
    new_codes = regen.json()["recovery_codes"]
    assert len(new_codes) == 8
    assert client.get("/api/v1/account/totp").json()["recovery_codes_remaining"] == 8

    # An old unused recovery code no longer works; a new one does.
    write(client, "POST", "/api/v1/auth/logout")
    client.cookies.clear()
    c3 = write(
        client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
    ).json()["challenge_token"]
    old_unused = write(
        client, "POST", "/api/v1/auth/login/totp", json={"challenge_token": c3, "code": codes[2]}
    )
    assert old_unused.status_code == 401
    assert old_unused.json()["code"] == "invalid_totp_code"

    new_ok = write(
        client,
        "POST",
        "/api/v1/auth/login/totp",
        json={"challenge_token": c3, "code": new_codes[0]},
    )
    assert new_ok.status_code == 200


def test_disable_totp_requires_password_and_clears_tables(
    client: TestClient,
    totp_key: str,
    database: sa.Engine,
) -> None:
    register(client, KARI)
    _verify_email_from_outbox(client)
    _, codes = _enable_totp(client)

    missing_pw = write(client, "POST", "/api/v1/account/totp/disable", json={})
    assert missing_pw.status_code == 403
    assert missing_pw.json()["code"] == "reauthentication_required"

    wrong_pw = write(
        client, "POST", "/api/v1/account/totp/disable", json={"password": "feil-passord"}
    )
    assert wrong_pw.status_code == 403
    assert wrong_pw.json()["code"] == "reauthentication_failed"

    missing_code = write(
        client, "POST", "/api/v1/account/totp/disable", json={"password": PASSWORD}
    )
    assert missing_code.status_code == 401
    assert missing_code.json()["code"] == "invalid_totp_code"

    disabled = write(
        client,
        "POST",
        "/api/v1/account/totp/disable",
        json={"password": PASSWORD, "code": codes[0]},
    )
    assert disabled.status_code == 204
    assert scalar(database, "SELECT count(*) FROM user_totp") == 0
    assert scalar(database, "SELECT count(*) FROM user_recovery_code") == 0
    assert scalar(database, "SELECT count(*) FROM totp_login_challenge") == 0

    # Authenticator-app TOTP is off; verified password login reverts to default email OTP.
    write(client, "POST", "/api/v1/auth/logout")
    client.cookies.clear()
    step1_after_disable = write(
        client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
    )
    assert step1_after_disable.status_code == 200
    assert step1_after_disable.json()["totp_required"] is True
    assert step1_after_disable.json()["method"] == "email"
    completed = login_with_password(client, KARI, PASSWORD)
    assert completed.status_code == 200
    assert "user" in completed.json()
    assert completed.json()["user"]["totp_enabled"] is False


# --- Passwordless provider accounts, BankID rules, and password reset -----------


def test_passwordless_account_is_refused_totp(
    client: TestClient,
    totp_key: str,
    database: sa.Engine,
) -> None:
    register(client, KARI)
    _verify_email_from_outbox(client)
    run(database, "UPDATE app_user SET password_hash = NULL WHERE email = :e", e=KARI)

    status_res = client.get("/api/v1/account/totp").json()
    assert status_res["can_enable"] is False

    setup = write(client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
    assert setup.status_code == 409
    assert setup.json()["code"] == "no_password_set"


def test_bankid_account_is_refused_totp_and_switch_to_bankid_clears_totp(
    client: TestClient,
    broker: StubBroker,  # noqa: F811 - fixture
    totp_key: str,
    database: sa.Engine,
) -> None:
    # 1. A BankID-only account cannot enable TOTP.
    _sign_up(client, broker, KARI_BANKID, KARI)
    assert client.get("/api/v1/account/totp").json()["can_enable"] is False
    refused = write(client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
    assert refused.status_code == 409
    assert refused.json()["code"] == "bankid_account"

    # 2. Switching a TOTP-enabled password account to BankID deletes TOTP,
    # recovery codes, and login challenges.
    write(client, "POST", "/api/v1/auth/logout")
    client.cookies.clear()
    register(client, "ola@example.no", full_name="Ola Nordmann")
    _, ola_codes = _enable_totp(client)
    # Also create an in-flight login challenge for Ola.
    other = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    step1 = write(
        other, "POST", "/api/v1/auth/login", json={"email": "ola@example.no", "password": PASSWORD}
    )
    assert step1.json()["totp_required"] is True
    assert scalar(database, "SELECT count(*) FROM user_totp") == 1
    assert scalar(database, "SELECT count(*) FROM user_recovery_code") == 8
    assert scalar(database, "SELECT count(*) FROM totp_login_challenge") == 1

    ola_bankid = {**KARI_BANKID, "sub": "{22222222-3333-4444-5555-666666666666}", "name": "Ola"}
    switched = _link(client, broker, ola_bankid, totp_code=ola_codes[0])
    assert switched.status_code == 303

    assert scalar(database, "SELECT count(*) FROM user_totp") == 0
    assert scalar(database, "SELECT count(*) FROM user_recovery_code") == 0
    assert scalar(database, "SELECT count(*) FROM totp_login_challenge") == 0


def test_password_reset_keeps_totp_intact_and_clears_old_challenges(
    client: TestClient,
    totp_key: str,
    outbox: RecordingMailer,
    database: sa.Engine,
) -> None:
    """Password reset must NOT disable 2FA (otherwise a stolen inbox bypasses 2FA)."""
    register(client, KARI)
    _verify_email_from_outbox(client)
    _, codes = _enable_totp(client)

    # Create a pending login challenge under the old password.
    other = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    old_challenge = write(
        other, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
    ).json()["challenge_token"]
    assert scalar(database, "SELECT count(*) FROM totp_login_challenge") == 1

    # Request and complete a password reset.
    outbox.sent.clear()
    forgot = write(client, "POST", "/api/v1/auth/password/forgot", json={"email": KARI})
    assert forgot.status_code == 202
    marker = "https://app.example/nytt-passord/#token="
    reset_token = outbox.only.text.split(marker, maxsplit=1)[1].split()[0]

    new_password = "et-helt-nytt-og-sikkert-passord"
    done = write(
        client,
        "POST",
        "/api/v1/auth/password/reset",
        json={"token": reset_token, "new_password": new_password},
    )
    assert done.status_code == 204

    # Old login challenge is cleared, while user_totp and recovery codes remain intact.
    assert scalar(database, "SELECT count(*) FROM totp_login_challenge") == 0
    assert scalar(database, "SELECT count(*) FROM user_totp") == 1
    assert scalar(database, "SELECT count(*) FROM user_recovery_code") == 8

    # Old challenge cannot be completed.
    stale = write(
        other,
        "POST",
        "/api/v1/auth/login/totp",
        json={"challenge_token": old_challenge, "code": codes[0]},
    )
    assert stale.status_code == 401
    assert stale.json()["code"] == "invalid_totp_challenge"

    # Signing in with the new password STILL requires 2FA!
    client.cookies.clear()
    step1 = write(
        client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": new_password}
    )
    assert step1.status_code == 200
    assert step1.json()["totp_required"] is True
    step2 = write(
        client,
        "POST",
        "/api/v1/auth/login/totp",
        json={"challenge_token": step1.json()["challenge_token"], "code": codes[0]},
    )
    assert step2.status_code == 200


# --- GDPR erasure cleanup (outright and tombstone) ------------------------------


def test_gdpr_erasure_deletes_totp_for_outright_delete_and_tombstone(
    client: TestClient,
    totp_key: str,
    database: sa.Engine,
) -> None:
    # Case 1: outright deletion (no retained books) requires 2FA when TOTP is enabled.
    register(client, KARI)
    _verify_email_from_outbox(client)
    assert client.get("/api/v1/account/erasure").json()["requires_totp"] is False
    _secret1, recovery_codes1 = _enable_totp(client)
    assert client.get("/api/v1/account/erasure").json()["requires_totp"] is True

    other = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    write(other, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD})
    assert scalar(database, "SELECT count(*) FROM user_totp") == 1
    assert scalar(database, "SELECT count(*) FROM user_recovery_code") == 8
    assert scalar(database, "SELECT count(*) FROM totp_login_challenge") == 1

    # Missing or wrong TOTP code must be refused without deleting the account.
    missing = write(client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
    assert missing.status_code == 401, missing.text
    assert missing.json()["code"] == "invalid_totp_code"
    wrong = write(
        client,
        "POST",
        "/api/v1/account/erasure",
        json={"password": PASSWORD, "totp_code": "000000"},
    )
    assert wrong.status_code == 401, wrong.text
    assert wrong.json()["code"] == "invalid_totp_code"
    assert scalar(database, "SELECT count(*) FROM user_totp") == 1

    erased = write(
        client,
        "POST",
        "/api/v1/account/erasure",
        json={"password": PASSWORD, "totp_code": recovery_codes1[0]},
    )
    assert erased.status_code == 204
    assert scalar(database, "SELECT count(*) FROM user_totp") == 0
    assert scalar(database, "SELECT count(*) FROM user_recovery_code") == 0
    assert scalar(database, "SELECT count(*) FROM totp_login_challenge") == 0

    # Case 2: tombstone erasure (a voucher keeps the user row as a tombstone;
    # explicit DELETE in erasure.py must still clear all three TOTP tables).
    client.cookies.clear()
    session = register(client, "tombstone@example.no", full_name="Kari Bokfører")
    company = create_company(client, session["memberships"][0]["organization_id"])
    record(client, company["id"], type_code="varekjop", gross_amount="100.00")
    # Close the company so the owner can erase their account while the voucher
    # keeps their tombstone row.
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/sletting",
        json={"company_name": company["name"], "password": PASSWORD},
    )
    assert closed.status_code == 200, closed.text

    _secret2, recovery_codes2 = _enable_totp(client)
    write(
        other,
        "POST",
        "/api/v1/auth/login",
        json={"email": "tombstone@example.no", "password": PASSWORD},
    )
    assert scalar(database, "SELECT count(*) FROM user_totp") == 1
    assert scalar(database, "SELECT count(*) FROM user_recovery_code") == 8
    assert scalar(database, "SELECT count(*) FROM totp_login_challenge") == 1

    erased2 = write(
        client,
        "POST",
        "/api/v1/account/erasure",
        json={"password": PASSWORD, "totp_code": recovery_codes2[0]},
    )
    assert erased2.status_code == 204
    # Tombstone row stays, while all TOTP secrets/codes/challenges are erased.
    assert scalar(database, "SELECT count(*) FROM app_user WHERE deleted_at IS NOT NULL") == 1
    assert scalar(database, "SELECT count(*) FROM user_totp") == 0
    assert scalar(database, "SELECT count(*) FROM user_recovery_code") == 0
    assert scalar(database, "SELECT count(*) FROM totp_login_challenge") == 0

    # Case 3: non-2FA account still erases cleanly without totp_code.
    client.cookies.clear()
    register(client, "no2fa@example.no", full_name="Uten Tofaktor")
    assert client.get("/api/v1/account/erasure").json()["requires_totp"] is False
    erased3 = write(client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
    assert erased3.status_code == 204


def test_account_erasure_accepts_fresh_6_digit_totp_code(
    client: TestClient,
    totp_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Account erasure with 2FA enabled succeeds when given a fresh 6-digit TOTP code."""
    del totp_key
    t0 = clock.utc_now()
    current_time = [t0]
    monkeypatch.setattr(clock, "utc_now", lambda: current_time[0])
    monkeypatch.setattr(totp_service, "utc_now", lambda: current_time[0])

    register(client, "totp6@example.no", full_name="Seks Siffer")
    secret, _codes = _enable_totp(client, now=t0)

    # Advance one 30-second step so the code is fresh (monotonic replay guard).
    current_time[0] = t0 + timedelta(seconds=31)
    fresh_code = totp_code(secret, now=current_time[0])
    erased = write(
        client,
        "POST",
        "/api/v1/account/erasure",
        json={"password": PASSWORD, "totp_code": fresh_code},
    )
    assert erased.status_code == 204, erased.text


# --- Agent key refusal ----------------------------------------------------------


def test_agent_keys_are_refused_on_all_totp_routes(
    client: TestClient,
    totp_key: str,
) -> None:
    session = register(client, KARI)
    company = create_company(client, session["memberships"][0]["organization_id"])
    headers = agent_header(client, company["id"])

    for method, path, payload in (
        ("GET", "/api/v1/account/totp", None),
        ("POST", "/api/v1/account/totp/setup", {"password": PASSWORD}),
        ("POST", "/api/v1/account/totp/confirm", {"code": "123456"}),
        ("POST", "/api/v1/account/totp/recovery-codes", {"password": PASSWORD}),
        ("POST", "/api/v1/account/totp/disable", {"password": PASSWORD}),
    ):
        res = client.request(method, path, headers=headers, json=payload)
        assert res.status_code == 403, f"{method} {path}: {res.status_code} {res.text}"
        assert res.json()["code"] == "not_for_agent_keys"

    # Unauthenticated login/totp also refuses an agent key header cleanly
    # (never turns a company key into a login session).
    login_totp_res = client.post(
        "/api/v1/auth/login/totp",
        headers=headers,
        json={"challenge_token": "does-not-exist", "code": "123456"},
    )
    assert login_totp_res.status_code == 401, login_totp_res.text
    assert login_totp_res.json()["code"] == "invalid_totp_challenge"
    assert client.cookies.get("myntos_session") is not None  # existing cookie unchanged
