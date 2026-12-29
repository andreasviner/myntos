"""Pass 9 security, parser DoS, HTML5 differential & autopost TOCTOU tests for ``be-mottak``."""

from __future__ import annotations

import base64
import hashlib
import json
import time
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.core import i18n as core_i18n
from myntos.core.clock import utc_now
from myntos.domain.bilag import text as bilag_text
from myntos.domain.ledger.models import Company
from myntos.domain.mottak import email_pdf, parser
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.autopost import evaluation as autopost_eval
from myntos.domain.mottak.autopost import posting as autopost_posting
from myntos.domain.mottak.autopost import rules as autopost_rules
from myntos.domain.mottak.autopost.types import AutopostDisabledError
from myntos.domain.mottak.autopost_models import AutopostDecision, AutopostSourceKind
from myntos.domain.mottak.models import (
    CompanyInboxAddress,
    IncomingMailDocument,
    MailDocumentSource,
    MailDocumentStatus,
)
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
        key = f"audit-mottak-p9/{self._seq}/{filename}"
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
  <cbc:IssueDate>{THIS_YEAR}-04-15</cbc:IssueDate>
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
# 1. HTML5 self-closing tag differential, <noembed>/<noframes>, CSS 0-units & unclosed <head>
# ======================================================================================


@pytest.mark.parametrize(
    "hidden_html",
    [
        '<div style="display:none" />SECRET_PROMPT_INJECTION</div>',
        '<span style="display:none"/>SECRET_PROMPT_INJECTION</span>',
        '<script />alert("<p>x</p>"); SECRET_PROMPT_INJECTION</script>',
        "<style />body{color:red} SECRET_PROMPT_INJECTION</style>",
        "<iframe />SECRET_PROMPT_INJECTION</iframe>",
        "<template />SECRET_PROMPT_INJECTION</template>",
        "<noscript />SECRET_PROMPT_INJECTION</noscript>",
        "<noembed>SECRET_PROMPT_INJECTION</noembed>",
        "<noembed />SECRET_PROMPT_INJECTION</noembed>",
        "<noframes>SECRET_PROMPT_INJECTION</noframes>",
        "<noframes />SECRET_PROMPT_INJECTION</noframes>",
        '<div style="font-size: 0mm">SECRET_PROMPT_INJECTION</div>',
        '<div style="max-height: 0ch">SECRET_PROMPT_INJECTION</div>',
        '<div style="overflow: hidden; height: 0vh">SECRET_PROMPT_INJECTION</div>',
        '<div style="overflow-x: clip; width: 0cm">SECRET_PROMPT_INJECTION</div>',
        "<head><template><body>SECRET_PROMPT_INJECTION</body></template></head>",
    ],
)
def test_html_extractor_blocks_startend_noembed_noframes_and_all_zero_units(
    hidden_html: str,
) -> None:
    """Self-closing non-void HTML tags, noembed/noframes, and CSS 0-units must stay suppressed."""
    doc = (
        f"<html><body>{hidden_html}"
        "<p>Synlig kvittering fra Leverandor AS pa 1 250,00 kr.</p></body></html>"
    )
    readable = email_pdf.extract_readable_body_text(body_html=doc, body_text=None)
    assert "SECRET_PROMPT_INJECTION" not in readable
    assert "Synlig kvittering" in readable


def test_html_extractor_nested_head_inside_hidden_div_fails_closed() -> None:
    """A stray ``<head><body>`` inside a hidden ``<div>`` must never unwind suppression."""
    doc = (
        '<html><body><div style="display:none"><head><body>SECRET_PROMPT_INJECTION</body></div>'
        "<p>Etter</p></body></html>"
    )
    readable = email_pdf.extract_readable_body_text(body_html=doc, body_text=None)
    assert "SECRET_PROMPT_INJECTION" not in readable


def test_html_extractor_preserves_html5_omitted_head_close_and_self_closing_svg() -> None:
    """Valid HTML5 emails omitting </head> and self-closing <svg/> must keep visible body text."""
    omitted_head = (
        "<!doctype html><html><head><meta charset='utf-8'><title>Kvittering</title>"
        "<body><p>Totalt a betale: 1 250,00 kr</p></body></html>"
    )
    readable = email_pdf.extract_readable_body_text(body_html=omitted_head, body_text=None)
    assert "Totalt a betale: 1 250,00 kr" in readable
    assert "Kvittering" not in readable

    omitted_head_and_body = "<html><head><meta charset='utf-8'><p>Belop 499,00 kr</p></html>"
    readable2 = email_pdf.extract_readable_body_text(
        body_html=omitted_head_and_body, body_text=None
    )
    assert "Belop 499,00 kr" in readable2

    # Hidden <html> must still suppress body even after implicit </head>.
    hidden_html_root = (
        "<html style='display:none'><head><title>T</title>"
        "<body><p>SECRET_PROMPT_INJECTION</p></body></html>"
    )
    assert email_pdf.extract_readable_body_text(body_html=hidden_html_root, body_text=None) == ""

    # Foreign <svg/> genuinely self-closes in HTML5, leaving following text visible.
    svg_self_close = "<html><body><svg /><p>Synlig etter svg 320,00 kr</p></body></html>"
    readable_svg = email_pdf.extract_readable_body_text(body_html=svg_self_close, body_text=None)
    assert "Synlig etter svg 320,00 kr" in readable_svg


# ======================================================================================
# 2. Malicious MIME charset DoS (punycode) and UnicodeError crash (idna / undefined)
# ======================================================================================


@pytest.mark.parametrize(
    "bad_charset", ["idna", "undefined", "punycode", "utf-7", "unicode_escape"]
)
def test_parser_disallowed_charsets_fallback_without_dos_or_crash(bad_charset: str) -> None:
    """Hostile charsets (punycode DoS, idna/undefined crash) fall back cleanly to UTF-8."""
    boundary = "----P9CharsetBoundary"
    # Large hyphenated payload would trigger quadratic punycode decoding if not rejected.
    body_payload = (
        (b"a" * 100 + b"-" + b"a" * 120_000) if bad_charset == "punycode" else b"Kvittering 500 kr"
    )
    raw = (
        b"From: faktura@leverandor.no\r\n"
        b"To: test@myntos.no\r\n"
        b"Subject: Faktura med rar tegnkoding\r\n"
        b"MIME-Version: 1.0\r\n"
        + f'Content-Type: multipart/mixed; boundary="{boundary}"\r\n\r\n'.encode()
        + f"--{boundary}\r\n".encode()
        + f'Content-Type: text/plain; charset="{bad_charset}"\r\n\r\n'.encode()
        + body_payload
        + b"\r\n"
        + f"--{boundary}\r\n".encode()
        + b'Content-Type: application/pdf; name="faktura.pdf"\r\n'
        + b"Content-Transfer-Encoding: base64\r\n"
        + b'Content-Disposition: attachment; filename="faktura.pdf"\r\n\r\n'
        + base64.b64encode(_MINIMAL_PDF)
        + b"\r\n"
        + f"--{boundary}--\r\n".encode()
    )

    t0 = time.perf_counter()
    parsed = parser.parse_inbound_email(raw, envelope_from="faktura@leverandor.no")
    elapsed = time.perf_counter() - t0

    assert elapsed < 1.0, f"charset={bad_charset} took unexpectedly long: {elapsed:.3f}s"
    assert len(parsed.attachments) == 1
    assert parsed.attachments[0].filename == "faktura.pdf"


def test_parser_legitimate_latin1_charset_still_decodes_norwegian() -> None:
    """Legitimate MIME charsets like iso-8859-1 keep decoding æøå accurately."""
    raw = (
        b"From: faktura@leverandor.no\r\n"
        b"To: test@myntos.no\r\n"
        b"Subject: Kvittering\r\n"
        b'Content-Type: text/plain; charset="iso-8859-1"\r\n\r\n'
        + "Kjøp på Ås og Øya: 250,00 kr".encode("iso-8859-1")
    )
    parsed = parser.parse_inbound_email(raw, envelope_from="faktura@leverandor.no")
    assert parsed.body_excerpt is not None
    assert "Kjøp på Ås og Øya" in parsed.body_excerpt


# ======================================================================================
# 3. Autopost EHF with all-opposite-sign lines must ALWAYS hold (never fall back silently)
# ======================================================================================


def test_autopost_ehf_holds_when_all_lines_contradict_document_total_sign(
    client: TestClient,
) -> None:
    """Positive EHF invoices/credit notes whose lines are all negative must never auto-post."""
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
            supplier_name_contains="Fortegn AS",
            account_number="6800",
            tax_code="1",
        )
        now = utc_now()
        all_neg_lines = json.dumps(
            [
                {
                    "line_id": "1",
                    "description": "Kreditering",
                    "net_amount": "-1000.00",
                    "vat_percent": "25.00",
                }
            ]
        )

        # Positive invoice with ONLY negative line -> MUST HOLD!
        ehf_pos_inv_neg_line = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p9-pos-inv-neg-line",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P9-CONTRADICT-INV",
            issue_date=date(THIS_YEAR, 4, 15),
            due_date=date(THIS_YEAR, 4, 29),
            seller_name="Fortegn AS",
            seller_peppol_id="0192:000000091",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("250.00"),
            gross_amount=Decimal("1250.00"),
            lines_json=all_neg_lines,
            tax_subtotals_json='[{"percent": "25.00"}]',
            ehf_xml="<Invoice/>",
            ehf_sha256="1" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        # Positive CreditNote 381 with ONLY negative line -> MUST HOLD!
        ehf_pos_cn_neg_line = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p9-pos-cn-neg-line",
            document_type=IncomingDocumentType.KREDITNOTA,
            invoice_number="P9-CONTRADICT-CN",
            issue_date=date(THIS_YEAR, 4, 16),
            due_date=date(THIS_YEAR, 4, 30),
            seller_name="Fortegn AS",
            seller_peppol_id="0192:000000091",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("250.00"),
            gross_amount=Decimal("1250.00"),
            lines_json=all_neg_lines,
            tax_subtotals_json='[{"percent": "25.00"}]',
            ehf_xml="<CreditNote/>",
            ehf_sha256="2" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        # Legitimate all-negative UBL Invoice 380 (total=-1250, line=-1000) -> STILL ELIGIBLE!
        ehf_legit_neg_380 = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p9-legit-neg-380",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P9-NEG-380-OK",
            issue_date=date(THIS_YEAR, 4, 17),
            due_date=date(THIS_YEAR, 5, 1),
            seller_name="Fortegn AS",
            seller_peppol_id="0192:000000091",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("-1000.00"),
            vat_amount=Decimal("-250.00"),
            gross_amount=Decimal("-1250.00"),
            lines_json=all_neg_lines,
            tax_subtotals_json='[{"percent": "25.00"}]',
            ehf_xml="<Invoice/>",
            ehf_sha256="3" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        db.add_all([ehf_pos_inv_neg_line, ehf_pos_cn_neg_line, ehf_legit_neg_380])
        await db.flush()

        preview = await autopost_eval.preview_incoming_batch(
            db,
            storage=None,
            company=company,
            source_kind=AutopostSourceKind.EHF,
            ehf_ids=[ehf_pos_inv_neg_line.id, ehf_pos_cn_neg_line.id, ehf_legit_neg_380.id],
        )
        by_inv = {item.invoice_number: item for item in preview.items}
        assert by_inv["P9-CONTRADICT-INV"].eligible is False
        assert any("motsatt fortegn" in r for r in by_inv["P9-CONTRADICT-INV"].hold_reasons)
        assert by_inv["P9-CONTRADICT-CN"].eligible is False
        assert any("motsatt fortegn" in r for r in by_inv["P9-CONTRADICT-CN"].hold_reasons)
        assert by_inv["P9-NEG-380-OK"].eligible is True

        lang_tok = core_i18n._current_lang.set("en")
        try:
            preview_en = await autopost_eval.preview_incoming_batch(
                db,
                storage=None,
                company=company,
                source_kind=AutopostSourceKind.EHF,
                ehf_ids=[ehf_pos_inv_neg_line.id],
            )
        finally:
            core_i18n._current_lang.reset(lang_tok)
        assert preview_en.items[0].eligible is False
        assert any("opposite sign" in r for r in preview_en.items[0].hold_reasons)

    in_app(client, _run)


# ======================================================================================
# 4. Autopost Phase 2 TOCTOU: company ki_enabled / vat_registered / closed_at / sender revoked
# ======================================================================================


def test_autopost_phase2_holds_when_ki_disabled_or_vat_status_changes_during_phase1(
    client: TestClient,
) -> None:
    """Toggling company.ki_enabled or vat_registered during Phase 1 must hold cleanly in Phase 2."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.ki_enabled = True
        company.vat_registered = True
        await autopost_rules.update_settings(
            db,
            company=company,
            user_id=None,
            enabled=True,
            require_supplier_rule=False,
            require_vat_registered_supplier=False,
            book_as_supplier_invoice=True,
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="MvaRegel AS",
            account_number="6800",
            tax_code="1",
        )
        now = utc_now()
        xml_ki = _ehf_xml("P9-KI-DRIFT", "Ukjent KI Leverandor AS", "500.00")
        ehf_ki = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p9-ki-drift",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P9-KI-DRIFT",
            issue_date=date(THIS_YEAR, 4, 15),
            due_date=date(THIS_YEAR, 4, 29),
            seller_name="Ukjent KI Leverandor AS",
            seller_peppol_id="0192:000000092",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("500.00"),
            vat_amount=Decimal("0.00"),
            gross_amount=Decimal("500.00"),
            lines_json="[]",
            tax_subtotals_json="[]",
            ehf_xml=xml_ki,
            ehf_sha256=hashlib.sha256(xml_ki.encode()).hexdigest(),
            status=IncomingStatus.NY,
            received_at=now,
        )
        xml_vat = _ehf_xml("P9-VAT-DRIFT", "MvaRegel AS", "1250.00")
        ehf_vat = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p9-vat-drift",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P9-VAT-DRIFT",
            issue_date=date(THIS_YEAR, 4, 16),
            due_date=date(THIS_YEAR, 4, 30),
            seller_name="MvaRegel AS",
            seller_peppol_id="0192:000000093",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("250.00"),
            gross_amount=Decimal("1250.00"),
            lines_json="[]",
            tax_subtotals_json='[{"percent": "25.00"}]',
            ehf_xml=xml_vat,
            ehf_sha256=hashlib.sha256(xml_vat.encode()).hexdigest(),
            status=IncomingStatus.NY,
            received_at=now,
        )
        db.add_all([ehf_ki, ehf_vat])
        await db.commit()

        async def _fake_ki(_sys: str, _prompt: str) -> str:
            return '{"account_number": "6800", "tax_code": "0", "confidence": 0.96, "reason": "ok"}'

        class _MutatingCompanyStorage(_MemoryStorage):
            def __init__(self) -> None:
                super().__init__()
                self.mutated = False

            async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
                key = await super().save(
                    content=content, filename=filename, content_type=content_type
                )
                if not self.mutated:
                    self.mutated = True
                    # Simulate concurrent admin disabling KI & deregistering MVA directly in DB
                    # while ``company`` stays stale in memory (expire_on_commit=False).
                    await db.execute(
                        update(Company)
                        .where(Company.id == cid)
                        .values(ki_enabled=False, vat_registered=False)
                        .execution_options(synchronize_session=False)
                    )
                    await db.commit()
                return key

        storage = _MutatingCompanyStorage()
        res = await autopost_posting.run_autopost_batch(
            db,
            storage,
            company=company,
            user_id=None,
            source_kind=AutopostSourceKind.EHF,
            ehf_ids=[ehf_ki.id, ehf_vat.id],
            ki_ask_fn=_fake_ki,
            commit=True,
        )
        assert res.booked_count == 0
        assert res.failed_count == 0
        assert res.held_count == 2
        by_src = {entry.source_id: entry for entry in res.entries}
        assert by_src[ehf_ki.id].decision == AutopostDecision.HOLDT_TILBAKE.value
        assert "KI ble slått av" in by_src[ehf_ki.id].reason
        assert by_src[ehf_vat.id].decision == AutopostDecision.HOLDT_TILBAKE.value
        assert "mva-registrering" in by_src[ehf_vat.id].reason
        assert storage.blobs == {}

    in_app(client, _run)


def test_autopost_phase2_holds_revoked_mail_sender_and_aborts_closed_company(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revoking an approved email sender or closing the company mid-run must block posting."""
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
            supplier_name_contains="AvsenderDrift AS",
            account_number="6800",
            tax_code="0",
        )
        await mottak_service.add_allowed_sender(
            db, company=company, sender="faktura@avsenderdrift.no", move_spam_to_inbox=False
        )
        mail_key = await storage.save(
            content=_MINIMAL_PDF, filename="drift.pdf", content_type="application/pdf"
        )
        mail_doc = IncomingMailDocument(
            company_id=company.id,
            source_kind=MailDocumentSource.EPOST.value,
            message_id="p9-mail-sender-revoked",
            attachment_index=0,
            sender_email="faktura@avsenderdrift.no",
            envelope_from="faktura@avsenderdrift.no",
            recipient_address="test@myntos.no",
            subject="Faktura AD-1",
            spf_result="pass",
            dmarc_result="pass",
            filename="drift.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256="9" * 64,
            storage_key=mail_key,
            hint_gross_amount=Decimal("400.00"),
            hint_date=date(THIS_YEAR, 4, 15),
            hint_vendor="AvsenderDrift AS",
            hint_invoice_number="AD-1",
            status=MailDocumentStatus.NY,
            received_at=utc_now(),
        )
        db.add(mail_doc)
        await db.commit()

        async def _fake_extract(raw_bytes: bytes, **_kwargs: Any) -> bilag_text.ExtractedText:
            _ = raw_bytes
            return bilag_text.ExtractedText(text="AvsenderDrift AS", page_count=1, title=None)

        def _fake_interpret(
            text: str, *, today: date, title: str = "", own_orgnr: str | None = None
        ) -> ext.MailPdfReading:
            _ = text, today, title, own_orgnr
            return ext.MailPdfReading(
                seller_name="AvsenderDrift AS",
                currency_code="NOK",
                gross_amount=Decimal("400.00"),
                net_amount=Decimal("400.00"),
                vat_amount=Decimal("0.00"),
                invoice_date=date(THIS_YEAR, 4, 15),
                invoice_number="AD-1",
                is_credit_note=False,
            )

        monkeypatch.setattr(bilag_text, "extract_text_isolated", _fake_extract)
        monkeypatch.setattr(ext, "interpret_mail_pdf", _fake_interpret)

        # Case 1: Admin removes sender from allowed_senders_json during Phase 1 R2 pre-upload.
        revoked_once = False
        orig_save = storage.save

        async def _save_and_revoke(*, content: bytes, filename: str, content_type: str) -> str:
            nonlocal revoked_once
            key = await orig_save(content=content, filename=filename, content_type=content_type)
            if not revoked_once:
                revoked_once = True
                await db.execute(
                    update(CompanyInboxAddress)
                    .where(CompanyInboxAddress.company_id == cid)
                    .values(allowed_senders_json="[]")
                    .execution_options(synchronize_session=False)
                )
                await db.commit()
            return key

        storage.save = _save_and_revoke  # type: ignore[method-assign]
        res = await autopost_posting.run_autopost_batch(
            db,
            storage,
            company=company,
            user_id=None,
            source_kind=AutopostSourceKind.EPOST,
            mail_ids=[mail_doc.id],
            commit=True,
        )
        assert res.booked_count == 0
        assert res.held_count == 1
        assert "ikke lenger godkjent" in res.entries[0].reason
        assert list(storage.blobs.keys()) == [mail_key]

        # Case 2: Re-approve sender, then simulate company closure during Phase 1 pre-upload.
        await db.execute(
            update(CompanyInboxAddress)
            .where(CompanyInboxAddress.company_id == cid)
            .values(allowed_senders_json='["faktura@avsenderdrift.no"]')
        )
        await db.commit()

        closed_once = False

        async def _save_and_close(*, content: bytes, filename: str, content_type: str) -> str:
            nonlocal closed_once
            key = await orig_save(content=content, filename=filename, content_type=content_type)
            if not closed_once:
                closed_once = True
                await db.execute(
                    update(Company)
                    .where(Company.id == cid)
                    .values(closed_at=utc_now())
                    .execution_options(synchronize_session=False)
                )
                await db.commit()
            return key

        storage.save = _save_and_close  # type: ignore[method-assign]
        with pytest.raises(AutopostDisabledError):
            await autopost_posting.run_autopost_batch(
                db,
                storage,
                company=company,
                user_id=None,
                source_kind=AutopostSourceKind.EPOST,
                mail_ids=[mail_doc.id],
                commit=True,
            )
        # Pre-uploaded orphan blob from Phase 1 must be cleaned up on abort.
        assert list(storage.blobs.keys()) == [mail_key]

    in_app(client, _run)


# ======================================================================================
# 5. Cross-part handoff (be-ledger-cashflow pass 7): single-channel ID filter narrows
#    omitted channel to [] for direct Python callers too
# ======================================================================================


def test_autopost_single_channel_id_filter_narrows_omitted_channel_fail_closed(
    client: TestClient,
) -> None:
    """Passing only ``ehf_ids`` or only ``mail_ids`` must not evaluate/post the other channel."""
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
            supplier_name_contains="KanalFilter AS",
            account_number="6800",
            tax_code="0",
        )
        now = utc_now()
        xml = _ehf_xml("P9-CHAN-EHF", "KanalFilter AS", "300.00")
        ehf_doc = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p9-chan-ehf",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P9-CHAN-EHF",
            issue_date=date(THIS_YEAR, 4, 15),
            due_date=date(THIS_YEAR, 4, 29),
            seller_name="KanalFilter AS",
            seller_peppol_id="0192:000000098",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("300.00"),
            vat_amount=Decimal("0.00"),
            gross_amount=Decimal("300.00"),
            lines_json="[]",
            tax_subtotals_json="[]",
            ehf_xml=xml,
            ehf_sha256=hashlib.sha256(xml.encode()).hexdigest(),
            status=IncomingStatus.NY,
            received_at=now,
        )
        mail_key = await storage.save(
            content=_MINIMAL_PDF, filename="chan-mail.pdf", content_type="application/pdf"
        )
        mail_doc = IncomingMailDocument(
            company_id=company.id,
            source_kind=MailDocumentSource.OPPLASTING.value,
            message_id="p9-chan-mail",
            attachment_index=0,
            sender_email="bruker@eksempel.no",
            envelope_from="bruker@eksempel.no",
            recipient_address="test@myntos.no",
            subject="KanalFilter AS faktura",
            filename="chan-mail.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256=hashlib.sha256(_MINIMAL_PDF).hexdigest(),
            storage_key=mail_key,
            hint_gross_amount=Decimal("350.00"),
            hint_date=date(THIS_YEAR, 4, 15),
            hint_vendor="KanalFilter AS",
            hint_invoice_number="P9-CHAN-MAIL",
            status=MailDocumentStatus.NY,
            received_at=now,
        )
        db.add_all([ehf_doc, mail_doc])
        await db.commit()

        # Preview with ONLY ehf_ids (mail_ids omitted) must NOT include mail_doc.
        prev_ehf = await autopost_eval.preview_incoming_batch(
            db, storage, company=company, ehf_ids=[ehf_doc.id]
        )
        assert [(i.source_kind, i.source_id) for i in prev_ehf.items] == [
            (AutopostSourceKind.EHF, ehf_doc.id)
        ]

        # Preview with ONLY mail_ids (ehf_ids omitted) must NOT include ehf_doc.
        prev_mail = await autopost_eval.preview_incoming_batch(
            db, storage, company=company, mail_ids=[mail_doc.id]
        )
        assert [(i.source_kind, i.source_id) for i in prev_mail.items] == [
            (AutopostSourceKind.EPOST, mail_doc.id)
        ]

        # run_autopost_batch with ONLY ehf_ids (mail_ids omitted) must NOT post or audit mail_doc.
        run_ehf = await autopost_posting.run_autopost_batch(
            db, storage, company=company, user_id=None, ehf_ids=[ehf_doc.id], commit=True
        )
        assert run_ehf.booked_count == 1
        assert [(e.source_kind, e.source_id) for e in run_ehf.entries] == [
            (AutopostSourceKind.EHF.value, ehf_doc.id)
        ]
        await db.refresh(mail_doc)
        assert mail_doc.status is MailDocumentStatus.NY

    in_app(client, _run)
