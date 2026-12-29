"""Wave 14 behavioral regression suite for all 15 ``myntos.saft`` audit findings.

Covers findings #6, #7, #49, #50, #51, #52, #53, #54, #60, #61, #69, #81,
#138, #139, and #159 from fresh-audit-13 with direct behavioral assertions.
"""

from __future__ import annotations

import ast
import asyncio
import concurrent.futures
import contextlib
import csv
import gzip
import hashlib
import io
import json
import tempfile
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pypdf
import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import UploadFile
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from myntos.core.clock import utc_now
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.arsoppgjor import opening as opening_service
from myntos.domain.bilag.models import Attachment, VoucherExplanation
from myntos.domain.identity.models import Organization, User
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID
from myntos.domain.ledger.lookups import MAX_EXPLANATION
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.produkter.models import Product
from myntos.saft import (
    compare,
    documents,
    dump_export,
    export,
    intake,
    mapping,
    move,
    opening_import,
    printout,
    reader,
    repatriation,
    xlsx_export,
    xlsx_reader,
)
from myntos.saft.errors import (
    InvalidAccountMappingError,
    InvalidPrintoutError,
    InvalidSaftFileError,
    SaftWrongYearError,
)
from myntos.saft.formats import (
    common as fmt_common,
)
from myntos.saft.formats import (
    gbat10,
    journal_tabular,
    regnskap_dump,
    regnskap_dump_restore,
    tripletex_csv,
)
from myntos.saft.jobs import documents_worker, ledger_worker, lifecycle, reviews, state
from myntos.saft.mapping import AccountMappingChoice
from myntos.saft.models import FileKind, ImportPurpose, ImportStatus, SaftImport, SaftImportFile
from myntos.saft.move import runner as move_runner
from myntos.saft.move.types import SourceFile
from myntos.saft.reader import (
    SaftBalances,
    SaftEntries,
    SourceAccount,
    SourceLine,
    SourceTax,
    SourceTransaction,
)
from myntos.saft.voucher_import import planner as voucher_planner
from myntos.saft.voucher_import import poster as voucher_poster
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.working import LocalWorkingStore
from tests.test_cashflow_api import ORGNR, PDF_BYTES
from tests.test_xlsx_reader import make_xlsx

THIS_YEAR = date.today().year
ZERO = Decimal("0.00")
type DbEnv = tuple[AsyncEngine, async_sessionmaker[AsyncSession]]


@pytest_asyncio.fixture
async def db_env(database_url: str) -> AsyncIterator[DbEnv]:
    """Isolated per-test async SQLite engine with FK + savepoint rollback support."""
    engine = create_async_engine(database_url, poolclass=NullPool)
    install_sqlite_savepoint_support(engine)

    @sa.event.listens_for(engine.sync_engine, "connect")
    def _fk(dbapi_conn: Any, _rec: Any) -> None:
        cur = dbapi_conn.cursor()
        for pragma in (
            "PRAGMA foreign_keys=ON",
            "PRAGMA journal_mode=WAL",
            "PRAGMA busy_timeout=5000",
        ):
            cur.execute(pragma)
        cur.close()

    try:
        yield engine, async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


def _real_pdf_bytes() -> bytes:
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


async def _chunks(data: bytes) -> Any:
    yield data


def _sline(
    rec: str, acct: str, desc: str, amt: str, on: date, taxes: tuple[SourceTax, ...] = ()
) -> SourceLine:
    return SourceLine(rec, acct, desc, Decimal(amt), on, None, None, taxes)


def _eline(
    rec: str, acct: str, desc: str, debit: str = "0.00", credit: str = "0.00"
) -> export.Line:
    return export.Line(rec, acct, desc, Decimal(debit), Decimal(credit))


def _saft_xml(
    year: int = THIS_YEAR,
    *,
    company_name: str = "Wave14 Test AS",
    accounts_xml: str = "",
    tx_xml: str = "",
) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<AuditFile xmlns="urn:StandardAuditFile-Taxation-Financial:NO">'
        "<Header><AuditFileVersion>1.30</AuditFileVersion>"
        "<SoftwareCompanyName>TestProg</SoftwareCompanyName>"
        f"<Company><RegistrationNumber>{ORGNR}</RegistrationNumber>"
        f"<Name>{company_name}</Name></Company>"
        f"<SelectionCriteria><SelectionStartDate>{year}-01-01</SelectionStartDate>"
        f"<SelectionEndDate>{year}-12-31</SelectionEndDate></SelectionCriteria></Header>"
        f"<MasterFiles>{accounts_xml}</MasterFiles>"
        f"<GeneralLedgerEntries>{tx_xml}</GeneralLedgerEntries></AuditFile>"
    ).encode()


async def _post_ib(
    db: Any, comp: Company, uid: int, rows: list[tuple[str, str, str, str | None]]
) -> None:
    lines = [
        opening_service.OpeningLineInput(a, debit=Decimal(d), credit=Decimal(c), description=desc)
        for a, d, c, desc in rows
    ]
    await opening_service.post_opening(db, company=comp, lines=lines, created_by_user_id=uid)


@contextlib.contextmanager
def _spy_storage(storage: LocalDocumentStorage, *, cancel_after: int | None = None) -> Any:
    saved: list[str] = []
    deleted: list[str] = []
    orig_save, orig_delete = storage.save, storage.delete

    async def _save(**kwargs: Any) -> str:
        if cancel_after is not None and len(saved) >= cancel_after:
            raise asyncio.CancelledError
        k = await orig_save(**kwargs)
        saved.append(k)
        return k

    async def _delete(key: str) -> None:
        deleted.append(key)
        await orig_delete(key)

    storage.save = _save  # type: ignore[method-assign]
    storage.delete = _delete  # type: ignore[method-assign]
    try:
        yield saved, deleted
    finally:
        storage.save, storage.delete = orig_save, orig_delete  # type: ignore[method-assign]


def _vpair(d_acc: str, c_acc: str, amt: str) -> list[dict[str, Any]]:
    return [
        {"account_number": d_acc, "debit": amt, "credit": "0.00"},
        {"account_number": c_acc, "debit": "0.00", "credit": amt},
    ]


def _simple_bal(accounts: tuple[SourceAccount, ...], *, software: str = "Test") -> SaftBalances:
    return SaftBalances(
        "1.30",
        software,
        ORGNR,
        "Wave14 Test AS",
        date(THIS_YEAR, 1, 1),
        date(THIS_YEAR, 12, 31),
        (),
        accounts,
        (),
        (),
        {},
    )


def _dump_v(
    key: str, fy: int, on: str, lines: list[dict[str, Any]], **extra: Any
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "voucher_key": key,
        "fiscal_year": fy,
        "journal_code": extra.pop("jcode", "MANUELT"),
        "voucher_date": on,
        "posting_date": on,
        "description": extra.pop("desc", "Bilag"),
        "lines": lines,
    }
    if "expl" in extra:
        out["explanation"] = extra["expl"]
    if "atts" in extra:
        out["attachments"] = extra["atts"]
    return out


def _zip_bytes(files: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, payload in files.items():
            zf.writestr(path, payload.encode() if isinstance(payload, str) else payload)
    return buf.getvalue()


def _stx(tid: str, on: date, desc: str, lines: tuple[SourceLine, ...]) -> SourceTransaction:
    return SourceTransaction(tid, on.year, on, on, desc, None, lines)


def _make_dump_zip(
    *,
    manifest_overrides: dict[str, Any] | None = None,
    vouchers: list[dict[str, Any]] | None = None,
    products: list[dict[str, Any]] | None = None,
    company_data: dict[str, Any] | None = None,
    extra_files: dict[str, bytes] | None = None,
) -> bytes:
    co = company_data or {"name": "Test AS", "orgnr": ORGNR, "org_form": "AS"}
    manifest: dict[str, Any] = {
        "format": "regnskap-dump",
        "format_version": "1.0",
        "source_program": "kronel",
        "source_program_name": "Kronel",
        "company": co,
        "fiscal_years": [THIS_YEAR],
        "counts": {
            "vouchers": len(vouchers or []),
            "attachments": 0,
            "sales_invoices": 0,
            "products": len(products or []),
        },
        "warnings": [],
        "files": {},
        **(manifest_overrides or {}),
    }
    return _zip_bytes(
        {
            "manifest.json": json.dumps(manifest),
            "data/selskap.json": json.dumps(co),
            "data/kontoplan.json": b"[]",
            "data/dimensjoner.json": b"[]",
            "data/parter.json": b"[]",
            "data/produkter.json": json.dumps(products or []),
            "data/bilag.json": json.dumps(vouchers or []),
            "data/fakturaer.json": b"[]",
            **(extra_files or {}),
        }
    )


def _raw_xlsx_zip(wb_xml: str, rels_xml: str, sheet_xml: str) -> bytes:
    return _zip_bytes(
        {
            "xl/workbook.xml": wb_xml,
            "xl/_rels/workbook.xml.rels": rels_xml,
            "xl/worksheets/sheet1.xml": sheet_xml,
        }
    )


async def _acct(db: Any, company_id: int, number: str) -> Account:
    row: Account | None = await db.scalar(
        select(Account).where(Account.company_id == company_id, Account.account_number == number)
    )
    assert row is not None
    return row


async def _co(db: Any, company_id: int) -> Company:
    row: Company | None = await db.scalar(select(Company).where(Company.id == company_id))
    assert row is not None
    return row


async def _mk_job(
    db: Any, comp: Company, purpose: ImportPurpose, key: str, size: int, uid: int
) -> SaftImport:
    return await lifecycle.create(
        db,
        company=comp,
        purpose=purpose,
        files=[intake.KeptFile("saft.xml", key, size)],
        til=None,
        user_id=uid,
        key_id=None,
    )


def _make_tx(
    journal_id: int,
    tx_id: str,
    fy: int,
    on: date,
    desc: str,
    lines: list[tuple[Account, str, str, Party | None]],
    *,
    doc_id: str | None = None,
) -> Transaction:
    tx = Transaction(
        journal_id=journal_id,
        transaction_id=tx_id,
        financial_year=fy,
        period=on.month,
        transaction_date=on,
        gl_posting_date=on,
        description=desc,
        source_document_id=doc_id,
        posted_at=utc_now(),
    )
    tx.lines = [
        TransactionLine(
            record_id=str(i),
            account=acc,
            party=party,
            description=desc,
            debit=Decimal(d),
            credit=Decimal(c),
        )
        for i, (acc, d, c, party) in enumerate(lines, start=1)
    ]
    return tx


async def _seed_company(
    db: Any,
    *,
    orgnr: str | None = ORGNR,
    name: str = "Wave14 Test AS",
    first_year: int = THIS_YEAR,
    vat_registered: bool = True,
    is_private: bool = False,
) -> tuple[User, Company]:
    stamp = f"{orgnr or 'priv'}-{id(db)}-{int(datetime.now(UTC).timestamp() * 1_000_000)}"
    user = User(
        email=f"w14-{stamp}@example.com",
        password_hash="not-used",
        full_name="Wave 14 Tester",
        email_verified_at=utc_now(),
    )
    db.add(user)
    await db.flush()
    org = Organization(name=name, slug=f"w14-{stamp}"[:64])
    db.add(org)
    await db.flush()
    company = await ledger_service.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        name=name,
        orgnr=None if is_private else orgnr,
        first_financial_year=first_year,
        address_line="Gate 1",
        postal_code="0150",
        city="Oslo",
        vat_registered=vat_registered and not is_private,
        is_private=is_private,
    )
    await db.flush()
    return user, company


# --- #6 & #139(Rule 12) & #81(restore): regnskap_dump_restore ------------------------


@pytest.mark.asyncio
async def test_f6_f81_f139_regnskap_dump_restore_explanations_products_orgnr_and_io(
    tmp_path: Path, db_env: DbEnv
) -> None:
    """#6: no created_by_user_id crash + MAX_EXPLANATION=4000; #139 Rule 12 safe default '0';
    #81: symmetric orgnr check + ON CONFLICT DO NOTHING + orphan blob cleanup on BaseException.
    """
    _, sessions = db_env
    storage = LocalDocumentStorage(tmp_path / "blobs")
    working = LocalWorkingStore(tmp_path / "working")

    async with sessions() as db:
        user, company = await _seed_company(db, orgnr=ORGNR, vat_registered=True)
        user_priv, priv_co = await _seed_company(db, orgnr=None, is_private=True, name="Priv")
        j = Journal(
            company_id=company.id,
            journal_id=IMPORT_JOURNAL_ID,
            description="Imp",
            journal_type="GL",
        )
        db.add(j)
        await db.flush()
        a_bank, a_cost = await _acct(db, company.id, "1920"), await _acct(db, company.id, "6800")
        tx1, tx2 = [
            _make_tx(
                j.id,
                f"{THIS_YEAR}-{n}",
                THIS_YEAR,
                date(THIS_YEAR, 2, 9 + n),
                f"Bilag {n}",
                [(a_cost, amt, "0.00", None), (a_bank, "0.00", amt, None)],
                doc_id=regnskap_dump._expected_source_document_id("Kronel", str(n), THIS_YEAR),
            )
            for n, amt in ((1, "100.00"), (2, "200.00"))
        ]
        imp = SaftImport(
            company_id=company.id,
            purpose=ImportPurpose.IMPORT.value,
            status=ImportStatus.POSTING.value,
            created_by_user_id=user.id,
            done=0,
            total=1,
        )
        db.add_all([tx1, tx2, imp])
        await db.commit()
        cid, priv_cid, uid, priv_uid = company.id, priv_co.id, user.id, user_priv.id
        tx1_id, tx2_id, imp_id = tx1.id, tx2.id, imp.id

    long_3500, over_4500 = "E" * 3500, "X" * 4500
    att_path = f"bilag/{THIS_YEAR}/b1.pdf"
    dump_bytes = _make_dump_zip(
        vouchers=[
            _dump_v(
                f"{THIS_YEAR}-1",
                THIS_YEAR,
                f"{THIS_YEAR}-02-10",
                _vpair("6800", "1920", "100.00"),
                desc="Lang",
                expl=long_3500,
                atts=[{"archive_path": att_path, "filename": "kvittering.pdf"}],
            ),
            _dump_v(
                f"{THIS_YEAR}-2",
                THIS_YEAR,
                f"{THIS_YEAR}-02-11",
                _vpair("6800", "1920", "200.00"),
                desc="Over 4000",
                expl=over_4500,
                atts=[],
            ),
        ],
        products=[
            {"code": "P-UNKNOWN", "name": "Ukjent MVA", "unit_price": "500.00", "vat_code": "99"},
            {"code": "P-EMPTY", "name": "Mangler MVA", "unit_price": "500.00", "vat_code": ""},
            {"code": "P-VALID", "name": "Gyldig MVA", "unit_price": "500.00", "vat_code": "3"},
        ],
        extra_files={att_path: PDF_BYTES, "rapporter/ekstra.pdf": PDF_BYTES + b"%extra"},
    )
    stored = await working.save(_chunks(dump_bytes))

    async def noop_prog(_done: int, _total: int) -> None:
        return None

    async def _run_restore(key: str, co_id: int, u_id: int, fname: str = "dump.zip") -> Any:
        return await regnskap_dump_restore.restore_dump_artifacts(
            sessions,
            storage,
            working,
            key=key,
            file_name=fname,
            company_id=co_id,
            import_pk=imp_id,
            software="Kronel",
            user_id=u_id,
            progress=noop_prog,
        )

    # #81 symmetric orgnr check (business dump -> private co, and private dump -> business co)
    with pytest.raises(InvalidSaftFileError, match="organisasjonsnummer"):
        await _run_restore(stored.key, priv_cid, priv_uid)
    priv_meta = {"name": "Privat", "orgnr": "", "org_form": "PRIVAT"}
    priv_stored = await working.save(
        _chunks(_make_dump_zip(manifest_overrides={"company": priv_meta}, company_data=priv_meta))
    )
    with pytest.raises(InvalidSaftFileError, match="organisasjonsnummer"):
        await _run_restore(priv_stored.key, cid, uid, "priv.zip")

    # Happy path restore: #6 explanations + #139 Rule 12 products + #81 attachments
    res = await _run_restore(stored.key, cid, uid)
    assert res is not None and res["attached"] == 1 and res["products_added"] == 3

    async with sessions() as db:
        e1 = await db.scalar(
            select(VoucherExplanation).where(VoucherExplanation.transaction_pk == tx1_id)
        )
        e2 = await db.scalar(
            select(VoucherExplanation).where(VoucherExplanation.transaction_pk == tx2_id)
        )
        assert e1 is not None and e1.text == long_3500
        assert e2 is not None and len(e2.text) == MAX_EXPLANATION
        prods = {
            p.product_number: p.tax_code
            for p in await db.scalars(select(Product).where(Product.company_id == cid))
        }
        assert prods == {"P-UNKNOWN": "0", "P-EMPTY": "0", "P-VALID": "3"}

    # Idempotent re-run: ON CONFLICT DO NOTHING adds 0 duplicates
    res2 = await _run_restore(stored.key, cid, uid)
    assert res2 is not None and res2["products_added"] == 0 and res2["already_attached"] == 1

    # #81: CancelledError on 2nd report upload deletes 1st uncommitted orphan blob
    cancel_zip = _make_dump_zip(
        extra_files={"rapporter/r1.pdf": PDF_BYTES + b"%1", "rapporter/r2.pdf": PDF_BYTES + b"%2"}
    )
    cancel_stored = await working.save(_chunks(cancel_zip))
    with (
        _spy_storage(storage, cancel_after=1) as (saved_cancel, deleted_cancel),
        pytest.raises(asyncio.CancelledError),
    ):
        await _run_restore(cancel_stored.key, cid, uid, "cancel.zip")
    assert saved_cancel and deleted_cancel == saved_cancel


# --- #7 & #52 & #139(regnskap_dump): regnskap_dump.py --------------------------------


def test_f7_f52_f139_regnskap_dump_bounds_validation_unbalanced_ib_and_vat_signs() -> None:
    """#7: fiscal_years bounds; #52: bad date/amount, unbalanced, P&L->2050, Year2 IB;
    #139: negative reversal VAT preserves sign instead of abs()-flipping.
    """

    def _parse(payload: bytes) -> list[SaftEntries]:
        return regnskap_dump.parse_regnskap_dump_zip(
            payload, company_orgnr=ORGNR, company_name="Test AS"
        )

    for bad_years in ([1, 999_999_999], [0], [10_000], [1900, 2050]):
        with pytest.raises(InvalidSaftFileError):
            _parse(_make_dump_zip(manifest_overrides={"fiscal_years": bad_years}))

    for bad_v in (
        _dump_v("1", THIS_YEAR, "not-a-date", [{"account_number": "1920", "debit": "100.00"}]),
        _dump_v("1", THIS_YEAR, f"{THIS_YEAR}-01-10", [{"account_number": "1920", "debit": "bad"}]),
    ):
        with pytest.raises(InvalidSaftFileError):
            _parse(_make_dump_zip(vouchers=[bad_v]))

    unbal = _parse(
        _make_dump_zip(
            vouchers=[
                _dump_v(
                    "U1",
                    THIS_YEAR,
                    f"{THIS_YEAR}-02-01",
                    [{"account_number": "1920", "debit": "500.00", "credit": "0.00"}],
                )
            ]
        )
    )
    assert len(unbal[0].transactions) == 1
    assert unbal[0].transactions[0].lines[0].amount == Decimal("500.00")

    y1, y2 = THIS_YEAR - 1, THIS_YEAR
    v_rev = [
        {
            "account_number": "6800",
            "debit": "1000",
            "credit": "0",
            "vat_code": "1",
            "vat_rate": "25",
            "vat_debit": "-250",
            "vat_credit": "0",
        },
        {
            "account_number": "3000",
            "debit": "0",
            "credit": "1000",
            "vat_code": "3",
            "vat_rate": "25",
            "vat_debit": "0",
            "vat_credit": "-250",
        },
    ]
    entries = _parse(
        _make_dump_zip(
            manifest_overrides={"fiscal_years": [y1, y2]},
            vouchers=[
                _dump_v(f"{y1}-1", y1, f"{y1}-06-01", _vpair("1920", "3000", "1000.00")),
                _dump_v(f"{y2}-1", y2, f"{y2}-01-15", v_rev),
            ],
        )
    )
    y2_ob = {a.account_id: a.opening for a in entries[1].balances.accounts}
    assert y2_ob["1920"] == Decimal("1000.00") and y2_ob["2050"] == Decimal("-1000.00")
    assert y2_ob["3000"] == ZERO and sum(y2_ob.values(), ZERO) == ZERO
    y2_lines = entries[1].transactions[0].lines
    assert y2_lines[0].taxes[0].debit_tax == 0 and y2_lines[0].taxes[0].credit_tax == Decimal("250")
    assert y2_lines[1].taxes[0].debit_tax == Decimal("250") and y2_lines[1].taxes[0].credit_tax == 0

    entries_ib = _parse(
        _make_dump_zip(
            manifest_overrides={"fiscal_years": [y1, y2]},
            vouchers=[
                _dump_v(
                    f"{y2}-IB", y2, f"{y2}-01-01", _vpair("1920", "2000", "5000.00"), jcode="IB"
                )
            ],
        )
    )
    y2_ib = {a.account_id: a.opening for a in entries_ib[1].balances.accounts}
    assert y2_ib["1920"] == Decimal("5000.00") and y2_ib["2000"] == Decimal("-5000.00")


# --- #49 & #54: xlsx_export.py & export.py -------------------------------------------


def _sample_closed_audit() -> export.AuditFile:
    addr = export.Address("Gate 1", "0150", "Oslo", "NO")
    now = datetime(THIS_YEAR, 12, 31, 12, 0, tzinfo=UTC)
    z = export.Balance()
    parties = (
        export.PartyEntry(
            export.PartyKind.CUSTOMER,
            "10001",
            "Kunde A",
            "910000047",
            addr,
            "1500",
            export.Balance(debit=Decimal("500")),
            export.Balance(debit=Decimal("1000")),
        ),
        export.PartyEntry(
            export.PartyKind.CUSTOMER,
            "10002",
            "Kunde B",
            None,
            addr,
            "1500",
            export.Balance(credit=Decimal("100")),
            export.Balance(credit=Decimal("200")),
        ),
    )
    specs = (
        ("GL-1", 6, date(THIS_YEAR, 6, 1), "Salg", None, "1920", "3000", "100000"),
        ("GL-2", 7, date(THIS_YEAR, 7, 1), "Kost", None, "6800", "1920", "40000"),
        ("AVS-1", 12, date(THIS_YEAR, 12, 31), "AVS", "AVS", "8960", "2050", "60000"),
    )
    entries = tuple(
        export.Entry(
            tid,
            p,
            THIS_YEAR,
            d,
            d,
            now,
            desc,
            vt,
            None,
            (_eline("1", da, desc, debit=amt), _eline("2", ca, desc, credit=amt)),
        )
        for tid, p, d, desc, vt, da, ca, amt in specs
    )
    accts = tuple(
        export.GLAccount(num, desc, cat, code, None, z, z)
        for num, desc, cat, code in (
            ("1920", "Bank", "balanseverdiForOmloepsmiddel", "1920"),
            ("2050", "Annen EK", "egenkapital", "2050"),
            ("3000", "Salgsinntekt", "salgsinntekt", "3000"),
            ("6800", "Kontorkostnad", "annenDriftskostnad", "6800"),
            ("8960", "Overføring EK", "resultatDisponeringForSAF-T", "8800"),
        )
    )
    return export.AuditFile(
        year=THIS_YEAR,
        start=date(THIS_YEAR, 1, 1),
        end=date(THIS_YEAR, 12, 31),
        created_at=now,
        software_version="1.0",
        company=export.CompanyHeader(ORGNR, "Test AS", addr, "Ola Nordmann", None, None, True),
        accounts=accts,
        parties=parties,
        journals=(export.JournalEntries("GL", "Hovedbok", "GL", entries),),
    )


def test_f49_f54_xlsx_export_and_thread_safe_xml_serialization() -> None:
    """#49: AVS 88xx/89xx excluded from P&L/Oversikt + independent party debit/credit sums;
    #54: zero ET.register_namespace in export.py & xlsx_export.py + clean concurrent threads.
    """
    audit = _sample_closed_audit()
    sheets = {s.name: s.rows for s in xlsx_reader.read_xlsx(xlsx_export.build_workbook(audit))}

    res_rows = sheets["Resultatregnskap"]
    assert "8960" not in [r[0] for r in res_rows[1:-1]]
    assert Decimal(res_rows[-1][3]) == Decimal("60000.00")

    oversikt = {r[0]: r[1] for r in sheets["Oversikt"][1:] if len(r) >= 2}
    assert Decimal(oversikt["Drifts- og finansinntekter (NOK)"]) == Decimal("100000.00")
    assert Decimal(oversikt["Kostnader og finansposter (NOK)"]) == Decimal("40000.00")
    assert Decimal(oversikt["Netto resultat (NOK)"]) == Decimal("60000.00")

    sum_row = sheets["Kunder"][-1]
    assert sum_row[0] == "Sum"
    assert [Decimal(sum_row[i]) for i in (5, 6, 7, 8, 9)] == [
        Decimal("500.00"),
        Decimal("100.00"),
        Decimal("1000.00"),
        Decimal("200.00"),
        Decimal("800.00"),
    ]

    for mod in (export, xlsx_export):
        assert mod.__file__ is not None
        tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
        assert not any(
            isinstance(n, ast.Attribute) and n.attr == "register_namespace" for n in ast.walk(tree)
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        saft_futs = [
            pool.submit(export.build_xml, audit, export.SaftVersion.V1_30) for _ in range(16)
        ]
        xlsx_futs = [pool.submit(xlsx_export.build_workbook, audit) for _ in range(16)]
        for fut in saft_futs:
            xml = fut.result()
            assert b"ns0:" not in xml
            assert b'<AuditFile xmlns="urn:StandardAuditFile-Taxation-Financial:NO">' in xml
        for fut in xlsx_futs:
            with zipfile.ZipFile(io.BytesIO(fut.result())) as zf:
                for name in zf.namelist():
                    assert b"ns0:" not in zf.read(name), f"ns0 leak in {name}"


# --- #50 & #81(builder/repatriation): dump_export & repatriation ---------------------


@pytest.mark.asyncio
async def test_f50_f81_dump_export_derives_year2_openings_releases_db_and_cleans_spool(
    tmp_path: Path, db_env: DbEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#50: Derived Year 2+ & single-year GL/party openings; #81: release DB + spool cleanup."""
    _, sessions = db_env
    storage = LocalDocumentStorage(tmp_path / "blobs")
    y1, y2 = THIS_YEAR - 1, THIS_YEAR

    async with sessions() as db:
        user, company = await _seed_company(db, orgnr=ORGNR, first_year=y1)
        a1500, a3000, a1920 = (
            await _acct(db, company.id, "1500"),
            await _acct(db, company.id, "3000"),
            await _acct(db, company.id, "1920"),
        )
        cust = Party(
            company_id=company.id,
            party_type=PartyType.KUNDE,
            party_id="10001",
            name="Kunde Nord AS",
            balance_account_id=a1500.id,
        )
        db.add(cust)
        await db.flush()
        await _post_ib(
            db, company, user.id, [("1920", "10000", "0", None), ("2000", "0", "10000", None)]
        )
        j = Journal(company_id=company.id, journal_id="SALG", description="Salg", journal_type="AR")
        db.add(j)
        await db.flush()
        await ledger_service.ensure_financial_year(db, company, y2)
        tx1 = _make_tx(
            j.id,
            f"{y1}-1",
            y1,
            date(y1, 5, 1),
            "Salg Y1",
            [(a1500, "2500.00", "0.00", cust), (a3000, "0.00", "2500.00", None)],
        )
        tx2 = _make_tx(
            j.id,
            f"{y2}-1",
            y2,
            date(y2, 1, 15),
            "Betaling Y2",
            [(a1920, "500.00", "0.00", None), (a1500, "0.00", "500.00", cust)],
        )
        db.add_all([tx1, tx2])
        await db.flush()
        blob_key = await storage.save(
            content=PDF_BYTES, filename="b.pdf", content_type="application/pdf"
        )
        db.add(
            Attachment(
                company_id=company.id,
                transaction_pk=tx2.id,
                filename="b.pdf",
                content_type="application/pdf",
                byte_size=len(PDF_BYTES),
                sha256=hashlib.sha256(PDF_BYTES).hexdigest(),
                storage_key=blob_key,
                uploaded_by_user_id=user.id,
            )
        )
        await db.commit()
        cid, uid = company.id, user.id
    tx_states: list[bool] = []
    orig_load = storage.load
    async with sessions() as db:
        comp, usr = await _co(db, cid), await db.scalar(select(User).where(User.id == uid))
        assert usr is not None

        async def spy_load(key: str) -> bytes:
            tx_states.append(db.in_transaction())
            return await orig_load(key)

        storage.load = spy_load  # type: ignore[method-assign]
        try:
            single_dump = await dump_export.build_regnskap_dump(db, storage, company=comp, year=y2)
            try:
                raw_single = single_dump.spool.read()
            finally:
                single_dump.spool.close()
            rep = await repatriation.build_complete_export(
                db, storage, company=comp, exported_by=usr
            )
            rep.spool.close()
        finally:
            storage.load = orig_load  # type: ignore[method-assign]
    assert tx_states and all(not in_tx for in_tx in tx_states)

    with zipfile.ZipFile(io.BytesIO(raw_single)) as zf:
        kontoplan = {
            a["number"]: a["opening_balances"][str(y2)]
            for a in json.loads(zf.read("data/kontoplan.json"))
            if str(y2) in a.get("opening_balances", {})
        }
        parter = json.loads(zf.read("data/parter.json"))
        sb_csv = zf.read(f"rapporter/{y2}/saldobalanse_{y2}.csv").decode("utf-8-sig")

    assert kontoplan == {
        "1500": "2500.00",
        "1920": "10000.00",
        "2000": "-10000.00",
        "2050": "-2500.00",
    }
    assert parter[0]["opening_balances"][str(y2)] == "2500.00"
    by_k = {r["Konto"]: r for r in csv.DictReader(io.StringIO(sb_csv), delimiter=";")}
    assert by_k["1500"]["IB"] == "2500,00" and by_k["1500"]["UB"] == "2000,00"
    assert by_k["2050"]["IB"].lstrip("'") == "-2500,00"

    parsed = regnskap_dump.parse_regnskap_dump_zip(
        raw_single, company_orgnr=ORGNR, company_name="Wave14 Test AS"
    )
    acc_obs = {a.account_id: a.opening for a in parsed[0].balances.accounts}
    assert acc_obs["1500"] == Decimal("2500.00") and acc_obs["2050"] == Decimal("-2500.00")
    assert parsed[0].balances.parties[0].opening == Decimal("2500.00")

    created_spools: list[Any] = []
    orig_spool_cls = tempfile.SpooledTemporaryFile

    def _track_spool(*args: Any, **kwargs: Any) -> Any:
        sp = orig_spool_cls(*args, **kwargs)
        created_spools.append(sp)
        return sp

    async def _cancel_load(key: str) -> bytes:
        raise asyncio.CancelledError

    async with sessions() as db:
        comp = await _co(db, cid)
        monkeypatch.setattr(tempfile, "SpooledTemporaryFile", _track_spool)
        storage.load = _cancel_load  # type: ignore[method-assign]
        try:
            with pytest.raises(asyncio.CancelledError):
                await dump_export.build_regnskap_dump(db, storage, company=comp, year=y2)
        finally:
            monkeypatch.undo()
            storage.load = orig_load  # type: ignore[method-assign]
    assert created_spools and created_spools[0].closed


# --- #51, #53, #139(formats) ---------------------------------------------------------


def test_f51_f53_f139_formats_and_control_account_mapping() -> None:
    """#51: Tripletex subledger skipped; #139: parse_amount, journal_tabular, gbat10 VAT;
    #53: mapping rejects arbitrary source accounts onto statutory control accounts.
    """
    konto_csv = (
        "Bilagsnummer;Bilagsår;Dato;Kontonummer;Kontonavn;Beløp;Mva-kode;Mva-beløp;"
        "Kunde organisasjonsnummer\n"
        f"1;{THIS_YEAR};{THIS_YEAR}-03-10;1500;Kundefordringer;1000,00;;;\n"
        f"1;{THIS_YEAR};{THIS_YEAR}-03-10;3000;Salg;-1000,00;5;0,00;\n"
        f"2;{THIS_YEAR};{THIS_YEAR}-03-11;2710;Inngående mva;750,00;14;;\n"
        f"2;{THIS_YEAR};{THIS_YEAR}-03-11;1920;Bank;-750,00;;;\n"
    ).encode("cp1252")
    sub_csv = (
        "Bilagsnummer;Bilagsår;Dato;Kontonummer;Kontonavn;Beløp;Mva-beløp;"
        "Kunde organisasjonsnummer\n"
        f"1;{THIS_YEAR};{THIS_YEAR}-03-10;1500;Kundefordringer;1000,00;0,00;910000047\n"
    ).encode("cp1252")
    entries = tripletex_csv.parse_tripletex_dump(
        [
            (f"Kontospesifikasjon (hovedbok) - (Mars {THIS_YEAR}).csv", konto_csv),
            (f"Kundespesifikasjon (reskontro) - (Mars {THIS_YEAR}).csv", sub_csv),
        ],
        company_orgnr=ORGNR,
        company_name="Test AS",
    )
    tx_by_id = {tx.transaction_id: tx for tx in entries[0].transactions}
    assert len(tx_by_id["1"].lines) == 2
    vat_ln = next(ln for ln in tx_by_id["2"].lines if ln.account_id == "2710")
    assert vat_ln.taxes[0].code == "14" and vat_ln.taxes[0].debit_tax == Decimal("750.00")
    assert vat_ln.taxes[0].base == Decimal("3000.00")

    for raw_s, exp_s in (
        ("-NOK 1 234,56", "-1234.56"),
        ("($1,500)", "-1500"),
        ("(kr 500,00)", "-500.00"),
        ("100,00 kr-", "-100.00"),
        ("1,500", "1500"),
        ("0,500", "0.500"),
        ("1,50", "1.50"),
    ):
        assert fmt_common.parse_amount(raw_s) == Decimal(exp_s)

    hb_rows: list[list[Any]] = [
        ["Bilagsnr", "Dato", "Konto", "Beskrivelse", "Debet", "Kredit", "Mva-kode"],
        ["", f"{THIS_YEAR}-01-01", "1920", "Inngående saldo", "1000.00", "", ""],
        ["", f"{THIS_YEAR}-02-01", "1920", "Inngående saldo", "1500.00", "", ""],
        ["", f"{THIS_YEAR}-03-01", "1920", "Inngående saldo", "2000.00", "", ""],
        ["1", f"{THIS_YEAR}-02-10", "2710", "Tollpass", "500.00", "", "14"],
        ["1", f"{THIS_YEAR}-02-10", "1920", "Bank", "", "500.00", ""],
        ["2", f"{THIS_YEAR}-02-15", "6700", "Utenlandsk", "1000.00", "", "87"],
        ["2", f"{THIS_YEAR}-02-15", "2400", "Leverandør", "", "1000.00", ""],
    ]
    sb_rows: list[list[Any]] = [
        ["Kontonr", "Kontonavn", "IB Debet", "IB Kredit", "UB Debet", "UB Kredit"],
        ["1920", "Bank", "1000.00", "0.00", "500.00", "0.00"],
        ["2000", "Aksjekapital", "0.00", "1000.00", "0.00", "1000.00"],
    ]
    wb = make_xlsx([("Hovedbok", hb_rows), ("Saldobalanse", sb_rows)])
    jt = journal_tabular.parse_tabular_journal(wb, company_orgnr=ORGNR, company_name="Test AS")
    accts = {a.account_id: a for a in jt[0].balances.accounts}
    assert accts["1920"].opening == Decimal("1000.00")
    assert accts["2000"].opening == Decimal("-1000.00")
    assert accts["2000"].closing == Decimal("-1000.00")
    jt_txs = {t.transaction_id: t for t in jt[0].transactions}
    assert next(ln for ln in jt_txs["1"].lines if ln.account_id == "2710").taxes[0].code == "14"
    assert next(ln for ln in jt_txs["2"].lines if ln.account_id == "6700").taxes[0].code == "87"

    gbat = (
        f"GBAT10;1;{THIS_YEAR}0210;K;2;{THIS_YEAR};2710;14;500,00;;;;;;;;;;;;Tollpass\n"
        f"GBAT10;1;{THIS_YEAR}0210;K;2;{THIS_YEAR};1920;0;-500,00;;;;;;;;;;;;Bank\n"
        f"GBAT10;2;{THIS_YEAR}0211;K;2;{THIS_YEAR};6700;82;1000,00;;;;;;;;;;;;Import\n"
        f"GBAT10;2;{THIS_YEAR}0211;K;2;{THIS_YEAR};2400;0;-1000,00;;;;;;;;;;;;Lev\n"
    ).encode()
    gb_txs = {
        t.transaction_id: t
        for t in gbat10.parse_gbat10(gbat, company_orgnr=ORGNR, company_name="Test AS")[
            0
        ].transactions
    }
    assert next(ln for ln in gb_txs["1"].lines if ln.account_id == "2710").taxes[0].code == "14"
    assert next(ln for ln in gb_txs["2"].lines if ln.account_id == "6700").taxes[0].code == "82"

    bad_maps = (
        "1570:1500 1920:1500 2900:2400 2900:2700 2900:2701 2900:2710 2900:2711 2900:2740 2720:2740"
    )
    for pair in bad_maps.split():
        src, target = pair.split(":")
        with pytest.raises(InvalidAccountMappingError):
            mapping.validate_account_mappings([(src, target, None, None)], existing_accounts={})
    ok = mapping.validate_account_mappings(
        [("1500:01", "1500", None, None), ("2701", "2700", None, None)], existing_accounts={}
    )
    assert ok["1500:01"].target_number == "1500" and ok["2701"].target_number == "2700"


# --- #69 & #159(xlsx_reader, parser, archives, printout) -----------------------------


def test_f69_f159_xlsx_reader_parser_archives_and_printout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#69: xlsx budgets + unique targets + MAX_TRANSACTIONS;
    #159: >6-dec precision, lone non-SAF-T XML nested-ZIP fallback, printout IndexError.
    """
    raw = make_xlsx([("Ark1", [["Rate", "Dust"], [0.12345678, 1234.5600000000002]])])
    assert xlsx_reader.read_xlsx(raw)[0].rows[1] == ("0.12345678", "1234.56")

    ns_main = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    ns_r = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    ns_rel = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'

    def _xlsx_shell(sheets_xml: str, rels_inner: str, rows_inner: str) -> bytes:
        return _raw_xlsx_zip(
            f"<workbook {ns_main} {ns_r}><sheets>{sheets_xml}</sheets></workbook>",
            f"<Relationships {ns_rel}>{rels_inner}</Relationships>",
            f"<worksheet {ns_main}><sheetData>{rows_inner}</sheetData></worksheet>",
        )

    dup_xlsx = _xlsx_shell(
        '<sheet name="A" sheetId="1" r:id="rId1"/><sheet name="B" sheetId="2" r:id="rId2"/>',
        '<Relationship Id="rId1" Type="x" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="x" Target="worksheets/sheet1.xml"/>',
        '<row r="1"><c r="A1"><v>1</v></c></row>',
    )
    with pytest.raises(InvalidSaftFileError, match="samme arkfil"):
        xlsx_reader.read_xlsx(dup_xlsx)
    multi = make_xlsx([("S1", [["a"], ["b"], ["c"]]), ("S2", [["d"], ["e"], ["f"]])])
    monkeypatch.setattr(xlsx_reader, "MAX_XLSX_ROWS", 5)
    with pytest.raises(InvalidSaftFileError, match="rader"):
        xlsx_reader.read_xlsx(multi)
    monkeypatch.undo()
    rows_xml = "".join(f'<row r="{i}"><c r="IV{i}"><v>1</v></c></row>' for i in range(1, 5))
    sparse_xlsx = _xlsx_shell(
        '<sheet name="A" sheetId="1" r:id="rId1"/>',
        '<Relationship Id="rId1" Type="x" Target="worksheets/sheet1.xml"/>',
        rows_xml,
    )
    monkeypatch.setattr(xlsx_reader, "MAX_XLSX_CELL_SLOTS", 500)
    with pytest.raises(InvalidSaftFileError, match="celler"):
        xlsx_reader.read_xlsx(sparse_xlsx)
    monkeypatch.undo()

    from myntos.saft.reader import parser as saft_parser

    txs = "".join(
        f"<Transaction><TransactionID>{i}</TransactionID>"
        f"<TransactionDate>{THIS_YEAR}-01-01</TransactionDate></Transaction>"
        for i in range(5)
    )
    xml = _saft_xml(tx_xml=f"<Journal><JournalID>GL</JournalID>{txs}</Journal>")
    monkeypatch.setattr(saft_parser, "MAX_TRANSACTIONS", 3)
    with pytest.raises(InvalidSaftFileError, match="bilag"):
        reader.read_entries_bytes(xml)

    outer_zip = _zip_bytes(
        {
            "metadata.xml": b"<Metadata><Info>not saft</Info></Metadata>",
            "saft_2026.zip": _zip_bytes({"saft.xml": _saft_xml(company_name="Nested AS")}),
        }
    )
    balances = reader.read_bytes(outer_zip)
    assert balances.orgnr == ORGNR and balances.company_name == "Nested AS"

    assert IndexError in printout._PDF_ERRORS
    bad_pv = printout.PrintedVoucher(
        "1", THIS_YEAR, ORGNR, date(THIS_YEAR, 1, 10), 50, 2, 1, Decimal("100"), "abc", 100
    )
    with pytest.raises(InvalidPrintoutError, match="skilles ut"):
        printout.cut(_real_pdf_bytes(), name="test.pdf", vouchers=[bad_pv])


# --- #138 & #159: match_party, zero-amount VAT, compare, sync post lock, lifecycle ---


@pytest.mark.asyncio
async def test_f138_f159_match_party_zero_vat_compare_til_sync_lock_and_lifecycle(
    tmp_path: Path, db_env: DbEnv
) -> None:
    """#138: match_party, zero-amount VAT, _running rollback, sweep TOCTOU;
    #159: compare til < Jan 1 refusal, sync post Company FOR UPDATE.
    """
    p_ex = Party(
        company_id=1,
        party_type=PartyType.KUNDE,
        party_id="10001",
        name="Nord AS",
        orgnr="910000047",
    )
    p_pu = Party(company_id=1, party_type=PartyType.KUNDE, party_id="10002", name="---", orgnr=None)
    assert opening_import.match_party([p_ex], PartyType.KUNDE, "999888777", "Nord AS") is None
    assert opening_import.match_party([p_pu], PartyType.KUNDE, None, "...") is None
    assert opening_import.match_party([p_ex], PartyType.KUNDE, "910000047", "Other") is p_ex

    engine, sessions = db_env
    async with sessions() as db:
        user, company = await _seed_company(db, orgnr=ORGNR, first_year=THIS_YEAR)
        await _post_ib(
            db, company, user.id, [("1920", "1000", "0", None), ("2000", "0", "1000", None)]
        )
        await db.commit()
        cid, uid = company.id, user.id

    base_bal = _simple_bal(
        (
            SourceAccount("1920", "Bank", None, None, Decimal("1000.00"), Decimal("1100.00")),
            SourceAccount("3000", "Salg", None, None, ZERO, Decimal("-100.00")),
        )
    )
    async with sessions() as db:
        comp = await _co(db, cid)
        with pytest.raises(SaftWrongYearError):
            await compare.compare(
                db, company=comp, found=SaftEntries(base_bal, ()), til=date(THIS_YEAR - 1, 12, 31)
            )
        d2 = date(THIS_YEAR, 2, 1)
        tax = (SourceTax("1", Decimal("25"), Decimal("100"), Decimal("25"), ZERO),)
        zv_tx = _stx(
            "ZV1",
            d2,
            "Zero VAT",
            (
                _sline("1", "6800", "Zero", "0.00", d2, tax),
                _sline("2", "1920", "Bank", "100.00", d2),
                _sline("3", "3000", "Salg", "-100.00", d2),
            ),
        )
        planned = await voucher_planner.plan(
            db, company=comp, found=SaftEntries(base_bal, (zv_tx,)), til=date(THIS_YEAR, 12, 31)
        )
        assert not planned.postable and any(f.code == "nullbelop_med_mva" for f in planned.findings)

    d3 = date(THIS_YEAR, 3, 1)
    valid_entries = SaftEntries(
        base_bal,
        (
            _stx(
                "SYNC1",
                d3,
                "Sync",
                (_sline("1", "1920", "Bank", "100", d3), _sline("2", "3000", "Salg", "-100", d3)),
            ),
        ),
    )
    sqls: list[str] = []
    sync_engine = engine.sync_engine

    def _cap(_c: Any, _cur: Any, stmt: str, _p: Any, _ctx: Any, _many: bool) -> None:
        sqls.append(stmt)

    async with sessions() as db:
        comp = await _co(db, cid)
        event.listen(sync_engine, "before_cursor_execute", _cap)
        try:
            await voucher_poster.post(
                db,
                company=comp,
                found=valid_entries,
                til=date(THIS_YEAR, 12, 31),
                created_by_user_id=uid,
            )
            await db.rollback()
        finally:
            event.remove(sync_engine, "before_cursor_execute", _cap)
    assert any("FROM company" in s and "company.id" in s for s in sqls)

    working = LocalWorkingStore(tmp_path / "working-lc")
    stored_f = await working.save(_chunks(b"test"))
    async with sessions() as db:
        rolled_job = await _mk_job(
            db, await _co(db, cid), ImportPurpose.IMPORT, stored_f.key, stored_f.size, uid
        )
        rolled_id = rolled_job.id
        assert rolled_id in state._running
        await db.rollback()
    assert rolled_id not in state._running

    async with sessions() as db:
        posting_job = SaftImport(
            company_id=cid,
            purpose=ImportPurpose.IMPORT.value,
            status=ImportStatus.POSTING.value,
            created_by_user_id=uid,
            created_at=utc_now() - timedelta(days=30),
            done=0,
            total=1,
            files=[
                SaftImportFile(
                    position=0,
                    filename="old.xml",
                    size=4,
                    storage_key=stored_f.key,
                    kind=FileKind.READ.value,
                )
            ],
        )
        db.add(posting_job)
        await db.commit()
        posting_job_id = posting_job.id
    await lifecycle.sweep(sessions, working)
    async with sessions() as db:
        kept_key = await db.scalar(
            select(SaftImportFile.storage_key).where(SaftImportFile.import_id == posting_job_id)
        )
    assert kept_key == stored_f.key


# --- #60, #61, #81(documents), #138(runner/intake) -----------------------------------


@pytest.mark.asyncio
async def test_f60_f61_ledger_worker_spooling_preview_locks_and_review_fingerprint(
    tmp_path: Path, db_env: DbEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#60: working-store spooled before DB tx (IMPORT + SAMMENLIGNING), preview has 0 UPDATEs;
    #61: material review fingerprint halts _post_books on voucher count diff when postable=True.
    """
    engine, sessions = db_env
    storage = LocalDocumentStorage(tmp_path / "blobs-w")
    working = LocalWorkingStore(tmp_path / "working-w")

    async with sessions() as db:
        user, company = await _seed_company(db, orgnr=ORGNR, first_year=THIS_YEAR)
        await db.commit()
        cid, uid = company.id, user.id

    tx_blocks = "".join(
        f"<Transaction><TransactionID>{tid}</TransactionID><Period>2</Period>"
        f"<PeriodYear>{THIS_YEAR}</PeriodYear>"
        f"<TransactionDate>{THIS_YEAR}-02-0{idx}</TransactionDate>"
        f"<GLPostingDate>{THIS_YEAR}-02-0{idx}</GLPostingDate><Description>Salg {idx}</Description>"
        f"<Line><RecordID>1</RecordID><AccountID>1920</AccountID>"
        f"<DebitAmount><Amount>{amt}</Amount></DebitAmount></Line>"
        f"<Line><RecordID>2</RecordID><AccountID>3000</AccountID>"
        f"<CreditAmount><Amount>{amt}</Amount></CreditAmount></Line></Transaction>"
        for idx, (tid, amt) in enumerate((("101", "100.00"), ("102", "200.00")), start=1)
    )
    xml = _saft_xml(
        accounts_xml=(
            "<GeneralLedgerAccounts>"
            "<Account><AccountID>1920</AccountID><AccountDescription>Bank</AccountDescription>"
            "<OpeningDebitBalance>0.00</OpeningDebitBalance>"
            "<ClosingDebitBalance>300.00</ClosingDebitBalance></Account>"
            "<Account><AccountID>3000</AccountID><AccountDescription>Salg</AccountDescription>"
            "<OpeningCreditBalance>0.00</OpeningCreditBalance>"
            "<ClosingCreditBalance>300.00</ClosingCreditBalance></Account>"
            "</GeneralLedgerAccounts>"
        ),
        tx_xml=(
            "<NumberOfEntries>2</NumberOfEntries><TotalDebit>300.00</TotalDebit>"
            f"<TotalCredit>300.00</TotalCredit><Journal><JournalID>GL</JournalID>{tx_blocks}"
            "</Journal>"
        ),
    )
    stored = await working.save(_chunks(gzip.compress(xml)))
    stored_cmp = await working.save(_chunks(gzip.compress(xml)))

    in_apply = False
    opens_during_apply = 0
    preview_updates: list[str] = []
    orig_open, orig_apply = working.open, move.apply
    sync_eng = engine.sync_engine

    def spy_open(key: str) -> Any:
        nonlocal opens_during_apply
        if in_apply:
            opens_during_apply += 1
        return orig_open(key)

    async def spy_apply(*args: Any, **kwargs: Any) -> Any:
        nonlocal in_apply

        def _cap(_c: Any, _cur: Any, stmt: str, _p: Any, _ctx: Any, _m: bool) -> None:
            if stmt.lstrip().upper().startswith(("UPDATE ACCOUNT", "UPDATE TAX_RATE")):
                preview_updates.append(stmt)

        event.listen(sync_eng, "before_cursor_execute", _cap)
        in_apply = True
        try:
            return await orig_apply(*args, **kwargs)
        finally:
            in_apply = False
            event.remove(sync_eng, "before_cursor_execute", _cap)

    async with sessions() as db:
        comp = await _co(db, cid)
        job = await _mk_job(db, comp, ImportPurpose.IMPORT, stored.key, len(xml), uid)
        cmp_job = await _mk_job(
            db, comp, ImportPurpose.SAMMENLIGNING, stored_cmp.key, len(xml), uid
        )
        await db.commit()
        job_id, cmp_job_id = job.id, cmp_job.id

    working.open = spy_open  # type: ignore[method-assign]
    monkeypatch.setattr(move, "apply", spy_apply)
    try:
        await ledger_worker.read(sessions, working, job_id)
        await ledger_worker.read(sessions, working, cmp_job_id)
    finally:
        working.open = orig_open  # type: ignore[method-assign]
        monkeypatch.undo()

    assert opens_during_apply == 0 and preview_updates == []

    async with sessions() as db:
        reviewed_job = await db.scalar(select(SaftImport).where(SaftImport.id == job_id))
        cmp_done = await db.scalar(select(SaftImport).where(SaftImport.id == cmp_job_id))
        assert reviewed_job is not None and reviewed_job.status == ImportStatus.READY.value
        assert reviewed_job.review is not None and reviewed_job.review["vouchers"] == 2
        assert cmp_done is not None and cmp_done.status == ImportStatus.READY.value
        imp_j = Journal(
            company_id=cid, journal_id=IMPORT_JOURNAL_ID, description="Imp", journal_type="GL"
        )
        db.add(imp_j)
        await db.flush()
        a1920, a3000 = await _acct(db, cid, "1920"), await _acct(db, cid, "3000")
        db.add(
            _make_tx(
                imp_j.id,
                f"{THIS_YEAR}-101",
                THIS_YEAR,
                date(THIS_YEAR, 2, 1),
                "Salg 1",
                [(a1920, "100.00", "0.00", None), (a3000, "0.00", "100.00", None)],
            )
        )
        await lifecycle.start_posting(
            db,
            company=await _co(db, cid),
            import_pk=job_id,
            user_id=uid,
            key_id=None,
            may_chart=True,
        )
        await db.commit()
    await ledger_worker.post(sessions, working, job_id, storage)
    async with sessions() as db:
        stopped = await db.scalar(select(SaftImport).where(SaftImport.id == job_id))
        assert stopped is not None and stopped.status == ImportStatus.READY.value
        assert stopped.error_code == "review_changed" and stopped.review is not None
        assert stopped.review["vouchers"] == 1 and stopped.review["postable"] is True
    assert reviews.material_review_fingerprint({"postable": True, "vouchers": 2}) != (
        reviews.material_review_fingerprint({"postable": True, "vouchers": 1})
    )


@pytest.mark.asyncio
async def test_f81_f138_documents_orphan_cleanup_standing_moves_and_intake_to_thread(
    tmp_path: Path, db_env: DbEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#81: documents.attach & documents_worker release DB before I/O and clean up orphan blobs;
    #138: move.apply preserves standing_moves on explicit account_mappings + intake to_thread.
    """
    _, sessions = db_env
    storage = LocalDocumentStorage(tmp_path / "blobs-doc")
    working = LocalWorkingStore(tmp_path / "working-doc")

    async with sessions() as db:
        user, company = await _seed_company(db, orgnr=ORGNR, first_year=THIS_YEAR)
        db.add(
            Account(
                company_id=company.id,
                account_number="1921",
                description="Sparekonto",
                account_type=AccountType.EIENDEL,
                is_bank_account=True,
            )
        )
        await db.flush()
        await _post_ib(
            db,
            company,
            user.id,
            [("1921", "500", "0", "1920:01 Sparekonto"), ("2000", "0", "500", None)],
        )
        await db.commit()
        cid, uid = company.id, user.id

    d4 = date(THIS_YEAR, 4, 1)
    bal = _simple_bal(
        (
            SourceAccount(
                "1920:01", "Sparekonto", None, None, Decimal("500.00"), Decimal("600.00")
            ),
            SourceAccount("3000", "Salg", None, None, ZERO, Decimal("-100.00")),
        ),
        software="Fiken",
    )
    ent = SaftEntries(
        bal,
        (
            _stx(
                "M1",
                d4,
                "Innskudd",
                (_sline("1", "1920:01", "Inn", "100", d4), _sline("2", "3000", "S", "-100", d4)),
            ),
        ),
    )
    async with sessions() as db:
        report = await move_runner.apply(
            db,
            company=await _co(db, cid),
            files=[SourceFile(name="f.xml", entries=ent)],
            account_mappings={"3000": AccountMappingChoice("3000")},
            preview=True,
        )
        assert report.account_mappings["1920:01"].target_number == "1921"
        await db.rollback()

    pv = printout.PrintedVoucher(
        "1",
        THIS_YEAR,
        ORGNR,
        date(THIS_YEAR, 1, 10),
        0,
        2,
        1,
        Decimal("100.00"),
        hashlib.sha256(PDF_BYTES).hexdigest(),
        len(PDF_BYTES),
    )
    plan = documents.DocumentPlan(
        files=(documents.PlannedFile("u.pdf", 2, 1, 0),),
        vouchers=(
            documents.PlannedVoucher(
                0,
                "u.pdf",
                pv,
                documents.Action.ATTACH,
                (documents.Target(999_999, "X-1", False),),
                Decimal("100.00"),
            ),
        ),
        findings=(),
    )

    async def fake_cut(*_a: Any, **_kw: Any) -> list[tuple[printout.PrintedVoucher, bytes]]:
        return [(pv, PDF_BYTES)]

    monkeypatch.setattr(printout, "cut_isolated", fake_cut)
    with _spy_storage(storage) as (saved_keys, deleted_keys):
        async with sessions() as db:
            with pytest.raises(InvalidPrintoutError):
                await documents.attach(
                    db,
                    storage,
                    company=await _co(db, cid),
                    plan=plan,
                    file_index=0,
                    content=PDF_BYTES,
                    user_id=uid,
                )
    assert saved_keys and deleted_keys == saved_keys

    # #138: intake.py:662 offloads nested SAF-T ZIP extraction to asyncio.to_thread
    nested_outer = _zip_bytes(
        {"saft_year.zip": _zip_bytes({"saft.xml": _saft_xml(company_name="Nested Thread AS")})}
    )
    to_thread_names: list[str] = []
    orig_to_thread = asyncio.to_thread

    async def spy_to_thread(func: Any, /, *args: Any, **kwargs: Any) -> Any:
        to_thread_names.append(getattr(func, "__name__", str(func)))
        return await orig_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", spy_to_thread)
    kept = await intake.keep_saft_files(
        working, ImportPurpose.IMPORT, [UploadFile(file=io.BytesIO(nested_outer), filename="e.zip")]
    )
    assert len(kept) == 1 and "__enter__" in to_thread_names and "__exit__" in to_thread_names
    assert callable(documents_worker.post_documents)
