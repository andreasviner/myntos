"""Wave 14 behavioral regression suite for domain-hr-timer (25 findings from #431).

Covers: nav (#30,#164), reise (#12,#65,#73), timer (#59,#62-#64,#100,#101),
fravaer (#11,#76,#98,#99,#150), lonn (#9,#96,#97,#148), amelding+aga (#10,#75,#94,#95,#149).
"""

from __future__ import annotations

import asyncio
import io
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from lxml import etree as lxml_etree
from pypdf import PdfReader
from sqlalchemy import event, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from myntos.amelding import a07_import
from myntos.amelding import builder as am_bld
from myntos.amelding import elsewhere as am_else
from myntos.amelding import jsonwriter as am_json
from myntos.amelding import service as am_svc
from myntos.amelding import xmlwriter as am_xml
from myntos.amelding.errors import AmeldingAlreadyClosedError
from myntos.amelding.models import AmeldingStatus, AmeldingSubmission
from myntos.core.config import Settings, get_settings
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.altinn import service as sys_svc
from myntos.domain.bilag import service as bil_svc
from myntos.domain.faktura import service as fak_svc
from myntos.domain.fravaer import _nav_inntektsmelding as nav_im
from myntos.domain.fravaer import nav_sync
from myntos.domain.fravaer import service as frav_svc
from myntos.domain.fravaer.errors import NavInntektsmeldingRemoteError, NavInntektsmeldingStateError
from myntos.domain.fravaer.models import (
    AbsenceKind,
    InntektsmeldingStatus,
    InntektsmeldingYtelse,
    NavApiFamily,
    NavForespoersel,
)
from myntos.domain.identity.models import CompanyMembership, Organization, OrganizationRole, User
from myntos.domain.ledger import parties as pty_svc
from myntos.domain.ledger.models import Company, PartyType, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.service import companies as co_svc
from myntos.domain.lonn import aga, feriepenger, payslip_pdf, pii
from myntos.domain.lonn import service as lonn_svc
from myntos.domain.lonn.models import (
    Employee,
    Employment,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollSettings,
)
from myntos.domain.lonn.service import feriepenger as fp_svc
from myntos.domain.reise import service as reise_svc
from myntos.domain.reise.models import ClaimType, ItemKind
from myntos.domain.reise.rates import RateScheme
from myntos.domain.timer import billing as t_bill
from myntos.domain.timer import prosjekt as t_proj
from myntos.domain.timer import service as t_svc
from myntos.domain.timer import timelister as tl_svc
from myntos.domain.timer.errors import InvalidTimerDataError, TimesheetPeriodLockedError
from myntos.domain.timer.models import (
    ProjectBillingType,
    TimeEntry,
    TimesheetPeriod,
    TimesheetStatus,
)
from myntos.domain.timer.self_service import manager as t_mgr
from myntos.integrations import norgesbank
from myntos.integrations.nav import foreldrepenger as nav_fp
from myntos.integrations.nav import sif as nav_sif
from myntos.integrations.nav import sykepenger as nav_syk
from myntos.integrations.nav._common import build_shared_inntektsmelding_payload
from myntos.integrations.nav.errors import NavAuthError, NavLpsError
from myntos.integrations.skatteetaten import amelding as ske_amelding
from myntos.storage.local import LocalDocumentStorage

FNR_1, FNR_2 = "26829398612", "08866995401"
UUID_1 = "11111111-2222-4333-8444-555555555555"
UUID_2 = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
UUID_3 = "99999999-8888-4777-8666-555555555555"
AMELDING_XSD = Path(__file__).parent / "fixtures" / "amelding" / "a-meldingen_v2_3.xsd"
PDF_STUB = b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF"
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
    """Capture executed SQL statements compiled with PostgreSQL dialect (keeps FOR UPDATE)."""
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


def _fu(log: list[str], frag: str) -> int:
    return next(i for i, s in enumerate(s for s in log if "for update" in s) if frag in s)


async def _seed_co(
    db: AsyncSession, email: str, *, orgnr: str = "910000012", form: str = "AS", year: int = 2026
) -> tuple[Company, User]:
    org = Organization(name="Wave14 Org", slug=f"w14-{uuid.uuid4().hex[:8]}")
    u = User(email=email, full_name="Wave14 Eier", password_hash="x", is_active=True)
    db.add_all([org, u])
    await db.flush()
    c = await co_svc.create_company(
        db,
        organization=org,
        created_by_user_id=u.id,
        orgnr=orgnr,
        name="Wave14 AS",
        first_financial_year=year,
        address_line="Storgata 1",
        postal_code="0155",
        city="Oslo",
        vat_registered=True,
        in_foretaksregisteret=(form == "AS"),
        organisation_form=form,
        bank_account="12345678903",
    )
    await db.flush()
    return c, u


async def _seed_emp(
    db: AsyncSession,
    c: Company,
    *,
    fnr: str = FNR_1,
    name: str = "Kari",
    sal: Decimal = Decimal("50000.00"),
    fp: Decimal | None = None,
    uid: int | None = None,
    af: str = "AF-W14-1",
) -> Employee:
    e = Employee(
        company_id=c.id,
        user_id=uid,
        full_name=name,
        fnr_encrypted=pii.seal_fnr(fnr),
        fnr_hmac=pii.fnr_hmac(c.id, fnr),
        fnr_masked=pii.mask_fnr(fnr),
        birth_date=d(1990, 4, 12),
        skattekort_type="prosentkort",
        skattekort_year=2026,
        skattekort_prosent=D("30.00"),
        feriepenger_rate=fp,
        is_active=True,
    )
    db.add(e)
    await db.flush()
    db.add(
        Employment(
            company_id=c.id,
            employee_id=e.id,
            arbeidsforhold_id=af,
            employment_type="ordinaertArbeidsforhold",
            start_date=d(2025, 1, 1),
            occupation_code="2512107",
            fte_percent=D("100.00"),
            hours_per_week=D("37.50"),
            salary_type="fastloenn",
            monthly_salary=sal,
            remuneration_type="fastloenn",
            working_time_scheme="ikkeSkift",
            is_primary=True,
        )
    )
    await db.flush()
    return e


async def _mk_proj(db: AsyncSession, c: Company, u: User, code: str, **kw: Any) -> Any:
    return (await t_svc.create_project(db, company=c, user=u, code=code, name=code, **kw)).project


async def _mk_utlegg(
    db: AsyncSession,
    c: Company,
    u: User,
    *,
    title: str = "Utlegg",
    amt: Decimal | None = Decimal("500.00"),
    on: date = date(2026, 4, 2),
    emp_id: int | None = None,
    proj_id: int | None = None,
    cur: str = "NOK",
    famt: Decimal | None = None,
    approve: bool = False,
) -> Any:
    it = reise_svc.ClaimItemInput(
        item_kind=ItemKind.UTLEGG,
        occurred_on=on,
        description=title,
        gross_amount=amt,
        currency=cur,
        foreign_amount=famt,
        tax_code="0",
        project_id=proj_id,
    )
    cl = await reise_svc.create_claim(
        db,
        company=c,
        created_by_user_id=u.id,
        data=reise_svc.ClaimInput(
            claim_type=ClaimType.UTLEGG,
            employee_id=emp_id,
            claimant_name="Kari",
            title=title,
            items=(it,),
        ),
    )
    if approve:
        await reise_svc.approve_claim(db, company=c, claim_id=cl.id, approved_by_user_id=u.id)
    return cl


async def _mk_entry(
    db: AsyncSession, c: Company, u: User, pid: int, on: date, hrs: Decimal, **kw: Any
) -> TimeEntry:
    kw.setdefault("activity", "Dev")
    return await t_svc.create_time_entry(
        db, company=c, user=u, project_id=pid, worked_on=on, hours=hrs, **kw
    )


async def _post_run(
    db: AsyncSession, st: LocalDocumentStorage, c: Company, u: User, month: int, **kw: Any
) -> PayrollRun:
    dr = await lonn_svc.create_payroll_run_draft(
        db, company=c, user_id=u.id, year=2026, month=month, **kw
    )
    return await lonn_svc.post_payroll_run(db, st, company=c, payroll_run_id=dr.id, user_id=u.id)


def _a07_report(fnr: str, af: str, ref: str = "A07-149") -> ske_amelding.A07DetailedReport:
    emp = ske_amelding.A07ImportedEmployment(
        af,
        "ordinaertArbeidsforhold",
        d(2026, 1, 1),
        None,
        None,
        "2512107",
        D("100"),
        D("37.50"),
        "fastloenn",
        "ikkeSkift",
    )
    rec = ske_amelding.A07ImportedRecipient(
        fnr, f"Ansatt {ref}", (emp,), D("150000"), D("150000"), D("45000"), D("3000")
    )
    return ske_amelding.A07DetailedReport(
        ref,
        "910000012",
        "910000020",
        "1",
        2026,
        1,
        3,
        D("150000"),
        D("45000"),
        D("21150"),
        D("150000"),
        (rec,),
        (),
        {},
    )


def _mk_foresp(c: Company, emp: Employee, **kw: Any) -> NavForespoersel:
    base: dict[str, Any] = {
        "company_id": c.id,
        "employee_id": emp.id,
        "api_family": NavApiFamily.SYKEPENGER.value,
        "nav_forespoersel_id": UUID_1,
        "underenhet_orgnr": "910000020",
        "ytelse": InntektsmeldingYtelse.SYKEPENGER.value,
        "first_absence_day": d(2026, 4, 1),
    }
    return NavForespoersel(**(base | kw))


def _pdf_text(raw: bytes) -> str:
    return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(raw)).pages)


# === 1. integrations/nav (#30, #164) ===
def test_wave14_30_nav_payload_preserves_zero_refund_stop_and_naturalytelse() -> None:
    """#30: Numeric 0 / Decimal('0.00') refund stops and naturalytelser are never dropped."""
    refs = [
        {"beloepPerMaaned": 0, "startdato": "2026-06-01", "fom": "2026-06-01"},
        {"beloepPerMaaned": D("0.00"), "startdato": "2026-07-01", "fom": "2026-07-01"},
        {"beloepPerMaaned": "", "beloep": 0, "startdato": "2026-08-01", "fom": "2026-08-01"},
    ]
    nats = [
        {
            "naturalytelse": k,
            "beloepPerMaaned": v,
            "verdiBeloep": v,
            "bortfallerFra": dt,
            "sluttdato": dt,
        }
        for k, v, dt in (
            ("BIL", 0, "2026-06-01"),
            ("ElektroniskKommunikasjon", D("0.00"), "2026-07-01"),
        )
    ]
    common: dict[str, Any] = {
        "monthly_income": D("50000"),
        "employer_requests_refund": True,
        "refund_amount_monthly": D("50000"),
        "refusjon_endringer": refs,
        "naturalytelser": nats,
    }
    sh = build_shared_inntektsmelding_payload(
        forespoersel_id=UUID_1,
        soeker_fnr=FNR_1,
        startdato=d(2026, 5, 1),
        nav_ytelse="FORELDREPENGER",
        contact_name="Ola",
        contact_phone="40000000",
        **common,
    )
    assert [e["beloepPerMaaned"] for e in sh["refusjon"]["endringer"]] == [0.0, 0.0, 0.0]
    assert [n["beloepPerMaaned"] for n in sh["naturalytelser"]] == [0.0, 0.0]

    syk = nav_syk.build_inntektsmelding_payload(
        nav_referanse_id=UUID_1,
        sykmeldt_fnr=FNR_1,
        aarsak_innsending="Ny",
        arbeidsgiver_tlf="40000000",
        kontaktinformasjon="Ola",
        employer_period_start=d(2026, 5, 1),
        employer_period_end=d(2026, 5, 16),
        inntektsdato=d(2026, 5, 1),
        **common,
    )
    assert [e["beloep"] for e in syk["refusjon"]["endringer"]] == [0.0, 0.0, 0.0]
    assert [n["verdiBeloep"] for n in syk["naturalytelser"]] == [0.0, 0.0]


@pytest.mark.anyio
async def test_wave14_164_nav_shared_helpers_preserve_module_client_seams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#164: Extracted _post_nav_json/_get_nav_json preserve per-module _client monkeypatches."""
    hits: list[str] = []

    def _mk_client(tag: str) -> httpx.AsyncClient:
        def handler(req: httpx.Request) -> httpx.Response:
            hits.append(f"{tag}:{req.method}:{req.url.path}")
            if req.url.path.endswith("/inntekt") or "/v1/inntekt/" in req.url.path:
                return httpx.Response(
                    200,
                    json={
                        "inntektPerMaaned": {"2026-03": 50000.0},
                        "gjennomsnittAvMaaneder": 50000,
                    },
                )
            if req.method == "POST" and "forespoers" in req.url.path:
                return httpx.Response(200, json=[])
            return httpx.Response(200, json={"inntektsmeldingId": UUID_2, "status": "GODKJENT"})

        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(nav_fp, "_client", lambda: _mk_client("fp"))
    monkeypatch.setattr(nav_sif, "_client", lambda: _mk_client("sif"))
    monkeypatch.setattr(nav_syk, "_client", lambda: _mk_client("syk"))

    await nav_fp.fetch_forespoersler("tok", orgnr="910000012")
    await nav_fp.fetch_inntekt("tok", forespoersel_id=UUID_1)
    await nav_sif.fetch_forespoersler("tok", orgnr="910000012")
    await nav_sif.get_inntektsmelding("tok", inntektsmelding_id=UUID_2)
    await nav_syk.fetch_forespoersler("tok", orgnr="910000012")
    await nav_syk.fetch_inntekt("tok", nav_referanse_id=UUID_1, inntektsdato=d(2026, 4, 1))
    assert hits == [
        "fp:POST:/v1/forespoersel/forespoersler",
        f"fp:GET:/v1/inntekt/{UUID_1}",
        "sif:POST:/v1/forespoersel/forespoersler",
        f"sif:GET:/v1/inntektsmelding/hent/{UUID_2}",
        "syk:POST:/v1/forespoersler",
        "syk:GET:/v1/inntekt",
    ]


# === 2. domain/reise (#12, #65, #73) ===
@pytest.mark.anyio
async def test_wave14_12_reise_utlegg_preserves_project_id_and_posts_dimension(
    database_url: str,
) -> None:
    """#12: ItemKind.UTLEGG keeps item.project_id and posts SAF-T PROSJEKT dimension."""
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "reise12@wave14.test")
        p = await _mk_proj(db, c, u, "PRJ-UTL")
        cl = await _mk_utlegg(
            db, c, u, title="Hotell", amt=D("1250"), on=d(2026, 4, 10), proj_id=p.id, approve=True
        )
        assert cl.items[0].project_id == p.id
        _, tx = await reise_svc.book_claim(
            db, company=c, claim_id=cl.id, today=d(2026, 4, 10), booked_by_user_id=u.id
        )
        await db.commit()
        q = select(Transaction).options(
            selectinload(Transaction.lines).selectinload(TransactionLine.analysis)
        )
        loaded = await db.scalar(q.where(Transaction.id == tx.id))
        assert loaded is not None
        assert p.dimension_value_id in [
            a.dimension_value_id for ln in loaded.lines for a in ln.analysis
        ]


@pytest.mark.anyio
async def test_wave14_65_reise_kjorebok_locks_company_before_claim(database_url: str) -> None:
    """#65: ENK kjørebok booking acquires Company FOR UPDATE before TravelClaim FOR UPDATE."""
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "enk65@wave14.test", orgnr="910000020", form="ENK")
        it = reise_svc.ClaimItemInput(
            item_kind=ItemKind.KJORING,
            occurred_on=d(2026, 4, 5),
            from_place="Oslo",
            to_place="Drammen",
            vehicle_reg="AB12345",
            km=D("80"),
        )
        data = reise_svc.ClaimInput(
            claim_type=ClaimType.KJOREBOK,
            claimant_name="Ole ENK",
            title="April",
            purpose="Kunde",
            rate_scheme=RateScheme.SKATTEETATEN_TREKKFRI,
            items=(it,),
        )
        cl = await reise_svc.create_claim(db, company=c, created_by_user_id=u.id, data=data)
        await db.commit()
        with _pg_sql(db) as log:
            await reise_svc.book_claim(
                db, company=c, claim_id=cl.id, today=d(2026, 4, 10), booked_by_user_id=u.id
            )
        assert _fu(log, "from company") < _fu(log, "from travel_claim")


@pytest.mark.anyio
async def test_wave14_73_reise_fx_prefetch_and_attach_receipt_lock_free(
    database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#73: Norges Bank FX lookup and attach_receipt R2 PUT run outside DB transactions/locks."""
    st = LocalDocumentStorage(tmp_path / "reise_blobs")
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "reise73@wave14.test")
        await db.commit()
        tx_fx: list[bool] = []

        async def _rate(cur: str, *, on: date) -> norgesbank.Rate:
            tx_fx.append(db.in_transaction())
            return norgesbank.Rate(currency_code=cur, quoted_on=on, kroner_per_unit=D("11.5"))

        monkeypatch.setattr(norgesbank, "rate_for", _rate)
        cl = await _mk_utlegg(
            db, c, u, title="Berlin", amt=None, on=d(2026, 4, 5), cur="EUR", famt=D("100")
        )
        assert cl.total_amount == D("1150.00")
        await db.commit()

        it2 = reise_svc.ClaimItemInput(
            item_kind=ItemKind.UTLEGG,
            occurred_on=d(2026, 4, 6),
            description="Berlin 2",
            currency="EUR",
            foreign_amount=D("200"),
            tax_code="0",
        )
        upd = await reise_svc.update_claim(
            db, company=c, claim_id=cl.id, data=reise_svc.ClaimUpdateInput(items=(it2,))
        )
        assert upd.total_amount == D("2300.00") and tx_fx == [False, False]

        await reise_svc.approve_claim(db, company=c, claim_id=cl.id, approved_by_user_id=u.id)
        await reise_svc.book_claim(
            db, company=c, claim_id=cl.id, today=d(2026, 4, 10), booked_by_user_id=u.id
        )
        await db.commit()

        saved, deleted, tx_save = [], [], []
        orig_save, orig_del = st.save, st.delete

        async def _spy_save(**kw: Any) -> str:
            tx_save.append(db.in_transaction())
            k = await orig_save(**kw)
            saved.append(k)
            return k

        async def _spy_del(k: str) -> None:
            deleted.append(k)
            await orig_del(k)

        async def _boom(*_a: Any, **_kw: Any) -> Any:
            raise asyncio.CancelledError

        monkeypatch.setattr(st, "save", _spy_save)
        monkeypatch.setattr(st, "delete", _spy_del)
        monkeypatch.setattr(bil_svc, "link_prepared_attachment", _boom)
        with pytest.raises(asyncio.CancelledError):
            await reise_svc.attach_receipt(
                db,
                st,
                company=c,
                claim_id=cl.id,
                content=PDF_STUB,
                filename="k.pdf",
                uploaded_by_user_id=u.id,
            )
        assert tx_save == [False] and saved and deleted == saved


# === 3. domain/timer (#59, #62, #63, #64, #100, #101) ===
@pytest.mark.anyio
async def test_wave14_59_bulk_approve_locks_periods_in_ascending_order(
    database_url: str, pii_key: str
) -> None:
    """#59: bulk_approve_timesheet_periods iterates sorted(set(period_ids))."""
    async with _open(database_url) as (_, factory), factory() as db:
        c, m = await _seed_co(db, "mgr59@wave14.test")
        emp = await _seed_emp(db, c)
        p = await _mk_proj(db, c, m, "P59")
        for day in (d(2026, 3, 2), d(2026, 3, 9)):
            await _mk_entry(db, c, m, p.id, day, D("7.50"), employee_id=emp.id)
        p1 = (
            await tl_svc.submit_timesheet_period(
                db,
                company=c,
                user=m,
                employee_id=emp.id,
                period_start=d(2026, 3, 2),
                period_end=d(2026, 3, 8),
            )
        ).period
        p2 = (
            await tl_svc.submit_timesheet_period(
                db,
                company=c,
                user=m,
                employee_id=emp.id,
                period_start=d(2026, 3, 9),
                period_end=d(2026, 3, 15),
            )
        ).period
        assert p1.id < p2.id
        res = await t_mgr.bulk_approve_timesheet_periods(
            db, company=c, user=m, period_ids=[p2.id, p1.id, p2.id]
        )
        assert [r.period.id for r in res] == [p1.id, p2.id]


@pytest.mark.anyio
async def test_wave14_62_bill_project_revalidates_locked_entries_after_r2_io(
    database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#62: bill_project_to_draft rebuilds lines from locked post-R2 rows & checks billable=True."""
    st = LocalDocumentStorage(tmp_path / "timer_blobs")
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "bill62@wave14.test")
        cust = await pty_svc.create_party(db, company=c, party_type=PartyType.KUNDE, name="K62 AS")
        p = await _mk_proj(db, c, u, "P62", party_id=cust.id, default_hourly_rate=D("1000"))
        e1 = await _mk_entry(
            db, c, u, p.id, d(2026, 4, 2), D("2"), hourly_rate=D("1000"), billable=True
        )
        cl = await _mk_utlegg(db, c, u, title="Deler", approve=True)
        _, tx = await reise_svc.book_claim(
            db, company=c, claim_id=cl.id, today=d(2026, 4, 2), booked_by_user_id=u.id
        )
        await bil_svc.attach_document(
            db,
            st,
            company=c,
            transaction=tx,
            content=PDF_STUB,
            filename="o.pdf",
            uploaded_by_user_id=u.id,
        )

        async def _rebill(desc: str, amt: Decimal) -> None:
            await t_bill.create_rebill_expense(
                db,
                company=c,
                user=u,
                project_id=p.id,
                description=desc,
                cost_amount=amt,
                tax_code="0",
                transaction_pk=tx.id,
            )

        await _rebill("Deler", D("500"))
        await db.commit()

        orig_load = st.load

        def _mutate_once(entry_id: int, field: str, val: Any) -> Any:
            done = False

            async def _hook(key: str) -> bytes:
                nonlocal done
                if not done:
                    done = True
                    async with factory() as other:
                        row = await other.scalar(select(TimeEntry).where(TimeEntry.id == entry_id))
                        assert row is not None
                        setattr(row, field, val)
                        await other.commit()
                return await orig_load(key)

            return _hook

        monkeypatch.setattr(st, "load", _mutate_once(e1.id, "hourly_rate", D("1500.00")))
        s1 = await t_bill.bill_project_to_draft(
            db, company=c, project_id=p.id, storage=st, uploaded_by_user_id=u.id
        )
        assert s1.net_total == D("3500.00")

        e2 = await _mk_entry(
            db, c, u, p.id, d(2026, 4, 3), D("1"), hourly_rate=D("1000"), billable=True
        )
        await _rebill("D2", D("200"))
        await db.commit()
        monkeypatch.setattr(st, "load", _mutate_once(e2.id, "billable", False))
        with pytest.raises(InvalidTimerDataError, match="ikke fakturerbar"):
            await t_bill.bill_project_to_draft(
                db, company=c, project_id=p.id, storage=st, uploaded_by_user_id=u.id
            )


@pytest.mark.anyio
async def test_wave14_63_bill_fixed_price_milestone_locks_project(database_url: str) -> None:
    """#63: bill_fixed_price_milestone locks Project FOR UPDATE before reading remaining value."""
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "ms63@wave14.test")
        cust = await pty_svc.create_party(db, company=c, party_type=PartyType.KUNDE, name="K63 AS")
        p = await _mk_proj(
            db,
            c,
            u,
            "FP63",
            party_id=cust.id,
            billing_type=ProjectBillingType.FASTPRIS.value,
            fixed_price_amount=D("100000"),
        )
        await db.commit()
        with _pg_sql(db) as log:
            res = await t_proj.bill_fixed_price_milestone(
                db, company=c, user=u, project_id=p.id, percent=D("50")
            )
        assert res.remaining_contract_value_nok == D("50000.00")
        lock_i = next(
            i for i, s in enumerate(log) if "from time_project" in s and "for update" in s
        )
        ms_i = next(i for i, s in enumerate(log) if "from time_project_milestone" in s)
        assert lock_i < ms_i


@pytest.mark.anyio
async def test_wave14_64_time_entry_locks_contractor_link_and_payroll_transfer_scope(
    database_url: str, pii_key: str
) -> None:
    """#64: Contractor->Employee link keeps old period locked; payroll transfer uses period_id."""
    async with _open(database_url) as (_, factory), factory() as db:
        c, m = await _seed_co(db, "mgr64@wave14.test")
        ku = User(email="c64@wave14.test", full_name="Per", password_hash="x", is_active=True)
        db.add(ku)
        await db.flush()
        db.add(CompanyMembership(company_id=c.id, user_id=ku.id, role=OrganizationRole.EMPLOYEE))
        p = await _mk_proj(db, c, m, "P64", default_hourly_rate=D("900"))
        db.add(
            TimesheetPeriod(
                company_id=c.id,
                employee_id=None,
                user_id=ku.id,
                period_start=d(2026, 2, 2),
                period_end=d(2026, 2, 8),
                status=TimesheetStatus.GODKJENT.value,
            )
        )
        await db.flush()

        emp = await _seed_emp(db, c, uid=ku.id, name="Per")
        with pytest.raises(TimesheetPeriodLockedError):
            await _mk_entry(db, c, ku, p.id, d(2026, 2, 4), D("4"), employee_id=emp.id)

        ok_e = await _mk_entry(
            db, c, ku, p.id, d(2026, 3, 2), D("5"), employee_id=emp.id, entry_kind="overtid_50"
        )
        sub = (
            await tl_svc.submit_timesheet_period(
                db,
                company=c,
                user=ku,
                employee_id=emp.id,
                period_start=d(2026, 3, 2),
                period_end=d(2026, 3, 8),
            )
        ).period
        await tl_svc.approve_timesheet_period(db, company=c, user=m, period_id=sub.id)
        stray = TimeEntry(
            company_id=c.id,
            project_id=p.id,
            user_id=ku.id,
            employee_id=emp.id,
            worked_on=d(2026, 3, 3),
            hours=D("8"),
            duration_seconds=28800,
            hourly_rate=D("900"),
            billable=True,
            entry_kind="overtid_50",
            activity="Stray",
            description="",
            timesheet_period_id=None,
        )
        db.add(stray)
        await db.flush()

        tr = await tl_svc.transfer_timesheet_to_payroll(db, company=c, user=m, period_id=sub.id)
        assert tr.transferred_entry_count == 1 and tr.variable_lines[0].hours == D("5.00")
        await db.refresh(stray)
        await db.refresh(ok_e)
        assert stray.payroll_run_id is None and ok_e.payroll_run_id == tr.payroll_run_id

        open_e = await _mk_entry(db, c, ku, p.id, d(2026, 4, 1), D("2"), employee_id=emp.id)
        with _pg_sql(db) as log:
            await t_svc.update_time_entry(db, company=c, entry_id=open_e.id, hours=D("3"))
        assert _fu(log, "from timesheet_period") < _fu(log, "from time_entry")


@pytest.mark.anyio
async def test_wave14_100_project_profitability_cross_year_credit_note(
    database_url: str, tmp_path: Path
) -> None:
    """#100: A 2026 credit note crediting a 2025 invoice reduces 2026 project revenue."""
    st = LocalDocumentStorage(tmp_path / "faktura_blobs")
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "prof100@wave14.test", year=2025)
        cust = await pty_svc.create_party(
            db,
            company=c,
            party_type=PartyType.KUNDE,
            name="K100 AS",
            orgnr="910000039",
            address_line="Gata 1",
            postal_code="0155",
            city="Oslo",
        )
        p = await _mk_proj(db, c, u, "P100", party_id=cust.id)
        ln = fak_svc.LineInput(
            description="Lev 2025",
            quantity=D("1"),
            unit_code="EA",
            unit_price=D("10000"),
            tax_code="3",
        )
        dr = await fak_svc.create_draft(
            db,
            company=c,
            party_pk=cust.id,
            project_id=p.id,
            delivery_date=d(2025, 12, 20),
            delivery_place="Oslo",
            lines=[ln],
        )
        inv = await fak_svc.issue(
            db, st, company=c, document_pk=dr.id, today=d(2025, 12, 20), user_id=u.id
        )
        await fak_svc.credit_note(
            db, st, company=c, document_pk=inv.id, today=d(2026, 1, 15), note="Kredit", user_id=u.id
        )
        await db.commit()
        p25 = await t_proj.project_profitability(db, company=c, project_id=p.id, year=2025)
        p26 = await t_proj.project_profitability(db, company=c, project_id=p.id, year=2026)
        pall = await t_proj.project_profitability(db, company=c, project_id=p.id, year=None)
        assert (p25.billed_revenue_nok, p26.billed_revenue_nok, pall.billed_revenue_nok) == (
            D("10000.00"),
            D("-10000.00"),
            ZERO,
        )


@pytest.mark.anyio
async def test_wave14_101_clock_locking_and_manager_stop_preserves_contractor_user_id(
    database_url: str,
) -> None:
    """#101: start_clock locks owner row; manager stopping contractor's clock preserves user_id."""
    async with _open(database_url) as (_, factory), factory() as db:
        c, m = await _seed_co(db, "mgr101@wave14.test")
        ku = User(email="c101@wave14.test", full_name="Lise", password_hash="x", is_active=True)
        db.add(ku)
        await db.flush()
        p = await _mk_proj(db, c, m, "P101")
        t0 = datetime(2026, 4, 10, 8, 0, tzinfo=UTC)
        with _pg_sql(db) as log:
            clk = await tl_svc.start_clock(
                db, company=c, user=ku, project_id=p.id, activity="Dev", started_at=t0
            )
        assert any("from app_user" in s and "for update" in s for s in log)
        e = await tl_svc.stop_clock(
            db, company=c, user=m, clock_id=clk.id, ended_at=t0 + timedelta(hours=2)
        )
        assert e.user_id == ku.id and e.user_id != m.id


# === 4. domain/fravaer (#11, #76, #98, #99, #150) ===
@pytest.mark.anyio
async def test_wave14_11_and_76_nav_endring_guards_stale_id_and_uninterruptible_commit(
    database_url: str, pii_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#11 & #76: Endring guards SENDER/USIKKER, clears stale ID, shields post-HTTP commits."""
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "nav11@wave14.test")
        emp = await _seed_emp(db, c)
        dr = await frav_svc.create_inntektsmelding_draft(
            db,
            company=c,
            employee_id=emp.id,
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            first_absence_day=d(2026, 4, 1),
            employer_period_start=d(2026, 4, 1),
            employer_period_end=d(2026, 4, 16),
            nav_forespoersel_id=UUID_1,
            nav_ytelse_api=NavApiFamily.SYKEPENGER.value,
            contact_name="Ola",
            contact_phone="40000000",
            user_id=u.id,
        )
        db.add(_mk_foresp(c, emp, status="BESVART", nav_inntektsmelding_id=UUID_2, draft_id=dr.id))
        dr.status = InntektsmeldingStatus.GODKJENT_NAV.value
        dr.nav_status, dr.nav_innsending_id = "GODKJENT", UUID_2
        await db.commit()

        async def _tok(*_a: Any, **_kw: Any) -> tuple[str, str]:
            return "mp-tok", c.orgnr or "910000012"

        monkeypatch.setattr(nav_sync, "_acquire_nav_token", _tok)

        async def _submit_endring() -> Any:
            return await nav_im.submit_inntektsmelding_to_nav(
                db, c, dr.id, aarsak_innsending="Endring", user_id=u.id
            )

        async def _auth_fail(*_a: Any, **_kw: Any) -> Any:
            raise NavAuthError("Ingen tilgang", status_code=403, code="AUTH")

        monkeypatch.setattr(nav_syk, "submit_inntektsmelding", _auth_fail)
        with pytest.raises(NavInntektsmeldingRemoteError):
            await _submit_endring()
        ref = await frav_svc.get_inntektsmelding_draft(db, c, dr.id, populate_existing=True)
        assert ref.status == InntektsmeldingStatus.GODKJENT_NAV.value
        assert ref.nav_innsending_id == UUID_2

        async def _timeout(*_a: Any, **_kw: Any) -> Any:
            raise NavLpsError("Timeout", status_code=504)

        monkeypatch.setattr(nav_syk, "submit_inntektsmelding", _timeout)
        with pytest.raises(NavInntektsmeldingRemoteError):
            await _submit_endring()
        unc = await frav_svc.get_inntektsmelding_draft(db, c, dr.id, populate_existing=True)
        assert unc.nav_status == "USIKKER" and unc.nav_innsending_id is None

        with pytest.raises(NavInntektsmeldingStateError, match="allerede under innsending"):
            await _submit_endring()

        async def _old_f(*_a: Any, **_kw: Any) -> tuple[Any, ...]:
            f = nav_syk.SykepengerForespoersel(
                UUID_1,
                1,
                "910000012",
                FNR_1,
                "BESVART",
                "KOMPLETT",
                d(2026, 4, 1),
                d(2026, 4, 1),
                (),
                (),
                UUID_2,
                None,
            )
            return (f,)

        monkeypatch.setattr(nav_syk, "fetch_forespoersler", _old_f)
        with pytest.raises(NavInntektsmeldingStateError, match="mangler nav_innsending_id"):
            await nav_im.refresh_nav_inntektsmelding_status(db, c, dr.id)

        unc.status, unc.nav_status, unc.aarsak_innsending = (
            InntektsmeldingStatus.KLAR.value,
            None,
            "Ny",
        )
        await db.commit()

        async def _ok_sub(*_a: Any, **_kw: Any) -> nav_syk.SykepengerInntektsmeldingResult:
            return nav_syk.SykepengerInntektsmeldingResult(UUID_3, "GODKJENT")

        monkeypatch.setattr(nav_syk, "submit_inntektsmelding", _ok_sub)
        orig_lock, started, release = nav_im._lock_draft_row, asyncio.Event(), asyncio.Event()

        async def _slow_lock(sess: AsyncSession, *, company_id: int, draft_id: int) -> Any:
            started.set()
            await release.wait()
            return await orig_lock(sess, company_id=company_id, draft_id=draft_id)

        monkeypatch.setattr(nav_im, "_lock_draft_row", _slow_lock)
        task = asyncio.create_task(nav_im.submit_inntektsmelding_to_nav(db, c, dr.id, user_id=u.id))
        await started.wait()
        task.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        async with factory() as vdb:
            got = await frav_svc.get_inntektsmelding_draft(vdb, c, dr.id)
            assert got.nav_innsending_id == UUID_3
            assert got.status == InntektsmeldingStatus.GODKJENT_NAV.value


@pytest.mark.anyio
async def test_wave14_98_and_99_nav_refund_260_formula_and_followup_gaps(
    database_url: str, pii_key: str
) -> None:
    """#98: NAV refund uses Mon-Fri weekdays / 260; #99: follow-ups exclude <16d work gaps."""
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "frav98@wave14.test")

        async def _add_abs(eid: int, kind: str, s: date, e: date) -> Any:
            ab = await frav_svc.create_absence(
                db, company=c, employee_id=eid, kind=kind, start_date=s, end_date=e, user_id=u.id
            )
            await frav_svc.approve_absence(db, company=c, absence_id=ab.id, user_id=u.id)
            return ab

        e1 = await _seed_emp(db, c, sal=D("50000"))
        syk = await _add_abs(e1.id, AbsenceKind.SYKEMELDING.value, d(2026, 4, 15), d(2026, 5, 31))
        _, cl = await frav_svc.create_nav_refund_from_absence(
            db, company=c, absence_id=syk.id, booked_date=d(2026, 6, 5), user_id=u.id
        )
        assert cl.refund_amount == (D("600000") * D("21") / D("260")).quantize(D("0.01"))

        e2 = await _seed_emp(db, c, fnr=FNR_2, name="Per Gap", af="AF-W14-2")
        await _add_abs(e2.id, AbsenceKind.EGENMELDING.value, d(2026, 1, 1), d(2026, 1, 3))
        await _add_abs(e2.id, AbsenceKind.SYKEMELDING.value, d(2026, 1, 14), d(2026, 1, 20))
        cases = await frav_svc.get_sick_leave_followups(db, c, as_of=d(2026, 1, 15))
        got = next(x for x in cases if x.employee_id == e2.id)
        assert (got.days_sick, got.requires_inntektsmelding) == (5, False)
        assert got.employer_period_end == d(2026, 1, 26)


@pytest.mark.anyio
async def test_wave14_150_agp_selection_and_xml_rule12_endring_aarsak(
    database_url: str, pii_key: str
) -> None:
    """#150: AGP sorts/caps periods to 16d; XML honors endring_aarsaker_json without hardcoding."""
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "frav150@wave14.test")
        emp = await _seed_emp(db, c)
        pjson = json.dumps(
            [{"fom": "2026-04-10", "tom": "2026-04-30"}, {"fom": "2026-04-01", "tom": "2026-04-05"}]
        )
        fp = _mk_foresp(c, emp, status="AKTIV", periods_json=pjson)
        db.add(fp)
        await db.flush()
        dr = await nav_im.create_draft_from_forespoersel(
            db, c, fp.id, overridden_monthly_income=D("55000"), user_id=u.id
        )
        assert (dr.employer_period_start, dr.employer_period_end) == (d(2026, 4, 1), d(2026, 4, 20))
        x1, _ = await frav_svc.export_inntektsmelding_xml(
            db, company=c, draft_id=dr.id, include_fnr=False
        )
        assert "Feilregistrering" not in x1 and "aarsakVedEndring" not in x1
        await frav_svc.update_inntektsmelding_draft(
            db,
            company=c,
            draft_id=dr.id,
            endring_aarsaker=[{"aarsak": "TARIFFENDRING", "gjelderFra": "2026-03-01"}],
        )
        x2, _ = await frav_svc.export_inntektsmelding_xml(
            db, company=c, draft_id=dr.id, include_fnr=False
        )
        assert "<aarsakVedEndring>Tariffendring</aarsakVedEndring>" in x2


# === 5. domain/lonn (#9, #96, #97, #148) ===
@pytest.mark.anyio
async def test_wave14_9_june_5week_negative_feriepenger_accrual_voucher_and_6g_rollback(
    database_url: str, pii_key: str, tmp_path: Path
) -> None:
    """#9: Signed monthly feriepenger_basis, negative June voucher lines, and 6G rollback."""
    st = LocalDocumentStorage(tmp_path / "lonn9_blobs")
    r60 = feriepenger.compute_feriepenger_accrual(
        D("-15000"),
        rate=feriepenger.RATE_FIVE_WEEKS_60_PLUS,
        ytd_feriepenger_basis=D("825000"),
        year=2026,
    )
    assert (r60.basis, r60.supplement_basis_used, r60.total_accrued) == (
        D("-15000.00"),
        D("-9294.00"),
        D("-2013.76"),
    )

    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "fp9@wave14.test")
        await lonn_svc.upsert_settings(
            db,
            company=c,
            aga_zone="1",
            default_feriepenger_rate=feriepenger.RATE_FIVE_WEEKS,
            user_id=u.id,
        )
        emp = await _seed_emp(db, c, sal=D("50000"), fp=feriepenger.RATE_FIVE_WEEKS)
        await _post_run(db, st, c, u, 5)
        ov = [
            lonn_svc.LineOverrideInput(
                employee_id=emp.id,
                base_salary=D("50000"),
                vacation_deduction=D("57692.31"),
                holiday_pay_payout=D("60000"),
            )
        ]
        june = await lonn_svc.create_payroll_run_draft(
            db, company=c, user_id=u.id, year=2026, month=6, is_june_settlement=True, overrides=ov
        )
        jl = june.lines[0]
        assert (jl.feriepenger_basis, jl.feriepenger_accrued, jl.aga_feriepenger_accrued) == (
            D("-7692.31"),
            D("-923.08"),
            D("-130.15"),
        )
        posted = await lonn_svc.post_payroll_run(
            db, st, company=c, payroll_run_id=june.id, user_id=u.id
        )
        tx = await db.scalar(
            select(Transaction)
            .options(selectinload(Transaction.lines).selectinload(TransactionLine.account))
            .where(Transaction.id == posted.transaction_pk)
        )
        assert tx is not None
        by_acct = {(ln.account.account_number, ln.debit, ln.credit) for ln in tx.lines}
        assert {
            ("2940", D("923.08"), ZERO),
            ("5020", ZERO, D("923.08")),
            ("2780", D("130.15"), ZERO),
            ("5401", ZERO, D("130.15")),
        } <= by_acct
        adj = await fp_svc.preview_feriepenger_adjustment(db, company=c, year=2026)
        assert (adj.lines[0].feriepenger_basis_ytd, adj.lines[0].feriepenger_delta) == (
            D("42307.69"),
            ZERO,
        )


@pytest.mark.anyio
async def test_wave14_96_payroll_draft_update_delete_post_lock_company_and_claims(
    database_url: str, pii_key: str, tmp_path: Path
) -> None:
    """#96: update_payroll_run_draft locks Company + unlinked claims; post/delete lock claims."""
    st = LocalDocumentStorage(tmp_path / "lonn96_blobs")
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "lonn96@wave14.test")
        emp = await _seed_emp(db, c)
        c1 = await _mk_utlegg(db, c, u, title="U1", amt=D("400"), emp_id=emp.id, approve=True)
        c2 = await _mk_utlegg(db, c, u, title="U2", amt=D("600"), emp_id=emp.id, approve=True)
        dr = await lonn_svc.create_payroll_run_draft(
            db, company=c, user_id=u.id, year=2026, month=3, travel_claim_ids=[c1.id]
        )
        await db.commit()
        with _pg_sql(db) as log:
            await lonn_svc.update_payroll_run_draft(
                db, company=c, payroll_run_id=dr.id, travel_claim_ids=[c2.id]
            )
        assert (
            _fu(log, "from company") < _fu(log, "from payroll_run") < _fu(log, "from travel_claim")
        )

        with _pg_sql(db) as log:
            await lonn_svc.delete_payroll_run_draft(db, company=c, payroll_run_id=dr.id)
        assert any("from travel_claim" in s and "for update" in s for s in log)

        dr2 = await lonn_svc.create_payroll_run_draft(
            db, company=c, user_id=u.id, year=2026, month=3, travel_claim_ids=[c2.id]
        )
        with _pg_sql(db) as log:
            await lonn_svc.post_payroll_run(db, st, company=c, payroll_run_id=dr2.id, user_id=u.id)
        assert any("from travel_claim" in s and "for update" in s for s in log)


@pytest.mark.anyio
async def test_wave14_97_feriepenger_attribution_and_reverse_company_lock(
    database_url: str, pii_key: str, tmp_path: Path
) -> None:
    """#97: Same-year payouts aren't misattributed across years; reverse locks Company."""
    st = LocalDocumentStorage(tmp_path / "lonn97_blobs")
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "fp97@wave14.test")
        await lonn_svc.upsert_settings(
            db,
            company=c,
            aga_zone="1",
            default_feriepenger_rate=feriepenger.RATE_STATUTORY,
            user_id=u.id,
        )
        emp = await _seed_emp(db, c, sal=D("50000"), fp=feriepenger.RATE_STATUTORY)
        await _post_run(db, st, c, u, 1)
        r27 = PayrollRun(
            company_id=c.id,
            year=2027,
            month=2,
            period="2027-02",
            payday=d(2027, 2, 25),
            status=PayrollRunStatus.BOKFORT.value,
            is_june_settlement=False,
            aga_zone="1",
            aga_beregningsregel="generelleNaeringer",
            aga_rate=D("0.1410"),
            otp_rate=D("0.0200"),
            total_holiday_pay_payout=D("4000"),
        )
        db.add(r27)
        await db.flush()
        db.add(
            PayrollRunLine(
                company_id=c.id,
                payroll_run_id=r27.id,
                employee_id=emp.id,
                employee_name=emp.full_name,
                skattekort_type="prosentkort",
                holiday_pay_payout=D("4000"),
                holiday_pay_prior_year_part=ZERO,
                holiday_pay_same_year_part=D("4000"),
            )
        )
        await db.flush()
        prev = await fp_svc.preview_feriepenger_adjustment(
            db, company=c, year=2026, target_rate=feriepenger.RATE_FIVE_WEEKS
        )
        assert prev.lines[0].already_paid_next_year == ZERO

        adj = await fp_svc.post_feriepenger_adjustment(
            db, company=c, year=2026, target_rate=feriepenger.RATE_FIVE_WEEKS, user_id=u.id
        )
        await db.commit()
        with _pg_sql(db) as log:
            await fp_svc.reverse_feriepenger_adjustment(
                db,
                company=c,
                transaction_pk=adj.transaction_pk,
                reason="Testreversering",
                user_id=u.id,
            )
        assert _fu(log, "from company") < _fu(log, "from feriepenger_adjustment")


def test_wave14_148_payslip_same_year_holiday_label_and_non_taxable_trekk() -> None:
    """#148: Same-year taxable holiday pay label + non-taxable trekk not double-subtracted."""
    vl = payslip_pdf.PayslipVariableLine("trekk", "Kantine", None, None, D("1000"), False, False)
    data = payslip_pdf.PayslipData(
        company_name="Test AS",
        company_orgnr="910000012",
        company_address="Storgata 1, Oslo",
        employee_name="Kari Slutt",
        employee_number="10",
        employee_bank_account=None,
        fte_percent=D("100"),
        period="2026-11",
        payday=d(2026, 11, 25),
        voucher_number="LONN-2026-11",
        is_june_settlement=False,
        halv_skatt=False,
        skattekort_type="prosentkort",
        skattekort_tabell=None,
        skattekort_prosent=D("30"),
        base_salary=D("50000"),
        bonus=ZERO,
        other_taxable=ZERO,
        vacation_deduction=ZERO,
        holiday_pay_payout=D("10000"),
        taxable_holiday_pay=D("10000"),
        gross_salary=D("49000"),
        forskuddstrekk=D("17700"),
        net_pay=D("41300"),
        feriepenger_basis=D("49000"),
        feriepenger_rate=D("0.12"),
        feriepenger_accrued=D("5880"),
        otp_amount=D("980"),
        ytd_gross=D("49000"),
        ytd_forskuddstrekk=D("17700"),
        ytd_feriepenger_basis=D("49000"),
        ytd_feriepenger_accrued=D("5880"),
        variable_lines=(vl,),
    )
    nb = _pdf_text(payslip_pdf.render_payslip_pdf(data, language="nb"))
    assert "opptjent inneværende år, trekkpliktig" in nb and "opptjent foregående år" not in nb
    assert "60 000,00" in nb and "58 000,00" not in nb
    en = _pdf_text(payslip_pdf.render_payslip_pdf(data, language="en"))
    assert "Holiday pay (earned this year, taxable)" in en and "earned previous year" not in en
    assert "60,000.00" in en


# === 6. amelding + lonn/aga.py (#10, #75, #94, #95, #149) ===
@pytest.mark.anyio
async def test_wave14_10_zone_1a_aga_split_xml_json_and_negative_14_1_tier(
    database_url: str, pii_key: str, tmp_path: Path
) -> None:
    """#10: Zone 1a reduces 14.1% tier first on negative basis & emits split A02 XML/JSON."""
    st = LocalDocumentStorage(tmp_path / "aga10_blobs")
    neg = aga.compute_aga(
        D("-1000000"),
        zone="1a",
        year=2026,
        beregningsregel="generelleNaeringer",
        ytd_zone_1a_basis=D("25000000"),
    )
    assert (neg.high_basis, neg.low_basis, neg.amount) == (
        D("-714285.71"),
        D("-285714.29"),
        D("-131000.00"),
    )

    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "aga10@wave14.test")
        await lonn_svc.upsert_settings(
            db,
            company=c,
            underenhet_orgnr="910000020",
            aga_zone="1a",
            aga_beregningsregel="generelleNaeringer",
            otp_rate=D("0.02"),
            user_id=u.id,
        )
        emp = await _seed_emp(db, c, sal=D("100000"))
        await _post_run(
            db,
            st,
            c,
            u,
            1,
            overrides=[lonn_svc.LineOverrideInput(employee_id=emp.id, base_salary=D("24250000"))],
        )
        await _post_run(db, st, c, u, 2)
        await db.commit()

        payload = await am_bld.build_amelding(db, company=c, year=2026, month=2, include_fnr=True)
        assert {D("0.1060"), D("0.1410")} <= {a.sats for a in payload.arbeidsgiveravgift}
        xml_str = am_xml.build_a02_xml(payload, meldings_id="w14-1a-split")
        root = lxml_etree.fromstring(xml_str.encode("utf-8"))
        lxml_etree.XMLSchema(lxml_etree.parse(str(AMELDING_XSD))).assertValid(root)
        ns = {"a": am_xml.AMELDING_NAMESPACE}
        loenn_els = root.findall(".//a:loennOgGodtgjoerelse", ns)
        assert {
            el.findtext("a:prosentsatsForAvgiftsberegning", namespaces=ns) for el in loenn_els
        } == {"10.6", "14.1"}
        sum_xml = int(root.findtext(".//a:sumArbeidsgiveravgift", namespaces=ns) or "0")
        calc = sum(
            (
                D(el.findtext("a:avgiftsgrunnlagBeloep", namespaces=ns) or "0")
                * D(el.findtext("a:prosentsatsForAvgiftsberegning", namespaces=ns) or "0")
                / D("100")
                for el in loenn_els + root.findall(".//a:tilskuddOgPremieTilPensjon", ns)
            ),
            ZERO,
        )
        assert int(calc.quantize(D("1"))) == sum_xml
        js = am_json.build_a02_json(payload, meldings_id="w14-1a-split")
        aga_js = js["leveranse"]["oppgave"]["virksomhet"][0]["arbeidsgiveravgift"]
        assert {e["prosentsatsForAvgiftsberegning"] for e in aga_js["loennOgGodtgjoerelse"]} == {
            "10.6",
            "14.1",
        }


@pytest.mark.anyio
async def test_wave14_75_and_94_amelding_submit_cancellation_and_get_xml_release(
    database_url: str, pii_key: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#75: CancelledError resets pre-send & shields commit; #94: get_xml releases DB."""
    st = LocalDocumentStorage(tmp_path / "amelding_blobs")
    cfg = Settings(
        maskinporten_client_id="mp-test",
        maskinporten_jwk="{}",
        skatteetaten_amelding_api_base_url="https://api.test.no",
    )
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "am75@wave14.test")
        await lonn_svc.upsert_settings(db, company=c, underenhet_orgnr="910000020", user_id=u.id)
        await _seed_emp(db, c)
        await db.commit()

        class _SysUser:
            external_ref = "ext-ref-75"

        class _TokProv:
            async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
                return "fake-mp-token"

        async def _approved(*_a: Any, **_kw: Any) -> Any:
            return _SysUser()

        monkeypatch.setattr(sys_svc, "approved_for_resource", _approved)
        monkeypatch.setattr(am_svc, "get_token_provider", lambda *_a, **_kw: _TokProv())

        async def _cancel_save(**_kw: Any) -> str:
            raise asyncio.CancelledError

        monkeypatch.setattr(st, "save", _cancel_save)
        with pytest.raises(asyncio.CancelledError):
            await am_svc.submit(db, st, company=c, year=2026, month=3, user_id=u.id, settings=cfg)
        async with factory() as vdb:
            row = await vdb.scalar(
                select(AmeldingSubmission).where(AmeldingSubmission.company_id == c.id)
            )
            assert row is not None and row.submitted_at is None
            assert row.status == AmeldingStatus.FEILET.value
            assert (
                await am_svc._latest_active_meldings_id(vdb, company=c, year=2026, month=3) is None
            )

        orig_save = LocalDocumentStorage.save
        monkeypatch.setattr(st, "save", lambda **kw: orig_save(st, **kw))

        async def _ok_ske(*_a: Any, **_kw: Any) -> ske_amelding.AmeldingSubmitReceipt:
            return ske_amelding.AmeldingSubmitReceipt(
                "FORSEND-W14-75", UUID_2, AmeldingStatus.SENDT.value
            )

        monkeypatch.setattr(ske_amelding, "submit_amelding", _ok_ske)
        sub = await am_svc.submit(db, st, company=c, year=2026, month=3, user_id=u.id, settings=cfg)
        assert sub.forsendelses_id == "FORSEND-W14-75"
        async with factory() as vdb:
            got = await vdb.scalar(
                select(AmeldingSubmission).where(AmeldingSubmission.id == sub.id)
            )
            assert got is not None and got.forsendelses_id == "FORSEND-W14-75"
            assert got.status == AmeldingStatus.SENDT.value

        tx_load: list[bool] = []
        orig_load = st.load

        async def _spy_load(k: str) -> bytes:
            tx_load.append(db.in_transaction())
            return await orig_load(k)

        monkeypatch.setattr(st, "load", _spy_load)
        xml_bytes, _ = await am_svc.get_submission_xml(db, st, company=c, amelding_id=sub.id)
        assert tx_load == [False] and b"<Leveranse>" in xml_bytes


@pytest.mark.anyio
async def test_wave14_95_elsewhere_respects_sendt_status(database_url: str) -> None:
    """#95: record_filed_elsewhere and sync_elsewhere_from_a07_months respect SENDT."""
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "am95@wave14.test")
        db.add(
            AmeldingSubmission(
                company_id=c.id,
                year=2026,
                month=3,
                period="2026-03",
                status=AmeldingStatus.SENDT.value,
                idempotency_key=str(uuid.uuid4()),
                opplysningspliktig_orgnr=c.orgnr,
                virksomhet_orgnr="910000020",
            )
        )
        await db.flush()
        with pytest.raises(AmeldingAlreadyClosedError):
            await am_else.record_filed_elsewhere(
                db,
                company=c,
                year=2026,
                month=3,
                filed_on=d(2026, 4, 2),
                user_id=u.id,
                today=d(2026, 4, 10),
            )
        rows = [
            ske_amelding.A07MonthlyRow(p, D("50000"), D("15000"), D("7050"), D("50000"))
            for p in ("2026-03", "2026-02")
        ]
        created = await am_else.sync_elsewhere_from_a07_months(
            db, company=c, a07_reference="A07-95", user_id=u.id, today=d(2026, 4, 10), months=rows
        )
        assert [r.period for r in created] == ["2026-02"]


@pytest.mark.anyio
async def test_wave14_149_a07_import_locks_company_and_recovers_integrity_error(
    database_url: str, pii_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#149: apply_a07_report(dry_run=False) locks Company & recovers IntegrityError."""
    async with _open(database_url) as (_, factory), factory() as db:
        c, u = await _seed_co(db, "a07149@wave14.test")
        await db.commit()

        async def _apply(rep: ske_amelding.A07DetailedReport) -> Any:
            return await a07_import.apply_a07_report(
                db,
                company=c,
                report=rep,
                source="fil",
                dry_run=False,
                save_reconciliation=False,
                user_id=u.id,
            )

        with _pg_sql(db) as log:
            res1 = await _apply(_a07_report(FNR_1, "AF-A07-149"))
        assert (res1.employees_created, res1.employments_created) == (1, 1)
        assert any(
            "from company" in s and ("for update" in s or "for no key update" in s) for s in log
        )
        await db.commit()

        orig_scalars, calls = db.scalars, 0

        async def _race(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            res = await orig_scalars(stmt, *args, **kwargs)
            if calls == 2:
                db.add(
                    Employee(
                        company_id=c.id,
                        full_name="Per Race Existing",
                        fnr_encrypted=pii.seal_fnr(FNR_2),
                        fnr_hmac=pii.fnr_hmac(c.id, FNR_2),
                        fnr_masked=pii.mask_fnr(FNR_2),
                        birth_date=d(1969, 6, 8),
                        is_active=True,
                    )
                )
                await db.flush()
            return res

        monkeypatch.setattr(db, "scalars", _race)
        res2 = await _apply(_a07_report(FNR_2, "AF-A07-149-2", ref="A07-RACE"))
        assert (res2.employees_created, res2.employees_existing) == (0, 1)
        assert res2.employments_created == 1
        sr = await db.scalar(select(PayrollSettings).where(PayrollSettings.company_id == c.id))
        assert sr is not None and sr.underenhet_orgnr == "910000020"
