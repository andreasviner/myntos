"""Tests for EEA deadline email reminders, FORSKUDDSSKATT reminders, and 1-click unsubscribe."""

from __future__ import annotations

import asyncio
import smtplib
from datetime import date, datetime, timedelta
from decimal import Decimal
from email.message import EmailMessage
from typing import Any
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from myntos import ext
from myntos.core import doc_mail, mail_guard
from myntos.core.clock import utc_now
from myntos.core.config import Settings
from myntos.core.doc_mail import (
    EeaDocMailSettings,
    EeaReminderMailResult,
    send_eea_reminder_email,
)
from myntos.domain.avstemming import skatt_booking
from myntos.domain.frister import service as frister_service
from myntos.domain.frister.rules import Kind, Recipient
from myntos.domain.frister.service import Frist
from myntos.domain.identity import erasure
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import post as post_voucher
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType
from myntos.domain.notifications import deadlines as deadline_rules
from myntos.domain.notifications import email_reminders, transport
from myntos.domain.notifications import service as notifications_service
from myntos.domain.notifications.models import (
    NotificationCompanyMute,
    NotificationDeliveryLog,
    NotificationPreference,
    PushDevice,
    PushPlatform,
)
from myntos.domain.notifications.transport import DeliveryOutcome, PushPayload
from tests.conftest import agent_header, register, write
from tests.test_cashflow_api import create_company

OSLO = ZoneInfo("Europe/Oslo")


def _session_factory(database_url: str) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _org_id(reg: dict[str, object]) -> int:
    memberships = reg["memberships"]
    assert isinstance(memberships, list) and memberships
    first = memberships[0]
    assert isinstance(first, dict)
    return int(first["organization_id"])


def _valid_orgnr(seed: int) -> str:
    weights = (3, 2, 7, 6, 5, 4, 3, 2)
    base = 91000000 + seed * 17
    while True:
        digits = [int(ch) for ch in f"{base:08d}"]
        rem = sum(w * d for w, d in zip(weights, digits, strict=True)) % 11
        check = 0 if rem == 0 else 11 - rem
        if check < 10:
            return f"{base:08d}{check}"
        base += 1


def _eea_http_settings() -> EeaDocMailSettings:
    return EeaDocMailSettings(
        eea_doc_mail_http_url="https://eea-mail.example.eu/v1/send",
        eea_doc_mail_http_api_key="eea-secret-key",
        eea_doc_mail_http_from="varsler@post.myntos.no",
    )


def _eea_smtp_settings() -> EeaDocMailSettings:
    return EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.tem.scw.cloud",
        eea_doc_mail_smtp_port=587,
        eea_doc_mail_smtp_username="project-id",
        eea_doc_mail_smtp_password="smtp-secret-password",
        eea_doc_mail_smtp_from="varsler@post.myntos.no",
    )


def _test_app_settings(**overrides: Any) -> Settings:
    return Settings(
        environment="test",
        mail_check_mx=False,
        mail_duplicate_cooldown_seconds=0,
        mail_max_per_recipient_per_hour=50,
        mail_global_max_per_minute=100,
        mail_global_max_per_hour=500,
        **overrides,
    )


def _assert_clean_nb_copy(text: str) -> None:
    assert "\u2014" not in text, f"Unexpected em dash in Norwegian copy: {text!r}"
    assert "én" not in text.lower(), f"Unexpected stress accent 'én' in copy: {text!r}"
    assert "étt" not in text.lower(), f"Unexpected stress accent 'étt' in copy: {text!r}"


# ---------------------------------------------------------------------------
# 1. Pure FORSKUDDSSKATT deadline scheduling & push copy tests
# ---------------------------------------------------------------------------


def test_forskuddsskatt_schedule_uses_7d_24h_6h_only_and_distinct_event_keys() -> None:
    term1 = Frist(
        kind=Kind.FORSKUDDSSKATT,
        deadline=date(2026, 2, 16),
        label="Forskuddsskatt for 2025, 1. termin",
        year=2025,
        recipient=Recipient.SKATTEETATEN,
        files_from_myntos=False,
        done=None,
    )
    term2 = Frist(
        kind=Kind.FORSKUDDSSKATT,
        deadline=date(2026, 4, 15),
        label="Forskuddsskatt for 2025, 2. termin",
        year=2025,
        recipient=Recipient.SKATTEETATEN,
        files_from_myntos=False,
        done=None,
    )
    ctx = deadline_rules.CompanyDeadlineContext(
        company_id=42,
        wound_up_on=None,
        mva_period_types={},
        year_closed_at={},
        payroll_posted_at={},
    )

    # Payment deadlines never have a "deliverable" stage.
    assert deadline_rules.first_deliverable_at(term1, ctx) is None
    assert (
        deadline_rules.evaluate_due_for_frist(
            term1, ctx, now=datetime(2026, 1, 10, 10, 0, tzinfo=OSLO)
        )
        == []
    )

    # 7d, 24h (evening before), and 6h stages fire properly.
    due_7d = deadline_rules.evaluate_due_for_frist(
        term1, ctx, now=datetime(2026, 2, 9, 9, 15, tzinfo=OSLO)
    )
    assert [d.stage for d in due_7d] == [deadline_rules.DeadlineStage.REMINDER_7D]
    assert due_7d[0].time_sensitive is False
    assert due_7d[0].route == "/frister"

    due_24h = deadline_rules.evaluate_due_for_frist(
        term1, ctx, now=datetime(2026, 2, 15, 18, 15, tzinfo=OSLO)
    )
    assert [d.stage for d in due_24h] == [deadline_rules.DeadlineStage.REMINDER_24H]
    assert due_24h[0].time_sensitive is True

    due_6h = deadline_rules.evaluate_due_for_frist(
        term1, ctx, now=datetime(2026, 2, 16, 18, 15, tzinfo=OSLO)
    )
    assert [d.stage for d in due_6h] == [deadline_rules.DeadlineStage.REMINDER_6H]
    assert due_6h[0].time_sensitive is True

    # Term 1 and Term 2 produce distinct event keys (no dedupe collision!).
    key_1 = deadline_rules.deadline_event_key(42, term1, deadline_rules.DeadlineStage.REMINDER_7D)
    key_2 = deadline_rules.deadline_event_key(42, term2, deadline_rules.DeadlineStage.REMINDER_7D)
    assert key_1 != key_2
    assert ":1:" in key_1 and ":2:" in key_2

    # Fulfilled (paid) forskuddsskatt never emits any stage.
    paid = Frist(
        kind=Kind.FORSKUDDSSKATT,
        deadline=date(2026, 2, 16),
        label="Forskuddsskatt for 2025, 1. termin",
        year=2025,
        recipient=Recipient.SKATTEETATEN,
        files_from_myntos=False,
        done=True,
    )
    assert (
        deadline_rules.evaluate_due_for_frist(
            paid, ctx, now=datetime(2026, 2, 9, 9, 15, tzinfo=OSLO)
        )
        == []
    )

    # Bilingual push payload copy is payment-specific and clean.
    nb_push = deadline_rules.build_deadline_payload(
        due_7d[0],
        language="nb",
        now=datetime(2026, 2, 9, 9, 15, tzinfo=OSLO),
        allow_time_sensitive=True,
    )
    en_push = deadline_rules.build_deadline_payload(
        due_7d[0],
        language="en",
        now=datetime(2026, 2, 9, 9, 15, tzinfo=OSLO),
        allow_time_sensitive=True,
    )
    _assert_clean_nb_copy(nb_push.title)
    _assert_clean_nb_copy(nb_push.body)
    assert "Betalingsfrist" in nb_push.body
    assert "Advance tax (Forskuddsskatt) term 1 (2025)" in en_push.title
    assert "Payment deadline" in en_push.body


# ---------------------------------------------------------------------------
# 2. EEA-only transport tests (NEVER Cloudflare core/mail.py)
# ---------------------------------------------------------------------------


def test_send_eea_reminder_email_skips_silently_when_unconfigured_even_if_cloudflare_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Account mail (Cloudflare/SMTP) must NEVER be used as fallback for deadline emails."""
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "cf-account")
    monkeypatch.setenv("CLOUDFLARE_EMAIL_TOKEN", "cf-secret-token")
    monkeypatch.setenv("SMTP_HOST", "smtp.account.example")
    monkeypatch.setenv("MAIL_FROM", "no-reply@myntos.no")
    monkeypatch.delenv("EEA_DOC_MAIL_SMTP_HOST", raising=False)
    monkeypatch.delenv("EEA_DOC_MAIL_HTTP_URL", raising=False)

    # Even if someone tries to detect core.mail calls, it is never imported or invoked.
    from myntos.core import mail as account_mail

    def _boom(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("core.mail must never be invoked for EEA deadline emails")

    monkeypatch.setattr(account_mail.CloudflareMailer, "send", _boom)
    monkeypatch.setattr(account_mail.SmtpMailer, "send", _boom)

    async def _run() -> EeaReminderMailResult:
        return await send_eea_reminder_email(
            recipient_email="kari@bedrift.no",
            subject="7 dager til frist",
            text_body="Fristpåminnelse",
            list_unsubscribe_url="https://api.myntos.no/api/v1/account/notifications/deadline-email/unsubscribe?token=abc",
            settings=EeaDocMailSettings(),
            app_settings=_test_app_settings(),
        )

    outcome = asyncio.run(_run())
    assert outcome.sent is False
    assert outcome.provider == "none"
    assert outcome.error == "not_configured"


def test_send_eea_reminder_email_sets_rfc8058_headers_and_records_5xx_bounces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mail_guard.reset_mail_guard()
    captured_messages: list[EmailMessage] = []

    def _fake_deliver_smtp(
        message: EmailMessage, _settings: EeaDocMailSettings
    ) -> dict[str, tuple[int, bytes]] | None:
        captured_messages.append(message)
        return None

    monkeypatch.setattr(doc_mail, "_deliver_smtp", _fake_deliver_smtp)

    unsub_url = (
        "https://api.myntos.no/api/v1/account/notifications/deadline-email/unsubscribe?token=tok123"
    )

    async def _send_ok() -> EeaReminderMailResult:
        return await send_eea_reminder_email(
            recipient_email="kari@bedrift.no",
            subject="7 dager til frist: MVA",
            text_body="Tekst",
            html_body="<p>Hei</p>",
            list_unsubscribe_url=unsub_url,
            settings=_eea_smtp_settings(),
            app_settings=_test_app_settings(),
        )

    res = asyncio.run(_send_ok())
    assert res.sent is True
    assert res.provider == "smtp"
    assert len(captured_messages) == 1
    msg = captured_messages[0]
    assert msg["Auto-Submitted"] == "auto-generated"
    assert msg["List-Unsubscribe"] == f"<{unsub_url}>"
    assert msg["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"

    # Placeholder domain is blocked by mail_guard before touching SMTP.
    async def _send_blocked() -> EeaReminderMailResult:
        return await send_eea_reminder_email(
            recipient_email="nobody@example.com",
            subject="Blocked",
            text_body="Nope",
            settings=_eea_smtp_settings(),
            app_settings=_test_app_settings(),
        )

    blocked = asyncio.run(_send_blocked())
    assert blocked.sent is False
    assert len(captured_messages) == 1

    # Permanent 5xx SMTP refusal records recipient in bounce suppression cache.
    def _refuse_550(
        _message: EmailMessage, _settings: EeaDocMailSettings
    ) -> dict[str, tuple[int, bytes]] | None:
        raise smtplib.SMTPRecipientsRefused({"dead@bedrift.no": (550, b"User unknown")})

    monkeypatch.setattr(doc_mail, "_deliver_smtp", _refuse_550)

    async def _send_bounce() -> EeaReminderMailResult:
        return await send_eea_reminder_email(
            recipient_email="dead@bedrift.no",
            subject="Bounce test",
            text_body="Hi",
            settings=_eea_smtp_settings(),
            app_settings=_test_app_settings(),
        )

    bounced = asyncio.run(_send_bounce())
    assert bounced.sent is False
    assert bounced.transient is False
    assert mail_guard.is_recipient_suppressed("dead@bedrift.no") is True
    mail_guard.reset_mail_guard()


def test_send_eea_reminder_email_http_relay_includes_unsubscribe_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mail_guard.reset_mail_guard()
    requests_seen: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        return httpx.Response(202, json={"ok": True})

    monkeypatch.setattr(
        doc_mail,
        "_http_client",
        lambda _timeout: httpx.AsyncClient(transport=httpx.MockTransport(_handler)),
    )

    unsub_url = (
        "https://api.myntos.no/api/v1/account/notifications/deadline-email/unsubscribe?token=xyz"
    )

    async def _run() -> EeaReminderMailResult:
        return await send_eea_reminder_email(
            recipient_email="ola@firma.no",
            subject="Frist i morgen",
            text_body="Husk frist",
            html_body="<p>Husk frist</p>",
            list_unsubscribe_url=unsub_url,
            settings=_eea_http_settings(),
            app_settings=_test_app_settings(),
        )

    res = asyncio.run(_run())
    assert res.sent is True
    assert res.provider == "http"
    assert len(requests_seen) == 1
    body_json = requests_seen[0].read().decode("utf-8")
    assert "List-Unsubscribe-Post: List-Unsubscribe=One-Click" in body_json
    assert "Auto-Submitted: auto-generated" in body_json
    assert f"List-Unsubscribe: <{unsub_url}>" in body_json
    assert "=?utf-8?" not in body_json


# ---------------------------------------------------------------------------
# 3. Preferences API: opt-in default False, PATCH update, agent refusal
# ---------------------------------------------------------------------------


def test_preferences_default_opt_out_and_patch_updates(client: TestClient) -> None:
    reg = register(client, email="prefs-email@bedrift.no", full_name="Kari Nordmann")
    company = create_company(client, _org_id(reg), name="Nordmann AS")
    cid = int(company["id"])

    res = client.get("/api/v1/account/notifications/preferences")
    assert res.status_code == 200
    body = res.json()
    assert body["deadline_email_enabled"] is False
    assert body["deadline_email_stages"] == ["reminder_7d", "reminder_24h"]
    assert body["deadline_email_configured"] is False

    upd = write(
        client,
        "PATCH",
        "/api/v1/account/notifications/preferences",
        json={
            "deadline_email_enabled": True,
            "deadline_email_stages": ["deliverable", "reminder_7d", "reminder_6h"],
        },
    )
    assert upd.status_code == 200
    upd_body = upd.json()
    assert upd_body["deadline_email_enabled"] is True
    assert upd_body["deadline_email_stages"] == ["deliverable", "reminder_7d", "reminder_6h"]

    # Invalid stage rejected cleanly with 422.
    bad = write(
        client,
        "PATCH",
        "/api/v1/account/notifications/preferences",
        json={"deadline_email_stages": ["reminder_99d"]},
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "invalid_push_device"

    # Agent key cannot access notification preferences.
    key_headers = agent_header(client, cid)
    assert (
        client.get("/api/v1/account/notifications/preferences", headers=key_headers).status_code
        == 403
    )


# ---------------------------------------------------------------------------
# 4. Full sweep: fulfillment suppression, FORSKUDDSSKATT AS & ENK, mutes, dedupe
# ---------------------------------------------------------------------------


async def _mark_user_verified(db: AsyncSession, user_id: int, *, language: str = "nb") -> User:
    user = await db.get(User, user_id)
    assert user is not None
    user.email_verified_at = utc_now()
    user.preferred_language = language
    await db.flush()
    return user


async def _post_manual_debit(
    db: AsyncSession,
    company: Company,
    *,
    account_number: str,
    posting_date: date,
    amount: Decimal,
    description: str,
    voucher_type: str | None = None,
    entry_type: str | None = None,
    reverse: bool = False,
) -> Transaction:
    fy = await ledger_service.ensure_financial_year(db, company, posting_date.year, on=posting_date)
    journal = await db.scalar(
        select(Journal).where(Journal.company_id == company.id, Journal.journal_id == "BILAG")
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id="BILAG",
            description="Bilag",
            journal_type="diverse",
        )
        db.add(journal)
        await db.flush()

    debit_acc = await db.scalar(
        select(Account).where(
            Account.company_id == company.id, Account.account_number == account_number
        )
    )
    if debit_acc is None:
        debit_acc = Account(
            company_id=company.id,
            account_number=account_number,
            description=f"Konto {account_number}",
            account_type=AccountType.EGENKAPITAL
            if account_number.startswith("20")
            else AccountType.GJELD,
        )
        db.add(debit_acc)
        await db.flush()
    bank_acc = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == "1920")
    )
    assert bank_acc is not None

    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(db, journal.id, fy.year),
        financial_year=fy.year,
        period=posting_date.month,
        transaction_date=posting_date,
        gl_posting_date=posting_date,
        description=description,
        voucher_type=voucher_type,
    )
    tx.lines = [
        TransactionLine(
            record_id="1",
            account=debit_acc,
            description=description,
            debit=amount,
            credit=Decimal("0.00"),
            entry_type=entry_type,
        ),
        TransactionLine(
            record_id="2",
            account=bank_acc,
            description=description,
            debit=Decimal("0.00"),
            credit=amount,
        ),
    ]
    post_voucher(tx)
    db.add(tx)
    await db.flush()

    if reverse:
        rev_tx = Transaction(
            journal_id=journal.id,
            transaction_id=await ledger_service._next_voucher_number(db, journal.id, fy.year),
            financial_year=fy.year,
            period=posting_date.month,
            transaction_date=posting_date,
            gl_posting_date=posting_date,
            description=f"Reversering: {description}",
            reverses_transaction_pk=tx.id,
        )
        rev_tx.lines = [
            TransactionLine(
                record_id="1",
                account=debit_acc,
                description=f"Reversering: {description}",
                debit=Decimal("0.00"),
                credit=amount,
            ),
            TransactionLine(
                record_id="2",
                account=bank_acc,
                description=f"Reversering: {description}",
                debit=amount,
                credit=Decimal("0.00"),
            ),
        ]
        post_voucher(rev_tx)
        db.add(rev_tx)
        await db.flush()
    return tx


def test_forskuddsskatt_paid_detection_for_as_and_enk_suppresses_push_and_email(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AS 2540 debit & ENK 2060/2070 forskuddsskatt payments mark frist.done=True."""
    reg_as = register(client, email="as-owner@selskap.no", full_name="Astrid AS")
    as_user_id = int(reg_as["user"]["id"])
    as_co = create_company(client, _org_id(reg_as), orgnr=_valid_orgnr(1), name="Astrid AS")
    as_cid = int(as_co["id"])

    write(client, "POST", "/api/v1/auth/logout")
    reg_enk = register(client, email="enk-owner@selskap.no", full_name="Erik ENK")
    enk_user_id = int(reg_enk["user"]["id"])
    enk_co = create_company(client, _org_id(reg_enk), orgnr=_valid_orgnr(2), name="Erik ENK")
    enk_cid = int(enk_co["id"])

    sent_emails: list[dict[str, Any]] = []
    sent_pushes: list[PushPayload] = []

    async def _fake_send_email(**kwargs: Any) -> EeaReminderMailResult:
        sent_emails.append(kwargs)
        return EeaReminderMailResult(sent=True, provider="http")

    async def _fake_push(
        _device: PushDevice, payload: PushPayload, _settings: Settings
    ) -> DeliveryOutcome:
        sent_pushes.append(payload)
        return DeliveryOutcome(sent=True, provider="test")

    monkeypatch.setattr(doc_mail, "send_eea_reminder_email", _fake_send_email)
    transport.set_sender_override(_fake_push)

    # 2026-02-15 is Sunday -> AS 2025 1. termin deadline shifts to Monday 2026-02-16.
    # 7 days before 2026-02-16 is 2026-02-09 09:30 Oslo!
    now_as_7d = datetime(2026, 2, 9, 9, 30, tzinfo=OSLO)
    # ENK 2026 1. termin: 2026-03-15 is Sunday -> shifts to Monday 2026-03-16.
    # 7 days before 2026-03-16 is 2026-03-09 09:30 Oslo!
    now_enk_7d = datetime(2026, 3, 9, 9, 30, tzinfo=OSLO)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                await _mark_user_verified(db, as_user_id)
                await _mark_user_verified(db, enk_user_id)
                for uid, cid, org_form in (
                    (as_user_id, as_cid, "AS"),
                    (enk_user_id, enk_cid, "ENK"),
                ):
                    company = await db.get(Company, cid)
                    assert company is not None
                    company.organisation_form = org_form
                    company.vat_registered = False
                    db.add(
                        NotificationPreference(
                            user_id=uid,
                            deadline_email_enabled=True,
                            deadline_email_stages="reminder_7d,reminder_24h",
                        )
                    )
                    db.add(
                        PushDevice(
                            user_id=uid,
                            installation_id=f"install-forskudd-{uid}",
                            platform=PushPlatform.IOS.value,
                            expo_push_token=f"ExponentPushToken[forskuddToken000{uid}]",
                        )
                    )
                await db.commit()

            # 1) Unpaid AS: BOTH mobile push AND email fire for 2025 1. termin!
            async with sessions() as db:
                push_sum = await notifications_service.sweep_deadlines(
                    db, now=now_as_7d, settings=_test_app_settings()
                )
                email_sum = await email_reminders.sweep_deadline_emails(
                    db,
                    now=now_as_7d,
                    settings=_test_app_settings(),
                    doc_mail_settings=_eea_http_settings(),
                )
                assert push_sum.notifications_sent == 1
                assert email_sum.emails_sent == 1
                assert any(p.data.get("kind") == Kind.FORSKUDDSSKATT.value for p in sent_pushes)
                assert any(
                    "Forskuddsskatt for 2025, 1. termin" in e["subject"] for e in sent_emails
                )

            # 2) Post a REVERSED 2540 debit for AS -> still NOT done!
            async with sessions() as db:
                company = await db.get(Company, as_cid)
                assert company is not None
                await _post_manual_debit(
                    db,
                    company,
                    account_number="2540",
                    posting_date=date(2026, 2, 10),
                    amount=Decimal("25000.00"),
                    description="Forskuddsskatt 2025 (1. termin)",
                    reverse=True,
                )
                await db.commit()
                fr = await frister_service.for_company(db, company, date(2026, 2, 11))
                t1 = next(f for f in fr.frister if f.label == "Forskuddsskatt for 2025, 1. termin")
                assert t1.done is None

            # 3) Post an unreversed 2540 debit for AS in 1. termin -> marks term 1 done, NOT term 2!
            sent_emails.clear()
            sent_pushes.clear()
            async with sessions() as db:
                company = await db.get(Company, as_cid)
                assert company is not None
                await skatt_booking.book_forskuddsskatt(
                    db,
                    company=company,
                    income_year=2025,
                    payment_date=date(2026, 2, 12),
                    amount=Decimal("25000.00"),
                    term=1,
                )
                await db.commit()
                fr = await frister_service.for_company(db, company, date(2026, 2, 12))
                t1 = next(f for f in fr.frister if f.label == "Forskuddsskatt for 2025, 1. termin")
                t2 = next(f for f in fr.frister if f.label == "Forskuddsskatt for 2025, 2. termin")
                assert t1.done is True
                assert t1.done_by == frister_service.DoneBy.MYNTOS
                assert t2.done is None

                # Evening before term 1 (24h stage): suppressed for BOTH push & email!
                now_as_24h = datetime(2026, 2, 15, 18, 30, tzinfo=OSLO)
                push_24 = await notifications_service.sweep_deadlines(
                    db, now=now_as_24h, settings=_test_app_settings()
                )
                email_24 = await email_reminders.sweep_deadline_emails(
                    db,
                    now=now_as_24h,
                    settings=_test_app_settings(),
                    doc_mail_settings=_eea_http_settings(),
                )
                assert push_24.notifications_sent == 0
                assert email_24.emails_sent == 0

                # 7d before term 2 (2026-04-08): term 2 is still unpaid -> fires!
                now_as_t2_7d = datetime(2026, 4, 8, 9, 30, tzinfo=OSLO)
                email_t2 = await email_reminders.sweep_deadline_emails(
                    db,
                    now=now_as_t2_7d,
                    settings=_test_app_settings(),
                    doc_mail_settings=_eea_http_settings(),
                )
                assert email_t2.emails_sent == 1
                assert "2. termin" in sent_emails[-1]["subject"]

            # 4) ENK: ordinary 2060 withdrawal does NOT mark forskuddsskatt done,
            #    while 2060 forskuddsskatt (1. termin) and 2070 debit (2. termin) DO!
            sent_emails.clear()
            async with sessions() as db:
                enk = await db.get(Company, enk_cid)
                assert enk is not None
                await _post_manual_debit(
                    db,
                    enk,
                    account_number="2060",
                    posting_date=date(2026, 3, 5),
                    amount=Decimal("5000.00"),
                    description="Privatuttak dagligvarer",
                )
                await db.commit()
                fr_before = await frister_service.for_company(db, enk, date(2026, 3, 9))
                enk_t1 = next(
                    f for f in fr_before.frister if f.label == "Forskuddsskatt for 2026, 1. termin"
                )
                assert enk_t1.done is None

                # Still reminds for unpaid ENK 1. termin!
                email_enk = await email_reminders.sweep_deadline_emails(
                    db,
                    now=now_enk_7d,
                    settings=_test_app_settings(),
                    doc_mail_settings=_eea_http_settings(),
                )
                assert email_enk.emails_sent == 1

                # Book ENK 2060 forskuddsskatt (term 1) and 2070 payment (term 2)
                await skatt_booking.book_forskuddsskatt(
                    db,
                    company=enk,
                    income_year=2026,
                    payment_date=date(2026, 3, 10),
                    amount=Decimal("12000.00"),
                    term=1,
                )
                await _post_manual_debit(
                    db,
                    enk,
                    account_number="2070",
                    posting_date=date(2026, 6, 10),
                    amount=Decimal("12000.00"),
                    description="Skatt termin 2",
                )
                await db.commit()
                fr_after = await frister_service.for_company(db, enk, date(2026, 3, 10))
                enk_t1_done = next(
                    f for f in fr_after.frister if f.label == "Forskuddsskatt for 2026, 1. termin"
                )
                enk_t2_done = next(
                    f for f in fr_after.frister if f.label == "Forskuddsskatt for 2026, 2. termin"
                )
                enk_t3_open = next(
                    f for f in fr_after.frister if f.label == "Forskuddsskatt for 2026, 3. termin"
                )
                assert enk_t1_done.done is True
                assert enk_t2_done.done is True
                assert enk_t3_open.done is None

                # 24h before ENK term 1: suppressed!
                now_enk_24h = datetime(2026, 3, 15, 18, 30, tzinfo=OSLO)
                email_enk_24 = await email_reminders.sweep_deadline_emails(
                    db,
                    now=now_enk_24h,
                    settings=_test_app_settings(),
                    doc_mail_settings=_eea_http_settings(),
                )
                assert email_enk_24.emails_sent == 0
        finally:
            transport.set_sender_override(None)
            await engine.dispose()

    asyncio.run(_run())


def test_email_sweep_suppression_idempotency_mutes_and_eligibility(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify suppression, mutes, roles, unverified/disabled users, and idempotency."""
    reg_owner = register(client, email="owner-mail@firma.no", full_name="Olav Eier")
    owner_id = int(reg_owner["user"]["id"])
    org_id = _org_id(reg_owner)

    co_open = create_company(client, org_id, orgnr=_valid_orgnr(10), name="Aktiv Bedrift AS")
    co_open_id = int(co_open["id"])
    co_muted = create_company(client, org_id, orgnr=_valid_orgnr(11), name="Dempet Bedrift AS")
    co_muted_id = int(co_muted["id"])
    co_wound = create_company(client, org_id, orgnr=_valid_orgnr(12), name="Avviklet Bedrift AS")
    co_wound_id = int(co_wound["id"])
    co_closed = create_company(client, org_id, orgnr=_valid_orgnr(13), name="Slettet Bedrift AS")
    co_closed_id = int(co_closed["id"])
    co_test = create_company(client, org_id, orgnr=_valid_orgnr(14), name="Test Bedrift AS")
    co_test_id = int(co_test["id"])

    write(client, "POST", "/api/v1/auth/logout")
    reg_unverified = register(client, email="unverified@firma.no", full_name="Ubekreftet Bruker")
    unverified_id = int(reg_unverified["user"]["id"])

    write(client, "POST", "/api/v1/auth/logout")
    reg_disabled = register(client, email="disabled@firma.no", full_name="Deaktivert Bruker")
    disabled_id = int(reg_disabled["user"]["id"])

    write(client, "POST", "/api/v1/auth/logout")
    reg_optout = register(client, email="optout@firma.no", full_name="Avmeldt Bruker")
    optout_id = int(reg_optout["user"]["id"])

    write(client, "POST", "/api/v1/auth/logout")
    reg_ansatt = register(client, email="ansatt@firma.no", full_name="Ansatt Bruker")
    ansatt_id = int(reg_ansatt["user"]["id"])

    sent_emails: list[dict[str, Any]] = []
    fail_once = {"remaining": 1}

    async def _fake_send(**kwargs: Any) -> EeaReminderMailResult:
        if fail_once["remaining"] > 0:
            fail_once["remaining"] -= 1
            return EeaReminderMailResult(
                sent=False, provider="smtp", error="SMTP timeout", transient=True
            )
        sent_emails.append(kwargs)
        return EeaReminderMailResult(sent=True, provider="smtp")

    monkeypatch.setattr(doc_mail, "send_eea_reminder_email", _fake_send)

    # MVA 1. termin 2026 (jan-feb) deadline is 2026-04-10 -> 7d before is 2026-04-03 09:30 Oslo.
    now_7d = datetime(2026, 4, 3, 9, 30, tzinfo=OSLO)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                await _mark_user_verified(db, owner_id)
                await _mark_user_verified(db, disabled_id)
                await _mark_user_verified(db, optout_id)
                await _mark_user_verified(db, ansatt_id)

                disabled_user = await db.get(User, disabled_id)
                assert disabled_user is not None
                disabled_user.is_active = False

                # Enable VAT on all five companies and set wound_up/closed/test flags.
                for cid in (co_open_id, co_muted_id, co_wound_id, co_closed_id, co_test_id):
                    co = await db.get(Company, cid)
                    assert co is not None
                    co.organisation_form = "AS"
                    co.vat_registered = True
                    co.vat_registered_from = date(2026, 1, 1)
                (await db.get(Company, co_wound_id)).wound_up_on = date(2026, 12, 31)  # type: ignore[union-attr]
                (await db.get(Company, co_closed_id)).closed_at = utc_now()  # type: ignore[union-attr]
                (await db.get(Company, co_test_id)).is_test = True  # type: ignore[union-attr]

                # Add secondary users to co_open.
                db.add(
                    CompanyMembership(
                        company_id=co_open_id,
                        user_id=unverified_id,
                        role=OrganizationRole.OWNER.value,
                    )
                )
                db.add(
                    CompanyMembership(
                        company_id=co_open_id,
                        user_id=disabled_id,
                        role=OrganizationRole.OWNER.value,
                    )
                )
                db.add(
                    CompanyMembership(
                        company_id=co_open_id,
                        user_id=optout_id,
                        role=OrganizationRole.OWNER.value,
                    )
                )
                db.add(
                    CompanyMembership(
                        company_id=co_open_id,
                        user_id=ansatt_id,
                        role=OrganizationRole.EMPLOYEE.value,
                    )
                )

                # Opt in everyone except optout_id; owner has ZERO push devices!
                for uid, enabled in (
                    (owner_id, True),
                    (unverified_id, True),
                    (disabled_id, True),
                    (optout_id, False),
                    (ansatt_id, True),
                ):
                    db.add(
                        NotificationPreference(
                            user_id=uid,
                            enabled=False,  # mobile push off -> email still works!
                            deadline_email_enabled=enabled,
                            deadline_email_stages="reminder_7d,reminder_24h",
                        )
                    )
                db.add(NotificationCompanyMute(user_id=owner_id, company_id=co_muted_id))
                await db.commit()

            # 1) First sweep hits transient failure -> releases dedupe claim for retry!
            async with sessions() as db:
                first = await email_reminders.sweep_deadline_emails(
                    db,
                    now=now_7d,
                    settings=_test_app_settings(push_notifications_enabled=False),
                    doc_mail_settings=_eea_smtp_settings(),
                )
                assert first.emails_sent == 0
                assert first.emails_failed == 1

            # 2) Second sweep retries cleanly -> sends ONLY to owner_id for co_open!
            async with sessions() as db:
                second = await email_reminders.sweep_deadline_emails(
                    db,
                    now=now_7d,
                    settings=_test_app_settings(push_notifications_enabled=False),
                    doc_mail_settings=_eea_smtp_settings(),
                )
                assert second.emails_sent == 1
                assert len(sent_emails) == 1
                assert sent_emails[0]["recipient_email"] == "owner-mail@firma.no"
                assert "Aktiv Bedrift AS" in sent_emails[0]["subject"]
                assert "/frister/" in sent_emails[0]["text_body"]
                assert (
                    "/deadline-email/unsubscribe?token=" in sent_emails[0]["list_unsubscribe_url"]
                )
                _assert_clean_nb_copy(sent_emails[0]["subject"])
                _assert_clean_nb_copy(sent_emails[0]["text_body"])

            # 3) Third sweep (idempotency): dedupe log suppresses duplicate send!
            async with sessions() as db:
                third = await email_reminders.sweep_deadline_emails(
                    db,
                    now=now_7d,
                    settings=_test_app_settings(push_notifications_enabled=False),
                    doc_mail_settings=_eea_smtp_settings(),
                )
                assert third.emails_sent == 0
                logs = list(await db.scalars(select(NotificationDeliveryLog)))
                assert len(logs) == 1
                assert logs[0].dedupe_key.startswith(f"email:{owner_id}:{co_open_id}:")

            # 4) Once MVA 1. termin 2026 is delivered (mottatt), evening-before (24h) is suppressed!
            async with sessions() as db:
                db.add(
                    MvaFiling(
                        company_id=co_open_id,
                        year=2026,
                        period_type=PeriodType.TO_MAANEDER.value,
                        period_index=1,
                        category="alminnelig",
                        status=FilingStatus.MOTTATT.value,
                        reference="00000000-0000-4000-8000-000000000001",
                        melding_xml="<mva/>",
                        content_hash="0" * 64,
                        fastsatt_merverdiavgift=Decimal("0.00"),
                        lines=[],
                        validation_status="validertOK",
                        validation_xml="<ok/>",
                    )
                )
                await db.commit()
                now_24h = datetime(2026, 4, 9, 18, 30, tzinfo=OSLO)
                after_filed = await email_reminders.sweep_deadline_emails(
                    db,
                    now=now_24h,
                    settings=_test_app_settings(),
                    doc_mail_settings=_eea_smtp_settings(),
                )
                assert after_filed.emails_sent == 0
        finally:
            await engine.dispose()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 5. One-click unsubscribe: HEAD scanner guard, GET HTML, RFC 8058 POST, tampering
# ---------------------------------------------------------------------------


def test_one_click_unsubscribe_head_get_post_and_token_validation(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="unsub-user@bedrift.no", full_name="Silje Solberg")
    user_id = int(reg["user"]["id"])

    # Enable deadline email reminders via API.
    upd = write(
        client,
        "PATCH",
        "/api/v1/account/notifications/preferences",
        json={"deadline_email_enabled": True},
    )
    assert upd.status_code == 200
    assert upd.json()["deadline_email_enabled"] is True

    token = email_reminders.mint_unsubscribe_token(user_id)
    unsub_path = f"/api/v1/account/notifications/deadline-email/unsubscribe?token={token}"

    # HEAD probe (mail scanner) returns 200 and MUST NOT mutate preferences!
    head_res = client.head(unsub_path)
    assert head_res.status_code == 200
    assert (
        client.get("/api/v1/account/notifications/preferences").json()["deadline_email_enabled"]
        is True
    )

    # Tampered / missing / expired tokens -> 400 on GET and POST, no mutation.
    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    bad_get = client.get(
        f"/api/v1/account/notifications/deadline-email/unsubscribe?token={tampered}"
    )
    assert bad_get.status_code == 400
    assert "text/html" in bad_get.headers["content-type"]
    _assert_clean_nb_copy(bad_get.text)

    bad_post = client.post(
        f"/api/v1/account/notifications/deadline-email/unsubscribe?token={tampered}",
        content="List-Unsubscribe=One-Click",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert bad_post.status_code == 400
    assert bad_post.json()["code"] == "invalid_unsubscribe_token"

    expired_token = email_reminders.mint_unsubscribe_token(
        user_id, now=utc_now() - timedelta(days=200)
    )
    expired_post = client.post(
        f"/api/v1/account/notifications/deadline-email/unsubscribe?token={expired_token}",
        content="List-Unsubscribe=One-Click",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert expired_post.status_code == 400
    assert (
        client.get("/api/v1/account/notifications/preferences").json()["deadline_email_enabled"]
        is True
    )

    # Log out so unsubscribe calls are strictly unauthenticated (no cookies, no Origin!).
    write(client, "POST", "/api/v1/auth/logout")

    # GET renders a read-only 1-click POST confirmation form (safe against email link scanners).
    get_res = client.get(unsub_path)
    assert get_res.status_code == 200
    assert "text/html" in get_res.headers["content-type"]
    assert "default-src 'none'" in get_res.headers["content-security-policy"]
    assert '<form method="POST"' in get_res.text
    _assert_clean_nb_copy(get_res.text)

    async def _check_flag(expected: bool) -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                prefs = await db.scalar(
                    select(NotificationPreference).where(NotificationPreference.user_id == user_id)
                )
                assert prefs is not None
                assert prefs.deadline_email_enabled is expected
        finally:
            await engine.dispose()

    # GET MUST NOT mutate preferences.
    asyncio.run(_check_flag(True))

    # Submitting the browser confirmation form (ui=1) returns confirmation HTML and disables emails.
    form_res = client.post(
        "/api/v1/account/notifications/deadline-email/unsubscribe",
        content=f"token={token}&ui=1",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert form_res.status_code == 200
    assert "text/html" in form_res.headers["content-type"]
    assert "avmeldt" in form_res.text.lower() or "meldt av" in form_res.text.lower()
    _assert_clean_nb_copy(form_res.text)
    asyncio.run(_check_flag(False))

    # Re-enable directly, then verify RFC 8058 POST with List-Unsubscribe=One-Click!
    async def _reenable() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                prefs = await db.scalar(
                    select(NotificationPreference).where(NotificationPreference.user_id == user_id)
                )
                assert prefs is not None
                prefs.deadline_email_enabled = True
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(_reenable())

    post_res = client.post(
        unsub_path,
        content="List-Unsubscribe=One-Click",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert post_res.status_code == 200
    assert post_res.json() == {"unsubscribed": True}
    asyncio.run(_check_flag(False))


def test_unsubscribe_token_rotation_and_production_fail_closed() -> None:
    prod_db = "postgresql+asyncpg://prod_user:strong_prod_secret@db.internal:5432/myntos"
    old_key = Fernet.generate_key().decode("ascii")
    new_key = Fernet.generate_key().decode("ascii")
    old_cfg = Settings(
        environment="production",
        database_url=prod_db,
        data_encryption_key=old_key,
    )
    rotated_cfg = Settings(
        environment="production",
        database_url=prod_db,
        data_encryption_key=new_key,
        data_encryption_legacy_keys=old_key,
    )
    unconfigured_prod = Settings(
        environment="production",
        database_url=prod_db,
        data_encryption_key="",
        storage_encryption_key="",
        totp_encryption_key="",
        government_token_key="",
        webhook_encryption_key="",
        payroll_pii_encryption_key="",
    )

    with pytest.raises(email_reminders.UnsubscribeKeyNotConfiguredError):
        email_reminders.mint_unsubscribe_token(7, settings=unconfigured_prod)

    token = email_reminders.mint_unsubscribe_token(7, settings=old_cfg)
    assert email_reminders.verify_unsubscribe_token(token, settings=rotated_cfg) == 7


# ---------------------------------------------------------------------------
# 6. Bilingual nb/en + brand plugin clamping + GDPR erasure cleanup
# ---------------------------------------------------------------------------


def test_bilingual_rendering_brand_clamping_and_zero_amounts() -> None:
    frist = Frist(
        kind=Kind.MVA_MELDING,
        deadline=date(2026, 4, 10),
        label="Mva-melding for 1. termin 2026 (januar-februar)",
        year=2026,
        recipient=Recipient.SKATTEETATEN,
        files_from_myntos=True,
        done=False,
        termin=1,
    )
    item = deadline_rules.DueDeadlineNotification(
        company_id=10,
        frist=frist,
        stage=deadline_rules.DeadlineStage.REMINDER_24H,
        event_key=deadline_rules.deadline_event_key(
            10, frist, deadline_rules.DeadlineStage.REMINDER_24H
        ),
        time_sensitive=True,
        route="/frister/mva",
    )
    now = datetime(2026, 4, 9, 18, 15, tzinfo=OSLO)

    user_nb = User(id=1, email="nb@bedrift.no", full_name="Kari Nordmann", preferred_language="nb")
    user_en = User(id=2, email="en@bedrift.no", full_name="Alex Smith", preferred_language="en")

    rendered_nb = email_reminders.render_deadline_reminder_email(
        user=user_nb, company_name="Nordmann <AS>", item=item, now=now
    )
    rendered_en = email_reminders.render_deadline_reminder_email(
        user=user_en, company_name="Nordmann <AS>", item=item, now=now
    )

    assert rendered_nb.language == "nb"
    assert rendered_en.language == "en"
    _assert_clean_nb_copy(rendered_nb.subject)
    _assert_clean_nb_copy(rendered_nb.text_body)
    assert "Frist i morgen" in rendered_nb.subject
    assert "Due tomorrow" in rendered_en.subject
    assert "Nordmann &lt;AS&gt;" in rendered_nb.html_body
    assert "kr" not in rendered_nb.text_body.lower().split()
    assert rendered_nb.frister_url == "https://myntos.no/frister/"
    parsed_unsub = urlparse(rendered_nb.unsubscribe_url)
    assert parsed_unsub.path == "/api/v1/account/notifications/deadline-email/unsubscribe"
    assert "token" in parse_qs(parsed_unsub.query)
    assert len(rendered_nb.inline_images) == 1

    # Single-language sibling brand clamps English user cleanly to Norwegian Bokmål
    # and renders its own brand name, domain, and colors.
    class _SingleLangBrandPlugin(ext.BaseMyntosPlugin):
        name = "test-brand-clamp"
        priority = 999

        def brand_config(self) -> ext.BrandConfig:
            return ext.BrandConfig(
                name="TestRegnskap",
                website_url="https://testregnskap.no",
                public_api_url="https://api.testregnskap.no",
                ink_color="#111111",
                accent_color="#2255aa",
                button_color="#2255aa",
                supported_languages=("nb",),
            )

    ext.register_plugin(_SingleLangBrandPlugin())
    try:
        clamped = email_reminders.render_deadline_reminder_email(
            user=user_en, company_name="Test AS", item=item, now=now
        )
        assert clamped.language == "nb"
        assert clamped.frister_url == "https://testregnskap.no/frister/"
        assert clamped.unsubscribe_url.startswith(
            "https://api.testregnskap.no/api/v1/account/notifications/deadline-email/unsubscribe?"
        )
        assert "TestRegnskap" in clamped.html_body
        assert "#2255aa" in clamped.html_body
        _assert_clean_nb_copy(clamped.text_body)
    finally:
        ext.clear_plugins()


def test_gdpr_erasure_removes_deadline_email_preferences_and_delivery_logs(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="gdpr-email-rem@bedrift.no", full_name="Gunn GDPR")
    user_id = int(reg["user"]["id"])
    company = create_company(client, _org_id(reg), name="Gunn Empty AS")
    cid = int(company["id"])
    token = email_reminders.mint_unsubscribe_token(user_id)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                user = await db.get(User, user_id)
                assert user is not None
                await notifications_service.update_preferences(
                    db,
                    user,
                    deadline_email_enabled=True,
                    deadline_email_stages=["reminder_7d", "reminder_24h"],
                    muted_company_ids=[cid],
                )
                db.add(
                    NotificationDeliveryLog(
                        dedupe_key=f"email:{user_id}:{cid}:frist:{cid}:mva_melding:2026:1:default:reminder_7d",
                        user_id=user_id,
                        company_id=cid,
                        category="deadlines",
                        event_type="email_deadline_reminder_7d",
                        status="sent",
                    )
                )
                await db.commit()

                await erasure.erase_account(db, user)
                await db.commit()

                assert (
                    await db.scalar(
                        select(NotificationPreference).where(
                            NotificationPreference.user_id == user_id
                        )
                    )
                    is None
                )
                assert (
                    await db.scalar(
                        select(NotificationDeliveryLog).where(
                            NotificationDeliveryLog.user_id == user_id
                        )
                    )
                    is None
                )
        finally:
            await engine.dispose()

    asyncio.run(_run())

    # Clicking an old unsubscribe link after GDPR erasure returns 200 cleanly (no FK crash).
    post_erasure = client.get(
        f"/api/v1/account/notifications/deadline-email/unsubscribe?token={token}"
    )
    assert post_erasure.status_code == 200


def test_sweep_commits_each_delivery_before_smtp_so_later_error_never_duplicates(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An exception on recipient #2 must never roll back recipient #1's committed dedupe log."""
    reg1 = register(client, email="first-rec@bedrift.no", full_name="Første Mottaker")
    u1_id = int(reg1["user"]["id"])
    co = create_company(client, _org_id(reg1), name="To Mottakere AS", vat_registered=True)
    cid = int(co["id"])
    write(client, "POST", "/api/v1/auth/logout")
    reg2 = register(client, email="second-rec@bedrift.no", full_name="Andre Mottaker")
    u2_id = int(reg2["user"]["id"])

    delivered: list[str] = []
    fail_second = {"boom": True}

    async def _fake_send(**kwargs: Any) -> EeaReminderMailResult:
        recipient = str(kwargs["recipient_email"])
        if recipient == "second-rec@bedrift.no" and fail_second["boom"]:
            raise RuntimeError("simulated SMTP crash on second recipient")
        delivered.append(recipient)
        return EeaReminderMailResult(sent=True, provider="smtp")

    monkeypatch.setattr(doc_mail, "send_eea_reminder_email", _fake_send)
    now_7d = datetime(2026, 4, 3, 9, 15, tzinfo=OSLO)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                db.add(
                    CompanyMembership(
                        company_id=cid,
                        user_id=u2_id,
                        role=OrganizationRole.ADMIN.value,
                    )
                )
                for uid in (u1_id, u2_id):
                    u = await db.get(User, uid)
                    assert u is not None
                    u.email_verified_at = utc_now()
                    db.add(
                        NotificationPreference(
                            user_id=uid,
                            enabled=False,
                            deadline_email_enabled=True,
                            deadline_email_stages="reminder_7d",
                        )
                    )
                await db.commit()

            async with sessions() as db:
                first_run = await email_reminders.sweep_deadline_emails(
                    db,
                    now=now_7d,
                    settings=_test_app_settings(),
                    doc_mail_settings=_eea_smtp_settings(),
                )
                assert first_run.emails_sent == 1
                assert first_run.emails_failed == 1
                assert delivered == ["first-rec@bedrift.no"]

            # Next sweep must NOT re-send to recipient #1 (its dedupe row survived rollback).
            fail_second["boom"] = False
            async with sessions() as db:
                second_run = await email_reminders.sweep_deadline_emails(
                    db,
                    now=now_7d,
                    settings=_test_app_settings(),
                    doc_mail_settings=_eea_smtp_settings(),
                )
                assert second_run.emails_sent == 0
                assert delivered == ["first-rec@bedrift.no"]
                rows = list(
                    await db.scalars(
                        select(NotificationDeliveryLog).where(
                            NotificationDeliveryLog.company_id == cid
                        )
                    )
                )
                statuses = {row.user_id: row.status for row in rows}
                assert statuses == {u1_id: "sent", u2_id: "failed"}
        finally:
            await engine.dispose()

    asyncio.run(_run())
