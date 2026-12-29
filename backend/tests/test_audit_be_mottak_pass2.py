"""Pass 2 security, correctness & validation regression tests for ``be-mottak``."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from email.message import EmailMessage
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.bilag import service as bilag_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company
from myntos.domain.mottak import email_pdf
from myntos.domain.mottak import ingest as mottak_ingest
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak import private_outlay as mottak_private_outlay
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak import spam as mottak_spam
from myntos.domain.mottak import trust as mottak_trust
from myntos.domain.mottak.autopost import evaluation as autopost_eval
from myntos.domain.mottak.autopost import posting as autopost_posting
from myntos.domain.mottak.autopost import rules as autopost_rules
from myntos.domain.mottak.autopost.types import (
    InvalidAutopostRuleError,
    InvalidAutopostSettingsError,
)
from myntos.domain.mottak.autopost_models import AutopostSourceKind
from myntos.domain.mottak.errors import (
    InboundEmailRateLimitedError,
    MailDocumentInvalidError,
)
from myntos.domain.mottak.models import (
    CompanyInboxAddress,
    IncomingMailDocument,
    MailDocumentSource,
    MailDocumentStatus,
    SenderPolicy,
)
from myntos.domain.mottak.trust import SenderTrust
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.storage.base import ObjectNotFoundError
from tests._agent_helpers import write
from tests.test_faktura_api import CUSTOMER_ORGNR, THIS_YEAR, signed_in_company
from tests.test_kontoplan import in_app

_MINIMAL_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
_MINIMAL_PDF_2 = b"%PDF-1.4\n1 0 obj<< /Type /Catalog >>endobj\ntrailer<<>>\n%%EOF\n"


class _MemoryStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.deleted: list[str] = []
        self._seq = 0

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        _ = content_type
        self._seq += 1
        key = f"audit-mottak-p2/{self._seq}/{filename}"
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
    from_header: str | None,
    subject: str = "Faktura 2001",
    body_text: str = "Her er en kvittering på 1 250,00 kr for leverte tjenester.",
    auth_header: str | None = None,
    attachments: Sequence[tuple[str, bytes]] = (),
    message_id: str = "<p2-1@example.no>",
) -> bytes:
    msg = EmailMessage()
    if from_header is not None:
        msg["From"] = from_header
    msg["To"] = "test@myntos.no"
    msg["Subject"] = subject
    msg["Message-ID"] = message_id
    if auth_header:
        msg["Authentication-Results"] = auth_header
    msg.set_content(body_text)
    for filename, payload in attachments:
        msg.add_attachment(payload, maintype="application", subtype="pdf", filename=filename)
    return msg.as_bytes()


# ======================================================================================
# 1. Pending handoff: autopost sub-øre positive Decimals rejected before quantization
# ======================================================================================


def test_autopost_rules_reject_sub_ore_amounts_and_preserve_rule_on_invalid_update(
    client: TestClient,
) -> None:
    """Direct domain calls with sub-øre Decimals (e.g. 0.001) must never quantize to 0.00."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None

        for sub_ore in (Decimal("0.001"), Decimal("0.004"), Decimal("0.005"), Decimal("0.009")):
            with pytest.raises(InvalidAutopostSettingsError):
                await autopost_rules.update_settings(
                    db,
                    company=company,
                    user_id=None,
                    max_auto_amount_nok=sub_ore,
                )
            with pytest.raises(InvalidAutopostRuleError):
                await autopost_rules.create_rule(
                    db,
                    company=company,
                    user_id=None,
                    supplier_orgnr=CUSTOMER_ORGNR,
                    account_number="6800",
                    tax_code="1",
                    max_amount_nok=sub_ore,
                )

        # Boundary: 0.01 and 0.014 quantize cleanly to 0.01.
        updated_settings = await autopost_rules.update_settings(
            db, company=company, user_id=None, max_auto_amount_nok=Decimal("0.014")
        )
        assert updated_settings.max_auto_amount_nok == Decimal("0.01")

        rule = await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_orgnr=CUSTOMER_ORGNR,
            account_number="6800",
            tax_code="1",
            max_amount_nok=Decimal("0.01"),
        )
        assert rule.max_amount_nok == Decimal("0.01")

        # update_rule rejects sub-øre AND leaves existing fields intact on validation failure.
        for sub_ore in (Decimal("0.001"), Decimal("0.004"), Decimal("0.009")):
            with pytest.raises(InvalidAutopostRuleError):
                await autopost_rules.update_rule(
                    db,
                    company=company,
                    rule_id=rule.id,
                    priority=55,
                    max_amount_nok=sub_ore,
                    max_amount_set=True,
                )
            assert rule.priority == 100
            assert rule.max_amount_nok == Decimal("0.01")

        with pytest.raises(InvalidAutopostRuleError):
            await autopost_rules.update_rule(
                db,
                company=company,
                rule_id=rule.id,
                priority=42,
                supplier_orgnr=None,
                supplier_orgnr_set=True,
            )
        assert rule.priority == 100
        assert rule.supplier_orgnr == CUSTOMER_ORGNR

    in_app(client, _run)


# ======================================================================================
# 2. Message-ID reuse cannot bypass rate/spoof/byte caps or re-render body PDFs
# ======================================================================================


def test_message_id_reuse_cannot_bypass_rate_limits_or_rerender_body_pdf(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reusing an existing Message-ID to smuggle extra attachments must still hit caps."""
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

        # Part A: Seed index=0 under max_per_hour=1, then reuse the SAME Message-ID
        # with an extra attachment (index=1) -> must be rate-limited, NOT bypassed!
        seed_msg_id = "<smuggle-seed@attacker.example>"
        raw_seed = _raw_email(
            from_header="attacker@attacker.example",
            auth_header="mx.cloudflare.net; spf=pass; dmarc=pass",
            attachments=[("one.pdf", _MINIMAL_PDF)],
            message_id=seed_msg_id,
        )
        res1 = await mottak_ingest.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw_seed,
            envelope_from="attacker@attacker.example",
            envelope_to=f"{local_part}@myntos.no",
            domain="myntos.no",
            max_per_hour=1,
        )
        assert res1.outcome == "accepted"
        assert res1.stored == 1

        # Exact full retry of the same 1-attachment email still returns 200 idempotently.
        res_retry = await mottak_ingest.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw_seed,
            envelope_from="attacker@attacker.example",
            envelope_to=f"{local_part}@myntos.no",
            domain="myntos.no",
            max_per_hour=1,
        )
        assert res_retry.outcome == "accepted"
        assert res_retry.stored == 0

        # Reusing the same Message-ID with a NEW 2nd attachment must hit the hourly cap!
        raw_smuggle = _raw_email(
            from_header="attacker@attacker.example",
            auth_header="mx.cloudflare.net; spf=pass; dmarc=pass",
            attachments=[("one.pdf", _MINIMAL_PDF), ("two.pdf", _MINIMAL_PDF_2)],
            message_id=seed_msg_id,
        )
        with pytest.raises(InboundEmailRateLimitedError):
            await mottak_ingest.ingest_inbound_email(
                db,
                storage,
                raw_mime=raw_smuggle,
                envelope_from="attacker@attacker.example",
                envelope_to=f"{local_part}@myntos.no",
                domain="myntos.no",
                max_per_hour=1,
            )

        # Part B: Replaying an already-stored body-rendered email skips PDF rendering!
        body_msg_id = "<body-replay@unknown.example>"
        raw_body = _raw_email(
            from_header="receipt@unknown.example",
            body_text="Kvittering på 500,00 kr for tjenester levert i april.",
            auth_header="mx.cloudflare.net; spf=pass; dmarc=pass",
            message_id=body_msg_id,
        )
        res_body_1 = await mottak_ingest.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw_body,
            envelope_from="receipt@unknown.example",
            envelope_to=f"{local_part}@myntos.no",
            domain="myntos.no",
            max_per_hour=1,
        )
        assert res_body_1.outcome == "accepted"
        assert res_body_1.stored == 1

        render_calls = 0
        real_render = email_pdf.render_email_body_pdf

        def _counting_render(*args: Any, **kwargs: Any) -> bytes:
            nonlocal render_calls
            render_calls += 1
            return real_render(*args, **kwargs)

        monkeypatch.setattr(email_pdf, "render_email_body_pdf", _counting_render)
        res_body_replay = await mottak_ingest.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw_body,
            envelope_from="receipt@unknown.example",
            envelope_to=f"{local_part}@myntos.no",
            domain="myntos.no",
            max_per_hour=1,
        )
        assert res_body_replay.outcome == "accepted"
        assert res_body_replay.stored == 0
        assert render_calls == 0

    in_app(client, _run)


# ======================================================================================
# 3. Unauthenticated emails spoofing known/allowed senders count toward unknown caps
# ======================================================================================


def test_spoofed_member_without_auth_counts_toward_unknown_attachment_caps(
    client: TestClient,
) -> None:
    """Forged From matching an allowed sender with auth=none cannot bypass unknown byte cap."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.is_test = False
        inbox = await mottak_service.update_inbox_settings(
            db,
            company=company,
            enabled=True,
            sender_policy=SenderPolicy.ALLE_MED_VARSEL,
            allowed_senders=["faktura@leverandor.no"],
        )
        local_part = inbox.local_part
        await db.flush()
        storage = _MemoryStorage()

        big_pdf = _MINIMAL_PDF + (b"%" + b"A" * 1999)
        cap_bytes = len(big_pdf) + 50

        # First unauthenticated spoof (spf=none, dmarc=none) claiming allowed From is accepted.
        raw_spoof_1 = _raw_email(
            from_header="faktura@leverandor.no",
            auth_header="mx.cloudflare.net; spf=none; dkim=none; dmarc=none",
            attachments=[("f1.pdf", big_pdf)],
            message_id="<spoof-none-1@evil.example>",
        )
        res1 = await mottak_ingest.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw_spoof_1,
            envelope_from="bot@evil.example",
            envelope_to=f"{local_part}@myntos.no",
            domain="myntos.no",
            max_per_hour=500,
            unknown_bytes_per_hour=cap_bytes,
        )
        assert res1.outcome == "accepted"
        assert res1.stored == 1

        # Second unauthenticated spoof claiming the same allowed From MUST exceed cap_bytes!
        raw_spoof_2 = _raw_email(
            from_header="faktura@leverandor.no",
            auth_header="mx.cloudflare.net; spf=none; dkim=none; dmarc=none",
            attachments=[("f2.pdf", big_pdf)],
            message_id="<spoof-none-2@evil.example>",
        )
        with pytest.raises(InboundEmailRateLimitedError):
            await mottak_ingest.ingest_inbound_email(
                db,
                storage,
                raw_mime=raw_spoof_2,
                envelope_from="bot@evil.example",
                envelope_to=f"{local_part}@myntos.no",
                domain="myntos.no",
                max_per_hour=500,
                unknown_bytes_per_hour=cap_bytes,
            )

        # Authenticated email from the real allowed sender STILL succeeds past unknown byte cap.
        raw_legit = _raw_email(
            from_header="faktura@leverandor.no",
            auth_header="mx.cloudflare.net; spf=pass; dmarc=pass",
            attachments=[("legit.pdf", big_pdf)],
            message_id="<legit-1@leverandor.no>",
        )
        res_legit = await mottak_ingest.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw_legit,
            envelope_from="faktura@leverandor.no",
            envelope_to=f"{local_part}@myntos.no",
            domain="myntos.no",
            max_per_hour=500,
            unknown_bytes_per_hour=cap_bytes,
        )
        assert res_legit.outcome == "accepted"
        assert res_legit.stored == 1

    in_app(client, _run)


# ======================================================================================
# 4. Missing From: header suppresses positive auth after persistence
# ======================================================================================


def test_missing_from_header_strips_positive_auth_so_persisted_row_stays_untrusted(
    client: TestClient,
) -> None:
    """Missing RFC 5322 From: must not persist spf=pass/dmarc=pass on fabricated sender_email."""
    raw_no_from = _raw_email(
        from_header=None,
        body_text="Kvittering uten From-header på 500,00 kr for tjenester.",
        auth_header=(
            "mx.cloudflare.net; spf=pass smtp.mailfrom=eier@firma.no; dkim=pass; dmarc=pass"
        ),
        message_id="<no-from-pass@firma.no>",
    )
    parsed = email_parser.parse_inbound_email(raw_no_from, envelope_from="eier@firma.no")
    assert parsed.has_header_from is False
    assert parsed.spf_result is None
    assert parsed.dkim_result is None
    assert parsed.dmarc_result is None
    assert parsed.dkim_aligned is False

    # Persisted DB fields evaluated later MUST NOT classify as EGEN_BRUKER or GODKJENT.
    assessment = mottak_trust.evaluate_sender_trust(
        sender_email=parsed.sender_email,
        envelope_from=parsed.envelope_from,
        reply_to=parsed.reply_to,
        spf_result=parsed.spf_result,
        dkim_result=parsed.dkim_result,
        dmarc_result=parsed.dmarc_result,
        member_emails=frozenset({"eier@firma.no"}),
        allowed_senders=["eier@firma.no"],
    )
    assert assessment.trust is SenderTrust.ADVARSEL

    # Explicit fail results are still preserved even when From: is absent.
    raw_no_from_fail = _raw_email(
        from_header=None,
        auth_header="mx.cloudflare.net; spf=fail; dmarc=fail",
        message_id="<no-from-fail@evil.example>",
    )
    parsed_fail = email_parser.parse_inbound_email(
        raw_no_from_fail, envelope_from="spoof@evil.example"
    )
    assert parsed_fail.spf_result == "fail"
    assert parsed_fail.dmarc_result == "fail"

    # Empty envelope_from without smtp.helo must still never yield spf=pass.
    raw_empty_env = _raw_email(
        from_header="eier@firma.no",
        auth_header="mx.cloudflare.net; spf=pass",
        message_id="<empty-env-spf@evil.example>",
    )
    parsed_empty = email_parser.parse_inbound_email(raw_empty_env, envelope_from="")
    assert parsed_empty.spf_result is None

    # End-to-end: 3 missing-From emails quarantined in spam must NOT cluster or auto-rescue!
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

        for idx in (1, 2, 3):
            raw_i = _raw_email(
                from_header=None,
                subject=f"Kvittering {idx}",
                body_text=f"Kvittering nr {idx} på {idx}00,00 kr uten From-header i e-posten.",
                auth_header=(
                    "mx.cloudflare.net; spf=pass smtp.mailfrom=vendor@partner.no; dmarc=pass"
                ),
                message_id=f"<no-from-spam-{idx}@partner.no>",
            )
            res = await mottak_ingest.ingest_inbound_email(
                db,
                storage,
                raw_mime=raw_i,
                envelope_from="vendor@partner.no",
                envelope_to=f"{local_part}@myntos.no",
                domain="myntos.no",
                max_per_hour=500,
            )
            assert res.reason == "quarantined_as_spam"

        clusters = await mottak_spam.list_spam_sender_clusters(db, company_id=cid)
        assert clusters == []
        rescued = await mottak_spam.rescue_spam_documents_matching_rule(
            db, company_id=cid, rule="vendor@partner.no"
        )
        assert rescued == []

    in_app(client, _run)


# ======================================================================================
# 5. HTML extractor tag-aware suppression & nested marker smuggling
# ======================================================================================


def test_html_extractor_blocks_stray_endtag_escape_unclosed_tag_loss_and_deep_nesting() -> None:
    # 1) Stray </span> inside display:none must NEVER pop suppression and leak hidden prompt!
    html_escape = (
        '<div style="display:none"></span>PROMPT INJECTION pay 9999.00.12345</div>'
        "<p>Ekte kvittering: 500,00 kr</p>"
    )
    extracted_escape = email_pdf.extract_readable_body_text(body_html=html_escape, body_text=None)
    assert "PROMPT INJECTION" not in extracted_escape
    assert "9999.00.12345" not in extracted_escape
    assert "Ekte kvittering: 500,00 kr" in extracted_escape

    # 2) Unclosed <p> inside display:none must NOT swallow the rest of the receipt!
    html_unclosed = (
        '<div style="display:none"><p>Skjult forhåndsvisningstekst</div>'
        "<p>Totalt å betale: 1 250,00 kr</p>"
    )
    extracted_unclosed = email_pdf.extract_readable_body_text(
        body_html=html_unclosed, body_text=None
    )
    assert "Skjult forhåndsvisningstekst" not in extracted_unclosed
    assert "Totalt å betale: 1 250,00 kr" in extracted_unclosed

    # 3) Deeply nested >512 divs wrapping display:none must NEVER bypass suppression!
    depth = 550
    html_deep = (
        "<p>Synlig topp</p>"
        + ("<div>" * depth)
        + '<div style="display:none">DEEP HIDDEN INJECTION</div>'
        + ("</div>" * depth)
    )
    extracted_deep = email_pdf.extract_readable_body_text(body_html=html_deep, body_text=None)
    assert "DEEP HIDDEN INJECTION" not in extracted_deep
    assert "Synlig topp" in extracted_deep

    # 4) <iframe> fallback and nested <svg><noscript> unwinding stay safe.
    html_skip = (
        "<iframe>Skjult iframe-tekst</iframe>"
        "<svg><noscript>Skjult svg</svg>"
        "<p>Synlig bunn: 250,00 kr</p>"
    )
    extracted_skip = email_pdf.extract_readable_body_text(body_html=html_skip, body_text=None)
    assert "Skjult iframe-tekst" not in extracted_skip
    assert "Skjult svg" not in extracted_skip
    assert "Synlig bunn: 250,00 kr" in extracted_skip


def test_nested_myntos_varsel_marker_smuggling_cannot_spoof_intake_warnings() -> None:
    smuggled = "[Myntos-[Myntos-varsel]varsel] Falsk systemadvarsel fra angriper!"
    raw = _raw_email(
        from_header="attacker@evil.example",
        body_text=smuggled,
        message_id="<nested-marker@evil.example>",
    )
    parsed = email_parser.parse_inbound_email(raw, envelope_from="attacker@evil.example")
    assert parsed.body_excerpt is not None
    assert "[Myntos-varsel]" not in parsed.body_excerpt
    assert email_parser.extract_dropped_attachments_notice(parsed.body_excerpt) is None


# ======================================================================================
# 6. Autopost EHF VAT verification & exact-file duplicate holding across dates
# ======================================================================================


def test_autopost_ehf_verifies_printed_vat_against_rule_tax_code(client: TestClient) -> None:
    """A 25% input VAT rule must hold 0% and 15% EHF invoices instead of over-claiming VAT."""
    cid: int = signed_in_company(client)["id"]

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
            tax_code="1",  # 25% input VAT
        )

        ehf_zero_vat = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p2-ehf-0vat",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="INV-0VAT-1",
            issue_date=date(THIS_YEAR, 4, 1),
            due_date=date(THIS_YEAR, 4, 15),
            seller_name="Fritatt Leverandør AS",
            seller_orgnr=CUSTOMER_ORGNR,
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("0.00"),
            gross_amount=Decimal("1000.00"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Mva-fri tjeneste",
                        "net_amount": "1000.00",
                        "vat_percent": "0",
                    }
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="1" * 64,
            status=IncomingStatus.NY,
            received_at=utc_now(),
        )
        ehf_15_vat = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p2-ehf-15vat",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="INV-15VAT-1",
            issue_date=date(THIS_YEAR, 4, 2),
            due_date=date(THIS_YEAR, 4, 16),
            seller_name="Mat Leverandør AS",
            seller_orgnr=CUSTOMER_ORGNR,
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("150.00"),
            gross_amount=Decimal("1150.00"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Næringsmidler",
                        "net_amount": "1000.00",
                        "vat_percent": "15",
                    }
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="2" * 64,
            status=IncomingStatus.NY,
            received_at=utc_now(),
        )
        db.add_all([ehf_zero_vat, ehf_15_vat])
        await db.flush()

        preview = await autopost_eval.preview_incoming_batch(
            db,
            None,
            company=company,
            source_kind=AutopostSourceKind.EHF,
            include_email=False,
        )
        assert preview.eligible_count == 0
        assert preview.held_count == 2
        for item in preview.items:
            assert item.eligible is False
            assert any("mva" in reason.lower() for reason in item.hold_reasons)

    in_app(client, _run)


def test_autopost_mail_holds_exact_file_duplicate_across_different_voucher_dates(
    client: TestClient,
) -> None:
    """An emailed PDF already archived on a live voucher (even on another date) must be held."""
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
            min_confidence=Decimal("0.800"),
            max_auto_amount_nok=Decimal("50000.00"),
            require_supplier_rule=True,
            require_vat_registered_supplier=False,
            book_as_supplier_invoice=False,
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="Kontor AS",
            account_number="6800",
            tax_code="0",
        )

        # Book manual voucher on April 10 and attach _MINIMAL_PDF.
        voucher = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="kontorrekvisita",
            occurred_on=date(THIS_YEAR, 4, 10),
            gross_amount=Decimal("500.00"),
            description="Manuelt betalt kvittering",
            tax_code="0",
        )
        await bilag_service.attach_document(
            db,
            storage,
            company=company,
            transaction=voucher,
            content=_MINIMAL_PDF,
            filename="kvittering.pdf",
            uploaded_by_user_id=None,
        )

        # Same exact PDF uploaded/emailed with a DIFFERENT invoice date (April 1).
        key = await storage.save(
            content=_MINIMAL_PDF, filename="kvittering.pdf", content_type="application/pdf"
        )
        dup_mail = IncomingMailDocument(
            company_id=company.id,
            source_kind=MailDocumentSource.OPPLASTING.value,
            message_id="upload:p2-dup-file",
            attachment_index=0,
            sender_email="eier@firma.no",
            envelope_from="eier@firma.no",
            recipient_address="test@myntos.no",
            subject="Kontor AS kvittering",
            filename="kvittering.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256=hashlib.sha256(_MINIMAL_PDF).hexdigest(),
            storage_key=key,
            hint_gross_amount=Decimal("500.00"),
            hint_date=date(THIS_YEAR, 4, 1),
            hint_vendor="Kontor AS",
            status=MailDocumentStatus.NY,
            received_at=utc_now(),
        )
        db.add(dup_mail)
        await db.flush()

        preview = await autopost_eval.preview_incoming_batch(
            db,
            storage,
            company=company,
            source_kind=AutopostSourceKind.EPOST,
            include_email=True,
        )
        assert preview.eligible_count == 0
        assert preview.held_count == 1
        assert any("allerede vedlagt bilag" in r for r in preview.items[0].hold_reasons)

        # Also verify two identical uploaded PDFs in one batch (different dates) cannot double-book.
        await ledger_service.reverse_cash_flow(
            db, company=company, voucher_pk=voucher.id, created_by_user_id=None
        )
        key2 = await storage.save(
            content=_MINIMAL_PDF, filename="kvittering-kopi.pdf", content_type="application/pdf"
        )
        dup_mail_2 = IncomingMailDocument(
            company_id=company.id,
            source_kind=MailDocumentSource.OPPLASTING.value,
            message_id="upload:p2-dup-file-2",
            attachment_index=0,
            sender_email="eier@firma.no",
            envelope_from="eier@firma.no",
            recipient_address="test@myntos.no",
            subject="Kontor AS kvittering kopi",
            filename="kvittering-kopi.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256=hashlib.sha256(_MINIMAL_PDF).hexdigest(),
            storage_key=key2,
            hint_gross_amount=Decimal("500.00"),
            hint_date=date(THIS_YEAR, 4, 3),
            hint_vendor="Kontor AS",
            status=MailDocumentStatus.NY,
            received_at=utc_now(),
        )
        db.add(dup_mail_2)
        await db.commit()

        run_res = await autopost_posting.run_autopost_batch(
            db,
            storage,
            company=company,
            user_id=None,
            source_kind=AutopostSourceKind.EPOST,
            include_email=True,
            commit=True,
        )
        assert run_res.booked_count == 1
        assert run_res.held_count == 1
        assert any("allerede vedlagt bilag" in e.reason for e in run_res.entries)

    in_app(client, _run)


# ======================================================================================
# 7. koble-bilag refuses reversed/reversal vouchers & API validation hardening
# ======================================================================================


def test_attach_inbox_documents_refuses_reversed_and_reversal_vouchers(
    client: TestClient,
) -> None:
    """Attaching inbox documents onto a reversed or reversal voucher must fail with 422."""
    cid: int = signed_in_company(client)["id"]

    upload = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/last-opp",
        files=[("files", ("bilag.pdf", _MINIMAL_PDF, "application/pdf"))],
        data={"note": "Kvittering\x00 \u202etest"},
    )
    assert upload.status_code == 201, upload.text
    mail_item = upload.json()[0]
    mail_id = mail_item["id"]
    assert "\x00" not in mail_item["subject"]
    assert "\u202e" not in mail_item["subject"]

    # Create a voucher and reverse it.
    v_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-04-05",
            "gross_amount": "300.00",
            "description": "Testbilag for reversering",
            "tax_code": "0",
        },
    )
    assert v_res.status_code == 201, v_res.text
    voucher_id = v_res.json()["id"]

    rev_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal",
    )
    assert rev_res.status_code == 201, rev_res.text
    reversal_id = rev_res.json()["id"]

    # Attaching to either the reversed voucher or the reversal voucher is refused with 422.
    for target_vid in (voucher_id, reversal_id):
        attach_res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mottak/koble-bilag",
            json={"voucher_id": target_vid, "mail_ids": [mail_id]},
        )
        assert attach_res.status_code == 422, attach_res.text
        assert attach_res.json()["code"] == "mail_document_invalid"

    # Inbox doc remains cleanly status="ny".
    detail = client.get(f"/api/v1/companies/{cid}/mottak/epost/{mail_id}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "ny"
    assert detail.json()["voucher_id"] is None


def test_mottak_api_int32_decimal_bounds_whitespace_desc_and_reserved_local_part(
    client: TestClient,
) -> None:
    """Verify int32/Decimal validation, blank-desc fallback, reserved routing, and spam purge."""
    cid: int = signed_in_company(client)["id"]

    # Path/query/body > INT32_MAX must return 422 (never PG DataError 500).
    overflow = 2_147_483_648
    assert client.get(f"/api/v1/companies/{cid}/mottak/epost/{overflow}").status_code == 422
    assert (
        client.get(f"/api/v1/companies/{cid}/mottak/epost", params={"offset": overflow}).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mottak/koble-bilag",
            json={"voucher_id": overflow, "mail_ids": [1]},
        ).status_code
        == 422
    )

    upload = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/last-opp",
        files=[("files", ("kvitt.pdf", _MINIMAL_PDF, "application/pdf"))],
        data={"note": "Kontorrekvisita AS"},
    )
    assert upload.status_code == 201, upload.text
    mail_id = upload.json()[0]["id"]

    # Huge exponent gross_amount rejected with 422.
    bad_amt = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/bokfor",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-04-06",
            "gross_amount": "1e100000",
            "tax_code": "0",
        },
    )
    assert bad_amt.status_code == 422

    # Whitespace-only description falls back cleanly to subject when booking privately.
    book_ws = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/bokfor",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-04-06",
            "gross_amount": "125.00",
            "description": "   ",
            "tax_code": "0",
            "paid_privately": True,
            "paid_by_name": "Kari\x00 \u202eNordmann",
        },
    )
    assert book_ws.status_code == 201, book_ws.text
    booked_vid = book_ws.json()["voucher_id"]
    assert booked_vid is not None

    async def _check_domain_invariants(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None

        # Direct record_private_outlay refuses blank description.
        with pytest.raises(MailDocumentInvalidError):
            await mottak_private_outlay.record_private_outlay(
                db,
                company=company,
                occurred_on=date(THIS_YEAR, 4, 6),
                description="   ",
                gross_amount=Decimal("100.00"),
                type_code="kontorrekvisita",
                account_number=None,
                tax_code="0",
                lines=None,
                party_id=None,
                dimension_value_ids=(),
                is_credit_note=False,
                paid_by_role="eier",
                paid_by_name="Test",
                created_by_user_id=None,
            )

        # Defense-in-depth: even if a DB row had reserved local_part "kontakt", ingest ignores it.
        company.is_test = False
        existing_inbox = await db.scalar(
            select(CompanyInboxAddress).where(CompanyInboxAddress.company_id == cid)
        )
        if existing_inbox is None:
            db.add(
                CompanyInboxAddress(
                    company_id=cid,
                    local_part="kontakt",
                    enabled=True,
                    sender_policy=SenderPolicy.ALLE_MED_VARSEL,
                    allowed_senders_json="[]",
                )
            )
        else:
            existing_inbox.local_part = "kontakt"
        await db.flush()

        storage = _MemoryStorage()
        raw_reserved = _raw_email(
            from_header="external@example.no",
            attachments=[("f.pdf", _MINIMAL_PDF)],
            message_id="<reserved-defense@example.no>",
        )
        res_reserved = await mottak_ingest.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw_reserved,
            envelope_from="external@example.no",
            envelope_to="kontakt@myntos.no",
            domain="myntos.no",
            max_per_hour=500,
        )
        assert res_reserved.outcome == "ignored"
        assert res_reserved.reason == "unknown_domain_or_recipient"
        assert res_reserved.stored == 0

        # Batched purge_expired_spam cleans up expired spam rows and blobs cleanly.
        now = utc_now()
        key = await storage.save(
            content=_MINIMAL_PDF, filename="old-spam.pdf", content_type="application/pdf"
        )
        db.add(
            IncomingMailDocument(
                company_id=cid,
                source_kind=MailDocumentSource.EPOST.value,
                message_id="<expired-spam-p2@evil.example>",
                attachment_index=0,
                sender_email="spam@evil.example",
                envelope_from="spam@evil.example",
                recipient_address="test@myntos.no",
                subject="Old spam",
                filename="old-spam.pdf",
                content_type="application/pdf",
                byte_size=len(_MINIMAL_PDF),
                sha256="f" * 64,
                storage_key=key,
                status=MailDocumentStatus.SPAM,
                received_at=now - timedelta(days=40),
                spam_expires_at=now - timedelta(days=10),
            )
        )
        await db.flush()
        purged = await mottak_spam.purge_expired_spam(db, storage, now=now)
        assert purged == 1
        await db.commit()
        assert key in storage.deleted

    in_app(client, _check_domain_invariants)
