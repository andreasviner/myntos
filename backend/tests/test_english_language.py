"""English language support across backend i18n, API, emails, OIDC, AI, and PDFs.

Myntos defaults to Norwegian Bokmål (``nb``) so existing callers and public SEO
stay completely unchanged. When a request sends ``Accept-Language: en`` or
``X-Myntos-Language: en`` (or when the signed-in user has saved
``preferred_language = "en"``), API errors, device descriptions, emails,
BankID / ID-porten ``ui_locales``, KI prompts/notices, and generated PDFs
respond in English.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from myntos.auth.devices import describe_device
from myntos.auth.idporten.client import IdPortenClient
from myntos.auth.oidc.client import OidcClient, ProviderConfig
from myntos.core import i18n
from myntos.core.clock import utc_now
from myntos.core.error_messages_en import translate_error_detail, translate_http_detail
from myntos.domain.faktura.models import ReminderKind, SalesDocument
from myntos.domain.faktura.reminders_pdf import render_reminder
from myntos.domain.identity.account_mail import (
    bankid_sign_in_mail,
    password_reset_mail,
    switch_to_email_mail,
    switched_to_bankid_mail,
    verification_mail,
)
from myntos.domain.identity.agent_key_mail import (
    integration_key_created_mail,
    integration_key_stopped_mail,
    key_created_mail,
    key_first_used_mail,
    key_stopped_mail,
)
from myntos.domain.identity.invitation_mail import ROLE_WORDS_EN, invitation_mail
from myntos.domain.identity.models import AgentKeyStop, OrganizationRole
from myntos.domain.lonn.payslip_pdf import PayslipData, render_payslip_pdf
from tests.conftest import PASSWORD, register, write

# --- Core i18n parsing and precedence --------------------------------------------


def test_parse_accept_language_respects_quality_and_defaults_to_none() -> None:
    assert i18n.parse_accept_language(None) is None
    assert i18n.parse_accept_language("") is None
    assert i18n.parse_accept_language("nb-NO,nb;q=0.9,en;q=0.8") == "nb"
    assert i18n.parse_accept_language("nn-NO,en;q=0.8") == "nb"
    assert i18n.parse_accept_language("en-US,en;q=0.9,nb;q=0.5") == "en"
    assert i18n.parse_accept_language("fr-FR,en-GB;q=0.8") == "en"
    assert i18n.parse_accept_language("de-DE,fr;q=0.9") is None
    assert i18n.parse_accept_language("en;q=0,nb;q=0.5") == "nb"


def test_normalize_language_and_precedence() -> None:
    assert i18n.normalize_language("en") == "en"
    assert i18n.normalize_language("en-GB") == "en"
    assert i18n.normalize_language("nb") == "nb"
    assert i18n.normalize_language("no") == "nb"
    assert i18n.normalize_language("fr") == "nb"
    assert i18n.normalize_language(None) == "nb"

    lang_tok = i18n._current_lang.set("nb")
    exp_tok = i18n._explicit_header.set(False)
    try:
        assert i18n.current_language() == "nb"
        assert i18n.pick_language(user_language="en") == "en"
        i18n.set_language_from_user("en")
        assert i18n.current_language() == "en"
    finally:
        i18n._current_lang.reset(lang_tok)
        i18n._explicit_header.reset(exp_tok)

    # An explicit header wins over the saved account preference.
    lang_tok = i18n._current_lang.set("nb")
    exp_tok = i18n._explicit_header.set(True)
    try:
        assert i18n.current_language() == "nb"
        i18n.set_language_from_user("en")
        assert i18n.current_language() == "nb"
        assert i18n.pick_language(user_language="en") == "nb"
    finally:
        i18n._current_lang.reset(lang_tok)
        i18n._explicit_header.reset(exp_tok)


# --- API preference persistence & English error responses ------------------------


def test_account_language_preference_roundtrip_and_validation(client: TestClient) -> None:
    session = register(client, "english@example.no", full_name="Ada Lovelace")
    assert session["user"]["preferred_language"] == "nb"

    res = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"preferred_language": "en"},
    )
    assert res.status_code == 200, res.text
    assert res.json() == {"preferred_language": "en"}

    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["preferred_language"] == "en"

    # Invalid language is rejected by Pydantic validation.
    bad = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"preferred_language": "sv"},
    )
    assert bad.status_code == 422

    # Switch back to Norwegian.
    back = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"preferred_language": "nb"},
    )
    assert back.status_code == 200
    assert back.json() == {"preferred_language": "nb"}


def test_register_stores_preferred_language_from_body(client: TestClient) -> None:
    resp = write(
        client,
        "POST",
        "/api/v1/auth/register",
        json={
            "email": "from-body@example.no",
            "password": PASSWORD,
            "full_name": "Grace Hopper",
            "preferred_language": "en",
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["user"]["preferred_language"] == "en"


def test_api_error_messages_translate_for_english_requests(client: TestClient) -> None:
    # Default Norwegian response is preserved verbatim.
    nb_resp = client.get("/api/v1/auth/me")
    assert nb_resp.status_code == 401
    assert "ikke innlogget" in nb_resp.json()["detail"].lower()

    # Accept-Language: en returns an English message.
    en_resp = client.get("/api/v1/auth/me", headers={"Accept-Language": "en-US,en;q=0.9"})
    assert en_resp.status_code == 401
    assert "not signed in" in en_resp.json()["detail"].lower()

    # Invalid credentials in English
    bad_login = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "nobody@example.no", "password": "wrong-password-123"},
        headers={"Accept-Language": "en"},
    )
    assert bad_login.status_code == 401
    assert "incorrect email address or password" in bad_login.json()["detail"].lower()


def test_error_translator_covers_exact_regex_and_code_fallbacks() -> None:
    assert (
        "already"
        in translate_error_detail(
            "email_already_registered", "e-postadressen er allerede i bruk", language="en"
        ).lower()
    )
    assert (
        "locked"
        in translate_error_detail(
            "period_locked", "perioden 2026-03 er låst", language="en"
        ).lower()
    )
    assert translate_http_detail("ikke innlogget", language="en") == "Not signed in."
    assert translate_http_detail("ikke innlogget", language="nb") == "ikke innlogget"
    assert (
        translate_error_detail(
            "invalid_payroll_data",
            "skattesatser og trekktabeller for inntektsåret 2028 er ikke lagt inn "
            "(støttede år: 2025-2027).",
            language="en",
        )
        == "Tax rates and withholding tables for income year 2028 are not configured "
        "(supported years: 2025-2027)."
    )
    assert (
        translate_error_detail(
            "invalid_payroll_data",
            "arbeidsgiveravgiftssatser for inntektsåret 2028 er ikke lagt inn "
            "(støttede år: 2025-2027).",
            language="en",
        )
        == "Employer national insurance (AGA) rates for income year 2028 are not configured "
        "(supported years: 2025-2027)."
    )
    assert (
        translate_error_detail(
            "invalid_payroll_data",
            "grunnbeløp (1G) for inntektsåret 2028 er ikke lagt inn (støttede år: 2023-2027).",
            language="en",
        )
        == "National Insurance basic amount (1G) for income year 2028 is not configured "
        "(supported years: 2023-2027)."
    )
    assert (
        translate_http_detail(
            "Klarte ikke å hente skattemelding for 2025 fra Skatteetaten: timeout",
            language="en",
        )
        == "Could not fetch tax return for 2025 from Skatteetaten: timeout"
    )
    assert (
        translate_http_detail(
            "innlogging med ID-porten er ikke satt opp",
            language="en",
        )
        == "Sign-in with ID-porten is not configured in this deployment."
    )
    assert (
        translate_http_detail(
            "for mange innloggingsforsøk med passnøkkel. Vent et øyeblikk og prøv igjen.",
            language="en",
        )
        == "Too many passkey sign-in attempts. Wait a moment and try again."
    )


def test_every_error_catalog_code_has_english_translation() -> None:
    from myntos.api.errors import error_catalog
    from myntos.core.error_messages_en import _BY_CODE_EN

    missing = sorted({code for code, _, _ in error_catalog()} - set(_BY_CODE_EN))
    assert missing == [], f"Missing English translations in _BY_CODE_EN: {missing}"


# --- Device descriptions ---------------------------------------------------------


def test_describe_device_supports_english() -> None:
    firefox = "Mozilla/5.0 (X11; Linux x86_64; rv:131.0) Gecko/20100101 Firefox/131.0"
    assert describe_device(firefox, language="nb") == "Firefox på Linux"
    assert describe_device(firefox, language="en") == "Firefox on Linux"
    assert describe_device("curl/8.5.0", language="en") == "Script or program"
    assert describe_device("MyntosMobile/1.0 (iOS)", language="en") == "Myntos app on iOS"
    assert describe_device(None, language="en") is None


# --- Emails (account, invitation, agent/integration keys, KI invoice) ------------


def test_account_emails_in_english() -> None:
    expires_at = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    v = verification_mail(
        to="ada@example.no",
        full_name="Ada Lovelace",
        url="https://myntos.no/bekreft-epost/?token=abc",
        expires_at=expires_at,
        language="en",
    )
    assert "Confirm your email address" in v.subject
    assert "Hi Ada," in v.text
    assert v.html and "Confirm email address" in v.html

    r = password_reset_mail(
        to="ada@example.no",
        full_name="Ada Lovelace",
        url="https://myntos.no/nytt-passord/?token=abc",
        minutes=60,
        language="en",
    )
    assert "password" in r.subject.lower()
    assert "60" in r.text

    b = bankid_sign_in_mail(
        to="ada@example.no",
        full_name="Ada Lovelace",
        url="https://myntos.no/logg-inn/",
        language="en",
    )
    assert "BankID" in b.subject
    assert "BankID" in b.text

    sw_email = switch_to_email_mail(
        to="ada@example.no",
        full_name="Ada Lovelace",
        url="https://myntos.no/bytt-til-epost/?token=abc",
        minutes=60,
        language="en",
    )
    assert "email" in sw_email.subject.lower()
    assert "60" in sw_email.text

    sw_bankid = switched_to_bankid_mail(
        to="ada@example.no",
        full_name="Ada Lovelace",
        url="https://myntos.no/logg-inn/",
        language="en",
    )
    assert "BankID" in sw_bankid.subject


def test_invitation_email_in_english_covers_all_roles() -> None:
    assert set(ROLE_WORDS_EN) == set(OrganizationRole)
    mail = invitation_mail(
        to="ola@example.no",
        recipient_name="Ola Nordmann",
        company="Fjord Tech AS",
        role=OrganizationRole.ADMIN,
        inviter_name="Kari Nordmann",
        inviter_email="kari@example.no",
        invite_url="https://myntos.no/invitasjon/?token=xyz",
        expires_at=datetime(2026, 6, 15, 12, 0, tzinfo=UTC),
        language="en",
    )
    assert "Fjord Tech AS" in mail.subject
    assert "administrator" in mail.text
    assert "15 June 2026" in mail.text
    assert mail.html and "Open the books for Fjord Tech AS" in mail.html


def test_agent_and_integration_key_emails_in_english() -> None:
    m1 = key_created_mail(
        to="ada@example.no",
        full_name="Ada Lovelace",
        key_name="Nightly bot",
        company_name="Fjord Tech AS",
        url="https://myntos.no/utvikler/",
        language="en",
    )
    assert "New AI agent key" in m1.subject
    assert "Nightly bot" in m1.text

    m2 = key_first_used_mail(
        to="ada@example.no",
        full_name="Ada Lovelace",
        key_name="Nightly bot",
        company_name="Fjord Tech AS",
        client="Claude Code",
        url="https://myntos.no/utvikler/",
        language="en",
    )
    assert "now in use" in m2.subject
    assert "Claude Code" in m2.text

    m3 = key_stopped_mail(
        to="ada@example.no",
        full_name="Ada Lovelace",
        key_name="Nightly bot",
        company_name="Fjord Tech AS",
        reason=AgentKeyStop.REUSE,
        url="https://myntos.no/utvikler/",
        language="en",
    )
    assert "stopped" in m3.subject.lower()

    m4 = integration_key_created_mail(
        to="ada@example.no",
        full_name="Ada Lovelace",
        key_name="CRM sync",
        company_name="Fjord Tech AS",
        url="https://myntos.no/utvikler/",
        language="en",
    )
    assert "New integration key" in m4.subject

    m5 = integration_key_stopped_mail(
        to="ada@example.no",
        full_name="Ada Lovelace",
        key_name="CRM sync",
        company_name="Fjord Tech AS",
        reason=AgentKeyStop.REFUSALS,
        url="https://myntos.no/utvikler/",
        language="en",
    )
    assert "stopped" in m5.subject.lower()


# --- BankID & ID-porten ui_locales -----------------------------------------------


@pytest.mark.anyio
async def test_oidc_and_idporten_authorization_urls_carry_english_ui_locales() -> None:
    metadata = {
        "issuer": "https://auth.example.no",
        "authorization_endpoint": "https://auth.example.no/authorize",
        "token_endpoint": "https://auth.example.no/token",
        "jwks_uri": "https://auth.example.no/jwks",
    }
    client = OidcClient(
        ProviderConfig(
            code="bankid",
            label="BankID",
            scope="openid",
            client_id="cid",
            client_secret="sec",
            redirect_uri="https://myntos.no/cb",
            well_known_url="https://auth.example.no/.well-known/openid-configuration",
            authorization_params={"ui_locales": "nb"},
        )
    )
    client._metadata = metadata
    client._metadata_fetched_at = utc_now()

    url_nb = await client.authorization_url(state="s1", nonce="n1", code_challenge="c1")
    url_en = await client.authorization_url(
        state="s1", nonce="n1", code_challenge="c1", ui_locales="en"
    )
    assert "ui_locales=nb" in url_nb
    assert "ui_locales=en" in url_en

    idporten = IdPortenClient(
        client_id="cid",
        client_secret="sec",
        redirect_uri="https://myntos.no/idporten/cb",
        well_known_url="https://idporten.example.no/.well-known/openid-configuration",
        scope="openid",
        acr_values="idporten-loa-high",
    )
    idporten._metadata = metadata
    idporten._metadata_fetched_at = utc_now()
    idp_en = await idporten.authorization_url(
        state="s2", nonce="n2", code_challenge="c2", ui_locales="en"
    )
    assert "ui_locales=en" in idp_en


# --- PDFs: Payslip & Payment Reminder in English ---------------------------------


def test_payslip_and_reminder_pdfs_render_in_english() -> None:
    payslip = render_payslip_pdf(
        PayslipData(
            company_name="Fjord Tech AS",
            company_orgnr="912345678",
            company_address="Storgata 1, 0155 Oslo",
            employee_name="Ada Lovelace",
            employee_number="1001",
            employee_bank_account="12345678901",
            fte_percent=Decimal("100"),
            period="2026-05",
            payday=date(2026, 5, 25),
            voucher_number="L-2026-05",
            is_june_settlement=False,
            halv_skatt=False,
            skattekort_type="tabellkort",
            skattekort_tabell="7100",
            skattekort_prosent=None,
            base_salary=Decimal("55000.00"),
            bonus=Decimal("0.00"),
            other_taxable=Decimal("0.00"),
            vacation_deduction=Decimal("0.00"),
            holiday_pay_payout=Decimal("0.00"),
            gross_salary=Decimal("55000.00"),
            forskuddstrekk=Decimal("16500.00"),
            net_pay=Decimal("38500.00"),
            feriepenger_basis=Decimal("55000.00"),
            feriepenger_rate=Decimal("12.00"),
            feriepenger_accrued=Decimal("6600.00"),
            otp_amount=Decimal("1100.00"),
            ytd_gross=Decimal("275000.00"),
            ytd_forskuddstrekk=Decimal("82500.00"),
            ytd_feriepenger_basis=Decimal("275000.00"),
            ytd_feriepenger_accrued=Decimal("33000.00"),
        ),
        language="en",
    )
    assert payslip.startswith(b"%PDF-")
    assert b"PAYSLIP" in payslip
    assert b"Net pay" in payslip

    doc = SalesDocument(
        company_id=1,
        document_number="2026-100",
        issue_date=date(2026, 4, 1),
        due_date=date(2026, 4, 15),
        seller_name="Fjord Tech AS",
        seller_orgnr="912345678",
        buyer_name="Nordic Client Ltd",
        currency_code="NOK",
        language="en",
    )
    reminder = render_reminder(
        document=doc,
        kind=ReminderKind.INKASSOVARSEL,
        sequence_no=2,
        sent_date=date(2026, 5, 10),
        new_due_date=date(2026, 5, 24),
        invoice_total=Decimal("12500.00"),
        previously_paid=Decimal("0.00"),
        prior_charges=Decimal("0.00"),
        principal_amount=Decimal("12500.00"),
        fee_amount=Decimal("35.00"),
        interest_amount=Decimal("102.74"),
        interest_rate=Decimal("0.125"),
        interest_days=25,
        total_amount=Decimal("12637.74"),
    )
    assert reminder.startswith(b"%PDF-")
    assert b"DEBT COLLECTION NOTICE" in reminder
    assert b"Norwegian Debt Collection Act" in reminder
