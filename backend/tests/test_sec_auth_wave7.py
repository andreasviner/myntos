"""Wave 7 security regression tests for auth, approvals, and cleanup items.

Covers `#218` (`#217` items 1, 2, 3, 17, 18, 19, 20, 38, 39) and `#220`:
- Item 1 (`#217` #1): ``_canonical_approval_path`` suffix-aligns FastAPI 0.135+
  ``_IncludedRouter`` templates without ``/api/v1`` and walks nested
  ``dependant.dependencies``; ``_refuse_what_would_be_refused`` rejects
  leading-zero integer path segments (``"005"``) on both route and
  sub-dependency parameters.
- Item 2 (`#217` #2): ``lager/varetelling`` and ``lonn/feriepenger-justering``
  body parsers use ``TypeAdapter(date)`` and ``_parse_employment_decimal``
  matching FastAPI/Pydantic coercion and fail closed with sentinel snapshots
  rather than returning ``[]``.
- Item 3 (`#217` #3): ``snap_timesheet_payroll_transfer`` hashes the full
  company-wide ``_compute_payroll_preview()`` result so mutations to
  ``PayrollSettings``, other employees' salaries/tax cards, benefits, or
  deductions trigger ``approval_target_changed``.
- Item 4 (`#217` #17): ``_snap_peppol_transmission`` and enriched
  ``_peppol_transmission`` target description cover
  ``POST .../peppol/sendinger/{transmission_id}/avklar``.
- Item 5 (`#217` #18): ``snap_loan`` hashes sorted ``loan.events``.
- Item 6 (`#217` #19): ``snap_bank_payment_instruction`` hashes instruction
  link/kind/purpose/end_to_end fields, ``PaymentBatchItem``, and matching
  outgoing ``BankStatementLine`` rows.
- Item 7 (`#217` #20): ``snap_mva_elsewhere`` snapshots live VAT balances on
  ``POST .../mva/termin/annet-program`` and ``POST .../mva/aar/annet-program``
  whenever ``book_settlement`` is truthy, plus target descriptions.
- Item 8 (`#217` #5 & `#220`): ``_snap_bank_consent`` hashes
  ``auto_sync_enabled``, ``_bank_consent`` displays autosynk state, and the
  new ``change_faktura_due_date`` rule-5 NB message translates to EN.
- Item 9 (`#217` #38, #39): ``_normalize_source_account_key`` deduplicated and
  dead ``main.PUBLIC_API_URL`` removed.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos import main as myntos_main
from myntos.auth import approval_fingerprints, approval_targets, approvals
from myntos.core import error_messages_en
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConsent,
    BankConsentStatus,
    BankPaymentInstruction,
)
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.identity.models import OrganizationRole
from myntos.domain.laan.models import (
    CompanyLoan,
    CompanyLoanEvent,
    LoanEventType,
    LoanInterestSettlement,
    LoanStatus,
    LoanType,
    RepaymentType,
)
from myntos.domain.lager.models import Warehouse
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import (
    EmployeeBenefit,
    EmployeeDeduction,
    Employment,
    PayrollSettings,
)
from myntos.domain.peppol.models import PeppolTransmission, TransmissionStatus
from myntos.domain.produkter.models import Product
from myntos.domain.timer.models import (
    EmployeeTimeSettings,
    Project,
    TimeEntry,
    TimeEntryKind,
    TimesheetPeriod,
    TimesheetStatus,
)
from myntos.storage.local import LocalDocumentStorage
from tests._agent_helpers import agent_header
from tests.conftest import register, write
from tests.test_lonn import TENOR_FNR_1, TENOR_FNR_2


def _setup_company(
    client: TestClient, *, email: str, orgnr: str = "910000012"
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email, full_name="Wave7 Test")
    org_id = int(session["memberships"][0]["organization_id"])
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Wave7 {email}"},
    ).json()
    return session, company


async def _make_db_session(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


# --- Item 1: _canonical_approval_path & leading-zero rejection ---------------


async def test_canonical_approval_path_handles_included_router_and_leading_zeros(
    client: TestClient,
) -> None:
    """FastAPI 0.135+ unprefixed ``route.path`` still canonicalizes ``/api/v1/*`` paths."""
    from myntos.api.v1.faktura.recurring import router as recurring_router

    app: Any = client.app
    target_route: APIRoute | None = None
    for route in recurring_router.routes:
        if (
            isinstance(route, APIRoute)
            and route.path == "/companies/{company_id}/faste-fakturaer/{recurring_id}/kjor"
            and route.methods
            and "POST" in route.methods
        ):
            target_route = route
            break
    assert target_route is not None
    # Confirm FastAPI 0.135+ _IncludedRouter sets scope["route"] to the unprefixed route
    assert target_route.path == "/companies/{company_id}/faste-fakturaer/{recurring_id}/kjor"

    async def _receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"{}", "more_body": False}

    raw_path = "/api/v1/companies/001/faste-fakturaer/005/kjor"
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": raw_path,
        "raw_path": raw_path.encode("ascii"),
        "query_string": b"",
        "headers": [],
        "route": target_route,
        "path_params": {"company_id": "001", "recurring_id": "005"},
        "app": app,
    }
    req = Request(scope, _receive)
    assert approvals._canonical_approval_path(req) == "/api/v1/companies/1/faste-fakturaer/5/kjor"

    # Leading-zero segments on BOTH route param (005) and sub-dependency param (001) -> 422
    from fastapi.exceptions import RequestValidationError

    with pytest.raises(RequestValidationError) as exc_info:
        await approvals._refuse_what_would_be_refused(req, target_route)
    locs = {err["loc"] for err in exc_info.value.errors()}
    assert ("path", "company_id") in locs
    assert ("path", "recurring_id") in locs

    # Live HTTP through ask-first agent key refuses /005/ with 422 rather than holding it
    _, company = _setup_company(client, email="wave7-canon@example.no")
    cid = int(company["id"])
    headers = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))
    res = client.post(
        f"/api/v1/companies/{cid}/faste-fakturaer/005/kjor",
        headers=headers,
        json={},
    )
    assert res.status_code == 422


# --- Item 2: Parser parity & fail-closed sentinels ---------------------------


async def test_varetelling_and_feriepenger_parser_parity_and_fail_closed(
    client: TestClient, database_url: str, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pydantic lax dates and Norwegian decimals hash identically; malformed values fail closed."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    session, company = _setup_company(client, email="wave7-parse@example.no")
    cid = int(company["id"])
    user_id = int(session["user"]["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            wh = Warehouse(company_id=cid, code="WH7", name="Lager 7", active=True)
            prod = Product(
                company_id=cid,
                product_number="P-W7",
                name="Bolt",
                unit="stk",
                unit_price=Decimal("50.00"),
                cost_price=Decimal("20.00"),
            )
            emp = await lonn_service.create_employee(
                db, company=comp, full_name="Parse Ansatt", fnr=TENOR_FNR_1
            )
            emp_id = emp.id
            db.add_all(
                [
                    wh,
                    prod,
                    Employment(
                        company_id=cid,
                        employee_id=emp_id,
                        arbeidsforhold_id="AF-W7-P",
                        start_date=date(2026, 1, 1),
                        salary_type="fastloenn",
                        monthly_salary=Decimal("40000.00"),
                        hours_per_week=Decimal("37.50"),
                        is_primary=True,
                    ),
                ]
            )
            await db.commit()
            db.expire_all()
            comp = await db.scalar(select(Company).where(Company.id == cid))
            wh_row = await db.scalar(select(Warehouse).where(Warehouse.company_id == cid))
            prod_row = await db.scalar(select(Product).where(Product.company_id == cid))
            assert comp is not None and wh_row is not None and prod_row is not None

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

            # 1. lager/varetelling date parity: ISO date, ISO datetime Z, Unix int timestamp
            vt_path = f"/api/v1/companies/{cid}/lager/varetelling"
            ts_2026_06_30 = int(datetime(2026, 6, 30, 0, 0, tzinfo=UTC).timestamp())
            fp_vt_iso = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                vt_path,
                body=json.dumps(
                    {
                        "warehouse_id": wh_row.id,
                        "counted_on": "2026-06-30",
                        "items": [{"product_id": prod_row.id, "counted_qty": "3"}],
                    }
                ).encode(),
            )
            fp_vt_dt = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                vt_path,
                body=json.dumps(
                    {
                        "warehouse_id": wh_row.id,
                        "counted_on": "2026-06-30T00:00:00Z",
                        "items": [{"product_id": prod_row.id, "counted_qty": "3"}],
                    }
                ).encode(),
            )
            fp_vt_unix = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                vt_path,
                body=json.dumps(
                    {
                        "warehouse_id": wh_row.id,
                        "counted_on": ts_2026_06_30,
                        "items": [{"product_id": prod_row.id, "counted_qty": "3"}],
                    }
                ).encode(),
            )
            assert fp_vt_iso is not None
            assert fp_vt_iso == fp_vt_dt == fp_vt_unix

            # Malformed counted_on fails CLOSED (non-None sentinel, never None)
            fp_vt_bad = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                vt_path,
                body=json.dumps(
                    {
                        "warehouse_id": wh_row.id,
                        "counted_on": "not-a-date",
                        "items": [{"product_id": prod_row.id, "counted_qty": "3"}],
                    }
                ).encode(),
            )
            assert fp_vt_bad is not None and fp_vt_bad != fp_vt_iso

            # 2. lonn/feriepenger-justering decimal & timestamp parity
            fp_path = f"/api/v1/companies/{cid}/lonn/feriepenger-justering"
            ts_2026_12_31 = int(datetime(2026, 12, 31, 0, 0, tzinfo=UTC).timestamp())
            fp_canon = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                fp_path,
                body=json.dumps(
                    {"year": 2026, "entry_date": "2026-12-31", "target_rate": "0.1020"}
                ).encode(),
            )
            fp_dot_comma = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                fp_path,
                body=json.dumps(
                    {"year": "2026", "entry_date": ts_2026_12_31, "target_rate": "0.000,1020"}
                ).encode(),
            )
            fp_comma_dot = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                fp_path,
                body=json.dumps(
                    {
                        "year": "2026",
                        "entry_date": "2026-12-31T00:00:00Z",
                        "target_rate": "0,000.1020",
                    }
                ).encode(),
            )
            assert fp_canon is not None
            assert fp_canon == fp_dot_comma == fp_comma_dot

            desc_ts = await approval_targets.describe(
                db,
                client.app,
                comp,
                "POST",
                fp_path,
                role=OrganizationRole.OWNER,
                body=json.dumps(
                    {"year": "2026", "entry_date": ts_2026_12_31, "target_rate": "0.000,1020"}
                ).encode(),
            )
            assert any("feriepenger" in ln and "AGA" in ln for ln in desc_ts)

            # Malformed target_rate fails CLOSED (non-None sentinel)
            fp_bad_rate = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                fp_path,
                body=json.dumps({"year": 2026, "target_rate": "bogus"}).encode(),
            )
            assert fp_bad_rate is not None and fp_bad_rate != fp_canon
    finally:
        await engine.dispose()


# --- Item 3: snap_timesheet_payroll_transfer full company payroll preview ----


async def test_overfor_lonn_hashes_company_wide_payroll_preview(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mutating PayrollSettings or another employee's salary/benefit/deduction invalidates hold."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    session, company = _setup_company(client, email="wave7-preview@example.no")
    cid = int(company["id"])
    user_id = int(session["user"]["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            alice = await lonn_service.create_employee(
                db, company=comp, full_name="Alice Time", fnr=TENOR_FNR_1
            )
            bob = await lonn_service.create_employee(
                db, company=comp, full_name="Bob Fast", fnr=TENOR_FNR_2
            )
            alice_id, bob_id = alice.id, bob.id
            proj = Project(company_id=cid, code="P7", name="Prosjekt 7")
            db.add(proj)
            await db.flush()

            bob_emp = Employment(
                company_id=cid,
                employee_id=bob_id,
                arbeidsforhold_id="AF-BOB-7",
                start_date=date(2026, 1, 1),
                salary_type="fastloenn",
                monthly_salary=Decimal("50000.00"),
                hours_per_week=Decimal("37.50"),
                is_primary=True,
            )
            bob_ben = EmployeeBenefit(
                company_id=cid,
                employee_id=bob_id,
                benefit_kind="forsikring",
                description="Gruppelivsforsikring",
                monthly_taxable_value=Decimal("400.00"),
                start_date=date(2026, 1, 1),
                active=True,
            )
            bob_ded = EmployeeDeduction(
                company_id=cid,
                employee_id=bob_id,
                deduction_kind="fagforening",
                creditor_name="Forbundet",
                monthly_amount=Decimal("400.00"),
                start_date=date(2026, 1, 1),
                active=True,
            )
            period = TimesheetPeriod(
                company_id=cid,
                employee_id=alice_id,
                user_id=user_id,
                period_start=date(2026, 5, 1),
                period_end=date(2026, 5, 31),
                status=TimesheetStatus.GODKJENT.value,
            )
            db.add_all(
                [
                    Employment(
                        company_id=cid,
                        employee_id=alice_id,
                        arbeidsforhold_id="AF-ALICE-7",
                        start_date=date(2026, 1, 1),
                        salary_type="timeloenn",
                        monthly_salary=Decimal("0.00"),
                        hours_per_week=Decimal("37.50"),
                        is_primary=True,
                    ),
                    EmployeeTimeSettings(
                        company_id=cid,
                        employee_id=alice_id,
                        normal_hours_per_week=Decimal("37.50"),
                        internal_cost_rate=Decimal("500.00"),
                        hourly_wage_rate=Decimal("400.00"),
                    ),
                    bob_emp,
                    bob_ben,
                    bob_ded,
                    period,
                    TimeEntry(
                        company_id=cid,
                        project_id=proj.id,
                        employee_id=alice_id,
                        user_id=user_id,
                        worked_on=date(2026, 5, 10),
                        hours=Decimal("8.00"),
                        hourly_rate=Decimal("1000.00"),
                        entry_kind=TimeEntryKind.NORMAL.value,
                        activity="Utvikling",
                    ),
                ]
            )
            await db.flush()
            period_id, bob_emp_id, bob_ben_id, bob_ded_id = (
                period.id,
                bob_emp.id,
                bob_ben.id,
                bob_ded.id,
            )
            await db.commit()
            db.expire_all()
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None

            path = f"/api/v1/companies/{cid}/timer/timelister/perioder/{period_id}/overfor-lonn"
            fp_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=b"{}"
            )
            assert fp_1 is not None

            # 1. Mutating another employee's (Bob's) salary invalidates Alice's transfer hold
            bob_emp_row = await db.get(Employment, bob_emp_id)
            assert bob_emp_row is not None
            bob_emp_row.monthly_salary = Decimal("62000.00")
            await db.flush()
            fp_2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=b"{}"
            )
            assert fp_2 != fp_1

            # 2. Mutating Bob's benefit invalidates fingerprint
            bob_ben_row = await db.get(EmployeeBenefit, bob_ben_id)
            assert bob_ben_row is not None
            bob_ben_row.monthly_taxable_value = Decimal("600.00")
            await db.flush()
            fp_3 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=b"{}"
            )
            assert fp_3 != fp_2

            # 3. Mutating Bob's deduction invalidates fingerprint
            bob_ded_row = await db.get(EmployeeDeduction, bob_ded_id)
            assert bob_ded_row is not None
            bob_ded_row.monthly_amount = Decimal("750.00")
            await db.flush()
            fp_4 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=b"{}"
            )
            assert fp_4 != fp_3

            # 4. Mutating PayrollSettings.aga_zone invalidates fingerprint
            ps = await db.scalar(select(PayrollSettings).where(PayrollSettings.company_id == cid))
            if ps is None:
                ps = PayrollSettings(company_id=cid, aga_zone="5")
                db.add(ps)
            else:
                ps.aga_zone = "5"
            await db.flush()
            fp_5 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=b"{}"
            )
            assert fp_5 != fp_4
    finally:
        await engine.dispose()


# --- Items 4, 5, 6, 8: Peppol transmission, loan events, bank instruction, consent ---


async def test_peppol_loan_events_instruction_e2e_and_consent_autosynk(
    client: TestClient, database_url: str
) -> None:
    """Items 17, 18, 19, and consent_id auto_sync_enabled fingerprints and target cards."""
    _, company = _setup_company(client, email="wave7-entities@example.no")
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None

            # --- Item 4 (#17): PeppolTransmission snapshotter & enriched target card ---
            doc = SalesDocument(
                company_id=cid,
                document_type=DocumentType.FAKTURA,
                status=InvoiceStatus.UTSTEDT,
                document_number="F-PEP-7",
                issue_date=date(2026, 6, 1),
                due_date=date(2026, 6, 15),
                issued_at=utc_now(),
                seller_name=comp.name,
                buyer_name="Mottaker AS",
            )
            db.add(doc)
            await db.flush()
            txm = PeppolTransmission(
                company_id=cid,
                document_pk=doc.id,
                remote_document_id="rem-w7-1",
                recipient="0192:987654325",
                status=TransmissionStatus.PENDING,
                failure_category="send_uncertain",
                failure_message="Timeout mot aksesspunkt",
            )
            db.add(txm)
            await db.flush()

            txm_path = f"/api/v1/companies/{cid}/peppol/sendinger/{txm.id}/avklar"
            fp_t1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", txm_path
            )
            assert fp_t1 is not None
            desc_t = await approval_targets.describe(
                db, client.app, comp, "POST", txm_path, role=OrganizationRole.OWNER
            )
            assert len(desc_t) == 1
            assert "F-PEP-7" in desc_t[0] and "0192:987654325" in desc_t[0]
            assert "send_uncertain" in desc_t[0] and "\u2014" not in desc_t[0]

            txm.status = TransmissionStatus.DELIVERED
            await db.flush()
            fp_t2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", txm_path
            )
            assert fp_t2 != fp_t1

            # --- Item 5 (#18): snap_loan hashes sorted loan.events ---
            loan = CompanyLoan(
                company_id=cid,
                name="Utstyrslån",
                lender_name="Banken AS",
                loan_type=LoanType.BANKLAN.value,
                liability_account_number="2220",
                interest_account_number="8150",
                principal_amount=Decimal("200000.00"),
                annual_interest_rate=Decimal("0.0550"),
                repayment_type=RepaymentType.FLEKSIBELT.value,
                start_date=date(2026, 1, 10),
                status=LoanStatus.AKTIV.value,
            )
            db.add(loan)
            await db.flush()
            loan_rev_path = f"/api/v1/companies/{cid}/laan/{loan.id}/reverser-og-slett"
            fp_l1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", loan_rev_path
            )
            assert fp_l1 is not None

            ev = CompanyLoanEvent(
                company_id=cid,
                loan_id=loan.id,
                event_type=LoanEventType.TERMIN.value,
                event_date=date(2026, 2, 10),
                principal_amount=Decimal("5000.00"),
                interest_amount=Decimal("900.00"),
                fee_amount=Decimal("50.00"),
                total_amount=Decimal("5950.00"),
                settlement_mode=LoanInterestSettlement.BANK.value,
            )
            db.add(ev)
            await db.flush()
            fp_l2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", loan_rev_path
            )
            assert fp_l2 != fp_l1

            ev.total_amount = Decimal("6000.00")
            await db.flush()
            fp_l3 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", loan_rev_path
            )
            assert fp_l3 != fp_l2

            # --- Item 6 (#19): snap_bank_payment_instruction links & E2E bank lines ---
            bank_acct = CompanyBankAccount(
                company_id=cid,
                label="Driftskonto",
                account="12345678903",
                ledger_account_number="1920",
            )
            db.add(bank_acct)
            await db.flush()
            instr = BankPaymentInstruction(
                company_id=cid,
                provider="ztl",
                kind="domestic",
                purpose_code="SUPP",
                end_to_end_id="E2E-W7-MATCH",
                source_account="12345678903",
                creditor_name="Lev AS",
                creditor_account="98765432101",
                amount=Decimal("1500.00"),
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

            instr.purpose_code = "SALA"
            await db.flush()
            fp_i2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", instr_path
            )
            assert fp_i2 != fp_i1

            # Adding an unmatched outgoing BankStatementLine matching end_to_end_id shifts fp
            stmt_file = BankStatementFile(
                company_id=cid,
                filename="stmt.xml",
                content_type="application/xml",
                byte_size=128,
                sha256="a" * 64,
                storage_key=f"test/{cid}/stmt.xml",
                camt_version="camt.053.001.02",
            )
            db.add(stmt_file)
            await db.flush()
            stmt = BankStatement(
                company_id=cid,
                bank_account_id=bank_acct.id,
                file_id=stmt_file.id,
                statement_ref="STMT-W7",
                from_date=date(2026, 6, 1),
                to_date=date(2026, 6, 30),
                opening_balance=Decimal("10000.00"),
                closing_balance=Decimal("8500.00"),
            )
            db.add(stmt)
            await db.flush()
            bank_line = BankStatementLine(
                company_id=cid,
                statement_id=stmt.id,
                bank_account_id=bank_acct.id,
                dedup_key="w7-bank-line-e2e-1",
                booking_date=date(2026, 6, 16),
                amount=Decimal("1500.00"),
                currency="NOK",
                direction=CashFlowDirection.UT,
                end_to_end_id="E2E-W7-MATCH",
            )
            db.add(bank_line)
            await db.flush()
            fp_i3 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", instr_path
            )
            assert fp_i3 != fp_i2

            journal = await db.scalar(select(Journal).where(Journal.company_id == cid).limit(1))
            assert journal is not None
            match_tx = Transaction(
                journal_id=journal.id,
                transaction_id="W7-MATCH-1",
                financial_year=2026,
                period=6,
                transaction_date=date(2026, 6, 16),
                gl_posting_date=date(2026, 6, 16),
                description="Bankbetaling",
                posted_at=utc_now(),
            )
            db.add(match_tx)
            await db.flush()
            bank_line.transaction_pk = match_tx.id
            await db.flush()
            fp_i4 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", instr_path
            )
            assert fp_i4 != fp_i3

            # --- Item 8 (#5): BankConsent auto_sync_enabled fingerprint & target card ---
            consent = BankConsent(
                company_id=cid,
                provider="ztl",
                bank_name="DNB",
                status=BankConsentStatus.AKTIV.value,
                external_consent_id="consent-w7",
                auto_sync_enabled=False,
            )
            db.add(consent)
            await db.flush()
            sync_path = (
                f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{consent.id}/autosynk"
            )
            fp_c1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "PATCH", sync_path, body=b'{"auto_sync_enabled": true}'
            )
            assert fp_c1 is not None
            desc_c = await approval_targets.describe(
                db, client.app, comp, "PATCH", sync_path, role=OrganizationRole.OWNER
            )
            assert len(desc_c) == 1 and "autosynk av" in desc_c[0] and "\u2014" not in desc_c[0]

            consent.auto_sync_enabled = True
            await db.flush()
            fp_c2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "PATCH", sync_path, body=b'{"auto_sync_enabled": true}'
            )
            assert fp_c2 != fp_c1
    finally:
        await engine.dispose()


# --- Item 7 (#20): MVA termin/aar annet-program book_settlement snapshot -----


async def test_mva_elsewhere_book_settlement_fingerprint_and_target_card(
    client: TestClient, database_url: str
) -> None:
    """``mva/{termin,aar}/annet-program`` snapshots live VAT balances when ``book_settlement``."""
    _, company = _setup_company(client, email="wave7-mva@example.no")
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            comp.vat_registered = True
            comp.vat_registered_from = date(2025, 1, 1)
            await db.commit()

            termin_path = f"/api/v1/companies/{cid}/mva/termin/annet-program"
            year_path = f"/api/v1/companies/{cid}/mva/aar/annet-program"

            # book_settlement=False -> no settlement voucher booked, returns None
            fp_no_book = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                termin_path,
                body=json.dumps(
                    {
                        "aar": 2025,
                        "termin": 1,
                        "filed_on": "2025-04-10",
                        "book_settlement": False,
                    }
                ).encode(),
            )
            assert fp_no_book is None

            body_termin = json.dumps(
                {
                    "aar": 2025,
                    "termin": 1,
                    "filed_on": "2025-04-10",
                    "book_settlement": True,
                }
            ).encode()
            body_year = json.dumps({"aar": 2025, "book_settlement": True}).encode()

            fp_t1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", termin_path, body=body_termin
            )
            fp_y1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", year_path, body=body_year
            )
            assert fp_t1 is not None and fp_y1 is not None

            desc_t = await approval_targets.describe(
                db,
                client.app,
                comp,
                "POST",
                termin_path,
                role=OrganizationRole.OWNER,
                body=body_termin,
            )
            desc_y = await approval_targets.describe(
                db, client.app, comp, "POST", year_path, role=OrganizationRole.OWNER, body=body_year
            )
            assert any("MVA-termin 1 i 2025" in d and "bokfører mva-oppgjør" in d for d in desc_t)
            assert any("2025" in d and "bokfører mva-oppgjør" in d for d in desc_y)
            assert all("\u2014" not in d for d in desc_t + desc_y)

            # Post a VAT-bearing revenue voucher in 2025 termin 1 -> invalidates BOTH fingerprints
            journal = await db.scalar(select(Journal).where(Journal.company_id == cid).limit(1))
            acct_1920 = await db.scalar(
                select(Account).where(Account.company_id == cid, Account.account_number == "1920")
            )
            acct_3000 = await db.scalar(
                select(Account).where(Account.company_id == cid, Account.account_number == "3000")
            )
            acct_2700 = await db.scalar(
                select(Account).where(Account.company_id == cid, Account.account_number == "2700")
            )
            tax_3 = await db.scalar(
                select(TaxCode).where(TaxCode.company_id == cid, TaxCode.code == "3")
            )
            assert (
                journal is not None
                and acct_1920 is not None
                and acct_3000 is not None
                and acct_2700 is not None
                and tax_3 is not None
            )
            tx = Transaction(
                journal_id=journal.id,
                transaction_id="MVA-W7-1",
                financial_year=2025,
                period=1,
                transaction_date=date(2025, 1, 20),
                gl_posting_date=date(2025, 1, 20),
                description="Salg med mva",
                posted_at=utc_now(),
            )
            db.add(tx)
            await db.flush()
            db.add_all(
                [
                    TransactionLine(
                        transaction_pk=tx.id,
                        record_id="1",
                        account_id=acct_1920.id,
                        description="Innbetaling",
                        debit=Decimal("12500.00"),
                        credit=Decimal("0.00"),
                    ),
                    TransactionLine(
                        transaction_pk=tx.id,
                        record_id="2",
                        account_id=acct_3000.id,
                        description="Salgsinntekt",
                        debit=Decimal("0.00"),
                        credit=Decimal("10000.00"),
                        tax_code_id=tax_3.id,
                        tax_rate=Decimal("0.25"),
                        tax_base=Decimal("10000.00"),
                        credit_tax_amount=Decimal("2500.00"),
                    ),
                    TransactionLine(
                        transaction_pk=tx.id,
                        record_id="3",
                        account_id=acct_2700.id,
                        description="Utgående mva",
                        debit=Decimal("0.00"),
                        credit=Decimal("2500.00"),
                    ),
                ]
            )
            await db.flush()

            fp_t2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", termin_path, body=body_termin
            )
            fp_y2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", year_path, body=body_year
            )
            assert fp_t2 != fp_t1
            assert fp_y2 != fp_y1
    finally:
        await engine.dispose()


# --- Items 8 (#220) & 9 (#38, #39): EN translation & dead-code cleanup -------


def test_due_date_rule5_en_translation_and_dead_symbols_removed() -> None:
    """`#220` due-date rule-5 message translates cleanly; dead symbols are removed."""
    nb = (
        "en API-nøkkel kan ikke endre forfallsdato på en faktura mens automatisk "
        "e-postutsending for purreplan er aktivert eller en purrekjøring pågår; "
        "gjør endringen selv i Myntos"
    )
    en = error_messages_en.localize_text(nb, language="en")
    assert en == (
        "An API key cannot change an invoice due date while automatic email delivery for "
        "the reminder plan is enabled or a reminder run is in progress; make the change "
        "yourself in Myntos"
    )
    assert not hasattr(myntos_main, "PUBLIC_API_URL")
    assert not hasattr(approval_fingerprints, "_normalize_source_account_key")
