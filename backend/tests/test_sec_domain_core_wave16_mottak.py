"""Wave 16 domain-core tests (Part 2): autopost, importer, smart lines, reopen, ingest, triage.

Covers Wave 16 ``@domain-core`` findings `#58`, `#67`, `#68`, `#155`, `#171`, `#208` from `#640`:
- `#58`: ``mottak/autopost/posting.py`` + ``rules.py`` locks/reloads ``AutopostSettings``
  (``FOR SHARE``, ``populate_existing=True``) in Phase 2, holds on tightened thresholds,
  and shields ``commit=True`` via ``run_uninterruptible`` with ``committed`` guard
- `#67`: ``ledger/cashflow_import/importer.py`` & ``bank/smart_suggestions.py`` pre-lock
  distinct ``FinancialYear`` rows in ascending year order before ``record_cash_flow``
- `#68`: ``bank/service/{booking,suggestions}.py`` & ``mottak/autopost/{evaluation,posting}.py``
  consult ``voucher_state`` so reversed-voucher ``bokfort`` EHF/mail docs reopen cleanly
- `#155`: ``mottak/ingest.py`` releases DB before 26 MiB threadpool MIME/HTML parse
- `#171`: ``feedback/{service,triage}.py`` locks ``Feedback FOR UPDATE`` (``populate_existing``)
  on ``triage delete``
- `#208`: ``ledger/dimensions.py:595`` normalizes stress accent ``én`` -> ``en``
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.db.session import has_active_tx_locks
from myntos.domain.bank import smart_suggestions
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.service import booking as bank_booking
from myntos.domain.bank.service import suggestions as bank_suggestions
from myntos.domain.feedback import service as feedback_service
from myntos.domain.feedback import triage as feedback_triage
from myntos.domain.feedback.models import Feedback, FeedbackKind, FeedbackSource, FeedbackStatus
from myntos.domain.identity.models import User
from myntos.domain.ledger import dimensions
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.cashflow_import import importer as cf_importer
from myntos.domain.ledger.cashflow_import.types import CashFlowImportRowInput
from myntos.domain.ledger.dimensions import InvalidDimensionError
from myntos.domain.ledger.models import Company, CompanyBankAccount, FinancialYear
from myntos.domain.mottak import ingest as mottak_ingest
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.autopost import evaluation as autopost_eval
from myntos.domain.mottak.autopost import posting as autopost_posting
from myntos.domain.mottak.autopost import rules as autopost_rules
from myntos.domain.mottak.autopost.types import AutopostDisabledError
from myntos.domain.mottak.autopost_models import (
    AutopostDecision,
    AutopostSettings,
    AutopostSourceKind,
)
from myntos.domain.mottak.errors import MailDocumentAlreadyBookedError
from myntos.domain.mottak.models import (
    IncomingMailDocument,
    MailDocumentSource,
    MailDocumentStatus,
)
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
_SAMPLE_EHF_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
         xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
         xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>INV-W16-1</cbc:ID>
  <cbc:IssueDate>2026-03-01</cbc:IssueDate>
  <cbc:DueDate>2026-03-15</cbc:DueDate>
  <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>
  <cac:AccountingSupplierParty>
    <cac:Party>
      <cac:PartyLegalEntity>
        <cbc:RegistrationName>Leverandor AS</cbc:RegistrationName>
        <cbc:CompanyID>910000012</cbc:CompanyID>
      </cac:PartyLegalEntity>
    </cac:Party>
  </cac:AccountingSupplierParty>
  <cac:AccountingCustomerParty>
    <cac:Party>
      <cac:PartyLegalEntity>
        <cbc:RegistrationName>Nordmann Consulting AS</cbc:RegistrationName>
        <cbc:CompanyID>910000004</cbc:CompanyID>
      </cac:PartyLegalEntity>
    </cac:Party>
  </cac:AccountingCustomerParty>
  <cac:LegalMonetaryTotal>
    <cbc:TaxExclusiveAmount currencyID="NOK">1000.00</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount currencyID="NOK">1250.00</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="NOK">1250.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
  <cac:InvoiceLine>
    <cbc:ID>1</cbc:ID>
    <cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="NOK">1000.00</cbc:LineExtensionAmount>
    <cac:Item>
      <cbc:Name>Kontorrekvisita</cbc:Name>
      <cac:ClassifiedTaxCategory>
        <cbc:ID>S</cbc:ID>
        <cbc:Percent>25</cbc:Percent>
        <cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme>
      </cac:ClassifiedTaxCategory>
    </cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="NOK">1000.00</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>
</Invoice>
"""


class _TrackingStorage:
    """In-memory DocumentStorage tracking blobs and deletions."""

    def __init__(self, *, db: AsyncSession | None = None) -> None:
        self._blobs: dict[str, bytes] = {}
        self._seq = 0
        self.db = db
        self.deleted_keys: list[str] = []

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        _ = content_type
        self._seq += 1
        key = f"w16m/{self._seq}/{filename}"
        self._blobs[key] = content
        return key

    async def save_derived(self, key: str, *, content: bytes, content_type: str) -> None:
        _ = content_type
        self._blobs[key] = content

    async def load(self, key: str) -> bytes:
        if key not in self._blobs:
            raise ObjectNotFoundError(key)
        return self._blobs[key]

    async def delete(self, key: str) -> None:
        self.deleted_keys.append(key)
        self._blobs.pop(key, None)


# ======================================================================================
# #58: Autopost reloads locked AutopostSettings in Phase 2 & shields commit=True
# ======================================================================================


def test_autopost_reloads_locked_settings_in_phase2_and_shields_commit_against_cancel(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#58: Mid-flight disable raises 409 & cleans blobs; mid-commit cancel keeps blobs."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        user = await db.scalar(select(User).limit(1))
        assert company is not None and user is not None

        await autopost_rules.update_settings(
            db,
            company=company,
            user_id=user.id,
            enabled=True,
            min_confidence=Decimal("0.800"),
            max_auto_amount_nok=Decimal("5000.00"),
            require_supplier_rule=True,
            require_vat_registered_supplier=False,
            book_as_supplier_invoice=True,
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=user.id,
            supplier_orgnr=CUSTOMER_ORGNR,
            account_number="6800",
            tax_code="1",
        )
        ehf1 = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="REM-W16-AP1",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="INV-W16-1",
            issue_date=date(THIS_YEAR, 3, 1),
            due_date=date(THIS_YEAR, 3, 15),
            seller_name="Leverandor AS",
            seller_orgnr=CUSTOMER_ORGNR,
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("250.00"),
            gross_amount=Decimal("1250.00"),
            ehf_xml=_SAMPLE_EHF_XML,
            ehf_sha256=hashlib.sha256(_SAMPLE_EHF_XML.encode("utf-8")).hexdigest(),
            status=IncomingStatus.NY,
            received_at=utc_now(),
        )
        db.add(ehf1)
        await db.flush()
        company_id = company.id
        user_id = user.id
        ehf1_id = ehf1.id
        await db.commit()

        # Case A: Disable AutopostSettings mid-flight right before Phase 2 lock!
        storage_a = _TrackingStorage(db=db)

        async def _prep_and_disable(stor: Any, *, document: Any) -> Any:
            res = await prepare_incoming_ehf_attachments(stor, document=document)
            await db.execute(
                update(AutopostSettings)
                .where(AutopostSettings.company_id == company_id)
                .values(enabled=False)
                .execution_options(synchronize_session=False)
            )
            await db.commit()
            return res

        monkeypatch.setattr(autopost_posting, "prepare_incoming_ehf_attachments", _prep_and_disable)
        with pytest.raises(AutopostDisabledError):
            await autopost_posting.run_autopost_batch(
                db,
                storage_a,
                company=company,
                user_id=user_id,
                source_kind=AutopostSourceKind.EHF,
                ehf_ids=[ehf1_id],
                commit=True,
            )
        assert storage_a._blobs == {}
        assert len(storage_a.deleted_keys) >= 1

        # Case B: Re-enable, then tighten max_auto_amount_nok below 1250 mid-flight -> HELD!
        await db.refresh(company)
        await autopost_rules.update_settings(
            db, company=company, user_id=user_id, enabled=True, max_auto_amount_nok=Decimal("5000")
        )
        await db.commit()

        storage_b = _TrackingStorage(db=db)

        async def _prep_and_tighten(stor: Any, *, document: Any) -> Any:
            res = await prepare_incoming_ehf_attachments(stor, document=document)
            await db.execute(
                update(AutopostSettings)
                .where(AutopostSettings.company_id == company_id)
                .values(max_auto_amount_nok=Decimal("500.00"))
                .execution_options(synchronize_session=False)
            )
            await db.commit()
            return res

        monkeypatch.setattr(autopost_posting, "prepare_incoming_ehf_attachments", _prep_and_tighten)
        res_b = await autopost_posting.run_autopost_batch(
            db,
            storage_b,
            company=company,
            user_id=user_id,
            source_kind=AutopostSourceKind.EHF,
            ehf_ids=[ehf1_id],
            commit=True,
        )
        assert res_b.booked_count == 0
        assert res_b.held_count == 1
        assert res_b.entries[0].decision == AutopostDecision.HOLDT_TILBAKE.value
        assert storage_b._blobs == {}

        # Case C: Mid-commit CancelledError on commit=True preserves committed voucher blob!
        await db.refresh(company)
        await autopost_rules.update_settings(
            db, company=company, user_id=user_id, enabled=True, max_auto_amount_nok=Decimal("5000")
        )
        await db.commit()
        await db.refresh(company)
        monkeypatch.setattr(
            autopost_posting, "prepare_incoming_ehf_attachments", prepare_incoming_ehf_attachments
        )

        storage_c = _TrackingStorage(db=db)
        commit_entered = asyncio.Event()
        release_commit = asyncio.Event()
        real_commit = db.commit
        intercepted = False

        async def _slow_batch_commit() -> None:
            nonlocal intercepted
            if not intercepted and db.in_transaction():
                refreshed = await db.scalar(
                    select(PeppolIncomingDocument.status).where(
                        PeppolIncomingDocument.id == ehf1_id
                    )
                )
                if refreshed is IncomingStatus.BOKFORT:
                    intercepted = True
                    commit_entered.set()
                    await release_commit.wait()
            await real_commit()

        monkeypatch.setattr(db, "commit", _slow_batch_commit)
        task = asyncio.create_task(
            autopost_posting.run_autopost_batch(
                db,
                storage_c,
                company=company,
                user_id=user_id,
                source_kind=AutopostSourceKind.EHF,
                ehf_ids=[ehf1_id],
                commit=True,
            )
        )
        await asyncio.wait_for(commit_entered.wait(), timeout=5.0)
        task.cancel()
        await asyncio.sleep(0)
        release_commit.set()
        with pytest.raises(asyncio.CancelledError):
            await task

        monkeypatch.setattr(db, "commit", real_commit)
        reloaded = await db.get(PeppolIncomingDocument, ehf1_id)
        assert reloaded is not None
        assert reloaded.status is IncomingStatus.BOKFORT
        assert len(storage_c._blobs) >= 1
        assert storage_c.deleted_keys == []

    in_app(client, _run)


# ======================================================================================
# #67: Cashflow importer & smart_suggestions pre-lock FinancialYear ascending
# ======================================================================================


def test_cashflow_importer_and_smart_suggestions_prelock_financial_years_ascending(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#67: Descending multi-year rows pre-lock FYs in ascending order before record_cash_flow."""
    cid: int = signed_in_company(client)["id"]
    y1 = THIS_YEAR
    y2 = THIS_YEAR + 1

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        await ledger_service.ensure_financial_year(db, company, y1, on=date(y1, 6, 1))
        await db.commit()

        events: list[tuple[str, int]] = []
        real_ensure_fy = ledger_service.ensure_financial_year
        real_record_cf = ledger_service.record_cash_flow

        async def _spy_ensure_fy(
            sess: AsyncSession, comp: Company, year: int, *, on: date | None = None
        ) -> FinancialYear:
            events.append(("fy", year))
            return await real_ensure_fy(sess, comp, year, on=on)

        async def _spy_record_cf(*args: Any, **kwargs: Any) -> Any:
            events.append(("cf", kwargs["occurred_on"].year))
            return await real_record_cf(*args, **kwargs)

        monkeypatch.setattr(ledger_service, "ensure_financial_year", _spy_ensure_fy)
        monkeypatch.setattr(ledger_service, "record_cash_flow", _spy_record_cf)

        res = await cf_importer.import_cashflow_rows(
            db,
            company=company,
            rows=[
                CashFlowImportRowInput(
                    row_number=1,
                    occurred_on=date(y2, 2, 10),
                    direction=CashFlowDirection.UT,
                    type_code="kontorrekvisita",
                    gross_amount=Decimal("200.00"),
                    tax_code="0",
                    description="Kontor y2",
                ),
                CashFlowImportRowInput(
                    row_number=2,
                    occurred_on=date(y1, 11, 10),
                    direction=CashFlowDirection.UT,
                    type_code="kontorrekvisita",
                    gross_amount=Decimal("100.00"),
                    tax_code="0",
                    description="Kontor y1",
                ),
                CashFlowImportRowInput(
                    row_number=3,
                    occurred_on=date(y1 - 1, 5, 1),
                    direction=CashFlowDirection.UT,
                    type_code="kontorrekvisita",
                    gross_amount=Decimal("50.00"),
                    tax_code="0",
                    description="Invalid pre-first-year row",
                ),
            ],
            dry_run=False,
            today=date(y2, 3, 1),
        )
        assert res.booked_count == 2
        assert res.error_count == 1
        first_cf_idx = next(i for i, ev in enumerate(events) if ev[0] == "cf")
        fy_before_cf = [ev[1] for ev in events[:first_cf_idx] if ev[0] == "fy"]
        assert y2 in fy_before_cf
        await db.commit()

        # 2. bank/smart_suggestions.py: book_smart_lines with lines in descending year order.
        ba = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id).limit(1)
        )
        assert ba is not None
        sf = BankStatementFile(
            company_id=company.id,
            filename="w16.csv",
            content_type="text/csv",
            byte_size=10,
            sha256=hashlib.sha256(b"w16-smart").hexdigest(),
            storage_key="w16/smart.csv",
            camt_version="csv",
        )
        db.add(sf)
        await db.flush()
        stmt = BankStatement(
            company_id=company.id,
            file_id=sf.id,
            bank_account_id=ba.id,
            statement_ref="W16-SMART",
            from_date=date(y1, 1, 1),
            to_date=date(y2, 12, 31),
            opening_balance=Decimal("0.00"),
            closing_balance=Decimal("0.00"),
        )
        db.add(stmt)
        await db.flush()
        ln_y2 = BankStatementLine(
            company_id=company.id,
            statement_id=stmt.id,
            bank_account_id=ba.id,
            dedup_key="w16-smart-y2",
            booking_date=date(y2, 1, 31),
            amount=Decimal("25.00"),
            currency="NOK",
            direction=CashFlowDirection.UT,
            remittance="Kontohold januar gebyr",
        )
        ln_y1 = BankStatementLine(
            company_id=company.id,
            statement_id=stmt.id,
            bank_account_id=ba.id,
            dedup_key="w16-smart-y1",
            booking_date=date(y1, 12, 31),
            amount=Decimal("25.00"),
            currency="NOK",
            direction=CashFlowDirection.UT,
            remittance="Kontohold desember gebyr",
        )
        db.add_all([ln_y2, ln_y1])
        await db.commit()

        events.clear()
        await smart_suggestions.book_smart_lines(
            db,
            company=company,
            line_pks=[ln_y2.id, ln_y1.id],
            group_same_day=False,
        )
        assert events[:3] == [("fy", y1), ("fy", y2), ("cf", y2)]
        await db.commit()

    in_app(client, _run)


# ======================================================================================
# #68: Reversed-voucher bokfort EHF & mail reopen across bank suggestions/booking/autopost
# ======================================================================================


def test_reversed_voucher_ehf_and_mail_reopen_in_bank_suggestions_booking_and_autopost(
    client: TestClient,
) -> None:
    """#68: Reversed-voucher bokfort EHF & mail docs appear in suggestions, autopost & re-book."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        user = await db.scalar(select(User).limit(1))
        assert company is not None and user is not None
        ba = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id).limit(1)
        )
        assert ba is not None

        storage = _TrackingStorage(db=db)
        mail_blob_key = await storage.save(
            content=_MINIMAL_PDF, filename="kvittering.pdf", content_type="application/pdf"
        )
        standing_blob_key = await storage.save(
            content=_MINIMAL_PDF, filename="standing.pdf", content_type="application/pdf"
        )

        tx_ehf = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="kontorrekvisita",
            occurred_on=date(THIS_YEAR, 3, 1),
            gross_amount=Decimal("1250.00"),
            description="EHF opprinnelig",
            tax_code="0",
            created_by_user_id=user.id,
        )
        tx_mail = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="kontorrekvisita",
            occurred_on=date(THIS_YEAR, 3, 2),
            gross_amount=Decimal("500.00"),
            description="Mail opprinnelig",
            tax_code="0",
            created_by_user_id=user.id,
        )
        tx_standing = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="kontorrekvisita",
            occurred_on=date(THIS_YEAR, 3, 3),
            gross_amount=Decimal("750.00"),
            description="Stående bilag",
            tax_code="0",
            created_by_user_id=user.id,
        )
        await ledger_service.reverse_cash_flow(
            db,
            company=company,
            voucher_pk=tx_ehf.id,
            created_by_user_id=user.id,
        )
        await ledger_service.reverse_cash_flow(
            db,
            company=company,
            voucher_pk=tx_mail.id,
            created_by_user_id=user.id,
        )

        reopened_ehf = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="REM-W16-REV-EHF",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="INV-W16-1",
            issue_date=date(THIS_YEAR, 3, 1),
            due_date=date(THIS_YEAR, 3, 15),
            seller_name="Leverandor AS",
            seller_orgnr=CUSTOMER_ORGNR,
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("250.00"),
            gross_amount=Decimal("1250.00"),
            ehf_xml=_SAMPLE_EHF_XML,
            ehf_sha256=hashlib.sha256(_SAMPLE_EHF_XML.encode("utf-8")).hexdigest(),
            status=IncomingStatus.BOKFORT,
            voucher_id=tx_ehf.id,
            booked_at=utc_now(),
            received_at=utc_now(),
        )
        reopened_mail = IncomingMailDocument(
            company_id=company.id,
            source_kind=MailDocumentSource.OPPLASTING.value,
            message_id="upload:w16-rev-mail",
            attachment_index=0,
            sender_email="eier@example.no",
            envelope_from="eier@example.no",
            recipient_address="test@bilag.myntos.no",
            subject="Kvittering Leverandor AS",
            filename="kvittering.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256=hashlib.sha256(_MINIMAL_PDF).hexdigest(),
            storage_key=mail_blob_key,
            hint_gross_amount=Decimal("500.00"),
            hint_date=date(THIS_YEAR, 3, 2),
            hint_vendor="Leverandor AS",
            status=MailDocumentStatus.BOKFORT,
            voucher_id=tx_mail.id,
            booked_at=utc_now(),
            received_at=utc_now(),
        )
        standing_mail = IncomingMailDocument(
            company_id=company.id,
            source_kind=MailDocumentSource.OPPLASTING.value,
            message_id="upload:w16-standing-mail",
            attachment_index=0,
            sender_email="eier@example.no",
            envelope_from="eier@example.no",
            recipient_address="test@bilag.myntos.no",
            subject="Stående kvittering",
            filename="kvittering.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256=hashlib.sha256(b"other").hexdigest(),
            storage_key=standing_blob_key,
            hint_gross_amount=Decimal("750.00"),
            hint_date=date(THIS_YEAR, 3, 3),
            hint_vendor="Annen AS",
            status=MailDocumentStatus.BOKFORT,
            voucher_id=tx_standing.id,
            booked_at=utc_now(),
            received_at=utc_now(),
        )
        db.add_all([reopened_ehf, reopened_mail, standing_mail])
        await db.flush()

        sf = BankStatementFile(
            company_id=company.id,
            filename="w16-reopen.csv",
            content_type="text/csv",
            byte_size=10,
            sha256=hashlib.sha256(b"w16-reopen").hexdigest(),
            storage_key="w16/reopen.csv",
            camt_version="csv",
        )
        db.add(sf)
        await db.flush()
        stmt = BankStatement(
            company_id=company.id,
            file_id=sf.id,
            bank_account_id=ba.id,
            statement_ref="W16-REOPEN",
            from_date=date(THIS_YEAR, 3, 1),
            to_date=date(THIS_YEAR, 3, 31),
            opening_balance=Decimal("0.00"),
            closing_balance=Decimal("0.00"),
        )
        db.add(stmt)
        await db.flush()
        line_ehf = BankStatementLine(
            company_id=company.id,
            statement_id=stmt.id,
            bank_account_id=ba.id,
            dedup_key="w16-reopen-ehf",
            booking_date=date(THIS_YEAR, 3, 5),
            amount=Decimal("1250.00"),
            currency="NOK",
            direction=CashFlowDirection.UT,
            counterparty_name="Leverandor AS",
            remittance="INV-W16-1",
        )
        line_mail = BankStatementLine(
            company_id=company.id,
            statement_id=stmt.id,
            bank_account_id=ba.id,
            dedup_key="w16-reopen-mail",
            booking_date=date(THIS_YEAR, 3, 6),
            amount=Decimal("500.00"),
            currency="NOK",
            direction=CashFlowDirection.UT,
            counterparty_name="Leverandor AS",
            remittance="Kvittering",
        )
        line_standing = BankStatementLine(
            company_id=company.id,
            statement_id=stmt.id,
            bank_account_id=ba.id,
            dedup_key="w16-standing-mail",
            booking_date=date(THIS_YEAR, 3, 7),
            amount=Decimal("750.00"),
            currency="NOK",
            direction=CashFlowDirection.UT,
            counterparty_name="Annen AS",
            remittance="Stående",
        )
        db.add_all([line_ehf, line_mail, line_standing])
        await db.flush()
        user_id = user.id
        reopened_ehf_id = reopened_ehf.id
        reopened_mail_id = reopened_mail.id
        standing_mail_id = standing_mail.id
        tx_ehf_id = tx_ehf.id
        tx_mail_id = tx_mail.id
        line_ehf_id = line_ehf.id
        line_mail_id = line_mail.id
        line_standing_id = line_standing.id
        await db.commit()
        await db.refresh(company)
        for _obj in (line_ehf, line_mail, line_standing):
            await db.refresh(_obj, attribute_names=["voucher_matches"])

        # 1. Bank suggestions surface BOTH reversed-voucher docs (and NOT standing_mail).
        ehf_suggs = await bank_suggestions.suggest_incoming_ehf(
            db, company=company, lines=[line_ehf]
        )
        assert any(
            s.candidate.incoming_id == reopened_ehf_id for s in ehf_suggs.get(line_ehf_id, [])
        )

        mail_suggs = await bank_suggestions.suggest_incoming_mails(
            db, company=company, lines=[line_mail, line_standing]
        )
        assert any(
            s.candidate.mail_id == reopened_mail_id for s in mail_suggs.get(line_mail_id, [])
        )
        assert not any(
            s.candidate.mail_id == standing_mail_id for s in mail_suggs.get(line_standing_id, [])
        )

        # 2. Autopost preview includes BOTH reversed-voucher docs (and NOT standing_mail).
        preview = await autopost_eval.preview_incoming_batch(
            db, storage, company=company, include_email=True
        )
        preview_keys = {(item.source_kind, item.source_id) for item in preview.items}
        assert (AutopostSourceKind.EHF, reopened_ehf_id) in preview_keys
        assert (AutopostSourceKind.EPOST, reopened_mail_id) in preview_keys
        assert (AutopostSourceKind.EPOST, standing_mail_id) not in preview_keys

        # 3. Bank line booking succeeds on BOTH reversed-voucher docs (and refuses standing_mail).
        _, booked_ehf, new_tx_ehf = await bank_booking.book_incoming_ehf_from_line(
            db,
            storage,
            company=company,
            line_pk=line_ehf_id,
            incoming_id=reopened_ehf_id,
            type_code="kontorrekvisita",
            tax_code="0",
            created_by_user_id=user_id,
        )
        assert booked_ehf.voucher_id == new_tx_ehf.id
        assert new_tx_ehf.id != tx_ehf_id

        _, booked_mail, new_tx_mail = await bank_booking.book_incoming_mail_from_line(
            db,
            storage,
            company=company,
            line_pk=line_mail_id,
            mail_id=reopened_mail_id,
            type_code="kontorrekvisita",
            tax_code="0",
            created_by_user_id=user_id,
        )
        assert booked_mail.voucher_id == new_tx_mail.id
        assert new_tx_mail.id != tx_mail_id

        with pytest.raises(MailDocumentAlreadyBookedError):
            await bank_booking.book_incoming_mail_from_line(
                db,
                storage,
                company=company,
                line_pk=line_standing_id,
                mail_id=standing_mail_id,
                type_code="kontorrekvisita",
                tax_code="0",
                created_by_user_id=user_id,
            )

    in_app(client, _run)


# ======================================================================================
# #155: mottak/ingest.py releases DB before threadpool MIME parse
# ======================================================================================


def test_mottak_ingest_inbound_email_releases_db_before_mime_threadpool_parse(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#155: ingest_inbound_email calls release_db_before_io before parse_inbound_email."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.is_test = False
        inbox = await mottak_service.ensure_inbox_address(db, company=company)
        inbox.enabled = True
        await db.commit()

        tx_state_during_parse: list[bool] = []
        real_parse = email_parser.parse_inbound_email

        def _spy_parse(raw_mime: bytes, *, envelope_from: str) -> Any:
            tx_state_during_parse.append(db.in_transaction())
            return real_parse(raw_mime, envelope_from=envelope_from)

        monkeypatch.setattr(email_parser, "parse_inbound_email", _spy_parse)

        raw_mime = (
            b"From: sender@example.no\r\n"
            b"To: " + inbox.local_part.encode("ascii") + b"@bilag.myntos.no\r\n"
            b"Subject: Test kvittering\r\n"
            b"Message-ID: <w16-155@example.no>\r\n"
            b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
            b"Hei, dette er en testkvittering.\r\n"
        )
        storage = _TrackingStorage(db=db)
        await mottak_ingest.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw_mime,
            envelope_from="sender@example.no",
            envelope_to=f"{inbox.local_part}@bilag.myntos.no",
            domain="bilag.myntos.no",
            max_per_hour=50,
        )
        assert tx_state_during_parse == [False]

    in_app(client, _run)


# ======================================================================================
# #171: feedback triage delete locks row FOR UPDATE with populate_existing=True
# ======================================================================================


def test_feedback_triage_delete_locks_row_for_update_with_populate_existing(
    client: TestClient,
) -> None:
    """#171: service.get(..., for_update=True) locks & refreshes screenshot key; triage uses it."""
    triage_src = inspect.getsource(feedback_triage.main)
    assert "for_update=" in triage_src and '"delete"' in triage_src

    async def _run(db: AsyncSession) -> None:
        item = Feedback(
            reference_hash=hashlib.sha256(b"w16-triage-171").hexdigest(),
            kind=FeedbackKind.BUG,
            source=FeedbackSource.PERSON,
            text="Lock test feedback",
            status=FeedbackStatus.NEW,
            screenshot_storage_key=None,
        )
        db.add(item)
        await db.commit()
        assert item.screenshot_storage_key is None

        await db.execute(
            update(Feedback)
            .where(Feedback.id == item.id)
            .values(screenshot_storage_key="w16/fresh-shot.png")
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        assert item.screenshot_storage_key is None

        locked = await feedback_service.get(db, item.id, for_update=True)
        assert has_active_tx_locks(db) is True
        assert locked.screenshot_storage_key == "w16/fresh-shot.png"

    in_app(client, _run)


# ======================================================================================
# #208: dimensions.py:595 omits stress accent (én -> en)
# ======================================================================================


def test_dimensions_duplicate_value_message_omits_stress_accent(client: TestClient) -> None:
    """#208: Duplicate dimension value error uses 'bare en verdi' without stress accent."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        dim = await dimensions.create_dimension(
            db, company=company, code="AVD", description="Avdeling"
        )
        v1 = await dimensions.create_value(
            db, company=company, dimension_pk=dim.id, value="1", description="Oslo"
        )
        v2 = await dimensions.create_value(
            db, company=company, dimension_pk=dim.id, value="2", description="Bergen"
        )
        await db.flush()

        with pytest.raises(InvalidDimensionError) as exc_info:
            await dimensions.resolve(db, company=company, value_ids=[v1.id, v2.id])
        msg = str(exc_info.value)
        assert "en linje kan ha bare en verdi for «Avdeling»" in msg
        assert "én" not in msg

        # #114: Deleting a DimensionValue or DimensionType referenced by a Budget raises 409!
        from myntos.domain.budsjett.models import Budget
        from myntos.domain.ledger.dimensions import DimensionInUseError

        db.add(
            Budget(
                company_id=company.id,
                financial_year=THIS_YEAR,
                dimension_value_id=v1.id,
                scope_key=f"resultat:base:{v1.id}",
                name="Oslo budsjett",
            )
        )
        await db.flush()
        with pytest.raises(DimensionInUseError, match="budsjett"):
            await dimensions.delete_value(db, company=company, value_pk=v1.id)
        with pytest.raises(DimensionInUseError, match="budsjett"):
            await dimensions.delete_dimension(db, company=company, dimension_pk=dim.id)

    in_app(client, _run)
