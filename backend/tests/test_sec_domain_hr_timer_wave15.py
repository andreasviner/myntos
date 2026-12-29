"""Wave 15 behavioral regression suite for w15-hr-timer (14 findings from #523).

Covers #5, #21, #24, #25, #41, #42, #43, #45, #48, #54, #55, #90, #100, and #113.
"""

from __future__ import annotations

import asyncio
import io
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from pypdf import PdfReader
from sqlalchemy import event, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from myntos.amelding import sammenstilling as am_sam
from myntos.amelding import service as am_svc
from myntos.amelding.errors import AmeldingNotFoundError
from myntos.amelding.models import AmeldingStatus, AmeldingSubmission
from myntos.core.config import Settings, get_settings
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.altinn import service as sys_svc
from myntos.domain.fravaer import nav_sync
from myntos.domain.fravaer import service as frav_svc
from myntos.domain.fravaer.models import (
    InntektsmeldingStatus,
    InntektsmeldingYtelse,
    NavApiFamily,
    NavForespoersel,
)
from myntos.domain.fravaer.service import _common as frav_common
from myntos.domain.hr import service as hr_svc
from myntos.domain.identity.models import Organization, OrganizationRole, User
from myntos.domain.ledger import service as ledger_svc
from myntos.domain.ledger.models import Company, Journal, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.service import companies as co_svc
from myntos.domain.lonn import aga
from myntos.domain.lonn import service as lonn_svc
from myntos.domain.lonn.models import Employee, PayrollRunLine, PayrollVariableKind
from myntos.domain.lonn.service import VariableLineInput, _monthly_tax
from myntos.domain.reise import service as reise_svc
from myntos.domain.reise.models import ClaimType, ItemKind
from myntos.domain.reise.service import posting as reise_posting
from myntos.domain.timer import prosjekt as t_proj
from myntos.domain.timer import self_service as t_self
from myntos.domain.timer import service as t_svc
from myntos.domain.timer import timelister as tl_svc
from myntos.domain.timer.errors import DuplicateProjectCodeError, TimesheetStateError
from myntos.domain.timer.models import (
    ProjectBillingType,
    TimeEntry,
    TimesheetPeriod,
    TimesheetStatus,
)
from myntos.domain.vaktplan import service as vp_svc
from myntos.domain.vaktplan.errors import ShiftStateError
from myntos.domain.vaktplan.models import WorkShiftStatus
from myntos.integrations.nav import _common as nav_common
from myntos.integrations.nav import foreldrepenger as nav_fp
from myntos.integrations.nav import sif as nav_sif
from myntos.integrations.nav import sykepenger as nav_syk
from myntos.integrations.nav.errors import NavLpsError
from myntos.integrations.skatteetaten import amelding as ske_amelding
from myntos.storage.local import LocalDocumentStorage

FNR_1 = "26829398612"
FNR_2 = "08866995401"
UUID_OLD = "11111111-2222-4333-8444-555555555555"
UUID_NEW = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
UUID_FORESP = "99999999-8888-4777-8666-555555555555"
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
    """Capture SQL statements compiled with PostgreSQL dialect (preserving FOR UPDATE)."""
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
    return [i for i, sql in enumerate(log) if "for update" in sql and frag in sql]


async def _seed_co(
    db: AsyncSession, email: str, *, orgnr: str = "910000012", year: int = 2026
) -> tuple[Company, User]:
    org = Organization(name="Wave15 Org", slug=f"w15-{uuid.uuid4().hex[:8]}")
    u = User(email=email, full_name="Wave15 Eier", password_hash="x", is_active=True)
    db.add_all([org, u])
    await db.flush()
    c = await co_svc.create_company(
        db,
        organization=org,
        created_by_user_id=u.id,
        orgnr=orgnr,
        name="Wave15 AS",
        first_financial_year=year,
        address_line="Storgata 1",
        postal_code="0155",
        city="Oslo",
        vat_registered=True,
        in_foretaksregisteret=True,
        organisation_form="AS",
        bank_account="12345678903",
    )
    await db.flush()
    return c, u


async def _seed_emp(
    db: AsyncSession,
    c: Company,
    *,
    fnr: str = FNR_1,
    name: str = "Kari Nordmann",
    sal: Decimal = Decimal("50000.00"),
    uid: int | None = None,
    af: str = "AF-W15-1",
    year: int = 2026,
) -> Employee:
    emp = await lonn_svc.create_employee(db, company=c, full_name=name, fnr=fnr)
    if uid is not None:
        emp.user_id = uid
    await lonn_svc.create_employment(
        db,
        company=c,
        employee_id=emp.id,
        arbeidsforhold_id=af,
        start_date=d(year, 1, 1),
        monthly_salary=sal,
        fte_percent=D("100.00"),
        hours_per_week=D("37.50"),
        occupation_code="2512107",
    )
    await lonn_svc.set_manual_skattekort(
        db, company=c, employee_id=emp.id, skattekort_type="prosentkort", year=year, prosent=D("30")
    )
    await db.flush()
    return await lonn_svc.get_employee(db, c, emp.id)


async def _mk_utlegg(
    db: AsyncSession,
    c: Company,
    u: User,
    *,
    title: str,
    desc: str,
    amt: Decimal,
    on: date,
    tax_code: str = "0",
    emp_id: int | None = None,
    proj_id: int | None = None,
    approve: bool = True,
) -> Any:
    item = reise_svc.ClaimItemInput(
        item_kind=ItemKind.UTLEGG,
        occurred_on=on,
        description=desc,
        gross_amount=amt,
        tax_code=tax_code,
        project_id=proj_id,
    )
    claim = await reise_svc.create_claim(
        db,
        company=c,
        created_by_user_id=u.id,
        data=reise_svc.ClaimInput(
            claim_type=ClaimType.UTLEGG,
            employee_id=emp_id,
            claimant_name="Wave15 Eier",
            title=title,
            items=(item,),
        ),
    )
    if approve:
        await reise_svc.approve_claim(db, company=c, claim_id=claim.id, approved_by_user_id=u.id)
    return claim


def _nav_cfg() -> Settings:
    return Settings(
        maskinporten_client_id="mp-test-client",
        maskinporten_jwk_path=Path("fake-mp.jwk"),
        nav_sykepenger_base_url="https://syk.nav.test",
        nav_foreldrepenger_base_url="https://fp.nav.test",
        nav_sif_base_url="https://sif.nav.test",
        skatteetaten_api_base_url="https://ske.test",
        skatteetaten_amelding_base_url="https://amelding.ske.test",
    )


class _DummyTokenProvider:
    async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
        return "dummy-mp-token"


async def _approved_sysuser(*_a: Any, **_kw: Any) -> Any:
    return SimpleNamespace(external_ref="sys-w15")


# === #5: Shielded payslip commit preserves committed R2 blobs on CancelledError ===


@pytest.mark.anyio
async def test_wave15_05_post_payroll_run_cancel_during_payslip_commit_keeps_blob(
    database_url: str, pii_key: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#5: CancelledError during payslip commit completes commit and never deletes R2 blobs."""
    del pii_key
    storage = LocalDocumentStorage(tmp_path / "r2")
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "lonn5@wave15.test")
        await _seed_emp(db, co, sal=D("45000.00"))
        draft = await lonn_svc.create_payroll_run_draft(
            db, company=co, user_id=user.id, year=2026, month=3
        )
        await db.commit()
        run_id = draft.id

        orig_commit = db.commit
        commit_count = 0
        entered = asyncio.Event()
        release = asyncio.Event()

        async def _slow_second_commit() -> None:
            nonlocal commit_count
            commit_count += 1
            if commit_count == 2:
                entered.set()
                await release.wait()
            await orig_commit()

        monkeypatch.setattr(db, "commit", _slow_second_commit)
        task = asyncio.create_task(
            lonn_svc.post_payroll_run(
                db, storage, company=co, payroll_run_id=run_id, user_id=user.id
            )
        )
        await entered.wait()
        task.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    async with _open(database_url) as (_, factory), factory() as db2:
        line = await db2.scalar(
            select(PayrollRunLine).where(PayrollRunLine.payroll_run_id == run_id)
        )
        assert line is not None and line.payslip_storage_key is not None
        assert (await storage.load(line.payslip_storage_key)).startswith(b"%PDF")


@pytest.mark.anyio
async def test_wave15_05_post_payroll_run_commit_error_cleans_orphan_blob(
    database_url: str, pii_key: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#5: When payslip commit fails before committing, orphan R2 blobs ARE cleaned up."""
    del pii_key
    storage = LocalDocumentStorage(tmp_path / "r2")
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "lonn5err@wave15.test")
        await _seed_emp(db, co, sal=D("45000.00"))
        draft = await lonn_svc.create_payroll_run_draft(
            db, company=co, user_id=user.id, year=2026, month=4
        )
        await db.commit()

        orig_commit = db.commit
        commit_count = 0

        async def _fail_second_commit() -> None:
            nonlocal commit_count
            commit_count += 1
            if commit_count == 2:
                raise RuntimeError("transient commit failure")
            await orig_commit()

        monkeypatch.setattr(db, "commit", _fail_second_commit)
        saved: list[str] = []
        orig_save = storage.save

        async def _track_save(**kw: Any) -> str:
            key = await orig_save(**kw)
            saved.append(key)
            return key

        monkeypatch.setattr(storage, "save", _track_save)
        posted = await lonn_svc.post_payroll_run(
            db, storage, company=co, payroll_run_id=draft.id, user_id=user.id
        )
        assert posted.status == "bokfort"
        assert len(saved) == 1 and not (tmp_path / "r2" / saved[0]).exists()


# === #21: NAV bounded streaming HTTP reads + preserved _client seams ===


@pytest.mark.anyio
async def test_wave15_21_nav_bounded_json_reads_and_client_seams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#21: _post_nav_json and _get_nav_json enforce byte caps while preserving _client seams."""
    cfg = _nav_cfg()
    small_cap = 256
    oversized = b'{"data": "' + (b"x" * 512) + b'"}'

    class _ChunkedStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b'{"data": "'
            for _ in range(10):
                yield b"a" * 64
            yield b'"}'

    monkeypatch.setattr(
        nav_syk,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=oversized))
        ),
    )
    with pytest.raises(NavLpsError, match="maks tillatt"):
        await nav_common._post_nav_json(
            client_factory=nav_syk._client,
            url="https://syk.nav.test/v1/forespoersler",
            token="tok",
            body={},
            api_name="sykepenger",
            operation="test_post",
            network_error_message="net",
            log=nav_syk.logger,
            max_bytes=small_cap,
        )

    monkeypatch.setattr(
        nav_fp,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, stream=_ChunkedStream()))
        ),
    )
    with pytest.raises(NavLpsError, match="maks tillatt"):
        await nav_common._get_nav_json(
            client_factory=nav_fp._client,
            url=f"https://fp.nav.test/v1/inntekt/{UUID_FORESP}",
            token="tok",
            api_name="foreldrepenger",
            operation="test_get",
            network_error_message="net",
            log=nav_fp.logger,
            max_bytes=small_cap,
        )

    hits: list[str] = []

    def _ok_client(tag: str) -> httpx.AsyncClient:
        def _handler(req: httpx.Request) -> httpx.Response:
            hits.append(f"{tag}:{req.method}:{req.url.path}")
            if req.method == "POST":
                return httpx.Response(200, json=[])
            return httpx.Response(200, json={"inntektsmeldingId": UUID_NEW, "status": "GODKJENT"})

        return httpx.AsyncClient(transport=httpx.MockTransport(_handler))

    monkeypatch.setattr(nav_fp, "_client", lambda: _ok_client("fp"))
    monkeypatch.setattr(nav_sif, "_client", lambda: _ok_client("sif"))
    monkeypatch.setattr(nav_syk, "_client", lambda: _ok_client("syk"))
    await nav_fp.fetch_forespoersler("tok", orgnr="910000012", settings=cfg)
    await nav_sif.get_inntektsmelding("tok", inntektsmelding_id=UUID_NEW, settings=cfg)
    await nav_syk.fetch_forespoersler("tok", orgnr="910000012", settings=cfg)
    assert hits == [
        "fp:POST:/v1/forespoersel/forespoersler",
        f"sif:GET:/v1/inntektsmelding/hent/{UUID_NEW}",
        "syk:POST:/v1/forespoersler",
    ]


# === #24: sync_nav_forespoersler prior_im_id + status/Endring backfill guard ===


@pytest.mark.anyio
async def test_wave15_24_sync_nav_forespoersler_endring_and_unsubmitted_guards(
    database_url: str, pii_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#24: Never stamp stale prior UUID onto Endring or any UUID onto unsubmitted drafts."""
    del pii_key
    cfg = _nav_cfg()
    monkeypatch.setattr(nav_sync, "get_token_provider", _DummyTokenProvider)
    monkeypatch.setattr(sys_svc, "approved_for_resource", _approved_sysuser)

    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "nav24@wave15.test")
        emp = await _seed_emp(db, co)

        foresp = NavForespoersel(
            company_id=co.id,
            employee_id=emp.id,
            api_family=NavApiFamily.SYKEPENGER.value,
            nav_forespoersel_id=UUID_FORESP,
            underenhet_orgnr=co.orgnr or "910000012",
            fnr_hmac="h",
            fnr_masked="****** *****",
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            status="BESVART",
            nav_inntektsmelding_id=UUID_OLD,
            synced_at=datetime.now(UTC),
            created_at=datetime.now(UTC),
        )
        db.add(foresp)
        endring = await frav_svc.create_inntektsmelding_draft(
            db,
            company=co,
            employee_id=emp.id,
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            first_absence_day=d(2026, 3, 1),
            nav_forespoersel_id=UUID_FORESP,
            aarsak_innsending="Endring",
            user_id=user.id,
        )
        endring.status = InntektsmeldingStatus.SENDT_NAV.value
        endring.nav_status = "USIKKER"
        endring.nav_innsending_id = None
        foresp.draft_id = endring.id

        foresp_unsub = str(uuid.uuid4())
        klar = await frav_svc.create_inntektsmelding_draft(
            db,
            company=co,
            employee_id=emp.id,
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            first_absence_day=d(2026, 4, 1),
            nav_forespoersel_id=foresp_unsub,
            aarsak_innsending="Ny",
            user_id=user.id,
        )
        klar.status = InntektsmeldingStatus.KLAR.value

        foresp_ny = str(uuid.uuid4())
        ny = await frav_svc.create_inntektsmelding_draft(
            db,
            company=co,
            employee_id=emp.id,
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            first_absence_day=d(2026, 5, 1),
            nav_forespoersel_id=foresp_ny,
            aarsak_innsending="Ny",
            user_id=user.id,
        )
        ny.status = InntektsmeldingStatus.SENDT_NAV.value
        ny.nav_status = "USIKKER"
        await db.commit()

        def _payload(im_a: str) -> list[dict[str, Any]]:
            return [
                {
                    "navReferanseId": UUID_FORESP,
                    "orgnr": co.orgnr,
                    "fnr": FNR_1,
                    "status": "BESVART",
                    "inntektsmeldingId": im_a,
                    "foersteFravaersdag": "2026-03-01",
                },
                {
                    "navReferanseId": foresp_unsub,
                    "orgnr": co.orgnr,
                    "fnr": FNR_1,
                    "status": "BESVART",
                    "inntektsmeldingId": UUID_OLD,
                    "foersteFravaersdag": "2026-04-01",
                },
                {
                    "navReferanseId": foresp_ny,
                    "orgnr": co.orgnr,
                    "fnr": FNR_1,
                    "status": "BESVART",
                    "inntektsmeldingId": UUID_OLD,
                    "foersteFravaersdag": "2026-05-01",
                },
            ]

        monkeypatch.setattr(
            nav_syk,
            "_client",
            lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(200, json=_payload(UUID_OLD))
                )
            ),
        )
        await nav_sync.sync_nav_forespoersler(
            db, co, api_families=[NavApiFamily.SYKEPENGER.value], settings=cfg
        )
        await db.commit()

        r_endring = await frav_svc.get_inntektsmelding_draft(db, co, endring.id)
        r_klar = await frav_svc.get_inntektsmelding_draft(db, co, klar.id)
        r_ny = await frav_svc.get_inntektsmelding_draft(db, co, ny.id)
        assert r_endring.nav_innsending_id is None and r_endring.nav_status == "USIKKER"
        assert (
            r_klar.nav_innsending_id is None and r_klar.status == InntektsmeldingStatus.KLAR.value
        )
        assert r_ny.nav_innsending_id == UUID_OLD and r_ny.nav_status == "MOTTATT"

        # Sync 2: NAV returns a genuinely new UUID (!= prior UUID_OLD) -> Endring backfills!
        monkeypatch.setattr(
            nav_syk,
            "_client",
            lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(200, json=_payload(UUID_NEW))
                )
            ),
        )
        await nav_sync.sync_nav_forespoersler(
            db, co, api_families=[NavApiFamily.SYKEPENGER.value], settings=cfg
        )
        await db.commit()
        r_endring2 = await frav_svc.get_inntektsmelding_draft(db, co, endring.id)
        assert r_endring2.nav_innsending_id == UUID_NEW and r_endring2.nav_status == "MOTTATT"


# === #25: Contractor TimesheetPeriod overlap blocks employee resubmission/adoption ===


@pytest.mark.anyio
async def test_wave15_25_contractor_period_blocks_employee_overlap_and_adoption(
    database_url: str, pii_key: str
) -> None:
    """#25: Linking an Employee never lets submit_self/submit bypass locked contractor periods."""
    del pii_key
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "timer25@wave15.test")
        proj = (
            await t_svc.create_project(db, company=co, user=user, name="Prosjekt 25", code="P25")
        ).project

        wk1_entry = await t_self.create_self_time_entry(
            db,
            company=co,
            user=user,
            role=OrganizationRole.OWNER,
            project_id=proj.id,
            worked_on=d(2026, 3, 2),
            hours=D("7.50"),
            activity="Utvikling",
        )
        c_period = await t_self.submit_self_timesheet_period(
            db, company=co, user=user, period_start=d(2026, 3, 2), period_end=d(2026, 3, 8)
        )
        await tl_svc.approve_timesheet_period(
            db, company=co, user=user, period_id=c_period.period.id
        )

        wk2_entry = await t_self.create_self_time_entry(
            db,
            company=co,
            user=user,
            role=OrganizationRole.OWNER,
            project_id=proj.id,
            worked_on=d(2026, 3, 9),
            hours=D("6.00"),
            activity="Design",
        )
        await db.commit()

        emp = await _seed_emp(db, co, uid=user.id)
        await db.commit()

        # Self-submitting over locked contractor period fails without reassigning wk1_entry.
        with pytest.raises(TimesheetStateError):
            await t_self.submit_self_timesheet_period(
                db, company=co, user=user, period_start=d(2026, 3, 2), period_end=d(2026, 3, 8)
            )
        r_wk1 = await t_svc.get_time_entry(db, company=co, entry_id=wk1_entry.id)
        assert r_wk1.employee_id is None and r_wk1.timesheet_period_id == c_period.period.id

        # Manager-side submit_timesheet_period also blocks partial contractor overlap.
        with pytest.raises(TimesheetStateError):
            await tl_svc.submit_timesheet_period(
                db,
                company=co,
                user=user,
                employee_id=emp.id,
                period_start=d(2026, 3, 6),
                period_end=d(2026, 3, 12),
            )

        # Non-overlapping week 2 locks Employee first and adopts unlinked wk2_entry.
        with _pg_sql(db) as sql_log:
            wk2_p = await t_self.submit_self_timesheet_period(
                db, company=co, user=user, period_start=d(2026, 3, 9), period_end=d(2026, 3, 15)
            )
        emp_locks = _fu(sql_log, "from employee")
        entry_locks = _fu(sql_log, "from time_entry")
        assert emp_locks and entry_locks and emp_locks[0] < entry_locks[0]
        r_wk2 = await t_svc.get_time_entry(db, company=co, entry_id=wk2_entry.id)
        assert r_wk2.employee_id == emp.id and r_wk2.timesheet_period_id == wk2_p.period.id


# === #41: Cross-year travel claim reversal pre-locks FinancialYear ascending ===


@pytest.mark.anyio
async def test_wave15_41_reverse_cross_year_travel_claim_locks_years_ascending(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#41: Reversing a Dec-booked / Jan-paid claim locks FinancialYear in ascending order."""
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "reise41@wave15.test", year=2026)
        claim = await _mk_utlegg(
            db, co, user, title="Årsskifte", desc="Togbillett", amt=D("450"), on=d(2026, 12, 28)
        )
        await reise_svc.book_claim(
            db,
            company=co,
            claim_id=claim.id,
            today=d(2026, 12, 29),
            posting_date=d(2026, 12, 28),
            booked_by_user_id=user.id,
        )
        await reise_svc.payout_claim(
            db,
            company=co,
            claim_id=claim.id,
            today=d(2027, 1, 5),
            paid_on=d(2027, 1, 5),
            paid_by_user_id=user.id,
        )
        await db.commit()

        fy_calls: list[tuple[int, date | None]] = []
        journal_calls: list[int] = []
        orig_fy = ledger_svc.ensure_financial_year
        orig_no = ledger_svc._next_voucher_number

        async def _spy_fy(s: Any, c: Any, year: int, *, on: date | None = None) -> Any:
            fy_calls.append((year, on))
            assert not journal_calls, "FinancialYear must be pre-locked before Journal locks"
            return await orig_fy(s, c, year, on=on)

        async def _spy_no(s: Any, jid: int, year: int) -> Any:
            journal_calls.append(year)
            return await orig_no(s, jid, year)

        monkeypatch.setattr(ledger_svc, "ensure_financial_year", _spy_fy)
        monkeypatch.setattr(ledger_svc, "_next_voucher_number", _spy_no)

        rev_claim, reversals = await reise_svc.reverse_claim(
            db,
            company=co,
            claim_id=claim.id,
            explanation="Dobbeltført reiseregning over årsskiftet",
            created_by_user_id=user.id,
        )
        assert rev_claim.status == "reversert" and len(reversals) == 2
        assert fy_calls == [(2026, d(2026, 12, 28)), (2027, d(2027, 1, 5))]


# === #42: Read-only project_profitability omits FOR UPDATE ===


@pytest.mark.anyio
async def test_wave15_42_project_profitability_has_no_for_update_lock(database_url: str) -> None:
    """#42: Read-only project_profitability must never acquire FOR UPDATE row locks."""
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "proj42@wave15.test")
        proj = (
            await t_svc.create_project(
                db,
                company=co,
                user=user,
                name="Fastpris 42",
                code="FP42",
                billing_type=ProjectBillingType.FASTPRIS.value,
                fixed_price_amount=D("100000.00"),
            )
        ).project
        await db.commit()

        with _pg_sql(db) as sql_log:
            prof = await t_proj.project_profitability(db, company=co, project_id=proj.id)
        assert prof.project_id == proj.id
        assert [s for s in sql_log if "for update" in s] == []


# === #43: Canonical TimesheetPeriod ASC -> TimeEntry ASC lock order in timer & lonn ===


@pytest.mark.anyio
async def test_wave15_43_timer_self_service_and_lonn_release_lock_order(
    database_url: str, pii_key: str, tmp_path: Path
) -> None:
    """#43: self_service drops inverted pre-locks; copy_previous_week locks once; lonn locks ASC."""
    del pii_key
    storage = LocalDocumentStorage(tmp_path / "r2")
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "lock43@wave15.test")
        emp = await _seed_emp(db, co, uid=user.id)
        proj = (
            await t_svc.create_project(db, company=co, user=user, name="Prosjekt 43", code="P43")
        ).project

        e1 = await t_self.create_self_time_entry(
            db,
            company=co,
            user=user,
            role=OrganizationRole.OWNER,
            project_id=proj.id,
            worked_on=d(2026, 3, 2),
            hours=D("4.00"),
            activity="Utvikling",
        )
        await t_self.create_self_time_entry(
            db,
            company=co,
            user=user,
            role=OrganizationRole.OWNER,
            project_id=proj.id,
            worked_on=d(2026, 3, 10),
            hours=D("4.00"),
            activity="Utvikling",
        )
        p1 = await tl_svc.submit_timesheet_period(
            db,
            company=co,
            user=user,
            employee_id=emp.id,
            period_start=d(2026, 3, 2),
            period_end=d(2026, 3, 8),
        )
        p2 = await tl_svc.submit_timesheet_period(
            db,
            company=co,
            user=user,
            employee_id=emp.id,
            period_start=d(2026, 3, 9),
            period_end=d(2026, 3, 15),
        )
        await tl_svc.reject_timesheet_period(
            db, company=co, user=user, period_id=p1.period.id, reason="Mangler detaljer"
        )
        await tl_svc.reject_timesheet_period(
            db, company=co, user=user, period_id=p2.period.id, reason="Mangler detaljer"
        )
        await db.commit()

        # 1. update_self_time_entry: single period lock (id ASC) before TimeEntry lock.
        with _pg_sql(db) as sql_log:
            await t_self.update_self_time_entry(
                db,
                company=co,
                user=user,
                role=OrganizationRole.OWNER,
                entry_id=e1.id,
                worked_on=d(2026, 3, 11),
            )
        p_locks, e_locks = _fu(sql_log, "from timesheet_period"), _fu(sql_log, "from time_entry")
        assert len(p_locks) == 1 and "order by timesheet_period.id asc" in sql_log[p_locks[0]]
        assert e_locks and p_locks[0] < e_locks[0]

        # 2. delete_self_time_entry: single period lock before TimeEntry lock.
        with _pg_sql(db) as sql_log:
            await t_self.delete_self_time_entry(db, company=co, user=user, entry_id=e1.id)
        p_del, e_del = _fu(sql_log, "from timesheet_period"), _fu(sql_log, "from time_entry")
        assert len(p_del) == 1 and e_del and p_del[0] < e_del[0]

        # 3. copy_previous_week: single upfront id-ASC lock covering all 7 target days.
        with _pg_sql(db) as sql_log:
            copied = await t_self.copy_previous_week(
                db,
                company=co,
                user=user,
                role=OrganizationRole.OWNER,
                target_week_date=d(2026, 3, 17),
            )
        assert len(copied) == 1
        first_p = _fu(sql_log, "from timesheet_period")[0]
        assert "order by timesheet_period.id asc" in sql_log[first_p]
        assert sql_log[first_p].count("timesheet_period.period_start <=") >= 7

        # 4. lonn delete_payroll_run_draft & reverse_payroll_run lock Period ASC -> Entry ASC.
        p3 = await tl_svc.submit_timesheet_period(
            db,
            company=co,
            user=user,
            employee_id=emp.id,
            period_start=d(2026, 3, 16),
            period_end=d(2026, 3, 22),
        )
        await tl_svc.approve_timesheet_period(db, company=co, user=user, period_id=p3.period.id)
        draft1 = await lonn_svc.create_payroll_run_draft(
            db, company=co, user_id=user.id, year=2026, month=3
        )
        p3_row = await db.get(TimesheetPeriod, p3.period.id)
        c_row = await db.get(TimeEntry, copied[0].id)
        assert p3_row is not None and c_row is not None
        p3_row.status = TimesheetStatus.OVERFORT_LONN.value
        p3_row.payroll_run_id = draft1.id
        c_row.payroll_run_id = draft1.id
        await db.commit()

        with _pg_sql(db) as sql_log:
            await lonn_svc.delete_payroll_run_draft(db, company=co, payroll_run_id=draft1.id)
        tp_i, te_i = _fu(sql_log, "from timesheet_period"), _fu(sql_log, "from time_entry")
        assert tp_i and te_i and tp_i[0] < te_i[0]
        assert "order by timesheet_period.id asc" in sql_log[tp_i[0]]
        assert "order by time_entry.id asc" in sql_log[te_i[0]]
        await db.commit()

        draft2 = await lonn_svc.create_payroll_run_draft(
            db, company=co, user_id=user.id, year=2026, month=3
        )
        p3_row = await db.get(TimesheetPeriod, p3.period.id)
        c_row = await db.get(TimeEntry, copied[0].id)
        assert p3_row is not None and c_row is not None
        p3_row.status = TimesheetStatus.OVERFORT_LONN.value
        p3_row.payroll_run_id = draft2.id
        c_row.payroll_run_id = draft2.id
        await db.commit()

        posted = await lonn_svc.post_payroll_run(
            db, storage, company=co, payroll_run_id=draft2.id, user_id=user.id
        )
        await db.commit()

        with _pg_sql(db) as sql_log:
            await lonn_svc.reverse_payroll_run(
                db,
                company=co,
                payroll_run_id=posted.id,
                reason="Feil overtid i mars",
                user_id=user.id,
            )
        tp_r, te_r = _fu(sql_log, "from timesheet_period"), _fu(sql_log, "from time_entry")
        assert tp_r and te_r and tp_r[0] < te_r[0]
        assert "order by timesheet_period.id asc" in sql_log[tp_r[0]]
        assert "order by time_entry.id asc" in sql_log[te_r[0]]


# === #45: poll_a03_feedback R2 blob cleanup on failure, keep on committed cancel ===


@pytest.mark.anyio
async def test_wave15_45_poll_a03_feedback_orphan_cleanup_and_committed_cancel(
    database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#45: poll_a03_feedback cleans up A03 blob on DB error/404 and preserves it once committed."""
    storage = LocalDocumentStorage(tmp_path / "r2")
    cfg = _nav_cfg()
    monkeypatch.setattr(am_svc, "get_token_provider", _DummyTokenProvider)
    monkeypatch.setattr(sys_svc, "approved_for_resource", _approved_sysuser)

    fake_fb = ske_amelding.A03Feedback(
        forsendelses_id="fs-45",
        status=AmeldingStatus.GODKJENT.value,
        status_code="OK",
        payment=ske_amelding.A03PaymentInfo(
            kontonummer="76940511111",
            forskuddstrekk_kid="123456",
            forskuddstrekk_forfall=d(2026, 4, 15),
            aga_kid="654321",
            aga_forfall=d(2026, 5, 15),
        ),
        messages=(),
        raw_bytes=b'{"status":"GODKJENT"}',
    )

    async def _fake_fetch(*_a: Any, **_kw: Any) -> ske_amelding.A03Feedback:
        return fake_fb

    monkeypatch.setattr(ske_amelding, "fetch_a03_feedback", _fake_fetch)

    async with _open(database_url) as (_, factory), factory() as db:
        co, _user = await _seed_co(db, "a03@wave15.test")

        def _mk_sub(month: int, fid: str) -> AmeldingSubmission:
            return AmeldingSubmission(
                company_id=co.id,
                year=2026,
                month=month,
                period=f"2026-{month:02d}",
                status=AmeldingStatus.SENDT.value,
                idempotency_key=str(uuid.uuid4()),
                forsendelses_id=fid,
                opplysningspliktig_orgnr=co.orgnr or "910000012",
                virksomhet_orgnr=co.orgnr or "910000012",
                employee_count=1,
                total_gross=D("50000.00"),
                total_forskuddstrekk=D("15000.00"),
                total_aga=D("7050.00"),
                created_at=datetime.now(UTC),
            )

        sub = _mk_sub(3, "fs-45")
        db.add(sub)
        await db.commit()
        sub_id = sub.id

        # 1. Commit failure -> uploaded A03 blob is deleted from R2.
        saved_fail: list[str] = []
        orig_save = storage.save

        async def _track_save(**kw: Any) -> str:
            key = await orig_save(**kw)
            saved_fail.append(key)
            return key

        monkeypatch.setattr(storage, "save", _track_save)
        orig_commit = db.commit
        c_idx = 0

        async def _fail_second_commit() -> None:
            nonlocal c_idx
            c_idx += 1
            if c_idx == 2:
                raise RuntimeError("DB commit failed")
            await orig_commit()

        monkeypatch.setattr(db, "commit", _fail_second_commit)
        with pytest.raises(RuntimeError, match="DB commit failed"):
            await am_svc.poll_a03_feedback(
                db, storage, company=co, amelding_id=sub_id, settings=cfg
            )
        assert len(saved_fail) == 1 and not (tmp_path / "r2" / saved_fail[0]).exists()

        # 2. Row deleted between read and FOR UPDATE -> 404 + orphan blob cleaned up.
        monkeypatch.setattr(db, "commit", orig_commit)
        await db.refresh(co)
        saved_404: list[str] = []

        async def _delete_on_fetch(*_a: Any, **_kw: Any) -> ske_amelding.A03Feedback:
            async with factory() as other_db:
                dead = await other_db.get(AmeldingSubmission, sub_id)
                if dead is not None:
                    await other_db.delete(dead)
                    await other_db.commit()
            return fake_fb

        async def _track_404(**kw: Any) -> str:
            key = await orig_save(**kw)
            saved_404.append(key)
            return key

        monkeypatch.setattr(ske_amelding, "fetch_a03_feedback", _delete_on_fetch)
        monkeypatch.setattr(storage, "save", _track_404)
        with pytest.raises(AmeldingNotFoundError):
            await am_svc.poll_a03_feedback(
                db, storage, company=co, amelding_id=sub_id, settings=cfg
            )
        assert len(saved_404) == 1 and not (tmp_path / "r2" / saved_404[0]).exists()

        # 3. Cancellation DURING db.commit() -> shielded commit finishes, blob stays in R2.
        await db.refresh(co)
        sub2 = _mk_sub(4, "fs-45-2")
        db.add(sub2)
        await db.commit()
        sub2_id = sub2.id

        monkeypatch.setattr(ske_amelding, "fetch_a03_feedback", _fake_fetch)
        monkeypatch.setattr(storage, "save", orig_save)
        entered, release = asyncio.Event(), asyncio.Event()
        c2 = 0

        async def _slow_commit() -> None:
            nonlocal c2
            c2 += 1
            if c2 == 2:
                entered.set()
                await release.wait()
            await orig_commit()

        monkeypatch.setattr(db, "commit", _slow_commit)
        task = asyncio.create_task(
            am_svc.poll_a03_feedback(db, storage, company=co, amelding_id=sub2_id, settings=cfg)
        )
        await entered.wait()
        task.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    async with _open(database_url) as (_, factory), factory() as db2:
        persisted = await db2.get(AmeldingSubmission, sub2_id)
        assert persisted is not None and persisted.a03_storage_key is not None
        assert persisted.status == AmeldingStatus.GODKJENT.value
        assert await storage.load(persisted.a03_storage_key) == fake_fb.raw_bytes


# === #48: vaktplan swap locks, AVLYST/owner guards, allocation savepoint retry ===


@pytest.mark.anyio
async def test_wave15_48_vaktplan_swap_locks_guards_and_allocation_retry(
    database_url: str, pii_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#48: Lock WorkShift -> ShiftSwapRequest; block AVLYST/reassigned approve; retry alloc."""
    del pii_key
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "vp48@wave15.test")
        emp1 = await _seed_emp(db, co, fnr=FNR_1, name="Ansatt En", af="AF-VP-1")
        emp2 = await _seed_emp(db, co, fnr=FNR_2, name="Ansatt To", af="AF-VP-2")
        proj = (
            await t_svc.create_project(db, company=co, user=user, name="VaktProj", code="VP1")
        ).project

        shift1 = await vp_svc.create_shift(
            db,
            company=co,
            shift_date=d(2026, 5, 4),
            start_time="08:00",
            end_time="16:00",
            employee_id=emp1.id,
            role_label="Kasse",
            status_value=WorkShiftStatus.PUBLISERT.value,
        )
        with _pg_sql(db) as create_sql:
            swap1 = await vp_svc.create_swap_request(
                db, company=co, shift_id=shift1.id, from_employee_id=emp1.id, to_employee_id=emp2.id
            )
        assert _fu(create_sql, "from work_shift")

        await vp_svc.update_shift(
            db, company=co, shift_id=shift1.id, status_value=WorkShiftStatus.AVLYST.value
        )
        with _pg_sql(db) as dec_sql, pytest.raises(ShiftStateError, match="avlyst"):
            await vp_svc.decide_swap_request(
                db, company=co, swap_id=swap1.id, approve=True, decided_by_user_id=user.id
            )
        ws_i, sw_i = _fu(dec_sql, "from work_shift"), _fu(dec_sql, "from shift_swap_request")
        assert ws_i and sw_i and ws_i[0] < sw_i[0]

        # Reassigned shift rejects approve, allows reject without overwriting emp2.
        shift2 = await vp_svc.create_shift(
            db,
            company=co,
            shift_date=d(2026, 5, 5),
            start_time="08:00",
            end_time="16:00",
            employee_id=emp1.id,
            role_label="Lager",
            status_value=WorkShiftStatus.PUBLISERT.value,
        )
        swap2 = await vp_svc.create_swap_request(
            db, company=co, shift_id=shift2.id, from_employee_id=emp1.id
        )
        await vp_svc.update_shift(db, company=co, shift_id=shift2.id, employee_id=emp2.id)
        with pytest.raises(ShiftStateError, match="tilhører ikke lenger"):
            await vp_svc.decide_swap_request(
                db, company=co, swap_id=swap2.id, approve=True, decided_by_user_id=user.id
            )
        rejected = await vp_svc.decide_swap_request(
            db, company=co, swap_id=swap2.id, approve=False, decided_by_user_id=user.id
        )
        assert rejected.status == "avslatt" and rejected.shift.employee_id == emp2.id

        # upsert_allocation recovers via savepoint retry on IntegrityError.
        wk_mon = d(2026, 5, 4)
        first = await vp_svc.upsert_allocation(
            db,
            company=co,
            employee_id=emp1.id,
            project_id=proj.id,
            week_start=wk_mon,
            allocated_hours=D("15.00"),
        )
        await db.commit()
        orig_scalar = db.scalar
        miss_once = True

        async def _stale_select(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal miss_once
            if miss_once and "resource_allocation" in str(stmt):
                miss_once = False
                return None
            return await orig_scalar(stmt, *args, **kwargs)

        monkeypatch.setattr(db, "scalar", _stale_select)
        updated = await vp_svc.upsert_allocation(
            db,
            company=co,
            employee_id=emp1.id,
            project_id=proj.id,
            week_start=wk_mon,
            allocated_hours=D("22.50"),
            notes="Oppdatert under race",
        )
        assert updated.id == first.id and updated.allocated_hours == D("22.50")


# === #54: TravelClaimItem.project_id SAF-T PROSJEKT dimension on payroll settlement ===


@pytest.mark.anyio
async def test_wave15_54_payroll_unbooked_travel_claim_allocates_project_dimension(
    database_url: str, pii_key: str, tmp_path: Path
) -> None:
    """#54: Unbooked project-tagged travel claims booked in LONN get PROSJEKT dimension tags."""
    del pii_key
    storage = LocalDocumentStorage(tmp_path / "r2")
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "lonn54@wave15.test")
        emp = await _seed_emp(db, co, sal=D("40000.00"))
        proj = (
            await t_svc.create_project(db, company=co, user=user, name="Kundeprosjekt", code="KP54")
        ).project
        claim = await _mk_utlegg(
            db,
            co,
            user,
            title="Kundereise",
            desc="Hotellovernatting",
            amt=D("1250.00"),
            on=d(2026, 3, 10),
            tax_code="1",
            emp_id=emp.id,
            proj_id=proj.id,
        )
        # Deactivate project before payroll posting to verify require_active=False.
        await t_svc.update_project(db, company=co, project_id=proj.id, active=False)

        draft = await lonn_svc.create_payroll_run_draft(
            db, company=co, user_id=user.id, year=2026, month=3, travel_claim_ids=[claim.id]
        )
        await db.commit()
        posted = await lonn_svc.post_payroll_run(
            db, storage, company=co, payroll_run_id=draft.id, user_id=user.id
        )
        assert posted.transaction_pk is not None and proj.dimension_value_id is not None

        voucher = await db.scalar(
            select(Transaction)
            .options(
                selectinload(Transaction.lines).selectinload(TransactionLine.account),
                selectinload(Transaction.lines).selectinload(TransactionLine.analysis),
            )
            .where(Transaction.id == posted.transaction_pk)
        )
        assert voucher is not None
        exp_lines = [ln for ln in voucher.lines if "Hotellovernatting" in ln.description]
        vat_lines = [ln for ln in voucher.lines if ln.account.account_number == "2710"]
        assert len(exp_lines) == 1
        assert [a.dimension_value_id for a in exp_lines[0].analysis] == [proj.dimension_value_id]
        assert len(vat_lines) == 1 and vat_lines[0].analysis == []


# === #55: taxable=False variable lines in frikort, _monthly_tax, and Sammenstilling ===


@pytest.mark.anyio
async def test_wave15_55_nontaxable_variable_lines_frikort_trekk_and_sammenstilling(
    database_url: str, pii_key: str, tmp_path: Path
) -> None:
    """#55: Non-taxable lines don't burn frikort, shrink regular_gross, or inflate § 7-12."""
    del pii_key
    storage = LocalDocumentStorage(tmp_path / "r2")

    class _VL:
        def __init__(self, *, kind: str, amount: Decimal, taxable: bool) -> None:
            self.kind = kind
            self.amount = amount
            self.taxable = taxable
            self.is_net_deduction = False
            self.feriepenger_eligible = False
            self.aga_liable = True

    reg_nontax, _ = _monthly_tax.compute_regular_and_extra_taxable(
        base_salary=D("40000"),
        bonus=ZERO,
        other_taxable=ZERO,
        vacation_deduction=ZERO,
        taxable_benefits=ZERO,
        travel_taxable=ZERO,
        var_totals=_monthly_tax.summarize_variable_lines(
            [_VL(kind=PayrollVariableKind.TREKK.value, amount=D("5000"), taxable=False)]
        ),
    )
    assert reg_nontax == D("40000")

    reg_tax, _ = _monthly_tax.compute_regular_and_extra_taxable(
        base_salary=D("40000"),
        bonus=ZERO,
        other_taxable=ZERO,
        vacation_deduction=ZERO,
        taxable_benefits=ZERO,
        travel_taxable=ZERO,
        var_totals=_monthly_tax.summarize_variable_lines(
            [_VL(kind=PayrollVariableKind.TREKK.value, amount=D("5000"), taxable=True)]
        ),
    )
    assert reg_tax == D("35000")

    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "lonn55@wave15.test")
        emp = await _seed_emp(db, co, sal=D("60000.00"))
        await lonn_svc.set_manual_skattekort(
            db,
            company=co,
            employee_id=emp.id,
            skattekort_type="frikort",
            year=2026,
            frikort_belop=D("100000.00"),
            frikort_brukt=ZERO,
        )
        await db.commit()

        # Month 1: 60k taxable + 50k non-taxable variable line.
        r1_d = await lonn_svc.create_payroll_run_draft(
            db,
            company=co,
            user_id=user.id,
            year=2026,
            month=1,
            variable_lines=[
                VariableLineInput(
                    employee_id=emp.id,
                    kind=PayrollVariableKind.TILLEGG.value,
                    description="Skattefri gave",
                    amount=D("50000.00"),
                    taxable=False,
                    aga_liable=False,
                    feriepenger_eligible=False,
                )
            ],
        )
        await db.commit()
        r1 = await lonn_svc.post_payroll_run(
            db, storage, company=co, payroll_run_id=r1_d.id, user_id=user.id
        )
        assert r1.lines[0].forskuddstrekk == ZERO

        # Month 2: 30k taxable -> cumulative taxable is 90k <= 100k frikort -> 0 tax.
        r2_d = await lonn_svc.create_payroll_run_draft(
            db,
            company=co,
            user_id=user.id,
            year=2026,
            month=2,
            overrides=[lonn_svc.LineOverrideInput(employee_id=emp.id, base_salary=D("30000.00"))],
        )
        assert r2_d.lines[0].forskuddstrekk == ZERO
        await db.commit()
        r2 = await lonn_svc.post_payroll_run(
            db, storage, company=co, payroll_run_id=r2_d.id, user_id=user.id
        )
        assert r2.lines[0].forskuddstrekk == ZERO

        summaries = await am_sam.list_sammenstilling(db, company=co, year=2026)
        assert len(summaries) == 1 and summaries[0].total_gross == D("90000.00")

        pdf_bytes, _ = await am_sam.render_sammenstilling_for_employee(
            db, company=co, year=2026, employee_id=emp.id, today=d(2027, 1, 15)
        )
        text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_bytes)).pages)
        assert "90 000,00" in text and "140 000,00" not in text


# === #90: Concurrent upsert/create IntegrityError recovery across 6 modules ===


@pytest.mark.anyio
async def test_wave15_90_concurrent_upsert_and_create_integrity_safety(
    database_url: str, pii_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#90: All 6 assigned HR/payroll/timer/reise paths serialize or recover from IntegrityError."""
    del pii_key
    async with _open(database_url) as (_, factory), factory() as db:
        co, user = await _seed_co(db, "race90@wave15.test")
        emp = await _seed_emp(db, co)
        await db.commit()
        orig_scalar = db.scalar

        def _miss_first(table_frag: str) -> Any:
            first = True

            async def _wrapped(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                nonlocal first
                if first and table_frag in str(stmt):
                    first = False
                    return None
                return await orig_scalar(stmt, *args, **kwargs)

            return _wrapped

        # 1. tax_cards.set_manual_skattekort locks Employee FOR UPDATE.
        with _pg_sql(db) as sql_log:
            await lonn_svc.set_manual_skattekort(
                db,
                company=co,
                employee_id=emp.id,
                skattekort_type="prosentkort",
                year=2026,
                prosent=D("28.00"),
            )
        assert _fu(sql_log, "from employee")

        # 2. reise._reise_journal recovers via savepoint when REISE journal already exists.
        j1 = await reise_posting._reise_journal(db, co)
        await db.commit()
        monkeypatch.setattr(db, "scalar", _miss_first("journal"))
        j2 = await reise_posting._reise_journal(db, co)
        assert isinstance(j2, Journal) and j2.id == j1.id
        monkeypatch.setattr(db, "scalar", orig_scalar)

        # 3. fravaer.vacation.upsert_vacation_entitlement locks Employee + recovers on race.
        with _pg_sql(db) as vac_sql:
            await frav_svc.upsert_vacation_entitlement(
                db, company=co, employee_id=emp.id, year=2026, statutory_days=25, user_id=user.id
            )
        assert _fu(vac_sql, "from employee")
        await db.commit()
        monkeypatch.setattr(db, "scalar", _miss_first("vacation_entitlement"))
        bal = await frav_svc.upsert_vacation_entitlement(
            db, company=co, employee_id=emp.id, year=2026, statutory_days=26, user_id=user.id
        )
        assert bal.statutory_days == 26
        monkeypatch.setattr(db, "scalar", orig_scalar)

        # 4. hr.service.upsert_profile locks Employee + recovers on race.
        with _pg_sql(db) as hr_sql:
            await hr_svc.upsert_profile(
                db, company=co, employee_id=emp.id, user_id=user.id, job_title="Utvikler"
            )
        assert _fu(hr_sql, "from employee")
        await db.commit()
        monkeypatch.setattr(db, "scalar", _miss_first("hr_employee_profile"))
        prof = await hr_svc.upsert_profile(
            db, company=co, employee_id=emp.id, user_id=user.id, job_title="Seniorutvikler"
        )
        assert prof.job_title == "Seniorutvikler"
        monkeypatch.setattr(db, "scalar", orig_scalar)

        # 5. timer.timelister.settings.upsert_employee_time_settings locks Employee + recovers.
        with _pg_sql(db) as ts_sql:
            await tl_svc.upsert_employee_time_settings(
                db,
                company=co,
                user=user,
                employee_id=emp.id,
                normal_hours_per_week=D("37.50"),
                internal_cost_rate=D("500.00"),
            )
        assert _fu(ts_sql, "from employee")
        await db.commit()
        monkeypatch.setattr(db, "scalar", _miss_first("employee_time_settings"))
        ts_view = await tl_svc.upsert_employee_time_settings(
            db,
            company=co,
            user=user,
            employee_id=emp.id,
            normal_hours_per_week=D("40.00"),
            internal_cost_rate=D("550.00"),
        )
        assert ts_view.normal_hours_per_week == D("40.00")
        monkeypatch.setattr(db, "scalar", orig_scalar)

        # 6. timer.service.create_project & update_project convert code IntegrityError -> 409.
        with _pg_sql(db) as cr_sql:
            p_a = (
                await t_svc.create_project(db, company=co, user=user, name="Alpha", code="RACE-1")
            ).project
        assert _fu(cr_sql, "from company")
        p_b = (
            await t_svc.create_project(db, company=co, user=user, name="Beta", code="RACE-2")
        ).project
        p_a_id, p_b_id = p_a.id, p_b.id
        await db.commit()

        async def _noop_check(*_a: Any, **_kw: Any) -> None:
            return None

        monkeypatch.setattr(t_svc, "_check_code_unique", _noop_check)
        with pytest.raises(DuplicateProjectCodeError):
            await t_svc.create_project(db, company=co, user=user, name="Dup", code="RACE-1")
        with pytest.raises(DuplicateProjectCodeError):
            await t_svc.update_project(db, company=co, project_id=p_b_id, code="RACE-1")

        orig_flush = db.flush

        async def _fk_error() -> None:
            raise IntegrityError("INSERT", {}, Exception("FOREIGN KEY constraint failed"))

        monkeypatch.setattr(db, "flush", _fk_error)
        with pytest.raises(IntegrityError):
            await t_svc.create_project(db, company=co, user=user, name="FK", code="RACE-FK")
        monkeypatch.setattr(db, "flush", orig_flush)
        reloaded_b = await t_svc.get_project(db, company=co, project_id=p_b_id)
        assert p_a_id != p_b_id and reloaded_b.code == "RACE-2"


# === #100: AGA zone 1a negative basis below cap credits fribelop_used ===


def test_wave15_100_aga_zone_1a_negative_basis_below_cap_credits_fribelop() -> None:
    """#100: Negative basis below zone 1a cap returns negative fribelop_used credit."""
    res = aga.compute_aga(
        D("-10000.00"),
        zone="1a",
        year=2026,
        beregningsregel="generelleNaeringer",
        ytd_zone_1a_basis=D("50000.00"),
    )
    assert res.low_basis == D("-10000.00") and res.high_basis == ZERO
    assert res.amount == D("-1060.00") and res.fribelop_used == D("-350.00")

    res_zero = aga.compute_aga(
        D("-0.00"), zone="1a", year=2026, beregningsregel="generelleNaeringer"
    )
    assert res_zero.fribelop_used == ZERO and str(res_zero.fribelop_used) == "0.00"

    res_z1 = aga.compute_aga(
        D("-10000.00"), zone="1", year=2026, beregningsregel="generelleNaeringer"
    )
    assert res_z1.fribelop_used == ZERO


# === #113: Dead constant STANDARD_WORKDAYS_PER_MONTH deleted ===


def test_wave15_113_dead_standard_workdays_constant_removed() -> None:
    """#113: Unused STANDARD_WORKDAYS_PER_MONTH and its re-export are removed."""
    assert not hasattr(frav_common, "STANDARD_WORKDAYS_PER_MONTH")
    assert not hasattr(frav_svc, "STANDARD_WORKDAYS_PER_MONTH")
    assert "STANDARD_WORKDAYS_PER_MONTH" not in frav_svc.__all__
    assert d(2026, 3, 2) + timedelta(days=7) == d(2026, 3, 9)
