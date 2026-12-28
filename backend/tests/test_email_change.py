"""Tests for GAP-P2: self-service display name editing and verified email change.

Covers:
- ``PUT /api/v1/account/profile``: whitespace normalisation, length bounds,
  header-injection rejection, preserving ``Organization.name`` and erased-user
  tombstones, and agent-key closure.
- ``POST /api/v1/account/email-change/request``: email syntax & same-address
  validation, step-up re-authentication (password and 10-minute recent login
  for federated accounts), TOTP second-factor enforcement, anti-enumeration
  when the target email belongs to another account, hourly rate limiting,
  link superseding, bilingual + brand-aware emails without em dashes or stress
  accents, and graceful handling when mail is unconfigured.
- ``POST /api/v1/auth/email-change/confirm``: atomic single-use confirmation,
  ``email_verified_at`` stamping, revoking all active sessions, old-address
  security confirmation mail, preserving ``CompanyMembership``, OAuth
  ``UserIdentity`` (by ``provider_subject``), TOTP, and historical voucher
  audit attribution, race-condition conflict handling, expiry, and cross-purpose
  token isolation.
- Alembic migration ``b6c7d8e9f066`` upgrade and downgrade roundtrip on an
  isolated temporary SQLite database.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from myntos import ext
from myntos.auth.oidc import OidcProfile
from myntos.auth.totp import totp_code
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.security import origin_allowed_for_path
from myntos.db.base import Base
from myntos.domain.identity import email_tokens
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.account_mail import (
    email_change_confirm_mail,
    email_change_requested_alert_mail,
    email_changed_notice_mail,
)
from myntos.domain.identity.models import IdentityProvider
from tests.conftest import (
    PASSWORD,
    TEST_ORIGIN,
    RecordingMailer,
    agent_header,
    invite_to_company,
    login_with_password,
    register,
    verify_latest_email,
    write,
)
from tests.test_account_api import bearer, erase
from tests.test_cashflow_api import create_company, listing, record
from tests.test_totp_auth import _enable_totp

KARI = "kari@example.no"
KARI_NEW = "kari.ny@example.no"
OLA = "ola@example.no"
BACKEND_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def database(database_url: str) -> Iterator[sa.Engine]:
    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    yield engine
    engine.dispose()


@pytest.fixture
def totp_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("TOTP_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _scalar(database: sa.Engine, statement: str, **params: Any) -> Any:
    with database.connect() as connection:
        return connection.execute(sa.text(statement), params).scalar()


def _run(database: sa.Engine, statement: str, **params: Any) -> None:
    with database.begin() as connection:
        connection.execute(sa.text(statement), params)


def _token_in(text: str, page: str) -> str:
    marker = f"https://app.example{page}#token="
    assert marker in text, text
    return text.split(marker, maxsplit=1)[1].split(maxsplit=1)[0]


def _later(monkeypatch: pytest.MonkeyPatch, delta: timedelta) -> None:
    moment = utc_now() + delta
    monkeypatch.setattr(email_tokens, "utc_now", lambda: moment)


def _request_change(
    client: TestClient,
    new_email: str,
    *,
    password: str | None = PASSWORD,
    totp: str | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    body: dict[str, Any] = {"new_email": new_email}
    if password is not None:
        body["password"] = password
    if totp is not None:
        body["totp_code"] = totp
    extra: dict[str, Any] = {"headers": headers} if headers is not None else {}
    return write(
        client,
        "POST",
        "/api/v1/account/email-change/request",
        json=body,
        **extra,
    )


# --- Display name editing (PUT /api/v1/account/profile) -------------------------


def test_update_profile_trims_name_and_preserves_organization_and_tombstones(
    client: TestClient, database: sa.Engine
) -> None:
    session = register(client, KARI, full_name="Kari Nordmann")
    org_id = session["memberships"][0]["organization_id"]
    org_before = _scalar(database, "SELECT name FROM organization WHERE id = :o", o=org_id)
    placeholder_before = _scalar(
        database, "SELECT name_is_placeholder FROM organization WHERE id = :o", o=org_id
    )

    # Create a company + voucher, plus a separate erased user with a tombstone
    # whose historical attribution name must never be affected.
    company = create_company(client, org_id)
    assert (
        record(client, company["id"], type_code="salg_hoy_sats", gross_amount="1250.00").status_code
        == 201
    )

    other = TestClient(client.app, base_url=TEST_ORIGIN)
    other_session = register(other, OLA, full_name="Ola Slettet")
    other_company = create_company(
        other, other_session["memberships"][0]["organization_id"], orgnr="910000012"
    )
    assert (
        record(
            other, other_company["id"], type_code="salg_hoy_sats", gross_amount="500.00"
        ).status_code
        == 201
    )
    # Grant Kari owner access so Ola can erase himself and leave a tombstone.
    verify_latest_email(client, email=KARI)
    invite_token = invite_to_company(other, other_company["id"], email=KARI, role="owner")
    accept = write(client, "POST", "/api/v1/auth/invitations/accept", json={"token": invite_token})
    assert accept.status_code == 200, accept.text
    assert erase(other).status_code == 204
    tombstone_id = other_session["user"]["id"]
    assert _scalar(database, "SELECT full_name FROM app_user WHERE id = :u", u=tombstone_id) == (
        "Ola Slettet"
    )

    updated = write(
        client,
        "PUT",
        "/api/v1/account/profile",
        json={"full_name": "   Kari   Solberg   Nordmann  "},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["full_name"] == "Kari Solberg Nordmann"
    assert client.get("/api/v1/auth/me").json()["user"]["full_name"] == "Kari Solberg Nordmann"

    # Organization name and placeholder flag remain untouched.
    assert _scalar(database, "SELECT name FROM organization WHERE id = :o", o=org_id) == org_before
    assert (
        _scalar(database, "SELECT name_is_placeholder FROM organization WHERE id = :o", o=org_id)
        == placeholder_before
    )
    # Historical tombstone of the erased colleague remains untouched.
    assert _scalar(database, "SELECT full_name FROM app_user WHERE id = :u", u=tombstone_id) == (
        "Ola Slettet"
    )


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        "   ",
        "K",
        "A" * 121,
        "Kari\nNordmann",
        "Kari\r\nBcc: attacker@example.no",
        "Kari\x00Nordmann",
        "Kari\tNordmann",
    ],
)
def test_update_profile_rejects_invalid_and_header_injection_names(
    client: TestClient, bad_name: str
) -> None:
    register(client, KARI, full_name="Kari Nordmann")

    response = write(client, "PUT", "/api/v1/account/profile", json={"full_name": bad_name})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_full_name"
    assert client.get("/api/v1/auth/me").json()["user"]["full_name"] == "Kari Nordmann"


def test_profile_and_email_change_routes_are_closed_to_agent_keys_and_anon(
    client: TestClient,
) -> None:
    assert (
        write(client, "PUT", "/api/v1/account/profile", json={"full_name": "Kari"}).status_code
        == 401
    )
    assert _request_change(client, KARI_NEW).status_code == 401

    session = register(client, KARI, full_name="Kari Nordmann")
    company = create_company(client, session["memberships"][0]["organization_id"])
    headers = agent_header(client, company["id"], scopes=["read", "write", "post"])

    profile_res = write(
        client, "PUT", "/api/v1/account/profile", json={"full_name": "Kari Agent"}, headers=headers
    )
    assert profile_res.status_code == 403
    assert profile_res.json()["code"] == "not_for_agent_keys"

    change_res = _request_change(client, KARI_NEW, headers=headers)
    assert change_res.status_code == 403
    assert change_res.json()["code"] == "not_for_agent_keys"


# --- Email-change request validation, re-auth, TOTP, and anti-enumeration -------


def test_email_change_request_validates_syntax_and_rejects_same_email(
    client: TestClient, outbox: RecordingMailer, database: sa.Engine
) -> None:
    register(client, KARI)
    outbox.sent.clear()

    bad = _request_change(client, "not-an-email", password="wrong-password")
    assert bad.status_code == 422
    assert bad.json()["code"] == "invalid_email"

    reserved = _request_change(client, "user@released.invalid", password="wrong-password")
    assert reserved.status_code == 422
    assert reserved.json()["code"] == "invalid_email"

    same = _request_change(client, "  KARI@EXAMPLE.NO  ", password="wrong-password")
    assert same.status_code == 422
    assert same.json()["code"] == "invalid_email"

    # Typos and same-email checks ran before password verification, so zero
    # lockout attempts were recorded and no emails went out.
    assert (
        _scalar(database, "SELECT failed_login_attempts FROM app_user WHERE email = :e", e=KARI)
        == 0
    )
    assert outbox.sent == []


def test_email_change_request_enforces_reauthentication_for_password_and_federated_accounts(
    client: TestClient, outbox: RecordingMailer, database: sa.Engine
) -> None:
    register(client, KARI)
    verify_latest_email(client, email=KARI)
    outbox.sent.clear()

    # Password accounts must ALWAYS supply their password, even right after login.
    fresh_missing_pw = _request_change(client, KARI_NEW, password=None)
    assert fresh_missing_pw.status_code == 403
    assert fresh_missing_pw.json()["code"] == "reauthentication_required"
    assert (
        fresh_missing_pw.json()["detail"] == "skriv inn passordet ditt for å endre e-postadressen"
    )

    # Age the session past the 10-minute recent-login window.
    _run(database, "UPDATE user_session SET created_at = :t", t=utc_now() - timedelta(minutes=20))

    missing_pw = _request_change(client, KARI_NEW, password=None)
    assert missing_pw.status_code == 403
    assert missing_pw.json()["code"] == "reauthentication_required"

    wrong_pw = _request_change(client, KARI_NEW, password="feil-passord-her")
    assert wrong_pw.status_code == 403
    assert wrong_pw.json()["code"] == "reauthentication_failed"
    assert (
        _scalar(database, "SELECT failed_login_attempts FROM app_user WHERE email = :e", e=KARI)
        == 1
    )

    # Supplying the right password on a stale session succeeds (verified old email gets alert too).
    ok_pw = _request_change(client, KARI_NEW, password=PASSWORD)
    assert ok_pw.status_code == 202, ok_pw.text
    assert ok_pw.json() == {"email_sent": True}
    assert len(outbox.sent) == 2

    # Federated passwordless account: stale session rejected, fresh login accepted.
    outbox.sent.clear()
    _run(database, "UPDATE app_user SET password_hash = NULL WHERE email = :e", e=KARI)
    stale_fed = _request_change(client, "kari.fed@example.no", password=None)
    assert stale_fed.status_code == 403
    assert stale_fed.json()["code"] == "reauthentication_required"

    _run(database, "UPDATE user_session SET created_at = :t", t=utc_now())
    fresh_fed = _request_change(client, "kari.fed@example.no", password=None)
    assert fresh_fed.status_code == 202, fresh_fed.text
    assert fresh_fed.json() == {"email_sent": True}


def test_email_change_request_enforces_totp_when_enabled(
    client: TestClient,
    outbox: RecordingMailer,
    totp_key: str,
    database: sa.Engine,
) -> None:
    del totp_key
    register(client, KARI)
    secret, recovery_codes = _enable_totp(client)
    outbox.sent.clear()

    # Missing TOTP code is refused even on a fresh session with valid password.
    no_code = _request_change(client, KARI_NEW, password=PASSWORD, totp=None)
    assert no_code.status_code == 401
    assert no_code.json()["code"] == "invalid_totp_code"

    wrong_code = _request_change(client, KARI_NEW, password=PASSWORD, totp="000000")
    assert wrong_code.status_code == 401
    assert wrong_code.json()["code"] == "invalid_totp_code"
    assert outbox.sent == []

    # Valid recovery code succeeds (avoids colliding with the TOTP step just used in setup).
    ok = _request_change(client, KARI_NEW, password=PASSWORD, totp=recovery_codes[0])
    assert ok.status_code == 202, ok.text
    assert ok.json() == {"email_sent": True}

    confirm_mail = next(m for m in outbox.sent if m.to == KARI_NEW)
    token = _token_in(confirm_mail.text, "/bekreft-epostbytte/")
    confirmed = write(client, "POST", "/api/v1/auth/email-change/confirm", json={"token": token})
    assert confirmed.status_code == 200, confirmed.text

    # TOTP stays active after email change: password login returns step-2 challenge.
    login_step1 = write(
        client, "POST", "/api/v1/auth/login", json={"email": KARI_NEW, "password": PASSWORD}
    )
    assert login_step1.status_code == 200
    assert login_step1.json()["totp_required"] is True
    # Confirm TOTP secret is still present in DB.
    assert _scalar(database, "SELECT count(*) FROM user_totp WHERE confirmed_at IS NOT NULL") == 1
    assert totp_code(secret) is not None


def test_email_change_end_to_end_updates_email_revokes_sessions_and_preserves_records(
    client: TestClient, outbox: RecordingMailer, database: sa.Engine
) -> None:
    session = register(client, KARI, full_name="Kari Nordmann")
    user_id = session["user"]["id"]
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id)
    assert (
        record(client, company["id"], type_code="salg_hoy_sats", gross_amount="2500.00").status_code
        == 201
    )

    # Link a federated Google identity matched by provider_subject.
    _run(
        database,
        "INSERT INTO user_identity (user_id, provider, subject, email_at_provider, created_at) "
        "VALUES (:u, 'google', 'google-sub-123', :e, :now)",
        u=user_id,
        e=KARI,
        now=utc_now(),
    )

    # Verify Kari's initial address so this tests the verified-account flow,
    # including security alerts sent to the previously confirmed inbox.
    verify_latest_email(client, email=KARI)

    # Open a second active session (bearer) on another device.
    other_device = bearer(client, KARI)
    assert client.get("/api/v1/auth/me", headers=other_device).status_code == 200
    assert client.get("/api/v1/auth/me").json()["user"]["email_verified"] is True
    outbox.sent.clear()

    # Step 1: request email change.
    req = _request_change(client, KARI_NEW, password=PASSWORD)
    assert req.status_code == 202, req.text
    assert req.json() == {"email_sent": True}
    assert len(outbox.sent) == 2

    confirm_mail = next(m for m in outbox.sent if m.to == KARI_NEW)
    alert_mail = next(m for m in outbox.sent if m.to == KARI)
    token = _token_in(confirm_mail.text, "/bekreft-epostbytte/")
    assert "#token=" not in alert_mail.text
    assert "/konto/" in alert_mail.text

    # Step 2: confirm from an unauthenticated browser.
    outbox.sent.clear()
    stranger = TestClient(client.app, base_url=TEST_ORIGIN)
    confirmed = write(stranger, "POST", "/api/v1/auth/email-change/confirm", json={"token": token})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json() == {"email": KARI_NEW}

    # Unauthenticated caller did NOT receive a session.
    assert stranger.get("/api/v1/auth/me").status_code == 401
    # ALL previously active sessions are revoked immediately.
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/auth/me", headers=other_device).status_code == 401

    # Security confirmation sent to the OLD email address.
    done_mail = outbox.only
    assert done_mail.to == KARI
    assert "#token=" not in done_mail.text
    assert "kontakt@myntos.no" in done_mail.text

    # Old email can no longer sign in; new email signs in with existing password.
    assert (
        write(
            client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD}
        ).status_code
        == 401
    )
    new_login = login_with_password(client, KARI_NEW, PASSWORD)
    assert new_login.status_code == 200, new_login.text
    assert new_login.json()["user"]["email"] == KARI_NEW
    assert new_login.json()["user"]["email_verified"] is True

    # CompanyMembership, OAuth UserIdentity, and voucher audit attribution are preserved.
    assert (
        _scalar(
            database,
            "SELECT count(*) FROM company_membership WHERE user_id = :u AND company_id = :c",
            u=user_id,
            c=company["id"],
        )
        == 1
    )
    assert (
        _scalar(
            database,
            "SELECT subject FROM user_identity WHERE user_id = :u AND provider = 'google'",
            u=user_id,
        )
        == "google-sub-123"
    )
    assert _scalar(database, "SELECT created_by_user_id FROM gl_transaction") == user_id
    assert len(listing(client, company["id"])) == 1


def test_email_change_from_unverified_signup_typo_skips_old_address_mail(
    client: TestClient, outbox: RecordingMailer
) -> None:
    """Correcting an unverified signup typo must never email the mistyped address."""
    typo_email = "kari.feil@example.no"
    register(client, typo_email, full_name="Kari Nordmann")
    initial_verify_token = _token_in(outbox.only.text, "/bekreft-epost/")
    assert client.get("/api/v1/auth/me").json()["user"]["email_verified"] is False
    outbox.sent.clear()

    # Password is still required even on a brand-new session right after signup.
    assert _request_change(client, KARI_NEW, password=None).status_code == 403

    req = _request_change(client, KARI_NEW, password=PASSWORD)
    assert req.status_code == 202, req.text
    assert req.json() == {"email_sent": True}
    # Only the new address receives the confirmation link; the unverified typo
    # address receives no security alert.
    assert [m.to for m in outbox.sent] == [KARI_NEW]
    change_token = _token_in(outbox.only.text, "/bekreft-epostbytte/")

    outbox.sent.clear()
    confirmed = write(
        client, "POST", "/api/v1/auth/email-change/confirm", json={"token": change_token}
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json() == {"email": KARI_NEW}
    # Still zero emails sent to the unverified mistyped address after confirmation.
    assert outbox.sent == []

    # Previous sessions are revoked, the stale verify_email token is dead, and
    # the corrected address signs in as verified.
    assert client.get("/api/v1/auth/me").status_code == 401
    assert (
        write(
            client, "POST", "/api/v1/auth/email/verify", json={"token": initial_verify_token}
        ).status_code
        == 400
    )
    new_login = login_with_password(client, KARI_NEW, PASSWORD)
    assert new_login.status_code == 200, new_login.text
    assert new_login.json()["user"]["email"] == KARI_NEW
    assert new_login.json()["user"]["email_verified"] is True


def test_email_change_does_not_leak_or_mail_already_registered_email(
    client: TestClient, outbox: RecordingMailer, database: sa.Engine
) -> None:
    register(client, OLA, full_name="Ola Nordmann")
    kari_client = TestClient(client.app, base_url=TEST_ORIGIN)
    register(kari_client, KARI, full_name="Kari Nordmann")
    verify_latest_email(kari_client, email=KARI)
    outbox.sent.clear()

    # Kari (verified) asks to change to Ola's already-registered address.
    response = _request_change(kari_client, OLA, password=PASSWORD)
    assert response.status_code == 202, response.text
    assert response.json() == {"email_sent": True}

    # ZERO email reaches Ola; verified Kari gets the identical old-address alert.
    assert [m.to for m in outbox.sent] == [KARI]
    assert "#token=" not in outbox.sent[0].text
    assert OLA not in outbox.sent[0].text

    # Unverified account asking for Ola's address gets the same 202 and sends
    # zero emails to either Ola or the unverified address.
    unverified_client = TestClient(client.app, base_url=TEST_ORIGIN)
    register(unverified_client, "ubekreftet@example.no", full_name="Ubekreftet Bruker")
    outbox.sent.clear()
    unverified_res = _request_change(unverified_client, OLA, password=PASSWORD)
    assert unverified_res.status_code == 202, unverified_res.text
    assert unverified_res.json() == {"email_sent": True}
    assert outbox.sent == []

    # Stranger's email is NOT persisted in user_email_token.new_email, yet the
    # rate-limit sentinel rows count toward each caller's hourly cap.
    assert (
        _scalar(
            database,
            "SELECT count(*) FROM user_email_token WHERE new_email = :e",
            e=OLA,
        )
        == 0
    )
    assert (
        _scalar(
            database,
            "SELECT count(*) FROM user_email_token WHERE purpose = 'change_email' "
            "AND consumed_at IS NOT NULL",
        )
        == 2
    )


def test_email_change_race_condition_rejects_second_confirm_without_hijack(
    client: TestClient, outbox: RecordingMailer
) -> None:
    target = "deling@example.no"
    register(client, KARI, full_name="Kari Nordmann")
    ola_client = TestClient(client.app, base_url=TEST_ORIGIN)
    register(ola_client, OLA, full_name="Ola Nordmann")
    outbox.sent.clear()

    # Both Kari and Ola request the same unclaimed address before either confirms.
    assert _request_change(client, target, password=PASSWORD).status_code == 202
    kari_token = _token_in(
        next(m for m in outbox.sent if m.to == target).text, "/bekreft-epostbytte/"
    )
    outbox.sent.clear()

    assert _request_change(ola_client, target, password=PASSWORD).status_code == 202
    ola_token = _token_in(
        next(m for m in outbox.sent if m.to == target).text, "/bekreft-epostbytte/"
    )
    outbox.sent.clear()

    # Kari confirms first -> succeeds.
    first = write(client, "POST", "/api/v1/auth/email-change/confirm", json={"token": kari_token})
    assert first.status_code == 200, first.text
    assert first.json() == {"email": target}

    # Ola confirms second -> 409 conflict, Kari keeps the address, Ola keeps OLA.
    second = write(
        ola_client, "POST", "/api/v1/auth/email-change/confirm", json={"token": ola_token}
    )
    assert second.status_code == 409, second.text
    assert second.json()["code"] == "email_already_registered"
    assert ola_client.get("/api/v1/auth/me").json()["user"]["email"] == OLA


def test_email_change_token_is_single_use_expirable_superseded_and_purpose_bound(
    client: TestClient, outbox: RecordingMailer, monkeypatch: pytest.MonkeyPatch
) -> None:
    register(client, KARI)
    verify_token = _token_in(outbox.only.text, "/bekreft-epost/")
    outbox.sent.clear()

    # Cross-purpose: a verify_email token cannot confirm an email change.
    wrong_purpose = write(
        client, "POST", "/api/v1/auth/email-change/confirm", json={"token": verify_token}
    )
    assert wrong_purpose.status_code == 400
    assert wrong_purpose.json()["code"] == "invalid_email_token"

    # Superseding: a second request invalidates the first change token.
    assert _request_change(client, "first@example.no", password=PASSWORD).status_code == 202
    first_token = _token_in(
        next(m for m in outbox.sent if m.to == "first@example.no").text, "/bekreft-epostbytte/"
    )
    outbox.sent.clear()

    assert _request_change(client, "second@example.no", password=PASSWORD).status_code == 202
    second_token = _token_in(
        next(m for m in outbox.sent if m.to == "second@example.no").text, "/bekreft-epostbytte/"
    )
    # Cross-purpose: a change_email token cannot verify email or reset password.
    assert (
        write(client, "POST", "/api/v1/auth/email/verify", json={"token": second_token}).status_code
        == 400
    )
    assert (
        write(
            client,
            "POST",
            "/api/v1/auth/password/reset",
            json={"token": second_token, "new_password": "et-helt-nytt-langt-passord"},
        ).status_code
        == 400
    )
    # Superseded first token is rejected.
    assert (
        write(
            client, "POST", "/api/v1/auth/email-change/confirm", json={"token": first_token}
        ).status_code
        == 400
    )

    # Expiry: past 24 hours the second token is rejected.
    _later(monkeypatch, timedelta(hours=25))
    expired = write(
        client, "POST", "/api/v1/auth/email-change/confirm", json={"token": second_token}
    )
    assert expired.status_code == 400
    assert expired.json()["code"] == "invalid_email_token"

    # Mint a fresh one and verify single-use replay fails on second click.
    monkeypatch.setattr(email_tokens, "utc_now", utc_now)
    outbox.sent.clear()
    assert _request_change(client, KARI_NEW, password=PASSWORD).status_code == 202
    live_token = _token_in(
        next(m for m in outbox.sent if m.to == KARI_NEW).text, "/bekreft-epostbytte/"
    )
    assert (
        write(
            client, "POST", "/api/v1/auth/email-change/confirm", json={"token": live_token}
        ).status_code
        == 200
    )
    replay = write(client, "POST", "/api/v1/auth/email-change/confirm", json={"token": live_token})
    assert replay.status_code == 400
    assert replay.json()["code"] == "invalid_email_token"


def test_email_change_request_is_rate_limited_and_graceful_without_mail(
    client: TestClient, outbox: RecordingMailer
) -> None:
    register(client, KARI)
    outbox.sent.clear()

    # Unconfigured mail returns 202 with email_sent=False and sends nothing.
    outbox.configured = False
    unconfigured = _request_change(client, "one@example.no", password=PASSWORD)
    assert unconfigured.status_code == 202, unconfigured.text
    assert unconfigured.json() == {"email_sent": False}
    assert outbox.sent == []

    # Re-enable mail and hit the rolling-hour cap (3 requests/hour total).
    outbox.configured = True
    assert _request_change(client, "two@example.no", password=PASSWORD).status_code == 202
    assert _request_change(client, "three@example.no", password=PASSWORD).status_code == 202

    capped = _request_change(client, "four@example.no", password=PASSWORD)
    assert capped.status_code == 429, capped.text
    assert capped.json()["code"] == "account_mail_rate_limited"


def test_email_change_messages_are_bilingual_brand_aware_and_clean(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deadline = utc_now() + timedelta(hours=24)
    custom_brand = ext.BrandConfig(
        name="Nordlys",
        contact_email="hei@nordlys.example",
    )
    monkeypatch.setattr(ext, "brand", lambda: custom_brand)

    for lang in ("nb", "en"):
        msgs = (
            email_change_confirm_mail(
                to=KARI_NEW,
                full_name="Kari <b>Nordmann</b>",
                url="https://app.example/bekreft-epostbytte/#token=tok123",
                expires_at=deadline,
                language=lang,
            ),
            email_change_requested_alert_mail(
                to=KARI,
                full_name="Kari <b>Nordmann</b>",
                url="https://app.example/konto/",
                language=lang,
            ),
            email_changed_notice_mail(
                to=KARI,
                full_name="Kari <b>Nordmann</b>",
                url="https://app.example/logg-inn/",
                language=lang,
            ),
        )
        for msg in msgs:
            assert "Nordlys" in msg.subject
            assert "Nordlys" in msg.text
            assert "\u2014" not in msg.text
            assert "én" not in msg.text and "étt" not in msg.text
            assert msg.html is not None
            assert "<b>" not in msg.html
            assert 'src="http' not in msg.html
            assert "\u2014" not in msg.html
            assert "én" not in msg.html and "étt" not in msg.html
            assert msg.reply_to is None
        assert "#token=tok123" in msgs[0].text
        assert "hei@nordlys.example" in msgs[2].text


# --- Security regression tests: token cancellation, biometrics, portal isolation ---


def test_email_change_cancelled_by_password_change_reset_revoke_others_and_verify(
    client: TestClient, outbox: RecordingMailer, database: sa.Engine
) -> None:
    """Password change, password reset, revoke-others, and email verify kill pending links."""
    register(client, KARI, full_name="Kari Nordmann")
    initial_verify_token = _token_in(outbox.only.text, "/bekreft-epost/")
    outbox.sent.clear()

    # 1. Pre-planted change_email link is cancelled when real owner verifies inbox.
    assert _request_change(client, "attacker1@example.no", password=PASSWORD).status_code == 202
    t1 = _token_in(outbox.only.text, "/bekreft-epostbytte/")
    assert (
        write(
            client, "POST", "/api/v1/auth/email/verify", json={"token": initial_verify_token}
        ).status_code
        == 204
    )
    assert (
        write(client, "POST", "/api/v1/auth/email-change/confirm", json={"token": t1}).status_code
        == 400
    )
    assert (
        _scalar(database, "SELECT count(*) FROM user_email_token WHERE new_email IS NOT NULL") == 0
    )

    # 2. Password change cancels pending change_email links (matches the alert email advice).
    outbox.sent.clear()
    assert _request_change(client, "attacker2@example.no", password=PASSWORD).status_code == 202
    t2 = _token_in(
        next(m for m in outbox.sent if m.to == "attacker2@example.no").text,
        "/bekreft-epostbytte/",
    )
    new_pw = "nytt-sterkt-passord-2026"
    pw_res = write(
        client,
        "POST",
        "/api/v1/auth/password",
        json={"current_password": PASSWORD, "new_password": new_pw},
    )
    assert pw_res.status_code == 204, pw_res.text
    assert (
        write(client, "POST", "/api/v1/auth/email-change/confirm", json={"token": t2}).status_code
        == 400
    )
    assert (
        _scalar(database, "SELECT count(*) FROM user_email_token WHERE new_email IS NOT NULL") == 0
    )

    # 3. Logging out all other devices cancels pending change_email links too.
    outbox.sent.clear()
    assert _request_change(client, "attacker3@example.no", password=new_pw).status_code == 202
    t3 = _token_in(
        next(m for m in outbox.sent if m.to == "attacker3@example.no").text,
        "/bekreft-epostbytte/",
    )
    assert write(client, "POST", "/api/v1/account/sessions/revoke-others").status_code == 204
    assert (
        write(client, "POST", "/api/v1/auth/email-change/confirm", json={"token": t3}).status_code
        == 400
    )
    assert (
        _scalar(database, "SELECT count(*) FROM user_email_token WHERE new_email IS NOT NULL") == 0
    )

    # 4. Password reset cancels pending change_email links (separate user to stay under 3/hr cap).
    ola_client = TestClient(client.app, base_url=TEST_ORIGIN)
    register(ola_client, OLA, full_name="Ola Nordmann")
    verify_latest_email(ola_client, email=OLA)
    outbox.sent.clear()
    assert _request_change(ola_client, "attacker4@example.no", password=PASSWORD).status_code == 202
    t4 = _token_in(
        next(m for m in outbox.sent if m.to == "attacker4@example.no").text,
        "/bekreft-epostbytte/",
    )
    outbox.sent.clear()
    assert (
        write(ola_client, "POST", "/api/v1/auth/password/forgot", json={"email": OLA}).status_code
        == 202
    )
    reset_token = _token_in(outbox.only.text, "/nytt-passord/")
    assert (
        write(
            ola_client,
            "POST",
            "/api/v1/auth/password/reset",
            json={"token": reset_token, "new_password": "tredje-sterke-passord-2026"},
        ).status_code
        == 204
    )
    assert (
        write(
            ola_client, "POST", "/api/v1/auth/email-change/confirm", json={"token": t4}
        ).status_code
        == 400
    )
    assert (
        _scalar(database, "SELECT count(*) FROM user_email_token WHERE new_email IS NOT NULL") == 0
    )


def test_email_change_cancelled_when_unverified_account_reclaimed_by_oauth(
    client: TestClient, outbox: RecordingMailer, database: sa.Engine, database_url: str
) -> None:
    """A squatter's pre-planted email-change token dies if the real owner reclaims via OAuth."""
    import asyncio

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    register(client, OLA, full_name="Squatter")
    outbox.sent.clear()
    assert _request_change(client, "squatter@evil.example", password=PASSWORD).status_code == 202
    squatter_token = _token_in(outbox.only.text, "/bekreft-epostbytte/")

    async def _reclaim() -> None:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                reclaimed = await identity_service.sign_in_with_provider(
                    db,
                    IdentityProvider.GOOGLE,
                    OidcProfile(
                        subject="real-ola-google-sub",
                        email=OLA,
                        email_verified=True,
                        full_name="Ola Nordmann",
                    ),
                )
                assert reclaimed.reclaimed is True
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(_reclaim())

    assert (
        write(
            client, "POST", "/api/v1/auth/email-change/confirm", json={"token": squatter_token}
        ).status_code
        == 400
    )
    assert (
        _scalar(database, "SELECT count(*) FROM user_email_token WHERE new_email IS NOT NULL") == 0
    )


def test_email_change_confirm_revokes_biometric_devices_and_scrubs_new_email(
    client: TestClient, outbox: RecordingMailer, database: sa.Engine
) -> None:
    """Confirming an email change revokes mobile biometric keys and scrubs ``new_email``."""
    session = register(client, KARI, full_name="Kari Nordmann")
    user_id = session["user"]["id"]
    now = utc_now()
    _run(
        database,
        "INSERT INTO biometric_device "
        "(user_id, key_id_hash, device_name, platform, public_key_spki, "
        "public_key_fingerprint, created_at) "
        "VALUES (:u, :kh, 'iPhone 16', 'ios', "
        "'MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE', :fp, :now)",
        u=user_id,
        kh="a" * 64,
        fp="b" * 64,
        now=now,
    )
    outbox.sent.clear()

    assert _request_change(client, KARI_NEW, password=PASSWORD).status_code == 202
    token = _token_in(outbox.only.text, "/bekreft-epostbytte/")

    confirmed = write(client, "POST", "/api/v1/auth/email-change/confirm", json={"token": token})
    assert confirmed.status_code == 200, confirmed.text
    assert (
        _scalar(
            database,
            "SELECT count(*) FROM biometric_device WHERE user_id = :u AND revoked_at IS NULL",
            u=user_id,
        )
        == 0
    )
    assert (
        _scalar(database, "SELECT count(*) FROM user_email_token WHERE new_email IS NOT NULL") == 0
    )


def test_email_change_endpoints_blocked_from_portal_origins() -> None:
    """Separated employee/timesheets portals cannot call profile or email-change endpoints."""
    cfg = Settings(
        frontend_base_url="https://myntos.no",
        ansatt_base_url="https://ansatt.myntos.no",
        timelister_base_url="https://timelister.myntos.no",
        cors_origins=["https://myntos.no"],
    )
    paths = (
        "/api/v1/account/profile",
        "/api/v1/account/email-change/request",
        "/api/v1/auth/email-change/confirm",
    )
    for path in paths:
        assert origin_allowed_for_path("https://myntos.no", path, cfg, method="POST")
        assert not origin_allowed_for_path("https://ansatt.myntos.no", path, cfg, method="POST")
        assert not origin_allowed_for_path("https://timelister.myntos.no", path, cfg, method="POST")


# --- Alembic migration b6c7d8e9f066 upgrade & downgrade -------------------------


def _stage_migration_chain(tmp_path: Path, target_revision: str) -> Path:
    """Create a temporary Alembic script_location up to ``target_revision``.

    Runs the real ``migrations/env.py`` and every ancestor migration cleanly
    without tripping on unrelated future revisions if another branch is mid-edit.
    """
    src_root = BACKEND_ROOT / "migrations"
    rev_re = re.compile(r'^revision(?:\s*:\s*[^=]+)?\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)
    down_re = re.compile(
        r'^down_revision(?:\s*:\s*[^=]+)?\s*=\s*(?:["\']([^"\']+)["\']|None)', re.MULTILINE
    )
    by_rev: dict[str, tuple[Path, str | None]] = {}
    for path in (src_root / "versions").glob("*.py"):
        if path.name == "__init__.py":
            continue
        text = path.read_text(encoding="utf-8")
        rev_match = rev_re.search(text)
        if not rev_match:
            continue
        down_match = down_re.search(text)
        down_rev = down_match.group(1) if down_match else None
        by_rev[rev_match.group(1)] = (path, down_rev)

    staged = tmp_path / "alembic_staged"
    staged_versions = staged / "versions"
    staged_versions.mkdir(parents=True)
    (staged / "env.py").symlink_to(src_root / "env.py")

    cursor: str | None = target_revision
    while cursor is not None:
        path, down_rev = by_rev[cursor]
        (staged_versions / path.name).symlink_to(path)
        cursor = down_rev
    return staged


def test_migration_b6c7d8e9f066_upgrade_and_downgrade_on_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged_migrations = _stage_migration_chain(tmp_path, "b6c7d8e9f066")
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(staged_migrations))

    db_path = tmp_path / "email_change_migration.db"
    async_url = f"sqlite+aiosqlite:///{db_path}"
    sync_url = f"sqlite:///{db_path}"

    monkeypatch.setenv("DATABASE_URL", async_url)
    get_settings.cache_clear()
    try:
        command.upgrade(cfg, "b6c7d8e9f066")

        engine = sa.create_engine(sync_url)
        try:
            with engine.connect() as conn:
                inspector = sa.inspect(conn)
                cols = {c["name"]: c for c in inspector.get_columns("user_email_token")}
                assert "new_email" in cols
                assert cols["new_email"]["nullable"] is True
                idx_names = {ix["name"] for ix in inspector.get_indexes("user_email_token")}
                assert "ix_user_email_token_user_purpose" in idx_names
                checks = {
                    ck["name"]: ck["sqltext"]
                    for ck in inspector.get_check_constraints("user_email_token")
                }
                assert "ck_user_email_token_purpose_valid" in checks
                assert "change_email" in str(checks["ck_user_email_token_purpose_valid"])
                # Verify CHECK constraints on user_email_token match Base.metadata.create_all().
                ref_engine = sa.create_engine("sqlite://")
                try:
                    Base.metadata.create_all(ref_engine)
                    with ref_engine.connect() as ref_conn:
                        ref_checks = {
                            ck["name"]: ck["sqltext"]
                            for ck in sa.inspect(ref_conn).get_check_constraints("user_email_token")
                        }
                    assert checks == ref_checks
                finally:
                    ref_engine.dispose()

            with engine.begin() as conn:
                conn.execute(sa.text("PRAGMA foreign_keys = OFF"))
                conn.execute(
                    sa.text(
                        "INSERT INTO user_email_token ("
                        "id, user_id, purpose, email, new_email, token_hash, created_at, expires_at"
                        ") VALUES ("
                        "1, 1, 'change_email', 'old@example.no', 'new@example.no', "
                        "'a' || hex(zeroblob(31)), '2026-12-24 10:00:00', '2026-12-25 10:00:00'"
                        ")"
                    )
                )
                with pytest.raises(IntegrityError):
                    conn.execute(
                        sa.text(
                            "INSERT INTO user_email_token ("
                            "id, user_id, purpose, email, token_hash, created_at, expires_at"
                            ") VALUES ("
                            "2, 1, 'invalid_purpose', 'old@example.no', "
                            "'b' || hex(zeroblob(31)), '2026-12-24 10:00:00', '2026-12-25 10:00:00'"
                            ")"
                        )
                    )
        finally:
            engine.dispose()

        # Downgrade to a5b6c7d8e965 removes change_email rows, new_email, and purpose_valid.
        command.downgrade(cfg, "a5b6c7d8e965")

        engine = sa.create_engine(sync_url)
        try:
            with engine.connect() as conn:
                inspector = sa.inspect(conn)
                col_names = {c["name"] for c in inspector.get_columns("user_email_token")}
                assert "new_email" not in col_names
                idx_names = {ix["name"] for ix in inspector.get_indexes("user_email_token")}
                assert "ix_user_email_token_user_purpose" in idx_names
                check_names = {
                    ck["name"] for ck in inspector.get_check_constraints("user_email_token")
                }
                assert "ck_user_email_token_purpose_valid" not in check_names
        finally:
            engine.dispose()

        # Re-upgrade cleanly back to b6c7d8e9f066.
        command.upgrade(cfg, "b6c7d8e9f066")
    finally:
        get_settings.cache_clear()
