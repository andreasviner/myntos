"""Wave 14 regression tests for api/v1 abort cleanup, lock-free I/O, i18n, and stale ORM reloads."""

from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import io
import threading
from collections.abc import Callable, Coroutine, Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos import ext
from myntos.api.deps import (
    get_document_storage,
    get_mailer,
    get_working_files,
)
from myntos.api.v1 import (
    _altinn_inflight,
    arsoppgjor,
    avstemming,
    import_detect,
    mva_feedback,
    saft,
    saft_import,
    saft_innlesing,
    saft_vedlegg,
)
from myntos.api.v1.bank import pdf_statements
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import agent_keys
from myntos.auth.operator import new_key
from myntos.core.config import get_settings
from myntos.core.mail import Delivery, Mail
from myntos.db.session import has_uncommitted_writes, release_db_before_io, run_uninterruptible
from myntos.domain.avstemming import export as avstemming_export
from myntos.domain.bank import camt, pdf_import
from myntos.domain.feedback.models import (
    Feedback,
    FeedbackKind,
    FeedbackSource,
    FeedbackStatus,
)
from myntos.domain.ledger import opening_pdf
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company
from myntos.integrations.altinn.instances import DataElement, Instance, InstanceRef
from myntos.integrations.skatteetaten.mva import MvaFeedback
from myntos.saft import detect, export, jobs, reader, repatriation, xlsx_export
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.models import SaftImport
from myntos.storage.base import ObjectNotFoundError
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.working import LocalWorkingStore
from tests.conftest import agent_header, register, write
from tests.test_cashflow_api import create_company
from tests.test_saft_import import ORGNR, saft_file

ORG_WAVE14 = "910000101"
_MINIMAL_PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF\n"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _storage(client: TestClient) -> LocalDocumentStorage:
    app: Any = client.app
    storage: LocalDocumentStorage = app.dependency_overrides[get_document_storage]()
    return storage


def _working(client: TestClient) -> LocalWorkingStore:
    app: Any = client.app
    working: LocalWorkingStore = app.dependency_overrides[get_working_files]()
    return working


def _on_loop[T](client: TestClient, func: Callable[[], Coroutine[Any, Any, T]]) -> T:
    portal = client.portal
    assert portal is not None, "helper needs TestClient inside its with-block"
    return cast("T", portal.call(func))


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORG_WAVE14,
    name: str = "Wave14 Sikkerhet AS",
    ki_enabled: bool = False,
) -> int:
    session = register(client, email=email, full_name="Wave14 Sikkerhet")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=orgnr, name=name)
    cid = int(company["id"])
    if ki_enabled:
        sessions = _sessions(client)

        async def _enable_ki() -> None:
            async with sessions() as db:
                await db.execute(update(Company).where(Company.id == cid).values(ki_enabled=True))
                await db.commit()

        _on_loop(client, _enable_ki)
    return cid


@pytest.fixture
def operator_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key, digest = new_key()
    monkeypatch.setenv("OPERATOR_KEY_SHA256", digest)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


# --- #2: saft_innlesing & saft_vedlegg CancelledError rollback-before-forget ---


def test_saft_innlesing_upload_cancels_rolls_back_before_forget_uninterruptibly(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#2: CancelledError during SAF-T upload rolls back DB strictly before jobs.forget."""
    cid = _setup_company(client, email="wave14-saft-cancel@example.no", orgnr=ORGNR)
    working = _working(client)
    sessions = _sessions(client)

    events: list[str] = []
    tx_at_forget: list[bool] = []
    forgotten_keys: list[list[str]] = []
    seen_db: list[AsyncSession] = []

    orig_create = jobs.create
    orig_forget = jobs.forget

    async def _spy_create(db: AsyncSession, *args: Any, **kwargs: Any) -> SaftImport:
        seen_db.append(db)
        return await orig_create(db, *args, **kwargs)

    async def _cancel_response(*_args: Any, **_kwargs: Any) -> Any:
        assert seen_db and seen_db[0].in_transaction()
        raise asyncio.CancelledError

    async def _spy_forget(store: Any, keys: list[str]) -> None:
        events.append("jobs.forget")
        tx_at_forget.append(seen_db[0].in_transaction())
        forgotten_keys.append(list(keys))
        await orig_forget(store, keys)

    async def _spy_uninterruptible(coro: Any) -> Any:
        events.append("run_uninterruptible")
        return await run_uninterruptible(coro)

    monkeypatch.setattr(jobs, "create", _spy_create)
    monkeypatch.setattr(saft_innlesing, "_response", _cancel_response)
    monkeypatch.setattr(jobs, "forget", _spy_forget)
    monkeypatch.setattr(saft_innlesing, "run_uninterruptible", _spy_uninterruptible)

    xml_bytes = saft_file(year=2025)
    with pytest.raises((asyncio.CancelledError, concurrent.futures.CancelledError)):
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/saft/innlesing",
            files={"files": ("saft-2025.xml", xml_bytes, "application/xml")},
        )

    assert events == ["run_uninterruptible", "run_uninterruptible", "jobs.forget"]
    assert tx_at_forget == [False]
    assert len(forgotten_keys) == 1 and len(forgotten_keys[0]) == 1

    async def _verify_clean() -> None:
        async with sessions() as db:
            rows = list(await db.scalars(select(SaftImport).where(SaftImport.company_id == cid)))
            assert rows == []
        # Working file must be gone from storage.
        with pytest.raises(ObjectNotFoundError):
            await working.load(forgotten_keys[0][0])

    _on_loop(client, _verify_clean)


def test_saft_vedlegg_upload_cancels_rolls_back_before_forget_uninterruptibly(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#2: CancelledError during printout upload rolls back DB strictly before jobs.forget."""
    cid = _setup_company(client, email="wave14-vedlegg-cancel@example.no")
    working = _working(client)
    sessions = _sessions(client)

    events: list[str] = []
    tx_at_forget: list[bool] = []
    forgotten_keys: list[list[str]] = []
    seen_db: list[AsyncSession] = []

    orig_create = jobs.create
    orig_forget = jobs.forget

    async def _spy_create(db: AsyncSession, *args: Any, **kwargs: Any) -> SaftImport:
        seen_db.append(db)
        return await orig_create(db, *args, **kwargs)

    async def _cancel_response(*_args: Any, **_kwargs: Any) -> Any:
        assert seen_db and seen_db[0].in_transaction()
        raise asyncio.CancelledError

    async def _spy_forget(store: Any, keys: list[str]) -> None:
        events.append("jobs.forget")
        tx_at_forget.append(seen_db[0].in_transaction())
        forgotten_keys.append(list(keys))
        await orig_forget(store, keys)

    async def _spy_uninterruptible(coro: Any) -> Any:
        events.append("run_uninterruptible")
        return await run_uninterruptible(coro)

    monkeypatch.setattr(jobs, "create", _spy_create)
    monkeypatch.setattr(saft_vedlegg, "_response", _cancel_response)
    monkeypatch.setattr(jobs, "forget", _spy_forget)
    monkeypatch.setattr(saft_vedlegg, "run_uninterruptible", _spy_uninterruptible)

    with pytest.raises((asyncio.CancelledError, concurrent.futures.CancelledError)):
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/saft/vedlegg",
            files={"files": ("bilag-utskrift.pdf", _MINIMAL_PDF, "application/pdf")},
        )

    assert events == ["run_uninterruptible", "run_uninterruptible", "jobs.forget"]
    assert tx_at_forget == [False]
    assert len(forgotten_keys) == 1 and len(forgotten_keys[0]) == 1

    async def _verify_clean() -> None:
        async with sessions() as db:
            rows = list(await db.scalars(select(SaftImport).where(SaftImport.company_id == cid)))
            assert rows == []
        with pytest.raises(ObjectNotFoundError):
            await working.load(forgotten_keys[0][0])

    _on_loop(client, _verify_clean)


# --- #82: bank/pdf_statements & saft_import KI dirty-write release + FX release ---


def test_pdf_bank_ai_extractor_releases_dirty_ki_usage_and_preview_releases_before_fx(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#82: _build_ai_extractor commits KI usage & preview_pdf_statement releases DB before FX."""
    monkeypatch.setattr(ext, "has_ki_plugin", lambda: True)
    cid = _setup_company(
        client,
        email="wave14-pdf-bank@example.no",
        ki_enabled=True,
    )
    sessions = _sessions(client)

    # 1) Direct test of _build_ai_extractor committing a dirty KI-usage write and
    #    rolling back on failure so subsequent release_db_before_io calls succeed.
    async def _test_extractor_commit_and_rollback() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            extractor = pdf_statements._build_ai_extractor(db, company)
            assert extractor is not None

            async def _dirty_extract(
                session: AsyncSession, company_id: int, **_kw: Any
            ) -> str | None:
                await session.execute(
                    update(Company)
                    .where(Company.id == company_id)
                    .values(name="Wave14 Sikkerhet AS")
                )
                assert has_uncommitted_writes(session)
                return '{"transactions": []}'

            monkeypatch.setattr(ext, "complete_structured_extraction", _dirty_extract)
            out = await extractor("dummy statement text")
            assert out == '{"transactions": []}'
            assert not has_uncommitted_writes(db)
            assert not db.in_transaction()
            assert await release_db_before_io(db) is True

            async def _failing_extract(
                session: AsyncSession, company_id: int, **_kw: Any
            ) -> str | None:
                await session.execute(
                    update(Company)
                    .where(Company.id == company_id)
                    .values(name="Should Never Commit AS")
                )
                raise RuntimeError("upstream KI outage")

            monkeypatch.setattr(ext, "complete_structured_extraction", _failing_extract)
            with pytest.raises(RuntimeError, match="upstream KI outage"):
                await extractor("dummy statement text")
            assert not db.in_transaction()
            refreshed = await db.scalar(
                select(Company).where(Company.id == cid).execution_options(populate_existing=True)
            )
            assert refreshed is not None and refreshed.name == "Wave14 Sikkerhet AS"

    _on_loop(client, _test_extractor_commit_and_rollback)

    # 2) End-to-end preview_pdf_statement: verify release_db_before_io runs
    #    right before _resolve_pdf_fx even when KI fallback wrote to db.
    call_order: list[str] = []
    orig_resolve_fx = pdf_statements._resolve_pdf_fx

    async def _spy_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        result = await release_db_before_io(db, commit_dirty=commit_dirty)
        call_order.append(f"release:{result}:dirty={commit_dirty}")
        return result

    async def _fake_parse(
        content: bytes,
        *,
        default_currency: str = camt.NOK,
        ai_extract_fn: Any = None,
    ) -> pdf_import.ParsedPdfStatement:
        assert ai_extract_fn is not None
        await ai_extract_fn("bank statement text")
        entry = camt.ParsedEntry(
            booking_date=date(2026, 2, 10),
            value_date=date(2026, 2, 10),
            amount=Decimal("100.00"),
            direction=CashFlowDirection.INN,
            currency="NOK",
            counterparty_name="Kunde AS",
            remittance="Faktura 1",
            kid=None,
            end_to_end_id=None,
            bank_reference=None,
            additional_info=None,
        )
        return pdf_import.ParsedPdfStatement(
            detected_bank="DNB",
            detected_account_number="12345678903",
            from_date=date(2026, 2, 1),
            to_date=date(2026, 2, 28),
            currency="NOK",
            opening_balance=Decimal("0.00"),
            closing_balance=Decimal("100.00"),
            has_verified_balance=True,
            extraction_method="ai_assisted",
            page_count=1,
            entries=(entry,),
            skipped_unbooked=0,
            warnings=(),
        )

    async def _spy_resolve_fx(*args: Any, **kwargs: Any) -> Any:
        call_order.append("resolve_fx")
        return await orig_resolve_fx(*args, **kwargs)

    async def _dirty_ki(session: AsyncSession, company_id: int, **_kw: Any) -> str | None:
        await session.execute(
            update(Company).where(Company.id == company_id).values(name="Wave14 Sikkerhet AS")
        )
        return '{"ok": true}'

    monkeypatch.setattr(pdf_statements, "release_db_before_io", _spy_release)
    monkeypatch.setattr(pdf_import, "validate_pdf_bytes", lambda _b: None)
    monkeypatch.setattr(pdf_import, "parse_pdf_statement", _fake_parse)
    monkeypatch.setattr(pdf_statements, "_resolve_pdf_fx", _spy_resolve_fx)
    monkeypatch.setattr(ext, "complete_structured_extraction", _dirty_ki)

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/pdf/forhandsvis",
        files={"file": ("kontoutskrift.pdf", _MINIMAL_PDF, "application/pdf")},
    )
    assert resp.status_code == 200, resp.text
    fx_idx = call_order.index("resolve_fx")
    assert fx_idx >= 1
    assert call_order[fx_idx - 1] == "release:True:dirty=False"
    assert "release:True:dirty=True" in call_order[:fx_idx]


def test_saft_opening_pdf_preview_releases_db_before_pdf_and_ki_extraction(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#82: preview_opening_balance_pdf releases DB before PDF read/parse and after KI usage."""
    monkeypatch.setattr(ext, "has_ki_plugin", lambda: True)
    cid = _setup_company(
        client,
        email="wave14-opening-pdf@example.no",
        ki_enabled=True,
    )
    events: list[str] = []

    async def _spy_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        ok = await release_db_before_io(db, commit_dirty=commit_dirty)
        events.append(f"release:{ok}:dirty={commit_dirty}")
        return ok

    async def _dirty_ki(session: AsyncSession, company_id: int, **_kw: Any) -> str | None:
        await session.execute(
            update(Company).where(Company.id == company_id).values(name="Wave14 Sikkerhet AS")
        )
        return '{"rows": []}'

    async def _fake_preview_pdf(
        content: bytes, *, ai_extract_fn: Any = None
    ) -> opening_pdf.OpeningPdfPreview:
        events.append("preview_opening_pdf")
        assert ai_extract_fn is not None
        await ai_extract_fn("sys", "usr")
        return opening_pdf.OpeningPdfPreview(
            balance_rows=(
                opening_pdf.ParsedPdfRow(
                    account_number="1920",
                    account_name="Bankinnskudd",
                    debit=Decimal("1000.00"),
                    credit=Decimal("0.00"),
                ),
                opening_pdf.ParsedPdfRow(
                    account_number="2000",
                    account_name="Aksjekapital",
                    debit=Decimal("0.00"),
                    credit=Decimal("1000.00"),
                ),
            ),
            income_statement_rows=(),
            total_debit=Decimal("1000.00"),
            total_credit=Decimal("1000.00"),
            difference=Decimal("0.00"),
            balanced=True,
            warnings=(),
            extraction_method="ki_fallback",
            page_count=1,
        )

    monkeypatch.setattr(saft_import, "release_db_before_io", _spy_release)
    monkeypatch.setattr(ext, "complete_structured_extraction", _dirty_ki)
    monkeypatch.setattr(opening_pdf, "preview_opening_pdf", _fake_preview_pdf)

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse/pdf/forhandsvis",
        files={"file": ("saldobalanse.pdf", _MINIMAL_PDF, "application/pdf")},
    )
    assert resp.status_code == 200, resp.text
    assert events == [
        "release:True:dirty=False",
        "preview_opening_pdf",
        "release:True:dirty=True",
    ]


# --- #83: release_db_before_io before threadpool work + off-loop SHA-256 ---


def test_saft_import_routes_release_db_before_threadpool_read(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#83: /saft/bilag/kontroll, /saft/bilag, and /saft/sammenligning release DB before _read."""
    cid = _setup_company(client, email="wave14-saft-read@example.no", orgnr=ORGNR)

    events: list[str] = []

    async def _spy_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        ok = await release_db_before_io(db, commit_dirty=commit_dirty)
        events.append(f"release:{ok}")
        return ok

    async def _spy_read(_file: Any) -> Any:
        events.append("read")
        raise InvalidSaftFileError("stoppet i test")

    monkeypatch.setattr(saft_import, "release_db_before_io", _spy_release)
    monkeypatch.setattr(saft_import, "_read", _spy_read)

    for path in (
        f"/api/v1/companies/{cid}/saft/bilag/kontroll",
        f"/api/v1/companies/{cid}/saft/bilag",
        f"/api/v1/companies/{cid}/saft/sammenligning",
    ):
        events.clear()
        resp = write(
            client,
            "POST",
            path,
            files={"file": ("export.xml", b"<AuditFile/>", "application/xml")},
        )
        assert resp.status_code == 422, resp.text
        assert events == ["release:True", "read"], f"unexpected order on {path}: {events}"


def test_arsoppgjor_read_saft_releases_db_and_hashes_in_threadpool_and_closing_split(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#83: read_saft releases DB, hashes in worker thread, and closing split keeps _today hook."""
    cid = _setup_company(client, email="wave14-arsoppgjor@example.no", orgnr=ORGNR)

    events: list[str] = []
    worker_threads: list[int] = []
    main_thread = threading.get_ident()
    orig_helper = arsoppgjor._read_and_hash_saft

    async def _spy_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        ok = await release_db_before_io(db, commit_dirty=commit_dirty)
        events.append(f"release:{ok}")
        return ok

    def _spy_helper(stream: Any) -> tuple[reader.SaftBalances, str]:
        events.append("read_and_hash")
        worker_threads.append(threading.get_ident())
        return orig_helper(stream)

    monkeypatch.setattr(arsoppgjor, "release_db_before_io", _spy_release)
    monkeypatch.setattr(arsoppgjor, "_read_and_hash_saft", _spy_helper)

    xml_bytes = saft_file(year=date.today().year)
    expected_sha = hashlib.sha256(xml_bytes).hexdigest()
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse/saft",
        files={"file": ("ib.xml", xml_bytes, "application/xml")},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["source_sha256"] == expected_sha
    assert events == ["release:True", "read_and_hash"]
    assert len(worker_threads) == 1 and worker_threads[0] != main_thread

    # Verify arsoppgjor_closing split preserves endpoints & _today monkeypatchability.
    years_resp = client.get(f"/api/v1/companies/{cid}/regnskapsaar")
    assert years_resp.status_code == 200, years_resp.text
    assert len(years_resp.json()) >= 1
    first_year = int(years_resp.json()[0]["year"])

    monkeypatch.setattr(arsoppgjor, "_today", lambda: date(first_year + 1, 2, 1))
    plan_resp = client.get(f"/api/v1/companies/{cid}/arsavslutning?aar={first_year}")
    assert plan_resp.status_code == 200, plan_resp.text
    codes = {f["code"] for f in plan_resp.json()["findings"]}
    assert "aaret_er_ikke_over" not in codes


def test_import_detect_releases_db_before_form_and_threadpool(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#83: detect_import_files releases DB before multipart form read and detect.detect_file."""
    cid = _setup_company(client, email="wave14-detect@example.no")
    events: list[str] = []
    orig_detect = detect.detect_file

    async def _spy_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        ok = await release_db_before_io(db, commit_dirty=commit_dirty)
        events.append(f"release:{ok}")
        return ok

    def _spy_detect(*args: Any, **kwargs: Any) -> Any:
        events.append("detect_file")
        return orig_detect(*args, **kwargs)

    monkeypatch.setattr(import_detect, "release_db_before_io", _spy_release)
    monkeypatch.setattr(detect, "detect_file", _spy_detect)

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/import/gjenkjenn",
        files={"files": ("saldobalanse.csv", b"Konto;Navn;Saldo\n1920;Bank;1000\n", "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    assert events == ["release:True", "detect_file"]


def test_saft_and_avstemming_exports_release_db_before_threadpool_build(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#83: saft.py & avstemming.py exports release DB before asyncio.to_thread builds."""
    cid = _setup_company(client, email="wave14-exports@example.no")
    this_year = date.today().year

    saft_events: list[str] = []
    orig_letter = repatriation.render_section_7_5_pdf
    orig_xlsx = xlsx_export.build_workbook
    orig_xml = export.build_xml

    async def _spy_saft_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        ok = await release_db_before_io(db, commit_dirty=commit_dirty)
        saft_events.append(f"release:{ok}")
        return ok

    def _spy_letter(*args: Any, **kwargs: Any) -> bytes:
        saft_events.append("render_section_7_5_pdf")
        return orig_letter(*args, **kwargs)

    def _spy_xlsx(*args: Any, **kwargs: Any) -> bytes:
        saft_events.append("build_workbook")
        return orig_xlsx(*args, **kwargs)

    def _spy_xml(*args: Any, **kwargs: Any) -> bytes:
        saft_events.append("build_xml")
        return orig_xml(*args, **kwargs)

    monkeypatch.setattr(saft, "release_db_before_io", _spy_saft_release)
    monkeypatch.setattr(repatriation, "render_section_7_5_pdf", _spy_letter)
    monkeypatch.setattr(xlsx_export, "build_workbook", _spy_xlsx)
    monkeypatch.setattr(export, "build_xml", _spy_xml)

    r_letter = client.get(f"/api/v1/companies/{cid}/eksport/paragraf-7-5?format=pdf")
    assert r_letter.status_code == 200, r_letter.text
    assert saft_events == ["release:True", "render_section_7_5_pdf"]

    saft_events.clear()
    r_xlsx = client.get(f"/api/v1/companies/{cid}/eksport/excel?year={this_year}")
    assert r_xlsx.status_code == 200, r_xlsx.text
    assert saft_events == ["release:True", "build_workbook"]

    if this_year >= export.FIRST_EXPORTABLE_YEAR:
        saft_events.clear()
        r_saft = client.get(f"/api/v1/companies/{cid}/saft/fil?aar={this_year}")
        assert r_saft.status_code == 200, r_saft.text
        assert saft_events == ["release:True", "build_xml"]

    avst_events: list[str] = []
    orig_zip = avstemming_export.build_reconciliation_zip

    async def _spy_avst_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        ok = await release_db_before_io(db, commit_dirty=commit_dirty)
        avst_events.append(f"release:{ok}")
        return ok

    def _spy_zip(*args: Any, **kwargs: Any) -> Any:
        avst_events.append("build_reconciliation_zip")
        return orig_zip(*args, **kwargs)

    monkeypatch.setattr(avstemming, "release_db_before_io", _spy_avst_release)
    monkeypatch.setattr(avstemming_export, "build_reconciliation_zip", _spy_zip)

    r_zip = client.get(f"/api/v1/companies/{cid}/avstemming/dokumentasjon.zip?aar={this_year}")
    assert r_zip.status_code == 200, r_zip.text
    assert avst_events == ["release:True", "build_reconciliation_zip"]


# --- #140: MCP -32029 rate-limit message localization ---


def test_mcp_rate_limit_localizes_nb_and_en(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#140: /api/v1/mcp JSON-RPC -32029 rate limit honors Accept-Language (nb and en)."""
    cid = _setup_company(client, email="wave14-mcp-rl@example.no")
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-access",
            json={"enabled": True},
        ).status_code
        == 200
    )
    headers = agent_header(client, cid, scopes=["read"])

    @dataclass(frozen=True)
    class _BlockedRate:
        allowed: bool = False
        limit: int = 60
        remaining: int = 0
        reset_seconds: int = 42

    monkeypatch.setattr(agent_keys, "check_rate_limit", lambda _key_id: _BlockedRate())

    nb_resp = client.post(
        "/api/v1/mcp",
        headers={**headers, "Accept-Language": "nb"},
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
    )
    assert nb_resp.status_code == 200, nb_resp.text
    nb_err = nb_resp.json()["error"]
    assert nb_err["code"] == -32029
    assert nb_err["message"] == "For mange forespørsler. Vent litt og prøv igjen."

    en_resp = client.post(
        "/api/v1/mcp",
        headers={**headers, "Accept-Language": "en"},
        json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
    )
    assert en_resp.status_code == 200, en_resp.text
    en_err = en_resp.json()["error"]
    assert en_err["code"] == -32029
    assert en_err["message"] == "Rate limit exceeded for this API key. Wait a moment and try again."


# --- #141: delete_orphan_blobs & mva_feedback cleanup run uninterruptibly ---


def test_delete_orphan_blobs_and_rollback_helper_survive_cancellation(
    client: TestClient,
) -> None:
    """#141: delete_orphan_blobs & rollback_and_delete_orphan_blobs finish despite task.cancel."""
    cid = _setup_company(client, email="wave14-orphan-cancel@example.no")
    sessions = _sessions(client)
    storage = _storage(client)

    async def _run() -> None:
        key1 = await storage.save(
            content=b"blob-1", filename="b1.xml", content_type="application/xml"
        )
        key2 = await storage.save(
            content=b"blob-2", filename="b2.xml", content_type="application/xml"
        )
        started = asyncio.Event()
        release = asyncio.Event()
        deleted: list[str] = []
        tx_at_delete: list[bool] = []
        orig_delete = storage.delete

        class _SlowStorage:
            async def delete(self, key: str) -> None:
                started.set()
                await release.wait()
                deleted.append(key)
                await orig_delete(key)

        # 1) delete_orphan_blobs completes even when cancelled mid-delete.
        task1 = asyncio.create_task(
            _altinn_inflight.delete_orphan_blobs(
                cast(Any, _SlowStorage()), [key1], context="wave14-test-1"
            )
        )
        await started.wait()
        task1.cancel()
        await asyncio.sleep(0)
        assert not task1.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task1
        assert deleted == [key1]

        # 2) rollback_and_delete_orphan_blobs rolls back DB first & completes delete on cancel.
        started.clear()
        release.clear()
        deleted.clear()

        async with sessions() as db:
            await db.execute(
                update(Company).where(Company.id == cid).values(name="Aborted Name AS")
            )
            assert db.in_transaction()

            class _SlowTxCheckStorage:
                async def delete(self, key: str) -> None:
                    tx_at_delete.append(db.in_transaction())
                    started.set()
                    await release.wait()
                    deleted.append(key)
                    await orig_delete(key)

            task2 = asyncio.create_task(
                _altinn_inflight.rollback_and_delete_orphan_blobs(
                    db, cast(Any, _SlowTxCheckStorage()), [key2], context="wave14-test-2"
                )
            )
            await started.wait()
            task2.cancel()
            await asyncio.sleep(0)
            assert not task2.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task2

            assert tx_at_delete == [False]
            assert deleted == [key2]
            assert not db.in_transaction()
            refreshed = await db.scalar(
                select(Company).where(Company.id == cid).execution_options(populate_existing=True)
            )
            assert refreshed is not None and refreshed.name == "Wave14 Sikkerhet AS"

    _on_loop(client, _run)


def test_mva_feedback_upload_abort_cleans_up_uninterruptibly(client: TestClient) -> None:
    """#141: upload_feedback_blobs cleans up already-saved blobs uninterruptibly on cancel."""
    storage = _storage(client)

    async def _run() -> None:
        saved_keys: list[str] = []
        deleted_keys: list[str] = []
        delete_started = asyncio.Event()
        delete_release = asyncio.Event()
        orig_save = storage.save
        orig_delete = storage.delete

        class _CancelOnSecondSaveStorage:
            async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
                if len(saved_keys) == 1:
                    raise asyncio.CancelledError
                key = await orig_save(content=content, filename=filename, content_type=content_type)
                saved_keys.append(key)
                return key

            async def delete(self, key: str) -> None:
                delete_started.set()
                await delete_release.wait()
                deleted_keys.append(key)
                await orig_delete(key)

        instance = Instance(
            ref=InstanceRef(
                party_id=50012345, instance_guid="11111111-2222-3333-4444-555555555555"
            ),
            data=(
                DataElement(
                    id="el-1",
                    data_type="kvittering",
                    content_type="application/pdf",
                    size=len(_MINIMAL_PDF),
                    filename="kvittering.pdf",
                ),
                DataElement(
                    id="el-2",
                    data_type="betalingsinformasjon",
                    content_type="application/xml",
                    size=len(b"<betaling/>"),
                    filename="betaling.xml",
                ),
            ),
            current_task=None,
            process_ended=True,
            raw={},
        )
        fb = MvaFeedback(
            instance=instance,
            documents={
                "kvittering": _MINIMAL_PDF,
                "betalingsinformasjon": b"<betaling/>",
            },
        )

        task = asyncio.create_task(
            mva_feedback.upload_feedback_blobs(
                cast(Any, _CancelOnSecondSaveStorage()), fb, skip_types=set()
            )
        )
        await delete_started.wait()
        # Cancel again while cleanup delete is in progress; must still finish deletion.
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        delete_release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert len(saved_keys) == 1
        assert deleted_keys == saved_keys

    _on_loop(client, _run)


# --- #142: operator feedback email reloads Feedback with populate_existing=True ---


def test_operator_send_feedback_email_reloads_status_and_handles_concurrent_delete(
    client: TestClient,
    operator_key: str,
) -> None:
    """#142: Concurrent DONE transition is preserved & concurrent delete does not 500."""
    sessions = _sessions(client)
    app: Any = client.app
    orig_mailer_override = app.dependency_overrides.get(get_mailer)

    async def _seed_feedback(email: str) -> int:
        async with sessions() as db:
            row = Feedback(
                reference_hash=hashlib.sha256(email.encode()).hexdigest(),
                kind=FeedbackKind.IMPROVEMENT,
                source=FeedbackSource.PERSON,
                text="Flott system!",
                contact_email=email,
                status=FeedbackStatus.NEW,
            )
            db.add(row)
            await db.commit()
            return int(row.id)

    fb_done_id = _on_loop(client, lambda: _seed_feedback("concurrent-done@example.no"))
    fb_del_id = _on_loop(client, lambda: _seed_feedback("concurrent-del@example.no"))

    class _ConcurrentMutatingMailer:
        configured = True

        def __init__(self, action: Callable[[], Coroutine[Any, Any, None]]) -> None:
            self._action = action

        async def send(self, mail: Mail) -> Delivery:
            await self._action()
            return Delivery(sent=True)

    try:
        # Scenario A: Another operator marks item DONE while SMTP send runs.
        async def _mark_done_concurrently() -> None:
            async with sessions() as other_db:
                await other_db.execute(
                    update(Feedback)
                    .where(Feedback.id == fb_done_id)
                    .values(status=FeedbackStatus.DONE)
                )
                await other_db.commit()

        app.dependency_overrides[get_mailer] = lambda: _ConcurrentMutatingMailer(
            _mark_done_concurrently
        )
        resp_a = client.post(
            f"/api/v1/drift/tilbakemeldinger/{fb_done_id}/epost",
            headers={"Authorization": f"Bearer {operator_key}"},
            json={"message": "Takk for innspillet!", "mark_done": False},
        )
        assert resp_a.status_code == 200, resp_a.text
        body_a = resp_a.json()
        assert body_a["email_sent"] is True
        assert body_a["feedback"]["status"] == "done"

        async def _check_still_done() -> FeedbackStatus:
            async with sessions() as db:
                row = await db.get(Feedback, fb_done_id)
                assert row is not None
                return row.status

        assert _on_loop(client, _check_still_done) is FeedbackStatus.DONE

        # Scenario B: CLI triage deletes the feedback row while SMTP send runs.
        async def _delete_concurrently() -> None:
            async with sessions() as other_db:
                await other_db.execute(delete(Feedback).where(Feedback.id == fb_del_id))
                await other_db.commit()

        app.dependency_overrides[get_mailer] = lambda: _ConcurrentMutatingMailer(
            _delete_concurrently
        )
        resp_b = client.post(
            f"/api/v1/drift/tilbakemeldinger/{fb_del_id}/epost",
            headers={"Authorization": f"Bearer {operator_key}"},
            json={"message": "Takk for innspillet!", "mark_done": True},
        )
        assert resp_b.status_code == 200, resp_b.text
        body_b = resp_b.json()
        assert body_b["email_sent"] is True
        assert body_b["feedback"]["number"] == fb_del_id
    finally:
        if orig_mailer_override is not None:
            app.dependency_overrides[get_mailer] = orig_mailer_override
        else:
            app.dependency_overrides.pop(get_mailer, None)


# --- Quick sanity check on _read_and_hash_saft helper directly ---


def test_read_and_hash_saft_rewinds_and_computes_sha256() -> None:
    """_read_and_hash_saft returns parsed balances plus exact full-stream SHA-256."""
    xml_bytes = saft_file(year=2025)
    found, digest = arsoppgjor._read_and_hash_saft(io.BytesIO(xml_bytes))
    assert digest == hashlib.sha256(xml_bytes).hexdigest()
    assert found.orgnr == ORGNR
