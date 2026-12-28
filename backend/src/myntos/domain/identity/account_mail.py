"""The messages Myntos sends a person about their own account.

Confirming an address and resetting a password, and three that exist because a
BankID account signs in with BankID and nothing else (docs/integrations/
bankid.md): the answer to a reset request for one, which carries no link that
sets anything; the link that moves one to e-mail and password; and the notice
that an account has just been switched to BankID. Kept apart from the invitation
(:mod:`myntos.domain.identity.invitation_mail`) because the reader is in a
different position: they asked for this message a moment ago, so it has no
stranger to introduce and no case to make. Each says what the link does, how
long it works, and what to do if they did not ask, and nothing more.

Plain text is the message. The HTML part is the same words with one button,
because a person on a phone looks for the thing to press; it carries the mark
inline, for the reasons :mod:`myntos.core.brand` gives, and nothing that is
fetched when the message is opened. No tracking pixel, no redirecting link
wrapper and no query parameters beyond the token: the only party that learns
the message was read is the person reading it, and only by clicking.

The "if you did not ask" line is not boilerplate. A reset message nobody asked
for is how a person learns somebody is trying their address, and the sentence
has to tell them that doing nothing is safe, because it is: the link dies on its
own and the password is unchanged until somebody follows it.
"""

from __future__ import annotations

import html
from datetime import datetime

from myntos.core import brand
from myntos.core.i18n import Language
from myntos.core.mail import InlineImage, Mail
from myntos.domain.identity.invitation_mail import _first_name, _format_date

_QUIET = "#5f6661"
_FAINT = "#8a8f8b"
_RULE = "#e8e8e3"


def _greeting(full_name: str | None, *, language: Language = "nb") -> str:
    first = _first_name(full_name)
    hi = "Hi" if language == "en" else "Hei"
    return f"{hi} {first}," if first is not None else f"{hi},"


def _sign_off(language: Language = "nb") -> str:
    product = brand.brand_name()
    return f"Best regards,\n{product}" if language == "en" else f"Hilsen {product}"


def _html(
    *,
    greeting: str,
    lead: str,
    button: str,
    url: str,
    notes: tuple[str, ...],
    secondary: tuple[str, str, str] | None = None,
    language: Language = "nb",
) -> str:
    """The shared card: mark, greeting, one sentence, one button, notes, raw link.

    Every argument is escaped here, so a caller cannot forget to: the greeting
    carries a name somebody typed. Optional ``secondary`` renders a separated
    ``(note, link_label, link_url)`` block below the primary notes (used when
    a BankID notice also offers a single-use link to release an unconfirmed
    email address).
    """
    safe_url = html.escape(url, quote=True)
    notes_markup = "".join(
        f'<p style="margin:0 0 10px;font-size:0.85rem;color:{_QUIET};">{html.escape(note)}</p>'
        for note in notes
    )
    fallback_line = (
        "If the button does not work, copy this link into your browser:"
        if language == "en"
        else "Virker ikke knappen, kopier denne lenken inn i nettleseren:"
    )
    html_lang = "en" if language == "en" else "nb"
    product = brand.brand_name()
    ink = brand.ink_color()
    cid = brand.logo_cid()
    width = brand.logo_width()
    btn = brand.button_color()
    secondary_markup = ""
    if secondary is not None:
        sec_note, sec_label, sec_url = secondary
        safe_sec_url = html.escape(sec_url, quote=True)
        secondary_markup = (
            f'\n      <div style="margin:16px 0 0;padding-top:15px;border-top:1px solid {_RULE};">'
            f'\n        <p style="margin:0 0 10px;font-size:0.85rem;color:{_QUIET};">'
            f"{html.escape(sec_note)}</p>"
            f'\n        <p style="margin:0 0 8px;font-size:0.85rem;">'
            f'<a href="{safe_sec_url}" style="color:{ink};font-weight:600;'
            f'text-decoration:underline;">{html.escape(sec_label)}</a></p>'
            f'\n        <p style="margin:0;font-size:0.78rem;color:{_FAINT};'
            f'word-break:break-all;">'
            f'<a href="{safe_sec_url}" style="color:{_FAINT};word-break:break-all;">'
            f"{safe_sec_url}</a></p>"
            "\n      </div>"
        )
    return f"""<!doctype html>
<html lang="{html_lang}">
  <head>
    <meta charset="utf-8" />
    <meta name="color-scheme" content="light" />
    <meta name="supported-color-schemes" content="light" />
  </head>
  <body style="margin:0;padding:24px;background:#f6f6f4;
               font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
               color:{ink};line-height:1.55;">
    <div style="max-width:34rem;margin:0 auto;background:#fff;border:1px solid #e4e4df;
                border-radius:12px;padding:28px;">
      <table role="presentation" cellpadding="0" cellspacing="0" border="0"
             style="margin:0 0 24px;border-collapse:collapse;">
        <tr>
          <td style="padding:0 10px 0 0;vertical-align:middle;">
            <img src="cid:{cid}" alt="{html.escape(product)}" width="{width}" height="{width}"
                 style="display:block;width:{width}px;height:{width}px;border:0;" />
          </td>
          <td style="vertical-align:middle;font-size:1.35rem;font-weight:700;
                     letter-spacing:-0.01em;color:{ink};">{html.escape(product)}</td>
        </tr>
      </table>
      <p style="margin:0 0 8px;font-size:0.95rem;color:{_QUIET};">{html.escape(greeting)}</p>
      <p style="margin:0 0 22px;font-size:1.05rem;font-weight:600;line-height:1.4;
                color:{ink};">{html.escape(lead)}</p>
      <p style="margin:0 0 22px;">
        <a href="{safe_url}"
           style="display:inline-block;background:{btn};color:#fff;text-decoration:none;
                  padding:13px 22px;border-radius:8px;font-weight:600;font-size:1rem;"
           >{html.escape(button)}</a>
      </p>
      {notes_markup}{secondary_markup}
      <p style="margin:12px 0 0;padding-top:15px;border-top:1px solid {_RULE};
                font-size:0.78rem;color:{_FAINT};">
        {fallback_line}<br />
        <a href="{safe_url}" style="color:{_FAINT};word-break:break-all;">{safe_url}</a>
      </p>
    </div>
  </body>
</html>
"""


def _mail(*, to: str, subject: str, text: str, html_body: str) -> Mail:
    # No reply_to: the deployment's own MAIL_REPLY_TO applies, if any. There is
    # no colleague behind these messages for a reply to reach.
    return Mail(
        to=to,
        subject=subject,
        text=text,
        html=html_body,
        images=(InlineImage(cid=brand.logo_cid(), data=brand.logo_png()),),
    )


def verification_mail(
    *,
    to: str,
    full_name: str | None,
    url: str,
    expires_at: datetime,
    language: Language = "nb",
) -> Mail:
    """Ask the owner of ``to`` to confirm that it is theirs."""
    en = language == "en"
    product = brand.brand_name()
    greeting = _greeting(full_name, language=language)
    deadline = _format_date(expires_at, language=language)
    if en:
        lead = "Confirm that this email address is yours so we know where to reach you."
        notes = (
            f"The link is valid until {deadline}, and can only be used once.",
            f"If you did not create a {product} account with this address, you can ignore "
            "this email. Nothing happens until someone follows the link.",
        )
        subject = f"Confirm your email address for {product}"
        button = "Confirm email address"
    else:
        lead = "Bekreft at denne e-postadressen er din, så vet vi hvor vi kan nå deg."
        notes = (
            f"Lenken virker til {deadline}, og bare én gang.",
            f"Har du ikke laget en {product}-konto med denne adressen, kan du se bort fra "
            "denne e-posten. Ingenting skjer før noen følger lenken.",
        )
        subject = f"Bekreft e-postadressen din for {product}"
        button = "Bekreft e-postadressen"
    text = f"""{greeting}

{lead}

{url}

{notes[0]}

{notes[1]}

{_sign_off(language)}
"""
    return _mail(
        to=to,
        subject=subject,
        text=text,
        html_body=_html(
            greeting=greeting,
            lead=lead,
            button=button,
            url=url,
            notes=notes,
            language=language,
        ),
    )


def password_reset_mail(
    *,
    to: str,
    full_name: str | None,
    url: str,
    minutes: int,
    language: Language = "nb",
) -> Mail:
    """Send the owner of ``to`` a link that sets a new password."""
    en = language == "en"
    product = brand.brand_name()
    greeting = _greeting(full_name, language=language)
    if en:
        lead = (
            f"Someone requested a new password for your {product} account. "
            "If that was you, choose one here."
        )
        notes = (
            f"The link is valid for {minutes} minutes, and can only be used once. Once you "
            "choose a new password, every active session on the account is signed out.",
            "If you did not request this, you do not need to do anything. Your password stays "
            "the same unless someone follows the link, and the link expires automatically.",
        )
        subject = f"Reset your {product} password"
        button = "Choose new password"
    else:
        lead = (
            f"Noen ba om et nytt passord til {product}-kontoen din. Var det deg, velger du det her."
        )
        notes = (
            f"Lenken virker i {minutes} minutter, og bare én gang. Når du har valgt et nytt "
            "passord, blir alle som er logget inn på kontoen logget ut.",
            "Ba du ikke om dette, trenger du ikke gjøre noe. Passordet ditt er det samme "
            "til noen følger lenken, og lenken går ut av seg selv.",
        )
        subject = f"Nytt passord til {product}"
        button = "Velg nytt passord"
    text = f"""{greeting}

{lead}

{url}

{notes[0]}

{notes[1]}

{_sign_off(language)}
"""
    return _mail(
        to=to,
        subject=subject,
        text=text,
        html_body=_html(
            greeting=greeting,
            lead=lead,
            button=button,
            url=url,
            notes=notes,
            language=language,
        ),
    )


def bankid_sign_in_mail(
    *,
    to: str,
    full_name: str | None,
    url: str,
    release_url: str | None = None,
    release_minutes: int | None = None,
    language: Language = "nb",
) -> Mail:
    """Answer a reset request for an account that signs in with BankID.

    When ``release_url`` is given (only for BankID accounts whose email address
    has never been confirmed), appends a secondary block letting the real owner
    of the inbox release their address without gaining access to the other
    account.
    """
    en = language == "en"
    product = brand.brand_name()
    greeting = _greeting(full_name, language=language)
    if en:
        lead = (
            f"Someone requested a new password for your {product} account. This account signs in "
            "with BankID and has no password, so there is nothing to reset."
        )
        notes = (
            "If you would rather sign in with email and password, sign in with BankID and choose "
            "'Switch to email sign-in' under 'Your account'.",
            "If you did not request this, you do not need to do anything. Nothing has changed.",
        )
        login_line = f"Sign in with BankID here: {url}"
        subject = f"You sign in to {product} with BankID"
        button = "Sign in with BankID"
    else:
        lead = (
            f"Noen ba om et nytt passord til {product}-kontoen din. Kontoen logger inn med "
            "BankID og har ikke passord, så det er ingenting å tilbakestille."
        )
        notes = (
            "Vil du heller logge inn med e-post og passord, logg inn med BankID og velg «Bytt til "
            "innlogging med e-post» under «Din konto».",
            "Ba du ikke om dette, trenger du ikke gjøre noe. Ingenting er endret på kontoen.",
        )
        login_line = f"Logg inn med BankID her: {url}"
        subject = f"Du logger inn på {product} med BankID"
        button = "Logg inn med BankID"

    secondary: tuple[str, str, str] | None = None
    release_text_block = ""
    if release_url is not None:
        if en:
            validity = (
                f" (valid for {release_minutes} minutes)" if release_minutes is not None else ""
            )
            release_note = (
                "If you never created an account with BankID, someone may have entered your "
                f"email address by mistake. You can release your email address with this "
                f"single-use link{validity} so you can register your own account. The link does "
                "not grant any access to the other account."
            )
            release_label = "Release email address"
            release_line = f"Release your email address here: {release_url}"
        else:
            validity = (
                f" (gyldig i {release_minutes} minutter)" if release_minutes is not None else ""
            )
            release_note = (
                "Har du ikke laget en konto med BankID, kan noen ha skrevet inn e-postadressen "
                f"din ved en feil. Du kan frigjøre e-postadressen med denne engangslenken"
                f"{validity} slik at du kan registrere din egen konto. Lenken gir ingen tilgang "
                "til den andre kontoen."
            )
            release_label = "Frigjør e-postadressen"
            release_line = f"Frigjør e-postadressen her: {release_url}"
        secondary = (release_note, release_label, release_url)
        release_text_block = f"\n{release_note}\n\n{release_line}\n"

    text = f"""{greeting}

{lead}

{login_line}

{notes[0]}

{notes[1]}
{release_text_block}
{_sign_off(language)}
"""
    return _mail(
        to=to,
        subject=subject,
        text=text,
        html_body=_html(
            greeting=greeting,
            lead=lead,
            button=button,
            url=url,
            notes=notes,
            secondary=secondary,
            language=language,
        ),
    )


def switch_to_email_mail(
    *,
    to: str,
    full_name: str | None,
    url: str,
    minutes: int,
    language: Language = "nb",
) -> Mail:
    """Send a BankID account the link that moves it to e-mail and password."""
    en = language == "en"
    product = brand.brand_name()
    greeting = _greeting(full_name, language=language)
    if en:
        lead = (
            f"You requested to sign in to {product} with email and password instead of BankID. "
            "Choose your password here to complete the switch."
        )
        notes = (
            f"The link is valid for {minutes} minutes, and can only be used once. Once you set "
            "a password, BankID sign-in stops working for this account and all active sessions "
            "are signed out. Until then, continue signing in with BankID.",
            "If you did not request this, do not follow the link. Someone had access to a session "
            "on your account: sign in with BankID and sign out all other devices under "
            "'Your account'.",
        )
        subject = f"Switch to email sign-in in {product}"
        button = "Choose password"
    else:
        lead = (
            f"Du ba om å logge inn på {product} med e-post og passord i stedet for BankID. Velg "
            "passordet her, så er byttet gjort."
        )
        notes = (
            f"Lenken virker i {minutes} minutter, og bare én gang. Når du har valgt passord, "
            "slutter innlogging med BankID å virke for kontoen, og alle som er logget inn på "
            "den, blir logget ut. Til da logger du inn med BankID som før.",
            "Ba du ikke om dette, ikke følg lenken. Da har noen hatt tilgang til en innlogging på "
            "kontoen din: logg inn med BankID og logg ut alle andre enheter under «Din konto».",
        )
        subject = f"Bytt til innlogging med e-post i {product}"
        button = "Velg passord"
    text = f"""{greeting}

{lead}

{url}

{notes[0]}

{notes[1]}

{_sign_off(language)}
"""
    return _mail(
        to=to,
        subject=subject,
        text=text,
        html_body=_html(
            greeting=greeting,
            lead=lead,
            button=button,
            url=url,
            notes=notes,
            language=language,
        ),
    )


def switched_to_bankid_mail(
    *, to: str, full_name: str | None, url: str, language: Language = "nb"
) -> Mail:
    """Tell the account's address that it now signs in with BankID, and only so."""
    en = language == "en"
    product = brand.brand_name()
    greeting = _greeting(full_name, language=language)
    if en:
        lead = "Your account now signs in with BankID, and only with BankID."
        notes = (
            "Your password and any Google or Microsoft login have been removed, and you have "
            "been signed out on all other devices. To return to email and password later, choose "
            "'Switch to email sign-in' under 'Your account'.",
            "If this was not you, someone was signed in to your account and linked BankID. "
            "Contact us immediately.",
        )
        subject = f"You now sign in to {product} with BankID"
        button = "View your account"
    else:
        lead = "Kontoen din logger nå inn med BankID, og bare med BankID."
        notes = (
            "Passordet og eventuell innlogging med Google eller Microsoft er fjernet, og du er "
            "logget ut på alle andre enheter. Vil du tilbake til e-post og passord, velger du "
            "«Bytt til innlogging med e-post» under «Din konto».",
            "Var det ikke deg, har noen vært logget inn på kontoen din og koblet til en BankID. Ta "
            "kontakt med oss med en gang.",
        )
        subject = f"Du logger nå inn på {product} med BankID"
        button = "Se kontoen din"
    text = f"""{greeting}

{lead}

{url}

{notes[0]}

{notes[1]}

{_sign_off(language)}
"""
    return _mail(
        to=to,
        subject=subject,
        text=text,
        html_body=_html(
            greeting=greeting,
            lead=lead,
            button=button,
            url=url,
            notes=notes,
            language=language,
        ),
    )


def security_event_mail(
    *,
    to: str,
    full_name: str | None,
    event_nb: str,
    event_en: str,
    url: str,
    language: Language = "nb",
) -> Mail:
    """Alert the account owner immediately whenever an authentication factor changes (SEC-06)."""
    en = language == "en"
    product = brand.brand_name()
    greeting = _greeting(full_name, language=language)
    if en:
        lead = f"Security change on your {product} account: {event_en}."
        notes = (
            "If this was you, you do not need to do anything.",
            "If you did not make this change, open 'Your account' immediately, revoke the "
            "factor, sign out all other devices, and change your password.",
        )
        subject = f"Security notice: {event_en} in {product}"
        button = "Open your account"
    else:
        lead = f"Sikkerhetsendring på {product}-kontoen din: {event_nb}."
        notes = (
            "Var dette deg, trenger du ikke å gjøre noe.",
            "Var dette ikke deg, gå til «Din konto» med en gang, fjern endringen, logg ut alle "
            "andre enheter og bytt passord.",
        )
        subject = f"Sikkerhetsvarsel: {event_nb} i {product}"
        button = "Åpne kontoen din"
    text = f"""{greeting}

{lead}

{url}

{notes[0]}

{notes[1]}

{_sign_off(language)}
"""
    return _mail(
        to=to,
        subject=subject,
        text=text,
        html_body=_html(
            greeting=greeting,
            lead=lead,
            button=button,
            url=url,
            notes=notes,
            language=language,
        ),
    )


def email_change_confirm_mail(
    *,
    to: str,
    full_name: str | None,
    url: str,
    expires_at: datetime,
    language: Language = "nb",
) -> Mail:
    """Send the single-use confirmation link to the requested new email address."""
    en = language == "en"
    product = brand.brand_name()
    greeting = _greeting(full_name, language=language)
    deadline = _format_date(expires_at, language=language)
    if en:
        lead = (
            f"Confirm that you want to change the email address for your {product} account "
            "to this address."
        )
        notes = (
            f"The link is valid until {deadline}, and can only be used once. Once you confirm "
            "the change, all active sessions on the account will be signed out.",
            f"If you did not request an email change for {product}, you can ignore this email. "
            "Nothing changes until someone follows the link.",
        )
        subject = f"Confirm your new email address for {product}"
        button = "Confirm new email address"
    else:
        lead = (
            f"Bekreft at du vil bytte e-postadresse for {product}-kontoen din til denne adressen."
        )
        notes = (
            f"Lenken virker til {deadline}, og kan bare brukes en gang. Når du bekrefter byttet, "
            "blir alle aktive innlogginger på kontoen logget ut.",
            f"Har du ikke bedt om å endre e-postadresse på {product}, kan du se bort fra denne "
            "e-posten. Ingenting endres før noen følger lenken.",
        )
        subject = f"Bekreft ny e-postadresse for {product}"
        button = "Bekreft ny e-postadresse"
    text = f"""{greeting}

{lead}

{url}

{notes[0]}

{notes[1]}

{_sign_off(language)}
"""
    return _mail(
        to=to,
        subject=subject,
        text=text,
        html_body=_html(
            greeting=greeting,
            lead=lead,
            button=button,
            url=url,
            notes=notes,
            language=language,
        ),
    )


def email_change_requested_alert_mail(
    *,
    to: str,
    full_name: str | None,
    url: str,
    language: Language = "nb",
) -> Mail:
    """Alert the current email address that an email-change request was initiated."""
    en = language == "en"
    product = brand.brand_name()
    greeting = _greeting(full_name, language=language)
    if en:
        lead = f"Someone requested to change the email address on your {product} account."
        notes = (
            "If this was you, follow the confirmation link sent to the new email address "
            "(provided it is not already linked to another account). Nothing has changed yet.",
            "If this was not you, open 'Your account' immediately, sign out all other devices, "
            "and change your password.",
        )
        subject = f"Request to change email address in {product}"
        button = "Open your account"
    else:
        lead = f"Det ble bedt om å endre e-postadressen på {product}-kontoen din."
        notes = (
            "Hvis dette var deg, følger du bekreftelseslenken som ble sendt til den nye "
            "e-postadressen (forutsatt at den ikke allerede er knyttet til en annen konto). "
            "Ingenting er endret ennå.",
            "Var dette ikke deg, gå til «Din konto» med en gang, logg ut alle andre enheter "
            "og bytt passord.",
        )
        subject = f"Forespørsel om å endre e-postadresse i {product}"
        button = "Åpne kontoen din"
    text = f"""{greeting}

{lead}

{url}

{notes[0]}

{notes[1]}

{_sign_off(language)}
"""
    return _mail(
        to=to,
        subject=subject,
        text=text,
        html_body=_html(
            greeting=greeting,
            lead=lead,
            button=button,
            url=url,
            notes=notes,
            language=language,
        ),
    )


def email_changed_notice_mail(
    *,
    to: str,
    full_name: str | None,
    url: str,
    language: Language = "nb",
) -> Mail:
    """Notify the previous email address once an email-change link has been redeemed."""
    en = language == "en"
    product = brand.brand_name()
    contact = brand.contact_email()
    greeting = _greeting(full_name, language=language)
    if en:
        lead = f"The email address on your {product} account has been changed."
        notes = (
            "All active sessions on the account have been signed out. Next time you sign in, "
            "use your new email address.",
            f"If this was not you, contact us at {contact} immediately.",
        )
        subject = f"Your {product} email address has been changed"
        button = f"Sign in to {product}"
    else:
        lead = f"E-postadressen på {product}-kontoen din er nå endret."
        notes = (
            "Alle aktive innlogginger på kontoen er logget ut. Neste gang du logger inn, "
            "bruker du den nye e-postadressen.",
            f"Var dette ikke deg, ta kontakt med oss på {contact} med en gang.",
        )
        subject = f"E-postadressen din i {product} er endret"
        button = f"Logg inn i {product}"
    text = f"""{greeting}

{lead}

{url}

{notes[0]}

{notes[1]}

{_sign_off(language)}
"""
    return _mail(
        to=to,
        subject=subject,
        text=text,
        html_body=_html(
            greeting=greeting,
            lead=lead,
            button=button,
            url=url,
            notes=notes,
            language=language,
        ),
    )


def login_code_mail(
    *,
    to: str,
    full_name: str | None,
    code: str,
    minutes: int,
    language: Language = "nb",
) -> Mail:
    """Send a 6-digit single-use sign-in code for default email 2FA.

    Carries no clickable sign-in link so mail security scanners can never
    auto-complete second-factor authentication by prefetching URLs.
    """
    en = language == "en"
    product = brand.brand_name()
    greeting = _greeting(full_name, language=language)
    digits = "".join(ch for ch in code if ch.isdigit())
    formatted_code = f"{digits[:3]} {digits[3:]}" if len(digits) == 6 else code
    ink = brand.ink_color()
    cid = brand.logo_cid()
    width = brand.logo_width()
    html_lang = "en" if en else "nb"

    if en:
        subject = f"Your {product} sign-in code: {formatted_code}"
        lead = f"Use this one-time code to finish signing in to {product}:"
        notes = (
            f"The code is valid for {minutes} minutes and can only be used once.",
            "If you did not try to sign in, someone may have your password. "
            "Do not share this code with anyone, and change your password right away.",
        )
    else:
        subject = f"Engangskode for innlogging i {product}: {formatted_code}"
        lead = f"Bruk denne engangskoden for å fullføre innloggingen i {product}:"
        notes = (
            f"Koden er gyldig i {minutes} minutter og kan bare brukes en gang.",
            "Prøvde du ikke å logge inn, kan noen ha fått tak i passordet ditt. "
            "Ikke del denne koden med noen, og bytt passord med en gang.",
        )

    text = f"""{greeting}

{lead}

{formatted_code}

{notes[0]}

{notes[1]}

{_sign_off(language)}
"""
    notes_markup = "".join(
        f'<p style="margin:0 0 10px;font-size:0.85rem;color:{_QUIET};">{html.escape(note)}</p>'
        for note in notes
    )
    html_body = f"""<!doctype html>
<html lang="{html_lang}">
  <head>
    <meta charset="utf-8" />
    <meta name="color-scheme" content="light" />
    <meta name="supported-color-schemes" content="light" />
  </head>
  <body style="margin:0;padding:24px;background:#f6f6f4;
               font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
               color:{ink};line-height:1.55;">
    <div style="max-width:34rem;margin:0 auto;background:#fff;border:1px solid #e4e4df;
                border-radius:12px;padding:28px;">
      <table role="presentation" cellpadding="0" cellspacing="0" border="0"
             style="margin:0 0 24px;border-collapse:collapse;">
        <tr>
          <td style="padding:0 10px 0 0;vertical-align:middle;">
            <img src="cid:{cid}" alt="{html.escape(product)}" width="{width}" height="{width}"
                 style="display:block;width:{width}px;height:{width}px;border:0;" />
          </td>
          <td style="vertical-align:middle;font-size:1.35rem;font-weight:700;
                     letter-spacing:-0.01em;color:{ink};">{html.escape(product)}</td>
        </tr>
      </table>
      <p style="margin:0 0 8px;font-size:0.95rem;color:{_QUIET};">{html.escape(greeting)}</p>
      <p style="margin:0 0 18px;font-size:1.05rem;font-weight:600;line-height:1.4;
                color:{ink};">{html.escape(lead)}</p>
      <div style="margin:0 0 22px;padding:16px 20px;background:#f4f6f5;border:1px solid #dfe5e2;
                  border-radius:10px;text-align:center;font-family:ui-monospace,SFMono-Regular,
                  Menlo,Monaco,Consolas,monospace;font-size:1.85rem;font-weight:700;
                  letter-spacing:0.18em;color:{ink};">{html.escape(formatted_code)}</div>
      {notes_markup}
    </div>
  </body>
</html>
"""
    return _mail(to=to, subject=subject, text=text, html_body=html_body)
