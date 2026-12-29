"""What Myntos tells a person about the keys they made for their agents.

Three messages, for docs/agents-and-api.md rule 10: a key was made, a key was
taken into use, and a key was stopped because something looked wrong. Each goes
to the key's own person and nobody else, and each exists because a key is a way
into the books that works without anybody signing in. The first two are how a
person learns that somebody with their session made one, or that the key was
picked up by an agent that was not theirs; the third is how they learn that
their agent has stopped working, and why, before they find out by trying.

Two more for integration keys (rule 15), to the owner who made one: it was
made, and it stopped. A key that sends invoices on its own is worth a mail at
both ends, and a server whose key stopped notices only by failing, so the
owner hears it from Myntos first.

The same card as the account mails (:mod:`myntos.domain.identity.account_mail`),
and the same limits on what it may say (docs/ARCHITECTURE.md, "What the mail
provider sees"): the company's name and the key's name, never anything out of
the books.
"""

from __future__ import annotations

from myntos.core import brand
from myntos.core.i18n import Language
from myntos.core.mail import Mail
from myntos.domain.identity.account_mail import _greeting, _html, _mail, _sign_off
from myntos.domain.identity.models import AgentKeyStop


def _text(
    greeting: str,
    lead: str,
    url: str,
    notes: tuple[str, ...],
    *,
    language: Language = "nb",
) -> str:
    body = "\n\n".join(notes)
    return f"""{greeting}

{lead}

{url}

{body}

{_sign_off(language)}
"""


def key_created_mail(
    *,
    to: str,
    full_name: str | None,
    key_name: str,
    company_name: str,
    url: str,
    language: Language = "nb",
) -> Mail:
    """Tell a person they made a key, so they know if they did not."""
    en = language == "en"
    product = brand.brand_name()
    greeting = _greeting(full_name, language=language)
    if en:
        lead = f"You created the API key '{key_name}' for {company_name} in {product}."
        notes = (
            "This key lets an AI agent or program read the books and perform the actions you "
            "permitted, with your access level. Only paste it into an agent you trust.",
            "If this was not you, someone was signed in to your account. Revoke the key under "
            "Company settings -> Access immediately, and change your password.",
        )
        subject = f"New AI agent key for {company_name}"
        button = "View keys"
    else:
        lead = f"Du laget nøkkelen «{key_name}» for {company_name} i {product}."
        notes = (
            "Nøkkelen lar en KI-agent eller et program lese i regnskapet, og gjøre det du ga den "
            "lov til, med din tilgang. Lim den bare inn hos en agent du stoler på.",
            "Var det ikke deg, har noen vært logget inn på kontoen din. Stopp nøkkelen under "
            "Innstillinger for selskapet → Tilgang med en gang, og bytt passord.",
        )
        subject = f"Ny nøkkel for KI-agent i {company_name}"
        button = "Se nøklene"
    return _mail(
        to=to,
        subject=subject,
        text=_text(greeting, lead, url, notes, language=language),
        html_body=_html(
            greeting=greeting, lead=lead, button=button, url=url, notes=notes, language=language
        ),
    )


def batch_keys_created_mail(
    *,
    to: str,
    full_name: str | None,
    key_name: str,
    company_names: list[str],
    url: str,
    language: Language = "nb",
) -> Mail:
    """Tell a person they created multiple company-pinned keys in one batch."""
    en = language == "en"
    product = brand.brand_name()
    greeting = _greeting(full_name, language=language)
    count = len(company_names)
    shown = ", ".join(company_names[:8])
    extra = count - 8
    if extra > 0:
        shown = f"{shown} (+{extra} more)" if en else f"{shown} (+{extra} til)"
    if en:
        lead = f"You created {count} separate API keys named '{key_name}' in {product} ({shown})."
        notes = (
            "Each key is locked to one company and carries your access level for that company. "
            "Only share connection keys with tools or agents you trust.",
            "If this was not you, someone was signed in to your account. Stop the keys under "
            "Client overview -> API keys across clients immediately, and change your password.",
        )
        subject = f"{count} new API keys created in {product}"
        button = "Manage keys"
    else:
        lead = (
            f"Du laget {count} separate API-nøkler med navnet «{key_name}» i {product} ({shown})."
        )
        notes = (
            "Hver nøkkel er låst til ett selskap og følger din tilgang i det selskapet. Del bare "
            "tilkoblingsnøkler med verktøy eller agenter du stoler på.",
            "Var det ikke deg, har noen vært logget inn på kontoen din. Stopp nøklene under "
            "Klientoversikt → API-nøkler på tvers av klienter med en gang, og bytt passord.",
        )
        subject = f"{count} nye API-nøkler opprettet i {product}"
        button = "Administrer nøkler"
    return _mail(
        to=to,
        subject=subject,
        text=_text(greeting, lead, url, notes, language=language),
        html_body=_html(
            greeting=greeting, lead=lead, button=button, url=url, notes=notes, language=language
        ),
    )


def key_first_used_mail(
    *,
    to: str,
    full_name: str | None,
    key_name: str,
    company_name: str,
    client: str | None,
    url: str,
    language: Language = "nb",
) -> Mail:
    """Tell a person their key was just picked up, and by what."""
    en = language == "en"
    greeting = _greeting(full_name, language=language)
    if en:
        lead = f"An agent just started using the key '{key_name}' for {company_name}."
        who = (
            f"The connecting program identified itself as '{client}'. "
            if client
            else "The connecting program did not identify itself. "
        )
        notes = (
            who + "The connection key you copied no longer works, so the copy in your chat "
            "cannot be reused by anyone else.",
            "If this was not your agent, revoke the key under Company settings -> Access.",
        )
        subject = f"Key '{key_name}' is now in use"
        button = "View keys"
    else:
        lead = f"En agent tok akkurat i bruk nøkkelen «{key_name}» for {company_name}."
        who = (
            f"Programmet som koblet til kalte seg «{client}». "
            if client
            else "Programmet som koblet til sa ikke hva det het. "
        )
        notes = (
            who + "Nøkkelen du kopierte virker ikke lenger, så kopien i samtalen med agenten kan "
            "ikke brukes av noen andre.",
            "Var det ikke din agent, stopp nøkkelen under Innstillinger for selskapet → Tilgang.",
        )
        subject = f"Nøkkelen «{key_name}» er tatt i bruk"
        button = "Se nøklene"
    return _mail(
        to=to,
        subject=subject,
        text=_text(greeting, lead, url, notes, language=language),
        html_body=_html(
            greeting=greeting, lead=lead, button=button, url=url, notes=notes, language=language
        ),
    )


def key_stopped_mail(
    *,
    to: str,
    full_name: str | None,
    key_name: str,
    company_name: str,
    reason: AgentKeyStop,
    url: str,
    language: Language = "nb",
) -> Mail:
    """Tell a person we stopped their key, and why it was not their doing."""
    en = language == "en"
    greeting = _greeting(full_name, language=language)
    if en:
        if reason is AgentKeyStop.REUSE:
            lead = (
                f"We stopped the key '{key_name}' for {company_name} because it was used "
                "from two places."
            )
            why = (
                "A refresh token your agent had already used was presented again. Someone else "
                "may hold a copy, so the key has been disabled."
            )
        else:
            lead = (
                f"We stopped the key '{key_name}' for {company_name} because it attempted "
                "many unauthorized actions."
            )
            why = (
                "The key was refused many times in a short period, such as requesting other "
                "companies. Because this resembles a stolen key, we stopped it."
            )
        notes = (
            why,
            "To continue using the agent, create a new key under Company settings -> Access. "
            "The books were not changed by stopping the key.",
        )
        subject = f"Key '{key_name}' has been stopped"
        button = "View keys"
    else:
        if reason is AgentKeyStop.REUSE:
            lead = (
                f"Vi stoppet nøkkelen «{key_name}» for {company_name}, fordi den ble brukt fra to "
                "steder."
            )
            why = (
                "En fornyelsesnøkkel som agenten allerede hadde brukt, kom tilbake. Da har trolig "
                "noen andre enn agenten din en kopi, så ingen kan bruke nøkkelen lenger."
            )
        else:
            lead = (
                f"Vi stoppet nøkkelen «{key_name}» for {company_name}, fordi den prøvde mye den "
                "ikke har lov til."
            )
            why = (
                "Nøkkelen ble avvist mange ganger på kort tid, for eksempel ved å spørre etter "
                "andre selskaper enn sitt eget. Slik oppfører en stjålet nøkkel seg, så vi "
                "stoppet den."
            )
        notes = (
            why,
            "Vil du fortsette med agenten, lag en ny nøkkel under Innstillinger for selskapet → "
            "Tilgang og lim den inn hos agenten. Regnskapet er ikke endret av at nøkkelen ble "
            "stoppet.",
        )
        subject = f"Nøkkelen «{key_name}» er stoppet"
        button = "Se nøklene"
    return _mail(
        to=to,
        subject=subject,
        text=_text(greeting, lead, url, notes, language=language),
        html_body=_html(
            greeting=greeting, lead=lead, button=button, url=url, notes=notes, language=language
        ),
    )


# --- Integration keys (docs/agents-and-api.md rule 15) -----------------------------


def integration_key_created_mail(
    *,
    to: str,
    full_name: str | None,
    key_name: str,
    company_name: str,
    url: str,
    language: Language = "nb",
) -> Mail:
    """Tell an owner they made an integration key, so they know if they did not."""
    en = language == "en"
    product = brand.brand_name()
    greeting = _greeting(full_name, language=language)
    if en:
        lead = f"You created the integration key '{key_name}' for {company_name} in {product}."
        notes = (
            "An integration key lets a server create, issue, and send invoices for the company "
            "without asking you, strictly from the IP addresses you listed. Store it in your "
            "server configuration, never in an AI chat.",
            "If this was not you, someone was signed in to your account. Revoke the key under "
            "Company settings -> Integrations immediately, and change your password.",
        )
        subject = f"New integration key for {company_name}"
        button = "View integrations"
    else:
        lead = f"Du laget integrasjonsnøkkelen «{key_name}» for {company_name} i {product}."
        notes = (
            "En integrasjonsnøkkel lar en server lage, utstede og sende fakturaer for selskapet "
            "uten å spørre deg, og bare fra adressene du skrev inn. Den legges i serverens "
            "innstillinger, aldri i en samtale med en KI.",
            "Var det ikke deg, har noen vært logget inn på kontoen din. Stopp nøkkelen under "
            "Innstillinger for selskapet → Integrasjoner med en gang, og bytt passord.",
        )
        subject = f"Ny integrasjonsnøkkel i {company_name}"
        button = "Se integrasjonene"
    return _mail(
        to=to,
        subject=subject,
        text=_text(greeting, lead, url, notes, language=language),
        html_body=_html(
            greeting=greeting, lead=lead, button=button, url=url, notes=notes, language=language
        ),
    )


def integration_key_stopped_mail(
    *,
    to: str,
    full_name: str | None,
    key_name: str,
    company_name: str,
    reason: AgentKeyStop,
    url: str,
    language: Language = "nb",
) -> Mail:
    """Tell an owner their integration key stopped, and why."""
    en = language == "en"
    product = brand.brand_name()
    greeting = _greeting(full_name, language=language)
    if en:
        lead = f"The integration key '{key_name}' for {company_name} no longer works."
        if reason is AgentKeyStop.REFUSALS:
            why = (
                f"{product} stopped it because it was refused many times in a short period, "
                "such as from an unlisted IP address or for endpoints outside invoicing."
            )
        elif reason is AgentKeyStop.NOT_OWNER:
            why = (
                "You are no longer an owner of this company, and only owners may hold "
                "integration keys."
            )
        elif reason is AgentKeyStop.MEMBER_REMOVED:
            why = "You no longer have access to this company."
        elif reason is AgentKeyStop.AGENT:
            why = "The server holding the key requested to revoke it."
        else:
            why = f"The key was stopped in {product}."
        notes = (
            why,
            "The server using it will now be rejected. To continue, an owner must create a new "
            "key under Company settings -> Integrations. The books were not changed.",
        )
        subject = f"Integration key '{key_name}' has been stopped"
        button = "View integrations"
    else:
        lead = f"Integrasjonsnøkkelen «{key_name}» for {company_name} virker ikke lenger."
        if reason is AgentKeyStop.REFUSALS:
            why = (
                f"{product} stoppet den fordi den ble avvist mange ganger på kort tid, for "
                "eksempel fra en adresse den ikke er laget for, eller for noe annet enn "
                "fakturering. Slik oppfører en stjålet nøkkel seg."
            )
        elif reason is AgentKeyStop.NOT_OWNER:
            why = (
                "Du er ikke lenger eier av selskapet, og bare en eier kan ha en integrasjonsnøkkel."
            )
        elif reason is AgentKeyStop.MEMBER_REMOVED:
            why = "Du har ikke lenger tilgang til selskapet."
        elif reason is AgentKeyStop.AGENT:
            why = "Serveren som hadde nøkkelen, ba selv om å stoppe den."
        else:
            why = f"Nøkkelen ble stoppet i {product}."
        notes = (
            why,
            "Serveren som brukte den, får nå avslag. Skal den fortsette, må en eier lage en ny "
            "nøkkel under Innstillinger for selskapet → Integrasjoner og legge den inn i "
            "serverens innstillinger. Regnskapet er ikke endret av at nøkkelen ble stoppet.",
        )
        subject = f"Integrasjonsnøkkelen «{key_name}» er stoppet"
        button = "Se integrasjonene"
    return _mail(
        to=to,
        subject=subject,
        text=_text(greeting, lead, url, notes, language=language),
        html_body=_html(
            greeting=greeting, lead=lead, button=button, url=url, notes=notes, language=language
        ),
    )
