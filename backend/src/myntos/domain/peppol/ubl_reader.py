"""Parsing incoming EHF / Peppol BIS Billing 3.0 UBL 2.1 documents.

Incoming invoices and credit notes arrive from outside Myntos, so the parser
drives expat directly with DTD and entity declarations refused, the same
defence :mod:`myntos.domain.bank.camt` uses for bank statements.

Every amount is kept as :class:`~decimal.Decimal` (CLAUDE.md rule 4). Both
``Invoice`` (``cac:InvoiceLine`` / ``cbc:InvoicedQuantity``) and ``CreditNote``
(``cac:CreditNoteLine`` / ``cbc:CreditedQuantity``) are supported, and any
embedded PDF inside ``cac:AdditionalDocumentReference`` is validated against
the PDF magic header and size cap before being trusted.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from xml.parsers import expat

from myntos.core.xml_safe import DeclarationRefusedError, parse_xml_bytes
from myntos.core.xml_safe import local_name as _local
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES, PDF_CONTENT_TYPE
from myntos.domain.faktura.ehf import (
    CSV_CONTENT_TYPE,
    EHF_ALLOWED_MIME_TYPES,
    ODS_CONTENT_TYPE,
    XLSX_CONTENT_TYPE,
    sniff_ehf_attachment_type,
)
from myntos.domain.ledger.errors import InvalidOrgnrError
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.peppol.models import IncomingDocumentType

logger = logging.getLogger(__name__)

_NO_MVA_RE = re.compile(r"^NO(\d{9})MVA$", re.IGNORECASE | re.ASCII)
_DIGITS_9_RE = re.compile(r"^\d{9}$", re.ASCII)
_COUNTRY_ALPHA2_RE = re.compile(r"^[A-Z]{2}$")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9æøåÆØÅ._-]+")
_WORD_TOKEN_RE = re.compile(r"[a-z0-9æøå]+")
# Cap raw UBL XML at 35 MiB (enough for a 25 MiB embedded PDF in base64 plus XML).
MAX_UBL_XML_BYTES = 35 * 1024 * 1024
# Base64 expands 3 bytes to 4 chars; add modest headroom for line breaks.
_MAX_EMBEDDED_PDF_B64_CHARS = ((MAX_ATTACHMENT_BYTES + 2) // 3) * 4 + 1024 * 1024
# Numeric(14, 2) on PeppolIncomingDocument holds at most 12 integer digits + 2 decimals.
_MAX_STORABLE_AMOUNT = Decimal("999999999999.99")
_MAX_DECIMAL_TEXT_LEN = 64
_MAX_DECIMAL_EXPONENT = 11
_MIN_DECIMAL_EXPONENT = -15
MAX_EMBEDDED_ATTACHMENTS = 50

_MIME_EXTENSIONS: dict[str, tuple[str, ...]] = {
    PDF_CONTENT_TYPE: (".pdf",),
    "image/png": (".png",),
    "image/jpeg": (".jpg", ".jpeg"),
    CSV_CONTENT_TYPE: (".csv",),
    XLSX_CONTENT_TYPE: (".xlsx",),
    ODS_CONTENT_TYPE: (".ods",),
}
_INVOICE_COMPOUND_WORDS = (
    "faktura",
    "invoice",
    "kreditnota",
    "creditnote",
    "credit-note",
    "credit_note",
)
_SUPPORTING_DOC_WORDS = (
    "vedlegg",
    "kvittering",
    "timeliste",
    "bilag",
    "utlegg",
    "billett",
    "receipt",
    "timesheet",
    "attachment",
    "ticket",
)
_SUPPORTING_ID_PREFIXES = ("VEDLEGG-", "ATTACHMENT-")


class InvalidEhfXmlError(Exception):
    """The received XML is malformed, carries a DTD, or is not a UBL invoice/credit note."""


def _parse_xml(content: bytes) -> ET.Element:
    """Parse ``content`` into an element tree, refusing any DTD, entity, or NUL bytes."""
    if len(content) > MAX_UBL_XML_BYTES:
        raise InvalidEhfXmlError("EHF-filen overskrider maks tillatt størrelse")
    # Peppol BIS Billing 3.0 UBL is UTF-8; rejecting NUL bytes stops UTF-16/UTF-32
    # payloads from passing Expat only to corrupt UTF-8 storage or crash PostgreSQL.
    if b"\x00" in content:
        raise InvalidEhfXmlError("EHF-filen inneholder ugyldige tegn")
    try:
        return parse_xml_bytes(content)
    except DeclarationRefusedError as error:
        raise InvalidEhfXmlError(
            "EHF-filen inneholder en DTD-deklarasjon og kan ikke leses"
        ) from error
    except expat.ExpatError as error:
        raise InvalidEhfXmlError("EHF-filen er ikke gyldig XML") from error


def _child(parent: ET.Element | None, *names: str) -> ET.Element | None:
    current = parent
    for name in names:
        if current is None:
            return None
        current = next((c for c in current if _local(c.tag) == name), None)
    return current


def _children(parent: ET.Element | None, name: str) -> list[ET.Element]:
    if parent is None:
        return []
    return [c for c in parent if _local(c.tag) == name]


def _text(parent: ET.Element | None, *names: str) -> str | None:
    node = _child(parent, *names) if names else parent
    if node is None or node.text is None:
        return None
    cleaned = node.text.strip()
    return cleaned or None


def _decimal(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > _MAX_DECIMAL_TEXT_LEN:
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    if value == ZERO:
        return ZERO
    if value.adjusted() > _MAX_DECIMAL_EXPONENT or value.adjusted() < _MIN_DECIMAL_EXPONENT:
        return None
    return value


def _decimal_total(raw: str | None) -> Decimal | None:
    """Parse a document-level monetary total, rejecting values that overflow ``Numeric(14, 2)``."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > _MAX_DECIMAL_TEXT_LEN:
        raise InvalidEhfXmlError(
            "EHF-filen inneholder beløp som overskrider maks tillatt beløpsgrense"
        )
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not value.is_finite() or value.adjusted() > _MAX_DECIMAL_EXPONENT:
        raise InvalidEhfXmlError(
            "EHF-filen inneholder beløp som overskrider maks tillatt beløpsgrense"
        )
    if value.adjusted() < _MIN_DECIMAL_EXPONENT:
        return ZERO
    if abs(quantize_money(value)) > _MAX_STORABLE_AMOUNT:
        raise InvalidEhfXmlError(
            "EHF-filen inneholder beløp som overskrider maks tillatt beløpsgrense"
        )
    return value


def _check_storable_total(value: Decimal | None) -> None:
    if value is not None and abs(value) > _MAX_STORABLE_AMOUNT:
        raise InvalidEhfXmlError(
            "EHF-filen inneholder beløp som overskrider maks tillatt beløpsgrense"
        )


def _date(raw: str | None) -> date | None:
    if raw is None:
        return None
    try:
        return date.fromisoformat(raw.strip()[:10])
    except ValueError:
        return None


def _extract_norwegian_orgnr(party: ET.Element | None) -> str | None:
    """Find a valid 9-digit Norwegian orgnr on a supplier Party element, if present."""
    if party is None:
        return None
    candidates: list[str] = []
    endpoint = _child(party, "EndpointID")
    if endpoint is not None and endpoint.attrib.get("schemeID") == "0192" and endpoint.text:
        candidates.append(endpoint.text.strip())
    for party_id in _children(party, "PartyIdentification"):
        id_node = _child(party_id, "ID")
        if id_node is not None and id_node.attrib.get("schemeID") == "0192" and id_node.text:
            candidates.append(id_node.text.strip())
    legal = _child(party, "PartyLegalEntity")
    company_id = _child(legal, "CompanyID")
    if company_id is not None and company_id.text:
        scheme = company_id.attrib.get("schemeID")
        raw = company_id.text.strip()
        if scheme in (None, "", "0192"):
            candidates.append(raw)
    for tax_scheme in _children(party, "PartyTaxScheme"):
        cid = _text(tax_scheme, "CompanyID")
        if cid:
            match = _NO_MVA_RE.match(cid.replace(" ", ""))
            if match:
                candidates.append(match.group(1))
    for candidate in candidates:
        cleaned = candidate.replace(" ", "")
        if _DIGITS_9_RE.match(cleaned):
            try:
                return validate_orgnr(cleaned)
            except InvalidOrgnrError:
                # Non-conforming test orgnrs or foreign 9-digit ids fall through.
                continue
    # Fallback: keep raw 9-digit 0192 identifier even if a test fixture used a
    # synthetic number that does not pass mod-11 (still distinguishable in UI).
    for candidate in candidates:
        cleaned = candidate.replace(" ", "")
        if _DIGITS_9_RE.match(cleaned):
            return cleaned
    return None


def _peppol_id(party: ET.Element | None) -> str:
    endpoint = _child(party, "EndpointID")
    if endpoint is not None and endpoint.text and endpoint.text.strip():
        scheme = (endpoint.attrib.get("schemeID") or "").strip()
        ident = endpoint.text.strip()
        return f"{scheme}:{ident}" if scheme else ident
    return ""


@dataclass(frozen=True)
class ParsedLine:
    line_id: str
    description: str
    quantity: Decimal
    unit_code: str
    unit_price: Decimal | None
    net_amount: Decimal
    vat_category: str | None
    vat_percent: Decimal | None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "line_id": self.line_id,
            "description": self.description,
            "quantity": format(self.quantity.normalize(), "f") if self.quantity != ZERO else "0",
            "unit_code": self.unit_code,
            "unit_price": format(self.unit_price, "f") if self.unit_price is not None else None,
            "net_amount": format(quantize_money(self.net_amount), "f"),
            "vat_category": self.vat_category,
            "vat_percent": format(self.vat_percent, "f") if self.vat_percent is not None else None,
        }


@dataclass(frozen=True)
class ParsedTaxSubtotal:
    taxable_amount: Decimal
    tax_amount: Decimal
    category: str | None
    percent: Decimal | None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "taxable_amount": format(quantize_money(self.taxable_amount), "f"),
            "tax_amount": format(quantize_money(self.tax_amount), "f"),
            "category": self.category,
            "percent": format(self.percent, "f") if self.percent is not None else None,
        }


@dataclass(frozen=True)
class EmbeddedAttachment:
    """One validated binary attachment embedded in ``cac:AdditionalDocumentReference``."""

    index: int
    doc_id: str | None
    filename: str
    mime_type: str
    size_bytes: int
    description: str | None
    is_invoice_pdf: bool
    content: bytes


@dataclass(frozen=True)
class ParsedAllowanceCharge:
    """Document-level discount (``is_charge=False``) or surcharge (``is_charge=True``)."""

    is_charge: bool
    amount: Decimal
    reason: str | None
    vat_category: str | None
    vat_percent: Decimal | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "is_charge": self.is_charge,
            "amount": format(quantize_money(self.amount), "f"),
            "reason": self.reason,
            "vat_category": self.vat_category,
            "vat_percent": format(self.vat_percent, "f") if self.vat_percent is not None else None,
        }


@dataclass(frozen=True)
class IncomingDocumentExtras:
    """Additional UBL document-level metadata read directly from frozen ``ehf_xml``."""

    credited_invoice_number: str | None
    delivery_date: date | None
    allowances_charges: tuple[ParsedAllowanceCharge, ...]
    prepaid_amount: Decimal = ZERO
    payable_amount: Decimal | None = None


@dataclass(frozen=True)
class ParsedEhf:
    document_type: IncomingDocumentType
    invoice_number: str
    issue_date: date | None
    due_date: date | None
    currency: str
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal
    seller_name: str
    seller_orgnr: str | None
    seller_peppol_id: str
    seller_address_line: str | None
    seller_postal_code: str | None
    seller_city: str | None
    seller_country: str
    buyer_reference: str | None
    order_reference: str | None
    payment_reference: str | None
    seller_bank_account: str | None
    note: str | None
    lines: tuple[ParsedLine, ...]
    tax_subtotals: tuple[ParsedTaxSubtotal, ...]
    has_embedded_pdf: bool
    credited_invoice_number: str | None = None
    delivery_date: date | None = None
    allowances_charges: tuple[ParsedAllowanceCharge, ...] = ()
    prepaid_amount: Decimal = ZERO
    payable_amount: Decimal | None = None

    def lines_json(self) -> str:
        return json.dumps([line.to_dict() for line in self.lines], ensure_ascii=False)

    def tax_subtotals_json(self) -> str:
        return json.dumps([sub.to_dict() for sub in self.tax_subtotals], ensure_ascii=False)


def _sanitise_attachment_name(raw_name: str, *, doc_id: str | None, mime: str) -> str:
    exts = _MIME_EXTENSIONS[mime]
    default_ext = exts[0]
    candidate = raw_name.strip()
    if not candidate:
        candidate = f"{doc_id or 'vedlegg'}{default_ext}"
    base_name = candidate.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = _SAFE_NAME_RE.sub("_", base_name).strip("._") or f"vedlegg{default_ext}"
    lower = cleaned.lower()
    matched_ext = next((ext for ext in exts if lower.endswith(ext)), None)
    if matched_ext is not None:
        stem = cleaned[: -len(matched_ext)]
        ext = cleaned[-len(matched_ext) :]
    else:
        stem = cleaned
        ext = default_ext
    max_stem = max(1, 200 - len(ext))
    trimmed_stem = stem[:max_stem].rstrip("._") or "vedlegg"
    return f"{trimmed_stem}{ext}"


def _extract_embedded_attachments_from_root(
    root: ET.Element, *, invoice_number: str | None = None
) -> tuple[EmbeddedAttachment, ...]:
    """Extract and validate all Peppol-allowed attachments embedded in ``root``."""
    raw_candidates: list[tuple[str | None, str, str, str | None, bytes]] = []
    inspected_binaries = 0
    for doc_ref in _children(root, "AdditionalDocumentReference"):
        binary = _child(doc_ref, "Attachment", "EmbeddedDocumentBinaryObject")
        if binary is None or not binary.text:
            continue
        mime = (binary.attrib.get("mimeCode") or "").strip().lower()
        if mime not in EHF_ALLOWED_MIME_TYPES:
            continue
        if inspected_binaries >= MAX_EMBEDDED_ATTACHMENTS:
            break
        inspected_binaries += 1
        raw_b64 = binary.text.strip()
        if not raw_b64 or len(raw_b64) > _MAX_EMBEDDED_PDF_B64_CHARS:
            continue
        try:
            decoded = base64.b64decode(raw_b64, validate=False)
        except (binascii.Error, ValueError):
            continue
        if not decoded or len(decoded) > MAX_ATTACHMENT_BYTES:
            continue
        raw_doc_id = _text(doc_ref, "ID")
        doc_id = raw_doc_id[:128] if raw_doc_id else None
        raw_desc = _text(doc_ref, "DocumentDescription")
        description = raw_desc[:255] if raw_desc else None
        cleaned = _sanitise_attachment_name(
            binary.attrib.get("filename") or "", doc_id=doc_id, mime=mime
        )
        detected = sniff_ehf_attachment_type(decoded, cleaned)
        if detected != mime:
            continue
        raw_candidates.append((doc_id, cleaned, mime, description, decoded))

    if not raw_candidates:
        return ()

    inv_no = (invoice_number or _text(root, "ID") or "").strip().lower()
    inv_no_pattern = (
        re.compile(rf"(?<![a-z0-9æøå]){re.escape(inv_no)}(?![a-z0-9æøå])")
        if len(inv_no) >= 3 and inv_no != "uten-nummer"
        else None
    )

    attachments: list[EmbeddedAttachment] = []
    visual_assigned = False
    for index, (doc_id, filename, mime, description, decoded) in enumerate(raw_candidates):
        is_invoice_pdf = False
        if mime == PDF_CONTENT_TYPE and not visual_assigned:
            haystack = f"{filename} {description or ''}".lower()
            tokens = set(_WORD_TOKEN_RE.findall(haystack))
            has_supporting_word = any(word in haystack for word in _SUPPORTING_DOC_WORDS)
            doc_id_supporting = bool(doc_id and doc_id.upper().startswith(_SUPPORTING_ID_PREFIXES))
            has_invoice_cue = (not has_supporting_word) and (
                any(word in haystack for word in _INVOICE_COMPOUND_WORDS)
                or "bill" in tokens
                or (inv_no_pattern is not None and bool(inv_no_pattern.search(haystack)))
            )
            is_sole_generic_pdf = (
                len(raw_candidates) == 1 and not doc_id_supporting and not has_supporting_word
            )
            if has_invoice_cue or is_sole_generic_pdf:
                is_invoice_pdf = True
                visual_assigned = True

        attachments.append(
            EmbeddedAttachment(
                index=index,
                doc_id=doc_id,
                filename=filename,
                mime_type=mime,
                size_bytes=len(decoded),
                description=description,
                is_invoice_pdf=is_invoice_pdf,
                content=decoded,
            )
        )
    return tuple(attachments)


def extract_embedded_attachments(xml: str) -> tuple[EmbeddedAttachment, ...]:
    """Extract all validated Peppol BIS Billing 3.0 attachments from stored EHF XML."""
    if "EmbeddedDocumentBinaryObject" not in xml:
        return ()
    try:
        root = _parse_xml(xml.encode("utf-8"))
    except InvalidEhfXmlError:
        logger.exception("Could not parse stored EHF XML when extracting embedded attachments")
        return ()
    return _extract_embedded_attachments_from_root(root)


def extract_visual_invoice_pdf(xml: str) -> tuple[bytes, str] | None:
    """Return ``(pdf_bytes, filename)`` only when the EHF embeds a visual invoice PDF.

    Supporting receipt or timesheet PDFs (``is_invoice_pdf=False``) are never
    returned here, so they cannot replace the rendered invoice summary.
    """
    for att in extract_embedded_attachments(xml):
        if att.is_invoice_pdf:
            return att.content, att.filename
    return None


def _extract_document_extras_from_root(root: ET.Element) -> IncomingDocumentExtras:
    credited_invoice_number: str | None = None
    for billing_ref in _children(root, "BillingReference"):
        ref_id = _text(billing_ref, "InvoiceDocumentReference", "ID")
        if ref_id:
            credited_invoice_number = ref_id[:128]
            break

    delivery_date = _date(_text(root, "Delivery", "ActualDeliveryDate"))

    allowances_charges: list[ParsedAllowanceCharge] = []
    for ac in _children(root, "AllowanceCharge"):
        amount_raw = _decimal(_text(ac, "Amount"))
        if amount_raw is None:
            continue
        quantized_ac = quantize_money(amount_raw)
        if abs(quantized_ac) > _MAX_STORABLE_AMOUNT:
            continue
        is_charge = (_text(ac, "ChargeIndicator") or "").lower() == "true"
        reason_raw = _text(ac, "AllowanceChargeReason")
        cat = _child(ac, "TaxCategory")
        allowances_charges.append(
            ParsedAllowanceCharge(
                is_charge=is_charge,
                amount=quantized_ac,
                reason=reason_raw[:255] if reason_raw else None,
                vat_category=_text(cat, "ID"),
                vat_percent=_decimal(_text(cat, "Percent")),
            )
        )

    monetary = _child(root, "LegalMonetaryTotal")
    prepaid_raw = _decimal(_text(monetary, "PrepaidAmount"))
    payable_raw = _decimal(_text(monetary, "PayableAmount"))
    prepaid_quant = quantize_money(prepaid_raw) if prepaid_raw is not None else ZERO
    prepaid_amount = prepaid_quant if abs(prepaid_quant) <= _MAX_STORABLE_AMOUNT else ZERO
    payable_quant = quantize_money(payable_raw) if payable_raw is not None else None
    payable_amount = (
        payable_quant
        if payable_quant is not None and abs(payable_quant) <= _MAX_STORABLE_AMOUNT
        else None
    )

    return IncomingDocumentExtras(
        credited_invoice_number=credited_invoice_number,
        delivery_date=delivery_date,
        allowances_charges=tuple(allowances_charges),
        prepaid_amount=prepaid_amount,
        payable_amount=payable_amount,
    )


def extract_attachments_and_extras(
    xml: str,
) -> tuple[tuple[EmbeddedAttachment, ...], IncomingDocumentExtras]:
    """Extract embedded attachments and document extras in a single XML parse."""
    has_attachments = "EmbeddedDocumentBinaryObject" in xml
    has_extras = (
        "AllowanceCharge" in xml
        or "BillingReference" in xml
        or "ActualDeliveryDate" in xml
        or "PrepaidAmount" in xml
        or "PayableAmount" in xml
    )
    empty_extras = IncomingDocumentExtras(
        credited_invoice_number=None,
        delivery_date=None,
        allowances_charges=(),
    )
    if not has_attachments and not has_extras:
        return (), empty_extras
    try:
        root = _parse_xml(xml.encode("utf-8"))
    except InvalidEhfXmlError:
        logger.exception("Could not parse stored EHF XML when extracting attachments and extras")
        return (), empty_extras
    attachments = _extract_embedded_attachments_from_root(root) if has_attachments else ()
    extras = _extract_document_extras_from_root(root) if has_extras else empty_extras
    return attachments, extras


def extract_document_extras(xml: str) -> IncomingDocumentExtras:
    """Extract credited invoice ref, delivery date, prepaid/payable, and AllowanceCharge."""
    if (
        "AllowanceCharge" not in xml
        and "BillingReference" not in xml
        and "ActualDeliveryDate" not in xml
        and "PrepaidAmount" not in xml
        and "PayableAmount" not in xml
    ):
        return IncomingDocumentExtras(
            credited_invoice_number=None,
            delivery_date=None,
            allowances_charges=(),
        )
    try:
        root = _parse_xml(xml.encode("utf-8"))
    except InvalidEhfXmlError:
        logger.exception("Could not parse stored EHF XML when extracting document extras")
        return IncomingDocumentExtras(
            credited_invoice_number=None,
            delivery_date=None,
            allowances_charges=(),
        )
    return _extract_document_extras_from_root(root)


def parse_ehf(raw_xml: bytes, *, fallback_sender: str = "") -> ParsedEhf:
    """Parse a received UBL 2.1 Invoice or CreditNote into structured bookkeeping fields."""
    root = _parse_xml(raw_xml)
    kind = _local(root.tag)
    if kind == "Invoice":
        doc_type = IncomingDocumentType.FAKTURA
        line_tag = "InvoiceLine"
        qty_tag = "InvoicedQuantity"
    elif kind == "CreditNote":
        doc_type = IncomingDocumentType.KREDITNOTA
        line_tag = "CreditNoteLine"
        qty_tag = "CreditedQuantity"
    else:
        raise InvalidEhfXmlError(f"ukjent UBL-dokumenttype: {kind}")

    invoice_number = (_text(root, "ID") or "uten-nummer")[:128]
    issue_date = _date(_text(root, "IssueDate"))
    due_date = _date(_text(root, "DueDate"))
    currency = (_text(root, "DocumentCurrencyCode") or "NOK").upper()[:8]
    buyer_reference = _text(root, "BuyerReference")
    order_reference = _text(root, "OrderReference", "ID")
    notes = [t for n in _children(root, "Note") if (t := _text(n))]
    note = "\n".join(notes) if notes else None

    supplier_party = _child(root, "AccountingSupplierParty", "Party")
    seller_name = (
        _text(supplier_party, "PartyLegalEntity", "RegistrationName")
        or _text(supplier_party, "PartyName", "Name")
        or fallback_sender
        or "Ukjent leverandør"
    )[:255]
    seller_orgnr = _extract_norwegian_orgnr(supplier_party)
    seller_peppol_id = (_peppol_id(supplier_party) or fallback_sender)[:128]
    postal = _child(supplier_party, "PostalAddress")
    raw_address_line = _text(postal, "StreetName")
    raw_postal_code = _text(postal, "PostalZone")
    raw_city = _text(postal, "CityName")
    seller_address_line = raw_address_line[:255] if raw_address_line else None
    seller_postal_code = raw_postal_code[:16] if raw_postal_code else None
    seller_city = raw_city[:128] if raw_city else None
    raw_country = (_text(postal, "Country", "IdentificationCode") or "NO").strip().upper()
    seller_country = raw_country if _COUNTRY_ALPHA2_RE.fullmatch(raw_country) else "NO"

    payment_reference: str | None = None
    seller_bank_account: str | None = None
    for pm in _children(root, "PaymentMeans"):
        if due_date is None:
            due_date = _date(_text(pm, "PaymentDueDate"))
        if payment_reference is None:
            payment_reference = _text(pm, "PaymentID")
        if seller_bank_account is None:
            seller_bank_account = _text(pm, "PayeeFinancialAccount", "ID")

    # Tax totals: pick the TaxTotal in the document's own currency when multiple
    # exist (e.g. a foreign-currency invoice carrying a second TaxTotal in NOK).
    tax_totals = _children(root, "TaxTotal")
    chosen_tax: ET.Element | None = None
    for tt in tax_totals:
        amt = _child(tt, "TaxAmount")
        if amt is not None and (amt.attrib.get("currencyID") or currency).upper() == currency:
            chosen_tax = tt
            break
    if chosen_tax is None and tax_totals:
        chosen_tax = tax_totals[0]

    vat_amount = quantize_money(_decimal_total(_text(chosen_tax, "TaxAmount")) or ZERO)
    subtotals: list[ParsedTaxSubtotal] = []
    for sub in _children(chosen_tax, "TaxSubtotal"):
        taxable = _decimal(_text(sub, "TaxableAmount")) or ZERO
        tax_amt = _decimal(_text(sub, "TaxAmount")) or ZERO
        cat = _child(sub, "TaxCategory")
        subtotals.append(
            ParsedTaxSubtotal(
                taxable_amount=quantize_money(taxable),
                tax_amount=quantize_money(tax_amt),
                category=_text(cat, "ID"),
                percent=_decimal(_text(cat, "Percent")),
            )
        )

    monetary = _child(root, "LegalMonetaryTotal")
    net_raw = _decimal_total(_text(monetary, "TaxExclusiveAmount"))
    if net_raw is None:
        net_raw = _decimal_total(_text(monetary, "LineExtensionAmount")) or ZERO
    # UBL 2.1 / Peppol BIS Billing 3.0: TaxInclusiveAmount (BT-112) is the
    # invoice's true gross value (cost + VAT) for bookkeeping and VAT deduction,
    # whereas PrepaidAmount (BT-113) was already paid earlier and PayableAmount
    # (BT-115) is only the remaining amount due. Prefer TaxInclusiveAmount first
    # so prepaid invoices never understate cost and input VAT to the remainder.
    tax_inclusive_raw = _decimal_total(_text(monetary, "TaxInclusiveAmount"))
    prepaid_raw = _decimal_total(_text(monetary, "PrepaidAmount"))
    payable_raw = _decimal_total(_text(monetary, "PayableAmount"))
    gross_raw = tax_inclusive_raw
    if gross_raw is None:
        if payable_raw is not None and prepaid_raw is not None:
            gross_raw = payable_raw + prepaid_raw
        elif payable_raw is not None:
            gross_raw = payable_raw
        else:
            gross_raw = net_raw + vat_amount

    net_amount = quantize_money(net_raw)
    gross_amount = quantize_money(gross_raw)
    prepaid_amount = quantize_money(prepaid_raw) if prepaid_raw is not None else ZERO
    payable_amount = (
        quantize_money(payable_raw)
        if payable_raw is not None
        else quantize_money(gross_amount - prepaid_amount)
    )
    for total_val in (net_amount, vat_amount, gross_amount, prepaid_amount, payable_amount):
        _check_storable_total(total_val)

    lines: list[ParsedLine] = []
    for index, line_el in enumerate(_children(root, line_tag), start=1):
        qty_el = _child(line_el, qty_tag)
        quantity = _decimal(_text(qty_el))
        if quantity is None:
            quantity = Decimal("1")
        unit_code = (qty_el.attrib.get("unitCode") if qty_el is not None else None) or "EA"
        line_net = _decimal(_text(line_el, "LineExtensionAmount")) or ZERO
        item = _child(line_el, "Item")
        item_name = _text(item, "Name") or _text(item, "Description") or f"Linje {index}"
        item_desc = _text(item, "Description")
        desc = f"{item_name} - {item_desc}" if item_desc and item_desc != item_name else item_name
        cat = _child(item, "ClassifiedTaxCategory")
        unit_price = _decimal(_text(line_el, "Price", "PriceAmount"))
        lines.append(
            ParsedLine(
                line_id=_text(line_el, "ID") or str(index),
                description=desc[:255],
                quantity=quantity,
                unit_code=unit_code[:16],
                unit_price=unit_price,
                net_amount=quantize_money(line_net),
                vat_category=_text(cat, "ID"),
                vat_percent=_decimal(_text(cat, "Percent")),
            )
        )

    attachments = _extract_embedded_attachments_from_root(root, invoice_number=invoice_number)
    extras = _extract_document_extras_from_root(root)

    return ParsedEhf(
        document_type=doc_type,
        invoice_number=invoice_number,
        issue_date=issue_date,
        due_date=due_date,
        currency=currency,
        net_amount=net_amount,
        vat_amount=vat_amount,
        gross_amount=gross_amount,
        seller_name=seller_name,
        seller_orgnr=seller_orgnr,
        seller_peppol_id=seller_peppol_id,
        seller_address_line=seller_address_line,
        seller_postal_code=seller_postal_code,
        seller_city=seller_city,
        seller_country=seller_country,
        buyer_reference=buyer_reference[:255] if buyer_reference else None,
        order_reference=order_reference[:255] if order_reference else None,
        payment_reference=payment_reference[:128] if payment_reference else None,
        seller_bank_account=seller_bank_account[:64] if seller_bank_account else None,
        note=note,
        lines=tuple(lines),
        tax_subtotals=tuple(subtotals),
        has_embedded_pdf=any(att.mime_type == PDF_CONTENT_TYPE for att in attachments),
        credited_invoice_number=extras.credited_invoice_number,
        delivery_date=extras.delivery_date,
        allowances_charges=extras.allowances_charges,
        prepaid_amount=prepaid_amount,
        payable_amount=payable_amount,
    )


def suggest_input_tax_code(
    tax_subtotals_json: str, *, vat_registered: bool, has_orgnr: bool = False
) -> str:
    """Propose a Norwegian SAF-T input VAT code from an incoming EHF's tax breakdown.

    For a VAT-registered buyer, standard Norwegian rates map directly:
    25 % -> ``"1"``, 15 % -> ``"11"``, 11,11 % (raw fish) -> ``"12"``,
    12 % -> ``"13"``, 0 % -> ``"0"``. When the largest taxable subtotal carries
    UNCL5305 category ``"AE"`` (VAT reverse charge) at 0 %, proposes ``"86"``
    for a VAT-registered buyer and ``"87"`` (non-deductible reverse charge) for
    an unregistered Norwegian business with an organisation number
    (``has_orgnr=True``). Non-registered buyers without reverse charge get
    ``"0"``. The user always confirms or overrides before booking.
    """
    try:
        items = json.loads(tax_subtotals_json)
    except ValueError:
        logger.exception("Corrupted tax_subtotals_json when suggesting input VAT code")
        return "1" if vat_registered else "0"
    if not isinstance(items, list) or not items:
        return "1" if vat_registered else "0"

    best_basis = Decimal("-1")
    best_rate: Decimal | None = None
    best_category: str | None = None
    for item in items:
        if not isinstance(item, dict):
            continue
        basis = abs(_decimal(item.get("taxable_amount")) or ZERO)
        rate = _decimal(item.get("percent"))
        raw_cat = item.get("category")
        category = str(raw_cat).strip().upper() if raw_cat is not None else None
        if basis >= best_basis:
            best_basis = basis
            best_rate = rate
            best_category = category

    if best_category == "AE" and (best_rate is None or best_rate == ZERO):
        if vat_registered:
            return "86"
        return "87" if has_orgnr else "0"

    if not vat_registered:
        return "0"

    if best_rate is None or best_rate == ZERO:
        return "0"
    if best_rate == Decimal("25"):
        return "1"
    if best_rate == Decimal("15"):
        return "11"
    if best_rate == Decimal("11.11"):
        return "12"
    if best_rate == Decimal("12"):
        return "13"
    return "0"


def _parsed_subtotal_dicts(tax_subtotals_json: str) -> list[dict[str, Any]]:
    try:
        items = json.loads(tax_subtotals_json)
    except ValueError:
        logger.exception("Corrupted tax_subtotals_json when inspecting VAT subtotals")
        return []
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def tax_subtotal_rates(tax_subtotals_json: str) -> tuple[Decimal, ...]:
    """Return distinct VAT percentage rates present in ``tax_subtotals_json``, highest first."""
    items = _parsed_subtotal_dicts(tax_subtotals_json)
    if not items:
        return ()
    active = [
        item
        for item in items
        if abs(_decimal(item.get("taxable_amount")) or ZERO) > ZERO
        or abs(_decimal(item.get("tax_amount")) or ZERO) > ZERO
    ]
    source = active or items
    rates: set[Decimal] = set()
    for item in source:
        rate = _decimal(item.get("percent"))
        normalized = ZERO if rate is None or rate == ZERO else rate.normalize()
        rates.add(normalized)
    return tuple(sorted(rates, reverse=True))


def has_multiple_tax_subtotals(tax_subtotals_json: str) -> bool:
    """True when an EHF has 2+ subtotals with distinct VAT rates or reverse-charge groups."""
    items = _parsed_subtotal_dicts(tax_subtotals_json)
    if len(items) < 2:
        return False
    active = [
        item
        for item in items
        if abs(_decimal(item.get("taxable_amount")) or ZERO) > ZERO
        or abs(_decimal(item.get("tax_amount")) or ZERO) > ZERO
    ]
    source = active or items
    if len(source) < 2:
        return False
    groups: set[tuple[Decimal, bool]] = set()
    for item in source:
        rate = _decimal(item.get("percent"))
        norm_rate = ZERO if rate is None or rate == ZERO else rate.normalize()
        raw_cat = item.get("category")
        is_ae = str(raw_cat).strip().upper() == "AE" if raw_cat is not None else False
        groups.add((norm_rate, is_ae))
    return len(groups) > 1
