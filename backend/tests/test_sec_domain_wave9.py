"""Wave 9 domain security, concurrency, lock-ordering, post-commit I/O, and cleanup tests.

Covers all 12 Wave 9 domain-core tasks (#1-#5, #9, #11-#17, #28, #33, #34, #39 + zero-tail
ORM populate_existing=True sweep) from Audit #8 (#271 / #272).
"""

from __future__ import annotations

import ast
import inspect
import json
import pathlib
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
from myntos.aarsregnskap import service as aar_service
from myntos.aarsregnskap.models import AarsregnskapDraft
from myntos.amelding import service as amelding_service
from myntos.api.deps import get_document_storage
from myntos.core import clock as core_clock
from myntos.core import doc_mail
from myntos.core.error_messages_en import translate_error_detail
from myntos.db.session import get_session
from myntos.db.session import release_db_before_io as orig_release_db
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.anlegg import regnskapsmessig as anlegg_regn
from myntos.domain.avstemming import skatt_booking
from myntos.domain.avstemming.service import types as avstemming_types
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentFeeAgreement,
    BankPaymentInstruction,
)
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.faktura import portal_delivery
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.compliance import Violation
from myntos.domain.faktura.errors import InvoiceNotCompliantError, ReminderNotAllowedError
from myntos.domain.faktura.mass import _auto_purring_sweeper, auto_purring
from myntos.domain.faktura.models import (
    DocumentYearSeries,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringInvoice,
    RecurringRunTrigger,
    ReminderKind,
    SalesDocument,
)
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
    InvoiceExtraAttachment,
)
from myntos.domain.faktura.recurring import runner as recurring_runner
from myntos.domain.faktura.reminders import service as reminder_service
from myntos.domain.faktura.service import drafts as faktura_drafts
from myntos.domain.faktura.service import issuing as faktura_issuing
from myntos.domain.faktura.service import numbering as faktura_numbering
from myntos.domain.faktura.service import redate as faktura_redate
from myntos.domain.faktura.service import validation as faktura_validation
from myntos.domain.firmakort import parsers as firmakort_parsers
from myntos.domain.firmakort.service import _common as firmakort_common
from myntos.domain.fravaer import _nav_inntektsmelding, nav_sync
from myntos.domain.fravaer.models import (
    InntektsmeldingDraft,
    InntektsmeldingStatus,
    InntektsmeldingYtelse,
)
from myntos.domain.fravaer.service import _common as fravaer_common
from myntos.domain.identity import erasure, pitr_ledger
from myntos.domain.identity.models import User
from myntos.domain.ledger import kontoplan, period_locks, report_csv, report_pdf
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import InvalidPeriodMonthError
from myntos.domain.ledger.models import Account, Company, CompanyBankAccount, Party, PartyType
from myntos.domain.leverandor import credit_note_offset
from myntos.domain.leverandor import revaluation as leverandor_revaluation
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor import settlements as leverandor_settlements
from myntos.domain.lonn.models import Employee
from myntos.domain.lonn.service import _common as lonn_common
from myntos.domain.mottak import spam as mottak_spam
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.mva import etterfakturering
from myntos.domain.mva import service as mva_service
from myntos.domain.notifications import deadlines as notification_deadlines
from myntos.domain.notifications import psd2_planned_payments, psd2_unpaid
from myntos.domain.oppgjor import common as oppgjor_common
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.models import (
    PeppolRegistration,
    PeppolTransmission,
    TransmissionStatus,
)
from myntos.domain.reise import autopass as reise_autopass
from myntos.domain.reise.service import _common as reise_common
from myntos.domain.skatt_ekstra.regneark_import import sales_invoices as spreadsheet_sales
from myntos.domain.timer.timelister import periods as timelister_periods
from myntos.integrations import norgesbank, open_banking
from myntos.integrations.nav import sykepenger as nav_syk
from myntos.integrations.ztl.types import (
    PsuContext,
    ZtlCancellationResult,
    ZtlPaymentCreation,
    ZtlPaymentStatus,
)
from myntos.integrations.ztl_service import approvals as ztl_approvals
from myntos.integrations.ztl_service import gating as ztl_gating
from myntos.integrations.ztl_service import payments as ztl_payments
from myntos.skattemelding import grunnlag_store
from myntos.skattemelding import service as skattemelding_service
from myntos.skattemelding.models import SkattemeldingGrunnlag
from myntos.storage.base import ObjectNotFoundError
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_kontoplan import in_app


async def _seed_ztl_consent_and_account(db: AsyncSession, cid: int) -> tuple[int, int]:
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
        external_consent_id=f"cons-w9-{cid}",
        bic="DNBANOKKXXX",
    )
    db.add(consent)
    await db.flush()
    acct = BankConnectedAccount(
        company_id=cid,
        consent_id=consent.id,
        company_bank_account_id=ba.id,
        provider="ztl",
        external_account_id=f"acct-w9-{cid}",
        bban="12345678903",
        currency="NOK",
    )
    db.add(acct)
    await db.flush()
    return consent.id, acct.id


async def _seed_customer(db: AsyncSession, cid: int) -> int:
    acc_1500 = await db.scalar(
        select(Account).where(Account.company_id == cid, Account.account_number == "1500")
    )
    assert acc_1500 is not None
    party = Party(
        company_id=cid,
        party_type=PartyType.KUNDE,
        party_id="K-W9-1",
        name="Kunde AS",
        address_line="Kundegata 2",
        postal_code="0155",
        city="Oslo",
        email="customer@example.no",
        balance_account_id=acc_1500.id,
    )
    db.add(party)
    await db.flush()
    return party.id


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


# --- #1: Non-NOK FX pre-fetch outside lock/savepoint ---------------------------------


def test_recurring_auto_send_prefetches_fx_outside_lock(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Foreign-currency auto_send recurring templates pre-fetch FX before locking."""
    cid = int(signed_in_company(client)["id"])
    storage = get_document_storage()

    release_calls: list[bool] = []
    fetch_calls: list[tuple[str, date]] = []
    issue_prefetched: list[norgesbank.Rate | None] = []

    async def _spy_release(db: AsyncSession) -> bool:
        release_calls.append(db.in_nested_transaction())
        return bool(await orig_release_db(db))

    async def _fake_rate_for(currency_code: str, *, on: date) -> norgesbank.Rate:
        fetch_calls.append((currency_code, on))
        return norgesbank.Rate(
            currency_code=currency_code,
            quoted_on=on,
            kroner_per_unit=Decimal("11.5000"),
        )

    orig_issue = faktura_service.issue

    async def _spy_issue(*args: Any, **kwargs: Any) -> Any:
        issue_prefetched.append(kwargs.get("prefetched_fx"))
        return await orig_issue(*args, **kwargs)

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-relay.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda _m, _c: {})
    monkeypatch.setattr(faktura_validation, "release_db_before_io", _spy_release)
    monkeypatch.setattr(norgesbank, "rate_for", _fake_rate_for)
    monkeypatch.setattr(faktura_service, "issue", _spy_issue)

    async def _seed(db: AsyncSession) -> int:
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
        await db.flush()
        party_id = await _seed_customer(db, cid)
        tmpl = RecurringInvoice(
            company_id=cid,
            party_id=party_id,
            title="EUR Retainer",
            interval=RecurringInterval.MAANEDLIG.value,
            next_issue_date=date.today(),
            payment_terms_days=14,
            currency_code="EUR",
            language="nb",
            automation_mode=RecurringAutomationMode.AUTO_SEND.value,
            delivery_channel=RecurringDeliveryChannel.EPOST.value,
            active=True,
            lines_json=json.dumps(
                [
                    {
                        "description": "Consulting",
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

    async def _execute(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        res = await recurring_runner.execute_template(
            db,
            storage,
            company=company,
            recurring_id=tmpl_id,
            trigger=RecurringRunTrigger.MANUELL,
            commit_before_delivery=False,
        )
        assert res.document.is_issued
        assert res.document.currency_code == "EUR"
        assert res.document.exchange_rate == Decimal("11.5000")

    in_app(client, _execute)

    assert len(fetch_calls) == 1
    assert fetch_calls[0][0] == "EUR"
    assert len(issue_prefetched) == 1
    assert issue_prefetched[0] is not None
    assert issue_prefetched[0].kroner_per_unit == Decimal("11.5000")
    assert len(release_calls) <= 1
    assert all(nested is False for nested in release_calls)


def test_regneark_sales_import_foreign_utstedt_rolls_back_savepoint_cleanly(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Failed foreign-currency mode='utstedt' row rolls back cleanly with zero orphan drafts."""
    cid = int(signed_in_company(client)["id"])
    storage = get_document_storage()

    seen_prefetched: list[bool] = []
    release_inside_nested: list[bool] = []

    async def _spy_release(db: AsyncSession) -> bool:
        release_inside_nested.append(db.in_nested_transaction())
        return bool(await orig_release_db(db))

    async def _fake_fetch(currency_code: str, *, on: date) -> norgesbank.Rate:
        return norgesbank.Rate(
            currency_code=currency_code,
            quoted_on=on,
            kroner_per_unit=Decimal("11.2500"),
        )

    async def _fail_issue(*args: Any, **kwargs: Any) -> Any:
        seen_prefetched.append(kwargs.get("prefetched_fx") is not None)
        raise InvoiceNotCompliantError(
            [Violation(rule="test", field="test", message="tvungen feil for savepoint-test")]
        )

    monkeypatch.setattr(faktura_validation, "release_db_before_io", _spy_release)
    monkeypatch.setattr(norgesbank, "rate_for", _fake_fetch)
    monkeypatch.setattr(faktura_service, "issue", _fail_issue)

    csv_bytes = (
        b"Fakturanr;Kunde;Fakturadato;Forfallsdato;Valuta;Beskrivelse;Antall;Enhetspris;MVA\n"
        b"EXT-1;Foreign Co;2026-03-10;2026-03-24;EUR;License;1;100,00;0\n"
    )

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        result = await spreadsheet_sales.import_sales_invoices_spreadsheet(
            db,
            storage,
            company=company,
            raw_bytes=csv_bytes,
            mode="utstedt",
            dry_run=False,
        )
        assert result.error_count == 1
        assert result.issued_count == 0
        drafts = list(
            await db.scalars(select(SalesDocument).where(SalesDocument.company_id == cid))
        )
        assert drafts == []
        foreign_party = await db.scalar(
            select(Party).where(Party.company_id == cid, Party.name == "Foreign Co")
        )
        assert foreign_party is None

    in_app(client, _run)
    assert seen_prefetched == [True]
    assert all(nested is False for nested in release_inside_nested)


def test_prefetch_norgesbank_rate_skips_release_inside_savepoint(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inside a savepoint, prefetch_norgesbank_rate refuses release and skips FX HTTP."""
    fetch_called = False

    async def _forbid_fetch(currency_code: str, *, on: date) -> norgesbank.Rate:
        nonlocal fetch_called
        fetch_called = True
        return norgesbank.Rate(
            currency_code=currency_code, quoted_on=on, kroner_per_unit=Decimal("10.50")
        )

    monkeypatch.setattr(norgesbank, "rate_for", _forbid_fetch)

    async def _run(db: AsyncSession) -> None:
        async with db.begin_nested():
            rate = await faktura_validation.prefetch_norgesbank_rate(
                db, currency_code="EUR", on=date(2026, 3, 10)
            )
            assert rate is None
            assert db.in_nested_transaction()

    in_app(client, _run)
    assert fetch_called is False


# --- #2: Canonical FinancialYear -> DocumentSeries lock order ------------------------


def test_credit_note_locks_financial_year_before_document_number(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """credit_note must acquire FinancialYear FOR SHARE before DocumentSeries FOR UPDATE."""
    cid = int(signed_in_company(client)["id"])
    doc_id = int(create_draft(client, cid)["id"])
    issue(client, cid, doc_id)
    storage = get_document_storage()

    order: list[str] = []
    orig_ensure_fy = ledger_service.ensure_financial_year
    orig_next_no = faktura_numbering._next_document_number

    async def _spy_ensure_fy(*args: Any, **kwargs: Any) -> Any:
        order.append("ensure_financial_year")
        return await orig_ensure_fy(*args, **kwargs)

    async def _spy_next_no(*args: Any, **kwargs: Any) -> str:
        order.append("next_document_number")
        return await orig_next_no(*args, **kwargs)

    monkeypatch.setattr(ledger_service, "ensure_financial_year", _spy_ensure_fy)
    monkeypatch.setattr(faktura_issuing, "_next_document_number", _spy_next_no)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        await faktura_issuing.credit_note(
            db,
            storage,
            company=company,
            document_pk=doc_id,
            note="Test lock order",
            today=date.today(),
        )

    in_app(client, _run)
    assert "ensure_financial_year" in order
    assert "next_document_number" in order
    assert order.index("ensure_financial_year") < order.index("next_document_number")


def test_redate_and_etterfakturering_prelock_transfer_year_ascending() -> None:
    """Both change_issue_date and execute_etterfaktura pre-lock all touched years ascending."""
    redate_src = inspect.getsource(faktura_redate.change_issue_date)
    ef_src = inspect.getsource(etterfakturering.execute_etterfaktura)
    for label, src in (("change_issue_date", redate_src), ("execute_etterfaktura", ef_src)):
        assert "transfer_date" in src, label
        assert "sorted(" in src, label
        idx_fy = src.index("ensure_financial_year")
        idx_cn = (
            src.index("await credit_note(")
            if "await credit_note(" in src
            else src.index("await faktura_service.credit_note(")
        )
        assert idx_fy < idx_cn, f"{label} must pre-lock FinancialYear before credit_note()"


# --- #3 & #9: ZTL cancel_payment_instruction & refresh_fx_quote ----------------------


def test_ztl_cancel_local_dismiss_without_callback_and_live_requires_callback(
    client: TestClient,
) -> None:
    """Local dismissal accepts callback_url=None; live ZTL cancel requires callback_url (EN/NB)."""
    cid = int(signed_in_company(client)["id"])

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        _, acct_id = await _seed_ztl_consent_and_account(db, cid)
        now = datetime.now(UTC)
        local_instr = BankPaymentInstruction(
            company_id=cid,
            connected_account_id=acct_id,
            provider="ztl",
            kind="domestic",
            status="Unknown",
            end_to_end_id="W9-LOCAL-1",
            source_account="12345678903",
            external_payment_id=None,
            creditor_name="Test AS",
            creditor_account="12345678903",
            amount=Decimal("100.00"),
            currency="NOK",
            due_date=date.today(),
            created_at=now - timedelta(minutes=10),
            updated_at=now - timedelta(minutes=10),
        )
        live_instr = BankPaymentInstruction(
            company_id=cid,
            connected_account_id=acct_id,
            provider="ztl",
            kind="domestic",
            status="Unsigned",
            end_to_end_id="W9-LIVE-1",
            source_account="12345678903",
            external_payment_id="ztl-live-99",
            creditor_name="Test AS",
            creditor_account="12345678903",
            amount=Decimal("200.00"),
            currency="NOK",
            due_date=date.today(),
            created_at=now,
            updated_at=now,
        )
        db.add_all([local_instr, live_instr])
        await db.flush()

        # 1. Local dismissal works with callback_url=None
        dismissed = await ztl_approvals.cancel_payment_instruction(
            db,
            company=company,
            instruction_id=local_instr.id,
            callback_url=None,
            psu=PsuContext(ip_address="127.0.0.1", user_agent="pytest"),
            confirm_dismiss_unconfirmed=True,
        )
        assert dismissed.instruction.status == "Cancelled"
        assert dismissed.cancellation_request_status == "DismissedLocally"

        # 2. Live ZTL cancel without callback_url raises 422 with exact localized message
        with pytest.raises(InvalidOpenBankingRequestError) as exc_info:
            await ztl_approvals.cancel_payment_instruction(
                db,
                company=company,
                instruction_id=live_instr.id,
                callback_url=None,
                psu=PsuContext(ip_address="127.0.0.1", user_agent="pytest"),
            )
        nb_msg = str(exc_info.value)
        assert nb_msg == "callback_url må oppgis for å kansellere betalingen i banken."
        en_msg = translate_error_detail("invalid_open_banking_request", nb_msg, language="en")
        assert "callback_url" in en_msg and en_msg != nb_msg

    in_app(client, _run)


def test_ztl_cancel_and_refresh_fx_never_downgrade_completed_status(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Concurrent Completed webhook during ZTL cancel or refresh_fx_quote is never downgraded."""
    cid = int(signed_in_company(client)["id"])

    async def _seed(db: AsyncSession) -> tuple[int, int]:
        consent_id, acct_id = await _seed_ztl_consent_and_account(db, cid)
        now = datetime.now(UTC)
        instr1 = BankPaymentInstruction(
            company_id=cid,
            consent_id=consent_id,
            connected_account_id=acct_id,
            provider="ztl",
            kind="domestic",
            status="Scheduled",
            end_to_end_id="W9-RACE-1",
            source_account="12345678903",
            external_payment_id="ztl-race-cancel",
            creditor_name="Vendor A",
            creditor_account="12345678903",
            amount=Decimal("500.00"),
            currency="NOK",
            due_date=date.today(),
            created_at=now,
            updated_at=now,
        )
        instr2 = BankPaymentInstruction(
            company_id=cid,
            consent_id=consent_id,
            connected_account_id=acct_id,
            provider="ztl",
            kind="cross_border",
            status="Unsigned",
            end_to_end_id="W9-RACE-2",
            source_account="12345678903",
            external_payment_id="ztl-race-fx",
            creditor_name="Vendor EU",
            creditor_account="DE89370400440532013000",
            creditor_country="DE",
            amount=Decimal("100.00"),
            currency="EUR",
            due_date=date.today(),
            created_at=now,
            updated_at=now,
        )
        db.add_all([instr1, instr2])
        await db.flush()
        return instr1.id, instr2.id

    id1, id2 = in_app(client, _seed)

    release_calls: list[str] = []

    async def _spy_release(db: AsyncSession) -> bool:
        release_calls.append("released")
        return bool(await orig_release_db(db))

    monkeypatch.setattr(ztl_approvals, "release_db_before_io", _spy_release)

    class _FakeClient:
        async def list_supported_banks(self, *_a: Any, **_kw: Any) -> list[Any]:
            return []

        async def cancel_payment(
            self,
            *,
            payment_id: str,
            callback_url: str,
            psu: PsuContext | None = None,
            preferred_sca_method: str = "Redirect",
            settings: Any = None,
            **_kw: Any,
        ) -> ZtlCancellationResult:
            # Simulate concurrent webhook marking the payment Completed mid-HTTP!
            async with _other_session(client) as wdb:
                await wdb.execute(
                    update(BankPaymentInstruction)
                    .where(BankPaymentInstruction.external_payment_id == payment_id)
                    .values(status="Completed")
                )
            return ZtlCancellationResult(
                cancellation_id="canc-1",
                cancellation_request_status="Completed",
                current_status=ZtlPaymentStatus(
                    status="Cancelled",
                    status_reason=None,
                    status_reason_text=None,
                    timestamp=datetime.now(UTC),
                ),
            )

        async def create_cross_border_payment(self, *_a: Any, **_kw: Any) -> ZtlPaymentCreation:
            raise AssertionError("create_cross_border_payment must not run on Completed row")

    fake_client = _FakeClient()

    async def _run_cancel(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        res = await ztl_approvals.cancel_payment_instruction(
            db,
            company=company,
            instruction_id=id1,
            callback_url="https://myntos.no/bank",
            psu=PsuContext(ip_address="127.0.0.1", user_agent="pytest"),
            client=fake_client,  # type: ignore[arg-type]
        )
        assert res.instruction.status == "Completed"

    in_app(client, _run_cancel)

    release_calls.clear()

    async def _run_refresh(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        with pytest.raises(OpenBankingConflictError):
            await ztl_approvals.refresh_fx_quote(
                db,
                company=company,
                instruction_id=id2,
                psu=PsuContext(ip_address="127.0.0.1", user_agent="pytest"),
                creditor_street="Hauptstr",
                creditor_building_number="1",
                creditor_city="Berlin",
                creditor_post_code="10115",
                client=fake_client,  # type: ignore[arg-type]
            )
        refreshed = await db.get(BankPaymentInstruction, id2)
        assert refreshed is not None
        assert refreshed.status == "Completed"

    in_app(client, _run_refresh)
    assert len(release_calls) >= 1


# --- #4 & #12: Auto-purring lock, stage-scoped sentinel, pooled hostname -------------


def test_auto_purring_manual_sweep_lock_and_stage_scoped_sentinels(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Manual run raises 409 when sweep lock is held; staged ref IDs isolate stage 1 vs 2."""
    ref1 = portal_delivery.staged_purring_ref_id(42, 1)
    ref2 = portal_delivery.staged_purring_ref_id(42, 2)
    assert ref1 < 0 and ref2 < 0 and ref1 != ref2
    assert portal_delivery.decode_staged_purring_ref_id(ref1) == (42, 1)
    assert portal_delivery.decode_staged_purring_ref_id(ref2) == (42, 2)
    assert portal_delivery.decode_staged_purring_ref_id(-42) == (42, None)
    assert portal_delivery.decode_staged_purring_ref_id(42) == (None, None)

    cid = int(signed_in_company(client)["id"])
    doc_id = int(create_draft(client, cid)["id"])
    issue(client, cid, doc_id)
    storage = get_document_storage()

    @asynccontextmanager
    async def _busy_lock(_db: AsyncSession, _cid: int) -> AsyncIterator[bool]:
        yield False

    monkeypatch.setattr(auto_purring, "_try_company_sweep_lock", _busy_lock)

    async def _check_busy_lock(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        with pytest.raises(ReminderNotAllowedError) as exc_info:
            await auto_purring.run_due_auto_purring(
                db,
                storage,
                company=company,
                manual=True,
            )
        nb_msg = str(exc_info.value)
        assert "automatisk purringskjøring pågår allerede" in nb_msg
        en_msg = translate_error_detail("reminder_not_allowed", nb_msg, language="en")
        assert en_msg != nb_msg

    in_app(client, _check_busy_lock)

    async def _check_reconcile(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        doc = await db.get(SalesDocument, doc_id)
        assert doc is not None
        doc.due_date = date.today() - timedelta(days=20)
        orphan_log = DocumentEmailLog(
            company_id=cid,
            document_kind=DocumentEmailKind.PURRING.value,
            document_ref_id=portal_delivery.staged_purring_ref_id(doc_id, 1),
            recipient_email="customer@example.no",
            subject="Purring",
            status=DocumentEmailStatus.SENDT.value,
            sent_at=datetime.now(UTC),
        )
        db.add(orphan_log)
        await db.flush()
        orphan_id = orphan_log.id

        rec = await reminder_service.create_reminder(
            db,
            storage,
            company=company,
            document_pk=doc_id,
            kind=ReminderKind.BETALINGSPAMINNELSE,
            sent_date=date.today(),
            today=date.today(),
        )
        refreshed_log = await db.get(DocumentEmailLog, orphan_id)
        assert refreshed_log is not None
        assert refreshed_log.document_ref_id == rec.reminder.id

    in_app(client, _check_reconcile)


@pytest.mark.asyncio
async def test_auto_purring_sweep_lock_ignores_global_disable_statement_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neon direct URL must still acquire advisory lock when DB_DISABLE_STATEMENT_CACHE=true."""
    fake_db = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    )
    monkeypatch.setenv("DB_DISABLE_STATEMENT_CACHE", "true")
    monkeypatch.setattr(
        _auto_purring_sweeper,
        "get_settings",
        lambda: SimpleNamespace(
            database_url="postgresql+asyncpg://u:p@ep-cool-pooler.eu-central-1.aws.neon.tech/db"
        ),
    )

    events: list[str] = []

    class _FakeConn:
        async def execution_options(self, **_kw: Any) -> _FakeConn:
            return self

        async def scalar(self, stmt: Any) -> bool:
            if "pg_try_advisory_lock" in str(stmt):
                events.append("locked")
                return True
            return False

        async def execute(self, stmt: Any) -> None:
            if "pg_advisory_unlock" in str(stmt):
                events.append("unlocked")

        async def close(self) -> None:
            events.append("closed")

    class _FakeEngine:
        async def connect(self) -> _FakeConn:
            return _FakeConn()

        async def dispose(self) -> None:
            events.append("disposed")

    seen_urls: list[str] = []

    def _make_engine(url: str, **_kw: Any) -> _FakeEngine:
        seen_urls.append(url)
        return _FakeEngine()

    monkeypatch.setattr(_auto_purring_sweeper, "create_async_engine", _make_engine)

    async with _auto_purring_sweeper._try_company_sweep_lock(fake_db, 7) as acquired:  # type: ignore[arg-type]
        assert acquired is True

    assert seen_urls == ["postgresql+asyncpg://u:p@ep-cool.eu-central-1.aws.neon.tech/db"]
    assert events == ["locked", "unlocked", "closed", "disposed"]


# --- #5 & #16: Peppol DELIVERED guard & zero-tail ORM populate_existing invariant ----


def test_peppol_reserved_send_guards_delivered_with_populate_existing(
    client: TestClient,
) -> None:
    """Reserved-send mutators refresh stale identity map and never overwrite/delete DELIVERED."""
    cid = int(signed_in_company(client)["id"])
    doc_id = int(create_draft(client, cid)["id"])
    issue(client, cid, doc_id)

    async def _seed(db: AsyncSession) -> int:
        # First verify prepare_send (with populate_existing=True) keeps loaded
        # SalesDocument.lines intact across commit() for sync faktura_pdf.render().
        company = await db.get(Company, cid)
        assert company is not None
        db.add(PeppolRegistration(company_id=cid, remote_company_id="ademico-co-1"))
        await db.flush()
        loaded_doc = await faktura_service.get_document(db, company=company, document_pk=doc_id)
        loaded_doc.buyer_orgnr = "123456785"
        await db.flush()
        sendable = await peppol_service.prepare_send(db, company=company, document_pk=doc_id)
        assert sendable.document is loaded_doc
        await db.commit()
        assert faktura_pdf.render(loaded_doc).startswith(b"%PDF-")

        tx = PeppolTransmission(
            company_id=cid,
            document_pk=doc_id,
            remote_document_id="pending-send-1",
            recipient="0192:123456785",
            status=TransmissionStatus.PENDING,
        )
        db.add(tx)
        await db.flush()
        return tx.id

    tx_id = in_app(client, _seed)

    async def _verify(db: AsyncSession) -> None:
        stale = await db.get(PeppolTransmission, tx_id)
        assert stale is not None and stale.status is TransmissionStatus.PENDING

        async with _other_session(client) as other:
            await other.execute(
                update(PeppolTransmission)
                .where(PeppolTransmission.id == tx_id)
                .values(
                    status=TransmissionStatus.DELIVERED,
                    remote_document_id="ademico-delivered-1",
                )
            )

        done = await peppol_service.complete_reserved_send(
            db,
            company_id=cid,
            transmission_id=tx_id,
            remote_document_id="other-id",
            status=TransmissionStatus.FAILED,
            failure_category="late",
            failure_message="stale error",
        )
        assert done.status is TransmissionStatus.DELIVERED
        assert done.remote_document_id == "ademico-delivered-1"

        failed = await peppol_service.fail_reserved_send(
            db,
            company_id=cid,
            transmission_id=tx_id,
            failure_category="late",
            failure_message="stale error",
        )
        assert failed is not None and failed.status is TransmissionStatus.DELIVERED

        uncertain = await peppol_service.mark_reserved_send_uncertain(
            db,
            company_id=cid,
            transmission_id=tx_id,
            document_id=doc_id,
            failure_message="late timeout",
        )
        assert uncertain is not None and uncertain.status is TransmissionStatus.DELIVERED

        await peppol_service.discard_reserved_send(db, company_id=cid, transmission_id=tx_id)
        still_there = await db.get(PeppolTransmission, tx_id)
        assert still_there is not None and still_there.status is TransmissionStatus.DELIVERED

    in_app(client, _verify)


def test_all_owned_orm_with_for_update_use_populate_existing() -> None:
    """AST invariant: 0 ORM-entity .with_for_update() queries omit populate_existing=True."""
    root = pathlib.Path(peppol_service.__file__).resolve().parents[2]
    owned = (
        "domain",
        "integrations",
        "aarsregnskap",
        "aksjonaer",
        "amelding",
        "saft",
        "skattemelding",
    )
    missing: list[str] = []
    for pkg in owned:
        for path in sorted((root / pkg).rglob("*.py")):
            src = path.read_text()
            if "with_for_update" not in src:
                continue
            tree = ast.parse(src)
            parents: dict[ast.AST, ast.AST] = {}
            for node in ast.walk(tree):
                for child in ast.iter_child_nodes(node):
                    parents[child] = node
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "with_for_update"
                ):
                    cur: ast.AST = node
                    while cur in parents and not isinstance(
                        cur,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    ):
                        cur = parents[cur]
                    stmt_cur: ast.AST = node
                    while stmt_cur in parents and not isinstance(
                        parents[stmt_cur],
                        (ast.Assign, ast.AnnAssign, ast.Return, ast.Expr, ast.If, ast.For),
                    ):
                        stmt_cur = parents[stmt_cur]
                    stmt_src = ast.get_source_segment(src, parents.get(stmt_cur, stmt_cur)) or ""
                    if "populate_existing" in stmt_src:
                        continue
                    inner = node.func.value
                    sel_call: ast.Call | None = None
                    while isinstance(inner, ast.Call):
                        if isinstance(inner.func, ast.Name) and inner.func.id == "select":
                            sel_call = inner
                            break
                        if isinstance(inner.func, ast.Attribute):
                            inner = inner.func.value
                        else:
                            break
                    if (
                        sel_call is not None
                        and sel_call.args
                        and all(isinstance(arg, ast.Attribute) for arg in sel_call.args)
                    ):
                        continue
                    fn_src = ast.get_source_segment(src, cur) or ""
                    if isinstance(node.func.value, ast.Name) and "populate_existing=True" in fn_src:
                        continue
                    missing.append(f"{path.relative_to(root)}:{node.lineno}")

    assert missing == [], f"ORM .with_for_update() missing populate_existing=True: {missing}"
    assert "populate_existing=True" in inspect.getsource(mva_service.get_filing)
    assert "populate_existing=True" in inspect.getsource(skattemelding_service.get_filing)
    assert "populate_existing=True" in inspect.getsource(
        leverandor_settlements.get_supplier_invoice
    )
    assert "populate_existing=True" in inspect.getsource(timelister_periods.get_timesheet_period)
    assert "populate_existing=True" in inspect.getsource(ztl_payments.initiate_payments_from_batch)


# --- #11: pitr_ledger.schedule_post_commit savepoints & exception draining -----------


def test_pitr_schedule_post_commit_savepoints_and_exception_draining(
    client: TestClient,
) -> None:
    """Post-commit callbacks respect savepoints, run after tx end, and drain past errors."""
    events: list[str] = []

    async def _run(db: AsyncSession) -> None:
        # Ensure outer transaction is open
        await db.scalar(select(1))

        # 1. Callback in a rolled-back savepoint must be discarded
        async def _rolled_back() -> None:
            events.append("rolled_back_sp")

        try:
            async with db.begin_nested():
                pitr_ledger.schedule_post_commit(db, _rolled_back)
                raise RuntimeError("abort savepoint")
        except RuntimeError:
            pass
        assert events == []

        # 2. Callback in a committed savepoint must NOT fire on savepoint exit,
        #    only after outer commit when db.in_transaction() is False
        async with db.begin_nested():

            async def _promoted() -> None:
                events.append(f"promoted:in_tx={db.in_transaction()}")

            pitr_ledger.schedule_post_commit(db, _promoted)
        assert events == []

        # 3. Failing Exception callback is logged & swallowed while subsequent callbacks drain
        async def _failing() -> None:
            events.append("failing")
            raise ValueError("boom")

        async def _after_failing() -> None:
            events.append("after_failing")

        pitr_ledger.schedule_post_commit(db, _failing)
        pitr_ledger.schedule_post_commit(db, _after_failing)
        await db.commit()

        # 4. BaseException (e.g. CancelledError) still drains remaining callbacks before re-raising
        await db.scalar(select(1))

        async def _cancelling() -> None:
            events.append("cancelling")
            raise BaseException("simulated-cancel")

        async def _after_cancel() -> None:
            events.append("after_cancel")

        pitr_ledger.schedule_post_commit(db, _cancelling)
        pitr_ledger.schedule_post_commit(db, _after_cancel)
        with pytest.raises(BaseException, match="simulated-cancel"):
            await db.commit()

    in_app(client, _run)
    assert events == [
        "promoted:in_tx=False",
        "failing",
        "after_failing",
        "cancelling",
        "after_cancel",
    ]


# --- #13: Leverandør FX fetch before DB locks ----------------------------------------


def test_leverandor_register_and_revaluation_fetch_fx_before_locks(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """register_supplier_invoice and post_fx_revaluation fetch Norges Bank FX before DB locks."""
    cid = int(signed_in_company(client)["id"])

    events: list[str] = []

    async def _spy_release_svc(db: AsyncSession) -> bool:
        events.append("svc_release")
        return bool(await orig_release_db(db))

    async def _spy_release_rev(db: AsyncSession) -> bool:
        events.append("rev_release")
        return bool(await orig_release_db(db))

    async def _fake_fetch(currency_code: str, *, on: date) -> norgesbank.Rate:
        events.append(f"fx:{currency_code}:{on.isoformat()}")
        rate = Decimal("11.0000") if on.month == 3 else Decimal("12.0000")
        return norgesbank.Rate(currency_code=currency_code, quoted_on=on, kroner_per_unit=rate)

    monkeypatch.setattr(leverandor_service, "release_db_before_io", _spy_release_svc)
    monkeypatch.setattr(leverandor_revaluation, "release_db_before_io", _spy_release_rev)
    monkeypatch.setattr(norgesbank, "rate_for", _fake_fetch)

    async def _seed_supplier(db: AsyncSession) -> int:
        acc_2400 = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "2400")
        )
        assert acc_2400 is not None
        supplier = Party(
            company_id=cid,
            party_type=PartyType.LEVERANDOR,
            party_id="L-W9-1",
            name="Euro Supplier GmbH",
            balance_account_id=acc_2400.id,
        )
        db.add(supplier)
        await db.flush()
        return supplier.id

    supplier_id = in_app(client, _seed_supplier)

    async def _register(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        inv = await leverandor_service.register_supplier_invoice(
            db,
            company=company,
            party_id=supplier_id,
            invoice_number="EU-100",
            invoice_date=date(2026, 3, 15),
            due_date=date(2026, 4, 15),
            currency="EUR",
            lines=(
                leverandor_service.SupplierInvoiceLineInput(
                    type_code="datakostnad",
                    gross_amount=Decimal("100.00"),
                    tax_code="0",
                ),
            ),
        )
        assert inv.currency == "EUR"
        assert inv.exchange_rate == Decimal("11.0000")

    in_app(client, _register)
    assert events[:2] == ["svc_release", "fx:EUR:2026-03-15"]

    events.clear()
    orig_fy = ledger_service.ensure_financial_year

    async def _spy_fy(*args: Any, **kwargs: Any) -> Any:
        events.append("ensure_fy")
        return await orig_fy(*args, **kwargs)

    monkeypatch.setattr(ledger_service, "ensure_financial_year", _spy_fy)

    async def _revalue(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        rev = await leverandor_revaluation.post_fx_revaluation(
            db,
            company=company,
            as_of_date=date(2026, 12, 31),
        )
        assert rev.voucher_no is not None

    in_app(client, _revalue)
    assert "rev_release" in events
    assert "fx:EUR:2026-12-31" in events
    assert "ensure_fy" in events
    assert events.index("fx:EUR:2026-12-31") < events.index("ensure_fy")


# --- #14: Post-commit external deletes in drafts, spam, and erasure ------------------


def test_draft_spam_and_erasure_defer_external_deletes_until_commit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rolling back delete_draft, spam purge, or erase_account keeps R2/OB intact."""
    cid = int(signed_in_company(client)["id"])
    doc_id = int(create_draft(client, cid)["id"])
    storage = get_document_storage()

    async def _seed(db: AsyncSession) -> tuple[str, str]:
        draft_key = await storage.save(
            content=b"pdf-draft", filename="draft.pdf", content_type="application/pdf"
        )
        spam_key = await storage.save(
            content=b"spam-pdf", filename="spam.pdf", content_type="application/pdf"
        )
        db.add(
            InvoiceExtraAttachment(
                company_id=cid,
                sales_document_id=doc_id,
                filename="draft.pdf",
                content_type="application/pdf",
                size_bytes=9,
                storage_key=draft_key,
                sha256="b" * 64,
            )
        )
        db.add(
            IncomingMailDocument(
                company_id=cid,
                message_id="<spam-w9@bad.example>",
                attachment_index=0,
                sender_email="spam@bad.example",
                envelope_from="spam@bad.example",
                recipient_address="bilag@myntos.no",
                subject="Spam",
                filename="spam.pdf",
                content_type="application/pdf",
                byte_size=8,
                sha256="a" * 64,
                storage_key=spam_key,
                status=MailDocumentStatus.SPAM,
                received_at=datetime.now(UTC) - timedelta(days=45),
            )
        )
        return draft_key, spam_key

    draft_key, spam_key = in_app(client, _seed)

    # 1. Rollback delete_draft & purge_expired_spam -> blobs MUST survive!
    async def _rollback_case(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        await faktura_drafts.delete_draft(db, company=company, document_pk=doc_id, storage=storage)
        purged = await mottak_spam.purge_expired_spam(db, storage, retention_days=30)
        assert purged == 1
        assert await storage.load(draft_key) == b"pdf-draft"
        assert await storage.load(spam_key) == b"spam-pdf"
        await db.rollback()

    in_app(client, _rollback_case)

    async def _assert_survived(_db: AsyncSession) -> None:
        assert await storage.load(draft_key) == b"pdf-draft"
        assert await storage.load(spam_key) == b"spam-pdf"

    in_app(client, _assert_survived)

    # 2. Commit delete_draft & purge_expired_spam -> blobs deleted AFTER commit!
    async def _commit_case(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        await faktura_drafts.delete_draft(db, company=company, document_pk=doc_id, storage=storage)
        purged = await mottak_spam.purge_expired_spam(db, storage, retention_days=30)
        assert purged == 1
        # Still present BEFORE commit!
        assert await storage.load(draft_key) == b"pdf-draft"
        assert await storage.load(spam_key) == b"spam-pdf"

    in_app(client, _commit_case)

    async def _assert_deleted(_db: AsyncSession) -> None:
        with pytest.raises(ObjectNotFoundError):
            await storage.load(draft_key)
        with pytest.raises(ObjectNotFoundError):
            await storage.load(spam_key)

    in_app(client, _assert_deleted)

    # 3. erase_account defers Open Banking cancellation strictly until commit
    ob_cancelled: list[tuple[int, list[tuple[str, str, str]]]] = []

    async def _fake_collect(_db: AsyncSession, company_id: int) -> list[tuple[str, str, str]]:
        return [("ztl", "NO", "987654325")] if company_id == cid else []

    async def _fake_cancel(targets: Any, *, company_id: int) -> None:
        ob_cancelled.append((company_id, list(targets)))

    monkeypatch.setattr(open_banking, "collect_company_subscription_targets", _fake_collect)
    monkeypatch.setattr(open_banking, "cancel_subscription_targets", _fake_cancel)

    async def _erase_rollback(db: AsyncSession) -> None:
        user = await db.scalar(select(User))
        assert user is not None
        await erasure.erase_account(db, user, storage=storage, record_ledger=False)
        assert ob_cancelled == []
        await db.rollback()

    in_app(client, _erase_rollback)
    assert ob_cancelled == []

    async def _erase_commit(db: AsyncSession) -> None:
        user = await db.scalar(select(User))
        assert user is not None
        await erasure.erase_account(db, user, storage=storage, record_ledger=False)
        assert ob_cancelled == []

    in_app(client, _erase_commit)
    assert ob_cancelled == [(cid, [("ztl", "NO", "987654325")])]


# --- #15 & #28: Savepoint IntegrityError retry on first-row creation -----------------


def test_savepoint_integrity_retry_on_first_row_creation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """First-row creators recover cleanly via savepoint retry when IntegrityError races."""
    cid = int(signed_in_company(client)["id"])

    async def _run(db: AsyncSession) -> None:
        s1 = await faktura_numbering._lock_or_create_document_series(db, cid)
        y1 = await faktura_numbering._lock_or_create_year_series(db, cid, 2026)
        assert s1.company_id == cid and y1.year == 2026
        await db.commit()

        # Pre-insert 2027 row out-of-band and hide first select to force IntegrityError retry
        async with _other_session(client) as other:
            other.add(DocumentYearSeries(company_id=cid, year=2027, next_number=1))

        orig_scalar = db.scalar
        first_miss = True

        async def _miss_once(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal first_miss
            if first_miss and "document_year_series" in str(stmt):
                first_miss = False
                return None
            return await orig_scalar(stmt, *args, **kwargs)

        monkeypatch.setattr(db, "scalar", _miss_once)
        row_2027 = await faktura_numbering._lock_or_create_year_series(db, cid, 2027)
        assert row_2027.year == 2027

        # Verify all savepoint-guarded first-row creators work end-to-end
        company = await db.get(Company, cid)
        assert company is not None
        fee = await ztl_gating.accept_payment_fee_agreement(
            db,
            company=company,
            user_id=None,
            terms_version=ztl_gating.PSD2_FEE_TERMS_VERSION,
        )
        assert fee.accepted is True
        draft = await aar_service.upsert_draft(
            db, company, 2026, user_id=None, payload={"noter": {"test": True}}
        )
        assert isinstance(draft, AarsregnskapDraft)
        grunnlag = await grunnlag_store.upsert_grunnlag(
            db,
            company=company,
            year=2026,
            user_id=None,
            fremfoert_underskudd=Decimal("1000.00"),
            set_fremfoert_underskudd=True,
        )
        assert isinstance(grunnlag, SkattemeldingGrunnlag)
        assert grunnlag.fremfoert_underskudd == Decimal("1000.00")

    in_app(client, _run)

    for fn in (
        kontoplan.ensure_seeded_account,
        ztl_gating.accept_payment_fee_agreement,
        aar_service._lock_or_create_draft,
        grunnlag_store.upsert_grunnlag,
    ):
        src = inspect.getsource(fn)
        assert "begin_nested" in src, fn.__qualname__
        assert "IntegrityError" in src, fn.__qualname__


# --- #17: release_db_before_io before external HTTP in NAV & A-melding ---------------


def test_nav_and_amelding_release_db_before_external_http(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """NAV sync, inntektsmelding, and A-melding poll/A07 release DB before external HTTP."""
    cid = int(signed_in_company(client)["id"])

    # 1. nav_sync._acquire_nav_token releases DB before token provider HTTP
    events: list[str] = []

    async def _spy_nav_release(_db: AsyncSession) -> bool:
        events.append("release")
        return True

    async def _fake_sysuser(*_a: Any, **_kw: Any) -> Any:
        return SimpleNamespace(external_ref="sys-ref-1")

    class _FakeTokenProvider:
        async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
            events.append("maskinporten_http")
            return "tok-123"

    monkeypatch.setattr(nav_sync, "is_nav_lps_configured", lambda *_a, **_kw: True)
    monkeypatch.setattr(nav_sync, "release_db_before_io", _spy_nav_release)
    monkeypatch.setattr(systemuser_service, "approved_for_resource", _fake_sysuser)
    monkeypatch.setattr(nav_sync, "get_token_provider", lambda *_a, **_kw: _FakeTokenProvider())

    async def _run_token(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.orgnr = "987654325"
        token, orgnr = await nav_sync._acquire_nav_token(
            db, company, scope="nav:im", resource="https://nav.no"
        )
        assert token == "tok-123" and orgnr == "987654325"

    in_app(client, _run_token)
    assert events == ["release", "maskinporten_http"]

    # 2. _nav_inntektsmelding.fetch_nav_ainntekt_for_draft releases DB before HTTP & re-locks
    im_events: list[str] = []

    async def _spy_im_release(_db: AsyncSession) -> bool:
        im_events.append("release")
        return True

    async def _fake_im_token(*_a: Any, **_kw: Any) -> tuple[str, str]:
        im_events.append("token")
        return ("tok-im", "987654325")

    async def _fake_fetch_ainntekt(*_a: Any, **_kw: Any) -> Any:
        im_events.append("nav_http")
        return SimpleNamespace(
            inntekt_per_maaned=(),
            gjennomsnitt_av_maaneder=Decimal("50000.00"),
        )

    monkeypatch.setattr(_nav_inntektsmelding, "release_db_before_io", _spy_im_release)
    monkeypatch.setattr(_nav_inntektsmelding, "_call_acquire_nav_token", _fake_im_token)
    monkeypatch.setattr(nav_syk, "fetch_inntekt", _fake_fetch_ainntekt)

    async def _seed_im(db: AsyncSession) -> int:
        emp = Employee(
            company_id=cid,
            full_name="Ola Nordmann",
            fnr_encrypted=b"enc",
            fnr_hmac="hmac-w9-1",
            fnr_masked="010190*****",
        )
        db.add(emp)
        await db.flush()
        im_draft = InntektsmeldingDraft(
            company_id=cid,
            employee_id=emp.id,
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            first_absence_day=date(2026, 3, 1),
            calculated_monthly_income=Decimal("50000.00"),
            status=InntektsmeldingStatus.UTKAST.value,
            nav_forespoersel_id="11111111-1111-1111-1111-111111111111",
        )
        db.add(im_draft)
        await db.flush()
        return im_draft.id

    draft_id = in_app(client, _seed_im)

    async def _run_ainntekt(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        comp = await _nav_inntektsmelding.fetch_nav_ainntekt_for_draft(
            db, company=company, draft_id=draft_id
        )
        assert comp.gjennomsnitt_av_maaneder == Decimal("50000.00")

    in_app(client, _run_ainntekt)
    assert im_events.index("release") < im_events.index("nav_http")

    # 3. Verify amelding poll_a03_feedback, fetch_and_reconcile_a07 & IM refresh release DB
    assert "release_db_before_io" in inspect.getsource(amelding_service.poll_a03_feedback)
    assert "populate_existing=True" in inspect.getsource(amelding_service.poll_a03_feedback)
    assert "release_db_before_io" in inspect.getsource(amelding_service.fetch_and_reconcile_a07)
    assert "release_db_before_io" in inspect.getsource(
        _nav_inntektsmelding.refresh_nav_inntektsmelding_status
    )


# --- #33, #34, #39: Dead code removal & duplicate helper consolidation ---------------


def test_wave9_dead_and_duplicate_helpers_consolidated() -> None:
    """Dead symbols (#33/#34) are removed and all 8 #39 helper groups share one canonical impl."""
    assert not hasattr(open_banking, "cancel_company_subscriptions")
    assert not hasattr(aar_pdf, "CONTENT_WIDTH")

    # #39 group 1-8 consolidated helpers
    assert skatt_booking.format_nok(Decimal("1234.50")) == "1 234,50 kr"
    assert not hasattr(avstemming_types, "_fmt_nok")
    assert hasattr(oppgjor_common, "load_accounts_by_number")
    assert not hasattr(firmakort_common, "_company_accounts")
    assert not hasattr(reise_common, "_company_accounts")
    period_locks.validate_year_month(2026, 6)
    with pytest.raises(InvalidPeriodMonthError):
        period_locks.validate_year_month(2026, 13)
    assert not hasattr(anlegg_regn, "_validate_ym")
    fake_co = SimpleNamespace(address_line="Storgata 1", postal_code="0155", city="Oslo")
    assert lonn_common.company_address_line(fake_co) == "Storgata 1, 0155, Oslo"  # type: ignore[arg-type]
    assert not hasattr(fravaer_common, "_company_address_line")
    assert report_csv.format_vat_rate(Decimal("0.25")) == "25 %"
    assert getattr(report_pdf, "_fmt_rate") is report_csv.format_vat_rate  # noqa: B009
    assert firmakort_parsers.pick_csv_col({"dato": 0}, ("date", "dato")) == 0
    assert firmakort_parsers.csv_cell(["  abc  "], 0) == "abc"
    assert getattr(reise_autopass, "_pick_col") is firmakort_parsers.pick_csv_col  # noqa: B009
    assert getattr(reise_autopass, "_cell") is firmakort_parsers.csv_cell  # noqa: B009
    assert leverandor_service.format_money("NOK", Decimal("100.00")) == "100,00 kr"
    assert leverandor_service.format_money("EUR", Decimal("100.00")) == "EUR 100,00"
    assert getattr(credit_note_offset, "_format_money") is leverandor_service.format_money  # noqa: B009
    naive = datetime(2026, 6, 15, 10, 0, 0)
    assert core_clock.as_utc(naive).tzinfo == UTC
    assert notification_deadlines.as_oslo(naive).hour == 12
    for mod in (psd2_planned_payments, psd2_unpaid):
        assert not hasattr(mod, "_as_utc") and not hasattr(mod, "_as_oslo")
