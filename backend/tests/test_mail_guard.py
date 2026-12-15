"""Tests for outbound mail reputation guard, auth/invite rate limits, and Turnstile."""

from __future__ import annotations

import logging
from typing import Any

import dns.resolver
import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.core import doc_mail, mail_guard, turnstile
from myntos.core import mail as mail_module
from myntos.core.config import Settings, get_settings
from myntos.core.mail import CloudflareMailer, Mail, SmtpMailer
from tests.conftest import (
    PASSWORD,
    TEST_ORIGIN,
    RecordingMailer,
    register,
    verify_latest_email,
    write,
)


def _cf_settings(**overrides: Any) -> Settings:
    fields: dict[str, Any] = {
        "mail_from": "no-reply@myntos.no",
        "mail_from_name": "Myntos",
        "smtp_host": None,
        "cloudflare_account_id": "acc123",
        "cloudflare_email_token": "tok-secret",
        "mail_guard_enabled": True,
        "mail_check_mx": False,
    }
    fields.update(overrides)
    return Settings(**fields)


def _ok_cf_response(recipient: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "success": True,
            "errors": [],
            "result": {"delivered": [], "permanent_bounces": [], "queued": [recipient]},
        },
    )


# --- 1. Outbound mail guard: reserved domains, MX, suppression, caps ---------


@pytest.mark.parametrize(
    "address",
    [
        "audit@example.no",
        "user@sub.example.no",
        "someone@example.com",
        "someone@example.org",
        "someone@example.net",
        "tester@app.test",
        "nobody@domain.invalid",
        "root@localhost",
        "dev@service.local",
        "eksempel@eksempel.no",
        "qa@test.no",
        "user@127.0.0.1",
        "user@[127.0.0.1]",
    ],
)
async def test_cloudflare_mailer_blocks_reserved_and_placeholder_domains_before_network(
    monkeypatch: pytest.MonkeyPatch,
    address: str,
) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _ok_cf_response(address)

    monkeypatch.setattr(
        mail_module, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    mailer = CloudflareMailer(_cf_settings())
    delivery = await mailer.send(Mail(to=address, subject="Bekreft e-post", text="Hei"))

    assert delivery.sent is False
    assert delivery.error is not None
    assert (
        "reserved" in delivery.error
        or "placeholder" in delivery.error
        or "invalid" in delivery.error
    )
    assert mail_guard.non_deliverable_reason(address) is not None
    assert calls == []


async def test_smtp_mailer_blocks_placeholder_domain_before_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    def fail_deliver(_self: SmtpMailer, _msg: Any) -> None:
        nonlocal called
        called = True
        raise AssertionError("SMTP socket should never open for example.no")

    monkeypatch.setattr(SmtpMailer, "_deliver", fail_deliver)
    mailer = SmtpMailer(
        Settings(
            mail_from="no-reply@myntos.no",
            smtp_host="smtp.fjord.no",
            mail_guard_enabled=True,
            mail_check_mx=False,
        )
    )
    delivery = await mailer.send(Mail(to="audit@example.no", subject="Bekreft", text="Hei"))
    assert delivery.sent is False
    assert called is False


async def test_mx_check_rejects_nxdomain_and_null_mx_but_fails_open_on_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeRecord:
        def __init__(self, preference: int, exchange: str) -> None:
            self.preference = preference
            self.exchange = exchange

    class _FakeResolver:
        def __init__(self, behavior: str) -> None:
            self._behavior = behavior
            self.lifetime = 2.0
            self.timeout = 2.0

        async def resolve(self, _domain: str, rdtype: str) -> list[Any]:
            if self._behavior == "nxdomain":
                raise dns.resolver.NXDOMAIN
            if self._behavior == "null_mx" and rdtype == "MX":
                return [_FakeRecord(0, ".")]
            if self._behavior == "timeout":
                raise dns.resolver.LifetimeTimeout
            if self._behavior == "valid_mx" and rdtype == "MX":
                return [_FakeRecord(10, "mx.fjord.no.")]
            raise dns.resolver.NoAnswer

    # NXDOMAIN -> blocked
    monkeypatch.setattr(dns.asyncresolver, "Resolver", lambda: _FakeResolver("nxdomain"))
    assert await mail_guard.check_domain_deliverable("does-not-exist-xyz.no") is False

    # RFC 7505 Null MX (0 .) -> blocked
    mail_guard.reset_mail_guard()
    monkeypatch.setattr(dns.asyncresolver, "Resolver", lambda: _FakeResolver("null_mx"))
    assert await mail_guard.check_domain_deliverable("no-mail-accepted.no") is False

    # Transient DNS timeout -> fails open so legitimate mail is never dropped
    mail_guard.reset_mail_guard()
    monkeypatch.setattr(dns.asyncresolver, "Resolver", lambda: _FakeResolver("timeout"))
    assert await mail_guard.check_domain_deliverable("slow-dns-domain.no") is True

    # Valid MX -> allowed
    mail_guard.reset_mail_guard()
    monkeypatch.setattr(dns.asyncresolver, "Resolver", lambda: _FakeResolver("valid_mx"))
    assert await mail_guard.check_domain_deliverable("fjord-regnskap.no") is True


async def test_bounce_suppression_remembers_permanent_bounce_and_skips_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "success": True,
                "errors": [],
                "result": {
                    "delivered": [],
                    "permanent_bounces": ["dead@fjord-regnskap.no"],
                    "queued": [],
                },
            },
        )

    monkeypatch.setattr(
        mail_module, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    mailer = CloudflareMailer(_cf_settings(mail_duplicate_cooldown_seconds=0))

    first = await mailer.send(
        Mail(to="dead@fjord-regnskap.no", subject="Bekreft e-post", text="Hei")
    )
    assert first.sent is False
    assert calls == 1
    assert mail_guard.is_recipient_suppressed("dead@fjord-regnskap.no") is True

    # Second send (even with a different subject) stops at the local hash cache.
    second = await mailer.send(
        Mail(to="DEAD@fjord-regnskap.no", subject="Nytt passord", text="Hei")
    )
    assert second.sent is False
    assert second.error is not None and "suppressed" in second.error
    assert calls == 1


async def test_duplicate_cooldown_and_per_recipient_cap_and_global_circuit_breaker(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _ok_cf_response("kari@fjord-regnskap.no")

    monkeypatch.setattr(
        mail_module, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    mailer = CloudflareMailer(
        _cf_settings(
            mail_duplicate_cooldown_seconds=60,
            mail_max_per_recipient_per_hour=2,
            mail_global_max_per_minute=3,
        )
    )

    # First send succeeds; immediate duplicate subject is throttled.
    r1 = await mailer.send(Mail(to="kari@fjord-regnskap.no", subject="Bekreft e-post", text="1"))
    r2 = await mailer.send(Mail(to="kari@fjord-regnskap.no", subject="Bekreft e-post", text="2"))
    assert r1.sent is True
    assert r2.sent is False
    assert r2.error is not None and "duplicate" in r2.error
    assert calls == 1

    # Different subject to same recipient uses slot 2 of 2; slot 3 hits per-recipient cap.
    r3 = await mailer.send(Mail(to="kari@fjord-regnskap.no", subject="Nytt passord", text="3"))
    r4 = await mailer.send(Mail(to="kari@fjord-regnskap.no", subject="Invitasjon", text="4"))
    assert r3.sent is True
    assert r4.sent is False
    assert r4.error is not None and "per-recipient" in r4.error
    assert calls == 2

    # Different recipient uses global slot 3 of 3; next recipient trips global circuit breaker.
    r5 = await mailer.send(Mail(to="ola@fjord-regnskap.no", subject="Bekreft e-post", text="5"))
    assert r5.sent is True
    assert calls == 3

    with caplog.at_level(logging.ERROR, logger="myntos.core.mail_guard"):
        r6 = await mailer.send(Mail(to="per@fjord-regnskap.no", subject="Bekreft e-post", text="6"))
        r7 = await mailer.send(
            Mail(to="lise@fjord-regnskap.no", subject="Bekreft e-post", text="7")
        )
    assert r6.sent is False and r6.error is not None and "circuit breaker" in r6.error
    assert r7.sent is False
    assert calls == 3
    # Breaker logs ERROR at most once per quiet interval, never embedding recipient emails.
    breaker_errors = [rec for rec in caplog.records if rec.levelno == logging.ERROR]
    assert len(breaker_errors) == 1
    assert "per@fjord-regnskap.no" not in caplog.text


def test_doc_mail_refuses_reserved_domain_before_opening_smtp() -> None:
    settings = doc_mail.EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.eea.fjord.no",
        eea_doc_mail_smtp_from="faktura@fjord-regnskap.no",
    )
    msg = doc_mail.build_document_mime_message(
        sender_email="faktura@fjord-regnskap.no",
        sender_name="Fjord AS",
        recipient_email="audit@example.no",
        subject="Faktura 2026-0001",
        text_body="Vedlagt faktura.",
    )
    with pytest.raises(RuntimeError, match="reserved or placeholder"):
        doc_mail._deliver_smtp(msg, settings)


# --- 2. Endpoint rate limits (register, forgot-password, verification, invites) ---


def test_register_per_ip_rate_limit_returns_429_and_localized_detail(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AUTH_REGISTER_MAX_PER_IP_PER_HOUR", "2")
    get_settings.cache_clear()

    for idx in range(2):
        res = client.post(
            "/api/v1/auth/register",
            json={
                "email": f"u{idx}@fjord-regnskap.no",
                "password": PASSWORD,
                "full_name": f"Bruker {idx}",
            },
            headers={"Origin": TEST_ORIGIN},
        )
        assert res.status_code == 201, res.text

    blocked_nb = client.post(
        "/api/v1/auth/register",
        json={
            "email": "u2@fjord-regnskap.no",
            "password": PASSWORD,
            "full_name": "Bruker 2",
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert blocked_nb.status_code == 429
    assert blocked_nb.json()["code"] == "auth_rate_limited"
    assert "Retry-After" in blocked_nb.headers

    blocked_en = client.post(
        "/api/v1/auth/register",
        json={
            "email": "u3@fjord-regnskap.no",
            "password": PASSWORD,
            "full_name": "User 3",
        },
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert blocked_en.status_code == 429
    assert blocked_en.json()["code"] == "auth_rate_limited"
    assert "Too many requests" in blocked_en.json()["detail"]


def test_forgot_password_per_ip_rate_limit(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AUTH_PASSWORD_RESET_MAX_PER_IP_PER_HOUR", "2")
    get_settings.cache_clear()

    for idx in range(2):
        res = client.post(
            "/api/v1/auth/password/forgot",
            json={"email": f"ghost{idx}@fjord-regnskap.no"},
            headers={"Origin": TEST_ORIGIN},
        )
        assert res.status_code == 202

    blocked = client.post(
        "/api/v1/auth/password/forgot",
        json={"email": "ghost2@fjord-regnskap.no"},
        headers={"Origin": TEST_ORIGIN},
    )
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "auth_rate_limited"
    assert "Retry-After" in blocked.headers


def test_verification_resend_enforces_cooldown(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EMAIL_VERIFICATION_COOLDOWN_SECONDS", "60")
    get_settings.cache_clear()

    # Registration already issued the first verification token at t=0.
    register(client, email="cooldown@fjord-regnskap.no")
    res = write(client, "POST", "/api/v1/auth/email/verification")
    assert res.status_code == 429
    assert res.json()["code"] == "account_mail_rate_limited"
    assert "Retry-After" in res.headers


def test_invitation_rate_limit_caps_unverified_accounts_tighter_than_verified(
    client: TestClient,
    outbox: RecordingMailer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INVITATION_UNVERIFIED_MAX_PER_HOUR", "2")
    monkeypatch.setenv("INVITATION_MAX_PER_USER_PER_HOUR", "5")
    monkeypatch.setenv("INVITATION_MAX_PER_COMPANY_PER_HOUR", "5")
    get_settings.cache_clear()

    session = register(client, email="inviter@fjord-regnskap.no")
    org_id = session["memberships"][0]["organization_id"]
    comp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "Fjord Regnskap AS",
            "first_financial_year": 2026,
            "vat_registered": True,
            "organisation_form": "AS",
        },
    )
    assert comp.status_code == 201, comp.text
    cid = comp.json()["id"]

    # Unverified account can send at most 2 invitations per hour.
    for idx in range(2):
        r = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/invitations",
            json={"email": f"colleague{idx}@fjord-regnskap.no", "role": "viewer"},
        )
        assert r.status_code == 201, r.text

    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "colleague2@fjord-regnskap.no", "role": "viewer"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "invitation_rate_limited"
    assert "bekreft e-postadressen" in blocked.json()["detail"].lower()

    # Once verified, the higher verified limit (5) applies immediately.
    verify_latest_email(client, email="inviter@fjord-regnskap.no")
    after_verify = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "colleague3@fjord-regnskap.no", "role": "viewer"},
    )
    assert after_verify.status_code == 201, after_verify.text
    assert len(outbox.sent) >= 4


# --- 3. Optional Cloudflare Turnstile integration ----------------------------


def test_turnstile_inactive_by_default_and_enforced_when_configured(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Unconfigured by default -> providers returns turnstile_site_key=None.
    prov_off = client.get("/api/v1/auth/providers").json()
    assert prov_off["turnstile_site_key"] is None

    # Turn on Turnstile.
    monkeypatch.setenv("TURNSTILE_SITE_KEY", "0x4AAAAAABBBCCC")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "0x4SECRETKEY")
    get_settings.cache_clear()

    prov_on = client.get("/api/v1/auth/providers").json()
    assert prov_on["turnstile_site_key"] == "0x4AAAAAABBBCCC"

    # Missing token is refused with 400 turnstile_verification without contacting Cloudflare.
    no_tok = client.post(
        "/api/v1/auth/register",
        json={
            "email": "bot@fjord-regnskap.no",
            "password": PASSWORD,
            "full_name": "Bot",
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert no_tok.status_code == 400
    assert no_tok.json()["code"] == "turnstile_verification"

    # Rejected token -> 400.
    def reject_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"success": False, "error-codes": ["invalid-input-response"]}
        )

    monkeypatch.setattr(
        turnstile,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(reject_handler)),
    )
    bad_tok = client.post(
        "/api/v1/auth/password/forgot",
        json={"email": "someone@fjord-regnskap.no", "turnstile_token": "bad-token"},
        headers={"Origin": TEST_ORIGIN},
    )
    assert bad_tok.status_code == 400
    assert bad_tok.json()["code"] == "turnstile_verification"

    # Accepted token -> succeeds.
    def ok_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True})

    monkeypatch.setattr(
        turnstile, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(ok_handler))
    )
    good_reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "human@fjord-regnskap.no",
            "password": PASSWORD,
            "full_name": "Ekte Bruker",
            "turnstile_token": "valid-turnstile-token",
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert good_reg.status_code == 201, good_reg.text

    # Cloudflare 503 outage -> fails open so users aren't locked out of password reset.
    def outage_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="edge unavailable")

    monkeypatch.setattr(
        turnstile,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(outage_handler)),
    )
    outage_forgot = client.post(
        "/api/v1/auth/password/forgot",
        json={"email": "human@fjord-regnskap.no", "turnstile_token": "any-token"},
        headers={"Origin": TEST_ORIGIN},
    )
    assert outage_forgot.status_code == 202


def test_turnstile_exempts_live_invitation_signup_and_rejects_misuse(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = register(client, email="owner@fjord-regnskap.no")
    org_id = session["memberships"][0]["organization_id"]
    comp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "Fjord Regnskap AS",
            "first_financial_year": 2026,
            "vat_registered": True,
            "organisation_form": "AS",
        },
    )
    assert comp.status_code == 201, comp.text
    cid = comp.json()["id"]

    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "ansatt@fjord-regnskap.no", "role": "ansatt"},
    )
    assert inv.status_code == 201, inv.text
    invite_token = inv.json()["invite_url"].split("#token=", 1)[1]

    # Sign out the owner and enable Turnstile.
    assert write(client, "POST", "/api/v1/auth/logout").status_code == 204
    monkeypatch.setenv("TURNSTILE_SITE_KEY", "0x4AAAAAABBBCCC")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "0x4SECRETKEY")
    get_settings.cache_clear()

    # Forged invitation_token must NOT bypass Turnstile.
    bad_tok = client.post(
        "/api/v1/auth/register",
        json={
            "email": "ansatt@fjord-regnskap.no",
            "password": PASSWORD,
            "full_name": "Kari Ansatt",
            "invitation_token": "not-a-real-token",
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert bad_tok.status_code == 400
    assert bad_tok.json()["code"] == "turnstile_verification"

    # Real invitation_token used with a different email must NOT bypass Turnstile.
    wrong_email = client.post(
        "/api/v1/auth/register",
        json={
            "email": "other@fjord-regnskap.no",
            "password": PASSWORD,
            "full_name": "Feil Person",
            "invitation_token": invite_token,
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert wrong_email.status_code == 400
    assert wrong_email.json()["code"] == "turnstile_verification"

    # Matching email + live invitation_token registers cleanly without Turnstile.
    invited_reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "ANSATT@fjord-regnskap.no",
            "password": PASSWORD,
            "full_name": "Kari Ansatt",
            "invitation_token": invite_token,
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert invited_reg.status_code == 201, invited_reg.text

    # The invitation was not consumed by register() so accept() still works.
    accepted = write(
        client,
        "POST",
        "/api/v1/auth/invitations/accept",
        json={"token": invite_token},
    )
    assert accepted.status_code == 200, accepted.text

    # Once accepted, the spent invitation token no longer bypasses Turnstile.
    assert write(client, "POST", "/api/v1/auth/logout").status_code == 204
    spent = client.post(
        "/api/v1/auth/register",
        json={
            "email": "ansatt@fjord-regnskap.no",
            "password": PASSWORD,
            "full_name": "Kari Ansatt",
            "invitation_token": invite_token,
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert spent.status_code == 400
    assert spent.json()["code"] == "turnstile_verification"


def test_turnstile_exempts_bankid_provider_signup_hold(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from myntos.auth.oidc import OidcProfile
    from myntos.db.session import get_session
    from myntos.domain.identity import provider_signup
    from myntos.domain.identity.models import IdentityProvider

    async def _create_hold() -> str:
        session_override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
        gen = session_override()
        session = await anext(gen)
        try:
            tok = await provider_signup.hold(
                session,
                IdentityProvider.BANKID,
                OidcProfile(
                    subject="bankid-turnstile-test-sub",
                    email=None,
                    email_verified=False,
                    full_name="BankID Bruker",
                ),
                redirect_to="/",
            )
            await session.commit()
            return tok
        finally:
            await gen.aclose()

    hold_token = asyncio.run(_create_hold())

    monkeypatch.setenv("TURNSTILE_SITE_KEY", "0x4AAAAAABBBCCC")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "0x4SECRETKEY")
    get_settings.cache_clear()

    # Unknown token fails on invalid_provider_signup without needing Turnstile.
    bogus = client.post(
        "/api/v1/auth/provider-signup",
        json={"token": "not-a-valid-bankid-hold", "email": "bot@fjord-regnskap.no"},
        headers={"Origin": TEST_ORIGIN},
    )
    assert bogus.status_code == 400
    assert bogus.json()["code"] == "invalid_provider_signup"

    # Valid BankID hold succeeds without turnstile_token.
    completed = client.post(
        "/api/v1/auth/provider-signup",
        json={"token": hold_token, "email": "bankid-bruker@fjord-regnskap.no"},
        headers={"Origin": TEST_ORIGIN},
    )
    assert completed.status_code == 201, completed.text

    # Reusing the single-use hold fails cleanly.
    reused = client.post(
        "/api/v1/auth/provider-signup",
        json={"token": hold_token, "email": "bankid-bruker2@fjord-regnskap.no"},
        headers={"Origin": TEST_ORIGIN},
    )
    assert reused.status_code == 400
    assert reused.json()["code"] == "invalid_provider_signup"
