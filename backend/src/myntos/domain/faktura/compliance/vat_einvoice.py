"""VAT, foreign-currency restatement, e-invoice (EHF), and attachment compliance checks."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import TYPE_CHECKING

from myntos.core.i18n import is_english
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.faktura import ehf
from myntos.domain.faktura.models import (
    SUPPORTED_CURRENCIES,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.totals import nok_restatement, totals
from myntos.domain.faktura.vat import VatCategory, is_sales_code
from myntos.domain.ledger.posting import ZERO

if TYPE_CHECKING:
    from . import AttachmentLike, Violation


def _check_vat(document: SalesDocument, lines: list[SalesDocumentLine]) -> list[Violation]:
    """§ 5-1-1 nr. 6 and nr. 7, and § 5-1-5's separate summing."""
    from . import Severity, Violation

    en = is_english()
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
                    (
                        f"currency {document.currency_code!r} is not supported; choose a valid "
                        "ISO 4217 currency code (for example NOK, EUR, USD, GBP, SEK, or DKK)"
                    )
                    if en
                    else (
                        f"valutaen {document.currency_code!r} støttes ikke; velg en gyldig "
                        "ISO-4217-valutakode (for eksempel NOK, EUR, USD, GBP, SEK eller DKK)"
                    )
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
                        (
                            f"VAT on an invoice in {document.currency_code} must be stated in "
                            "Norwegian kroner, but the exchange rate is missing or could not be "
                            "fetched from Norges Bank. Enter a valid exchange rate before issuing"
                        )
                        if en
                        else (
                            f"merverdiavgiften på en faktura i {document.currency_code} skal angis "
                            "i norske kroner, men valutakurs mangler eller kunne ikke hentes fra "
                            "Norges Bank. Oppgi en gyldig valutakurs før utstedelse"
                        )
                    ),
                )
            )

    invalid_tax_lines = False
    for line in lines:
        if not is_sales_code(line.tax_code):
            invalid_tax_lines = True
            found.append(
                Violation(
                    rule="bokføringsforskriften § 5-1-1 nr. 6",
                    field=f"lines[{line.line_no}].tax_code",
                    message=(
                        (
                            f"line {line.line_no} uses VAT code {line.tax_code}, which is an "
                            "input VAT code and cannot appear on a sales invoice"
                        )
                        if en
                        else (
                            f"linje {line.line_no} bruker mva-koden {line.tax_code}, "
                            "som er en inngående kode og ikke kan stå på en salgsfaktura"
                        )
                    ),
                )
            )

    # Filter out non-sales tax lines before totals() so compliance.check()
    # reports the invalid-code violation alongside all other findings rather
    # than crashing with UnsupportedSalesTaxCodeError.
    calculable_lines = (
        lines
        if (not invalid_tax_lines or document.reverse_charge)
        else [line for line in lines if is_sales_code(line.tax_code)]
    )
    computed = totals(document, calculable_lines)

    categories = {subtotal.category for subtotal in computed.subtotals}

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
                    (
                        "a private individual without an organisation number cannot be "
                        "VAT-registered or charge VAT on a sales document"
                    )
                    if en
                    else (
                        "privatperson uten organisasjonsnummer kan ikke være mva-registrert "
                        "eller beregne merverdiavgift på salgsdokumentet"
                    )
                ),
            )
        )
    elif not document.seller_vat_registered and (
        computed.tax_total > ZERO or VatCategory.STANDARD in categories
    ):
        found.append(
            Violation(
                rule="merverdiavgiftsloven § 15-14",
                field="seller_vat_registered",
                message=(
                    (
                        "the company is not registered in the Norwegian VAT Register and "
                        "cannot charge VAT on the sales document"
                    )
                    if en
                    else (
                        "selskapet er ikke registrert i Merverdiavgiftsregisteret og kan "
                        "ikke oppgi merverdiavgift på salgsdokumentet"
                    )
                ),
            )
        )

    # Warn when a VAT-registered seller uses VAT code 0 ("Ikke mva-registrert")
    # on a non-reverse-charge invoice: the invoice prints Org.nr. ... MVA while
    # code 0 prints "Selger er ikke registrert i Merverdiavgiftsregisteret." and
    # omits the line from the MVA-melding.
    if document.seller_vat_registered and not document.reverse_charge:
        unreg_lines = [line for line in lines if line.tax_code == "0"]
        if unreg_lines:
            found.append(
                Violation(
                    rule="bokføringsforskriften § 5-1-2",
                    field="lines",
                    message=(
                        (
                            f"the company is registered in the Norwegian VAT Register, but "
                            f"{len(unreg_lines)} line(s) use VAT code 0 ('Not VAT-registered'). "
                            "Choose VAT code 3/31/33 for taxable sales, 5 for zero-rated sales, "
                            "6 for VAT-exempt sales, or 52 for exports"
                        )
                        if en
                        else (
                            f"selskapet er registrert i Merverdiavgiftsregisteret, men "
                            f"{len(unreg_lines)} linje(r) bruker mva-kode 0 (Ikke mva-registrert). "
                            "Velg mva-kode 3/31/33 for avgiftspliktig salg, 5 for avgiftsfritt "
                            "salg, 6 for unntatt omsetning eller 52 for utførsel"
                        )
                    ),
                    severity=Severity.ADVARSEL,
                )
            )

    # EN 16931 BR-G-02 strictly requires Seller VAT Identifier (BT-31, NO...MVA)
    # whenever a line carries category G (Export outside the EU, VAT code 52).
    # Unregistered sellers have no BT-31 and do not file an MVA-melding, so they
    # must use VAT code 0 instead.
    if not document.seller_vat_registered and VatCategory.EXPORT in categories:
        found.append(
            Violation(
                rule="EN 16931 BR-G-02",
                field="lines",
                message=(
                    (
                        "export VAT code 52 (category G) requires the seller to be registered "
                        "in the Norwegian VAT Register (EN 16931 BR-G-02). Use VAT code 0 "
                        "when the company is not VAT-registered"
                    )
                    if en
                    else (
                        "mva-kode 52 (utførsel) krever at selskapet er registrert i "
                        "Merverdiavgiftsregisteret (EN 16931 BR-G-02). Bruk mva-kode 0 "
                        "når selskapet ikke er mva-registrert"
                    )
                ),
            )
        )

    # BR-O-11: an "outside scope" breakdown cannot share a document with any
    # other. Caught here rather than at the recipient's validator, where it
    # surfaces as a rejected invoice days later.
    if VatCategory.OUT_OF_SCOPE in categories and len(categories) > 1:
        found.append(
            Violation(
                rule="EN 16931 BR-O-11",
                field="lines",
                message=(
                    (
                        "supplies outside the Norwegian VAT Act cannot appear on the same "
                        "invoice as VAT-taxable supplies. Issue two separate invoices"
                    )
                    if en
                    else (
                        "omsetning utenfor merverdiavgiftsloven kan ikke stå på samme "
                        "faktura som avgiftspliktig omsetning. Skriv to fakturaer"
                    )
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
                        (
                            "the invoice is marked for reverse charge, so no VAT is calculated, "
                            f"not even on the {len(charged)} line(s) carrying a taxable VAT code"
                        )
                        if en
                        else (
                            "fakturaen er merket omvendt avgiftsplikt, så det beregnes ikke "
                            f"merverdiavgift, heller ikke på de {len(charged)} linjene som "
                            "har en avgiftspliktig mva-kode"
                        )
                    ),
                    severity=Severity.ADVARSEL,
                )
            )

    if not invalid_tax_lines and computed.payable <= ZERO and not document.is_credit_note:
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-1 nr. 5",
                field="lines",
                message=(
                    "the sales document has no payable amount"
                    if en
                    else "salgsdokumentet har ikke noe vederlag"
                ),
            )
        )
    elif not invalid_tax_lines and document.currency_code != "NOK" and not document.is_credit_note:
        nok = nok_restatement(document, computed)
        if nok is not None and nok.payable_nok <= ZERO:
            found.append(
                Violation(
                    rule="bokføringsforskriften § 5-1-1 nr. 5",
                    field="lines",
                    message=(
                        "the sales document converts to 0.00 NOK"
                        if en
                        else "salgsdokumentet gir et omregnet beløp på 0,00 kr i NOK"
                    ),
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

    An EHF invoice is addressed by the buyer's Norwegian organisasjonsnummer: it
    becomes the Peppol participant identifier under scheme 0192, and without it
    there is nowhere to send the document. When the deployment has Peppol
    configured and the company has not activated EHF sending yet, domestic
    Norwegian business invoices are also held until EHF is set up so e-invoicing
    is the default from the very first domestic business invoice.

    Consumers and foreign buyers (``buyer_country != "NO"``) are outside the
    Norwegian statutory B2B e-invoicing mandate: foreign businesses do not hold
    a 9-digit Norwegian orgnr and receive PDF or customer share links instead.
    """
    from . import E_INVOICE_MANDATORY_FROM, Severity, Violation

    buyer_country = (getattr(document, "buyer_country", None) or "NO").strip().upper()
    if document.seller_is_private or not document.buyer_is_business or buyer_country != "NO":
        return []
    en = is_english()
    found: list[Violation] = []
    if peppol_setup_required and not document.is_credit_note:
        found.append(
            Violation(
                rule="lov 19. juni 2026 nr. 39 (pliktig e-fakturering)",
                field="peppol_registration",
                message=(
                    (
                        "the company must be set up for e-invoicing (EHF) before issuing an "
                        "invoice to a business. Set up e-invoicing on the Invoices page or "
                        "under Settings -> E-invoicing"
                    )
                    if en
                    else (
                        "selskapet må være satt opp for e-faktura (EHF) før du kan utstede "
                        "faktura til en bedrift. Sett opp e-faktura på Faktura-siden eller under "
                        "Organisasjon → E-faktura"
                    )
                ),
                severity=Severity.BLOKKERENDE,
            )
        )
    if not strip_illegal_xml_chars(document.buyer_orgnr or "").strip():
        mandatory = today >= E_INVOICE_MANDATORY_FROM
        found.append(
            Violation(
                rule="lov 19. juni 2026 nr. 39 (pliktig e-fakturering)",
                field="buyer_orgnr",
                message=(
                    (
                        "the buyer is subject to bookkeeping rules, so the sales document must be "
                        "sent as an electronic invoice. Without the buyer's organisation number it "
                        "cannot be sent as EHF"
                        + ("" if mandatory else ". This requirement takes effect on 1 January 2027")
                    )
                    if en
                    else (
                        "kjøperen er bokføringspliktig, og da skal salgsdokumentet sendes som "
                        "elektronisk faktura. Uten kjøperens organisasjonsnummer kan den ikke "
                        "sendes som e-faktura"
                        + ("" if mandatory else ". Kravet gjelder fra 1. januar 2027")
                    )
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
    from . import Severity, Violation

    if not attachments:
        return []
    en = is_english()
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
                        (
                            f"attachment '{att.filename}' ({att.content_type}) is not supported in "
                            "EHF and will not be embedded in the EHF file, only on the customer "
                            "portal and email. Use PDF, PNG, JPEG, CSV, XLSX, or ODS if it must "
                            "be included in EHF"
                        )
                        if en
                        else (
                            f"vedlegget «{att.filename}» ({att.content_type}) støttes ikke i EHF "
                            "og blir ikke lagt inn i EHF-filen, bare på kundeportal og e-post. "
                            "Bruk PDF, PNG, JPEG, CSV, XLSX eller ODS hvis det skal følge med "
                            "EHF-en"
                        )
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
                    (
                        f"total size of EHF invoice attachments exceeds the {max_mb} MB limit. "
                        "Remove or compress attachments before issuing"
                    )
                    if en
                    else (
                        "samlet størrelse på vedlegg til EHF-faktura overstiger grensen på "
                        f"{max_mb} MB. Fjern eller komprimer vedlegg før utstedelse"
                    )
                ),
                severity=Severity.BLOKKERENDE,
            )
        )
    return found
