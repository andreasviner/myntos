"""Tests ensuring standalone self-hosted deployments never leak hosted myntos.no URLs or break."""

from __future__ import annotations

import smtplib
from configparser import ConfigParser
from pathlib import Path
from typing import Literal
from unittest.mock import MagicMock

import pytest
from cryptography.fernet import Fernet
from starlette.requests import Request

from myntos.api.v1 import frister as frister_api
from myntos.api.v1 import mottak_helpers
from myntos.api.v1.koblinger import connections as koblinger_connections
from myntos.api.v1.koblinger import oauth as koblinger_oauth
from myntos.api.v1.oauth_mcp import discovery
from myntos.auth.oauth_mcp import mcp_widgets
from myntos.core import brand, mail
from myntos.core.config import Settings, active_app_root, get_settings
from myntos.domain.feedback.mail import feedback_notice, feedback_reply
from myntos.domain.feedback.models import FeedbackKind, FeedbackSource
from myntos.domain.ledger.models import Company
from myntos.domain.mottak.models import CompanyInboxAddress, SenderPolicy
from myntos.domain.notifications import email_reminders
from myntos.domain.server_errors.mail import Failure, failure_notice
from myntos.main import create_app
from myntos.saft.section_7_5 import render_section_7_5_text


def _selfhost_settings(
    *,
    environment: Literal["development", "test", "production"] = "production",
    frontend_base_url: str = "https://regnskap.example.no",
    public_api_base_url: str | None = None,
    mail_from: str | None = "regnskap@example.no",
    mail_reply_to: str | None = None,
    smtp_host: str | None = "smtp.example.no",
    storage_backend: Literal["local", "r2"] = "local",
) -> Settings:
    return Settings(
        environment=environment,
        database_url="postgresql+asyncpg://myntos:strongpass@db:5432/myntos",
        frontend_base_url=frontend_base_url,
        public_api_base_url=public_api_base_url,
        cors_origins=[frontend_base_url],
        mail_from=mail_from,
        mail_reply_to=mail_reply_to,
        smtp_host=smtp_host,
        storage_backend=storage_backend,
        government_token_key=Fernet.generate_key().decode(),
    )


def test_brand_url_resolution_for_hosted_single_origin_and_split_origin() -> None:
    hosted = Settings(
        environment="production",
        database_url="postgresql+asyncpg://prod:secret@db.example:5432/myntos",
        frontend_base_url="https://myntos.no",
        cors_origins=["https://myntos.no"],
    )
    assert brand.is_self_hosted_deployment(hosted) is False
    assert brand.public_website_url(hosted) == "https://myntos.no"
    assert brand.public_api_url(hosted) == "https://api.myntos.no"
    assert brand.effective_contact_email(hosted) == "kontakt@myntos.no"
    assert brand.effective_trustpilot_url(hosted) == "https://no.trustpilot.com/review/myntos.no"

    single = _selfhost_settings()
    assert brand.is_self_hosted_deployment(single) is True
    assert brand.public_website_url(single) == "https://regnskap.example.no"
    assert brand.public_api_url(single) == "https://regnskap.example.no"
    assert brand.effective_contact_email(single) == "regnskap@example.no"
    assert brand.effective_trustpilot_url(single) is None
    assert (
        single.effective_altinn_system_redirect_url == "https://regnskap.example.no/organisasjon/"
    )
    assert (
        single.effective_ademico_webhook_url
        == "https://regnskap.example.no/api/v1/webhooks/ademico"
    )
    assert single.effective_ztl_webhook_url == "https://regnskap.example.no/api/v1/webhooks/ztl"

    split = _selfhost_settings(public_api_base_url="https://api.example.no")
    assert brand.is_self_hosted_deployment(split) is True
    assert brand.public_website_url(split) == "https://regnskap.example.no"
    assert brand.public_api_url(split) == "https://api.example.no"
    assert split.effective_ademico_webhook_url == "https://api.example.no/api/v1/webhooks/ademico"
    assert split.effective_ztl_webhook_url == "https://api.example.no/api/v1/webhooks/ztl"

    local_docker = _selfhost_settings(
        environment="development",
        frontend_base_url="http://localhost:8080",
    )
    assert brand.is_self_hosted_deployment(local_docker) is True
    assert brand.public_website_url(local_docker) == "http://localhost:8080"
    assert brand.public_api_url(local_docker) == "http://localhost:8080"


def test_selfhost_cors_auto_includes_https_frontend_base_url() -> None:
    settings = Settings(
        environment="production",
        database_url="postgresql+asyncpg://myntos:strongpass@db:5432/myntos",
        frontend_base_url="https://regnskap.example.no",
        cors_origins=["http://localhost:4321"],
    )
    assert settings.all_cors_origins == ["https://regnskap.example.no"]


def test_blank_mail_reply_to_and_unauthenticated_smtp_relay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        smtp_host="mailpit.local",
        smtp_port=1025,
        smtp_tls_mode="none",
        smtp_username="",
        smtp_password=None,
        mail_from="regnskap@example.no",
        mail_reply_to="",
    )
    assert settings.mail_reply_to is None
    assert settings.smtp_username is None

    # Also verify blank env strings from `.env.example` (`SMTP_PASSWORD=`) skip login
    settings_from_env = Settings.model_validate(
        {
            "smtp_host": "mailpit.local",
            "smtp_port": 1025,
            "smtp_tls_mode": "none",
            "smtp_username": "",
            "smtp_password": "",
            "mail_from": "regnskap@example.no",
            "mail_reply_to": "",
        }
    )
    msg = mail.build_message(
        mail.Mail(to="kari@example.no", subject="Hei", text="Test"),
        settings_from_env,
    )
    assert "Reply-To" not in msg

    fake_smtp = MagicMock()
    fake_smtp.__enter__.return_value = fake_smtp
    monkeypatch.setattr(smtplib, "SMTP", lambda *a, **kw: fake_smtp)
    mailer = mail.SmtpMailer(settings_from_env)
    mailer._deliver(msg)
    fake_smtp.login.assert_not_called()
    fake_smtp.send_message.assert_called_once()


def test_relative_local_storage_paths_anchor_at_repo_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    other_cwd = tmp_path / "subdir"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)

    settings = Settings(
        local_storage_path=Path("./data/bilag"),
        local_working_path=Path("./data/working"),
    )
    assert settings.local_storage_path == (active_app_root() / "data" / "bilag").resolve()
    assert settings.local_working_path == (active_app_root() / "data" / "working").resolve()


def test_selfhost_routes_emails_openapi_and_section_7_5_use_custom_domain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _selfhost_settings(
        public_api_base_url="https://api.example.no",
        mail_from="regnskap@example.no",
        mail_reply_to="support@example.no",
    )
    monkeypatch.setattr("myntos.core.config.get_settings", lambda: cfg)
    monkeypatch.setattr("myntos.main.get_settings", lambda: cfg)
    monkeypatch.setattr("myntos.api.v1.frister.get_settings", lambda: cfg)
    monkeypatch.setattr("myntos.api.v1.mottak_helpers.get_settings", lambda: cfg)
    monkeypatch.setattr("myntos.api.v1.oauth_mcp.discovery.get_settings", lambda: cfg)

    # OpenAPI schema advertises self-hosted server and contact without myntos.no
    app = create_app()
    schema = app.openapi()
    assert schema["servers"] == [{"url": "https://api.example.no"}]
    assert schema["info"]["contact"]["url"] == "https://regnskap.example.no/api/"
    assert schema["info"]["contact"]["email"] == "support@example.no"
    assert schema["info"]["x-myntos-developer-portal"] == "https://regnskap.example.no/api/"
    assert schema["info"]["x-myntos-llms-txt"] == "https://regnskap.example.no/llms.txt"
    assert (
        schema["components"]["schemas"]["ApprovalPendingResponse"]["example"]["url"]
        == "https://regnskap.example.no/godkjenning/#godkjenning-42"
    )

    # Frister .ics feed + deadline reminder emails + koblinger + MCP widgets
    req = Request({"type": "http", "method": "GET", "scheme": "https", "path": "/", "headers": []})
    assert frister_api._feed_url(req, "tok123") == (
        "https://api.example.no/api/v1/frister/kalender/tok123.ics"
    )
    assert email_reminders.build_unsubscribe_url(1, settings=cfg).startswith(
        "https://api.example.no/api/v1/account/notifications/deadline-email/unsubscribe?token="
    )
    assert email_reminders.build_frister_url(settings=cfg) == "https://regnskap.example.no/frister/"
    assert koblinger_connections._public_api_url() == "https://api.example.no"
    assert koblinger_oauth._callback_redirect_uri() == (
        "https://api.example.no/api/v1/koblinger/oauth/callback"
    )
    assert koblinger_oauth._frontend_return_url({"ok": "1"}).startswith(
        "https://regnskap.example.no/organisasjon/"
    )
    widget_html = mcp_widgets.render_widget_html(mcp_widgets.WIDGET_SPECS[0].uri)
    assert widget_html is not None
    assert "https://regnskap.example.no/" in widget_html
    assert "https://myntos.no/" not in widget_html

    # Split-origin OAuth/MCP discovery trusts explicit PUBLIC_API_BASE_URL host
    split_req = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "http",
            "path": "/.well-known/oauth-authorization-server",
            "headers": [(b"host", b"api.example.no"), (b"x-forwarded-proto", b"https")],
            "server": ("api.example.no", 80),
        }
    )
    assert discovery._trusted_api_base(split_req) == "https://api.example.no"

    # Feedback & server error emails omit kontakt@myntos.no, Trustpilot, and Cloudflare wording
    reply = feedback_reply(
        to="bruker@example.no",
        number=7,
        kind=FeedbackKind.BUG,
        reply="Takk for beskjeden.",
    )
    assert reply.reply_to == "support@example.no"
    assert "kontakt@myntos.no" not in reply.text
    assert "trustpilot" not in reply.text.lower()
    assert "trustpilot" not in (reply.html or "").lower()

    notice = feedback_notice(
        to="ops@example.no",
        number=7,
        kind=FeedbackKind.BUG,
        source=FeedbackSource.PERSON,
        unread=1,
    )
    assert "Cloudflare" not in notice.text

    err_mail = failure_notice(
        to="ops@example.no",
        failures=[Failure(1, "myntos.api", "boom", "/api/v1/test", "RuntimeError")],
        open_now=1,
        page="https://regnskap.example.no/drift/",
    )
    assert "Cloudflare" not in err_mail.text

    # § 7-5 letter describes self-hosted local storage, never Lindeman/Cloudflare R2
    company = Company(name="Fjord AS", orgnr="910000012")
    letter = render_section_7_5_text(company)
    assert "https://regnskap.example.no" in letter
    assert "Lindeman Technologies" not in letter
    assert "Cloudflare R2" not in letter

    # Mottatt hides hosted @myntos.no when inbound email is unconfigured on self-hosted
    inbox = CompanyInboxAddress(
        company_id=1,
        local_part="fjord",
        enabled=True,
        sender_policy=SenderPolicy.ALLE_MED_VARSEL,
        allowed_senders_json="[]",
    )
    resp = mottak_helpers.build_settings_response(inbox, member_emails=frozenset())
    assert resp.available is False
    assert resp.address == ""
    assert resp.domain == ""


def test_alembic_percent_escaping_handles_url_encoded_passwords() -> None:
    parser = ConfigParser()
    parser.add_section("alembic")
    raw_url = "postgresql+asyncpg://myntos:p%40ss%2Fword%251@db:5432/myntos"
    parser.set("alembic", "sqlalchemy.url", raw_url.replace("%", "%%"))
    assert parser.get("alembic", "sqlalchemy.url") == raw_url


async def test_bank_pdf_standalone_refusal_does_not_claim_ki_ran(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a KI plugin, unstructured PDF refusal must not claim KI interpretation ran."""
    from myntos.domain.bank import pdf_import
    from myntos.domain.bank.errors import InvalidBankStatementError
    from myntos.domain.bilag import text as bilag_text

    async def _fake_extract(_content: bytes, *, max_pages: int = 50) -> bilag_text.ExtractedText:
        del max_pages
        return bilag_text.ExtractedText(
            text="Kontoutskrift uten strukturerte transaksjoner.",
            page_count=1,
            encrypted=False,
            unreadable=False,
        )

    monkeypatch.setattr(pdf_import, "validate_pdf_bytes", lambda _raw: None)
    monkeypatch.setattr(bilag_text, "extract_text_isolated", _fake_extract)

    async def _noop_ai(_text: str) -> str | None:
        return None

    with pytest.raises(InvalidBankStatementError) as exc_info:
        await pdf_import.parse_pdf_statement(b"%PDF-1.7\n", ai_extract_fn=_noop_ai)
    assert "KI-tolkning" not in str(exc_info.value)
    # Sanity check default settings remain untouched after monkeypatched tests
    assert get_settings().environment in {"development", "test", "production"}
