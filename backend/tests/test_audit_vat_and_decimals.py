"""Regression tests for mixed-VAT EHF booking, quote VAT guards, autopost gates, and decimals."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos import ext
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.formatting import format_decimal
from myntos.domain.faktura.pdf.footer import _subtotal_label
from myntos.domain.faktura.vat import VatCategory
from myntos.domain.ledger.models import Company
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol import ubl_reader
from tests.conftest import register, write
from tests.test_faktura_api import make_company


def _mixed_vat_ehf_xml(
    *,
    invoice_id: str = "MIX-2026-1",
    seller_orgnr: str = "910000020",
    buyer_orgnr: str = "910000004",
) -> str:
    """Minimal BIS 3.0 UBL invoice with 25 % (800 net + 200 VAT) and 15 % (200 net + 30 VAT)."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
         xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
         xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>{invoice_id}</cbc:ID>
  <cbc:IssueDate>2026-04-10</cbc:IssueDate>
  <cbc:DueDate>2026-04-24</cbc:DueDate>
  <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>
  <cac:AccountingSupplierParty>
    <cac:Party>
      <cbc:EndpointID schemeID="0192">{seller_orgnr}</cbc:EndpointID>
      <cac:PartyName><cbc:Name>Blandet Leverandør AS</cbc:Name></cac:PartyName>
      <cac:PartyLegalEntity>
        <cbc:RegistrationName>Blandet Leverandør AS</cbc:RegistrationName>
        <cbc:CompanyID>{seller_orgnr}</cbc:CompanyID>
      </cac:PartyLegalEntity>
    </cac:Party>
  </cac:AccountingSupplierParty>
  <cac:AccountingCustomerParty>
    <cac:Party>
      <cbc:EndpointID schemeID="0192">{buyer_orgnr}</cbc:EndpointID>
      <cac:PartyLegalEntity>
        <cbc:RegistrationName>Kjøper AS</cbc:RegistrationName>
        <cbc:CompanyID>{buyer_orgnr}</cbc:CompanyID>
      </cac:PartyLegalEntity>
    </cac:Party>
  </cac:AccountingCustomerParty>
  <cac:TaxTotal>
    <cbc:TaxAmount currencyID="NOK">230.00</cbc:TaxAmount>
    <cac:TaxSubtotal>
      <cbc:TaxableAmount currencyID="NOK">800.00</cbc:TaxableAmount>
      <cbc:TaxAmount currencyID="NOK">200.00</cbc:TaxAmount>
      <cac:TaxCategory>
        <cbc:ID>S</cbc:ID>
        <cbc:Percent>25</cbc:Percent>
        <cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme>
      </cac:TaxCategory>
    </cac:TaxSubtotal>
    <cac:TaxSubtotal>
      <cbc:TaxableAmount currencyID="NOK">200.00</cbc:TaxableAmount>
      <cbc:TaxAmount currencyID="NOK">30.00</cbc:TaxAmount>
      <cac:TaxCategory>
        <cbc:ID>S</cbc:ID>
        <cbc:Percent>15</cbc:Percent>
        <cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme>
      </cac:TaxCategory>
    </cac:TaxSubtotal>
  </cac:TaxTotal>
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="NOK">1000.00</cbc:LineExtensionAmount>
    <cbc:TaxExclusiveAmount currencyID="NOK">1000.00</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount currencyID="NOK">1230.00</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="NOK">1230.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
  <cac:InvoiceLine>
    <cbc:ID>1</cbc:ID>
    <cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="NOK">800.00</cbc:LineExtensionAmount>
    <cac:Item>
      <cbc:Name>Kontorutstyr</cbc:Name>
      <cac:ClassifiedTaxCategory>
        <cbc:ID>S</cbc:ID>
        <cbc:Percent>25</cbc:Percent>
        <cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme>
      </cac:ClassifiedTaxCategory>
    </cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="NOK">800.00</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>
  <cac:InvoiceLine>
    <cbc:ID>2</cbc:ID>
    <cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="NOK">200.00</cbc:LineExtensionAmount>
    <cac:Item>
      <cbc:Name>Kaffe og mat</cbc:Name>
      <cac:ClassifiedTaxCategory>
        <cbc:ID>S</cbc:ID>
        <cbc:Percent>15</cbc:Percent>
        <cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme>
      </cac:ClassifiedTaxCategory>
    </cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="NOK">200.00</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>
</Invoice>"""


def test_ubl_suggest_input_tax_code_fish_rate_and_mixed_detection() -> None:
    fish_json = json.dumps(
        [{"taxable_amount": "1000.00", "tax_amount": "111.10", "category": "S", "percent": "11.11"}]
    )
    assert ubl_reader.suggest_input_tax_code(fish_json, vat_registered=True) == "12"
    assert ubl_reader.suggest_input_tax_code(fish_json, vat_registered=False) == "0"
    assert ubl_reader.has_multiple_tax_subtotals(fish_json) is False

    mixed_json = json.dumps(
        [
            {"taxable_amount": "800.00", "tax_amount": "200.00", "category": "S", "percent": "25"},
            {"taxable_amount": "200.00", "tax_amount": "30.00", "category": "S", "percent": "15"},
        ]
    )
    assert ubl_reader.has_multiple_tax_subtotals(mixed_json) is True
    assert ubl_reader.tax_subtotal_rates(mixed_json) == (Decimal("25"), Decimal("15"))


def test_mixed_vat_ehf_refuses_single_vat_code_and_books_composite_lines(
    client: TestClient,
) -> None:
    session = register(client, email="mixed-ehf@example.com")
    org_id = session["memberships"][0]["organization_id"]
    cid = make_company(
        client, org_id, orgnr="910000004", vat_registered=True, first_financial_year=2026
    )["id"]
    xml_bytes = _mixed_vat_ehf_xml().encode("utf-8")

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _seed() -> int:
        async with sessions() as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            assert company is not None
            doc, _ = await peppol_service.store_incoming(
                db,
                company=company,
                transmission_id="mix-test-1",
                sbdh_transmission_id=None,
                raw_xml=xml_bytes,
                received_at=datetime(2026, 4, 10, 12, 0, tzinfo=UTC),
                fallback_sender="0192:910000020",
            )
            await db.commit()
            return int(doc.id)

    assert client.portal is not None
    incoming_id = client.portal.call(_seed)

    detail = client.get(f"/api/v1/companies/{cid}/peppol/innkommende/{incoming_id}")
    assert detail.status_code == 200
    assert detail.json()["has_mixed_vat"] is True

    # Single-line booking with 25 % code "1" must be refused to prevent over-deducting VAT.
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{incoming_id}/bokfor",
        json={"type_code": "varekjop", "tax_code": "1"},
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "incoming_invoice_invalid"

    # Multi-line booking succeeds and posts exact 230.00 NOK input VAT (200 + 30).
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{incoming_id}/bokfor",
        json={
            "lines": [
                {
                    "type_code": "varekjop",
                    "gross_amount": "1000.00",
                    "tax_code": "1",
                    "description": "Kontorutstyr 25 %",
                },
                {
                    "type_code": "annen_kostnad",
                    "gross_amount": "230.00",
                    "tax_code": "11",
                    "description": "Kaffe og mat 15 %",
                },
            ]
        },
    )
    assert booked.status_code == 201, booked.text
    body = booked.json()
    assert body["status"] == "bokfort"
    assert body["voucher_id"] is not None

    entries = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    voucher = next(e for e in entries if e["id"] == body["voucher_id"])
    assert voucher["type_code"] == "sammensatt"
    assert Decimal(voucher["gross_amount"]) == Decimal("1230.00")
    assert abs(Decimal(voucher["vat_amount"])) == Decimal("230.00")
    assert len(voucher["parts"]) == 2


def test_unregistered_company_cannot_create_vat_bearing_quote(client: TestClient) -> None:
    session = register(client, email="unreg-quote@example.com")
    org_id = session["memberships"][0]["organization_id"]
    cid = make_company(
        client, org_id, orgnr="910000020", vat_registered=False, first_financial_year=2026
    )["id"]

    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "kind": "tilbud",
            "buyer_name": "Kunde AS",
            "buyer_orgnr": "910000004",
            "issue_date": "2026-04-10",
            "lines": [
                {
                    "description": "Konsulentarbeid",
                    "quantity": "2",
                    "unit": "timer",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invalid_quote"

    allowed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "kind": "tilbud",
            "buyer_name": "Kunde AS",
            "buyer_orgnr": "910000004",
            "issue_date": "2026-04-10",
            "lines": [
                {
                    "description": "Konsulentarbeid",
                    "quantity": "2",
                    "unit": "timer",
                    "unit_price": "1000.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["vat_total"] == "0.00"


@pytest.mark.anyio
async def test_autopost_email_pdf_safety_gates_and_ki_rate_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from myntos.domain.ledger.models import Account, AccountType, Company, TaxCode
    from myntos.domain.mottak.autopost import evaluation, parsing
    from myntos.domain.mottak.autopost.types import IncomingLineForCoding

    company = Company(id=1, name="Fjord Tech AS", orgnr="910000004", vat_registered=True)
    company.ki_enabled = True

    # 1. Buyer-mismatch helper catches wrong buyer_orgnr, private person name, and explicit flag.
    wrong_org = ext.MailPdfReading(buyer_orgnr="910000020")
    assert evaluation._mail_buyer_mismatch_reason(company, wrong_org, "", is_en=False) is not None

    private_buyer = ext.MailPdfReading(buyer_name="Ola Privatperson", seller_name="Elkjøp AS")
    assert (
        evaluation._mail_buyer_mismatch_reason(company, private_buyer, "Elkjøp AS", is_en=False)
        is not None
    )

    matching_org = ext.MailPdfReading(buyer_name="Ola Kontakt", orgnrs=("910000020", "910000004"))
    assert evaluation._mail_buyer_mismatch_reason(company, matching_org, "", is_en=False) is None

    # 2. KI fallback rejects input VAT code whose rate disagrees with line.vat_percent.
    acc = Account(
        id=1,
        company_id=1,
        account_number="6810",
        description="EDB- og programvarekostnad",
        account_type=AccountType.KOSTNAD,
        is_active=True,
    )
    tc_25 = TaxCode(id=1, company_id=1, code="1", standard_tax_code="1", description="25 %")
    tc_15 = TaxCode(id=2, company_id=1, code="11", standard_tax_code="11", description="15 %")

    async def _bad_ki(_sys: str, _prompt: str) -> str:
        return '{"account_number": "6810", "tax_code": "1", "confidence": 0.95, "reason": "test"}'

    line_15 = IncomingLineForCoding(
        line_id="1",
        description="Matvarer",
        net_amount=Decimal("200.00"),
        vat_amount=Decimal("30.00"),
        gross_amount=Decimal("230.00"),
        vat_percent=Decimal("15"),
    )
    rejected = await parsing._ki_suggest_line(
        None,  # type: ignore[arg-type]
        company=company,
        supplier_name="Dagligvare AS",
        supplier_orgnr="910000020",
        line=line_15,
        valid_accounts={"6810": acc},
        valid_tax_codes={"1": tc_25, "11": tc_15},
        invoice_date=date(2026, 4, 10),
        ki_ask_fn=_bad_ki,
    )
    assert rejected is None

    async def _good_ki(_sys: str, _prompt: str) -> str:
        return '{"account_number": "6810", "tax_code": "11", "confidence": 0.95, "reason": "mat"}'

    accepted = await parsing._ki_suggest_line(
        None,  # type: ignore[arg-type]
        company=company,
        supplier_name="Dagligvare AS",
        supplier_orgnr="910000020",
        line=line_15,
        valid_accounts={"6810": acc},
        valid_tax_codes={"1": tc_25, "11": tc_15},
        invoice_date=date(2026, 4, 10),
        ki_ask_fn=_good_ki,
    )
    assert accepted is not None
    assert accepted.tax_code == "11"


def test_format_decimal_and_norwegian_pdf_subtotal_label() -> None:
    assert format_decimal(Decimal("37.50")) == "37,5"
    assert format_decimal(Decimal("100.0000")) == "100"
    assert format_decimal(Decimal("11.1100")) == "11,11"
    assert format_decimal(Decimal("0.000000")) == "0"
    assert format_decimal(Decimal("0.0000001")) == "0,0000001"
    assert format_decimal(Decimal("10.2"), decimal_sep=".") == "10.2"

    assert _subtotal_label(VatCategory.STANDARD, Decimal("11.11"), lang="nb") == (
        "Avgiftspliktig omsetning, 11,11 %"
    )
    assert _subtotal_label(VatCategory.STANDARD, Decimal("25.00"), lang="nb") == (
        "Avgiftspliktig omsetning, 25 %"
    )
    assert _subtotal_label(VatCategory.STANDARD, Decimal("11.11"), lang="en") == (
        "Standard VAT, 11.11 %"
    )
