"""Pass 1 audit regression tests for SAF-T import jobs, format parsers, detection, and intake."""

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
from myntos.domain.bilag.models import Attachment
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID
from myntos.domain.ledger.models import Company, Journal, PartyType, Transaction
from myntos.saft import detect, documents, intake, printout, service
from myntos.saft.detect.archives import _sniff_saft_header
from myntos.saft.errors import InvalidPrintoutError, InvalidSaftFileError
from myntos.saft.formats import (
    common,
    gbat10,
    journal_tabular,
    regnskap_dump,
    regnskap_dump_restore,
    sie4,
    tripletex_csv,
    vat,
)
from myntos.saft.jobs import documents_worker, ledger_worker, reviews, state
from myntos.saft.models import FileKind, ImportPurpose, ImportStatus, SaftImport, SaftImportFile
from myntos.saft.move import setup as move_setup
from myntos.saft.reader import (
    SaftBalances,
    SaftEntries,
    SourceAccount,
    SourceLine,
    SourceTax,
    SourceTransaction,
)
from myntos.saft.voucher_import import vat as voucher_vat
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.working import LocalWorkingStore
from tests.conftest import write
from tests.test_arsoppgjor_api import _books
from tests.test_saft_vedlegg import cover, pages_pdf
from tests.test_sec_domain_saft_wave14 import _seed_company, _zip_bytes

ORGNR = "910000004"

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


# --- 1. regnskap_dump JSON recursion, NaN/Infinity, non-list, sub-ore, control chars ---


def test_regnskap_dump_rejects_deep_json_infinity_non_list_and_sub_ore() -> None:
    # Deeply nested JSON must never trigger unhandled RecursionError.
    deep_json = ("[" * 3000) + ("]" * 3000)
    deep_zip = _zip_bytes({"manifest.json": deep_json, "data/bilag.json": "[]"})
    with zipfile.ZipFile(io.BytesIO(deep_zip)) as zf:
        assert regnskap_dump.inspect_regnskap_dump_zip(zf) is None

    # JSON Infinity/NaN constants must be rejected cleanly (never OverflowError).
    inf_manifest = (
        '{"format":"regnskap-dump","format_version":"1.0","source_program":"kronel",'
        f'"company":{{"name":"Test AS","orgnr":"{ORGNR}"}},"fiscal_years":[2025],'
        '"counts":{"vouchers":Infinity}}'
    )
    inf_zip = _zip_bytes({"manifest.json": inf_manifest, "data/bilag.json": "[]"})
    with zipfile.ZipFile(io.BytesIO(inf_zip)) as zf:
        assert regnskap_dump.inspect_regnskap_dump_zip(zf) is None

    assert regnskap_dump._safe_int(float("inf"), 7) == 7
    assert regnskap_dump._safe_int(float("-inf"), 7) == 7
    assert regnskap_dump._safe_int(float("nan"), 7) == 7
    assert regnskap_dump._safe_int("+-2025", 7) == 7
    assert regnskap_dump._safe_int("²⁰²⁵", 7) == 7

    # Non-list voucher "lines" raises InvalidSaftFileError instead of TypeError.
    bad_lines_zip = _zip_bytes(
        {
            "manifest.json": json.dumps(_valid_manifest()),
            "data/bilag.json": json.dumps(
                [
                    {
                        "voucher_key": "2025-1",
                        "fiscal_year": 2025,
                        "posting_date": "2025-02-01",
                        "journal_code": "DIV",
                        "lines": 123,
                    }
                ]
            ),
        }
    )
    with pytest.raises(InvalidSaftFileError):
        regnskap_dump.parse_regnskap_dump_zip(
            bad_lines_zip, company_orgnr=ORGNR, company_name="Test AS"
        )

    # Sub-ore amount raises InvalidSaftFileError instead of leaking into ledger posting.
    sub_ore_zip = _zip_bytes(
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
                            {"account_number": "1920", "debit": "100.005", "credit": "0.00"},
                            {"account_number": "3000", "debit": "0.00", "credit": "100.005"},
                        ],
                    }
                ]
            ),
        }
    )
    with pytest.raises(InvalidSaftFileError):
        regnskap_dump.parse_regnskap_dump_zip(
            sub_ore_zip, company_orgnr=ORGNR, company_name="Test AS"
        )

    # Non-list dimensions and attachments are safely ignored, and control-char paths rejected.
    assert regnskap_dump._norm_member(".\x00./data/bilag.json") is None
    bad_nested_zip = _zip_bytes(
        {
            "manifest.json": json.dumps(_valid_manifest()),
            "data/bilag.json": json.dumps(
                [
                    {
                        "voucher_key": "2025-1",
                        "fiscal_year": 2025,
                        "posting_date": "2025-02-01",
                        "journal_code": "DIV",
                        "attachments": 42,
                        "lines": [
                            {
                                "account_number": "1920",
                                "debit": "100.00",
                                "credit": "0.00",
                                "dimensions": True,
                            },
                            {"account_number": "3000", "debit": "0.00", "credit": "100.00"},
                        ],
                    }
                ]
            ),
        }
    )
    parsed = regnskap_dump.parse_regnskap_dump_zip(
        bad_nested_zip, company_orgnr=ORGNR, company_name="Test AS"
    )
    assert len(parsed) == 1
    assert len(parsed[0].transactions) == 1
    with zipfile.ZipFile(io.BytesIO(bad_nested_zip)) as zf:
        manifest = regnskap_dump.inspect_regnskap_dump_zip(zf)
        assert manifest is not None
        att_map, _, _ = regnskap_dump_restore._collect_voucher_attachment_targets(
            zf, regnskap_dump._index_members(zf), manifest
        )
        assert att_map == {}


# --- 2. Unicode superscript .isdigit(), huge-digit int(), and +- sign hardening ---


def test_unicode_superscript_and_huge_digit_inputs_never_crash() -> None:
    for bad_year in ("+-2025", "²⁰²⁵", "9" * 5000):
        with pytest.raises(InvalidSaftFileError):
            regnskap_dump._parse_valid_year(bad_year)

    # inspect_regnskap_dump_zip ignores non-ASCII/oversized year strings cleanly.
    weird_manifest = _valid_manifest(fiscal_years=["²⁰²⁵", "9" * 5000, "2025"])
    weird_zip = _zip_bytes({"manifest.json": json.dumps(weird_manifest), "data/bilag.json": "[]"})
    with zipfile.ZipFile(io.BytesIO(weird_zip)) as zf:
        meta = regnskap_dump.inspect_regnskap_dump_zip(zf)
    assert meta is not None
    assert meta.fiscal_years == (2025,)

    # SAF-T header sniffer handles Unicode superscript PeriodStartYear cleanly.
    xml_bytes = (
        b"<AuditFile><Header><SelectionCriteria>"
        b"<PeriodStartYear>\xc2\xb2\xc2\xb0\xc2\xb2\xe2\x81\xb5</PeriodStartYear>"
        b"</SelectionCriteria></Header></AuditFile>"
    )
    assert _sniff_saft_header(io.BytesIO(xml_bytes)).year is None

    # GBAT10 parser & sniffer handle Unicode superscript year cleanly.
    gbat_raw = (
        "GBAT10;1;20250301;DIV;3;²⁰²⁵;1920;0;100,00;;;;;;;;;;;;Test\n"
        "GBAT10;1;20250301;DIV;3;²⁰²⁵;3000;0;-100,00;;;;;;;;;;;;Test\n"
    ).encode()
    assert gbat10.sniff_gbat10_years(gbat_raw) == [2025]
    gbat_entries = gbat10.parse_gbat10(gbat_raw, company_orgnr=ORGNR, company_name="Test AS")
    assert len(gbat_entries) == 1
    assert gbat_entries[0].balances.start == date(2025, 1, 1)

    # Tabular journal handles Unicode superscript Bilagsår cleanly.
    journal_raw = (
        "Dato;Bilagsår;Bilagsnr;Konto;Debet;Kredit;Beskrivelse\n"
        "2025-03-01;²⁰²⁵;1;1920;100,00;0,00;Test\n"
        "2025-03-01;²⁰²⁵;1;3000;0,00;100,00;Test\n"
    ).encode()
    journal_entries = journal_tabular.parse_tabular_journal(
        journal_raw, company_orgnr=ORGNR, company_name="Test AS"
    )
    assert len(journal_entries) == 1
    assert journal_entries[0].balances.start == date(2025, 1, 1)

    # Tripletex CSV handles Unicode superscript Bilagsår AND cross-joins normalized dates.
    konto_csv = (
        "Bilagsår;Bilagsnummer;Dato;Kontonummer;Kontonavn;Beløp;Mva-beløp;Beskrivelse\n"
        "²⁰²⁵;10;01.03.2025;1920;Bank;125,00;0,00;Salg\n"
        "²⁰²⁵;10;01.03.2025;3000;Salg;-100,00;-25,00;Salg\n"
        "²⁰²⁵;10;01.03.2025;2700;Utgående mva;-25,00;0,00;Salg\n"
    ).encode()
    bilag_csv = (
        "Bilagsår;Bilagsnummer;Dato;Kontonummer;Kontonavn;Beløp;Mva-kode;Mva Navn;Beskrivelse\n"
        "²⁰²⁵;10;2025-03-01;3000;Salg;-100,00;3;Utgående mva 25%;Salg\n"
    ).encode()
    ttx_entries = tripletex_csv.parse_tripletex_dump(
        [("Kontospesifikasjon - (Mars 2025).csv", konto_csv), ("Bilagsoversikt.csv", bilag_csv)],
        company_orgnr=ORGNR,
        company_name="Test AS",
    )
    assert len(ttx_entries) == 1
    tx = ttx_entries[0].transactions[0]
    assert tx.period_year == 2025
    sale_line = next(ln for ln in tx.lines if ln.account_id == "3000")
    assert sale_line.taxes and sale_line.taxes[0].code == "3"

    # Non-ASCII digits rejected in clean_orgnr, SIE4, voucher VAT normalization, and service.
    assert common.clean_orgnr("٩١٠٠٠٠٠٠٤") is None
    assert sie4.sniff_sie4_metadata('#FLAGGA 0\n#ORGNR "٩١٠٠٠٠٠٠٤"\n'.encode())["orgnr"] is None
    assert voucher_vat.normalize_standard_tax_code("²²") == "²²"
    assert voucher_vat.normalize_standard_tax_code("9" * 5000) == "9" * 5000
    assert service._is_party_subledger_account(PartyType.KUNDE, "²²²²") is False
    assert service._is_party_subledger_account(PartyType.LEVERANDOR, "²²²²") is False


# --- 3. Huge-exponent Decimal / InvalidOperation & Numeric(18, 8) FX guards ---


def test_huge_decimal_vat_and_fx_rates_never_raise_invalid_operation() -> None:
    # Extreme VAT percentage in vat_as_kept (ordinary & deductible reverse charge).
    huge_tax = SourceTax(
        code="3",
        percentage=Decimal("999999999999999"),
        base=Decimal("0.00"),
        debit_tax=Decimal("25.00"),
        credit_tax=Decimal("0.00"),
    )
    line = SourceLine(
        record_id="1",
        account_id="3000",
        description="Test",
        amount=Decimal("-999999999999999.00"),
        on=date(2025, 3, 1),
        party_kind=None,
        party_id=None,
        taxes=(huge_tax,),
    )
    assert voucher_vat.vat_as_kept(line, {}) == line

    rc_tax = SourceTax(
        code="86",
        percentage=Decimal("999999999999999"),
        base=Decimal("999999999999999.00"),
        debit_tax=Decimal("0.00"),
        credit_tax=Decimal("0.00"),
    )
    rc_line = SourceLine(
        record_id="2",
        account_id="6800",
        description="Tjeneste utland",
        amount=Decimal("999999999999999.00"),
        on=date(2025, 3, 1),
        party_kind=None,
        party_id=None,
        taxes=(rc_tax,),
    )
    assert voucher_vat.vat_as_kept(rc_line, {}) == rc_line

    # move.setup.record_observed_rates skips out-of-range/non-finite percentages.
    entries = SaftEntries(
        balances=SaftBalances(
            audit_file_version="1.30",
            software="Test",
            software_id="Test",
            orgnr=ORGNR,
            company_name="Test AS",
            start=date(2025, 1, 1),
            end=date(2025, 12, 31),
            bank_accounts=(),
            accounts=(SourceAccount("3000", "Salg", None, None, Decimal("0.00"), Decimal("0.00")),),
            parties=(),
            register=(),
            tax_codes={},
        ),
        transactions=(
            SourceTransaction(
                transaction_id="1",
                period_year=2025,
                on=date(2025, 3, 1),
                posted_on=date(2025, 3, 1),
                description="Test",
                voucher_type=None,
                lines=(line,),
            ),
        ),
    )
    observed: dict[str, set[Decimal]] = {}
    move_setup.record_observed_rates(entries, observed)
    assert observed == {}

    # infer_vat_code_from_rate short-circuits huge ratios cleanly.
    assert (
        vat.infer_vat_code_from_rate(
            account_number="3000",
            amount=Decimal("0.01"),
            vat_amount=Decimal("9999999999999999"),
        )
        is None
    )

    # Overflowing FX ratio (> 10^10) becomes None instead of overflowing Numeric(18, 8).
    fx_csv = (
        "Dato;Bilagsnr;Konto;Beløp;Valuta;Beløp valuta;Beskrivelse\n"
        "2025-03-01;1;1920;100000000000,00;USD;0,01;FX test\n"
        "2025-03-01;1;3000;-100000000000,00;USD;-0,01;FX test\n"
    ).encode()
    fx_entries = journal_tabular.parse_tabular_journal(
        fx_csv, company_orgnr=ORGNR, company_name="Test AS"
    )
    assert all(ln.exchange_rate is None for ln in fx_entries[0].transactions[0].lines)

    # Unknown XML root tag name reflection is truncated in detect summary.
    long_tag = "A" * 500
    detected = detect.detect_file(
        "huge.xml",
        io.BytesIO(f"<{long_tag}/>".encode()),
        company_orgnr=ORGNR,
    )
    assert detected.export_type == "unsupported"
    assert ("A" * 81) not in detected.summary


# --- 4. Intake cancellation cleanup, cumulative printout cap, empty file, loose CSV bundle ---


@pytest.mark.asyncio
async def test_intake_cleans_up_on_cancellation_and_enforces_printout_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalWorkingStore(tmp_path)
    pdf_a = pages_pdf(
        [cover("1", 2025, [("2025-01-10", "Test A", "1920", "100.00")], orgnr=ORGNR), ["Vedlegg A"]]
    )
    pdf_b = pages_pdf(
        [cover("2", 2025, [("2025-01-11", "Test B", "1920", "200.00")], orgnr=ORGNR), ["Vedlegg B"]]
    )

    # 1) Cumulative printout size cap rejects multi-file upload exceeding MAX_UPLOAD_BYTES.
    monkeypatch.setattr(printout, "MAX_UPLOAD_BYTES", len(pdf_a) + len(pdf_b) - 1)
    with pytest.raises(InvalidPrintoutError, match="større enn"):
        await intake.keep_printouts(
            store,
            [
                UploadFile(file=io.BytesIO(pdf_a), filename="a.pdf", size=len(pdf_a)),
                UploadFile(file=io.BytesIO(pdf_b), filename="b.pdf", size=len(pdf_b)),
            ],
        )
    assert await store.listing() == []

    # 2) CancelledError (BaseException) during second save deletes first stored blob immediately.
    monkeypatch.setattr(printout, "MAX_UPLOAD_BYTES", 10 * 1024 * 1024)
    orig_save = store.save
    calls = 0

    async def _cancel_on_second(pieces: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise asyncio.CancelledError
        return await orig_save(pieces)

    monkeypatch.setattr(store, "save", _cancel_on_second)
    with pytest.raises(asyncio.CancelledError):
        await intake.keep_printouts(
            store,
            [
                UploadFile(file=io.BytesIO(pdf_a), filename="a.pdf", size=len(pdf_a)),
                UploadFile(file=io.BytesIO(pdf_b), filename="b.pdf", size=len(pdf_b)),
            ],
        )
    assert await store.listing() == []


@pytest.mark.asyncio
async def test_intake_rejects_empty_explicit_format_and_bundles_loose_tripletex_safely(
    tmp_path: Path,
) -> None:
    store = LocalWorkingStore(tmp_path)

    # Empty file with size=None and explicit format override is refused upfront.
    with pytest.raises(InvalidSaftFileError, match="er tom"):
        await intake.keep_saft_files(
            store,
            ImportPurpose.IMPORT,
            [UploadFile(file=io.BytesIO(b""), filename="empty.se", size=None)],
            format_override="sie4",
        )
    assert await store.listing() == []

    # Loose Tripletex CSVs with Windows backslash paths, duplicate names, and non-.csv suffix
    # all survive bundling and parse cleanly through parse_tripletex_zip.
    konto_bytes = (
        "Bilagsår;Bilagsnummer;Dato;Kontonummer;Kontonavn;Beløp;Beskrivelse\n"
        "2025;1;2025-01-10;1920;Bank;500,00;Test\n"
        "2025;1;2025-01-10;3000;Salg;-500,00;Test\n"
    ).encode()
    saldo_bytes = (
        "Kontonummer;Kontonavn;Inngående saldo;Endring;Utgående saldo\n"
        "1920;Bank;1000,00;500,00;1500,00\n"
        "2000;Aksjekapital;-1000,00;0,00;-1000,00\n"
    ).encode()
    kept = await intake.keep_saft_files(
        store,
        ImportPurpose.IMPORT,
        [
            UploadFile(
                file=io.BytesIO(konto_bytes),
                filename=r"C:\eksport\Kontospesifikasjon.txt",
                size=len(konto_bytes),
            ),
            UploadFile(
                file=io.BytesIO(saldo_bytes),
                filename=r"C:\eksport\Saldobalanse.csv",
                size=len(saldo_bytes),
            ),
        ],
        format_override="auto",
    )
    assert len(kept) == 1
    assert kept[0].filename == "tripletex-csv-eksport.zip"
    import gzip

    with store.open(kept[0].key) as fh, gzip.GzipFile(fileobj=fh) as gz:
        raw_payload = gz.read()
    _, _, zip_bytes = raw_payload.partition(b"\n")
    parsed_ttx = tripletex_csv.parse_tripletex_zip(
        zip_bytes, company_orgnr=ORGNR, company_name="Test AS"
    )
    assert len(parsed_ttx) == 1
    assert len(parsed_ttx[0].transactions) == 1
    acct_1920 = next(a for a in parsed_ttx[0].balances.accounts if a.account_id == "1920")
    assert acct_1920.opening == Decimal("1000.00")


# --- 5. Background job locking, idempotency, closed-company wall & upload quota ---


@pytest.mark.asyncio
async def test_closed_company_blocked_and_workers_idempotent(
    db_env: DbEnv, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sessions = db_env
    storage = LocalDocumentStorage(tmp_path / "docs")
    working = LocalWorkingStore(tmp_path / "work")

    sie_bytes = (
        b'#FLAGGA 0\n#SIETYP 4\n#KONTO 1920 "Bank"\n#KONTO 3000 "Salg"\n'
        b'#VER A 1 20250110 "Test"\n{\n#TRANS 1920 {} 100.00\n#TRANS 3000 {} -100.00\n}\n'
    )
    kept_sie = await intake.keep_saft_files(
        working,
        ImportPurpose.IMPORT,
        [UploadFile(file=io.BytesIO(sie_bytes), filename="2025.se", size=len(sie_bytes))],
        format_override="sie4",
    )

    async with sessions() as db:
        _, comp = await _seed_company(db, orgnr=ORGNR)
        company_id = comp.id
        job = SaftImport(
            company_id=company_id,
            purpose=ImportPurpose.IMPORT.value,
            status=ImportStatus.POSTING.value,
            posted_at=utc_now(),
            step="Fører",
            done=0,
            total=1,
            review={"kind": "import", "postable": True, "vouchers": 0, "years": []},
            files=[
                SaftImportFile(
                    position=0,
                    filename="2025.se",
                    size=kept_sie[0].size,
                    storage_key=kept_sie[0].key,
                    kind=FileKind.READ.value,
                )
            ],
        )
        db.add(job)
        await db.commit()
        job_id = job.id

    # Closed company is refused by state._company and regnskap_dump_restore.
    async with sessions() as db:
        comp_row = await db.scalar(select(Company).where(Company.id == company_id))
        assert comp_row is not None
        comp_row.closed_at = utc_now()
        await db.commit()

    async with sessions() as db:
        job_row = await db.scalar(select(SaftImport).where(SaftImport.id == job_id))
        assert job_row is not None
        with pytest.raises(state.ImportNotFoundError):
            await state._company(db, job_row)

    dump_zip = _zip_bytes({"manifest.json": json.dumps(_valid_manifest()), "data/bilag.json": "[]"})

    async def _one_chunk() -> AsyncIterator[bytes]:
        yield dump_zip

    stored_dump = await working.save(_one_chunk())

    async def _noop_progress(_done: int, _total: int) -> None:
        return None

    with pytest.raises(InvalidSaftFileError, match="finner ikke selskapet"):
        await regnskap_dump_restore.restore_dump_artifacts(
            sessions,
            storage,
            working,
            key=stored_dump.key,
            file_name="dump.zip",
            company_id=company_id,
            import_pk=job_id,
            software="Kronel",
            user_id=None,
            progress=_noop_progress,
        )

    # Re-open company: _post_books sees posted_at is already set under lock and returns True
    # without calling move.apply a second time.
    async with sessions() as db:
        comp_row = await db.scalar(select(Company).where(Company.id == company_id))
        assert comp_row is not None
        comp_row.closed_at = None
        await db.commit()

    assert await ledger_worker._post_books(sessions, working, job_row) is True

    # If status flipped out of POSTING (e.g. READY/discarded), _post_books returns False.
    async with sessions() as db:
        refreshed_job = await db.scalar(select(SaftImport).where(SaftImport.id == job_id))
        assert refreshed_job is not None
        refreshed_job.status = ImportStatus.READY.value
        refreshed_job.posted_at = None
        await db.commit()
    assert await ledger_worker._post_books(sessions, working, job_row) is False

    # documents_worker Phase 3: if job leaves POSTING before Phase 3 commits, pre-uploaded
    # blobs are deleted from storage and zero Attachment rows are created.
    pdf_bytes = pages_pdf(
        [
            cover("42", 2025, [("2025-01-10", "Test", "1920", "100.00")], orgnr=ORGNR),
            ["Kvittering"],
        ]
    )
    parsed_pdf = printout.read(pdf_bytes, name="bilag.pdf")
    kept_pdf = await intake.keep_printouts(
        working, [UploadFile(file=io.BytesIO(pdf_bytes), filename="bilag.pdf", size=len(pdf_bytes))]
    )
    async with sessions() as db:
        journal = Journal(
            company_id=company_id,
            journal_id=IMPORT_JOURNAL_ID,
            description="Import",
            journal_type="import",
        )
        db.add(journal)
        await db.flush()
        tx = Transaction(
            journal_id=journal.id,
            transaction_id="2025-42",
            financial_year=2025,
            period=1,
            transaction_date=date(2025, 1, 10),
            gl_posting_date=date(2025, 1, 10),
            description="Import test",
            voucher_type="importert",
            source_document_id="Tripletex bilag 42-2025",
            posted_at=utc_now(),
        )
        db.add(tx)
        await db.flush()
        plan_obj = await documents.plan(db, company=comp, printouts=[("bilag.pdf", parsed_pdf)])
        doc_job = SaftImport(
            company_id=company_id,
            purpose=ImportPurpose.VEDLEGG.value,
            status=ImportStatus.POSTING.value,
            step="Arkiverer",
            done=0,
            total=1,
            review=reviews.documents_review(plan_obj),
            files=[
                SaftImportFile(
                    position=0,
                    filename="bilag.pdf",
                    size=kept_pdf[0].size,
                    storage_key=kept_pdf[0].key,
                    kind=FileKind.READ.value,
                )
            ],
        )
        db.add(doc_job)
        await db.commit()
        doc_job_id = doc_job.id

    orig_prepare = documents.prepare_attachments

    async def _flip_status_after_prepare(*args: Any, **kwargs: Any) -> Any:
        prepared = await orig_prepare(*args, **kwargs)
        async with sessions() as db:
            row = await db.scalar(select(SaftImport).where(SaftImport.id == doc_job_id))
            assert row is not None
            row.status = ImportStatus.POSTED.value
            row.posted_at = utc_now()
            await db.commit()
        return prepared

    monkeypatch.setattr(documents, "prepare_attachments", _flip_status_after_prepare)
    monkeypatch.setattr(documents_worker, "_may", lambda *_a, **_kw: asyncio.sleep(0, result=True))
    await documents_worker.post_documents(sessions, working, doc_job_id, storage)

    async with sessions() as db:
        atts = list(await db.scalars(select(Attachment).where(Attachment.company_id == company_id)))
        assert atts == []
    assert [p for p in (tmp_path / "docs").rglob("*") if p.is_file()] == []


def test_saft_upload_commit_job_rechecks_active_quota_atomically(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Concurrent uploads racing past pre-spool check are stopped atomically inside _commit_job."""
    company = _books(client)
    cid = company["id"]
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    working: LocalWorkingStore = app.dependency_overrides[get_working_files]()

    orig_keep = intake.keep_saft_files
    seeded_during_upload = False

    async def _seed_ten_during_upload(*args: Any, **kwargs: Any) -> list[intake.KeptFile]:
        nonlocal seeded_during_upload
        kept = await orig_keep(*args, **kwargs)
        if not seeded_during_upload:
            seeded_during_upload = True
            async with sessions() as db:
                for _ in range(10):
                    db.add(
                        SaftImport(
                            company_id=cid,
                            purpose=ImportPurpose.IMPORT.value,
                            status=ImportStatus.READY.value,
                            step=None,
                            done=1,
                            total=1,
                        )
                    )
                await db.commit()
        return kept

    monkeypatch.setattr(intake, "keep_saft_files", _seed_ten_during_upload)

    sie_bytes = (
        b'#FLAGGA 0\n#SIETYP 4\n#KONTO 1920 "Bank"\n#KONTO 3000 "Salg"\n'
        b'#VER A 1 20250110 "Test"\n{\n#TRANS 1920 {} 100.00\n#TRANS 3000 {} -100.00\n}\n'
    )
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/innlesing",
        files=[("files", ("test.se", sie_bytes, "text/plain"))],
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "invalid_saft_file"
    assert "10 aktive" in resp.json()["detail"]

    # Same atomic quota check on POST /saft/vedlegg + working blobs cleaned up on refusal.
    orig_keep_printouts = intake.keep_printouts
    seeded_vedlegg = False

    async def _seed_ten_vedlegg(*args: Any, **kwargs: Any) -> list[intake.KeptFile]:
        nonlocal seeded_vedlegg
        kept = await orig_keep_printouts(*args, **kwargs)
        if not seeded_vedlegg:
            seeded_vedlegg = True
            async with sessions() as db:
                for _ in range(10):
                    db.add(
                        SaftImport(
                            company_id=cid,
                            purpose=ImportPurpose.VEDLEGG.value,
                            status=ImportStatus.READY.value,
                            step=None,
                            done=1,
                            total=1,
                        )
                    )
                await db.commit()
        return kept

    monkeypatch.setattr(intake, "keep_printouts", _seed_ten_vedlegg)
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
    assert resp_v.status_code == 422, resp_v.text
    assert resp_v.json()["code"] == "invalid_printout"
    assert "10 aktive" in resp_v.json()["detail"]
    assert asyncio.run(working.listing()) == []
    assert len(state._running) == 0
