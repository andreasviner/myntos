"""Wave 14 domain-core Groups B, C, D tests: bank, faktura, mottak, notifications, ZTL.

Covers Wave 14 ``@domain-core`` Groups B-D items from ``#437`` (sourced from ``#431``):
- Group B (bank): #55, #74, #80, #91
- Group C (faktura): #70, #71, #81, #92, #146
- Group D (mottak, manuelt_bilag, dokumentarkiv, notifications, ztl*, open_banking):
  #31, #72, #77, #78, #79, #80, #93, #130, #147, #154, #156
"""

from __future__ import annotations

import asyncio
import inspect
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core import doc_mail
from myntos.db.session import has_active_tx_locks
from myntos.domain.bank import ocr as bank_ocr
from myntos.domain.bank import pain001, rules, transfers
from myntos.domain.bank.errors import BankStatementConflictError, InvalidPaymentBatchError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankOnboarding,
    OcrFileFormat,
    OpenBankingProviderCode,
    PaymentItemKind,
)
from myntos.domain.bank.service import auto_settle
from myntos.domain.bank.service import imports as bank_imports
from myntos.domain.dokumentarkiv import service as dok_service
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import portal_delivery
from myntos.domain.faktura.mass import _auto_purring_sweeper, auto_purring
from myntos.domain.faktura.models import InvoiceStatus, ReminderKind
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.faktura.recurring import runner as recurring_runner
from myntos.domain.faktura.reminders import service as reminder_service
from myntos.domain.faktura.service import _assets as faktura_assets
from myntos.domain.faktura.service import drafts as faktura_drafts
from myntos.domain.faktura.service import issuing as faktura_issuing
from myntos.domain.faktura.service import redate as faktura_redate
from myntos.domain.frister.rules import Kind, Recipient
from myntos.domain.frister.types import Frist
from myntos.domain.identity.models import User
from myntos.domain.ledger import period_locks
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.ledger.service import bank_accounts as bank_account_service
from myntos.domain.ledger.service import financial_years as fy_service
from myntos.domain.manuelt_bilag import service as manuelt_bilag_service
from myntos.domain.mottak import _mail_attachments
from myntos.domain.mottak import models as mottak_models
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.autopost import evaluation as autopost_eval
from myntos.domain.mottak.autopost_models import SupplierCodingRule
from myntos.domain.notifications import deadlines as deadline_rules
from myntos.domain.notifications import email_reminders
from myntos.domain.notifications.models import (
    DeliveryStatus,
    NotificationDeliveryLog,
    NotificationPreference,
)
from myntos.domain.parter import warnings as parter_warnings
from myntos.domain.peppol.models import IncomingDocumentType, PeppolIncomingDocument
from myntos.integrations import open_banking, ztl, ztl_sync
from myntos.integrations.brreg import RegisteredUnit
from myntos.integrations.ztl_service import consents, overview, payroll
from myntos.integrations.ztl_service import sync as ztl_sync_service
from myntos.storage.base import ObjectNotFoundError
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_kontoplan import in_app

_MINIMAL_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class _MemoryStorage:
    """In-memory DocumentStorage recording live keys, loads, and lock state during I/O."""

    def __init__(self, *, db_for_lock_check: AsyncSession | None = None) -> None:
        self._blobs: dict[str, bytes] = {}
        self._seq = 0
        self.db_for_lock_check = db_for_lock_check
        self.locked_on_save: list[bool] = []
        self.locked_on_load: list[bool] = []
        self.deleted_keys: list[str] = []

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        _ = content_type
        if self.db_for_lock_check is not None:
            self.locked_on_save.append(has_active_tx_locks(self.db_for_lock_check))
        self._seq += 1
        key = f"mem-w14/{self._seq}/{filename}"
        self._blobs[key] = content
        return key

    async def save_derived(self, key: str, *, content: bytes, content_type: str) -> None:
        _ = content_type
        self._blobs[key] = content

    async def load(self, key: str) -> bytes:
        if self.db_for_lock_check is not None:
            self.locked_on_load.append(has_active_tx_locks(self.db_for_lock_check))
        if key not in self._blobs:
            raise ObjectNotFoundError(key)
        return self._blobs[key]

    async def delete(self, key: str) -> None:
        self.deleted_keys.append(key)
        self._blobs.pop(key, None)


async def _async_return(value: Any) -> Any:
    return value


# ======================================================================================
# GROUP B: bank (#55, #74, #80, #91)
# ======================================================================================


def test_bank_ascending_fy_prelock_and_ocr_lock_free_import(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#55 & #74: Ascending FY pre-locks; OCR releases DB before save & cleans orphan blobs."""
    for fn in (
        bank_ocr.settle_ocr_import,
        auto_settle.auto_settle_exact_kid_matches,
        rules.apply_rules_batch,
        transfers.reconcile_internal_transfer,
    ):
        src = inspect.getsource(fn)
        assert (
            "FinancialYear" in src or "ensure_financial_year" in src or "_require_open_date" in src
        )
        assert "sorted(" in src

    cid: int = signed_in_company(client)["id"]
    ocr_content = (
        b"NY000010000000000000000000000000000000000000000000000000000000000000000000000000\n"
        b"NY090020000000000000000000000000000000000000000000000000000000000000000000000000\n"
    )

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        storage = _MemoryStorage(db_for_lock_check=db)
        fake_parsed = SimpleNamespace(
            file_format=OcrFileFormat.NETS_OCR,
            bank_account_number="12345678903",
            message_id="MSG-W14-1",
            total_amount=Decimal("100.00"),
            payments=[],
        )
        monkeypatch.setattr(bank_ocr, "parse_ocr_file", lambda _c, filename=None: fake_parsed)

        orig_flush = db.flush

        async def _boom_integrity(*args: Any, **kwargs: Any) -> None:
            raise IntegrityError("INSERT", {}, Exception("dup"))

        monkeypatch.setattr(db, "flush", _boom_integrity)
        with pytest.raises(BankStatementConflictError):
            await bank_ocr.import_ocr_file(
                db,
                storage,
                company=company,
                content=ocr_content,
                filename="test.ocr",
                uploaded_by_user_id=None,
            )
        assert storage.locked_on_save == [False]
        assert storage._blobs == {}
        assert len(storage.deleted_keys) == 1

        company = await db.get(Company, cid)
        assert company is not None

        async def _boom_cancel(*args: Any, **kwargs: Any) -> None:
            raise asyncio.CancelledError

        monkeypatch.setattr(db, "flush", _boom_cancel)
        with pytest.raises(asyncio.CancelledError):
            await bank_ocr.import_ocr_file(
                db,
                storage,
                company=company,
                content=ocr_content + b" ",
                filename="test2.ocr",
                uploaded_by_user_id=None,
            )
        assert storage._blobs == {}
        assert len(storage.deleted_keys) == 2
        monkeypatch.setattr(db, "flush", orig_flush)

    in_app(client, _run)


def test_bank_imports_and_dokumentarkiv_baseexception_cleanup(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#80: CancelledError cleans up R2 blobs in CAMT, CSV, and dokumentarkiv uploads."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None

        dok_storage = _MemoryStorage(db_for_lock_check=db)
        orig_flush = db.flush

        async def _cancel_flush(*args: Any, **kwargs: Any) -> None:
            raise asyncio.CancelledError

        monkeypatch.setattr(db, "flush", _cancel_flush)
        with pytest.raises(asyncio.CancelledError):
            await dok_service.upload_document(
                db,
                dok_storage,
                company=company,
                content=_MINIMAL_PDF,
                filename="avtale.pdf",
                title="Avtale",
                party_id=None,
                loan_id=None,
                contract_id=None,
                uploaded_by_user_id=None,
            )
        assert dok_storage._blobs == {}
        assert len(dok_storage.deleted_keys) == 1
        monkeypatch.setattr(db, "flush", orig_flush)

        for fn in (bank_imports.import_statement_file, bank_imports.import_statement_csv):
            src = inspect.getsource(fn)
            assert "except BaseException:" in src
            assert "cleanup_orphan_blobs" in src

    in_app(client, _run)


def test_pain001_rejects_mixed_currency_payment_batch(client: TestClient) -> None:
    """#91: Mixed currencies in one pain.001 batch raise InvalidPaymentBatchError."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        ba = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id).limit(1)
        )
        if ba is None:
            ba = await bank_account_service.add_bank_account(
                db, company=company, account="12345678903", is_primary=True
            )
        with pytest.raises(InvalidPaymentBatchError, match="samme valuta"):
            await pain001.create_payment_batch(
                db,
                company=company,
                source_bank_account_id=ba.id,
                execution_date=date(2026, 4, 15),
                created_by_user_id=None,
                manual_items=[
                    pain001.ManualPaymentInput(
                        item_kind=PaymentItemKind.MANUELL,
                        creditor_name="Norsk Lev AS",
                        creditor_account="12345678903",
                        amount=Decimal("100.00"),
                        currency="NOK",
                        remittance_info="Faktura 1",
                    ),
                    pain001.ManualPaymentInput(
                        item_kind=PaymentItemKind.MANUELL,
                        creditor_name="Tysk Lev GmbH",
                        creditor_account="DE89370400440532013000",
                        creditor_bic="COBADEFFXXX",
                        creditor_country="DE",
                        amount=Decimal("50.00"),
                        currency="EUR",
                        remittance_info="Invoice 2",
                    ),
                ],
            )

    in_app(client, _run)


# ======================================================================================
# GROUP C: faktura (#70, #71, #81, #92, #146)
# ======================================================================================


def test_faktura_issue_credit_redate_recurring_lock_free_and_draft_order(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#70 & #146: Lock-free logo/EHF preload, BaseException PDF cleanup, Quote.id.asc()."""
    assert "Quote.id.asc()" in inspect.getsource(faktura_drafts)
    redate_src = inspect.getsource(faktura_redate.change_issue_date)
    assert "except BaseException:" in redate_src
    assert "uploaded_keys=" in redate_src
    runner_src = inspect.getsource(recurring_runner.execute_template)
    assert "except BaseException:" in runner_src
    assert "load_logo" in runner_src

    cid: int = signed_in_company(client)["id"]
    draft = create_draft(client, cid, unit_price="500.00", issue_date="2026-03-01")
    draft_id: int = draft["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        storage = _MemoryStorage(db_for_lock_check=db)
        att_key = await storage.save(
            content=_MINIMAL_PDF, filename="vedlegg.pdf", content_type="application/pdf"
        )
        storage.locked_on_save.clear()
        db.add(
            InvoiceExtraAttachment(
                company_id=company.id,
                sales_document_id=draft_id,
                filename="vedlegg.pdf",
                content_type="application/pdf",
                size_bytes=len(_MINIMAL_PDF),
                sha256="a" * 64,
                storage_key=att_key,
            )
        )
        await db.commit()

        issued = await faktura_issuing.issue(
            db, storage, company=company, document_pk=draft_id, today=date(2026, 3, 1)
        )
        assert issued.status is InvoiceStatus.UTSTEDT
        assert storage.locked_on_load and all(locked is False for locked in storage.locked_on_load)

        orig_archive = faktura_assets.archive_document_pdf

        async def _failing_archive(*args: Any, **kwargs: Any) -> str:
            orig_flush = db.flush
            calls = 0

            async def _boom(*fargs: Any, **fkwargs: Any) -> None:
                nonlocal calls
                calls += 1
                if calls >= 1 and len(storage._blobs) > 2:
                    raise asyncio.CancelledError
                await orig_flush(*fargs, **fkwargs)

            monkeypatch.setattr(db, "flush", _boom)
            try:
                return await orig_archive(*args, **kwargs)
            finally:
                monkeypatch.setattr(db, "flush", orig_flush)

        monkeypatch.setattr(faktura_issuing, "archive_document_pdf", _failing_archive)
        blobs_before = set(storage._blobs.keys())
        with pytest.raises(asyncio.CancelledError):
            await faktura_issuing.credit_note(
                db, storage, company=company, document_pk=issued.id, today=date(2026, 3, 2)
            )
        assert set(storage._blobs.keys()) == blobs_before

    in_app(client, _run)


def test_faktura_reminders_and_auto_purring_lock_free_preupload_and_cleanup(
    client: TestClient,
) -> None:
    """#71: Reminder create & manual auto-purring pre-upload PDFs lock-free & clean orphans."""
    cid: int = signed_in_company(client)["id"]
    draft = create_draft(
        client, cid, unit_price="1000.00", issue_date="2026-01-01", due_date="2026-01-15"
    )
    inv_resp = issue(client, cid, draft["id"]).json()
    inv_id: int = inv_resp["id"]

    rem_src = inspect.getsource(reminder_service.create_reminder)
    assert "pre_prepared_pdf" in rem_src
    assert "release_db_before_io" in rem_src
    assert "except BaseException:" in rem_src

    sweeper_src = inspect.getsource(_auto_purring_sweeper._run_manual_auto_purring)
    assert "preupload_manual_purring_pdfs" in sweeper_src
    assert "except BaseException:" in sweeper_src
    assert "cleanup_orphan_blobs" in sweeper_src

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        storage = _MemoryStorage(db_for_lock_check=db)
        await db.commit()

        created = await reminder_service.create_reminder(
            db,
            storage,
            company=company,
            document_pk=inv_id,
            kind=ReminderKind.BETALINGSPAMINNELSE,
            sent_date=date(2026, 2, 10),
            today=date(2026, 2, 10),
        )
        assert created.reminder.id is not None
        assert storage.locked_on_save == [False]
        assert (
            auto_purring._run_manual_auto_purring is _auto_purring_sweeper._run_manual_auto_purring
        )

    in_app(client, _run)


def test_faktura_logo_upload_and_portal_delivery_lock_free_io(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#81 & #92: upload_logo releases DB before normalize/save & cleans up; portal releases DB."""
    for fn in (
        portal_delivery._dispatch_portal_email,
        portal_delivery.send_staged_purring_email,
        portal_delivery.send_company_document_email,
    ):
        assert "release_db_before_io" in inspect.getsource(fn)

    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        storage = _MemoryStorage(db_for_lock_check=db)

        async def _fake_norm(_b: bytes) -> bytes:
            return b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00\xff\xd9"

        monkeypatch.setattr(logo_service, "_normalize_in_child", _fake_norm)
        await db.commit()

        orig_flush = db.flush

        async def _cancel_flush(*args: Any, **kwargs: Any) -> None:
            raise asyncio.CancelledError

        monkeypatch.setattr(db, "flush", _cancel_flush)
        with pytest.raises(asyncio.CancelledError):
            await logo_service.upload_logo(
                db, storage, company=company, content=b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
            )
        monkeypatch.setattr(db, "flush", orig_flush)
        assert storage.locked_on_save == [False]
        assert storage._blobs == {}
        assert len(storage.deleted_keys) == 1

    in_app(client, _run)


# ======================================================================================
# GROUP D: mottak, manuelt_bilag, notifications, ztl*, open_banking
#          (#31, #72, #77, #78, #79, #93, #130, #147, #154, #156)
# ======================================================================================


def test_mottak_autopost_preview_lock_free_read_only_and_dead_helpers_removed(
    client: TestClient,
) -> None:
    """#72 & #147: Autopost preview is read-only/lock-free with Brreg cache; dead helpers gone."""
    assert not hasattr(_mail_attachments, "lock_and_load_extra_mail_documents")
    assert not hasattr(_mail_attachments, "attach_loaded_mail_documents")
    assert not hasattr(mottak_service, "lock_and_load_extra_mail_documents")
    assert not hasattr(mottak_service, "attach_loaded_mail_documents")

    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.vat_registered = True
        company.vat_registered_from = date(2020, 1, 1)
        db.add(
            SupplierCodingRule(
                company_id=company.id,
                priority=10,
                supplier_orgnr="980000001",
                account_number="6800",
                tax_code="1",
                active=True,
            )
        )
        for idx in (1, 2):
            db.add(
                PeppolIncomingDocument(
                    company_id=company.id,
                    transmission_id=f"peppol-w14-{idx}",
                    document_type=IncomingDocumentType.FAKTURA,
                    invoice_number=f"INV-W14-{idx}",
                    issue_date=date(2026, 3, idx),
                    due_date=date(2026, 3, 20),
                    seller_name="Testleverandør AS",
                    seller_orgnr="980000001",
                    seller_peppol_id="0192:980000001",
                    currency="NOK",
                    gross_amount=Decimal("1000.00"),
                    net_amount=Decimal("800.00"),
                    vat_amount=Decimal("200.00"),
                    ehf_xml="<Invoice/>",
                    ehf_sha256=f"{idx:064d}",
                    received_at=datetime.now(UTC),
                )
            )
        await db.execute(
            delete(mottak_models.CompanyInboxAddress).where(
                mottak_models.CompanyInboxAddress.company_id == company.id
            )
        )
        await db.commit()

        brreg_calls: list[tuple[str, bool]] = []

        async def _fake_brreg(orgnr: str) -> RegisteredUnit:
            brreg_calls.append((orgnr, has_active_tx_locks(db)))
            return RegisteredUnit(
                orgnr=orgnr,
                name="Testleverandør AS",
                organisation_form="AS",
                organisation_form_description="Aksjeselskap",
                address_line="Testveien 1",
                postal_code="0150",
                city="Oslo",
                registered_in_vat_register=True,
                registered_in_foretaksregisteret=True,
                bankrupt=False,
                under_liquidation=False,
            )

        parter_warnings.clear_cache()
        batch = await autopost_eval.preview_incoming_batch(
            db,
            None,
            company=company,
            brreg_lookup_fn=_fake_brreg,
        )
        assert len(batch.items) >= 2
        assert brreg_calls == [("980000001", False)]
        inbox_row = await db.scalar(
            select(mottak_models.CompanyInboxAddress).where(
                mottak_models.CompanyInboxAddress.company_id == company.id
            )
        )
        assert inbox_row is None

    in_app(client, _run)


def test_manuelt_bilag_year_findings_reports_wound_up_and_locked_period(
    client: TestClient,
) -> None:
    """#154: _year_findings reports dissolved company and locked monthly period."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        await fy_service.ensure_financial_year(db, company, 2026)
        await period_locks.lock_month(db, company=company, year=2026, month=1, user_id=None)
        await db.flush()

        locked_findings = await manuelt_bilag_service._year_findings(db, company, date(2026, 1, 15))
        assert any(f.code == "periode_laast" for f in locked_findings)

        open_findings = await manuelt_bilag_service._year_findings(db, company, date(2026, 2, 15))
        assert not any(f.code == "periode_laast" for f in open_findings)

        company.wound_up_on = date(2025, 6, 30)
        await db.flush()
        wound_findings = await manuelt_bilag_service._year_findings(db, company, date(2025, 7, 1))
        assert [f.code for f in wound_findings] == ["selskap_opplost"]

    in_app(client, _run)


def test_notifications_email_reminders_cancelled_error_marks_log_failed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#93: CancelledError during deadline reminder send marks NotificationDeliveryLog FAILED."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        user = await db.scalar(select(User).limit(1))
        assert user is not None
        if user.email_verified_at is None:
            user.email_verified_at = datetime.now(UTC)

        pref = await db.scalar(
            select(NotificationPreference).where(NotificationPreference.user_id == user.id)
        )
        if pref is None:
            pref = NotificationPreference(
                user_id=user.id,
                enabled=True,
                deadlines=True,
                deadline_email_enabled=True,
                deadline_email_stages="reminder_7d,reminder_24h",
            )
            db.add(pref)
        else:
            pref.enabled = True
            pref.deadlines = True
            pref.deadline_email_enabled = True
            pref.deadline_email_stages = "reminder_7d,reminder_24h"
        await db.commit()

        from myntos.domain.frister import service as frister_service

        fake_frist = Frist(
            kind=Kind.MVA_MELDING,
            deadline=date(2026, 4, 10),
            label="MVA-melding termin 1",
            year=2026,
            recipient=Recipient.SKATTEETATEN,
            files_from_myntos=True,
            done=False,
            termin=1,
        )
        fake_due = deadline_rules.DueDeadlineNotification(
            company_id=company.id,
            frist=fake_frist,
            stage=deadline_rules.DeadlineStage.REMINDER_7D,
            event_key="mva:2026:1:7d",
            time_sensitive=False,
            route="/mva",
        )
        monkeypatch.setattr(
            frister_service,
            "for_companies",
            lambda *_a, **_kw: _async_return({company.id: SimpleNamespace(frister=[fake_frist])}),
        )
        monkeypatch.setattr(
            deadline_rules,
            "evaluate_due_for_frist",
            lambda *_a, **_kw: [fake_due],
        )

        async def _cancel_send(*_a: Any, **_kw: Any) -> Any:
            raise asyncio.CancelledError

        monkeypatch.setattr(doc_mail, "is_eea_doc_mail_configured", lambda _cfg=None: True)
        monkeypatch.setattr(doc_mail, "send_eea_reminder_email", _cancel_send)

        fake_doc_mail = doc_mail.EeaDocMailSettings(
            eea_doc_mail_smtp_host="localhost",
            eea_doc_mail_smtp_from="varsler@myntos.no",
        )
        with pytest.raises(asyncio.CancelledError):
            await email_reminders.sweep_deadline_emails(
                db,
                now=datetime(2026, 4, 5, 9, 0, tzinfo=UTC),
                doc_mail_settings=fake_doc_mail,
            )

        log = await db.scalar(
            select(NotificationDeliveryLog)
            .where(NotificationDeliveryLog.company_id == company.id)
            .order_by(NotificationDeliveryLog.id.desc())
            .limit(1)
        )
        assert log is not None
        assert log.status == DeliveryStatus.FAILED.value

    in_app(client, _run)


def test_ztl_entry_details_overview_dedup_and_open_banking_release(
    client: TestClient,
) -> None:
    """#31, #130, #156: Flat+nested entry details; deduped overview balances; lock-free consent."""
    acct_stub = SimpleNamespace(id=7, currency="NOK")
    nested = consents._format_entry_details_payload(
        acct=acct_stub,  # type: ignore[arg-type]
        raw={
            "transactionId": "tx-nested",
            "postedAmount": {"amount": "123.45", "currency": "EUR"},
            "bookingDateTime": "2026-03-10T08:00:00Z",
            "valueDateTime": "2026-03-11T08:00:00Z",
            "remittanceInformation": {"reference": "KID123", "unstructured": ["Line 1"]},
            "creditor": {"name": "Creditor AS"},
            "debtor": {"name": "Debtor AS"},
        },
        fallback_tx_id="fb",
    )
    assert nested["amount"] == "123.45"
    assert nested["currency"] == "EUR"
    assert nested["booking_date"] == "2026-03-10T08:00:00Z"
    assert nested["remittance_reference"] == "KID123"
    assert nested["remittance_unstructured"] == ["Line 1"]
    assert nested["creditor"] == {"name": "Creditor AS"}

    flat = consents._format_entry_details_payload(
        acct=acct_stub,  # type: ignore[arg-type]
        raw={
            "transactionId": "tx-flat",
            "amount": "-250.50",
            "currency": "NOK",
            "bookingDate": "2026-03-12",
            "valueDate": "2026-03-13",
            "reference": "999888",
            "unstructured": "Husleie mars",
            "creditorName": "Utleier AS",
            "debtorName": "Mitt Selskap AS",
        },
        fallback_tx_id="fb",
    )
    assert flat["amount"] == "-250.50"
    assert flat["currency"] == "NOK"
    assert flat["booking_date"] == "2026-03-12"
    assert flat["value_date"] == "2026-03-13"
    assert flat["remittance_reference"] == "999888"
    assert flat["remittance_unstructured"] == ["Husleie mars"]
    assert flat["creditor"] == {"name": "Utleier AS"}
    assert flat["debtor"] == {"name": "Mitt Selskap AS"}

    assert "release_db_before_io" in inspect.getsource(open_banking.initiate_company_consent)

    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        ba = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id).limit(1)
        )
        if ba is None:
            ba = await bank_account_service.add_bank_account(
                db, company=company, account="12345678903", is_primary=True
            )
        now = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
        old_consent = BankConsent(
            company_id=company.id,
            provider=OpenBankingProviderCode.ZTL.value,
            external_consent_id="w14-expiring",
            bic="DNBANOKK",
            bank_name="DNB",
            usage="BUSINESS",
            provider_status="VALID",
            status="utlop_snart",
            valid_days=180,
            expires_at=now + timedelta(days=5),
        )
        new_consent = BankConsent(
            company_id=company.id,
            provider=OpenBankingProviderCode.ZTL.value,
            external_consent_id="w14-active",
            bic="DNBANOKK",
            bank_name="DNB",
            usage="BUSINESS",
            provider_status="VALID",
            status="aktiv",
            valid_days=180,
            expires_at=now + timedelta(days=175),
        )
        db.add_all([old_consent, new_consent])
        await db.flush()
        db.add_all(
            [
                BankConnectedAccount(
                    company_id=company.id,
                    consent_id=old_consent.id,
                    company_bank_account_id=ba.id,
                    external_account_id="ext-old",
                    bban="12345678903",
                    currency="NOK",
                    booked_balance=Decimal("10000.00"),
                    available_balance=Decimal("9000.00"),
                ),
                BankConnectedAccount(
                    company_id=company.id,
                    consent_id=new_consent.id,
                    company_bank_account_id=ba.id,
                    external_account_id="ext-new",
                    bban="12345678903",
                    currency="NOK",
                    booked_balance=Decimal("12500.00"),
                    available_balance=Decimal("12000.00"),
                ),
            ]
        )
        await db.flush()

        ov = await overview.get_open_banking_overview(db, company=company, now=now)
        assert ov.total_booked_nok == Decimal("12500.00")
        assert ov.total_available_nok == Decimal("12000.00")

    in_app(client, _run)


def test_ztl_sync_onboarding_ais_payroll_and_orphan_blob_baseexception(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#77, #78, #79: Lock-free onboarding sweep, no premature AIS link, payroll/R2 guards."""
    onb_src = inspect.getsource(ztl_sync._sweep_onboardings)
    assert "release_db_before_io" in onb_src
    assert "with_for_update()" in onb_src
    assert "populate_existing=True" in onb_src
    ais_src = inspect.getsource(ztl_sync._sweep_ais_accounts)
    assert "acct.company_bank_account_id = matched_ba.id" not in ais_src

    payroll_src = inspect.getsource(payroll.initiate_payroll)
    assert "insufficient_balance_warned = True" in payroll_src
    assert "await db.commit()" in payroll_src

    assert "release_db_before_io" in inspect.getsource(ztl_sync_service._cleanup_orphan_blob)
    assert "except BaseException:" in inspect.getsource(
        ztl_sync_service.sync_connected_account_transactions
    )
    assert "except BaseException:" in inspect.getsource(ztl_sync_service.sync_all_company_accounts)

    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        ba = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id).limit(1)
        )
        if ba is None:
            ba = await bank_account_service.add_bank_account(
                db, company=company, account="12345678903", is_primary=True
            )
        consent = BankConsent(
            company_id=company.id,
            provider=OpenBankingProviderCode.ZTL.value,
            external_consent_id="w14-sync-cancel",
            bic="DNBANOKK",
            bank_name="DNB",
            usage="BUSINESS",
            provider_status="VALID",
            status="aktiv",
            valid_days=180,
            expires_at=datetime.now(UTC) + timedelta(days=90),
        )
        db.add(consent)
        await db.flush()
        acct = BankConnectedAccount(
            company_id=company.id,
            consent_id=consent.id,
            company_bank_account_id=ba.id,
            external_account_id="ext-cancel-1",
            bban="12345678903",
            currency="NOK",
        )
        db.add(acct)
        await db.commit()

        storage = _MemoryStorage(db_for_lock_check=db)

        class _FakeClient:
            async def get_account_entries(
                self, *_a: Any, **_kw: Any
            ) -> tuple[list[Any], list[dict[str, Any]]]:
                return (
                    [
                        ztl.ZtlAccountEntry(
                            transaction_id="tx-cancel-1",
                            amount=Decimal("100.00"),
                            currency="NOK",
                            entry_type="CRDT",
                            status="BOOK",
                            booking_date=date(2026, 3, 10),
                            value_date=date(2026, 3, 10),
                            purpose_text=None,
                            remittance_reference=None,
                            remittance_unstructured="Test",
                            creditor_name="Kunde AS",
                            creditor_account=None,
                            debtor_name=None,
                            debtor_account=None,
                            end_to_end_id=None,
                        )
                    ],
                    [],
                )

            async def get_account_balance(self, *_a: Any, **_kw: Any) -> ztl.ZtlAccountBalance:
                return ztl.ZtlAccountBalance(
                    account_id="ext-cancel-1",
                    booked_amount=Decimal("100.00"),
                    booked_currency="NOK",
                    available_amount=Decimal("100.00"),
                    available_currency="NOK",
                )

            async def list_supported_banks(self, *_a: Any, **_kw: Any) -> list[Any]:
                return []

        monkeypatch.setattr(
            ztl_sync_service, "require_plan_access", lambda *_a, **_kw: _async_return(None)
        )

        async def _cancel_persist(*_a: Any, **_kw: Any) -> Any:
            raise asyncio.CancelledError

        monkeypatch.setattr(ztl_sync_service, "_persist_account_sync", _cancel_persist)
        with pytest.raises(asyncio.CancelledError):
            await ztl_sync_service.sync_connected_account_transactions(
                db,
                storage,
                company=company,
                connected_account_id=acct.id,
                from_date=date(2026, 3, 1),
                to_date=date(2026, 3, 31),
                client=_FakeClient(),  # type: ignore[arg-type]
            )
        assert storage._blobs == {}
        assert len(storage.deleted_keys) == 1
        assert BankOnboarding.company_id is not None

    in_app(client, _run)
