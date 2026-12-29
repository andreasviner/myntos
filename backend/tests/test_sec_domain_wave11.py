"""Wave 11 domain security, concurrency, FX settlement, lock-ordering, and cleanup tests.

Covers all 13 Wave 11 domain-core tasks (#2, #3, #5, #6, #7, #18, #19, #20, #21, #22,
#23, #24, #36, #43) from Audit #10 (#320 / #323 / #324 / #325).
"""

from __future__ import annotations

import inspect
import json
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

from myntos.aarsregnskap import pdf as aar_pdf
from myntos.aksjonaer import filings_store as aksj_store
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus, ShareClass
from myntos.amelding import sammenstilling_pdf
from myntos.amelding import xmlwriter as amelding_xmlwriter
from myntos.api.deps import get_document_storage
from myntos.core import doc_mail, xml_safe
from myntos.db.session import (
    get_session,
    has_active_tx_locks,
    has_uncommitted_writes,
)
from myntos.db.session import release_db_before_io as orig_release_db
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.bank.errors import OpenBankingConflictError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentFeeAgreement,
    BankPaymentInstruction,
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchStatus,
    PaymentItemStatus,
)
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import portal_delivery
from myntos.domain.faktura.models import (
    DocumentSeries,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringInvoice,
    RecurringRunTrigger,
    SalesDocument,
)
from myntos.domain.faktura.recurring import runner as recurring_runner
from myntos.domain.faktura.reminders import service as reminder_service
from myntos.domain.faktura.service import validation as faktura_validation
from myntos.domain.feedback import service as feedback_service
from myntos.domain.feedback.models import Feedback, FeedbackKind, FeedbackSource, FeedbackStatus
from myntos.domain.fravaer import _nav_inntektsmelding, nav_sync
from myntos.domain.fravaer import inntektsmelding as fravaer_im_xml
from myntos.domain.fravaer.models import (
    InntektsmeldingDraft,
    InntektsmeldingStatus,
    InntektsmeldingYtelse,
    NavApiFamily,
    NavForespoersel,
)
from myntos.domain.frister import skatteetaten_overlay
from myntos.domain.identity import closure, pitr_scrub
from myntos.domain.koblinger import service as koblinger_service
from myntos.domain.laan.service import _common as laan_common
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    Party,
    PartyType,
    TransactionLine,
)
from myntos.domain.lonn import payslip_pdf
from myntos.domain.lonn.models import Employee
from myntos.domain.mva import altinn_import as mva_altinn_import
from myntos.domain.mva import melding as mva_melding
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.peppol import incoming_service
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
    PeppolRegistration,
)
from myntos.domain.reise.service import _common as reise_common
from myntos.domain.skatt_ekstra import avvikling
from myntos.domain.skatt_ekstra.migrering import invoice_series
from myntos.domain.skatt_ekstra.regneark_import import expenses as spreadsheet_expenses
from myntos.domain.skatt_ekstra.regneark_import import sales_invoices as spreadsheet_sales
from myntos.domain.webhooks import crypto as webhooks_crypto
from myntos.integrations import ademico, norgesbank, peppol_smp
from myntos.integrations.nav import errors as nav_errors
from myntos.integrations.nav import sykepenger as nav_syk
from myntos.integrations.skatteetaten import _common as skatteetaten_common
from myntos.integrations.skatteetaten import krav as skatteetaten_krav
from myntos.integrations.ztl.types import (
    PsuContext,
    ZtlAccountBalance,
    ZtlAccountEntry,
    ZtlCancellationResult,
    ZtlConsentResponse,
    ZtlPaymentStatus,
)
from myntos.integrations.ztl_service import _payment_reservation, approvals, consents, payments
from myntos.integrations.ztl_service import sync as ztl_sync
from myntos.integrations.ztl_service._common import PaymentLineInput
from myntos.saft import documents as saft_documents
from myntos.saft import opening_import as saft_opening
from myntos.skattemelding import envelope as skatt_envelope
from myntos.skattemelding import filings_store as skatt_store
from myntos.skattemelding import service as skatt_service
from myntos.skattemelding.models import (
    SkattemeldingFiling,
    SkattemeldingStatus,
    SkattemeldingValidationJob,
)
from myntos.storage.base import ObjectNotFoundError
from tests.test_faktura_api import create_draft, signed_in_company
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


async def _seed_ztl_consent_and_account(
    db: AsyncSession, cid: int, *, suffix: str = "w11"
) -> tuple[int, int, int]:
    ba = await db.scalar(select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid))
    if ba is None:
        ba = CompanyBankAccount(company_id=cid, account="12345678903", is_primary=True)
        db.add(ba)
        await db.flush()
    existing_fee = await db.scalar(
        select(BankPaymentFeeAgreement).where(BankPaymentFeeAgreement.company_id == cid)
    )
    if existing_fee is None:
        db.add(
            BankPaymentFeeAgreement(
                company_id=cid,
                accepted=True,
                accepted_at=datetime.now(UTC),
                terms_version="v1",
            )
        )
    consent = BankConsent(
        company_id=cid,
        provider="ztl",
        status="aktiv",
        valid_days=180,
        external_consent_id=f"cons-{suffix}-{cid}",
        bic="DNBANOKKXXX",
    )
    db.add(consent)
    await db.flush()
    acct = BankConnectedAccount(
        company_id=cid,
        consent_id=consent.id,
        company_bank_account_id=ba.id,
        provider="ztl",
        external_account_id=f"acct-{suffix}-{cid}",
        bban="12345678903",
        currency="EUR",
    )
    db.add(acct)
    await db.flush()
    return consent.id, acct.id, ba.id


# --- #2 & #3: populate_existing=True on Altinn re-checks & Aksjonær recover=False ---


def test_altinn_filings_refresh_identity_map_and_aksjonaer_recover_false_is_readonly(
    client: TestClient,
) -> None:
    """Altinn filing helpers see concurrent commits and recover=False never mutates unlocked."""
    cid = int(signed_in_company(client)["id"])
    stale_ts = datetime.now(UTC) - timedelta(hours=2)

    async def _seed(db: AsyncSession) -> tuple[int, int, int, int, int]:
        mva_f = MvaFiling(
            company_id=cid,
            year=2025,
            period_type=PeriodType.TO_MAANEDER.value,
            period_index=1,
            category="alminnelig",
            status=FilingStatus.VALIDERT.value,
            reference="ref-w11-1",
            melding_xml="<m/>",
            content_hash="h1",
            fastsatt_merverdiavgift=Decimal("0.00"),
            lines=[],
            validation_status="gyldig",
            validation_xml="<v/>",
        )
        sk_f = SkattemeldingFiling(
            company_id=cid,
            year=2025,
            status=SkattemeldingStatus.VALIDERT.value,
            melding_id="m-1",
            partsnummer="p-1",
            request_xml="<r/>",
            content_hash="sh1",
            answers={},
            has_auditor=False,
            aarsresultat=Decimal("0.00"),
            skattemessig_resultat=Decimal("0.00"),
            findings=[],
            validation_status="validertOK",
            validation_xml="<v/>",
        )
        sk_job = SkattemeldingValidationJob(
            company_id=cid,
            year=2025,
            job_id="job-w11-1",
            status="running",
            melding_id="m-1",
            partsnummer="p-1",
            request_xml="<r/>",
            content_hash="sh1",
            answers={},
            has_auditor=False,
            aarsresultat=Decimal("0.00"),
            skattemessig_resultat=Decimal("0.00"),
            findings=[],
        )
        sc = ShareClass(company_id=cid, code="01", name="Ordinære aksjer")
        db.add_all([mva_f, sk_f, sk_job, sc])
        await db.flush()
        ak_f = AksjonaerFiling(
            company_id=cid,
            share_class_id=sc.id,
            share_class_code="01",
            year=2025,
            status=AksjonaerFilingStatus.SENDT.value,
            hovedskjema_xml="<h/>",
            underskjema_count=0,
            content_hash="ah1",
            idempotency_key="ik-1",
            findings=[],
            submitted_at=stale_ts,
        )
        db.add(ak_f)
        await db.flush()
        return mva_f.id, sk_f.id, sk_job.id, sc.id, ak_f.id

    mva_id, sk_id, job_pk, sc_id, ak_id = in_app(client, _seed)

    async def _verify(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        termin = Termin(year=2025, period_type=PeriodType.TO_MAANEDER, index=1)

        # Warm the session identity map with pre-update snapshots.
        mva_before = await mva_service.filings_for(db, company, termin)
        sk_before = await skatt_service.filings_for(db, company, 2025)
        job_before = await skatt_store.get_validation_job(
            db, company=company, year=2025, job_id="job-w11-1"
        )
        assert mva_before[0].status == FilingStatus.VALIDERT.value
        assert sk_before[0].status == SkattemeldingStatus.VALIDERT.value
        assert job_before.status == "running"

        # Pre-HTTP Aksjonær check with recover=False MUST NOT mutate or dirty db!
        inflight_ro = await aksj_store.latest_inflight_filing(
            db,
            company,
            share_class_id=sc_id,
            share_class_code="01",
            year=2025,
            allow_recover=True,
            recover=False,
        )
        assert inflight_ro is None
        assert has_uncommitted_writes(db) is False
        assert await orig_release_db(db) is True

        # Concurrent session updates all 4 rows.
        async with _other_session(client) as other:
            await other.execute(
                update(MvaFiling).where(MvaFiling.id == mva_id).values(status="sendt")
            )
            await other.execute(
                update(SkattemeldingFiling)
                .where(SkattemeldingFiling.id == sk_id)
                .values(status="sendt")
            )
            await other.execute(
                update(SkattemeldingValidationJob)
                .where(SkattemeldingValidationJob.id == job_pk)
                .values(status="completed")
            )
            await other.execute(
                update(AksjonaerFiling)
                .where(AksjonaerFiling.id == ak_id)
                .values(status=AksjonaerFilingStatus.BEKREFTET.value, leveranse_referanse="REF-1")
            )

        # Re-reads MUST observe concurrent commits (populate_existing=True).
        mva_after = await mva_service.filings_for(db, company, termin)
        sk_after = await skatt_service.filings_for(db, company, 2025)
        job_after = await skatt_store.get_validation_job(
            db, company=company, year=2025, job_id="job-w11-1", lock=True
        )
        confirmed = await aksj_store.latest_confirmed_filing(
            db, company, share_class_id=sc_id, share_class_code="01", year=2025
        )
        assert mva_after[0].status == "sendt"
        assert sk_after[0].status == "sendt"
        assert job_after.status == "completed"
        assert confirmed is not None and confirmed.leveranse_referanse == "REF-1"

    in_app(client, _verify)


# --- #5: Foreign-currency issued_and_paid spreadsheet import posts NOK amount, 0 FX loss ---


def test_spreadsheet_sales_fx_issued_and_paid_posts_nok_with_zero_fx_loss(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EUR issued_and_paid CSV invoice debits 1920 by payable_nok (1140 kr) with zero 8160 loss."""
    cid = int(signed_in_company(client)["id"])
    storage = get_document_storage()

    async def _prep(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.address_line = "Storgata 1"
        company.postal_code = "0155"
        company.city = "Oslo"
        existing_ba = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid)
        )
        if existing_ba is None:
            db.add(CompanyBankAccount(company_id=cid, account="12345678903", is_primary=True))

    in_app(client, _prep)

    csv_body = (
        b"fakturanr;kunde;adresse;postnr;poststed;fakturadato;forfallsdato;betalt_dato;"
        b"valuta;beskrivelse;antall;pris;mva_kode\n"
        b"FX-1;Euro AS;Gate 1;0155;Oslo;2026-03-10;2026-03-24;2026-03-10;EUR;Konsulent;1;100.00;0\n"
    )

    async def _fake_rate_for(currency_code: str, *, on: date) -> norgesbank.Rate:
        return norgesbank.Rate(
            currency_code=currency_code, quoted_on=on, kroner_per_unit=Decimal("11.4000")
        )

    monkeypatch.setattr(norgesbank, "rate_for", _fake_rate_for)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        res = await spreadsheet_sales.import_sales_invoices_spreadsheet(
            db,
            storage,
            company=company,
            raw_bytes=csv_body,
            mode="utstedt",
            register_payments=True,
            dry_run=False,
        )
        assert res.error_count == 0
        assert res.payments_recorded_count == 1
        pay_vid = res.invoices[0].payment_voucher_id
        assert pay_vid is not None

        pay_lines = list(
            await db.execute(
                select(Account.account_number, TransactionLine.debit, TransactionLine.credit)
                .join(Account, Account.id == TransactionLine.account_id)
                .where(TransactionLine.transaction_pk == pay_vid)
            )
        )
        by_acct = {acct: (dr, cr) for acct, dr, cr in pay_lines}
        assert by_acct["1920"] == (Decimal("1140.00"), Decimal("0.00"))
        assert by_acct["1500"] == (Decimal("0.00"), Decimal("1140.00"))
        assert "8160" not in by_acct
        assert "8060" not in by_acct

    in_app(client, _run)


# --- #6 & #7: ZTL reserve_payment_line exclude lock & zero locks held across ZTL/NAV HTTP ---


def test_ztl_reserve_blocks_concurrent_old_completion_and_releases_read_locks(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """reserve_payment_line locks exclude_instruction_id; batch/cancel/NAV release locks."""
    cid = int(signed_in_company(client)["id"])

    async def _seed(db: AsyncSession) -> tuple[int, int, int, int]:
        consent_id, acct_id, ba_id = await _seed_ztl_consent_and_account(db, cid)
        now = datetime.now(UTC)
        old_instr = BankPaymentInstruction(
            company_id=cid,
            consent_id=consent_id,
            connected_account_id=acct_id,
            provider="ztl",
            kind="cross_border",
            status="InProgress",
            end_to_end_id="W11-OLD-1",
            source_account="12345678903",
            external_payment_id="ztl-old-1",
            creditor_name="Vendor EU",
            creditor_account="DE89370400440532013000",
            creditor_country="DE",
            amount=Decimal("100.00"),
            currency="EUR",
            due_date=date.today(),
            created_at=now,
            updated_at=now,
        )
        dismiss_instr = BankPaymentInstruction(
            company_id=cid,
            consent_id=consent_id,
            connected_account_id=acct_id,
            provider="ztl",
            kind="domestic",
            status="Unknown",
            end_to_end_id="W11-DISM-1",
            source_account="12345678903",
            external_payment_id=None,
            creditor_name="Vendor NO",
            creditor_account="12345678903",
            creditor_country="NO",
            amount=Decimal("50.00"),
            currency="NOK",
            due_date=date.today(),
            created_at=now - timedelta(minutes=10),
            updated_at=now - timedelta(minutes=10),
        )
        batch = PaymentBatch(
            company_id=cid,
            source_bank_account_id=ba_id,
            batch_kind="leverandor",
            batch_reference="B-W11-1",
            status=PaymentBatchStatus.GODKJENT.value,
            execution_date=date.today(),
            item_count=1,
            total_amount=Decimal("50.00"),
            created_at=now,
        )
        db.add_all([old_instr, dismiss_instr, batch])
        await db.flush()
        db.add(
            PaymentBatchItem(
                company_id=cid,
                batch_id=batch.id,
                item_kind="leverandorfaktura",
                status=PaymentItemStatus.VENTER.value,
                creditor_name="Vendor NO",
                creditor_account="12345678903",
                creditor_country="NO",
                amount=Decimal("50.00"),
                currency="NOK",
                due_date=date.today(),
                end_to_end_id="W11-BITEM-1",
            )
        )
        await db.flush()
        return consent_id, acct_id, old_instr.id, dismiss_instr.id

    consent_id, acct_id, old_id, dismiss_id = in_app(client, _seed)

    # 1. #6: reserve_payment_line refuses when exclude_instruction_id moved to InProgress
    async def _check_reserve(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        acct = await db.get(BankConnectedAccount, acct_id)
        assert company is not None and acct is not None
        with pytest.raises(OpenBankingConflictError, match="InProgress"):
            await _payment_reservation.reserve_payment_line(
                db,
                company=company,
                consent_id=consent_id,
                source_acct=acct,
                item=PaymentLineInput(
                    creditor_name="Vendor EU",
                    creditor_account="DE89370400440532013000",
                    amount=Decimal("100.00"),
                    due_date=date.today(),
                    currency="EUR",
                    creditor_country="DE",
                ),
                cross_border=True,
                is_forward=False,
                e2e="W11-NEW-1",
                basket_group_id=None,
                payment_batch_id=None,
                user_id=None,
                exclude_instruction_id=old_id,
                skip_existing_batch_items=False,
            )

    in_app(client, _check_reserve)

    # 2. #7: initiate_payments_from_batch enters initiate_payments with 0 active tx locks
    batch_lock_states: list[bool] = []

    async def _spy_initiate(db: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        batch_lock_states.append(has_active_tx_locks(db))
        return SimpleNamespace(
            basket_group_id=None,
            instructions=(),
            warnings=(),
            succeeded_count=0,
            failed_count=0,
        )

    monkeypatch.setattr(payments, "initiate_payments", _spy_initiate)

    async def _check_batch(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        batch = await db.scalar(select(PaymentBatch).where(PaymentBatch.company_id == cid))
        assert company is not None and batch is not None
        await payments.initiate_payments_from_batch(
            db,
            company=company,
            batch_id=batch.id,
            psu=PsuContext(ip_address="127.0.0.1", user_agent="pytest"),
        )

    in_app(client, _check_batch)
    assert batch_lock_states == [False]

    # 3. #7: cancel_payment_instruction fallthrough commits read-only lock before ZTL cancel HTTP
    cancel_lock_states: list[bool] = []

    async def _check_cancel_fallthrough(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        orig_lock = approvals._lock_instruction_with_batch
        injected = False

        async def _inject_ext_id(
            session: AsyncSession,
            *,
            company_id: int,
            instruction_id: int,
            payment_batch_id: int | None,
        ) -> Any:
            nonlocal injected
            if not injected:
                injected = True
                async with _other_session(client) as other:
                    await other.execute(
                        update(BankPaymentInstruction)
                        .where(BankPaymentInstruction.id == instruction_id)
                        .values(external_payment_id="ztl-appeared-now", status="Unsigned")
                    )
            return await orig_lock(
                session,
                company_id=company_id,
                instruction_id=instruction_id,
                payment_batch_id=payment_batch_id,
            )

        class _FakeCancelClient:
            async def cancel_payment(self, **_kw: Any) -> ZtlCancellationResult:
                cancel_lock_states.append(has_active_tx_locks(db))
                return ZtlCancellationResult(
                    cancellation_id="canc-w11",
                    cancellation_request_status="Completed",
                    current_status=ZtlPaymentStatus(
                        status="Cancelled",
                        status_reason=None,
                        status_reason_text=None,
                        timestamp=datetime.now(UTC),
                    ),
                )

        monkeypatch.setattr(approvals, "_lock_instruction_with_batch", _inject_ext_id)
        res = await approvals.cancel_payment_instruction(
            db,
            company=company,
            instruction_id=dismiss_id,
            callback_url="https://myntos.no/betalinger/",
            psu=PsuContext(ip_address="127.0.0.1", user_agent="pytest"),
            confirm_dismiss_unconfirmed=True,
            client=_FakeCancelClient(),  # type: ignore[arg-type]
        )
        assert res.instruction.status == "Cancelled"

    in_app(client, _check_cancel_fallthrough)
    assert cancel_lock_states == [False]

    # Confirm submit_inntektsmelding_to_nav commits read-only lock before re-fetching NAV token
    submit_src = inspect.getsource(_nav_inntektsmelding.submit_inntektsmelding_to_nav)
    assert "if api_family != pre_api_family:" in submit_src
    assert "await db.commit()" in submit_src.split("if api_family != pre_api_family:")[1][:260]


# --- #18: MVA altinn_import.default_token_fetcher releases DB before Maskinporten HTTP ---


def test_mva_altinn_import_default_token_fetcher_releases_db_before_http(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """default_token_fetcher calls release_db_before_io before get_access_token."""
    cid = int(signed_in_company(client)["id"])
    events: list[str] = []

    async def _fake_sysuser(*_a: Any, **_kw: Any) -> Any:
        return SimpleNamespace(external_ref="sys-mva-w11")

    async def _spy_release(db: AsyncSession) -> bool:
        events.append("release")
        return bool(await orig_release_db(db))

    class _FakeProvider:
        async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
            events.append("token_http")
            return "tok-mva"

    monkeypatch.setattr(systemuser_service, "approved_for_company", _fake_sysuser)
    monkeypatch.setattr(mva_altinn_import, "release_db_before_io", _spy_release)
    monkeypatch.setattr(mva_altinn_import, "get_token_provider", _FakeProvider)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.orgnr = "987654325"
        tok = await mva_altinn_import.default_token_fetcher(db, company, "skatteetaten:mva")
        assert tok == "tok-mva"

    in_app(client, _run)
    assert events == ["release", "token_http"]


# --- #19: NAV sync canonical draft pre-lock, savepoint IntegrityError retry, & FOR UPDATE ---


def test_nav_sync_canonical_draft_lock_integrity_retry_and_import_locks(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """sync_nav_forespoersler pre-locks drafts before forespoersel & recovers IntegrityError."""
    cid = int(signed_in_company(client)["id"])

    async def _seed(db: AsyncSession) -> tuple[int, int]:
        company = await db.get(Company, cid)
        assert company is not None
        company.orgnr = "987654325"
        emp = Employee(
            company_id=cid,
            full_name="Per Nordmann",
            fnr_encrypted=b"enc",
            fnr_hmac="hmac-w11-nav",
            fnr_masked="030390*****",
        )
        db.add(emp)
        await db.flush()
        draft = InntektsmeldingDraft(
            company_id=cid,
            employee_id=emp.id,
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            first_absence_day=date(2026, 3, 1),
            calculated_monthly_income=Decimal("50000.00"),
            status=InntektsmeldingStatus.SENDT_NAV.value,
            nav_status="USIKKER",
            nav_forespoersel_id="nav-race-ref-1",
            nav_innsending_id=None,
        )
        db.add(draft)
        await db.flush()
        return emp.id, draft.id

    emp_id, draft_id = in_app(client, _seed)

    async def _fake_token(*_a: Any, **_kw: Any) -> tuple[str, str]:
        return ("tok-w11", "987654325")

    async def _fake_syk_foresp(*_a: Any, **_kw: Any) -> list[Any]:
        return [
            SimpleNamespace(
                nav_referanse_id="nav-race-ref-1",
                loepenr=100,
                orgnr="987654325",
                fnr="03039012345",
                forespoersel_type="ARBEIDSGIVERINITIERT",
                status="BESVART",
                first_absence_day=date(2026, 3, 1),
                inntektsdato=date(2026, 3, 1),
                periods=(),
                egenmeldinger=(),
                nav_inntektsmelding_id="im-w11-recovered",
                created_at=datetime.now(UTC),
            )
        ]

    monkeypatch.setattr(nav_sync, "_acquire_nav_token", _fake_token)
    monkeypatch.setattr(nav_syk, "fetch_forespoersler", _fake_syk_foresp)

    lock_order: list[str] = []

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        # Pre-insert conflicting NavForespoersel out-of-band and hide first lookup
        # to trigger savepoint IntegrityError recovery path!
        async with _other_session(client) as other:
            other.add(
                NavForespoersel(
                    company_id=cid,
                    employee_id=emp_id,
                    api_family=NavApiFamily.SYKEPENGER.value,
                    nav_forespoersel_id="nav-race-ref-1",
                    underenhet_orgnr="987654325",
                    fnr_masked="030390*****",
                    ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
                    status="AKTIV",
                    first_absence_day=date(2026, 3, 1),
                )
            )

        orig_scalars = db.scalars
        orig_scalar = db.scalar
        hid_once = False

        async def _spy_scalars(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal hid_once
            sql = str(stmt)
            if (
                "FROM inntektsmelding_draft" in sql
                and getattr(stmt, "_for_update_arg", None) is not None
            ):
                lock_order.append("lock_draft_asc")
            elif (
                "FROM nav_forespoersel" in sql
                and getattr(stmt, "_for_update_arg", None) is not None
            ):
                lock_order.append("lock_forespoersel_asc")
                if not hid_once:
                    hid_once = True
                    return []
            return await orig_scalars(stmt, *args, **kwargs)

        async def _spy_scalar(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            sql = str(stmt)
            if (
                "FROM nav_forespoersel" in sql
                and getattr(stmt, "_for_update_arg", None) is not None
            ):
                lock_order.append("lock_forespoersel")
            return await orig_scalar(stmt, *args, **kwargs)

        monkeypatch.setattr(db, "scalars", _spy_scalars)
        monkeypatch.setattr(db, "scalar", _spy_scalar)

        res = await nav_sync.sync_nav_forespoersler(db, company, api_families=["sykepenger"])
        assert res.updated_count == 1
        draft = await db.get(InntektsmeldingDraft, draft_id)
        assert draft is not None
        assert draft.nav_innsending_id == "im-w11-recovered"

    in_app(client, _run)
    assert "lock_draft_asc" in lock_order and "lock_forespoersel_asc" in lock_order
    assert "lock_forespoersel" in lock_order
    assert lock_order.index("lock_draft_asc") < lock_order.index("lock_forespoersel_asc")
    assert "lock=True" in inspect.getsource(nav_sync.import_nav_sykmelding)
    assert "lock=True" in inspect.getsource(_nav_inntektsmelding.create_draft_from_forespoersel)


# --- #20: No FX HTTP inside savepoints / under Peppol lock; expenses pre-fetch FX ---


def test_fx_prefetch_blocks_savepoint_and_expenses_and_peppol_prefetch_outside_locks(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """validation skips inside savepoint; expenses & Peppol book_incoming pre-fetch FX."""
    cid = int(signed_in_company(client)["id"])
    doc_id = int(create_draft(client, cid)["id"])
    storage = get_document_storage()

    # 1. validation.prefetch_norgesbank_rate refuses inside savepoint & keeps caller locks
    sp_http_calls: list[str] = []

    async def _spy_rate(currency_code: str, *, on: date) -> norgesbank.Rate:
        sp_http_calls.append(f"{currency_code}:{on.isoformat()}")
        return norgesbank.Rate(
            currency_code=currency_code, quoted_on=on, kroner_per_unit=Decimal("11.3000")
        )

    monkeypatch.setattr(norgesbank, "rate_for", _spy_rate)

    async def _check_validation(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        async with db.begin_nested():
            res = await faktura_validation.prefetch_norgesbank_rate(
                db, currency_code="EUR", on=date(2026, 3, 15)
            )
            assert res is None
        assert sp_http_calls == []

        # Caller holds a prior FOR UPDATE lock -> lock_draft must NOT commit it away!
        await db.execute(
            update(SalesDocument)
            .where(SalesDocument.id == doc_id)
            .values(currency_code="EUR", exchange_rate=None, issue_date=date(2026, 3, 15))
        )
        await db.commit()
        await db.execute(select(Company.id).where(Company.id == cid).with_for_update())
        assert has_active_tx_locks(db) is True
        await faktura_validation.lock_draft_with_prefetched_rate(
            db, company=company, document_pk=doc_id, today=date(2026, 3, 15)
        )
        # Prior lock MUST still be active (never committed away!).
        assert has_active_tx_locks(db) is True

    in_app(client, _check_validation)

    # 2. expenses.py pre-fetches distinct (currency, expense_date) FX once before savepoint loop
    exp_events: list[str] = []

    async def _check_expenses(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None

        async def _exp_rate(currency_code: str, *, on: date) -> norgesbank.Rate:
            exp_events.append(
                f"fx:{currency_code}:{on.isoformat()}:sp={db.in_nested_transaction()}"
            )
            return norgesbank.Rate(
                currency_code=currency_code, quoted_on=on, kroner_per_unit=Decimal("11.5000")
            )

        monkeypatch.setattr(norgesbank, "rate_for", _exp_rate)
        csv_body = (
            b"dato;forfallsdato;fakturanr;leverandor;beskrivelse;kategori;belop;"
            b"mva_kode;status;valuta\n"
            b"2026-03-10;2026-03-24;SUP-1;Euro AS;Sky;datakostnad;100.00;0;ubetalt;EUR\n"
            b"2026-03-10;2026-03-24;SUP-2;Euro AS;Sky 2;datakostnad;200.00;0;ubetalt;EUR\n"
        )
        res = await spreadsheet_expenses.import_expenses_spreadsheet(
            db, company=company, raw_bytes=csv_body, dry_run=False
        )
        assert res.error_count == 0
        assert res.registered_unpaid_count == 2

    in_app(client, _check_expenses)
    assert exp_events == ["fx:EUR:2026-03-10:sp=False"]

    # 3. peppol/incoming_service.py:book_incoming pre-fetches FX outside PeppolIncomingDocument lock
    peppol_events: list[str] = []

    async def _seed_incoming(db: AsyncSession) -> int:
        doc = PeppolIncomingDocument(
            company_id=cid,
            transmission_id="tx-w11-fx-1",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="EHF-FX-1",
            issue_date=date(2026, 3, 12),
            due_date=date(2026, 3, 26),
            currency="EUR",
            net_amount=Decimal("100.00"),
            vat_amount=Decimal("0.00"),
            gross_amount=Decimal("100.00"),
            seller_name="Euro Vendor GmbH",
            seller_peppol_id="0192:999888777",
            ehf_xml="<Invoice/>",
            ehf_sha256="d" * 64,
            has_embedded_pdf=False,
            status=IncomingStatus.NY,
            received_at=datetime.now(UTC),
        )
        db.add(doc)
        await db.flush()
        return doc.id

    inc_id = in_app(client, _seed_incoming)

    async def _check_peppol_book(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None

        async def _peppol_rate(currency_code: str, *, on: date) -> norgesbank.Rate:
            peppol_events.append(f"fx:{currency_code}:locks={has_active_tx_locks(db)}")
            return norgesbank.Rate(
                currency_code=currency_code, quoted_on=on, kroner_per_unit=Decimal("11.6000")
            )

        monkeypatch.setattr(norgesbank, "rate_for", _peppol_rate)
        booked, _tx = await incoming_service.book_incoming(
            db,
            storage,
            company=company,
            incoming_id=inc_id,
            type_code="datakostnad",
            tax_code="0",
            as_supplier_invoice=True,
        )
        assert booked.status is IncomingStatus.BOKFORT

    in_app(client, _check_peppol_book)
    assert peppol_events == ["fx:EUR:locks=False"]


# --- #21: Recurring EHF_OG_EPOST commits EHF writes before email I/O ---


def test_recurring_ehf_and_email_commits_ehf_writes_before_email_delivery(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EHF_OG_EPOST commits EHF status/usage writes before send_company_document_email."""
    cid = int(signed_in_company(client)["id"])
    storage = get_document_storage()

    async def _seed(db: AsyncSession) -> int:
        company = await db.get(Company, cid)
        assert company is not None
        company.orgnr = "987654325"
        company.address_line = "Storgata 1"
        company.postal_code = "0155"
        company.city = "Oslo"
        existing_ba = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid)
        )
        if existing_ba is None:
            db.add(CompanyBankAccount(company_id=cid, account="12345678903", is_primary=True))
        db.add(
            PeppolRegistration(
                company_id=cid,
                remote_company_id="12345",
                orgnr="987654325",
                verified_at=datetime.now(UTC),
            )
        )
        acc_1500 = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "1500")
        )
        assert acc_1500 is not None
        party = Party(
            company_id=cid,
            party_type=PartyType.KUNDE,
            party_id="K-W11-EHF",
            name="EHF Kunde AS",
            orgnr="999888777",
            address_line="Kundegata 1",
            postal_code="0155",
            city="Oslo",
            email="ehf@example.no",
            balance_account_id=acc_1500.id,
        )
        db.add(party)
        await db.flush()
        tmpl = RecurringInvoice(
            company_id=cid,
            party_id=party.id,
            title="EHF + Email",
            interval=RecurringInterval.MAANEDLIG.value,
            next_issue_date=date.today(),
            payment_terms_days=14,
            currency_code="NOK",
            language="nb",
            automation_mode=RecurringAutomationMode.AUTO_SEND.value,
            delivery_channel=RecurringDeliveryChannel.EHF_OG_EPOST.value,
            active=True,
            lines_json=json.dumps(
                [
                    {
                        "description": "Tjeneste",
                        "quantity": "1",
                        "unit_price": "100.00",
                        "tax_code": "0",
                    }
                ]
            ),
        )
        db.add(tmpl)
        await db.flush()
        return tmpl.id

    tmpl_id = in_app(client, _seed)

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-relay.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda _m, _c: {})
    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    async def _fake_can_receive(*_a: Any, **_kw: Any) -> bool:
        return True

    async def _fake_dispatch_ehf(db: AsyncSession, **_kw: Any) -> tuple[bool, bool, str | None]:
        # Simulate unflushed/flushed EHF completion write + FOR UPDATE lock left in session.
        await db.execute(select(Company.id).where(Company.id == cid).with_for_update())
        await db.execute(update(Company).where(Company.id == cid).values(city="Oslo"))
        return True, False, None

    email_tx_state: list[tuple[bool, bool]] = []
    orig_send_email = portal_service.send_company_document_email

    async def _spy_send_email(db: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        email_tx_state.append((has_uncommitted_writes(db), has_active_tx_locks(db)))
        return await orig_send_email(db, *args, **kwargs)

    monkeypatch.setattr(peppol_smp, "can_receive", _fake_can_receive)
    monkeypatch.setattr(recurring_runner, "_dispatch_recurring_ehf", _fake_dispatch_ehf)
    monkeypatch.setattr(portal_service, "send_company_document_email", _spy_send_email)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        await recurring_runner.execute_template(
            db,
            storage,
            company=company,
            recurring_id=tmpl_id,
            trigger=RecurringRunTrigger.MANUELL,
            commit_before_delivery=True,
        )

    in_app(client, _run)
    assert email_tx_state == [(False, False)]


# --- #22: pitr_scrub commits before R2 delete; feedback purge_closed defers delete ---


def test_pitr_scrub_and_feedback_purge_defer_storage_deletes_until_after_commit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_scrub_company commits before R2 deletes; purge_closed defers deletes post-commit."""
    cid = int(signed_in_company(client)["id"])
    storage = get_document_storage()

    # 1. feedback.purge_closed defers screenshot deletion via schedule_post_commit
    async def _seed_fb(db: AsyncSession) -> str:
        key = await storage.save(content=b"png", filename="shot.png", content_type="image/png")
        db.add(
            Feedback(
                reference_hash="f" * 64,
                kind=FeedbackKind.BUG,
                source=FeedbackSource.PERSON,
                text="Old bug",
                status=FeedbackStatus.DONE,
                created_at=datetime.now(UTC) - timedelta(days=200),
                changed_at=datetime.now(UTC) - timedelta(days=200),
                screenshot_storage_key=key,
                screenshot_content_type="image/png",
                screenshot_byte_size=3,
            )
        )
        return key

    fb_key = in_app(client, _seed_fb)

    async def _fb_rollback(db: AsyncSession) -> None:
        deleted = await feedback_service.purge_closed(db, retention_days=90, storage=storage)
        assert deleted == 1
        assert await storage.load(fb_key) == b"png"
        await db.rollback()

    in_app(client, _fb_rollback)

    async def _fb_commit(db: AsyncSession) -> None:
        assert await storage.load(fb_key) == b"png"
        deleted = await feedback_service.purge_closed(db, retention_days=90, storage=storage)
        assert deleted == 1
        assert await storage.load(fb_key) == b"png"

    in_app(client, _fb_commit)

    async def _fb_gone(_db: AsyncSession) -> None:
        with pytest.raises(ObjectNotFoundError):
            await storage.load(fb_key)

    in_app(client, _fb_gone)

    # 2. pitr_scrub._scrub_company commits BEFORE calling storage.delete and tolerates delete error
    events: list[str] = []

    async def _fake_purge(_db: AsyncSession, _cid: int) -> list[str]:
        events.append("purge_db")
        return ["k1", "k2"]

    class _FakeStorage:
        async def delete(self, key: str) -> None:
            events.append(f"del:{key}")
            if key == "k1":
                raise RuntimeError("transient R2 error")

    class _FakeDb:
        async def scalar(self, *_a: Any, **_kw: Any) -> int:
            return cid

        async def execute(self, *_a: Any, **_kw: Any) -> None:
            return None

        async def commit(self) -> None:
            events.append("commit")

    @asynccontextmanager
    async def _fake_sessions() -> AsyncIterator[_FakeDb]:
        yield _FakeDb()

    monkeypatch.setattr(closure, "purge_company_now", _fake_purge)

    async def _run_scrub(_db: AsyncSession) -> None:
        act = await pitr_scrub._scrub_company(
            _fake_sessions,  # type: ignore[arg-type]
            cid,
            storage=_FakeStorage(),  # type: ignore[arg-type]
            apply=True,
        )
        assert act is not None and act.action == "purged_company"

    in_app(client, _run_scrub)
    assert events == ["purge_db", "commit", "del:k1", "del:k2"]


# --- #23: ZTL sync & consents keep external HTTP outside uncommitted writes / savepoints ---


def test_ztl_sync_and_consents_fetch_http_outside_writes_and_savepoints(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ZTL AIS sync resolves balance FX before DB; consent refresh commits before list."""
    cid = int(signed_in_company(client)["id"])
    storage = get_document_storage()

    async def _seed(db: AsyncSession) -> tuple[int, int]:
        consent_id, acct_id, _ = await _seed_ztl_consent_and_account(db, cid, suffix="sync")
        return consent_id, acct_id

    consent_id, _acct_id = in_app(client, _seed)

    events: list[str] = []

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None

        async def _fake_rate_for(currency_code: str, *, on: date) -> norgesbank.Rate:
            events.append(
                f"nb:{currency_code}:sp={db.in_nested_transaction()}:"
                f"writes={has_uncommitted_writes(db)}"
            )
            return norgesbank.Rate(
                currency_code=currency_code, quoted_on=on, kroner_per_unit=Decimal("11.5000")
            )

        class _FakeZtlClient:
            async def list_supported_banks(self, *_a: Any, **_kw: Any) -> list[Any]:
                return []

            async def get_account_entries(self, **_kw: Any) -> tuple[list[ZtlAccountEntry], str]:
                events.append(
                    f"entries:sp={db.in_nested_transaction()}:writes={has_uncommitted_writes(db)}"
                )
                return [], "req-1"

            async def get_account_balance(self, **_kw: Any) -> ZtlAccountBalance:
                return ZtlAccountBalance(
                    account_id="acct-sync",
                    booked_amount=Decimal("500.00"),
                    booked_currency="EUR",
                    available_amount=Decimal("500.00"),
                    available_currency="EUR",
                    ztl_request_id="req-bal",
                )

            async def get_consent(self, **_kw: Any) -> ZtlConsentResponse:
                events.append(f"get_consent:writes={has_uncommitted_writes(db)}")
                return ZtlConsentResponse(
                    consent_id="cons-sync",
                    status="VALID",
                    valid_until=None,
                    sca=None,
                    ztl_request_id="req-c",
                )

            async def list_accounts(self, **_kw: Any) -> tuple[list[Any], str]:
                events.append(f"list_accounts:writes={has_uncommitted_writes(db)}")
                return [], "req-a"

        monkeypatch.setattr(norgesbank, "rate_for", _fake_rate_for)
        fake_client = _FakeZtlClient()

        res = await ztl_sync.sync_all_company_accounts(
            db,
            storage,
            company=company,
            client=fake_client,  # type: ignore[arg-type]
        )
        assert res.accounts_synced == 1
        await db.commit()

        await consents.refresh_consent_status(
            db,
            company=company,
            consent_id=consent_id,
            client=fake_client,  # type: ignore[arg-type]
        )

    in_app(client, _run)
    assert "entries:sp=False:writes=False" in events
    assert "nb:EUR:sp=False:writes=False" in events
    assert "get_consent:writes=False" in events
    assert "list_accounts:writes=False" in events


# --- #24: invoice_series.set_invoice_start_number uses savepoint IntegrityError retry ---


def test_invoice_start_number_recovers_concurrent_first_series_race(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """set_invoice_start_number survives a concurrent first DocumentSeries insert."""
    cid = int(signed_in_company(client)["id"])

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        # Ensure clean 0-row state, then inject concurrent insert right before first select.
        existing = await db.scalar(select(DocumentSeries).where(DocumentSeries.company_id == cid))
        if existing is not None:
            await db.delete(existing)
            await db.commit()

        async with _other_session(client) as other:
            other.add(DocumentSeries(company_id=cid, next_number=10))

        orig_scalar = db.scalar
        hid_once = False

        async def _miss_first_series(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal hid_once
            if not hid_once and "document_series" in str(stmt):
                hid_once = True
                return None
            return await orig_scalar(stmt, *args, **kwargs)

        monkeypatch.setattr(db, "scalar", _miss_first_series)
        res = await invoice_series.set_invoice_start_number(db, company=company, start_number=50)
        assert res.previous_next_number == 10
        assert res.next_number == 50

    in_app(client, _run)


# --- #36: Disjoint staged_purring_lookup_ref_ids & ascending DocumentEmailLog lock ---


def test_staged_purring_lookup_ref_ids_prevents_large_id_collision_and_orders_locks() -> None:
    """Large document IDs never query legacy -document_id that collides with stage-scoped IDs."""
    assert portal_delivery.staged_purring_lookup_ref_ids(5, 1) == (-10_000_005, -5)
    assert portal_delivery.staged_purring_lookup_ref_ids(9_999_999, 2) == (
        -29_999_999,
        -9_999_999,
    )
    # 10_000_005 must NEVER include -10_000_005 (which belongs to invoice 5, stage 1)!
    large_refs = portal_delivery.staged_purring_lookup_ref_ids(10_000_005, 1)
    assert large_refs == (-1_010_000_005,)
    assert -10_000_005 not in large_refs
    assert "order_by(DocumentEmailLog.id.asc())" in inspect.getsource(
        reminder_service.create_reminder
    )


# --- #43: All 8 consolidated backend duplicate helper pairs ---


def test_wave11_consolidated_backend_duplicate_helpers() -> None:
    """All 8 Wave 11 backend helper groups reference one canonical implementation."""
    # 1. XML append_subelement
    assert getattr(amelding_xmlwriter, "_sub") is xml_safe.append_subelement  # noqa: B009
    assert getattr(fravaer_im_xml, "_sub") is xml_safe.append_subelement  # noqa: B009

    # 2. XML find_child / find_children / child_text
    assert getattr(mva_melding, "_find") is xml_safe.find_child  # noqa: B009
    assert getattr(mva_melding, "_children") is xml_safe.find_children  # noqa: B009
    assert getattr(mva_melding, "_text") is xml_safe.child_text  # noqa: B009
    assert getattr(skatt_envelope, "_child") is xml_safe.find_child  # noqa: B009
    assert getattr(skatt_envelope, "_children") is xml_safe.find_children  # noqa: B009
    assert getattr(skatt_envelope, "_text") is xml_safe.child_text  # noqa: B009

    # 3. clean_str / clean_text
    assert nav_errors.clean_str is skatteetaten_common.clean_text

    # 4. is_enk
    assert reise_common.is_enk is laan_common.is_enk

    # 5. SAF-T _kroner
    assert getattr(saft_documents, "_kroner") is getattr(saft_opening, "_kroner")  # noqa: B009

    # 6. PDF _fmt_date pairs
    assert getattr(avvikling, "_fmt_date") is getattr(aar_pdf, "_fmt_date")  # noqa: B009
    assert getattr(sammenstilling_pdf, "_fmt_date") is getattr(payslip_pdf, "_fmt_date")  # noqa: B009

    # 7. Webhook signing secret generator preserves distinct public prefixes
    assert webhooks_crypto.generate_signing_secret().startswith("whsec_")
    assert koblinger_service.generate_webhook_secret().startswith("myntos_whk_")

    # 8. Skatteetaten _own_text
    assert (
        getattr(skatteetaten_overlay, "_own_text")  # noqa: B009
        is getattr(skatteetaten_krav, "_own_text")  # noqa: B009
    )
