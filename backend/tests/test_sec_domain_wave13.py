"""Wave 13 domain security, concurrency, cancellation, deadlock, and lock-free I/O tests.

Covers all Wave 13 domain-core tasks from `#376` / `#377` / `#380`:
- `#3`: ZTL payment reservation credit-note & currency-mismatch guards + currency-scoped caps
- `#4`: ZTL payment/payroll CancelledError / BaseException recovery via run_uninterruptible
- `#5`: Multi-row batch booking canonical pre-lock & lock-free R2 (expenses, autopost)
- `#8`: Peppol record_delivery FAILED guard against PENDING downgrade & live collision
- `#9`: fetch_skattekort_from_skatteetaten post-HTTP Employee FOR UPDATE + populate_existing
- `#10`: _load_travel_claims_for_payroll populate_existing=True fresh reload
- `#11`: firmakort post-FX-HTTP CorporateCard FOR UPDATE + re-dedup & unmatch_transaction lock
- `#12` (+ `#380`): Lock-free R2/PDF/HTTP & rollback-before-orphan-delete across domain services
- `#18`: consents.refresh_consent_status rollback + reload on best-effort accounts failure
- `#19`: anlegg.register.list_assets(populate_existing=True) & post_monthly fresh reload
- `#22` & `#24`: Dead constant/private re-export removal & helper consolidation
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.amelding import a07_import
from myntos.api.deps import get_document_storage
from myntos.core.config import get_settings
from myntos.core.error_messages_en import translate_error_detail
from myntos.db.session import get_session, has_active_tx_locks
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg import regnskapsmessig
from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.bank import pain001_guards
from myntos.domain.bank.errors import InvalidOpenBankingRequestError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentInstruction,
)
from myntos.domain.bank.service import booking as bank_booking
from myntos.domain.bilag import service as bilag_service
from myntos.domain.faktura import _portal_attachments as portal_attachments
from myntos.domain.faktura import merged_pdf, portal
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.portal_errors import InvalidInvoiceAttachmentError
from myntos.domain.faktura.portal_models import ShareDocumentKind
from myntos.domain.faktura.reminders import service as reminders_service
from myntos.domain.faktura.service import redate as faktura_redate
from myntos.domain.firmakort import parsers as firmakort_parsers
from myntos.domain.firmakort.errors import CorporateCardNotFoundError
from myntos.domain.firmakort.models import CardIssuer, CardTransaction, CardTxStatus, CorporateCard
from myntos.domain.firmakort.service import cards as firmakort_cards
from myntos.domain.firmakort.service import transactions as firmakort_tx
from myntos.domain.fravaer import nav_sync
from myntos.domain.frister import service as frister_service
from myntos.domain.ledger import report_pdf
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    Party,
    PartyType,
)
from myntos.domain.leverandor import revaluation as leverandor_revaluation
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.service import drafts as lonn_drafts
from myntos.domain.lonn.service import employees as lonn_employees
from myntos.domain.lonn.service import posting as lonn_posting
from myntos.domain.lonn.service import tax_cards as lonn_tax_cards
from myntos.domain.lonn.service import voucher_plan as lonn_voucher_plan
from myntos.domain.lonn.skattetrekk import SkattekortType
from myntos.domain.lonn.tax_card_models import EmployeeTaxCard
from myntos.domain.mottak import ingest as mottak_ingest
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.autopost import posting as autopost_posting
from myntos.domain.mva import payments as mva_payments
from myntos.domain.mva import service as mva_service
from myntos.domain.parter import warnings as parter_warnings
from myntos.domain.peppol import incoming_service
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.models import TransmissionStatus
from myntos.domain.reise.models import ClaimStatus, ClaimType, TravelClaim
from myntos.domain.skatt_ekstra.regneark_import import expenses as regneark_expenses
from myntos.domain.timer import billing as timer_billing
from myntos.integrations import norgesbank, ztl_sync
from myntos.integrations.brreg import RegisteredUnit
from myntos.integrations.skatteetaten import skattekort as ske_skattekort
from myntos.integrations.ztl.types import (
    PsuContext,
    ZtlConsentResponse,
    ZtlPaymentCreation,
    ZtlPaymentStatus,
    ZtlPayrollCreation,
)
from myntos.integrations.ztl_service import (
    _payment_reservation,
    consents,
    payments,
    payroll,
    workflow_payments,
)
from myntos.integrations.ztl_service._common import PaymentLineInput, PayrollRecipientInput
from myntos.saft import compare as saft_compare
from myntos.saft.formats import common as saft_common
from myntos.saft.move import ordering as saft_ordering
from myntos.saft.voucher_import import planner as saft_planner
from myntos.storage.base import ObjectNotFoundError
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_kontoplan import in_app

_MINIMAL_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class _MemoryStorage:
    """Minimal in-memory DocumentStorage implementation for behavioral Wave 13 tests."""

    def __init__(self) -> None:
        self._blobs: dict[str, bytes] = {}
        self._seq = 0

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        _ = content_type
        self._seq += 1
        key = f"mem/{self._seq}/{filename}"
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
        self._blobs.pop(key, None)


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


async def _seed_ztl_context(
    db: AsyncSession, cid: int, *, suffix: str
) -> tuple[Company, BankConsent, BankConnectedAccount, Party]:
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
        party_id=f"L-W13-{suffix}",
        name=f"Leverandør {suffix} AS",
        balance_account_id=acc_2400.id,
    )
    db.add(supplier)
    await db.flush()

    consent = BankConsent(
        company_id=cid,
        provider="ztl",
        external_consent_id=f"consent-w13-{suffix}",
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
        external_account_id=f"ext-acct-w13-{suffix}",
        bban="12345678903",
        bic="DNBANOKK",
        currency="NOK",
    )
    db.add(src_acct)
    await db.flush()
    return company, consent, src_acct, supplier


# --- #3: ZTL credit-note & currency-mismatch guards + currency-scoped caps --------------


def test_ztl_reservation_rejects_credit_note_currency_mismatch_and_scopes_caps(
    client: TestClient,
) -> None:
    """Direct ZTL payment validation/reservation rejects credit notes & currency mismatches."""
    cid = int(signed_in_company(client)["id"])

    async def _run(db: AsyncSession) -> None:
        company, consent, src_acct, supplier = await _seed_ztl_context(db, cid, suffix="CN")

        credit_note = await leverandor_service.register_supplier_invoice(
            db,
            company=company,
            party_id=supplier.id,
            invoice_number="KN-W13-1",
            invoice_date=date(2026, 4, 10),
            due_date=date(2026, 4, 24),
            lines=[
                SupplierInvoiceLineInput(
                    type_code="kontorrekvisita",
                    gross_amount=Decimal("500.00"),
                    tax_code="0",
                )
            ],
            description="Kreditnota test",
            currency="NOK",
            is_credit_note=True,
        )
        bill = await leverandor_service.register_supplier_invoice(
            db,
            company=company,
            party_id=supplier.id,
            invoice_number="FAK-W13-1",
            invoice_date=date(2026, 4, 10),
            due_date=date(2026, 4, 24),
            lines=[
                SupplierInvoiceLineInput(
                    type_code="kontorrekvisita",
                    gross_amount=Decimal("1000.00"),
                    tax_code="0",
                )
            ],
            description="Faktura test",
            currency="NOK",
            is_credit_note=False,
        )
        await db.commit()

        cn_line = PaymentLineInput(
            creditor_name=supplier.name,
            creditor_account="12345678903",
            amount=Decimal("500.00"),
            due_date=date(2026, 4, 24),
            currency="NOK",
            creditor_country="NO",
            message="Kreditnota",
            supplier_invoice_id=credit_note.id,
        )
        with pytest.raises(InvalidOpenBankingRequestError) as cn_val_err:
            await _payment_reservation.validate_payment_lines(
                db,
                company=company,
                consent=consent,
                source_acct=src_acct,
                constraints=None,
                items=[cn_line],
                payment_batch_id=None,
                exclude_instruction_id=None,
                today=date(2026, 4, 15),
                now=None,
            )
        assert "Leverandørkreditnota" in str(cn_val_err.value)
        assert (
            "credit note"
            in translate_error_detail(
                "invalid_open_banking_request", str(cn_val_err.value), language="en"
            ).lower()
        )

        with pytest.raises(InvalidOpenBankingRequestError):
            await _payment_reservation.reserve_payment_line(
                db,
                company=company,
                consent_id=consent.id,
                source_acct=src_acct,
                item=cn_line,
                cross_border=False,
                is_forward=False,
                e2e="E2E-W13-CN",
                basket_group_id=None,
                payment_batch_id=None,
                user_id=None,
                exclude_instruction_id=None,
                skip_existing_batch_items=False,
            )

        eur_on_nok_line = PaymentLineInput(
            creditor_name=supplier.name,
            creditor_account="DE89370400440532013000",
            amount=Decimal("1000.00"),
            due_date=date(2026, 4, 24),
            currency="EUR",
            creditor_country="DE",
            creditor_bic="COBADEFFXXX",
            message="Mismatch",
            supplier_invoice_id=bill.id,
        )
        with pytest.raises(InvalidOpenBankingRequestError) as ccy_err:
            await _payment_reservation.validate_payment_lines(
                db,
                company=company,
                consent=consent,
                source_acct=src_acct,
                constraints=None,
                items=[eur_on_nok_line],
                payment_batch_id=None,
                exclude_instruction_id=None,
                today=date(2026, 4, 15),
                now=None,
            )
        assert "EUR" in str(ccy_err.value) and "NOK" in str(ccy_err.value)
        en_ccy = translate_error_detail(
            "invalid_open_banking_request", str(ccy_err.value), language="en"
        )
        assert en_ccy != str(ccy_err.value)
        assert "EUR" in en_ccy and "NOK" in en_ccy

        with pytest.raises(InvalidOpenBankingRequestError):
            await _payment_reservation.reserve_payment_line(
                db,
                company=company,
                consent_id=consent.id,
                source_acct=src_acct,
                item=eur_on_nok_line,
                cross_border=True,
                is_forward=False,
                e2e="E2E-W13-CCY",
                basket_group_id=None,
                payment_batch_id=None,
                user_id=None,
                exclude_instruction_id=None,
                skip_existing_batch_items=False,
            )

        # Currency-scoped guard: prior Completed foreign-currency payment on NOK invoice
        # blocks instead of summing EUR into NOK; same-currency partial payment leaves room.
        prior_eur = BankPaymentInstruction(
            company_id=cid,
            provider="ztl",
            kind="cross_border",
            supplier_invoice_id=bill.id,
            consent_id=consent.id,
            connected_account_id=src_acct.id,
            end_to_end_id="E2E-PRIOR-EUR",
            source_account="12345678903",
            source_currency="NOK",
            creditor_name=supplier.name,
            creditor_account="DE89370400440532013000",
            creditor_country="DE",
            amount=Decimal("100.00"),
            currency="EUR",
            due_date=date(2026, 4, 24),
            remittance_type="cross_border",
            purpose_code="SUPP",
            status="Completed",
        )
        db.add(prior_eur)
        await db.flush()

        conflict = await pain001_guards.find_outgoing_supplier_invoice_payment(
            db,
            company_id=cid,
            supplier_invoice_id=bill.id,
            invoice_total=Decimal("1000.00"),
            requested_amount=Decimal("400.00"),
            invoice_currency="NOK",
        )
        assert conflict is not None
        assert conflict.instruction_id == prior_eur.id

        # Same-currency partial payment (400 NOK on 1000 NOK bill) allows paying remaining 600 NOK.
        prior_eur.currency = "NOK"
        prior_eur.amount = Decimal("400.00")
        await db.flush()
        ok = await pain001_guards.find_outgoing_supplier_invoice_payment(
            db,
            company_id=cid,
            supplier_invoice_id=bill.id,
            invoice_total=Decimal("1000.00"),
            requested_amount=Decimal("600.00"),
            invoice_currency="NOK",
        )
        assert ok is None

    in_app(client, _run)


# --- #4: ZTL payment & payroll CancelledError / BaseException recovery ------------------


def test_ztl_payment_and_payroll_cancellation_marks_unknown_and_preserves_external_id(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CancelledError during ZTL HTTP marks Unknown; post-accept cancel preserves external ID."""
    cid = int(signed_in_company(client)["id"])

    async def _run(db: AsyncSession) -> None:
        company, consent, src_acct, _ = await _seed_ztl_context(db, cid, suffix="CANCEL")
        await db.commit()

        async def _noop(*_args: Any, **_kwargs: Any) -> Any:
            return None

        async def _no_constraints(*_args: Any, **_kwargs: Any) -> tuple[None, None]:
            return None, None

        async def _caps(*_args: Any, **_kwargs: Any) -> SimpleNamespace:
            return SimpleNamespace(
                ais_ready=False,
                pis_ready=True,
                can_initiate_payments=True,
                can_initiate_payroll=True,
                can_initiate_cross_border=True,
            )

        monkeypatch.setattr(payments, "require_plan_access", _noop)
        monkeypatch.setattr(payments, "require_payment_fee_agreement", _noop)
        monkeypatch.setattr(payments, "get_onboarding_capabilities", _caps)
        monkeypatch.setattr(payments, "_bank_constraints_for_consent", _no_constraints)
        monkeypatch.setattr(payroll, "require_plan_access", _noop)
        monkeypatch.setattr(payroll, "require_payment_fee_agreement", _noop)
        monkeypatch.setattr(payroll, "_require_pis_onboarding", _noop)
        monkeypatch.setattr(payroll, "_bank_constraints_for_consent", _no_constraints)

        psu = PsuContext(ip_address="198.51.100.10", user_agent="pytest")
        due = date(2026, 4, 28)
        now = datetime(2026, 4, 27, 8, 0, tzinfo=UTC)

        # 1. CancelledError during ZTL create_domestic_payment -> Unknown (CancelledDuringHttp).
        class _CancelPaymentClient:
            async def create_domestic_payment(self, **_kwargs: Any) -> ZtlPaymentCreation:
                raise asyncio.CancelledError

        line = PaymentLineInput(
            creditor_name="Mottaker AS",
            creditor_account="12345678903",
            amount=Decimal("250.00"),
            due_date=due,
            currency="NOK",
            creditor_country="NO",
            message="Cancel test",
        )
        with pytest.raises(asyncio.CancelledError):
            await payments.initiate_payments(
                db,
                company=company,
                items=[line],
                psu=psu,
                connected_account_id=src_acct.id,
                consent_id=consent.id,
                now=now,
                client=_CancelPaymentClient(),  # type: ignore[arg-type]
            )
        rows = list(
            await db.scalars(
                select(BankPaymentInstruction)
                .where(BankPaymentInstruction.company_id == cid)
                .order_by(BankPaymentInstruction.id.asc())
            )
        )
        assert len(rows) == 1
        assert rows[0].status == "Unknown"
        assert rows[0].status_reason == "CancelledDuringHttp"

        # 2. Failure during finalize_payment_reservation_success preserves external_payment_id.
        class _AcceptPaymentClient:
            async def create_domestic_payment(self, **_kwargs: Any) -> ZtlPaymentCreation:
                return ZtlPaymentCreation(
                    payment_id="ztl-live-pay-999",
                    payment_status=ZtlPaymentStatus(
                        status="Unsigned",
                        status_reason=None,
                        status_reason_text=None,
                        timestamp=now,
                    ),
                    ztl_request_id="req-999",
                )

        async def _boom_finalize(*_args: Any, **_kwargs: Any) -> Any:
            raise asyncio.CancelledError

        monkeypatch.setattr(payments, "finalize_payment_reservation_success", _boom_finalize)
        with pytest.raises(asyncio.CancelledError):
            await payments.initiate_payments(
                db,
                company=company,
                items=[line],
                psu=psu,
                connected_account_id=src_acct.id,
                consent_id=consent.id,
                now=now,
                client=_AcceptPaymentClient(),  # type: ignore[arg-type]
            )
        rows = list(
            await db.scalars(
                select(BankPaymentInstruction)
                .where(BankPaymentInstruction.company_id == cid)
                .order_by(BankPaymentInstruction.id.asc())
            )
        )
        assert len(rows) == 2
        assert rows[1].external_payment_id == "ztl-live-pay-999"
        assert rows[1].status == "Unknown"
        assert rows[1].status_reason == "PostAcceptPersistenceError"

        # 3. CancelledError during ZTL create_payroll -> Unknown (CancelledDuringHttp),
        #    and post-accept failure preserves external_payment_id (= payroll_id).
        class _CancelPayrollClient:
            async def create_payroll(self, **_kwargs: Any) -> ZtlPayrollCreation:
                raise asyncio.CancelledError

        recipient = PayrollRecipientInput(
            name="Ola Nordmann",
            account="12345678903",
            amount=Decimal("25000.00"),
            currency="NOK",
            country="NO",
            message="Lønn april",
        )
        with pytest.raises(asyncio.CancelledError):
            await payroll.initiate_payroll(
                db,
                company=company,
                due_date=due,
                recipients=[recipient],
                psu=psu,
                connected_account_id=src_acct.id,
                consent_id=consent.id,
                now=now,
                client=_CancelPayrollClient(),  # type: ignore[arg-type]
            )
        rows = list(
            await db.scalars(
                select(BankPaymentInstruction)
                .where(BankPaymentInstruction.company_id == cid)
                .order_by(BankPaymentInstruction.id.asc())
            )
        )
        assert len(rows) == 3
        assert rows[2].status == "Unknown"
        assert rows[2].status_reason == "CancelledDuringHttp"

        class _AcceptPayrollClient:
            async def create_payroll(self, **_kwargs: Any) -> ZtlPayrollCreation:
                return ZtlPayrollCreation(
                    payroll_id="ztl-live-pr-777",
                    transactions=(),
                    ztl_request_id="req-pr-777",
                )

        monkeypatch.setattr(payroll, "finalize_payroll_reservation_success", _boom_finalize)
        with pytest.raises(asyncio.CancelledError):
            await payroll.initiate_payroll(
                db,
                company=company,
                due_date=due,
                recipients=[recipient],
                psu=psu,
                connected_account_id=src_acct.id,
                consent_id=consent.id,
                now=now,
                client=_AcceptPayrollClient(),  # type: ignore[arg-type]
            )
        rows = list(
            await db.scalars(
                select(BankPaymentInstruction)
                .where(BankPaymentInstruction.company_id == cid)
                .order_by(BankPaymentInstruction.id.asc())
            )
        )
        assert len(rows) == 4
        assert rows[3].external_payment_id == "ztl-live-pr-777"
        assert rows[3].status == "Unknown"
        assert rows[3].status_reason == "PostAcceptPersistenceError"

    in_app(client, _run)


# --- #5: Batch bookings pre-lock Party/FinancialYear ASC before Journal(KJOP) -----------


def test_expenses_spreadsheet_prelocks_parties_and_years_before_first_voucher(
    client: TestClient,
) -> None:
    """Multi-row expense import locks Party ASC & FinancialYear ASC before Journal(KJOP)."""
    cid = int(signed_in_company(client)["id"])

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        acc_2400 = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "2400")
        )
        assert acc_2400 is not None
        supp_a = Party(
            company_id=cid,
            party_type=PartyType.LEVERANDOR,
            party_id="L-EXP-A",
            name="Alpha Leverandør AS",
            balance_account_id=acc_2400.id,
        )
        supp_b = Party(
            company_id=cid,
            party_type=PartyType.LEVERANDOR,
            party_id="L-EXP-B",
            name="Beta Leverandør AS",
            balance_account_id=acc_2400.id,
        )
        db.add_all([supp_a, supp_b])
        await db.commit()

        # Import in reversed supplier order (Beta first, Alpha second) to verify pre-lock.
        csv_bytes = (
            "dato;leverandor;fakturanr;beskrivelse;belop;mva;status\n"
            "2026-03-10;Beta Leverandør AS;INV-B1;Kontor B;500,00;0;ubetalt\n"
            "2026-03-11;Alpha Leverandør AS;INV-A1;Kontor A;600,00;0;ubetalt\n"
        ).encode()

        executed_sql: list[tuple[str, bool]] = []
        orig_scalars = db.scalars
        orig_scalar = db.scalar
        orig_execute = db.execute

        def _rec(stmt: Any) -> None:
            executed_sql.append((str(stmt), getattr(stmt, "_for_update_arg", None) is not None))

        async def _spy_scalars(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            _rec(stmt)
            return await orig_scalars(stmt, *args, **kwargs)

        async def _spy_scalar(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            _rec(stmt)
            return await orig_scalar(stmt, *args, **kwargs)

        async def _spy_execute(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            _rec(stmt)
            return await orig_execute(stmt, *args, **kwargs)

        db.scalars = _spy_scalars  # type: ignore[method-assign, assignment]
        db.scalar = _spy_scalar  # type: ignore[method-assign, assignment]
        db.execute = _spy_execute  # type: ignore[method-assign, assignment]
        try:
            res = await regneark_expenses.import_expenses_spreadsheet(
                db,
                company=company,
                raw_bytes=csv_bytes,
                default_status="ubetalt",
                dry_run=False,
            )
        finally:
            db.scalars = orig_scalars  # type: ignore[method-assign]
            db.scalar = orig_scalar  # type: ignore[method-assign]
            db.execute = orig_execute  # type: ignore[method-assign]

        assert res.registered_unpaid_count == 2
        party_prelock_idx = next(
            i
            for i, (sql, locked) in enumerate(executed_sql)
            if "FROM party" in sql and "ORDER BY party.id ASC" in sql and locked
        )
        journal_lock_idx = next(
            i for i, (sql, locked) in enumerate(executed_sql) if "FROM journal" in sql and locked
        )
        assert party_prelock_idx < journal_lock_idx

    in_app(client, _run)


def test_autopost_batch_prelocks_canonical_order_and_keeps_r2_outside_locks() -> None:
    """run_autopost_batch pre-uploads R2 outside locks and locks EHF -> Mail -> Party -> FY."""
    src = inspect.getsource(autopost_posting.run_autopost_batch)
    ehf_src = inspect.getsource(autopost_posting._post_evaluated_ehf)
    mail_src = inspect.getsource(autopost_posting._post_evaluated_mail)
    assert "release_db_before_io" in src
    assert "prepare_incoming_ehf_attachments" in src
    assert "bilag_service.prepare_attachment" in src
    assert "cleanup_orphan_blobs" in src
    assert src.index("PeppolIncomingDocument.id.asc()") < src.index("IncomingMailDocument.id.asc()")
    assert src.index("IncomingMailDocument.id.asc()") < src.index("Party.id.asc()")
    assert src.index("Party.id.asc()") < src.index("FinancialYear.year.asc()")
    assert "storage.load" not in mail_src
    assert "attach_document" not in mail_src
    assert "attach_incoming_ehf_documents" not in ehf_src


# --- #8: Peppol record_delivery FAILED guard --------------------------------------------


def test_peppol_record_delivery_never_downgrades_failed_or_collides_with_live(
    client: TestClient,
) -> None:
    """FAILED never reverts to PENDING, and FAILED -> DELIVERED skips if a live row exists."""
    cid = int(signed_in_company(client)["id"])
    doc_id = int(create_draft(client, cid)["id"])
    issue(client, cid, doc_id)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        doc = await db.get(SalesDocument, doc_id)
        assert company is not None and doc is not None

        tx1 = await peppol_service.record_transmission(
            db,
            company=company,
            document=doc,
            remote_document_id="ademico-w13-failed-1",
            recipient="0192:987654321",
            status=TransmissionStatus.FAILED,
            failure_category="transport",
            failure_message="initial failure",
        )
        # 1. FAILED -> PENDING must be ignored.
        await peppol_service.record_delivery(
            db,
            tx1,
            status=TransmissionStatus.PENDING,
            failure_category=None,
            failure_message=None,
        )
        assert tx1.status == TransmissionStatus.FAILED
        assert tx1.failure_category == "transport"

        # 2. Retry creates live Transmission #2 (PENDING). Promoting tx1 FAILED -> DELIVERED
        #    must be skipped so uq_peppol_transmission_live is never violated.
        tx2 = await peppol_service.record_transmission(
            db,
            company=company,
            document=doc,
            remote_document_id="ademico-w13-live-2",
            recipient="0192:987654321",
            status=TransmissionStatus.PENDING,
            failure_category=None,
            failure_message=None,
        )
        await peppol_service.record_delivery(
            db,
            tx1,
            status=TransmissionStatus.DELIVERED,
            failure_category=None,
            failure_message=None,
        )
        assert tx1.status == TransmissionStatus.FAILED

        # 3. Once tx2 is also FAILED, a late DELIVERED confirmation on tx1 is safe and allowed.
        tx2.status = TransmissionStatus.FAILED
        await db.flush()
        await peppol_service.record_delivery(
            db,
            tx1,
            status=TransmissionStatus.DELIVERED,
            failure_category=None,
            failure_message=None,
        )
        assert tx1.status == TransmissionStatus.DELIVERED  # type: ignore[comparison-overlap]

    in_app(client, _run)


# --- #9: fetch_skattekort_from_skatteetaten post-HTTP lock + populate_existing ----------


def test_fetch_skattekort_reloads_and_locks_employee_after_http(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent tax-card insert during Skatteetaten HTTP updates without IntegrityError."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    cid = int(signed_in_company(client)["id"])

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        emp = await lonn_employees.create_employee(
            db,
            company=company,
            full_name="Kari Skattekort",
            fnr="01018510002",
        )
        await db.commit()

        class _FakeTokenProvider:
            async def get_access_token(self, *_args: Any, **_kwargs: Any) -> str:
                return "fake-token"

        async def _fake_approved(*_args: Any, **_kwargs: Any) -> SimpleNamespace:
            return SimpleNamespace(external_ref="sysuser-ref-1")

        async def _fake_fetch(*_args: Any, **_kwargs: Any) -> list[Any]:
            # Simulate concurrent manual tax-card insert for (emp.id, 2026) while HTTP runs.
            async with _other_session(client) as other_db:
                now_ts = datetime.now(UTC)
                other_db.add(
                    EmployeeTaxCard(
                        company_id=cid,
                        employee_id=emp.id,
                        year=2026,
                        skattekort_type=SkattekortType.PROSENTKORT.value,
                        skattekort_prosent=Decimal("30.00"),
                        skattekort_frikort_brukt=Decimal("0.00"),
                        skattekort_source="manuell",
                        created_at=now_ts,
                        updated_at=now_ts,
                    )
                )
            return [
                SimpleNamespace(
                    deliverable=True,
                    resultat="skattekort",
                    fnr="01018510002",
                    year=2026,
                    skattekort_type=SkattekortType.TABELLKORT,
                    tabellnummer="8050",
                    prosent=Decimal("35.00"),
                    frikort_belop=None,
                    identifikator="ske-card-2026",
                )
            ]

        monkeypatch.setattr(lonn_service, "is_skattekort_available", lambda _cfg=None: True)
        monkeypatch.setattr(lonn_service, "get_token_provider", _FakeTokenProvider)
        monkeypatch.setattr(lonn_tax_cards, "is_skattekort_available", lambda _cfg=None: True)
        monkeypatch.setattr(lonn_tax_cards, "get_token_provider", _FakeTokenProvider)
        monkeypatch.setattr(systemuser_service, "approved_for_resource", _fake_approved)
        monkeypatch.setattr(ske_skattekort, "fetch_skattekort_for_employees", _fake_fetch)

        emps, count = await lonn_tax_cards.fetch_skattekort_from_skatteetaten(
            db, company=company, year=2026
        )
        assert count == 1
        assert len(emps) == 1
        card = next(c for c in emps[0].tax_cards if c.year == 2026)
        assert card.skattekort_type == SkattekortType.TABELLKORT.value
        assert card.skattekort_tabell == "8050"
        assert card.skattekort_source == "skatteetaten"

    try:
        in_app(client, _run)
    finally:
        get_settings.cache_clear()


# --- #10: _load_travel_claims_for_payroll populate_existing=True ------------------------


def test_load_travel_claims_for_payroll_uses_populate_existing(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_load_travel_claims_for_payroll refreshes cached TravelClaim rows from committed state."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    cid = int(signed_in_company(client)["id"])

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        emp = await lonn_employees.create_employee(
            db, company=company, full_name="Reise Ansatt", fnr="01018510193"
        )
        claim = TravelClaim(
            company_id=cid,
            employee_id=emp.id,
            claim_number=1,
            claim_type=ClaimType.REISEREGNING.value,
            claimant_name="Reise Ansatt",
            title="Kundebesøk Bergen",
            departure_at=datetime(2026, 3, 1, 8, 0, tzinfo=UTC),
            return_at=datetime(2026, 3, 2, 18, 0, tzinfo=UTC),
            tax_free_amount=Decimal("1000.00"),
            taxable_amount=Decimal("0.00"),
            total_amount=Decimal("1000.00"),
            status=ClaimStatus.GODKJENT.value,
        )
        db.add(claim)
        await db.commit()

        # Cache claim in session identity map with status=godkjent.
        cached = await db.get(TravelClaim, claim.id)
        assert cached is not None and cached.status == ClaimStatus.GODKJENT.value

        # Another session marks the claim utbetalt concurrently.
        async with _other_session(client) as other_db:
            await other_db.execute(
                update(TravelClaim)
                .where(TravelClaim.id == claim.id)
                .values(status=ClaimStatus.UTBETALT.value)
            )

        # _load_travel_claims_for_payroll must observe fresh status=utbetalt and refuse it.
        from myntos.domain.lonn.errors import PayrollRunConflictError

        with pytest.raises(PayrollRunConflictError):
            await lonn_voucher_plan._load_travel_claims_for_payroll(
                db, company=company, travel_claim_ids=[claim.id], employees=[emp]
            )

    try:
        in_app(client, _run)
    finally:
        get_settings.cache_clear()


# --- #11: firmakort post-FX-HTTP lock + re-dedup & unmatch_transaction lock -------------


def test_firmakort_import_rechecks_duplicates_and_card_after_fx_http(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent duplicate import or card delete during FX HTTP stays idempotent / 404."""
    cid = int(signed_in_company(client)["id"])

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        card_view = await firmakort_cards.create_card(
            db,
            company=company,
            card_name="Reisekort",
            last_four="4242",
            issuer=CardIssuer.EUROCARD,
            holder_name="Kari Kort",
        )
        card_id = card_view.id
        await db.commit()

        csv_bytes = b"Dato;Sted;Belop;Valuta\n2026-03-10;Figma;100,00;EUR\n"
        parsed = firmakort_parsers.parse_card_csv(csv_bytes)
        dedup_hash = parsed.rows[0].dedup_hash

        # 1. Concurrent duplicate insert during FX HTTP skips idempotently (no IntegrityError).
        async def _fx_insert_dup(currency: str, *, on: date) -> norgesbank.Rate:
            assert not db.in_transaction()
            async with _other_session(client) as other_db:
                other_db.add(
                    CardTransaction(
                        company_id=cid,
                        card_id=card_id,
                        tx_date=date(2026, 3, 10),
                        merchant="Figma",
                        description="Figma",
                        amount=Decimal("1150.00"),
                        currency="EUR",
                        foreign_amount=Decimal("100.00"),
                        dedup_hash=dedup_hash,
                        status=CardTxStatus.UAVSTEMT.value,
                        receipt_missing=True,
                    )
                )
            return norgesbank.Rate(
                currency_code=currency,
                quoted_on=on,
                kroner_per_unit=Decimal("11.50"),
            )

        monkeypatch.setattr(norgesbank, "rate_for", _fx_insert_dup)
        res = await firmakort_tx.import_csv(db, company=company, card_id=card_id, content=csv_bytes)
        assert res.imported_count == 0
        assert res.skipped_duplicates == 1

        # 2. Concurrent card deletion during FX HTTP -> 404 CorporateCardNotFoundError.
        card2 = await firmakort_cards.create_card(
            db,
            company=company,
            card_name="Midlertidig kort",
            last_four="9999",
            issuer=CardIssuer.EUROCARD,
            holder_name="Kari Kort",
        )
        await db.commit()

        async def _fx_delete_card(currency: str, *, on: date) -> norgesbank.Rate:
            async with _other_session(client) as other_db:
                row = await other_db.get(CorporateCard, card2.id)
                if row is not None:
                    await other_db.delete(row)
            return norgesbank.Rate(
                currency_code=currency,
                quoted_on=on,
                kroner_per_unit=Decimal("11.50"),
            )

        monkeypatch.setattr(norgesbank, "rate_for", _fx_delete_card)
        with pytest.raises(CorporateCardNotFoundError):
            await firmakort_tx.import_csv(db, company=company, card_id=card2.id, content=csv_bytes)

        # 3. unmatch_transaction acquires FOR UPDATE via get_transaction_row(..., for_update=True).
        assert "for_update=True" in inspect.getsource(firmakort_tx.unmatch_transaction)

    in_app(client, _run)


# --- #18: consents.refresh_consent_status rollback + reload -----------------------------


def test_refresh_consent_status_rolls_back_and_reloads_on_accounts_failure(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Best-effort refresh_consent_accounts DB error rolls back & reloads consent cleanly."""
    cid = int(signed_in_company(client)["id"])

    async def _run(db: AsyncSession) -> None:
        company, consent, _, _ = await _seed_ztl_context(db, cid, suffix="CONS")
        consent.status = "venter"
        consent.provider_status = "RECEIVED"
        await db.commit()

        class _ValidConsentClient:
            async def get_consent(self, **_kwargs: Any) -> ZtlConsentResponse:
                return ZtlConsentResponse(
                    consent_id=consent.external_consent_id or "c-1",
                    status="VALID",
                    valid_until=datetime.now(UTC) + timedelta(days=90),
                    sca=None,
                    ztl_request_id="req-cons-1",
                )

        async def _broken_refresh(
            session: AsyncSession, **_kwargs: Any
        ) -> list[BankConnectedAccount]:
            # Leave session dirty/mid-transaction and fail.
            session.add(
                BankConsent(
                    company_id=cid,
                    provider="ztl",
                    external_consent_id="dirty-aborted",
                    bic="DNBANOKK",
                    bank_name="DNB",
                    usage="BUSINESS",
                    provider_status="ERR",
                    status="feilet",
                    valid_days=90,
                )
            )
            raise RuntimeError("simulated DB failure during refresh_consent_accounts")

        monkeypatch.setattr(consents, "refresh_consent_accounts", _broken_refresh)
        refreshed, health, _ = await consents.refresh_consent_status(
            db,
            company=company,
            consent_id=consent.id,
            psu=PsuContext(ip_address="198.51.100.11", user_agent="pytest"),
            client=_ValidConsentClient(),  # type: ignore[arg-type]
        )
        assert refreshed.id == consent.id
        assert refreshed.status == "aktiv"
        assert health is not None
        # Uncommitted dirty row from _broken_refresh was rolled back cleanly.
        dirty = await db.scalar(
            select(BankConsent).where(BankConsent.external_consent_id == "dirty-aborted")
        )
        assert dirty is None

    in_app(client, _run)


# --- #19: anlegg.register.list_assets(populate_existing=True) & post_monthly ------------


def test_anlegg_post_monthly_reloads_cached_assets_with_populate_existing(
    client: TestClient,
) -> None:
    """post_monthly(asset_ids=None) passes populate_existing=True to list_assets."""
    cid = int(signed_in_company(client)["id"])

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        acc_12xx = await db.scalar(
            select(Account)
            .where(Account.company_id == cid, Account.account_number.like("12%"))
            .order_by(Account.account_number.asc())
            .limit(1)
        )
        assert acc_12xx is not None
        asset = await anlegg_register.create_asset(
            db,
            company=company,
            data=anlegg_register.AssetInput(
                description="Bærbar PC",
                saldogruppe="d",
                account_number=acc_12xx.account_number,
                acquired_on=date(2026, 1, 1),
                cost=Decimal("24000.00"),
                accounting_depreciation_method="linear_monthly",
                useful_life_months=24,
                residual_value=Decimal("0.00"),
            ),
        )
        await db.commit()

        # Cache asset in identity map with useful_life_months=24 (1000 kr/mnd).
        cached = await anlegg_register.list_assets(db, company=company)
        assert cached[0].useful_life_months == 24

        # Another session changes useful_life_months -> 12 (2000 kr/mnd).
        async with _other_session(client) as other_db:
            await other_db.execute(
                update(FixedAsset).where(FixedAsset.id == asset.id).values(useful_life_months=12)
            )

        # list_assets(populate_existing=True) & post_monthly must observe 12 months -> 2000 kr!
        fresh = await anlegg_register.list_assets(db, company=company, populate_existing=True)
        assert fresh[0].useful_life_months == 12

        posted = await regnskapsmessig.post_monthly(
            db, company=company, year=2026, month=1, asset_ids=None
        )
        assert posted.total == Decimal("2000.00")

    in_app(client, _run)


# --- #12 (+ #380): Lock-free I/O & rollback-before-orphan-delete sweep ------------------


def test_lonn_post_payroll_run_releases_locks_before_payslip_r2_and_cleans_orphans(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """post_payroll_run commits voucher before R2 uploads and cleans orphans on save error."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    cid = int(signed_in_company(client)["id"])

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        emp = await lonn_employees.create_employee(
            db, company=company, full_name="Lønn Test", fnr="01018510274"
        )
        await lonn_employees.create_employment(
            db,
            company=company,
            employee_id=emp.id,
            start_date=date(2026, 1, 1),
            fte_percent=Decimal("100.00"),
            monthly_salary=Decimal("40000.00"),
        )
        await db.commit()
        db.expire_all()
        company = await db.get(Company, cid)
        assert company is not None
        run = await lonn_drafts.create_payroll_run_draft(
            db,
            company=company,
            year=2026,
            month=3,
            payday=date(2026, 3, 25),
            user_id=None,
        )
        await db.commit()
        company = await db.get(Company, cid)
        assert company is not None

        class _CheckingStorage(_MemoryStorage):
            def __init__(self) -> None:
                super().__init__()
                self.lock_states: list[bool] = []
                self.tx_states: list[bool] = []

            async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
                self.lock_states.append(has_active_tx_locks(db))
                self.tx_states.append(db.in_transaction())
                return await super().save(
                    content=content, filename=filename, content_type=content_type
                )

        storage = _CheckingStorage()
        posted = await lonn_posting.post_payroll_run(
            db, storage, company=company, payroll_run_id=run.id, user_id=None
        )
        assert posted.status == "bokfort"
        assert storage.lock_states == [False]
        assert storage.tx_states == [False]
        assert posted.lines[0].payslip_storage_key is not None

        # Second run: R2 fails after voucher commits -> orphan cleaned, voucher stays posted,
        # and on-demand get_payslip_pdf still succeeds cleanly.
        run2 = await lonn_drafts.create_payroll_run_draft(
            db,
            company=company,
            year=2026,
            month=4,
            payday=date(2026, 4, 25),
            user_id=None,
        )
        await db.commit()

        class _FailingStorage(_MemoryStorage):
            async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
                raise RuntimeError("simulated R2 outage")

        fail_storage = _FailingStorage()
        posted2 = await lonn_posting.post_payroll_run(
            db, fail_storage, company=company, payroll_run_id=run2.id, user_id=None
        )
        assert posted2.status == "bokfort"
        assert posted2.lines[0].payslip_storage_key is None
        pdf_bytes, fname = await lonn_posting.get_payslip_pdf(
            db,
            fail_storage,
            company=company,
            payroll_run_id=posted2.id,
            payroll_line_id=posted2.lines[0].id,
        )
        assert pdf_bytes.startswith(b"%PDF-")
        assert fname.endswith(".pdf")

    try:
        in_app(client, _run)
    finally:
        get_settings.cache_clear()


def test_upload_extra_attachment_saves_outside_locks_and_rolls_back_before_delete(
    client: TestClient,
) -> None:
    """upload_extra_attachment runs storage.save unlocked and rolls back before orphan delete."""
    cid = int(signed_in_company(client)["id"])
    doc_id = int(create_draft(client, cid)["id"])

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None

        events: list[str] = []

        class _SpyStorage(_MemoryStorage):
            async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
                assert not has_active_tx_locks(db)
                assert not db.in_transaction()
                events.append("save_unlocked")
                return await super().save(
                    content=content, filename=filename, content_type=content_type
                )

            async def delete(self, key: str) -> None:
                assert not db.in_transaction()
                events.append("delete_after_rollback")
                await super().delete(key)

        storage = _SpyStorage()
        att = await portal_attachments.upload_extra_attachment(
            db,
            storage,
            company=company,
            document_pk=doc_id,
            filename="vedlegg.pdf",
            content=_MINIMAL_PDF,
        )
        await db.commit()
        assert att.storage_key
        assert events == ["save_unlocked"]

        # Simulate concurrent cap hit between preflight and locked register:
        # blob is deleted strictly after rollback (zero open DB tx).
        events.clear()

        class _RaceCapStorage(_SpyStorage):
            async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
                key = await super().save(
                    content=content, filename=filename, content_type=content_type
                )
                async with _other_session(client) as other_db:
                    other_company = await other_db.get(Company, cid)
                    assert other_company is not None
                    for i in range(9):
                        await portal_attachments.upload_extra_attachment(
                            other_db,
                            _MemoryStorage(),
                            company=other_company,
                            document_pk=doc_id,
                            filename=f"fill-{i}.pdf",
                            content=_MINIMAL_PDF,
                        )
                return key

        race_storage = _RaceCapStorage()
        with pytest.raises(InvalidInvoiceAttachmentError):
            await portal_attachments.upload_extra_attachment(
                db,
                race_storage,
                company=company,
                document_pk=doc_id,
                filename="overflow.pdf",
                content=_MINIMAL_PDF,
            )
        assert events == ["save_unlocked", "delete_after_rollback"]

    in_app(client, _run)


def test_parter_warnings_and_faktura_portal_release_db_before_external_io(
    client: TestClient,
) -> None:
    """parter.warnings, merged_pdf, portal, workflow_payments, a07, revaluation release DB."""
    cid = int(signed_in_company(client)["id"])
    doc_id = int(create_draft(client, cid)["id"])
    issue(client, cid, doc_id)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        acc_1500 = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "1500")
        )
        assert acc_1500 is not None
        party = Party(
            company_id=cid,
            party_type=PartyType.KUNDE,
            party_id="K-W13-BRREG",
            name="Brreg Test AS",
            orgnr="984851006",
            balance_account_id=acc_1500.id,
        )
        db.add(party)
        await db.commit()

        seen_tx_during_brreg: list[bool] = []

        async def _fake_lookup(orgnr: str) -> RegisteredUnit:
            seen_tx_during_brreg.append(db.in_transaction())
            return RegisteredUnit(
                orgnr=orgnr,
                name="Brreg Test AS",
                organisation_form="AS",
                organisation_form_description="Aksjeselskap",
                address_line="Storgata 1",
                postal_code="0150",
                city="Oslo",
                registered_in_vat_register=True,
                registered_in_foretaksregisteret=True,
                bankrupt=False,
                under_liquidation=False,
                under_forced_liquidation=False,
            )

        await parter_warnings.check_party(
            db, company=company, party_pk=party.id, lookup_fn=_fake_lookup
        )
        await parter_warnings.check_parties_batch(
            db, company=company, party_ids=[party.id], lookup_fn=_fake_lookup
        )
        assert seen_tx_during_brreg == [False, False]

        # Public portal PDF & merged PDF release DB before storage.load / load_logo.
        storage = get_document_storage()
        _, raw_token, _ = await portal.create_share_link(
            db,
            company=company,
            document_kind=ShareDocumentKind.FAKTURA,
            sales_document_id=doc_id,
        )
        await db.commit()

        tx_during_load: list[bool] = []

        class _PortalSpyStorage(_MemoryStorage):
            async def load(self, key: str) -> bytes:
                tx_during_load.append(db.in_transaction())
                return await super().load(key)

        spy_storage = _PortalSpyStorage()
        pdf_bytes, _ = await portal.get_public_document_pdf(db, spy_storage, raw_token)
        assert pdf_bytes.startswith(b"%PDF-")

        att = await portal_attachments.upload_extra_attachment(
            db,
            spy_storage,
            company=company,
            document_pk=doc_id,
            filename="public-att.pdf",
            content=_MINIMAL_PDF,
        )
        await db.commit()
        data, _, _ = await portal.get_public_extra_attachment(db, spy_storage, raw_token, att.id)
        assert data == _MINIMAL_PDF
        assert tx_during_load == [False]

        doc = await db.get(SalesDocument, doc_id)
        assert doc is not None
        _ = storage
        merged = await merged_pdf.build_merged_invoice_pdf(
            db, spy_storage, company=company, document=doc
        )
        assert merged.pdf_bytes.startswith(b"%PDF-")
        assert tx_during_load == [False, False]

    in_app(client, _run)


def test_wave13_domain_lock_free_and_orphan_cleanup_invariants() -> None:
    """All Wave 13 #12 domain targets release DB before I/O and clean orphans after rollback."""
    assert "release_db_before_io" in inspect.getsource(
        workflow_payments.initiate_mva_filing_payment
    )
    assert "release_db_before_io" in inspect.getsource(a07_import.import_a07_from_file)
    assert "release_db_before_io" in inspect.getsource(leverandor_revaluation._plan_fx_revaluation)
    assert "cleanup_orphan_blobs" in inspect.getsource(
        bank_booking.create_entry_from_line_with_attachments
    )
    assert "cleanup_orphan_blobs" in inspect.getsource(bank_booking.book_incoming_mail_from_line)
    assert "cleanup_orphan_blobs" in inspect.getsource(bank_booking.book_incoming_ehf_from_line)
    assert "cleanup_orphan_blobs" in inspect.getsource(mottak_ingest.ingest_inbound_email)
    assert "cleanup_orphan_blobs" in inspect.getsource(mottak_ingest.upload_mail_documents)
    assert "cleanup_orphan_blobs" in inspect.getsource(mottak_service.book_mail_document)
    assert "cleanup_orphan_blobs" in inspect.getsource(incoming_service.book_incoming)
    assert "cleanup_orphan_blobs" in inspect.getsource(timer_billing.bill_project_to_draft)
    assert "cleanup_orphan_blobs" in inspect.getsource(reminders_service.create_reminder)
    assert "cleanup_orphan_blobs" in inspect.getsource(faktura_redate.change_issue_date)
    assert "db.rollback()" in inspect.getsource(bilag_service.cleanup_orphan_blobs)


# --- #22 & #24: Dead constant / private re-exports removed & helpers consolidated -------


def test_wave13_dead_code_removed_and_helpers_consolidated() -> None:
    """Removed dead symbols are absent and consolidated helpers share one canonical definition."""
    assert not hasattr(report_pdf, "_ORE")
    assert not hasattr(frister_service, "_register_year")
    assert not hasattr(nav_sync, "_map_nav_status_to_draft_status")
    assert not hasattr(ztl_sync, "_write_secret_file")
    assert mva_service.termin_of_filing is mva_payments.termin_of_filing
    assert saft_compare.__dict__["_day"] is saft_common.format_day_nb
    assert saft_ordering.__dict__["_day"] is saft_common.format_day_nb
    assert saft_planner.__dict__["_day"] is saft_common.format_day_nb
