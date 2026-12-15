"""Regression tests for generic bilag ZIP matching, EHF XML archiving, and anomaly logging.

Covers every failure mode reported for Fiken bilag exports (#38):
- Dates (``2026-03-30``, ``2024-10``) and supplier invoice prefixes (``NO2023-13325``)
  must never be misread as voucher numbers in an append-only archive.
- Structured paths (``bilag/<year>/<nr>-...``) are authoritative and disambiguate
  voucher numbers across multiple imported years.
- Files already stored without a voucher link in ``ImportedDocument`` (from an earlier
  SAF-T complete-export import) still match and attach onto their posted vouchers.
- Original EHF / Peppol UBL XML files (``ehf/inn/*.xml``) are archived safely in
  ``ImportedDocument`` while DTDs, HTML, and SVG are refused.
- Zero-PII ``ERROR`` logs reach ``RECORDER`` / ``/drift/`` when silent matcher or
  format-drift anomalies happen, while normal and partial-year uploads log zero errors.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from myntos.api.deps import get_document_storage
from myntos.db.session import get_session
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID, IMPORT_JOURNAL_TYPE
from myntos.domain.ledger.models import (
    Account,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.server_errors.recorder import RECORDER
from myntos.domain.skatt_ekstra.migrering import _base_voucher_key, _match_vouchers
from myntos.saft.models import ImportedDocument
from tests.conftest import TEST_ORIGIN, register
from tests.test_faktura_api import make_company

SAMPLE_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
SAMPLE_JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
SAMPLE_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00"
    b"\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
)
SAMPLE_EHF_INVOICE = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b'<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2">'
    b'<cbc:ID xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
    b"INV-1001</cbc:ID></Invoice>"
)
SAMPLE_EHF_CREDIT_NOTE = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b'<CreditNote xmlns="urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"/>'
)
SAMPLE_SBDH_EHF = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b'<StandardBusinessDocument xmlns="http://www.unece.org/cefact/namespaces/'
    b'StandardBusinessDocumentHeader"/>'
)


def _zip_bytes(*members: tuple[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members:
            zf.writestr(name, data)
    return buf.getvalue()


def _fake_tx(
    pk: int,
    tx_id: str,
    year: int,
    *,
    journal_id: int = 1,
    tx_date: date | None = None,
    source_document_id: str | None = None,
) -> Any:
    return SimpleNamespace(
        id=pk,
        journal_id=journal_id,
        transaction_id=tx_id,
        financial_year=year,
        transaction_date=tx_date or date(year, 1, 15),
        source_document_id=source_document_id,
    )


def _index_vouchers(vouchers: list[Any]) -> dict[str, Any]:
    by_exact_tx_id: dict[str, list[Any]] = {}
    by_source_doc: dict[str, list[Any]] = {}
    by_year_and_num: dict[tuple[int, int], list[Any]] = {}
    by_plain_num: dict[int, list[Any]] = {}
    for tx in vouchers:
        tx_key = tx.transaction_id.strip().lower()
        if tx_key:
            by_exact_tx_id.setdefault(tx_key, []).append(tx)
        if tx.source_document_id and tx.source_document_id.strip():
            by_source_doc.setdefault(tx.source_document_id.strip().lower(), []).append(tx)
        base = _base_voucher_key(tx)
        if base is not None:
            yr, num = base
            by_year_and_num.setdefault((yr, num), []).append(tx)
            by_plain_num.setdefault(num, []).append(tx)
    return {
        "by_exact_tx_id": by_exact_tx_id,
        "by_source_doc": by_source_doc,
        "by_year_and_num": by_year_and_num,
        "by_plain_num": by_plain_num,
    }


def _seed_imported_vouchers(
    client: TestClient,
    company_id: int,
    specs: list[tuple[int, str, date, str | None]],
) -> dict[str, int]:
    """Insert posted IMPORT vouchers directly so multi-year Fiken layouts are testable."""
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def insert() -> dict[str, int]:
        import sqlalchemy as sa

        sessions = override()
        session = await sessions.__anext__()
        years = sorted({yr for yr, _, _, _ in specs})
        for yr in years:
            existing_fy = await session.scalar(
                sa.select(FinancialYear).where(
                    FinancialYear.company_id == company_id,
                    FinancialYear.year == yr,
                )
            )
            if existing_fy is None:
                session.add(
                    FinancialYear(
                        company_id=company_id,
                        year=yr,
                        start_date=date(yr, 1, 1),
                        end_date=date(yr, 12, 31),
                    )
                )
        journal = await session.scalar(
            sa.select(Journal).where(
                Journal.company_id == company_id,
                Journal.journal_id == IMPORT_JOURNAL_ID,
            )
        )
        if journal is None:
            journal = Journal(
                company_id=company_id,
                journal_id=IMPORT_JOURNAL_ID,
                description="Importert fra tidligere program",
                journal_type=IMPORT_JOURNAL_TYPE,
            )
            session.add(journal)
            await session.flush()

        acc_6300 = await session.scalar(
            sa.select(Account.id).where(
                Account.company_id == company_id, Account.account_number == "6300"
            )
        )
        acc_1920 = await session.scalar(
            sa.select(Account.id).where(
                Account.company_id == company_id, Account.account_number == "1920"
            )
        )
        assert acc_6300 is not None and acc_1920 is not None

        created: dict[str, int] = {}
        now = datetime.now(UTC)
        for yr, tx_id, tx_date, src_doc in specs:
            tx = Transaction(
                journal_id=journal.id,
                transaction_id=tx_id,
                financial_year=yr,
                period=tx_date.month,
                transaction_date=tx_date,
                gl_posting_date=tx_date,
                system_entry_date=tx_date,
                description=f"Fiken bilag {tx_id}",
                source_document_id=src_doc,
                posted_at=now,
            )
            session.add(tx)
            await session.flush()
            session.add_all(
                [
                    TransactionLine(
                        transaction_pk=tx.id,
                        record_id="1",
                        account_id=acc_6300,
                        description=f"Fiken bilag {tx_id}",
                        debit=Decimal("100.00"),
                        credit=Decimal("0.00"),
                    ),
                    TransactionLine(
                        transaction_pk=tx.id,
                        record_id="2",
                        account_id=acc_1920,
                        description=f"Fiken bilag {tx_id}",
                        debit=Decimal("0.00"),
                        credit=Decimal("100.00"),
                    ),
                ]
            )
            created[tx_id] = int(tx.id)
        await session.flush()
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return created

    portal = client.portal
    assert portal is not None
    return portal.call(insert)


def _seed_imported_documents(
    client: TestClient,
    company_id: int,
    docs: list[tuple[str, bytes, str]],
) -> None:
    """Insert pre-existing ImportedDocument rows as left by a Fiken SAF-T complete export."""
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def insert() -> None:
        sessions = override()
        session = await sessions.__anext__()
        for path, content, content_type in docs:
            fname = path.rsplit("/", 1)[-1]
            key = await storage.save(content=content, filename=fname, content_type=content_type)
            session.add(
                ImportedDocument(
                    company_id=company_id,
                    software="Fiken AS",
                    export_name="fiken-komplett.zip",
                    path=path,
                    filename=fname,
                    content_type=content_type,
                    byte_size=len(content),
                    sha256=hashlib.sha256(content).hexdigest(),
                    storage_key=key,
                )
            )
        await session.flush()
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()

    portal = client.portal
    assert portal is not None
    portal.call(insert)


# --- 1. Pure matcher unit tests ------------------------------------------------


def test_matcher_fiken_paths_and_anti_date_guards() -> None:
    vouchers = [
        _fake_tx(1, "2023-1", 2023),
        _fake_tx(2, "2023-13", 2023),
        _fake_tx(3, "2023-133", 2023),
        _fake_tx(4, "2023-13325", 2023),
        _fake_tx(5, "2024-8", 2024),
        _fake_tx(6, "2024-10", 2024),
        _fake_tx(7, "2024-142", 2024),
        _fake_tx(8, "2024-168", 2024),
        _fake_tx(9, "2025-10", 2025, tx_date=date(2025, 2, 10)),
        _fake_tx(10, "2025-10-0218", 2025, tx_date=date(2025, 2, 18)),
        _fake_tx(11, "2025-123", 2025),
        _fake_tx(12, "2025-142", 2025),
        _fake_tx(13, "2026-0001", 2026),
        _fake_tx(14, "2026-3", 2026),
        _fake_tx(15, "2026-12", 2026),
        _fake_tx(16, "2026-15", 2026),
        _fake_tx(17, "2026-42", 2026),
        _fake_tx(18, "2026-43", 2026),
        _fake_tx(19, "2026-46", 2026),
        _fake_tx(20, "2026-78", 2026),
        _fake_tx(21, "2026-500165", 2026),
    ]
    idx = _index_vouchers(vouchers)

    def match_ids(path: str) -> list[str]:
        return [tx.transaction_id for tx in _match_vouchers(path, **idx).vouchers]

    # Exact cases from GitHub issue #38:
    assert match_ids("bilag/2026/78-46-fiken-bilag-2026-03-30-scan.jpg") == ["2026-78"]
    assert match_ids("fiken-bilag-firma/bilag/2026/78-46-fiken-bilag-2026-03-30.jpg") == ["2026-78"]
    assert match_ids("lønnsslipp/08.10.2024/ola-lønnsslipp-2024-10-08.pdf") == []
    assert match_ids("lønnsslipp/08.10.2024/ola-lønnsslipp-2024-10-ola.pdf") == []
    assert match_ids("ola-lønnsslipp-2024-10-ola.pdf") == []
    assert match_ids("Invoice_NO2023-13325.pdf") == []
    assert match_ids("Invoice_2023-13325.pdf") == []

    # Multi-year Fiken path disambiguation:
    assert match_ids("bilag/2025/142-faktura-telenor.pdf") == ["2025-142"]
    assert match_ids("bilag/2024/142-faktura-telenor.pdf") == ["2024-142"]
    assert match_ids("bilag/2025/123/kvittering.pdf") == ["2025-123"]
    assert match_ids("2026/bilag/78-46-kvittering.jpg") == ["2026-78"]

    # Authoritative stop: missing voucher in bilag/<year>/<nr>-... never falls back to
    # later attachment ID (46) or embedded ISO date (2026-03).
    assert match_ids("bilag/2026/999-46-fiken-bilag-2026-03-30.jpg") == []
    assert match_ids("bilag/2026/2026-03-30-kvittering.pdf") == []
    assert match_ids("bilag/2026/08.10.2026-kvittering.pdf") == []
    assert match_ids("bilag/2026/08.10-kvittering.pdf") == []

    # Never guess from random numbers, invoice prefixes, or dates:
    assert match_ids("IMG_0042.jpg") == []
    assert match_ids("Scan_15.pdf") == []
    assert match_ids("inv-12.pdf") == []
    assert match_ids("faktura-15.pdf") == []
    assert match_ids("kvittering_30-03-2026.pdf") == []
    assert match_ids("rapport_2026-42.pdf") == []
    assert match_ids("10-2024-rapport.pdf") == []
    assert match_ids("2024-10-kontoutskrift.pdf") == []
    assert match_ids("innboks/2026-78-kvittering.pdf") == []
    assert match_ids("2026-42_og_2026-43.pdf") == []

    # Legitimate non-Fiken exports keep working (including split vouchers):
    assert match_ids("bilag/kvittering_2026-0001.pdf") == ["2026-0001"]
    assert match_ids("bilag/2026/2026-0001_01_kvittering.pdf") == ["2026-0001"]
    assert match_ids("Bilag-10-2025.pdf") == ["2025-10", "2025-10-0218"]
    assert match_ids("bilag/2025/10-1-kvittering.pdf") == ["2025-10", "2025-10-0218"]
    assert match_ids("bilag/2025/2025-10_01_kvittering.pdf") == ["2025-10", "2025-10-0218"]
    assert match_ids("500165-2026.pdf") == ["2026-500165"]
    assert match_ids("2026-78-kvittering.pdf") == ["2026-78"]
    assert match_ids("bilag-2024-10.pdf") == ["2024-10"]
    assert match_ids("bilag_78.pdf") == ["2026-78"]
    # Ambiguous plain number across 2024 and 2025 refuses to guess:
    assert match_ids("bilag_142.pdf") == []


def test_matcher_never_merges_unrelated_journals_and_prefers_import_journal() -> None:
    import_jid = 10
    bank_jid = 20
    sales_jid = 30
    vouchers = [
        _fake_tx(1, "2026-1", 2026, journal_id=import_jid),
        _fake_tx(2, "2026-0001", 2026, journal_id=bank_jid),
        _fake_tx(3, "2026-0002", 2026, journal_id=bank_jid),
        _fake_tx(4, "2026-0002", 2026, journal_id=sales_jid),
    ]
    idx = _index_vouchers(vouchers)

    # Fiken path bilag/2026/1-... attaches ONLY to IMPORT 2026-1, never B 2026-0001.
    fiken_res = _match_vouchers(
        "bilag/2026/1-46-fiken-bilag-2026-01-10.jpg",
        **idx,
        import_journal_id=import_jid,
    )
    assert [(tx.id, tx.transaction_id) for tx in fiken_res.vouchers] == [(1, "2026-1")]

    # Native exact ID bilag/2026/2026-0001_01_kvittering.pdf attaches ONLY to B 2026-0001.
    native_res = _match_vouchers(
        "bilag/2026/2026-0001_01_kvittering.pdf",
        **idx,
        import_journal_id=import_jid,
    )
    assert [(tx.id, tx.transaction_id) for tx in native_res.vouchers] == [(2, "2026-0001")]

    # Two non-IMPORT journals colliding on (2026, 2) refuse to guess or merge.
    collide_res = _match_vouchers(
        "bilag/2026/2-kvittering.pdf",
        **idx,
        import_journal_id=import_jid,
    )
    assert collide_res.vouchers == []


# --- 2. End-to-end Fiken ZIP after SAF-T import + EHF XML archiving ------------


def test_fiken_bilag_zip_attaches_despite_imported_document_and_archives_ehf(
    client: TestClient,
) -> None:
    session = register(client, email="fiken-zip@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(client, org_id, orgnr="987654325")
    cid = company["id"]

    voucher_ids = _seed_imported_vouchers(
        client,
        cid,
        [
            (2023, "2023-13", date(2023, 4, 1), "Fiken AS bilag 13-2023"),
            (2024, "2024-10", date(2024, 2, 1), "Fiken AS bilag 10-2024"),
            (2024, "2024-142", date(2024, 9, 10), "Fiken AS bilag 142-2024"),
            (2024, "2024-168", date(2024, 10, 8), "Fiken AS bilag 168-2024"),
            (2025, "2025-142", date(2025, 6, 15), "Fiken AS bilag 142-2025"),
            (2026, "2026-3", date(2026, 1, 10), "Fiken AS bilag 3-2026"),
            (2026, "2026-78", date(2026, 3, 30), "Fiken AS bilag 78-2026"),
        ],
    )

    fiken_receipt_2026 = SAMPLE_JPG + b"receipt-78"
    fiken_invoice_2025 = SAMPLE_PDF + b"%2025-142"
    payslip_2024 = SAMPLE_PDF + b"%payslip-2024-10"
    invoice_no_prefix = SAMPLE_PDF + b"%NO2023-13325"

    # Simulate an earlier SAF-T complete-export import that already stored these
    # files in ImportedDocument without attaching them to any voucher.
    _seed_imported_documents(
        client,
        cid,
        [
            (
                "bilag/2026/78-46-fiken-bilag-2026-03-30-kvitt.jpg",
                fiken_receipt_2026,
                "image/jpeg",
            ),
            ("bilag/2025/142-faktura-telenor.pdf", fiken_invoice_2025, "application/pdf"),
            (
                "lønnsslipp/08.10.2024/ola-lønnsslipp-2024-10-ola.pdf",
                payslip_2024,
                "application/pdf",
            ),
            ("ehf/inn/existing-ehf.xml", SAMPLE_EHF_INVOICE, "application/xml"),
        ],
    )

    archive_bytes = _zip_bytes(
        ("bilag/2026/78-46-fiken-bilag-2026-03-30-kvitt.jpg", fiken_receipt_2026),
        ("bilag/2025/142-faktura-telenor.pdf", fiken_invoice_2025),
        ("lønnsslipp/08.10.2024/ola-lønnsslipp-2024-10-ola.pdf", payslip_2024),
        ("Invoice_NO2023-13325.pdf", invoice_no_prefix),
        ("ehf/inn/existing-ehf.xml", SAMPLE_EHF_INVOICE),
        ("ehf/inn/ny-kreditnota.xml", SAMPLE_EHF_CREDIT_NOTE),
        ("ehf/inn/ny-sbdh.xml", SAMPLE_SBDH_EHF),
        ("ehf/inn/ond-dtd.xml", b'<!DOCTYPE x [<!ENTITY a "b">]><Invoice/>'),
        ("ehf/inn/side.html", b"<html><body>hei</body></html>"),
        ("notat.txt", b"bare tekst"),
    )

    RECORDER.take()
    dry = client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/bilag-zip?dry_run=true&software=Fiken",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("fiken-bilag-test.zip", archive_bytes, "application/zip")},
    )
    assert dry.status_code == 200, dry.text
    dry_items = {item["path"]: item for item in dry.json()["items"]}

    # Matched onto the exact right vouchers despite already existing in ImportedDocument:
    assert dry_items["bilag/2026/78-46-fiken-bilag-2026-03-30-kvitt.jpg"]["status"] == "matched"
    assert (
        dry_items["bilag/2026/78-46-fiken-bilag-2026-03-30-kvitt.jpg"]["matched_voucher_id"]
        == voucher_ids["2026-78"]
    )
    assert dry_items["bilag/2025/142-faktura-telenor.pdf"]["status"] == "matched"
    assert (
        dry_items["bilag/2025/142-faktura-telenor.pdf"]["matched_voucher_id"]
        == voucher_ids["2025-142"]
    )

    # Payslip and Invoice_NO2023-13325 are NEVER attached to wrong vouchers:
    assert (
        dry_items["lønnsslipp/08.10.2024/ola-lønnsslipp-2024-10-ola.pdf"]["status"]
        == "skipped_duplicate"
    )
    assert (
        dry_items["lønnsslipp/08.10.2024/ola-lønnsslipp-2024-10-ola.pdf"]["matched_voucher_id"]
        is None
    )
    assert (
        "ingen bilagsmatch"
        in dry_items["lønnsslipp/08.10.2024/ola-lønnsslipp-2024-10-ola.pdf"]["message"]
    )
    assert dry_items["Invoice_NO2023-13325.pdf"]["status"] == "archived_unmatched"
    assert dry_items["Invoice_NO2023-13325.pdf"]["matched_voucher_id"] is None

    # EHF XML handling: existing EHF is skipped_duplicate, new EHF XMLs are archived,
    # DTD/HTML/txt stay skipped_unsupported.
    assert dry_items["ehf/inn/existing-ehf.xml"]["status"] == "skipped_duplicate"
    assert dry_items["ehf/inn/existing-ehf.xml"]["content_type"] == "application/xml"
    assert dry_items["ehf/inn/ny-kreditnota.xml"]["status"] == "archived_unmatched"
    assert dry_items["ehf/inn/ny-kreditnota.xml"]["content_type"] == "application/xml"
    assert dry_items["ehf/inn/ny-sbdh.xml"]["status"] == "archived_unmatched"
    assert dry_items["ehf/inn/ond-dtd.xml"]["status"] == "skipped_unsupported"
    assert dry_items["ehf/inn/side.html"]["status"] == "skipped_unsupported"
    assert dry_items["notat.txt"]["status"] == "skipped_unsupported"

    # Normal upload logs ZERO server errors.
    assert RECORDER.take() == []

    # Real run attaches matched PDFs/JPGs to vouchers and stores new EHF XMLs in ImportedDocument.
    real = client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/bilag-zip?dry_run=false&software=Fiken",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("fiken-bilag-test.zip", archive_bytes, "application/zip")},
    )
    assert real.status_code == 200, real.text
    real_body = real.json()
    assert real_body["matched_count"] == 2
    assert real_body["archived_unmatched_count"] == 3  # Invoice_NO2023 + 2 new EHF XMLs
    real_items = {item["path"]: item for item in real_body["items"]}
    assert real_items["bilag/2026/78-46-fiken-bilag-2026-03-30-kvitt.jpg"]["attachment_id"]
    assert real_items["bilag/2025/142-faktura-telenor.pdf"]["attachment_id"]
    cn_doc_id = real_items["ehf/inn/ny-kreditnota.xml"]["imported_document_id"]
    assert cn_doc_id is not None

    # Archived EHF XML can be downloaded with application/xml + attachment disposition.
    dl = client.get(f"/api/v1/companies/{cid}/saft/dokumenter/{cn_doc_id}")
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith("application/xml")
    assert "attachment" in dl.headers["content-disposition"].lower()
    assert dl.content == SAMPLE_EHF_CREDIT_NOTE

    # Re-uploading the same ZIP is completely idempotent (now attached -> skipped_duplicate).
    again = client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/bilag-zip?dry_run=false&software=Fiken",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("fiken-bilag-test.zip", archive_bytes, "application/zip")},
    )
    assert again.status_code == 200
    assert again.json()["matched_count"] == 0
    assert again.json()["archived_unmatched_count"] == 0
    again_items = {item["path"]: item for item in again.json()["items"]}
    assert (
        again_items["bilag/2026/78-46-fiken-bilag-2026-03-30-kvitt.jpg"]["status"]
        == "skipped_duplicate"
    )
    assert (
        again_items["bilag/2026/78-46-fiken-bilag-2026-03-30-kvitt.jpg"]["matched_voucher_id"]
        == voucher_ids["2026-78"]
    )
    assert RECORDER.take() == []


# --- 3. Zero-PII anomaly logging into RECORDER / /drift/ -----------------------


def test_bilag_zip_anomaly_logging_catches_silent_bugs_without_false_alarms(
    client: TestClient,
) -> None:
    session = register(client, email="zip-anomaly@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(client, org_id, orgnr="987654325")
    cid = company["id"]

    _seed_imported_vouchers(
        client,
        cid,
        [(2026, "2026-1", date(2026, 1, 5), "Fiken AS bilag 1-2026")],
    )

    # A) Partial-year export (1 matched + 11 parsed-but-not-imported) -> ZERO errors.
    partial_members = [
        (f"bilag/2026/{n}-1-kvittering.pdf", SAMPLE_PDF + f"%{n}".encode()) for n in range(1, 13)
    ]
    RECORDER.take()
    resp_partial = client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/bilag-zip?dry_run=true&software=Fiken",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("partial.zip", _zip_bytes(*partial_members), "application/zip")},
    )
    assert resp_partial.status_code == 200
    assert resp_partial.json()["matched_count"] == 1
    assert RECORDER.take() == []

    # B) Format drift: >= 10 unparseable filenames inside bilag/2026/ for an existing
    #    voucher year with 0 matches -> logged at ERROR with route template & zero PII.
    drift_members = [
        (f"bilag/2026/secret-customer-doc-{n}.pdf", SAMPLE_PDF + f"%d{n}".encode())
        for n in range(1, 11)
    ]
    RECORDER.take()
    resp_drift = client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/bilag-zip"
        "?dry_run=true&software=SecretCompanyERP",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("drift.zip", _zip_bytes(*drift_members), "application/zip")},
    )
    assert resp_drift.status_code == 200
    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert recorded[0].route == "POST /companies/{company_id}/utvidet/migrering/bilag-zip"
    assert "could not parse %d structured bilag/<year> files" in recorded[0].template
    assert "SecretCompanyERP" not in recorded[0].template
    assert "secret-customer" not in recorded[0].template

    # C) Unrecognized accounting XML documents (>= 3) -> logged at ERROR.
    xml_members = [
        (f"xml/custom-{n}.xml", f'<?xml version="1.0"?><CustomDoc>{n}</CustomDoc>'.encode())
        for n in range(1, 4)
    ]
    RECORDER.take()
    resp_xml = client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/bilag-zip?dry_run=true&software=Fiken",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("xmls.zip", _zip_bytes(*xml_members), "application/zip")},
    )
    assert resp_xml.status_code == 200
    recorded_xml = RECORDER.take()
    assert len(recorded_xml) == 1
    assert "unrecognized XML document(s)" in recorded_xml[0].template

    # D) Zero-match structured bilag/2026/ (>= 10 parsed numbers, none matching existing year).
    zero_match_members = [
        (f"bilag/2026/{n}-1-kvittering.pdf", SAMPLE_PDF + f"%z{n}".encode())
        for n in range(100, 110)
    ]
    RECORDER.take()
    resp_zero = client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/bilag-zip?dry_run=true&software=Fiken",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("zero.zip", _zip_bytes(*zero_match_members), "application/zip")},
    )
    assert resp_zero.status_code == 200
    recorded_zero = RECORDER.take()
    assert len(recorded_zero) == 1
    assert "matched 0 of %d structured bilag/<year> files" in recorded_zero[0].template

    # E) Unstructured matcher collapse (>= 10 files all hitting the exact same voucher) -> ERROR.
    collapse_members = [
        (f"diverse/bilag-1-copy-{n}.pdf", SAMPLE_PDF + f"%c{n}".encode()) for n in range(1, 11)
    ]
    RECORDER.take()
    resp_collapse = client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/bilag-zip?dry_run=true&software=Fiken",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("collapse.zip", _zip_bytes(*collapse_members), "application/zip")},
    )
    assert resp_collapse.status_code == 200
    recorded_collapse = RECORDER.take()
    assert len(recorded_collapse) == 1
    assert "collapsed %d unstructured files onto a single voucher" in recorded_collapse[0].template
