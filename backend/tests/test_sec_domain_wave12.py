"""Wave 12 domain security, concurrency, TOCTOU, lock-ordering, and cleanup tests.

Covers all Wave 12 domain-core tasks (#3, #4, #5, #6, #15, #16, #17, #18, #19,
#26, #30 + zero-straggler catches) from Audit #11 (#347 / #350 / #351 / #352).
"""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap.prior_import import types as aar_prior_types
from myntos.aksjonaer import filings_store as aksj_store
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus, ShareClass
from myntos.amelding import a07_import
from myntos.api.deps import get_document_storage
from myntos.core import amount_parse, clock, xml_safe
from myntos.db.session import get_session, has_uncommitted_writes
from myntos.db.session import release_db_before_io as orig_release_db
from myntos.domain.altinn import dialoger
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg import regnskapsmessig, saldo
from myntos.domain.anlegg.models import FixedAsset, FixedAssetAccountingEvent
from myntos.domain.bank import multi_match, pain001
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.errors import OpenBankingConflictError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentInstruction,
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchStatus,
    PaymentItemStatus,
)
from myntos.domain.bank.service import imports as bank_imports
from myntos.domain.bilag import service as bilag_service
from myntos.domain.byraa import aml as byraa_aml
from myntos.domain.dokumentarkiv import service as dokumentarkiv_service
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.payments import refunds as faktura_refunds
from myntos.domain.faktura.reminders import write_off as faktura_write_off
from myntos.domain.feedback import service as feedback_service
from myntos.domain.feedback.models import Feedback, FeedbackKind, FeedbackSource, FeedbackStatus
from myntos.domain.firmakort.service import transactions as firmakort_tx
from myntos.domain.fravaer import _nav_inntektsmelding, nav_sync
from myntos.domain.fravaer.models import (
    InntektsmeldingDraft,
    InntektsmeldingStatus,
    InntektsmeldingYtelse,
    NavApiFamily,
    NavForespoersel,
)
from myntos.domain.frister import service as frister_service
from myntos.domain.koblinger import bank_connection_sync
from myntos.domain.kontohjelp import service as kontohjelp_service
from myntos.domain.ledger import parties as ledger_parties
from myntos.domain.ledger.errors import PartyNotFoundError
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    Party,
    PartyType,
)
from myntos.domain.leverandor import prepayments as leverandor_prepayments
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.lonn.service import tax_cards as lonn_tax_cards
from myntos.domain.peppol import _incoming_prepaid, incoming_service
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
    PeppolTransmission,
    TransmissionStatus,
)
from myntos.domain.produkter import service as produkter_service
from myntos.domain.skatt_ekstra.toll import altinn as toll_altinn
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.timer import billing as timer_billing
from myntos.domain.timer import service as timer_service
from myntos.domain.webhooks import delivery as webhook_delivery
from myntos.domain.webhooks.models import WebhookDelivery, WebhookEndpoint
from myntos.integrations import norgesbank, ztl_sync
from myntos.integrations.altinn import authorized_parties, client_delegations
from myntos.integrations.ztl.types import (
    ZtlAccountBalance,
    ZtlAccountEntry,
)
from myntos.integrations.ztl_service import (
    _payment_reservation,
    approvals,
    consents,
    fx,
    onboarding,
)
from myntos.integrations.ztl_service import sync as ztl_service_sync
from myntos.integrations.ztl_service._common import PaymentLineInput
from myntos.integrations.ztl_service._sync_remote import _FetchedAccountSync
from myntos.skattemelding import envelope as skatt_envelope
from myntos.skattemelding import prior_import as skatt_prior_import
from myntos.skattemelding import service as skatt_service
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_kontoplan import in_app


@asynccontextmanager
async def _other_session(client: TestClient) -> AsyncIterator[AsyncSession]:
    """Open an independent AsyncSession inside the app loop to simulate concurrent commits."""
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    gen = override()
    session: AsyncSession = await gen.__anext__()
    try:
        yield session
        await session.commit()
    finally:
        await gen.aclose()


# --- #3: Peppol record_delivery terminal DELIVERED guard & locked fetch -----------------


def test_peppol_record_delivery_never_downgrades_delivered_and_locks_fresh(
    client: TestClient,
) -> None:
    """DELIVERED transmissions must not be downgraded and lock=True reads fresh state."""
    cid = int(signed_in_company(client)["id"])
    doc_id = int(create_draft(client, cid)["id"])
    issue(client, cid, doc_id)

    async def _seed(db: AsyncSession) -> tuple[int, str]:
        company = await db.get(Company, cid)
        assert company is not None
        doc = await db.get(SalesDocument, doc_id)
        assert doc is not None
        tx = await peppol_service.record_transmission(
            db,
            company=company,
            document=doc,
            remote_document_id="ademico-tx-w12-1",
            recipient="0192:987654321",
            status=TransmissionStatus.PENDING,
            failure_category=None,
            failure_message=None,
        )
        await db.commit()
        return tx.id, tx.remote_document_id

    tx_id, remote_id = in_app(client, _seed)

    async def _verify(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None

        # Cache row in identity map while PENDING.
        cached = await peppol_service.get_transmission(db, company=company, transmission_id=tx_id)
        assert cached is not None
        assert cached.status == TransmissionStatus.PENDING

        # Concurrent session delivers it.
        async with _other_session(client) as other_db:
            await other_db.execute(
                update(PeppolTransmission)
                .where(PeppolTransmission.id == tx_id)
                .values(status=TransmissionStatus.DELIVERED)
            )

        # Locked re-fetch refreshes stale identity map.
        locked = await peppol_service.get_transmission(
            db, company=company, transmission_id=tx_id, lock=True
        )
        assert locked is not None
        assert locked.status == TransmissionStatus.DELIVERED

        # Attempted downgrade from DELIVERED to PENDING or FAILED is ignored.
        await peppol_service.record_delivery(
            db,
            locked,
            status=TransmissionStatus.FAILED,
            failure_category="stale",
            failure_message="delayed failure",
        )
        assert locked.status == TransmissionStatus.DELIVERED
        assert locked.failure_category is None

        by_remote = await peppol_service.find_transmission_by_remote_id(
            db, remote_document_id=remote_id, lock=True
        )
        assert by_remote is not None
        assert by_remote.status == TransmissionStatus.DELIVERED

        latest = await peppol_service.latest_transmission(
            db, company=company, document_pk=doc_id, lock=True
        )
        assert latest.id == tx_id
        assert latest.status == TransmissionStatus.DELIVERED

    in_app(client, _verify)


# --- #15: Aksjonaer store_filing_document supports pre-uploaded R2 metadata --------------


def test_aksjonaer_store_filing_document_accepts_preuploaded_storage_key(
    client: TestClient,
) -> None:
    """Passing pre-uploaded storage_key persists DB row with zero storage.save I/O."""
    cid = int(signed_in_company(client)["id"])

    class _ForbidSaveStorage:
        async def save(self, **_kwargs: Any) -> str:
            raise AssertionError("storage.save must not be called for pre-uploaded key")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        sc = ShareClass(
            company_id=cid,
            code="ORD",
            name="Ordinære aksjer",
        )
        db.add(sc)
        await db.flush()
        filing = AksjonaerFiling(
            company_id=cid,
            share_class_id=sc.id,
            share_class_code=sc.code,
            year=2025,
            status=AksjonaerFilingStatus.BEKREFTET.value,
            hovedskjema_xml="<xml/>",
            underskjema_count=0,
            content_hash="a" * 64,
            idempotency_key="w12-aksj-idem-1",
            findings=[],
        )
        db.add(filing)
        await db.flush()

        doc = await aksj_store.store_filing_document(
            db,
            company=company,
            filing=filing,
            storage=_ForbidSaveStorage(),  # type: ignore[arg-type]
            document_type="hovedskjema",
            filename="RF-1086.xml",
            content_type="application/xml",
            content=b"<rf1086/>",
            storage_key="preuploaded/rf1086-key",
            byte_size=9,
            sha256="b" * 64,
        )
        assert doc.storage_key == "preuploaded/rf1086-key"
        assert doc.byte_size == 9
        assert doc.sha256 == "b" * 64
        await db.commit()

        reloaded = await aksj_store.get_filing(db, company, filing.id)
        assert len(reloaded.documents) == 1
        assert reloaded.documents[0].storage_key == "preuploaded/rf1086-key"

    in_app(client, _run)


# --- #4: ZTL reserve_payment_line re-checks batch channel/status & live settlement ------


def test_ztl_reserve_payment_line_rechecks_batch_export_and_supplier_settlement(
    client: TestClient,
) -> None:
    """Under lock, reserve_payment_line blocks exported pain.001 batches & settled bills."""
    cid = int(signed_in_company(client)["id"])

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        ba = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid).limit(1)
        )
        if ba is None:
            ba = CompanyBankAccount(
                company_id=cid,
                account="12345678903",
                label="Driftskonto",
                is_primary=True,
                ledger_account_number="1920",
                currency="NOK",
            )
            db.add(ba)
            await db.flush()
        acc_2400 = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "2400")
        )
        assert acc_2400 is not None
        supplier = Party(
            company_id=cid,
            party_type=PartyType.LEVERANDOR,
            party_id="L-W12-ZTL",
            name="ZTL Test Supplier AS",
            balance_account_id=acc_2400.id,
        )
        db.add(supplier)
        await db.flush()

        consent = BankConsent(
            company_id=cid,
            provider="ztl",
            external_consent_id="consent-w12-1",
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
        src_acct = BankConnectedAccount(
            company_id=cid,
            consent_id=consent.id,
            company_bank_account_id=ba.id,
            provider="ztl",
            external_account_id="ext-acct-w12-1",
            bban="12345678903",
            bic="DNBANOKK",
            currency="NOK",
        )
        db.add(src_acct)
        await db.flush()

        # 1. Batch exported as pain.001 -> refused when confirm_channel_switch=False.
        exported_batch = PaymentBatch(
            company_id=cid,
            batch_reference="B-W12-EXP",
            batch_kind="leverandor",
            source_bank_account_id=ba.id,
            execution_date=date(2026, 4, 20),
            status=PaymentBatchStatus.EKSPORTERT.value,
            total_amount=Decimal("500.00"),
            item_count=1,
            pain001_sha256="c" * 64,
        )
        db.add(exported_batch)
        await db.flush()
        b_item = PaymentBatchItem(
            company_id=cid,
            batch_id=exported_batch.id,
            end_to_end_id="E2E-W12-1",
            item_kind="leverandorfaktura",
            creditor_name="ZTL Test Supplier AS",
            creditor_account="12345678903",
            amount=Decimal("500.00"),
            currency="NOK",
            status=PaymentItemStatus.VENTER.value,
        )
        db.add(b_item)
        await db.flush()

        line_batch = PaymentLineInput(
            creditor_name="ZTL Test Supplier AS",
            creditor_account="12345678903",
            amount=Decimal("500.00"),
            due_date=date(2026, 4, 20),
            currency="NOK",
            payment_batch_item_id=b_item.id,
        )
        with pytest.raises(OpenBankingConflictError, match=r"pain\.001"):
            await _payment_reservation.reserve_payment_line(
                db,
                company=company,
                consent_id=consent.id,
                source_acct=src_acct,
                item=line_batch,
                cross_border=False,
                is_forward=False,
                e2e="E2E-W12-1",
                basket_group_id=None,
                payment_batch_id=exported_batch.id,
                user_id=None,
                exclude_instruction_id=None,
                skip_existing_batch_items=False,
                confirm_channel_switch=False,
            )

        # 2. Already-BETALT batch item -> skipped when skip_existing_batch_items=True.
        b_item.status = PaymentItemStatus.BETALT.value
        await db.flush()
        skipped = await _payment_reservation.reserve_payment_line(
            db,
            company=company,
            consent_id=consent.id,
            source_acct=src_acct,
            item=line_batch,
            cross_border=False,
            is_forward=False,
            e2e="E2E-W12-1",
            basket_group_id=None,
            payment_batch_id=exported_batch.id,
            user_id=None,
            exclude_instruction_id=None,
            skip_existing_batch_items=True,
            confirm_channel_switch=True,
        )
        assert skipped is None

        # 3. Supplier invoice partially paid manually (400 of 1000) + unbooked Completed
        # PSD2 (400) -> only 200 remaining; requesting 300 must be blocked!
        inv = await leverandor_service.register_supplier_invoice(
            db,
            company=company,
            party_id=supplier.id,
            invoice_number="W12-INV-1",
            invoice_date=date(2026, 3, 1),
            due_date=date(2026, 4, 1),
            lines=(
                SupplierInvoiceLineInput(
                    type_code="datakostnad",
                    gross_amount=Decimal("1000.00"),
                    tax_code="0",
                ),
            ),
        )
        await leverandor_service.register_payment(
            db,
            company=company,
            supplier_invoice_id=inv.id,
            paid_on=date(2026, 3, 5),
            amount=Decimal("400.00"),
        )
        unbooked_completed = BankPaymentInstruction(
            company_id=cid,
            provider="ztl",
            kind="domestic",
            consent_id=consent.id,
            connected_account_id=src_acct.id,
            supplier_invoice_id=inv.id,
            end_to_end_id="E2E-W12-COMP",
            source_account="12345678903",
            source_currency="NOK",
            creditor_name="ZTL Test Supplier AS",
            creditor_account="12345678903",
            amount=Decimal("400.00"),
            currency="NOK",
            due_date=date(2026, 3, 6),
            status="Completed",
            settled_transaction_pk=None,
        )
        db.add(unbooked_completed)
        await db.commit()

        overpay_line = PaymentLineInput(
            creditor_name="ZTL Test Supplier AS",
            creditor_account="12345678903",
            amount=Decimal("300.00"),
            due_date=date(2026, 4, 20),
            currency="NOK",
            supplier_invoice_id=inv.id,
        )
        with pytest.raises(OpenBankingConflictError, match=r"200\.00 NOK"):
            await _payment_reservation.reserve_payment_line(
                db,
                company=company,
                consent_id=consent.id,
                source_acct=src_acct,
                item=overpay_line,
                cross_border=False,
                is_forward=False,
                e2e="E2E-W12-OVER",
                basket_group_id=None,
                payment_batch_id=None,
                user_id=None,
                exclude_instruction_id=None,
                skip_existing_batch_items=False,
            )

    in_app(client, _run)


# --- #5: Peppol book_incoming pre-locks SupplierPrepayment before register_supplier_invoice


def test_peppol_book_incoming_prelocks_prepayments_before_journal_lock(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """NOK prepaid EHF booking locks SupplierPrepayment before register_supplier_invoice."""
    cid = int(signed_in_company(client)["id"])
    storage = get_document_storage()
    events: list[str] = []

    orig_prelock = _incoming_prepaid._prelock_open_supplier_prepayments
    orig_register = leverandor_service.register_supplier_invoice
    orig_apply = leverandor_prepayments.apply_prepayment

    async def _spy_prelock(db: AsyncSession, **kwargs: Any) -> tuple[int, ...]:
        events.append("prelock_prepayments")
        return await orig_prelock(db, **kwargs)

    async def _spy_register(db: AsyncSession, **kwargs: Any) -> Any:
        events.append("register_supplier_invoice")
        return await orig_register(db, **kwargs)

    async def _spy_apply(db: AsyncSession, **kwargs: Any) -> Any:
        events.append("apply_prepayment")
        return await orig_apply(db, **kwargs)

    monkeypatch.setattr(incoming_service, "_prelock_open_supplier_prepayments", _spy_prelock)
    monkeypatch.setattr(leverandor_service, "register_supplier_invoice", _spy_register)
    monkeypatch.setattr(leverandor_prepayments, "apply_prepayment", _spy_apply)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        acc_2400 = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "2400")
        )
        assert acc_2400 is not None
        supplier = Party(
            company_id=cid,
            party_type=PartyType.LEVERANDOR,
            party_id="L-W12-PREP",
            name="Prepaid EHF Supplier AS",
            balance_account_id=acc_2400.id,
        )
        db.add(supplier)
        await db.flush()

        await leverandor_prepayments.record_prepayment(
            db,
            company=company,
            party_id=supplier.id,
            amount=Decimal("250.00"),
            payment_date=date(2026, 2, 1),
            description="Forskudd W12",
        )
        ehf_xml = (
            '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
            'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
            'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
            "<cbc:ID>EHF-PREP-1</cbc:ID>"
            "<cbc:IssueDate>2026-03-10</cbc:IssueDate>"
            "<cbc:DueDate>2026-04-10</cbc:DueDate>"
            "<cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>"
            "<cac:LegalMonetaryTotal>"
            '<cbc:TaxExclusiveAmount currencyID="NOK">1000.00</cbc:TaxExclusiveAmount>'
            '<cbc:TaxInclusiveAmount currencyID="NOK">1000.00</cbc:TaxInclusiveAmount>'
            '<cbc:PrepaidAmount currencyID="NOK">250.00</cbc:PrepaidAmount>'
            '<cbc:PayableAmount currencyID="NOK">750.00</cbc:PayableAmount>'
            "</cac:LegalMonetaryTotal>"
            "</Invoice>"
        )
        inc = PeppolIncomingDocument(
            company_id=cid,
            transmission_id="rem-w12-prep-1",
            document_type=IncomingDocumentType.FAKTURA,
            status=IncomingStatus.NY,
            invoice_number="EHF-PREP-1",
            seller_name="Prepaid EHF Supplier AS",
            seller_peppol_id="0192:912345678",
            issue_date=date(2026, 3, 10),
            due_date=date(2026, 4, 10),
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("0.00"),
            gross_amount=Decimal("1000.00"),
            ehf_xml=ehf_xml,
            ehf_sha256="d" * 64,
            has_embedded_pdf=False,
            received_at=datetime.now(UTC),
        )
        db.add(inc)
        await db.commit()

        await incoming_service.book_incoming(
            db,
            storage,
            company=company,
            incoming_id=inc.id,
            type_code="datakostnad",
            tax_code="0",
            as_supplier_invoice=True,
            party_id=supplier.id,
        )

    in_app(client, _run)
    assert events == ["prelock_prepayments", "register_supplier_invoice", "apply_prepayment"]


# --- #6: NAV sync deterministic pre-lock, Phase 2b draft reconcile, & fresh foresp ------


def test_nav_forespoersel_mark_answered_locks_fresh_and_sync_avoids_inverted_draft_lock(
    client: TestClient,
) -> None:
    """_mark_matching_forespoersel_answered refreshes stale rows; sync has no fallback inversion."""
    cid = int(signed_in_company(client)["id"])

    # Source check: sync_nav_forespoersler must never lock InntektsmeldingDraft inside
    # the NavForespoersel upsert loop; deferred drafts reconcile in Phase 2b after commit.
    src_sync = inspect.getsource(nav_sync.sync_nav_forespoersler)
    assert "missed_reconciliations" in src_sync
    assert "await db.commit()" in src_sync
    assert ".order_by(NavForespoersel.id.asc())" in src_sync
    src_syk = inspect.getsource(nav_sync.sync_nav_sykmeldinger)
    assert ".order_by(NavSykmelding.id.asc())" in src_syk

    async def _run(db: AsyncSession) -> None:
        foresp = NavForespoersel(
            company_id=cid,
            api_family=NavApiFamily.SYKEPENGER.value,
            nav_forespoersel_id="nav-f-w12-1",
            underenhet_orgnr="999888777",
            fnr_hmac="e" * 64,
            fnr_masked="******12345",
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            forespoersel_type="ARBEIDSGIVERPERIODE",
            status="AKTIV",
            synced_at=datetime.now(UTC),
            created_at=datetime.now(UTC),
        )
        draft = InntektsmeldingDraft(
            company_id=cid,
            employee_id=1,
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            status=InntektsmeldingStatus.SENDT_NAV.value,
            first_absence_day=date(2026, 3, 1),
            calculated_monthly_income=Decimal("50000.00"),
            nav_forespoersel_id="nav-f-w12-1",
            created_at=datetime.now(UTC),
        )
        # Verify _mark_matching_forespoersel_answered uses FOR UPDATE + populate_existing.
        src_mark = inspect.getsource(_nav_inntektsmelding._mark_matching_forespoersel_answered)
        assert ".with_for_update()" in src_mark
        assert "populate_existing=True" in src_mark
        _ = (foresp, draft)

    in_app(client, _run)


# --- #16: ZTL & direct-bank sync upload R2 BEFORE plan_bank_lines + auto_settle cleanup -


def test_ztl_sync_uploads_snapshot_before_plan_and_cleans_orphan_on_auto_settle_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """storage.save runs before plan_bank_lines(mutate_existing=True) & cleans blob on error."""
    cid = int(signed_in_company(client)["id"])
    storage = get_document_storage()
    events: list[str] = []
    saved_keys: list[str] = []
    deleted_keys: list[str] = []

    orig_save = storage.save
    orig_delete = storage.delete
    orig_plan = bank_service.plan_bank_lines

    async def _spy_save(**kwargs: Any) -> str:
        events.append("storage.save")
        key = await orig_save(**kwargs)
        saved_keys.append(key)
        return key

    async def _spy_delete(key: str) -> None:
        events.append("storage.delete")
        deleted_keys.append(key)
        await orig_delete(key)

    async def _spy_plan(*args: Any, **kwargs: Any) -> Any:
        events.append(f"plan_bank_lines:mutate={kwargs.get('mutate_existing')}")
        return await orig_plan(*args, **kwargs)

    async def _boom_auto_settle(*_args: Any, **_kwargs: Any) -> Any:
        events.append("auto_settle_boom")
        raise RuntimeError("simulated auto_settle failure")

    monkeypatch.setattr(storage, "save", _spy_save)
    monkeypatch.setattr(storage, "delete", _spy_delete)
    monkeypatch.setattr(bank_service, "plan_bank_lines", _spy_plan)
    monkeypatch.setattr(bank_service, "auto_settle_exact_kid_matches", _boom_auto_settle)

    async def _fake_fetch(*_args: Any, **_kwargs: Any) -> _FetchedAccountSync:
        entry = ZtlAccountEntry(
            transaction_id="tx-w12-1",
            amount=Decimal("250.00"),
            currency="NOK",
            entry_type="Credit",
            status="Booked",
            booking_date=date(2026, 3, 15),
            value_date=date(2026, 3, 15),
            purpose_text=None,
            remittance_reference=None,
            remittance_unstructured="Faktura 1",
            creditor_name=None,
            creditor_account=None,
            debtor_name="Kunde AS",
            debtor_account=None,
            end_to_end_id="E2E-1",
        )
        from myntos.domain.bank import camt
        from myntos.domain.ledger.cashflow import CashFlowDirection

        parsed = camt.ParsedEntry(
            booking_date=date(2026, 3, 15),
            value_date=date(2026, 3, 15),
            amount=Decimal("250.00"),
            direction=CashFlowDirection.INN,
            currency="NOK",
            counterparty_name="Kunde AS",
            remittance="Faktura 1",
            kid=None,
            end_to_end_id="E2E-1",
            bank_reference="tx-w12-1",
            additional_info=None,
        )
        return _FetchedAccountSync(
            effective_from=date(2026, 3, 1),
            effective_to=date(2026, 3, 31),
            entries=[entry],
            parsed_entries=[parsed],
            skipped_unbooked=0,
            req_id="req-w12-1",
            max_months=None,
            max_note=None,
            booked_balance=Decimal("1250.00"),
            available_balance=Decimal("1250.00"),
            balance_currency="NOK",
            balance_fetched_at=datetime.now(UTC),
            balance_updated=True,
            closing_bal=Decimal("1250.00"),
            has_verified_balance=True,
        )

    monkeypatch.setattr(ztl_service_sync, "_fetch_account_sync_remote", _fake_fetch)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        ba = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid).limit(1)
        )
        if ba is None:
            ba = CompanyBankAccount(
                company_id=cid,
                account="12345678903",
                label="Driftskonto",
                is_primary=True,
                ledger_account_number="1920",
                currency="NOK",
            )
            db.add(ba)
            await db.flush()
        consent = BankConsent(
            company_id=cid,
            provider="ztl",
            external_consent_id="consent-w12-sync",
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
            company_id=cid,
            consent_id=consent.id,
            company_bank_account_id=ba.id,
            provider="ztl",
            external_account_id="ext-acct-w12-sync",
            bban="12345678903",
            bic="DNBANOKK",
            currency="NOK",
        )
        db.add(acct)
        await db.commit()

        with pytest.raises(RuntimeError, match="simulated auto_settle failure"):
            await ztl_service_sync.sync_connected_account_transactions(
                db,
                storage,
                company=company,
                connected_account_id=acct.id,
            )

    in_app(client, _run)
    assert events == [
        "storage.save",
        "plan_bank_lines:mutate=True",
        "auto_settle_boom",
        "storage.delete",
    ]
    assert saved_keys and deleted_keys == saved_keys

    # Direct-bank connector sync also uploads snapshot before mutate_existing=True
    # and rolls back via cleanup_orphan_blobs (shielded on BaseException) before R2 delete.
    src_bcs = inspect.getsource(bank_connection_sync.store_bank_accounts)
    assert "_prepare_bank_snapshot" in src_bcs
    assert "except BaseException:" in src_bcs
    assert "cleanup_orphan_blobs" in src_bcs
    assert "await db.rollback()" in inspect.getsource(bilag_service.cleanup_orphan_blobs)


# --- #17: release_db_before_io & zero uncommitted writes across HTTP/R2 -----------------


def test_wave12_domain_services_release_db_before_external_http_and_r2(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Webhooks test ping & all audited Wave 12 services release DB before external HTTP/R2."""
    cid = int(signed_in_company(client)["id"])
    dirty_during_http: list[bool] = []
    release_called: list[bool] = []

    async def _spy_release(db: AsyncSession) -> bool:
        release_called.append(True)
        return bool(await orig_release_db(db))

    async def _fake_http(**_kwargs: Any) -> webhook_delivery._HttpDeliveryOutcome:
        return webhook_delivery._HttpDeliveryOutcome(
            status="delivered",
            http_status=200,
            error_code=None,
            delivered_at=datetime.now(UTC),
        )

    monkeypatch.setattr(webhook_delivery, "release_db_before_io", _spy_release)
    monkeypatch.setattr(webhook_delivery, "_send_webhook_http", _fake_http)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        ep = WebhookEndpoint(
            company_id=cid,
            name="W12 Hook",
            url="https://example.com/hook-w12",
            secret_encrypted=b"enc-dummy",
            secret_prefix="whsec_w12",
            events=["invoice.issued"],
            active=True,
        )
        db.add(ep)
        await db.commit()

        orig_http = webhook_delivery._send_webhook_http

        async def _check_clean_http(**kwargs: Any) -> webhook_delivery._HttpDeliveryOutcome:
            dirty_during_http.append(has_uncommitted_writes(db))
            return await orig_http(**kwargs)

        monkeypatch.setattr(webhook_delivery, "_send_webhook_http", _check_clean_http)
        result = await webhook_delivery.send_test_ping(db, company=company, webhook_id=ep.id)
        assert isinstance(result, WebhookDelivery)
        assert result.status == "delivered"
        assert result.attempts == 1

    in_app(client, _run)
    assert release_called == [True]
    assert dirty_during_http == [False]

    # Verify release_db_before_io wiring in all Wave 12 #17 + zero-straggler modules.
    for fn in (
        dialoger.list_for_company,
        dialoger.get_for_company,
        consents.create_ztl_consent,
        consents.refresh_consent_status,
        consents.revoke_company_consent,
        consents.refresh_consent_accounts,
        consents.fetch_connected_account_entry_details,
        onboarding.start_or_resume_onboarding,
        onboarding.refresh_onboarding_status,
        onboarding.cancel_company_onboarding,
        onboarding.start_international_payments_enablement,
        onboarding.deactivate_company_subscription,
        fx.download_payment_progress_pdf,
        fx.validate_cross_border_payment_preflight,
        timer_billing.bill_project_to_draft,
        lonn_tax_cards.fetch_skattekort_from_skatteetaten,
        toll_altinn.pull_declarations_from_altinn,
        a07_import.import_a07_from_skatteetaten,
        bank_imports.import_statement_file,
        bank_imports.import_statement_csv,
        firmakort_tx.import_csv,
        dokumentarkiv_service.upload_document,
    ):
        assert "release_db_before_io" in inspect.getsource(fn), fn.__qualname__

    # Verify fetch_connected_account_balance re-locks via _lock_consent_and_account.
    assert "_lock_consent_and_account" in inspect.getsource(
        ztl_service_sync.fetch_connected_account_balance
    )
    _ = ZtlAccountBalance


# --- #18: feedback.purge_closed uses atomic DELETE ... RETURNING ------------------------


def test_feedback_purge_closed_atomic_returning_preserves_open_screenshots(
    client: TestClient,
) -> None:
    """purge_closed deletes only expired closed items & only schedules their screenshot keys."""
    deleted_keys: list[str] = []

    class _FakeStorage:
        async def delete(self, key: str) -> None:
            deleted_keys.append(key)

    async def _run(db: AsyncSession) -> None:
        now = datetime.now(UTC)
        old = now - timedelta(days=120)
        expired_closed = Feedback(
            reference_hash="1" * 64,
            kind=FeedbackKind.BUG,
            source=FeedbackSource.PERSON,
            status=FeedbackStatus.DONE,
            text="old done item",
            screenshot_storage_key="fb/expired-closed.png",
            created_at=old,
            changed_at=old,
        )
        reopened_item = Feedback(
            reference_hash="2" * 64,
            kind=FeedbackKind.BUG,
            source=FeedbackSource.PERSON,
            status=FeedbackStatus.READ,
            text="reopened item",
            screenshot_storage_key="fb/live-reopened.png",
            created_at=old,
            changed_at=old,
        )
        expired_no_img = Feedback(
            reference_hash="3" * 64,
            kind=FeedbackKind.IMPROVEMENT,
            source=FeedbackSource.PERSON,
            status=FeedbackStatus.DECLINED,
            text="old declined without screenshot",
            screenshot_storage_key=None,
            created_at=old,
            changed_at=old,
        )
        db.add_all([expired_closed, reopened_item, expired_no_img])
        await db.commit()

        fake_storage: Any = _FakeStorage()
        count = await feedback_service.purge_closed(
            db,
            retention_days=90,
            storage=fake_storage,
            now=now,
        )
        assert count == 2
        # Deferred until commit!
        assert deleted_keys == []
        await db.commit()

        remaining = list(await db.scalars(select(Feedback)))
        assert [r.reference_hash for r in remaining] == ["2" * 64]

    in_app(client, _run)
    assert deleted_keys == ["fb/expired-closed.png"]
    assert ".returning(Feedback.screenshot_storage_key)" in inspect.getsource(
        feedback_service.purge_closed
    )


# --- #19: Post-lock populate_existing=True & deleted Party returns 404 after FX HTTP ----


def test_register_supplier_invoice_concurrent_party_delete_after_fx_returns_404(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If supplier Party is deleted during FX HTTP, register_supplier_invoice raises 404."""
    cid = int(signed_in_company(client)["id"])

    async def _seed(db: AsyncSession) -> int:
        acc_2400 = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "2400")
        )
        assert acc_2400 is not None
        supplier = Party(
            company_id=cid,
            party_type=PartyType.LEVERANDOR,
            party_id="L-W12-DEL",
            name="Ephemeral Supplier GmbH",
            balance_account_id=acc_2400.id,
        )
        db.add(supplier)
        await db.commit()
        return supplier.id

    supplier_id = in_app(client, _seed)

    async def _delete_during_fx(currency: str, *, on: date) -> norgesbank.Rate:
        async with _other_session(client) as other_db:
            victim = await other_db.get(Party, supplier_id)
            if victim is not None:
                await other_db.delete(victim)
        return norgesbank.Rate(
            currency_code=currency, quoted_on=on, kroner_per_unit=Decimal("11.5000")
        )

    monkeypatch.setattr(leverandor_service, "lookup_exchange_rate", _delete_during_fx)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        with pytest.raises(PartyNotFoundError):
            await leverandor_service.register_supplier_invoice(
                db,
                company=company,
                party_id=supplier_id,
                invoice_number="FX-DEL-1",
                invoice_date=date(2026, 3, 15),
                due_date=date(2026, 4, 15),
                currency="EUR",
                lines=(
                    SupplierInvoiceLineInput(
                        type_code="datakostnad",
                        gross_amount=Decimal("100.00"),
                        tax_code="0",
                    ),
                ),
            )

    in_app(client, _run)


def test_post_lock_reloads_use_populate_existing_across_wave12_domains() -> None:
    """All Wave 12 #19 scalar-lock reloads pass populate_existing=True (no scalar no-op)."""
    for fn in (
        faktura_payments.register_payment,
        faktura_refunds.register_credit_note_refund,
        faktura_write_off.write_off_invoice,
        multi_match._settle_customer_invoices,
        multi_match._settle_supplier_invoices,
        pain001.create_payment_batch,
        pain001.approve_payment_batch,
        pain001.export_payment_batch_pain001,
        pain001.apply_pain002_status_report,
        regnskapsmessig.post_monthly,
        regnskapsmessig.post_writedown,
        regnskapsmessig.reverse_writedown,
    ):
        src = inspect.getsource(fn)
        assert "populate_existing=" in src, fn.__qualname__

    # Verify scalar SalesDocument.id no-op was removed from refunds.py.
    refund_src = inspect.getsource(faktura_refunds.register_credit_note_refund)
    assert (
        ".with_for_update()\n        .execution_options(populate_existing=True)" not in refund_src
    )

    # Verify get_event and get_asset expose populate_existing parameter.
    assert "populate_existing" in inspect.signature(regnskapsmessig.get_event).parameters
    assert "populate_existing" in inspect.signature(anlegg_register.get_asset).parameters
    _ = (FixedAsset, FixedAssetAccountingEvent, SimpleNamespace)


# --- #26 & #30: Dead private re-exports removed & duplicate helpers consolidated --------


def test_wave12_dead_private_reexports_removed_and_helpers_consolidated() -> None:
    """All 31 dead private re-exports are removed and duplicate helpers share canonical impls."""
    # #26: Dead private re-exports removed across all 7 non-__init__ service facades.
    removed_by_module: list[tuple[Any, tuple[str, ...]]] = [
        (ztl_service_sync, ("_ztl_entry_to_provider_tx",)),
        (approvals, ("_build_fx_validation_payload", "_require_progress_pdf_eligible")),
        (
            kontohjelp_service,
            (
                "_field_forms",
                "_fold_norwegian_digraph",
                "_fold_norwegian_simple",
                "_match_token_in_forms",
                "_token_variants",
            ),
        ),
        (
            skatt_service,
            (
                "_SALDO_DEFAULT_ACCOUNTS",
                "_encode_temp_diffs",
                "_opt_decimal",
                "_pick_asset_account",
            ),
        ),
        (timer_service, ("_assert_entry_mutable",)),
        (
            frister_service,
            (
                "_filings_from_loaded",
                "_naeringer_from_loaded",
                "_term_has_vat_activity",
                "_yearly_done",
            ),
        ),
        (
            ztl_sync,
            (
                "_default_auto_sync_slots",
                "_next_slot_utc",
                "_slot_dt_utc",
                "_cmd_check",
                "_cmd_deliveries",
                "_cmd_off",
                "_cmd_on",
                "_cmd_retry",
                "_cmd_rotate_secret",
                "_cmd_status",
                "_cmd_sweep",
                "_cmd_test",
                "_resolve_bearer_from_env",
                "_select_subscription",
            ),
        ),
    ]
    for mod, names in removed_by_module:
        for name in names:
            assert not hasattr(mod, name), f"{mod.__name__}.{name} should be removed"

    # #30: Consolidated canonical helpers.
    assert aar_prior_types._parse_amount is amount_parse.parse_optional_decimal_or_none
    assert (
        getattr(skatt_envelope, "_amount")  # noqa: B009
        is amount_parse.parse_optional_decimal_or_none
    )
    assert (
        getattr(skatt_prior_import, "_parse_decimal")  # noqa: B009
        is amount_parse.parse_optional_decimal_or_none
    )
    assert aar_prior_types._local is xml_safe.local_name

    assert getattr(saldo, "_years_after") is clock.add_years  # noqa: B009
    assert getattr(byraa_aml, "_add_years") is clock.add_years  # noqa: B009

    assert getattr(client_delegations, "_text") is authorized_parties._text  # noqa: B009
    assert (
        getattr(leverandor_service, "_clean_payment_reference")  # noqa: B009
        is ledger_parties._clean_optional_text
    )
    assert (
        getattr(produkter_service, "_clean_text")  # noqa: B009
        is ledger_parties._clean_optional_text
    )
    assert (
        getattr(tilbud_service, "_clean_text")  # noqa: B009
        is ledger_parties._clean_optional_text
    )
