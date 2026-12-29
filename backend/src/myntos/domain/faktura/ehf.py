"""EHF / Peppol BIS Billing 3.0: the invoice as UBL 2.1 XML.

This is the format lov 19. juni 2026 nr. 39 requires for sales to another
bokføringspliktig. EHF is Norway's profile of Peppol BIS Billing 3.0, which is
itself a CEN EN 16931 implementation on OASIS UBL 2.1, so the document below
answers to three rule sets at once, and the constraints that look arbitrary are
usually one of them.

Written against the standard rather than through a library, for the same reason
:mod:`myntos.storage.sigv4` signs its own requests: the whole format is a few
hundred lines of element construction, the alternative pulls in a dependency
that must be trusted with the one artefact an auditor will read back, and the
element **order** (the part a generator most easily gets wrong) is fixed by the
XSD sequence either way. Doing it here means the ordering is visible and
testable instead of implicit.

Three things worth knowing before changing anything:

**Order is not style.** UBL declares every element in ``xsd:sequence``, so a
document with the right elements in the wrong order is invalid. ``Invoice`` and
``CreditNote`` do not share an order: ``Invoice`` runs *DueDate,
InvoiceTypeCode, Note*, while ``CreditNote`` runs *DueDate, TaxPointDate,
CreditNoteTypeCode, Note*, which is why the two heads are written out
separately below instead of being parameterised into one.

**VAT is reported per breakdown group, not per line.** ``TaxSubtotal`` mirrors
§ 5-1-5 exactly (:mod:`myntos.domain.faktura.totals`), and EN 16931's
BR-CO-14 checks the document's tax total against the sum of those groups.

**A zero-rate group needs a reason, except the one that must not have one.**
BR-E-10, BR-G-10 and BR-AE-10 require ``TaxExemptionReason`` where no VAT is
charged, and the reasons come from :mod:`myntos.domain.faktura.vat` so the
printed document and the XML give the customer the same explanation. Category
``Z`` is the exception: BR-Z-10 *forbids* a reason on it, because a zero rate is
a rate, not an exemption. The PDF still prints one.

All of this is checked against the published rule sets, not only against our
reading of them: ``tests/test_faktura_ehf_validation.py`` runs every shape of
document this module produces through the UBL 2.1 XSD, the CEN EN 16931
Schematron and the Peppol BIS Billing 3.0 Schematron. The rule ids in the
comments below are the ones those validators report; a change here that makes
one of them fire is a document a Peppol access point will refuse.
"""

from __future__ import annotations

import base64
import io
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.bilag.models import sniff_content_type
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DocumentType,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.totals import (
    DocumentTotals,
    TaxSubtotal,
    nok_restatement,
    totals,
)
from myntos.domain.faktura.vat import VatCategory, category_for, percent
from myntos.domain.ledger.posting import ZERO, quantize_money

# Unit prices are carried at four decimals; see myntos.domain.faktura.models.
# Rounding BT-146 to øre would turn an hourly rate of 1 234.5625 into a
# different rate, and the line total is computed from the unrounded value.
PRICE_EXPONENT = Decimal("0.0001")

INVOICE_NS = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
CREDIT_NOTE_NS = "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"

# What makes this an EN 16931-compliant Peppol BIS Billing 3.0 document. The
# receiving access point routes on these two strings, so they are exact.
CUSTOMIZATION_ID = "urn:cen.eu:en16931:2017#compliant#urn:fdc:peppol.eu:2017:poacc:billing:3.0"
PROFILE_ID = "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"

# Peppol's identifier scheme for a Norwegian organisasjonsnummer. This is what
# turns an orgnr into a routable address.
NORWEGIAN_ORGNR_SCHEME = "0192"

# UNCL 4461. 31 is credit transfer: a Norwegian bank payment.
PAYMENT_MEANS_CREDIT_TRANSFER = "31"

# UNCL 5153. The only tax scheme this system deals in.
VAT_SCHEME = "VAT"

# The scheme for BT-32, the seller's *tax registration* as opposed to its VAT
# number. Peppol's Norwegian rule NO-R-002 looks for the word
# "Foretaksregisteret" exactly here, under this scheme id, and nowhere else.
TAX_REGISTRATION_SCHEME = "TAX"

# BR-Z-10: the one zero category that may not carry a reason; "S" charges VAT
# and has nothing to explain.
_NO_EXEMPTION_REASON = frozenset({VatCategory.STANDARD, VatCategory.ZERO_RATED})

# PEPPOL-EN16931-R003 rejects a document with neither a buyer reference (BT-10)
# nor an order reference (BT-13). The regulation asks for neither, and most
# small-business buyers never give one, so the form leaves "Deres referanse"
# optional and this says, in words the buyer's clerk can read, that there was
# none. Not the buyer's name or our invoice number: BT-10 is the *buyer's*
# routing key, and a plausible-looking value that is not theirs would be routed
# on as if it were.
NO_BUYER_REFERENCE = "Ikke oppgitt"

# OrderReference/ID (BT-13) is mandatory inside the element, and the element is
# also where our own sales order number (BT-14) goes. Peppol BIS Billing 3.0
# says "NA" when there is a sales order and no purchase order.
NO_PURCHASE_ORDER = "NA"

# PEPPOL-EN16931-R002 allows a single document-level note (BT-22) outside
# Germany. The markings and the free text are joined into it, one per line.
NOTE_SEPARATOR = "\n"

# PEPPOL-EN16931-CL001: the exact subset of IANA MIME types allowed inside
# ``cac:AdditionalDocumentReference/cac:Attachment/cbc:EmbeddedDocumentBinaryObject``.
# Any other MIME code (such as image/webp) is a fatal Schematron error at the
# access point, so the generator refuses anything outside this set.
CSV_CONTENT_TYPE: Final = "text/csv"
XLSX_CONTENT_TYPE: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ODS_CONTENT_TYPE: Final = "application/vnd.oasis.opendocument.spreadsheet"
_ZIP_MAGIC: Final = b"PK\x03\x04"
_CSV_DISALLOWED_PREFIXES: Final[tuple[bytes, ...]] = (
    b"pk\x03\x04",
    b"pk\x05\x06",
    b"pk\x07\x08",
    b"mz",
    b"\x7felf",
    b"%pdf-",
    b"\x89png",
    b"\xff\xd8\xff",
    b"\xff\xfe",
    b"\xfe\xff",
    b"<html",
    b"<!doctype",
    b"<svg",
    b"<script",
    b"<?xml",
)

_CSV_CONTROL_RE: Final = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

EHF_ALLOWED_MIME_TYPES: Final[frozenset[str]] = frozenset(
    {
        "application/pdf",
        "image/png",
        "image/jpeg",
        CSV_CONTENT_TYPE,
        XLSX_CONTENT_TYPE,
        ODS_CONTENT_TYPE,
    }
)


def sniff_ehf_attachment_type(
    content: bytes,
    filename: str = "",
    *,
    allow_webp: bool = False,
) -> str | None:
    """Sniff invoice/EHF attachment MIME type from bytes without trusting headers.

    Supports PDF, PNG, JPEG (and optionally WebP) via header magic bytes,
    XLSX/ODS via ZIP central-directory inspection without inflating arbitrary
    payloads, and CSV via strict plain-text checks when ``filename`` ends with
    ``.csv`` (refusing binary, HTML/SVG/XML, or NUL bytes).
    """
    if not content:
        return None
    allowed = EHF_ALLOWED_MIME_TYPES | ({"image/webp"} if allow_webp else set())
    detected = sniff_content_type(content)
    if detected in allowed:
        return detected
    if content.startswith(_ZIP_MAGIC):
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                names = set(archive.namelist())
                if "mimetype" in names:
                    info = archive.getinfo("mimetype")
                    if not (info.flag_bits & 0x1) and info.file_size <= 128:
                        # Bounded read prevents a spoofed central-directory file_size
                        # from inflating a gigabyte payload during MIME sniffing.
                        with archive.open(info) as member:
                            raw_mime = member.read(129)
                        if len(raw_mime) <= 128 and raw_mime.strip() == ODS_CONTENT_TYPE.encode(
                            "ascii"
                        ):
                            return ODS_CONTENT_TYPE
                if "[Content_Types].xml" in names and "xl/workbook.xml" in names:
                    return XLSX_CONTENT_TYPE
        except (zipfile.BadZipFile, EOFError, zlib.error, RuntimeError, NotImplementedError):
            return None
        return None
    if filename.strip().lower().endswith(".csv"):
        if b"\x00" in content:
            return None
        sample = content.lstrip(b"\xef\xbb\xbf \t\r\n")[:64].lower()
        if any(sample.startswith(prefix) for prefix in _CSV_DISALLOWED_PREFIXES):
            return None
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = content.decode("cp1252")
            except UnicodeDecodeError:
                return None
        if _CSV_CONTROL_RE.search(text) is not None:
            return None
        return CSV_CONTENT_TYPE
    return None


# Practical cap on total raw binary bytes embedded in one EHF document (15 MB
# raw -> ~20 MB base64 XML). EN 16931 does not specify a byte limit, but base64
# expands payloads by ~33 % and receiving ERPs/access points routinely reject or
# time out on oversized packages. Staying well below 35 MiB also keeps Myntos's
# own incoming UBL cap (``ubl_reader.MAX_UBL_XML_BYTES``) symmetrical.
MAX_EHF_ATTACHMENTS_TOTAL_BYTES: Final = 15 * 1024 * 1024

_MIME_DEFAULT_EXT: Final[dict[str, str]] = {
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "text/csv": ".csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.oasis.opendocument.spreadsheet": ".ods",
}

# Strip control characters and path separators from UBL @filename values.
_UNSAFE_FILENAME_CHARS = re.compile(r"[\x00-\x1f\x7f/\\]+")


@dataclass(frozen=True)
class EhfAttachment:
    """One binary supporting document embedded in ``cac:AdditionalDocumentReference``.

    ``mime_type`` must belong to :data:`EHF_ALLOWED_MIME_TYPES`
    (``PEPPOL-EN16931-CL001``) and ``content`` must be non-empty.
    """

    id: str
    filename: str
    mime_type: str
    content: bytes
    description: str | None = None


# Registered once, at import. ElementTree keeps the prefix table globally, and
# the alternative is prefixes named ns0/ns1 in a document a human has to read.
ET.register_namespace("cac", CAC)
ET.register_namespace("cbc", CBC)


def _plain(value: Decimal) -> str:
    """A decimal without exponent notation or negative zero.

    ``str(Decimal("1E+2"))`` is ``"1E+2"``, which is a valid decimal to Python and
    not to an XSD validator. Quantities and rates reach this after ``normalize()``
    and would otherwise arrive in exponent form. Negative zero at any scale
    (``-0``, ``-0.00``, ``-0.0000``) is cleared while preserving decimal scale so
    ``PriceAmount`` never emits ``-0.0000`` (fatal CEN EN 16931 BR-27) and
    ``_money`` always keeps two decimals.
    """
    if value == ZERO:
        value = value.copy_abs()
    return format(value, "f")


def _money(value: Decimal) -> str:
    """An amount at exactly two decimals, as every EN 16931 amount must be."""
    return _plain(quantize_money(value))


def _sub(parent: ET.Element, tag: str, text: str | None = None, **attrs: str) -> ET.Element:
    """Append a child element, skipping it entirely when its text is empty.

    Returning the element even when it was skipped would invite callers to hang
    children off something that is not in the tree, so an empty text is only
    allowed for the container elements that pass ``None`` deliberately.
    """
    clean_attrs = {k: strip_illegal_xml_chars(v) for k, v in attrs.items() if v}
    element = ET.SubElement(parent, tag, clean_attrs)
    if text is not None:
        element.text = strip_illegal_xml_chars(text)
    return element


def _optional(parent: ET.Element, tag: str, text: str | None, **attrs: str) -> None:
    """Append a child only when there is non-whitespace XML-safe text to put in it."""
    if text:
        cleaned = strip_illegal_xml_chars(text).strip()
        if cleaned:
            _sub(parent, tag, cleaned, **attrs)


def _cbc(name: str) -> str:
    return f"{{{CBC}}}{name}"


def _cac(name: str) -> str:
    return f"{{{CAC}}}{name}"


# --- Parties ----------------------------------------------------------------------


def _address(
    parent: ET.Element,
    *,
    street: str | None,
    postal_code: str | None,
    city: str | None,
    country: str,
) -> None:
    """A ``cac:PostalAddress``.

    ``cac:Country`` is emitted unconditionally: BR-09 and BR-11 make the country
    code mandatory on both parties, and it is the one field of an address that
    has a defensible default.
    """
    address = _sub(parent, _cac("PostalAddress"))
    _optional(address, _cbc("StreetName"), street)
    _optional(address, _cbc("CityName"), city)
    _optional(address, _cbc("PostalZone"), postal_code)
    country_element = _sub(address, _cac("Country"))
    _sub(country_element, _cbc("IdentificationCode"), country)


def _seller_tax_registration(document: SalesDocument) -> str | None:
    """BT-32, the seller's tax registration, or ``None`` when it has nothing to add.

    Two different jobs share this one field, because EN 16931 defines it as
    "a reference that enables the Seller to state his registered tax status":

    - **Foretaksregisteret.** § 5-1-2 wants the word on the document, and Peppol's
      NO-R-002 looks for it here (``CompanyID`` = "Foretaksregisteret" under
      scheme ``TAX``). The ``cbc:Note`` carries it as well, for the person
      reading; this is the copy a receiving system can find.
    - **A seller outside Merverdiavgiftsregisteret.** Its lines are category
      ``E``, and BR-E-02 refuses an ``E`` line unless the seller states *some*
      tax identifier. Such a seller has no VAT number by definition, so its
      organisasjonsnummer (the identifier Skatteetaten knows it by) is the
      honest one. This is how XRechnung does the same for the German
      Kleinunternehmer, with the Steuernummer in the same slot.

    A seller that is both in Foretaksregisteret and unregistered for VAT gets
    the marking: it satisfies BR-E-02 too, and the field holds one value
    (UBL-SR-13 allows a single seller tax registration).
    """
    if document.seller_in_foretaksregisteret:
        from myntos.domain.faktura.compliance import FORETAKSREGISTERET_MARKING

        return FORETAKSREGISTERET_MARKING
    if not document.seller_vat_registered:
        return strip_illegal_xml_chars(document.seller_orgnr or "").strip() or None
    return None


def _supplier(parent: ET.Element, document: SalesDocument) -> None:
    """``cac:AccountingSupplierParty``: us."""
    seller_orgnr = strip_illegal_xml_chars(document.seller_orgnr or "").strip()
    party = _sub(_sub(parent, _cac("AccountingSupplierParty")), _cac("Party"))
    _sub(
        party,
        _cbc("EndpointID"),
        seller_orgnr,
        schemeID=NORWEGIAN_ORGNR_SCHEME,
    )
    identification = _sub(party, _cac("PartyIdentification"))
    _sub(identification, _cbc("ID"), seller_orgnr, schemeID=NORWEGIAN_ORGNR_SCHEME)

    name = _sub(party, _cac("PartyName"))
    _sub(name, _cbc("Name"), document.seller_name)

    _address(
        party,
        street=document.seller_address_line,
        postal_code=document.seller_postal_code,
        city=document.seller_city,
        country=document.seller_country,
    )

    # Only when actually registered. A PartyTaxScheme on a business that is not
    # in Merverdiavgiftsregisteret asserts a VAT identifier it does not hold.
    if document.seller_vat_registered:
        tax_scheme_party = _sub(party, _cac("PartyTaxScheme"))
        _sub(tax_scheme_party, _cbc("CompanyID"), f"NO{seller_orgnr}MVA")
        _sub(_sub(tax_scheme_party, _cac("TaxScheme")), _cbc("ID"), VAT_SCHEME)

    tax_registration = _seller_tax_registration(document)
    if tax_registration:
        registration = _sub(party, _cac("PartyTaxScheme"))
        _sub(registration, _cbc("CompanyID"), tax_registration)
        _sub(_sub(registration, _cac("TaxScheme")), _cbc("ID"), TAX_REGISTRATION_SCHEME)

    legal = _sub(party, _cac("PartyLegalEntity"))
    _sub(legal, _cbc("RegistrationName"), document.seller_name)
    _sub(legal, _cbc("CompanyID"), seller_orgnr, schemeID=NORWEGIAN_ORGNR_SCHEME)


def _customer(parent: ET.Element, document: SalesDocument) -> None:
    """``cac:AccountingCustomerParty``: the buyer.

    The endpoint is what a Peppol access point routes on. It is omitted when the
    buyer has no orgnr, which is the consumer case; the compliance check is what
    stops that document being sent to a business.
    """
    party = _sub(_sub(parent, _cac("AccountingCustomerParty")), _cac("Party"))
    buyer_orgnr = strip_illegal_xml_chars(document.buyer_orgnr or "").strip()
    if buyer_orgnr:
        _sub(party, _cbc("EndpointID"), buyer_orgnr, schemeID=NORWEGIAN_ORGNR_SCHEME)
        identification = _sub(party, _cac("PartyIdentification"))
        _sub(identification, _cbc("ID"), buyer_orgnr, schemeID=NORWEGIAN_ORGNR_SCHEME)

    name = _sub(party, _cac("PartyName"))
    _sub(name, _cbc("Name"), document.buyer_name)

    _address(
        party,
        street=document.buyer_address_line,
        postal_code=document.buyer_postal_code,
        city=document.buyer_city,
        country=document.buyer_country,
    )

    legal = _sub(party, _cac("PartyLegalEntity"))
    _sub(legal, _cbc("RegistrationName"), document.buyer_name)
    if buyer_orgnr:
        _sub(legal, _cbc("CompanyID"), buyer_orgnr, schemeID=NORWEGIAN_ORGNR_SCHEME)


# --- Money ------------------------------------------------------------------------


def _tax_category(parent: ET.Element, subtotal: TaxSubtotal) -> None:
    """``cac:TaxCategory``: the category, its rate, and why it is zero."""
    category = _sub(parent, _cac("TaxCategory"))
    _sub(category, _cbc("ID"), subtotal.category.value)
    if subtotal.category is not VatCategory.OUT_OF_SCOPE:
        _sub(category, _cbc("Percent"), _plain(subtotal.percent))
    # BR-Z-10 forbids a reason on "Z", where the others require one: zero-rated
    # supplies are taxable at 0 %, not exempt. Writing the reason the PDF
    # prints ("Avgiftsfritt salg ...") here is what made every zero-rated
    # invoice fail validation until the Schematron was run against it.
    if subtotal.category not in _NO_EXEMPTION_REASON and subtotal.reason:
        _sub(category, _cbc("TaxExemptionReason"), subtotal.reason)
    _sub(_sub(category, _cac("TaxScheme")), _cbc("ID"), VAT_SCHEME)


def _tax_total(
    parent: ET.Element, document: SalesDocument, computed: DocumentTotals, currency: str
) -> None:
    """``cac:TaxTotal`` in document currency, plus a second NOK ``cac:TaxTotal`` for FX.

    Per Peppol BIS Billing 3.0 (PEPPOL-EN16931-R053 / R054 / R055):
    - First ``cac:TaxTotal`` carries ``currencyID=<DocumentCurrencyCode>`` and
      every ``cac:TaxSubtotal``.
    - When ``TaxCurrencyCode=NOK`` is declared (``currency != "NOK"``), a second
      ``cac:TaxTotal`` carries only ``<cbc:TaxAmount currencyID="NOK">`` and no
      ``cac:TaxSubtotal``, restated at the locked exchange rate (§ 5-1-1 nr. 6).
    """
    tax_total = _sub(parent, _cac("TaxTotal"))
    _sub(tax_total, _cbc("TaxAmount"), _money(computed.tax_total), currencyID=currency)
    for subtotal in computed.subtotals:
        element = _sub(tax_total, _cac("TaxSubtotal"))
        _sub(
            element,
            _cbc("TaxableAmount"),
            _money(subtotal.taxable_amount),
            currencyID=currency,
        )
        _sub(element, _cbc("TaxAmount"), _money(subtotal.tax_amount), currencyID=currency)
        _tax_category(element, subtotal)

    if currency != "NOK":
        nok = nok_restatement(document, computed)
        if nok is None:
            raise ValueError(
                f"Cannot emit TaxCurrencyCode=NOK TaxTotal for {currency} without exchange_rate"
            )
        tax_total_nok = _sub(parent, _cac("TaxTotal"))
        _sub(tax_total_nok, _cbc("TaxAmount"), _money(nok.tax_total_nok), currencyID="NOK")


def _document_allowances(
    parent: ET.Element, document: SalesDocument, computed: DocumentTotals, currency: str
) -> None:
    """Document-level ``cac:AllowanceCharge`` entries, one per VAT category bucket.

    Placed after ``cac:PaymentTerms`` and before ``cac:TaxTotal`` per the UBL 2.1
    sequence for both ``Invoice`` and ``CreditNote``.
    """
    is_en = (document.language or DEFAULT_LANGUAGE) == "en"
    reason = "Invoice discount" if is_en else "Fakturarabatt"
    for item in computed.allowances:
        allowance = _sub(parent, _cac("AllowanceCharge"))
        _sub(allowance, _cbc("ChargeIndicator"), "false")
        # UNCL 5189 code 95 = Discount.
        _sub(allowance, _cbc("AllowanceChargeReasonCode"), "95")
        _sub(allowance, _cbc("AllowanceChargeReason"), reason)
        if item.percent_factor is not None:
            _sub(allowance, _cbc("MultiplierFactorNumeric"), _plain(item.percent_factor))
        _sub(allowance, _cbc("Amount"), _money(item.amount), currencyID=currency)
        if item.base_amount is not None:
            _sub(allowance, _cbc("BaseAmount"), _money(item.base_amount), currencyID=currency)
        tax_cat = _sub(allowance, _cac("TaxCategory"))
        _sub(tax_cat, _cbc("ID"), item.category.value)
        if item.category is not VatCategory.OUT_OF_SCOPE:
            _sub(tax_cat, _cbc("Percent"), _plain(item.tax_percent))
        _sub(_sub(tax_cat, _cac("TaxScheme")), _cbc("ID"), VAT_SCHEME)


def _monetary_total(parent: ET.Element, computed: DocumentTotals, currency: str) -> None:
    """``cac:LegalMonetaryTotal`` -- the foot of the document."""
    total = _sub(parent, _cac("LegalMonetaryTotal"))
    _sub(total, _cbc("LineExtensionAmount"), _money(computed.line_total), currencyID=currency)
    _sub(total, _cbc("TaxExclusiveAmount"), _money(computed.tax_exclusive), currencyID=currency)
    _sub(total, _cbc("TaxInclusiveAmount"), _money(computed.tax_inclusive), currencyID=currency)
    if computed.allowance_total > ZERO:
        _sub(
            total,
            _cbc("AllowanceTotalAmount"),
            _money(computed.allowance_total),
            currencyID=currency,
        )
    _sub(total, _cbc("PayableAmount"), _money(computed.payable), currencyID=currency)


def _line(
    parent: ET.Element, document: SalesDocument, line: SalesDocumentLine, currency: str
) -> None:
    """One ``cac:InvoiceLine`` / ``cac:CreditNoteLine``.

    A discount is expressed as a line ``AllowanceCharge`` against the undiscounted
    unit price, not by quietly lowering the price: BT-146 is the *item net price*,
    and EN 16931 derives the line amount as ``quantity * price - allowances``. A
    discounted price with no allowance would still add up, but the customer would
    lose the discount they were promised from the face of the document.
    """
    quantity_tag = "InvoicedQuantity" if not document.is_credit_note else "CreditedQuantity"
    element = _sub(parent, _cac("InvoiceLine" if not document.is_credit_note else "CreditNoteLine"))
    _sub(element, _cbc("ID"), str(line.line_no))
    _sub(element, _cbc(quantity_tag), _plain(line.quantity.normalize()), unitCode=line.unit_code)
    _sub(element, _cbc("LineExtensionAmount"), _money(line.net_amount), currencyID=currency)

    extended = quantize_money(line.quantity * line.unit_price)
    discount = extended - line.net_amount
    if discount > ZERO:
        is_en = (document.language or DEFAULT_LANGUAGE) == "en"
        allowance = _sub(element, _cac("AllowanceCharge"))
        # false = allowance (a deduction); true would be a charge.
        _sub(allowance, _cbc("ChargeIndicator"), "false")
        # BR-42: an allowance needs a reason or a reason code.
        _sub(allowance, _cbc("AllowanceChargeReason"), "Discount" if is_en else "Rabatt")
        if line.discount_rate > ZERO:
            _sub(allowance, _cbc("MultiplierFactorNumeric"), _plain(percent(line.discount_rate)))
        _sub(allowance, _cbc("Amount"), _money(discount), currencyID=currency)
        if line.discount_rate > ZERO and extended > ZERO:
            _sub(allowance, _cbc("BaseAmount"), _money(extended), currencyID=currency)

    item = _sub(element, _cac("Item"))
    _sub(item, _cbc("Name"), line.description)
    treatment = category_for(line.tax_code, reverse_charge=document.reverse_charge)
    rate = line.tax_rate if treatment.category is VatCategory.STANDARD else ZERO
    classified = _sub(item, _cac("ClassifiedTaxCategory"))
    _sub(classified, _cbc("ID"), treatment.category.value)
    if treatment.category is not VatCategory.OUT_OF_SCOPE:
        _sub(classified, _cbc("Percent"), _plain(percent(rate)))
    _sub(_sub(classified, _cac("TaxScheme")), _cbc("ID"), VAT_SCHEME)

    price = _sub(element, _cac("Price"))
    _sub(
        price,
        _cbc("PriceAmount"),
        _plain(line.unit_price.quantize(PRICE_EXPONENT)),
        currencyID=currency,
    )


# --- The document ------------------------------------------------------------------


def _payment(parent: ET.Element, document: SalesDocument) -> None:
    """``cac:PaymentMeans`` and ``cac:PaymentTerms``.

    Emitted only when there is somewhere to pay. An empty ``PaymentMeans`` fails
    BR-49, which wants a means code on any that is present, so the choice is
    between a complete block and none, never a placeholder.

    Domestic Norwegian NOK invoices (``NO`` seller, ``NO`` buyer, ``NOK``) always
    emit the 11-digit Norwegian BBAN in ``cac:PayeeFinancialAccount/cbc:ID`` and
    omit ``cac:FinancialInstitutionBranch`` (BIC). Putting a Norwegian IBAN in
    ``PayeeFinancialAccount/ID`` alongside a Norwegian KID (``cbc:PaymentID``)
    causes receiving Norwegian ERPs and banks to classify the payment as an IBAN
    transfer and reject the KID as incompatible. Foreign-currency and
    cross-border invoices emit IBAN and BIC/SWIFT instead (falling back to the
    Norwegian BBAN when no IBAN is stored).
    """
    seller_country = (getattr(document, "seller_country", None) or "NO").strip().upper()
    buyer_country = (getattr(document, "buyer_country", None) or "NO").strip().upper()
    currency = (getattr(document, "currency_code", None) or "NOK").strip().upper()
    seller_iban = getattr(document, "seller_iban", None)
    seller_bic = getattr(document, "seller_bic", None)
    bban = strip_illegal_xml_chars(document.seller_bank_account or "").strip()
    iban = strip_illegal_xml_chars(seller_iban or "").strip()
    bic = strip_illegal_xml_chars(seller_bic or "").strip() or None
    is_domestic_nok = (
        seller_country == "NO"
        and buyer_country == "NO"
        and currency == "NOK"
        and len(bban) == 11
        and bban.isascii()
        and bban.isdigit()
    )
    if is_domestic_nok:
        account_id = bban
        branch_bic = None
    else:
        account_id = iban or bban
        branch_bic = bic
    if account_id:
        means = _sub(parent, _cac("PaymentMeans"))
        _sub(means, _cbc("PaymentMeansCode"), PAYMENT_MEANS_CREDIT_TRANSFER)
        # The KID. Carried here so the payment reconciles at the buyer's end
        # without anyone retyping it.
        _optional(means, _cbc("PaymentID"), document.payment_reference)
        account = _sub(means, _cac("PayeeFinancialAccount"))
        _sub(account, _cbc("ID"), account_id)
        if branch_bic:
            branch = _sub(account, _cac("FinancialInstitutionBranch"))
            _sub(branch, _cbc("ID"), branch_bic)

    if document.due_date is not None and not document.is_credit_note:
        terms = _sub(parent, _cac("PaymentTerms"))
        _sub(terms, _cbc("Note"), f"Forfall {document.due_date.isoformat()}")


def _delivery(parent: ET.Element, document: SalesDocument) -> None:
    """``cac:Delivery``: § 5-1-1 nr. 4's leveringstidspunkt and leveringssted."""
    delivery_place = strip_illegal_xml_chars(document.delivery_place or "").strip()
    if document.delivery_date is None and not delivery_place:
        return
    delivery = _sub(parent, _cac("Delivery"))
    if document.delivery_date is not None:
        _sub(delivery, _cbc("ActualDeliveryDate"), document.delivery_date.isoformat())
    if delivery_place:
        location = _sub(delivery, _cac("DeliveryLocation"))
        _address(
            location,
            street=delivery_place,
            postal_code=None,
            city=None,
            country=document.seller_country,
        )
        # _address writes cac:PostalAddress; cac:DeliveryLocation wants
        # cac:Address for the same content, so retag it in place rather than
        # duplicating the address builder for one differing element name.
        for child in location:
            if child.tag == _cac("PostalAddress"):
                child.tag = _cac("Address")


def _billing_reference(parent: ET.Element, credited: SalesDocument) -> None:
    """The kreditnota's pointer back to the faktura it reverses (§ 5-2-7)."""
    reference = _sub(_sub(parent, _cac("BillingReference")), _cac("InvoiceDocumentReference"))
    _sub(reference, _cbc("ID"), credited.document_number or "")
    if credited.issue_date is not None:
        _sub(reference, _cbc("IssueDate"), credited.issue_date.isoformat())


def _sanitise_attachment_filename(raw: str, mime_type: str) -> str:
    """Normalise an attachment filename so ``@filename`` is always safe and non-empty."""
    base = strip_illegal_xml_chars(raw).replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = _UNSAFE_FILENAME_CHARS.sub("_", base).strip().strip(".")
    if not cleaned:
        ext = _MIME_DEFAULT_EXT.get(mime_type, ".bin")
        return f"vedlegg{ext}"
    return cleaned[:200]


def _deduplicate_filename(filename: str, seen_lower: set[str]) -> str:
    """Ensure every embedded attachment carries a case-insensitively unique filename.

    Preventing duplicate filenames avoids overwrites in receiving accounting
    systems and satisfies strict Peppol rules such as DE-R-022.
    """
    if filename.lower() not in seen_lower:
        seen_lower.add(filename.lower())
        return filename
    stem, dot, ext = filename.rpartition(".")
    if not stem or not dot:
        stem, suffix = filename, ""
    else:
        suffix = f".{ext}"
    counter = 2
    while True:
        candidate = f"{stem[:190]}-{counter}{suffix}"
        if candidate.lower() not in seen_lower:
            seen_lower.add(candidate.lower())
            return candidate
        counter += 1


def _additional_document_references(
    parent: ET.Element, attachments: Sequence[EhfAttachment]
) -> None:
    """Emit ``cac:AdditionalDocumentReference`` entries (BG-24 / BT-122..125).

    Placed immediately after ``cac:BillingReference`` and before
    ``cac:AccountingSupplierParty``, matching the OASIS UBL 2.1 ``xsd:sequence``
    for both ``Invoice`` and ``CreditNote``.
    """
    seen_filenames: set[str] = set()
    for index, item in enumerate(attachments, start=1):
        if item.mime_type not in EHF_ALLOWED_MIME_TYPES:
            raise ValueError(
                f"Unsupported EHF attachment MIME type {item.mime_type!r} (PEPPOL-EN16931-CL001)"
            )
        if not item.content:
            raise ValueError("EHF attachment content cannot be empty")
        doc_id = strip_illegal_xml_chars(item.id or "").strip() or f"VEDLEGG-{index}"
        filename = _deduplicate_filename(
            _sanitise_attachment_filename(item.filename, item.mime_type),
            seen_filenames,
        )
        reference = _sub(parent, _cac("AdditionalDocumentReference"))
        _sub(reference, _cbc("ID"), doc_id)
        description = strip_illegal_xml_chars(item.description or "").strip()
        if description:
            _sub(reference, _cbc("DocumentDescription"), description[:255])
        attachment_el = _sub(reference, _cac("Attachment"))
        _sub(
            attachment_el,
            _cbc("EmbeddedDocumentBinaryObject"),
            base64.b64encode(item.content).decode("ascii"),
            mimeCode=item.mime_type,
            filename=filename,
        )


def _notes(document: SalesDocument) -> list[str]:
    """Free text plus the markings the document is required to carry.

    Imported lazily: :mod:`myntos.domain.faktura.compliance` reads the totals,
    which read the VAT tables, and importing it at module scope would make the
    exporter depend on the checker for a string.
    """
    from myntos.domain.faktura.compliance import describe_markings

    notes = list(describe_markings(document))
    if document.note:
        notes.append(document.note)
    return notes


def build(
    document: SalesDocument,
    credited: SalesDocument | None = None,
    *,
    attachments: Sequence[EhfAttachment] = (),
) -> ET.Element:
    """The UBL tree for ``document``.

    ``credited`` is the faktura a kreditnota reverses; it is required for one and
    ignored for the other.

    The root tag is **unqualified** and carries a literal ``xmlns`` attribute
    rather than being written as ``{namespace}Invoice``. That is what makes the
    serialiser emit the canonical EHF shape: a default namespace on the root,
    ``cac``/``cbc`` prefixes below it. ElementTree's own ``default_namespace``
    option would be the obvious way to get there and cannot be used: it rejects
    any unqualified *attribute* name, and UBL's ``currencyID``, ``schemeID`` and
    ``unitCode`` are all unqualified. The tree this returns therefore only has
    the right namespace once serialised; read it back with ``fromstring`` if you
    need to inspect it.
    """
    if not strip_illegal_xml_chars(document.seller_orgnr or "").strip():
        raise ValueError(
            "EHF / Peppol BIS Billing 3.0 requires a 9-digit seller organisasjonsnummer"
        )
    is_credit_note = document.document_type is DocumentType.KREDITNOTA
    root_ns = CREDIT_NOTE_NS if is_credit_note else INVOICE_NS
    root = ET.Element("CreditNote" if is_credit_note else "Invoice", {"xmlns": root_ns})
    currency = document.currency_code

    _sub(root, _cbc("CustomizationID"), CUSTOMIZATION_ID)
    _sub(root, _cbc("ProfileID"), PROFILE_ID)
    _sub(root, _cbc("ID"), document.document_number or "")
    if document.issue_date is not None:
        _sub(root, _cbc("IssueDate"), document.issue_date.isoformat())

    # The two document types order their head differently; see the module
    # docstring. Invoice: DueDate, TypeCode, Note. CreditNote: TypeCode, Note.
    if is_credit_note:
        _sub(root, _cbc("CreditNoteTypeCode"), document.document_type.ubl_type_code)
    else:
        if document.due_date is not None:
            _sub(root, _cbc("DueDate"), document.due_date.isoformat())
        _sub(root, _cbc("InvoiceTypeCode"), document.document_type.ubl_type_code)
    # One note, not one per marking: PEPPOL-EN16931-R002. A kreditnota for an AS
    # carries three (Foretaksregisteret, Kreditnota, the crediting text), and
    # three cbc:Note elements is a document a Norwegian access point refuses.
    _optional(root, _cbc("Note"), NOTE_SEPARATOR.join(_notes(document)))

    _sub(root, _cbc("DocumentCurrencyCode"), currency)
    # PEPPOL-EN16931-R005: TaxCurrencyCode must differ from DocumentCurrencyCode,
    # so only declare NOK as accounting tax currency when billing in foreign currency.
    if currency != "NOK":
        _sub(root, _cbc("TaxCurrencyCode"), "NOK")
    # PEPPOL-EN16931-R003: a buyer reference or an order reference, one of the
    # two. See NO_BUYER_REFERENCE for why the fallback says "none" outright.
    # Decided on the buyer's PO alone: the "NA" below fills a mandatory element
    # and says nothing to the buyer about where the invoice belongs.
    buyer_reference = strip_illegal_xml_chars(document.buyer_reference or "").strip()
    order_reference = strip_illegal_xml_chars(document.order_reference or "").strip()
    sales_order_reference = strip_illegal_xml_chars(document.sales_order_reference or "").strip()
    project_reference = strip_illegal_xml_chars(document.project_reference or "").strip()
    if not buyer_reference and not order_reference:
        buyer_reference = NO_BUYER_REFERENCE
    _optional(root, _cbc("BuyerReference"), buyer_reference)

    # BT-13 is the buyer's PO, BT-14 our quote or order number, and they share
    # one element whose ID is mandatory. With only ours, the ID is "NA", as Peppol
    # BIS Billing 3.0 prescribes (sales-order-example.xml): putting our number in
    # ID would make it a purchase order the buyer never issued.
    if order_reference or sales_order_reference:
        order = _sub(root, _cac("OrderReference"))
        _sub(order, _cbc("ID"), order_reference or NO_PURCHASE_ORDER)
        _optional(order, _cbc("SalesOrderID"), sales_order_reference)
    if credited is not None:
        _billing_reference(root, credited)
    if attachments:
        _additional_document_references(root, attachments)
    # BT-11. After the document references, before the parties, as UBL orders
    # it; and Invoice only, because UBL's CreditNote has no ProjectReference.
    if project_reference and not is_credit_note:
        project = _sub(root, _cac("ProjectReference"))
        _sub(project, _cbc("ID"), project_reference)

    _supplier(root, document)
    _customer(root, document)
    _delivery(root, document)
    _payment(root, document)

    computed = totals(document)
    _document_allowances(root, document, computed, currency)
    _tax_total(root, document, computed, currency)
    _monetary_total(root, computed, currency)
    for line in document.lines:
        _line(root, document, line, currency)
    return root


def render(
    document: SalesDocument,
    credited: SalesDocument | None = None,
    *,
    attachments: Sequence[EhfAttachment] = (),
) -> str:
    """``document`` as an EHF XML string, indented and declared UTF-8.

    Indented on purpose: this is the artefact an auditor, a support case and a
    failing-validation ticket all end up reading, and a single-line 8 kB document
    helps none of them. Whitespace between elements is insignificant to every
    UBL consumer.
    """
    root = build(document, credited, attachments=attachments)
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    body = ET.tostring(root, encoding="unicode")
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{body}\n'
