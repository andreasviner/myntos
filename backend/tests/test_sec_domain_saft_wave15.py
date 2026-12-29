"""Wave 15 behavioral regression suite for all 9 ``myntos.saft`` audit findings.

Covers findings #5, #6, #75, #76, #77, #78, #79, #80, and #105(a-d) from
fresh-audit-14 with direct behavioral assertions (real SQLite + local storage +
cancellation and crash-recovery simulation).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
import sqlalchemy as sa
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
from myntos.domain.bilag.models import Attachment
from myntos.domain.ledger import period_locks
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID
from myntos.domain.ledger.errors import PeriodLockedError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.produkter.models import Product
from myntos.saft import (
    compare,
    documents,
    export,
    intake,
    move,
    opening_import,
    reader,
    xlsx_export,
    xlsx_reader,
)
from myntos.saft.errors import (
    InvalidSaftFileError,
    SaftWrongCompanyError,
    SaftWrongYearError,
)
from myntos.saft.formats import regnskap_dump, regnskap_dump_restore, tripletex_csv
from myntos.saft.jobs import documents_worker, lifecycle, state
from myntos.saft.models import ImportedDocument, ImportPurpose, ImportStatus, SaftImport
from myntos.saft.move.types import SourceFile
from myntos.saft.reader import (
    SaftBalances,
    SaftEntries,
    SourceAccount,
    SourceBankAccount,
    SourceLine,
    SourceTax,
    SourceTransaction,
)
from myntos.saft.reader import archives as saft_archives
from myntos.saft.voucher_import import planner as voucher_planner
from myntos.saft.voucher_import import poster as voucher_poster
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.working import LocalWorkingStore
from tests.test_cashflow_api import ORGNR, PDF_BYTES
from tests.test_saft_vedlegg import cover, pages_pdf
from tests.test_sec_domain_saft_wave14 import _acct, _chunks, _co, _seed_company, _zip_bytes

THIS_YEAR = date.today().year
LAST_YEAR = THIS_YEAR - 1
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


async def _save_working(working: LocalWorkingStore, data: bytes) -> str:
    return (await working.save(_chunks(data))).key


def _dl(
    acc: str,
    debit: str = "0.00",
    credit: str = "0.00",
    *,
    pkey: str | None = None,
    ptype: str | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {"account_number": acc, "debit": debit, "credit": credit}
    if pkey is not None:
        out["party_key"] = pkey
    if ptype is not None:
        out["party_type"] = ptype
    return out


def _dv(
    key: str,
    fy: int,
    on: str,
    lines: list[dict[str, Any]],
    *,
    jcode: str = "MANUELT",
    atts: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "voucher_key": key,
        "fiscal_year": fy,
        "journal_code": jcode,
        "voucher_date": on,
        "posting_date": on,
        "lines": lines,
    }
    if atts is not None:
        out["attachments"] = atts
    return out


def _make_dump_zip(
    *,
    manifest_overrides: dict[str, Any] | None = None,
    company_data: dict[str, Any] | None = None,
    include_selskap: bool = True,
    accounts: list[dict[str, Any]] | None = None,
    parties: list[dict[str, Any]] | None = None,
    products: list[dict[str, Any]] | None = None,
    vouchers: list[dict[str, Any]] | None = None,
    extra_files: dict[str, bytes] | None = None,
) -> bytes:
    co = company_data if company_data is not None else {"name": "Wave15 AS", "orgnr": ORGNR}
    manifest: dict[str, Any] = {
        "format": "regnskap-dump",
        "format_version": "1.0",
        "source_program": "myntos",
        "source_program_name": "Myntos",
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
    members: dict[str, bytes | str] = {
        "manifest.json": json.dumps(manifest),
        "data/kontoplan.json": json.dumps(accounts or []),
        "data/dimensjoner.json": "[]",
        "data/parter.json": json.dumps(parties or []),
        "data/produkter.json": json.dumps(products or []),
        "data/bilag.json": json.dumps(vouchers or []),
        "data/fakturaer.json": "[]",
        **(extra_files or {}),
    }
    if include_selskap:
        members["data/selskap.json"] = json.dumps(co)
    return _zip_bytes(members)


async def _add_import_tx(
    db: AsyncSession,
    company_id: int,
    *,
    tx_id: str,
    on: date,
    doc_id: str,
    amount: Decimal = Decimal("500.00"),
) -> Transaction:
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company_id, Journal.journal_id == IMPORT_JOURNAL_ID
        )
    )
    if journal is None:
        journal = Journal(
            company_id=company_id,
            journal_id=IMPORT_JOURNAL_ID,
            description="Importert",
            journal_type="import",
        )
        db.add(journal)
        await db.flush()
    acc_1920 = await _acct(db, company_id, "1920")
    acc_3000 = await _acct(db, company_id, "3000")
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=tx_id,
        financial_year=on.year,
        period=on.month,
        transaction_date=on,
        gl_posting_date=on,
        description="Importert bilag",
        source_document_id=doc_id,
        posted_at=utc_now(),
    )
    tx.lines = [
        TransactionLine(
            record_id="1", account=acc_1920, description="Bank", debit=amount, credit=ZERO
        ),
        TransactionLine(
            record_id="2", account=acc_3000, description="Salg", debit=ZERO, credit=amount
        ),
    ]
    db.add(tx)
    await db.flush()
    return tx


@contextlib.contextmanager
def _spy_storage(storage: LocalDocumentStorage) -> Any:
    saved: list[str] = []
    deleted: list[str] = []
    orig_save, orig_delete = storage.save, storage.delete

    async def _save(**kwargs: Any) -> str:
        key = await orig_save(**kwargs)
        saved.append(key)
        return key

    async def _delete(key: str) -> None:
        deleted.append(key)
        await orig_delete(key)

    storage.save = _save  # type: ignore[method-assign]
    storage.delete = _delete  # type: ignore[method-assign]
    try:
        yield saved, deleted
    finally:
        storage.save, storage.delete = orig_save, orig_delete  # type: ignore[method-assign]


class _FaultySessionProxy:
    """Wrap an AsyncSession to inject pre-commit or post-commit __aexit__ faults."""

    def __init__(
        self,
        inner: AsyncSession,
        *,
        fail_on_aexit: BaseException | None = None,
        fail_before_commit: BaseException | None = None,
    ) -> None:
        self._inner = inner
        self._fail_on_aexit = fail_on_aexit
        self._fail_before_commit = fail_before_commit

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def commit(self) -> None:
        if self._fail_before_commit is not None:
            raise self._fail_before_commit
        await self._inner.commit()

    async def __aenter__(self) -> _FaultySessionProxy:
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self._inner.__aexit__(exc_type, exc, tb)
        if exc_type is None and self._fail_on_aexit is not None:
            raise self._fail_on_aexit


def _bal(
    start: date,
    end: date,
    accounts: tuple[SourceAccount, ...] = (),
    *,
    bank_accounts: tuple[str, ...] = (),
    tax_codes: dict[str, str] | None = None,
    bank_details: tuple[SourceBankAccount, ...] = (),
) -> SaftBalances:
    return SaftBalances(
        audit_file_version="1.30",
        software="TestProg",
        orgnr=ORGNR,
        company_name="Wave15 Test AS",
        start=start,
        end=end,
        bank_accounts=bank_accounts,
        accounts=accounts,
        parties=(),
        register=(),
        tax_codes=tax_codes or {},
        bank_account_details=bank_details,
    )


def _saft_xml(
    *,
    year: int = THIS_YEAR,
    orgnr: str = ORGNR,
    company_name: str = "Wave15 Test AS",
    accounts_xml: str = "",
    tx_xml: str = "",
) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<AuditFile xmlns="urn:StandardAuditFile-Taxation-Financial:NO">'
        "<Header><AuditFileVersion>1.30</AuditFileVersion>"
        "<SoftwareCompanyName>TestProg</SoftwareCompanyName>"
        f"<Company><RegistrationNumber>{orgnr}</RegistrationNumber>"
        f"<Name>{company_name}</Name></Company>"
        f"<SelectionCriteria><SelectionStartDate>{year}-01-01</SelectionStartDate>"
        f"<SelectionEndDate>{year}-12-31</SelectionEndDate></SelectionCriteria></Header>"
        f"<MasterFiles>{accounts_xml}</MasterFiles>"
        f"<GeneralLedgerEntries>{tx_xml}</GeneralLedgerEntries></AuditFile>"
    ).encode()


# --- #5: Post-commit R2 blob preservation in regnskap_dump_restore -------------------


@pytest.mark.asyncio
async def test_f5_regnskap_dump_restore_no_post_commit_blob_deletion(
    tmp_path: Path, db_env: DbEnv
) -> None:
    """#5: Cancellation during commit or session __aexit__ must never delete committed blobs."""
    _, sessions = db_env
    storage = LocalDocumentStorage(tmp_path / "bilag")
    working = LocalWorkingStore(tmp_path / "working")

    async with sessions() as db:
        user, comp = await _seed_company(db)
        expected_doc_id = regnskap_dump._expected_source_document_id("Myntos", "1", THIS_YEAR)
        await _add_import_tx(
            db, comp.id, tx_id=f"{THIS_YEAR}-1", on=date(THIS_YEAR, 3, 10), doc_id=expected_doc_id
        )
        job = await lifecycle.create(
            db,
            company=comp,
            purpose=ImportPurpose.IMPORT,
            files=[],
            til=None,
            user_id=user.id,
            key_id=None,
        )
        await db.commit()
        cid, uid, jid = comp.id, user.id, job.id
    state._running.discard(jid)

    voucher = _dv(
        f"{THIS_YEAR}-1",
        THIS_YEAR,
        f"{THIS_YEAR}-03-10",
        [_dl("1920", "500.00"), _dl("3000", credit="500.00")],
        atts=[{"archive_path": "bilag/v1.pdf", "filename": "v1.pdf"}],
    )
    dump_zip = _make_dump_zip(
        vouchers=[voucher],
        extra_files={"bilag/v1.pdf": PDF_BYTES, "rapporter/arsrapport.pdf": PDF_BYTES + b" "},
    )
    work_key = await _save_working(working, dump_zip)

    async def _run_restore(sess_factory: Any, key: str, fname: str = "dump.zip") -> Any:
        async def _noop(_d: int, _t: int) -> None:
            return None

        return await regnskap_dump_restore.restore_dump_artifacts(
            sess_factory,
            storage,
            working,
            key=key,
            file_name=fname,
            company_id=cid,
            import_pk=jid,
            software="Myntos",
            user_id=uid,
            progress=_noop,
        )

    # 1. Fail session __aexit__ on Step 1b attachment commit -> Attachment + R2 blob must survive.
    call_idx = 0

    def _fail_step1b_aexit() -> Any:
        nonlocal call_idx
        call_idx += 1
        # Call 1 = Step 1a snapshot; Call 2 = Step 1b _flush_pending_attachments.
        if call_idx == 2:
            return _FaultySessionProxy(sessions(), fail_on_aexit=asyncio.CancelledError())
        return sessions()

    with _spy_storage(storage) as (saved, deleted), pytest.raises(asyncio.CancelledError):
        await _run_restore(_fail_step1b_aexit, work_key)
    assert len(saved) == 1
    assert deleted == [], "Committed Attachment R2 blob must NOT be deleted on __aexit__ cancel"
    assert await storage.load(saved[0]) == PDF_BYTES
    async with sessions() as db:
        atts = list(await db.scalars(select(Attachment).where(Attachment.company_id == cid)))
        assert len(atts) == 1 and atts[0].storage_key == saved[0]

    # 2. Inject real asyncio task cancellation DURING Step 2 _flush_pending_docs commit:
    #    run_uninterruptible shields db.commit() -> ImportedDocument + R2 blob both survive.
    commit_entered = asyncio.Event()
    commit_release = asyncio.Event()
    step2_calls = 0

    class _CancelMidCommitSession(_FaultySessionProxy):
        async def commit(self) -> None:
            commit_entered.set()
            await commit_release.wait()
            await self._inner.commit()

    def _cancel_step2_mid_commit() -> Any:
        nonlocal step2_calls
        step2_calls += 1
        # Attachment already exists, so: 1=Step1a, 2=Step2 snapshot, 3=Step2 _flush_pending_docs.
        return _CancelMidCommitSession(sessions()) if step2_calls == 3 else sessions()

    with _spy_storage(storage) as (saved_docs, deleted_docs):
        task = asyncio.create_task(_run_restore(_cancel_step2_mid_commit, work_key))
        await commit_entered.wait()
        task.cancel()
        await asyncio.sleep(0)
        commit_release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert len(saved_docs) == 1
    assert deleted_docs == [], "Committed ImportedDocument blob must survive mid-commit cancel"
    assert await storage.load(saved_docs[0]) == PDF_BYTES + b" "
    async with sessions() as db:
        docs = list(
            await db.scalars(select(ImportedDocument).where(ImportedDocument.company_id == cid))
        )
        assert len(docs) == 1 and docs[0].storage_key == saved_docs[0]

    # 3. Pre-commit DB failure still cleans up the uncommitted orphan R2 blob.
    dump_zip_2 = _make_dump_zip(
        vouchers=[],
        extra_files={"rapporter/uncommitted.pdf": PDF_BYTES + b"  "},
    )
    work_key_2 = await _save_working(working, dump_zip_2)
    fail_calls = 0

    def _fail_pre_commit() -> Any:
        nonlocal fail_calls
        fail_calls += 1
        if fail_calls == 3:
            return _FaultySessionProxy(sessions(), fail_before_commit=RuntimeError("db down"))
        return sessions()

    with (
        _spy_storage(storage) as (saved_orphan, deleted_orphan),
        pytest.raises(RuntimeError, match="db down"),
    ):
        await _run_restore(_fail_pre_commit, work_key_2, "dump2.zip")
    assert len(saved_orphan) == 1 and deleted_orphan == saved_orphan


# --- #5 + #6: Atomic Attachment + SaftImport.POSTED & cancel-safe documents_worker ---


@pytest.mark.asyncio
async def test_f5_f6_documents_worker_atomic_posted_and_cancel_safe(
    tmp_path: Path, db_env: DbEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#6: Phase 3 updates SaftImport=POSTED atomically with Attachment inserts;
    #5: cancellation during Phase 3 commit or teardown never deletes committed blobs.
    """
    _, sessions = db_env
    storage = LocalDocumentStorage(tmp_path / "bilag")
    working = LocalWorkingStore(tmp_path / "working")

    pdf_v1 = pages_pdf(
        [
            cover(
                "17",
                THIS_YEAR,
                [
                    (f"{THIS_YEAR}-03-10", "Importert bilag", "1920 Bank", "500.00"),
                    (f"{THIS_YEAR}-03-10", "Importert bilag", "3000 Salg", "-500.00"),
                ],
                orgnr=ORGNR,
            ),
            ["Vedlegg side 1", "Faktura 17"],
        ]
    )

    async def _prepare_posting_job(tx_num: str, pdf_bytes: bytes) -> tuple[int, int]:
        async with sessions() as db:
            user, comp = await _seed_company(db)
            await _add_import_tx(
                db,
                comp.id,
                tx_id=f"{THIS_YEAR}-{tx_num}",
                on=date(THIS_YEAR, 3, 10),
                doc_id=f"Tripletex bilag {tx_num}-{THIS_YEAR}",
            )
            wkey = await _save_working(working, pdf_bytes)
            job = await lifecycle.create(
                db,
                company=comp,
                purpose=ImportPurpose.VEDLEGG,
                files=[intake.KeptFile("printout.pdf", wkey, len(pdf_bytes))],
                til=None,
                user_id=user.id,
                key_id=None,
            )
            await db.commit()
            cid, uid, jid = comp.id, user.id, job.id

        await documents_worker.read_documents(sessions, working, jid)
        async with sessions() as db:
            comp = await _co(db, cid)
            await lifecycle.start_posting(
                db,
                company=comp,
                import_pk=jid,
                user_id=uid,
                key_id=None,
                may_chart=True,
                purposes=(ImportPurpose.VEDLEGG,),
            )
            await db.commit()
        return cid, jid

    # A (#6): Crash right after Phase 3 commit (in _empty_files) -> DB ALREADY has
    # Attachment + SaftImport.status=POSTED atomically; resume() does NOT re-run it.
    cid_a, jid_a = await _prepare_posting_job("17", pdf_v1)

    async def _boom_empty(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("simulated crash after Phase 3 commit")

    monkeypatch.setattr(documents_worker, "_empty_files", _boom_empty)
    await documents_worker.post_documents(sessions, working, jid_a, storage)
    monkeypatch.undo()

    async with sessions() as db:
        job_a = await db.scalar(select(SaftImport).where(SaftImport.id == jid_a))
        atts_a = list(await db.scalars(select(Attachment).where(Attachment.company_id == cid_a)))
        assert job_a is not None
        assert job_a.status == ImportStatus.POSTED.value
        assert job_a.posted_at is not None and job_a.result is not None and job_a.error is None
        assert len(atts_a) == 1
        assert await storage.load(atts_a[0].storage_key)

    # Crash recovery resume() leaves the already-POSTED job untouched.
    await lifecycle.resume(sessions, storage, working)
    async with sessions() as db:
        job_a2 = await db.scalar(select(SaftImport).where(SaftImport.id == jid_a))
        assert job_a2 is not None and job_a2.status == ImportStatus.POSTED.value
        assert job_a2.error_code is None

    # B (#5): Task cancellation mid-Phase-3 commit -> shielded commit finishes both
    # Attachment + SaftImport.POSTED, and the committed R2 blob is NEVER deleted.
    cid_b, jid_b = await _prepare_posting_job("17", pdf_v1)
    commit_entered = asyncio.Event()
    commit_release = asyncio.Event()
    in_phase3 = False
    orig_link = documents.link_prepared_attachments

    async def _mark_phase3(*args: Any, **kwargs: Any) -> Any:
        nonlocal in_phase3
        in_phase3 = True
        return await orig_link(*args, **kwargs)

    class _CancelPhase3Session(_FaultySessionProxy):
        async def commit(self) -> None:
            if in_phase3:
                commit_entered.set()
                await commit_release.wait()
            await self._inner.commit()

    def _wrapped_sessions() -> Any:
        return _CancelPhase3Session(sessions())

    monkeypatch.setattr(documents, "link_prepared_attachments", _mark_phase3)
    with _spy_storage(storage) as (saved_b, deleted_b):
        task = asyncio.create_task(
            documents_worker.post_documents(
                _wrapped_sessions,  # type: ignore[arg-type]
                working,
                jid_b,
                storage,
            )
        )
        await commit_entered.wait()
        task.cancel()
        await asyncio.sleep(0)
        commit_release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    monkeypatch.undo()

    assert len(saved_b) == 1
    assert deleted_b == [], "Committed printout attachment blob must NOT be deleted on cancel"
    assert await storage.load(saved_b[0])
    async with sessions() as db:
        job_b = await db.scalar(select(SaftImport).where(SaftImport.id == jid_b))
        atts_b = list(await db.scalars(select(Attachment).where(Attachment.company_id == cid_b)))
        assert job_b is not None and job_b.status == ImportStatus.POSTED.value
        assert len(atts_b) == 1 and atts_b[0].storage_key == saved_b[0]

    # C (#5): Regular exception on Phase 3 __aexit__ after commit must NOT overwrite
    # POSTED back to READY or delete the committed R2 blob.
    _cid_c, jid_c = await _prepare_posting_job("17", pdf_v1)
    phase3_seen_c = False

    async def _mark_phase3_c(*args: Any, **kwargs: Any) -> Any:
        nonlocal phase3_seen_c
        phase3_seen_c = True
        return await orig_link(*args, **kwargs)

    class _TeardownFailSession(_FaultySessionProxy):
        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            await self._inner.__aexit__(exc_type, exc, tb)
            if exc_type is None and phase3_seen_c:
                raise RuntimeError("connection close error after commit")

    monkeypatch.setattr(documents, "link_prepared_attachments", _mark_phase3_c)
    with _spy_storage(storage) as (saved_c, deleted_c):
        await documents_worker.post_documents(
            lambda: _TeardownFailSession(sessions()),  # type: ignore[arg-type]
            working,
            jid_c,
            storage,
        )
    monkeypatch.undo()
    assert len(saved_c) == 1 and deleted_c == []
    async with sessions() as db:
        job_c = await db.scalar(select(SaftImport).where(SaftImport.id == jid_c))
        assert job_c is not None and job_c.status == ImportStatus.POSTED.value

    # D (#5): Pre-commit failure in link_prepared_attachments cleans up orphan R2 blob.
    cid_d, jid_d = await _prepare_posting_job("17", pdf_v1)

    async def _fail_link(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("link failed before commit")

    monkeypatch.setattr(documents, "link_prepared_attachments", _fail_link)
    with _spy_storage(storage) as (saved_d, deleted_d):
        await documents_worker.post_documents(sessions, working, jid_d, storage)
    monkeypatch.undo()
    assert len(saved_d) == 1 and deleted_d == saved_d
    async with sessions() as db:
        job_d = await db.scalar(select(SaftImport).where(SaftImport.id == jid_d))
        assert job_d is not None and job_d.status == ImportStatus.READY.value
        assert await db.scalar(select(Attachment).where(Attachment.company_id == cid_d)) is None


# --- #75 & #105(a): JOIN instead of IN(tx_pks) & INNTEKT product sales account ------


@pytest.mark.asyncio
async def test_f75_f105a_restore_uses_join_and_enforces_inntekt_sales_account(
    tmp_path: Path, db_env: DbEnv
) -> None:
    """#75: Existing attachment lookup uses JOIN (no unbounded IN(tx_pks));
    #105(a): restored products only accept AccountType.INNTEKT sales accounts.
    """
    engine, sessions = db_env
    storage = LocalDocumentStorage(tmp_path / "bilag")
    working = LocalWorkingStore(tmp_path / "working")

    async with sessions() as db:
        user, comp = await _seed_company(db)
        doc1 = regnskap_dump._expected_source_document_id("Myntos", "1", THIS_YEAR)
        doc2 = regnskap_dump._expected_source_document_id("Myntos", "2", THIS_YEAR)
        tx1 = await _add_import_tx(
            db, comp.id, tx_id=f"{THIS_YEAR}-1", on=date(THIS_YEAR, 2, 1), doc_id=doc1
        )
        await _add_import_tx(
            db, comp.id, tx_id=f"{THIS_YEAR}-2", on=date(THIS_YEAR, 2, 2), doc_id=doc2
        )
        # Pre-attach PDF_BYTES onto tx1 so Step 1a must detect it via JOIN.
        existing_key = await storage.save(
            content=PDF_BYTES, filename="existing.pdf", content_type="application/pdf"
        )
        db.add(
            Attachment(
                company_id=comp.id,
                transaction_pk=tx1.id,
                filename="existing.pdf",
                content_type="application/pdf",
                byte_size=len(PDF_BYTES),
                sha256=hashlib.sha256(PDF_BYTES).hexdigest(),
                storage_key=existing_key,
                uploaded_by_user_id=user.id,
            )
        )
        # Ensure a second INNTEKT account 3010 exists alongside 3000.
        if (
            await db.scalar(
                select(Account).where(
                    Account.company_id == comp.id, Account.account_number == "3010"
                )
            )
            is None
        ):
            db.add(
                Account(
                    company_id=comp.id,
                    account_number="3010",
                    description="Salgsinntekt avgiftsfri",
                    account_type=AccountType.INNTEKT,
                    is_active=True,
                )
            )
        job = await lifecycle.create(
            db,
            company=comp,
            purpose=ImportPurpose.IMPORT,
            files=[],
            til=None,
            user_id=user.id,
            key_id=None,
        )
        await db.commit()
        cid, uid, jid = comp.id, user.id, job.id
    state._running.discard(jid)

    vouchers = [
        _dv(
            f"{THIS_YEAR}-1",
            THIS_YEAR,
            f"{THIS_YEAR}-02-01",
            [_dl("1920", "500.00"), _dl("3000", credit="500.00")],
            atts=[{"archive_path": "bilag/v1.pdf", "filename": "v1.pdf"}],
        ),
        _dv(
            f"{THIS_YEAR}-2",
            THIS_YEAR,
            f"{THIS_YEAR}-02-02",
            [_dl("1920", "500.00"), _dl("3000", credit="500.00")],
            atts=[{"archive_path": "bilag/v2.pdf", "filename": "v2.pdf"}],
        ),
    ]
    products = [
        {"code": "P-BANK", "name": "Bad Bank Acc", "unit_price": "100.00", "sales_account": "1920"},
        {"code": "P-COST", "name": "Bad Cost Acc", "unit_price": "200.00", "sales_account": "6800"},
        {"code": "P-OK", "name": "Valid Rev Acc", "unit_price": "300.00", "sales_account": "3010"},
    ]
    dump_zip = _make_dump_zip(
        vouchers=vouchers,
        products=products,
        extra_files={"bilag/v1.pdf": PDF_BYTES, "bilag/v2.pdf": PDF_BYTES + b" "},
    )
    work_key = await _save_working(working, dump_zip)

    att_selects: list[tuple[str, Any]] = []

    def _on_exec(_conn: Any, _cur: Any, stmt: str, params: Any, _ctx: Any, _many: bool) -> None:
        low = stmt.lower()
        if "from bilag_attachment" in low:
            att_selects.append((stmt, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _on_exec)
    try:

        async def _noop(_d: int, _t: int) -> None:
            return None

        res = await regnskap_dump_restore.restore_dump_artifacts(
            sessions,
            storage,
            working,
            key=work_key,
            file_name="dump.zip",
            company_id=cid,
            import_pk=jid,
            software="Myntos",
            user_id=uid,
            progress=_noop,
        )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on_exec)

    assert res is not None
    assert res["already_attached"] == 1 and res["attached"] == 1
    assert att_selects, "Expected JOIN query against bilag_attachment"
    for stmt, params in att_selects:
        low = stmt.lower()
        assert "transaction_pk in" not in low, f"Unbounded IN clause found: {stmt}"
        assert "join gl_transaction" in low and "join journal" in low
        assert len(params) == 3

    # Verify #105(a): 1920 (EIENDEL) and 6800 (KOSTNAD) fell back to 3000 (INNTEKT); 3010 kept.
    async with sessions() as db:
        by_code = {
            p.product_number: p.sales_account_number
            for p in await db.scalars(select(Product).where(Product.company_id == cid))
        }
        assert by_code == {"P-BANK": "3000", "P-COST": "3000", "P-OK": "3010"}


# --- #76 & #77: Empty manifest orgnr, Year 2+ IB carryforward & dual-role parties ----


@pytest.mark.asyncio
async def test_f76_f77_regnskap_dump_orgnr_year2_ib_and_dual_role_parties(
    db_env: DbEnv,
) -> None:
    """#76: empty manifest orgnr never adopts target orgnr;
    #77: Year 2+ reversed IB preserves prior balances + P&L, dual-role parties scoped cleanly.
    """
    _, sessions = db_env

    # #76: Empty manifest orgnr without selskap.json (and with org_form=AS) stays "".
    for include_selskap, co_data in (
        (False, {"name": "Privat Profil", "orgnr": ""}),
        (True, {"name": "Mangler Orgnr AS", "orgnr": "", "org_form": "AS"}),
    ):
        raw_no_org = _make_dump_zip(
            company_data=co_data,
            include_selskap=include_selskap,
            vouchers=[
                _dv(
                    f"{THIS_YEAR}-1",
                    THIS_YEAR,
                    f"{THIS_YEAR}-01-10",
                    [_dl("1920", "100.00"), _dl("3000", credit="100.00")],
                )
            ],
        )
        parsed = regnskap_dump.parse_regnskap_dump_zip(
            raw_no_org, company_orgnr=ORGNR, company_name="Target AS"
        )
        assert parsed[0].balances.orgnr == ""

    async with sessions() as db:
        _, as_comp = await _seed_company(db, orgnr=ORGNR, name="Target AS")
        _, priv_comp = await _seed_company(db, orgnr=None, name="Privat", is_private=True)
        with pytest.raises(SaftWrongCompanyError):
            opening_import.check_company(as_comp, "", "Privat Profil")
        opening_import.check_company(priv_comp, "", "Privat Profil")

    # #77(a): Year 2+ reversed IB voucher pair (net 0) must preserve Year 1->Year 2 balances + P&L.
    y1, y2 = LAST_YEAR, THIS_YEAR
    parties_2yr = [
        {
            "party_key": "cust:1",
            "party_type": "customer",
            "party_number": "1001",
            "name": "Kunde En AS",
        },
        {
            "party_key": "cust:2",
            "party_type": "customer",
            "party_number": "1002",
            "name": "Midlertidig AS",
        },
    ]
    vouchers_2yr = [
        _dv(
            f"IB-{y1}-1",
            y1,
            f"{y1}-01-01",
            [
                _dl("1920", "10000.00"),
                _dl("1500", "2000.00", pkey="cust:1", ptype="customer"),
                _dl("2050", credit="12000.00"),
            ],
            jcode="IB",
        ),
        _dv(
            f"M-{y1}-1",
            y1,
            f"{y1}-06-15",
            [
                _dl("1920", "5000.00"),
                _dl("1500", "1000.00", pkey="cust:1", ptype="customer"),
                _dl("3000", credit="6000.00"),
            ],
            jcode="SALG",
        ),
        # Reversed Year 2 IB pair (left behind after importing an earlier year via saft/move):
        _dv(
            f"IB-{y2}-1",
            y2,
            f"{y2}-01-01",
            [
                _dl("1920", "8000.00"),
                _dl("1500", "500.00", pkey="cust:2", ptype="customer"),
                _dl("2050", credit="8500.00"),
            ],
            jcode="IB",
        ),
        _dv(
            f"IB-{y2}-2",
            y2,
            f"{y2}-01-01",
            [
                _dl("1920", credit="8000.00"),
                _dl("1500", credit="500.00", pkey="cust:2", ptype="customer"),
                _dl("2050", "8500.00"),
            ],
            jcode="IB",
        ),
        _dv(
            f"M-{y2}-1",
            y2,
            f"{y2}-02-10",
            [_dl("1920", "250.00"), _dl("3000", credit="250.00")],
            jcode="SALG",
        ),
    ]
    raw_2yr = _make_dump_zip(
        manifest_overrides={"fiscal_years": [y1, y2]},
        parties=parties_2yr,
        vouchers=vouchers_2yr,
    )
    parsed_2yr = regnskap_dump.parse_regnskap_dump_zip(
        raw_2yr, company_orgnr=ORGNR, company_name="Wave15 AS"
    )
    y2_bal = parsed_2yr[1].balances
    y2_acc_ob = {a.account_id: a.opening for a in y2_bal.accounts}
    assert y2_acc_ob["1920"] == Decimal("15000.00")
    assert y2_acc_ob["1500"] == Decimal("3000.00")
    assert y2_acc_ob["2050"] == Decimal("-18000.00")
    assert y2_acc_ob["3000"] == ZERO
    y2_parties = {(p.kind, p.party_id, p.account_id): p.opening for p in y2_bal.parties}
    assert y2_parties == {("kunde", "1001", "1500"): Decimal("3000.00")}

    # #77(b): Net non-zero Year 2 IB adjustment adds onto carried-forward balances.
    vouchers_2yr_adj = [
        *vouchers_2yr,
        _dv(
            f"IB-{y2}-3",
            y2,
            f"{y2}-01-01",
            [_dl("1920", "500.00"), _dl("2050", credit="500.00")],
            jcode="IB",
        ),
    ]
    raw_2yr_adj = _make_dump_zip(
        manifest_overrides={"fiscal_years": [y1, y2]},
        parties=parties_2yr,
        vouchers=vouchers_2yr_adj,
    )
    parsed_adj = regnskap_dump.parse_regnskap_dump_zip(
        raw_2yr_adj, company_orgnr=ORGNR, company_name="Wave15 AS"
    )
    adj_ob = {a.account_id: a.opening for a in parsed_adj[1].balances.accounts}
    assert adj_ob["1920"] == Decimal("15500.00") and adj_ob["2050"] == Decimal("-18500.00")

    # #77(c): Dual-role ("both"/"begge") parties in stored_party_ob AND IB vouchers.
    raw_stored_dual = _make_dump_zip(
        manifest_overrides={"fiscal_years": [THIS_YEAR]},
        accounts=[
            {"number": "1920", "name": "Bank", "opening_balances": {str(THIS_YEAR): "1500.00"}},
            {"number": "2400", "name": "Lev", "opening_balances": {str(THIS_YEAR): "-1500.00"}},
        ],
        parties=[
            {
                "party_key": "both:42",
                "party_type": "both",
                "party_number": "42",
                "name": "Dobbel Part AS",
                "balance_account": "2400",
                "opening_balances": {str(THIS_YEAR): "-1500.00"},
            }
        ],
    )
    parsed_stored = regnskap_dump.parse_regnskap_dump_zip(
        raw_stored_dual, company_orgnr=ORGNR, company_name="Wave15 AS"
    )
    assert [
        (p.kind, p.party_id, p.account_id, p.opening) for p in parsed_stored[0].balances.parties
    ] == [("leverandor", "42", "2400", Decimal("-1500.00"))]

    raw_ib_dual = _make_dump_zip(
        manifest_overrides={"fiscal_years": [THIS_YEAR]},
        parties=[
            {
                "party_key": "begge:99",
                "party_type": "begge",
                "party_number": "99",
                "name": "Begge AS",
            }
        ],
        vouchers=[
            _dv(
                f"IB-{THIS_YEAR}-1",
                THIS_YEAR,
                f"{THIS_YEAR}-01-01",
                [
                    _dl("1500", "4000.00", pkey="begge:99", ptype="begge"),
                    _dl("2400", credit="2500.00", pkey="begge:99", ptype="begge"),
                    _dl("2050", credit="1500.00"),
                ],
                jcode="IB",
            )
        ],
    )
    parsed_ib_dual = regnskap_dump.parse_regnskap_dump_zip(
        raw_ib_dual, company_orgnr=ORGNR, company_name="Wave15 AS"
    )
    ib_party_map = {
        (p.kind, p.party_id, p.account_id): p.opening for p in parsed_ib_dual[0].balances.parties
    }
    assert ib_party_map == {
        ("kunde", "99", "1500"): Decimal("4000.00"),
        ("leverandor", "99", "2400"): Decimal("-2500.00"),
    }
    # Verify opening_import accepts both 1500 and 2400 subledgers without reskontro_avviker.
    async with sessions() as db:
        _, comp_dual = await _seed_company(db, orgnr=ORGNR, name="Wave15 AS")
        op = await opening_import.from_balances(
            db, company=comp_dual, found=parsed_ib_dual[0].balances
        )
        codes = {f.code for f in op.review.findings}
        assert "reskontro_avviker" not in codes


# --- #78: xlsx_export party_names scoped by (PartyKind, party_id) --------------------


def test_f78_xlsx_export_party_names_scoped_by_kind() -> None:
    """#78: Customer and supplier sharing party_id must not overwrite each other on Hovedbok."""
    addr = export.Address("Gate 1", "0150", "Oslo", "NO")
    bal0 = export.Balance()
    cust = export.PartyEntry(
        export.PartyKind.CUSTOMER,
        "100",
        "Kunde Nord AS",
        "910000047",
        addr,
        "1500",
        bal0,
        export.Balance(debit=Decimal("1000.00")),
    )
    supp = export.PartyEntry(
        export.PartyKind.SUPPLIER,
        "100",
        "Leverandør Sør AS",
        "910000055",
        addr,
        "2400",
        bal0,
        export.Balance(credit=Decimal("600.00")),
    )
    d315 = date(THIS_YEAR, 3, 15)
    entry = export.Entry(
        "GL-1",
        3,
        THIS_YEAR,
        d315,
        d315,
        datetime(THIS_YEAR, 3, 15, 10, 0, tzinfo=UTC),
        "Felles ID",
        "GL",
        None,
        (
            export.Line("1", "1500", "Kundekrav", Decimal("1000.00"), ZERO, customer_id="100"),
            export.Line("2", "2400", "Leverandørgjeld", ZERO, Decimal("600.00"), supplier_id="100"),
            export.Line("3", "3000", "Salg", ZERO, Decimal("400.00")),
        ),
    )
    audit = export.AuditFile(
        year=THIS_YEAR,
        start=date(THIS_YEAR, 1, 1),
        end=date(THIS_YEAR, 12, 31),
        created_at=datetime(THIS_YEAR, 4, 1, 12, 0, tzinfo=UTC),
        software_version="1.0",
        company=export.CompanyHeader(ORGNR, "Wave15 AS", addr, "Ola Nordmann", None, None, True),
        accounts=(
            export.GLAccount(
                "1500",
                "Kundefordringer",
                "balanseverdiForOmloepsmiddel",
                "1500",
                None,
                bal0,
                export.Balance(debit=Decimal("1000.00")),
            ),
            export.GLAccount(
                "2400",
                "Leverandørgjeld",
                "kortsiktigGjeld",
                "2400",
                None,
                bal0,
                export.Balance(credit=Decimal("600.00")),
            ),
            export.GLAccount(
                "3000",
                "Salgsinntekt",
                "salgsinntekt",
                "3000",
                None,
                bal0,
                export.Balance(credit=Decimal("400.00")),
            ),
        ),
        parties=(cust, supp),
        journals=(export.JournalEntries("GL", "Hovedbok", "GL", (entry,)),),
    )
    sheets = {s.name: s.rows for s in xlsx_reader.read_xlsx(xlsx_export.build_workbook(audit))}
    part_by_acct = {row[4]: row[7] for row in sheets["Hovedbok"][1:-1]}
    assert part_by_acct["1500"] == "100 Kunde Nord AS"
    assert part_by_acct["2400"] == "100 Leverandør Sør AS"


# --- #79: Duplicate voucher_no suffix collision & TaxPercentage validation -----------


@pytest.mark.asyncio
async def test_f79_planner_unique_voucher_no_and_tax_percentage_bounds(db_env: DbEnv) -> None:
    """#79: allocated_numbers avoids duplicate voucher_no collisions; negative or >=100000
    TaxPercentage is rejected in both reader/parser.py and voucher_import/planner.py.
    """
    _, sessions = db_env
    on = date(THIS_YEAR, 4, 1)

    def _pair_lines() -> tuple[SourceLine, ...]:
        return (
            SourceLine("1", "1920", "Bank", Decimal("100.00"), on, None, None, ()),
            SourceLine("2", "3000", "Salg", Decimal("-100.00"), on, None, None, ()),
        )

    bal = _bal(
        date(THIS_YEAR, 1, 1),
        date(THIS_YEAR, 12, 31),
        (
            SourceAccount("1920", "Bank", None, None, ZERO, ZERO),
            SourceAccount("3000", "Salg", None, None, ZERO, ZERO),
        ),
        tax_codes={"3": "3"},
    )
    # Test both collision orderings: ("10", "10-2", "10") and ("20", "20", "20-2").
    txs = (
        SourceTransaction("10", THIS_YEAR, on, on, "A1", None, _pair_lines(), journal_id="GL"),
        SourceTransaction("10-2", THIS_YEAR, on, on, "A2", None, _pair_lines(), journal_id="GL"),
        SourceTransaction("10", THIS_YEAR, on, on, "A3", None, _pair_lines(), journal_id="GL"),
        SourceTransaction("20", THIS_YEAR, on, on, "B1", None, _pair_lines(), journal_id="GL"),
        SourceTransaction("20", THIS_YEAR, on, on, "B2", None, _pair_lines(), journal_id="GL"),
        SourceTransaction("20-2", THIS_YEAR, on, on, "B3", None, _pair_lines(), journal_id="GL"),
    )
    entries = SaftEntries(balances=bal, transactions=txs)
    async with sessions() as db:
        user, comp = await _seed_company(db)
        planned = await voucher_planner.plan(db, company=comp, found=entries, require_opening=False)
        nos = [v.voucher_no for v in planned.vouchers]
        assert len(nos) == 6 and len(set(nos)) == 6, f"Duplicate voucher_no emitted: {nos}"
        assert all(len(n) <= 64 for n in nos)
        # Posting must succeed cleanly without IntegrityError.
        posted = await voucher_poster.post(
            db,
            company=comp,
            found=entries,
            til=None,
            created_by_user_id=user.id,
            planned=planned,
        )
        assert posted.posted == 6

    # reader/parser.py must reject negative, >= 100000, and rounding-overflow TaxPercentage.
    for bad_pct in ("-25", "-0.01", "100000", "99999.99999", "999999"):
        tx_xml = (
            "<Journal><JournalID>GL</JournalID><Transaction>"
            f"<TransactionID>1</TransactionID><TransactionDate>{THIS_YEAR}-04-01</TransactionDate>"
            "<Line><RecordID>1</RecordID><AccountID>1920</AccountID>"
            "<DebitAmount><Amount>125.00</Amount></DebitAmount></Line>"
            "<Line><RecordID>2</RecordID><AccountID>3000</AccountID>"
            "<CreditAmount><Amount>100.00</Amount></CreditAmount>"
            f"<TaxInformation><TaxCode>3</TaxCode><TaxPercentage>{bad_pct}</TaxPercentage>"
            "<TaxBase>100.00</TaxBase><CreditTaxAmount><Amount>25.00</Amount></CreditTaxAmount>"
            "</TaxInformation></Line></Transaction></Journal>"
        )
        with pytest.raises(InvalidSaftFileError, match="mva-satsen"):
            reader.read_entries_bytes(_saft_xml(tx_xml=tx_xml))

    # voucher_import/planner.py must also block invalid TaxPercentage on direct/non-XML SaftEntries.
    for bad_dec in (Decimal("-25"), Decimal("100000"), Decimal("99999.99999")):
        bad_tx = SourceTransaction(
            "99",
            THIS_YEAR,
            on,
            on,
            "Bad VAT",
            None,
            (
                SourceLine("1", "1920", "Bank", Decimal("125.00"), on, None, None, ()),
                SourceLine(
                    "2",
                    "3000",
                    "Salg",
                    Decimal("-100.00"),
                    on,
                    None,
                    None,
                    (SourceTax("3", bad_dec, Decimal("100.00"), ZERO, Decimal("25.00")),),
                ),
                SourceLine("3", "2700", "MVA", Decimal("-25.00"), on, None, None, ()),
            ),
        )
        async with sessions() as db:
            _, comp2 = await _seed_company(db)
            bad_plan = await voucher_planner.plan(
                db,
                company=comp2,
                found=SaftEntries(balances=bal, transactions=(bad_tx,)),
                require_opening=False,
            )
            assert not bad_plan.postable
            assert any(f.code == "ugyldig_mva_sats" for f in bad_plan.findings)


# --- #80: move preview period-lock on standing.transaction_date & bank dedup ---------


@pytest.mark.asyncio
async def test_f80_move_preview_period_lock_and_bank_finding_dedup(db_env: DbEnv) -> None:
    """#80: Preview enforces period lock on standing.transaction_date for action replace & none,
    and deduplicates bankkonto_utenfor_1920 case-insensitively against bankkonto_merket.
    """
    _, sessions = db_env

    # Part A: Standing IB in THIS_YEAR with locked period (THIS_YEAR, 1) -> preview must fail
    # with PeriodLockedError when importing LAST_YEAR for both action="replace" and action="none".
    async with sessions() as db:
        user, comp = await _seed_company(db, first_year=THIS_YEAR)
        await opening_service.post_opening(
            db,
            company=comp,
            lines=[
                opening_service.OpeningLineInput("1920", debit=Decimal("1000.00"), credit=ZERO),
                opening_service.OpeningLineInput("2050", debit=ZERO, credit=Decimal("1000.00")),
            ],
            created_by_user_id=user.id,
        )
        await period_locks.lock_month(db, company=comp, year=THIS_YEAR, month=1, user_id=user.id)
        await db.commit()
        cid, uid = comp.id, user.id

    def _prior_source(opening_amt: Decimal) -> SourceFile:
        bal = _bal(
            date(LAST_YEAR, 1, 1),
            date(LAST_YEAR, 12, 31),
            (
                SourceAccount("1920", "Bank", None, None, opening_amt, opening_amt),
                SourceAccount("2050", "Egenkapital", None, None, -opening_amt, -opening_amt),
            ),
        )

        async def _load() -> SaftEntries:
            return SaftEntries(balances=bal, transactions=())

        return SourceFile(name=f"saft_{LAST_YEAR}.xml", balances_only=bal, load_entries=_load)

    for opening_amt in (Decimal("500.00"), ZERO):  # action="replace", then action="none"
        async with sessions() as db:
            comp = await _co(db, cid)
            with pytest.raises(PeriodLockedError):
                await move.apply(
                    db,
                    company=comp,
                    files=[_prior_source(opening_amt)],
                    created_by_user_id=uid,
                    may_chart=True,
                    preview=True,
                )
            await db.rollback()

    # Part B: Preview with may_chart=True and bank account on non-1920 account 2390 ->
    # bankkonto_merket is emitted and bankkonto_utenfor_1920 is deduplicated (not emitted).
    async with sessions() as db:
        user_b, comp_b = await _seed_company(db, first_year=THIS_YEAR)
        if (
            await db.scalar(
                select(Account).where(
                    Account.company_id == comp_b.id, Account.account_number == "2390"
                )
            )
            is None
        ):
            db.add(
                Account(
                    company_id=comp_b.id,
                    account_number="2390",
                    description="Driftskreditt",
                    account_type=AccountType.GJELD,
                    is_active=True,
                    is_bank_account=False,
                )
            )
        await db.commit()
        cid_b, uid_b = comp_b.id, user_b.id

    bank_no = "12345678901"
    bal_bank = _bal(
        date(THIS_YEAR, 1, 1),
        date(THIS_YEAR, 12, 31),
        (
            SourceAccount(
                "2390",
                f"Driftskreditt {bank_no}",
                None,
                None,
                Decimal("2500.00"),
                Decimal("2500.00"),
            ),
            SourceAccount(
                "2050", "Egenkapital", None, None, Decimal("-2500.00"), Decimal("-2500.00")
            ),
        ),
        bank_accounts=(bank_no,),
        bank_details=(SourceBankAccount(bank_no, "Driftskreditt", "2390"),),
    )

    async def _load_bank() -> SaftEntries:
        return SaftEntries(balances=bal_bank, transactions=())

    async with sessions() as db:
        comp_b = await _co(db, cid_b)
        report = await move.apply(
            db,
            company=comp_b,
            files=[
                SourceFile(
                    name=f"saft_{THIS_YEAR}.xml",
                    balances_only=bal_bank,
                    load_entries=_load_bank,
                )
            ],
            created_by_user_id=uid_b,
            may_chart=True,
            preview=True,
        )
        await db.rollback()
    finding_codes = [yf.finding.code for yf in report.findings]
    assert "bankkonto_merket" in finding_codes
    assert "bankkonto_utenfor_1920" not in finding_codes


# --- #105(b,c,d): compare range, tripletex backslash/empty Bilagsår, archives --------


@pytest.mark.asyncio
async def test_f105_compare_tripletex_csv_and_archives(db_env: DbEnv) -> None:
    """#105(b): compare rejects multi-year & inverted ranges;
    #105(c): tripletex_csv handles \\ ZIP paths & empty Bilagsår fallback;
    #105(d): reader/archives reports without_saft on a lone non-SAF-T XML inside a ZIP.
    """
    _, sessions = db_env

    # #105(b): compare() rejects multi-year (2025-01-01..2026-06-30) and inverted ranges.
    async with sessions() as db:
        _, comp = await _seed_company(db, first_year=LAST_YEAR)
        for bad_start, bad_end in (
            (date(LAST_YEAR, 1, 1), date(THIS_YEAR, 6, 30)),
            (date(THIS_YEAR, 1, 1), date(LAST_YEAR, 12, 31)),
        ):
            bad_bal = _bal(bad_start, bad_end)
            with pytest.raises(SaftWrongYearError, match="ett regnskapsår"):
                await compare.compare(
                    db, company=comp, found=SaftEntries(balances=bad_bal, transactions=())
                )

    # #105(c): Backslash paths in Tripletex ZIP & empty Bilagsår VAT cross-join fallback.
    assert tripletex_csv.is_tripletex_subledger_filename(
        f"{THIS_YEAR}\\Kundespesifikasjon (reskontro) - (Mars {THIS_YEAR}).csv"
    )
    konto_csv = (
        "Bilagsnummer;Bilagsår;Dato;Kontonummer;Kontonavn;Beløp;Mva-kode;Mva-beløp;"
        "Kunde organisasjonsnummer\n"
        f"10;;{THIS_YEAR}-03-10;1500;Kundefordringer;1250,00;;;\n"
        f"10;;{THIS_YEAR}-03-10;3000;Salg;-1000,00;;;\n"
        f"10;;{THIS_YEAR}-03-10;2700;Utgående mva;-250,00;;;\n"
    ).encode("cp1252")
    bilag_csv = (
        "Bilagsnummer;Bilagsår;Dato;Kontonummer;Kontonavn;Beløp;Mva-kode;Mva Navn\n"
        f"10;;{THIS_YEAR}-03-10;3000;Salg;-1000,00;3;Utgående mva høy sats\n"
    ).encode("cp1252")
    sub_csv = (
        "Bilagsnummer;Bilagsår;Dato;Kontonummer;Kontonavn;Beløp;Mva-beløp;"
        "Kunde organisasjonsnummer\n"
        f"10;;{THIS_YEAR}-03-10;1500;Kundefordringer;1250,00;0,00;910000047\n"
    ).encode("cp1252")

    win_zip = _zip_bytes(
        {
            f"{THIS_YEAR}\\Kontospesifikasjon (hovedbok) - (Mars {THIS_YEAR}).csv": konto_csv,
            f"{THIS_YEAR}\\Bilagsoversikt (journal) - (Mars {THIS_YEAR}).csv": bilag_csv,
            f"{THIS_YEAR}\\Kundespesifikasjon (reskontro) - (Mars {THIS_YEAR}).csv": sub_csv,
        }
    )
    with zipfile.ZipFile(io.BytesIO(win_zip)) as zf:
        assert tripletex_csv.is_tripletex_dump_zip(zf)

    parsed_tx = tripletex_csv.parse_tripletex_zip(
        win_zip, company_orgnr=ORGNR, company_name="Wave15 AS"
    )
    assert len(parsed_tx) == 1 and len(parsed_tx[0].transactions) == 1
    tx10 = parsed_tx[0].transactions[0]
    # Subledger backslash path was skipped -> exactly 3 lines (no duplicate 1500 line).
    assert len(tx10.lines) == 3
    # Empty Bilagsår fallback cross-joined Mva-kode "3" from Bilagsoversikt onto account 3000.
    line_3000 = next(ln for ln in tx10.lines if ln.account_id == "3000")
    assert line_3000.taxes and line_3000.taxes[0].code == "3"
    assert line_3000.taxes[0].credit_tax == Decimal("250.00")

    # #105(d): Lone non-SAF-T XML inside a ZIP without nested SAF-T ZIP reports without_saft.
    ehf_with_pdf = _zip_bytes(
        {
            "faktura.xml": "<Invoice><ID>1</ID></Invoice>",
            "kvittering.pdf": PDF_BYTES,
        }
    )
    with (
        pytest.raises(InvalidSaftFileError, match="har dokumenter, men ingen SAF-T-fil"),
        saft_archives._xml_stream(io.BytesIO(ehf_with_pdf)),
    ):
        pass

    ehf_alone = _zip_bytes({"faktura.xml": "<Invoice><ID>1</ID></Invoice>"})
    with (
        pytest.raises(InvalidSaftFileError, match="har ingen SAF-T-fil i seg"),
        saft_archives._xml_stream(io.BytesIO(ehf_alone)),
    ):
        pass
