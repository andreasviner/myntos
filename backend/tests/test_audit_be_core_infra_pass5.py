"""Regression tests for be-core-infra pass 5 reliability and resilience audit."""

from __future__ import annotations

from typing import Any

import dns.asyncresolver
import dns.name
import dns.resolver
import httpx
import pytest

from myntos.core import doc_mail, doc_mail_reminders, mail, mail_guard
from myntos.core.config import Settings

pytestmark = pytest.mark.usefixtures("test_settings")


# --- 1. doc_mail_reminders.py: throttled mail_guard refusals are transient ----


async def test_doc_mail_reminders_marks_mail_guard_throttles_transient_and_blocks_permanent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rate-limit / circuit-breaker throttles must retry on next sweep; blocks must not."""
    mail_guard.reset_mail_guard()
    delivered: list[str] = []

    def _ok_smtp(message: Any, _settings: Any) -> None:
        delivered.append(str(message["To"]))
        return None

    monkeypatch.setattr(doc_mail, "_deliver_smtp", _ok_smtp)
    smtp_cfg = doc_mail.EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.eea.eu",
        eea_doc_mail_smtp_from="varsel@post.myntos.no",
    )
    app_cfg = Settings(
        mail_guard_enabled=True,
        mail_check_mx=False,
        mail_global_max_per_minute=1,
        mail_duplicate_cooldown_seconds=60,
        mail_max_per_recipient_per_hour=15,
    )

    try:
        # First send consumes the single global per-minute slot.
        first = await doc_mail_reminders.send_eea_reminder_email(
            recipient_email="kari@fjord-regnskap.no",
            subject="Frist om 7 dager: MVA",
            text_body="Hei",
            settings=smtp_cfg,
            app_settings=app_cfg,
        )
        assert first.sent is True
        assert len(delivered) == 1

        # Second recipient hits global per-minute circuit breaker -> transient=True
        # so the deadline sweep releases the dedupe claim and retries on the next tick.
        throttled_global = await doc_mail_reminders.send_eea_reminder_email(
            recipient_email="ola@fjord-regnskap.no",
            subject="Frist om 7 dager: MVA",
            text_body="Hei",
            settings=smtp_cfg,
            app_settings=app_cfg,
        )
        assert throttled_global.sent is False
        assert throttled_global.error is not None
        assert throttled_global.error.startswith("throttled:")
        assert throttled_global.transient is True

        # Same recipient hitting duplicate cooldown -> also transient=True.
        throttled_dup = await doc_mail_reminders.send_eea_reminder_email(
            recipient_email="kari@fjord-regnskap.no",
            subject="Frist om 7 dager: MVA",
            text_body="Hei",
            settings=smtp_cfg,
            app_settings=app_cfg,
        )
        assert throttled_dup.sent is False
        assert throttled_dup.error is not None
        assert "duplicate" in throttled_dup.error
        assert throttled_dup.transient is True

        # Permanent refusals (placeholder domain and bounce suppression) remain transient=False.
        blocked_placeholder = await doc_mail_reminders.send_eea_reminder_email(
            recipient_email="nobody@example.com",
            subject="Frist",
            text_body="Hei",
            settings=smtp_cfg,
            app_settings=app_cfg,
        )
        assert blocked_placeholder.sent is False
        assert blocked_placeholder.transient is False

        mail_guard.record_recipient_bounce("bounced@fjord-regnskap.no", settings=app_cfg)
        blocked_bounced = await doc_mail_reminders.send_eea_reminder_email(
            recipient_email="bounced@fjord-regnskap.no",
            subject="Frist",
            text_body="Hei",
            settings=smtp_cfg,
            app_settings=app_cfg,
        )
        assert blocked_bounced.sent is False
        assert blocked_bounced.transient is False
    finally:
        mail_guard.reset_mail_guard()


async def test_doc_mail_reminders_validates_mime_before_consuming_mail_guard_quota(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Invalid sender or oversized MIME must not trigger DNS MX lookups or burn quota."""
    mail_guard.reset_mail_guard()
    guard_calls = 0

    async def _spy_guard(**kwargs: Any) -> mail_guard.MailGuardDecision:
        nonlocal guard_calls
        guard_calls += 1
        return await mail_guard.guard_outbound_mail(**kwargs)

    monkeypatch.setattr(doc_mail_reminders, "guard_outbound_mail", _spy_guard)
    bad_sender_cfg = doc_mail.EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.eea.eu",
        eea_doc_mail_smtp_from="bad sender@fjord-regnskap.no",
    )
    app_cfg = Settings(
        mail_guard_enabled=True,
        mail_check_mx=True,
        mail_global_max_per_minute=1,
    )

    try:
        res = await doc_mail_reminders.send_eea_reminder_email(
            recipient_email="kari@fjord-regnskap.no",
            subject="Frist om 7 dager",
            text_body="Hei",
            settings=bad_sender_cfg,
            app_settings=app_cfg,
        )
        assert res.sent is False
        assert res.error == "invalid_sender_or_recipient"
        assert res.transient is False
        assert guard_calls == 0
    finally:
        mail_guard.reset_mail_guard()


# --- 2. mail_guard.py: Resolver init failure fails open & bad DNS names fail closed ---


async def test_mail_guard_fails_open_when_dns_resolver_config_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing /etc/resolv.conf (NoResolverConfiguration) must fail open without crashing mail."""
    mail_guard.reset_mail_guard()

    def _broken_resolver() -> Any:
        raise dns.resolver.NoResolverConfiguration

    monkeypatch.setattr(dns.asyncresolver, "Resolver", _broken_resolver)

    try:
        # Must fail open for the current check without caching a positive result.
        assert await mail_guard.check_domain_deliverable("fjord-regnskap.no") is True

        # Mailer.send must still honor its never-raise contract when resolv.conf is missing.
        def _ok_cf(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "errors": [],
                    "result": {"queued": ["kari@fjord-regnskap.no"]},
                },
            )

        monkeypatch.setattr(
            mail, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_ok_cf))
        )
        mailer = mail.CloudflareMailer(
            Settings(
                mail_from="no-reply@myntos.no",
                cloudflare_account_id="acc123",
                cloudflare_email_token="tok-secret",
                mail_guard_enabled=True,
                mail_check_mx=True,
            )
        )
        delivery = await mailer.send(
            mail.Mail(to="kari@fjord-regnskap.no", subject="Bekreft", text="Hei")
        )
        assert delivery.sent is True

        # Once the resolver recovers and returns NXDOMAIN, it must NOT have been
        # poisoned into the positive MX cache by the earlier NoResolverConfiguration.
        class _NxResolver:
            def __init__(self) -> None:
                self.lifetime = 2.0
                self.timeout = 2.0

            async def resolve(self, _domain: str, _rdtype: str) -> list[Any]:
                raise dns.resolver.NXDOMAIN

        monkeypatch.setattr(dns.asyncresolver, "Resolver", _NxResolver)
        assert await mail_guard.check_domain_deliverable("fjord-regnskap.no") is False
    finally:
        mail_guard.reset_mail_guard()


@pytest.mark.parametrize("exc_cls", [dns.name.NameTooLong, dns.name.IDNAException])
async def test_mail_guard_rejects_name_too_long_and_idna_errors_deterministically(
    monkeypatch: pytest.MonkeyPatch,
    exc_cls: type[Exception],
) -> None:
    """Deterministic invalid DNS name errors must return False rather than failing open."""
    mail_guard.reset_mail_guard()

    class _InvalidNameResolver:
        def __init__(self) -> None:
            self.lifetime = 2.0
            self.timeout = 2.0

        async def resolve(self, _domain: str, _rdtype: str) -> list[Any]:
            raise exc_cls("invalid name")

    monkeypatch.setattr(dns.asyncresolver, "Resolver", _InvalidNameResolver)
    try:
        assert await mail_guard.check_domain_deliverable("bad-idna-domain.no") is False
    finally:
        mail_guard.reset_mail_guard()
