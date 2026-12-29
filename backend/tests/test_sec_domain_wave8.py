"""Wave 8 domain security, concurrency, lock-ordering, and cleanup regression tests.

Covers all 15 Wave 8 domain-core findings from Audit #7 (#243 / #244):
- #1: PgBouncer-safe auto-purring advisory lock (NullPool on direct_migration_url, skip pooled)
- #2: ZTL post-HTTP DB error recovery (never delete live payment) + confirmed unconfirmed dismissal
- #3: ZTL payroll pre-HTTP Initiating reservation, Unknown on timeout, post-HTTP recovery
- #4: Fravær Employee FOR UPDATE serialization across absence mutators & NAV refund creation
- #5: Inntektsmelding draft state guard + refresh_nav_inntektsmelding_status 5-min SENDER grace
- #6: Company closure post-commit ZTL/R2 I/O, purge_expired DB commit before R2 delete,
      reopen_company refusal once retain_until < today
- #7: ZTL webhook & approval canonical locking + release_db_before_io
- #10: Timesheet transfer & payroll draft delete canonical Company -> PayrollRun -> TimesheetPeriod
- #11: FinancialYear (ASC) -> Journal lock order across oppgjor, lager/stocktake, revaluation
- #12: Zero DB locks held across Maskinporten / R2 / Norges Bank HTTP in amelding, etterfakturering,
       issuing, and redate
- #13: amelding/elsewhere Company FOR UPDATE serialization
- #14: Auto-purring orphaned staged SENDT preview visibility, manual create_reminder reconciliation,
       post-lock email_map rebuild, and populate_existing=True on get_document
- #24, #25, #26: Dead/duplicate symbol removals & shared helper consolidation
"""

from __future__ import annotations

import asyncio
import inspect
import zipfile
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.amelding import elsewhere as amelding_elsewhere
from myntos.amelding import service as amelding_service
from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingRemoteError,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentFeeAgreement,
    BankPaymentInstruction,
    PaymentBatch,
    PaymentBatchItem,
)
from myntos.domain.bank.service import _booking_guards
from myntos.domain.crm import service as crm_service
from myntos.domain.faktura import portal as faktura_portal
from myntos.domain.faktura.errors import InvalidLanguageError, UnsupportedCurrencyError
from myntos.domain.faktura.mass import _auto_purring_sweeper, auto_purring
from myntos.domain.faktura.models import ReminderKind, SalesDocument
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
)
from myntos.domain.faktura.recurring import templates as recurring_templates
from myntos.domain.faktura.reminders import service as reminder_service
from myntos.domain.faktura.service import (
    _common as faktura_common,
)
from myntos.domain.faktura.service import (
    issuing as faktura_issuing,
)
from myntos.domain.faktura.service import (
    redate as faktura_redate,
)
from myntos.domain.faktura.service import (
    validation as faktura_validation,
)
from myntos.domain.firmakort import parsers as firmakort_parsers
from myntos.domain.fravaer import _nav_inntektsmelding
from myntos.domain.fravaer.errors import AbsenceStateError, NavInntektsmeldingStateError
from myntos.domain.fravaer.models import (
    InntektsmeldingDraft,
    InntektsmeldingStatus,
    InntektsmeldingYtelse,
)
from myntos.domain.fravaer.service import absences as fravaer_absences
from myntos.domain.fravaer.service import inntektsmelding_drafts
from myntos.domain.identity import closure
from myntos.domain.identity.errors import ReopenBlockedError
from myntos.domain.lager.service import stocktake as lager_stocktake
from myntos.domain.ledger import parties as ledger_parties
from myntos.domain.ledger.models import Company, CompanyBankAccount, Party, PartyType
from myntos.domain.leverandor import revaluation as leverandor_revaluation
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.lonn.models import Employee
from myntos.domain.lonn.service import drafts as lonn_drafts
from myntos.domain.mva import etterfakturering
from myntos.domain.oppgjor import settlement as oppgjor_settlement
from myntos.domain.oppgjor import zreport as oppgjor_zreport
from myntos.domain.reise import autopass as reise_autopass
from myntos.domain.skatt_ekstra.migrering import bilag_zip
from myntos.domain.timer.timelister import payroll_transfer
from myntos.integrations import norgesbank, open_banking
from myntos.integrations.ztl.types import (
    PsuContext,
    ZtlAccountBalance,
    ZtlPaymentCreation,
    ZtlPaymentStatus,
    ZtlPayrollCreation,
    ZtlPayrollTxStatus,
)
from myntos.integrations.ztl_service import (
    approvals as ztl_approvals,
)
from myntos.integrations.ztl_service import (
    booking as ztl_booking,
)
from myntos.integrations.ztl_service import (
    payments as ztl_payments,
)
from myntos.integrations.ztl_service import (
    payroll as ztl_payroll,
)
from myntos.integrations.ztl_service import (
    webhooks as ztl_webhooks,
)
from myntos.integrations.ztl_service._common import PaymentLineInput, PayrollRecipientInput
from myntos.saft import archive as saft_archive
from tests.conftest import verify_latest_email, write
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_kontoplan import in_app


def _configure_eea_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-relay.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USERNAME", "user")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PASSWORD", "pass")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USE_TLS", "true")


def _next_weekday(days_ahead: int = 3) -> date:
    d = date.today() + timedelta(days=days_ahead)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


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
        external_consent_id=f"cons-w8-{cid}",
        bic="DNBANOKKXXX",
    )
    db.add(consent)
    await db.flush()
    acct = BankConnectedAccount(
        company_id=cid,
        consent_id=consent.id,
        company_bank_account_id=ba.id,
        provider="ztl",
        external_account_id=f"acct-w8-{cid}",
        bban="12345678903",
        currency="NOK",
    )
    db.add(acct)
    await db.flush()
    return consent.id, acct.id


# --- #1: PgBouncer-safe auto-purring advisory lock ------------------------------------


@pytest.mark.asyncio
async def test_auto_purring_sweep_lock_skips_non_neon_pooled_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When direct_migration_url is still pooled (e.g. PgBouncer :6432), skip session lock."""
    fake_db = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    )
    monkeypatch.setattr(
        _auto_purring_sweeper,
        "get_settings",
        lambda: SimpleNamespace(
            database_url="postgresql+asyncpg://u:p@ep-abc-pooler.example.com:6432/db"
        ),
    )
    created: list[str] = []

    def _forbid_engine(*_a: Any, **_kw: Any) -> Any:
        created.append("called")
        raise AssertionError("create_async_engine must not run on pooled non-Neon URL")

    monkeypatch.setattr(_auto_purring_sweeper, "create_async_engine", _forbid_engine)

    async with _auto_purring_sweeper._try_company_sweep_lock(fake_db, 42) as acquired:  # type: ignore[arg-type]
        assert acquired is True
    assert created == []


@pytest.mark.asyncio
async def test_auto_purring_sweep_lock_uses_direct_nullpool_and_cleans_up_on_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neon -pooler URL uses direct_migration_url + NullPool and closes/disposes on cancel."""
    from sqlalchemy.pool import NullPool

    fake_db = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    )
    monkeypatch.setattr(
        _auto_purring_sweeper,
        "get_settings",
        lambda: SimpleNamespace(
            database_url="postgresql+asyncpg://u:p@ep-cool-pooler.eu-central-1.aws.neon.tech/db"
        ),
    )

    events: list[str] = []

    class _FakeConn:
        async def execution_options(self, **kwargs: Any) -> _FakeConn:
            events.append(f"exec_opt:{kwargs.get('isolation_level')}")
            return self

        async def scalar(self, stmt: Any) -> bool:
            sql = str(stmt)
            if "pg_try_advisory_lock" in sql:
                events.append("lock")
                return True
            return False

        async def execute(self, stmt: Any) -> None:
            if "pg_advisory_unlock" in str(stmt):
                events.append("unlock_fail")
                raise RuntimeError("socket dropped")

        async def invalidate(self) -> None:
            events.append("invalidate")

        async def close(self) -> None:
            events.append("close")

    class _FakeEngine:
        async def connect(self) -> _FakeConn:
            events.append("connect")
            return _FakeConn()

        async def dispose(self) -> None:
            events.append("dispose")

    def _fake_create_engine(url: str, **kwargs: Any) -> _FakeEngine:
        assert "-pooler" not in url
        assert kwargs.get("poolclass") is NullPool
        events.append("create_engine")
        return _FakeEngine()

    monkeypatch.setattr(_auto_purring_sweeper, "create_async_engine", _fake_create_engine)

    with pytest.raises(asyncio.CancelledError):
        async with _auto_purring_sweeper._try_company_sweep_lock(fake_db, 7) as acquired:  # type: ignore[arg-type]
            assert acquired is True
            raise asyncio.CancelledError

    assert events == [
        "create_engine",
        "connect",
        "exec_opt:AUTOCOMMIT",
        "lock",
        "unlock_fail",
        "invalidate",
        "close",
        "dispose",
    ]


# --- #2: ZTL post-HTTP DB error recovery & confirmed dismissal of unconfirmed rows ----


def test_ztl_post_http_db_error_preserves_live_payment_and_confirmed_dismissal(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#2:
    1. If ZTL returns 200 OK and finalize_payment_reservation_success fails with a DB error,
       the live payment instruction MUST NOT be deleted; persist_post_http_recovery stamps
       external_payment_id and status='Unknown'.
    2. cancel_payment_instruction refuses Unknown / Initiating without confirm_dismiss_unconfirmed,
       enforces the 5-minute grace window on Initiating, and dismisses Unknown / stale Initiating
       to Cancelled when explicitly confirmed.
    """
    company = signed_in_company(client)
    cid = int(company["id"])

    async def _allow_plan(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(ztl_payments, "require_plan_access", _allow_plan)
    consent_id, acct_id = in_app(client, lambda db: _seed_ztl_consent_and_account(db, cid))

    class _OkZtlClient:
        async def list_supported_banks(self, _country: str) -> list[Any]:
            return []

        async def get_account_balance(self, **_kw: Any) -> ZtlAccountBalance:
            return ZtlAccountBalance(
                account_id=f"acct-w8-{cid}",
                booked_amount=Decimal("50000.00"),
                booked_currency="NOK",
                available_amount=Decimal("50000.00"),
                available_currency="NOK",
            )

        async def create_domestic_payment(
            self, *, consent_id: str, psu: PsuContext, payload: dict[str, Any]
        ) -> ZtlPaymentCreation:
            return ZtlPaymentCreation(
                payment_id="ztl-live-999",
                payment_status=ZtlPaymentStatus(
                    status="Unsigned",
                    status_reason=None,
                    status_reason_text=None,
                    timestamp=datetime.now(UTC),
                ),
                ztl_request_id="req-live-999",
            )

    async def _boom_finalize(*_a: Any, **_kw: Any) -> Any:
        raise RuntimeError("simulated DB commit failure after ZTL 200 OK")

    monkeypatch.setattr(ztl_payments, "finalize_payment_reservation_success", _boom_finalize)

    psu = PsuContext(ip_address="198.51.100.2", user_agent="pytest")
    due = _next_weekday(3)

    async def _run_part1(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        with pytest.raises(RuntimeError, match="simulated DB commit failure"):
            await ztl_payments.initiate_payments(
                db,
                company=comp,
                items=[
                    PaymentLineInput(
                        creditor_name="Mottaker Live",
                        creditor_account="12345678903",
                        amount=Decimal("320.00"),
                        due_date=due,
                        message="Live recovery test",
                        end_to_end_id="W8-LIVE-RECOVERY-1",
                    )
                ],
                psu=psu,
                connected_account_id=acct_id,
                consent_id=consent_id,
                client=_OkZtlClient(),  # type: ignore[arg-type]
            )

        # Row MUST survive with live external_payment_id and status='Unknown'!
        recovered = await db.scalar(
            select(BankPaymentInstruction).where(
                BankPaymentInstruction.company_id == cid,
                BankPaymentInstruction.end_to_end_id == "W8-LIVE-RECOVERY-1",
            )
        )
        assert recovered is not None, "Live ZTL payment must NEVER be deleted on post-HTTP DB error"
        assert recovered.status == "Unknown"
        assert recovered.external_payment_id == "ztl-live-999"
        assert recovered.status_reason == "PostAcceptPersistenceError"

    in_app(client, _run_part1)

    async def _run_part2(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        ba = await db.scalar(select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid))
        assert ba is not None
        batch = PaymentBatch(
            company_id=cid,
            source_bank_account_id=ba.id,
            batch_reference="BATCH-W8-DISMISS",
            batch_kind="leverandor",
            execution_date=due,
            currency="NOK",
            total_amount=Decimal("500.00"),
            item_count=1,
            status="sendt",
        )
        db.add(batch)
        await db.flush()

        batch_item = PaymentBatchItem(
            company_id=cid,
            batch_id=batch.id,
            item_kind="leverandorfaktura",
            creditor_name="Leverandør AS",
            creditor_account="12345678903",
            amount=Decimal("500.00"),
            currency="NOK",
            due_date=due,
            end_to_end_id="W8-UNK-DISMISS",
            status="venter",
        )
        db.add(batch_item)
        await db.flush()

        unk_instr = BankPaymentInstruction(
            company_id=cid,
            consent_id=consent_id,
            connected_account_id=acct_id,
            payment_batch_id=batch.id,
            payment_batch_item_id=batch_item.id,
            end_to_end_id="W8-UNK-DISMISS",
            source_account="12345678903",
            creditor_name="Leverandør AS",
            creditor_account="12345678903",
            amount=Decimal("500.00"),
            currency="NOK",
            due_date=due,
            status="Unknown",
            external_payment_id=None,
        )
        fresh_init = BankPaymentInstruction(
            company_id=cid,
            consent_id=consent_id,
            connected_account_id=acct_id,
            end_to_end_id="W8-FRESH-INIT",
            source_account="12345678903",
            creditor_name="Leverandør AS",
            creditor_account="12345678903",
            amount=Decimal("400.00"),
            currency="NOK",
            due_date=due,
            status="Initiating",
            external_payment_id=None,
            created_at=utc_now(),
        )
        stale_init = BankPaymentInstruction(
            company_id=cid,
            consent_id=consent_id,
            connected_account_id=acct_id,
            end_to_end_id="W8-STALE-INIT",
            source_account="12345678903",
            creditor_name="Leverandør AS",
            creditor_account="12345678903",
            amount=Decimal("450.00"),
            currency="NOK",
            due_date=due,
            status="Initiating",
            external_payment_id=None,
            created_at=utc_now() - timedelta(minutes=10),
        )
        db.add_all([unk_instr, fresh_init, stale_init])
        await db.commit()

        # Without confirm_dismiss_unconfirmed -> 409 conflict
        with pytest.raises(OpenBankingConflictError, match="bekreft"):
            await ztl_approvals.cancel_payment_instruction(
                db,
                company=comp,
                instruction_id=unk_instr.id,
                callback_url="https://myntos.no/betalinger/",
                psu=psu,
            )

        # Fresh Initiating (< 5 min) refused even with confirm_dismiss_unconfirmed=True
        with pytest.raises(OpenBankingConflictError, match="fortsatt under opprettelse"):
            await ztl_approvals.cancel_payment_instruction(
                db,
                company=comp,
                instruction_id=fresh_init.id,
                callback_url="https://myntos.no/betalinger/",
                psu=psu,
                confirm_dismiss_unconfirmed=True,
            )

        # Unknown with confirm_dismiss_unconfirmed=True -> Cancelled + linked batch item synced
        res_unk = await ztl_approvals.cancel_payment_instruction(
            db,
            company=comp,
            instruction_id=unk_instr.id,
            callback_url="https://myntos.no/betalinger/",
            psu=psu,
            confirm_dismiss_unconfirmed=True,
        )
        assert res_unk.instruction.status == "Cancelled"
        assert res_unk.cancellation_request_status == "DismissedLocally"
        assert res_unk.instruction.status_reason == "OperatorDismissedUnconfirmed"
        await db.refresh(batch_item)
        assert batch_item.status == "avvist"
        assert batch_item.bank_status_code == "Cancelled"

        # Stale Initiating (> 5 min) with confirm_dismiss_unconfirmed=True -> Cancelled
        res_stale = await ztl_approvals.cancel_payment_instruction(
            db,
            company=comp,
            instruction_id=stale_init.id,
            callback_url="https://myntos.no/betalinger/",
            psu=psu,
            confirm_dismiss_unconfirmed=True,
        )
        assert res_stale.instruction.status == "Cancelled"

    in_app(client, _run_part2)


# --- #3: ZTL payroll pre-HTTP reservation, Unknown on timeout, post-HTTP recovery -----


def test_ztl_payroll_commits_initiating_before_http_and_recovers(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#3: initiate_payroll commits Initiating BEFORE create_payroll, cancels on 4xx,
    marks Unknown on timeout, and preserves external_payment_id on post-HTTP DB error."""
    company = signed_in_company(client)
    cid = int(company["id"])
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _allow_plan(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(ztl_payroll, "require_plan_access", _allow_plan)
    consent_id, acct_id = in_app(client, lambda db: _seed_ztl_consent_and_account(db, cid))

    observed_statuses: list[str] = []

    class _PayrollZtlClient:
        def __init__(self, mode: str) -> None:
            self.mode = mode

        async def list_supported_banks(self, _country: str) -> list[Any]:
            return []

        async def get_account_balance(self, **_kw: Any) -> ZtlAccountBalance:
            return ZtlAccountBalance(
                account_id=f"acct-w8-{cid}",
                booked_amount=Decimal("200000.00"),
                booked_currency="NOK",
                available_amount=Decimal("200000.00"),
                available_currency="NOK",
            )

        async def create_payroll(
            self, *, consent_id: str, psu: PsuContext, payload: dict[str, Any]
        ) -> ZtlPayrollCreation:
            # Verify via independent session that status="Initiating" is ALREADY committed!
            async with sessions() as obs_db:
                rows = list(
                    await obs_db.scalars(
                        select(BankPaymentInstruction).where(
                            BankPaymentInstruction.company_id == cid,
                            BankPaymentInstruction.kind == "payroll",
                            BankPaymentInstruction.status == "Initiating",
                        )
                    )
                )
                assert len(rows) == 1, "Payroll Initiating reservation must be committed pre-HTTP"
                observed_statuses.append(rows[0].status)

            if self.mode == "4xx":
                raise InvalidOpenBankingRequestError("Ugyldig lønnsmottaker")
            if self.mode == "timeout":
                raise httpx.ReadTimeout("ZTL payroll timeout")
            return ZtlPayrollCreation(
                payroll_id=f"ztl-payroll-{self.mode}",
                transactions=(
                    ZtlPayrollTxStatus(
                        end_to_end_id=payload["transactions"][0]["metadata"]["endToEndId"],
                        status="Unsigned",
                        status_reason=None,
                        timestamp=datetime.now(UTC),
                    ),
                ),
                ztl_request_id="req-pr-w8",
            )

    psu = PsuContext(ip_address="198.51.100.3", user_agent="pytest")
    due = _next_weekday(3)
    recipient = [
        PayrollRecipientInput(
            name="Ola Nordmann",
            account="12345678903",
            amount=Decimal("15000.00"),
            message="Lønn mars",
        )
    ]

    async def _run(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None

        # 1. 4xx cancels the Initiating reservation cleanly
        with pytest.raises(InvalidOpenBankingRequestError):
            await ztl_payroll.initiate_payroll(
                db,
                company=comp,
                recipients=recipient,
                due_date=due,
                psu=psu,
                connected_account_id=acct_id,
                consent_id=consent_id,
                client=_PayrollZtlClient("4xx"),  # type: ignore[arg-type]
            )
        remaining = list(
            await db.scalars(
                select(BankPaymentInstruction).where(
                    BankPaymentInstruction.company_id == cid,
                    BankPaymentInstruction.kind == "payroll",
                )
            )
        )
        assert remaining == []

        # 2. Timeout transitions Initiating -> Unknown (never deleted!)
        with pytest.raises(OpenBankingRemoteError):
            await ztl_payroll.initiate_payroll(
                db,
                company=comp,
                recipients=recipient,
                due_date=due,
                psu=psu,
                connected_account_id=acct_id,
                consent_id=consent_id,
                client=_PayrollZtlClient("timeout"),  # type: ignore[arg-type]
            )
        unk = await db.scalar(
            select(BankPaymentInstruction).where(
                BankPaymentInstruction.company_id == cid,
                BankPaymentInstruction.kind == "payroll",
            )
        )
        assert unk is not None
        assert unk.status == "Unknown"
        assert unk.status_reason == "NetworkTimeout"

        # 3. Post-HTTP DB error preserves live payroll_id via persist_post_http_recovery
        async def _boom_pr_finalize(*_a: Any, **_kw: Any) -> Any:
            raise RuntimeError("DB failed after payroll 200 OK")

        monkeypatch.setattr(ztl_payroll, "finalize_payroll_reservation_success", _boom_pr_finalize)
        with pytest.raises(RuntimeError, match="DB failed after payroll 200 OK"):
            await ztl_payroll.initiate_payroll(
                db,
                company=comp,
                recipients=recipient,
                due_date=due,
                psu=psu,
                connected_account_id=acct_id,
                consent_id=consent_id,
                client=_PayrollZtlClient("post-db-err"),  # type: ignore[arg-type]
            )
        recovered = await db.scalar(
            select(BankPaymentInstruction).where(
                BankPaymentInstruction.company_id == cid,
                BankPaymentInstruction.external_payment_id == "ztl-payroll-post-db-err",
            )
        )
        assert recovered is not None
        assert recovered.status == "Unknown"
        assert recovered.status_reason == "PostAcceptPersistenceError"

    in_app(client, _run)
    assert observed_statuses == ["Initiating", "Initiating", "Initiating"]


# --- #4 & #5: Fravær Employee lock + Inntektsmelding state guards & SENDER grace ------


def test_inntektsmelding_draft_state_guard_and_sender_refresh_grace(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#5:
    - update_inntektsmelding_draft refuses edits/status resets while SENDT_NAV/GODKJENT_NAV
      (allowing explicit Endring only when not SENDER/USIKKER and status is unchanged).
    - refresh_nav_inntektsmelding_status refuses resetting a fresh (<5 min) SENDER draft
      back to klar, and allows reset once stale (>5 min).
    """
    company = signed_in_company(client)
    cid = int(company["id"])

    async def _run(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        comp.orgnr = "999888777"
        emp = Employee(
            company_id=cid,
            full_name="Kari Nordmann",
            fnr_encrypted=b"enc-w8-dummy",
            fnr_hmac="a" * 64,
            fnr_masked="010190*****",
        )
        db.add(emp)
        await db.flush()
        draft = InntektsmeldingDraft(
            company_id=cid,
            employee_id=emp.id,
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            first_absence_day=date(2026, 2, 1),
            calculated_monthly_income=Decimal("45000.00"),
            status=InntektsmeldingStatus.SENDT_NAV.value,
            nav_forespoersel_id="nav-foresp-w8",
            nav_ytelse_api="sykepenger",
            nav_status="SENDER",
            submitted_to_nav_at=utc_now(),
        )
        db.add(draft)
        await db.commit()

        # 1. Cannot edit or reset status while SENDER
        with pytest.raises(AbsenceStateError, match="under innsending"):
            await inntektsmelding_drafts.update_inntektsmelding_draft(
                db, company=comp, draft_id=draft.id, status="klar"
            )

        # 2. Cannot edit while USIKKER
        draft.nav_status = "USIKKER"
        await db.commit()
        with pytest.raises(AbsenceStateError, match="under innsending"):
            await inntektsmelding_drafts.update_inntektsmelding_draft(
                db, company=comp, draft_id=draft.id, aarsak_innsending="Endring"
            )

        # 3. GODKJENT_NAV blocks status reset and non-Endring edits, allows explicit Endring
        draft.status = InntektsmeldingStatus.GODKJENT_NAV.value
        draft.nav_status = "MOTTATT"
        await db.commit()
        with pytest.raises(AbsenceStateError, match="allerede sendt"):
            await inntektsmelding_drafts.update_inntektsmelding_draft(
                db, company=comp, draft_id=draft.id, status="utkast"
            )
        with pytest.raises(AbsenceStateError, match="Endring"):
            await inntektsmelding_drafts.update_inntektsmelding_draft(
                db, company=comp, draft_id=draft.id, contact_name="Ny Kontakt"
            )
        updated = await inntektsmelding_drafts.update_inntektsmelding_draft(
            db,
            company=comp,
            draft_id=draft.id,
            aarsak_innsending="Endring",
            contact_name="Ny Kontakt",
        )
        assert updated.aarsak_innsending == "Endring"
        assert updated.contact_name == "Ny Kontakt"

        # 4. refresh_nav_inntektsmelding_status 5-min grace on SENDER
        draft.status = InntektsmeldingStatus.SENDT_NAV.value
        draft.nav_status = "SENDER"
        draft.nav_innsending_id = None
        draft.submitted_to_nav_at = utc_now()
        await db.commit()

        async def _fake_token(*_a: Any, **_kw: Any) -> tuple[str, str]:
            return ("tok-w8", "999888777")

        async def _fake_lookup_foresp(*_a: Any, **_kw: Any) -> tuple[str | None, str | None]:
            return (None, "AKTIV")

        monkeypatch.setattr(_nav_inntektsmelding, "_call_acquire_nav_token", _fake_token)
        monkeypatch.setattr(
            _nav_inntektsmelding, "_lookup_forespoersel_at_nav", _fake_lookup_foresp
        )
        monkeypatch.setattr(
            _nav_inntektsmelding,
            "get_settings",
            lambda: SimpleNamespace(nav_im_base_url="https://nav.example"),
        )

        # Fresh SENDER (< 5 min): refused, stays SENDT_NAV / SENDER
        with pytest.raises(NavInntektsmeldingStateError, match="fortsatt under innsending"):
            await _nav_inntektsmelding.refresh_nav_inntektsmelding_status(
                db, company=comp, draft_id=draft.id
            )
        await db.refresh(draft)
        assert draft.status == InntektsmeldingStatus.SENDT_NAV.value
        assert draft.nav_status == "SENDER"

        # Stale SENDER (> 5 min): resets cleanly back to KLAR
        draft.submitted_to_nav_at = utc_now() - timedelta(minutes=10)
        await db.commit()
        refreshed = await _nav_inntektsmelding.refresh_nav_inntektsmelding_status(
            db, company=comp, draft_id=draft.id
        )
        assert refreshed.status == InntektsmeldingStatus.KLAR.value
        assert refreshed.nav_status is None

    in_app(client, _run)


# --- #6: Company closure post-commit I/O + purge commit-before-R2 + reopen guard ------


def test_reopen_company_refuses_past_retention_and_purge_commits_before_r2(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#6:
    - reopen_company refuses closed companies whose retain_until < today_in_norway().
    - purge_expired commits DB deletion BEFORE calling storage.delete so an R2 failure
      never leaves half-purged books reopenable.
    - close_company defers ZTL cancellation and immediate R2 deletes strictly until after commit.
    """
    company = signed_in_company(client)
    cid = int(company["id"])

    # Part A: reopen_company refuses past retention; purge_expired commits DB before R2 delete
    async def _run_retention(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        comp.closed_at = utc_now() - timedelta(days=365)
        comp.retain_until = closure.today_in_norway() - timedelta(days=1)
        comp.logo_storage_key = "2026/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.png"
        await db.commit()

        with pytest.raises(ReopenBlockedError, match="oppbevaringsfristen"):
            await closure.reopen_company(db, comp)

        r2_attempts: list[str] = []

        class _FailingStorage:
            async def delete(self, key: str) -> None:
                r2_attempts.append(key)
                raise RuntimeError("R2 unavailable")

        purged = await closure.purge_expired(db, _FailingStorage())  # type: ignore[arg-type]
        assert cid in purged
        assert any("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.png" in k for k in r2_attempts)
        # Company row MUST ALREADY BE GONE despite R2 error!
        assert await db.get(Company, cid) is None

    in_app(client, _run_retention)

    # Part B: close_company defers ZTL cancellation and R2 deletion until strictly post-commit
    c2_resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": company["organization_id"],
            "name": "Post-Commit Closure Test AS",
            "orgnr": "910000012",
        },
    )
    assert c2_resp.status_code == 201, c2_resp.text
    cid2 = int(c2_resp.json()["id"])
    events: list[str] = []

    async def _fake_collect(_db: AsyncSession, company_id: int) -> list[tuple[str, str]]:
        assert company_id == cid2
        return [("999000111", "ztl-sub-1")]

    async def _fake_cancel(targets: Any, *, company_id: int) -> None:
        events.append(f"ztl_cancel:{company_id}:{len(targets)}")

    class _RecordingStorage:
        async def delete(self, key: str) -> None:
            events.append(f"r2_delete:{key}")

    monkeypatch.setattr(open_banking, "collect_company_subscription_targets", _fake_collect)
    monkeypatch.setattr(open_banking, "cancel_subscription_targets", _fake_cancel)

    async def _run_post_commit(db: AsyncSession) -> None:
        comp2 = await db.get(Company, cid2)
        assert comp2 is not None
        comp2.logo_storage_key = "2026/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.png"
        await db.commit()

        await closure.close_company(
            db,
            comp2,
            user_id=1,
            storage=_RecordingStorage(),  # type: ignore[arg-type]
        )
        # Strictly ZERO external I/O before db.commit()!
        assert events == []
        await db.commit()

    in_app(client, _run_post_commit)
    assert f"ztl_cancel:{cid2}:1" in events
    assert any(e.startswith("r2_delete:2026/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.png") for e in events)


# --- #12 & #14: Norges Bank pre-fetch outside locks & auto-purring reconciliation -----


def test_issuing_and_redate_prefetch_norgesbank_outside_locks(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#12: Foreign-currency invoice issue() and redate_invoice() call norgesbank.rate_for
    via prefetch_norgesbank_rate BEFORE acquiring SalesDocument FOR UPDATE."""
    company = signed_in_company(client)
    cid = int(company["id"])
    fx_calls: list[tuple[str, date]] = []

    async def _fake_rate_for(currency_code: str, *, on: date) -> norgesbank.Rate:
        fx_calls.append((currency_code, on))
        return norgesbank.Rate(
            currency_code=currency_code,
            quoted_on=on,
            kroner_per_unit=Decimal("11.5000"),
        )

    monkeypatch.setattr(norgesbank, "rate_for", _fake_rate_for)

    draft = create_draft(
        client,
        cid,
        buyer_name="Euro Kunde GmbH",
        buyer_country="DE",
        currency_code="EUR",
        issue_date="2026-02-10",
        due_date="2026-02-24",
        lines=[
            {
                "description": "Rådgivning",
                "quantity": "1",
                "unit_price": "100.00",
                "tax_code": "52",
            }
        ],
    )
    issued_resp = issue(client, cid, draft["id"])
    assert issued_resp.status_code == 201, issued_resp.text
    issued = issued_resp.json()
    assert issued["currency_code"] == "EUR"
    assert Decimal(str(issued["exchange_rate"])) == Decimal("11.5000")
    assert ("EUR", date(2026, 2, 10)) in fx_calls

    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

    async def _run_redate(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        res = await faktura_redate.change_issue_date(
            db,
            storage,
            company=comp,
            document_pk=int(issued["id"]),
            new_issue_date=date(2026, 2, 12),
            today=date(2026, 2, 15),
        )
        assert res.replacement.issue_date == date(2026, 2, 12)
        assert res.replacement.exchange_rate == Decimal("11.5000")

    in_app(client, _run_redate)
    assert ("EUR", date(2026, 2, 12)) in fx_calls


def test_auto_purring_orphaned_staged_send_preview_and_manual_reconcile(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#14:
    - preview_due_auto_purring marks an invoice with an orphaned staged SENDT log (-doc.id)
      as allowed=False with a clear manual-recovery explanation.
    - Manual create_reminder automatically re-links the orphaned -doc.id log to reminder.id.
    - run_due_auto_purring rebuilds email_map under the sweep lock so newly updated emails send.
    """
    company = signed_in_company(client)
    cid = int(company["id"])
    verify_latest_email(client)
    _configure_eea_smtp(monkeypatch)

    draft = create_draft(
        client,
        cid,
        buyer_name="Purring W8 AS",
        buyer_email="purring-w8@example.no",
        issue_date="2026-01-01",
        due_date="2026-01-15",
    )
    issued_resp = issue(client, cid, draft["id"])
    assert issued_resp.status_code == 201, issued_resp.text
    issued = issued_resp.json()
    doc_id = int(issued["id"])
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

    async def _run_orphan_and_reconcile(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        await auto_purring.upsert_auto_purring_plan(
            db,
            company=comp,
            enabled=True,
            reminder_days_after_due=7,
            purring_days_after_due=14,
            inkassovarsel_days_after_due=28,
            include_default_interest=False,
            auto_email_via_eea=True,
        )
        orphan = DocumentEmailLog(
            company_id=cid,
            document_kind=DocumentEmailKind.PURRING.value,
            document_ref_id=-doc_id,
            recipient_email="purring-w8@example.no",
            subject="Purring",
            status=DocumentEmailStatus.SENDT.value,
        )
        db.add(orphan)
        await db.flush()
        orphan_id = orphan.id

        # Preview MUST surface the orphaned staged send as allowed=False
        prev = await auto_purring.preview_due_auto_purring(
            db, company=comp, today=date(2026, 2, 10)
        )
        assert len(prev.items) == 1
        assert prev.items[0].allowed is False
        assert prev.items[0].blocking_reason is not None
        assert "opprett purringen manuelt" in prev.items[0].blocking_reason.lower()

        # Manual create_reminder reconciles -doc_id -> reminder.id!
        rec = await reminder_service.create_reminder(
            db,
            storage,
            company=comp,
            document_pk=doc_id,
            kind=ReminderKind.PURRING,
            sent_date=date(2026, 2, 10),
        )
        reloaded = await db.get(DocumentEmailLog, orphan_id)
        assert reloaded is not None
        assert reloaded.document_ref_id == rec.reminder.id

    in_app(client, _run_orphan_and_reconcile)

    # Also test post-lock email_map rebuild when party email is populated after pre-preview
    async def _seed_party_without_email(db: AsyncSession) -> int:
        comp = await db.get(Company, cid)
        assert comp is not None
        p = await ledger_parties.create_party(
            db,
            company=comp,
            party_type=PartyType.KUNDE,
            name="Sen Epost AS",
            orgnr="910000012",
            address_line="Storgata 2",
            postal_code="0155",
            city="Oslo",
            email=None,
        )
        return p.id

    party_id = in_app(client, _seed_party_without_email)

    draft2 = create_draft(
        client,
        cid,
        party_id=party_id,
        buyer_name="Sen Epost AS",
        issue_date="2026-01-01",
        due_date="2026-01-15",
    )
    issued2_resp = issue(client, cid, draft2["id"])
    assert issued2_resp.status_code == 201, issued2_resp.text
    issued2 = issued2_resp.json()
    doc2_id = int(issued2["id"])
    sent_to: list[str] = []

    def _capture_smtp(msg: Any, _cfg: Any) -> None:
        sent_to.append(str(msg["To"]))

    monkeypatch.setattr(doc_mail, "_deliver_smtp", _capture_smtp)
    orig_preview = auto_purring.preview_due_auto_purring
    call_count = 0

    async def _preview_populates_email(db: AsyncSession, **kwargs: Any) -> Any:
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            # Simulate customer email added between unlocked pre-check and locked re-preview!
            doc2 = await db.get(SalesDocument, doc2_id)
            assert doc2 is not None and doc2.party_id == party_id
            party = await db.get(Party, party_id)
            assert party is not None
            party.email = "ny-epost@example.no"
            await db.flush()
        return await orig_preview(db, **kwargs)

    monkeypatch.setattr(auto_purring, "preview_due_auto_purring", _preview_populates_email)

    async def _run_sweep(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        res = await auto_purring.run_due_auto_purring(
            db, storage, company=comp, today=date(2026, 2, 10), manual=False
        )
        assert res.skipped_missing_email_document_ids == ()
        assert len(res.created) == 1
        assert res.created[0].email_sent is True

    in_app(client, _run_sweep)
    assert sent_to == ["ny-epost@example.no"]


# --- Structural lock-ordering (#4, #7, #10, #11, #12, #13, #14) & dedup (#24-#26) -----


def test_wave8_structural_locks_and_no_http_under_locks() -> None:
    """Verify canonical lock orders & zero external HTTP under locks across Wave 8 targets."""
    # #4: fravaer Employee FOR UPDATE across all mutators + NAV refund
    assert "select(Employee.id)" in inspect.getsource(fravaer_absences._lock_employee_for_absences)
    for fravaer_fn in (
        fravaer_absences.create_absence,
        fravaer_absences.update_absence,
        fravaer_absences.delete_absence,
        fravaer_absences.approve_absence,
        fravaer_absences.reject_absence,
        inntektsmelding_drafts.create_nav_refund_from_absence,
    ):
        assert "_lock_employee_for_absences" in inspect.getsource(fravaer_fn)
    assert "populate_existing=True" in inspect.getsource(
        fravaer_absences._recompute_employee_sick_periods
    )

    # #5: _nav_inntektsmelding _lock_draft_row + release_db_before_io
    nav_submit_src = inspect.getsource(_nav_inntektsmelding.submit_inntektsmelding_to_nav)
    assert nav_submit_src.count("_lock_draft_row(") >= 5
    nav_refresh_src = inspect.getsource(_nav_inntektsmelding.refresh_nav_inntektsmelding_status)
    assert nav_refresh_src.index("release_db_before_io") < nav_refresh_src.index("_lock_draft_row(")

    # #7: ZTL webhooks & approvals lock canonical PaymentBatch -> BankPaymentInstruction
    wh_src = inspect.getsource(ztl_webhooks.process_ztl_webhook_event)
    assert "with_for_update()" in wh_src
    assert "populate_existing=True" in wh_src
    assert "PaymentBatch.id" in wh_src
    for approval_fn in (
        ztl_approvals.approve_payment_instructions,
        ztl_approvals.refresh_payment_instruction_status,
        ztl_approvals.cancel_payment_instruction,
    ):
        assert "release_db_before_io" in inspect.getsource(approval_fn)

    # #10: Company -> PayrollRun -> TimesheetPeriod
    pt_src = inspect.getsource(payroll_transfer.transfer_timesheet_to_payroll)
    assert pt_src.index("_lock_open_company(db, company)") < pt_src.index("select(PayrollRun.id)")
    assert pt_src.index("select(PayrollRun.id)") < pt_src.index("get_timesheet_period")
    assert "populate_existing=True" in pt_src
    del_pr_src = inspect.getsource(lonn_drafts.delete_payroll_run_draft)
    assert del_pr_src.index("select(Company.id)") < del_pr_src.index("select(PayrollRun.id)")

    # #11: FinancialYear (ASC) -> Journal in all 4 modules
    opp_s_src = inspect.getsource(oppgjor_settlement._find_standing_duplicate_settlement)
    assert opp_s_src.index("select(Company.id)") < opp_s_src.index("ensure_financial_year")
    assert opp_s_src.index("ensure_financial_year") < opp_s_src.index("select(Journal.id)")
    opp_z_src = inspect.getsource(oppgjor_zreport._find_standing_duplicate_z_report)
    assert "lock_company_for_oppgjor(db, company, settlement_date)" in opp_z_src
    st_src = inspect.getsource(lager_stocktake.reverse_stocktake_voucher)
    assert st_src.index("ensure_financial_year") < st_src.index("select(Journal.id)")
    rev_src = inspect.getsource(leverandor_revaluation.reverse_fx_revaluation)
    assert rev_src.index("ensure_financial_year") < rev_src.index("select(Journal.id)")

    # #12: amelding/service.py:submit acquires Maskinporten token BEFORE Company lock
    # and commits AmeldingSubmission BEFORE R2 upload & Skatteetaten submit
    am_src = inspect.getsource(amelding_service.submit)
    assert am_src.index("get_access_token") < am_src.index("verify_amelding_post_io_access")
    assert am_src.index("await db.commit()") < am_src.index("storage.save(")
    assert am_src.index("storage.save(") < am_src.index("submit_amelding(")
    # #12 & #14: get_document(..., populate_existing=True) in all 4 invoice paths
    assert "populate_existing" in inspect.signature(faktura_common.get_document).parameters
    assert "populate_existing=True" in inspect.getsource(reminder_service.create_reminder)
    assert "populate_existing=True" in inspect.getsource(etterfakturering.execute_etterfaktura)
    assert "populate_existing=True" in inspect.getsource(faktura_redate.change_issue_date)
    assert "populate_existing=True" in inspect.getsource(
        faktura_validation.lock_draft_with_prefetched_rate
    )
    assert "lock_draft_with_prefetched_rate" in inspect.getsource(faktura_issuing.issue)

    # #13: amelding/elsewhere locks Company FOR NO KEY UPDATE in all 3 writers
    for elsewhere_fn in (
        amelding_elsewhere.record_filed_elsewhere,
        amelding_elsewhere.sync_elsewhere_from_a07_months,
        amelding_elsewhere.withdraw_filed_elsewhere,
    ):
        src = inspect.getsource(elsewhere_fn)
        assert "select(Company)" in src
        assert "with_for_update(key_share=True)" in src
    w_src = inspect.getsource(amelding_elsewhere.withdraw_filed_elsewhere)
    assert w_src.index("select(Company)") < w_src.index("select(AmeldingSubmission)")
    assert "populate_existing=True" in w_src


def test_wave8_dedup_and_dead_exports_cleaned() -> None:
    """#24, #25, #26: Verify removed duplicate/dead symbols and shared helper behavior."""
    # #24: FX parser dedup & wrapper removal
    assert not hasattr(ztl_booking, "_parse_exchange_rate_decimal")
    assert not hasattr(ztl_booking, "_expected_nok_band")
    assert _booking_guards.parse_fx_rate("11,45") == Decimal("11.45")
    assert _booking_guards.parse_fx_rate(" 10.25 ") == Decimal("10.25")
    assert _booking_guards.parse_fx_rate(None) is None
    assert _booking_guards.parse_fx_rate("") is None
    assert _booking_guards.parse_fx_rate("0") is None
    assert _booking_guards.parse_fx_rate("-2.5") is None
    assert _booking_guards.parse_fx_rate("invalid") is None

    # #25: Dead MIME exports removed from domain.faktura.portal
    assert not hasattr(faktura_portal, "__all_mime_exports__")
    assert not hasattr(faktura_portal, "CSV_CONTENT_TYPE")
    assert not hasattr(faktura_portal, "ODS_CONTENT_TYPE")
    assert not hasattr(faktura_portal, "XLSX_CONTENT_TYPE")

    # #26: 5 duplicate backend domain helpers consolidated
    assert not hasattr(leverandor_service, "_validate_currency")
    assert faktura_validation.validate_currency(" eur ") == "EUR"
    with pytest.raises(UnsupportedCurrencyError):
        faktura_validation.validate_currency("ZZZ")

    assert not hasattr(recurring_templates, "_check_language")
    assert faktura_validation.validate_language(" EN ") == "en"
    with pytest.raises(InvalidLanguageError):
        faktura_validation.validate_language("de")

    assert not hasattr(crm_service, "_get_party")

    assert not hasattr(bilag_zip, "_is_junk_member")
    assert not hasattr(bilag_zip, "_JUNK_NAMES")
    assert saft_archive.is_junk_zip_member(
        zipfile.ZipInfo("__MACOSX/._foo.pdf"), "__MACOSX/._foo.pdf"
    )
    assert saft_archive.is_junk_zip_member(zipfile.ZipInfo("Thumbs.db"), "Thumbs.db")
    assert not saft_archive.is_junk_zip_member(zipfile.ZipInfo("bilag.pdf"), "bilag.pdf")

    assert not hasattr(reise_autopass, "_detect_delimiter")
    assert firmakort_parsers.detect_csv_delimiter("Dato;Tekst;Beløp") == ";"
    assert firmakort_parsers.detect_csv_delimiter("Date,Text,Amount") == ","
    assert firmakort_parsers.detect_csv_delimiter("Date\tText\tAmount") == "\t"
    assert firmakort_parsers.detect_csv_delimiter("plain") == ";"
