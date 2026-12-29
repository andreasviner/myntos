"""Pass 7 concurrency, multi-line MVA, batch scoping & hints tests for ``be-mottak``."""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from myntos import ext
from myntos.api.v1 import mottak_helpers
from myntos.core import i18n as core_i18n
from myntos.core.clock import utc_now
from myntos.domain.ledger.models import Company
from myntos.domain.mottak import hints as mottak_hints
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.autopost import evaluation as autopost_eval
from myntos.domain.mottak.autopost import posting as autopost_posting
from myntos.domain.mottak.autopost import rules as autopost_rules
from myntos.domain.mottak.autopost_models import (
    AutopostDecision,
    AutopostSourceKind,
    SupplierCodingRule,
)
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentSource, MailDocumentStatus
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.storage.base import ObjectNotFoundError
from tests.test_faktura_api import THIS_YEAR, signed_in_company
from tests.test_kontoplan import in_app

_MINIMAL_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
_MINIMAL_PDF_2 = b"%PDF-1.4\n2 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class _MemoryStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.deleted: list[str] = []
        self.loaded: list[str] = []
        self._seq = 0

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        _ = content_type
        self._seq += 1
        key = f"audit-mottak-p7/{self._seq}/{filename}"
        self.blobs[key] = content
        return key

    async def save_derived(self, key: str, *, content: bytes, content_type: str) -> None:
        _ = content_type
        self.blobs[key] = content

    async def load(self, key: str) -> bytes:
        self.loaded.append(key)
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
# 1. Multi-line EHF document-level VAT consistency (merverdiavgiftsloven § 8-1)
# ======================================================================================


def test_autopost_multiline_ehf_holds_on_doc_vat_overclaim_and_allows_partial_waiver(
    client: TestClient,
) -> None:
    """Multi-line EHF coding cannot exceed printed TaxTotal VAT, while allowing code-0 waivers."""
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
            supplier_name_contains="MultiMva AS",
            line_keyword="lisens",
            account_number="6810",
            tax_code="1",
            priority=10,
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="MultiMva AS",
            line_keyword="frakt",
            account_number="6800",
            tax_code="1",
            priority=20,
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="MultiMva AS",
            line_keyword="servering",
            account_number="7140",
            tax_code="0",
            priority=30,
        )
        now = utc_now()

        lines_both_25 = json.dumps(
            [
                {
                    "line_id": "1",
                    "description": "Lisens",
                    "net_amount": "600.00",
                    "vat_percent": "25.00",
                },
                {
                    "line_id": "2",
                    "description": "Frakt",
                    "net_amount": "400.00",
                    "vat_percent": "25.00",
                },
            ]
        )
        lines_partial_waiver = json.dumps(
            [
                {
                    "line_id": "1",
                    "description": "Lisens",
                    "net_amount": "600.00",
                    "vat_percent": "25.00",
                },
                {
                    "line_id": "2",
                    "description": "Servering",
                    "net_amount": "400.00",
                    "vat_percent": "25.00",
                },
            ]
        )

        # A: 2-line 25% EHF whose TaxTotal is 0.00 kr (net=1250, vat=0, gross=1250) MUST hold!
        ehf_zero_doc_vat = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p7-ehf-zero-doc-vat",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P7-ZERO-VAT",
            issue_date=date(THIS_YEAR, 4, 15),
            due_date=date(THIS_YEAR, 4, 29),
            seller_name="MultiMva AS",
            seller_peppol_id="0192:000000010",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("1250.00"),
            vat_amount=Decimal("0.00"),
            gross_amount=Decimal("1250.00"),
            lines_json=lines_both_25,
            tax_subtotals_json="[]",
            ehf_xml="<Invoice/>",
            ehf_sha256="1" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        # B: 2-line 25% EHF claiming 250 kr VAT when TaxTotal is only 100 kr MUST hold!
        ehf_low_doc_vat = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p7-ehf-low-doc-vat",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P7-LOW-VAT",
            issue_date=date(THIS_YEAR, 4, 15),
            due_date=date(THIS_YEAR, 4, 29),
            seller_name="MultiMva AS",
            seller_peppol_id="0192:000000010",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("1150.00"),
            vat_amount=Decimal("100.00"),
            gross_amount=Decimal("1250.00"),
            lines_json=lines_both_25,
            tax_subtotals_json="[]",
            ehf_xml="<Invoice/>",
            ehf_sha256="2" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        # C: 2-line EHF where line 1 claims 150 kr VAT and line 2 intentionally uses code 0
        #    while TaxTotal is 250 kr (150 <= 250) MUST remain ELIGIBLE!
        ehf_partial_waiver = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p7-ehf-partial-waiver",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P7-WAIVER-OK",
            issue_date=date(THIS_YEAR, 4, 15),
            due_date=date(THIS_YEAR, 4, 29),
            seller_name="MultiMva AS",
            seller_peppol_id="0192:000000010",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("250.00"),
            gross_amount=Decimal("1250.00"),
            lines_json=lines_partial_waiver,
            tax_subtotals_json='[{"percent": "25.00"}]',
            ehf_xml="<Invoice/>",
            ehf_sha256="3" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        # D: Matching 2-line 25% EHF (TaxTotal = 250 kr) MUST remain ELIGIBLE!
        ehf_matching = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p7-ehf-matching-vat",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P7-MATCH-OK",
            issue_date=date(THIS_YEAR, 4, 15),
            due_date=date(THIS_YEAR, 4, 29),
            seller_name="MultiMva AS",
            seller_peppol_id="0192:000000010",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("250.00"),
            gross_amount=Decimal("1250.00"),
            lines_json=lines_both_25,
            tax_subtotals_json='[{"percent": "25.00"}]',
            ehf_xml="<Invoice/>",
            ehf_sha256="4" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        db.add_all([ehf_zero_doc_vat, ehf_low_doc_vat, ehf_partial_waiver, ehf_matching])
        await db.flush()

        preview_nb = await autopost_eval.preview_incoming_batch(
            db, storage=None, company=company, source_kind=AutopostSourceKind.EHF
        )
        by_inv_nb = {item.invoice_number: item for item in preview_nb.items}
        assert by_inv_nb["P7-ZERO-VAT"].eligible is False
        assert any(
            "beregnet inngående mva på fakturalinjene" in r
            for r in by_inv_nb["P7-ZERO-VAT"].hold_reasons
        )
        assert by_inv_nb["P7-LOW-VAT"].eligible is False
        assert any(
            "beregnet inngående mva på fakturalinjene" in r
            for r in by_inv_nb["P7-LOW-VAT"].hold_reasons
        )
        assert by_inv_nb["P7-WAIVER-OK"].eligible is True
        assert by_inv_nb["P7-MATCH-OK"].eligible is True

        lang_tok = core_i18n._current_lang.set("en")
        try:
            preview_en = await autopost_eval.preview_incoming_batch(
                db,
                storage=None,
                company=company,
                source_kind=AutopostSourceKind.EHF,
                ehf_ids=[ehf_zero_doc_vat.id],
            )
        finally:
            core_i18n._current_lang.reset(lang_tok)
        assert len(preview_en.items) == 1
        assert preview_en.items[0].eligible is False
        assert any("across the invoice lines" in r for r in preview_en.items[0].hold_reasons)

    in_app(client, _run)


# ======================================================================================
# 2. Autopost Phase 2 rule drift & FK safety on concurrent delete / deactivate / edit
# ======================================================================================


def test_autopost_phase2_holds_on_concurrent_rule_delete_deactivate_and_edit(
    client: TestClient,
) -> None:
    """Deleting, deactivating, or editing a rule during Phase 1 holds cleanly without FK errors."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        # Enforce SQLite FK constraints to match production PostgreSQL fk_autopost_audit_rule.
        await db.execute(text("PRAGMA foreign_keys=ON"))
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
        rule_del = await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="SlettRegel AS",
            account_number="6800",
            tax_code="0",
            max_amount_nok=Decimal("5000.00"),
        )
        rule_deact = await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="DeaktiverRegel AS",
            account_number="6800",
            tax_code="0",
        )
        rule_tight = await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="StramRegel AS",
            account_number="6800",
            tax_code="0",
            max_amount_nok=Decimal("5000.00"),
        )
        now = utc_now()

        def _make_ehf(tx_id: str, inv_no: str, seller: str, gross: str) -> PeppolIncomingDocument:
            xml = _ehf_xml(inv_no, seller, gross)
            return PeppolIncomingDocument(
                company_id=company.id,
                transmission_id=tx_id,
                document_type=IncomingDocumentType.FAKTURA,
                invoice_number=inv_no,
                issue_date=date(THIS_YEAR, 4, 15),
                due_date=date(THIS_YEAR, 4, 29),
                seller_name=seller,
                seller_peppol_id=f"0192:{tx_id[-9:].zfill(9)}",
                seller_orgnr=None,
                currency="NOK",
                net_amount=Decimal(gross),
                vat_amount=Decimal("0.00"),
                gross_amount=Decimal(gross),
                lines_json="[]",
                tax_subtotals_json="[]",
                ehf_xml=xml,
                ehf_sha256=hashlib.sha256(xml.encode()).hexdigest(),
                status=IncomingStatus.NY,
                received_at=now,
            )

        ehf_del_ok = _make_ehf("p7-del-ok-0001", "P7-DEL-OK", "SlettRegel AS", "400.00")
        ehf_del_held = _make_ehf("p7-del-hi-0002", "P7-DEL-HI", "SlettRegel AS", "9000.00")
        ehf_deact = _make_ehf("p7-deact-0003", "P7-DEACT", "DeaktiverRegel AS", "400.00")
        ehf_tight = _make_ehf("p7-tight-0004", "P7-TIGHT", "StramRegel AS", "400.00")
        db.add_all([ehf_del_ok, ehf_del_held, ehf_deact, ehf_tight])
        await db.commit()

        class _MutatingRulesStorage(_MemoryStorage):
            def __init__(self) -> None:
                super().__init__()
                self.mutated = False

            async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
                key = await super().save(
                    content=content, filename=filename, content_type=content_type
                )
                if not self.mutated:
                    self.mutated = True
                    await db.execute(
                        delete(SupplierCodingRule).where(SupplierCodingRule.id == rule_del.id)
                    )
                    r_deact = await db.scalar(
                        select(SupplierCodingRule).where(SupplierCodingRule.id == rule_deact.id)
                    )
                    assert r_deact is not None
                    r_deact.active = False
                    r_tight = await db.scalar(
                        select(SupplierCodingRule).where(SupplierCodingRule.id == rule_tight.id)
                    )
                    assert r_tight is not None
                    r_tight.max_amount_nok = Decimal("100.00")
                    await db.commit()
                return key

        storage = _MutatingRulesStorage()
        res = await autopost_posting.run_autopost_batch(
            db,
            storage,
            company=company,
            user_id=None,
            source_kind=AutopostSourceKind.EHF,
            ehf_ids=[ehf_del_ok.id, ehf_del_held.id, ehf_deact.id, ehf_tight.id],
            commit=True,
        )
        assert res.booked_count == 0
        assert res.failed_count == 0
        assert res.held_count == 4
        by_src = {entry.source_id: entry for entry in res.entries}
        # Deleted rule: matched_rule_id cleared to None (no FK violation) and eligible item held!
        assert by_src[ehf_del_ok.id].decision == AutopostDecision.HOLDT_TILBAKE.value
        assert by_src[ehf_del_ok.id].matched_rule_id is None
        assert "Leverandørregelen" in by_src[ehf_del_ok.id].reason
        assert by_src[ehf_del_held.id].decision == AutopostDecision.HOLDT_TILBAKE.value
        assert by_src[ehf_del_held.id].matched_rule_id is None
        # Deactivated & tightened rules: cleanly held with matched_rule_id preserved!
        assert by_src[ehf_deact.id].decision == AutopostDecision.HOLDT_TILBAKE.value
        assert by_src[ehf_deact.id].matched_rule_id == rule_deact.id
        assert "Leverandørregelen" in by_src[ehf_deact.id].reason
        assert by_src[ehf_tight.id].decision == AutopostDecision.HOLDT_TILBAKE.value
        assert by_src[ehf_tight.id].matched_rule_id == rule_tight.id
        assert "Leverandørregelen" in by_src[ehf_tight.id].reason
        # Every pre-uploaded Phase 1 blob must be cleaned up.
        assert storage.blobs == {}
        assert len(storage.deleted) >= 3

    in_app(client, _run)


# ======================================================================================
# 3. Explicit ehf_ids / mail_ids reach past 100-row cap and skip unselected I/O
# ======================================================================================


def test_autopost_explicit_ids_reach_past_100_and_skip_unselected_io(client: TestClient) -> None:
    """Explicit ``ehf_ids`` / ``mail_ids`` evaluate only selected rows, even past the newest 100."""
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
            supplier_name_contains="BatchCap AS",
            account_number="6800",
            tax_code="0",
        )
        base = utc_now() - timedelta(hours=5)
        ehf_docs: list[PeppolIncomingDocument] = []
        for idx in range(105):
            inv_no = f"P7-CAP-{idx:03d}"
            xml = _ehf_xml(inv_no, "BatchCap AS", "200.00")
            ehf_docs.append(
                PeppolIncomingDocument(
                    company_id=company.id,
                    transmission_id=f"p7-cap-{idx:03d}",
                    document_type=IncomingDocumentType.FAKTURA,
                    invoice_number=inv_no,
                    issue_date=date(THIS_YEAR, 4, 15),
                    due_date=date(THIS_YEAR, 4, 29),
                    seller_name="BatchCap AS",
                    seller_peppol_id="0192:000000055",
                    seller_orgnr=None,
                    currency="NOK",
                    net_amount=Decimal("200.00"),
                    vat_amount=Decimal("0.00"),
                    gross_amount=Decimal("200.00"),
                    lines_json="[]",
                    tax_subtotals_json="[]",
                    ehf_xml=xml,
                    ehf_sha256=hashlib.sha256(f"cap-{idx}".encode()).hexdigest(),
                    status=IncomingStatus.NY,
                    received_at=base + timedelta(seconds=idx),
                )
            )
        storage = _MemoryStorage()
        mail_key = await storage.save(
            content=_MINIMAL_PDF, filename="unselected.pdf", content_type="application/pdf"
        )
        unselected_mail = IncomingMailDocument(
            company_id=company.id,
            source_kind=MailDocumentSource.OPPLASTING.value,
            message_id="p7-unselected-mail",
            attachment_index=0,
            sender_email="user@example.no",
            sender_name="Bruker",
            envelope_from="user@example.no",
            reply_to=None,
            recipient_address="test@myntos.no",
            subject="Unselected PDF",
            filename="unselected.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256=hashlib.sha256(_MINIMAL_PDF).hexdigest(),
            storage_key=mail_key,
            status=MailDocumentStatus.NY,
            received_at=utc_now(),
        )
        db.add_all([*ehf_docs, unselected_mail])
        await db.commit()

        oldest_id = ehf_docs[0].id
        res = await autopost_posting.run_autopost_batch(
            db,
            storage,
            company=company,
            user_id=None,
            source_kind=None,
            ehf_ids=[oldest_id],
            mail_ids=[],
            commit=True,
        )
        assert res.booked_count == 1
        assert res.held_count == 0
        assert res.failed_count == 0
        assert [entry.source_id for entry in res.entries] == [oldest_id]
        # Unselected email PDF must never have been read from object storage.
        assert mail_key not in storage.loaded

    in_app(client, _run)


# ======================================================================================
# 4. Ingest concurrent duplicate IntegrityError cleans dup_orphan_keys on commit abort
# ======================================================================================


def test_ingest_duplicate_conflict_orphan_blobs_cleaned_when_outer_commit_fails(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If one attachment hits IntegrityError and commit aborts, ALL uploaded blobs are deleted."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        inbox = await mottak_service.ensure_inbox_address(db, company=company)
        await db.commit()

        boundary = "----P7MultiBoundary"
        import base64

        raw_mime = (
            "Authentication-Results: mx.cloudflare.net; spf=pass smtp.mailfrom=supplier.no\r\n"
            "From: faktura@supplier.no\r\n"
            f"To: {inbox.local_part}@myntos.no\r\n"
            "Subject: To vedlegg\r\n"
            "Message-ID: <p7-dup-commit-abort@supplier.no>\r\n"
            "MIME-Version: 1.0\r\n"
            f'Content-Type: multipart/mixed; boundary="{boundary}"\r\n'
            "\r\n"
            f"--{boundary}\r\n"
            'Content-Type: application/pdf; name="a.pdf"\r\n'
            "Content-Transfer-Encoding: base64\r\n"
            'Content-Disposition: attachment; filename="a.pdf"\r\n'
            "\r\n"
            f"{base64.b64encode(_MINIMAL_PDF).decode('ascii')}\r\n"
            f"--{boundary}\r\n"
            'Content-Type: application/pdf; name="b.pdf"\r\n'
            "Content-Transfer-Encoding: base64\r\n"
            'Content-Disposition: attachment; filename="b.pdf"\r\n'
            "\r\n"
            f"{base64.b64encode(_MINIMAL_PDF_2).decode('ascii')}\r\n"
            f"--{boundary}--\r\n"
        ).encode()

        class _RacingDuplicateStorage(_MemoryStorage):
            def __init__(self) -> None:
                super().__init__()
                self.seeded = False

            async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
                key = await super().save(
                    content=content, filename=filename, content_type=content_type
                )
                if not self.seeded:
                    self.seeded = True
                    # Simulate concurrent webhook delivery committing attachment_index=0
                    # during Phase 1 before Phase 2 inserts run.
                    racer = IncomingMailDocument(
                        company_id=cid,
                        source_kind=MailDocumentSource.EPOST.value,
                        message_id="<p7-dup-commit-abort@supplier.no>",
                        attachment_index=0,
                        sender_email="faktura@supplier.no",
                        sender_name=None,
                        envelope_from="faktura@supplier.no",
                        reply_to=None,
                        recipient_address=f"{inbox.local_part}@myntos.no",
                        subject="To vedlegg",
                        filename="a.pdf",
                        content_type="application/pdf",
                        byte_size=len(_MINIMAL_PDF),
                        sha256=hashlib.sha256(_MINIMAL_PDF).hexdigest(),
                        storage_key="existing-racer-key",
                        status=MailDocumentStatus.NY,
                        received_at=utc_now(),
                    )
                    db.add(racer)
                    await db.commit()
                return key

        storage = _RacingDuplicateStorage()
        real_commit = db.commit
        commit_calls = 0

        async def _fail_outer_commit() -> None:
            nonlocal commit_calls
            commit_calls += 1
            # Let Phase 1's release_db_before_io and the racer's commit succeed;
            # fail the outer commit inside ingest_and_commit_inbound_email.
            if len(storage.blobs) == 2:
                raise RuntimeError("simulated outer commit failure")
            await real_commit()

        monkeypatch.setattr(db, "commit", _fail_outer_commit)
        scope: dict[str, Any] = {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/webhooks/inbound-email",
            "headers": [],
            "app": client.app,
        }
        dummy_request = Request(scope)
        with pytest.raises(RuntimeError, match="simulated outer commit failure"):
            await mottak_helpers.ingest_and_commit_inbound_email(
                db,
                storage,
                dummy_request,
                BackgroundTasks(),
                raw_mime=raw_mime,
                envelope_from="faktura@supplier.no",
                envelope_to=f"{inbox.local_part}@myntos.no",
                domain="myntos.no",
                max_per_hour=500,
                spam_retention_days=30,
            )

        assert commit_calls >= 1
        # Both the duplicate-conflict blob (index 0) and the rolled-back blob (index 1)
        # MUST be deleted so zero orphan blobs remain in storage.
        assert storage.blobs == {}
        assert len(storage.deleted) == 2

    in_app(client, _run)


# ======================================================================================
# 5. Hints: declared foreign currency propagates across PDF text & email metadata
# ======================================================================================


def test_hints_declared_foreign_currency_blocks_cross_field_unlabeled_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Foreign currency declared in PDF text or body_excerpt blocks unlabeled NOK regex fallback."""
    monkeypatch.setattr(ext, "interpret_mail_pdf", lambda *_a, **_kw: None)

    # PDF declares Currency: EUR -> unlabeled Total in email subject must NOT become NOK.
    eur_pdf_with_subject = mottak_hints.extract_hints_from_text(
        text="Invoice #77\nCurrency: EUR\nTotal: 500.00\n",
        subject="Invoice #77 - Total: 500.00",
        filename="inv.pdf",
    )
    assert eur_pdf_with_subject.gross_amount is None

    # Email body declares Valuta: USD -> unlabeled Total in PDF text must NOT become NOK.
    usd_excerpt_with_pdf = mottak_hints.extract_hints_from_text(
        text="Invoice #88\nTotal: 250.00\n",
        body_excerpt="Valuta: USD\nPaid by card",
        filename="inv.pdf",
    )
    assert usd_excerpt_with_pdf.gross_amount is None

    # Explicit NOK / kr marker on the total line still extracts NOK.
    explicit_nok = mottak_hints.extract_hints_from_text(
        text="Invoice #99\nTotalt å betale: 1 250,00 kr\n",
        body_excerpt="Valuta: USD (omregnet til NOK)",
        filename="inv.pdf",
    )
    assert explicit_nok.gross_amount == Decimal("1250.00")
