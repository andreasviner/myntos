"""Wave 16 domain-core tests (Part 1): companies, pain.001, recurring EHF/runner, auto-purring.

Covers Wave 16 ``@domain-core`` findings `#3`, `#7`, `#8`, `#65`, `#66` from ``#640``:
- `#3`: ``ledger/service/companies.py`` locks & reloads ``Company`` (``FOR UPDATE``,
  ``populate_existing=True``, ``closed_at IS NULL``) and re-checks ``orgnr`` /
  ``is_verified`` under lock in ``update_company_profile``,
  ``confirm_company_ownership``, and ``confirm_company_via_system_user``
- `#7`: ``bank/pain001.py`` + ``pain001_guards.py`` locks ``SupplierInvoice ASC`` and
  ``PayrollRun ASC`` ``FOR UPDATE`` inside ``export_payment_batch_pain001``
- `#8`: ``faktura/recurring/delivery.py`` + ``runner.py`` shields ``dispatch_recurring_ehf``
  with ``BaseException`` -> ``run_uninterruptible(_mark_aborted_uncertain())`` and
  uninterruptible post-send ``complete_reserved_send`` commit
- `#65`: ``faktura/recurring/runner.py`` + ``delivery.py`` shields Phase 1 & Phase 2
  commits with ``run_uninterruptible`` + ``committed`` guard, and removes lock-held
  ``peppol_smp.can_receive`` DNS/HTTP fallback
- `#66`: ``faktura/mass/auto_purring.py`` + ``_auto_purring_sweeper.py`` shields post-email
  & reminder commits via ``run_uninterruptible`` and cleans orphan reminder PDFs on failure
"""

from __future__ import annotations

import asyncio
import inspect
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.altinn.errors import SystemUserOrgnrMismatchError
from myntos.domain.bank import pain001, pain001_guards
from myntos.domain.bank.errors import PaymentBatchStateError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchKind,
    PaymentBatchStatus,
    PaymentItemKind,
    PaymentItemStatus,
)
from myntos.domain.faktura import portal_delivery
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import InvalidRecurringInvoiceError
from myntos.domain.faktura.mass import _auto_purring_sweeper, auto_purring
from myntos.domain.faktura.models import (
    InvoiceReminder,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringInvoiceRun,
    RecurringRunStatus,
    RecurringRunTrigger,
)
from myntos.domain.faktura.portal_models import (
    AutoPurringPlan,
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
)
from myntos.domain.faktura.recurring import delivery as recurring_delivery
from myntos.domain.faktura.recurring import runner as recurring_runner
from myntos.domain.faktura.recurring import templates as recurring_templates
from myntos.domain.identity.models import User
from myntos.domain.ledger import parties
from myntos.domain.ledger.errors import (
    CompanyNotFoundError,
    CompanyOrgnrLockedError,
    NotAuthorizedForPartyError,
)
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
    PartyType,
)
from myntos.domain.ledger.service import bank_accounts as bank_account_service
from myntos.domain.ledger.service import companies as company_service
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus
from myntos.domain.peppol.models import (
    PeppolRegistration,
    PeppolTransmission,
    TransmissionStatus,
)
from myntos.integrations import ademico, peppol_smp
from myntos.storage.base import ObjectNotFoundError
from tests.test_faktura_api import (
    CUSTOMER_ORGNR,
    THIS_YEAR,
    create_draft,
    issue,
    signed_in_company,
)
from tests.test_kontoplan import in_app


class _TrackingStorage:
    """In-memory DocumentStorage tracking blobs, deletions, and DB transaction state."""

    def __init__(self, *, db: AsyncSession | None = None) -> None:
        self._blobs: dict[str, bytes] = {}
        self._seq = 0
        self.db = db
        self.in_tx_on_save: list[bool] = []
        self.deleted_keys: list[str] = []

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        _ = content_type
        if self.db is not None:
            self.in_tx_on_save.append(self.db.in_transaction())
        self._seq += 1
        key = f"w16/{self._seq}/{filename}"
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


def _issue_doc(client: TestClient, cid: int, **overrides: Any) -> tuple[int, date]:
    draft = create_draft(client, cid, **overrides)
    resp = issue(client, cid, int(draft["id"]))
    assert resp.status_code in {200, 201}, resp.text
    body = resp.json()
    return int(body["id"]), date.fromisoformat(body["due_date"])


# ======================================================================================
# #3: Company FOR UPDATE + populate_existing blocks orgnr swap TOCTOU
# ======================================================================================


def test_company_verification_and_profile_lock_company_and_block_orgnr_swap_toctou(
    client: TestClient,
) -> None:
    """#3: Stale in-memory Company cannot verify a concurrently swapped orgnr or mutate verified."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        user = await db.scalar(select(User).limit(1))
        assert company is not None and user is not None
        orig_orgnr = company.orgnr
        assert orig_orgnr is not None
        victim_orgnr = CUSTOMER_ORGNR
        assert victim_orgnr != orig_orgnr

        # Simulate concurrent PATCH swapping orgnr to victim_orgnr while caller holds stale ORM.
        await db.execute(
            update(Company)
            .where(Company.id == company.id)
            .values(orgnr=victim_orgnr)
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        assert company.orgnr == orig_orgnr

        # confirm_company_ownership MUST lock/reload Company and refuse with 403!
        with pytest.raises(NotAuthorizedForPartyError):
            await company_service.confirm_company_ownership(
                db,
                company=company,
                user_id=user.id,
                authorized_parties={orig_orgnr: 77777},
            )
        assert company.orgnr == victim_orgnr
        assert company.is_verified is False

        # confirm_company_via_system_user MUST lock/reload Company and detect mismatch!
        await db.execute(
            update(Company)
            .where(Company.id == company.id)
            .values(orgnr=orig_orgnr)
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        assert company.orgnr == victim_orgnr
        with pytest.raises(SystemUserOrgnrMismatchError):
            await company_service.confirm_company_via_system_user(
                db,
                company=company,
                user_id=user.id,
                confirmed_orgnr=victim_orgnr,
            )
        assert company.orgnr == orig_orgnr
        assert company.is_verified is False

        # Simulate concurrent verification setting verified_at while caller holds stale unverified.
        await db.execute(
            update(Company)
            .where(Company.id == company.id)
            .values(verified_at=utc_now(), verified_by_user_id=user.id)
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        assert company.is_verified is False

        with pytest.raises(CompanyOrgnrLockedError):
            await company_service.update_company_profile(
                db,
                company=company,
                orgnr=victim_orgnr,
            )
        assert company.is_verified is True

        # Closed company is refused under lock with CompanyNotFoundError.
        await db.execute(
            update(Company)
            .where(Company.id == company.id)
            .values(closed_at=utc_now())
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        with pytest.raises(CompanyNotFoundError):
            await company_service.confirm_company_ownership(
                db,
                company=company,
                user_id=user.id,
                authorized_parties={orig_orgnr: 77777},
            )

    in_app(client, _run)


# ======================================================================================
# #7: pain.001 export locks SupplierInvoice ASC and PayrollRun ASC FOR UPDATE
# ======================================================================================


def test_pain001_export_locks_supplier_invoices_and_payroll_runs_in_ascending_order(
    client: TestClient,
) -> None:
    """#7: export_payment_batch_pain001 locks PaymentBatch -> SupplierInvoice ASC -> PayrollRun."""
    guard_src = inspect.getsource(pain001_guards.lock_and_check_export_conflicts)
    assert "SupplierInvoice.id.asc()" in guard_src
    assert "PayrollRun.id.asc()" in guard_src
    assert ".with_for_update()" in guard_src
    assert "populate_existing=True" in guard_src
    assert guard_src.index("SupplierInvoice.id.asc()") < guard_src.index("PayrollRun.id.asc()")

    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        user = await db.scalar(select(User).limit(1))
        assert company is not None and user is not None
        ba = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id).limit(1)
        )
        if ba is None:
            ba = await bank_account_service.add_bank_account(
                db, company=company, account="15062033158", is_primary=True
            )
        supplier = await parties.create_party(
            db,
            company=company,
            party_type=PartyType.LEVERANDOR,
            name="Lev AS",
            orgnr=CUSTOMER_ORGNR,
        )
        inv = await leverandor_service.register_supplier_invoice(
            db,
            company=company,
            party_id=supplier.id,
            invoice_number="LEV-W16-1",
            invoice_date=date(THIS_YEAR, 3, 1),
            due_date=date(THIS_YEAR, 3, 20),
            lines=[
                leverandor_service.SupplierInvoiceLineInput(
                    type_code="kontorrekvisita",
                    gross_amount=Decimal("1000.00"),
                    tax_code="0",
                )
            ],
            description="Testfaktura",
            supplier_bank_account="12345678903",
            created_by_user_id=user.id,
        )
        pr = PayrollRun(
            company_id=company.id,
            year=THIS_YEAR,
            month=3,
            period=f"{THIS_YEAR}-03",
            payday=date(THIS_YEAR, 3, 25),
            status=PayrollRunStatus.BOKFORT.value,
            aga_zone="1",
            aga_rate=Decimal("0.141"),
            otp_rate=Decimal("0.02"),
            total_gross=Decimal("10000.00"),
            total_forskuddstrekk=Decimal("3000.00"),
            total_net=Decimal("7000.00"),
            total_aga=Decimal("1410.00"),
            total_feriepenger_accrued=Decimal("1020.00"),
            created_by_user_id=user.id,
        )
        db.add(pr)
        await db.flush()

        batch = PaymentBatch(
            company_id=company.id,
            batch_reference="BATCH-W16-LOCK",
            batch_kind=PaymentBatchKind.BLANDET.value,
            status=PaymentBatchStatus.GODKJENT.value,
            source_bank_account_id=ba.id,
            execution_date=date(THIS_YEAR, 3, 25),
            currency="NOK",
            total_amount=Decimal("4000.00"),
            item_count=2,
            require_two_person_approval=False,
            created_by_user_id=user.id,
            approved_by_user_id=user.id,
            approved_at=utc_now(),
        )
        db.add(batch)
        await db.flush()
        db.add_all(
            [
                PaymentBatchItem(
                    company_id=company.id,
                    batch_id=batch.id,
                    end_to_end_id="E2E-W16-INV",
                    item_kind=PaymentItemKind.LEVERANDORFAKTURA.value,
                    supplier_invoice_id=inv.id,
                    creditor_name="Lev AS",
                    creditor_account="12345678903",
                    creditor_country="NO",
                    amount=Decimal("1000.00"),
                    currency="NOK",
                    remittance_info="LEV-W16-1",
                    status=PaymentItemStatus.VENTER.value,
                ),
                PaymentBatchItem(
                    company_id=company.id,
                    batch_id=batch.id,
                    end_to_end_id="E2E-W16-TAXS",
                    item_kind=PaymentItemKind.FORSKUDDSTREKK.value,
                    payroll_run_id=pr.id,
                    creditor_name="Skatteetaten",
                    creditor_account="76940524802",
                    creditor_country="NO",
                    amount=Decimal("3000.00"),
                    currency="NOK",
                    remittance_info="Skattetrekk",
                    status=PaymentItemStatus.VENTER.value,
                ),
            ]
        )
        await db.commit()

        executed_sql: list[str] = []

        def _capture_sql(
            _conn: Any, _cursor: Any, stmt: str, _params: Any, _ctx: Any, _many: bool
        ) -> None:
            executed_sql.append(stmt)

        sync_engine = db.get_bind()
        event.listen(sync_engine, "before_cursor_execute", _capture_sql)
        try:
            exported_batch, xml_bytes = await pain001.export_payment_batch_pain001(
                db,
                company=company,
                batch_id=batch.id,
                user_id=user.id,
                mark_exported=True,
            )
        finally:
            event.remove(sync_engine, "before_cursor_execute", _capture_sql)

        assert exported_batch.status == PaymentBatchStatus.EKSPORTERT.value
        assert b"CstmrCdtTrfInitn" in xml_bytes
        pb_idx = next(i for i, s in enumerate(executed_sql) if "FROM payment_batch " in s)
        inv_idx = next(
            i
            for i, s in enumerate(executed_sql)
            if "FROM supplier_invoice" in s and "ORDER BY supplier_invoice.id ASC" in s
        )
        pr_idx = next(
            i
            for i, s in enumerate(executed_sql)
            if "FROM payroll_run" in s and "ORDER BY payroll_run.id ASC" in s
        )
        assert pb_idx < inv_idx < pr_idx
        await db.commit()

        # Competing active PSD2 payment on the same supplier invoice blocks a second GODKJENT batch.
        consent = BankConsent(
            company_id=company.id,
            provider=OpenBankingProviderCode.ZTL.value,
            external_consent_id="w16-c1",
            bic="DNBANOKK",
            bank_name="DNB",
            usage="BUSINESS",
            provider_status="VALID",
            status="aktiv",
            valid_days=180,
            expires_at=utc_now() + timedelta(days=90),
        )
        db.add(consent)
        await db.flush()
        conn_acct = BankConnectedAccount(
            company_id=company.id,
            consent_id=consent.id,
            company_bank_account_id=ba.id,
            external_account_id="w16-acct",
            bban=ba.account,
            currency="NOK",
        )
        db.add(conn_acct)
        await db.flush()
        db.add(
            BankPaymentInstruction(
                company_id=company.id,
                connected_account_id=conn_acct.id,
                kind=BankPaymentKind.DOMESTIC.value,
                supplier_invoice_id=inv.id,
                source_account=ba.account,
                creditor_name="Lev AS",
                creditor_account="12345678903",
                creditor_country="NO",
                amount=Decimal("1000.00"),
                currency="NOK",
                due_date=date(THIS_YEAR, 3, 25),
                end_to_end_id="E2E-PSD2-LIVE",
                status="InProgress",
            )
        )
        batch2 = PaymentBatch(
            company_id=company.id,
            batch_reference="BATCH-W16-DUP",
            batch_kind=PaymentBatchKind.LEVERANDOR.value,
            status=PaymentBatchStatus.GODKJENT.value,
            source_bank_account_id=ba.id,
            execution_date=date(THIS_YEAR, 3, 25),
            currency="NOK",
            total_amount=Decimal("1000.00"),
            item_count=1,
            require_two_person_approval=False,
            created_by_user_id=user.id,
            approved_by_user_id=user.id,
            approved_at=utc_now(),
        )
        db.add(batch2)
        await db.flush()
        db.add(
            PaymentBatchItem(
                company_id=company.id,
                batch_id=batch2.id,
                end_to_end_id="E2E-W16-INV2",
                item_kind=PaymentItemKind.LEVERANDORFAKTURA.value,
                supplier_invoice_id=inv.id,
                creditor_name="Lev AS",
                creditor_account="12345678903",
                creditor_country="NO",
                amount=Decimal("1000.00"),
                currency="NOK",
                remittance_info="LEV-W16-1",
                status=PaymentItemStatus.VENTER.value,
            )
        )
        await db.commit()

        with pytest.raises(PaymentBatchStateError):
            await pain001.export_payment_batch_pain001(
                db, company=company, batch_id=batch2.id, user_id=user.id
            )

    in_app(client, _run)


# ======================================================================================
# #8 & #65: Recurring EHF BaseException shielding, Phase 1/2 commits, no lock-held SMP
# ======================================================================================


def test_recurring_ehf_dispatch_shields_cancelled_send_and_post_send_commit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#8: CancelledError during ademico.send marks send_uncertain; post-send cancel keeps ID."""
    cid: int = signed_in_company(client)["id"]
    doc_id1, _ = _issue_doc(client, cid)
    doc_id2, _ = _issue_doc(client, cid)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.verified_at = utc_now()
        db.add(
            PeppolRegistration(
                company_id=company.id,
                orgnr=company.orgnr or "910000004",
                remote_company_id="LE-W16",
                remote_registration_id="REG-W16",
                verified_at=utc_now(),
            )
        )
        await db.commit()

        # Case A: CancelledError during ademico.send -> marked send_uncertain (not stuck sending-*)
        send_started = asyncio.Event()
        release_send = asyncio.Event()

        async def _slow_send_cancel(*args: Any, **kwargs: Any) -> Any:
            _ = (args, kwargs)
            send_started.set()
            await release_send.wait()
            return SimpleNamespace(id="NEVER", delivery=SimpleNamespace(status="pending"))

        monkeypatch.setattr(ademico, "send", _slow_send_cancel)
        task1 = asyncio.create_task(
            recurring_delivery.dispatch_recurring_ehf(
                db,
                company=company,
                template_id=1,
                document_id=doc_id1,
                run_id=1,
                trigger_value="automatisk",
                commit_before_delivery=True,
            )
        )
        await asyncio.wait_for(send_started.wait(), timeout=5.0)
        task1.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task1

        tx1 = await db.scalar(
            select(PeppolTransmission).where(PeppolTransmission.document_pk == doc_id1)
        )
        assert tx1 is not None
        assert tx1.failure_category == "send_uncertain"

        # Case B: CancelledError during post-send db.commit() still persists sent.id!
        async def _ok_send(*args: Any, **kwargs: Any) -> Any:
            _ = (args, kwargs)
            return SimpleNamespace(
                id="ADEMICO-W16-SENT",
                delivery=SimpleNamespace(
                    status=TransmissionStatus.PENDING.value,
                    failure_category=None,
                    failure_message=None,
                ),
            )

        monkeypatch.setattr(ademico, "send", _ok_send)
        post_commit_entered = asyncio.Event()
        release_post_commit = asyncio.Event()
        real_commit = db.commit
        commit_count = 0

        async def _slow_second_commit() -> None:
            nonlocal commit_count
            commit_count += 1
            if commit_count == 2:
                post_commit_entered.set()
                await release_post_commit.wait()
            await real_commit()

        monkeypatch.setattr(db, "commit", _slow_second_commit)
        task2 = asyncio.create_task(
            recurring_delivery.dispatch_recurring_ehf(
                db,
                company=company,
                template_id=1,
                document_id=doc_id2,
                run_id=2,
                trigger_value="automatisk",
                commit_before_delivery=True,
            )
        )
        await asyncio.wait_for(post_commit_entered.wait(), timeout=5.0)
        task2.cancel()
        await asyncio.sleep(0)
        release_post_commit.set()
        with pytest.raises(asyncio.CancelledError):
            await task2

        monkeypatch.setattr(db, "commit", real_commit)
        tx2 = await db.scalar(
            select(PeppolTransmission).where(PeppolTransmission.document_pk == doc_id2)
        )
        assert tx2 is not None
        assert tx2.remote_document_id == "ADEMICO-W16-SENT"

    in_app(client, _run)


def test_recurring_runner_phase1_cancel_commit_and_no_lock_held_smp_fallback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#65: No lock-held SMP call; Phase 1/2 commits shielded with committed guard."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        user = await db.scalar(select(User).limit(1))
        assert company is not None and user is not None
        company.email = "faktura@nordmann.no"
        company.verified_at = utc_now()
        company.recurring_setup_completed_at = utc_now()
        db.add(
            PeppolRegistration(
                company_id=company.id,
                orgnr=company.orgnr or "910000004",
                remote_company_id="LE-W16-65",
                remote_registration_id="REG-W16-65",
                verified_at=utc_now(),
            )
        )
        customer = await parties.create_party(
            db,
            company=company,
            party_type=PartyType.KUNDE,
            name="B2B Kunde AS",
            orgnr=CUSTOMER_ORGNR,
            email="kunde@example.no",
        )
        await db.commit()

        # 1. plan_delivery_channels NEVER calls peppol_smp.can_receive under lock.
        smp_calls = 0

        async def _forbidden_smp(*args: Any, **kwargs: Any) -> bool:
            nonlocal smp_calls
            _ = (args, kwargs)
            smp_calls += 1
            return True

        monkeypatch.setattr(peppol_smp, "can_receive", _forbidden_smp)
        monkeypatch.setattr(ademico, "is_configured", lambda: True)
        tpl = await recurring_templates.create_recurring(
            db,
            company=company,
            party_id=customer.id,
            title="Fast avtale",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=date(THIS_YEAR, 4, 1),
            lines=[
                faktura_service.LineInput(
                    description="Rådgivning",
                    quantity=Decimal("1"),
                    unit_price=Decimal("1000.00"),
                    tax_code="0",
                )
            ],
            automation_mode=RecurringAutomationMode.AUTO_SEND.value,
            delivery_channel=RecurringDeliveryChannel.EHF.value,
            recipient_email="kunde@example.no",
            created_by_user_id=user.id,
        )
        await db.commit()
        tpl.party = customer
        with pytest.raises(InvalidRecurringInvoiceError, match="Peppol"):
            await recurring_delivery.plan_delivery_channels(
                db,
                company=company,
                template=tpl,
                prefetched_can_receive_ehf=None,
                prefetched_smp_error=None,
            )
        assert smp_calls == 0

        # 2. execute_template Phase 1 mid-commit CancelledError preserves committed PDF blob!
        tpl_email = await recurring_templates.create_recurring(
            db,
            company=company,
            party_id=customer.id,
            title="Fast epost",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=date(THIS_YEAR, 4, 1),
            lines=[
                faktura_service.LineInput(
                    description="Rådgivning",
                    quantity=Decimal("1"),
                    unit_price=Decimal("1000.00"),
                    tax_code="0",
                )
            ],
            automation_mode=RecurringAutomationMode.AUTO_SEND.value,
            delivery_channel=RecurringDeliveryChannel.INGEN.value,
            recipient_email="kunde@example.no",
            created_by_user_id=user.id,
        )
        await db.commit()

        storage = _TrackingStorage(db=db)
        commit_entered = asyncio.Event()
        release_commit = asyncio.Event()
        real_commit = db.commit
        intercepted = False

        async def _slow_phase1_commit() -> None:
            nonlocal intercepted
            if not intercepted and db.in_transaction():
                has_run = await db.scalar(
                    select(RecurringInvoiceRun.id).where(
                        RecurringInvoiceRun.recurring_invoice_id == tpl_email.id
                    )
                )
                if has_run is not None:
                    intercepted = True
                    commit_entered.set()
                    await release_commit.wait()
            await real_commit()

        monkeypatch.setattr(db, "commit", _slow_phase1_commit)
        task = asyncio.create_task(
            recurring_runner.execute_template(
                db,
                storage,
                company=company,
                recurring_id=tpl_email.id,
                user_id=user.id,
                trigger=RecurringRunTrigger.MANUELL,
                commit_before_delivery=True,
            )
        )
        await asyncio.wait_for(commit_entered.wait(), timeout=5.0)
        task.cancel()
        await asyncio.sleep(0)
        release_commit.set()
        with pytest.raises(asyncio.CancelledError):
            await task

        monkeypatch.setattr(db, "commit", real_commit)
        saved_run = await db.scalar(
            select(RecurringInvoiceRun).where(
                RecurringInvoiceRun.recurring_invoice_id == tpl_email.id
            )
        )
        assert saved_run is not None
        assert saved_run.status == RecurringRunStatus.UTSTEDT.value
        assert len(storage._blobs) >= 1
        assert storage.deleted_keys == []

    in_app(client, _run)


# ======================================================================================
# #66: Auto-purring shields post-email & reminder commits and cleans orphan PDFs
# ======================================================================================


def test_auto_purring_shields_post_email_and_reminder_commits_and_cleans_orphan_pdf(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#66: Automated purring cleans orphan reminder PDFs on commit failure & shields commits."""
    assert "run_uninterruptible(db.commit())" in inspect.getsource(
        _auto_purring_sweeper._run_manual_auto_purring
    )

    cid: int = signed_in_company(client)["id"]
    doc_id, due = _issue_doc(client, cid)
    as_of = due + timedelta(days=30)

    async def _run(db: AsyncSession) -> None:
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

        async def _fake_staged_email(
            sess: AsyncSession, _storage: Any, **kwargs: Any
        ) -> tuple[DocumentEmailLog, Any]:
            log = DocumentEmailLog(
                company_id=company.id,
                document_kind=DocumentEmailKind.PURRING,
                document_ref_id=portal_delivery.staged_purring_ref_id(
                    kwargs["document"].id, kwargs["preview"].sequence_no
                ),
                recipient_email=kwargs["recipient_email"],
                subject="Purring",
                status=DocumentEmailStatus.SENDT,
                sent_at=utc_now(),
            )
            sess.add(log)
            await sess.flush()
            return log, None

        monkeypatch.setattr(portal_delivery, "send_staged_purring_email", _fake_staged_email)

        # Force the post-reminder commit (after create_reminder uploaded PDF) to fail!
        real_commit = db.commit
        fail_next_reminder_commit = True

        async def _fail_reminder_commit() -> None:
            nonlocal fail_next_reminder_commit
            if fail_next_reminder_commit and db.in_transaction():
                has_rem = await db.scalar(
                    select(InvoiceReminder.id).where(InvoiceReminder.sales_document_id == doc_id)
                )
                if has_rem is not None:
                    fail_next_reminder_commit = False
                    raise RuntimeError("simulated DB commit failure after reminder PDF upload")
            await real_commit()

        monkeypatch.setattr(db, "commit", _fail_reminder_commit)
        res = await auto_purring.run_due_auto_purring(
            db,
            storage,
            company=company,
            document_ids=[doc_id],
            recipient_emails={doc_id: "kunde@example.no"},
            send_emails=True,
            today=as_of,
            manual=False,
        )
        monkeypatch.setattr(db, "commit", real_commit)
        assert res.created == ()
        assert doc_id in res.skipped_document_ids
        assert storage._blobs == {}
        assert len(storage.deleted_keys) == 1
        sendt_log = await db.scalar(
            select(DocumentEmailLog).where(
                DocumentEmailLog.company_id == company.id,
                DocumentEmailLog.status == DocumentEmailStatus.SENDT,
            )
        )
        assert sendt_log is not None

    in_app(client, _run)
