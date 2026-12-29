"""Sender trust classification and SPF/DKIM/DMARC verification for Mottatt emails."""

from __future__ import annotations

import enum
from collections.abc import Sequence
from dataclasses import dataclass

from myntos.core.i18n import current_language
from myntos.domain.mottak import address as address_rules
from myntos.domain.mottak.models import MailDocumentSource


class SenderTrust(enum.StrEnum):
    """Security classification displayed alongside every received email or uploaded item."""

    # Uploaded directly inside Myntos by an authenticated company member (or key).
    EGEN_OPPLASTING = "egen_opplasting"
    # Sender is a verified member of this company and passed auth checks.
    EGEN_BRUKER = "egen_bruker"
    # Sender matches the company's approved-sender allowlist and passed auth checks.
    GODKJENT = "godkjent"
    # Sender is not recognised as a member or approved sender (no spoof signal).
    UKJENT = "ukjent"
    # Auth failure (SPF/DKIM/DMARC fail) or spoof/redirect signal (From vs
    # Envelope/Reply-To mismatch). Always escalates to warning even if the
    # claimed From address looks familiar.
    ADVARSEL = "advarsel"


@dataclass(frozen=True)
class SenderAssessment:
    trust: SenderTrust
    warnings: tuple[str, ...]


def has_positive_sender_auth(
    *,
    sender_email: str,
    envelope_from: str,
    spf_result: str | None,
    dkim_result: str | None,
    dmarc_result: str | None,
    dkim_aligned: bool = False,
) -> bool:
    """Whether the message carries positive, domain-aligned sender authentication.

    Fail-closed: missing, ``none``, or ``neutral`` results never count as passed.
    Requires either ``dmarc=pass`` (with no SPF/DKIM failure), or when DMARC is
    absent/``none``, domain alignment between ``From`` and SMTP ``MAIL FROM``
    combined with ``spf=pass`` (or domain-aligned ``dkim=pass``).
    """
    if dmarc_result == "fail" or spf_result in ("fail", "softfail") or dkim_result == "fail":
        return False
    if dmarc_result == "pass":
        return True
    if dmarc_result not in (None, "none"):
        return False
    from_domain = address_rules.email_domain(sender_email.strip().lower())
    env_domain = address_rules.email_domain(envelope_from.strip().lower())
    if not (from_domain and env_domain and from_domain == env_domain):
        return False
    return spf_result == "pass" or (dkim_result == "pass" and dkim_aligned)


def evaluate_sender_trust(
    *,
    sender_email: str,
    envelope_from: str,
    reply_to: str | None,
    spf_result: str | None,
    dkim_result: str | None,
    dmarc_result: str | None,
    member_emails: frozenset[str],
    allowed_senders: Sequence[str],
    dkim_aligned: bool = False,
    source_kind: str = MailDocumentSource.EPOST.value,
) -> SenderAssessment:
    """Classify sender trustworthiness and list concrete security warnings."""
    if source_kind == MailDocumentSource.OPPLASTING.value:
        # Directly uploaded by an authenticated member of this company inside Myntos:
        # SMTP SPF/DKIM/DMARC checks do not apply and must never emit fake warnings.
        return SenderAssessment(trust=SenderTrust.EGEN_OPPLASTING, warnings=())
    is_en = current_language() == "en"
    normalised_from = sender_email.strip().lower()
    normalised_env = envelope_from.strip().lower()
    normalised_reply = reply_to.strip().lower() if reply_to else None

    warnings: list[str] = []
    auth_failed = False

    if dmarc_result == "fail":
        auth_failed = True
        warnings.append(
            "DMARC failed: the email may have been sent by someone impersonating the sender"
            if is_en
            else "DMARC feilet: e-posten kan være sendt av noen som utgir seg for å være avsenderen"
        )
    if spf_result in ("fail", "softfail"):
        if spf_result == "fail":
            auth_failed = True
        warnings.append(
            f'SPF check returned "{spf_result}": the sending server is not authorised for the '
            "sender domain"
            if is_en
            else f"SPF-sjekk ga «{spf_result}»: avsenderserveren er ikke godkjent for "
            "avsenderdomenet"
        )
    if dkim_result == "fail":
        auth_failed = True
        warnings.append(
            "DKIM signature failed: the content or sender may have been altered"
            if is_en
            else "DKIM-signatur feilet: innholdet eller avsenderen kan være endret"
        )

    from_domain = address_rules.email_domain(normalised_from)
    env_domain = address_rules.email_domain(normalised_env)
    reply_domain = address_rules.email_domain(normalised_reply)

    # A different SMTP envelope domain is normal for billing providers when DMARC
    # passes via aligned DKIM, so only raise a spoofing warning when DMARC did
    # not pass.
    if env_domain and from_domain and env_domain != from_domain and dmarc_result != "pass":
        warnings.append(
            f"Technical sender ({normalised_env}) belongs to a different domain than the From "
            "address"
            if is_en
            else f"Teknisk avsender ({normalised_env}) tilhører et annet domene enn From-adressen"
        )

    if (
        normalised_reply
        and reply_domain
        and from_domain
        and (reply_domain != from_domain or normalised_reply.count("@") != 1)
    ):
        warnings.append(
            f"Reply-To address ({normalised_reply}) points to a different domain than the sender"
            if is_en
            else f"Svaradresse (Reply-To: {normalised_reply}) går til et annet domene enn "
            "avsenderen"
        )

    positive_auth = has_positive_sender_auth(
        sender_email=normalised_from,
        envelope_from=normalised_env,
        spf_result=spf_result,
        dkim_result=dkim_result,
        dmarc_result=dmarc_result,
        dkim_aligned=dkim_aligned,
    )

    is_member = normalised_from in member_emails
    is_allowed = address_rules.sender_matches_allowlist(normalised_from, allowed_senders)

    unknown_sender_warning = (
        "Unknown sender: check the invoice and bank account number carefully before paying"
        if is_en
        else "Ukjent avsender: kontroller faktura og kontonummer nøye før du betaler"
    )

    if auth_failed or warnings:
        return SenderAssessment(trust=SenderTrust.ADVARSEL, warnings=tuple(warnings))
    if not positive_auth:
        missing_auth_warning = (
            "The sender could not be verified with SPF or DMARC. "
            "Check the invoice and bank account number carefully before paying."
            if is_en
            else "Avsenderen kunne ikke bekreftes med SPF eller DMARC. "
            "Kontroller faktura og kontonummer nøye før du betaler."
        )
        if is_member or is_allowed:
            return SenderAssessment(
                trust=SenderTrust.ADVARSEL,
                warnings=(missing_auth_warning,),
            )
        return SenderAssessment(
            trust=SenderTrust.UKJENT,
            warnings=(
                unknown_sender_warning,
                missing_auth_warning,
            ),
        )
    if is_member:
        return SenderAssessment(trust=SenderTrust.EGEN_BRUKER, warnings=())
    if is_allowed:
        return SenderAssessment(trust=SenderTrust.GODKJENT, warnings=())
    return SenderAssessment(
        trust=SenderTrust.UKJENT,
        warnings=(unknown_sender_warning,),
    )
