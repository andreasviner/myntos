"""Default 2FA via 6-digit email OTP for verified password logins.

Covers:
- Verified email+password accounts receive a 6-digit email OTP challenge by
  default (``method="email"``) and complete sign-in via ``POST /api/v1/auth/login/totp``.
- Unverified accounts and mail-unconfigured deployments skip email OTP so
  signup typos can log in to correct their address on ``/konto/``.
- Mail delivery failure fails closed with 503 ``email_delivery_unavailable``.
- Federated OAuth sign-ins (Google/Microsoft/Apple) skip email OTP.
- Confirmed TOTP takes precedence over email OTP; disabling TOTP falls back to
  email OTP.
- Lockout, 5-attempt challenge cap, step-1 non-reset of ``failed_login_attempts``,
  superseding, cross-method isolation, password reset / email change cleanup,
  anti-bombing per-user rate limit, and ``CompanySecurityPolicy(require_2fa_all)``
  enforcement (email OTP keeps ``mfa_verified_at IS NULL``).
- Alembic migration ``e5f6a7b8c975`` upgrade, downgrade, re-upgrade, and schema parity.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from email import message_from_string
from email.policy import default as email_policy_default
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.api.deps import get_mailer
from myntos.api.v1 import auth as auth_endpoints
from myntos.auth.oidc import OidcClient
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.auth.totp import totp_code
from myntos.core import brand
from myntos.core import mail as mail_module
from myntos.core.config import Settings, get_settings
from myntos.core.mail import CloudflareMailer
from myntos.db.base import Base
from myntos.db.models import load_all_core_models
from myntos.db.verify_schema import find_schema_drift
from tests.conftest import (
    PASSWORD,
    TEST_ORIGIN,
    RecordingMailer,
    register,
    verify_latest_email,
    write,
)
from tests.test_auth_oidc import StubProvider, _callback, _start
from tests.test_cashflow_api import create_company

KARI = "kari@example.no"
BACKEND_ROOT = Path(__file__).resolve().parents[1]
CODE_RE = re.compile(r"\b(\d{3})\s+(\d{3})\b")


def _extract_login_code(outbox: RecordingMailer) -> str:
    """Extract the 6-digit login code (without spaces) from the newest sent email."""
    assert outbox.sent, "expected an email OTP message in outbox"
    mail = outbox.sent[-1]
    match = CODE_RE.search(mail.text)
    assert match is not None, f"could not find 6-digit code in mail:\n{mail.text}"
    return f"{match.group(1)}{match.group(2)}"


@pytest.fixture
def totp_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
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


def _scalar(database: sa.Engine, statement: str, **params: Any) -> Any:
    with database.connect() as conn:
        return conn.execute(sa.text(statement), params).scalar()


def test_verified_password_login_requires_email_otp_by_default(
    client: TestClient, outbox: RecordingMailer, database: sa.Engine
) -> None:
    register(client, KARI, full_name="Kari Nordmann")
    verify_latest_email(client, email=KARI)
    write(client, "POST", "/api/v1/auth/logout")
    outbox.sent.clear()

    step1 = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    )
    assert step1.status_code == 200, step1.text
    body = step1.json()
    assert body["totp_required"] is True
    assert body["method"] == "email"
    assert body["challenge_token"]
    assert "myntos_session" not in step1.cookies
    assert client.get("/api/v1/auth/me").status_code == 401

    mail = outbox.only
    assert mail.to == KARI
    assert "Engangskode for innlogging" in mail.subject
    assert "http://" not in mail.text and "https://" not in mail.text
    assert "href=" not in (mail.html or "")
    assert "\u2014" not in mail.text and "\u2014" not in (mail.html or "")
    assert "én" not in mail.text and "étt" not in mail.text

    code = _extract_login_code(outbox)
    # Spaces and dashes in the 6-digit code are normalized cleanly.
    formatted = f"{code[:3]} {code[3:]}"
    step2 = client.post(
        "/api/v1/auth/login/totp",
        json={"challenge_token": body["challenge_token"], "code": formatted},
        headers={"Origin": TEST_ORIGIN},
    )
    assert step2.status_code == 200, step2.text
    assert step2.json()["user"]["email"] == KARI
    assert "myntos_session" in step2.cookies

    row = _scalar(
        database,
        "SELECT auth_method FROM user_session ORDER BY id DESC LIMIT 1",
    )
    mfa_verified = _scalar(
        database,
        "SELECT mfa_verified_at FROM user_session ORDER BY id DESC LIMIT 1",
    )
    assert row == "password_email_otp"
    assert mfa_verified is None

    # Replay of the consumed challenge token is rejected.
    replay = client.post(
        "/api/v1/auth/login/totp",
        json={"challenge_token": body["challenge_token"], "code": code},
        headers={"Origin": TEST_ORIGIN},
    )
    assert replay.status_code == 401
    assert replay.json()["code"] == "invalid_totp_challenge"


def test_email_otp_mail_english_and_custom_brand(
    client: TestClient,
    outbox: RecordingMailer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    register(client, KARI, full_name="Kari Nordmann")
    verify_latest_email(client, email=KARI)
    write(client, "POST", "/api/v1/auth/logout")
    outbox.sent.clear()

    monkeypatch.setattr(brand, "brand_name", lambda: "NordRegnskap")
    step1 = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert step1.status_code == 200, step1.text
    mail = outbox.only
    assert "Your NordRegnskap sign-in code:" in mail.subject
    assert "Use this one-time code to finish signing in to NordRegnskap:" in mail.text
    assert "Engangskode" not in mail.text
    assert "Myntos" not in mail.text
    assert "Myntos" not in (mail.html or "")


def test_unverified_password_login_skips_email_otp(
    client: TestClient, outbox: RecordingMailer
) -> None:
    """Signup typos with unverified addresses can still log in to fix email on /konto/."""
    register(client, "typo_user@example.no")
    write(client, "POST", "/api/v1/auth/logout")
    outbox.sent.clear()

    res = client.post(
        "/api/v1/auth/login",
        json={"email": "typo_user@example.no", "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert "totp_required" not in body
    assert body["user"]["email"] == "typo_user@example.no"
    assert outbox.sent == []


def test_unconfigured_mailer_skips_email_otp(client: TestClient, outbox: RecordingMailer) -> None:
    register(client, KARI)
    verify_latest_email(client, email=KARI)
    write(client, "POST", "/api/v1/auth/logout")
    outbox.sent.clear()
    outbox.configured = False

    res = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    )
    assert res.status_code == 200, res.text
    assert "totp_required" not in res.json()
    assert res.json()["user"]["email"] == KARI


def test_email_otp_delivery_failure_fails_closed(
    client: TestClient, outbox: RecordingMailer, database: sa.Engine
) -> None:
    register(client, KARI)
    verify_latest_email(client, email=KARI)
    write(client, "POST", "/api/v1/auth/logout")
    outbox.sent.clear()
    outbox.fails_with = "relay timeout"

    res_nb = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    )
    assert res_nb.status_code == 503
    assert res_nb.json()["code"] == "email_delivery_unavailable"
    assert "myntos_session" not in res_nb.cookies
    assert _scalar(database, "SELECT COUNT(*) FROM totp_login_challenge") == 0

    res_en = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert res_en.status_code == 503
    assert "Could not send the one-time code by email" in res_en.json()["detail"]


def test_oauth_login_skips_email_otp_for_verified_password_account(
    client: TestClient, outbox: RecordingMailer
) -> None:
    """Google/Microsoft/Apple OAuth logins do NOT ask for an email OTP."""
    stub = StubProvider("google")
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._client_for] = lambda: cast(OidcClient, stub)
    try:
        register(client, "kari@gmail.com")
        verify_latest_email(client, email="kari@gmail.com")
        write(client, "POST", "/api/v1/auth/logout")
        outbox.sent.clear()

        cb = _callback(client, code="auth-code", state=_start(client))
        assert cb.status_code == 303
        assert cb.headers["location"] == "https://app.example/"
        assert client.get("/api/v1/auth/me").status_code == 200
        assert outbox.sent == []
    finally:
        app.dependency_overrides.pop(auth_endpoints._client_for, None)


def test_confirmed_totp_takes_precedence_and_disabling_reverts_to_email_otp(
    client: TestClient, outbox: RecordingMailer, database: sa.Engine, totp_key: str
) -> None:
    del totp_key
    register(client, KARI)
    verify_latest_email(client, email=KARI)

    setup = write(client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
    assert setup.status_code == 200, setup.text
    secret: str = setup.json()["secret"]
    confirmed = write(
        client,
        "POST",
        "/api/v1/account/totp/confirm",
        json={"code": totp_code(secret)},
    )
    assert confirmed.status_code == 200, confirmed.text
    recovery_codes: list[str] = confirmed.json()["recovery_codes"]

    write(client, "POST", "/api/v1/auth/logout")
    outbox.sent.clear()

    # With TOTP active, login asks for TOTP and sends no email OTP.
    step1 = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    )
    assert step1.status_code == 200
    assert step1.json()["method"] == "totp"
    assert outbox.sent == []

    # Complete with recovery code (keeps TOTP step clock untouched) -> mfa_verified_at set.
    step2 = client.post(
        "/api/v1/auth/login/totp",
        json={"challenge_token": step1.json()["challenge_token"], "code": recovery_codes[0]},
        headers={"Origin": TEST_ORIGIN},
    )
    assert step2.status_code == 200, step2.text
    assert (
        _scalar(database, "SELECT auth_method FROM user_session ORDER BY id DESC LIMIT 1")
        == "password_totp"
    )
    assert (
        _scalar(database, "SELECT mfa_verified_at FROM user_session ORDER BY id DESC LIMIT 1")
        is not None
    )

    # Disable TOTP -> next login falls back to default email OTP.
    disabled = write(
        client,
        "POST",
        "/api/v1/account/totp/disable",
        json={"password": PASSWORD, "code": recovery_codes[1]},
    )
    assert disabled.status_code == 204, disabled.text
    write(client, "POST", "/api/v1/auth/logout")
    outbox.sent.clear()

    next_login = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    )
    assert next_login.status_code == 200
    assert next_login.json()["totp_required"] is True
    assert next_login.json()["method"] == "email"
    assert len(outbox.sent) == 1


def test_wrong_email_otp_locks_account_and_step1_cannot_reset_counter(
    client: TestClient, outbox: RecordingMailer, database: sa.Engine
) -> None:
    register(client, KARI)
    verify_latest_email(client, email=KARI)
    write(client, "POST", "/api/v1/auth/logout")
    outbox.sent.clear()

    step1 = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    ).json()
    real_code = _extract_login_code(outbox)
    wrong_code = "000000" if real_code != "000000" else "999999"

    # Two wrong email codes (LOGIN_MAX_FAILED_ATTEMPTS=3 in test_settings).
    for lang, expected_detail in [("nb", "feil engangskode"), ("en", "Incorrect one-time code")]:
        bad = client.post(
            "/api/v1/auth/login/totp",
            json={"challenge_token": step1["challenge_token"], "code": wrong_code},
            headers={"Origin": TEST_ORIGIN, "Accept-Language": lang},
        )
        assert bad.status_code == 401
        assert bad.json()["code"] == "invalid_totp_code"
        assert expected_detail in bad.json()["detail"]

    assert (
        _scalar(database, "SELECT failed_login_attempts FROM app_user WHERE email = :e", e=KARI)
        == 2
    )

    # Re-entering the valid password on step 1 MUST NOT reset failed_login_attempts!
    step1_again = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    )
    assert step1_again.status_code == 200
    assert (
        _scalar(database, "SELECT failed_login_attempts FROM app_user WHERE email = :e", e=KARI)
        == 2
    )

    # Third wrong code locks the account.
    third_bad = client.post(
        "/api/v1/auth/login/totp",
        json={"challenge_token": step1_again.json()["challenge_token"], "code": wrong_code},
        headers={"Origin": TEST_ORIGIN},
    )
    assert third_bad.status_code == 401
    assert (
        _scalar(database, "SELECT locked_until FROM app_user WHERE email = :e", e=KARI) is not None
    )

    locked = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    )
    assert locked.status_code == 429
    assert locked.json()["code"] == "account_locked"


def test_email_otp_attempt_cap_and_superseding(
    client: TestClient, outbox: RecordingMailer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOGIN_MAX_FAILED_ATTEMPTS", "20")
    get_settings.cache_clear()
    try:
        register(client, KARI)
        verify_latest_email(client, email=KARI)
        write(client, "POST", "/api/v1/auth/logout")
        outbox.sent.clear()

        first = client.post(
            "/api/v1/auth/login",
            json={"email": KARI, "password": PASSWORD},
            headers={"Origin": TEST_ORIGIN},
        ).json()
        first_code = _extract_login_code(outbox)

        # Requesting a second login supersedes and invalidates the first challenge.
        second = client.post(
            "/api/v1/auth/login",
            json={"email": KARI, "password": PASSWORD},
            headers={"Origin": TEST_ORIGIN},
        ).json()
        second_code = _extract_login_code(outbox)

        stale = client.post(
            "/api/v1/auth/login/totp",
            json={"challenge_token": first["challenge_token"], "code": first_code},
            headers={"Origin": TEST_ORIGIN},
        )
        assert stale.status_code == 401
        assert stale.json()["code"] == "invalid_totp_challenge"

        # 5 wrong guesses exhaust the second challenge.
        wrong = "111111" if second_code != "111111" else "222222"
        for _ in range(5):
            bad = client.post(
                "/api/v1/auth/login/totp",
                json={"challenge_token": second["challenge_token"], "code": wrong},
                headers={"Origin": TEST_ORIGIN},
            )
            assert bad.status_code == 401
            assert bad.json()["code"] == "invalid_totp_code"

        # Even the right code fails once the 5-attempt cap is hit.
        exhausted = client.post(
            "/api/v1/auth/login/totp",
            json={"challenge_token": second["challenge_token"], "code": second_code},
            headers={"Origin": TEST_ORIGIN},
        )
        assert exhausted.status_code == 401
        assert exhausted.json()["code"] == "invalid_totp_challenge"
    finally:
        get_settings.cache_clear()


def test_enrolling_totp_or_resetting_password_invalidates_pending_email_otp(
    client: TestClient, outbox: RecordingMailer, totp_key: str
) -> None:
    del totp_key
    register(client, KARI)
    verify_latest_email(client, email=KARI)

    # Mint an email OTP challenge from an unauthenticated client while another
    # session is still logged in on `client`.
    step1 = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    ).json()
    code1 = _extract_login_code(outbox)

    # Enrolling TOTP immediately invalidates the pending email OTP challenge.
    setup = write(client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
    assert setup.status_code == 200
    secret: str = setup.json()["secret"]
    confirm = write(
        client, "POST", "/api/v1/account/totp/confirm", json={"code": totp_code(secret)}
    )
    assert confirm.status_code == 200
    recovery_codes: list[str] = confirm.json()["recovery_codes"]

    blocked = client.post(
        "/api/v1/auth/login/totp",
        json={"challenge_token": step1["challenge_token"], "code": code1},
        headers={"Origin": TEST_ORIGIN},
    )
    assert blocked.status_code == 401
    assert blocked.json()["code"] == "invalid_totp_challenge"

    # Disable TOTP and test password-reset cleanup of a pending email OTP.
    assert (
        write(
            client,
            "POST",
            "/api/v1/account/totp/disable",
            json={"password": PASSWORD, "code": recovery_codes[0]},
        ).status_code
        == 204
    )
    write(client, "POST", "/api/v1/auth/logout")
    outbox.sent.clear()

    step2 = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    ).json()
    code2 = _extract_login_code(outbox)

    # Request and confirm a password reset -> old email OTP challenge is purged.
    reset_req = client.post(
        "/api/v1/auth/password/forgot",
        json={"email": KARI},
        headers={"Origin": TEST_ORIGIN},
    )
    assert reset_req.status_code == 202
    marker = "/nytt-passord/#token="
    reset_token = outbox.sent[-1].text.split(marker, maxsplit=1)[1].split()[0]
    reset_ok = client.post(
        "/api/v1/auth/password/reset",
        json={"token": reset_token, "new_password": "et-helt-nytt-langt-passord"},
        headers={"Origin": TEST_ORIGIN},
    )
    assert reset_ok.status_code == 204

    after_reset = client.post(
        "/api/v1/auth/login/totp",
        json={"challenge_token": step2["challenge_token"], "code": code2},
        headers={"Origin": TEST_ORIGIN},
    )
    assert after_reset.status_code == 401
    assert after_reset.json()["code"] == "invalid_totp_challenge"


def test_email_otp_anti_bombing_rate_limit(client: TestClient, outbox: RecordingMailer) -> None:
    register(client, KARI)
    verify_latest_email(client, email=KARI)
    write(client, "POST", "/api/v1/auth/logout")
    outbox.sent.clear()

    for _ in range(6):
        res = client.post(
            "/api/v1/auth/login",
            json={"email": KARI, "password": PASSWORD},
            headers={"Origin": TEST_ORIGIN},
        )
        assert res.status_code == 200, res.text
        assert res.json()["method"] == "email"

    assert len(outbox.sent) == 6
    limited = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert limited.status_code == 429
    assert limited.json()["code"] == "auth_rate_limited"
    assert "too many one-time email codes" in limited.json()["detail"].lower()
    assert len(outbox.sent) == 6


def test_email_otp_does_not_bypass_strict_company_2fa_policy(
    client: TestClient, outbox: RecordingMailer, database: sa.Engine
) -> None:
    """Email OTP protects login by default but does not satisfy require_2fa_all."""
    session = register(client, KARI)
    verify_latest_email(client, email=KARI)
    company = create_company(client, session["memberships"][0]["organization_id"])
    cid: int = company["id"]

    with database.begin() as conn:
        conn.execute(
            sa.insert(CompanySecurityPolicy).values(
                company_id=cid,
                require_2fa_all=True,
                require_2fa_accountants=False,
            )
        )

    write(client, "POST", "/api/v1/auth/logout")
    outbox.sent.clear()

    step1 = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    ).json()
    code = _extract_login_code(outbox)
    step2 = client.post(
        "/api/v1/auth/login/totp",
        json={"challenge_token": step1["challenge_token"], "code": code},
        headers={"Origin": TEST_ORIGIN},
    )
    assert step2.status_code == 200, step2.text

    # Strict company policy still blocks access without TOTP/Passkey/BankID.
    blocked = client.get(f"/api/v1/companies/{cid}/cashflow")
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "two_factor_required"


def test_alembic_email_otp_migration_upgrade_downgrade_roundtrip() -> None:
    """Revision e5f6a7b8c975 adds nullable email_code_hash, drops email challenges on downgrade."""
    load_all_core_models()
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    script = ScriptDirectory.from_config(config)
    revisions = list(reversed(list(script.walk_revisions())))
    target_rev = "e5f6a7b8c975"
    idx = next(i for i, r in enumerate(revisions) if r.revision == target_rev)
    before_revs = revisions[:idx]
    target_mod = revisions[idx].module
    after_revs = revisions[idx + 1 :]

    engine = sa.create_engine("sqlite://")
    try:
        # 1. Upgrade up to just before e5f6a7b8c975.
        with engine.begin() as conn:
            context = MigrationContext.configure(conn, opts={"target_metadata": Base.metadata})
            with Operations.context(context):
                for rev in before_revs:
                    rev.module.upgrade()

            cols_before = {c["name"] for c in sa.inspect(conn).get_columns("totp_login_challenge")}
            assert "email_code_hash" not in cols_before

            # Seed one user + one TOTP challenge row before upgrade.
            conn.execute(
                sa.text(
                    "INSERT INTO app_user (id, email, full_name, is_active, failed_login_attempts, "
                    "created_at) VALUES (1, 'kari@example.no', 'Kari', 1, 0, "
                    "'2026-12-26 10:00:00')"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO totp_login_challenge (id, user_id, token_hash, "
                    "issue_bearer_token, attempts, created_at, expires_at) "
                    "VALUES (1, 1, :th, 0, 0, '2026-12-26 10:00:00', '2026-12-26 10:05:00')"
                ),
                {"th": "a" * 64},
            )

        # 2. Upgrade to e5f6a7b8c975 and insert an email-OTP challenge row.
        with engine.begin() as conn:
            context = MigrationContext.configure(conn, opts={"target_metadata": Base.metadata})
            with Operations.context(context):
                target_mod.upgrade()

            cols_after = {
                c["name"]: c for c in sa.inspect(conn).get_columns("totp_login_challenge")
            }
            assert "email_code_hash" in cols_after
            assert cols_after["email_code_hash"]["nullable"] is True

            conn.execute(
                sa.text(
                    "INSERT INTO totp_login_challenge (id, user_id, token_hash, email_code_hash, "
                    "issue_bearer_token, attempts, created_at, expires_at) "
                    "VALUES (2, 1, :th, :eh, 0, 0, '2026-12-26 10:00:00', '2026-12-26 10:10:00')"
                ),
                {"th": "b" * 64, "eh": "c" * 64},
            )

        # 3. Downgrade removes the email-OTP row, keeps the TOTP row, drops the column.
        with engine.begin() as conn:
            context = MigrationContext.configure(conn, opts={"target_metadata": Base.metadata})
            with Operations.context(context):
                target_mod.downgrade()

            cols_down = {c["name"] for c in sa.inspect(conn).get_columns("totp_login_challenge")}
            assert "email_code_hash" not in cols_down
            remaining_ids = [
                row[0]
                for row in conn.execute(
                    sa.text("SELECT id FROM totp_login_challenge ORDER BY id")
                ).fetchall()
            ]
            assert remaining_ids == [1]

        # 4. Re-upgrade to head and verify exact parity with SQLAlchemy Base.metadata.
        with engine.begin() as conn:
            context = MigrationContext.configure(conn, opts={"target_metadata": Base.metadata})
            with Operations.context(context):
                target_mod.upgrade()
                for rev in after_revs:
                    rev.module.upgrade()
            head = script.get_heads()[0]
            conn.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
            conn.execute(
                sa.text("INSERT INTO alembic_version (version_num) VALUES (:head)"),
                {"head": head},
            )

        with engine.connect() as conn:
            drift = find_schema_drift(
                conn,
                Base.metadata,
                alembic_targets=[(BACKEND_ROOT, "alembic_version")],
            )
            assert drift.ok, drift.format_report()
    finally:
        engine.dispose()


def test_confirming_email_never_logs_user_out_and_next_login_with_otp_succeeds(
    client: TestClient, outbox: RecordingMailer
) -> None:
    """Confirming email keeps the signup session alive; next password login completes cleanly."""
    register(client, "ny@fjord-regnskap.no", full_name="Øystein Ås")
    assert client.get("/api/v1/auth/me").json()["user"]["email_verified"] is False

    verify_latest_email(client, email="ny@fjord-regnskap.no")
    # Confirming the address MUST NOT kick the user out.
    me_after = client.get("/api/v1/auth/me")
    assert me_after.status_code == 200
    assert me_after.json()["user"]["email_verified"] is True

    # Next sign-in (with padded challenge token and hyphenated code) works smoothly.
    write(client, "POST", "/api/v1/auth/logout")
    outbox.sent.clear()
    step1 = client.post(
        "/api/v1/auth/login",
        json={"email": "ny@fjord-regnskap.no", "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    )
    assert step1.status_code == 200
    token = step1.json()["challenge_token"]
    code = _extract_login_code(outbox)
    step2 = client.post(
        "/api/v1/auth/login/totp",
        json={"challenge_token": f"  {token}  ", "code": f"{code[:3]}-{code[3:]}"},
        headers={"Origin": TEST_ORIGIN},
    )
    assert step2.status_code == 200, step2.text
    assert step2.json()["user"]["email"] == "ny@fjord-regnskap.no"


def test_email_change_confirm_then_immediate_login_with_new_email_otp(
    client: TestClient, outbox: RecordingMailer
) -> None:
    """After changing & confirming a new email, immediate login sends OTP to the new address."""
    register(client, "gammel@fjord-regnskap.no", full_name="Kari Nordmann")
    outbox.sent.clear()

    req = write(
        client,
        "POST",
        "/api/v1/account/email-change/request",
        json={"new_email": "ny@fjord-regnskap.no", "password": PASSWORD},
    )
    assert req.status_code == 202, req.text
    assert len(outbox.sent) == 1
    assert outbox.sent[0].to == "ny@fjord-regnskap.no"
    match = re.search(r"#token=([A-Za-z0-9_-]+)", outbox.sent[0].text)
    assert match is not None

    confirm = client.post(
        "/api/v1/auth/email-change/confirm",
        json={"token": match.group(1)},
        headers={"Origin": TEST_ORIGIN},
    )
    assert confirm.status_code == 200, confirm.text
    assert confirm.json()["email"] == "ny@fjord-regnskap.no"
    assert client.get("/api/v1/auth/me").status_code == 401

    outbox.sent.clear()
    step1 = client.post(
        "/api/v1/auth/login",
        json={"email": "ny@fjord-regnskap.no", "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    )
    assert step1.status_code == 200, step1.text
    assert step1.json()["method"] == "email"
    assert outbox.only.to == "ny@fjord-regnskap.no"

    code = _extract_login_code(outbox)
    step2 = client.post(
        "/api/v1/auth/login/totp",
        json={"challenge_token": step1.json()["challenge_token"], "code": code},
        headers={"Origin": TEST_ORIGIN},
    )
    assert step2.status_code == 200, step2.text
    assert step2.json()["user"]["email"] == "ny@fjord-regnskap.no"


def test_realistic_first_hour_under_real_cloudflare_mailer_and_mail_guard_never_locks_out(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Signup verify + 6 multi-device logins in one hour pass real mail_guard and MIME checks."""
    captured: list[dict[str, Any]] = []

    def cf_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        captured.append(payload)
        return httpx.Response(
            200,
            json={
                "success": True,
                "errors": [],
                "result": {
                    "delivered": [],
                    "permanent_bounces": [],
                    "queued": payload["recipients"],
                },
            },
        )

    monkeypatch.setattr(
        mail_module,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(cf_handler)),
    )
    # Use default mail_max_per_recipient_per_hour (15) with real mail_guard active.
    cf_settings = Settings(
        mail_from="no-reply@myntos.no",
        mail_from_name="Myntos",
        smtp_host=None,
        cloudflare_account_id="acc123",
        cloudflare_email_token="tok-secret",
        mail_guard_enabled=True,
        mail_check_mx=False,
    )
    assert cf_settings.mail_max_per_recipient_per_hour >= 15
    cf_mailer = CloudflareMailer(cf_settings)

    app = cast(Any, client.app)
    previous_override = app.dependency_overrides.get(get_mailer)
    app.dependency_overrides[get_mailer] = lambda: cf_mailer
    try:
        email = "oystein@fjord-regnskap.no"
        register(client, email, full_name="Øystein Ås")
        # 1st email in this hour: signup verification mail.
        assert len(captured) == 1
        verify_msg = message_from_string(captured[0]["mime_message"], policy=email_policy_default)
        verify_body_part = verify_msg.get_body(preferencelist=("plain",))
        assert verify_body_part is not None
        verify_text = str(verify_body_part.get_content())
        tok_match = re.search(r"#token=([A-Za-z0-9_-]+)", verify_text)
        assert tok_match is not None
        verified = client.post(
            "/api/v1/auth/email/verify",
            json={"token": tok_match.group(1)},
            headers={"Origin": TEST_ORIGIN},
        )
        assert verified.status_code == 204
        write(client, "POST", "/api/v1/auth/logout")

        # 6 sequential logins across web, mobile, Ansattportal, Timelister in the same hour
        # (total 7 emails > old 5/hr cap) must ALL succeed with valid RFC 5322 MIME.
        for idx in range(6):
            step1 = client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": PASSWORD},
                headers={"Origin": TEST_ORIGIN},
            )
            assert step1.status_code == 200, f"login #{idx + 1} failed: {step1.text}"
            raw_mime = captured[-1]["mime_message"]
            parsed = message_from_string(raw_mime, policy=email_policy_default)
            assert parsed["Date"]
            assert parsed["Message-ID"]
            assert parsed["Reply-To"] is None
            plain_part = parsed.get_body(preferencelist=("plain",))
            assert plain_part is not None
            plain = str(plain_part.get_content())
            code_match = CODE_RE.search(plain)
            assert code_match is not None
            code = f"{code_match.group(1)}{code_match.group(2)}"

            step2 = client.post(
                "/api/v1/auth/login/totp",
                json={"challenge_token": step1.json()["challenge_token"], "code": code},
                headers={"Origin": TEST_ORIGIN},
            )
            assert step2.status_code == 200, f"totp #{idx + 1} failed: {step2.text}"
            write(client, "POST", "/api/v1/auth/logout")
    finally:
        if previous_override is not None:
            app.dependency_overrides[get_mailer] = previous_override
        else:
            app.dependency_overrides.pop(get_mailer, None)


def test_portal_origins_complete_email_otp_login_cleanly(
    client: TestClient,
    outbox: RecordingMailer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ansattportal and Timelister origins are allowed through both step 1 and step 2."""
    monkeypatch.setenv(
        "ALLOWED_PORTAL_ORIGINS",
        "https://ansatt.myntos.no,https://timelister.myntos.no",
    )
    get_settings.cache_clear()
    try:
        register(client, "ansatt@fjord-regnskap.no", full_name="Ansatt Bruker")
        verify_latest_email(client, email="ansatt@fjord-regnskap.no")
        write(client, "POST", "/api/v1/auth/logout")

        for portal_origin in ("https://ansatt.myntos.no", "https://timelister.myntos.no"):
            outbox.sent.clear()
            step1 = client.post(
                "/api/v1/auth/login",
                json={"email": "ansatt@fjord-regnskap.no", "password": PASSWORD},
                headers={"Origin": portal_origin},
            )
            assert step1.status_code == 200, f"{portal_origin} step1 failed: {step1.text}"
            assert step1.json()["method"] == "email"
            code = _extract_login_code(outbox)
            step2 = client.post(
                "/api/v1/auth/login/totp",
                json={"challenge_token": step1.json()["challenge_token"], "code": code},
                headers={"Origin": portal_origin},
            )
            assert step2.status_code == 200, f"{portal_origin} step2 failed: {step2.text}"
            client.post("/api/v1/auth/logout", headers={"Origin": portal_origin})
    finally:
        get_settings.cache_clear()
