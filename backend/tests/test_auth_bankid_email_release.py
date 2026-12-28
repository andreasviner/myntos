"""Unconfirmed BankID email release and self-service email replacement tests.

Split out of :mod:`tests.test_auth_bankid` so BankID email-release flows
(``POST /api/v1/auth/email/release`` and ``PUT /api/v1/account/email``) live in
a focused module while sharing the stub Idura broker fixtures.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from myntos.auth.tokens import hash_token
from myntos.core.clock import utc_now
from myntos.domain.identity import email_tokens
from myntos.domain.server_errors.recorder import RECORDER
from tests.conftest import (
    TEST_ORIGIN,
    RecordingMailer,
    agent_header,
    register,
    write,
)
from tests.test_auth_bankid import (
    KARI_BANKID,
    OLA_BANKID,
    StubBroker,
    _bankid,
    _google,
    _sign_up,
    _token_in,
    run,
    scalar,
)
from tests.test_auth_oidc import StubProvider

pytest_plugins = ["tests.test_auth_bankid"]


def test_unconfirmed_bankid_email_can_be_released_without_accessing_account(
    client: TestClient, broker: StubBroker, outbox: RecordingMailer, database: sa.Engine
) -> None:
    """Releasing a mistyped or squatted BankID address frees it without ID-veksling."""
    squatter = _sign_up(client, broker, OLA_BANKID, "kari@example.no")
    squatter_id = squatter["user"]["id"]
    squatter_org_id = squatter["memberships"][0]["organization_id"]
    verify_token = _token_in(outbox.only.text, "/bekreft-epost/")
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": squatter_org_id,
            "orgnr": "910000004",
            "name": "Ola BankID AS",
        },
    )
    assert company.status_code == 201, company.text
    company_id = company.json()["id"]

    # Password account alongside for zero-enumeration header/body comparison.
    other = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    register(other, "per@example.no")
    outbox.sent.clear()

    victim = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    answers = [
        write(victim, "POST", "/api/v1/auth/password/forgot", json={"email": email})
        for email in ("kari@example.no", "per@example.no", "ingen@x.no")
    ]
    assert {answer.status_code for answer in answers} == {202}
    assert {answer.content for answer in answers} == {b""}
    assert len({frozenset(answer.headers) for answer in answers}) == 1

    notice, _reset = outbox.sent
    assert notice.to == "kari@example.no"
    assert notice.subject == "Du logger inn på Myntos med BankID"
    # Never disclose the BankID holder's name to an unconfirmed inbox, and never
    # include a password-reset link.
    assert notice.text.startswith("Hei,\n")
    assert "Ola" not in notice.text
    assert notice.html is not None and "Ola" not in notice.html
    assert "/nytt-passord/" not in notice.text
    assert "https://app.example/logg-inn/" in notice.text
    assert "\u2014" not in notice.text and "\u2014" not in notice.html
    release_token = _token_in(notice.text, "/frigjor-epost/")
    assert f"/frigjor-epost/#token={release_token}" in notice.html

    purposes = scalar(
        database,
        "SELECT group_concat(purpose) FROM user_email_token "
        "WHERE user_id = :u AND purpose != 'verify_email'",
        u=squatter_id,
    )
    assert purposes == "release_unconfirmed_email"

    # Victim redeems the release link without a session; receives 204 and NO session.
    released = write(victim, "POST", "/api/v1/auth/email/release", json={"token": release_token})
    assert released.status_code == 204, released.text
    assert victim.get("/api/v1/auth/me").status_code == 401

    # Single-use: replay is refused, and the old confirmation link was retired too.
    replayed = write(victim, "POST", "/api/v1/auth/email/release", json={"token": release_token})
    assert replayed.status_code == 400
    assert replayed.json()["code"] == "invalid_email_token"
    stale_verify = write(victim, "POST", "/api/v1/auth/email/verify", json={"token": verify_token})
    assert stale_verify.status_code == 400
    assert stale_verify.json()["code"] == "invalid_email_token"

    # The BankID account survives completely intact with its books and placeholder email.
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200, me.text
    me_user = me.json()["user"]
    assert me_user["id"] == squatter_id
    assert me_user["email"].startswith(f"released-{squatter_id}-")
    assert me_user["email"].endswith("@released.invalid")
    assert me_user["email_verified"] is False
    assert me_user["email_released"] is True
    assert me_user["has_password"] is False
    assert me_user["providers"] == ["bankid"]
    # Member listings also tolerate the @released.invalid placeholder without 500.
    members = client.get(f"/api/v1/companies/{company_id}/members")
    assert members.status_code == 200, members.text
    assert members.json()[0]["email"] == me_user["email"]
    # Re-authenticating with BankID still signs into the exact same account and company.
    write(client, "POST", "/api/v1/auth/logout")
    assert _bankid(client, broker, OLA_BANKID).headers["location"] == "https://app.example/"
    assert client.get("/api/v1/auth/me").json()["user"]["id"] == squatter_id
    assert [c["id"] for c in client.get("/api/v1/companies").json()] == [company_id]

    # Victim can now register her own account with kari@example.no, isolated from Ola's books.
    kari = register(victim, "kari@example.no", full_name="Kari Ekte")
    assert kari["user"]["id"] != squatter_id
    assert kari["user"]["email"] == "kari@example.no"
    assert kari["user"]["email_released"] is False
    assert victim.get(f"/api/v1/companies/{company_id}").status_code == 404


def test_released_email_can_be_used_by_google_or_another_bankid(
    client: TestClient, broker: StubBroker, google: StubProvider, outbox: RecordingMailer
) -> None:
    """After release, the address is free for OAuth (Google) and BankID signups alike."""
    _sign_up(client, broker, OLA_BANKID, "kari@gmail.com")
    outbox.sent.clear()

    victim = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    write(victim, "POST", "/api/v1/auth/password/forgot", json={"email": "kari@gmail.com"})
    release_token = _token_in(outbox.only.text, "/frigjor-epost/")
    assert (
        write(
            victim, "POST", "/api/v1/auth/email/release", json={"token": release_token}
        ).status_code
        == 204
    )

    # Kari signs in with Google using her newly freed verified address.
    logged_in = _google(victim)
    assert logged_in.status_code == 303
    assert "error=" not in logged_in.headers["location"]
    kari_me = victim.get("/api/v1/auth/me").json()["user"]
    assert kari_me["email"] == "kari@gmail.com"
    assert kari_me["providers"] == ["google"]
    assert kari_me["email_verified"] is True
    assert kari_me["email_released"] is False

    # Also verify a second BankID signup can claim a released address.
    outbox.sent.clear()
    updated = write(
        client, "PUT", "/api/v1/account/email", json={"email": "kari.bankid@example.no"}
    )
    assert updated.status_code == 200
    outbox.sent.clear()
    second_victim = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    write(
        second_victim,
        "POST",
        "/api/v1/auth/password/forgot",
        json={"email": "kari.bankid@example.no"},
    )
    release_token_2 = _token_in(outbox.only.text, "/frigjor-epost/")
    assert (
        write(
            second_victim, "POST", "/api/v1/auth/email/release", json={"token": release_token_2}
        ).status_code
        == 204
    )
    kari_bankid = _sign_up(second_victim, broker, KARI_BANKID, "kari.bankid@example.no")
    assert kari_bankid["user"]["email"] == "kari.bankid@example.no"
    assert kari_bankid["user"]["providers"] == ["bankid"]


def test_release_link_guards_purpose_expiry_superseding_and_verified_email(
    client: TestClient,
    broker: StubBroker,
    outbox: RecordingMailer,
    database: sa.Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Release links honor purpose separation, superseding, expiry, and verified-email guards."""
    kari = _sign_up(client, broker, KARI_BANKID, "kari@example.no")
    kari_id = kari["user"]["id"]
    verify_token = _token_in(outbox.only.text, "/bekreft-epost/")
    outbox.sent.clear()

    # Cross-purpose refusal: verify_email and switch_to_password tokens cannot release an email.
    assert (
        write(
            client, "POST", "/api/v1/auth/email/release", json={"token": verify_token}
        ).status_code
        == 400
    )
    write(client, "POST", "/api/v1/account/switch-to-email")
    switch_token = _token_in(outbox.only.text, "/bytt-til-epost/")
    assert (
        write(
            client, "POST", "/api/v1/auth/email/release", json={"token": switch_token}
        ).status_code
        == 400
    )
    outbox.sent.clear()

    # Request two release links: the second supersedes the first.
    write(client, "POST", "/api/v1/auth/password/forgot", json={"email": "kari@example.no"})
    first_release = _token_in(outbox.sent[0].text, "/frigjor-epost/")
    write(client, "POST", "/api/v1/auth/password/forgot", json={"email": "kari@example.no"})
    second_release = _token_in(outbox.sent[1].text, "/frigjor-epost/")

    # Release token cannot reset password, confirm switch, or verify email.
    assert (
        write(
            client,
            "POST",
            "/api/v1/auth/password/reset",
            json={"token": second_release, "new_password": "et-helt-nytt-langt-passord"},
        ).status_code
        == 400
    )
    assert (
        write(
            client,
            "POST",
            "/api/v1/auth/switch-to-email/confirm",
            json={"token": second_release, "new_password": "et-helt-nytt-langt-passord"},
        ).status_code
        == 400
    )
    assert (
        write(
            client, "POST", "/api/v1/auth/email/verify", json={"token": second_release}
        ).status_code
        == 400
    )
    # Superseded first link is refused.
    assert (
        write(
            client, "POST", "/api/v1/auth/email/release", json={"token": first_release}
        ).status_code
        == 400
    )

    # Expiry: past password_reset_lifetime_minutes (30 min), the link is refused.
    future = utc_now() + timedelta(minutes=31)
    monkeypatch.setattr(email_tokens, "utc_now", lambda: future)
    assert (
        write(
            client, "POST", "/api/v1/auth/email/release", json={"token": second_release}
        ).status_code
        == 400
    )
    monkeypatch.undo()

    # Confirming the email retires the open release link and permanently blocks release.
    assert (
        write(client, "POST", "/api/v1/auth/email/verify", json={"token": verify_token}).status_code
        == 204
    )
    assert (
        write(
            client, "POST", "/api/v1/auth/email/release", json={"token": second_release}
        ).status_code
        == 400
    )
    assert client.get("/api/v1/auth/me").json()["user"]["email"] == "kari@example.no"

    # Even a forged live release_unconfirmed_email row for a verified BankID account
    # or a non-BankID account is refused and rolled back without consuming the row.
    now = utc_now()
    run(
        database,
        "INSERT INTO user_email_token (user_id, purpose, email, token_hash, created_at, "
        "expires_at) VALUES (:u, 'release_unconfirmed_email', 'kari@example.no', :h, :c, :e)",
        u=kari_id,
        h=hash_token("smuglet-frigjor-verified"),
        c=now,
        e=now + timedelta(minutes=30),
    )
    refused_verified = write(
        client, "POST", "/api/v1/auth/email/release", json={"token": "smuglet-frigjor-verified"}
    )
    assert refused_verified.status_code == 400
    assert refused_verified.json()["code"] == "invalid_email_token"
    assert (
        scalar(
            database,
            "SELECT consumed_at FROM user_email_token WHERE token_hash = :h",
            h=hash_token("smuglet-frigjor-verified"),
        )
        is None
    )

    pw_client = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    ola = register(pw_client, "ola@example.no")
    run(
        database,
        "INSERT INTO user_email_token (user_id, purpose, email, token_hash, created_at, "
        "expires_at) VALUES (:u, 'release_unconfirmed_email', 'ola@example.no', :h, :c, :e)",
        u=ola["user"]["id"],
        h=hash_token("smuglet-frigjor-password"),
        c=now,
        e=now + timedelta(minutes=30),
    )
    refused_pw = write(
        pw_client,
        "POST",
        "/api/v1/auth/email/release",
        json={"token": "smuglet-frigjor-password"},
    )
    assert refused_pw.status_code == 400
    assert refused_pw.json()["code"] == "invalid_email_token"
    assert pw_client.get("/api/v1/auth/me").json()["user"]["email"] == "ola@example.no"


def test_bankid_user_can_replace_released_or_unconfirmed_email(
    client: TestClient, broker: StubBroker, outbox: RecordingMailer
) -> None:
    """After release (or a typo), a BankID user sets a real address on /konto/ and verifies it."""
    # Another account holds an address so we can test duplicate refusal.
    other = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    other_session = register(other, "opptatt@example.no")
    other_company = write(
        other,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": other_session["memberships"][0]["organization_id"],
            "orgnr": "910000004",
            "name": "Agent Guard AS",
        },
    ).json()
    other_agent = agent_header(other, other_company["id"])

    # Agent keys are strictly refused on PUT /api/v1/account/email.
    agent_refused = other.put(
        "/api/v1/account/email",
        json={"email": "ny@example.no"},
        headers=other_agent,
    )
    assert agent_refused.status_code == 403
    assert agent_refused.json()["code"] == "not_for_agent_keys"

    # Non-BankID account with unconfirmed email is refused with 404 identity_not_found.
    non_bankid = write(other, "PUT", "/api/v1/account/email", json={"email": "ny@example.no"})
    assert non_bankid.status_code == 404
    assert non_bankid.json()["code"] == "identity_not_found"

    # Signed-out caller gets 401.
    anon = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    assert (
        write(anon, "PUT", "/api/v1/account/email", json={"email": "ny@example.no"}).status_code
        == 401
    )

    # Sign up with BankID, then release the unconfirmed email.
    _sign_up(client, broker, KARI_BANKID, "feil@example.no")
    outbox.sent.clear()
    write(anon, "POST", "/api/v1/auth/password/forgot", json={"email": "feil@example.no"})
    release_token = _token_in(outbox.only.text, "/frigjor-epost/")
    assert (
        write(anon, "POST", "/api/v1/auth/email/release", json={"token": release_token}).status_code
        == 204
    )
    outbox.sent.clear()

    # While on the @released.invalid placeholder, verification resend and switch-to-email refuse.
    resend_refused = write(client, "POST", "/api/v1/auth/email/verification")
    assert resend_refused.status_code == 409
    assert resend_refused.json()["code"] == "released_email_missing"
    switch_refused = write(client, "POST", "/api/v1/account/switch-to-email")
    assert switch_refused.status_code == 409
    assert switch_refused.json()["code"] == "released_email_missing"
    assert outbox.sent == []

    # Invalid emails (including .invalid) return localized 422 without polluting /drift/.
    RECORDER.take()
    for bad_addr in ("", "ikke-epost", "someone@released.invalid"):
        bad = write(client, "PUT", "/api/v1/account/email", json={"email": bad_addr})
        assert bad.status_code == 422
        assert bad.json()["code"] == "invalid_email"
    assert RECORDER.take() == []

    # Already-taken email returns 409 email_already_registered.
    taken = write(client, "PUT", "/api/v1/account/email", json={"email": "OPPTATT@example.no"})
    assert taken.status_code == 409
    assert taken.json()["code"] == "email_already_registered"

    # Setting a real address clears email_released and mails a fresh verification link.
    saved = write(client, "PUT", "/api/v1/account/email", json={"email": "  Kari.Ekte@Example.no "})
    assert saved.status_code == 200, saved.text
    saved_user = saved.json()
    assert saved_user["email"] == "kari.ekte@example.no"
    assert saved_user["email_verified"] is False
    assert saved_user["email_released"] is False
    assert saved_user["providers"] == ["bankid"]
    assert outbox.only.to == "kari.ekte@example.no"
    first_new_verify = _token_in(outbox.only.text, "/bekreft-epost/")
    outbox.sent.clear()

    # Submitting the exact same unconfirmed email is a no-op and sends no duplicate mail.
    same = write(client, "PUT", "/api/v1/account/email", json={"email": "kari.ekte@example.no"})
    assert same.status_code == 200
    assert outbox.sent == []

    # Updating an unconfirmed (not yet released) email retires the previous verification link.
    fixed = write(client, "PUT", "/api/v1/account/email", json={"email": "kari.riktig@example.no"})
    assert fixed.status_code == 200
    assert fixed.json()["email"] == "kari.riktig@example.no"
    second_new_verify = _token_in(outbox.only.text, "/bekreft-epost/")
    assert (
        write(
            client, "POST", "/api/v1/auth/email/verify", json={"token": first_new_verify}
        ).status_code
        == 400
    )

    # Confirming the new address works and locks out further unconfirmed email changes.
    assert (
        write(
            client, "POST", "/api/v1/auth/email/verify", json={"token": second_new_verify}
        ).status_code
        == 204
    )
    locked = write(client, "PUT", "/api/v1/account/email", json={"email": "tredje@example.no"})
    assert locked.status_code == 409
    assert locked.json()["code"] == "email_already_verified"


def test_update_unconfirmed_email_succeeds_without_mail_and_past_hourly_cap(
    client: TestClient, broker: StubBroker, outbox: RecordingMailer
) -> None:
    """Saving a corrected email never traps the user on a placeholder when mail is off or capped."""
    _sign_up(client, broker, KARI_BANKID, "en@example.no")  # mail #1
    assert (
        write(client, "PUT", "/api/v1/account/email", json={"email": "to@example.no"}).status_code
        == 200
    )  # mail #2
    assert (
        write(client, "PUT", "/api/v1/account/email", json={"email": "tre@example.no"}).status_code
        == 200
    )  # mail #3
    assert len(outbox.sent) == 3

    # Mail #4 exceeds the hourly cap (3/hr): address still updates cleanly, no 4th mail sent.
    fourth = write(client, "PUT", "/api/v1/account/email", json={"email": "fire@example.no"})
    assert fourth.status_code == 200
    assert fourth.json()["email"] == "fire@example.no"
    assert len(outbox.sent) == 3

    # Deployment without outgoing mail still updates cleanly.
    outbox.configured = False
    fifth = write(client, "PUT", "/api/v1/account/email", json={"email": "fem@example.no"})
    assert fifth.status_code == 200
    assert fifth.json()["email"] == "fem@example.no"
    assert len(outbox.sent) == 3


def test_erasing_bankid_account_after_email_release_works(
    client: TestClient, broker: StubBroker, outbox: RecordingMailer, database: sa.Engine
) -> None:
    """A BankID user on an @released.invalid placeholder can still delete their account cleanly."""
    _sign_up(client, broker, KARI_BANKID, "kari@example.no")
    outbox.sent.clear()
    anon = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    write(anon, "POST", "/api/v1/auth/password/forgot", json={"email": "kari@example.no"})
    release_token = _token_in(outbox.only.text, "/frigjor-epost/")
    assert (
        write(anon, "POST", "/api/v1/auth/email/release", json={"token": release_token}).status_code
        == 204
    )

    assert write(client, "POST", "/api/v1/account/erasure", json={}).status_code == 204
    assert scalar(database, "SELECT count(*) FROM app_user") == 0


def test_unconfirmed_bankid_release_and_account_email_errors_in_english(
    client: TestClient, broker: StubBroker, outbox: RecordingMailer
) -> None:
    """English Accept-Language delivers English release mail and English error details."""
    _sign_up(client, broker, OLA_BANKID, "ada@example.no")
    outbox.sent.clear()

    victim = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    forgot = write(
        victim,
        "POST",
        "/api/v1/auth/password/forgot",
        json={"email": "ada@example.no"},
        headers={"Accept-Language": "en"},
    )
    assert forgot.status_code == 202
    assert outbox.only.text.startswith("Hi,\n")
    assert "Release email address" in (outbox.only.html or "")
    release_token = _token_in(outbox.only.text, "/frigjor-epost/")
    assert (
        write(
            victim, "POST", "/api/v1/auth/email/release", json={"token": release_token}
        ).status_code
        == 204
    )

    missing_email = write(
        client,
        "POST",
        "/api/v1/auth/email/verification",
        headers={"Accept-Language": "en"},
    )
    assert missing_email.status_code == 409
    assert missing_email.json()["code"] == "released_email_missing"
    assert "does not have an email address yet" in missing_email.json()["detail"]

    # Non-BankID error in English on PUT /api/v1/account/email.
    pw_client = TestClient(cast(Any, client.app), base_url=TEST_ORIGIN)
    register(pw_client, "pw@example.no")
    non_bankid = write(
        pw_client,
        "PUT",
        "/api/v1/account/email",
        json={"email": "pw2@example.no"},
        headers={"Accept-Language": "en"},
    )
    assert non_bankid.status_code == 404
    assert non_bankid.json()["code"] == "identity_not_found"
    assert "Only BankID accounts" in non_bankid.json()["detail"]
