"""Pass 3 security, HTML extractor, VAT compliance & spam-rescue tests for ``be-mottak``."""

from __future__ import annotations

import json
import time
from datetime import date
from decimal import Decimal
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.ledger.models import Company
from myntos.domain.mottak import email_pdf
from myntos.domain.mottak import ingest as mottak_ingest
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.autopost import evaluation as autopost_eval
from myntos.domain.mottak.autopost import gates as autopost_gates
from myntos.domain.mottak.autopost import parsing as autopost_parsing
from myntos.domain.mottak.autopost import rules as autopost_rules
from myntos.domain.mottak.autopost.types import IncomingLineForCoding
from myntos.domain.mottak.autopost_models import AutopostSourceKind
from myntos.domain.mottak.errors import InvalidInboundEmailError
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.storage.base import ObjectNotFoundError
from tests.test_faktura_api import CUSTOMER_ORGNR, THIS_YEAR, signed_in_company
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
        key = f"audit-mottak-p3/{self._seq}/{filename}"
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


def _raw_email(
    *,
    from_header: str,
    subject: str = "Kvittering",
    body_text: str = "Kvittering på 1 250,00 kr for tjenester.",
    auth_header: str | None = None,
    message_id: str = "<p3-1@example.no>",
    pdf_bytes: bytes | None = None,
) -> bytes:
    msg = EmailMessage()
    msg["From"] = from_header
    msg["To"] = "test@myntos.no"
    msg["Subject"] = subject
    msg["Message-ID"] = message_id
    if auth_header:
        msg["Authentication-Results"] = auth_header
    msg.set_content(body_text)
    if pdf_bytes is not None:
        msg.add_attachment(pdf_bytes, maintype="application", subtype="pdf", filename="faktura.pdf")
    return msg.as_bytes()


# ======================================================================================
# 1. HTML extractor: O(N) deep benign tags + overflow/inline hidden bypass + HTML5 tables
# ======================================================================================


def test_html_extractor_deep_benign_spans_preserves_text_and_blocks_hidden_bypasses() -> None:
    """40,000 unclosed benign spans preserve text in O(N), while deep/inline bypasses fail."""
    # 1) Cross-part regression: 40,000 unclosed benign <span> tags keep trailing text in O(N).
    evil = "<span>" * 40_000 + "Slutttekst"
    t0 = time.monotonic()
    out = email_pdf.extract_readable_body_text(body_html=evil, body_text=None)
    assert "Slutttekst" in out
    assert time.monotonic() - t0 < 1.5

    # 2) Overflow stray-endtag bypass: stray </span> past depth 512 must NEVER clear suppression.
    deep_stray = (
        "<p>Synlig topp</p>"
        + ("<div>" * 512)
        + '<div style="display:none"></span>OVERFLOW STRAY INJECTION</div>'
        + ("</div>" * 512)
    )
    out_deep = email_pdf.extract_readable_body_text(body_html=deep_stray, body_text=None)
    assert "Synlig topp" in out_deep
    assert "OVERFLOW STRAY INJECTION" not in out_deep

    # 3) Inline tag outside hidden block must NEVER unwind <div style="display:none">.
    inline_escape = (
        '<span><div style="display:none"></span>INLINE ESCAPE INJECTION</div>'
        "<p>Synlig beløp: 750,00 kr</p>"
    )
    out_inline = email_pdf.extract_readable_body_text(body_html=inline_escape, body_text=None)
    assert "INLINE ESCAPE INJECTION" not in out_inline
    assert "Synlig beløp: 750,00 kr" in out_inline

    # 4) Outer non-skip closing tag must NEVER exit a <style>/<script> skip block.
    skip_escape = (
        "<div><style></div>body{color:red}SKIP ESCAPE 999 kr</style><p>Ekte beløp: 100,00 kr</p>"
    )
    out_skip = email_pdf.extract_readable_body_text(body_html=skip_escape, body_text=None)
    assert "SKIP ESCAPE" not in out_skip
    assert "Ekte beløp: 100,00 kr" in out_skip


def test_html_extractor_handles_unclosed_html5_table_cells_rows_and_hidden_cells() -> None:
    """Optional HTML5 </td>/</tr> omissions and unclosed hidden cells never wipe receipts."""
    html5_table = (
        "<table>"
        "<tr><th>Vare<th>Pris"
        "<tr><td>Kaffe<td>50,00 kr"
        "<tr><td>Totalt<td>50,00 kr"
        "</table>"
        "<p>Fakturanummer: 12345</p>"
    )
    extracted = email_pdf.extract_readable_body_text(body_html=html5_table, body_text=None)
    assert "Vare | Pris" in extracted
    assert "Kaffe | 50,00 kr" in extracted
    assert "Totalt | 50,00 kr" in extracted
    assert "Fakturanummer: 12345" in extracted

    # PDF rendering succeeds cleanly on the same HTML5 markup.
    pdf_bytes = email_pdf.render_email_body_pdf(
        sender_email="kvittering@kafe.example",
        sender_name="Kafe AS",
        envelope_from="kvittering@kafe.example",
        reply_to=None,
        recipient_address="test@myntos.no",
        subject="Kvittering 12345",
        sent_at=utc_now(),
        received_at=utc_now(),
        spf_result="pass",
        dkim_result="pass",
        dmarc_result="pass",
        raw_sha256="a" * 64,
        body_text=None,
        body_html=html5_table,
    )
    assert pdf_bytes.startswith(b"%PDF-")

    # Unclosed hidden <td> inside a visible <tr> must close the row cleanly on </tr>.
    hidden_cell_html = (
        "<table>"
        '<tr><td>Synlig vare</td><td style="display:none">Skjult tekst</tr>'
        "<tr><td>Neste linje</td><td>200,00 kr</td></tr>"
        "</table>"
    )
    extracted_hidden = email_pdf.extract_readable_body_text(
        body_html=hidden_cell_html, body_text=None
    )
    assert "Skjult tekst" not in extracted_hidden
    assert "Synlig vare" in extracted_hidden
    assert "Neste linje | 200,00 kr" in extracted_hidden


# ======================================================================================
# 2. Parser: Bidi/RLO and C1 control characters rejected in From: address
# ======================================================================================


@pytest.mark.parametrize(
    "bad_from",
    [
        "faktura@\u202eexample.no".encode(),
        "\u202efaktura@example.no".encode(),
        "faktura\x85@example.no".encode(),
        "faktura@ex\u2066ample.no".encode(),
        b"faktura@\xffexample.no",
    ],
)
def test_from_header_rejects_bidi_override_and_c1_control_chars(bad_from: bytes) -> None:
    raw = (
        b"From: " + bad_from + b"\r\n"
        b"To: test@myntos.no\r\n"
        b"Subject: Faktura\r\n"
        b"Message-ID: <bidi-test@example.no>\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"Faktura p\xc3\xa5 1 000,00 kr.\r\n"
    )
    with pytest.raises(InvalidInboundEmailError):
        email_parser.parse_inbound_email(raw, envelope_from="sender@example.no")


def test_from_header_raw_utf8_and_invalid_bytes_in_display_name_produce_valid_utf8() -> None:
    """Raw UTF-8 / malformed bytes in From display_name never leak lone surrogates to PostgreSQL."""
    raw_norwegian = (
        "From: Øyvind Ås <oyvind@example.no>\r\n"
        "To: test@myntos.no\r\n"
        "Subject: Kvittering\r\n"
        "Message-ID: <utf8-name@example.no>\r\n"
        "\r\n"
        "Kvittering 500,00 kr.\r\n"
    ).encode()
    parsed = email_parser.parse_inbound_email(raw_norwegian, envelope_from="oyvind@example.no")
    assert parsed.sender_name == "Øyvind Ås"
    assert parsed.sender_email == "oyvind@example.no"
    # Must encode cleanly as UTF-8 (no surrogateescape lone surrogates).
    parsed.sender_name.encode("utf-8")
    parsed.sender_email.encode("utf-8")

    raw_corrupt_name = (
        b"From: Bad\xffName <faktura@example.no>\r\n"
        b"To: test@myntos.no\r\n"
        b"Subject: Kvittering\r\n"
        b"Message-ID: <bad-name@example.no>\r\n"
        b"\r\n"
        b"Kvittering 500,00 kr.\r\n"
    )
    parsed_bad = email_parser.parse_inbound_email(
        raw_corrupt_name, envelope_from="faktura@example.no"
    )
    assert parsed_bad.sender_name is not None
    parsed_bad.sender_name.encode("utf-8")
    parsed_bad.sender_email.encode("utf-8")


# ======================================================================================
# 3. Autopost: document-level VAT, negative EHF lines, vat_percent, and reverse-charge
# ======================================================================================


def test_autopost_ehf_holds_document_level_vat_mismatch_and_negative_lines(
    client: TestClient,
) -> None:
    """Document-level VAT-free fees and mixed-rate negative lines must not over-claim VAT."""
    cid: int = signed_in_company(client)["id"]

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
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_orgnr=CUSTOMER_ORGNR,
            account_number="6810",
            tax_code="1",
        )
        now = utc_now()

        # Case A: Line 1 is 1000 + 250 VAT (25%), plus a 50 kr VAT-free document fee
        # -> doc_gross = 1300, doc_vat = 250. Collapsing to 1300 @ 25% would claim 260 kr!
        ehf_fee = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p3-fee-1",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P3-FEE-1",
            issue_date=date(THIS_YEAR, 4, 10),
            due_date=date(THIS_YEAR, 4, 24),
            seller_name="Sky Leverandør AS",
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            seller_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            net_amount=Decimal("1050.00"),
            vat_amount=Decimal("250.00"),
            gross_amount=Decimal("1300.00"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Skyabonnement",
                        "net_amount": "1000.00",
                        "vat_percent": "25",
                    }
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="a" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        # Case B: Uniform 25% invoice with 10% document discount -> doc_gross = 1125,
        # doc_vat = 225. Collapsing to 1125 @ 25% gives exact 225 kr -> MUST still pass!
        ehf_discount = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p3-disc-1",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P3-DISC-1",
            issue_date=date(THIS_YEAR, 4, 11),
            due_date=date(THIS_YEAR, 4, 25),
            seller_name="Sky Leverandør AS",
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            seller_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            net_amount=Decimal("900.00"),
            vat_amount=Decimal("225.00"),
            gross_amount=Decimal("1125.00"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Skyabonnement",
                        "net_amount": "1000.00",
                        "vat_percent": "25",
                    }
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="a" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        # Case C: Mixed-rate negative credit line (+1000 @ 25%, -250 @ 0%) -> doc_gross=1000,
        # doc_vat=250. Must report lines_match_total=False AND be held for manual review.
        ehf_neg = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p3-neg-1",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P3-NEG-1",
            issue_date=date(THIS_YEAR, 4, 12),
            due_date=date(THIS_YEAR, 4, 26),
            seller_name="Sky Leverandør AS",
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            seller_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            net_amount=Decimal("750.00"),
            vat_amount=Decimal("250.00"),
            gross_amount=Decimal("1000.00"),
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
                        "description": "Mva-fri kreditering",
                        "net_amount": "-250.00",
                        "vat_percent": "0",
                    },
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="a" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        # Case D: Small 15%-VAT line (4.00 net + 0.60 VAT = 4.60 gross) under 1 kr rounding
        # tolerance must still be held by vat_percent mismatch against 25% rule.
        ehf_small_15 = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p3-small-15",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P3-SMALL-15",
            issue_date=date(THIS_YEAR, 4, 13),
            due_date=date(THIS_YEAR, 4, 27),
            seller_name="Sky Leverandør AS",
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            seller_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            net_amount=Decimal("4.00"),
            vat_amount=Decimal("0.60"),
            gross_amount=Decimal("4.60"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Kaffe",
                        "net_amount": "4.00",
                        "vat_percent": "15",
                    }
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="a" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        db.add_all([ehf_fee, ehf_discount, ehf_neg, ehf_small_15])
        await db.flush()

        # Verify _parse_ehf_lines flags negative lines as not matching total even if sum matches.
        ehf_neg_offset = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p3-neg-offset",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P3-NEG-OFF",
            issue_date=date(THIS_YEAR, 4, 12),
            due_date=date(THIS_YEAR, 4, 26),
            seller_name="Sky Leverandør AS",
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            seller_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("250.00"),
            gross_amount=Decimal("1250.00"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "A",
                        "net_amount": "1000.00",
                        "vat_percent": "25",
                    },
                    {
                        "line_id": "2",
                        "description": "B",
                        "net_amount": "-200.00",
                        "vat_percent": "25",
                    },
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="a" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        _, neg_matches = autopost_parsing._parse_ehf_lines(ehf_neg_offset)
        assert neg_matches is False

        preview = await autopost_eval.preview_incoming_batch(
            db, storage=None, company=company, source_kind=AutopostSourceKind.EHF
        )
        by_inv = {item.invoice_number: item for item in preview.items}

        assert by_inv["P3-FEE-1"].eligible is False
        assert any("Samlet mva-beløp" in r for r in by_inv["P3-FEE-1"].hold_reasons)

        assert by_inv["P3-DISC-1"].eligible is True

        assert by_inv["P3-NEG-1"].eligible is False
        assert any("Samlet mva-beløp" in r for r in by_inv["P3-NEG-1"].hold_reasons)

        assert by_inv["P3-SMALL-15"].eligible is False
        assert any("Mva-satsen på fakturaen" in r for r in by_inv["P3-SMALL-15"].hold_reasons)

    in_app(client, _run)


def test_autopost_holds_vat_rate_without_amount_and_blocks_reverse_charge_with_printed_vat(
    client: TestClient,
) -> None:
    """Rate-only mismatches and reverse-charge rules on VAT-bearing invoices are held/rejected."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.ki_enabled = True
        settings = await autopost_rules.update_settings(
            db,
            company=company,
            user_id=None,
            enabled=True,
            require_supplier_rule=True,
            require_vat_registered_supplier=False,
            book_as_supplier_invoice=True,
        )
        rule_25 = await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="RateOnly",
            account_number="6810",
            tax_code="1",
        )
        rule_rc = await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="ForeignCloud",
            account_number="6810",
            tax_code="86",
        )
        (
            valid_accounts,
            valid_tax_codes,
            active_dim_ids,
        ) = await autopost_gates._load_valid_purchase_accounts_and_tax(db, company)

        # 1) PDF invoice with reading.vat_rate = 15% and reading.vat_amount = None
        # (so verify_printed_vat=False) must still be held against a 25% rule!
        eval_rate_only = await autopost_eval._evaluate_parsed_invoice(
            db,
            company=company,
            settings=settings,
            rules=[rule_25],
            valid_accounts=valid_accounts,
            valid_tax_codes=valid_tax_codes,
            active_dim_ids=active_dim_ids,
            source_kind=AutopostSourceKind.EPOST,
            source_id=101,
            invoice_number="RO-1",
            invoice_date=date(THIS_YEAR, 4, 10),
            due_date=date(THIS_YEAR, 4, 24),
            supplier_name="RateOnly AS",
            supplier_orgnr=None,
            currency="NOK",
            amount_nok=Decimal("575.00"),
            is_credit_note=False,
            lines=[
                IncomingLineForCoding(
                    line_id="1",
                    description="Matlevering",
                    net_amount=Decimal("575.00"),
                    vat_amount=Decimal("0.00"),
                    gross_amount=Decimal("575.00"),
                    vat_percent=Decimal("15.00"),
                )
            ],
            lines_match_total=True,
            verify_printed_vat=False,
        )
        assert eval_rate_only.eligible is False
        assert any("Mva-satsen på fakturaen" in r for r in eval_rate_only.hold_reasons)

        # 2) Reverse-charge rule (code 86) must hold when the invoice already prints 25% VAT.
        eval_rc_with_vat = await autopost_eval._evaluate_parsed_invoice(
            db,
            company=company,
            settings=settings,
            rules=[rule_rc],
            valid_accounts=valid_accounts,
            valid_tax_codes=valid_tax_codes,
            active_dim_ids=active_dim_ids,
            source_kind=AutopostSourceKind.EHF,
            source_id=102,
            invoice_number="RC-VAT-1",
            invoice_date=date(THIS_YEAR, 4, 10),
            due_date=date(THIS_YEAR, 4, 24),
            supplier_name="ForeignCloud VOEC",
            supplier_orgnr=None,
            currency="NOK",
            amount_nok=Decimal("1250.00"),
            is_credit_note=False,
            lines=[
                IncomingLineForCoding(
                    line_id="1",
                    description="Hosting",
                    net_amount=Decimal("1000.00"),
                    vat_amount=Decimal("250.00"),
                    gross_amount=Decimal("1250.00"),
                    vat_percent=Decimal("25.00"),
                )
            ],
            lines_match_total=True,
            verify_printed_vat=True,
            doc_vat_amount=Decimal("250.00"),
        )
        assert eval_rc_with_vat.eligible is False
        assert any("omvendt avgiftsplikt" in r for r in eval_rc_with_vat.hold_reasons)

        # 3) Reverse-charge rule (code 86) STILL passes cleanly when printed VAT is 0%.
        eval_rc_zero_vat = await autopost_eval._evaluate_parsed_invoice(
            db,
            company=company,
            settings=settings,
            rules=[rule_rc],
            valid_accounts=valid_accounts,
            valid_tax_codes=valid_tax_codes,
            active_dim_ids=active_dim_ids,
            source_kind=AutopostSourceKind.EHF,
            source_id=103,
            invoice_number="RC-ZERO-1",
            invoice_date=date(THIS_YEAR, 4, 10),
            due_date=date(THIS_YEAR, 4, 24),
            supplier_name="ForeignCloud Inc",
            supplier_orgnr=None,
            currency="NOK",
            amount_nok=Decimal("1000.00"),
            is_credit_note=False,
            lines=[
                IncomingLineForCoding(
                    line_id="1",
                    description="Hosting",
                    net_amount=Decimal("1000.00"),
                    vat_amount=Decimal("0.00"),
                    gross_amount=Decimal("1000.00"),
                    vat_percent=Decimal("0.00"),
                )
            ],
            lines_match_total=True,
            verify_printed_vat=True,
            doc_vat_amount=Decimal("0.00"),
        )
        assert eval_rc_zero_vat.eligible is True

        # 4) KI fallback must reject reverse-charge code 86 on a 25%-VAT line.
        async def _fake_ki(_system: str, _prompt: str) -> str:
            return json.dumps(
                {
                    "account_number": "6810",
                    "tax_code": "86",
                    "confidence": 0.96,
                    "reason": "Cloud service",
                }
            )

        ki_proposal = await autopost_parsing._ki_suggest_line(
            db,
            company=company,
            supplier_name="ForeignCloud VOEC",
            supplier_orgnr=None,
            line=IncomingLineForCoding(
                line_id="1",
                description="Hosting",
                net_amount=Decimal("1000.00"),
                vat_amount=Decimal("250.00"),
                gross_amount=Decimal("1250.00"),
                vat_percent=Decimal("25.00"),
            ),
            valid_accounts=valid_accounts,
            valid_tax_codes=valid_tax_codes,
            invoice_date=date(THIS_YEAR, 4, 10),
            ki_ask_fn=_fake_ki,
        )
        assert ki_proposal is None

    in_app(client, _run)


# ======================================================================================
# 4. Rescued Søppelpost populates deterministic hints & detects invoice-number duplicates
# ======================================================================================


def test_rescued_spam_populates_hints_and_flags_invoice_number_duplicate(
    client: TestClient,
) -> None:
    """Rescuing spam via reopen or sender approval populates hints and runs duplicate checks."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        inbox = await mottak_service.ensure_inbox_address(db, company=company)
        local_part = inbox.local_part
        storage = _MemoryStorage()

        # 1) Seed an existing Mottatt invoice from Nordic Cloud AS with invoice INV-8842.
        existing_docs = await mottak_service.upload_mail_documents(
            db,
            storage,
            company=company,
            files=[("Nordic_Cloud_AS_faktura.pdf", _MINIMAL_PDF)],
            uploader_email="owner@example.no",
            uploader_name="Owner",
            domain="myntos.no",
            note=(
                f"Selger: Nordic Cloud AS Fakturanummer: INV-8842 "
                f"Fakturadato: 05.04.{THIS_YEAR} Totalt å betale: 1 250,00 kr"
            ),
        )
        existing_doc = existing_docs[0]
        assert existing_doc.hint_invoice_number == "INV-8842"
        existing_doc.hint_vendor = "Nordic Cloud AS"
        await db.flush()

        # 2) Ingest two unapproved authenticated HTML/text receipts into Søppelpost.
        body_1 = (
            "Selger: Nordic Cloud AS\n"
            "Fakturanummer: INV-8842\n"
            f"Fakturadato: 05.04.{THIS_YEAR}\n"
            "KID: 1234567890\n"
            "Totalt å betale: 1 250,00 kr\n"
        )
        raw_1 = _raw_email(
            from_header="Nordic Cloud AS <billing@nordiccloud.example>",
            subject="Kvittering INV-8842",
            body_text=body_1,
            auth_header=(
                "mx.cloudflare.net; spf=pass smtp.mailfrom=billing@nordiccloud.example; dmarc=pass"
            ),
            message_id="<spam-rescue-1@nordiccloud.example>",
        )
        res_1 = await mottak_ingest.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw_1,
            envelope_from="billing@nordiccloud.example",
            envelope_to=f"{local_part}@myntos.no",
            domain="myntos.no",
            max_per_hour=50,
        )
        assert res_1.outcome == "accepted" and res_1.reason == "quarantined_as_spam"

        body_2 = (
            "Selger: Nordic Cloud AS\n"
            "Fakturanummer: INV-9901\n"
            f"Fakturadato: 06.04.{THIS_YEAR}\n"
            "KID: 9876543210\n"
            "Totalt å betale: 2 500,00 kr\n"
        )
        raw_2 = _raw_email(
            from_header="Nordic Cloud AS <billing@nordiccloud.example>",
            subject="Kvittering INV-9901",
            body_text=body_2,
            auth_header=(
                "mx.cloudflare.net; spf=pass smtp.mailfrom=billing@nordiccloud.example; dmarc=pass"
            ),
            message_id="<spam-rescue-2@nordiccloud.example>",
        )
        res_2 = await mottak_ingest.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw_2,
            envelope_from="billing@nordiccloud.example",
            envelope_to=f"{local_part}@myntos.no",
            domain="myntos.no",
            max_per_hour=50,
        )
        assert res_2.outcome == "accepted" and res_2.reason == "quarantined_as_spam"

        spam_1 = await db.scalar(
            select(IncomingMailDocument).where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.message_id == "<spam-rescue-1@nordiccloud.example>",
            )
        )
        spam_2 = await db.scalar(
            select(IncomingMailDocument).where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.message_id == "<spam-rescue-2@nordiccloud.example>",
            )
        )
        assert spam_1 is not None and spam_2 is not None
        # Still NULL while quarantined in Søppelpost (zero subprocess work on spam).
        assert spam_1.hint_gross_amount is None
        assert spam_2.hint_gross_amount is None

        # 3) Path A: manual reopen populates hints AND detects invoice-number duplicate!
        reopened = await mottak_service.reopen_mail_document(db, company=company, mail_id=spam_1.id)
        assert reopened.status is MailDocumentStatus.NY
        assert reopened.hint_gross_amount == Decimal("1250.00")
        assert reopened.hint_date == date(THIS_YEAR, 4, 5)
        assert reopened.hint_vendor == "Nordic Cloud AS"
        assert reopened.hint_invoice_number == "INV-8842"
        assert reopened.hint_kid == "1234567890"
        assert reopened.possible_duplicate_reason == "same_invoice_number"
        assert reopened.possible_duplicate_of_mail_id == existing_doc.id

        # 4) Path B: approving sender rescues spam_2 and populates all deterministic hints!
        added = await mottak_service.add_allowed_sender(
            db,
            company=company,
            sender="billing@nordiccloud.example",
            move_spam_to_inbox=True,
        )
        assert added.rescued_from_spam == 1
        refreshed_2 = await mottak_service.get_mail_document(db, company=company, mail_id=spam_2.id)
        assert refreshed_2.status is MailDocumentStatus.NY
        assert refreshed_2.hint_gross_amount == Decimal("2500.00")
        assert refreshed_2.hint_date == date(THIS_YEAR, 4, 6)
        assert refreshed_2.hint_vendor == "Nordic Cloud AS"
        assert refreshed_2.hint_invoice_number == "INV-9901"
        assert refreshed_2.hint_kid == "9876543210"
        assert refreshed_2.possible_duplicate_reason is None

    in_app(client, _run)
