"""The invitation email: what it says, and why it says it.

Kept apart from both the transport (:mod:`myntos.core.mail`) and the endpoint
that triggers it, so the wording can be read and asserted on its own. Every
message is Norwegian, addressed to a person who may never have heard of Myntos,
and it answers the three questions such a person actually has: who is asking,
what they are being let into, and what happens if they do nothing.

The link is the whole message. Everything else is context for deciding whether
to follow it, which is why the role is spelled out in words rather than as
``member``, and why the expiry is a date rather than "7 days".

Three things beyond the words carry weight here.

**The mark.** An invitation is often the first thing Myntos ever says to
somebody, and a message with no sender identity on it reads like the phishing it
is shaped exactly like: a stranger's name, a company you may not know, and
a link. The logo travels inside the message rather than being fetched from a
server, for the reasons :mod:`myntos.core.brand` sets out, and the word "Myntos"
sits beside it as text so a client that blocks images still shows a sender.

**The name.** When the inviter addressed this to a person, picked out of the
company's own board list say, the message greets them by that name. It is the
cheapest signal there is that a human chose to send this, and it costs nothing
when absent: the greeting simply is not there.

**The shape.** One lead sentence, one button, then the two facts a person needs
in order to act on it (when the link dies, which address it belongs to) as a
quiet strip, then the reassurance, then the raw URL last of all. The first
version set every one of those at the same weight and bolded the entire role
clause, so a message with five things to say read as a wall with a button
somewhere in the middle. The raw link was the worst of it and cannot be removed,
because a client that strips the button has to leave something clickable: it
sits at the end now, in the faintest grey the message uses, instead of in brand
green halfway up.

**The inviter's address is in the text, not in Reply-To.** A recipient unsure
whether this is genuine needs somebody to ask, and the first version made that
the Reply-To header. A Reply-To on another domain than From is how a phishing
message is built, and spam filters score it as one. Every invitation that
carried one in October 2026 was refused by Cloudflare at its threshold, while
the account mails, identical in layout and without one, went through: three
messages against three, a correlation and not a proof, and a test invitation
whose Reply-To was the recipient's own address did arrive. The header was
worth too little to keep on that evidence. Written in the text, the address
still reaches the reader, and a reply to the message goes to the deployment's
own ``MAIL_REPLY_TO`` like every other one.
"""

from __future__ import annotations

import html
from datetime import datetime

from myntos.core import brand
from myntos.core.i18n import Language
from myntos.core.mail import InlineImage, Mail
from myntos.domain.identity.models import OrganizationRole

# What each role may do, in the words the interface uses. Kept beside the mail
# rather than imported from the frontend's copy for the obvious reason: an
# invitation that promises more than the role carries is worse than one that
# says nothing, so this list is checked against
# myntos.domain.identity.access.permissions_for in the tests.
ROLE_WORDS: dict[OrganizationRole, tuple[str, str]] = {
    OrganizationRole.OWNER: ("eier", "kan alt: regnskap, selskaper, medlemmer og abonnement"),
    OrganizationRole.ADMIN: ("administrator", "kan føre regnskap og styre selskaper og medlemmer"),
    OrganizationRole.REGNSKAPSFORER: (
        "regnskapsfører",
        "har full regnskapstilgang inkludert kontoplan og årsavslutning",
    ),
    OrganizationRole.MEMBER: ("medlem", "kan føre bilag og lage fakturaer"),
    OrganizationRole.VIEWER: ("leser", "kan se regnskapet, men ikke endre noe"),
    OrganizationRole.REVISOR: (
        "revisor",
        "kan gjennomgå regnskapet, eksportere SAF-T og lese hendelsesloggen, men ikke endre noe",
    ),
    OrganizationRole.EMPLOYEE: (
        "ansatt",
        "kan føre egne timer i timelister og bruke ansattportalen (egne lønnsslipper, vakter, "
        "ferie og utlegg), uten innsyn i regnskapet eller andre ansatte",
    ),
    OrganizationRole.FAKTURA: (
        "salg og faktura",
        "kan lage og sende fakturaer, kreditnotaer, purringer, faste fakturaer, tilbud og "
        "ordrebekreftelser, samt administrere kunder og produkter, uten innsyn i regnskapet",
    ),
    OrganizationRole.TILBUD: (
        "tilbud og ordre",
        "kan lage og sende tilbud og ordrebekreftelser, legge til kunder og se produkter, "
        "uten innsyn i regnskapet eller fakturering",
    ),
}

ROLE_WORDS_EN: dict[OrganizationRole, tuple[str, str]] = {
    OrganizationRole.OWNER: (
        "owner",
        "can do everything: bookkeeping, companies, members, and subscription",
    ),
    OrganizationRole.ADMIN: (
        "administrator",
        "can keep the books and manage company settings and members",
    ),
    OrganizationRole.REGNSKAPSFORER: (
        "external accountant",
        "has full bookkeeping access including the chart of accounts and year-end closing",
    ),
    OrganizationRole.MEMBER: ("member", "can record vouchers and issue invoices"),
    OrganizationRole.VIEWER: ("viewer", "can view the books, but cannot make changes"),
    OrganizationRole.REVISOR: (
        "auditor",
        "can review the books, export SAF-T, and read the event log, without making changes",
    ),
    OrganizationRole.EMPLOYEE: (
        "employee",
        "can log your own hours in Timesheets and use the Employee Portal (your own payslips, "
        "shifts, leave, and expenses), with no access to the company books or other employees",
    ),
    OrganizationRole.FAKTURA: (
        "sales & invoicing",
        "can create and send invoices, credit notes, reminders, recurring invoices, quotes, "
        "and order confirmations, and manage customers and products, with no access to the rest "
        "of the books",
    ),
    OrganizationRole.TILBUD: (
        "quotes & orders",
        "can create and send quotes and order confirmations, manage customers, and view products, "
        "with no access to invoices or the rest of the books",
    ),
}

# The greys the message is built from, written out because an email has no
# stylesheet to resolve a token against. Three and no more: everything that is
# not the lead sentence or the button is supporting text, and giving each piece
# of it its own shade is how the first version turned into a wall.
_QUIET = "#5f6661"
_FAINT = "#8a8f8b"
_RULE = "#e8e8e3"
# The strip under the button. Barely off-white: it groups two facts without
# becoming a second thing to look at.
_WASH = "#f6f7f6"

_MONTHS = (
    "januar",
    "februar",
    "mars",
    "april",
    "mai",
    "juni",
    "juli",
    "august",
    "september",
    "oktober",
    "november",
    "desember",
)

_MONTHS_EN = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def _norwegian_date(moment: datetime) -> str:
    """``3. september 2026``. Read by a person, so not ISO 8601."""
    return f"{moment.day}. {_MONTHS[moment.month - 1]} {moment.year}"


def _format_date(moment: datetime, *, language: Language = "nb") -> str:
    """Human-readable date in Norwegian (``3. september 2026``) or English."""
    if language == "en":
        return f"{moment.day} {_MONTHS_EN[moment.month - 1]} {moment.year}"
    return _norwegian_date(moment)


def _first_name(full_name: str | None) -> str | None:
    """The name to greet somebody by, or nothing.

    First name only: "Hei Andreas" is how a colleague writes, and "Hei Andreas
    Edvardsen Lindeman" is how a register does. A single-word name is its own
    first name, and anything blank is no name at all.
    """
    if full_name is None:
        return None
    first = full_name.strip().split(" ")[0] if full_name.strip() else ""
    return first or None


def _detail_row(label: str, value: str, *, last: bool = False) -> str:
    """One label/value line in the strip under the button.

    A table rather than two divs: a table cell is the only box an email client
    can be relied on to place, and the label column has to hold its width
    beside a value long enough to wrap, which an address is.
    """
    padding = "0" if last else "0 0 7px"
    return (
        f'<tr><td style="padding:{padding};font-size:0.82rem;color:{_FAINT};'
        'white-space:nowrap;vertical-align:top;width:6.5rem;">'
        f"{label}</td>"
        f'<td style="padding:{padding};font-size:0.82rem;color:{_QUIET};'
        'vertical-align:top;word-break:break-word;">'
        f"{value}</td></tr>"
    )


def _ask_clause(inviter: str | None, address: str, *, language: Language = "nb") -> str:
    """Whom to ask whether this is genuine, by name when there is one."""
    if language == "en":
        who = "the sender" if inviter is None or inviter.strip() == "" else inviter.strip()
        return f"If you are unsure whether this invitation is genuine, ask {who} at {address}."
    who = "avsenderen" if inviter is None or inviter.strip() == "" else inviter.strip()
    return f"Er du usikker på om invitasjonen er ekte, kan du spørre {who} på {address}."


def _inviter_clause(
    inviter: str | None,
    company: str,
    *,
    role: OrganizationRole = OrganizationRole.MEMBER,
    language: Language = "nb",
) -> str:
    """Who is asking, when we know, and an honest sentence when we do not."""
    product = brand.brand_name()
    if language == "en":
        if role is OrganizationRole.EMPLOYEE:
            if inviter is None or inviter.strip() == "":
                return (
                    f"You have been invited to log hours and use the Employee Portal "
                    f"for {company} on {product}."
                )
            return (
                f"{inviter.strip()} has invited you to log hours and use the Employee Portal "
                f"for {company} on {product}."
            )
        if role is OrganizationRole.FAKTURA:
            if inviter is None or inviter.strip() == "":
                return (
                    f"You have been invited to create invoices and quotes "
                    f"for {company} on {product}."
                )
            return (
                f"{inviter.strip()} has invited you to create invoices and quotes "
                f"for {company} on {product}."
            )
        if role is OrganizationRole.TILBUD:
            if inviter is None or inviter.strip() == "":
                return (
                    f"You have been invited to create quotes and order confirmations "
                    f"for {company} on {product}."
                )
            return (
                f"{inviter.strip()} has invited you to create quotes and order confirmations "
                f"for {company} on {product}."
            )
        if inviter is None or inviter.strip() == "":
            return f"You have been invited to keep the books for {company} on {product}."
        return f"{inviter.strip()} has invited you to keep the books for {company} on {product}."
    if role is OrganizationRole.EMPLOYEE:
        if inviter is None or inviter.strip() == "":
            return (
                f"Du er invitert til å føre timer og bruke ansattportalen for {company} "
                f"på {product}."
            )
        return (
            f"{inviter.strip()} har invitert deg til å føre timer og bruke ansattportalen for "
            f"{company} på {product}."
        )
    if role is OrganizationRole.FAKTURA:
        if inviter is None or inviter.strip() == "":
            return f"Du er invitert til å lage fakturaer og tilbud for {company} på {product}."
        return (
            f"{inviter.strip()} har invitert deg til å lage fakturaer og tilbud for "
            f"{company} på {product}."
        )
    if role is OrganizationRole.TILBUD:
        if inviter is None or inviter.strip() == "":
            return (
                f"Du er invitert til å lage tilbud og ordrebekreftelser for {company} på {product}."
            )
        return (
            f"{inviter.strip()} har invitert deg til å lage tilbud og ordrebekreftelser for "
            f"{company} på {product}."
        )
    if inviter is None or inviter.strip() == "":
        return f"Du er invitert til å føre regnskapet for {company} på {product}."
    return f"{inviter.strip()} har invitert deg til å føre regnskapet for {company} på {product}."


def invitation_mail(
    *,
    to: str,
    company: str,
    role: OrganizationRole,
    invite_url: str,
    expires_at: datetime,
    inviter_name: str | None = None,
    inviter_email: str | None = None,
    recipient_name: str | None = None,
    resent: bool = False,
    language: Language = "nb",
) -> Mail:
    """Compose the invitation in Norwegian (default) or English.

    ``inviter_email`` is named in the text as the address to ask, when the
    inviter has confirmed it; never as the Reply-To (see the module docstring).

    ``recipient_name`` is the person the invitation was addressed to, when the
    inviter named one. ``resent`` says so in one line rather than letting a
    second identical message look like a system that lost the first.
    """
    en = language == "en"
    product = brand.brand_name()
    role_word, role_blurb = (ROLE_WORDS_EN if en else ROLE_WORDS)[role]
    opening = _inviter_clause(inviter_name, company, role=role, language=language)
    if en:
        if role is OrganizationRole.EMPLOYEE:
            cta_label = f"Open Timesheets for {company}"
        elif role is OrganizationRole.FAKTURA:
            cta_label = f"Open invoices for {company}"
        elif role is OrganizationRole.TILBUD:
            cta_label = f"Open quotes for {company}"
        else:
            cta_label = f"Open the books for {company}"
    elif role is OrganizationRole.EMPLOYEE:
        cta_label = f"Åpne timelister for {company}"
    elif role is OrganizationRole.FAKTURA:
        cta_label = f"Åpne faktura for {company}"
    elif role is OrganizationRole.TILBUD:
        cta_label = f"Åpne tilbud for {company}"
    else:
        cta_label = f"Åpne regnskapet for {company}"
    deadline = _format_date(expires_at, language=language)
    greeting = _first_name(recipient_name)
    ask = (
        None
        if inviter_email is None
        else _ask_clause(inviter_name, inviter_email, language=language)
    )
    if en:
        reminder = (
            "This is a resent invitation. The previous link no longer works, so use this one."
            if resent
            else None
        )
        subject = (
            f"Reminder: you are invited to {company} on {product}"
            if resent
            else f"You are invited to {company} on {product}"
        )
        greet_line = f"Hi {greeting},\n\n" if greeting is not None else ""
        text = "".join(
            part
            for part in (
                greet_line,
                f"{opening}\n\n",
                f"{reminder}\n\n" if reminder is not None else "",
                f"""{product} is Norwegian accounting software. Your role will be {role_word}, \
which means you {role_blurb}.

To join:

{invite_url}

This link is personal and valid until {deadline}. You need a {product} account with
this email address ({to}) to accept it. If you do not have an account yet, you can
create one when you follow the link.

If this was unexpected, you do not need to do anything. The invitation expires on
its own, and no one gets access until you accept.

""",
                f"{ask}\n\n" if ask is not None else "",
                f"Best regards,\n{product}\n",
            )
        )
    else:
        # A resend is the same invitation with a new link, and saying so is what
        # keeps the second copy from reading as a duplicate somebody should worry
        # about. The old link stopped working when this one was made, which the
        # recipient needs to know if they still have the first message open.
        reminder = (
            "Dette er invitasjonen sendt på nytt. Den forrige lenken virker ikke lenger, "
            "så bruk denne."
            if resent
            else None
        )
        subject = (
            f"Påminnelse: du er invitert til {company} på {product}"
            if resent
            else f"Du er invitert til {company} på {product}"
        )
        text = "".join(
            part
            for part in (
                f"Hei {greeting},\n\n" if greeting is not None else "",
                f"{opening}\n\n",
                f"{reminder}\n\n" if reminder is not None else "",
                f"""{product} er et norsk regnskapsprogram. Rollen din blir {role_word}, som betyr \
at du {role_blurb}.

Slik blir du med:

{invite_url}

Lenken gjelder bare deg, og bare til {deadline}. Du trenger en {product}-konto med
denne e-postadressen ({to}) for å bruke den. Har du ingen konto, kan du opprette
en når du følger lenken.

Var dette uventet, trenger du ikke gjøre noe. Invitasjonen går ut av seg selv,
og ingen får tilgang til noe før du takker ja.

""",
                f"{ask}\n\n" if ask is not None else "",
                f"Hilsen {product}\n",
            )
        )

    # Everything interpolated is escaped: a company is named by whoever
    # created it, and a name containing a tag would otherwise be markup.
    safe_opening = html.escape(opening)
    safe_role_word = html.escape(role_word)
    safe_role_blurb = html.escape(role_blurb)
    safe_url = html.escape(invite_url, quote=True)
    safe_to = html.escape(to)
    safe_deadline = html.escape(deadline)
    safe_cta_label = html.escape(cta_label)
    safe_greeting = None if greeting is None else html.escape(greeting)
    safe_reminder = None if reminder is None else html.escape(reminder)
    safe_ask = None if ask is None else html.escape(ask)

    hi_word = "Hi" if en else "Hei"
    greeting_markup = (
        ""
        if safe_greeting is None
        else (
            f'<p style="margin:0 0 8px;font-size:0.95rem;color:{_QUIET};">'
            f"{hi_word} {safe_greeting},</p>"
        )
    )
    # Amber and left-ruled rather than the wash used below it: a resend is a
    # notice about the message itself, and it has to read as different from the
    # strip of facts about the invitation.
    reminder_markup = (
        ""
        if safe_reminder is None
        else (
            '<p style="margin:0 0 22px;padding:11px 14px;background:#fdf6e8;'
            "border-left:3px solid #d99b28;border-radius:0 6px 6px 0;"
            f'font-size:0.88rem;color:#6b5324;">{safe_reminder}</p>'
        )
    )
    # In the reassurance's own voice and weight, directly under it: it is the
    # same answer to the same worry, with somebody to ask added.
    ask_markup = (
        ""
        if safe_ask is None
        else f'<p style="margin:0 0 22px;font-size:0.85rem;color:{_QUIET};">{safe_ask}</p>'
    )

    # The two facts that decide whether the link is usable, as label and value
    # rather than as a sentence each. A person checks "is this me, and am I in
    # time" by scanning, and prose makes them read to find out.
    details = "".join(
        (
            _detail_row("Valid until" if en else "Gjelder til", safe_deadline),
            _detail_row("Your email" if en else "Din e-post", safe_to, last=True),
        )
    )

    ink = brand.ink_color()
    cid = brand.logo_cid()
    width = brand.logo_width()
    btn = brand.button_color()
    product = brand.brand_name()
    if en:
        role_html = (
            f'Your role will be <strong style="color:{ink};font-weight:600;">'
            f"{safe_role_word}</strong>, which means you {safe_role_blurb}."
        )
        about_html = (
            f"{html.escape(product)} is Norwegian accounting software. This link is personal and "
            "requires an account with this email address. If you do not have one yet, you can "
            "create one when you follow the link."
        )
        ignore_html = (
            "If this was unexpected, you do not need to do anything. The invitation expires on "
            "its own, and no one gets access until you accept."
        )
        fallback_html = "If the button does not work, copy this link into your browser:"
        html_lang = "en"
    else:
        role_html = (
            f'Rollen din blir <strong style="color:{ink};font-weight:600;">'
            f"{safe_role_word}</strong>, som betyr at du {safe_role_blurb}."
        )
        about_html = (
            f"{html.escape(product)} er et norsk regnskapsprogram. Lenken gjelder bare deg, og "
            "krever en konto på denne e-postadressen. Har du ingen, oppretter du en når du "
            "følger lenken."
        )
        ignore_html = (
            "Var dette uventet, trenger du ikke gjøre noe. Invitasjonen går ut av seg selv, og "
            "ingen får tilgang til noe før du takker ja."
        )
        fallback_html = "Virker ikke knappen, kopier denne lenken inn i nettleseren:"
        html_lang = "nb"

    html_body = f"""<!doctype html>
<html lang="{html_lang}">
  <head>
    <meta charset="utf-8" />
    <!-- Declared light so a client in dark mode restyles the card instead of
         inverting it. An inverted white card puts the mark on a background it
         was never drawn against, and turns the button's green to mud. -->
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
      {greeting_markup}
      <p style="margin:0 0 10px;font-size:1.1rem;font-weight:600;line-height:1.4;
                letter-spacing:-0.01em;color:{ink};">{safe_opening}</p>
      <p style="margin:0 0 22px;font-size:0.95rem;color:{_QUIET};">
        {role_html}
      </p>
      {reminder_markup}
      <p style="margin:0 0 22px;">
        <a href="{safe_url}"
           style="display:inline-block;background:{btn};color:#fff;text-decoration:none;
                  padding:13px 22px;border-radius:8px;font-weight:600;font-size:1rem;"
           >{safe_cta_label}</a>
      </p>
      <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%"
             bgcolor="{_WASH}"
             style="margin:0 0 20px;border-collapse:collapse;background:{_WASH};
                    border-radius:8px;">
        <tr>
          <td style="padding:13px 15px;">
            <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%"
                   style="border-collapse:collapse;">
              {details}
            </table>
          </td>
        </tr>
      </table>
      <p style="margin:0 0 10px;font-size:0.85rem;color:{_QUIET};">
        {about_html}
      </p>
      <p style="margin:0 0 {"10px" if safe_ask is not None else "22px"};font-size:0.85rem;
                color:{_QUIET};">
        {ignore_html}
      </p>
      {ask_markup}
      <p style="margin:0;padding-top:15px;border-top:1px solid {_RULE};
                font-size:0.78rem;color:{_FAINT};">
        {fallback_html}<br />
        <a href="{safe_url}"
           style="color:{_FAINT};word-break:break-all;">{safe_url}</a>
      </p>
    </div>
  </body>
</html>
"""

    return Mail(
        to=to,
        subject=subject,
        text=text,
        html=html_body,
        images=(InlineImage(cid=cid, data=brand.logo_png()),),
    )
