"""Wave 15 domain-core security & correctness regression tests.

Covers all 12 Wave 15 ``@domain-core`` findings from ``#530`` / ``#523``:
- `#5`: Shielded ``db.commit()`` + in-coroutine ``committed`` flag in
  ``_auto_purring_sweeper._run_manual_auto_purring`` and ``feedback.attachments.attach_screenshot``
- `#39`: ``release_db_before_io`` in ``faktura.recurring.preview`` before SMP/logo I/O
- `#40`: ``mottak.ingest.upload_mail_documents`` defers ``ensure_inbox_address`` to Phase 2,
  releases DB before PDF/R2 I/O, tracks ``uploaded_keys``, and cleans up on ``BaseException``
- `#41`: ``manuelt_bilag.service.post_voucher`` pre-locks distinct FY rows in ascending
  ``(year, date)`` order before acquiring ``Journal FOR UPDATE``
- `#44`: ``faktura.reminders.service.create_reminder`` captures ``had_prior_locks`` and calls
  ``release_db_before_io`` after ``db.refresh(company)`` on drift re-upload
- `#45`: ``ztl_service.sync.sync_all_company_accounts`` retains prior savepoint keys for outer
  ``BaseException`` rollback; ``faktura.logo.delete_logo`` locks ``Company FOR UPDATE``
- `#46`: ``faktura._portal_attachments.get_extra_attachment_bytes`` calls ``release_db_before_io``
- `#89`: ``bank._ocr_parsers`` uses ASCII-only digit validation (no Unicode superscript crash)
- `#92`: ``faktura.mass.inkasso.build_inkasso_export_bundle`` converts foreign-currency totals
  to NOK via booked ``exchange_rate`` and emits ``totals_by_currency``
- `#93`: ``oppgjor.parsers`` caps ``str`` UTF-8 byte length and streaming CSV row count
- `#110` & `#112`: dead exports ``attach_incoming_ehf_documents`` and
  ``INVOICE_ELIGIBLE_BANK_ACCOUNT_KINDS`` removed
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core import doc_mail
from myntos.db.session import has_active_tx_locks
from myntos.domain.bank import _ocr_parsers
from myntos.domain.bank.errors import InvalidOcrFileError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    OpenBankingProviderCode,
)
from myntos.domain.faktura import _portal_attachments
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import reminders as reminders_pkg
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.mass import _auto_purring_sweeper, auto_purring, inkasso
from myntos.domain.faktura.models import (
    InvoiceReminder,
    RecurringInterval,
    ReminderKind,
    SalesDocument,
)
from myntos.domain.faktura.portal_models import AutoPurringPlan
from myntos.domain.faktura.recurring import preview as recurring_preview
from myntos.domain.faktura.reminders import eligibility as reminder_eligibility
from myntos.domain.faktura.reminders import service as reminder_service
from myntos.domain.feedback import attachments as feedback_attachments
from myntos.domain.feedback.models import Feedback, FeedbackKind, FeedbackSource, FeedbackStatus
from myntos.domain.ledger import company_submodels, parties
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company, CompanyBankAccount, PartyType
from myntos.domain.ledger.service import bank_accounts as bank_account_service
from myntos.domain.manuelt_bilag import service as manuelt_bilag_service
from myntos.domain.manuelt_bilag.views import LineInput, VoucherInput
from myntos.domain.mottak import duplicates as mottak_duplicates
from myntos.domain.mottak import hints as mottak_hints
from myntos.domain.mottak import ingest as mottak_ingest
from myntos.domain.mottak import models as mottak_models
from myntos.domain.oppgjor import parsers as oppgjor_parsers
from myntos.domain.oppgjor.errors import InvalidOppgjorError
from myntos.domain.oppgjor.parsers import primitives as oppgjor_primitives
from myntos.domain.oppgjor.parsers import settlement_csv as oppgjor_csv
from myntos.domain.peppol import _incoming_attachments as peppol_incoming_attachments
from myntos.domain.peppol import incoming_service as peppol_incoming_service
from myntos.domain.peppol import service as peppol_service
from myntos.integrations import ademico, peppol_smp
from myntos.integrations.ztl_service import _common as ztl_common
from myntos.integrations.ztl_service import sync as ztl_sync_service
from myntos.storage.base import ObjectNotFoundError
from tests.test_faktura_api import (
    CUSTOMER_ORGNR,
    THIS_YEAR,
    create_draft,
    issue,
    signed_in_company,
)
from tests.test_kontoplan import in_app

_MINIMAL_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
_MINIMAL_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _TrackingStorage:
    """In-memory DocumentStorage tracking live blobs, deletions, and DB transaction state."""

    def __init__(self, *, db: AsyncSession | None = None) -> None:
        self._blobs: dict[str, bytes] = {}
        self._seq = 0
        self.db = db
        self.in_tx_on_save: list[bool] = []
        self.in_tx_on_load: list[bool] = []
        self.locked_on_save: list[bool] = []
        self.deleted_keys: list[str] = []

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        _ = content_type
        if self.db is not None:
            self.in_tx_on_save.append(self.db.in_transaction())
            self.locked_on_save.append(has_active_tx_locks(self.db))
        self._seq += 1
        key = f"w15/{self._seq}/{filename}"
        self._blobs[key] = content
        return key

    async def save_derived(self, key: str, *, content: bytes, content_type: str) -> None:
        _ = content_type
        self._blobs[key] = content

    async def load(self, key: str) -> bytes:
        if self.db is not None:
            self.in_tx_on_load.append(self.db.in_transaction())
        if key not in self._blobs:
            raise ObjectNotFoundError(key)
        return self._blobs[key]

    async def delete(self, key: str) -> None:
        self.deleted_keys.append(key)
        self._blobs.pop(key, None)


def _issue_doc(client: TestClient, cid: int, **overrides: Any) -> tuple[int, date]:
    draft = create_draft(client, cid, **overrides)
    resp = issue(client, cid, int(draft["id"]))
    assert resp.status_code in {200, 201}, resp.text
    body = resp.json()
    return int(body["id"]), date.fromisoformat(body["due_date"])


# ======================================================================================
# #5: Shielded commit + committed flag inside run_uninterruptible
# ======================================================================================


def test_auto_purring_mid_commit_cancel_preserves_committed_blob_and_pre_commit_cleans(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#5: Mid-commit cancel keeps committed reminder blob; pre-commit cancel cleans orphans."""
    cid: int = signed_in_company(client)["id"]
    doc_id, due = _issue_doc(client, cid)
    as_of = due + timedelta(days=30)

    async def _run_mid_commit_cancel(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        db.add(
            AutoPurringPlan(
                company_id=company.id,
                enabled=True,
                reminder_days_after_due=5,
                purring_days_after_due=14,
                inkassovarsel_days_after_due=28,
                include_default_interest=False,
                auto_email_via_eea=True,
            )
        )
        await db.commit()

        storage = _TrackingStorage(db=db)
        monkeypatch.setattr(auto_purring, "is_eea_doc_mail_configured", lambda: True)

        commit_entered = asyncio.Event()
        release_commit = asyncio.Event()
        real_commit = db.commit
        intercepted = False

        async def _slow_commit() -> None:
            nonlocal intercepted
            if not intercepted and db.in_transaction():
                # Intercept only the Phase 1 reminder commit (when InvoiceReminder is staged).
                pending_rem = await db.scalar(
                    select(InvoiceReminder.id).where(InvoiceReminder.sales_document_id == doc_id)
                )
                if pending_rem is not None:
                    intercepted = True
                    commit_entered.set()
                    await release_commit.wait()
            await real_commit()

        monkeypatch.setattr(db, "commit", _slow_commit)

        task = asyncio.create_task(
            _auto_purring_sweeper._run_manual_auto_purring(
                db,
                storage,
                company=company,
                as_of=as_of,
                document_ids=[doc_id],
                recipient_emails={doc_id: "kunde@example.no"},
                send_emails=True,
                created_by_user_id=None,
            )
        )
        await asyncio.wait_for(commit_entered.wait(), timeout=5.0)
        task.cancel()
        await asyncio.sleep(0)
        release_commit.set()
        with pytest.raises(asyncio.CancelledError):
            await task

        monkeypatch.setattr(db, "commit", real_commit)
        reminder = await db.scalar(
            select(InvoiceReminder).where(
                InvoiceReminder.company_id == company.id,
                InvoiceReminder.sales_document_id == doc_id,
            )
        )
        assert reminder is not None
        # Critical #5 invariant: the committed reminder's PDF blob must still exist!
        assert reminder.pdf_storage_key in storage._blobs
        assert reminder.pdf_storage_key not in storage.deleted_keys

    in_app(client, _run_mid_commit_cancel)

    # Also verify pre-commit CancelledError DOES clean up pre-uploaded blobs.
    doc_id2, due2 = _issue_doc(client, cid)
    as_of2 = due2 + timedelta(days=30)

    async def _run_pre_commit_cancel(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        storage = _TrackingStorage(db=db)
        monkeypatch.setattr(auto_purring, "is_eea_doc_mail_configured", lambda: True)

        async def _cancel_create_reminder(*args: Any, **kwargs: Any) -> Any:
            raise asyncio.CancelledError

        monkeypatch.setattr(reminders_pkg, "create_reminder", _cancel_create_reminder)
        with pytest.raises(asyncio.CancelledError):
            await _auto_purring_sweeper._run_manual_auto_purring(
                db,
                storage,
                company=company,
                as_of=as_of2,
                document_ids=[doc_id2],
                recipient_emails={doc_id2: "kunde@example.no"},
                send_emails=True,
                created_by_user_id=None,
            )
        assert storage._blobs == {}
        assert len(storage.deleted_keys) == 1

    in_app(client, _run_pre_commit_cancel)


def test_feedback_attach_screenshot_mid_commit_cancel_preserves_blob_and_pre_commit_cleans(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#5: Feedback screenshot mid-commit cancel preserves committed blob; pre-commit cleans."""

    async def _fake_normalize(raw: bytes) -> tuple[bytes, str]:
        _ = raw
        return _MINIMAL_PNG, "image/png"

    monkeypatch.setattr(feedback_attachments, "normalize_screenshot", _fake_normalize)

    async def _run(db: AsyncSession) -> None:
        item1 = Feedback(
            reference_hash=hashlib.sha256(b"w15-fb-1").hexdigest(),
            kind=FeedbackKind.BUG,
            source=FeedbackSource.PERSON,
            text="Mid-commit cancel test feedback item",
            status=FeedbackStatus.NEW,
        )
        item2 = Feedback(
            reference_hash=hashlib.sha256(b"w15-fb-2").hexdigest(),
            kind=FeedbackKind.BUG,
            source=FeedbackSource.PERSON,
            text="Pre-commit cancel test feedback item",
            status=FeedbackStatus.NEW,
        )
        db.add_all([item1, item2])
        await db.commit()

        # Case 1: CancelledError arrives while db.commit() is executing.
        storage1 = _TrackingStorage(db=db)
        commit_entered = asyncio.Event()
        release_commit = asyncio.Event()
        real_commit = db.commit
        intercepted = False

        async def _slow_commit() -> None:
            nonlocal intercepted
            if not intercepted and item1.screenshot_storage_key is not None:
                intercepted = True
                commit_entered.set()
                await release_commit.wait()
            await real_commit()

        monkeypatch.setattr(db, "commit", _slow_commit)
        task = asyncio.create_task(
            feedback_attachments.attach_screenshot(db, storage1, item1, _MINIMAL_PNG)
        )
        await asyncio.wait_for(commit_entered.wait(), timeout=5.0)
        task.cancel()
        await asyncio.sleep(0)
        release_commit.set()
        with pytest.raises(asyncio.CancelledError):
            await task

        monkeypatch.setattr(db, "commit", real_commit)
        refreshed = await db.get(Feedback, item1.id)
        assert refreshed is not None
        assert refreshed.screenshot_storage_key is not None
        assert refreshed.screenshot_storage_key in storage1._blobs
        assert refreshed.screenshot_storage_key not in storage1.deleted_keys

        # Case 2: CancelledError arrives BEFORE db.commit() completes -> blob deleted.
        storage2 = _TrackingStorage(db=db)

        async def _cancel_before_commit(*args: Any, **kwargs: Any) -> Any:
            raise asyncio.CancelledError

        real_scalar = db.scalar
        monkeypatch.setattr(db, "scalar", _cancel_before_commit)
        with pytest.raises(asyncio.CancelledError):
            await feedback_attachments.attach_screenshot(db, storage2, item2, _MINIMAL_PNG)
        monkeypatch.setattr(db, "scalar", real_scalar)

        assert storage2._blobs == {}
        assert len(storage2.deleted_keys) == 1

    in_app(client, _run)


# ======================================================================================
# #39: Recurring preview releases DB before SMP lookup & logo storage loads
# ======================================================================================


def test_recurring_preview_and_pdf_release_db_before_smp_and_logo_io(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#39: preview_schedule and render_preview_pdf release DB before SMP and storage loads."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.logo_storage_key = "w15/logo.jpg"
        company.logo_content_type = "image/jpeg"
        await db.commit()

        customer = await parties.create_party(
            db,
            company=company,
            party_type=PartyType.KUNDE,
            name="Abonnent AS",
            orgnr=CUSTOMER_ORGNR,
        )
        await db.commit()

        storage = _TrackingStorage(db=db)
        storage._blobs["w15/logo.jpg"] = b"\xff\xd8\xff\xd9"

        smp_in_tx: list[bool] = []

        async def _fake_can_receive(orgnr: str, *, credit_note: bool = False) -> bool:
            _ = (orgnr, credit_note)
            smp_in_tx.append(db.in_transaction())
            return True

        monkeypatch.setattr(peppol_smp, "can_receive", _fake_can_receive)
        monkeypatch.setattr(ademico, "is_configured", lambda: True)
        monkeypatch.setattr(
            doc_mail,
            "get_eea_doc_mail_settings",
            doc_mail.EeaDocMailSettings,
        )

        spec = recurring_preview.RecurringPreviewSpec(
            party_id=customer.id,
            title="Månedlig avtale",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=date(2026, 4, 1),
            lines=(
                faktura_service.LineInput(
                    description="Rådgivning",
                    quantity=Decimal("1"),
                    unit_price=Decimal("1000.00"),
                    tax_code="0",
                ),
            ),
        )

        # Open a read transaction first, mimicking DbSession / CurrentCompany.
        await db.scalar(select(Company.id).where(Company.id == company.id))
        assert db.in_transaction() is True

        await recurring_preview.preview_recurring(
            db,
            company=company,
            spec=spec,
            storage=storage,
            check_peppol_smp=True,
        )
        assert smp_in_tx == [False]
        assert storage.in_tx_on_load == [False]

        # Also verify render_preview_pdf releases DB before logo_service.load_logo.
        await db.scalar(select(Company.id).where(Company.id == company.id))
        assert db.in_transaction() is True
        pdf_bytes, filename = await recurring_preview.render_preview_pdf(
            db,
            storage,
            company=company,
            spec=spec,
        )
        assert pdf_bytes.startswith(b"%PDF-")
        assert filename.endswith(".pdf")
        assert storage.in_tx_on_load == [False, False]

    in_app(client, _run)


# ======================================================================================
# #40: mottak/ingest.py defers ensure_inbox_address, releases DB, tracks uploaded_keys
# ======================================================================================


def test_mottak_upload_releases_db_before_io_defers_inbox_and_tracks_uploaded_keys(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#40: Brand-new company upload is tx-free during hints/R2 I/O and populates uploaded_keys."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.is_test = False
        await db.execute(
            delete(mottak_models.CompanyInboxAddress).where(
                mottak_models.CompanyInboxAddress.company_id == company.id
            )
        )
        await db.commit()

        storage = _TrackingStorage(db=db)
        hint_in_tx: list[bool] = []
        real_extract = mottak_hints.extract_hints_for_document

        async def _spy_extract(**kwargs: Any) -> mottak_hints.ExtractedReceiptHints:
            hint_in_tx.append(db.in_transaction())
            return await real_extract(**kwargs)

        monkeypatch.setattr(mottak_hints, "extract_hints_for_document", _spy_extract)

        # Simulate open read tx from auth/company dependency.
        await db.scalar(select(Company.id).where(Company.id == company.id))
        assert db.in_transaction() is True

        tracked_keys: list[str] = []
        created = await mottak_ingest.upload_mail_documents(
            db,
            storage,
            company=company,
            files=[("kvittering.pdf", _MINIMAL_PDF)],
            uploader_email="eier@example.no",
            uploader_name="Eier",
            domain="bilag.myntos.no",
            uploaded_keys=tracked_keys,
        )
        assert len(created) == 1
        assert hint_in_tx == [False]
        assert storage.in_tx_on_save == [False]
        assert tracked_keys == [created[0].storage_key]
        inbox = await db.scalar(
            select(mottak_models.CompanyInboxAddress).where(
                mottak_models.CompanyInboxAddress.company_id == company.id
            )
        )
        assert inbox is not None
        await db.commit()

        # Internal BaseException in Phase 2 cleans up blobs AND removes keys from uploaded_keys.
        storage2 = _TrackingStorage(db=db)
        tracked_keys2: list[str] = []

        async def _cancel_dup(*args: Any, **kwargs: Any) -> Any:
            raise asyncio.CancelledError

        monkeypatch.setattr(mottak_duplicates, "find_possible_duplicate", _cancel_dup)
        with pytest.raises(asyncio.CancelledError):
            await mottak_ingest.upload_mail_documents(
                db,
                storage2,
                company=company,
                files=[("kvittering2.pdf", _MINIMAL_PDF)],
                uploader_email="eier@example.no",
                uploader_name="Eier",
                domain="bilag.myntos.no",
                uploaded_keys=tracked_keys2,
            )
        assert storage2._blobs == {}
        assert len(storage2.deleted_keys) == 1
        assert tracked_keys2 == []

    in_app(client, _run)


# ======================================================================================
# #41: manuelt_bilag post_voucher ascending FinancialYear lock order
# ======================================================================================


def test_manuelt_bilag_post_voucher_prelocks_cross_year_fys_in_ascending_order(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#41: Cross-year corrections pre-lock FinancialYear rows ascending BEFORE Journal lock."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        y1 = THIS_YEAR
        y2 = THIS_YEAR + 1
        await ledger_service.ensure_financial_year(db, company, y1, on=date(y1, 6, 1))
        await ledger_service.ensure_financial_year(db, company, y2, on=date(y2, 6, 1))
        await db.commit()

        orig_y1 = await manuelt_bilag_service.post_voucher(
            db,
            company=company,
            entry=VoucherInput(
                occurred_on=date(y1, 11, 15),
                description=f"Kostnad {y1}",
                explanation=f"Førstegangsføring av kontorkostnad for november {y1}.",
                lines=(
                    LineInput(account_number="6800", debit=Decimal("500.00")),
                    LineInput(account_number="1920", credit=Decimal("500.00")),
                ),
            ),
            today=date(y2, 3, 1),
        )
        orig_y2 = await manuelt_bilag_service.post_voucher(
            db,
            company=company,
            entry=VoucherInput(
                occurred_on=date(y2, 2, 10),
                description=f"Kostnad {y2}",
                explanation=f"Førstegangsføring av kontorkostnad for februar {y2}.",
                lines=(
                    LineInput(account_number="6800", debit=Decimal("600.00")),
                    LineInput(account_number="1920", credit=Decimal("600.00")),
                ),
            ),
            today=date(y2, 3, 1),
        )
        await db.commit()

        events: list[tuple[str, int]] = []
        real_ensure_fy = ledger_service.ensure_financial_year
        real_journal = manuelt_bilag_service._journal

        async def _spy_ensure_fy(
            sess: AsyncSession, comp: Company, year: int, *, on: date | None = None
        ) -> Any:
            events.append(("fy", year))
            return await real_ensure_fy(sess, comp, year, on=on)

        async def _spy_journal(sess: AsyncSession, comp: Company) -> Any:
            events.append(("journal", 0))
            return await real_journal(sess, comp)

        monkeypatch.setattr(ledger_service, "ensure_financial_year", _spy_ensure_fy)
        monkeypatch.setattr(manuelt_bilag_service, "_journal", _spy_journal)

        # Direction A: y2 replacement correcting y1 original -> y1, y2, journal.
        events.clear()
        await manuelt_bilag_service.post_voucher(
            db,
            company=company,
            entry=VoucherInput(
                occurred_on=date(y2, 1, 20),
                description="Rettet kostnad",
                explanation=f"Korrigerer periode fra november {y1} til januar {y2}.",
                lines=(
                    LineInput(account_number="6800", debit=Decimal("500.00")),
                    LineInput(account_number="1920", credit=Decimal("500.00")),
                ),
            ),
            today=date(y2, 3, 1),
            corrects_pk=orig_y1.id,
        )
        assert events[:3] == [("fy", y1), ("fy", y2), ("journal", 0)]
        await db.commit()

        # Direction B: y1 replacement correcting y2 original -> STILL locks y1 then y2!
        events.clear()
        await manuelt_bilag_service.post_voucher(
            db,
            company=company,
            entry=VoucherInput(
                occurred_on=date(y1, 12, 20),
                description=f"Rettet tilbake til {y1}",
                explanation=f"Korrigerer kostnad tilbake til desember {y1} etter dokumentasjon.",
                lines=(
                    LineInput(account_number="6800", debit=Decimal("600.00")),
                    LineInput(account_number="1920", credit=Decimal("600.00")),
                ),
            ),
            today=date(y2, 3, 1),
            corrects_pk=orig_y2.id,
        )
        assert events[:3] == [("fy", y1), ("fy", y2), ("journal", 0)]
        await db.commit()

    in_app(client, _run)


# ======================================================================================
# #44: create_reminder captures had_prior_locks and releases DB after db.refresh on drift
# ======================================================================================


def test_create_reminder_respects_prior_locks_and_releases_db_after_refresh_on_drift(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#44: Drift re-upload releases DB when unlocked, but never rolls back caller's prior locks."""
    cid: int = signed_in_company(client)["id"]
    doc_id1, due1 = _issue_doc(client, cid)
    doc_id2, due2 = _issue_doc(client, cid)
    sent_day = max(due1, due2) + timedelta(days=10)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        real_eval = reminder_eligibility._evaluate_reminder

        # Case A: Unlocked caller + preview drift between Phase 1 and Phase 2.
        # On drift, create_reminder rolls back, refreshes company, calls release_db_before_io,
        # and uploads the fresh PDF with db.in_transaction() == False!
        eval_calls = 0

        def _drifting_eval(*args: Any, **kwargs: Any) -> Any:
            nonlocal eval_calls
            eval_calls += 1
            res = real_eval(*args, **kwargs)
            if eval_calls == 1:
                # Mutate pre_preview slightly so Phase 2 detects drift on attempt 0.
                return SimpleNamespace(
                    **{**res.__dict__, "new_due_date": sent_day + timedelta(days=20)}
                )
            return res

        storage1 = _TrackingStorage(db=db)
        monkeypatch.setattr(reminder_service, "_evaluate_reminder", _drifting_eval)
        await reminder_service.create_reminder(
            db,
            storage1,
            company=company,
            document_pk=doc_id1,
            kind=ReminderKind.BETALINGSPAMINNELSE,
            sent_date=sent_day,
            today=sent_day,
            preloaded_logo=None,
        )
        # Both initial save and drift re-upload must happen outside any DB transaction!
        assert storage1.in_tx_on_save == [False, False]
        await db.commit()

        # Case B: Caller already holds a FOR UPDATE lock before create_reminder.
        # Even on drift, db.rollback() MUST NOT be called (preserving caller's lock).
        eval_calls = 0
        rollback_calls = 0
        real_rollback = db.rollback

        async def _spy_rollback() -> None:
            nonlocal rollback_calls
            rollback_calls += 1
            await real_rollback()

        monkeypatch.setattr(db, "rollback", _spy_rollback)
        await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
        assert has_active_tx_locks(db) is True

        storage2 = _TrackingStorage(db=db)
        await reminder_service.create_reminder(
            db,
            storage2,
            company=company,
            document_pk=doc_id2,
            kind=ReminderKind.BETALINGSPAMINNELSE,
            sent_date=sent_day,
            today=sent_day,
            preloaded_logo=None,
        )
        assert rollback_calls == 0
        assert has_active_tx_locks(db) is True
        monkeypatch.setattr(db, "rollback", real_rollback)
        await db.commit()

    in_app(client, _run)


# ======================================================================================
# #45: ZTL bulk sync BaseException cleans ALL prior savepoint blobs + logo delete lock
# ======================================================================================


def test_ztl_sync_all_cleans_first_account_blob_when_second_account_raises_base_exception(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#45: Outer BaseException cleans Account 1's snapshot blob after its savepoint succeeded."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        ba1 = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id).limit(1)
        )
        if ba1 is None:
            ba1 = await bank_account_service.add_bank_account(
                db, company=company, account="12345678903", is_primary=True
            )
        ba2 = await bank_account_service.add_bank_account(
            db, company=company, account="12345678911", label="Konto 2"
        )
        now = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
        consent = BankConsent(
            company_id=company.id,
            provider=OpenBankingProviderCode.ZTL.value,
            external_consent_id="w15-ztl-consent",
            bic="DNBANOKK",
            bank_name="DNB",
            usage="BUSINESS",
            provider_status="VALID",
            status="aktiv",
            valid_days=180,
            expires_at=now + timedelta(days=120),
        )
        db.add(consent)
        await db.flush()
        acct1 = BankConnectedAccount(
            company_id=company.id,
            consent_id=consent.id,
            company_bank_account_id=ba1.id,
            external_account_id="w15-ext-1",
            bban=ba1.account,
            currency="NOK",
            name="Driftskonto 1",
        )
        acct2 = BankConnectedAccount(
            company_id=company.id,
            consent_id=consent.id,
            company_bank_account_id=ba2.id,
            external_account_id="w15-ext-2",
            bban=ba2.account,
            currency="NOK",
            name="Driftskonto 2",
        )
        db.add_all([acct1, acct2])
        await db.commit()

        storage = _TrackingStorage(db=db)
        fetch_counter = 0

        async def _fake_fetch(*args: Any, **kwargs: Any) -> Any:
            _ = (args, kwargs)
            return SimpleNamespace(
                effective_from=date(2026, 3, 1),
                effective_to=date(2026, 3, 31),
                parsed_entries=[],
                skipped_unbooked=0,
                booked_balance=Decimal("1000.00"),
                available_balance=Decimal("1000.00"),
                balance_currency="NOK",
                max_months=None,
                max_note=None,
            )

        async def _fake_preupload(*args: Any, **kwargs: Any) -> tuple[str, str, int, str]:
            nonlocal fetch_counter
            _ = (args, kwargs)
            fetch_counter += 1
            key = await storage.save(
                content=f'{{"acct": {fetch_counter}}}'.encode(),
                filename=f"ztl-{fetch_counter}.json",
                content_type="application/json",
            )
            return (f"digest-{fetch_counter}", f"ztl-{fetch_counter}.json", 16, key)

        persist_calls = 0

        async def _fake_persist(*args: Any, **kwargs: Any) -> Any:
            nonlocal persist_calls
            _ = args
            persist_calls += 1
            if persist_calls == 2:
                raise asyncio.CancelledError
            return ztl_common.SyncTransactionsResult(
                connected_account=kwargs["acct"],
                statement_id=None,
                from_date=date(2026, 3, 1),
                to_date=date(2026, 3, 31),
                lines_new=0,
                lines_known=0,
                skipped_unbooked=0,
                booked_balance=Decimal("1000.00"),
                available_balance=Decimal("1000.00"),
                balance_currency="NOK",
                ais_max_date_range_months=None,
                ais_max_date_range_note=None,
            )

        monkeypatch.setattr(ztl_sync_service, "_fetch_account_sync_remote", _fake_fetch)
        monkeypatch.setattr(ztl_sync_service, "_preupload_snapshot_if_needed", _fake_preupload)
        monkeypatch.setattr(ztl_sync_service, "_persist_account_sync", _fake_persist)

        with pytest.raises(asyncio.CancelledError):
            await ztl_sync_service.sync_all_company_accounts(
                db,
                storage,
                company=company,
                client=SimpleNamespace(),  # type: ignore[arg-type]
            )

        # BOTH Account 1 (whose savepoint succeeded) and Account 2's blobs must be cleaned!
        assert storage._blobs == {}
        assert len(storage.deleted_keys) == 2

    in_app(client, _run)


def test_delete_logo_locks_company_for_update_with_populate_existing(client: TestClient) -> None:
    """#45: delete_logo locks Company (populate_existing) and uses fresh DB key."""
    src = inspect.getsource(logo_service.delete_logo)
    assert ".with_for_update(" in src
    assert "populate_existing=True" in src

    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.logo_storage_key = "w15/old-logo.jpg"
        company.logo_content_type = "image/jpeg"
        await db.commit()

        # Simulate a concurrent logo replacement updating DB while caller holds stale ORM attr.
        await db.execute(
            update(Company)
            .where(Company.id == company.id)
            .values(logo_storage_key="w15/fresh-logo.jpg")
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        assert company.logo_storage_key == "w15/old-logo.jpg"

        storage = _TrackingStorage(db=db)
        storage._blobs["w15/fresh-logo.jpg"] = b"img"
        await logo_service.delete_logo(db, storage, company=company)
        assert has_active_tx_locks(db) is True
        await db.commit()
        assert "w15/fresh-logo.jpg" in storage.deleted_keys
        assert company.logo_storage_key is None

    in_app(client, _run)


# ======================================================================================
# #46: _portal_attachments.get_extra_attachment_bytes releases DB before storage.load
# ======================================================================================


def test_portal_get_extra_attachment_bytes_releases_db_before_storage_load(
    client: TestClient,
) -> None:
    """#46: get_extra_attachment_bytes closes read tx before storage.load."""
    cid: int = signed_in_company(client)["id"]
    draft = create_draft(client, cid)
    doc_id = int(draft["id"])

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        storage = _TrackingStorage(db=db)
        att = await _portal_attachments.upload_extra_attachment(
            db,
            storage,
            company=company,
            document_pk=doc_id,
            filename="timeliste.pdf",
            content=_MINIMAL_PDF,
            uploaded_by_user_id=None,
        )
        await db.commit()

        await db.scalar(select(Company.id).where(Company.id == company.id))
        assert db.in_transaction() is True
        data, loaded = await _portal_attachments.get_extra_attachment_bytes(
            db,
            storage,
            company=company,
            document_pk=doc_id,
            attachment_id=att.id,
        )
        assert data == _MINIMAL_PDF
        assert loaded.id == att.id
        assert storage.in_tx_on_load == [False]

    in_app(client, _run)


# ======================================================================================
# #89: OCR parsers reject non-ASCII Unicode digits (no int() ValueError / HTTP 500)
# ======================================================================================


def test_ocr_parser_rejects_non_ascii_unicode_digits_without_value_error() -> None:
    """#89: Superscript/Unicode digits in OCR fields never escape as raw ValueError."""

    # Helper builds an 80-char Nets OCR Giro record.
    def _rec(prefix: str, fields: dict[int, str]) -> str:
        buf = list(" " * 80)
        buf[: len(prefix)] = list(prefix)
        for start, val in fields.items():
            buf[start : start + len(val)] = list(val)
        return "".join(buf)

    # 1. Unicode superscript in settlement date -> InvalidOcrFileError
    bad_date_file = "\n".join(
        [
            _rec("NY000010", {16: "0000001"}),
            _rec("NY091030", {8: "0000001", 15: "15032\u00b2", 32: "00000000000010000"}),
        ]
    ).encode("utf-8")
    with pytest.raises(InvalidOcrFileError, match="oppgjørsdato"):
        _ocr_parsers.parse_nets_ocr(bad_date_file)

    # 2. Unicode superscript in øre amount -> InvalidOcrFileError
    bad_amt_file = "\n".join(
        [
            _rec("NY000010", {16: "0000001"}),
            _rec("NY091030", {8: "0000001", 15: "150326", 32: "0000000000001000\u00b2"}),
        ]
    ).encode("utf-8")
    with pytest.raises(InvalidOcrFileError, match="beløp"):
        _ocr_parsers.parse_nets_ocr(bad_amt_file)

    # 3. Unicode superscript in oppdrag account, debit payer account, and 88/89 trailers:
    #    never raises ValueError; invalid non-ASCII accounts are ignored cleanly.
    unicode_meta_file = "\n".join(
        [
            _rec("NY000010", {16: "0000001"}),
            _rec("NY090020", {24: "1234567890\u00b2"}),
            _rec("NY091030", {8: "0000001", 15: "150326", 32: "00000000000010000", 49: "12345"}),
            _rec("NY091031", {8: "0000001", 47: "9876543210\u00b2"}),
            _rec("NY090088", {8: "0000000\u00b2", 24: "0000000000001000\u00b2"}),
            _rec("NY000089", {8: "0000000\u00b2", 24: "0000000000001000\u00b2"}),
        ]
    ).encode("utf-8")
    parsed = _ocr_parsers.parse_nets_ocr(unicode_meta_file)
    assert parsed.bank_account_number is None
    assert len(parsed.payments) == 1
    assert parsed.payments[0].payer_account is None
    assert parsed.payments[0].amount == Decimal("100.00")


# ======================================================================================
# #92: Inkasso export converts foreign-currency totals to NOK + totals_by_currency
# ======================================================================================


def test_inkasso_export_bundle_converts_foreign_currency_totals_to_nok_and_groups_by_currency(
    client: TestClient,
) -> None:
    """#92: Mixed NOK + EUR inkasso export converts grand totals to NOK via booked FX rate."""
    cid: int = signed_in_company(client)["id"]
    nok_id, nok_due = _issue_doc(
        client,
        cid,
        lines=[
            {
                "description": "Norsk konsulenttime",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "0",
            }
        ],
    )
    eur_id, eur_due = _issue_doc(
        client,
        cid,
        currency_code="EUR",
        exchange_rate="11.5000",
        lines=[
            {
                "description": "EU consulting",
                "quantity": "1",
                "unit_price": "100.00",
                "tax_code": "0",
            }
        ],
    )
    as_of = max(nok_due, eur_due) + timedelta(days=30)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        bundle = await inkasso.build_inkasso_export_bundle(
            db,
            company=company,
            document_ids=[nok_id, eur_id],
            today=as_of,
        )
        assert bundle.totals_currency == "NOK"
        # 1000.00 NOK + (100.00 EUR * 11.50) = 2150.00 NOK (NEVER raw 1100.00!)
        assert bundle.total_principal == Decimal("2150.00")
        assert bundle.total_claim == (
            bundle.total_principal + bundle.total_fees + bundle.total_interest
        )
        by_ccy = {item.currency_code: item for item in bundle.totals_by_currency}
        assert set(by_ccy) == {"EUR", "NOK"}
        assert by_ccy["EUR"].total_principal == Decimal("100.00")
        assert by_ccy["NOK"].total_principal == Decimal("1000.00")

        # Verify booked FX rate came from SalesDocument.exchange_rate.
        eur_doc = await db.get(SalesDocument, eur_id)
        assert eur_doc is not None
        assert eur_doc.exchange_rate == Decimal("11.5000")

    in_app(client, _run)


# ======================================================================================
# #93: Settlement CSV str byte cap & streaming row cap
# ======================================================================================


def test_oppgjor_csv_enforces_str_byte_cap_and_streaming_row_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#93: Oversized str CSV and >MAX_SETTLEMENT_ROWS CSVs fail fast with InvalidOppgjorError."""
    assert oppgjor_primitives.MAX_SETTLEMENT_ROWS == 50_000
    assert oppgjor_parsers.MAX_SETTLEMENT_ROWS == 50_000

    # 1. ASCII str > 5 MB rejected in O(1)
    too_big_ascii = "a" * (oppgjor_primitives.MAX_SETTLEMENT_CSV_BYTES + 1)
    with pytest.raises(InvalidOppgjorError, match="maks 5 MB"):
        oppgjor_csv.parse_settlement_csv(too_big_ascii)

    # 2. Multi-byte UTF-8 str (< 5M chars, > 5 MB UTF-8 bytes) rejected
    too_big_utf8 = "ø" * (oppgjor_primitives.MAX_SETTLEMENT_CSV_BYTES // 2 + 10)
    assert len(too_big_utf8) < oppgjor_primitives.MAX_SETTLEMENT_CSV_BYTES
    with pytest.raises(InvalidOppgjorError, match="maks 5 MB"):
        oppgjor_csv.parse_settlement_csv(too_big_utf8)

    # 3. Streaming row cap enforced before full-file aggregation
    monkeypatch.setattr(oppgjor_csv, "MAX_SETTLEMENT_ROWS", 5)
    header = "OrderDate,TransactionType,Amount,Fee,NetAmount,Currency\n"
    row = "2026-03-01,CAPTURE,100.00,2.50,97.50,NOK\n"
    over_limit_csv = header + row * 6
    with pytest.raises(InvalidOppgjorError, match="flere enn 5 rader"):
        oppgjor_csv.parse_settlement_csv(over_limit_csv)


# ======================================================================================
# #110 & #112: Dead exports removed
# ======================================================================================


def test_dead_peppol_and_ledger_exports_removed() -> None:
    """#110 & #112: Dead Peppol/ledger exports are completely removed."""
    assert not hasattr(peppol_incoming_attachments, "attach_incoming_ehf_documents")
    assert not hasattr(peppol_incoming_service, "attach_incoming_ehf_documents")
    assert not hasattr(peppol_service, "attach_incoming_ehf_documents")
    assert "attach_incoming_ehf_documents" not in peppol_service.__all__
    assert not hasattr(company_submodels, "INVOICE_ELIGIBLE_BANK_ACCOUNT_KINDS")
