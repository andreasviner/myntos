"""Pass 2 audit regression tests for SAF-T import pipeline, background jobs, and attachments."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool
from starlette.datastructures import UploadFile

from myntos.api.deps import get_working_files
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.identity.models import CompanyMembership, OrganizationRole
from myntos.domain.ledger import dimensions
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company, DimensionType, PartyType
from myntos.saft import intake, jobs, move, opening_import, voucher_import
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats import regnskap_dump, sie4
from myntos.saft.jobs import documents_worker, ledger_worker
from myntos.saft.models import (
    FileKind,
    ImportedDocument,
    ImportPurpose,
    ImportStatus,
    SaftImport,
    SaftImportFile,
)
from myntos.saft.reader import (
    AnalysisRecord,
    PartyRecord,
    SaftBalances,
    SaftEntries,
    SourceAccount,
    SourceAnalysis,
    SourceLine,
    SourceTransaction,
)
from myntos.saft.voucher_import.types import _shared
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.working import LocalWorkingStore
from tests.conftest import write
from tests.test_arsoppgjor_api import _books
from tests.test_saft_vedlegg import cover, pages_pdf
from tests.test_sec_domain_saft_wave14 import _seed_company, _zip_bytes

ORGNR = "910000004"
HUGE_ID = 2_147_483_648

type DbEnv = tuple[AsyncEngine, async_sessionmaker[AsyncSession]]


@pytest_asyncio.fixture
async def db_env(database_url: str) -> AsyncIterator[DbEnv]:
    """Isolated async SQLite engine with foreign keys and savepoint support."""
    engine = create_async_engine(database_url, poolclass=NullPool)
    install_sqlite_savepoint_support(engine)

    @sa.event.listens_for(engine.sync_engine, "connect")
    def _fk(dbapi_conn: Any, _rec: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield engine, sessions
    finally:
        await engine.dispose()


def _valid_manifest(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "format": "regnskap-dump",
        "format_version": "1.0",
        "source_program": "kronel",
        "company": {"name": "Test AS", "orgnr": ORGNR},
        "fiscal_years": [2025],
        "counts": {"vouchers": 1, "attachments": 0, "sales_invoices": 0, "products": 0},
    }
    base.update(overrides)
    return base


def _minimal_sie() -> bytes:
    return (
        b'#FLAGGA 0\n#SIETYP 4\n#KONTO 1920 "Bank"\n#KONTO 3000 "Salg"\n'
        b'#VER A 1 20250110 "Test"\n{\n#TRANS 1920 {} 100.00\n#TRANS 3000 {} -100.00\n}\n'
    )


# --- 1. PostgreSQL int32 bounds & NUL query/schema guards ---


def test_int32_path_query_bounds_and_nul_controls_on_saft_routes(client: TestClient) -> None:
    company = _books(client)
    cid = company["id"]

    # Out-of-range int32 path IDs return 404 cleanly instead of PostgreSQL DataError 500.
    assert client.get(f"/api/v1/companies/{cid}/saft/innlesing/{HUGE_ID}").status_code == 404
    assert client.get(f"/api/v1/companies/{cid}/saft/innlesing/0").status_code == 404
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/saft/innlesing/{HUGE_ID}").status_code
        == 404
    )
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/saft/innlesing/{HUGE_ID}/foring"
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/saft/innlesing/{HUGE_ID}/kontokobling",
            json={"mappings": []},
        ).status_code
        == 404
    )
    assert client.get(f"/api/v1/companies/{cid}/saft/vedlegg/{HUGE_ID}").status_code == 404
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/saft/vedlegg/{HUGE_ID}").status_code
        == 404
    )
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/saft/vedlegg/{HUGE_ID}/arkivering"
        ).status_code
        == 404
    )
    assert client.get(f"/api/v1/companies/{cid}/saft/dokumenter/{HUGE_ID}").status_code == 404
    assert client.get(f"/api/v1/companies/{cid}/saft/dokumenter/0").status_code == 404

    # Out-of-range `fra` offset returns 422 instead of asyncpg OverflowError 500.
    assert client.get(f"/api/v1/companies/{cid}/saft/dokumenter?fra={HUGE_ID}").status_code == 422

    # NUL byte in `sok` returns an empty result cleanly instead of PostgreSQL 500.
    nul_search = client.get(f"/api/v1/companies/{cid}/saft/dokumenter", params={"sok": "a\x00b"})
    assert nul_search.status_code == 200
    assert nul_search.json()["total_count"] == 0
    assert nul_search.json()["documents"] == []

    # Control chars / NUL rejected on kontokobling and upload `program` hint.
    bad_map = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/saft/innlesing/1/kontokobling",
        json={
            "mappings": [
                {"source_id": "1920:01", "target_number": "1921", "description": "Bank\x00"}
            ]
        },
    )
    assert bad_map.status_code == 422

    bad_prog = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/innlesing",
        data={"program": "Fiken\x00AS"},
        files=[("files", ("test.se", _minimal_sie(), "text/plain"))],
    )
    assert bad_prog.status_code == 422


# --- 2. NUL bytes in SIE4, regnskap-dump JSON (\u0000), corrupt optional tables, filenames ---


def test_sie4_and_regnskap_dump_reject_nul_bytes_and_corrupt_tables() -> None:
    # SIE4 with NUL bytes rejected across detector, metadata sniffer, and parser.
    sie_nul = b'#FLAGGA 0\n#SIETYP 4\n#KONTO 1920 "Bank\x00"\n'
    assert sie4.is_sie4(sie_nul) is False
    assert sie4.sniff_sie4_metadata(sie_nul) == {
        "program": None,
        "orgnr": None,
        "year": None,
        "sietyp": None,
    }
    with pytest.raises(InvalidSaftFileError, match="NUL-tegn"):
        sie4.parse_sie4(sie_nul, company_orgnr=ORGNR, company_name="Test AS")

    # Overlong #PROGRAM is truncated to fit String(255).
    long_prog = (
        f'#FLAGGA 0\n#PROGRAM "{"X" * 400}"\n#SIETYP 4\n'
        '#KONTO 1920 "Bank"\n#KONTO 3000 "Salg"\n'
        '#VER A 1 20250110 "Test"\n{\n#TRANS 1920 {} 100.00\n#TRANS 3000 {} -100.00\n}\n'
    ).encode()
    parsed_sie = sie4.parse_sie4(long_prog, company_orgnr=ORGNR, company_name="Test AS")
    assert parsed_sie[0].balances.software is not None
    assert len(parsed_sie[0].balances.software) <= 255

    # regnskap-dump JSON containing \u0000 escape in manifest or bilag is refused.
    nul_manifest = json.dumps(_valid_manifest(company={"name": "Test\x00AS", "orgnr": ORGNR}))
    nul_manifest_zip = _zip_bytes({"manifest.json": nul_manifest, "data/bilag.json": "[]"})
    with zipfile.ZipFile(io.BytesIO(nul_manifest_zip)) as zf:
        assert regnskap_dump.inspect_regnskap_dump_zip(zf) is None

    # Corrupt present data/kontoplan.json raises InvalidSaftFileError instead of silently
    # dropping opening balances.
    corrupt_konto_zip = _zip_bytes(
        {
            "manifest.json": json.dumps(_valid_manifest()),
            "data/kontoplan.json": '{"bad": "\u0000"}',
            "data/bilag.json": "[]",
        }
    )
    with pytest.raises(InvalidSaftFileError, match=r"data/kontoplan\.json"):
        regnskap_dump.parse_regnskap_dump_zip(
            corrupt_konto_zip, company_orgnr=ORGNR, company_name="Test AS"
        )

    # Non-3-letter currency_code in regnskap-dump falls back safely to NOK (None).
    bad_curr_zip = _zip_bytes(
        {
            "manifest.json": json.dumps(_valid_manifest()),
            "data/bilag.json": json.dumps(
                [
                    {
                        "voucher_key": "2025-1",
                        "fiscal_year": 2025,
                        "posting_date": "2025-02-01",
                        "journal_code": "DIV",
                        "lines": [
                            {
                                "account_number": "1920",
                                "debit": "100.00",
                                "credit": "0.00",
                                "currency_code": "€€",
                                "currency_amount": "10.00",
                            },
                            {"account_number": "3000", "debit": "0.00", "credit": "100.00"},
                        ],
                    }
                ]
            ),
        }
    )
    parsed_dump = regnskap_dump.parse_regnskap_dump_zip(
        bad_curr_zip, company_orgnr=ORGNR, company_name="Test AS"
    )
    assert parsed_dump[0].transactions[0].lines[0].currency_code is None


@pytest.mark.asyncio
async def test_intake_sanitizes_nul_and_control_bytes_in_filenames(tmp_path: Path) -> None:
    store = LocalWorkingStore(tmp_path)
    kept_sie = await intake.keep_saft_files(
        store,
        ImportPurpose.IMPORT,
        [UploadFile(file=io.BytesIO(_minimal_sie()), filename="2025\x00\r\n.se", size=None)],
        format_override="sie4",
    )
    assert len(kept_sie) == 1
    assert "\x00" not in kept_sie[0].filename
    assert "\r" not in kept_sie[0].filename
    assert kept_sie[0].filename == "2025.se"

    pdf_bytes = pages_pdf(
        [cover("1", 2025, [("2025-01-10", "Test", "1920", "100.00")], orgnr=ORGNR), ["Vedlegg"]]
    )
    kept_pdf = await intake.keep_printouts(
        store,
        [
            UploadFile(
                file=io.BytesIO(pdf_bytes), filename="utskrift\x00\n.pdf", size=len(pdf_bytes)
            )
        ],
    )
    assert len(kept_pdf) == 1
    assert "\x00" not in kept_pdf[0].filename
    assert kept_pdf[0].filename == "utskrift.pdf"


# --- 3. Party column truncation & currency_code / _shared Decimal guards ---


@pytest.mark.asyncio
async def test_party_column_truncation_and_voucher_currency_guards(db_env: DbEnv) -> None:
    _, sessions = db_env

    # Overlong party fields & >64-digit party_id are cleanly bounded for PostgreSQL VARCHAR.
    rec = PartyRecord(
        kind="kunde",
        party_id="9" * 70,
        name="  " + "A" * 300 + "\x00  ",
        orgnr=None,
        address_line="B" * 300,
        postal_code="NO-0150 Oslo Norway",
        city="C" * 200,
    )
    proposed = opening_import.party_to_add(rec, PartyType.KUNDE, set())
    assert proposed.party_id is None
    assert len(proposed.name) == 255
    assert "\x00" not in proposed.name
    assert proposed.address_line is not None and len(proposed.address_line) == 255
    assert proposed.postal_code is not None and len(proposed.postal_code) == 16
    assert proposed.city is not None and len(proposed.city) == 128

    # _shared never crashes on zero whole or non-finite total.
    assert _shared(Decimal("NaN"), [Decimal("10.00"), Decimal("20.00")]) == [
        Decimal("0.00"),
        Decimal("0.00"),
    ]
    assert _shared(Decimal("100.00"), [Decimal("0.00"), Decimal("0.00")]) == [
        Decimal("0.00"),
        Decimal("0.00"),
    ]

    # Malformed >3-char CurrencyCode ("EURO") is stripped before PlannedLine so PG VARCHAR(3)
    # cannot crash with StringDataRightTruncationError.
    async with sessions() as db:
        _, comp = await _seed_company(db, orgnr=ORGNR)
        fy_year = date.today().year
        entries = SaftEntries(
            balances=SaftBalances(
                audit_file_version="1.30",
                software="Test",
                software_id="Test",
                orgnr=ORGNR,
                company_name=comp.name,
                start=date(fy_year, 1, 1),
                end=date(fy_year, 12, 31),
                bank_accounts=(),
                accounts=(
                    SourceAccount("1920", "Bank", None, None, Decimal("0.00"), Decimal("100.00")),
                    SourceAccount("3000", "Salg", None, None, Decimal("0.00"), Decimal("-100.00")),
                ),
                parties=(),
                register=(),
                tax_codes={},
            ),
            transactions=(
                SourceTransaction(
                    transaction_id="1",
                    period_year=fy_year,
                    on=date(fy_year, 2, 1),
                    posted_on=date(fy_year, 2, 1),
                    description="Bad currency",
                    voucher_type=None,
                    lines=(
                        SourceLine(
                            record_id="1",
                            account_id="1920",
                            description="Bank",
                            amount=Decimal("100.00"),
                            on=date(fy_year, 2, 1),
                            party_kind=None,
                            party_id=None,
                            taxes=(),
                            currency_code="EURO",
                            currency_amount=Decimal("10.00"),
                            exchange_rate=Decimal("10.00"),
                        ),
                        SourceLine(
                            record_id="2",
                            account_id="3000",
                            description="Salg",
                            amount=Decimal("-100.00"),
                            on=date(fy_year, 2, 1),
                            party_kind=None,
                            party_id=None,
                            taxes=(),
                            currency_code="EUR",
                            currency_amount=Decimal("NaN"),
                            exchange_rate=Decimal("10.00"),
                        ),
                    ),
                ),
            ),
        )
        planned = await voucher_import.plan(
            db, company=comp, found=entries, year=fy_year, require_opening=False
        )
        assert len(planned.vouchers) == 1
        assert planned.vouchers[0].lines[0].currency_code is None
        assert planned.vouchers[0].lines[0].currency_amount is None
        assert planned.vouchers[0].lines[0].exchange_rate is None
        assert planned.vouchers[0].lines[1].currency_code == "EUR"
        assert planned.vouchers[0].lines[1].currency_amount is None


# --- 4. Stale worker races, closed-company guards & preview lock hygiene ---


@pytest.mark.asyncio
async def test_stale_workers_do_not_clobber_posted_jobs_and_closed_company_blocked(
    db_env: DbEnv, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sessions = db_env
    working = LocalWorkingStore(tmp_path / "work")
    storage = LocalDocumentStorage(tmp_path / "docs")

    async with sessions() as db:
        _, comp = await _seed_company(db, orgnr=ORGNR)
        company_id = comp.id
        posted_job = SaftImport(
            company_id=company_id,
            purpose=ImportPurpose.IMPORT.value,
            status=ImportStatus.POSTED.value,
            posted_at=utc_now(),
            step=None,
            done=1,
            total=1,
            review={"kind": "import", "postable": True, "vouchers": 1, "years": []},
            result={"kind": "import", "postable": True, "vouchers": 1, "years": []},
        )
        posted_vedlegg = SaftImport(
            company_id=company_id,
            purpose=ImportPurpose.VEDLEGG.value,
            status=ImportStatus.POSTED.value,
            posted_at=utc_now(),
            step=None,
            done=1,
            total=1,
        )
        db.add_all([posted_job, posted_vedlegg])
        await db.commit()
        posted_job_id = posted_job.id
        posted_vedlegg_id = posted_vedlegg.id

    # Stale read() / read_documents() calls on already POSTED jobs are no-ops.
    await ledger_worker.read(sessions, working, posted_job_id)
    await documents_worker.read_documents(sessions, working, posted_vedlegg_id)
    async with sessions() as db:
        refreshed_imp = await db.scalar(select(SaftImport).where(SaftImport.id == posted_job_id))
        refreshed_ved = await db.scalar(
            select(SaftImport).where(SaftImport.id == posted_vedlegg_id)
        )
        assert refreshed_imp is not None and refreshed_imp.status == ImportStatus.POSTED.value
        assert refreshed_ved is not None and refreshed_ved.status == ImportStatus.POSTED.value

    # _keep_documents skips closed companies without writing ImportedDocument rows.
    export_zip = _zip_bytes({"kvittering.pdf": b"%PDF-1.4\n%%EOF\n"})

    async def _one() -> AsyncIterator[bytes]:
        yield export_zip

    stored_exp = await working.save(_one())
    async with sessions() as db:
        closing_job = SaftImport(
            company_id=company_id,
            purpose=ImportPurpose.IMPORT.value,
            status=ImportStatus.POSTING.value,
            posted_at=utc_now(),
            step="Arkiverer",
            done=0,
            total=1,
            result={"kind": "import", "postable": True, "years": [{"software": "Fiken"}]},
            files=[
                SaftImportFile(
                    position=0,
                    filename="export.zip",
                    size=len(export_zip),
                    storage_key=stored_exp.key,
                    kind=FileKind.EXPORT.value,
                )
            ],
        )
        db.add(closing_job)
        comp_row = await db.scalar(select(Company).where(Company.id == company_id))
        assert comp_row is not None
        comp_row.closed_at = utc_now()
        await db.commit()
        closing_job_id = closing_job.id

    await ledger_worker._keep_documents(sessions, working, storage, closing_job_id)
    async with sessions() as db:
        docs = list(
            await db.scalars(
                select(ImportedDocument).where(ImportedDocument.company_id == company_id)
            )
        )
        assert docs == []

    # start_posting and start_mapping_update reject closed companies with CompanyNotFoundError.
    async with sessions() as db:
        comp_row = await db.scalar(select(Company).where(Company.id == company_id))
        assert comp_row is not None
        with pytest.raises(CompanyNotFoundError):
            await jobs.start_posting(
                db,
                company=comp_row,
                import_pk=closing_job_id,
                user_id=1,
                key_id=None,
                may_chart=True,
            )
        with pytest.raises(CompanyNotFoundError):
            await jobs.start_mapping_update(
                db, company=comp_row, import_pk=closing_job_id, raw_entries=[]
            )

    # Re-open company and verify move.apply(preview=True) inserts new dimension values without
    # calling dimensions.create_value (which acquires exclusive DimensionType FOR UPDATE).
    async with sessions() as db:
        comp_row = await db.scalar(select(Company).where(Company.id == company_id))
        assert comp_row is not None
        comp_row.closed_at = None
        dim = DimensionType(
            company_id=company_id, code="AVDELING", description="Avdeling", is_active=True
        )
        db.add(dim)
        await db.commit()

    def _forbid_create_value(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("preview=True must not call dimensions.create_value (FOR UPDATE)")

    monkeypatch.setattr(dimensions, "create_value", _forbid_create_value)

    async with sessions() as db:
        comp_row = await db.scalar(select(Company).where(Company.id == company_id))
        assert comp_row is not None
        entries = SaftEntries(
            balances=SaftBalances(
                audit_file_version="1.30",
                software="Tripletex",
                software_id="Tripletex",
                orgnr=ORGNR,
                company_name=comp_row.name,
                start=date(2025, 1, 1),
                end=date(2025, 12, 31),
                bank_accounts=(),
                accounts=(
                    SourceAccount("1920", "Bank", None, None, Decimal("0.00"), Decimal("100.00")),
                    SourceAccount("3000", "Salg", None, None, Decimal("0.00"), Decimal("-100.00")),
                ),
                parties=(),
                register=(),
                tax_codes={},
                analysis=(AnalysisRecord("A", "Avdeling", "10", "Drift"),),
            ),
            transactions=(
                SourceTransaction(
                    transaction_id="1",
                    period_year=2025,
                    on=date(2025, 2, 1),
                    posted_on=date(2025, 2, 1),
                    description="Med avdeling",
                    voucher_type=None,
                    lines=(
                        SourceLine(
                            record_id="1",
                            account_id="1920",
                            description="Bank",
                            amount=Decimal("100.00"),
                            on=date(2025, 2, 1),
                            party_kind=None,
                            party_id=None,
                            taxes=(),
                            analysis=(SourceAnalysis("A", "10", Decimal("100.00")),),
                        ),
                        SourceLine(
                            record_id="2",
                            account_id="3000",
                            description="Salg",
                            amount=Decimal("-100.00"),
                            on=date(2025, 2, 1),
                            party_kind=None,
                            party_id=None,
                            taxes=(),
                            analysis=(SourceAnalysis("A", "10", Decimal("100.00")),),
                        ),
                    ),
                ),
            ),
        )
        report = await move.apply(
            db,
            company=comp_row,
            files=[move.SourceFile(name="2025.xml", entries=entries)],
            preview=True,
        )
        assert report.postable is True
        assert any(d.value == "10" for d in report.dimensions_to_add)
        await db.rollback()


# --- 5. Post-I/O live authorization & closed-company guards on upload routes ---


def test_upload_routes_recheck_live_membership_and_closed_company_after_io(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _books(client)
    cid = company["id"]
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    working: LocalWorkingStore = app.dependency_overrides[get_working_files]()

    # Empty vedlegg upload returns 422 invalid_printout (pre-spool manual request.form).
    empty_vedlegg = write(
        client, "POST", f"/api/v1/companies/{cid}/saft/vedlegg", data={"unused": "1"}
    )
    assert empty_vedlegg.status_code == 422
    assert empty_vedlegg.json()["code"] == "invalid_printout"

    # Downgrade caller role to VIEWER during keep_saft_files -> 403 + working blobs cleaned.
    orig_keep_saft = intake.keep_saft_files

    async def _downgrade_during_saft(*args: Any, **kwargs: Any) -> list[intake.KeptFile]:
        kept = await orig_keep_saft(*args, **kwargs)
        async with sessions() as db:
            row = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert row is not None
            row.role = OrganizationRole.VIEWER
            await db.commit()
        return kept

    monkeypatch.setattr(intake, "keep_saft_files", _downgrade_during_saft)
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/innlesing",
        files=[("files", ("test.se", _minimal_sie(), "text/plain"))],
    )
    assert resp.status_code == 403, resp.text
    assert asyncio.run(working.listing()) == []

    # Restore role, then close company during keep_printouts -> 404 + working blobs cleaned.
    async def _restore_role() -> None:
        async with sessions() as db:
            row = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert row is not None
            row.role = OrganizationRole.OWNER
            await db.commit()

    asyncio.run(_restore_role())

    orig_keep_printouts = intake.keep_printouts

    async def _close_during_printout(*args: Any, **kwargs: Any) -> list[intake.KeptFile]:
        kept = await orig_keep_printouts(*args, **kwargs)
        async with sessions() as db:
            comp_row = await db.scalar(select(Company).where(Company.id == cid))
            assert comp_row is not None
            comp_row.closed_at = utc_now()
            await db.commit()
        return kept

    monkeypatch.setattr(intake, "keep_printouts", _close_during_printout)
    pdf_bytes = pages_pdf(
        [
            cover("1", 2025, [("2025-01-10", "Test", "1920", "100.00")], orgnr=company["orgnr"]),
            ["Vedlegg"],
        ]
    )
    resp_v = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/vedlegg",
        files=[("files", ("printout.pdf", pdf_bytes, "application/pdf"))],
    )
    assert resp_v.status_code == 404, resp_v.text
    assert asyncio.run(working.listing()) == []
