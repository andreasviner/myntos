"""Pass 10 security & correctness regression tests for ``be-mottak``."""

from __future__ import annotations

import email.mime.application
import email.mime.multipart
import email.mime.text
import json
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.v1 import mottak_helpers
from myntos.core import config as core_config
from myntos.core.clock import utc_now
from myntos.domain.ledger.models import Company
from myntos.domain.mottak import address as address_rules
from myntos.domain.mottak import email_pdf, parser
from myntos.domain.mottak.autopost import parsing as autopost_parsing
from myntos.domain.mottak.autopost import posting as autopost_posting
from myntos.domain.mottak.autopost import rules as autopost_rules
from myntos.domain.mottak.autopost_models import AutopostDecision, AutopostSourceKind
from myntos.domain.mottak.errors import InvalidInboundEmailError, InvalidWebhookSignatureError
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.storage.base import ObjectNotFoundError
from tests.test_faktura_api import THIS_YEAR, signed_in_company
from tests.test_kontoplan import in_app

_MINIMAL_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class _MemoryStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.deleted: list[str] = []
        self._seq = 0

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        _ = content_type
        self._seq += 1
        key = f"audit-mottak-p10/{self._seq}/{filename}"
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


def _ehf_xml(invoice_no: str, seller: str, gross: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
         xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
         xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>{invoice_no}</cbc:ID>
  <cbc:IssueDate>{THIS_YEAR}-05-10</cbc:IssueDate>
  <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>
  <cac:AccountingSupplierParty><cac:Party><cac:PartyLegalEntity>
    <cbc:RegistrationName>{seller}</cbc:RegistrationName>
  </cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>
  <cac:LegalMonetaryTotal>
    <cbc:TaxExclusiveAmount currencyID="NOK">{gross}</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount currencyID="NOK">{gross}</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="NOK">{gross}</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
</Invoice>"""


# ======================================================================================
# 1. Oversized X-Myntos-Timestamp returns 401 instead of ValueError / HTTP 500
# ======================================================================================


def test_webhook_auth_rejects_oversized_digit_timestamp_without_500(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 5,000-digit X-Myntos-Timestamp must raise 401, not Python's int-conversion ValueError."""
    with pytest.raises(InvalidWebhookSignatureError):
        mottak_helpers.parse_webhook_auth_headers(
            timestamp_header="1" * 5000,
            signature_header="sha256=" + "a" * 64,
        )

    monkeypatch.setenv("INBOUND_EMAIL_WEBHOOK_SECRET", "pass10-webhook-secret")
    monkeypatch.setenv("INBOUND_EMAIL_DOMAIN", "myntos.no")
    core_config.get_settings.cache_clear()
    try:
        resp = client.post(
            "/api/v1/webhooks/inbound-email",
            content=b"From: a@example.no\r\n\r\nhello",
            headers={
                "X-Myntos-Timestamp": "1" * 5000,
                "X-Myntos-Signature": "sha256=" + "a" * 64,
                "X-Myntos-Envelope-To": "test@myntos.no",
                "X-Myntos-Envelope-From": "a@example.no",
            },
        )
    finally:
        core_config.get_settings.cache_clear()

    assert resp.status_code == 401
    assert resp.json()["code"] == "invalid_webhook_signature"


# ======================================================================================
# 2. CSS zero/scientific hidden-text bypasses & HTML5 scope-boundary differentials
# ======================================================================================


@pytest.mark.parametrize(
    "hidden_html",
    [
        '<div style="font-size: 00px">SECRET_PROMPT_INJECTION</div>',
        '<div style="font-size: 00.00px">SECRET_PROMPT_INJECTION</div>',
        '<div style="font-size: 0e0px">SECRET_PROMPT_INJECTION</div>',
        '<div style="font-size: 0.0e+5em">SECRET_PROMPT_INJECTION</div>',
        '<div style="opacity: 00">SECRET_PROMPT_INJECTION</div>',
        '<div style="opacity: 00%">SECRET_PROMPT_INJECTION</div>',
        '<div style="opacity: 0e0">SECRET_PROMPT_INJECTION</div>',
        '<div style="opacity: 0.0e-3">SECRET_PROMPT_INJECTION</div>',
        '<div style="opacity: -1e-5">SECRET_PROMPT_INJECTION</div>',
        '<div style="max-height: 00px">SECRET_PROMPT_INJECTION</div>',
        '<div style="max-height: 0e2px">SECRET_PROMPT_INJECTION</div>',
        '<div style="overflow: hidden; height: 00px">SECRET_PROMPT_INJECTION</div>',
        '<div style="overflow: hidden; height: 0e0px">SECRET_PROMPT_INJECTION</div>',
        '<div style="overflow-x: clip; width: 00px">SECRET_PROMPT_INJECTION</div>',
        '<div style="overflow-x: hidden; width: 0e1rem">SECRET_PROMPT_INJECTION</div>',
        (
            '<div style="display:none"><select><option></div>'
            "SECRET_PROMPT_INJECTION</option></select></div>"
        ),
        (
            '<div style="display:none"><select><optgroup><option></div>'
            "SECRET_PROMPT_INJECTION</option></optgroup></select></div>"
        ),
        '<p style="display:none"><button></p>SECRET_PROMPT_INJECTION</button></p>',
        '<ul><li style="display:none"><ul></li>SECRET_PROMPT_INJECTION</ul></li></ul>',
        '<ol><li style="display:none"><ol></li>SECRET_PROMPT_INJECTION</ol></li></ol>',
        '<p><b style="display:none"><button></button>SECRET_PROMPT_INJECTION</b></p>',
    ],
)
def test_html_extractor_blocks_css_zero_variants_and_html5_scopes(hidden_html: str) -> None:
    """CSS multi-zero/scientific zeros and HTML5 select/button/list-item scopes fail closed."""
    html_doc = f"<html><body>{hidden_html}<p>Kvittering 250,00 kr</p></body></html>"
    extracted = email_pdf.extract_readable_body_text(body_html=html_doc, body_text=None)
    assert "SECRET_PROMPT_INJECTION" not in extracted
    assert "Kvittering 250,00 kr" in extracted


def test_html_extractor_preserves_nonzero_css_and_normal_lists_and_controls() -> None:
    """Non-zero numeric values (00.5, 001px, 0.5e0) and normal nested lists stay visible."""
    html_doc = (
        "<html><body>"
        '<div style="font-size: 001px">TinyVisible</div>'
        '<div style="opacity: 00.5">HalfVisible</div>'
        '<div style="opacity: 1e0">FullVisible</div>'
        "<ul><li>Outer<ul><li>Inner</li></ul></li><li>Second</li></ul>"
        "<p><button>Pay</button></p><p>After</p>"
        "</body></html>"
    )
    extracted = email_pdf.extract_readable_body_text(body_html=html_doc, body_text=None)
    expected_tokens = (
        "TinyVisible",
        "HalfVisible",
        "FullVisible",
        "Outer",
        "Inner",
        "Second",
        "After",
    )
    for expected in expected_tokens:
        assert expected in extracted


# ======================================================================================
# 3. RFC 5322 From: group smuggling & unsupported trailing attachments past cap
# ======================================================================================


@pytest.mark.parametrize(
    "raw_from",
    [
        b"From: Undisclosed: victim@company.no;",
        b"From: empty:;, victim@company.no",
        b"From: victim@company.no, empty:;",
    ],
)
def test_parser_rejects_rfc5322_group_syntax_in_from_header(raw_from: bytes) -> None:
    """RFC 5322 group syntax is illegal in From: and must fail closed with 422."""
    raw = raw_from + b"\r\nSubject: Test\r\n\r\nHello world receipt text 100 kr"
    with pytest.raises(InvalidInboundEmailError):
        parser.parse_inbound_email(raw, envelope_from="victim@company.no")


def test_parser_accepts_normal_from_with_comma_in_quoted_display_name() -> None:
    """Legitimate quoted display names with commas still parse cleanly."""
    raw = (
        b'From: "Nordmann, Ola" <ola@company.no>\r\n'
        b"Subject: Faktura 1\r\n"
        b"\r\nBetalt 500,00 kr for tjenester."
    )
    parsed = parser.parse_inbound_email(raw, envelope_from="ola@company.no")
    assert parsed.sender_email == "ola@company.no"
    assert parsed.sender_name == "Nordmann, Ola"


def test_parser_does_not_flag_unsupported_trailing_parts_as_dropped_over_limit() -> None:
    """An S/MIME signature or .ics after 10 PDFs is skipped, not reported as dropped-over-limit."""
    msg = email.mime.multipart.MIMEMultipart()
    msg["From"] = "faktura@leverandor.no"
    msg["Subject"] = "Ti fakturaer"
    msg.attach(email.mime.text.MIMEText("Vedlagt ti fakturaer.", "plain", "utf-8"))

    for i in range(1, parser.MAX_ATTACHMENTS_PER_EMAIL + 1):
        part = email.mime.application.MIMEApplication(_MINIMAL_PDF, _subtype="pdf")
        part.add_header("Content-Disposition", "attachment", filename=f"faktura-{i}.pdf")
        msg.attach(part)

    # Trailing unsupported S/MIME signature and calendar invite must NOT trigger
    # dropped_attachment_count or [Myntos-varsel].
    sig = email.mime.application.MIMEApplication(
        b"NOT-A-PDF-SMIME-BLOB", _subtype="pkcs7-signature"
    )
    sig.add_header("Content-Disposition", "attachment", filename="smime.p7s")
    msg.attach(sig)

    ics = email.mime.application.MIMEApplication(
        b"BEGIN:VCALENDAR\r\nEND:VCALENDAR", _subtype="octet-stream"
    )
    ics.add_header("Content-Disposition", "attachment", filename="invite.ics")
    msg.attach(ics)

    parsed_no_drop = parser.parse_inbound_email(
        msg.as_bytes(), envelope_from="faktura@leverandor.no"
    )
    assert len(parsed_no_drop.attachments) == parser.MAX_ATTACHMENTS_PER_EMAIL
    assert parsed_no_drop.skipped_attachments == 2
    assert parsed_no_drop.dropped_attachment_count == 0
    assert parsed_no_drop.dropped_attachment_names == ()

    # Adding an 11th valid PDF MUST still be counted as dropped_attachment_count == 1.
    extra_pdf = email.mime.application.MIMEApplication(_MINIMAL_PDF, _subtype="pdf")
    extra_pdf.add_header("Content-Disposition", "attachment", filename="faktura-11.pdf")
    msg.attach(extra_pdf)

    parsed_with_drop = parser.parse_inbound_email(
        msg.as_bytes(), envelope_from="faktura@leverandor.no"
    )
    assert len(parsed_with_drop.attachments) == parser.MAX_ATTACHMENTS_PER_EMAIL
    assert parsed_with_drop.dropped_attachment_count == 1
    assert parsed_with_drop.dropped_attachment_names == ("faktura-11.pdf",)
    assert parsed_with_drop.skipped_attachments == 3


# ======================================================================================
# 4. extract_local_part rejects control chars and multi-recipient smuggling
# ======================================================================================


def test_extract_local_part_rejects_control_chars_and_multiple_recipients() -> None:
    """Newline/control-char injection and multi-address strings must return None."""
    assert address_rules.extract_local_part("test\n@myntos.no", "myntos.no") is None
    assert address_rules.extract_local_part("test@myntos.no\n", "myntos.no") is None
    assert address_rules.extract_local_part("test\r\n@myntos.no", "myntos.no") is None
    assert address_rules.extract_local_part("test\x00@myntos.no", "myntos.no") is None
    assert address_rules.extract_local_part("test@myntos.no, evil@other.no", "myntos.no") is None

    # Legitimate forms remain supported.
    assert address_rules.extract_local_part("test@myntos.no", "myntos.no") == "test"
    assert address_rules.extract_local_part("test+faktura@myntos.no", "myntos.no") == "test"
    assert address_rules.extract_local_part('"Test, AS" <test@myntos.no>', "myntos.no") == "test"


# ======================================================================================
# 5. Sub-øre EHF lines in autopost do not cause preview/run divergence or InvalidAmountError
# ======================================================================================


def test_autopost_ehf_sub_ore_line_skips_zero_quantized_line_cleanly(client: TestClient) -> None:
    """A 0.004 NOK sub-øre EHF line quantizes to 0.00 and must be skipped, not fail posting."""
    company_id: int = signed_in_company(client)["id"]
    storage = _MemoryStorage()

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, company_id)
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
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="SubOre Leverandør",
            line_keyword="frakt",
            account_number="4000",
            tax_code="0",
            priority=10,
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="SubOre Leverandør",
            account_number="6800",
            tax_code="0",
            priority=100,
        )

        ehf_doc = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="pass10-sub-ore-ehf-1",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="SUBORE-1",
            issue_date=date(THIS_YEAR, 5, 10),
            due_date=date(THIS_YEAR, 5, 25),
            seller_name="SubOre Leverandør AS",
            seller_orgnr="999888777",
            seller_peppol_id="0192:999888777",
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("0.00"),
            gross_amount=Decimal("1000.00"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Kontorrekvisita",
                        "net_amount": "1000.00",
                        "vat_percent": "0",
                    },
                    {
                        "line_id": "2",
                        "description": "Frakt avrunding",
                        "net_amount": "0.004",
                        "vat_percent": "0",
                    },
                ]
            ),
            tax_subtotals_json=json.dumps([{"percent": "0"}]),
            ehf_xml=_ehf_xml("SUBORE-1", "SubOre Leverandør AS", "1000.00"),
            ehf_sha256="a" * 64,
            status=IncomingStatus.NY,
            received_at=utc_now(),
        )
        db.add(ehf_doc)
        await db.flush()

        parsed_lines, matches_total = autopost_parsing._parse_ehf_lines(ehf_doc)
        assert matches_total is True
        assert len(parsed_lines) == 1
        assert parsed_lines[0].gross_amount == Decimal("1000.00")

        neg_dropped, has_same = autopost_parsing._parse_ehf_mixed_negative_lines(ehf_doc)
        assert neg_dropped == []
        assert has_same is True

        result = await autopost_posting.run_autopost_batch(
            db,
            storage,
            company=company,
            user_id=None,
            source_kind=AutopostSourceKind.EHF,
            ehf_ids=[ehf_doc.id],
            commit=False,
        )
        assert result.booked_count == 1
        assert [e.decision for e in result.entries] == [AutopostDecision.BOKFORT.value]

    in_app(client, _run)
