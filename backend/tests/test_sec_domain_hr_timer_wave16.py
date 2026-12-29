"""Wave 16 behavioral regression suite for w16-hr-timer (23 findings from #630/#631).

Covers HIGH #9, #10, #41, #42, #43, #44; MED #59, #69, #70, #71, #72, #73, #74,
#75, #76, #77, #79, #81, #82, #125, #126; and LOW #156, #157.
"""

from __future__ import annotations

import asyncio
import io
import shutil
import subprocess
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from xml.etree import ElementTree as ET

import httpx
import pytest
from cryptography.fernet import Fernet
from lxml import etree as lxml_etree
from pypdf import PdfReader
from sqlalchemy import event, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.amelding import builder as am_builder
from myntos.amelding import elsewhere as am_elsewhere
from myntos.amelding import jsonwriter as am_json
from myntos.amelding import service as am_svc
from myntos.amelding import xmlwriter as am_xml
from myntos.amelding.errors import AmeldingAlreadyClosedError
from myntos.amelding.models import AmeldingStatus, AmeldingSubmission
from myntos.amelding.xmlwriter import AMELDING_NAMESPACE
from myntos.core.config import Settings, get_settings
from myntos.db.session import install_sqlite_savepoint_support
from myntos.db.session import run_uninterruptible as db_run_uninterruptible
from myntos.domain.altinn import service as sys_svc
from myntos.domain.fravaer import nav_sync
from myntos.domain.fravaer import service as frav_svc
from myntos.domain.fravaer.errors import AbsenceStateError, NavInntektsmeldingStateError
from myntos.domain.fravaer.models import (
    AbsenceKind,
    AbsenceRecord,
    AbsenceStatus,
    InntektsmeldingStatus,
    InntektsmeldingYtelse,
    NavApiFamily,
    NavForespoersel,
)
from myntos.domain.identity.models import (
    CompanyMembership,
    Organization,
    OrganizationRole,
    User,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.service import companies as co_svc
from myntos.domain.lonn import nav_refund, payslip_pdf
from myntos.domain.lonn import service as lonn_svc
from myntos.domain.lonn.errors import EmployeeNotFoundError, PayrollRunConflictError
from myntos.domain.lonn.models import (
    Employee,
    EmploymentType,
    PayrollVariableKind,
)
from myntos.domain.timer import service as t_svc
from myntos.domain.timer import timelister as tl_svc
from myntos.domain.timer.errors import ExpenseAlreadyInvoicedError, ProjectInUseError
from myntos.domain.timer.models import (
    ActiveClockIn,
    TimeEntry,
    TimeEntryKind,
)
from myntos.domain.timer.timelister import payroll_transfer as tl_transfer
from myntos.domain.vaktplan import capacity as vp_cap
from myntos.domain.vaktplan import service as vp_svc
from myntos.domain.vaktplan.errors import ShiftStateError
from myntos.domain.vaktplan.models import WorkShiftStatus
from myntos.integrations.nav import _common as nav_common
from myntos.integrations.nav import errors as nav_errors
from myntos.integrations.nav import foreldrepenger as nav_fp
from myntos.integrations.nav import sif as nav_sif
from myntos.integrations.nav import sykepenger as nav_syk
from myntos.integrations.nav.errors import NavDuplicateError, NavLpsError, NavValidationError
from myntos.integrations.skatteetaten import amelding as ske_amelding
from myntos.storage.local import LocalDocumentStorage

FNR_1 = "26829398612"
FNR_2 = "08866995401"
FNR_3 = "01839099173"
UUID_OLD = "11111111-2222-4333-8444-555555555555"
UUID_FORESP = "99999999-8888-4777-8666-555555555555"
AMELDING_XSD = Path(__file__).parent / "fixtures" / "amelding" / "a-meldingen_v2_3.xsd"
_AMELDING_SCHEMA = lxml_etree.XMLSchema(lxml_etree.parse(str(AMELDING_XSD)))
D = Decimal
d = date


@pytest.fixture
def pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


@asynccontextmanager
async def _open(url: str) -> AsyncIterator[tuple[Any, async_sessionmaker[AsyncSession]]]:
    eng = create_async_engine(url)
    install_sqlite_savepoint_support(eng)
    try:
        yield eng, async_sessionmaker(eng, expire_on_commit=False)
    finally:
        await eng.dispose()


@contextmanager
def _pg_sql(db: AsyncSession) -> Iterator[list[str]]:
    """Capture SQL compiled with PostgreSQL dialect (preserving FOR UPDATE clauses)."""
    log: list[str] = []
    dialect_factory: Any = postgresql.dialect
    pg = dialect_factory()

    def _on_exec(state: Any) -> None:
        if hasattr(state.statement, "compile"):
            log.append(str(state.statement.compile(dialect=pg)).lower())

    event.listen(db.sync_session, "do_orm_execute", _on_exec)
    try:
        yield log
    finally:
        event.remove(db.sync_session, "do_orm_execute", _on_exec)


def _fu(log: list[str], frag: str) -> list[int]:
    return [
        i
        for i, sql in enumerate(log)
        if ("for update" in sql or "for no key update" in sql) and frag in sql
    ]


def _pdf_text(pdf_bytes: bytes) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_bytes)).pages)


def _assert_valid_a02_xsd(xml_text: str, tmp_path: Path | None = None) -> None:
    xml_bytes = xml_text.encode("utf-8")
    _AMELDING_SCHEMA.assertValid(lxml_etree.fromstring(xml_bytes))
    if tmp_path is not None and shutil.which("xmllint") is not None:
        target = tmp_path / f"a02_{uuid.uuid4().hex[:8]}.xml"
        target.write_bytes(xml_bytes)
        res = subprocess.run(  # noqa: S603
            ["xmllint", "--noout", "--schema", str(AMELDING_XSD), str(target)],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr


async def _seed_co(
    db: AsyncSession, email: str, *, orgnr: str = "910000012", year: int = 2026
) -> tuple[Company, User]:
    org = Organization(name="Wave16 Org", slug=f"w16-{uuid.uuid4().hex[:8]}")
    u = User(email=email, full_name="Wave16 Eier", password_hash="x", is_active=True)
    db.add_all([org, u])
    await db.flush()
    c = await co_svc.create_company(
        db,
        organization=org,
        created_by_user_id=u.id,
        orgnr=orgnr,
        name="Wave16 AS",
        first_financial_year=year,
        address_line="Storgata 1",
        postal_code="0155",
        city="Oslo",
        vat_registered=True,
        in_foretaksregisteret=True,
        organisation_form="AS",
        bank_account="12345678903",
    )
    await lonn_svc.upsert_settings(
        db,
        company=c,
        user_id=u.id,
        underenhet_orgnr="910000047",
        aga_zone="1",
        aga_beregningsregel="generelleNaeringer",
        default_feriepenger_rate=D("0.1200"),
        otp_rate=D("0.0200"),
        default_payday_day=25,
    )
    await db.flush()
    return c, u


async def _seed_emp(
    db: AsyncSession,
    c: Company,
    *,
    fnr: str = FNR_1,
    name: str = "Kari Test",
    af: str = "AF-W16-1",
    salary: Decimal | None = None,
    fte_percent: Decimal | None = None,
    hours_per_week: Decimal | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    end_reason: str | None = None,
    salary_type: str = "fastloenn",
    employment_type: str = EmploymentType.ORDINAERT.value,
    occupation_code: str | None = "2512104",
    with_employment: bool = True,
) -> Employee:
    emp = await lonn_svc.create_employee(db, company=c, full_name=name, fnr=fnr)
    if with_employment:
        await lonn_svc.create_employment(
            db,
            company=c,
            employee_id=emp.id,
            arbeidsforhold_id=af,
            employment_type=employment_type,
            start_date=start_date or d(2026, 1, 1),
            end_date=end_date,
            end_reason=end_reason,
            occupation_code=occupation_code,
            fte_percent=fte_percent if fte_percent is not None else D("100.00"),
            hours_per_week=hours_per_week if hours_per_week is not None else D("37.50"),
            salary_type=salary_type,
            monthly_salary=salary if salary is not None else D("50000.00"),
        )
    await lonn_svc.set_manual_skattekort(
        db,
        company=c,
        employee_id=emp.id,
        year=2026,
        skattekort_type="prosentkort",
        prosent=D("30.00"),
    )
    await db.flush()
    return await lonn_svc.get_employee(db, c, emp.id)


# === 1. Timer & Timelister (#9, #10, #69, #74, #156, #157) ===


@pytest.mark.anyio
async def test_wave16_09_part_time_fte_and_active_employment_selection(
    database_url: str, pii_key: str
) -> None:
    """#9: Select active period employment and scale weekly hours by fte_percent/100."""
    del pii_key
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "t9@wave16.test")
        emp = await _seed_emp(
            db,
            co,
            fnr=FNR_1,
            name="Deltid Ansatt",
            af="AF-OLD",
            salary=D("40000.00"),
            fte_percent=D("100.00"),
            hours_per_week=D("37.50"),
            start_date=d(2025, 1, 1),
            end_date=d(2026, 2, 28),
        )
        await lonn_svc.create_employment(
            db,
            company=co,
            employee_id=emp.id,
            arbeidsforhold_id="AF-NEW-50",
            start_date=d(2026, 3, 1),
            end_date=None,
            occupation_code="2512104",
            fte_percent=D("50.00"),
            hours_per_week=D("37.50"),
            salary_type="fastloenn",
            monthly_salary=D("25000.00"),
        )
        await db.flush()
        db.expire(emp, ["employments"])
        emp = await lonn_svc.get_employee(db, co, emp.id)

        # Weekly default hours for March 2026 must pick the 50% active employment -> 18.75 h.
        wk_hours = tl_svc._default_weekly_hours_for_employee(
            emp, period_start=d(2026, 3, 2), period_end=d(2026, 3, 8)
        )
        assert wk_hours == D("18.75")

        settings_view = await tl_svc.get_employee_time_settings(
            db,
            company=co,
            employee_id=emp.id,
            period_start=d(2026, 3, 2),
            period_end=d(2026, 3, 8),
        )
        assert settings_view.normal_hours_per_week == D("18.75")

        # 25 000 / (18.75 * 52 / 12 = 81.25) = 307.69 kr/h (NOT halved 153.85 kr/h).
        derived = tl_transfer._derive_hourly_wage(
            emp, settings_view, period_start=d(2026, 3, 2), period_end=d(2026, 3, 8)
        )
        assert derived == D("307.69")

        # End-to-end transfer of 2h 50% overtime uses 307.69 * 1.50 = 461.54 kr/h.
        proj = (
            await t_svc.create_project(db, company=co, user=user, name="OT Proj", code="OTP1")
        ).project
        await t_svc.create_time_entry(
            db,
            company=co,
            user=user,
            project_id=proj.id,
            employee_id=emp.id,
            worked_on=d(2026, 3, 4),
            hours=D("2.00"),
            activity="Overtid",
            entry_kind=TimeEntryKind.OVERTID_50.value,
        )
        sub = await tl_svc.submit_timesheet_period(
            db,
            company=co,
            user=user,
            employee_id=emp.id,
            period_start=d(2026, 3, 2),
            period_end=d(2026, 3, 8),
        )
        await tl_svc.approve_timesheet_period(db, company=co, user=user, period_id=sub.period.id)
        res = await tl_svc.transfer_timesheet_to_payroll(
            db, company=co, user=user, period_id=sub.period.id, year=2026, month=3
        )
        assert len(res.variable_lines) == 1
        assert res.variable_lines[0].rate == D("461.54")
        assert res.variable_lines[0].amount == D("923.08")

        # Ended fastloenn + newer active timeloenn -> _is_hourly_salaried is True for active period.
        emp2 = await _seed_emp(
            db,
            co,
            fnr=FNR_2,
            name="Byttet Til Timelonn",
            af="AF-FAST-OLD",
            salary=D("40000.00"),
            start_date=d(2025, 1, 1),
            end_date=d(2026, 1, 31),
            salary_type="fastloenn",
        )
        await lonn_svc.create_employment(
            db,
            company=co,
            employee_id=emp2.id,
            arbeidsforhold_id="AF-TIME-NEW",
            start_date=d(2026, 2, 1),
            occupation_code="2512104",
            salary_type="timeloenn",
            monthly_salary=ZERO,
        )
        await db.flush()
        db.expire(emp2, ["employments"])
        emp2 = await lonn_svc.get_employee(db, co, emp2.id)
        s2 = await tl_svc.get_employee_time_settings(db, company=co, employee_id=emp2.id)
        assert (
            tl_transfer._is_hourly_salaried(
                emp2, s2, period_start=d(2026, 3, 2), period_end=d(2026, 3, 8)
            )
            is True
        )


@pytest.mark.anyio
async def test_wave16_10_moved_time_entry_clears_period_link_and_enforces_bounds(
    database_url: str, pii_key: str
) -> None:
    """#10: Moving worked_on out of range or changing employee clears timesheet_period_id."""
    del pii_key
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "t10@wave16.test")
        emp1 = await _seed_emp(db, co, fnr=FNR_1, name="Ansatt 1", af="AF-10-1")
        emp2 = await _seed_emp(db, co, fnr=FNR_2, name="Ansatt 2", af="AF-10-2")
        proj = (
            await t_svc.create_project(db, company=co, user=user, name="MoveProj", code="MP1")
        ).project

        e_keep = await t_svc.create_time_entry(
            db,
            company=co,
            user=user,
            project_id=proj.id,
            employee_id=emp1.id,
            worked_on=d(2026, 3, 2),
            hours=D("2.00"),
            activity="OT1",
            entry_kind=TimeEntryKind.OVERTID_50.value,
        )
        e_move_date = await t_svc.create_time_entry(
            db,
            company=co,
            user=user,
            project_id=proj.id,
            employee_id=emp1.id,
            worked_on=d(2026, 3, 3),
            hours=D("3.00"),
            activity="OT2",
            entry_kind=TimeEntryKind.OVERTID_50.value,
        )
        e_move_emp = await t_svc.create_time_entry(
            db,
            company=co,
            user=user,
            project_id=proj.id,
            employee_id=emp1.id,
            worked_on=d(2026, 3, 4),
            hours=D("4.00"),
            activity="OT3",
            entry_kind=TimeEntryKind.OVERTID_50.value,
        )

        # Submit period (status='innsendt' -> mutable entries linked to period.id).
        sub = await tl_svc.submit_timesheet_period(
            db,
            company=co,
            user=user,
            employee_id=emp1.id,
            period_start=d(2026, 3, 2),
            period_end=d(2026, 3, 8),
        )
        pid = sub.period.id

        # Move e_move_date inside the period -> keeps timesheet_period_id.
        in_range = await t_svc.update_time_entry(
            db, company=co, entry_id=e_move_date.id, worked_on=d(2026, 3, 5)
        )
        assert in_range.timesheet_period_id == pid

        # Move e_move_date outside [period_start, period_end] -> clears timesheet_period_id.
        out_range = await t_svc.update_time_entry(
            db, company=co, entry_id=e_move_date.id, worked_on=d(2026, 3, 12)
        )
        assert out_range.timesheet_period_id is None

        # Reassign e_move_emp to emp2 -> clears timesheet_period_id.
        reassigned = await t_svc.update_time_entry(
            db, company=co, entry_id=e_move_emp.id, employee_id=emp2.id
        )
        assert reassigned.timesheet_period_id is None

        # Defense-in-depth: even if a legacy DB row has a stale timesheet_period_id
        # outside [period_start, period_end], transfer_timesheet_to_payroll excludes it.
        stale = await t_svc.create_time_entry(
            db,
            company=co,
            user=user,
            project_id=proj.id,
            employee_id=emp1.id,
            worked_on=d(2026, 3, 20),
            hours=D("5.00"),
            activity="StaleOut",
            entry_kind=TimeEntryKind.OVERTID_50.value,
        )
        stale_row = await db.scalar(select(TimeEntry).where(TimeEntry.id == stale.id))
        assert stale_row is not None
        stale_row.timesheet_period_id = pid
        await db.flush()

        await tl_svc.approve_timesheet_period(db, company=co, user=user, period_id=pid)
        res = await tl_svc.transfer_timesheet_to_payroll(
            db, company=co, user=user, period_id=pid, year=2026, month=3
        )
        assert res.transferred_entry_count == 1
        assert res.variable_lines[0].hours == D("2.00")

        refreshed_keep = await t_svc.get_time_entry(db, company=co, entry_id=e_keep.id)
        refreshed_stale = await t_svc.get_time_entry(db, company=co, entry_id=stale.id)
        assert refreshed_keep.payroll_run_id == res.payroll_run_id
        assert refreshed_stale.payroll_run_id is None


@pytest.mark.anyio
async def test_wave16_69_inactive_leaver_supplementary_transfer_and_draft_update(
    database_url: str, pii_key: str, tmp_path: Path
) -> None:
    """#69: Inactive leavers do not break supplementary transfers or non-June draft updates."""
    del pii_key
    storage = LocalDocumentStorage(tmp_path / "w16_69_blobs")
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "t69@wave16.test")
        alice = await _seed_emp(db, co, fnr=FNR_1, name="Alice Aktiv", af="AF-69-A")
        bob = await _seed_emp(db, co, fnr=FNR_2, name="Bob Slutter", af="AF-69-B")

        # 1. Post April ordinary run paying both Alice and Bob, then deactivate Bob.
        apr_draft = await lonn_svc.create_payroll_run_draft(
            db, company=co, user_id=user.id, year=2026, month=4, payday=d(2026, 4, 24)
        )
        await lonn_svc.post_payroll_run(
            db, storage, company=co, payroll_run_id=apr_draft.id, user_id=user.id
        )
        await lonn_svc.update_employee(db, company=co, employee_id=bob.id, is_active=False)

        # Transfer late April overtime for Alice -> must NOT 404 on inactive Bob.
        proj = (
            await t_svc.create_project(db, company=co, user=user, name="SupProj", code="SP69")
        ).project
        await t_svc.create_time_entry(
            db,
            company=co,
            user=user,
            project_id=proj.id,
            employee_id=alice.id,
            worked_on=d(2026, 4, 27),
            hours=D("3.00"),
            activity="Etterregistrert overtid",
            entry_kind=TimeEntryKind.OVERTID_50.value,
        )
        sub = await tl_svc.submit_timesheet_period(
            db,
            company=co,
            user=user,
            employee_id=alice.id,
            period_start=d(2026, 4, 27),
            period_end=d(2026, 4, 30),
        )
        await tl_svc.approve_timesheet_period(db, company=co, user=user, period_id=sub.period.id)
        sup_res = await tl_svc.transfer_timesheet_to_payroll(
            db, company=co, user=user, period_id=sub.period.id, year=2026, month=4
        )
        sup_run = await lonn_svc.get_payroll_run(db, co, sup_res.payroll_run_id)
        alice_line = next(ln for ln in sup_run.lines if ln.employee_id == alice.id)
        assert alice_line.base_salary == ZERO
        assert len(alice_line.variable_lines) == 1

        # 2. Reactivate Bob, create May non-June draft with both, then deactivate Bob again.
        await lonn_svc.update_employee(db, company=co, employee_id=bob.id, is_active=True)
        may_draft = await lonn_svc.create_payroll_run_draft(
            db, company=co, user_id=user.id, year=2026, month=5, payday=d(2026, 5, 22)
        )
        assert {ln.employee_id for ln in may_draft.lines} == {alice.id, bob.id}
        await lonn_svc.update_employee(db, company=co, employee_id=bob.id, is_active=False)

        # Updating the non-June May draft must succeed without 404 and keep Bob's line.
        updated_may = await lonn_svc.update_payroll_run_draft(
            db, company=co, payroll_run_id=may_draft.id, payday=d(2026, 5, 26)
        )
        assert updated_may.payday == d(2026, 5, 26)
        assert {ln.employee_id for ln in updated_may.lines} == {alice.id, bob.id}


@pytest.mark.anyio
async def test_wave16_74_156_157_rebill_lock_project_alloc_and_null_clock_user(
    database_url: str, pii_key: str
) -> None:
    """#74 rebill lock, #156 delete_project alloc guard + lock, #157 null clock.user_id."""
    del pii_key
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "t74@wave16.test")
        emp = await _seed_emp(db, co, fnr=FNR_1, name="Timer Ansatt", af="AF-74-1")
        proj = (
            await t_svc.create_project(db, company=co, user=user, name="LockProj", code="LP74")
        ).project

        # #74: delete_rebill_expense acquires FOR UPDATE on project_rebill_expense.
        exp = await t_svc.create_rebill_expense(
            db,
            company=co,
            user=user,
            project_id=proj.id,
            description="Materiell",
            cost_amount=D("500.00"),
        )
        with _pg_sql(db) as del_exp_sql:
            await t_svc.delete_rebill_expense(db, company=co, expense_id=exp.id)
        assert _fu(del_exp_sql, "from project_rebill_expense")

        exp2 = await t_svc.create_rebill_expense(
            db,
            company=co,
            user=user,
            project_id=proj.id,
            description="Fakturert",
            cost_amount=D("250.00"),
        )
        exp2.invoiced_document_id = 999999
        await db.flush()
        with pytest.raises(ExpenseAlreadyInvoicedError):
            await t_svc.delete_rebill_expense(db, company=co, expense_id=exp2.id)
        exp2.invoiced_document_id = None
        await db.flush()
        await t_svc.delete_rebill_expense(db, company=co, expense_id=exp2.id)

        # #156: delete_project locks Project FOR UPDATE and refuses if ResourceAllocation exists.
        alloc = await vp_svc.upsert_allocation(
            db,
            company=co,
            employee_id=emp.id,
            project_id=proj.id,
            week_start=d(2026, 5, 4),
            allocated_hours=D("12.00"),
        )
        with _pg_sql(db) as del_proj_sql, pytest.raises(ProjectInUseError):
            await t_svc.delete_project(db, company=co, project_id=proj.id)
        assert _fu(del_proj_sql, "from time_project")

        await vp_svc.delete_allocation(db, company=co, allocation_id=alloc.id)
        await t_svc.delete_project(db, company=co, project_id=proj.id)

        # #157: stop_clock handles clock.user_id is None cleanly (GDPR-deleted user).
        proj2 = (
            await t_svc.create_project(db, company=co, user=user, name="ClockProj", code="CP157")
        ).project
        orphan_clock = ActiveClockIn(
            company_id=co.id,
            user_id=None,
            employee_id=emp.id,
            project_id=proj2.id,
            activity="Stemple uten bruker",
            description="",
            billable=True,
            entry_kind=TimeEntryKind.NORMAL.value,
            started_at=datetime(2026, 5, 4, 8, 0, tzinfo=UTC),
        )
        db.add(orphan_clock)
        await db.flush()
        stopped = await tl_svc.stop_clock(
            db,
            company=co,
            user=user,
            clock_id=orphan_clock.id,
            ended_at=datetime(2026, 5, 4, 10, 0, tzinfo=UTC),
        )
        assert stopped.user_id == user.id
        assert stopped.duration_seconds == 7200


# === 2. Lønn (#70, #75, #76) ===


@pytest.mark.anyio
async def test_wave16_70_reverse_nav_refund_unlinks_absence_record(
    database_url: str, pii_key: str
) -> None:
    """#70: reverse_nav_refund clears AbsenceRecord.nav_refund_claim_id."""
    del pii_key
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "l70@wave16.test")
        emp = await _seed_emp(db, co, fnr=FNR_1, name="Syk Ansatt", af="AF-70-1")

        absence = await frav_svc.create_absence(
            db,
            company=co,
            employee_id=emp.id,
            kind=AbsenceKind.SYKEMELDING.value,
            start_date=d(2026, 3, 1),
            end_date=d(2026, 3, 25),
            status=AbsenceStatus.UTKAST.value,
            user_id=user.id,
        )
        await frav_svc.approve_absence(db, company=co, absence_id=absence.id, user_id=user.id)
        linked_abs, claim = await frav_svc.create_nav_refund_from_absence(
            db,
            company=co,
            absence_id=absence.id,
            refund_amount=D("12000.00"),
            user_id=user.id,
        )
        assert linked_abs.nav_refund_claim_id == claim.id

        reversed_claim = await nav_refund.reverse_nav_refund(
            db,
            company=co,
            claim_id=claim.id,
            reason="Feil beregningsgrunnlag, sender nytt krav",
            user_id=user.id,
        )
        assert reversed_claim.status == "reversert"

        refreshed = await db.scalar(
            select(AbsenceRecord)
            .where(AbsenceRecord.id == absence.id, AbsenceRecord.company_id == co.id)
            .execution_options(populate_existing=True)
        )
        assert refreshed is not None
        assert refreshed.nav_refund_claim_id is None

        # Absence can now be linked to a replacement claim cleanly.
        relinked, claim2 = await frav_svc.create_nav_refund_from_absence(
            db,
            company=co,
            absence_id=absence.id,
            refund_amount=D("13500.00"),
            user_id=user.id,
        )
        assert claim2.id != claim.id
        assert relinked.nav_refund_claim_id == claim2.id


@pytest.mark.anyio
async def test_wave16_75_link_employee_user_for_update_locks(
    database_url: str, pii_key: str
) -> None:
    """#75: link_employee_user locks CompanyMembership -> Employee FOR UPDATE."""
    del pii_key
    async with _open(database_url) as (_, factory), factory() as db:
        co, _ = await _seed_co(db, "l75a@wave16.test", orgnr="910000012")
        co_other, _ = await _seed_co(db, "l75b@wave16.test", orgnr="910000039")
        emp1 = await _seed_emp(db, co, fnr=FNR_1, name="Ansatt 1", af="AF-75-1")
        emp2 = await _seed_emp(db, co, fnr=FNR_2, name="Ansatt 2", af="AF-75-2")
        emp_other = await _seed_emp(db, co_other, fnr=FNR_1, name="Annen", af="AF-75-X")

        member = User(email="member75@wave16.test", full_name="Medlem", password_hash="x")
        db.add(member)
        await db.flush()
        db.add(
            CompanyMembership(
                company_id=co.id, user_id=member.id, role=OrganizationRole.EMPLOYEE.value
            )
        )
        await db.flush()

        with _pg_sql(db) as log:
            linked = await lonn_svc.link_employee_user(
                db, company=co, employee_id=emp1.id, user_id=member.id
            )
        assert linked.user_id == member.id
        cm_i = _fu(log, "from company_membership")
        emp_i = _fu(log, "from employee")
        assert cm_i and emp_i and cm_i[0] < emp_i[0]

        with pytest.raises(PayrollRunConflictError):
            await lonn_svc.link_employee_user(
                db, company=co, employee_id=emp2.id, user_id=member.id
            )

        # Sibling company employee always raises 404 before membership validation.
        with pytest.raises(EmployeeNotFoundError):
            await lonn_svc.link_employee_user(
                db, company=co, employee_id=emp_other.id, user_id=999999
            )


def test_wave16_76_payslip_tax_basis_non_taxable_trekk_and_june_negative_regular_gross() -> None:
    """#76: Payslip Grunnlag matches _monthly_tax for trekk and June negative regular gross."""

    def _make_data(
        *,
        base_salary: Decimal,
        bonus: Decimal = ZERO,
        vacation_deduction: Decimal = ZERO,
        gross_salary: Decimal,
        forskuddstrekk: Decimal,
        variable_lines: tuple[payslip_pdf.PayslipVariableLine, ...] = (),
    ) -> payslip_pdf.PayslipData:
        return payslip_pdf.PayslipData(
            company_name="Basis Test AS",
            company_orgnr="910000012",
            company_address="Storgata 1, Oslo",
            employee_name="Ola Basis",
            employee_number="1",
            employee_bank_account=None,
            fte_percent=D("100.00"),
            period="2026-06",
            payday=d(2026, 6, 25),
            voucher_number="LONN-2026-06",
            is_june_settlement=vacation_deduction > ZERO,
            halv_skatt=False,
            skattekort_type="prosentkort",
            skattekort_tabell=None,
            skattekort_prosent=D("30.00"),
            base_salary=base_salary,
            bonus=bonus,
            other_taxable=ZERO,
            vacation_deduction=vacation_deduction,
            holiday_pay_payout=ZERO,
            gross_salary=gross_salary,
            forskuddstrekk=forskuddstrekk,
            net_pay=gross_salary - forskuddstrekk,
            feriepenger_basis=gross_salary,
            feriepenger_rate=D("0.12"),
            feriepenger_accrued=ZERO,
            otp_amount=ZERO,
            ytd_gross=gross_salary,
            ytd_forskuddstrekk=forskuddstrekk,
            ytd_feriepenger_basis=gross_salary,
            ytd_feriepenger_accrued=ZERO,
            variable_lines=variable_lines,
        )

    # Non-taxable gross trekk does NOT reduce tax basis (50 000, not 45 000).
    non_tax_trekk = payslip_pdf.PayslipVariableLine(
        kind=PayrollVariableKind.TREKK.value,
        description="Kantine",
        hours=None,
        rate=None,
        amount=D("5000.00"),
        is_net_deduction=False,
        taxable=False,
    )
    txt_non_tax = _pdf_text(
        payslip_pdf.render_payslip_pdf(
            _make_data(
                base_salary=D("50000.00"),
                gross_salary=D("45000.00"),
                forskuddstrekk=D("15000.00"),
                variable_lines=(non_tax_trekk,),
            )
        )
    )
    assert "Forskuddstrekk 50 000,00" in txt_non_tax

    # Taxable gross trekk DOES reduce tax basis (45 000).
    tax_trekk = payslip_pdf.PayslipVariableLine(
        kind=PayrollVariableKind.TREKK.value,
        description="Ubetalt permisjon",
        hours=None,
        rate=None,
        amount=D("5000.00"),
        is_net_deduction=False,
        taxable=True,
    )
    txt_tax = _pdf_text(
        payslip_pdf.render_payslip_pdf(
            _make_data(
                base_salary=D("50000.00"),
                gross_salary=D("45000.00"),
                forskuddstrekk=D("13500.00"),
                variable_lines=(tax_trekk,),
            )
        )
    )
    assert "Forskuddstrekk 45 000,00" in txt_tax

    # June 5-week negative regular gross (50 000 - 57 692.31 < 0 -> clamped 0) + 10 000 bonus
    # => tax basis is 10 000,00 (NOT gross_salary 2 307,69).
    txt_june = _pdf_text(
        payslip_pdf.render_payslip_pdf(
            _make_data(
                base_salary=D("50000.00"),
                vacation_deduction=D("57692.31"),
                bonus=D("10000.00"),
                gross_salary=D("2307.69"),
                forskuddstrekk=D("3000.00"),
            )
        )
    )
    assert "Forskuddstrekk 10 000,00" in txt_june
    assert "Forskuddstrekk 2 307,69" not in txt_june


# === 3. Fravær & Vaktplan (#59, #71, #72, #73) ===


@pytest.mark.anyio
async def test_wave16_59_71_fravaer_delete_allowed_statuses_and_endring_duplicate(
    database_url: str, pii_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#59 allowed_statuses lock in delete_absence; #71 Endring duplicate excludes prior UUID."""
    del pii_key
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "f59@wave16.test")
        emp = await _seed_emp(db, co, fnr=FNR_1, name="Fravaer Ansatt", af="AF-59-1")

        # #59: delete_absence enforces allowed_statuses under Employee -> AbsenceRecord FOR UPDATE.
        rec = await frav_svc.create_absence(
            db,
            company=co,
            employee_id=emp.id,
            kind=AbsenceKind.FERIE.value,
            start_date=d(2026, 7, 6),
            end_date=d(2026, 7, 10),
            status=AbsenceStatus.SOKT.value,
            user_id=user.id,
        )
        await frav_svc.reject_absence(
            db, company=co, absence_id=rec.id, reason="Ikke bemanning", user_id=user.id
        )

        with _pg_sql(db) as del_sql, pytest.raises(AbsenceStateError, match="ubehandlede"):
            await frav_svc.delete_absence(
                db,
                company=co,
                absence_id=rec.id,
                allowed_statuses=(AbsenceStatus.SOKT.value, AbsenceStatus.UTKAST.value),
            )
        emp_i = _fu(del_sql, "from employee")
        abs_i = _fu(del_sql, "from absence_record")
        assert emp_i and abs_i and emp_i[0] < abs_i[0]

        # Manager (allowed_statuses=None) can still delete a rejected absence.
        await frav_svc.delete_absence(db, company=co, absence_id=rec.id)

        # #71: Endring on NavDuplicateError must not adopt prior_nav_innsending_id or local_foresp.
        foresp = NavForespoersel(
            company_id=co.id,
            api_family=NavApiFamily.SYKEPENGER.value,
            nav_forespoersel_id=UUID_FORESP,
            underenhet_orgnr="910000047",
            employee_id=emp.id,
            status="BESVART",
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            nav_inntektsmelding_id=UUID_OLD,
        )
        db.add(foresp)
        await db.flush()

        draft = await frav_svc.create_inntektsmelding_draft(
            db,
            company=co,
            employee_id=emp.id,
            first_absence_day=d(2026, 3, 1),
            employer_period_start=d(2026, 3, 1),
            employer_period_end=d(2026, 3, 16),
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            nav_forespoersel_id=UUID_FORESP,
            user_id=user.id,
        )
        draft.status = InntektsmeldingStatus.GODKJENT_NAV.value
        draft.nav_status = "GODKJENT"
        draft.nav_innsending_id = UUID_OLD
        await db.commit()

        async def _fake_token(*_args: Any, **_kwargs: Any) -> tuple[str, str]:
            return "tok", "910000012"

        async def _fake_submit(*_args: Any, **_kwargs: Any) -> Any:
            raise NavDuplicateError(
                f"Duplikat: allerede registrert med id {UUID_OLD}",
                status_code=409,
                code="DUPLIKAT",
                correlation_id=str(uuid.uuid4()),
            )

        async def _fake_lookup(*_args: Any, **_kwargs: Any) -> tuple[str | None, str | None]:
            return UUID_OLD, "BESVART"

        monkeypatch.setattr(nav_sync, "_acquire_nav_token", _fake_token)
        monkeypatch.setattr(nav_syk, "submit_inntektsmelding", _fake_submit)
        monkeypatch.setattr(
            "myntos.domain.fravaer._nav_inntektsmelding._lookup_forespoersel_at_nav", _fake_lookup
        )

        with pytest.raises(NavInntektsmeldingStateError, match="duplikat"):
            await nav_sync.submit_inntektsmelding_to_nav(
                db,
                co,
                draft.id,
                contact_name="Ola Leder",
                contact_phone="99887766",
                aarsak_innsending="Endring",
                user_id=user.id,
            )

        reloaded = await frav_svc.get_inntektsmelding_draft(
            db, co, draft.id, populate_existing=True
        )
        assert reloaded.status == InntektsmeldingStatus.SENDT_NAV.value
        assert reloaded.nav_status == "DUPLIKAT"
        assert reloaded.nav_innsending_id is None


@pytest.mark.anyio
async def test_wave16_72_73_vaktplan_capacity_per_week_and_swap_requires_published(
    database_url: str, pii_key: str
) -> None:
    """#72 per-week capacity honors start/end dates & transitions; #73 swap requires PUBLISERT."""
    del pii_key
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "vp72@wave16.test")
        # Role A: Mar 2 .. Mar 11 (100% = 37.50h), Role B: Mar 12 .. Mar 22 (50% = 18.75h),
        # Role C: future starting Mar 30 (100% = 37.50h).
        emp = await _seed_emp(
            db,
            co,
            fnr=FNR_1,
            name="Bytte Rolle",
            af="AF-72-A",
            fte_percent=D("100.00"),
            hours_per_week=D("37.50"),
            start_date=d(2026, 3, 2),
            end_date=d(2026, 3, 11),
        )
        await lonn_svc.create_employment(
            db,
            company=co,
            employee_id=emp.id,
            arbeidsforhold_id="AF-72-B",
            start_date=d(2026, 3, 12),
            end_date=d(2026, 3, 22),
            occupation_code="2512104",
            fte_percent=D("50.00"),
            hours_per_week=D("37.50"),
            monthly_salary=D("25000.00"),
        )
        await lonn_svc.create_employment(
            db,
            company=co,
            employee_id=emp.id,
            arbeidsforhold_id="AF-72-C",
            start_date=d(2026, 3, 30),
            end_date=None,
            occupation_code="2512104",
            fte_percent=D("100.00"),
            hours_per_week=D("37.50"),
            monthly_salary=D("50000.00"),
        )
        # Concurrent two 50% positions -> sums to 37.50h in active week.
        emp_conc = await _seed_emp(
            db,
            co,
            fnr=FNR_2,
            name="Delt Stilling",
            af="AF-72-D1",
            fte_percent=D("50.00"),
            hours_per_week=D("37.50"),
            start_date=d(2026, 3, 2),
        )
        await lonn_svc.create_employment(
            db,
            company=co,
            employee_id=emp_conc.id,
            arbeidsforhold_id="AF-72-D2",
            start_date=d(2026, 3, 2),
            occupation_code="2512104",
            fte_percent=D("50.00"),
            hours_per_week=D("37.50"),
            monthly_salary=D("25000.00"),
            is_primary=False,
        )

        await db.flush()
        db.expire(emp, ["employments"])
        db.expire(emp_conc, ["employments"])
        matrix = await vp_cap.get_capacity_matrix(
            db, company=co, start_week_date=d(2026, 3, 2), weeks=5
        )
        row_emp = next(r for r in matrix.rows if r.employee_id == emp.id)
        caps = [w.capacity_hours for w in row_emp.weeks]
        # W1 (Mar 2): 37.50; W2 (Mar 9, Wed->Thu transition): 3*7.50 + 2*3.75 = 30.00;
        # W3 (Mar 16): 18.75; W4 (Mar 23, gap before future Role C): 0.00; W5 (Mar 30): 37.50.
        assert caps == [D("37.50"), D("30.00"), D("18.75"), D("0.00"), D("37.50")]

        row_conc = next(r for r in matrix.rows if r.employee_id == emp_conc.id)
        assert [w.capacity_hours for w in row_conc.weeks] == [D("37.50")] * 5

        # #73: UTKAST shift cannot have a swap created, nor be approved if reverted to UTKAST.
        draft_shift = await vp_svc.create_shift(
            db,
            company=co,
            shift_date=d(2026, 5, 4),
            start_time="08:00",
            end_time="16:00",
            employee_id=emp.id,
            role_label="Utkastvakt",
            status_value=WorkShiftStatus.UTKAST.value,
        )
        with pytest.raises(ShiftStateError, match="publisert"):
            await vp_svc.create_swap_request(
                db, company=co, shift_id=draft_shift.id, from_employee_id=emp.id
            )
        assert draft_shift.status == WorkShiftStatus.UTKAST.value

        pub_shift = await vp_svc.create_shift(
            db,
            company=co,
            shift_date=d(2026, 5, 5),
            start_time="08:00",
            end_time="16:00",
            employee_id=emp.id,
            role_label="Publisert",
            status_value=WorkShiftStatus.PUBLISERT.value,
        )
        swap = await vp_svc.create_swap_request(
            db, company=co, shift_id=pub_shift.id, from_employee_id=emp.id
        )
        await vp_svc.update_shift(
            db, company=co, shift_id=pub_shift.id, status_value=WorkShiftStatus.UTKAST.value
        )
        with pytest.raises(ShiftStateError, match="upublisert"):
            await vp_svc.decide_swap_request(
                db, company=co, swap_id=swap.id, approve=True, decided_by_user_id=user.id
            )


# === 4. A-melding (#41, #42, #43, #44, #125, #126) ===


@pytest.mark.anyio
async def test_wave16_41_42_125_126_amelding_service_and_elsewhere(
    database_url: str, pii_key: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#41 _persist_xml_key cleanup, #42 A07 lock order, #125 in-flight UTKAST, #126 A03 guard."""
    del pii_key
    storage = LocalDocumentStorage(tmp_path / "am_w16_blobs")
    async with _open(database_url) as (eng, factory), factory() as db:
        co, user = await _seed_co(db, "am41@wave16.test")
        await _seed_emp(db, co, fnr=FNR_1, name="Amelding Ansatt", af="AF-AM-1")

        async def _approved_sysuser(*_args: Any, **_kwargs: Any) -> Any:
            return SimpleNamespace(external_ref="sys-w16")

        monkeypatch.setattr(sys_svc, "approved_for_resource", _approved_sysuser)
        await db.commit()

        class _Tok:
            async def get_access_token(self, *_args: Any, **_kwargs: Any) -> str:
                return "mp-token"

        monkeypatch.setattr(am_svc, "is_amelding_available", lambda _cfg=None: True)
        monkeypatch.setattr(am_svc, "get_token_provider", _Tok)

        # #41: Error/cancel during _persist_xml_key resets submitted_at and deletes R2 blob.
        saved_keys: list[str] = []
        orig_save = storage.save

        async def _tracking_save(*args: Any, **kwargs: Any) -> str:
            key = await orig_save(*args, **kwargs)
            saved_keys.append(key)
            return key

        monkeypatch.setattr(storage, "save", _tracking_save)

        orig_run_unint = db_run_uninterruptible
        fail_next_persist = True

        async def _fail_persist(coro: Any) -> Any:
            nonlocal fail_next_persist
            if fail_next_persist and getattr(coro, "__qualname__", "").endswith("_persist_xml_key"):
                fail_next_persist = False
                coro.close()
                raise asyncio.CancelledError
            return await orig_run_unint(coro)

        monkeypatch.setattr(am_svc, "run_uninterruptible", _fail_persist)

        with pytest.raises(asyncio.CancelledError):
            await am_svc.submit(db, storage, company=co, year=2026, month=3, user_id=user.id)

        assert len(saved_keys) == 1
        assert not (tmp_path / "am_w16_blobs" / saved_keys[0]).exists()
        failed_row = await db.scalar(
            select(AmeldingSubmission)
            .where(AmeldingSubmission.company_id == co.id, AmeldingSubmission.year == 2026)
            .execution_options(populate_existing=True)
        )
        assert failed_row is not None
        assert failed_row.status == AmeldingStatus.FEILET.value
        assert failed_row.submitted_at is None
        assert failed_row.a02_xml_storage_key is None
        assert await am_svc._latest_active_meldings_id(db, co, year=2026, month=3) is None

        monkeypatch.setattr(am_svc, "run_uninterruptible", orig_run_unint)

        # #125: In-flight UTKAST with submitted_at != None blocks record_filed_elsewhere & A07 sync.
        inflight = AmeldingSubmission(
            company_id=co.id,
            year=2026,
            month=4,
            period="2026-04",
            status=AmeldingStatus.UTKAST.value,
            idempotency_key=str(uuid.uuid4()),
            opplysningspliktig_orgnr="910000012",
            virksomhet_orgnr="910000047",
            submitted_at=datetime(2026, 4, 25, 10, 0, tzinfo=UTC),
        )
        db.add(inflight)
        await db.flush()

        with pytest.raises(AmeldingAlreadyClosedError):
            await am_elsewhere.record_filed_elsewhere(
                db,
                company=co,
                year=2026,
                month=4,
                filed_on=d(2026, 4, 25),
                user_id=user.id,
                today=d(2026, 5, 10),
            )
        synced_skip = await am_elsewhere.sync_elsewhere_from_a07_months(
            db,
            company=co,
            months=[
                ske_amelding.A07MonthlyRow(
                    period="2026-04",
                    gross=D("50000.00"),
                    forskuddstrekk=D("15000.00"),
                    aga=D("7050.00"),
                    aga_basis=D("50000.00"),
                )
            ],
            a07_reference="A07-SKIP",
            user_id=user.id,
            today=d(2026, 5, 10),
        )
        assert synced_skip == []
        await db.commit()

        # #42: fetch_and_reconcile_a07 locks Company FOR UPDATE post-I/O BEFORE inserting
        # AmeldingReconciliation AND re-queries fresh ledger totals after HTTP I/O.
        async def _fake_a07(*_args: Any, **_kwargs: Any) -> ske_amelding.A07Report:
            # Simulate a payroll run being posted in another session while A07 HTTP is in flight.
            async with factory() as other_db:
                co2 = await other_db.scalar(select(Company).where(Company.id == co.id))
                assert co2 is not None
                draft = await lonn_svc.create_payroll_run_draft(
                    other_db,
                    company=co2,
                    user_id=user.id,
                    year=2026,
                    month=3,
                    payday=d(2026, 3, 25),
                )
                await lonn_svc.post_payroll_run(
                    other_db, storage, company=co2, payroll_run_id=draft.id, user_id=user.id
                )
                await other_db.commit()
            return ske_amelding.A07Report(
                reference="A07-W16",
                sum_gross=D("50000.00"),
                sum_forskuddstrekk=D("15000.00"),
                sum_aga=D("7191.00"),
                sum_aga_basis=D("51000.00"),
                months=(),
                raw={"maaneder": []},
            )

        monkeypatch.setattr(ske_amelding, "fetch_a07_reconciliation", _fake_a07)
        cursor_sql: list[str] = []

        def _on_cursor(
            _conn: Any, _cursor: Any, statement: str, *_args: Any, **_kwargs: Any
        ) -> None:
            cursor_sql.append(statement.lower())

        event.listen(eng.sync_engine, "before_cursor_execute", _on_cursor)
        try:
            with _pg_sql(db) as a07_sql:
                rec_res, rec_row, _ = await am_svc.fetch_and_reconcile_a07(
                    db,
                    company=co,
                    year=2026,
                    month_from=3,
                    month_to=3,
                    user_id=user.id,
                    today=d(2026, 4, 10),
                )
        finally:
            event.remove(eng.sync_engine, "before_cursor_execute", _on_cursor)
        assert rec_res.ledger_5000 == D("50000.00")
        assert rec_row.ledger_5000 == D("50000.00")
        co_fu = _fu(a07_sql, "from company")
        assert co_fu
        # Verify Company FOR UPDATE executed before inserting AmeldingReconciliation.
        co_sel_idx = [
            i for i, s in enumerate(cursor_sql) if "select company.id" in s or "from company" in s
        ]
        ins_rec = [
            i for i, s in enumerate(cursor_sql) if "insert into amelding_reconciliation" in s
        ]
        assert co_sel_idx and ins_rec and co_sel_idx[0] < ins_rec[0]
        await db.commit()

        # #126: poll_a03_feedback guards terminal GODKJENT against downgrade to sendt,
        # deletes superseded a03_storage_key post-commit, and get_submission uses populate_existing.
        old_a03_key = await storage.save(
            content=b'{"old": true}', filename="old-a03.json", content_type="application/json"
        )
        sub = AmeldingSubmission(
            company_id=co.id,
            year=2026,
            month=5,
            period="2026-05",
            status=AmeldingStatus.SENDT.value,
            idempotency_key=str(uuid.uuid4()),
            forsendelses_id="f-126",
            opplysningspliktig_orgnr="910000012",
            virksomhet_orgnr="910000047",
            a03_storage_key=old_a03_key,
        )
        db.add(sub)
        await db.commit()

        # First poll transitions SENDT -> GODKJENT and deletes old_a03_key post-commit.
        fb_ok = ske_amelding.A03Feedback(
            forsendelses_id="f-126",
            status=AmeldingStatus.GODKJENT.value,
            status_code="mottatt",
            messages=(),
            payment=ske_amelding.A03PaymentInfo(),
            raw_bytes=b'{"status": "godkjent"}',
        )

        async def _fetch_ok(*_a: Any, **_kw: Any) -> ske_amelding.A03Feedback:
            return fb_ok

        monkeypatch.setattr(ske_amelding, "fetch_a03_feedback", _fetch_ok)
        updated = await am_svc.poll_a03_feedback(db, storage, company=co, amelding_id=sub.id)
        assert updated.status == AmeldingStatus.GODKJENT.value
        good_a03_key = updated.a03_storage_key
        assert good_a03_key is not None and good_a03_key != old_a03_key
        assert not (tmp_path / "am_w16_blobs" / old_a03_key).exists()
        assert (tmp_path / "am_w16_blobs" / good_a03_key).exists()

        # Second poll returning stale 'sendt' keeps GODKJENT and cleans up the new blob.
        saved_keys.clear()
        fb_stale = ske_amelding.A03Feedback(
            forsendelses_id="f-126",
            status=AmeldingStatus.SENDT.value,
            status_code="venter",
            messages=(),
            payment=ske_amelding.A03PaymentInfo(),
            raw_bytes=b'{"status": "sendt"}',
        )

        async def _fetch_stale(*_a: Any, **_kw: Any) -> ske_amelding.A03Feedback:
            return fb_stale

        monkeypatch.setattr(ske_amelding, "fetch_a03_feedback", _fetch_stale)
        co_id = co.id
        sub_id = sub.id
        kept = await am_svc.poll_a03_feedback(db, storage, company=co, amelding_id=sub_id)
        assert kept.status == AmeldingStatus.GODKJENT.value
        assert kept.a03_storage_key == good_a03_key
        assert len(saved_keys) == 1
        assert not (tmp_path / "am_w16_blobs" / saved_keys[0]).exists()
        assert (tmp_path / "am_w16_blobs" / good_a03_key).exists()

        # get_submission refreshes via populate_existing=True after external DB mutation.
        async with factory() as other_db:
            other_sub = await other_db.scalar(
                select(AmeldingSubmission).where(AmeldingSubmission.id == sub_id)
            )
            assert other_sub is not None
            other_sub.a03_status_code = "oppdatert_eksternt"
            await other_db.commit()
        co_fresh = await db.scalar(select(Company).where(Company.id == co_id))
        assert co_fresh is not None
        refreshed_sub = await am_svc.get_submission(db, co_fresh, sub_id)
        assert refreshed_sub.a03_status_code == "oppdatert_eksternt"


@pytest.mark.anyio
async def test_wave16_43_44_amelding_future_end_date_and_employment_type_gating_xsd(
    database_url: str, pii_key: str, tmp_path: Path
) -> None:
    """#43 omit future end_date/end_reason; #44 gate FRILANSER/PENSJON fields; XSD-valid."""
    del pii_key
    async with _open(database_url) as (_, factory), factory() as db:
        co, _ = await _seed_co(db, "am43@wave16.test")
        # 1. Ordinary employee resigning in May (future for March, current for May).
        await _seed_emp(
            db,
            co,
            fnr=FNR_1,
            name="Ordinaer Slutter Mai",
            af="AF-ORD-1",
            start_date=d(2026, 1, 1),
            end_date=d(2026, 5, 31),
            end_reason="arbeidstakerHarSagtOppSelv",
            employment_type=EmploymentType.ORDINAERT.value,
            occupation_code="2512104",
        )
        # 2. Frilanser ending in March (should emit ONLY id, type, start, sluttdato).
        await _seed_emp(
            db,
            co,
            fnr=FNR_2,
            name="Frilanser Person",
            af="AF-FRI-1",
            start_date=d(2026, 1, 15),
            end_date=d(2026, 3, 20),
            end_reason="arbeidstakerHarSagtOppSelv",
            employment_type=EmploymentType.FRILANSER.value,
            occupation_code="2512104",
            salary=ZERO,
        )
        # 3. Pensjon recipient (should emit ONLY typeArbeidsforhold).
        await _seed_emp(
            db,
            co,
            fnr=FNR_3,
            name="Pensjon Person",
            af="AF-PEN-1",
            start_date=d(2026, 1, 1),
            end_date=d(2026, 3, 31),
            end_reason="arbeidstakerHarSagtOppSelv",
            employment_type=EmploymentType.PENSJON.value,
            occupation_code="2512104",
            salary=ZERO,
        )

        # Build for 2026-03: future end_date (2026-05-31) must be omitted.
        payload_mar = await am_builder.build_amelding(
            db, company=co, year=2026, month=3, include_fnr=True
        )
        assert payload_mar.submittable is True
        ord_mar = next(
            af
            for p in payload_mar.inntektsmottakere
            for af in p.arbeidsforhold
            if af.arbeidsforhold_id == "AF-ORD-1"
        )
        assert ord_mar.end_date is None and ord_mar.end_reason is None

        xml_mar = am_xml.build_a02_xml(payload_mar, meldings_id="w16-mar-1")
        _assert_valid_a02_xsd(xml_mar, tmp_path)
        json_mar = am_json.build_a02_json(payload_mar, meldings_id="w16-mar-1")

        ns = {"a": AMELDING_NAMESPACE}
        root_mar = ET.fromstring(xml_mar)  # noqa: S314
        xml_afs = {
            (af.findtext("a:typeArbeidsforhold", namespaces=ns) or ""): af
            for af in root_mar.findall(".//a:arbeidsforhold", namespaces=ns)
        }
        json_afs = {
            af["typeArbeidsforhold"]: af
            for m in json_mar["leveranse"]["oppgave"]["virksomhet"][0]["inntektsmottaker"]
            for af in m.get("arbeidsforhold", [])
        }

        # ORDINAERT in March: no sluttdato / aarsakTilSluttdato; has ordinary fields.
        ord_xml = xml_afs[EmploymentType.ORDINAERT.value]
        assert ord_xml.find("a:sluttdato", namespaces=ns) is None
        assert ord_xml.find("a:aarsakTilSluttdato", namespaces=ns) is None
        assert ord_xml.findtext("a:yrke", namespaces=ns) == "2512104"
        ord_json = json_afs[EmploymentType.ORDINAERT.value]
        assert "sluttdato" not in ord_json and "aarsakTilSluttdato" not in ord_json
        assert ord_json["yrke"] == "2512104"

        # FRILANSER: ONLY arbeidsforholdId, typeArbeidsforhold, startdato, sluttdato.
        fri_xml = xml_afs[EmploymentType.FRILANSER.value]
        fri_tags = [child.tag.split("}")[-1] for child in fri_xml]
        assert fri_tags == ["arbeidsforholdId", "typeArbeidsforhold", "startdato", "sluttdato"]
        fri_json = json_afs[EmploymentType.FRILANSER.value]
        assert set(fri_json.keys()) == {
            "arbeidsforholdId",
            "typeArbeidsforhold",
            "startdato",
            "sluttdato",
        }

        # PENSJON: ONLY typeArbeidsforhold.
        pen_xml = xml_afs[EmploymentType.PENSJON.value]
        pen_tags = [child.tag.split("}")[-1] for child in pen_xml]
        assert pen_tags == ["typeArbeidsforhold"]
        pen_json = json_afs[EmploymentType.PENSJON.value]
        assert set(pen_json.keys()) == {"typeArbeidsforhold"}

        # Build for 2026-05: ORDINAERT end_date 2026-05-31 IS <= period_end -> emitted!
        payload_may = await am_builder.build_amelding(
            db, company=co, year=2026, month=5, include_fnr=True
        )
        xml_may = am_xml.build_a02_xml(payload_may, meldings_id="w16-may-1")
        _assert_valid_a02_xsd(xml_may, tmp_path)
        json_may = am_json.build_a02_json(payload_may, meldings_id="w16-may-1")
        root_may = ET.fromstring(xml_may)  # noqa: S314
        ord_may_xml = root_may.find(".//a:arbeidsforhold", namespaces=ns)
        assert ord_may_xml is not None
        assert ord_may_xml.findtext("a:sluttdato", namespaces=ns) == "2026-05-31"
        assert (
            ord_may_xml.findtext("a:aarsakTilSluttdato", namespaces=ns)
            == "arbeidstakerHarSagtOppSelv"
        )
        ord_may_json = json_may["leveranse"]["oppgave"]["virksomhet"][0]["inntektsmottaker"][0][
            "arbeidsforhold"
        ][0]
        assert ord_may_json["sluttdato"] == "2026-05-31"
        assert ord_may_json["aarsakTilSluttdato"] == "arbeidstakerHarSagtOppSelv"


# === 5. NAV Integrations (#77, #79, #81, #82) ===


@pytest.mark.anyio
async def test_wave16_77_79_81_82_nav_integrations_hardening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#77 strict 2xx, #79 fnr redaction, #81 Decimal/JSON safety, #82 orgnr validation & check."""
    cfg = Settings(
        nav_sykepenger_api_base_url="https://sykepenger-api.ekstern.dev.nav.no",
        nav_foreldrepenger_api_base_url="https://foreldrepenger-inntektsmelding-api.ekstern.dev.nav.no",
        nav_sif_api_base_url="https://k9-inntektsmelding-api.ekstern.dev.nav.no",
    )

    # #79: Adjacent underscore/letters around 11-digit fnr are scrubbed; 12-digit numbers preserved.
    scrubbed = nav_errors.redact_fnr_like("fnr_01019012345 user01019012345x ref=123456789012")
    assert "01019012345" not in scrubbed
    assert scrubbed == "fnr_*********** user***********x ref=123456789012"

    # #81: parse_decimal rejects NaN, Infinity, huge exponents, huge ints, booleans.
    assert nav_errors.parse_decimal(Decimal("NaN")) is None
    assert nav_errors.parse_decimal(Decimal("Infinity")) is None
    assert nav_errors.parse_decimal("NaN") is None
    assert nav_errors.parse_decimal("1e999999999") is None
    assert nav_errors.parse_decimal(10**100) is None
    assert nav_errors.parse_decimal(True) is None
    assert nav_errors.parse_decimal("1234.56") == D("1234.56")

    # #81: parse_json_decimal catches NaN, Infinity, RecursionError, UnicodeDecodeError.
    for bad_bytes in (b"NaN", b"Infinity", b"\xff\xfe", b"{bad"):
        resp = httpx.Response(200, content=bad_bytes)
        with pytest.raises(NavLpsError):
            nav_errors.parse_json_decimal(resp, api_name="sykepenger", correlation_id="c1")

    def _boom_recursion(_content: bytes) -> Any:
        raise RecursionError("max depth")

    orig_loads = nav_errors._loads_decimal_json
    monkeypatch.setattr(nav_errors, "_loads_decimal_json", _boom_recursion)
    with pytest.raises(NavLpsError):
        nav_errors.parse_json_decimal(
            httpx.Response(200, content=b"{}"), api_name="sykepenger", correlation_id="c1r"
        )
    monkeypatch.setattr(nav_errors, "_loads_decimal_json", orig_loads)

    # #81: parse_ainntekt_payload handles NaN/huge exponent strings without InvalidOperation.
    ain = nav_errors.parse_ainntekt_payload(
        {
            "inntektPerMaaned": {"2026-01": "NaN", "2026-02": "1e99", "2026-03": "50000.125"},
            "gjennomsnittAvMaaneder": "1e99",
        },
        api_name="sykepenger",
        correlation_id="c2",
    )
    assert ain.inntekt_per_maaned == {
        "2026-01": None,
        "2026-02": None,
        "2026-03": D("50000.13"),
    }
    assert ain.gjennomsnitt_av_maaneder == D("0.00")

    # #81: raise_for_nav_error survives invalid UTF-8 and deeply nested error bodies.
    for bad_err_bytes in (b"\xff\xfe", b"{" * 2500 + b"}" * 2500):
        err_resp = httpx.Response(500, content=bad_err_bytes)
        with pytest.raises(NavLpsError) as exc_info:
            nav_errors.raise_for_nav_error(
                err_resp, api_name="sykepenger", operation="test", correlation_id="c3"
            )
        assert exc_info.value.status_code == 500

    # #77: HTTP 302 redirect rejected by _post_nav_json, _get_nav_json, and fetch_sykmelding_pdf.
    def _redirect_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example/"})

    redirect_client = lambda: httpx.AsyncClient(  # noqa: E731
        transport=httpx.MockTransport(_redirect_handler), follow_redirects=False
    )
    with pytest.raises(NavLpsError) as r_post:
        await nav_common._post_nav_json(
            client_factory=redirect_client,
            url="https://sykepenger-api.ekstern.dev.nav.no/v1/test",
            token="t",
            body={},
            api_name="sykepenger",
            operation="post",
            network_error_message="net",
            log=nav_syk.logger,
        )
    assert r_post.value.status_code == 302

    with pytest.raises(NavLpsError) as r_get:
        await nav_common._get_nav_json(
            client_factory=redirect_client,
            url="https://sykepenger-api.ekstern.dev.nav.no/v1/test",
            token="t",
            api_name="sykepenger",
            operation="get",
            network_error_message="net",
            log=nav_syk.logger,
        )
    assert r_get.value.status_code == 302

    monkeypatch.setattr(nav_syk, "_client", redirect_client)
    with pytest.raises(NavLpsError) as r_pdf:
        await nav_syk.fetch_sykmelding_pdf("t", sykmelding_id=UUID_OLD, settings=cfg)
    assert r_pdf.value.status_code == 302

    # #81: sykepenger.fetch_sykmeldinger handles huge/NaN grad without InvalidOperation.
    def _nan_grad_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "sykmeldingId": UUID_OLD,
                    "orgnr": "910000047",
                    "sykmeldingsperioder": [
                        {"fom": "2026-03-01", "tom": "2026-03-10", "grad": "1e99"}
                    ],
                },
                {
                    "sykmeldingId": UUID_FORESP,
                    "orgnr": "910000047",
                    "fom": "2026-03-01",
                    "tom": "2026-03-10",
                    "grad": "NaN",
                },
            ],
        )

    monkeypatch.setattr(
        nav_syk,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(_nan_grad_handler)),
    )
    syks = await nav_syk.fetch_sykmeldinger("t", orgnr="910000047", settings=cfg)
    assert len(syks) == 2
    assert all(s.degree_percent == D("100.00") for s in syks)

    # #82: Invalid input orgnr rejected across all 3 clients + omsorgspenger payload builder.
    for bad_orgnr in ("12345", "910000047/x", "abc123456", ""):
        with pytest.raises(NavValidationError):
            await nav_syk.fetch_sykmeldinger("t", orgnr=bad_orgnr, settings=cfg)
        with pytest.raises(NavValidationError):
            await nav_syk.fetch_forespoersler("t", orgnr=bad_orgnr, settings=cfg)
        with pytest.raises(NavValidationError):
            await nav_fp.fetch_forespoersler("t", orgnr=bad_orgnr, settings=cfg)
        with pytest.raises(NavValidationError):
            await nav_sif.fetch_forespoersler("t", orgnr=bad_orgnr, settings=cfg)
        with pytest.raises(NavValidationError):
            nav_sif.build_omsorgspenger_refusjon_payload(
                soeker_fnr=FNR_1,
                orgnr=bad_orgnr,
                startdato=d(2026, 3, 1),
                refund_amount_monthly=D("10000.00"),
                contact_name="Ola",
                contact_phone="99887766",
                har_utbetalt_pliktige_dager=True,
                fravaer_hele_dagen_perioder=[{"fom": "2026-03-01", "tom": "2026-03-02"}],
            )

    # #82: Mismatched response orgnr (including nested arbeidsgiver.orgnr) raises NavLpsError.
    def _mismatch_syk(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "sykmeldingId": UUID_OLD,
                    "arbeidsgiver": {"orgnr": "999888777"},
                    "fom": "2026-03-01",
                    "tom": "2026-03-05",
                }
            ],
        )

    monkeypatch.setattr(
        nav_syk,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(_mismatch_syk)),
    )
    with pytest.raises(NavLpsError, match="annet organisasjonsnummer"):
        await nav_syk.fetch_sykmeldinger("t", orgnr="910000047", settings=cfg)

    def _mismatch_foresp(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {"forespoerselId": UUID_FORESP, "navReferanseId": UUID_FORESP, "orgnr": "999888777"}
            ],
        )

    mismatch_client = lambda: httpx.AsyncClient(  # noqa: E731
        transport=httpx.MockTransport(_mismatch_foresp)
    )
    monkeypatch.setattr(nav_syk, "_client", mismatch_client)
    monkeypatch.setattr(nav_fp, "_client", mismatch_client)
    monkeypatch.setattr(nav_sif, "_client", mismatch_client)

    with pytest.raises(NavLpsError, match="annet organisasjonsnummer"):
        await nav_syk.fetch_forespoersler("t", orgnr="910000047", settings=cfg)
    with pytest.raises(NavLpsError, match="annet organisasjonsnummer"):
        await nav_fp.fetch_forespoersler("t", orgnr="910000047", settings=cfg)
    with pytest.raises(NavLpsError, match="annet organisasjonsnummer"):
        await nav_sif.fetch_forespoersler("t", orgnr="910000047", settings=cfg)
