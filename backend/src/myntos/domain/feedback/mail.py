"""Mails triggered by feedback: operator arrival ping and direct replies to senders.

1. :func:`feedback_notice` is plain text to ``FEEDBACK_NOTIFY_TO`` and nobody
   else, **without the sender's words or contact e-mail**. Mail leaves through
   Cloudflare, which makes no promise about where it is processed
   (docs/ARCHITECTURE.md, "What the mail provider sees"), and what people write
   into a feedback box is whatever is on their screen, which in an accounting
   program is often somebody's books.
2. :func:`feedback_reply` sends **only the operator's own reply** to a sender
   who voluntarily supplied a ``contact_email`` when submitting feedback, from
   the brand's contact mailbox rather than the no-reply one, because it is a
   person writing and an answer should reach a person. It never quotes the
   sender's original submission text, so no accounting data ever travels via
   outbound mail. Both ``triage reply`` and the thank-you sent from ``/drift/``
   use it.
"""

from __future__ import annotations

import html
from datetime import datetime
from zoneinfo import ZoneInfo

from myntos.core import brand
from myntos.core.clock import as_utc
from myntos.core.mail import InlineImage, Mail
from myntos.domain.feedback.models import FeedbackKind, FeedbackSource

KIND_LABELS = {
    FeedbackKind.BUG: "Feil",
    FeedbackKind.IMPROVEMENT: "Forbedring",
    FeedbackKind.REQUEST: "Ønske",
}

_KIND_NOUNS = {
    FeedbackKind.BUG: "feilmelding",
    FeedbackKind.IMPROVEMENT: "forbedringsforslag",
    FeedbackKind.REQUEST: "ønske",
}

_MONTHS_NB = (
    "",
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

_OSLO = ZoneInfo("Europe/Oslo")
_QUIET = "#5f6661"
_FAINT = "#8a8f8b"
_RULE = "#e8e8e3"
_TRIAGE = "uv run python -m myntos.domain.feedback.triage"


def _format_oslo_date(moment: datetime) -> str:
    local = as_utc(moment).astimezone(_OSLO)
    return f"{local.day}. {_MONTHS_NB[local.month]} {local.year}"


def feedback_notice(
    *, to: str, number: int, kind: FeedbackKind, source: FeedbackSource, unread: int
) -> Mail:
    from myntos.core.config import get_settings

    product = brand.brand_name()
    label = KIND_LABELS[kind]
    sender = "en agent" if source is FeedbackSource.AGENT else "en person"
    waiting = "Den er den eneste uleste." if unread <= 1 else f"{unread} er uleste nå."
    settings = get_settings()
    mail_privacy_note = (
        "E-post går gjennom Cloudflare uten noe løfte om EØS, og"
        if not settings.smtp_configured and settings.cloudflare_mail_configured
        else "Vanlig e-post er ikke kryptert ende-til-ende, og"
    )
    text = f"""Ny tilbakemelding i {product}: nummer {number}, «{label}», fra {sender}.
{waiting}

Teksten står ikke her. {mail_privacy_note}
folk skriver det de ser på, som ofte er noens regnskap. Les den på maskinen,
fra backend/:

  {_TRIAGE} show {number}

Flere som kommer i løpet av den neste timen, får ingen egen e-post.

Hilsen {product}
"""
    return Mail(to=to, subject=f"Ny tilbakemelding i {product} ({label.lower()})", text=text)


def feedback_reply(
    *,
    to: str,
    number: int,
    kind: FeedbackKind,
    reply: str,
    created_at: datetime | None = None,
) -> Mail:
    """Compose the operator's direct e-mail reply to a feedback sender.

    Never quotes ``Feedback.text`` so user-submitted content (which may contain
    accounting details) never leaves via outbound mail.
    """
    product = brand.brand_name()
    ink = brand.ink_color()
    cid = brand.logo_cid()
    width = brand.logo_width()
    btn = brand.button_color()
    reply_to = brand.effective_contact_email()
    review_url = brand.effective_trustpilot_url()
    kind_noun = _KIND_NOUNS[kind]
    date_part = f", sendt {_format_oslo_date(created_at)}" if created_at is not None else ""
    # The subject already thanks them, and the operator's own text usually does
    # too, so the intro only says which item this is about.
    intro = f"Dette gjelder tilbakemeldingen din til {product} (#{number}, {kind_noun}{date_part}):"
    follow_up = (
        f"Har du oppfølgingsspørsmål, kan du svare direkte på denne e-posten "
        f"eller skrive til {reply_to}."
        if reply_to
        else "Har du oppfølgingsspørsmål, kan du svare direkte på denne e-posten."
    )
    follow_up_html = (
        "        Har du oppfølgingsspørsmål, kan du svare direkte på denne e-posten eller "
        "skrive til\n"
        f'        <a href="mailto:{html.escape(reply_to, quote=True)}" style="color:{btn};">'
        f"{html.escape(reply_to)}</a>."
        if reply_to
        else "        Har du oppfølgingsspørsmål, kan du svare direkte på denne e-posten."
    )
    review_text = (
        f"\nVil du dele erfaringen din? En kort vurdering av {product} på Trustpilot "
        f"hjelper andre bedrifter som ser etter regnskapsprogram:\n{review_url}\n"
        if review_url
        else ""
    )
    cleaned_reply = reply.strip()
    text = f"""Hei,

{intro}

{cleaned_reply}

{follow_up}
{review_text}
Hilsen {product}
"""

    paragraphs = [p.strip() for p in cleaned_reply.split("\n\n") if p.strip()]
    reply_html = "".join(
        f'<p style="margin:0 0 14px;font-size:0.95rem;line-height:1.6;color:{ink};">'
        f"{'<br />'.join(html.escape(line) for line in para.splitlines())}</p>"
        for para in paragraphs
    )
    review_html = (
        f'      <p style="margin:0 0 14px;font-size:0.88rem;color:{_QUIET};">\n'
        f"        Vil du dele erfaringen din? En kort\n"
        f'        <a href="{html.escape(review_url, quote=True)}" style="color:{btn};">'
        f"vurdering av {html.escape(product)} på Trustpilot</a>\n"
        f"        hjelper andre bedrifter som ser etter regnskapsprogram.\n"
        f"      </p>\n"
        if review_url
        else ""
    )
    html_body = f"""<!doctype html>
<html lang="nb">
  <head>
    <meta charset="utf-8" />
    <meta name="color-scheme" content="light" />
    <meta name="supported-color-schemes" content="light" />
  </head>
  <body style="margin:0;padding:24px;background:#f6f6f4;
               font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
               color:{ink};line-height:1.55;">
    <div style="max-width:36rem;margin:0 auto;background:#fff;border:1px solid #e4e4df;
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
      <p style="margin:0 0 8px;font-size:0.95rem;color:{_QUIET};">Hei,</p>
      <p style="margin:0 0 18px;font-size:0.95rem;color:{_QUIET};">{html.escape(intro)}</p>
      <div style="margin:0 0 20px;padding:16px 18px;background:#f6f9f8;
                  border:1px solid #dfe8e4;border-radius:8px;">
        {reply_html}
      </div>
      <p style="margin:0 0 14px;font-size:0.88rem;color:{_QUIET};">
{follow_up_html}
      </p>
{review_html}      <p style="margin:14px 0 0;padding-top:14px;border-top:1px solid {_RULE};
                font-size:0.85rem;color:{_FAINT};">
        Hilsen {html.escape(product)}
      </p>
    </div>
  </body>
</html>
"""
    return Mail(
        to=to,
        from_address=reply_to,
        subject=f"Takk for tilbakemeldingen din til {product} (#{number})",
        text=text,
        html=html_body,
        reply_to=reply_to,
        images=(InlineImage(cid=cid, data=brand.logo_png()),),
    )
