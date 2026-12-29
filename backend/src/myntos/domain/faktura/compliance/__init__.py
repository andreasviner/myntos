"""What bokføringsforskriften § 5-1 requires, as checks that run before issue.

Pure functions over the models, with no session and no HTTP, for the same reason
as :mod:`myntos.domain.ledger.posting`: the rules that matter legally belong in one
place that can be tested without a database, not spread across a request handler
and a template.

Everything here is checked at **issue**, never on save. A draft is allowed to be
half-written; § 5-1 describes what a salgsdokument must contain when it is
issued, and running the checks earlier would only mean nagging someone about a
field they were about to fill in.

Two severities, and the distinction is not cosmetic:

- :attr:`Severity.BLOKKERENDE`: the document would not satisfy the regulation.
  Issue refuses. Letting it through would produce a numbered, posted, archived
  document that is unlawful, and there is no edit path afterwards to fix it.
- :attr:`Severity.ADVARSEL`: the document is lawful but something is worth
  knowing: a deadline already missed (§ 5-2-2), or a requirement that is not in
  force yet but will be. Blocking on these would be us inventing rules.

One blocking finding is **not** a legal requirement: a missing kontonummer
(:func:`_check_payment_account`). Nothing in § 5-1 asks for one, so by the rule
above it would be a warning. It blocks anyway, because the outcome of letting it
through is the same as an unlawful document and not recoverable in any other
way: a numbered, posted, archived invoice with nowhere to pay it, an EHF file
with no ``PaymentMeans`` at all, and a KID that went nowhere. All of it is
correctable only by crediting the whole thing and writing it again. A warning
would have been shown to the person who already could not see the field they
needed to fill in. Its ``rule`` says where it comes from rather than citing a
paragraph that does not exist; if a check here ever wants to invent law, that
is the bug.

The same goes for :func:`_check_customer_reference`: a customer marked
«Krever referanse» rejects an invoice without their reference or PO number,
and the outcome is again a numbered invoice that can only be credited. Its
``rule`` names the customer's setting, not a paragraph.

The e-invoice requirement is the one that moves. Lov 19. juni 2026 nr. 39
(pliktig digital bokføring og e-fakturering) makes documentation of domestic B2B
sales to another Norwegian bokføringspliktig issuable only in an electronic
invoice format, with sending mandatory from 1 January 2027 and receiving from
2030. Until that date this module warns; from it, the same finding blocks. The
date is a constant rather than a deployment flag, because the law does not care
what we configured. Foreign buyers (``buyer_country != "NO"``) are exempt.
"""

from __future__ import annotations

import enum
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from myntos.core.i18n import is_english
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.faktura import kid
from myntos.domain.faktura.models import (
    DocumentType,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.vat import REVERSE_CHARGE_MARKING
from myntos.domain.ledger.posting import ZERO

from .payment import _check_payment
from .vat_einvoice import _check_attachments, _check_e_invoice, _check_vat

# Lov 19. juni 2026 nr. 39. Sending an e-invoice to a Norwegian bokføringspliktig
# buyer becomes mandatory on this date; before it, the same gap is a warning.
E_INVOICE_MANDATORY_FROM = date(2027, 1, 1)

# § 5-2-2: salgsdokumentasjon skal utstedes snarest mulig og senest en måned
# etter levering. Expressed in days because a month is not a fixed length and
# the check only needs to know whether the deadline is behind us.
ISSUE_DEADLINE_DAYS = 31

# Organisasjonsformer whose sales documents must carry the word
# "Foretaksregisteret" together with the head-office address (§ 5-1-2 second
# paragraph). Aksjeselskap, allmennaksjeselskap and the Norwegian branch of a
# foreign company are always registered there.
FORETAKSREGISTERET_FORMS = frozenset({"AS", "ASA", "NUF"})

# The marking itself, printed by the renderer whenever the flag above is set.
FORETAKSREGISTERET_MARKING = "Foretaksregisteret"


class Severity(enum.StrEnum):
    """Whether a finding stops the document from being issued."""

    BLOKKERENDE = "blokkerende"
    ADVARSEL = "advarsel"


@dataclass(frozen=True)
class Violation:
    """One unmet requirement, with the rule it comes from."""

    # The legal reference, e.g. "bokføringsforskriften § 5-1-1 nr. 4". Carried so
    # the interface can show a user *why* rather than only *what*, and so a
    # change in the regulation is greppable.
    rule: str
    # The field the user has to go and fill in. Names a column on the document,
    # or "lines" for something the line list as a whole is missing.
    field: str
    message: str
    severity: Severity = Severity.BLOKKERENDE


def blocking(violations: Iterable[Violation]) -> list[Violation]:
    """Only the findings that must stop an issue."""
    return [v for v in violations if v.severity is Severity.BLOKKERENDE]


class AttachmentLike(Protocol):
    """Minimal attachment metadata needed by compliance checks."""

    filename: str
    content_type: str
    size_bytes: int


def check(
    document: SalesDocument,
    lines: Iterable[SalesDocumentLine] | None = None,
    *,
    today: date,
    peppol_setup_required: bool = False,
    attachments: Sequence[AttachmentLike] = (),
    seller_bank_account_ocr_enabled: bool | None = None,
    seller_bank_account_kid_config: kid.KidConfig | None = None,
) -> list[Violation]:
    """Every requirement ``document`` does not meet, in the order § 5-1 states them.

    ``today`` is passed rather than read from the clock so the caller decides
    what "now" means: the e-invoice rule changes behaviour on a date, and a test
    that cannot move the date cannot cover both sides of it.

    ``peppol_setup_required`` is passed by the API layer when the deployment has
    a Peppol access point configured and this company has not registered for
    e-invoicing yet. Domestic Norwegian business invoices are then held until
    the company sets up EHF sending, while private-consumer (B2C) and foreign
    invoices remain unaffected.

    ``attachments`` are supplementary files attached to the draft. Files with
    Peppol-allowed MIME types are embedded into the frozen EHF XML at issue;
    unsupported types (such as WebP) produce a warning, and exceeding the 15 MB
    total EHF attachment ceiling blocks issue so the document does not fail at
    the access point.

    § 5-1-1 nr. 1 (nummer og dokumentasjonsdato) has no check of its own. Both
    are set by :func:`~myntos.domain.faktura.service.issue` at the moment it
    assigns them, from the number series and the clock; neither can be supplied
    or withheld by a caller, so a missing one would be our bug rather than the
    user's omission, and a check here would only ever pass.
    """
    rows = list(lines if lines is not None else document.lines)
    found: list[Violation] = []
    found += _check_seller(document)
    found += _check_buyer(document)
    found += _check_customer_reference(document)
    found += _check_lines(rows)
    found += _check_delivery(document, today=today)
    found += _check_payment(
        document,
        today=today,
        seller_bank_account_ocr_enabled=seller_bank_account_ocr_enabled,
        seller_bank_account_kid_config=seller_bank_account_kid_config,
    )
    found += _check_vat(document, rows)
    found += _check_e_invoice(document, today=today, peppol_setup_required=peppol_setup_required)
    found += _check_attachments(document, attachments)
    return found


def _has_text(value: str | None) -> bool:
    """True when ``value`` contains at least one XML-safe non-whitespace character."""
    return bool(strip_illegal_xml_chars(value or "").strip())


def _check_seller(document: SalesDocument) -> list[Violation]:
    """§ 5-1-2 second paragraph: the seller's own details."""
    en = is_english()
    found: list[Violation] = []
    if not _has_text(document.seller_name):
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-2",
                field="seller_name",
                message="seller name is missing" if en else "selgerens navn mangler",
            )
        )
    if document.seller_is_private:
        # Private individuals without an orgnr are identified by name and
        # postal address rather than a 9-digit Brønnøysund number. Not by
        # fødselsnummer either, though users ask for that field: no rule on
        # sales documents asks for one, and printing it on an invoice that goes
        # through the buyer's accounts payable is processing it without the
        # need personopplysningsloven § 12 requires. A business buyer that must
        # report the payment in the a-melding asks the seller for it directly.
        if not _has_text(document.seller_address_line):
            found.append(
                Violation(
                    rule="Selgeropplysninger (privatperson)",
                    field="seller_address_line",
                    message=(
                        (
                            "a private individual without an organisation number must include an "
                            "address on the sales document. Add an address under "
                            "Settings -> Company"
                        )
                        if en
                        else (
                            "privatperson uten organisasjonsnummer må oppgi adresse på "
                            "salgsdokumentet. Legg inn adresse under Organisasjon → Selskapet"
                        )
                    ),
                )
            )
        if document.seller_in_foretaksregisteret:
            found.append(
                Violation(
                    rule="bokføringsforskriften § 5-1-2",
                    field="seller_in_foretaksregisteret",
                    message=(
                        (
                            "a private individual without an organisation number cannot be "
                            "registered in Foretaksregisteret"
                        )
                        if en
                        else (
                            "privatperson uten organisasjonsnummer kan ikke være registrert i "
                            "Foretaksregisteret"
                        )
                    ),
                )
            )
        return found
    if not _has_text(document.seller_orgnr):
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-2",
                field="seller_orgnr",
                message=(
                    "seller organisation number is missing"
                    if en
                    else "selgerens organisasjonsnummer mangler"
                ),
            )
        )
    if document.seller_in_foretaksregisteret and not _has_text(document.seller_address_line):
        # The regulation asks for the head-office address alongside the
        # "Foretaksregisteret" marking, so the two are checked together.
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-2",
                field="seller_address_line",
                message=(
                    (
                        "a business registered in Foretaksregisteret must include its head-office "
                        "address on the sales document"
                    )
                    if en
                    else (
                        "foretak registrert i Foretaksregisteret må oppgi hovedkontorets adresse "
                        "på salgsdokumentet"
                    )
                ),
            )
        )
    # The marking is applied whenever the flag is set, so the flag is what has to
    # be checked, and the organisasjonsform is the evidence. An AS whose flag was
    # never set would otherwise issue documents silently missing a word the
    # regulation requires, and nothing in the document itself would show it.
    if (
        document.seller_organisation_form in FORETAKSREGISTERET_FORMS
        and not document.seller_in_foretaksregisteret
    ):
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-2",
                field="seller_in_foretaksregisteret",
                message=(
                    (
                        f"a {document.seller_organisation_form} is registered in "
                        "Foretaksregisteret, so the word 'Foretaksregisteret' must appear on "
                        "the sales document. Enable this under Settings"
                    )
                    if en
                    else (
                        f"et {document.seller_organisation_form} er registrert i "
                        "Foretaksregisteret, og da skal ordet «Foretaksregisteret» stå på "
                        "salgsdokumentet. Kryss av for det under Organisasjon"
                    )
                ),
            )
        )
    return found


def _check_buyer(document: SalesDocument) -> list[Violation]:
    """§ 5-1-2 first paragraph: the buyer, by name and address or orgnr."""
    en = is_english()
    found: list[Violation] = []
    if not _has_text(document.buyer_name):
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-2",
                field="buyer_name",
                message="buyer name is missing" if en else "kjøperens navn mangler",
            )
        )
    has_address = _has_text(document.buyer_address_line) or _has_text(document.buyer_postal_code)
    if not has_address and not _has_text(document.buyer_orgnr):
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-2",
                field="buyer_address_line",
                message=(
                    (
                        "the buyer must be identified by address or organisation number; "
                        "name alone is not sufficient"
                    )
                    if en
                    else (
                        "kjøperen må identifiseres med adresse eller organisasjonsnummer, "
                        "navnet alene er ikke nok"
                    )
                ),
            )
        )
    return found


def _check_customer_reference(document: SalesDocument) -> list[Violation]:
    """The customer's own rule: no invoice without their reference or PO number.

    Not law. § 5-1-1 asks for no reference at all, and EHF falls back to a
    placeholder ``BuyerReference`` when there is none. It blocks anyway, for the
    reason the kontonummer check blocks: a customer who set «Krever referanse»
    has an accounts payable that sends such an invoice straight back, and an
    issued invoice has no edit path. The only fix afterwards is a credit note
    and a new invoice, three documents for one missing field.

    Read through ``document.party`` only when that relationship is already
    loaded. This module never touches the database, and a lazy load on an async
    session raises; :func:`~myntos.domain.faktura.service.get_document` loads it,
    and ``_snapshot_buyer`` sets it on every draft it addresses to a customer.
    """
    if document.is_credit_note or "party" not in document.__dict__:
        return []
    party = document.__dict__["party"]
    if party is None or not party.reference_required:
        return []
    if _has_text(document.buyer_reference) or _has_text(document.order_reference):
        return []
    en = is_english()
    return [
        Violation(
            rule="kundens krav (Krever referanse)",
            field="buyer_reference",
            message=(
                (
                    "the customer requires a reference on the invoice. Enter 'Your reference' "
                    "or 'Order number (PO)' provided by the customer"
                )
                if en
                else (
                    "kunden krever referanse på fakturaen. Fyll inn «Deres referanse» eller "
                    "«Bestillingsnummer (PO)» med det kunden har gitt deg"
                )
            ),
        )
    ]


def _check_lines(lines: list[SalesDocumentLine]) -> list[Violation]:
    """§ 5-1-1 nr. 3: ytelsens art og omfang."""
    en = is_english()
    if not lines:
        return [
            Violation(
                rule="bokføringsforskriften § 5-1-1 nr. 3",
                field="lines",
                message=(
                    "the sales document must describe what was sold; it has no lines"
                    if en
                    else "salgsdokumentet må beskrive hva som er solgt; det har ingen linjer"
                ),
            )
        ]
    found: list[Violation] = []
    for line in lines:
        if not _has_text(line.description):
            found.append(
                Violation(
                    rule="bokføringsforskriften § 5-1-1 nr. 3",
                    field=f"lines[{line.line_no}].description",
                    message=(
                        f"line {line.line_no} is missing a description of the goods or services"
                        if en
                        else f"linje {line.line_no} mangler beskrivelse av ytelsens art"
                    ),
                )
            )
        if line.quantity == ZERO:
            found.append(
                Violation(
                    rule="bokføringsforskriften § 5-1-1 nr. 3",
                    field=f"lines[{line.line_no}].quantity",
                    message=(
                        f"line {line.line_no} is missing a quantity"
                        if en
                        else f"linje {line.line_no} mangler omfang (antall)"
                    ),
                )
            )
    return found


def _check_delivery(document: SalesDocument, *, today: date) -> list[Violation]:
    """§ 5-1-1 nr. 4: leveringstidspunkt og leveringssted, and § 5-2-2's deadline."""
    en = is_english()
    found: list[Violation] = []
    if document.delivery_date is None:
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-1 nr. 4",
                field="delivery_date",
                message="delivery date is missing" if en else "leveringstidspunktet mangler",
            )
        )
    elif (today - document.delivery_date).days > ISSUE_DEADLINE_DAYS:
        # A warning, not a refusal. The document is late, and it stays late
        # whether or not we issue it; refusing would leave the sale
        # undocumented, which is the worse of the two breaches.
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-2-2",
                field="delivery_date",
                message=(
                    (
                        "the sales document should have been issued within one month of delivery "
                        f"({document.delivery_date.isoformat()})"
                    )
                    if en
                    else (
                        "salgsdokumentet skulle vært utstedt senest en måned etter levering "
                        f"({document.delivery_date.isoformat()})"
                    )
                ),
                severity=Severity.ADVARSEL,
            )
        )
    if not _has_text(document.delivery_place):
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-1 nr. 4",
                field="delivery_place",
                message="delivery location is missing" if en else "leveringsstedet mangler",
            )
        )
    return found


def describe_markings(document: SalesDocument) -> list[str]:
    """The sentences the document itself must carry, in print and in the XML.

    Collected in one function so the PDF and the EHF cannot disagree about what
    the document says; the § 5-1-1 nr. 7 marking in particular is prescribed
    wording, not a note the renderer is free to phrase.
    """
    markings: list[str] = []
    if document.seller_in_foretaksregisteret:
        markings.append(FORETAKSREGISTERET_MARKING)
    if document.reverse_charge:
        markings.append(REVERSE_CHARGE_MARKING)
    if document.document_type is DocumentType.KREDITNOTA:
        markings.append("Kreditnota")
    return markings


__all__ = [
    "E_INVOICE_MANDATORY_FROM",
    "FORETAKSREGISTERET_FORMS",
    "FORETAKSREGISTERET_MARKING",
    "ISSUE_DEADLINE_DAYS",
    "AttachmentLike",
    "Severity",
    "Violation",
    "_check_attachments",
    "_check_buyer",
    "_check_customer_reference",
    "_check_delivery",
    "_check_e_invoice",
    "_check_lines",
    "_check_payment",
    "_check_seller",
    "_check_vat",
    "blocking",
    "check",
    "describe_markings",
]
