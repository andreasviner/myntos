"""Pass 8 security, HTML/CSS hiding, concurrency & autopost regression tests for ``be-mottak``."""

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
from myntos.core import i18n as core_i18n
from myntos.core.clock import utc_now
from myntos.domain.bilag import text as bilag_text
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import VoucherNotFoundError
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.mottak import email_pdf, email_pdf_html, parser, trust
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.autopost import evaluation as autopost_eval
from myntos.domain.mottak.autopost import rules as autopost_rules
from myntos.domain.mottak.autopost_models import AutopostSourceKind
from myntos.domain.mottak.errors import MailDocumentInvalidError
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentSource, MailDocumentStatus
from myntos.domain.mottak.trust import SenderTrust
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.storage.base import ObjectNotFoundError
from tests.test_faktura_api import CUSTOMER_ORGNR, THIS_YEAR, signed_in_company
from tests.test_kontoplan import in_app

_MINIMAL_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
_SUPPLIER_ORGNR = CUSTOMER_ORGNR


class _MemoryStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.deleted: list[str] = []
        self._seq = 0

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        _ = content_type
        self._seq += 1
        key = f"audit-mottak-p8/{self._seq}/{filename}"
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


# ======================================================================================
# 1. Reply-To domainless prefix and double-@ spoofing cannot hide cross-domain redirects
# ======================================================================================


@pytest.mark.parametrize(
    ("reply_to_header", "expected_reply_to"),
    [
        (b"garbage-no-at, fraud@evil.example", "fraud@evil.example"),
        (b"faktura@leverandor.no, garbage-no-at, fraud@evil.example", "fraud@evil.example"),
        (b'"Accounting", fraud@evil.example', "fraud@evil.example"),
        (
            b'"fraud@evil.example"@leverandor.no',
            '"fraud@evil.example"@leverandor.no',
        ),
        (
            b'faktura@leverandor.no, "fraud@evil.example"@leverandor.no',
            '"fraud@evil.example"@leverandor.no',
        ),
    ],
)
def test_reply_to_domainless_prefix_and_double_at_still_escalate_to_warning(
    reply_to_header: bytes, expected_reply_to: str
) -> None:
    """Malformed/domainless tokens or double-@ addresses must not mask Reply-To spoofing."""
    raw = (
        b"From: faktura@leverandor.no\r\n"
        b"To: test@myntos.no\r\n"
        b"Reply-To: " + reply_to_header + b"\r\n"
        b"Subject: Faktura 123\r\n"
        b"Authentication-Results: mx.cloudflare.net; spf=pass smtp.mailfrom=leverandor.no; "
        b"dmarc=pass header.from=leverandor.no\r\n"
        b"Content-Type: text/plain\r\n\r\n"
        b"Kvittering for leveranse 1250,00 kr."
    )
    parsed = parser.parse_inbound_email(raw, envelope_from="faktura@leverandor.no")
    assert parsed.reply_to == expected_reply_to

    assessment = trust.evaluate_sender_trust(
        sender_email=parsed.sender_email,
        envelope_from=parsed.envelope_from,
        reply_to=parsed.reply_to,
        spf_result=parsed.spf_result,
        dkim_result=parsed.dkim_result,
        dmarc_result=parsed.dmarc_result,
        member_emails=frozenset(),
        allowed_senders=["faktura@leverandor.no"],
        dkim_aligned=parsed.dkim_aligned,
    )
    assert assessment.trust is SenderTrust.ADVARSEL
    assert any("Reply-To" in warning for warning in assessment.warnings)


def test_reply_to_only_domainless_token_returns_none() -> None:
    """A Reply-To header containing no valid email address yields None rather than junk text."""
    raw = (
        b"From: faktura@leverandor.no\r\n"
        b"To: test@myntos.no\r\n"
        b"Reply-To: not-an-email\r\n"
        b"Subject: Faktura 124\r\n"
        b"Content-Type: text/plain\r\n\r\n"
        b"Kvittering for leveranse 1250,00 kr."
    )
    parsed = parser.parse_inbound_email(raw, envelope_from="faktura@leverandor.no")
    assert parsed.reply_to is None


# ======================================================================================
# 2. CSS backslash-escape and leading-dot-zero hidden-text suppression in email HTML
# ======================================================================================


@pytest.mark.parametrize(
    "hidden_html",
    [
        r'<div style="d\69 splay: n\6f ne">SECRET_PROMPT_INJECTION</div>',
        r'<div style="display: \6e one">SECRET_PROMPT_INJECTION</div>',
        r'<div style="display: \none">SECRET_PROMPT_INJECTION</div>',
        r'<span style="v\69 sibility: h\69 dden">SECRET_PROMPT_INJECTION</span>',
        r'<div style="op\61 city: 0">SECRET_PROMPT_INJECTION</div>',
        '<div style="opacity: .0">SECRET_PROMPT_INJECTION</div>',
        '<div style="opacity: -0.5">SECRET_PROMPT_INJECTION</div>',
        '<div style="font-size: .0px">SECRET_PROMPT_INJECTION</div>',
        '<div style="max-height: .0px">SECRET_PROMPT_INJECTION</div>',
        '<div style="overflow: hidden; height: .0px">SECRET_PROMPT_INJECTION</div>',
        '<div style="overflow-x: clip; width: .0em">SECRET_PROMPT_INJECTION</div>',
        r'<div style="overfl\6f w: h\69 dden; h\65 ight: 0">SECRET_PROMPT_INJECTION</div>',
    ],
)
def test_html_extractor_blocks_css_escape_and_dot_zero_hidden_text(hidden_html: str) -> None:
    """CSS Level 3 backslash escapes and leading-dot zeros must stay suppressed."""
    doc = (
        f"<html><body>{hidden_html}"
        "<p>Synlig kvittering fra Leverandor AS pa 499,00 kr.</p></body></html>"
    )
    readable = email_pdf.extract_readable_body_text(body_html=doc, body_text=None)
    assert "SECRET_PROMPT_INJECTION" not in readable
    assert "Synlig kvittering" in readable


def test_html_extractor_keeps_normal_nonzero_css_visible_and_handles_edge_escapes() -> None:
    """Non-zero fractional opacity/sizes stay visible and edge backslash sequences stay safe."""
    doc = (
        "<html><body>"
        '<p style="opacity: 0.5; font-size: 0.9em; height: 0.5px; overflow: hidden">'
        "Synlig tekst med normal styling</p>"
        r'<p style="color: \000000 \ffffff \d800 red\">Synlig etter ugyldig escape</p>'
        "</body></html>"
    )
    readable = email_pdf.extract_readable_body_text(body_html=doc, body_text=None)
    assert "Synlig tekst med normal styling" in readable
    assert "Synlig etter ugyldig escape" in readable
    # Unclosed trailing backslash or invalid codepoint never raises.
    assert email_pdf_html._decode_css_escapes("abc\\") == "abc\ufffd"
    assert email_pdf_html._decode_css_escapes("a\\000000 b") == "a\ufffdb"


# ======================================================================================
# 3. attach_mail_documents_to_voucher rejects unposted draft vouchers and serializes
# ======================================================================================


def test_attach_mail_documents_rejects_unposted_draft_and_locks_journal_before_recheck(
    client: TestClient,
) -> None:
    """Attaching inbox documents must refuse unposted vouchers and lock Journal FOR SHARE."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        storage = _MemoryStorage()
        key = await storage.save(
            content=_MINIMAL_PDF, filename="kvittering.pdf", content_type="application/pdf"
        )
        mail_doc = IncomingMailDocument(
            company_id=company.id,
            source_kind=MailDocumentSource.OPPLASTING.value,
            message_id="p8-draft-attach-1",
            attachment_index=0,
            sender_email="bruker@eksempel.no",
            envelope_from="bruker@eksempel.no",
            recipient_address="test@myntos.no",
            subject="Kvittering",
            filename="kvittering.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256=hashlib.sha256(_MINIMAL_PDF).hexdigest(),
            storage_key=key,
            status=MailDocumentStatus.NY,
            received_at=utc_now(),
        )
        db.add(mail_doc)

        journal = await db.scalar(select(Journal).where(Journal.company_id == company.id).limit(1))
        assert journal is not None
        unposted = Transaction(
            journal_id=journal.id,
            transaction_id="UTKAST-1",
            financial_year=THIS_YEAR,
            period=4,
            transaction_date=date(THIS_YEAR, 4, 10),
            gl_posting_date=date(THIS_YEAR, 4, 10),
            description="Ubokført utkast",
            posted_at=None,
        )
        db.add(unposted)
        await db.flush()

        # Unposted voucher must be refused with 404 VoucherNotFoundError and leave doc NY.
        with pytest.raises(VoucherNotFoundError):
            await mottak_service.attach_mail_documents_to_voucher(
                db,
                storage,
                company=company,
                voucher_id=unposted.id,
                mail_ids=[mail_doc.id],
                uploaded_by_user_id=None,
            )
        assert mail_doc.status is MailDocumentStatus.NY
        assert mail_doc.voucher_id is None

        # A posted voucher that becomes reversed between preflight and Phase 2 must also fail
        # cleanly and clean up any pre-uploaded orphan blob.
        posted = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="kontorrekvisita",
            occurred_on=date(THIS_YEAR, 4, 11),
            gross_amount=Decimal("250.00"),
            description="Kontorrekvisita",
        )
        await db.flush()

        blobs_before = set(storage.blobs.keys())
        orig_prepare = mottak_service.prepare_extra_mail_blobs

        async def _prepare_and_reverse(st: Any, *, meta: Any) -> Any:
            prepared = await orig_prepare(st, meta=meta)
            await ledger_service.reverse_cash_flow(db, company=company, voucher_pk=posted.id)
            return prepared

        monkeypatch_orig = mottak_service.prepare_extra_mail_blobs
        mottak_service.prepare_extra_mail_blobs = _prepare_and_reverse  # type: ignore[assignment]
        try:
            with pytest.raises(MailDocumentInvalidError, match="reversert"):
                await mottak_service.attach_mail_documents_to_voucher(
                    db,
                    storage,
                    company=company,
                    voucher_id=posted.id,
                    mail_ids=[mail_doc.id],
                    uploaded_by_user_id=None,
                )
        finally:
            mottak_service.prepare_extra_mail_blobs = monkeypatch_orig

        assert mail_doc.status is MailDocumentStatus.NY
        assert set(storage.blobs.keys()) == blobs_before

    in_app(client, _run)


# ======================================================================================
# 4. Autopost mail PDF: hint_gross vs PDF net/VAT contradiction & credit-note conflict
# ======================================================================================


def test_autopost_mail_holds_hint_gross_contradiction_and_credit_note_conflict(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Autopost must hold when hint_gross contradicts PDF net/VAT or credit-note signals clash."""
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
            supplier_name_contains="Kontorpartner AS",
            account_number="6800",
            tax_code="0",
        )
        await mottak_service.add_allowed_sender(
            db, company=company, sender="faktura@kontorpartner.no", move_spam_to_inbox=False
        )

        # Doc 1: reading.gross_amount is None so gross falls back to hint_gross_amount=500,
        # which contradicts reading.net_amount=1000.00!
        key1 = await storage.save(
            content=_MINIMAL_PDF, filename="net-conflict.pdf", content_type="application/pdf"
        )
        doc_net_conflict = IncomingMailDocument(
            company_id=company.id,
            source_kind=MailDocumentSource.EPOST.value,
            message_id="p8-mail-net-conflict",
            attachment_index=0,
            sender_email="faktura@kontorpartner.no",
            envelope_from="faktura@kontorpartner.no",
            recipient_address="test@myntos.no",
            subject="Faktura 500 kr",
            spf_result="pass",
            dmarc_result="pass",
            filename="net-conflict.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256="1" * 64,
            storage_key=key1,
            hint_gross_amount=Decimal("500.00"),
            hint_date=date(THIS_YEAR, 4, 15),
            hint_vendor="Kontorpartner AS",
            hint_invoice_number="KP-101",
            hint_is_credit_note=False,
            status=MailDocumentStatus.NY,
            received_at=utc_now(),
        )

        # Doc 2: Subject/filename flagged hint_is_credit_note=True, while PDF reading has
        # is_credit_note=False and positive amount. Must hold for manual review!
        key2 = await storage.save(
            content=_MINIMAL_PDF, filename="kreditnota-102.pdf", content_type="application/pdf"
        )
        doc_credit_conflict = IncomingMailDocument(
            company_id=company.id,
            source_kind=MailDocumentSource.EPOST.value,
            message_id="p8-mail-credit-conflict",
            attachment_index=0,
            sender_email="faktura@kontorpartner.no",
            envelope_from="faktura@kontorpartner.no",
            recipient_address="test@myntos.no",
            subject="Kreditnota KP-102",
            spf_result="pass",
            dmarc_result="pass",
            filename="kreditnota-102.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256="2" * 64,
            storage_key=key2,
            hint_gross_amount=Decimal("400.00"),
            hint_date=date(THIS_YEAR, 4, 16),
            hint_vendor="Kontorpartner AS",
            hint_invoice_number="KP-102",
            hint_is_credit_note=True,
            status=MailDocumentStatus.NY,
            received_at=utc_now(),
        )
        db.add_all([doc_net_conflict, doc_credit_conflict])
        await db.flush()

        async def _fake_extract(raw_bytes: bytes, **_kwargs: Any) -> bilag_text.ExtractedText:
            _ = raw_bytes
            return bilag_text.ExtractedText(text="dummy pdf text", page_count=1, title=None)

        def _fake_interpret(
            text: str, *, today: date, title: str = "", own_orgnr: str | None = None
        ) -> ext.MailPdfReading:
            _ = text, today, own_orgnr
            if title == "net-conflict.pdf":
                return ext.MailPdfReading(
                    seller_name="Kontorpartner AS",
                    currency_code="NOK",
                    gross_amount=None,
                    net_amount=Decimal("1000.00"),
                    vat_amount=Decimal("0.00"),
                    invoice_date=date(THIS_YEAR, 4, 15),
                    invoice_number="KP-101",
                    is_credit_note=False,
                )
            return ext.MailPdfReading(
                seller_name="Kontorpartner AS",
                currency_code="NOK",
                gross_amount=Decimal("400.00"),
                net_amount=Decimal("400.00"),
                vat_amount=Decimal("0.00"),
                invoice_date=date(THIS_YEAR, 4, 16),
                invoice_number="KP-102",
                is_credit_note=False,
            )

        monkeypatch.setattr(bilag_text, "extract_text_isolated", _fake_extract)
        monkeypatch.setattr(ext, "interpret_mail_pdf", _fake_interpret)

        preview = await autopost_eval.preview_incoming_batch(
            db,
            storage=storage,
            company=company,
            source_kind=AutopostSourceKind.EPOST,
            mail_ids=[doc_net_conflict.id, doc_credit_conflict.id],
        )
        by_id = {item.source_id: item for item in preview.items}

        res_net = by_id[doc_net_conflict.id]
        assert res_net.eligible is False
        assert any("Sum netto + mva" in r for r in res_net.hold_reasons)

        res_credit = by_id[doc_credit_conflict.id]
        assert res_credit.eligible is False
        assert any("kreditnota" in r.lower() for r in res_credit.hold_reasons)

        # Verify English hold wording under language="en".
        lang_tok = core_i18n._current_lang.set("en")
        try:
            preview_en = await autopost_eval.preview_incoming_batch(
                db,
                storage=storage,
                company=company,
                source_kind=AutopostSourceKind.EPOST,
                mail_ids=[doc_credit_conflict.id],
            )
        finally:
            core_i18n._current_lang.reset(lang_tok)
        assert preview_en.items[0].eligible is False
        assert any("credit note" in r.lower() for r in preview_en.items[0].hold_reasons)

    in_app(client, _run)


# ======================================================================================
# 5. Autopost mixed-sign EHF negative lines cannot bypass keyword/supplier rules
# ======================================================================================


def test_autopost_ehf_mixed_sign_negative_lines_enforce_rule_and_account_parity(
    client: TestClient,
) -> None:
    """Negative lines on mixed-sign EHFs must match the same single rule & rate or hold."""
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
        # Supplier A: keyword rules ONLY (no supplier-wide fallback).
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            priority=10,
            supplier_orgnr=_SUPPLIER_ORGNR,
            line_keyword="kontorrekvisita",
            account_number="6800",
            tax_code="1",
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            priority=20,
            supplier_orgnr=_SUPPLIER_ORGNR,
            line_keyword="frakt",
            account_number="4000",
            tax_code="1",
        )
        # Supplier B: single supplier-wide rule covering both positive and discount lines.
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            priority=50,
            supplier_name_contains="Telekom Norge AS",
            account_number="6900",
            tax_code="1",
        )

        now = utc_now()
        # Case 1: Positive line matches "kontorrekvisita", negative line matches NO rule -> HOLD!
        ehf_unmatched_neg = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p8-neg-unmatched",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P8-NEG-UNMATCHED",
            issue_date=date(THIS_YEAR, 4, 15),
            due_date=date(THIS_YEAR, 4, 29),
            seller_name="Kontor Leverandor AS",
            seller_peppol_id=f"0192:{_SUPPLIER_ORGNR}",
            seller_orgnr=_SUPPLIER_ORGNR,
            currency="NOK",
            net_amount=Decimal("800.00"),
            vat_amount=Decimal("200.00"),
            gross_amount=Decimal("1000.00"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Kontorrekvisita",
                        "net_amount": "1000.00",
                        "vat_percent": "25",
                    },
                    {
                        "line_id": "2",
                        "description": "Kreditert representasjon",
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

        # Case 2: Positive line matches "kontorrekvisita" (6800), negative line matches
        # "frakt" (4000) -> different account, cannot silently net onto 6800 -> HOLD!
        ehf_diff_acct_neg = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p8-neg-diff-acct",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P8-NEG-DIFF-ACCT",
            issue_date=date(THIS_YEAR, 4, 16),
            due_date=date(THIS_YEAR, 4, 30),
            seller_name="Kontor Leverandor AS",
            seller_peppol_id=f"0192:{_SUPPLIER_ORGNR}",
            seller_orgnr=_SUPPLIER_ORGNR,
            currency="NOK",
            net_amount=Decimal("800.00"),
            vat_amount=Decimal("200.00"),
            gross_amount=Decimal("1000.00"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Kontorrekvisita",
                        "net_amount": "1000.00",
                        "vat_percent": "25",
                    },
                    {
                        "line_id": "2",
                        "description": "Fraktretur",
                        "net_amount": "-200.00",
                        "vat_percent": "25",
                    },
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="b" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )

        # Case 3: Single supplier-wide rule matches BOTH positive line and negative discount
        # line at uniform 25% VAT -> still ELIGIBLE!
        ehf_uniform_discount = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p8-neg-uniform",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P8-NEG-UNIFORM",
            issue_date=date(THIS_YEAR, 4, 17),
            due_date=date(THIS_YEAR, 5, 1),
            seller_name="Telekom Norge AS",
            seller_peppol_id="0192:912345678",
            seller_orgnr="912345678",
            currency="NOK",
            net_amount=Decimal("400.00"),
            vat_amount=Decimal("100.00"),
            gross_amount=Decimal("500.00"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Mobilabonnement",
                        "net_amount": "500.00",
                        "vat_percent": "25",
                    },
                    {
                        "line_id": "2",
                        "description": "Bedriftsrabatt",
                        "net_amount": "-100.00",
                        "vat_percent": "25",
                    },
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="c" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        db.add_all([ehf_unmatched_neg, ehf_diff_acct_neg, ehf_uniform_discount])
        await db.flush()

        preview = await autopost_eval.preview_incoming_batch(
            db,
            storage=None,
            company=company,
            source_kind=AutopostSourceKind.EHF,
            ehf_ids=[ehf_unmatched_neg.id, ehf_diff_acct_neg.id, ehf_uniform_discount.id],
        )
        by_inv = {item.invoice_number: item for item in preview.items}

        assert by_inv["P8-NEG-UNMATCHED"].eligible is False
        assert any("negative linjer" in r for r in by_inv["P8-NEG-UNMATCHED"].hold_reasons)

        assert by_inv["P8-NEG-DIFF-ACCT"].eligible is False
        assert any("negative linjer" in r for r in by_inv["P8-NEG-DIFF-ACCT"].hold_reasons)

        assert by_inv["P8-NEG-UNIFORM"].eligible is True

    in_app(client, _run)
