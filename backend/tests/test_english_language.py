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
from myntos.core.error_messages_en import (
    localize_list,
    localize_text,
    translate_error_detail,
    translate_http_detail,
)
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
    assert res.json() == {
        "preferred_language": "en",
        "hide_agent_invite_warning": False,
        "hide_psd2_payment_fee_confirm": False,
        "mottak_direct_account": False,
        "favorite_nav_paths": [],
    }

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
    assert back.json() == {
        "preferred_language": "nb",
        "hide_agent_invite_warning": False,
        "hide_psd2_payment_fee_confirm": False,
        "mottak_direct_account": False,
        "favorite_nav_paths": [],
    }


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
    assert (
        translate_error_detail(
            "invalid_feedback",
            "Skriv en gyldig e-postadresse, eller la feltet stå tomt.",
            language="en",
        )
        == "Enter a valid email address, or leave the field blank."
    )
    assert (
        translate_error_detail(
            "invalid_feedback",
            "Teksten kan være høyst 5000 tegn. Del det opp, eller skriv det viktigste først.",
            language="en",
        )
        == "The text can be at most 5000 characters. Split it up, or put the most important "
        "part first."
    )
    assert (
        translate_error_detail(
            "invalid_feedback",
            "Ukjent valideringsfeil.",
            language="en",
        )
        == "Please check your feedback input and try again."
    )
    assert (
        translate_error_detail(
            "released_email_missing",
            "kontoen har ingen e-postadresse ennå. Legg inn e-postadressen din under "
            "«Din konto» først.",
            language="en",
        )
        == "This account does not have an email address yet. "
        "Enter your email address under 'Your account' first."
    )
    assert (
        translate_error_detail(
            "email_already_verified",
            "e-postadressen er allerede bekreftet og kan ikke endres her",
            language="en",
        )
        == "This email address is already verified and cannot be changed here."
    )
    assert (
        translate_error_detail(
            "identity_not_found",
            "bare BankID-kontoer med ubekreftet e-postadresse kan oppdatere adressen her",
            language="en",
        )
        == "Only BankID accounts with an unconfirmed email address can update their address here."
    )
    assert (
        translate_error_detail(
            "email_already_registered",
            "det finnes allerede en konto med denne e-postadressen.",
            language="en",
        )
        == "An account with this email address already exists."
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
    assert "#token=" not in b.text

    b_release = bankid_sign_in_mail(
        to="ada@example.no",
        full_name=None,
        url="https://myntos.no/logg-inn/",
        release_url="https://myntos.no/frigjor-epost/#token=rel123",
        release_minutes=30,
        language="en",
    )
    assert b_release.text.startswith("Hi,\n")
    assert "https://myntos.no/frigjor-epost/#token=rel123" in b_release.text
    assert "30 minutes" in b_release.text
    assert "does not grant any access to the other account" in b_release.text
    assert "\u2014" not in b_release.text
    assert b_release.html is not None
    assert "Release email address" in b_release.html
    assert "https://myntos.no/frigjor-epost/#token=rel123" in b_release.html
    assert "\u2014" not in b_release.html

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


def test_supported_languages_clamping_pins_single_language_brands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Single-language brands (supported_languages=('nb',)) ignore English Accept-Language."""
    from myntos import ext

    nb_only = ext.BrandConfig(supported_languages=("nb",))
    monkeypatch.setattr(ext, "brand", lambda: nb_only)

    assert i18n.pick_language("en") == "nb"
    assert i18n.pick_language(user_language="en") == "nb"
    assert i18n.is_english("en") is False


def test_error_translator_handles_multi_cause_errors_and_case_folding() -> None:
    """Multi-cause error codes translate their exact reason instead of a misleading fallback."""
    cases = [
        ("invalid_credentials", "feil nåværende passord", "Incorrect current password."),
        (
            "invalid_credentials",
            "Apple delte ikke e-postadressen din. Prøv igjen og tillat deling av e-post.",
            "Apple did not share your email address. Try again and allow sharing your email.",
        ),
        (
            "invalid_invitation",
            "denne e-postadressen har allerede tilgang til selskapet",
            "This email address already has access to the company.",
        ),
        (
            "invalid_account_number",
            "bare en konto i klasse 1 (eiendeler) eller 2 (gjeld, som en driftskreditt) "
            "kan være en bankkonto",
            "Only an account in class 1 (assets) or class 2 (liabilities, such as a credit "
            "facility) can be marked as a bank account.",
        ),
        (
            "invalid_period_month",
            "året 1999 er utenfor gyldig område (2000-2100)",
            "Year 1999 is outside the valid range (2000-2100).",
        ),
        (
            "invalid_exchange_rate",
            "valutakurs må være 1 for leverandørfakturaer i NOK",
            "Exchange rate must be 1 for supplier invoices in NOK.",
        ),
        (
            "unsupported_document",
            "PDF-en er passordbeskyttet og kan ikke leses.",
            "The PDF is password-protected and cannot be read.",
        ),
        ("invalid_logo", "firmalogoen kan være maks 2 MB", "The company logo can be at most 2 MB."),
        (
            "account_in_use",
            "konto 1920 brukes av Myntos selv og kan ikke deaktiveres",
            "Account 1920 is used internally by Myntos and cannot be deactivated.",
        ),
        (
            "invalid_manual_voucher",
            "reverseringen må ha en begrunnelse",
            "Reversing a manual voucher requires a written reason.",
        ),
        (
            "no_depreciation",
            "ingen driftsmidler har månedlig regnskapsmessig avskrivning å føre for 2026-03",
            "No fixed assets have monthly accounting depreciation to post for 2026-03.",
        ),
        (
            "approval_required_before_payment",
            "krav nr. 7 krever godkjent attestering før bokføring eller utbetaling "
            "(regel «Store utlegg»). Send kravet til attestering og få det godkjent først",
            "Claim #7 requires purchase approval before posting or payout "
            "(rule 'Store utlegg'). Submit the claim for approval first.",
        ),
        (
            "work_shift_not_found",
            "vakten ble nettopp tatt av en annen ansatt",
            "This shift was just claimed by another employee.",
        ),
        (
            "employee_not_found",
            "brukerkontoen din er ikke koblet til en ansattprofil i dette selskapet",
            "Your user account is not linked to an employee profile in this company.",
        ),
        # Case/punctuation near-misses now match via folded exact lookup & IGNORECASE regexes.
        (
            "invalid_report_period",
            "fra-dato kan ikke være etter til-dato",
            "From-date cannot be after to-date.",
        ),
        (
            "weak_password",
            "passordet må være minst 12 tegn",
            "The password must be at least 12 characters long.",
        ),
        (
            "period_locked",
            "perioden 2026-03 er låst. En administrator eller eier må låse den opp først",
            "Period 2026-03 is locked. Unlock the period under Period lock to make changes.",
        ),
        (
            "closed_financial_year",
            "regnskapsåret 2025 er avsluttet og kan ikke endres",
            (
                "Financial year 2025 is closed. Reopen the year under Year-end closing "
                "to make changes."
            ),
        ),
    ]
    for code, nb_detail, expected_en in cases:
        assert translate_error_detail(code, nb_detail, language="en") == expected_en


def test_validation_422_and_email_typos_localize_cleanly(client: TestClient) -> None:
    """FastAPI 422s localize in nb/en, and invite/feedback typos return domain errors."""
    # Missing required body fields on a Norwegian request return Norwegian messages.
    nb_missing = write(client, "POST", "/api/v1/auth/login", json={})
    assert nb_missing.status_code == 422
    msgs_nb = [item["msg"] for item in nb_missing.json()["detail"]]
    assert all(msg == "Feltet må fylles ut." for msg in msgs_nb)

    # Same request in English preserves English Pydantic messages.
    en_missing = write(
        client, "POST", "/api/v1/auth/login", json={}, headers={"Accept-Language": "en"}
    )
    assert en_missing.status_code == 422
    msgs_en = [item["msg"] for item in en_missing.json()["detail"]]
    assert all("Field required" in msg for msg in msgs_en)

    # Short/truncated feedback reference returns 404 feedback_not_found, not 422.
    short_nb = client.get("/api/v1/tilbakemeldinger/abc")
    assert short_nb.status_code == 404
    assert short_nb.json()["code"] == "feedback_not_found"
    assert "referansen" in short_nb.json()["detail"].lower()

    short_en = client.get("/api/v1/tilbakemeldinger/abc", headers={"Accept-Language": "en"})
    assert short_en.status_code == 404
    assert short_en.json()["code"] == "feedback_not_found"
    assert "reference" in short_en.json()["detail"].lower()

    # InviteRequest typo (demo1©example.eu) returns localized domain 422 invalid_email.
    session = register(client, "invite-owner@example.no", full_name="Owner One")
    org_id = session["memberships"][0]["organization_id"]
    comp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "name": "Test AS",
            "is_private": True,
            "address_line": "Gata 1",
        },
    )
    assert comp.status_code == 201, comp.text
    company_id = comp.json()["id"]

    bad_invite_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={"email": "demo1©example.eu", "role": "member"},
    )
    assert bad_invite_nb.status_code == 422
    assert bad_invite_nb.json()["code"] == "invalid_email"
    assert "e-postadresse" in bad_invite_nb.json()["detail"].lower()

    bad_invite_en = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={"email": "demo1©example.eu", "role": "member"},
        headers={"Accept-Language": "en"},
    )
    assert bad_invite_en.status_code == 422
    assert bad_invite_en.json()["code"] == "invalid_email"
    assert bad_invite_en.json()["detail"] == "Enter a valid email address."

    # Custom validator ValueError translates cleanly in English without "Value error, " prefix.
    bad_key_en = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": "   ", "scopes": ["read"]},
        headers={"Accept-Language": "en"},
    )
    assert bad_key_en.status_code == 422
    assert bad_key_en.json()["detail"][0]["msg"] == "The key must have a name."

    bad_key_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": "   ", "scopes": ["read"]},
    )
    assert bad_key_nb.status_code == 422
    assert bad_key_nb.json()["detail"][0]["msg"] == "nøkkelen må ha et navn"


def test_body_size_limit_localizes_413_error(client: TestClient) -> None:
    """BodySizeLimitMiddleware localizes 413 responses from raw ASGI headers."""
    nb_resp = write(
        client,
        "POST",
        "/api/v1/tilbakemeldinger",
        content=b"{}",
        headers={"Content-Type": "application/json", "Content-Length": str(10 * 1024 * 1024)},
    )
    assert nb_resp.status_code == 413
    assert nb_resp.json()["code"] == "request_too_large"
    assert "forespørselen er større enn" in nb_resp.json()["detail"]

    en_resp = write(
        client,
        "POST",
        "/api/v1/tilbakemeldinger",
        content=b"{}",
        headers={
            "Content-Type": "application/json",
            "Content-Length": str(10 * 1024 * 1024),
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    assert en_resp.status_code == 413
    assert en_resp.json()["code"] == "request_too_large"
    assert en_resp.json()["detail"].startswith("The request exceeds ")


# --- localize_text / cashflow_import / payroll / A07 warnings --------------------


def test_localize_text_preserves_unknown_strings_and_translates_cashflow_import() -> None:
    """localize_text translates known NB text without ever clobbering unknown/EN strings."""
    assert localize_text("Already in English: IBAN is invalid.", language="en") == (
        "Already in English: IBAN is invalid."
    )
    assert localize_text("klar for bokføring", language="nb") == "klar for bokføring"

    cases = [
        ("klar for bokføring", "ready to post"),
        (
            "mulig duplikat av allerede bokført betaling",
            "possible duplicate of an already-posted payment",
        ),
        (
            "høy mva: overstiger vanlig sats for beløpet, avgiftsfritt fradrag føres på egen "
            "linje. Sjekk mot fakturaen",
            "high VAT: exceeds the standard rate for the amount; the VAT-free deduction is "
            "booked on a separate line. Check against the invoice",
        ),
        (
            "øresavrunding, justeres automatisk uten mva",
            "rounding difference, adjusted automatically without VAT",
        ),
        (
            "delvis mva, splittes automatisk i to linjer",
            "partial VAT, split automatically into two lines",
        ),
        ("bokført som bilag 42", "posted as voucher 42"),
        (
            "ugyldig retning 'Venstre' (bruk Inn eller Ut)",
            "invalid direction 'Venstre' (use In or Out)",
        ),
        (
            "ugyldig betalingsmåte 'Vipps' (bruk Bankkonto, Kredittkort eller Kontant)",
            "invalid payment method 'Vipps' (use Bank, Credit card, or Cash)",
        ),
        (
            "kategorien «Kraftfôr» krever tillegget «Landbruk»",
            'category "Kraftfôr" requires the "Landbruk" add-on',
        ),
        (
            "selskapet er ikke mva-registrert på denne datoen, så «Salg med mva» kan ikke "
            "brukes. Velg «Salg uten mva» i stedet.",
            'the company is not VAT-registered on this date, so "Salg med mva" cannot be '
            'used. Choose "Sales without VAT" instead.',
        ),
        (
            "kontoen for kategorien «Kontor» (6800) er deaktivert",
            'the account for category "Kontor" (6800) is deactivated',
        ),
        (
            "kategorien «Salg» gjelder «Inn», men retningen på raden er «Ut»",
            'category "Salg" is for "In", but the row direction is "Out"',
        ),
        (
            "kategorien «Kontor» gjelder «Ut», men retningen på raden er «Inn»",
            'category "Kontor" is for "Out", but the row direction is "In"',
        ),
        (
            "mva-kode 3 kan ikke brukes når selskapet ikke er mva-registrert på denne "
            "datoen (bruk 0)",
            "VAT code 3 cannot be used when the company is not VAT-registered on this date "
            "(use code 0).",
        ),
        (
            "mva-kode 3 kan ikke brukes når selskapet ikke er mva-registrert på denne "
            "datoen (bruk kode 0)",
            "VAT code 3 cannot be used when the company is not VAT-registered on this date "
            "(use code 0).",
        ),
        (
            "selskapet er oppløst, og regnskapet sluttet 31.12.2025; det går ikke an å føre "
            "etter det",
            "the company is dissolved, and the books ended on 31.12.2025; entries cannot be "
            "posted after that date",
        ),
        (
            "regnskapsåret 2024 er avsluttet",
            (
                "Financial year 2024 is closed. Reopen the year under Year-end closing "
                "to make changes."
            ),
        ),
        (
            "selskapets første regnskapsår i Myntos er 2025; det går ikke an å føre på 2024",
            "the company's first financial year in Myntos is 2025; entries cannot be posted "
            "in 2024",
        ),
        (
            "konto 1920 er deaktivert. Aktiver den i kontoplanen, eller velg en annen "
            "betalingsmåte",
            "Account 1920 is deactivated. Re-enable it in the chart of accounts, or choose "
            "another payment method.",
        ),
        (
            "motpartens navn er lengre enn 200 tegn",
            "Counterparty name exceeds 200 characters.",
        ),
    ]
    for nb_msg, expected_en in cases:
        assert localize_text(nb_msg, language="en") == expected_en

    # Payroll & A07 warnings localize via localize_list without mutating unknown items.
    warnings_en = localize_list(
        [
            "Forventer at feriepengeavsetning bokføres i perioden.",
            "Ada Lovelace mangler registrert skattekort: det trekkes 50 % skatt "
            "(skattebetalingsloven § 5-5).",
            "Hoppet over 2 inntektsmottaker(e) med ugyldig fødselsnummer eller "
            "D-nummer i A07-rapporten.",
        ],
        language="en",
    )
    assert warnings_en[0] == "Forventer at feriepengeavsetning bokføres i perioden."
    assert "no registered tax card" in warnings_en[1].lower() or "50%" in warnings_en[1].lower()
    assert (
        warnings_en[2] == "Skipped 2 income recipient(s) with an invalid Norwegian national ID "
        "or D-number in the A07 report."
    )


# --- Open Banking / ZTL FX pre-flight validation ---------------------------------


def test_validate_fx_payment_preserves_warnings_in_english(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """validate_cross_border_payment translates FX warnings without clobbering them."""
    from myntos.integrations import ztl_service

    session = register(client, "fx-en@example.no", full_name="FX Tester")
    org_id = session["memberships"][0]["organization_id"]
    comp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "name": "Nordic Export AS",
            "orgnr": "910000012",
            "address_line": "Havnegata 1",
        },
    )
    assert comp.status_code == 201, comp.text
    company_id = comp.json()["id"]

    fx_warning_nb = (
        "Dette er en terminbetaling (FWD) med bindende valutakursavtale. "
        "Kansellering etter godkjenning vil medføre kanselleringsgebyr."
    )
    friday_warning_nb = (
        "SPOT-betaling som opprettes fredag etter kl. 16:00 blir utført førstkommende mandag."
    )
    nb_error = "Forfallsdato for utenlandsbetaling kan ikke ligge tilbake i tid."
    en_ztl_error = "creditorBic: BIC must be 8 or 11 characters."

    async def _fake_preflight(*_args: object, **_kwargs: object) -> ztl_service.FxValidationResult:
        return ztl_service.FxValidationResult(
            valid=False,
            errors=(nb_error, en_ztl_error),
            warnings=(fx_warning_nb, friday_warning_nb),
            is_forward=True,
            ztl_request_id="req-fx-1",
        )

    monkeypatch.setattr(ztl_service, "validate_cross_border_payment_preflight", _fake_preflight)

    payload = {
        "item": {
            "creditor_name": "Acme GmbH",
            "creditor_account": "DE89370400440532013000",
            "amount": "1500.00",
            "due_date": "2026-06-15",
            "currency": "EUR",
            "creditor_country": "DE",
            "creditor_bic": "COBADEFFXXX",
        }
    }

    nb_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/valuta/valider",
        json=payload,
    )
    assert nb_resp.status_code == 200, nb_resp.text
    assert nb_resp.json()["warnings"] == [fx_warning_nb, friday_warning_nb]
    assert nb_resp.json()["errors"] == [nb_error, en_ztl_error]

    en_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/valuta/valider",
        json=payload,
        headers={"Accept-Language": "en"},
    )
    assert en_resp.status_code == 200, en_resp.text
    en_data = en_resp.json()
    assert len(en_data["warnings"]) == 2
    for warning in en_data["warnings"]:
        assert "Invalid Open Banking" not in warning
    assert "binding foreign-exchange contract" in en_data["warnings"][0]
    assert "Friday after 16:00" in en_data["warnings"][1]
    assert en_data["errors"][0] == "Due date for a cross-border payment cannot be in the past."
    assert en_data["errors"][1] == en_ztl_error


# --- Direct JSONResponse 422 / 502 error paths -----------------------------------


def test_direct_json_response_422_and_502_localize_in_english(client: TestClient) -> None:
    """Endpoints returning JSONResponse directly still localize detail & findings in EN."""
    import json

    from myntos.aksjonaer.models import AksjonaerFiling
    from myntos.api.v1 import aksjonaer, arsoppgjor, landbruk_arsoppgjor, mva, skattemelding
    from myntos.domain.arsoppgjor.findings import Finding as ArsoppgjorFinding
    from myntos.domain.arsoppgjor.findings import Severity as ArsoppgjorSeverity
    from myntos.domain.mva.models import MvaFiling
    from myntos.skattemelding.models import SkattemeldingFiling

    session = register(client, "direct-json-en@example.no", full_name="Json Tester")
    org_id = session["memberships"][0]["organization_id"]
    comp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "name": "Private Books",
            "is_private": True,
            "first_financial_year": 2026,
            "address_line": "Storgata 5",
        },
    )
    assert comp.status_code == 201, comp.text
    company_id = comp.json()["id"]

    # 1) manuelt-bilag 422 direct JSONResponse
    unbalanced_payload = {
        "occurred_on": "2026-03-15",
        "description": "Unbalanced test entry",
        "lines": [
            {"account_number": "1920", "debit": "1000.00", "credit": "0.00"},
            {"account_number": "3000", "debit": "0.00", "credit": "500.00"},
        ],
    }
    mb_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/manuelt-bilag",
        json=unbalanced_payload,
    )
    assert mb_nb.status_code == 422, mb_nb.text
    assert (
        "balanserer" in mb_nb.json()["detail"].lower()
        or "bilaget" in mb_nb.json()["detail"].lower()
    )

    mb_en = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/manuelt-bilag",
        json=unbalanced_payload,
        headers={"Accept-Language": "en"},
    )
    assert mb_en.status_code == 422, mb_en.text
    assert "cannot be posted" in mb_en.json()["detail"].lower()
    assert mb_en.json()["findings"]
    assert any(
        "balance" in item["message"].lower() or "debit" in item["message"].lower()
        for item in mb_en.json()["findings"]
    )

    # 2) saft/fil 422 direct JSONResponse (private company has no orgnr -> not exportable)
    saft_nb = client.get(f"/api/v1/companies/{company_id}/saft/fil?aar=2026")
    assert saft_nb.status_code == 422, saft_nb.text
    assert saft_nb.json()["code"] == "saft_not_exportable"
    assert "9-sifret organisasjonsnummer" in saft_nb.json()["detail"].lower()

    saft_en = client.get(
        f"/api/v1/companies/{company_id}/saft/fil?aar=2026",
        headers={"Accept-Language": "en"},
    )
    assert saft_en.status_code == 422, saft_en.text
    assert saft_en.json()["code"] == "saft_not_exportable"
    assert "9-digit organisation number" in saft_en.json()["detail"].lower()

    # 3) Direct 422/502 helpers in arsoppgjor, landbruk_arsoppgjor, mva, skattemelding, aksjonaer
    tok = i18n._current_lang.set("en")
    try:
        ars_resp = arsoppgjor._refused(
            "kan ikke avslutte 2025 ennå",
            "cannot_close",
            [
                ArsoppgjorFinding(
                    ArsoppgjorSeverity.FEIL,
                    "open_period",
                    "perioden 2025-12 er låst",
                )
            ],
        )
        ars_body = json.loads(bytes(ars_resp.body))
        assert ars_resp.status_code == 422
        assert "locked" in ars_body["findings"][0]["message"].lower()

        land_resp = landbruk_arsoppgjor._refused(
            "kan ikke avslutte 2025 ennå",
            "cannot_close",
            [
                ArsoppgjorFinding(
                    ArsoppgjorSeverity.FEIL,
                    "open_period",
                    "perioden 2025-12 er låst",
                )
            ],
        )
        land_body = json.loads(bytes(land_resp.body))
        assert land_resp.status_code == 422
        assert "locked" in land_body["findings"][0]["message"].lower()

        now_ts = utc_now()
        mva_filing = MvaFiling(
            id=1,
            company_id=company_id,
            year=2026,
            period_type="toMaaneder",
            period_index=1,
            category="alminnelig",
            status="feilet",
            fastsatt_merverdiavgift=Decimal("0.00"),
            lines=[],
            validation_status="feilet",
            validation_xml="",
            validated_at=now_ts,
            content_hash="0" * 64,
            error="opprettelse av instans: timeout",
            documents=[],
        )
        mva_resp = mva._failed(mva_filing, "opprettelse av instans: timeout")
        mva_body = json.loads(bytes(mva_resp.body))
        assert mva_resp.status_code == 502
        assert "nothing was submitted" in mva_body["detail"].lower()
        assert mva_body["filing"]["error"] == "instance creation failed: timeout"

        skatt_filing = SkattemeldingFiling(
            id=1,
            company_id=company_id,
            year=2025,
            status="feilet",
            validation_status="feilet",
            validation_xml="",
            validated_at=now_ts,
            aarsresultat=Decimal("0.00"),
            skattemessig_resultat=Decimal("0.00"),
            beregnet_skatt=Decimal("0.00"),
            has_auditor=False,
            answers={},
            findings=[],
            content_hash="0" * 64,
            error="asynkron validering feilet hos Skatteetaten",
            documents=[],
        )
        skatt_resp = skattemelding._failed(
            skatt_filing, "asynkron validering feilet hos Skatteetaten"
        )
        skatt_body = json.loads(bytes(skatt_resp.body))
        assert skatt_resp.status_code == 502
        assert "nothing was submitted" in skatt_body["detail"].lower()
        assert "asynchronous validation failed" in skatt_body["filing"]["error"].lower()

        aks_filing = AksjonaerFiling(
            id=1,
            company_id=company_id,
            share_class_id=1,
            share_class_code="A",
            year=2025,
            status="feilet",
            underskjema_count=1,
            findings=[],
            submitted_at=now_ts,
            error="opprettelse av instans: 503",
            documents=[],
        )
        aks_resp = aksjonaer._failed_submission(aks_filing, "opprettelse av instans: 503")
        aks_body = json.loads(bytes(aks_resp.body))
        assert aks_resp.status_code == 502
        assert aks_body["detail"] == "instance creation failed: 503"
        assert aks_body["filing"]["error"] == "instance creation failed: 503"
    finally:
        i18n._current_lang.reset(tok)


# --- High-traffic 2xx endpoints in English (and NB default preserved) ------------


def test_2xx_endpoints_localize_setup_mva_amelding_faktura_and_purring(
    client: TestClient,
) -> None:
    """High-traffic 2xx endpoints render English copy under Accept-Language: en."""
    session = register(client, "p1-en@example.no", full_name="P1 Tester")
    org_id = session["memberships"][0]["organization_id"]
    comp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "name": "Fjord Consult AS",
            "orgnr": "910000012",
            "first_financial_year": 2026,
            "address_line": "Fjordveien 1",
            "postal_code": "0150",
            "city": "Oslo",
        },
    )
    assert comp.status_code == 201, comp.text
    company_id = comp.json()["id"]

    # 1) /oppsett
    oppsett_nb = client.get(f"/api/v1/companies/{company_id}/oppsett")
    assert oppsett_nb.status_code == 200, oppsett_nb.text
    nb_titles = [step["title"] for step in oppsett_nb.json()["steps"]]
    assert "Legg til bankkonto" in nb_titles
    assert "Forretningsadresse" in nb_titles

    oppsett_en = client.get(
        f"/api/v1/companies/{company_id}/oppsett",
        headers={"Accept-Language": "en"},
    )
    assert oppsett_en.status_code == 200, oppsett_en.text
    en_titles = [step["title"] for step in oppsett_en.json()["steps"]]
    assert "Add bank account" in en_titles
    assert "Business address" in en_titles
    assert "Legg til bankkonto" not in en_titles

    # 2) /mva/termin (company is not VAT-registered -> returns blockers)
    mva_nb = client.get(f"/api/v1/companies/{company_id}/mva/termin?aar=2026&termin=1")
    assert mva_nb.status_code == 200, mva_nb.text
    assert any(
        "merverdiavgiftsregisteret" in b["message"].lower() for b in mva_nb.json()["blockers"]
    )

    mva_en = client.get(
        f"/api/v1/companies/{company_id}/mva/termin?aar=2026&termin=1",
        headers={"Accept-Language": "en"},
    )
    assert mva_en.status_code == 200, mva_en.text
    assert any("vat register" in b["message"].lower() for b in mva_en.json()["blockers"])

    # 3) /amelding/forhandsvis (no payroll runs / sub-entity orgnr -> findings in EN)
    am_nb = client.get(f"/api/v1/companies/{company_id}/amelding/forhandsvis?year=2026&month=3")
    assert am_nb.status_code == 200, am_nb.text
    assert am_nb.json()["findings"]
    assert any("a-melding" in f["message"].lower() for f in am_nb.json()["findings"])

    am_en = client.get(
        f"/api/v1/companies/{company_id}/amelding/forhandsvis?year=2026&month=3",
        headers={"Accept-Language": "en"},
    )
    assert am_en.status_code == 200, am_en.text
    assert am_en.json()["findings"]
    assert any(
        "sub-entity" in f["message"].lower() or "active employments" in f["message"].lower()
        for f in am_en.json()["findings"]
    )

    # 4) /faktura/{doc_id}/kontroll (draft missing buyer & bank account -> English violations)
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/faktura",
        json={
            "buyer_name": "",
            "issue_date": "2026-04-01",
            "due_date": "2026-04-15",
            "lines": [
                {
                    "description": "Consulting",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    doc_id = draft.json()["id"]

    kontroll_nb = client.get(f"/api/v1/companies/{company_id}/faktura/{doc_id}/kontroll")
    assert kontroll_nb.status_code == 200, kontroll_nb.text
    assert any("kjøper" in v["message"].lower() for v in kontroll_nb.json())

    kontroll_en = client.get(
        f"/api/v1/companies/{company_id}/faktura/{doc_id}/kontroll",
        headers={"Accept-Language": "en"},
    )
    assert kontroll_en.status_code == 200, kontroll_en.text
    assert any("buyer" in v["message"].lower() for v in kontroll_en.json())

    # 5) /faktura/{doc_id}/purringer (draft cannot receive reminders -> English reasons)
    purring_nb = client.get(f"/api/v1/companies/{company_id}/faktura/{doc_id}/purringer")
    assert purring_nb.status_code == 200, purring_nb.text
    assert purring_nb.json()["eligibility"]["can_remind"] is False
    assert "utstedes" in (purring_nb.json()["eligibility"]["reason_not_eligible"] or "").lower()

    purring_en = client.get(
        f"/api/v1/companies/{company_id}/faktura/{doc_id}/purringer",
        headers={"Accept-Language": "en"},
    )
    assert purring_en.status_code == 200, purring_en.text
    elig_en = purring_en.json()["eligibility"]
    assert elig_en["can_remind"] is False
    assert "draft" in (elig_en["reason_not_eligible"] or "").lower()
    assert "draft invoice" in (elig_en["fee_reason"] or "").lower()
    assert "draft invoice" in (elig_en["inkassovarsel_reason"] or "").lower()


# --- Pure domain helpers: bank matching, parter warnings, amelding reconcile -----


def test_domain_bank_matching_parter_warnings_and_amelding_reconcile_in_english() -> None:
    """Pure domain helpers branch cleanly on is_english() while keeping NB default."""
    from myntos.amelding.reconcile import LedgerPayrollTotals, compare_figures
    from myntos.domain.bank.matching import (
        Candidate,
        LineFacts,
        SupplierInvoiceCandidate,
        score,
        score_supplier_invoice,
    )
    from myntos.domain.ledger.cashflow import CashFlowDirection
    from myntos.domain.parter.warnings import _result_from_outcome, evaluate_unit
    from myntos.integrations.brreg import RegisteredUnit

    line = LineFacts(
        booking_date=date(2026, 4, 10),
        amount=Decimal("2500.00"),
        direction=CashFlowDirection.UT,
        counterparty_name="Kontorland AS",
        remittance="Faktura 1042",
        kid="00012345",
        additional_info=None,
    )
    cand = Candidate(
        voucher_id=10,
        voucher_no="2026-10",
        occurred_on=date(2026, 4, 8),
        gross_amount=Decimal("2500.00"),
        direction=CashFlowDirection.UT,
        description="Kontorland KID 00012345",
        party_name="Kontorland AS",
        type_code="B",
    )
    inv_cand = SupplierInvoiceCandidate(
        supplier_invoice_id=20,
        invoice_number="1042",
        supplier_name="Kontorland AS",
        invoice_date=date(2026, 3, 25),
        due_date=date(2026, 4, 12),
        gross_amount=Decimal("2500.00"),
        outstanding=Decimal("2500.00"),
        payment_reference="00012345",
        payment_state="ubetalt",
    )
    unit = RegisteredUnit(
        orgnr="912345678",
        name="Risiko AS",
        organisation_form="AS",
        organisation_form_description="Aksjeselskap",
        address_line="Gata 1",
        postal_code="0150",
        city="Oslo",
        registered_in_vat_register=False,
        registered_in_foretaksregisteret=True,
        bankrupt=True,
        under_liquidation=False,
    )

    # Default NB
    s_nb = score(line, cand)
    assert s_nb is not None and "Samme beløp og retning" in s_nb.reasons
    si_nb = score_supplier_invoice(line, inv_cand)
    assert si_nb is not None and "KID-en stemmer med leverandørfakturaen" in si_nb.reasons
    warn_nb = evaluate_unit(unit, charges_vat=True)
    assert any(w.title == "Under konkursbehandling" for w in warn_nb.warnings)
    rec_nb = compare_figures(
        year=2026,
        month_from=1,
        month_to=3,
        source="a07",
        a07_reference="ref-1",
        reported_gross=Decimal("100000.00"),
        reported_forskuddstrekk=Decimal("30000.00"),
        reported_aga=Decimal("14100.00"),
        reported_aga_basis=Decimal("100000.00"),
        ledger=LedgerPayrollTotals(
            account_5000_gross=Decimal("90000.00"),
            account_2600_forskuddstrekk=Decimal("28000.00"),
            account_2770_aga=Decimal("12000.00"),
        ),
    )
    assert any("Avvik på bruttolønn" in d for d in rec_nb.discrepancies)

    # English
    tok = i18n._current_lang.set("en")
    try:
        s_en = score(line, cand)
        assert s_en is not None
        assert "Same amount and direction" in s_en.reasons
        assert "2 days from the bank booking date" in s_en.reasons
        assert "Bank counterparty name matches the voucher" in s_en.reasons
        assert "KID reference appears in the description" in s_en.reasons

        s_psd2 = score(line, cand, preferred_voucher_id=10)
        assert s_psd2 is not None
        assert s_psd2.reasons == ("Matches completed PSD2 payment in Myntos",)

        si_en = score_supplier_invoice(line, inv_cand)
        assert si_en is not None
        assert "KID reference matches the supplier invoice" in si_en.reasons
        assert "Same amount as outstanding on the supplier invoice" in si_en.reasons
        assert "Invoice number appears in the bank text" in si_en.reasons
        assert "Supplier name matches the bank line" in si_en.reasons
        assert "Paid near the due date" in si_en.reasons

        warn_en = evaluate_unit(unit, charges_vat=True)
        titles_en = {w.code: w.title for w in warn_en.warnings}
        assert titles_en["konkurs"] == "Under bankruptcy proceedings"
        assert titles_en["ikke_mva_registrert"] == "Not registered in the Norwegian VAT Register"

        unavail_en = _result_from_outcome("unavailable", None, orgnr="912345678")
        assert unavail_en.unavailable_message is not None
        assert "could not reach enhetsregisteret" in unavail_en.unavailable_message.lower()

        rec_en = compare_figures(
            year=2026,
            month_from=1,
            month_to=3,
            source="a07",
            a07_reference="ref-1",
            reported_gross=Decimal("100000.00"),
            reported_forskuddstrekk=Decimal("30000.00"),
            reported_aga=Decimal("14100.00"),
            reported_aga_basis=Decimal("100000.00"),
            ledger=LedgerPayrollTotals(
                account_5000_gross=Decimal("90000.00"),
                account_2600_forskuddstrekk=Decimal("28000.00"),
                account_2770_aga=Decimal("12000.00"),
            ),
        )
        assert len(rec_en.discrepancies) == 3
        assert "Gross salary discrepancy" in rec_en.discrepancies[0]
        assert "Withholding tax discrepancy" in rec_en.discrepancies[1]
        assert "Employer national insurance (AGA) discrepancy" in rec_en.discrepancies[2]
    finally:
        i18n._current_lang.reset(tok)
