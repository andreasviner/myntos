"""Wave 6 security regression tests for auth, approvals, and EN translation cleanup.

Covers `#192` (`#191` items 6, 7, 8, 11(b), 13, 14, 15, 16, 27) and `#197`:
- Item 6: ``POST .../timer/timelister/perioder/{period_id}/overfor-lonn``
  snapshots ``EmployeeTimeSettings``, employee ``Employment`` rows, computed
  variable payroll lines, and the target draft ``PayrollRun``, and displays the
  resolved NOK total on ``/godkjenning/``.
- Item 7: ``POST .../lager/varetelling`` snapshots the target warehouse,
  ``StockItemSettings``, ``StockMovement`` rows up to ``counted_on``, product
  ``cost_price``, and live ``1460`` ledger/inventory values, and renders a clear
  warehouse/date/count summary on ``/godkjenning/``.
- Item 8: ``POST .../lonn/feriepenger-justering`` snapshots the read-only
  ``preview_feriepenger_adjustment`` deltas, voucher lines, and rate/AGA inputs,
  and displays the total NOK delta on ``/godkjenning/``.
- Item 11(b): ``auth/approvals.hold`` removes the ``OrganizationMembership``
  role fallback and fails closed (``target_fingerprint = None``) when no
  ``CompanyMembership`` exists instead of passing ``role=None``.
- Item 13: ``_snap_auto_purring_run`` hashes ``preview.as_of_date`` and the
  computed ``preview_due_auto_purring`` items so midnight rollovers invalidate
  waiting approvals.
- Item 14: ``_snap_bank_payment_instruction`` hashes ``connected_account_id``,
  ``settled_transaction_pk``, and resolved ``effective_ledger_account``.
- Item 15: ``snap_payroll_run`` hashes all ``total_*`` columns, per-line
  accruals and holiday-pay earning-year splits, ``variable_lines`` /
  ``benefit_lines`` / ``deduction_lines``, and linked ``TravelClaim`` IDs.
- Item 16: ``_snap_loan`` hashes ``interest_account_number``, ``start_date``,
  ``party_id``, and ``status``.
- Item 27 & `#197`: 8 shadowed/stale regex entries removed from
  ``core/error_messages_en.py`` while all live findings continue translating,
  and the new ``mass_purring.py`` rule-5 NB message translates cleanly to EN.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos.auth import approval_fingerprints, approval_targets, approvals
from myntos.core import error_messages_en
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankPaymentInstruction,
)
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.portal_models import AutoPurringPlan
from myntos.domain.identity.models import (
    AgentApproval,
    AgentKey,
    AgentKeyScope,
    CompanyMembership,
    OrganizationRole,
)
from myntos.domain.laan.models import CompanyLoan, LoanStatus, LoanType, RepaymentType
from myntos.domain.lager.models import (
    MovementKind,
    StockItemSettings,
    StockMovement,
    ValuationMethod,
    Warehouse,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    CompanyBankAccount,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import (
    Employment,
    PayrollRunBenefitLine,
    PayrollRunDeductionLine,
    PayrollSettings,
    PayrollVariableKind,
)
from myntos.domain.produkter.models import Product
from myntos.domain.reise import service as reise_service
from myntos.domain.reise.models import ClaimType, ItemKind
from myntos.domain.timer.models import (
    EmployeeTimeSettings,
    Project,
    TimeEntry,
    TimeEntryKind,
    TimesheetPeriod,
    TimesheetStatus,
)
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write
from tests.test_lonn import TENOR_FNR_1


def _setup_company(
    client: TestClient, *, email: str, orgnr: str = "910000012"
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email, full_name="Wave6 Test")
    org_id = int(session["memberships"][0]["organization_id"])
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Wave6 {email}"},
    ).json()
    return session, company


async def _make_db_session(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


# --- Item 6: /timer/timelister/perioder/{period_id}/overfor-lonn --------------


async def test_overfor_lonn_fingerprint_and_target_card(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rate, employment, and target-draft mutations invalidate ``overfor-lonn`` fingerprints."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    session, company = _setup_company(client, email="wave6-overfor@example.no")
    cid = int(company["id"])
    user_id = int(session["user"]["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            emp = await lonn_service.create_employee(
                db, company=comp, full_name="Time Ansatt", fnr=TENOR_FNR_1
            )
            emp.user_id = user_id
            employment = Employment(
                company_id=cid,
                employee_id=emp.id,
                arbeidsforhold_id="AF-W6-1",
                start_date=date(2026, 1, 1),
                salary_type="timeloenn",
                monthly_salary=Decimal("0.00"),
                hours_per_week=Decimal("37.50"),
                is_primary=True,
            )
            time_settings = EmployeeTimeSettings(
                company_id=cid,
                employee_id=emp.id,
                normal_hours_per_week=Decimal("37.50"),
                internal_cost_rate=Decimal("600.00"),
                hourly_wage_rate=Decimal("400.00"),
                overtime_50_rate=Decimal("600.00"),
            )
            period = TimesheetPeriod(
                company_id=cid,
                employee_id=emp.id,
                user_id=user_id,
                period_start=date(2026, 5, 1),
                period_end=date(2026, 5, 31),
                status=TimesheetStatus.GODKJENT.value,
            )
            proj = Project(company_id=cid, code="P6", name="Prosjekt 6")
            db.add(proj)
            await db.flush()
            entry_normal = TimeEntry(
                company_id=cid,
                project_id=proj.id,
                employee_id=emp.id,
                user_id=user_id,
                worked_on=date(2026, 5, 10),
                hours=Decimal("10.00"),
                hourly_rate=Decimal("1000.00"),
                entry_kind=TimeEntryKind.NORMAL.value,
                activity="Utvikling",
            )
            entry_ot = TimeEntry(
                company_id=cid,
                project_id=proj.id,
                employee_id=emp.id,
                user_id=user_id,
                worked_on=date(2026, 5, 11),
                hours=Decimal("2.00"),
                hourly_rate=Decimal("1000.00"),
                entry_kind=TimeEntryKind.OVERTID_50.value,
                activity="Overtid",
            )
            db.add_all([employment, time_settings, period, entry_normal, entry_ot])
            await db.flush()
            emp_id = emp.id
            employment_id = employment.id
            period_id = period.id
            await db.commit()
            db.expire_all()
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            time_settings_row = await db.scalar(
                select(EmployeeTimeSettings).where(
                    EmployeeTimeSettings.company_id == cid,
                    EmployeeTimeSettings.employee_id == emp_id,
                )
            )
            employment_row = await db.scalar(
                select(Employment).where(Employment.id == employment_id)
            )
            assert time_settings_row is not None and employment_row is not None

            path = f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/overfor-lonn"
            fp_empty = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=None
            )
            fp_null = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=b"null"
            )
            fp_obj = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=b"{}"
            )
            assert fp_empty is not None
            assert fp_empty == fp_null == fp_obj

            # Target description shows resolved NOK total (10*400 + 2*600 = 5 200,00 kr)
            desc = await approval_targets.describe(
                db, client.app, comp, "POST", path, role=OrganizationRole.OWNER, body=b"{}"
            )
            assert any("Overføring til lønn" in line and "5 200,00 kr" in line for line in desc)
            assert all("\u2014" not in line for line in desc)

            # Mutating EmployeeTimeSettings hourly_wage_rate invalidates fingerprint
            time_settings_row.hourly_wage_rate = Decimal("550.00")
            await db.flush()
            fp_rate = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=b"{}"
            )
            assert fp_rate != fp_empty

            # Mutating Employment invalidates fingerprint
            employment_row.monthly_salary = Decimal("65000.00")
            await db.flush()
            fp_emp = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=b"{}"
            )
            assert fp_emp != fp_rate

            # Creating a target draft PayrollRun for 2026-05 invalidates fingerprint
            draft = await lonn_service.create_payroll_run_draft(
                db, company=comp, user_id=user_id, year=2026, month=5
            )
            await db.flush()
            fp_draft = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=b"{}"
            )
            assert fp_draft != fp_emp

            # Explicit payroll_run_id path also shows the draft period in target card
            body_explicit = json.dumps({"payroll_run_id": draft.id}).encode()
            desc_explicit = await approval_targets.describe(
                db,
                client.app,
                comp,
                "POST",
                path,
                role=OrganizationRole.OWNER,
                body=body_explicit,
            )
            assert any(draft.period in line for line in desc_explicit)
    finally:
        await engine.dispose()


# --- Item 7: /lager/varetelling ----------------------------------------------


async def test_lager_varetelling_fingerprint_and_target_card(
    client: TestClient, database_url: str
) -> None:
    """Warehouse, cost, valuation, movement <= counted_on, and 1460 changes invalidate hold."""
    _, company = _setup_company(client, email="wave6-lager@example.no")
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            wh = Warehouse(company_id=cid, code="HOVED", name="Hovedlager", active=True)
            prod = Product(
                company_id=cid,
                product_number="SKU-1",
                name="Skruer",
                unit="stk",
                unit_price=Decimal("200.00"),
                cost_price=Decimal("100.00"),
            )
            db.add_all([wh, prod])
            await db.flush()

            item_set = StockItemSettings(
                company_id=cid,
                product_id=prod.id,
                track_stock=True,
                valuation_method=ValuationMethod.VEKTET_SNITT.value,
            )
            mov_before = StockMovement(
                company_id=cid,
                warehouse_id=wh.id,
                product_id=prod.id,
                movement_kind=MovementKind.MOTTAK.value,
                quantity_delta=Decimal("10.000"),
                unit_cost=Decimal("100.00"),
                moved_on=date(2026, 6, 10),
            )
            db.add_all([item_set, mov_before])
            await db.commit()

            path = f"/api/v1/companies/{cid}/lager/varetelling"
            body = json.dumps(
                {
                    "warehouse_id": wh.id,
                    "counted_on": "2026-06-30",
                    "items": [{"product_id": prod.id, "counted_qty": "8"}],
                    "post_to_ledger": True,
                }
            ).encode()

            fp_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=body
            )
            assert fp_1 is not None

            desc = await approval_targets.describe(
                db, client.app, comp, "POST", path, role=OrganizationRole.OWNER, body=body
            )
            assert len(desc) == 1
            assert "Hovedlager" in desc[0]
            assert "30.06.2026" in desc[0]
            assert "1460/4300" in desc[0]
            assert "\u2014" not in desc[0]

            # Post-count movement after counted_on must NOT cause false drift
            mov_after = StockMovement(
                company_id=cid,
                warehouse_id=wh.id,
                product_id=prod.id,
                movement_kind=MovementKind.MOTTAK.value,
                quantity_delta=Decimal("5.000"),
                unit_cost=Decimal("100.00"),
                moved_on=date(2026, 7, 5),
            )
            db.add(mov_after)
            await db.flush()
            fp_after_future = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=body
            )
            assert fp_after_future == fp_1

            # Mutating Product.cost_price changes fingerprint
            prod.cost_price = Decimal("125.00")
            await db.flush()
            fp_cost = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=body
            )
            assert fp_cost != fp_1

            # Mutating StockItemSettings.valuation_method changes fingerprint
            item_set.valuation_method = ValuationMethod.FIFO.value
            await db.flush()
            fp_val = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=body
            )
            assert fp_val != fp_cost

            # Adding a StockMovement on or before counted_on changes fingerprint
            db.add(
                StockMovement(
                    company_id=cid,
                    warehouse_id=wh.id,
                    product_id=prod.id,
                    movement_kind=MovementKind.UTTAK.value,
                    quantity_delta=Decimal("-2.000"),
                    unit_cost=Decimal("100.00"),
                    moved_on=date(2026, 6, 25),
                )
            )
            await db.flush()
            fp_mov = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=body
            )
            assert fp_mov != fp_val

            # Posting a ledger movement on account 1460 through counted_on changes fingerprint
            journal = await db.scalar(select(Journal).where(Journal.company_id == cid).limit(1))
            acct_1460 = await db.scalar(
                select(Account).where(Account.company_id == cid, Account.account_number == "1460")
            )
            if acct_1460 is None:
                acct_1460 = Account(
                    company_id=cid,
                    account_number="1460",
                    description="Innkjøpte varer for videresalg",
                    account_type=AccountType.EIENDEL,
                )
                db.add(acct_1460)
                await db.flush()
            acct_4300 = await db.scalar(
                select(Account).where(Account.company_id == cid, Account.account_number == "4300")
            )
            if acct_4300 is None:
                acct_4300 = Account(
                    company_id=cid,
                    account_number="4300",
                    description="Innkjøp av varer for videresalg",
                    account_type=AccountType.KOSTNAD,
                )
                db.add(acct_4300)
                await db.flush()
            assert journal is not None
            tx = Transaction(
                journal_id=journal.id,
                transaction_id="W6-1460",
                financial_year=2026,
                period=6,
                transaction_date=date(2026, 6, 20),
                gl_posting_date=date(2026, 6, 20),
                description="Lagerjustering",
                posted_at=utc_now(),
            )
            db.add(tx)
            await db.flush()
            db.add_all(
                [
                    TransactionLine(
                        transaction_pk=tx.id,
                        record_id="1",
                        account_id=acct_1460.id,
                        description="Varelager",
                        debit=Decimal("500.00"),
                        credit=Decimal("0.00"),
                    ),
                    TransactionLine(
                        transaction_pk=tx.id,
                        record_id="2",
                        account_id=acct_4300.id,
                        description="Varekjøp",
                        debit=Decimal("0.00"),
                        credit=Decimal("500.00"),
                    ),
                ]
            )
            await db.flush()
            fp_1460 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=body
            )
            assert fp_1460 != fp_mov
    finally:
        await engine.dispose()


# --- Item 8: /lonn/feriepenger-justering -------------------------------------


async def test_feriepenger_justering_fingerprint_and_target_card(
    client: TestClient, database_url: str, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """YTD feriepenger adjustment hashes previewed deltas/rates and renders NOK delta."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    session, company = _setup_company(client, email="wave6-fp@example.no")
    cid = int(company["id"])
    user_id = int(session["user"]["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            emp = await lonn_service.create_employee(
                db, company=comp, full_name="Ferie Ansatt", fnr=TENOR_FNR_1
            )
            db.add(
                Employment(
                    company_id=cid,
                    employee_id=emp.id,
                    arbeidsforhold_id="AF-FP-1",
                    start_date=date(2026, 1, 1),
                    salary_type="fastloenn",
                    monthly_salary=Decimal("50000.00"),
                    hours_per_week=Decimal("37.50"),
                    is_primary=True,
                )
            )
            await db.commit()
            db.expire_all()
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            draft = await lonn_service.create_payroll_run_draft(
                db, company=comp, user_id=user_id, year=2026, month=1
            )
            await lonn_service.post_payroll_run(
                db,
                LocalDocumentStorage(tmp_path / "payslips"),
                company=comp,
                payroll_run_id=draft.id,
                user_id=user_id,
            )
            await db.commit()

            path = f"/api/v1/companies/{cid}/lonn/feriepenger-justering"
            body_canon = json.dumps({"year": 2026, "target_rate": "0.1020"}).encode()
            body_norwegian = json.dumps({"year": "2026", "target_rate": "0,1020"}).encode()

            fp_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=body_canon
            )
            fp_2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=body_norwegian
            )
            assert fp_1 is not None
            assert fp_1 == fp_2

            desc = await approval_targets.describe(
                db, client.app, comp, "POST", path, role=OrganizationRole.OWNER, body=body_canon
            )
            assert len(desc) == 1
            assert "Feriepengejustering for 2026:" in desc[0]
            assert "feriepenger" in desc[0] and "AGA" in desc[0]
            assert "\u2014" not in desc[0]

            # Changing company AGA zone changes computed AGA delta -> fingerprint changes
            settings_row = await db.scalar(
                select(PayrollSettings).where(PayrollSettings.company_id == cid)
            )
            if settings_row is None:
                settings_row = PayrollSettings(company_id=cid, aga_zone="5")
                db.add(settings_row)
            else:
                settings_row.aga_zone = "5"
            await db.flush()
            fp_zone = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=body_canon
            )
            assert fp_zone != fp_1
    finally:
        await engine.dispose()


# --- Item 11(b): approvals.hold fails closed without CompanyMembership -------


async def test_approvals_hold_fails_closed_without_company_membership(
    client: TestClient, database_url: str
) -> None:
    """``approvals.hold`` never falls back to ``OrganizationMembership`` or ``role=None``."""
    session, company = _setup_company(client, email="wave6-hold@example.no")
    cid = int(company["id"])
    user_id = int(session["user"]["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            doc = SalesDocument(
                company_id=cid,
                document_type=DocumentType.FAKTURA,
                status=InvoiceStatus.UTKAST,
                document_number=None,
                issue_date=date(2026, 6, 1),
                due_date=date(2026, 6, 15),
                seller_name=comp.name,
                buyer_name="Kunde AS",
            )
            db.add(doc)
            await db.flush()

            now = utc_now()
            key = AgentKey(
                company_id=cid,
                user_id=user_id,
                name="Wave6 Key",
                connection_key_hash="0" * 64,
                connection_key_expires_at=now + timedelta(hours=1),
                expires_at=now + timedelta(days=365),
                scopes="read",
                approval_scopes="write post",
            )
            db.add(key)
            await db.commit()

            path = f"/api/v1/companies/{cid}/faktura/{doc.id}/utsted"

            def _make_request() -> Request:
                async def _receive() -> dict[str, Any]:
                    return {"type": "http.request", "body": b"", "more_body": False}

                scope: dict[str, Any] = {
                    "type": "http",
                    "asgi": {"version": "3.0"},
                    "http_version": "1.1",
                    "method": "POST",
                    "scheme": "http",
                    "path": path,
                    "raw_path": path.encode("ascii"),
                    "query_string": b"",
                    "headers": [],
                    "app": client.app,
                }
                return Request(scope, _receive)

            # Remove CompanyMembership while keeping OrganizationMembership(OWNER) intact
            await db.execute(
                delete(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == user_id,
                )
            )
            await db.commit()

            with pytest.raises(approvals.ApprovalHeld) as exc_no_membership:
                await approvals.hold(
                    _make_request(),
                    db,
                    key,
                    scope=AgentKeyScope.POST,
                    label="utstede faktura",
                    role=None,
                )
            # Must fail closed instead of falling back to org role or passing role=None
            held_row_1 = await db.get(AgentApproval, exc_no_membership.value.approval_id)
            assert held_row_1 is not None
            assert held_row_1.target_fingerprint is None

            # Restoring CompanyMembership(OWNER) restores fingerprinting
            db.add(
                CompanyMembership(
                    company_id=cid,
                    user_id=user_id,
                    role=OrganizationRole.OWNER,
                )
            )
            await db.commit()
            with pytest.raises(approvals.ApprovalHeld) as exc_with_membership:
                await approvals.hold(
                    _make_request(),
                    db,
                    key,
                    scope=AgentKeyScope.POST,
                    label="utstede faktura",
                    role=None,
                )
            held_row_2 = await db.get(AgentApproval, exc_with_membership.value.approval_id)
            assert held_row_2 is not None
            assert held_row_2.target_fingerprint is not None
    finally:
        await engine.dispose()


# --- Item 13: _snap_auto_purring_run as_of_date & computed preview -----------


async def test_auto_purring_fingerprint_changes_across_midnight(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rolling ``as_of_date`` across midnight invalidates held ``purreplan/kjor`` approvals."""
    from myntos.domain.faktura.mass import auto_purring as auto_purring_mod

    _, company = _setup_company(client, email="wave6-purring@example.no")
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            acct_1500 = await db.scalar(
                select(Account).where(Account.company_id == cid, Account.account_number == "1500")
            )
            assert acct_1500 is not None
            party = Party(
                company_id=cid,
                party_type=PartyType.KUNDE,
                party_id="C-W6-1",
                name="Purrekunde AS",
                email="purring@example.no",
                balance_account_id=acct_1500.id,
            )
            db.add(party)
            await db.flush()
            day_1 = date(2026, 8, 20)
            due = day_1 - timedelta(days=20)
            doc = SalesDocument(
                company_id=cid,
                document_type=DocumentType.FAKTURA,
                status=InvoiceStatus.UTSTEDT,
                document_number="F-PUR-1",
                issue_date=due - timedelta(days=14),
                due_date=due,
                issued_at=utc_now(),
                party_id=party.id,
                seller_name=comp.name,
                buyer_name=party.name,
            )
            db.add(doc)
            await db.flush()
            db.add(
                SalesDocumentLine(
                    document_pk=doc.id,
                    line_no=1,
                    description="Konsulenttimer",
                    quantity=Decimal("1.00"),
                    unit_price=Decimal("10000.00"),
                    tax_code="3",
                    tax_rate=Decimal("0.25"),
                    income_account_number="3000",
                    net_amount=Decimal("10000.00"),
                    vat_amount=Decimal("2500.00"),
                )
            )
            db.add(
                AutoPurringPlan(
                    company_id=cid,
                    enabled=True,
                    reminder_days_after_due=7,
                    purring_days_after_due=14,
                    inkassovarsel_days_after_due=28,
                    include_default_interest=True,
                )
            )
            await db.commit()

            path = f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor"
            explicit_body = json.dumps({"document_ids": [doc.id]}).encode()

            monkeypatch.setattr(auto_purring_mod, "today_in_norway", lambda: day_1)
            fp_imp_d1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=b"{}"
            )
            fp_exp_d1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=explicit_body
            )
            assert fp_imp_d1 is not None and fp_exp_d1 is not None
            assert fp_imp_d1 == await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=b"{}"
            )

            # Crossing midnight shifts as_of_date and overdue interest -> invalidates both
            monkeypatch.setattr(
                auto_purring_mod, "today_in_norway", lambda: day_1 + timedelta(days=1)
            )
            fp_imp_d2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=b"{}"
            )
            fp_exp_d2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=explicit_body
            )
            assert fp_imp_d2 != fp_imp_d1
            assert fp_exp_d2 != fp_exp_d1
    finally:
        await engine.dispose()


# --- Items 14, 15, 16: payment instruction, payroll run, and loan snapshots --


async def test_bank_instruction_payroll_run_and_loan_fingerprints(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Items 14, 15, 16: instruction GL/settlement, payroll sub-lines/claims, and loan fields."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    session, company = _setup_company(client, email="wave6-snaps@example.no")
    cid = int(company["id"])
    user_id = int(session["user"]["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            journal = await db.scalar(select(Journal).where(Journal.company_id == cid).limit(1))
            assert journal is not None

            # --- Item 14: _snap_bank_payment_instruction ---
            bank_acct = CompanyBankAccount(
                company_id=cid,
                label="Driftskonto",
                account="12345678903",
                ledger_account_number="1920",
            )
            consent = BankConsent(
                company_id=cid,
                provider="ztl",
                status=BankConsentStatus.AKTIV.value,
                external_consent_id="consent-w6",
            )
            db.add_all([bank_acct, consent])
            await db.flush()
            conn_acct = BankConnectedAccount(
                company_id=cid,
                consent_id=consent.id,
                company_bank_account_id=bank_acct.id,
                provider="ztl",
                external_account_id="ext-acct-w6",
                bban="12345678903",
            )
            db.add(conn_acct)
            await db.flush()
            instr = BankPaymentInstruction(
                company_id=cid,
                provider="ztl",
                connected_account_id=conn_acct.id,
                end_to_end_id="E2E-W6-1",
                source_account="12345678903",
                creditor_name="Leverandør AS",
                creditor_account="98765432101",
                amount=Decimal("2500.00"),
                due_date=date(2026, 6, 15),
                status="Completed",
            )
            db.add(instr)
            await db.flush()

            instr_path = (
                f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr.id}/bokfor"
            )
            fp_i1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", instr_path
            )
            assert fp_i1 is not None

            # Changing CompanyBankAccount.ledger_account_number changes effective_ledger_account
            bank_acct.ledger_account_number = "1921"
            await db.flush()
            fp_i2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", instr_path
            )
            assert fp_i2 != fp_i1

            # Changing settled_transaction_pk changes fingerprint
            tx = Transaction(
                journal_id=journal.id,
                transaction_id="W6-PAY-1",
                financial_year=2026,
                period=6,
                transaction_date=date(2026, 6, 15),
                gl_posting_date=date(2026, 6, 15),
                description="Betalt",
                posted_at=utc_now(),
            )
            db.add(tx)
            await db.flush()
            instr.settled_transaction_pk = tx.id
            await db.flush()
            fp_i3 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", instr_path
            )
            assert fp_i3 != fp_i2

            # Changing connected_account_id changes fingerprint
            instr.connected_account_id = None
            await db.flush()
            fp_i4 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", instr_path
            )
            assert fp_i4 != fp_i3

            # --- Item 15: snap_payroll_run ---
            emp = await lonn_service.create_employee(
                db, company=comp, full_name="Lønn Ansatt", fnr=TENOR_FNR_1
            )
            emp_id = emp.id
            db.add(
                Employment(
                    company_id=cid,
                    employee_id=emp_id,
                    arbeidsforhold_id="AF-SN-1",
                    start_date=date(2026, 1, 1),
                    salary_type="fastloenn",
                    monthly_salary=Decimal("45000.00"),
                    hours_per_week=Decimal("37.50"),
                    is_primary=True,
                )
            )
            await db.commit()
            db.expire_all()
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            emp_row = await db.scalar(select(type(emp)).where(type(emp).id == emp_id))
            assert emp_row is not None
            emp = emp_row
            run = await lonn_service.create_payroll_run_draft(
                db,
                company=comp,
                user_id=user_id,
                year=2026,
                month=6,
                variable_lines=[
                    lonn_service.VariableLineInput(
                        employee_id=emp.id,
                        kind=PayrollVariableKind.BONUS.value,
                        description="Ekstra",
                        amount=Decimal("2000.00"),
                    )
                ],
            )
            run = await lonn_service.get_payroll_run(db, comp, run.id)
            line = run.lines[0]
            ben = PayrollRunBenefitLine(
                company_id=cid,
                payroll_run_id=run.id,
                payroll_run_line_id=line.id,
                employee_id=emp.id,
                benefit_kind="ekom",
                description="EKOM",
                gl_account="5200",
                taxable_value=Decimal("366.00"),
            )
            ded = PayrollRunDeductionLine(
                company_id=cid,
                payroll_run_id=run.id,
                payroll_run_line_id=line.id,
                employee_id=emp.id,
                deduction_kind="fagforening",
                creditor_name="Forbundet",
                gl_account="2950",
                amount=Decimal("450.00"),
            )
            claim = await reise_service.create_claim(
                db,
                company=comp,
                created_by_user_id=user_id,
                data=reise_service.ClaimInput(
                    claim_type=ClaimType.UTLEGG,
                    employee_id=emp.id,
                    claimant_name=emp.full_name,
                    title="Utlegg",
                    items=(
                        reise_service.ClaimItemInput(
                            item_kind=ItemKind.UTLEGG,
                            occurred_on=date(2026, 6, 5),
                            description="Togbillett",
                            gross_amount=Decimal("300.00"),
                        ),
                    ),
                ),
            )
            db.add_all([ben, ded])
            await db.flush()

            run_path = f"/api/v1/companies/{cid}/lonn/kjoringer/{run.id}/bokfor"
            fp_p1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", run_path
            )
            assert fp_p1 is not None

            # Mutating total_feriepenger_accrued
            run.total_feriepenger_accrued = run.total_feriepenger_accrued + Decimal("100.00")
            await db.flush()
            fp_p2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", run_path
            )
            assert fp_p2 != fp_p1

            # Mutating holiday_pay_prior_year_part
            line.holiday_pay_prior_year_part = Decimal("5000.00")
            await db.flush()
            fp_p3 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", run_path
            )
            assert fp_p3 != fp_p2

            # Mutating variable_line gl_account
            line.variable_lines[0].gl_account = "5090"
            await db.flush()
            fp_p4 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", run_path
            )
            assert fp_p4 != fp_p3

            # Mutating benefit_line taxable_value
            ben.taxable_value = Decimal("400.00")
            await db.flush()
            fp_p5 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", run_path
            )
            assert fp_p5 != fp_p4

            # Mutating deduction_line amount
            ded.amount = Decimal("600.00")
            await db.flush()
            fp_p6 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", run_path
            )
            assert fp_p6 != fp_p5

            # Linking a TravelClaim to the payroll run
            claim.payroll_run_id = run.id
            await db.flush()
            fp_p7 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", run_path
            )
            assert fp_p7 != fp_p6

            # --- Item 16: _snap_loan ---
            acct_2400 = await db.scalar(
                select(Account).where(Account.company_id == cid, Account.account_number == "2400")
            )
            assert acct_2400 is not None
            lender_party = Party(
                company_id=cid,
                party_type=PartyType.LEVERANDOR,
                party_id="S-BANK-1",
                name="Banken AS",
                balance_account_id=acct_2400.id,
            )
            db.add(lender_party)
            await db.flush()
            loan = CompanyLoan(
                company_id=cid,
                name="Driftslån",
                lender_name="Banken AS",
                loan_type=LoanType.BANKLAN.value,
                liability_account_number="2220",
                interest_account_number="8150",
                principal_amount=Decimal("100000.00"),
                annual_interest_rate=Decimal("0.0650"),
                repayment_type=RepaymentType.FLEKSIBELT.value,
                start_date=date(2026, 1, 15),
                status=LoanStatus.AKTIV.value,
            )
            db.add(loan)
            await db.flush()

            loan_path = f"/api/v1/companies/{cid}/laan/{loan.id}"
            fp_l1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "PATCH", loan_path
            )
            assert fp_l1 is not None

            loan.interest_account_number = "8155"
            await db.flush()
            fp_l2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "PATCH", loan_path
            )
            assert fp_l2 != fp_l1

            loan.start_date = date(2026, 2, 1)
            await db.flush()
            fp_l3 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "PATCH", loan_path
            )
            assert fp_l3 != fp_l2

            loan.party_id = lender_party.id
            await db.flush()
            fp_l4 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "PATCH", loan_path
            )
            assert fp_l4 != fp_l3

            loan.status = LoanStatus.NEDBETALT.value
            await db.flush()
            fp_l5 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "PATCH", loan_path
            )
            assert fp_l5 != fp_l4
    finally:
        await engine.dispose()


# --- Item 27 & #197: EN regex cleanup & mass_purring rule-5 translation ------


def test_en_regex_cleanup_and_purreplan_rule5_translation() -> None:
    """Dead/shadowed regexes are removed, findings still translate, and `#197` translates."""
    assert error_messages_en.__file__ is not None
    source = Path(error_messages_en.__file__).read_text(encoding="utf-8")
    for removed_fragment in (
        "maks mulig mva for kode",
        "Valideringsfeil fra ZTL Payment",
        r"Regnskapsåret (\d{4}) er allerede avsluttet\.",
        r"Linje (\d+): kunden eller leverandøren finnes ikke\.",
        "kontoen finnes ikke i kontoplanen",
        r"klasse 9 \(9000-9999\)",
    ):
        assert removed_fragment not in source, removed_fragment

    # All 6 formerly shadowed messages still translate cleanly via findings_en/arsoppgjor.py
    samples = [
        ("Regnskapsåret 2025 er allerede avsluttet.", "Financial year 2025 is already closed."),
        ("Linje 3: kunden eller leverandøren finnes ikke.", "Line 3:"),
        (
            "Linje 1 (konto 9999): kontoen finnes ikke i kontoplanen. Legg den til i "
            "kontoplanen, eller før saldoen på kontoen den hører sammen med.",
            "Line 1 (account 9999):",
        ),
        (
            "Linje 2 (konto 3000): konto 3000 er en resultatkonto (klasse 3-8) og hører "
            "ikke hjemme i inngående balanse. Bruk saldobalansen etter årsoppgjøret, "
            "eller importer årets bilag under «Tidligere program» (/tidligere-program/) "
            "hvis du bytter midt i året.",
            "Line 2 (account 3000):",
        ),
        (
            "Linje 4 (konto 9000): klasse 9 (9000-9999) er interne kontroll- eller "
            "sumkontoer og kan ikke legges til i kontoplanen. Fjern linjen hvis den er "
            "en sum- eller kontrollinje, eller før saldoen på riktig balansekonto (1000-2999).",
            "Line 4 (account 9000):",
        ),
        (
            "Linje 5 (konto 123): ugyldig kontonummer for NS 4102 (fire siffer i klasse "
            "1-2 for balansekontoer). Fjern linjen hvis den er en sumlinje, eller før "
            "saldoen på riktig balansekonto (1000-2999).",
            "Line 5 (account 123):",
        ),
    ]
    for nb, expected_prefix in samples:
        en = error_messages_en.localize_text(nb, language="en")
        assert en.startswith(expected_prefix), (nb, en)

    # Wave 6 item 12(b) / #197 mass_purring.py rule-5 message
    msg_nb = (
        "en API-nøkkel kan ikke endre purreplanen mens automatisk utsendelse av e-post "
        "er slått på (regel 5). Personen må gjøre endringen selv i Myntos."
    )
    msg_en = error_messages_en.localize_text(msg_nb, language="en")
    assert msg_en == (
        "An API key cannot modify the reminder plan while automatic email delivery is "
        "enabled (rule 5). The person must make the change themselves in Myntos."
    )
