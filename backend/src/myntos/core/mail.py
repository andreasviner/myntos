"""Sending mail, and the decision not to.

Myntos sends three kinds of message: an invitation to a company's books, and,
to a person about their own account, an address confirmation and a password
reset (:mod:`myntos.domain.identity.account_mail`). That is enough to want a
real transport and not enough to want a dependency, so
sending sits behind a small protocol with two implementations: the standard
library's ``smtplib``, run off the event loop in a worker thread, and Cloudflare
Email Sending over HTTPS for a deployment whose domain is on Cloudflare anyway.

**Both send the same bytes.** :func:`build_message` composes the MIME message
once, and Cloudflare's ``send_raw`` endpoint takes that message rather than a
set of JSON fields it would re-compose its own way. So the transport is a choice
about how a message leaves the building and never about what it says: a
rendering bug reproduces identically on either, and there is one place to fix
it.

Four things are deliberate.

**A deployment without SMTP settings is a supported deployment.** The invitation
flow worked before there was any mail at all, by handing the inviter a link to
pass on themselves, and it still does. Nothing here raises when the settings are
absent; :class:`NullMailer` reports "not sent" and the caller says so in the
interface rather than pretending.

**A failure to send is not a failure to invite.** The invitation exists in the
database the moment it is created, and the mail is a courtesy on top of it. A
refused connection, a greylisting relay or a timeout must not roll back a
membership decision an administrator already made, so :meth:`Mailer.send`
answers with a result rather than an exception, and the API reports whether the
message went out.

**The address is never trusted into a header.** Everything that reaches a header
goes through :func:`_header_safe`, because a newline in a display name is a
header injection: an invitee who registered as ``Kari\\nBcc: everyone@`` would
otherwise write their own recipients.

**A bounce is not a send.** Cloudflare answers a rejected recipient with a
``200`` and the address under ``permanent_bounces``, which is a successful
request about a message that will never arrive. Reported as sent, a typo in an
invited address would take the copy-this-link fallback away from the one inviter
who needs it, so a bounce is reported as a failure to send.

**Accepted is not delivered**, and nothing here can tell the two apart.
Cloudflare answers almost every message with the address under ``queued`` and
runs its spam filter afterwards. On 2026-10-13 and 2026-10-23 it refused three
invitations that way, at exactly its threshold, after this module had reported
each of them as sent, and the page told the inviter so and hid the link. So
``Delivery.sent`` means "handed over", and the invitation pages show the link
whatever it says. Whether a message actually arrived is in Cloudflare's own
analytics (``emailSendingAdaptive``), under the id the success log line names.
"""

from __future__ import annotations

import asyncio
import logging
import re
import smtplib
import ssl
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any, Protocol

import httpx

from myntos.core.config import Settings, get_settings
from myntos.core.mail_guard import guard_outbound_mail, record_recipient_bounce

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class InlineImage:
    """A picture that travels inside the message, referred to as ``cid:``.

    Related to the HTML part rather than attached to the message, which is the
    difference between an image the client draws in place and one it lists at
    the bottom as a file. Never a remote URL: see :mod:`myntos.core.brand` for
    why a logo fetched over HTTP is both a broken image and a read receipt.
    """

    # Matches the ``cid:`` reference in the HTML, without the angle brackets the
    # header needs. Those are added where the part is built.
    cid: str
    data: bytes
    # The image subtype, as in ``image/png``.
    subtype: str = "png"


@dataclass(frozen=True, slots=True)
class MailAttachment:
    """A file attached to a message (for example an issued invoice PDF)."""

    filename: str
    data: bytes
    maintype: str = "application"
    subtype: str = "pdf"


@dataclass(frozen=True, slots=True)
class Mail:
    """One message, composed but not yet addressed to a transport."""

    to: str
    subject: str
    text: str
    # Optional on purpose: a message must be readable as text, and the HTML part
    # is an alternative to it rather than the message itself.
    html: str | None = None
    # Optional mailbox override on the configured sending domain (for instance
    # ``kontakt@myntos.no`` instead of ``no-reply@myntos.no`` for direct
    # feedback replies). Falls back to ``settings.mail_from`` if its domain
    # differs so self-hosted deployments keep SPF/DKIM alignment.
    from_address: str | None = None
    # Set when a reply should reach a person rather than the sending mailbox.
    # Only feedback replies set it, to the contact mailbox they are also sent
    # from. The invitation did, to the inviter's address, and
    # stopped: a Reply-To on another domain than From is the shape of a
    # phishing message, and the invitations that carried one in October 2026
    # were the ones refused as spam (invitation_mail, which names the address
    # in the text instead, says how strong that evidence is).
    reply_to: str | None = None
    # Pictures the HTML part refers to by ``cid:``. Ignored without an HTML
    # part, because there would be nothing to relate them to; a text-only
    # message is still a complete message.
    images: tuple[InlineImage, ...] = ()
    # File attachments (such as a PDF copy of a monthly KI invoice).
    attachments: tuple[MailAttachment, ...] = ()


@dataclass(frozen=True, slots=True)
class Delivery:
    """What happened to a message. Never raised, always returned."""

    # Handed to the transport, which is not the same as arrived: see "Accepted
    # is not delivered" above. False is certain; True is the best anybody knows
    # at the moment the inviter is waiting.
    sent: bool
    # Why not, in prose meant for a log rather than for a recipient. None when
    # it was sent, and when it was not because nothing is configured, which is a
    # deployment's choice and not an incident.
    error: str | None = None


class Mailer(Protocol):
    """Somewhere to hand a composed message."""

    @property
    def configured(self) -> bool:
        """Whether this mailer can send anything at all."""

    async def send(self, mail: Mail) -> Delivery: ...


def _header_safe(value: str) -> str:
    """Strip control chars, lone surrogates, and Unicode line separators from header values.

    Names arrive from user input (an organization's name, a person's full name)
    and end up in Subject and From. CR/LF, C0/C1 controls, and Unicode line
    separators can inject extra headers or break MIME folding, and lone UTF-16
    surrogates (accepted by ``json.loads``) crash UTF-8 MIME serialization.
    """
    cleaned = "".join(
        " "
        if (
            ord(ch) < 0x20
            or 0x7F <= ord(ch) <= 0x9F
            or 0xD800 <= ord(ch) <= 0xDFFF
            or ch in "\u2028\u2029"
        )
        else ch
        for ch in value
    )
    return cleaned.strip()


def _utf8_safe(value: str) -> str:
    """Replace lone UTF-16 surrogates so MIME body and JSON UTF-8 encoding never crash."""
    try:
        value.encode("utf-8")
        return value
    except UnicodeEncodeError:
        return value.encode("utf-8", errors="replace").decode("utf-8")


_FORBIDDEN_RECIPIENT_CHARS = frozenset(",;<>\"'\\()[] \t\r\n")
_MIME_TOKEN_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}$")
_CLOUDFLARE_ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_ASCII_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _sanitize_mime_type(
    maintype: str,
    subtype: str,
    *,
    default_maintype: str,
    default_subtype: str,
    required_maintype: str | None = None,
) -> tuple[str, str]:
    """Validate RFC 2045 MIME type tokens so untrusted metadata cannot inject headers."""
    clean_main = maintype.strip().lower()
    clean_sub = subtype.split(";", 1)[0].strip().lower()
    if (
        not _MIME_TOKEN_RE.fullmatch(clean_main)
        or not _MIME_TOKEN_RE.fullmatch(clean_sub)
        or (required_maintype is not None and clean_main != required_maintype)
    ):
        return default_maintype, default_subtype
    return clean_main, clean_sub


def _validate_address(raw: str, *, role: str = "recipient") -> str:
    # Reject control characters, lone surrogates, Unicode line separators, and
    # invisible format characters (Cf, e.g. zero-width spaces) BEFORE stripping
    # so they cannot reshape a header, spoof a domain, or crash
    # ``email.headerregistry.Address``.
    if any(
        ord(ch) < 0x20
        or 0x7F <= ord(ch) <= 0x9F
        or 0xD800 <= ord(ch) <= 0xDFFF
        or ch in "\u2028\u2029"
        or unicodedata.category(ch) == "Cf"
        for ch in raw
    ):
        raise ValueError(f"invalid {role} email address")
    address = raw.strip()
    if (
        not address
        or len(address) > 255
        or any(ch in _FORBIDDEN_RECIPIENT_CHARS or ch.isspace() for ch in address)
        or address.count("@") != 1
    ):
        raise ValueError(f"invalid {role} email address")
    local, _, domain = address.partition("@")
    if (
        not local
        or len(local) > 64
        or not domain
        or len(domain) > 253
        or "." not in domain
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
        or domain.startswith(".")
        or domain.endswith(".")
        or ".." in domain
    ):
        raise ValueError(f"invalid {role} email address")
    ascii_labels: list[str] = []
    for label in domain.split("."):
        try:
            ascii_label = label.encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise ValueError(f"invalid {role} email address") from None
        if not _ASCII_DNS_LABEL_RE.fullmatch(ascii_label):
            raise ValueError(f"invalid {role} email address")
        ascii_labels.append(ascii_label)
    if len(".".join(ascii_labels)) > 253:
        raise ValueError(f"invalid {role} email address")
    try:
        parsed = Address(addr_spec=address)
    except (ValueError, IndexError):
        # Never chain ``Address``'s internal ValueError: it quotes the raw
        # address string verbatim and would leak recipient PII via ``exc_info``.
        raise ValueError(f"invalid {role} email address") from None
    if parsed.username != local or parsed.domain != domain:
        raise ValueError(f"invalid {role} email address")
    return address


def _wire_address(address: str) -> str:
    """Convert any IDN domain in an email address to ASCII Punycode for wire transport.

    Python's default ``EmailMessage`` serialization encodes non-ASCII domains as
    RFC 2047 encoded-words (``ola@=?utf-8?q?...?=.no``, illegal per RFC 2047 § 5),
    ``make_msgid`` emits non-ASCII Message-IDs that fail ``as_bytes()``, and
    ``smtplib.SMTP.send_message`` fails with ``SMTPNotSupportedError`` against any
    relay without ``SMTPUTF8``. Converting non-ASCII domain labels to lowercase
    A-labels (Punycode) keeps ASCII addresses unchanged while making Norwegian
    IDN domains (``æ``, ``ø``, ``å``) deliverable across SMTP, Cloudflare, and
    HTTP relays.
    """
    local, sep, domain = address.partition("@")
    if not sep or domain.isascii():
        return address
    ascii_domain = ".".join(
        label.encode("idna").decode("ascii").lower() for label in domain.split(".")
    )
    return f"{local}@{ascii_domain}"


def _wire_address_key(address: str) -> str:
    """Case-insensitive, IDN-normalized address key for matching relay bounce/delivery lists."""
    cleaned = address.strip()
    try:
        return _wire_address(cleaned).casefold()
    except UnicodeError:
        return cleaned.casefold()


def resolve_sender(mail: Mail, settings: Settings) -> str:
    """Resolve the sender address for ``mail`` without breaking domain alignment.

    A message may ask for a specific mailbox on the configured sending domain
    (such as ``kontakt@myntos.no`` instead of ``no-reply@myntos.no``). When a
    self-hosted deployment configures ``MAIL_FROM`` on another domain, fall
    back to ``settings.mail_from`` so SPF/DKIM and provider checks still pass.
    """
    configured = settings.mail_from
    if configured is None:  # pragma: no cover - guarded by Settings.mail_configured
        raise ValueError("mail_from is not configured")
    default_sender = _validate_address(configured, role="sender")
    if mail.from_address is None:
        return default_sender
    requested = _validate_address(mail.from_address, role="sender")
    _, _, default_domain = _wire_address(default_sender).partition("@")
    _, _, requested_domain = _wire_address(requested).partition("@")
    if requested_domain.casefold() == default_domain.casefold():
        return requested
    return default_sender


def build_message(mail: Mail, settings: Settings) -> EmailMessage:
    """Turn a :class:`Mail` into the message that goes on the wire.

    Separate from sending so the composition can be asserted in tests without a
    server, and so a deployment with no SMTP host can still be checked for what
    it *would* have said.
    """
    sender = _wire_address(resolve_sender(mail, settings))

    message = EmailMessage()
    local, _, domain = sender.partition("@")
    message["From"] = Address(_header_safe(settings.mail_from_name), local, domain)
    recipient = _wire_address(_validate_address(mail.to, role="recipient"))
    message["To"] = Address(addr_spec=recipient)
    message["Subject"] = _header_safe(mail.subject)
    # Both required of a message by RFC 5322, and both absent from everything
    # Myntos sent until 2026-10-23. A message without them is one of the oldest
    # things a spam filter scores, and Cloudflare's refuses at 5: the account
    # mails were passing at 4 and the invitations being refused at 5. Cloudflare
    # stamps its own Message-ID on what it delivers; this one is for the filter
    # that reads the message before that, and for an SMTP relay that adds none.
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = make_msgid(domain=domain)
    reply_to = (mail.reply_to or settings.mail_reply_to or "").strip() or None
    if reply_to is not None:
        valid_reply_to = _wire_address(_validate_address(reply_to, role="reply-to"))
        message["Reply-To"] = Address(addr_spec=valid_reply_to)
    # Text first, then HTML as the alternative: a client that renders neither
    # still shows something a person can read and act on.
    message.set_content(_utf8_safe(mail.text))
    if mail.html is not None:
        message.add_alternative(_utf8_safe(mail.html), subtype="html")
        _relate_images(message, mail.images)
    for attachment in mail.attachments:
        maintype, subtype = _sanitize_mime_type(
            attachment.maintype,
            attachment.subtype,
            default_maintype="application",
            default_subtype="octet-stream",
        )
        message.add_attachment(
            attachment.data,
            maintype=maintype,
            subtype=subtype,
            filename=_header_safe(attachment.filename) or "vedlegg",
        )
    return message


def _relate_images(message: EmailMessage, images: Sequence[InlineImage]) -> None:
    """Hang ``images`` off the HTML part as ``multipart/related``.

    They have to be related to the HTML alternative, not to the message: a
    ``cid:`` reference resolves within the part that carries it, and an image
    added at the top level is an attachment the reader sees as a file, listed
    at the bottom rather than drawn in place.

    ``get_body`` is how the part is found rather than indexing the payload,
    because it asks the question by name (give me the HTML body) instead of
    depending on ``add_alternative`` having appended it last.
    """
    if not images:
        return
    html_part = message.get_body(preferencelist=("html",))
    if html_part is None:  # pragma: no cover - build_message just added one
        return
    for image in images:
        clean_cid = _header_safe(image.cid).strip("<>")
        if not clean_cid:
            continue
        _, clean_subtype = _sanitize_mime_type(
            "image",
            image.subtype,
            default_maintype="image",
            default_subtype="png",
            required_maintype="image",
        )
        html_part.add_related(
            image.data,
            maintype="image",
            subtype=clean_subtype,
            # Angle brackets: RFC 2392 addresses ``cid:x`` to a part whose
            # Content-ID header is ``<x>``. add_related adds them if they are
            # missing, but writing them is what makes the pairing readable.
            cid=f"<{clean_cid}>",
            # Named, because a client that lists parts anyway should list
            # something a person recognises rather than a bare id.
            filename=f"{clean_cid}.{clean_subtype}",
        )


class NullMailer:
    """The mailer for a deployment that has configured no transport at all.

    It reports what it would have sent, at debug level, and answers "not sent".
    Silence would be worse: the interface tells the user their colleague was
    *not* emailed, and a developer reading the log should be able to see the
    message that did not go.
    """

    configured = False

    async def send(self, mail: Mail) -> Delivery:
        del mail
        logger.debug("mail not sent (no transport configured)")
        return Delivery(sent=False)


class SmtpMailer:
    """SMTP, in a worker thread.

    ``smtplib`` is blocking, and a slow relay would otherwise hold the event
    loop for as long as it takes to answer. One connection per message: Myntos
    sends a handful of invitations a day, and a pooled connection would be a
    cache to invalidate for no gain.
    """

    configured = True

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def send(self, mail: Mail) -> Delivery:
        try:
            message = build_message(mail, self._settings)
        except ValueError as error:
            logger.error("could not build mail for SMTP: %s", type(error).__name__, exc_info=error)
            return Delivery(sent=False, error=type(error).__name__)
        recipient = mail.to.strip()
        decision = await guard_outbound_mail(
            recipient=recipient,
            subject=mail.subject,
            settings=self._settings,
        )
        if not decision.allowed:
            return Delivery(sent=False, error=decision.reason)
        try:
            await asyncio.to_thread(self._deliver, message)
        except (ValueError, OSError, smtplib.SMTPException) as error:
            # Logged at ERROR (without recipient address) so SMTP relay outages
            # and broken credentials reach /drift/; recorder._notify wraps its
            # own calls in suppress_recording() to avoid recursion.
            # Never pass exc_info for SMTPRecipientsRefused or SMTPResponseException
            # subclasses (SMTPDataError, SMTPSenderRefused, SMTPAuthenticationError,
            # etc.) because their raw reply text can embed recipient addresses verbatim.
            if isinstance(error, smtplib.SMTPRecipientsRefused):
                if any(
                    isinstance(code, int) and 500 <= code < 600
                    for code, _msg in error.recipients.values()
                ):
                    record_recipient_bounce(recipient, settings=self._settings)
                logger.error("could not send mail via SMTP: %s", type(error).__name__)
            elif isinstance(error, smtplib.SMTPResponseException):
                logger.error(
                    "could not send mail via SMTP: %s (code=%s)",
                    type(error).__name__,
                    error.smtp_code,
                )
            else:
                logger.error(
                    "could not send mail via SMTP: %s", type(error).__name__, exc_info=error
                )
            return Delivery(sent=False, error=type(error).__name__)
        # By Message-ID rather than by address, for the reason CloudflareMailer
        # gives: the journal is kept longer than a person's account is.
        logger.info("mail handed to the SMTP relay: %s", message["Message-ID"])
        return Delivery(sent=True)

    def _deliver(self, message: EmailMessage) -> None:
        settings = self._settings
        host = settings.smtp_host
        assert host is not None  # noqa: S101 - guarded by Settings.mail_configured
        timeout = settings.smtp_timeout_seconds

        client: smtplib.SMTP | smtplib.SMTP_SSL
        if settings.smtp_tls_mode == "ssl":
            client = smtplib.SMTP_SSL(
                host, settings.smtp_port, timeout=timeout, context=ssl.create_default_context()
            )
        else:
            client = smtplib.SMTP(host, settings.smtp_port, timeout=timeout)
        with client:
            if settings.smtp_tls_mode == "starttls":
                # Verified against the system trust store, which is what
                # create_default_context does. A relay whose certificate does
                # not check out is a relay reading the mail.
                client.starttls(context=ssl.create_default_context())
            smtp_user = (settings.smtp_username or "").strip()
            smtp_pass = (
                settings.smtp_password.get_secret_value()
                if settings.smtp_password is not None
                else ""
            )
            if smtp_user and smtp_pass:
                client.login(smtp_user, smtp_pass)
            client.send_message(message)


# Longer than a page load and shorter than the inviter's patience. The send is
# inline in the invitation request (see the endpoint that creates it), so this is
# time somebody spends watching a button spin; a relay slower than this has
# already failed as far as the interface is concerned, and the invitation itself
# is saved either way.
_HTTP_TIMEOUT = httpx.Timeout(15.0, connect=5.0)


def _client() -> httpx.AsyncClient:
    """The HTTP client one message goes out on.

    Its own function so tests have a seam to replace with a stub transport, and
    so the timeout is decided in exactly one place.
    """
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, trust_env=False, follow_redirects=False)


class CloudflareMailer:
    """Cloudflare Email Sending, over HTTPS.

    The ``send_raw`` endpoint rather than the field-by-field one: it takes the
    MIME message :func:`build_message` already produces, so this transport
    composes nothing of its own and cannot drift from SMTP's rendering. The
    ``from`` field alongside it is the SMTP envelope sender, which is where a
    bounce goes; the header the recipient sees is inside the message.

    No client is kept between messages, for the reason :class:`SmtpMailer` keeps
    no connection: a handful of invitations a day does not earn a pool.
    """

    configured = True

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def send(self, mail: Mail) -> Delivery:
        settings = self._settings
        try:
            sender = _wire_address(resolve_sender(mail, settings))
            message = build_message(mail, settings)
        except ValueError as error:
            logger.error(
                "could not build mail for Cloudflare: %s", type(error).__name__, exc_info=error
            )
            return Delivery(sent=False, error=str(error))
        assert settings.cloudflare_account_id is not None  # noqa: S101 - see mail_configured
        assert settings.cloudflare_email_token is not None  # noqa: S101 - see mail_configured
        assert settings.mail_from is not None  # noqa: S101 - see mail_configured
        account_id = settings.cloudflare_account_id.strip()
        if (
            not account_id
            or ".." in account_id
            or not _CLOUDFLARE_ACCOUNT_ID_RE.fullmatch(account_id)
        ):
            logger.error("invalid Cloudflare account ID configured for mail")
            return Delivery(sent=False, error="invalid Cloudflare account ID")
        url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/email/sending/send_raw"
        recipient = _wire_address(mail.to.strip())
        decision = await guard_outbound_mail(
            recipient=recipient,
            subject=mail.subject,
            settings=settings,
        )
        if not decision.allowed:
            return Delivery(sent=False, error=decision.reason)
        token = settings.cloudflare_email_token.get_secret_value().strip()
        try:
            async with _client() as client:
                response = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "from": sender,
                        "recipients": [recipient],
                        "mime_message": message.as_string(),
                    },
                )
        except httpx.HTTPError as error:
            # Same contract as SmtpMailer: logged at ERROR without recipient PII
            # so outages reach /drift/, returned rather than raised.
            logger.error(
                "could not reach Cloudflare Email Sending: %s",
                type(error).__name__,
                exc_info=error,
            )
            return Delivery(sent=False, error=str(error))

        problem, recipient_issue = _cloudflare_problem(response, recipient=recipient)
        if problem is not None:
            if recipient_issue:
                # Permanent bounce or suppression for a specific recipient address:
                # remember locally by hash so retries stop hammering dead addresses,
                # and keep at WARNING without logging PII.
                record_recipient_bounce(recipient, settings=settings)
                logger.warning("Cloudflare rejected mail recipient: %s", problem)
            else:
                logger.error("Cloudflare Email Sending failed: %s", problem)
            return Delivery(sent=False, error=problem)
        # Cloudflare's id for the message, which is what its analytics are
        # searched by when somebody says nothing arrived, and no address: the
        # journal outlives an account's deletion, while Cloudflare keeps the
        # address beside this id for 31 days. "queued" is the usual word, and it
        # is not delivery (see "Accepted is not delivered" above).
        # A dict by now: _cloudflare_problem refuses a body that is not one.
        result = response.json().get("result")
        if not isinstance(result, dict):
            result = {}
        delivered_lower = {_wire_address_key(str(addr)) for addr in (result.get("delivered") or [])}
        outcome = "delivered" if _wire_address_key(recipient) in delivered_lower else "queued"
        logger.info("mail %s by Cloudflare: %s", outcome, result.get("message_id"))
        return Delivery(sent=True)


def _cloudflare_problem(response: httpx.Response, *, recipient: str) -> tuple[str | None, bool]:
    """Why that message did not go, and whether it is recipient-specific (bounce/suppression).

    Three ways to fail, and only the first looks like one. An HTTP error is
    reported by status; a refusal is reported as ``200`` with ``success: false``
    and a list of errors; and a rejected recipient is reported as an outright
    success carrying the address under ``permanent_bounces``.

    A body that does not parse is treated as a failure rather than as a send.
    Guessing "probably fine" here would tell an inviter their colleague was
    emailed on the strength of a response nobody could read.
    """
    if not (200 <= response.status_code < 300):
        # Log HTTP status and provider error codes only, never raw response
        # text, which can echo recipient email addresses into ERROR logs.
        error_codes = ""
        try:
            err_body: Any = response.json()
            if isinstance(err_body, dict) and isinstance(err_body.get("errors"), list):
                codes = [
                    str(item.get("code"))
                    for item in err_body["errors"][:5]
                    if isinstance(item, dict) and item.get("code") is not None
                ]
                if codes:
                    error_codes = f" (codes={','.join(codes)})"
        except ValueError:
            pass
        return f"HTTP {response.status_code}{error_codes}", False
    try:
        body: Any = response.json()
    except ValueError:
        return "unreadable JSON response", False
    if not isinstance(body, dict):
        return f"unexpected response type: {type(body).__name__}", False
    if not body.get("success", False):
        errors = body.get("errors") or []
        codes = [
            str(item.get("code"))
            for item in errors[:5]
            if isinstance(item, dict) and item.get("code") is not None
        ]
        detail = f"codes={','.join(codes)}" if codes else "refused without saying why"
        return detail, False
    result = body.get("result")
    recipient_key = _wire_address_key(recipient)
    bounced = {
        _wire_address_key(str(addr))
        for addr in (result.get("permanent_bounces") or [] if isinstance(result, dict) else [])
    }
    if recipient_key in bounced:
        # The address itself is wrong, and no retry changes that.
        return "rejected by the receiving server (permanent bounce)", True
    # The same shape of lie, one step earlier: an address on the account's
    # suppression list (it bounced or complained before) is dropped without
    # being tried, and reported inside a successful response. Cloudflare only
    # answers this way when dropping is switched on for the sending subdomain;
    # otherwise the request fails outright and the branch above catches it.
    # Checked against the send_raw reference, 2026-10-09.
    suppressed = {
        _wire_address_key(str(addr))
        for addr in (result.get("suppressed_recipients") or [] if isinstance(result, dict) else [])
    }
    if recipient_key in suppressed:
        return "dropped: the address is on the sending account's suppression list", True
    return None, False


def build_mailer(settings: Settings | None = None) -> Mailer:
    """The mailer this deployment's configuration asks for.

    SMTP wins when both are configured, because naming a relay is the more
    specific act: Cloudflare's credentials may be present for storage-shaped
    reasons, while an ``SMTP_HOST`` was typed to send mail through.
    """
    resolved = settings if settings is not None else get_settings()
    if resolved.smtp_configured:
        return SmtpMailer(resolved)
    if resolved.cloudflare_mail_configured:
        return CloudflareMailer(resolved)
    return NullMailer()
