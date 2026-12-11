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

The e-invoice requirement is the one that moves. Lov 19. juni 2026 nr. 39
(pliktig digital bokføring og e-fakturering) makes documentation of sales to
another bokføringspliktig issuable only in an electronic invoice format, with
sending mandatory from 1 January 2027 and receiving from 2030. Until that date
this module warns; from it, the same finding blocks. The date is a constant
rather than a deployment flag, because the law does not care what we configured.
"""

from __future__ import annotations

import enum
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from myntos.domain.faktura import ehf, kid
from myntos.domain.faktura.models import (
    SUPPORTED_CURRENCIES,
    DocumentType,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.totals import nok_restatement, totals
from myntos.domain.faktura.vat import REVERSE_CHARGE_MARKING, VatCategory, is_sales_code
from myntos.domain.ledger.posting import ZERO

# Lov 19. juni 2026 nr. 39. Sending an e-invoice to a bokføringspliktig buyer
# becomes mandatory on this date; before it, the same gap is a warning.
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
) -> list[Violation]:
    """Every requirement ``document`` does not meet, in the order § 5-1 states them.

    ``today`` is passed rather than read from the clock so the caller decides
    what "now" means: the e-invoice rule changes behaviour on a date, and a test
    that cannot move the date cannot cover both sides of it.

    ``peppol_setup_required`` is passed by the API layer when the deployment has
    a Peppol access point configured and this company has not registered for
    e-invoicing yet. Business invoices are then held until the company sets up
    EHF sending, while private-consumer (B2C) invoices remain unaffected.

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
    found += _check_lines(rows)
    found += _check_delivery(document, today=today)
    found += _check_payment(document, today=today)
    found += _check_vat(document, rows)
    found += _check_e_invoice(document, today=today, peppol_setup_required=peppol_setup_required)
    found += _check_attachments(document, attachments)
    return found


def _check_seller(document: SalesDocument) -> list[Violation]:
    """§ 5-1-2 second paragraph: the seller's own details."""
    found: list[Violation] = []
    if not document.seller_name.strip():
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-2",
                field="seller_name",
                message="selgerens navn mangler",
            )
        )
    if document.seller_is_private:
        # Private individuals without an orgnr are identified by name and
        # postal address rather than a 9-digit Brønnøysund number.
        if not (document.seller_address_line and document.seller_address_line.strip()):
            found.append(
                Violation(
                    rule="Selgeropplysninger (privatperson)",
                    field="seller_address_line",
                    message=(
                        "privatperson uten organisasjonsnummer må oppgi adresse på "
                        "salgsdokumentet. Legg inn adresse under Organisasjon → Selskapet"
                    ),
                )
            )
        if document.seller_in_foretaksregisteret:
            found.append(
                Violation(
                    rule="bokføringsforskriften § 5-1-2",
                    field="seller_in_foretaksregisteret",
                    message=(
                        "privatperson uten organisasjonsnummer kan ikke være registrert i "
                        "Foretaksregisteret"
                    ),
                )
            )
        return found
    if not document.seller_orgnr:
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-2",
                field="seller_orgnr",
                message="selgerens organisasjonsnummer mangler",
            )
        )
    if document.seller_in_foretaksregisteret and not document.seller_address_line:
        # The regulation asks for the head-office address alongside the
        # "Foretaksregisteret" marking, so the two are checked together.
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-2",
                field="seller_address_line",
                message=(
                    "foretak registrert i Foretaksregisteret må oppgi hovedkontorets adresse "
                    "på salgsdokumentet"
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
                    f"et {document.seller_organisation_form} er registrert i Foretaksregisteret, "
                    f"og da skal ordet «Foretaksregisteret» stå på salgsdokumentet. "
                    f"Kryss av for det under Organisasjon"
                ),
            )
        )
    return found


def _check_buyer(document: SalesDocument) -> list[Violation]:
    """§ 5-1-2 first paragraph: the buyer, by name and address or orgnr."""
    found: list[Violation] = []
    if not document.buyer_name.strip():
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-2",
                field="buyer_name",
                message="kjøperens navn mangler",
            )
        )
    has_address = bool(document.buyer_address_line or document.buyer_postal_code)
    if not has_address and not document.buyer_orgnr:
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-2",
                field="buyer_address_line",
                message=(
                    "kjøperen må identifiseres med adresse eller organisasjonsnummer, "
                    "navnet alene er ikke nok"
                ),
            )
        )
    return found


def _check_lines(lines: list[SalesDocumentLine]) -> list[Violation]:
    """§ 5-1-1 nr. 3: ytelsens art og omfang."""
    if not lines:
        return [
            Violation(
                rule="bokføringsforskriften § 5-1-1 nr. 3",
                field="lines",
                message="salgsdokumentet må beskrive hva som er solgt; det har ingen linjer",
            )
        ]
    found: list[Violation] = []
    for line in lines:
        if not line.description.strip():
            found.append(
                Violation(
                    rule="bokføringsforskriften § 5-1-1 nr. 3",
                    field=f"lines[{line.line_no}].description",
                    message=f"linje {line.line_no} mangler beskrivelse av ytelsens art",
                )
            )
        if line.quantity == ZERO:
            found.append(
                Violation(
                    rule="bokføringsforskriften § 5-1-1 nr. 3",
                    field=f"lines[{line.line_no}].quantity",
                    message=f"linje {line.line_no} mangler omfang (antall)",
                )
            )
    return found


def _check_delivery(document: SalesDocument, *, today: date) -> list[Violation]:
    """§ 5-1-1 nr. 4: leveringstidspunkt og leveringssted, and § 5-2-2's deadline."""
    found: list[Violation] = []
    if document.delivery_date is None:
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-1 nr. 4",
                field="delivery_date",
                message="leveringstidspunktet mangler",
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
                    "salgsdokumentet skulle vært utstedt senest en måned etter levering "
                    f"({document.delivery_date.isoformat()})"
                ),
                severity=Severity.ADVARSEL,
            )
        )
    if not document.delivery_place:
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-1 nr. 4",
                field="delivery_place",
                message="leveringsstedet mangler",
            )
        )
    return found


def _check_payment(document: SalesDocument, *, today: date) -> list[Violation]:
    """§ 5-1-1 nr. 5: vederlag og forfallsdato.

    A kreditnota is exempt from the due date: it does not fall due, it reverses
    something that did.
    """
    if document.is_credit_note:
        return []
    if document.due_date is None:
        return [
            Violation(
                rule="bokføringsforskriften § 5-1-1 nr. 5",
                field="due_date",
                message="forfallsdato mangler",
            )
        ]
    found = _check_payment_account(document)
    found += _check_payment_reference(document)
    if document.due_date < today:
        # Lawful (§ 5-1-1 nr. 5 asks for a forfallsdato, not for a future one)
        # and the ordinary consequence of invoicing late with terms counted from
        # delivery. Worth saying out loud, because an invoice that arrives
        # already overdue is as often a mistyped date as a deliberate one.
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-1 nr. 5",
                field="due_date",
                message=(
                    f"forfallsdatoen {document.due_date.isoformat()} har allerede vært; "
                    f"fakturaen forfaller i det den sendes"
                ),
                severity=Severity.ADVARSEL,
            )
        )
    return found


def _check_payment_account(document: SalesDocument) -> list[Violation]:
    """No kontonummer, and therefore nowhere to pay the invoice.

    Blocking, and deliberately so: see this module's docstring for why a finding
    that cites no paragraph is allowed to stop an issue. What the buyer receives
    without it is a demand for money with no account on it, in print, and an EHF
    file whose ``cac:PaymentMeans`` is omitted entirely rather than left empty
    (:mod:`myntos.domain.faktura.ehf` cannot emit a partial one without failing
    BR-49), so the KID disappears with it.

    A kreditnota is exempt: it pays nothing out, it reverses something that was
    charged, and it is filtered out by the caller before this runs.

    The number is snapshotted from one of the company's accounts at issue and
    never typed per invoice: what an invoice may choose is *which* account
    (``SalesDocument.bank_account_id``), and a company with none to choose from
    is the case this finding is about. So the fix is always the same one place,
    which is what the message says.
    """
    if not document.seller_bank_account:
        return [
            Violation(
                rule="Betalingsinformasjon",
                field="seller_bank_account",
                message=(
                    "selskapet har ikke noe kontonummer, så fakturaen ville blitt sendt uten "
                    "å si hvor den skal betales. Legg inn en konto under Organisasjon → Selskapet"
                ),
            )
        ]
    if document.currency_code != "NOK" and not getattr(document, "seller_iban", None):
        return [
            Violation(
                rule="Internasjonal betaling",
                field="seller_iban",
                message=(
                    f"fakturaen er i {document.currency_code}, men valgt bankkonto mangler IBAN. "
                    "Legg inn IBAN og BIC/SWIFT på bankkontoen slik at utenlandske kunder kan "
                    "betale fakturaen"
                ),
                severity=Severity.ADVARSEL,
            )
        ]
    return []


def _check_payment_reference(document: SalesDocument) -> list[Violation]:
    """A hand-typed KID whose check digit does not work.

    Not a legal requirement at all (a KID is a banking convenience, and nothing
    in § 5-1 asks for one), so this can only ever be a warning. It is worth
    making because the consequence is invisible until it happens: the payer's
    bank refuses the number, or worse accepts it against a different invoice, and
    the seller finds out when the payment does not reconcile.

    Only a reference the user typed is checked. An automatic one is generated
    with its own check digit (:mod:`myntos.domain.faktura.kid`), so a finding
    here would be our bug rather than the user's, and the check runs against both
    MOD10 and MOD11 because which one applies is between the seller and their
    bank.
    """
    if document.payment_reference_auto or not document.payment_reference:
        return []
    if kid.is_valid(document.payment_reference):
        return []
    return [
        Violation(
            rule="KID-avtale med banken",
            field="payment_reference",
            message=(
                f"kontrollsifferet i KID-en {document.payment_reference} går ikke opp, verken "
                f"etter mod10 eller mod11. Nettbanken til kjøperen vil trolig avvise den. "
                f"Kontroller nummeret, eller la Myntos sette det"
            ),
            severity=Severity.ADVARSEL,
        )
    ]


def _check_vat(document: SalesDocument, lines: list[SalesDocumentLine]) -> list[Violation]:
    """§ 5-1-1 nr. 6 and nr. 7, and § 5-1-5's separate summing."""
    found: list[Violation] = []

    # § 5-1-1 nr. 6: foreign-currency invoices are lawful provided the currency
    # is a recognised ISO 4217 code and a positive NOK exchange rate is locked
    # so VAT and ledger postings can be restated in NOK.
    if document.currency_code not in SUPPORTED_CURRENCIES:
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-1 nr. 6",
                field="currency_code",
                message=(
                    f"valutaen {document.currency_code!r} støttes ikke; velg en gyldig "
                    "ISO-4217-valutakode (for eksempel NOK, EUR, USD, GBP, SEK eller DKK)"
                ),
            )
        )
    elif document.currency_code != "NOK":
        rate = getattr(document, "exchange_rate", None)
        if rate is None or rate <= ZERO:
            found.append(
                Violation(
                    rule="bokføringsforskriften § 5-1-1 nr. 6",
                    field="exchange_rate",
                    message=(
                        f"merverdiavgiften på en faktura i {document.currency_code} skal angis "
                        "i norske kroner, men valutakurs mangler eller kunne ikke hentes fra "
                        "Norges Bank. Oppgi en gyldig valutakurs før utstedelse"
                    ),
                )
            )

    for line in lines:
        if not is_sales_code(line.tax_code):
            found.append(
                Violation(
                    rule="bokføringsforskriften § 5-1-1 nr. 6",
                    field=f"lines[{line.line_no}].tax_code",
                    message=(
                        f"linje {line.line_no} bruker mva-koden {line.tax_code}, "
                        f"som er en inngående kode og ikke kan stå på en salgsfaktura"
                    ),
                )
            )

    computed = totals(document, lines)

    # Charging output VAT without being in Merverdiavgiftsregisteret is not a
    # formality; it is collecting a tax on the state's behalf without the right
    # to, and the money is still owed once discovered. Private individuals
    # without an orgnr can never register for VAT or issue invoices with MVA > 0 %.
    if document.seller_is_private and (
        document.seller_vat_registered
        or computed.tax_total > ZERO
        or any(line.tax_rate > ZERO for line in lines)
    ):
        found.append(
            Violation(
                rule="merverdiavgiftsloven § 15-14",
                field="seller_vat_registered",
                message=(
                    "privatperson uten organisasjonsnummer kan ikke være mva-registrert "
                    "eller beregne merverdiavgift på salgsdokumentet"
                ),
            )
        )
    elif not document.seller_vat_registered and computed.tax_total > ZERO:
        found.append(
            Violation(
                rule="merverdiavgiftsloven § 15-14",
                field="seller_vat_registered",
                message=(
                    "selskapet er ikke registrert i Merverdiavgiftsregisteret og kan "
                    "ikke oppgi merverdiavgift på salgsdokumentet"
                ),
            )
        )

    # BR-O-11: an "outside scope" breakdown cannot share a document with any
    # other. Caught here rather than at the recipient's validator, where it
    # surfaces as a rejected invoice days later.
    categories = {subtotal.category for subtotal in computed.subtotals}
    if VatCategory.OUT_OF_SCOPE in categories and len(categories) > 1:
        found.append(
            Violation(
                rule="EN 16931 BR-O-11",
                field="lines",
                message=(
                    "omsetning utenfor merverdiavgiftsloven kan ikke stå på samme "
                    "faktura som avgiftspliktig omsetning. Skriv to fakturaer"
                ),
            )
        )

    # § 5-1-1 nr. 7. The marking and the suppression of VAT are both applied
    # automatically once the flag is set, so this cannot fail; what it can do is
    # surprise. Someone who ticks omvendt avgiftsplikt on lines coded 25 % gets a
    # document with no VAT on it and no error, and the difference between that
    # and a mistake is only visible if we say so.
    if document.reverse_charge:
        charged = [line for line in lines if line.tax_rate > ZERO]
        if charged:
            found.append(
                Violation(
                    rule="bokføringsforskriften § 5-1-1 nr. 7",
                    field="reverse_charge",
                    message=(
                        f"fakturaen er merket omvendt avgiftsplikt, så det beregnes ikke "
                        f"merverdiavgift, heller ikke på de {len(charged)} linjene som "
                        f"har en avgiftspliktig mva-kode"
                    ),
                    severity=Severity.ADVARSEL,
                )
            )

    if computed.payable <= ZERO and not document.is_credit_note:
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-1 nr. 5",
                field="lines",
                message="salgsdokumentet har ikke noe vederlag",
            )
        )
    elif document.currency_code != "NOK" and not document.is_credit_note:
        nok = nok_restatement(document, computed)
        if nok is not None and nok.payable_nok <= ZERO:
            found.append(
                Violation(
                    rule="bokføringsforskriften § 5-1-1 nr. 5",
                    field="lines",
                    message="salgsdokumentet gir et omregnet beløp på 0,00 kr i NOK",
                )
            )
    return found


def _check_e_invoice(
    document: SalesDocument,
    *,
    today: date,
    peppol_setup_required: bool = False,
) -> list[Violation]:
    """The e-invoice requirement: lov 19. juni 2026 nr. 39.

    An EHF invoice is addressed by the buyer's organisasjonsnummer: it becomes
    the Peppol participant identifier under scheme 0192, and without it there is
    nowhere to send the document. When the deployment has Peppol configured and
    the company has not activated EHF sending yet, business invoices are also
    held until EHF is set up so e-invoicing is the default from the very first
    business invoice.

    Consumers are outside the requirement entirely, which is why
    ``buyer_is_business`` is asked rather than inferred from a missing orgnr.
    """
    if document.seller_is_private or not document.buyer_is_business:
        return []
    found: list[Violation] = []
    if peppol_setup_required and not document.is_credit_note:
        found.append(
            Violation(
                rule="lov 19. juni 2026 nr. 39 (pliktig e-fakturering)",
                field="peppol_registration",
                message=(
                    "selskapet må være satt opp for e-faktura (EHF) før du kan utstede "
                    "faktura til en bedrift. Sett opp e-faktura på Faktura-siden eller under "
                    "Organisasjon → E-faktura"
                ),
                severity=Severity.BLOKKERENDE,
            )
        )
    if not document.buyer_orgnr:
        mandatory = today >= E_INVOICE_MANDATORY_FROM
        found.append(
            Violation(
                rule="lov 19. juni 2026 nr. 39 (pliktig e-fakturering)",
                field="buyer_orgnr",
                message=(
                    "kjøperen er bokføringspliktig, og da skal salgsdokumentet sendes som "
                    "elektronisk faktura. Uten kjøperens organisasjonsnummer kan den ikke "
                    "sendes som e-faktura"
                    + ("" if mandatory else ". Kravet gjelder fra 1. januar 2027")
                ),
                severity=Severity.BLOKKERENDE if mandatory else Severity.ADVARSEL,
            )
        )
    return found


def _check_attachments(
    document: SalesDocument,
    attachments: Sequence[AttachmentLike],
) -> list[Violation]:
    """Check Peppol BIS Billing 3.0 rules for embedded EHF attachments."""
    if not attachments:
        return []
    found: list[Violation] = []
    ehf_total_bytes = 0
    for att in attachments:
        if att.content_type in ehf.EHF_ALLOWED_MIME_TYPES:
            ehf_total_bytes += att.size_bytes
        elif document.buyer_is_business:
            found.append(
                Violation(
                    rule="Peppol BIS Billing 3.0 (CL001)",
                    field="attachments",
                    message=(
                        f"vedlegget «{att.filename}» ({att.content_type}) støttes ikke i EHF "
                        f"og blir ikke lagt inn i EHF-filen, bare på kundeportal og e-post. "
                        f"Bruk PDF, PNG, JPEG, CSV, XLSX eller ODS hvis det skal følge med EHF-en"
                    ),
                    severity=Severity.ADVARSEL,
                )
            )
    if ehf_total_bytes > ehf.MAX_EHF_ATTACHMENTS_TOTAL_BYTES:
        max_mb = ehf.MAX_EHF_ATTACHMENTS_TOTAL_BYTES // (1024 * 1024)
        found.append(
            Violation(
                rule="Peppol BIS Billing 3.0",
                field="attachments",
                message=(
                    f"samlet størrelse på vedlegg til EHF-faktura overstiger grensen på "
                    f"{max_mb} MB. Fjern eller komprimer vedlegg før utstedelse"
                ),
                severity=Severity.BLOKKERENDE,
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
