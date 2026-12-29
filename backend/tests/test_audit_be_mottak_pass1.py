"""Pass 1 security, reliability & concurrency regression tests for ``be-mottak``."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from email.message import EmailMessage
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.v1 import mottak_helpers
from myntos.core.clock import utc_now
from myntos.domain.ledger.models import Company
from myntos.domain.mottak import address as address_rules
from myntos.domain.mottak import email_pdf
from myntos.domain.mottak import hints as mottak_hints
from myntos.domain.mottak import ingest as mottak_ingest
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak import trust as mottak_trust
from myntos.domain.mottak.autopost import evaluation as autopost_eval
from myntos.domain.mottak.autopost import gates as autopost_gates
from myntos.domain.mottak.autopost import parsing as autopost_parsing
from myntos.domain.mottak.autopost import posting as autopost_posting
from myntos.domain.mottak.autopost import rules as autopost_rules
from myntos.domain.mottak.autopost.types import (
    InvalidAutopostRuleError,
    _parse_decimal,
)
from myntos.domain.mottak.autopost_models import (
    AutopostDecision,
    AutopostSettings,
    AutopostSourceKind,
)
from myntos.domain.mottak.errors import InvalidInboundEmailError, InvalidWebhookSignatureError
from myntos.domain.mottak.models import (
    IncomingMailDocument,
    MailDocumentStatus,
    SenderPolicy,
)
from myntos.domain.mottak.trust import SenderTrust
from myntos.domain.peppol._incoming_attachments import prepare_incoming_ehf_attachments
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
        key = f"audit-mottak/{self._seq}/{filename}"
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
    subject: str = "Faktura 1001",
    body_text: str = "Her er en kvittering på 1 250,00 kr for tjenester.",
    auth_header: str | None = None,
    extra_headers: Sequence[tuple[str, str]] = (),
    pdf_bytes: bytes | None = None,
    message_id: str = "<audit-1@example.no>",
) -> bytes:
    msg = EmailMessage()
    msg["From"] = from_header
    msg["To"] = "test@myntos.no"
    msg["Subject"] = subject
    msg["Message-ID"] = message_id
    if auth_header:
        msg["Authentication-Results"] = auth_header
    for k, v in extra_headers:
        msg[k] = v
    msg.set_content(body_text)
    if pdf_bytes is not None:
        msg.add_attachment(pdf_bytes, maintype="application", subtype="pdf", filename="faktura.pdf")
    return msg.as_bytes()


# ======================================================================================
# 1. Empty SMTP MAIL FROM (<>) + HELO SPF spoofing bypass blocked
# ======================================================================================


def test_null_envelope_helo_spf_cannot_spoof_member_or_bypass_strict_policy(
    client: TestClient,
) -> None:
    """Empty MAIL FROM:<> must never inherit sender_email or pass SPF alignment."""
    raw = _raw_email(
        from_header="Eier <eier@firma.no>",
        auth_header="mx.cloudflare.net; spf=pass smtp.helo=mail.attacker.example; dmarc=none",
        pdf_bytes=_MINIMAL_PDF,
        message_id="<null-env-spoof@attacker.example>",
    )
    parsed = email_parser.parse_inbound_email(raw, envelope_from="")
    assert parsed.envelope_from == ""
    assert parsed.spf_result is None  # HELO-only SPF pass rejected

    assert not mottak_trust.has_positive_sender_auth(
        sender_email=parsed.sender_email,
        envelope_from=parsed.envelope_from,
        spf_result="pass",  # Even if spf=pass were somehow present, empty envelope_from fails
        dkim_result=None,
        dmarc_result="none",
    )
    assessment = mottak_trust.evaluate_sender_trust(
        sender_email=parsed.sender_email,
        envelope_from=parsed.envelope_from,
        reply_to=None,
        spf_result="pass",
        dkim_result=None,
        dmarc_result="none",
        member_emails=frozenset({"eier@firma.no"}),
        allowed_senders=[],
    )
    assert assessment.trust is SenderTrust.ADVARSEL

    # End-to-end ingest under KUN_GODKJENTE must reject it.
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.is_test = False
        inbox = await mottak_service.update_inbox_settings(
            db,
            company=company,
            enabled=True,
            sender_policy=SenderPolicy.KUN_GODKJENTE,
            allowed_senders=["eier@firma.no"],
        )
        await db.flush()
        storage = _MemoryStorage()
        res = await mottak_ingest.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw,
            envelope_from="",
            envelope_to=f"{inbox.local_part}@myntos.no",
            domain="myntos.no",
            max_per_hour=500,
        )
        assert res.outcome == "rejected"
        assert res.reason == "sender_not_allowed"
        assert res.stored == 0
        assert storage.blobs == {}

    in_app(client, _run)


def test_auth_results_rejects_malformed_authserv_tld_dmarc_and_mismatched_mailfrom() -> None:
    # Leading dot ".cloudflare.net" is not a valid MX hostname.
    raw_bad_mx = _raw_email(
        from_header="faktura@leverandor.no",
        auth_header=".cloudflare.net; spf=pass; dmarc=pass",
    )
    parsed_bad_mx = email_parser.parse_inbound_email(
        raw_bad_mx, envelope_from="faktura@leverandor.no"
    )
    assert parsed_bad_mx.spf_result is None
    assert parsed_bad_mx.dmarc_result is None

    # Bare TLD "no" in header.from must not satisfy parent-domain alignment.
    raw_tld = _raw_email(
        from_header="faktura@leverandor.no",
        auth_header="mx.cloudflare.net; dmarc=pass header.from=no",
    )
    parsed_tld = email_parser.parse_inbound_email(raw_tld, envelope_from="faktura@leverandor.no")
    assert parsed_tld.dmarc_result is None

    # Misaligned smtp.mailfrom vs signed envelope_from must not pass SPF.
    raw_diff = _raw_email(
        from_header="faktura@leverandor.no",
        auth_header="mx.cloudflare.net; spf=pass smtp.mailfrom=attacker.example",
    )
    parsed_diff = email_parser.parse_inbound_email(raw_diff, envelope_from="faktura@leverandor.no")
    assert parsed_diff.spf_result is None


# ======================================================================================
# 2. Multi-address Reply-To spoofing & double-@ From / allowlist hardening
# ======================================================================================


def test_multi_address_and_multi_header_reply_to_surfaces_cross_domain_spoof() -> None:
    raw_multi = _raw_email(
        from_header="faktura@leverandor.no",
        auth_header="mx.cloudflare.net; spf=pass; dmarc=pass",
        extra_headers=[("Reply-To", "faktura@leverandor.no, scammer@evil.example")],
    )
    parsed = email_parser.parse_inbound_email(raw_multi, envelope_from="faktura@leverandor.no")
    assert parsed.reply_to == "scammer@evil.example"
    assessment = mottak_trust.evaluate_sender_trust(
        sender_email=parsed.sender_email,
        envelope_from=parsed.envelope_from,
        reply_to=parsed.reply_to,
        spf_result=parsed.spf_result,
        dkim_result=parsed.dkim_result,
        dmarc_result=parsed.dmarc_result,
        member_emails=frozenset(),
        allowed_senders=["@leverandor.no"],
    )
    assert assessment.trust is SenderTrust.ADVARSEL
    assert any("Reply-To" in w for w in assessment.warnings)

    raw_dual = (
        b"From: faktura@leverandor.no\r\n"
        b"To: test@myntos.no\r\n"
        b"Subject: Faktura 1002\r\n"
        b"Authentication-Results: mx.cloudflare.net; spf=pass; dmarc=pass\r\n"
        b"Reply-To: faktura@leverandor.no\r\n"
        b"Reply-To: fraud@evil.example\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
        b"Her er en kvittering.\r\n"
    )
    parsed_dual = email_parser.parse_inbound_email(raw_dual, envelope_from="faktura@leverandor.no")
    assert parsed_dual.reply_to == "fraud@evil.example"


def test_double_at_from_rejected_and_allowlist_domain_matching_strict() -> None:
    raw_double_at = (
        b'From: "victim@trusted.no"@evil.example\r\n'
        b"To: test@myntos.no\r\n"
        b"Subject: Test\r\n\r\n"
        b"Hello receipt\r\n"
    )
    with pytest.raises(InvalidInboundEmailError):
        email_parser.parse_inbound_email(raw_double_at, envelope_from="evil@evil.example")

    assert not address_rules.sender_matches_allowlist("@stripe.com", ["@stripe.com"])
    assert not address_rules.sender_matches_allowlist("a@evil.com@stripe.com", ["@stripe.com"])
    assert not address_rules.sender_matches_allowlist("a\x00@stripe.com", ["@stripe.com"])
    assert address_rules.sender_matches_allowlist("receipts@stripe.com", ["@stripe.com"])


# ======================================================================================
# 3. Control/NUL/Bidi sanitization, Date overflow, and webhook auth header hardening
# ======================================================================================


def test_control_chars_bidi_and_date_overflow_sanitized_without_500() -> None:
    raw = (
        b"From: =?utf-8?b?QWNtZQA=?= \xe2\x80\xaeAS <faktura@leverandor.no>\r\n"
        b"To: test@myntos.no\r\n"
        b"Subject: Faktura\x00 \xe2\x80\xae1001\r\n"
        b"Message-ID: <msg\x00-1@leverandor.no>\r\n"
        b"Date: Fri, 31 Dec 9999 23:59:59 -1200\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
        b"Kvittering\x00 for \xe2\x80\xae1000 kr betalt.\r\n"
    )
    parsed = email_parser.parse_inbound_email(raw, envelope_from="faktura@leverandor.no")
    assert parsed.sent_at is None
    assert "\x00" not in parsed.subject and "\u202e" not in parsed.subject
    assert "\x00" not in parsed.message_id
    assert parsed.sender_name is None or (
        "\x00" not in parsed.sender_name and "\u202e" not in parsed.sender_name
    )
    assert parsed.body_excerpt is not None
    assert "\x00" not in parsed.body_excerpt and "\u202e" not in parsed.body_excerpt

    cleaned_pdf_text = email_pdf.extract_readable_body_text(
        body_html="<p>Beløp:\x00 \u202e500,00 kr</p>", body_text=None
    )
    assert "\x00" not in cleaned_pdf_text and "\u202e" not in cleaned_pdf_text

    hints = mottak_hints.extract_hints_from_text(
        text="Selger: Acme\x00 \u202eAS\nTotalt å betale: 500,00 kr",
        filename="faktura.pdf",
    )
    assert hints.vendor is not None
    assert "\x00" not in hints.vendor and "\u202e" not in hints.vendor


def test_webhook_auth_rejects_non_ascii_timestamp_and_nul_envelope() -> None:
    now_str = str(int(time.time()))
    sig = "sha256=" + ("a" * 64)
    # Non-ASCII Arabic-Indic digits and leading "+" must be rejected.
    with pytest.raises(InvalidWebhookSignatureError):
        mottak_helpers.parse_webhook_auth_headers(
            timestamp_header=f"+{now_str}", signature_header=sig
        )
    with pytest.raises(InvalidWebhookSignatureError):
        mottak_helpers.parse_webhook_auth_headers(
            timestamp_header="\u0661\u0667" + "\u0660" * 8, signature_header=sig
        )

    with pytest.raises(InvalidWebhookSignatureError):
        mottak_helpers.verify_webhook_signature(
            secret="test-secret",
            sent_at=int(time.time()),
            digest_hex="a" * 64,
            envelope_to="test\x00@myntos.no",
            envelope_from="from@example.no",
            raw_body=b"body",
        )


# ======================================================================================
# 4. Commit-before-side-effects protects committed R2 blobs; pre-commit abort cleans up
# ======================================================================================


def test_upload_side_effect_failure_never_deletes_committed_blobs(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If webhook scheduling raises after commit, committed upload blobs stay intact."""
    from fastapi import BackgroundTasks
    from starlette.requests import Request

    from myntos.domain.webhooks import service as webhook_service

    cid: int = signed_in_company(client)["id"]
    storage = _MemoryStorage()

    async def _boom_webhook(*args: Any, **kwargs: Any) -> list[int]:
        raise RuntimeError("transient webhook failure")

    monkeypatch.setattr(webhook_service, "schedule_event", _boom_webhook)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        scope = {"type": "http", "method": "POST", "path": "/", "headers": [], "app": client.app}
        req = Request(scope)
        bg = BackgroundTasks()

        with pytest.raises(RuntimeError, match="transient webhook failure"):
            await mottak_helpers.upload_and_commit_direct_documents(
                db,
                storage,
                req,
                bg,
                company=company,
                user_email="eier@firma.no",
                user_name="Eier",
                uploads=[("kvittering.pdf", _MINIMAL_PDF)],
                note="Test",
            )

        # Row was committed AND its R2 blob must still exist (never deleted!).
        docs = list(
            await db.scalars(
                select(IncomingMailDocument).where(IncomingMailDocument.company_id == cid)
            )
        )
        assert len(docs) == 1
        assert docs[0].storage_key in storage.blobs
        assert storage.deleted == []

    in_app(client, _run)


def test_ingest_commit_abort_cleans_orphan_blobs(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If commit fails after ingest_inbound_email flushes, uploaded blobs are deleted."""
    from fastapi import BackgroundTasks
    from starlette.requests import Request

    cid: int = signed_in_company(client)["id"]
    storage = _MemoryStorage()

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.is_test = False
        inbox = await mottak_service.ensure_inbox_address(db, company=company)
        inbox.enabled = True
        local_part = inbox.local_part
        await db.commit()

        raw = _raw_email(
            from_header="faktura@leverandor.no",
            auth_header="mx.cloudflare.net; spf=pass; dmarc=pass",
            pdf_bytes=_MINIMAL_PDF,
            message_id="<commit-abort@leverandor.no>",
        )

        real_commit = db.commit
        fail_next = False

        async def _flaky_commit() -> None:
            nonlocal fail_next
            if fail_next:
                raise RuntimeError("db commit failed")
            await real_commit()

        real_ingest = mottak_service.ingest_inbound_email

        async def _spy_ingest(*args: Any, **kwargs: Any) -> Any:
            nonlocal fail_next
            res = await real_ingest(*args, **kwargs)
            fail_next = True
            return res

        monkeypatch.setattr(mottak_service, "ingest_inbound_email", _spy_ingest)
        monkeypatch.setattr(db, "commit", _flaky_commit)

        scope = {"type": "http", "method": "POST", "path": "/", "headers": [], "app": client.app}
        req = Request(scope)
        bg = BackgroundTasks()

        with pytest.raises(RuntimeError, match="db commit failed"):
            await mottak_helpers.ingest_and_commit_inbound_email(
                db,
                storage,
                req,
                bg,
                raw_mime=raw,
                envelope_from="faktura@leverandor.no",
                envelope_to=f"{local_part}@myntos.no",
                domain="myntos.no",
                max_per_hour=500,
                spam_retention_days=30,
            )

        monkeypatch.setattr(db, "commit", real_commit)
        assert storage.blobs == {}
        assert len(storage.deleted) == 1

    in_app(client, _run)


# ======================================================================================
# 5. Spam hourly cap & company-wide rotating-sender spoof cap in spam branch
# ======================================================================================


def test_spam_hourly_cap_and_company_wide_spoof_cap_enforced(client: TestClient) -> None:
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.is_test = False
        inbox = await mottak_service.ensure_inbox_address(db, company=company)
        inbox.enabled = True
        local_part = inbox.local_part
        await db.flush()
        storage = _MemoryStorage()

        # Part A: spam_max_per_hour=2 must cap at 2 even when max_per_hour=500!
        for idx in (1, 2, 3):
            raw = _raw_email(
                from_header=f"promo{idx}@spammer.example",
                subject=f"Promo {idx}",
                body_text=f"Unique spam body text number {idx} with plenty of characters.",
                auth_header="mx.cloudflare.net; spf=pass; dmarc=pass",
                message_id=f"<spam-cap-{idx}@spammer.example>",
            )
            res = await mottak_ingest.ingest_inbound_email(
                db,
                storage,
                raw_mime=raw,
                envelope_from=f"promo{idx}@spammer.example",
                envelope_to=f"{local_part}@myntos.no",
                domain="myntos.no",
                max_per_hour=500,
                spam_max_per_hour=2,
            )
            if idx <= 2:
                assert res.outcome == "accepted"
                assert res.reason == "quarantined_as_spam"
            else:
                assert res.outcome == "rejected"
                assert res.reason == "spam_rate_limited"

        # Part B: rotating forged senders (dmarc=fail) hit company-wide cap (spoof_max * 3 = 3).
        for idx in range(1, 5):
            raw_spoof = _raw_email(
                from_header=f"fake{idx}@spoofed-{idx}.example",
                subject=f"Urgent wire {idx}",
                body_text=f"Unique forged wire request #{idx} from distinct domain.",
                auth_header="mx.cloudflare.net; spf=fail; dkim=fail; dmarc=fail",
                message_id=f"<rot-spoof-{idx}@evil.example>",
            )
            res_s = await mottak_ingest.ingest_inbound_email(
                db,
                storage,
                raw_mime=raw_spoof,
                envelope_from=f"bot{idx}@evil.example",
                envelope_to=f"{local_part}@myntos.no",
                domain="myntos.no",
                max_per_hour=500,
                spam_max_per_hour=60,
                spoof_max_per_hour=1,
            )
            if idx <= 3:
                assert res_s.outcome == "accepted"
            else:
                assert res_s.outcome == "rejected"
                assert res_s.reason == "spoof_rate_limited"

    in_app(client, _run)


# ======================================================================================
# 6. Autopost huge-exponent Decimal bounds, settings drift, and intra-batch duplicates
# ======================================================================================


def test_autopost_huge_exponent_decimal_does_not_500(client: TestClient) -> None:
    assert _parse_decimal("1e100000") is None
    assert _parse_decimal(Decimal("1e500")) is None
    assert _parse_decimal(10**100) is None
    assert _parse_decimal("125.50") == Decimal("125.50")

    dummy_ehf = PeppolIncomingDocument(
        id=1,
        company_id=1,
        transmission_id="t-dec",
        document_type=IncomingDocumentType.FAKTURA,
        invoice_number="INV-DEC",
        issue_date=date(THIS_YEAR, 3, 1),
        seller_name="Test AS",
        seller_peppol_id="0192:910000012",
        currency="NOK",
        net_amount=Decimal("100.00"),
        vat_amount=Decimal("25.00"),
        gross_amount=Decimal("125.00"),
        lines_json=json.dumps(
            [
                {
                    "line_id": "1",
                    "description": "Huge",
                    "net_amount": "1e100000",
                    "vat_percent": 25,
                },
                {
                    "line_id": "2",
                    "description": "NegVAT",
                    "net_amount": "100.00",
                    "vat_percent": -25,
                },
            ]
        ),
        ehf_xml="<Invoice/>",
        ehf_sha256="a" * 64,
        status=IncomingStatus.NY,
        received_at=utc_now(),
    )
    lines, matches_total = autopost_parsing._parse_ehf_lines(dummy_ehf)
    assert len(lines) == 1
    assert lines[0].vat_amount == Decimal("0.00")
    assert matches_total is False

    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        for bad_cap in (Decimal("1e50"), Decimal("10000000.01")):
            with pytest.raises(InvalidAutopostRuleError):
                await autopost_rules.create_rule(
                    db,
                    company=company,
                    user_id=None,
                    supplier_orgnr=CUSTOMER_ORGNR,
                    account_number="6800",
                    tax_code="1",
                    max_amount_nok=bad_cap,
                )

        rule = await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_orgnr=CUSTOMER_ORGNR,
            account_number="6800",
            tax_code="1",
            max_amount_nok=Decimal("5000.00"),
        )
        with pytest.raises(InvalidAutopostRuleError):
            await autopost_rules.update_rule(
                db,
                company=company,
                rule_id=rule.id,
                max_amount_nok=Decimal("1e50"),
                max_amount_set=True,
            )

    in_app(client, _run)


def test_autopost_phase2_holds_on_mode_flip_and_intra_batch_duplicates(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mid-flight settings flips hold safely; batch duplicates never double-post."""
    cid: int = signed_in_company(client)["id"]

    ehf_xml_cn = f"""<?xml version="1.0" encoding="UTF-8"?>
<CreditNote xmlns="urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"
            xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
            xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>CN-DRIFT-1</cbc:ID>
  <cbc:IssueDate>{THIS_YEAR}-03-01</cbc:IssueDate>
  <cbc:CreditNoteTypeCode>381</cbc:CreditNoteTypeCode>
  <cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>
  <cac:AccountingSupplierParty><cac:Party><cac:PartyLegalEntity>
    <cbc:RegistrationName>Leverandor AS</cbc:RegistrationName>
    <cbc:CompanyID>{CUSTOMER_ORGNR}</cbc:CompanyID>
  </cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>
  <cac:LegalMonetaryTotal>
    <cbc:TaxExclusiveAmount currencyID="NOK">1000.00</cbc:TaxExclusiveAmount>
    <cbc:PayableAmount currencyID="NOK">1250.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
</CreditNote>"""

    ehf_xml_inv = f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
         xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
         xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>INV-DUP-1</cbc:ID>
  <cbc:IssueDate>{THIS_YEAR}-03-05</cbc:IssueDate>
  <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>
  <cac:AccountingSupplierParty><cac:Party><cac:PartyLegalEntity>
    <cbc:RegistrationName>Leverandor AS</cbc:RegistrationName>
    <cbc:CompanyID>{CUSTOMER_ORGNR}</cbc:CompanyID>
  </cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>
  <cac:LegalMonetaryTotal>
    <cbc:TaxExclusiveAmount currencyID="NOK">800.00</cbc:TaxExclusiveAmount>
    <cbc:PayableAmount currencyID="NOK">1000.00</cbc:PayableAmount>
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
            min_confidence=Decimal("0.800"),
            max_auto_amount_nok=Decimal("50000.00"),
            require_supplier_rule=True,
            require_vat_registered_supplier=False,
            book_as_supplier_invoice=True,
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_orgnr=CUSTOMER_ORGNR,
            account_number="6800",
            tax_code="1",
        )
        cn_doc = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="rem-cn-drift",
            document_type=IncomingDocumentType.KREDITNOTA,
            invoice_number="CN-DRIFT-1",
            issue_date=date(THIS_YEAR, 3, 1),
            due_date=date(THIS_YEAR, 3, 15),
            seller_name="Leverandor AS",
            seller_orgnr=CUSTOMER_ORGNR,
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("250.00"),
            gross_amount=Decimal("1250.00"),
            ehf_xml=ehf_xml_cn,
            ehf_sha256=hashlib.sha256(ehf_xml_cn.encode()).hexdigest(),
            status=IncomingStatus.NY,
            received_at=utc_now(),
        )
        db.add(cn_doc)
        await db.flush()
        cn_id = cn_doc.id
        await db.commit()

        # Case 1: Flip book_as_supplier_invoice=False mid-flight -> credit note MUST be held!
        storage_a = _MemoryStorage()

        async def _prep_and_flip_mode(stor: Any, *, document: Any) -> Any:
            res = await prepare_incoming_ehf_attachments(stor, document=document)
            await db.execute(
                update(AutopostSettings)
                .where(AutopostSettings.company_id == cid)
                .values(book_as_supplier_invoice=False)
                .execution_options(synchronize_session=False)
            )
            await db.commit()
            return res

        monkeypatch.setattr(
            autopost_posting, "prepare_incoming_ehf_attachments", _prep_and_flip_mode
        )
        res_cn = await autopost_posting.run_autopost_batch(
            db,
            storage_a,
            company=company,
            user_id=None,
            source_kind=AutopostSourceKind.EHF,
            ehf_ids=[cn_id],
            commit=True,
        )
        assert res_cn.booked_count == 0
        assert res_cn.held_count == 1
        assert res_cn.entries[0].decision == AutopostDecision.HOLDT_TILBAKE.value
        assert storage_a.blobs == {}

        # Case 2: Flip require_vat_registered_supplier=True mid-flight -> input VAT MUST be held!
        await db.refresh(company)
        await autopost_rules.update_settings(
            db,
            company=company,
            user_id=None,
            enabled=True,
            require_vat_registered_supplier=False,
            book_as_supplier_invoice=True,
        )
        await db.commit()

        storage_b = _MemoryStorage()

        async def _prep_and_enable_vat_check(stor: Any, *, document: Any) -> Any:
            res = await prepare_incoming_ehf_attachments(stor, document=document)
            await db.execute(
                update(AutopostSettings)
                .where(AutopostSettings.company_id == cid)
                .values(require_vat_registered_supplier=True)
                .execution_options(synchronize_session=False)
            )
            await db.commit()
            return res

        monkeypatch.setattr(
            autopost_posting, "prepare_incoming_ehf_attachments", _prep_and_enable_vat_check
        )
        res_vat = await autopost_posting.run_autopost_batch(
            db,
            storage_b,
            company=company,
            user_id=None,
            source_kind=AutopostSourceKind.EHF,
            ehf_ids=[cn_id],
            commit=True,
        )
        assert res_vat.booked_count == 0
        assert res_vat.held_count == 1
        assert storage_b.blobs == {}

        # Case 3: Two identical invoices in one batch with book_as_supplier_invoice=False
        # (cash-flow mode) -> first posts, second is held as duplicate (NO double-booking!).
        monkeypatch.setattr(
            autopost_posting, "prepare_incoming_ehf_attachments", prepare_incoming_ehf_attachments
        )
        await db.refresh(company)
        await autopost_rules.update_settings(
            db,
            company=company,
            user_id=None,
            enabled=True,
            require_vat_registered_supplier=False,
            book_as_supplier_invoice=False,
        )
        dup1 = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="rem-dup-cf-1",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="INV-DUP-1",
            issue_date=date(THIS_YEAR, 3, 5),
            due_date=date(THIS_YEAR, 3, 20),
            seller_name="Leverandor AS",
            seller_orgnr=CUSTOMER_ORGNR,
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            currency="NOK",
            net_amount=Decimal("800.00"),
            vat_amount=Decimal("200.00"),
            gross_amount=Decimal("1000.00"),
            ehf_xml=ehf_xml_inv,
            ehf_sha256=hashlib.sha256(ehf_xml_inv.encode()).hexdigest(),
            status=IncomingStatus.NY,
            received_at=utc_now(),
        )
        dup2 = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="rem-dup-cf-2",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="INV-DUP-1",
            issue_date=date(THIS_YEAR, 3, 5),
            due_date=date(THIS_YEAR, 3, 20),
            seller_name="Leverandor AS",
            seller_orgnr=CUSTOMER_ORGNR,
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            currency="NOK",
            net_amount=Decimal("800.00"),
            vat_amount=Decimal("200.00"),
            gross_amount=Decimal("1000.00"),
            ehf_xml=ehf_xml_inv,
            ehf_sha256=hashlib.sha256(ehf_xml_inv.encode()).hexdigest(),
            status=IncomingStatus.NY,
            received_at=utc_now(),
        )
        db.add_all([dup1, dup2])
        await db.flush()
        d1_id, d2_id = dup1.id, dup2.id
        await db.commit()

        storage_c = _MemoryStorage()
        res_dup = await autopost_posting.run_autopost_batch(
            db,
            storage_c,
            company=company,
            user_id=None,
            source_kind=AutopostSourceKind.EHF,
            ehf_ids=[d1_id, d2_id],
            commit=True,
        )
        assert res_dup.booked_count == 1
        assert res_dup.held_count == 1
        assert res_dup.failed_count == 0
        held_entry = next(
            e for e in res_dup.entries if e.decision == AutopostDecision.HOLDT_TILBAKE.value
        )
        assert "duplikat" in held_entry.reason.lower()

    in_app(client, _run)


def test_evaluate_mail_normalises_own_orgnr_before_picking_supplier(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Buyer's own orgnr formatted as NO...MVA must never be selected as supplier_orgnr."""
    from myntos import ext
    from myntos.domain.bilag import text as bilag_text

    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        assert company.orgnr is not None
        own_mva = f"NO{company.orgnr}MVA"

        storage = _MemoryStorage()
        key = await storage.save(
            content=_MINIMAL_PDF, filename="bill.pdf", content_type="application/pdf"
        )
        mail_doc = IncomingMailDocument(
            company_id=company.id,
            message_id="<orgnr-norm@leverandor.no>",
            attachment_index=0,
            sender_email="faktura@leverandor.no",
            sender_name="Leverandor AS",
            envelope_from="faktura@leverandor.no",
            recipient_address="test@myntos.no",
            subject="Faktura",
            spf_result="pass",
            dkim_result="pass",
            dmarc_result="pass",
            filename="bill.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256=hashlib.sha256(_MINIMAL_PDF).hexdigest(),
            storage_key=key,
            status=MailDocumentStatus.NY,
            received_at=utc_now(),
        )
        db.add(mail_doc)
        await db.flush()

        async def _fake_extract(raw: bytes, **kwargs: Any) -> bilag_text.ExtractedText:
            return bilag_text.ExtractedText(
                text=f"Til: {own_mva}\nFra: {CUSTOMER_ORGNR}", page_count=1, title=""
            )

        def _fake_interpret(*args: Any, **kwargs: Any) -> ext.MailPdfReading:
            return ext.MailPdfReading(
                seller_name="Leverandor AS",
                orgnrs=(own_mva, CUSTOMER_ORGNR),
                gross_amount=Decimal("1000.00"),
                net_amount=Decimal("800.00"),
                vat_amount=Decimal("200.00"),
                invoice_date=date(THIS_YEAR, 3, 1),
                invoice_number="INV-99",
            )

        monkeypatch.setattr(bilag_text, "extract_text_isolated", _fake_extract)
        monkeypatch.setattr(ext, "interpret_mail_pdf", _fake_interpret)

        settings = await autopost_rules.get_settings(db, company=company)
        (
            valid_accounts,
            valid_tax_codes,
            active_dims,
        ) = await autopost_gates._load_valid_purchase_accounts_and_tax(db, company)
        ev = await autopost_eval._evaluate_mail_document(
            db,
            storage,
            company=company,
            settings=settings,
            rules=[],
            valid_accounts=valid_accounts,
            valid_tax_codes=valid_tax_codes,
            active_dim_ids=active_dims,
            mail_doc=mail_doc,
            member_emails=frozenset(),
            allowed_senders=["@leverandor.no"],
        )
        assert ev.supplier_orgnr == CUSTOMER_ORGNR

    in_app(client, _run)
