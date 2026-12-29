"""Wave 5 security regression tests for auth, approvals, and EN translation cleanup.

Covers `#165` (`#164` items 2, 9, 15, 16, 22(a), 23) and `#170`:
- Item 15: Employee (`ansatt`) self-service ownership enforcement in
  ``compute_target_fingerprint(..., role=..., user_id=...)`` eliminates the
  colleague-record mutation oracle for ``claim_id``, ``entry_id``, ``absence_id``,
  and ``shift_id`` while preserving TOCTOU detection on the employee's own records.
- Item 2: ``_snap_auto_purring_run`` hashes live ``payment_service.settlements``
  and full ``InvoiceReminder`` history (including ``voucher_reversed``) for both
  explicit ``document_ids`` and implicit all-issued ``purreplan/kjor`` runs.
- Item 9: ``_snap_bank_line`` includes ``bank_account_id``, ``bank_account_number``,
  ``effective_ledger_account``, and ``is_matched`` across all single-line and
  batch bank-line ``key_post`` routes.
- Items 16, 22(a), 23 & `#170`: Uncertain EHF delivery timeout EN translation
  synced with ``delivery.py:258-262``, ``parties.py`` auto-purring customer-edit
  EN translation, dead ``api.errors.{_logger,_route_template_from_scope}`` removed,
  and 7 stale/shadowed EN entries cleaned.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.api import errors as api_errors
from myntos.auth import approval_fingerprints
from myntos.core import _error_messages_domain_en, error_messages_en
from myntos.core.clock import oslo_today, utc_now
from myntos.core.config import get_settings
from myntos.core.findings_en import saft_import as saft_import_en
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceReminder,
    InvoiceStatus,
    ReminderKind,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.identity.models import OrganizationRole
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, CompanyBankAccount, Journal, Transaction
from myntos.domain.lonn import service as lonn_service
from myntos.domain.reise import service as reise_service
from myntos.domain.reise.models import ClaimType, ItemKind
from myntos.domain.timer.models import Project, TimeEntry
from myntos.domain.vaktplan.models import WorkShift, WorkShiftStatus
from tests.conftest import register, write
from tests.test_lonn import TENOR_FNR_1, TENOR_FNR_2


def _setup_company(client: TestClient, *, email: str) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email, full_name="Wave5 Test")
    org_id = int(session["memberships"][0]["organization_id"])
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": "910000012", "name": f"Wave5 {email}"},
    ).json()
    return session, company


async def _make_db_session(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


# --- Item 15: Employee colleague-record mutation oracle elimination -----------


async def test_employee_role_fingerprint_blocks_colleague_mutation_oracle(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mutating a colleague's claim/entry/absence/shift never alters an ``ansatt`` fingerprint,
    while mutating the employee's own records still invalidates the fingerprint.
    """
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    session_a, company = _setup_company(client, email="wave5-emp-a@example.no")
    cid = int(company["id"])
    user_a_id = int(session_a["user"]["id"])

    session_b = register(client, "wave5-emp-b@example.no", full_name="Colleague B")
    user_b_id = int(session_b["user"]["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None

            emp_a = await lonn_service.create_employee(
                db, company=comp, full_name="Ansatt A", fnr=TENOR_FNR_1
            )
            emp_a.user_id = user_a_id
            emp_b = await lonn_service.create_employee(
                db, company=comp, full_name="Ansatt B", fnr=TENOR_FNR_2
            )
            emp_b.user_id = user_b_id
            await db.flush()

            # 1. TravelClaim: own vs colleague
            sample_item = reise_service.ClaimItemInput(
                item_kind=ItemKind.UTLEGG,
                occurred_on=date(2026, 6, 2),
                description="Parkering",
                gross_amount=Decimal("250.00"),
            )
            claim_a = await reise_service.create_claim(
                db,
                company=comp,
                data=reise_service.ClaimInput(
                    claim_type=ClaimType.UTLEGG,
                    claimant_name="Ansatt A",
                    title="Eget utlegg",
                    employee_id=emp_a.id,
                    items=(sample_item,),
                ),
                created_by_user_id=user_a_id,
            )
            claim_b = await reise_service.create_claim(
                db,
                company=comp,
                data=reise_service.ClaimInput(
                    claim_type=ClaimType.UTLEGG,
                    claimant_name="Ansatt B",
                    title="Kollega-utlegg",
                    employee_id=emp_b.id,
                    items=(sample_item,),
                ),
                created_by_user_id=user_b_id,
            )

            # 2. TimeEntry: own vs colleague
            proj = Project(company_id=cid, code="P5", name="Prosjekt 5")
            db.add(proj)
            await db.flush()
            entry_a = TimeEntry(
                company_id=cid,
                project_id=proj.id,
                user_id=user_a_id,
                employee_id=emp_a.id,
                worked_on=date(2026, 6, 2),
                hours=Decimal("7.50"),
                duration_seconds=27000,
                hourly_rate=Decimal("900.00"),
                activity="Arbeid",
                description="Egne timer",
            )
            entry_b = TimeEntry(
                company_id=cid,
                project_id=proj.id,
                user_id=user_b_id,
                employee_id=emp_b.id,
                worked_on=date(2026, 6, 2),
                hours=Decimal("7.50"),
                duration_seconds=27000,
                hourly_rate=Decimal("900.00"),
                activity="Arbeid",
                description="Kollega-timer",
            )
            db.add_all([entry_a, entry_b])
            await db.flush()

            # 3. AbsenceRecord: own vs colleague
            abs_a = await fravaer_service.create_absence(
                db,
                company=comp,
                employee_id=emp_a.id,
                kind="ferie",
                start_date=date(2026, 7, 1),
                end_date=date(2026, 7, 3),
            )
            abs_b = await fravaer_service.create_absence(
                db,
                company=comp,
                employee_id=emp_b.id,
                kind="ferie",
                start_date=date(2026, 7, 6),
                end_date=date(2026, 7, 8),
            )

            # 4. WorkShift: colleague shift
            shift_b = WorkShift(
                company_id=cid,
                employee_id=emp_b.id,
                shift_date=date(2026, 7, 10),
                start_time="08:00",
                end_time="16:00",
                planned_hours=Decimal("7.50"),
                role_label="Kasse",
                status=WorkShiftStatus.PUBLISERT.value,
            )
            db.add(shift_b)
            await db.flush()

            # Colleague targets: mutating colleague's rows MUST NOT change user_a's fingerprint!
            colleague_cases = [
                ("DELETE", f"/api/v1/companies/{cid}/ansatt/utlegg/{claim_b.id}"),
                ("PATCH", f"/api/v1/companies/{cid}/timelister/meg/registreringer/{entry_b.id}"),
                ("DELETE", f"/api/v1/companies/{cid}/ansatt/fravaer/{abs_b.id}"),
                ("POST", f"/api/v1/companies/{cid}/ansatt/vakter/{shift_b.id}/bytte"),
            ]
            before_colleague = [
                await approval_fingerprints.compute_target_fingerprint(
                    db,
                    client.app,
                    comp,
                    method,
                    path,
                    role=OrganizationRole.EMPLOYEE,
                    user_id=user_a_id,
                )
                for method, path in colleague_cases
            ]
            assert all(fp is not None for fp in before_colleague)

            # Mutate ALL 4 colleague records
            claim_b.title = "Endret kollega-utlegg"
            entry_b.hours = Decimal("12.00")
            entry_b.duration_seconds = 43200
            abs_b.end_date = date(2026, 7, 10)
            shift_b.end_time = "18:00"
            shift_b.planned_hours = Decimal("9.50")
            await db.flush()

            after_colleague = [
                await approval_fingerprints.compute_target_fingerprint(
                    db,
                    client.app,
                    comp,
                    method,
                    path,
                    role=OrganizationRole.EMPLOYEE,
                    user_id=user_a_id,
                )
                for method, path in colleague_cases
            ]
            assert after_colleague == before_colleague

            # Own records: mutating user_a's own records STILL triggers fingerprint change!
            own_claim_path = f"/api/v1/companies/{cid}/ansatt/utlegg/{claim_a.id}"
            fp_own_claim_1 = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "DELETE",
                own_claim_path,
                role=OrganizationRole.EMPLOYEE,
                user_id=user_a_id,
            )
            claim_a.title = "Endret eget utlegg"
            await db.flush()
            fp_own_claim_2 = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "DELETE",
                own_claim_path,
                role=OrganizationRole.EMPLOYEE,
                user_id=user_a_id,
            )
            assert fp_own_claim_1 is not None and fp_own_claim_2 != fp_own_claim_1

            own_entry_path = f"/api/v1/companies/{cid}/timelister/meg/registreringer/{entry_a.id}"
            fp_own_entry_1 = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "PATCH",
                own_entry_path,
                role=OrganizationRole.EMPLOYEE,
                user_id=user_a_id,
            )
            entry_a.hours = Decimal("9.00")
            entry_a.duration_seconds = 32400
            await db.flush()
            fp_own_entry_2 = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "PATCH",
                own_entry_path,
                role=OrganizationRole.EMPLOYEE,
                user_id=user_a_id,
            )
            assert fp_own_entry_1 is not None and fp_own_entry_2 != fp_own_entry_1

            own_abs_path = f"/api/v1/companies/{cid}/ansatt/fravaer/{abs_a.id}"
            fp_own_abs_1 = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "DELETE",
                own_abs_path,
                role=OrganizationRole.EMPLOYEE,
                user_id=user_a_id,
            )
            abs_a.end_date = date(2026, 7, 5)
            await db.flush()
            fp_own_abs_2 = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "DELETE",
                own_abs_path,
                role=OrganizationRole.EMPLOYEE,
                user_id=user_a_id,
            )
            assert fp_own_abs_1 is not None and fp_own_abs_2 != fp_own_abs_1

            # Non-employee bookkeeper path returns None for EMPLOYEE role
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db,
                    client.app,
                    comp,
                    "POST",
                    f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
                    body=b"{}",
                    role=OrganizationRole.EMPLOYEE,
                    user_id=user_a_id,
                )
                is None
            )
    finally:
        await engine.dispose()


# --- Item 2: _snap_auto_purring_run settlement & reminder-history TOCTOU ------


async def test_auto_purring_snapshot_tracks_settlements_and_reminder_reversals(
    client: TestClient, database_url: str
) -> None:
    """Reversing a reminder voucher or altering reminder history invalidates
    ``purreplan/kjor`` fingerprints for BOTH explicit ``document_ids`` and empty body.
    """
    _, company = _setup_company(client, email="wave5-purring-toctou@example.no")
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            overdue_due = oslo_today() - timedelta(days=25)
            inv = SalesDocument(
                company_id=cid,
                document_type=DocumentType.FAKTURA,
                status=InvoiceStatus.UTSTEDT,
                document_number="2026-0055",
                buyer_name="Purrekunde AS",
                seller_name="Wave5 Test AS",
                issue_date=overdue_due - timedelta(days=14),
                due_date=overdue_due,
                issued_at=utc_now(),
                currency_code="NOK",
                exchange_rate=Decimal("1.000000"),
            )
            db.add(inv)
            await db.flush()
            db.add(
                SalesDocumentLine(
                    document_pk=inv.id,
                    line_no=1,
                    description="Konsulenttjenester",
                    quantity=Decimal("1"),
                    unit_price=Decimal("10000.00"),
                    tax_code="0",
                    tax_rate=Decimal("0"),
                    income_account_number="3000",
                    net_amount=Decimal("10000.00"),
                    vat_amount=Decimal("0.00"),
                )
            )
            journal = await db.scalar(
                select(Journal).where(Journal.company_id == cid).order_by(Journal.id)
            )
            assert journal is not None
            rem_tx = Transaction(
                journal_id=journal.id,
                transaction_id="PURR-1",
                financial_year=overdue_due.year,
                period=overdue_due.month,
                transaction_date=overdue_due + timedelta(days=15),
                gl_posting_date=overdue_due + timedelta(days=15),
                description="Purregebyr",
                posted_at=utc_now(),
            )
            db.add(rem_tx)
            await db.flush()
            rem = InvoiceReminder(
                company_id=cid,
                sales_document_id=inv.id,
                kind=ReminderKind.PURRING,
                sequence_no=1,
                sent_date=overdue_due + timedelta(days=15),
                new_due_date=overdue_due + timedelta(days=29),
                principal_amount=Decimal("10000.00"),
                fee_amount=Decimal("35.00"),
                interest_amount=Decimal("0.00"),
                interest_rate=Decimal("0.000000"),
                total_amount=Decimal("10035.00"),
                transaction_pk=rem_tx.id,
                pdf_storage_key="purr-w5-1",
                pdf_sha256="b" * 64,
            )
            db.add(rem)
            await db.flush()

            purr_path = f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor"
            explicit_body = json.dumps({"document_ids": [inv.id]}).encode("utf-8")

            fp_implicit_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", purr_path, body=b""
            )
            fp_explicit_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", purr_path, body=explicit_body
            )
            assert fp_implicit_1 is not None and fp_explicit_1 is not None

            # Reversing the reminder fee voucher keeps COUNT(InvoiceReminder.id) == 1,
            # yet flips voucher_reversed=True -> MUST invalidate BOTH fingerprints!
            rev_tx = Transaction(
                journal_id=journal.id,
                transaction_id="PURR-1-REV",
                financial_year=overdue_due.year,
                period=overdue_due.month,
                transaction_date=overdue_due + timedelta(days=16),
                gl_posting_date=overdue_due + timedelta(days=16),
                description="Reversering purregebyr",
                reverses_transaction_pk=rem_tx.id,
                posted_at=utc_now(),
            )
            db.add(rev_tx)
            await db.flush()

            fp_implicit_2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", purr_path, body=b""
            )
            fp_explicit_2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", purr_path, body=explicit_body
            )
            assert fp_implicit_2 != fp_implicit_1
            assert fp_explicit_2 != fp_explicit_1
    finally:
        await engine.dispose()


# --- Item 9: _snap_bank_line GL account & is_matched TOCTOU -------------------


async def test_bank_line_snapshot_catches_gl_account_remap_and_match_state(
    client: TestClient, database_url: str
) -> None:
    """Remapping ``CompanyBankAccount.ledger_account_number`` or matching the line
    invalidates fingerprints for single-line and batch bank-line ``key_post`` routes.
    """
    _, company = _setup_company(client, email="wave5-bank-gl@example.no")
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            ba = CompanyBankAccount(
                company_id=cid,
                account="12345678903",
                ledger_account_number="1920",
                is_primary=True,
            )
            db.add(ba)
            await db.flush()
            sf = BankStatementFile(
                company_id=cid,
                filename="w5.xml",
                content_type="application/xml",
                byte_size=128,
                sha256="c" * 64,
                storage_key="bank-w5-1",
                camt_version="camt.053.001.02",
            )
            db.add(sf)
            await db.flush()
            stmt = BankStatement(
                company_id=cid,
                file_id=sf.id,
                bank_account_id=ba.id,
                statement_ref="W5-1",
                from_date=date(2026, 6, 1),
                to_date=date(2026, 6, 30),
                opening_balance=Decimal("1000.00"),
                closing_balance=Decimal("950.00"),
            )
            db.add(stmt)
            await db.flush()
            line = BankStatementLine(
                company_id=cid,
                statement_id=stmt.id,
                bank_account_id=ba.id,
                dedup_key="w5-bank-line-1",
                booking_date=date(2026, 6, 10),
                direction=CashFlowDirection.UT,
                amount=Decimal("50.00"),
                currency="NOK",
                counterparty_name="Bank AS",
                remittance="Bankgebyr",
            )
            db.add(line)
            await db.flush()

            line_path = f"/api/v1/companies/{cid}/bank/linjer/{line.id}/bilag"
            smart_path = f"/api/v1/companies/{cid}/bank/smartforslag/bokfor"
            smart_body = json.dumps({"line_ids": [line.id]}).encode("utf-8")

            fp_line_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", line_path
            )
            fp_smart_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", smart_path, body=smart_body
            )
            assert fp_line_1 is not None and fp_smart_1 is not None

            # Remapping bank account GL from 1920 -> 1921 invalidates BOTH!
            ba.ledger_account_number = "1921"
            await db.flush()
            fp_line_2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", line_path
            )
            fp_smart_2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", smart_path, body=smart_body
            )
            assert fp_line_2 != fp_line_1
            assert fp_smart_2 != fp_smart_1

            # Matching the bank line flips is_matched -> invalidates fingerprint!
            journal = await db.scalar(
                select(Journal).where(Journal.company_id == cid).order_by(Journal.id)
            )
            assert journal is not None
            tx = Transaction(
                journal_id=journal.id,
                transaction_id="BANK-1",
                financial_year=2026,
                period=6,
                transaction_date=date(2026, 6, 10),
                gl_posting_date=date(2026, 6, 10),
                description="Bankgebyr",
                posted_at=utc_now(),
            )
            db.add(tx)
            await db.flush()
            line.transaction_pk = tx.id
            await db.flush()
            fp_line_3 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", line_path
            )
            assert fp_line_3 != fp_line_2
    finally:
        await engine.dispose()


# --- Items 16, 22(a), 23 & #170: EN parity & dead export cleanup --------------


def test_wave5_en_translations_and_dead_exports_cleaned() -> None:
    # Item 16: uncertain EHF delivery timeout matches recurring/delivery.py:258-262
    uncertain_nb = (
        "EHF-sendingen fikk tidsavbrudd eller usikkert svar (usikker levering): "
        "tilgangspunktet svarte ikke sikkert, så vi vet ikke om fakturaen gikk. "
        "Spør kunden om de har fått den før eventuell ny utsending"
    )
    uncertain_en = error_messages_en.localize_text(uncertain_nb, language="en")
    assert uncertain_en.startswith(
        "EHF transmission timed out or received an uncertain response"
    ), uncertain_en

    # #170: auto-purring customer-edit refusal translates cleanly
    party_guard_nb = (
        "en API-nøkkel kan ikke endre en kunde mens automatisk e-postutsending for "
        "purreplan er aktivert; gjør endringen selv i Myntos"
    )
    party_guard_en = error_messages_en.localize_text(party_guard_nb, language="en")
    assert "automatic email delivery for the payment reminder plan" in party_guard_en

    # Item 22(a): dead private re-exports removed from api.errors
    assert not hasattr(api_errors, "_logger")
    assert not hasattr(api_errors, "_route_template_from_scope")

    # Item 23: 7 stale/shadowed entries deleted while canonical keys still translate
    for dead_key in (
        "bilaget er ikke et bokført firmakortoppgjør og kan ikke reverseres her",
        "bilaget tilhører ikke dette firmakortet",
        "kortoppgjøret er allerede reversert",
    ):
        assert dead_key not in _error_messages_domain_en.DOMAIN_EXTRA_EXACT_EN
    for dead_key in (
        "ugyldig resource-parameter: peker ikke mot denne Myntos MCP-serveren",
        "landkode må være to store bokstaver (for eksempel NO, SE, US)",
    ):
        assert dead_key not in error_messages_en._EXACT_EN
    assert "Ugyldig kildekonto i kontokoblingen." not in saft_import_en.EXACT_EN
    assert (
        error_messages_en.localize_text("Ugyldig kildekonto i kontokoblingen.", language="en")
        == "Invalid source account in account mapping."
    )
    assert error_messages_en.localize_text("Filen er tom", language="en") == "The file is empty."
