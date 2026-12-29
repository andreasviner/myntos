"""Pass 5 security, auth, HTML5 differential, VAT & composite-booking tests for ``be-mottak``."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.core.clock import utc_now
from myntos.domain.bilag import text as bilag_text
from myntos.domain.ledger.models import Company
from myntos.domain.mottak import email_pdf
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.autopost import evaluation as autopost_eval
from myntos.domain.mottak.autopost import gates as autopost_gates
from myntos.domain.mottak.autopost import posting as autopost_posting
from myntos.domain.mottak.autopost import rules as autopost_rules
from myntos.domain.mottak.autopost_models import AutopostSourceKind
from myntos.domain.mottak.models import (
    IncomingMailDocument,
    MailDocumentSource,
    MailDocumentStatus,
    SenderPolicy,
)
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.storage.base import ObjectNotFoundError
from tests.conftest import write
from tests.test_faktura_api import CUSTOMER_ORGNR, THIS_YEAR, signed_in_company
from tests.test_kontoplan import in_app

_MINIMAL_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
_BOOK_DATE = f"{THIS_YEAR}-04-15"


class _MemoryStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.deleted: list[str] = []
        self._seq = 0

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        _ = content_type
        self._seq += 1
        key = f"audit-mottak-p5/{self._seq}/{filename}"
        self.blobs[key] = content
        return key

    async def save_derived(self, key: str, *, content: bytes, content_type: str) -> None:
        _ = content_type
        self.blobs[key] = content

    async def load(self, key: str) -> bytes:
        if key not in self.blobs:
            raise ObjectNotFoundError(key)
        return self.blobs[key]

    async def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.blobs.pop(key, None)


def _upload_mail(client: TestClient, cid: int, filename: str = "bilag-p5.pdf") -> int:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/last-opp",
        files=[("files", (filename, _MINIMAL_PDF, "application/pdf"))],
        data={"note": "Pass 5 bilag"},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()[0]["id"])


def _raw_email(*, auth_results: str, from_addr: str = "faktura@supplier.no") -> bytes:
    return (
        f"Authentication-Results: {auth_results}\r\n"
        f"From: {from_addr}\r\n"
        "To: test@myntos.no\r\n"
        "Subject: Faktura 2026-001\r\n"
        "Message-ID: <p5-auth@supplier.no>\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "\r\n"
        "Faktura på 1 250,00 kr inkl. mva.\r\n"
    ).encode()


# ======================================================================================
# 1. RFC 8601 Authentication-Results: VERP/SRS support + fail-closed malformed/dup props
# ======================================================================================


def test_auth_results_supports_verp_srs_mailfrom_and_fails_closed_on_malformed_or_dup_props(
    client: TestClient,
) -> None:
    """VERP/SRS smtp.mailfrom passes SPF while misaligned/malformed/duplicate props fail closed."""
    # 1) Legitimate VERP (+) alongside smtp.helo must NOT be misread as HELO-only SPF pass.
    verp = email_parser.parse_inbound_email(
        _raw_email(
            auth_results=(
                "mx.cloudflare.net; "
                "spf=pass smtp.mailfrom=bounces+12345@supplier.no smtp.helo=mail.supplier.no"
            )
        ),
        envelope_from="bounces+12345@supplier.no",
    )
    assert verp.spf_result == "pass"

    # 2) Legitimate SRS (=) alongside smtp.helo also passes when aligned with envelope_from.
    srs = email_parser.parse_inbound_email(
        _raw_email(
            auth_results=(
                "mx.cloudflare.net; "
                "spf=pass smtp.mailfrom=srs0=abc=xy=supplier.no=inv@supplier.no "
                "smtp.helo=mail.supplier.no"
            )
        ),
        envelope_from="srs0=abc=xy=supplier.no=inv@supplier.no",
    )
    assert srs.spf_result == "pass"

    # 3) Misaligned VERP smtp.mailfrom without smtp.helo MUST fail closed (never treated as absent).
    misaligned_verp = email_parser.parse_inbound_email(
        _raw_email(
            auth_results="mx.cloudflare.net; spf=pass smtp.mailfrom=evil+123@attacker.example"
        ),
        envelope_from="faktura@supplier.no",
    )
    assert misaligned_verp.spf_result is None

    # 4) Malformed or empty header.from= on DMARC must fail closed (never treated as absent).
    malformed_dmarc = email_parser.parse_inbound_email(
        _raw_email(auth_results='mx.cloudflare.net; dmarc=pass header.from="evil .example"'),
        envelope_from="faktura@supplier.no",
    )
    assert malformed_dmarc.dmarc_result is None

    empty_dmarc = email_parser.parse_inbound_email(
        _raw_email(auth_results="mx.cloudflare.net; dmarc=pass header.from="),
        envelope_from="faktura@supplier.no",
    )
    assert empty_dmarc.dmarc_result is None

    # 5) Duplicate props where second entry mismatches must fail closed across DMARC, SPF, DKIM.
    dup_dmarc = email_parser.parse_inbound_email(
        _raw_email(
            auth_results=(
                "mx.cloudflare.net; dmarc=pass header.from=supplier.no header.from=evil.example"
            )
        ),
        envelope_from="faktura@supplier.no",
    )
    assert dup_dmarc.dmarc_result is None

    dup_spf = email_parser.parse_inbound_email(
        _raw_email(
            auth_results=(
                "mx.cloudflare.net; spf=pass smtp.mailfrom=supplier.no smtp.mailfrom=evil.example"
            )
        ),
        envelope_from="faktura@supplier.no",
    )
    assert dup_spf.spf_result is None

    dup_dkim = email_parser.parse_inbound_email(
        _raw_email(
            auth_results=("mx.cloudflare.net; dkim=pass header.d=supplier.no header.d=evil.example")
        ),
        envelope_from="faktura@supplier.no",
    )
    assert dup_dkim.dkim_aligned is False

    # 6) End-to-end ingest: approved sender using VERP bounces+99@supplier.no under KUN_GODKJENTE
    #    lands directly in Mottatt (NY) instead of being quarantined in Søppelpost!
    cid: int = signed_in_company(client)["id"]

    async def _ingest_verp(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        inbox = await mottak_service.update_inbox_settings(
            db,
            company=company,
            enabled=True,
            sender_policy=SenderPolicy.KUN_GODKJENTE,
            allowed_senders=["@supplier.no"],
        )
        storage = _MemoryStorage()
        raw = _raw_email(
            auth_results=(
                "mx.cloudflare.net; "
                "spf=pass smtp.mailfrom=bounces+99@supplier.no smtp.helo=mail.supplier.no"
            )
        )
        res = await mottak_service.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw,
            envelope_from="bounces+99@supplier.no",
            envelope_to=f"{inbox.local_part}@myntos.no",
            domain="myntos.no",
            max_per_hour=500,
        )
        assert res.outcome == "accepted"
        assert res.stored == 1
        assert res.reason == "rendered_from_body"
        doc = await db.scalar(
            select(IncomingMailDocument).where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.id == res.document_ids[0],
            )
        )
        assert doc is not None
        assert doc.status is MailDocumentStatus.NY

    in_app(client, _ingest_verp)


# ======================================================================================
# 2. HTML extractor: active-formatting & <p>-block differentials + modern CSS hiding
# ======================================================================================


def test_html_extractor_blocks_formatting_and_p_block_differentials_and_css_hiding() -> None:
    """HTML5 formatting/block differentials and modern CSS hiding never leak attacker text."""
    # 1) <p><span style="display:none"><div></p>LEAK</div></span>
    nested_p_block = (
        '<p>Topp<span style="display:none"><div></p>P_SPAN_DIV_LEAK</div></span><p>Bunn 100 kr</p>'
    )
    out_p_block = email_pdf.extract_readable_body_text(body_html=nested_p_block, body_text=None)
    assert "P_SPAN_DIV_LEAK" not in out_p_block
    assert "Topp" in out_p_block
    assert "Bunn 100 kr" in out_p_block

    # 2) HTML5 active formatting elements reconstructed across </p> and </div> in browsers
    formatting_payload = (
        '<p>Del 1<b style="display:none"></p>B_FORMAT_LEAK</b><p>Del 2</p>'
        '<p>Del 3<a href="https://example.invalid" style="display:none"></p>A_FORMAT_LEAK</a>'
        "<p>Del 4</p>"
        '<div><font style="display:none"></div>FONT_DIV_LEAK</font><p>Del 5</p>'
    )
    out_fmt = email_pdf.extract_readable_body_text(body_html=formatting_payload, body_text=None)
    for leaked in ("B_FORMAT_LEAK", "A_FORMAT_LEAK", "FONT_DIV_LEAK"):
        assert leaked not in out_fmt
    for visible in ("Del 1", "Del 2", "Del 3", "Del 4", "Del 5"):
        assert visible in out_fmt

    # 3) Modern CSS hiding: visibility:collapse, opacity:0%, overflow-x/y:hidden, overflow:clip
    css_payload = (
        '<div style="visibility:collapse">VIS_COLLAPSE</div>'
        '<span style="opacity:0%">OPACITY_PCT</span>'
        '<span style="opacity:0.0%!important">OPACITY_DEC_PCT</span>'
        '<div style="height:0;overflow-y:hidden">HEIGHT_OVERFLOW_Y</div>'
        '<div style="width:0px;overflow-x:hidden">WIDTH_OVERFLOW_X</div>'
        '<div style="height:0;overflow:clip">HEIGHT_OVERFLOW_CLIP</div>'
        '<div style="width:0;overflow:clip">WIDTH_OVERFLOW_CLIP</div>'
        '<div style="height:0;overflow-x:hidden">MISMATCHED_AXIS_VISIBLE</div>'
        '<table><tr><td><b style="display:none">CELL_HIDDEN</td>'
        "<td>CELL_VISIBLE</td></tr></table>"
        '<div><span style="display:none">UNCLOSED_SPAN</div><p>AFTER_DIV_VISIBLE</p>'
    )
    out_css = email_pdf.extract_readable_body_text(body_html=css_payload, body_text=None)
    for hidden in (
        "VIS_COLLAPSE",
        "OPACITY_PCT",
        "OPACITY_DEC_PCT",
        "HEIGHT_OVERFLOW_Y",
        "WIDTH_OVERFLOW_X",
        "HEIGHT_OVERFLOW_CLIP",
        "WIDTH_OVERFLOW_CLIP",
        "CELL_HIDDEN",
        "UNCLOSED_SPAN",
    ):
        assert hidden not in out_css
    for visible in ("MISMATCHED_AXIS_VISIBLE", "CELL_VISIBLE", "AFTER_DIV_VISIBLE"):
        assert visible in out_css


# ======================================================================================
# 3. Autopost EHF: tax_subtotals_json single/multi-rate enforcement & negative PrepaidAmount
# ======================================================================================


def test_autopost_ehf_subtotals_rate_enforcement_and_negative_prepaid_amount(
    client: TestClient,
) -> None:
    """EHF tax_subtotals_json enforces rates below 1 kr tolerance and blocks multi-rate collapse."""
    cid: int = signed_in_company(client)["id"]

    neg_prepaid_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
         xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
         xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>P5-NEG-PREPAID</cbc:ID>
  <cbc:IssueDate>{THIS_YEAR}-04-12</cbc:IssueDate>
  <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>
  <cac:AccountingSupplierParty><cac:Party><cac:PartyLegalEntity>
    <cbc:RegistrationName>Sky Leverandør AS</cbc:RegistrationName>
    <cbc:CompanyID>{CUSTOMER_ORGNR}</cbc:CompanyID>
  </cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>
  <cac:LegalMonetaryTotal>
    <cbc:TaxExclusiveAmount currencyID="NOK">-1000.00</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount currencyID="NOK">-1250.00</cbc:TaxInclusiveAmount>
    <cbc:PrepaidAmount currencyID="NOK">-1250.00</cbc:PrepaidAmount>
    <cbc:PayableAmount currencyID="NOK">0.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
</Invoice>"""

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        await autopost_rules.update_settings(
            db,
            company=company,
            user_id=None,
            enabled=True,
            require_supplier_rule=True,
            require_vat_registered_supplier=False,
            book_as_supplier_invoice=True,
        )
        # Rule 1: 25% input VAT for CUSTOMER_ORGNR
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            priority=50,
            supplier_orgnr=CUSTOMER_ORGNR,
            line_keyword="fritatt",
            account_number="6800",
            tax_code="0",
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            priority=100,
            supplier_orgnr=CUSTOMER_ORGNR,
            account_number="6810",
            tax_code="1",
        )
        # Rule 2: 0% non-deductible supplier
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            priority=100,
            supplier_name_contains="NullFradrag AS",
            account_number="7000",
            tax_code="0",
        )
        now = utc_now()

        # A: Small 10 kr EHF at 15% with empty lines_json (|2.00 - 1.30| = 0.70 <= 1.00 tolerance)
        #    Must read 15% from tax_subtotals_json and HOLD against 25% rule!
        ehf_small_15 = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p5-small-15",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P5-SMALL-15",
            issue_date=date(THIS_YEAR, 4, 10),
            due_date=date(THIS_YEAR, 4, 24),
            seller_name="Sky Leverandør AS",
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            seller_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            net_amount=Decimal("8.70"),
            vat_amount=Decimal("1.30"),
            gross_amount=Decimal("10.00"),
            lines_json="[]",
            tax_subtotals_json=json.dumps(
                [
                    {
                        "taxable_amount": "8.70",
                        "tax_amount": "1.30",
                        "category": "S",
                        "percent": "15",
                    }
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="a" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )

        # B: Multi-rate EHF (25% + 0%) with empty lines_json and small 0% slice (|20 - 19.20| <= 1)
        #    Must HOLD when collapsing into single 25% rule!
        ehf_multi_collapse = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p5-multi-collapse",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P5-MULTI-COLLAPSE",
            issue_date=date(THIS_YEAR, 4, 11),
            due_date=date(THIS_YEAR, 4, 25),
            seller_name="Sky Leverandør AS",
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            seller_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            net_amount=Decimal("80.80"),
            vat_amount=Decimal("19.20"),
            gross_amount=Decimal("100.00"),
            lines_json="[]",
            tax_subtotals_json=json.dumps(
                [
                    {
                        "taxable_amount": "76.80",
                        "tax_amount": "19.20",
                        "category": "S",
                        "percent": "25",
                    },
                    {
                        "taxable_amount": "4.00",
                        "tax_amount": "0.00",
                        "category": "E",
                        "percent": "0",
                    },
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="b" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )

        # C: Multi-rate EHF with explicit per-line rules matching 25% -> code 1 and 0% -> code 0
        #    Must stay ELIGIBLE!
        ehf_multi_split = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p5-multi-split",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P5-MULTI-SPLIT",
            issue_date=date(THIS_YEAR, 4, 11),
            due_date=date(THIS_YEAR, 4, 25),
            seller_name="Sky Leverandør AS",
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            seller_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            net_amount=Decimal("1500.00"),
            vat_amount=Decimal("250.00"),
            gross_amount=Decimal("1750.00"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Skyabonnement",
                        "net_amount": "1000.00",
                        "vat_percent": "25",
                    },
                    {
                        "line_id": "2",
                        "description": "Fritatt gebyr",
                        "net_amount": "500.00",
                        "vat_percent": "0",
                    },
                ]
            ),
            tax_subtotals_json=json.dumps(
                [
                    {
                        "taxable_amount": "1000.00",
                        "tax_amount": "250.00",
                        "category": "S",
                        "percent": "25",
                    },
                    {
                        "taxable_amount": "500.00",
                        "tax_amount": "0.00",
                        "category": "E",
                        "percent": "0",
                    },
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="c" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )

        # D: Multi-rate EHF coded entirely with tax_code="0" (claims zero VAT) -> ELIGIBLE!
        ehf_multi_zero = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p5-multi-zero",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P5-MULTI-ZERO",
            issue_date=date(THIS_YEAR, 4, 11),
            due_date=date(THIS_YEAR, 4, 25),
            seller_name="NullFradrag AS",
            seller_peppol_id="0192:000000000",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("80.80"),
            vat_amount=Decimal("19.20"),
            gross_amount=Decimal("100.00"),
            lines_json="[]",
            tax_subtotals_json=json.dumps(
                [
                    {
                        "taxable_amount": "76.80",
                        "tax_amount": "19.20",
                        "category": "S",
                        "percent": "25",
                    },
                    {
                        "taxable_amount": "4.00",
                        "tax_amount": "0.00",
                        "category": "E",
                        "percent": "0",
                    },
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="d" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )

        # E: Negative-total EHF with negative PrepaidAmount -> MUST hold!
        ehf_neg_prepaid = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p5-neg-prepaid",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P5-NEG-PREPAID",
            issue_date=date(THIS_YEAR, 4, 12),
            due_date=date(THIS_YEAR, 4, 26),
            seller_name="Sky Leverandør AS",
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            seller_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            net_amount=Decimal("-1000.00"),
            vat_amount=Decimal("-250.00"),
            gross_amount=Decimal("-1250.00"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Kreditering",
                        "net_amount": "-1000.00",
                        "vat_percent": "25",
                    }
                ]
            ),
            ehf_xml=neg_prepaid_xml,
            ehf_sha256=hashlib.sha256(neg_prepaid_xml.encode()).hexdigest(),
            status=IncomingStatus.NY,
            received_at=now,
        )

        db.add_all(
            [ehf_small_15, ehf_multi_collapse, ehf_multi_split, ehf_multi_zero, ehf_neg_prepaid]
        )
        await db.flush()

        preview = await autopost_eval.preview_incoming_batch(
            db, storage=None, company=company, source_kind=AutopostSourceKind.EHF
        )
        by_inv = {item.invoice_number: item for item in preview.items}

        assert by_inv["P5-SMALL-15"].eligible is False
        assert any("Mva-satsen på fakturaen" in r for r in by_inv["P5-SMALL-15"].hold_reasons)

        assert by_inv["P5-MULTI-COLLAPSE"].eligible is False
        assert any("flere mva-satser" in r for r in by_inv["P5-MULTI-COLLAPSE"].hold_reasons)

        assert by_inv["P5-MULTI-SPLIT"].eligible is True
        assert by_inv["P5-MULTI-ZERO"].eligible is True

        assert by_inv["P5-NEG-PREPAID"].eligible is False
        assert any("forhåndsbetalt beløp" in r for r in by_inv["P5-NEG-PREPAID"].hold_reasons)

    in_app(client, _run)


# ======================================================================================
# 4. Autopost mail PDF: rate without VAT amount, net/gross mismatch, currency & NUL/Bidi
# ======================================================================================


def test_autopost_mail_pdf_vat_verification_currency_case_and_control_sanitisation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PDF rate-only without VAT amount and net!=gross-vat hold; currency & control chars clean."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        storage = _MemoryStorage()
        await autopost_rules.update_settings(
            db,
            company=company,
            user_id=None,
            enabled=True,
            require_supplier_rule=True,
            require_vat_registered_supplier=False,
            book_as_supplier_invoice=True,
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="PdfTest AS",
            account_number="6810",
            tax_code="1",
        )
        settings = await autopost_rules.get_settings(db, company=company)
        rules = await autopost_rules.list_rules(db, company=company, active_only=True)
        (
            valid_accounts,
            valid_tax_codes,
            active_dim_ids,
        ) = await autopost_gates._load_valid_purchase_accounts_and_tax(db, company)

        key = await storage.save(
            content=_MINIMAL_PDF, filename="pdf.pdf", content_type="application/pdf"
        )
        mail_doc = IncomingMailDocument(
            company_id=company.id,
            source_kind=MailDocumentSource.OPPLASTING.value,
            message_id="upload:p5-pdf",
            attachment_index=0,
            sender_email="eier@firma.no",
            envelope_from="eier@firma.no",
            recipient_address="test@myntos.no",
            subject="",
            filename="pdf.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256="9" * 64,
            storage_key=key,
            status=MailDocumentStatus.NY,
            received_at=utc_now(),
        )
        db.add(mail_doc)
        await db.flush()

        async def _fake_extract(_raw: bytes, **kwargs: Any) -> bilag_text.ExtractedText:
            return bilag_text.ExtractedText(text="PdfTest AS Faktura", page_count=1, title="")

        monkeypatch.setattr(bilag_text, "extract_text_isolated", _fake_extract)

        async def _eval_with(reading: ext.MailPdfReading) -> Any:
            monkeypatch.setattr(ext, "interpret_mail_pdf", lambda *_a, **_kw: reading)
            return await autopost_eval._evaluate_mail_document(
                db,
                storage,
                company=company,
                settings=settings,
                rules=rules,
                valid_accounts=valid_accounts,
                valid_tax_codes=valid_tax_codes,
                active_dim_ids=active_dim_ids,
                mail_doc=mail_doc,
                member_emails=frozenset(),
                allowed_senders=[],
            )

        # A: net=1200, gross=1250 (implied VAT 50 kr), vat_amount=None, vat_rate=0.25 -> HOLD!
        ev_partial = await _eval_with(
            ext.MailPdfReading(
                seller_name="PdfTest AS",
                gross_amount=Decimal("1250.00"),
                net_amount=Decimal("1200.00"),
                vat_amount=None,
                vat_rate=Decimal("0.25"),
                invoice_date=date(THIS_YEAR, 4, 15),
                invoice_number="P5-PDF-1",
            )
        )
        assert ev_partial.eligible is False
        assert any("Mva-beløpet på fakturaen" in r for r in ev_partial.hold_reasons)

        # B: gross=1250, net=None, vat_amount=None, vat_rate=0.25 -> HOLD (§ 8-1)!
        ev_rate_only = await _eval_with(
            ext.MailPdfReading(
                seller_name="PdfTest AS",
                gross_amount=Decimal("1250.00"),
                net_amount=None,
                vat_amount=None,
                vat_rate=Decimal("0.25"),
                invoice_date=date(THIS_YEAR, 4, 15),
                invoice_number="P5-PDF-2",
            )
        )
        assert ev_rate_only.eligible is False
        assert any("kunne ikke bekreftes" in r for r in ev_rate_only.hold_reasons)

        # C: net > gross (1500 > 1250), vat_amount=None -> HOLD!
        ev_net_gt = await _eval_with(
            ext.MailPdfReading(
                seller_name="PdfTest AS",
                gross_amount=Decimal("1250.00"),
                net_amount=Decimal("1500.00"),
                vat_amount=None,
                vat_rate=Decimal("0.25"),
                invoice_date=date(THIS_YEAR, 4, 15),
                invoice_number="P5-PDF-3",
            )
        )
        assert ev_net_gt.eligible is False
        assert any("Nettobeløpet" in r for r in ev_net_gt.hold_reasons)

        # D: Lowercase " eur " currency -> normalized & HELD as foreign currency!
        ev_eur = await _eval_with(
            ext.MailPdfReading(
                seller_name="PdfTest AS",
                currency_code=" eur ",
                gross_amount=Decimal("1250.00"),
                net_amount=Decimal("1000.00"),
                vat_amount=Decimal("250.00"),
                vat_rate=Decimal("0.25"),
                invoice_date=date(THIS_YEAR, 4, 15),
                invoice_number="P5-PDF-4",
            )
        )
        assert ev_eur.currency == "EUR"
        assert ev_eur.eligible is False

        # E: Consistent net=1000, gross=1250, lowercase "nok", + NUL/Bidi in PDF strings
        #    -> ELIGIBLE, currency normalized to "NOK", and all strings sanitized!
        ev_ok = await _eval_with(
            ext.MailPdfReading(
                seller_name="PdfTest\x00 \u202eAS",
                currency_code=" nok ",
                gross_amount=Decimal("1250.00"),
                net_amount=Decimal("1000.00"),
                vat_amount=None,
                vat_rate=Decimal("0.25"),
                invoice_date=date(THIS_YEAR, 4, 15),
                invoice_number="P5-\x00PDF-\u202e5",
                item_text="Lisens\x00 \u202eapril",
            )
        )
        assert ev_ok.eligible is True
        assert ev_ok.currency == "NOK"
        assert "\x00" not in ev_ok.supplier_name
        assert "\u202e" not in ev_ok.supplier_name
        assert ev_ok.invoice_number == "P5-PDF-5"
        assert "\x00" not in ev_ok.lines[0].description
        assert "\u202e" not in ev_ok.lines[0].description

        # Verify posting through autopost works cleanly with sanitized descriptions
        await db.commit()
        run_res = await autopost_posting.run_autopost_batch(
            db,
            storage,
            company=company,
            user_id=None,
            source_kind=AutopostSourceKind.EPOST,
            mail_ids=[mail_doc.id],
            commit=True,
        )
        assert run_res.booked_count == 1
        assert "\x00" not in run_res.entries[0].supplier_name

    in_app(client, _run)


# ======================================================================================
# 5. Composite Mottatt booking: on-demand NS 4102 account seeding + NUL/Bidi sanitisation
# ======================================================================================


def test_mottak_composite_booking_seeds_known_accounts_and_sanitises_line_descriptions(
    client: TestClient,
) -> None:
    """Composite cashflow, AP, and private-outlay bookings seed KNOWN_ACCOUNTS & strip NUL/Bidi."""
    cid: int = signed_in_company(client)["id"]

    # Create a supplier party for the AP composite booking case
    party_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Verksted AS"},
    )
    assert party_resp.status_code == 201, party_resp.text
    supplier_id = int(party_resp.json()["id"])

    # 1) Paid composite booking rejects NUL bytes at schema validation (422) and strips Bidi
    #    controls while seeding on-demand standard NS 4102 account 6600.
    mail_1 = _upload_mail(client, cid, "comp-cf.pdf")
    r_nul = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_1}/bokfor",
        json={
            "occurred_on": _BOOK_DATE,
            "description": "Service og rekvisita",
            "lines": [
                {
                    "type_code": "annen_kostnad",
                    "account_number": "6600",
                    "gross_amount": "1000.00",
                    "tax_code": "1",
                    "description": "Reparasjon\x00 utstyr",
                },
                {
                    "type_code": "kontorrekvisita",
                    "gross_amount": "250.00",
                    "tax_code": "1",
                },
            ],
        },
    )
    assert r_nul.status_code == 422, r_nul.text

    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_1}/bokfor",
        json={
            "occurred_on": _BOOK_DATE,
            "description": "Service og rekvisita",
            "lines": [
                {
                    "type_code": "annen_kostnad",
                    "account_number": "6600",
                    "gross_amount": "1000.00",
                    "tax_code": "1",
                    "description": "Reparasjon \u202eutstyr",
                },
                {
                    "type_code": "kontorrekvisita",
                    "gross_amount": "250.00",
                    "tax_code": "1",
                    "description": "\u202e",
                },
            ],
        },
    )
    assert r1.status_code == 201, r1.text
    v1_id = r1.json()["voucher_id"]

    # 2) Unpaid AP composite booking using on-demand account 6620 + Bidi chars in line/invoice_no
    mail_2 = _upload_mail(client, cid, "comp-ap.pdf")
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_2}/bokfor",
        json={
            "occurred_on": _BOOK_DATE,
            "as_supplier_invoice": True,
            "party_id": supplier_id,
            "invoice_number": "INV-\u202e6620",
            "description": "Leverandør sammensatt",
            "lines": [
                {
                    "type_code": "annen_kostnad",
                    "account_number": "6620",
                    "gross_amount": "625.00",
                    "tax_code": "1",
                    "description": "Utstyr\u202e vedlikehold",
                },
                {
                    "type_code": "datakostnad",
                    "gross_amount": "125.00",
                    "tax_code": "1",
                },
            ],
        },
    )
    assert r2.status_code == 201, r2.text
    v2_id = r2.json()["voucher_id"]

    # 3) Private-outlay composite booking using on-demand account 6720 + Bidi chars in line desc
    mail_3 = _upload_mail(client, cid, "comp-priv.pdf")
    r3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_3}/bokfor",
        json={
            "occurred_on": _BOOK_DATE,
            "paid_privately": True,
            "paid_by_role": "ansatt",
            "description": "Privat utlegg verksted",
            "lines": [
                {
                    "type_code": "annen_kostnad",
                    "account_number": "6720",
                    "gross_amount": "500.00",
                    "tax_code": "1",
                    "description": "Annet \u202evedlikehold",
                },
                {
                    "type_code": "kontorrekvisita",
                    "gross_amount": "125.00",
                    "tax_code": "1",
                },
            ],
        },
    )
    assert r3.status_code == 201, r3.text
    v3_id = r3.json()["voucher_id"]

    # Verify all three vouchers landed on the on-demand accounts with zero NUL/Bidi characters
    bilag = client.get(f"/api/v1/companies/{cid}/bilag", params={"aar": THIS_YEAR}).json()[
        "vouchers"
    ]
    by_id = {v["id"]: v for v in bilag}
    for vid, expected_acc in ((v1_id, "6600"), (v2_id, "6620"), (v3_id, "6720")):
        voucher = by_id[vid]
        acc_nos = {str(ln["account_number"]) for ln in voucher["lines"]}
        assert expected_acc in acc_nos
        assert "\x00" not in voucher["description"]
        assert "\u202e" not in voucher["description"]
        for ln in voucher["lines"]:
            assert "\x00" not in ln["description"]
            assert "\u202e" not in ln["description"]
