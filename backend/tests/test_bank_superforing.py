"""Comprehensive tests for the bank-first receipt & invoice booking workflow.

Covers:
- Deterministic local receipt hint extraction (zero AI, zero network).
- Matching unmatched bank lines against unhandled EHF and Mottatt documents.
- Direct receipt/PDF upload into Mottatt (``POST .../mottak/last-opp``).
- Atomic booking + receipt archiving + bank reconciliation from a bank line:
  * ``POST .../bank/linjer/{line_id}/ehf/{incoming_id}``
  * ``POST .../bank/linjer/{line_id}/mottak/{mail_id}``
  * ``POST .../bank/linjer/{line_id}/bilag-med-vedlegg``
- Strict accounting & security invariants: Decimal exactness, period locks,
  double-booking refusals, cross-company isolation (404), magic-byte validation
  before posting, and bank-rule suppression when Mottatt/EHF wins.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.domain.bank.matching import (
    IncomingEhfCandidate,
    IncomingMailCandidate,
    LineFacts,
    rank_incoming_ehf,
    rank_incoming_mails,
    score_incoming_ehf,
    score_incoming_mail,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.mottak.hints import extract_hints_for_document, extract_hints_from_text
from tests.conftest import agent_header, insert_incoming_ehf, join_company, register, write

FIXTURES = Path(__file__).parent / "fixtures" / "bank"
MARCH = (FIXTURES / "camt053_v02_mars.xml").read_bytes()
ACCOUNT = "15062033158"
YEAR = 2026

PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _pdf_with_text(lines: list[str]) -> bytes:
    """Build a minimal valid single-page PDF containing readable ASCII text."""
    escaped = [line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for line in lines]
    commands = ["BT", "/F1 12 Tf", "50 750 Td"]
    for idx, line in enumerate(escaped):
        if idx > 0:
            commands.append("0 -18 Td")
        commands.append(f"({line}) Tj")
    commands.append("ET")
    stream = "\n".join(commands).encode("latin-1")

    objects: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii")
        + stream
        + b"\nendstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _ehf_xml(
    *,
    invoice_number: str = "4711",
    issue_date: str = "2026-03-14",
    due_date: str = "2026-03-28",
    currency: str = "NOK",
    net_amount: str = "1000.00",
    vat_amount: str = "250.00",
    gross_amount: str = "1250.00",
    seller_name: str = "Kontorland AS",
    seller_orgnr: str = "915933149",
    kid: str | None = "000471100",
    credit_note: bool = False,
) -> bytes:
    if credit_note:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<CreditNote xmlns="urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"'
            ' xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"'
            ' xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
            f"<cbc:ID>{invoice_number}</cbc:ID>"
            f"<cbc:IssueDate>{issue_date}</cbc:IssueDate>"
            f"<cbc:DocumentCurrencyCode>{currency}</cbc:DocumentCurrencyCode>"
            "<cac:AccountingSupplierParty><cac:Party>"
            f'<cbc:EndpointID schemeID="0192">{seller_orgnr}</cbc:EndpointID>'
            "<cac:PostalAddress><cbc:StreetName>Storgata 5</cbc:StreetName>"
            "<cbc:CityName>Oslo</cbc:CityName><cbc:PostalZone>0155</cbc:PostalZone>"
            "<cac:Country><cbc:IdentificationCode>NO</cbc:IdentificationCode></cac:Country>"
            "</cac:PostalAddress>"
            f"<cac:PartyLegalEntity><cbc:RegistrationName>{seller_name}</cbc:RegistrationName>"
            f'<cbc:CompanyID schemeID="0192">{seller_orgnr}</cbc:CompanyID></cac:PartyLegalEntity>'
            "</cac:Party></cac:AccountingSupplierParty>"
            f'<cac:TaxTotal><cbc:TaxAmount currencyID="{currency}">{vat_amount}</cbc:TaxAmount>'
            "<cac:TaxSubtotal>"
            f'<cbc:TaxableAmount currencyID="{currency}">{net_amount}</cbc:TaxableAmount>'
            f'<cbc:TaxAmount currencyID="{currency}">{vat_amount}</cbc:TaxAmount>'
            "<cac:TaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>25</cbc:Percent>"
            "<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:TaxCategory>"
            "</cac:TaxSubtotal></cac:TaxTotal>"
            "<cac:LegalMonetaryTotal>"
            f'<cbc:LineExtensionAmount currencyID="{currency}">{net_amount}'
            "</cbc:LineExtensionAmount>"
            f'<cbc:TaxExclusiveAmount currencyID="{currency}">{net_amount}'
            "</cbc:TaxExclusiveAmount>"
            f'<cbc:TaxInclusiveAmount currencyID="{currency}">{gross_amount}'
            "</cbc:TaxInclusiveAmount>"
            f'<cbc:PayableAmount currencyID="{currency}">{gross_amount}</cbc:PayableAmount>'
            "</cac:LegalMonetaryTotal>"
            "<cac:CreditNoteLine><cbc:ID>1</cbc:ID>"
            '<cbc:CreditedQuantity unitCode="EA">1</cbc:CreditedQuantity>'
            f'<cbc:LineExtensionAmount currencyID="{currency}">{net_amount}'
            "</cbc:LineExtensionAmount>"
            "<cac:Item><cbc:Name>Retur varer</cbc:Name>"
            "<cac:ClassifiedTaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>25</cbc:Percent>"
            "<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:ClassifiedTaxCategory>"
            "</cac:Item>"
            f'<cac:Price><cbc:PriceAmount currencyID="{currency}">{net_amount}'
            "</cbc:PriceAmount></cac:Price>"
            "</cac:CreditNoteLine></CreditNote>"
        ).encode()

    kid_xml = f"<cbc:PaymentID>{kid}</cbc:PaymentID>" if kid else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"'
        ' xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"'
        ' xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
        f"<cbc:ID>{invoice_number}</cbc:ID>"
        f"<cbc:IssueDate>{issue_date}</cbc:IssueDate>"
        f"<cbc:DueDate>{due_date}</cbc:DueDate>"
        f"<cbc:DocumentCurrencyCode>{currency}</cbc:DocumentCurrencyCode>"
        "<cac:AccountingSupplierParty><cac:Party>"
        f'<cbc:EndpointID schemeID="0192">{seller_orgnr}</cbc:EndpointID>'
        "<cac:PostalAddress><cbc:StreetName>Leverandørveien 1</cbc:StreetName>"
        "<cbc:CityName>Oslo</cbc:CityName><cbc:PostalZone>0155</cbc:PostalZone>"
        "<cac:Country><cbc:IdentificationCode>NO</cbc:IdentificationCode></cac:Country>"
        "</cac:PostalAddress>"
        f"<cac:PartyLegalEntity><cbc:RegistrationName>{seller_name}</cbc:RegistrationName>"
        f'<cbc:CompanyID schemeID="0192">{seller_orgnr}</cbc:CompanyID></cac:PartyLegalEntity>'
        "</cac:Party></cac:AccountingSupplierParty>"
        "<cac:PaymentMeans><cbc:PaymentMeansCode>30</cbc:PaymentMeansCode>"
        f"{kid_xml}"
        "<cac:PayeeFinancialAccount><cbc:ID>15062033158</cbc:ID></cac:PayeeFinancialAccount>"
        "</cac:PaymentMeans>"
        f'<cac:TaxTotal><cbc:TaxAmount currencyID="{currency}">{vat_amount}</cbc:TaxAmount>'
        "<cac:TaxSubtotal>"
        f'<cbc:TaxableAmount currencyID="{currency}">{net_amount}</cbc:TaxableAmount>'
        f'<cbc:TaxAmount currencyID="{currency}">{vat_amount}</cbc:TaxAmount>'
        "<cac:TaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>25</cbc:Percent>"
        "<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:TaxCategory>"
        "</cac:TaxSubtotal></cac:TaxTotal>"
        "<cac:LegalMonetaryTotal>"
        f'<cbc:LineExtensionAmount currencyID="{currency}">{net_amount}</cbc:LineExtensionAmount>'
        f'<cbc:TaxExclusiveAmount currencyID="{currency}">{net_amount}</cbc:TaxExclusiveAmount>'
        f'<cbc:TaxInclusiveAmount currencyID="{currency}">{gross_amount}</cbc:TaxInclusiveAmount>'
        f'<cbc:PayableAmount currencyID="{currency}">{gross_amount}</cbc:PayableAmount>'
        "</cac:LegalMonetaryTotal>"
        "<cac:InvoiceLine><cbc:ID>1</cbc:ID>"
        '<cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>'
        f'<cbc:LineExtensionAmount currencyID="{currency}">{net_amount}</cbc:LineExtensionAmount>'
        "<cac:Item><cbc:Name>Kontorrekvisita</cbc:Name>"
        "<cac:ClassifiedTaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>25</cbc:Percent>"
        "<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:ClassifiedTaxCategory>"
        "</cac:Item>"
        f'<cac:Price><cbc:PriceAmount currencyID="{currency}">{net_amount}'
        "</cbc:PriceAmount></cac:Price>"
        "</cac:InvoiceLine></Invoice>"
    ).encode()


def _company(
    client: TestClient,
    *,
    orgnr: str = "910000004",
    name: str = "Superforing AS",
    session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    session = session or register(client)
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": YEAR,
            "vat_registered": True,
            "bank_account": ACCOUNT,
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _import_march(client: TestClient, company_id: int) -> list[dict[str, Any]]:
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bank/kontoutskrifter",
        files={"file": ("mars.xml", MARCH, "application/xml")},
    )
    assert imp.status_code == 201, imp.text
    resp = client.get(f"/api/v1/companies/{company_id}/bank/linjer", params={"status": "alle"})
    assert resp.status_code == 200, resp.text
    body: list[dict[str, Any]] = resp.json()
    return body


def _line_by_amount(lines: list[dict[str, Any]], amount: str) -> dict[str, Any]:
    return next(line for line in lines if line["amount"] == amount)


def _cashflow_entry(client: TestClient, company_id: int, voucher_id: int) -> dict[str, Any]:
    resp = client.get(f"/api/v1/companies/{company_id}/cashflow")
    assert resp.status_code == 200, resp.text
    entries: list[dict[str, Any]] = resp.json()
    return next(item for item in entries if item["id"] == voucher_id)


# --- 1. Local deterministic receipt hint extraction --------------------------------


def test_extract_hints_from_norwegian_invoice_text() -> None:
    text = (
        "Kontorland AS\n"
        "Fakturanr: 4711\n"
        "Fakturadato: 14.03.2026\n"
        "KID: 000471100\n"
        "Sum eks. mva: 1 000,00\n"
        "MVA 25%: 250,00\n"
        "Å betale: kr 1 250,00\n"
    )
    hints = extract_hints_from_text(text=text, filename="faktura-4711.pdf")
    assert hints.gross_amount == Decimal("1250.00")
    assert hints.doc_date == date(2026, 3, 14)
    assert hints.invoice_number == "4711"
    assert hints.kid == "000471100"
    assert hints.vendor == "Kontorland AS"
    assert hints.is_credit_note is False


def test_extract_hints_refuses_foreign_currency_as_nok_and_detects_credit_note() -> None:
    text = "Kreditnota nr. CN-882\nDate: 2026-03-10\nTotal amount: EUR 120.00\n"
    hints = extract_hints_from_text(text=text)
    assert hints.gross_amount is None
    assert hints.doc_date == date(2026, 3, 10)
    assert hints.is_credit_note is True


@pytest.mark.asyncio
async def test_extract_hints_for_pdf_and_image_fallback() -> None:
    pdf = _pdf_with_text(
        [
            "Kontorland AS",
            "Fakturanr: 4711",
            "Fakturadato: 14.03.2026",
            "Total inkl. mva: 1 250,00 NOK",
        ]
    )
    pdf_hints = await extract_hints_for_document(
        content=pdf,
        content_type="application/pdf",
        filename="kontorland.pdf",
    )
    assert pdf_hints.gross_amount == Decimal("1250.00")
    assert pdf_hints.doc_date == date(2026, 3, 14)
    assert pdf_hints.invoice_number == "4711"

    # Phone photo without OCR falls back to filename date/vendor safely (no fabricated amount).
    img_hints = await extract_hints_for_document(
        content=PNG_BYTES,
        content_type="image/png",
        filename="2026-03-15_Kontorland.png",
        subject="Kvittering Kontorland",
    )
    assert img_hints.gross_amount is None
    assert img_hints.doc_date == date(2026, 3, 15)


# --- 2. Pure matching unit tests (EHF & Mottatt) -----------------------------------


def test_score_incoming_ehf_direction_and_signals() -> None:
    out_line = LineFacts(
        booking_date=date(2026, 3, 16),
        amount=Decimal("1250.00"),
        direction=CashFlowDirection.UT,
        counterparty_name="KONTORLAND AS",
        remittance="Ordre 4711 Kontorrekvisita",
        kid="000471100",
        additional_info="Nettgiro",
    )
    ehf = IncomingEhfCandidate(
        incoming_id=10,
        document_type="faktura",
        invoice_number="4711",
        seller_name="Kontorland AS",
        seller_orgnr="915933149",
        issue_date=date(2026, 3, 14),
        due_date=date(2026, 3, 28),
        currency="NOK",
        gross_amount=Decimal("1250.00"),
        payment_reference="000471100",
        suggested_tax_code="1",
        suggested_party_id=None,
        received_on=date(2026, 3, 14),
    )
    scored = score_incoming_ehf(out_line, ehf)
    assert scored is not None
    assert scored.score == 100
    assert scored.score >= 60

    # A faktura never matches an incoming bank line; a kreditnota does.
    in_line = LineFacts(
        booking_date=date(2026, 3, 16),
        amount=Decimal("1250.00"),
        direction=CashFlowDirection.INN,
        counterparty_name="KONTORLAND AS",
        remittance="Kreditnota 4711",
        kid=None,
        additional_info=None,
    )
    assert score_incoming_ehf(in_line, ehf) is None

    credit = IncomingEhfCandidate(
        incoming_id=11,
        document_type="kreditnota",
        invoice_number="4711",
        seller_name="Kontorland AS",
        seller_orgnr="915933149",
        issue_date=date(2026, 3, 15),
        due_date=None,
        currency="NOK",
        gross_amount=Decimal("1250.00"),
        payment_reference=None,
        suggested_tax_code="1",
        suggested_party_id=None,
        received_on=date(2026, 3, 15),
    )
    ranked_in = rank_incoming_ehf(in_line, [ehf, credit])
    assert [item.candidate.incoming_id for item in ranked_in] == [11]


def test_score_incoming_mail_hints_mismatch_and_photo_fallback() -> None:
    out_line = LineFacts(
        booking_date=date(2026, 3, 16),
        amount=Decimal("1250.00"),
        direction=CashFlowDirection.UT,
        counterparty_name="KONTORLAND AS",
        remittance="Ordre 4711",
        kid=None,
        additional_info="Nettgiro",
    )
    exact = IncomingMailCandidate(
        mail_id=1,
        source_kind="opplasting",
        filename="kontorland.pdf",
        content_type="application/pdf",
        subject="Kontorland",
        sender_name="Bruker",
        sender_email="bruker@example.no",
        sender_trust="egen_opplasting",
        security_warnings=(),
        received_at=datetime(2026, 3, 15, 10, 0, tzinfo=UTC),
        hint_gross_amount=Decimal("1250.00"),
        hint_date=date(2026, 3, 14),
        hint_vendor="Kontorland AS",
        hint_invoice_number="4711",
        hint_kid=None,
        hint_is_credit_note=False,
    )
    wrong_amount = IncomingMailCandidate(
        mail_id=2,
        source_kind="opplasting",
        filename="kontorland-annen.pdf",
        content_type="application/pdf",
        subject="Kontorland",
        sender_name="Bruker",
        sender_email="bruker@example.no",
        sender_trust="egen_opplasting",
        security_warnings=(),
        received_at=datetime(2026, 3, 15, 10, 0, tzinfo=UTC),
        hint_gross_amount=Decimal("999.00"),
        hint_date=date(2026, 3, 14),
        hint_vendor="Kontorland AS",
        hint_invoice_number=None,
        hint_kid=None,
        hint_is_credit_note=False,
    )
    photo_no_amount = IncomingMailCandidate(
        mail_id=3,
        source_kind="opplasting",
        filename="kontorland_kvittering.png",
        content_type="image/png",
        subject="Kvittering Kontorland",
        sender_name="Bruker",
        sender_email="bruker@example.no",
        sender_trust="egen_opplasting",
        security_warnings=(),
        received_at=datetime(2026, 3, 16, 12, 0, tzinfo=UTC),
        hint_gross_amount=None,
        hint_date=None,
        hint_vendor=None,
        hint_invoice_number=None,
        hint_kid=None,
        hint_is_credit_note=False,
    )
    assert score_incoming_mail(out_line, wrong_amount) is None
    ranked = rank_incoming_mails(out_line, [wrong_amount, photo_no_amount, exact])
    assert [item.candidate.mail_id for item in ranked] == [1, 3]
    assert ranked[0].score >= 60


# --- 3. Direct upload into Mottatt -------------------------------------------------


def test_direct_mottak_upload_extracts_hints_and_marks_trusted(client: TestClient) -> None:
    company = _company(client)
    pdf = _pdf_with_text(
        [
            "Kontorland AS",
            "Fakturanr: 4711",
            "Fakturadato: 14.03.2026",
            "Total: 1 250,00 kr",
        ]
    )
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mottak/last-opp",
        files=[
            ("files", ("kontorland-4711.pdf", pdf, "application/pdf")),
            ("files", ("kvittering-bilde.png", PNG_BYTES, "image/png")),
        ],
        data={"note": "Kontorrekvisita mars"},
    )
    assert resp.status_code == 201, resp.text
    docs = resp.json()
    assert len(docs) == 2

    pdf_doc, img_doc = docs
    assert pdf_doc["source_kind"] == "opplasting"
    assert pdf_doc["sender_trust"] == "egen_opplasting"
    assert pdf_doc["security_warnings"] == []
    assert pdf_doc["spf_result"] is None
    assert pdf_doc["dkim_result"] is None
    assert pdf_doc["dmarc_result"] is None
    assert pdf_doc["status"] == "ny"
    assert pdf_doc["hint_gross_amount"] == "1250.00"
    assert pdf_doc["hint_date"] == "2026-03-14"
    assert pdf_doc["hint_invoice_number"] == "4711"

    assert img_doc["source_kind"] == "opplasting"
    assert img_doc["sender_trust"] == "egen_opplasting"
    assert img_doc["security_warnings"] == []
    assert img_doc["subject"] == "Kontorrekvisita mars"

    # Counted in Mottatt badge & downloadable byte-for-byte.
    counts = client.get(f"/api/v1/companies/{company['id']}/mottak/antall").json()
    assert counts["epost"] == 2
    assert counts["total"] == 2

    raw = client.get(f"/api/v1/companies/{company['id']}/mottak/epost/{img_doc['id']}/fil")
    assert raw.status_code == 200
    assert raw.content == PNG_BYTES


def test_direct_mottak_upload_rejects_invalid_files_and_leser(client: TestClient) -> None:
    session = register(client, email="owner@example.no")
    company = _company(client, session=session)

    # Disguised HTML fails magic-byte validation with 415.
    bad = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mottak/last-opp",
        files=[
            ("files", ("fake.pdf", b"<html><script>alert(1)</script></html>", "application/pdf"))
        ],
    )
    assert bad.status_code == 415, bad.text
    assert bad.json()["code"] == "unsupported_document"

    # > 10 files refused cleanly.
    too_many = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mottak/last-opp",
        files=[("files", (f"r{i}.png", PNG_BYTES, "image/png")) for i in range(11)],
    )
    assert too_many.status_code == 422, too_many.text

    # Leser role cannot upload into Mottatt.
    join_company(
        client,
        company["id"],
        email="leser@example.no",
        role="viewer",
    )
    leser_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mottak/last-opp",
        files=[("files", ("ok.png", PNG_BYTES, "image/png"))],
    )
    assert leser_resp.status_code == 403, leser_resp.text


def test_direct_mottak_upload_supports_agent_key_with_write_scope(client: TestClient) -> None:
    company = _company(client)
    headers = agent_header(client, company["id"], scopes=("read", "write"))
    resp = client.post(
        f"/api/v1/companies/{company['id']}/mottak/last-opp",
        headers={**headers, "Myntos-Note": "Laster%20opp%20kvittering%20fra%20agent"},
        files=[("files", ("kvittering.png", PNG_BYTES, "image/png"))],
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()[0]["source_kind"] == "opplasting"


# --- 4. Bank suggestions + atomic EHF booking from bank line -----------------------


def test_bank_line_suggests_and_atomically_books_unhandled_ehf(client: TestClient) -> None:
    company = _company(client)
    incoming_id = insert_incoming_ehf(client, company["id"], raw_xml=_ehf_xml())

    # Add a bank rule that would otherwise match Kontorland, to verify EHF wins over bank rules.
    rule_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bank/regler",
        json={
            "name": "Kontorland regel",
            "direction": "ut",
            "match_counterparty": "KONTORLAND",
            "type_code": "kontorrekvisita",
        },
    )
    assert rule_resp.status_code == 201, rule_resp.text

    lines = _import_march(client, company["id"])
    kontorland = _line_by_amount(lines, "1250.00")
    assert kontorland["direction"] == "ut"
    assert len(kontorland["incoming_ehf_suggestions"]) == 1
    ehf_sug = kontorland["incoming_ehf_suggestions"][0]
    assert ehf_sug["incoming_id"] == incoming_id
    assert ehf_sug["confidence"] == "sterk"
    assert ehf_sug["suggested_tax_code"] == "1"
    # Bank rule is suppressed while a matched EHF exists.
    assert kontorland["rule_suggestion"] is None

    # English language localization works on reasons too.
    en_lines = client.get(
        f"/api/v1/companies/{company['id']}/bank/linjer",
        params={"status": "uavstemt"},
        headers={"Accept-Language": "en"},
    ).json()
    en_kontorland = _line_by_amount(en_lines, "1250.00")
    en_reasons = en_kontorland["incoming_ehf_suggestions"][0]["reasons"]
    assert any("EHF" in reason for reason in en_reasons)

    # Wrong direction (faktura against incoming 12500.00 line) is refused with 422.
    incoming_line = _line_by_amount(lines, "12500.00")
    wrong_dir = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bank/linjer/{incoming_line['id']}/ehf/{incoming_id}",
        json={"type_code": "salg_varer", "description": "Feil retning"},
    )
    assert wrong_dir.status_code == 422, wrong_dir.text
    assert wrong_dir.json()["code"] == "bank_match_mismatch"

    # Atomic book + archive PDF + mark EHF bokfort + reconcile bank line.
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bank/linjer/{kontorland['id']}/ehf/{incoming_id}",
        json={
            "type_code": "kontorrekvisita",
            "tax_code": "1",
            "description": "Kontorland AS, faktura 4711",
            "create_supplier": True,
        },
    )
    assert booked.status_code == 201, booked.text
    reconciled = booked.json()
    assert reconciled["match_kind"] == "opprettet"
    voucher_id = reconciled["voucher_id"]
    assert voucher_id is not None

    # Verify voucher details: exact bank date/amount/direction, supplier created, EHF PDF archived.
    voucher = _cashflow_entry(client, company["id"], voucher_id)
    assert voucher["occurred_on"] == "2026-03-16"
    assert voucher["gross_amount"] == "1250.00"
    assert voucher["direction"] == "ut"
    assert voucher["party_name"] == "Kontorland AS"
    assert len(voucher["attachments"]) >= 1

    # Verify EHF status is now bokfort pointing to the same voucher.
    ehf_detail = client.get(
        f"/api/v1/companies/{company['id']}/peppol/innkommende/{incoming_id}"
    ).json()
    assert ehf_detail["status"] == "bokfort"
    assert ehf_detail["voucher_id"] == voucher_id

    # Double-booking the same EHF onto another bank line is refused with 409.
    fee_line = _line_by_amount(lines, "49.00")
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bank/linjer/{fee_line['id']}/ehf/{incoming_id}",
        json={"type_code": "kontorrekvisita"},
    )
    assert again.status_code == 409, again.text
    assert again.json()["code"] == "incoming_invoice_already_booked"


def test_ehf_booking_respects_dismissed_period_lock_and_company_isolation(
    client: TestClient,
) -> None:
    session_a = register(client, email="a@example.no")
    company_a = _company(client, orgnr="910000004", name="Selskap A", session=session_a)
    lines_a = _import_march(client, company_a["id"])
    line_a = _line_by_amount(lines_a, "1250.00")

    # Dismissed EHF cannot be booked from a bank line.
    dismissed_ehf = insert_incoming_ehf(
        client, company_a["id"], raw_xml=_ehf_xml(invoice_number="D1")
    )
    d_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/peppol/innkommende/{dismissed_ehf}/avvis",
    )
    assert d_resp.status_code == 200
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/bank/linjer/{line_a['id']}/ehf/{dismissed_ehf}",
        json={"type_code": "kontorrekvisita"},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "incoming_invoice_dismissed"

    # Period lock rolls back completely: both bank line and EHF stay open.
    open_ehf = insert_incoming_ehf(client, company_a["id"], raw_xml=_ehf_xml(invoice_number="P1"))
    lock_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/periodelas/laas-til",
        json={"aar": YEAR, "til_og_med_maaned": 3},
    )
    assert lock_resp.status_code in (200, 201), lock_resp.text

    locked = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/bank/linjer/{line_a['id']}/ehf/{open_ehf}",
        json={"type_code": "kontorrekvisita"},
    )
    assert locked.status_code == 409, locked.text
    assert locked.json()["code"] == "period_locked"
    assert (
        client.get(f"/api/v1/companies/{company_a['id']}/peppol/innkommende/{open_ehf}").json()[
            "status"
        ]
        == "ny"
    )

    # Cross-company EHF returns 404 even when the bank line exists in company B.
    session_b = register(client, email="b@example.no")
    company_b = _company(client, orgnr="910000012", name="Selskap B", session=session_b)
    lines_b = _import_march(client, company_b["id"])
    line_b = _line_by_amount(lines_b, "1250.00")
    foreign = write(
        client,
        "POST",
        f"/api/v1/companies/{company_b['id']}/bank/linjer/{line_b['id']}/ehf/{open_ehf}",
        json={"type_code": "kontorrekvisita"},
    )
    assert foreign.status_code == 404, foreign.text
    assert foreign.json()["code"] == "incoming_invoice_not_found"


# --- 5. Atomic Mottatt receipt booking from bank line ------------------------------


def test_bank_line_suggests_and_atomically_books_mottak_upload(client: TestClient) -> None:
    company = _company(client)
    pdf = _pdf_with_text(
        [
            "Kontorland AS",
            "Fakturanr: 4711",
            "Fakturadato: 15.03.2026",
            "Å betale: 1 250,00",
        ]
    )
    up = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mottak/last-opp",
        files=[("files", ("kontorland.pdf", pdf, "application/pdf"))],
    )
    assert up.status_code == 201, up.text
    mail_id = up.json()[0]["id"]

    lines = _import_march(client, company["id"])
    kontorland = _line_by_amount(lines, "1250.00")
    assert len(kontorland["incoming_mail_suggestions"]) == 1
    sug = kontorland["incoming_mail_suggestions"][0]
    assert sug["mail_id"] == mail_id
    assert sug["source_kind"] == "opplasting"
    assert sug["sender_trust"] == "egen_opplasting"
    assert sug["confidence"] == "sterk"

    # Book atomically from the bank line.
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bank/linjer/{kontorland['id']}/mottak/{mail_id}",
        json={
            "type_code": "kontorrekvisita",
            "tax_code": "1",
            "description": "Kontorland kvittering",
        },
    )
    assert booked.status_code == 201, booked.text
    reconciled = booked.json()
    assert reconciled["match_kind"] == "opprettet"
    voucher_id = reconciled["voucher_id"]
    assert voucher_id is not None

    # Attachment copied into bilag archive byte-for-byte.
    voucher = _cashflow_entry(client, company["id"], voucher_id)
    assert voucher["occurred_on"] == "2026-03-16"
    assert voucher["gross_amount"] == "1250.00"
    assert len(voucher["attachments"]) == 1
    att_id = voucher["attachments"][0]["id"]
    att_bytes = client.get(f"/api/v1/companies/{company['id']}/dokument/{att_id}")
    assert att_bytes.status_code == 200
    assert att_bytes.content == pdf

    # Mottatt row marked bokfort.
    mail_detail = client.get(f"/api/v1/companies/{company['id']}/mottak/epost/{mail_id}").json()
    assert mail_detail["status"] == "bokfort"
    assert mail_detail["voucher_id"] == voucher_id

    # Double-booking refused with 409.
    fee_line = _line_by_amount(lines, "49.00")
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bank/linjer/{fee_line['id']}/mottak/{mail_id}",
        json={"type_code": "kontorrekvisita"},
    )
    assert dup.status_code == 409, dup.text
    assert dup.json()["code"] == "mail_document_already_booked"

    # Unmatching the line keeps the voucher & Mottatt status intact and returns fresh suggestions.
    unmatched = write(
        client,
        "DELETE",
        f"/api/v1/companies/{company['id']}/bank/linjer/{kontorland['id']}/avstemming",
    )
    assert unmatched.status_code == 200, unmatched.text
    unmatched_body = unmatched.json()
    assert unmatched_body["voucher_id"] is None
    assert unmatched_body["incoming_mail_suggestions"] == []
    assert any(s["voucher_id"] == voucher_id for s in unmatched_body["suggestions"])


# --- 6. Atomic voucher posting with direct receipt attachment ----------------------


def test_create_from_bank_line_with_attachments_and_rollback_on_invalid_file(
    client: TestClient,
) -> None:
    company = _company(client)
    lines = _import_march(client, company["id"])
    kontorland = _line_by_amount(lines, "1250.00")

    # Create a supplier and a dimension to test full metadata wiring.
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/parties",
        json={"party_type": "leverandor", "name": "Kontorland AS"},
    ).json()
    dims = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/dimensjoner",
        json={"code": "AVD", "description": "Avdeling"},
    ).json()
    dim = next(item for item in dims if item["code"] == "AVD")
    dims_after = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/dimensjoner/{dim['id']}/verdier",
        json={"value": "10", "description": "Oslo"},
    ).json()
    dim_val = next(item for item in dims_after if item["id"] == dim["id"])["values"][0]

    # Invalid file MUST be rejected BEFORE any voucher is created!
    bad = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bank/linjer/{kontorland['id']}/bilag-med-vedlegg",
        data={"type_code": "kontorrekvisita", "description": "Skal ikke føres"},
        files=[("files", ("bad.pdf", b"<html>nope</html>", "application/pdf"))],
    )
    assert bad.status_code == 415, bad.text
    assert bad.json()["code"] == "unsupported_document"
    assert client.get(f"/api/v1/companies/{company['id']}/cashflow").json() == []

    # Valid multi-file upload posts voucher, archives both files, and reconciles atomically.
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bank/linjer/{kontorland['id']}/bilag-med-vedlegg",
        data={
            "type_code": "kontorrekvisita",
            "description": "Kontorland med kvittering",
            "tax_code": "1",
            "party_id": str(party["id"]),
            "dimension_value_ids": f"[{dim_val['id']}]",
        },
        files=[
            ("files", ("faktura.pdf", PDF_BYTES, "application/pdf")),
            ("files", ("kvittering.png", PNG_BYTES, "image/png")),
        ],
    )
    assert ok.status_code == 201, ok.text
    reconciled = ok.json()
    assert reconciled["match_kind"] == "opprettet"
    voucher_id = reconciled["voucher_id"]
    assert voucher_id is not None

    voucher = _cashflow_entry(client, company["id"], voucher_id)
    assert voucher["occurred_on"] == "2026-03-16"
    assert voucher["gross_amount"] == "1250.00"
    assert voucher["party_id"] == party["id"]
    assert len(voucher["attachments"]) == 2
    assert {att["filename"] for att in voucher["attachments"]} == {"faktura.pdf", "kvittering.png"}

    # Already matched line refuses a second post with 409.
    second = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bank/linjer/{kontorland['id']}/bilag-med-vedlegg",
        data={"type_code": "kontorrekvisita", "description": "Dobbel"},
        files=[("files", ("kvittering.png", PNG_BYTES, "image/png"))],
    )
    assert second.status_code == 409, second.text
    assert second.json()["code"] == "bank_line_already_matched"


def test_hints_refuse_nok_fallback_when_plugin_detects_foreign_currency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When ext.interpret_mail_pdf reports a non-NOK currency, do not fall back to regex totals."""
    from myntos import ext

    fake_reading = ext.MailPdfReading(
        gross_amount=Decimal("100.00"),
        currency_code="EUR",
        invoice_date=date(2026, 3, 14),
        seller_name="Berlin Tools GmbH",
        invoice_number="INV-99",
        is_credit_note=False,
    )
    monkeypatch.setattr(ext, "interpret_mail_pdf", lambda *args, **kwargs: fake_reading)

    hints = extract_hints_from_text(
        text="Berlin Tools GmbH\nCurrency: EUR\n\n\nTotal: 100.00\n",
        filename="berlin-invoice.pdf",
        today=date(2026, 3, 20),
    )
    assert hints.gross_amount is None
    assert hints.vendor == "Berlin Tools GmbH"
    assert hints.invoice_number == "INV-99"
    assert hints.doc_date == date(2026, 3, 14)
