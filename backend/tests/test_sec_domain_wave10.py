"""Wave 10 domain security, concurrency, lock-ordering, post-commit I/O, and cleanup tests.

Covers all 11 Wave 10 domain-core tasks (#2, #18, #19, #20, #21, #22, #23, #24, #37, #38, #45)
from Audit #9 (#295 / #297 / #298).
"""

from __future__ import annotations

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

from myntos.aksjonaer.xmlwriter import prefill as aksjonaer_prefill
from myntos.api.deps import get_document_storage
from myntos.core import clock as core_clock
from myntos.core import doc_mail, xml_safe
from myntos.db.session import (
    get_session,
    has_active_tx_locks,
    has_uncommitted_writes,
)
from myntos.db.session import release_db_before_io as orig_release_db
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.arsoppgjor import closing as arsoppgjor_closing
from myntos.domain.avstemming import skatt_booking
from myntos.domain.bank import camt
from myntos.domain.bank.errors import OpenBankingConflictError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentFeeAgreement,
    BankPaymentInstruction,
)
from myntos.domain.faktura import _portal_attachments as portal_attachments
from myntos.domain.faktura import logo as faktura_logo
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.faktura import portal_delivery
from myntos.domain.faktura import reminders as faktura_reminders
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.mass import auto_purring
from myntos.domain.faktura.models import (
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringInvoice,
    RecurringRunTrigger,
    SalesDocument,
)
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.faktura.recurring import runner as recurring_runner
from myntos.domain.faktura.service import validation as faktura_validation
from myntos.domain.fravaer import _nav_inntektsmelding, nav_sync
from myntos.domain.fravaer.errors import NavInntektsmeldingRemoteError
from myntos.domain.fravaer.models import (
    InntektsmeldingDraft,
    InntektsmeldingStatus,
    InntektsmeldingYtelse,
    NavApiFamily,
    NavForespoersel,
)
from myntos.domain.konsern import reports as konsern_reports
from myntos.domain.ledger.models import Account, Company, CompanyBankAccount, Party, PartyType
from myntos.domain.lonn.models import Employee
from myntos.domain.mottak import autopost as mottak_autopost
from myntos.domain.mottak.autopost import evaluation as autopost_evaluation
from myntos.domain.mottak.autopost import types as autopost_types
from myntos.domain.mva import melding as mva_melding
from myntos.domain.mva import registration as mva_registration
from myntos.domain.notifications import mva_threshold
from myntos.domain.peppol import ubl_reader
from myntos.domain.peppol.models import PeppolRegistration
from myntos.domain.skatt_ekstra import _common as skatt_ekstra_common
from myntos.domain.skatt_ekstra.migrering import parties_csv, products_csv
from myntos.domain.skatt_ekstra.regneark_import import sales_invoices as spreadsheet_sales
from myntos.domain.skatt_ekstra.toll import csv_zip as toll_csv_zip
from myntos.domain.tilbud import pdf as tilbud_pdf
from myntos.domain.timer.models import Project
from myntos.integrations import ademico, norgesbank, peppol_smp
from myntos.integrations.nav import foreldrepenger as nav_fp
from myntos.integrations.nav import sykepenger as nav_syk
from myntos.integrations.nav.errors import NavLpsError
from myntos.integrations.ztl.types import (
    PsuContext,
    ZtlCancellationResult,
    ZtlPaymentStatus,
)
from myntos.integrations.ztl_service import approvals as ztl_approvals
from myntos.skattemelding import envelope as skatt_envelope
from myntos.skattemelding import personlig as skatt_personlig
from myntos.skattemelding import xmlwriter as skatt_xmlwriter
from myntos.storage.base import ObjectNotFoundError
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_kontoplan import in_app

# Minimal valid baseline 1x1 JPEG bytes for logo upload/delete tests.
_TINY_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300030202020202030202020303030304"
    "060404040404080606050609080a0a090809090a0c0f0c0a0b0e0b09090d110d0e0f101011100a0c"
    "12131210130f101010ffc0000b080001000101011100ffc400140001000000000000000000000000"
    "00000009ffc40014100100000000000000000000000000000000ffda0008010100003f00d2cf20ffd9"
)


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
        external_consent_id=f"cons-w10-{cid}",
        bic="DNBANOKKXXX",
    )
    db.add(consent)
    await db.flush()
    acct = BankConnectedAccount(
        company_id=cid,
        consent_id=consent.id,
        company_bank_account_id=ba.id,
        provider="ztl",
        external_account_id=f"acct-w10-{cid}",
        bban="12345678903",
        currency="NOK",
    )
    db.add(acct)
    await db.flush()
    return consent.id, acct.id


async def _seed_customer(db: AsyncSession, cid: int, *, orgnr: str | None = None) -> int:
    acc_1500 = await db.scalar(
        select(Account).where(Account.company_id == cid, Account.account_number == "1500")
    )
    assert acc_1500 is not None
    party = Party(
        company_id=cid,
        party_type=PartyType.KUNDE,
        party_id=f"K-W10-{orgnr or '1'}",
        name="Kunde Wave10 AS",
        orgnr=orgnr,
        address_line="Kundegata 10",
        postal_code="0155",
        city="Oslo",
        email="kunde10@example.no",
        balance_account_id=acc_1500.id,
    )
    db.add(party)
    await db.flush()
    return party.id


# --- #2: ZTL refresh_fx_quote unconditional re-lock & clean TX release before initiate ---


def test_ztl_refresh_fx_quote_refuses_completed_on_cancel_error_and_commits_before_initiate(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """refresh_fx_quote re-locks old instruction and releases writes/locks before ZTL HTTP."""
    cid = int(signed_in_company(client)["id"])

    async def _seed(db: AsyncSession) -> tuple[int, int, int]:
        consent_id, acct_id = await _seed_ztl_consent_and_account(db, cid)
        now = datetime.now(UTC)
        rows = [
            BankPaymentInstruction(
                company_id=cid,
                consent_id=consent_id,
                connected_account_id=acct_id,
                provider="ztl",
                kind="cross_border",
                status="Unsigned",
                end_to_end_id=f"W10-FX-{idx}",
                source_account="12345678903",
                external_payment_id=ext_id,
                creditor_name="Vendor EU",
                creditor_account="DE89370400440532013000",
                creditor_country="DE",
                amount=Decimal("100.00"),
                currency="EUR",
                due_date=date.today(),
                created_at=now,
                updated_at=now,
            )
            for idx, ext_id in enumerate(("ztl-err-race", "ztl-auth-req", None), start=1)
        ]
        db.add_all(rows)
        await db.flush()
        return rows[0].id, rows[1].id, rows[2].id

    id_err, id_auth, id_local = in_app(client, _seed)

    initiate_calls: list[tuple[bool, bool, str]] = []

    async def _fake_initiate(db: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        # Must NEVER enter initiate_payments with uncommitted writes or row locks held.
        initiate_calls.append(
            (
                has_uncommitted_writes(db),
                has_active_tx_locks(db),
                kwargs["items"][0].end_to_end_id,
            )
        )
        return SimpleNamespace(
            instructions=(
                SimpleNamespace(id=999, external_payment_id="ztl-new", status="Unsigned"),
            ),
            redirect_url="https://bank.example/sca",
        )

    monkeypatch.setattr(ztl_approvals, "initiate_payments", _fake_initiate)

    class _ErrorAfterCompletedClient:
        async def list_supported_banks(self, *_a: Any, **_kw: Any) -> list[Any]:
            return []

        async def cancel_payment(self, *, payment_id: str, **_kw: Any) -> ZtlCancellationResult:
            # Concurrent webhook marks the payment Completed while cancel returns conflict error.
            async with _other_session(client) as wdb:
                await wdb.execute(
                    update(BankPaymentInstruction)
                    .where(BankPaymentInstruction.external_payment_id == payment_id)
                    .values(status="Completed")
                )
            raise OpenBankingConflictError("bank rejected cancel")

    class _AuthRequiredClient:
        async def list_supported_banks(self, *_a: Any, **_kw: Any) -> list[Any]:
            return []

        async def cancel_payment(self, *, payment_id: str, **_kw: Any) -> ZtlCancellationResult:
            return ZtlCancellationResult(
                cancellation_id="canc-auth-1",
                cancellation_request_status="AUTHORIZATION_REQUIRED",
                current_status=ZtlPaymentStatus(
                    status="Unsigned",
                    status_reason=None,
                    status_reason_text=None,
                    timestamp=datetime.now(UTC),
                ),
            )

    psu = PsuContext(ip_address="127.0.0.1", user_agent="pytest")

    # 1. cancel_payment raises after concurrent Completed webhook -> MUST refuse, 0 initiate calls.
    async def _case_cancel_error_completed(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        with pytest.raises(OpenBankingConflictError):
            await ztl_approvals.refresh_fx_quote(
                db,
                company=company,
                instruction_id=id_err,
                psu=psu,
                creditor_street="Hauptstr",
                creditor_building_number="1",
                creditor_city="Berlin",
                creditor_post_code="10115",
                client=_ErrorAfterCompletedClient(),  # type: ignore[arg-type]
            )

    in_app(client, _case_cancel_error_completed)
    assert initiate_calls == []

    # 2. AUTHORIZATION_REQUIRED persists cancellation SCA metadata and aborts replacement.
    async def _case_auth_required(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        with pytest.raises(OpenBankingConflictError):
            await ztl_approvals.refresh_fx_quote(
                db,
                company=company,
                instruction_id=id_auth,
                psu=psu,
                creditor_street="Hauptstr",
                creditor_building_number="1",
                creditor_city="Berlin",
                creditor_post_code="10115",
                client=_AuthRequiredClient(),  # type: ignore[arg-type]
            )
        refreshed = await db.get(BankPaymentInstruction, id_auth)
        assert refreshed is not None
        assert refreshed.status == "Unsigned"
        assert refreshed.cancellation_status == "AUTHORIZATION_REQUIRED"

    in_app(client, _case_auth_required)
    assert initiate_calls == []

    # 3. external_payment_id=None skips cancel_payment and rolls back lock before initiate.
    initiate_calls.clear()

    async def _case_no_external_id(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        await ztl_approvals.refresh_fx_quote(
            db,
            company=company,
            instruction_id=id_local,
            psu=psu,
            creditor_street="Hauptstr",
            creditor_building_number="1",
            creditor_city="Berlin",
            creditor_post_code="10115",
            client=_AuthRequiredClient(),  # type: ignore[arg-type]
        )

    in_app(client, _case_no_external_id)
    assert len(initiate_calls) == 1
    assert initiate_calls[0][0] is False
    assert initiate_calls[0][1] is False


# --- #18: Manual auto-purring pre-locks selected SalesDocument rows ascending ------------


def test_manual_auto_purring_prelocks_selected_sales_documents_ascending(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_run_manual_auto_purring locks selected SalesDocument IDs asc before create_reminder."""
    cid = int(signed_in_company(client)["id"])
    doc_a = int(create_draft(client, cid)["id"])
    doc_b = int(create_draft(client, cid)["id"])
    issue(client, cid, doc_a)
    issue(client, cid, doc_b)
    storage = get_document_storage()

    async def _make_overdue(db: AsyncSession) -> None:
        old_due = date.today() - timedelta(days=20)
        await db.execute(
            update(SalesDocument)
            .where(SalesDocument.id.in_([doc_a, doc_b]))
            .values(due_date=old_due)
        )

    in_app(client, _make_overdue)

    events: list[str] = []
    orig_create_reminder = faktura_reminders.create_reminder

    async def _spy_create_reminder(*args: Any, **kwargs: Any) -> Any:
        events.append(f"create_reminder:{kwargs['document_pk']}")
        return await orig_create_reminder(*args, **kwargs)

    monkeypatch.setattr(faktura_reminders, "create_reminder", _spy_create_reminder)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        orig_execute = db.execute

        async def _spy_execute(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            sql = str(stmt)
            if (
                "sales_document" in sql
                and "ORDER BY sales_document.id ASC" in sql
                and getattr(stmt, "_for_update_arg", None) is not None
            ):
                events.append("prelock_sales_documents_asc")
            return await orig_execute(stmt, *args, **kwargs)

        monkeypatch.setattr(db, "execute", _spy_execute)
        res = await auto_purring._run_manual_auto_purring(
            db,
            storage,
            company=company,
            as_of=date.today(),
            document_ids=[doc_b, doc_a],
            recipient_emails=None,
            send_emails=False,
            created_by_user_id=None,
        )
        assert {rec.document_id for rec in res.created} == {doc_a, doc_b}

    in_app(client, _run)
    assert "prelock_sales_documents_asc" in events
    first_reminder_idx = next(i for i, e in enumerate(events) if e.startswith("create_reminder:"))
    assert events.index("prelock_sales_documents_asc") < first_reminder_idx


# --- #19: validation.py uses has_uncommitted_writes + rolls back lock before FX refetch ---


def test_validation_fx_prefetch_and_refetch_respect_core_writes_and_tx_locks(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """prefetch skips on refused release; refetch checks Core writes and rolls back lock."""
    cid = int(signed_in_company(client)["id"])
    doc_id = int(create_draft(client, cid)["id"])

    fx_calls: list[tuple[str, date, bool, bool]] = []

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None

        async def _fake_rate_for(currency_code: str, *, on: date) -> norgesbank.Rate:
            fx_calls.append(
                (currency_code, on, has_uncommitted_writes(db), has_active_tx_locks(db))
            )
            return norgesbank.Rate(
                currency_code=currency_code,
                quoted_on=on,
                kroner_per_unit=Decimal("11.2500"),
            )

        monkeypatch.setattr(norgesbank, "rate_for", _fake_rate_for)

        # 1. Core SQL update makes has_uncommitted_writes(db) True while db.dirty stays empty.
        await db.execute(
            update(SalesDocument)
            .where(SalesDocument.id == doc_id)
            .values(currency_code="USD", exchange_rate=None, issue_date=date(2026, 3, 15))
        )
        assert not (db.new or db.dirty or db.deleted)
        assert has_uncommitted_writes(db) is True

        # prefetch_norgesbank_rate must NOT run HTTP when release_db_before_io returns False.
        rate_blocked = await faktura_validation.prefetch_norgesbank_rate(
            db, currency_code="EUR", on=date(2026, 3, 15)
        )
        assert rate_blocked is None
        assert fx_calls == []

        # Commit the USD currency update so the next step begins clean.
        await db.commit()

        # 2. Clean session with matching prefetched_fx ("USD"), then a concurrent commit
        #    switches the draft to "EUR" right before the FOR UPDATE lock:
        #    lock_draft_with_prefetched_rate must rollback the read-only FOR UPDATE lock
        #    before calling prefetch_norgesbank_rate so has_active_tx_locks(db) is False!
        orig_scalar = db.scalar
        flipped = False

        async def _flip_currency_before_lock(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal flipped
            if not flipped and getattr(stmt, "_for_update_arg", None) is not None:
                flipped = True
                async with _other_session(client) as wdb:
                    await wdb.execute(
                        update(SalesDocument)
                        .where(SalesDocument.id == doc_id)
                        .values(currency_code="EUR")
                    )
            return await orig_scalar(stmt, *args, **kwargs)

        monkeypatch.setattr(db, "scalar", _flip_currency_before_lock)
        stale_fx = norgesbank.Rate(
            currency_code="USD",
            quoted_on=date(2026, 3, 15),
            kroner_per_unit=Decimal("10.5000"),
        )
        (
            locked_doc,
            _issue_dt,
            resolved_fx,
        ) = await faktura_validation.lock_draft_with_prefetched_rate(
            db,
            company=company,
            document_pk=doc_id,
            today=date(2026, 3, 15),
            prefetched_fx=stale_fx,
        )
        assert locked_doc.currency_code == "EUR"
        assert resolved_fx is not None
        assert resolved_fx.currency_code == "EUR"
        assert len(fx_calls) == 1
        assert fx_calls[0] == ("EUR", date(2026, 3, 15), False, False)

    in_app(client, _run)


# --- #20: NAV inntektsmelding refresh commits recovered ID & releases lock before HTTP ---


def test_nav_inntektsmelding_refresh_commits_recovery_and_releases_lock_before_http(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recovered nav_innsending_id survives NAV HTTP error and read-only lock is released."""
    cid = int(signed_in_company(client)["id"])

    async def _seed(db: AsyncSession) -> tuple[int, int]:
        company = await db.get(Company, cid)
        assert company is not None
        company.orgnr = "987654325"
        emp = Employee(
            company_id=cid,
            full_name="Kari Nordmann",
            fnr_encrypted=b"enc",
            fnr_hmac="hmac-w10-im",
            fnr_masked="020290*****",
        )
        db.add(emp)
        await db.flush()

        draft_recover = InntektsmeldingDraft(
            company_id=cid,
            employee_id=emp.id,
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            first_absence_day=date(2026, 3, 1),
            calculated_monthly_income=Decimal("52000.00"),
            status=InntektsmeldingStatus.SENDT_NAV.value,
            nav_status="USIKKER",
            nav_forespoersel_id="22222222-2222-2222-2222-222222222222",
            nav_innsending_id=None,
        )
        draft_existing = InntektsmeldingDraft(
            company_id=cid,
            employee_id=emp.id,
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            first_absence_day=date(2026, 4, 1),
            calculated_monthly_income=Decimal("52000.00"),
            status=InntektsmeldingStatus.SENDT_NAV.value,
            nav_status="MOTTATT",
            nav_forespoersel_id="33333333-3333-3333-3333-333333333333",
            nav_innsending_id="im-existing-w10",
        )
        db.add_all([draft_recover, draft_existing])
        await db.flush()
        db.add(
            NavForespoersel(
                company_id=cid,
                employee_id=emp.id,
                api_family=NavApiFamily.SYKEPENGER.value,
                nav_forespoersel_id="22222222-2222-2222-2222-222222222222",
                underenhet_orgnr="987654325",
                fnr_masked="020290*****",
                ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
                status="BESVART",
                first_absence_day=date(2026, 3, 1),
                nav_inntektsmelding_id="im-recovered-w10",
                draft_id=draft_recover.id,
            )
        )
        await db.flush()
        return draft_recover.id, draft_existing.id

    recover_id, existing_id = in_app(client, _seed)

    http_states: list[tuple[str, bool, bool]] = []

    async def _fake_token(db: AsyncSession, *_a: Any, **_kw: Any) -> tuple[str, str]:
        return ("tok-w10", "987654325")

    monkeypatch.setattr(_nav_inntektsmelding, "_call_acquire_nav_token", _fake_token)

    # 1. Recovering nav_innsending_id commits BEFORE NAV HTTP poll; transient error keeps it!
    async def _case_recover(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None

        async def _failing_poll(token: str, *, innsending_id: str, **_kw: Any) -> Any:
            http_states.append((innsending_id, has_uncommitted_writes(db), has_active_tx_locks(db)))
            raise NavLpsError("NAV midlertidig utilgjengelig", status_code=503)

        monkeypatch.setattr(nav_syk, "get_inntektsmelding", _failing_poll)

        with pytest.raises(NavInntektsmeldingRemoteError):
            await _nav_inntektsmelding.refresh_nav_inntektsmelding_status(
                db, company=company, draft_id=recover_id
            )

    in_app(client, _case_recover)
    assert http_states == [("im-recovered-w10", False, False)]

    async def _verify_survived(db: AsyncSession) -> None:
        row = await db.get(InntektsmeldingDraft, recover_id)
        assert row is not None
        assert row.nav_innsending_id == "im-recovered-w10"

    in_app(client, _verify_survived)

    # 2. Concurrent writer populates nav_innsending_id before _lock_draft_row:
    #    refresh takes the `if locked.nav_innsending_id:` branch and rolls back its
    #    read-only FOR UPDATE lock BEFORE NAV HTTP poll!
    http_states.clear()

    async def _seed_concurrent_case(db: AsyncSession) -> None:
        await db.execute(
            update(InntektsmeldingDraft)
            .where(InntektsmeldingDraft.id == existing_id)
            .values(nav_innsending_id=None)
        )
        db.add(
            NavForespoersel(
                company_id=cid,
                api_family=NavApiFamily.SYKEPENGER.value,
                nav_forespoersel_id="33333333-3333-3333-3333-333333333333",
                underenhet_orgnr="987654325",
                fnr_masked="020290*****",
                ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
                status="BESVART",
                first_absence_day=date(2026, 4, 1),
                nav_inntektsmelding_id="im-stale-foresp",
                draft_id=existing_id,
            )
        )

    in_app(client, _seed_concurrent_case)

    async def _case_existing(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        orig_lock = _nav_inntektsmelding._lock_draft_row
        first_lock = True

        async def _inject_concurrent_id(
            session: AsyncSession, *, company_id: int, draft_id: int
        ) -> Any:
            nonlocal first_lock
            if first_lock:
                first_lock = False
                async with _other_session(client) as wdb:
                    await wdb.execute(
                        update(InntektsmeldingDraft)
                        .where(InntektsmeldingDraft.id == draft_id)
                        .values(nav_innsending_id="im-existing-w10")
                    )
            return await orig_lock(session, company_id=company_id, draft_id=draft_id)

        async def _ok_poll(token: str, *, innsending_id: str, **_kw: Any) -> Any:
            http_states.append((innsending_id, has_uncommitted_writes(db), has_active_tx_locks(db)))
            return SimpleNamespace(status="GODKJENT", feilkode=None, feilmelding=None)

        monkeypatch.setattr(_nav_inntektsmelding, "_lock_draft_row", _inject_concurrent_id)
        monkeypatch.setattr(nav_syk, "get_inntektsmelding", _ok_poll)

        updated = await _nav_inntektsmelding.refresh_nav_inntektsmelding_status(
            db, company=company, draft_id=existing_id
        )
        assert updated.nav_status == "GODKJENT"

    in_app(client, _case_existing)
    assert http_states == [("im-existing-w10", False, False)]


# --- #21: NAV sync pre-reads underenhet + max_lope before HTTP and phases upserts --------


def test_nav_sync_reads_metadata_before_http_and_phases_multi_family_upserts(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """sync_nav_forespoersler and sync_nav_sykmeldinger complete all HTTP before DB upserts."""
    cid = int(signed_in_company(client)["id"])

    async def _set_orgnr(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.orgnr = "987654325"

    in_app(client, _set_orgnr)

    events: list[str] = []

    async def _fake_sysuser(*_a: Any, **_kw: Any) -> Any:
        return SimpleNamespace(external_ref="sys-w10")

    class _FakeTokenProvider:
        async def get_access_token(self, scopes: list[str], **_kw: Any) -> str:
            events.append(f"token:{scopes[0]}")
            return f"tok-{scopes[0]}"

    async def _spy_release(db: AsyncSession) -> bool:
        events.append(
            f"release:writes={has_uncommitted_writes(db)}:locks={has_active_tx_locks(db)}"
        )
        return bool(await orig_release_db(db))

    async def _fake_syk_foresp(*_a: Any, **_kw: Any) -> list[Any]:
        events.append("http:sykepenger")
        return [
            SimpleNamespace(
                nav_referanse_id="syk-ref-w10",
                loepenr=10,
                orgnr="987654325",
                fnr="01019012345",
                forespoersel_type="ARBEIDSGIVERINITIERT",
                status="AKTIV",
                first_absence_day=date(2026, 3, 1),
                inntektsdato=date(2026, 3, 1),
                periods=(),
                egenmeldinger=(),
                nav_inntektsmelding_id=None,
                created_at=datetime.now(UTC),
            )
        ]

    async def _fake_fp_foresp(*_a: Any, **_kw: Any) -> list[Any]:
        events.append("http:foreldrepenger")
        return [
            SimpleNamespace(
                forespoersel_id="fp-ref-w10",
                loepenr=20,
                orgnr="987654325",
                soeker_fnr="01019012345",
                ytelse=InntektsmeldingYtelse.FORELDREPENGER.value,
                ytelse_raw="FORELDREPENGER",
                status="AKTIV",
                startdato=date(2026, 4, 1),
                nav_inntektsmelding_id=None,
                created_at=datetime.now(UTC),
            )
        ]

    async def _fake_sykm(*_a: Any, **_kw: Any) -> list[Any]:
        events.append("http:sykmeldinger")
        return []

    monkeypatch.setattr(nav_sync, "is_nav_lps_configured", lambda *_a, **_kw: True)
    monkeypatch.setattr(nav_sync, "release_db_before_io", _spy_release)
    monkeypatch.setattr(systemuser_service, "approved_for_resource", _fake_sysuser)
    monkeypatch.setattr(nav_sync, "get_token_provider", lambda *_a, **_kw: _FakeTokenProvider())
    monkeypatch.setattr(nav_syk, "fetch_forespoersler", _fake_syk_foresp)
    monkeypatch.setattr(nav_fp, "fetch_forespoersler", _fake_fp_foresp)
    monkeypatch.setattr(nav_syk, "fetch_sykmeldinger", _fake_sykm)

    async def _run_foresp(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        orig_add = db.add

        def _spy_add(instance: Any, *args: Any, **kwargs: Any) -> None:
            events.append(f"db_add:{type(instance).__name__}")
            orig_add(instance, *args, **kwargs)

        monkeypatch.setattr(db, "add", _spy_add)
        res = await nav_sync.sync_nav_forespoersler(
            db, company, api_families=["sykepenger", "foreldrepenger"]
        )
        assert res.fetched_count == 2
        assert res.created_count == 2

    in_app(client, _run_foresp)
    # Both HTTP fetches must finish BEFORE any NavForespoersel db.add upsert, and every
    # release_db_before_io must see zero uncommitted writes and zero locks.
    assert "http:sykepenger" in events and "http:foreldrepenger" in events
    first_add = next(i for i, e in enumerate(events) if e.startswith("db_add:"))
    assert events.index("http:sykepenger") < first_add
    assert events.index("http:foreldrepenger") < first_add
    releases = [e for e in events if e.startswith("release:")]
    assert len(releases) == 2
    assert all(e == "release:writes=False:locks=False" for e in releases)

    # 2. sync_nav_sykmeldinger: zero DB queries between release_db_before_io and fetch_sykmeldinger
    events.clear()

    async def _run_sykm(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        orig_execute = db.execute

        async def _spy_execute(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            events.append("db_query")
            return await orig_execute(stmt, *args, **kwargs)

        monkeypatch.setattr(db, "execute", _spy_execute)
        res = await nav_sync.sync_nav_sykmeldinger(db, company)
        assert res.fetched_count == 0

    in_app(client, _run_sykm)
    rel_idx = events.index("release:writes=False:locks=False")
    http_idx = events.index("http:sykmeldinger")
    assert "db_query" not in events[rel_idx:http_idx]


# --- #22 & #38: Recurring runner pre-fetches Peppol SMP before lock & eager-loads project -


def test_recurring_runner_prefetches_smp_before_lock_and_eager_loads_project(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """execute_template pre-fetches SMP outside row lock and eager-loads template.project."""
    cid = int(signed_in_company(client)["id"])
    storage = get_document_storage()

    async def _seed(db: AsyncSession) -> tuple[int, int]:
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
        party_id = await _seed_customer(db, cid, orgnr="999888777")
        project = Project(
            company_id=cid,
            code="PRJ-W10",
            name="Wave 10 Project",
            party_id=party_id,
        )
        db.add(project)
        await db.flush()

        tmpl_send = RecurringInvoice(
            company_id=cid,
            party_id=party_id,
            project_id=project.id,
            title="EHF Auto Retainer",
            interval=RecurringInterval.MAANEDLIG.value,
            next_issue_date=date.today(),
            payment_terms_days=14,
            currency_code="NOK",
            language="nb",
            automation_mode=RecurringAutomationMode.AUTO_SEND.value,
            delivery_channel=RecurringDeliveryChannel.AUTO.value,
            active=True,
            lines_json=json.dumps(
                [
                    {
                        "description": "Abonnement",
                        "quantity": "1",
                        "unit_price": "500.00",
                        "tax_code": "0",
                    }
                ]
            ),
        )
        tmpl_draft = RecurringInvoice(
            company_id=cid,
            party_id=party_id,
            project_id=project.id,
            title="Draft With Project",
            interval=RecurringInterval.MAANEDLIG.value,
            next_issue_date=date.today(),
            payment_terms_days=14,
            currency_code="NOK",
            language="nb",
            automation_mode=RecurringAutomationMode.AUTO_UTKAST.value,
            delivery_channel=RecurringDeliveryChannel.INGEN.value,
            active=True,
            lines_json=json.dumps(
                [
                    {
                        "description": "Utkast",
                        "quantity": "1",
                        "unit_price": "250.00",
                        "tax_code": "0",
                    }
                ]
            ),
        )
        db.add_all([tmpl_send, tmpl_draft])
        await db.flush()
        return tmpl_send.id, tmpl_draft.id

    tmpl_send_id, tmpl_draft_id = in_app(client, _seed)

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-relay.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda _m, _c: {})
    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    events: list[str] = []

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None

        async def _fake_can_receive(orgnr: str, *, credit_note: bool = False) -> bool:
            events.append(
                f"smp:{orgnr}:writes={has_uncommitted_writes(db)}:locks={has_active_tx_locks(db)}"
            )
            return False  # Fallback to email so no real Ademico send runs

        orig_scalar = db.scalar

        async def _spy_scalar(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            if (
                "recurring_invoice" in str(stmt)
                and getattr(stmt, "_for_update_arg", None) is not None
            ):
                events.append("lock_template")
            return await orig_scalar(stmt, *args, **kwargs)

        monkeypatch.setattr(peppol_smp, "can_receive", _fake_can_receive)
        monkeypatch.setattr(db, "scalar", _spy_scalar)

        res = await recurring_runner.execute_template(
            db,
            storage,
            company=company,
            recurring_id=tmpl_send_id,
            trigger=RecurringRunTrigger.MANUELL,
            commit_before_delivery=True,
        )
        # #38: Project must be eager-loaded on returned template (no MissingGreenlet).
        assert res.template.project is not None
        assert res.template.project.code == "PRJ-W10"
        assert res.template.project.name == "Wave 10 Project"

        # Also verify generate_draft eager-loads template.project.
        _, draft_tmpl = await recurring_runner.generate_draft(
            db,
            company=company,
            recurring_id=tmpl_draft_id,
            trigger=RecurringRunTrigger.MANUELL,
        )
        assert draft_tmpl.project is not None
        assert draft_tmpl.project.code == "PRJ-W10"

    in_app(client, _run)
    smp_events = [e for e in events if e.startswith("smp:")]
    assert smp_events == ["smp:999888777:writes=False:locks=False"]
    assert events.index(smp_events[0]) < events.index("lock_template")


# --- #23: Spreadsheet sales invoice import pre-fetches distinct FX rates once ------------


def test_spreadsheet_sales_import_prefetches_distinct_fx_rates_before_loop(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Multi-invoice foreign-currency CSV import fetches each (ccy, date) FX once upfront."""
    cid = int(signed_in_company(client)["id"])
    storage = get_document_storage()

    async def _prep_company(db: AsyncSession) -> None:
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

    in_app(client, _prep_company)

    csv_body = (
        b"fakturanr;kunde;adresse;postnr;poststed;fakturadato;forfallsdato;valuta;"
        b"beskrivelse;antall;pris;mva_kode\n"
        b"INV-1;Euro A AS;Gate 1;0155;Oslo;2026-03-10;2026-03-24;EUR;Konsulent;1;100.00;0\n"
        b"INV-2;Euro B AS;Gate 2;0155;Oslo;2026-03-10;2026-03-24;EUR;Konsulent;1;200.00;0\n"
        b"INV-3;Dollar AS;Gate 3;0155;Oslo;2026-03-12;2026-03-26;USD;Lisens;1;50.00;0\n"
    )

    events: list[str] = []
    orig_create_draft = faktura_service.create_draft

    async def _spy_create_draft(*args: Any, **kwargs: Any) -> Any:
        events.append("create_draft")
        return await orig_create_draft(*args, **kwargs)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None

        async def _fake_rate_for(currency_code: str, *, on: date) -> norgesbank.Rate:
            events.append(
                f"fx:{currency_code}:{on.isoformat()}:"
                f"writes={has_uncommitted_writes(db)}:locks={has_active_tx_locks(db)}"
            )
            rate = Decimal("11.4000") if currency_code == "EUR" else Decimal("10.6000")
            return norgesbank.Rate(currency_code=currency_code, quoted_on=on, kroner_per_unit=rate)

        monkeypatch.setattr(norgesbank, "rate_for", _fake_rate_for)
        monkeypatch.setattr(faktura_service, "create_draft", _spy_create_draft)

        res = await spreadsheet_sales.import_sales_invoices_spreadsheet(
            db,
            storage,
            company=company,
            raw_bytes=csv_body,
            mode="utstedt",
            dry_run=False,
        )
        assert res.error_count == 0
        assert res.issued_count == 3

    in_app(client, _run)
    fx_events = [e for e in events if e.startswith("fx:")]
    # Two distinct (currency, date) pairs fetched once each, strictly BEFORE first create_draft.
    assert len(fx_events) == 2
    assert set(fx_events) == {
        "fx:EUR:2026-03-10:writes=False:locks=False",
        "fx:USD:2026-03-12:writes=False:locks=False",
    }
    first_draft_idx = events.index("create_draft")
    assert all(events.index(e) < first_draft_idx for e in fx_events)


# --- #24: Portal attachment & logo deletes defer storage.delete until commit -------------


def test_portal_attachment_and_logo_deletes_defer_storage_until_commit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rolling back delete_extra_attachment, upload_logo, or delete_logo preserves R2 blobs."""
    cid = int(signed_in_company(client)["id"])
    doc_id = int(create_draft(client, cid)["id"])
    storage = get_document_storage()

    async def _fake_normalize(content: bytes) -> bytes:
        return _TINY_JPEG

    monkeypatch.setattr(faktura_logo, "_normalize_in_child", _fake_normalize)

    # 1. Seed extra attachment + initial logo
    async def _seed(db: AsyncSession) -> tuple[int, str, str]:
        company = await db.get(Company, cid)
        assert company is not None
        att_key = await storage.save(
            content=b"%PDF-1.4 wave10", filename="att.pdf", content_type="application/pdf"
        )
        att = InvoiceExtraAttachment(
            company_id=cid,
            sales_document_id=doc_id,
            filename="att.pdf",
            content_type="application/pdf",
            size_bytes=15,
            storage_key=att_key,
            sha256="c" * 64,
        )
        db.add(att)
        logo_key = await storage.save(
            content=_TINY_JPEG, filename="logo.jpg", content_type="image/jpeg"
        )
        company.logo_storage_key = logo_key
        company.logo_content_type = "image/jpeg"
        await db.flush()
        return att.id, att_key, logo_key

    att_id, att_key, logo1_key = in_app(client, _seed)

    # 2. Rollback delete_extra_attachment + upload_logo -> BOTH old blobs MUST survive!
    async def _rollback_case(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        await portal_attachments.delete_extra_attachment(
            db, storage, company=company, document_pk=doc_id, attachment_id=att_id
        )
        await faktura_logo.upload_logo(db, storage, company=company, content=_TINY_JPEG)
        assert await storage.load(att_key) == b"%PDF-1.4 wave10"
        assert await storage.load(logo1_key) == _TINY_JPEG
        await db.rollback()

    in_app(client, _rollback_case)

    async def _assert_survived_rollback(_db: AsyncSession) -> None:
        assert await storage.load(att_key) == b"%PDF-1.4 wave10"
        assert await storage.load(logo1_key) == _TINY_JPEG

    in_app(client, _assert_survived_rollback)

    # 3. Commit delete_extra_attachment + upload_logo -> old blobs deleted strictly after commit!
    async def _commit_supersede(db: AsyncSession) -> str:
        company = await db.get(Company, cid)
        assert company is not None
        await portal_attachments.delete_extra_attachment(
            db, storage, company=company, document_pk=doc_id, attachment_id=att_id
        )
        await faktura_logo.upload_logo(db, storage, company=company, content=_TINY_JPEG)
        assert await storage.load(att_key) == b"%PDF-1.4 wave10"
        assert await storage.load(logo1_key) == _TINY_JPEG
        assert company.logo_storage_key is not None
        return company.logo_storage_key

    logo2_key = in_app(client, _commit_supersede)
    assert logo2_key != logo1_key

    async def _assert_old_gone(_db: AsyncSession) -> None:
        with pytest.raises(ObjectNotFoundError):
            await storage.load(att_key)
        with pytest.raises(ObjectNotFoundError):
            await storage.load(logo1_key)
        assert await storage.load(logo2_key) == _TINY_JPEG

    in_app(client, _assert_old_gone)

    # 4. Rollback delete_logo preserves logo2_key; commit delete_logo deletes logo2_key!
    async def _delete_logo_rollback(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        await faktura_logo.delete_logo(db, storage, company=company)
        assert await storage.load(logo2_key) == _TINY_JPEG
        await db.rollback()

    in_app(client, _delete_logo_rollback)

    async def _delete_logo_commit(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        assert await storage.load(logo2_key) == _TINY_JPEG
        await faktura_logo.delete_logo(db, storage, company=company)
        assert await storage.load(logo2_key) == _TINY_JPEG

    in_app(client, _delete_logo_commit)

    async def _assert_logo2_gone(_db: AsyncSession) -> None:
        with pytest.raises(ObjectNotFoundError):
            await storage.load(logo2_key)

    in_app(client, _assert_logo2_gone)


# --- #37: Disjoint 3-range staged_purring_ref_id encoding --------------------------------


def test_staged_purring_ref_id_disjoint_ranges_and_bounds() -> None:
    """staged_purring_ref_id has zero collision between large IDs and stage-scoped IDs."""
    # Stage-scoped range: [-999_999_999, -10_000_001]
    ref_small_1 = portal_delivery.staged_purring_ref_id(42, 1)
    ref_small_99 = portal_delivery.staged_purring_ref_id(42, 99)
    ref_max_stage = portal_delivery.staged_purring_ref_id(9_999_999, 99)
    assert ref_small_1 == -10_000_042
    assert ref_small_99 == -990_000_042
    assert ref_max_stage == -999_999_999
    assert portal_delivery.decode_staged_purring_ref_id(ref_small_1) == (42, 1)
    assert portal_delivery.decode_staged_purring_ref_id(ref_small_99) == (42, 99)
    assert portal_delivery.decode_staged_purring_ref_id(ref_max_stage) == (9_999_999, 99)

    # Legacy range: [-9_999_999, -1]
    assert portal_delivery.decode_staged_purring_ref_id(-1) == (1, None)
    assert portal_delivery.decode_staged_purring_ref_id(-42) == (42, None)
    assert portal_delivery.decode_staged_purring_ref_id(-9_999_999) == (9_999_999, None)

    # Overflow range: [-2_147_483_647, -1_000_000_001] -> NEVER collides with stage-scoped!
    ref_large_42 = portal_delivery.staged_purring_ref_id(10_000_042, 1)
    ref_large_min = portal_delivery.staged_purring_ref_id(10_000_000, 1)
    ref_seq_100 = portal_delivery.staged_purring_ref_id(42, 100)
    ref_large_max = portal_delivery.staged_purring_ref_id(1_147_483_647, 1)
    assert ref_large_42 != ref_small_1
    assert ref_large_42 == -1_010_000_042
    assert ref_large_min == -1_010_000_000
    assert ref_seq_100 == -1_000_000_042
    assert ref_large_max == -2_147_483_647
    assert portal_delivery.decode_staged_purring_ref_id(ref_large_42) == (10_000_042, None)
    assert portal_delivery.decode_staged_purring_ref_id(ref_large_min) == (10_000_000, None)
    assert portal_delivery.decode_staged_purring_ref_id(ref_seq_100) == (42, None)
    assert portal_delivery.decode_staged_purring_ref_id(ref_large_max) == (1_147_483_647, None)

    # Non-negative IDs and impossible sentinel boundary decode to (None, None)
    assert portal_delivery.decode_staged_purring_ref_id(0) == (None, None)
    assert portal_delivery.decode_staged_purring_ref_id(42) == (None, None)
    assert portal_delivery.decode_staged_purring_ref_id(-10_000_000) == (None, None)
    assert portal_delivery.decode_staged_purring_ref_id(-1_000_000_000) == (None, None)

    # Invalid arguments raise ValueError
    for bad_doc, bad_seq in ((0, 1), (-5, 1), (1_147_483_648, 1), (42, 0), (42, -1)):
        with pytest.raises(ValueError):
            portal_delivery.staged_purring_ref_id(bad_doc, bad_seq)


# --- #45: Domain duplicate helper consolidations -----------------------------------------


def test_wave10_consolidated_domain_helpers_use_canonical_implementations() -> None:
    """All 7 consolidated Wave 10 domain helper groups reference one canonical implementation."""
    # 1. XML local_name / child-lookup helpers across all 7 parsers
    for mod in (
        aksjonaer_prefill,
        camt,
        ubl_reader,
        skatt_personlig,
        skatt_xmlwriter,
    ):
        assert getattr(mod, "_local") is xml_safe.local_name, mod.__name__  # noqa: B009
    assert getattr(mva_melding, "_find") is xml_safe.find_child  # noqa: B009
    assert getattr(mva_melding, "_children") is xml_safe.find_children  # noqa: B009
    assert getattr(mva_melding, "_text") is xml_safe.child_text  # noqa: B009
    assert getattr(skatt_envelope, "_child") is xml_safe.find_child  # noqa: B009
    assert getattr(skatt_envelope, "_children") is xml_safe.find_children  # noqa: B009
    assert getattr(skatt_envelope, "_text") is xml_safe.child_text  # noqa: B009

    # 2. oslo_today across autopost and mva registration / threshold
    assert getattr(mva_registration, "oslo_today") is core_clock.oslo_today  # noqa: B009
    assert getattr(mva_threshold, "oslo_today") is core_clock.oslo_today  # noqa: B009
    assert mottak_autopost.today_oslo is core_clock.oslo_today
    assert getattr(autopost_evaluation, "today_oslo") is core_clock.oslo_today  # noqa: B009
    assert not hasattr(autopost_types, "today_oslo")

    # 3. skattemelding override-descendant helper
    assert callable(skatt_xmlwriter.has_override_descendant)
    assert not hasattr(skatt_personlig, "_has_override_descendant")

    # 4. konsern line_amount helper
    from myntos.domain.konsern import consolidation as konsern_consolidation

    assert getattr(konsern_consolidation, "_line_amount") is konsern_reports.line_amount  # noqa: B009

    # 5. faktura / tilbud PDF _quantity helper
    assert getattr(tilbud_pdf, "_quantity") is faktura_pdf._quantity  # noqa: B009

    # 6. skatt_ekstra pick_first helper
    assert getattr(parties_csv, "_pick") is skatt_ekstra_common.pick_first  # noqa: B009
    assert getattr(products_csv, "_pick") is skatt_ekstra_common.pick_first  # noqa: B009
    assert getattr(toll_csv_zip, "_pick") is skatt_ekstra_common.pick_first  # noqa: B009

    # 7. arsoppgjor / avstemming normalised_form helper
    assert (
        getattr(skatt_booking, "_normalised_form")  # noqa: B009
        is arsoppgjor_closing.normalised_form
    )
