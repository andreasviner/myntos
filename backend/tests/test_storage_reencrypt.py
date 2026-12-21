"""Tests for multi-table, concurrent DocumentStorage re-encryption CLI."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.core.config import Settings
from myntos.domain.bank.models import BankStatementFile
from myntos.domain.bilag.models import Attachment
from myntos.domain.dokumentarkiv.models import CompanyDocument
from myntos.domain.faktura.models import InvoiceReminder, SalesDocument
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.mottak.models import IncomingMailDocument
from myntos.saft.models import ImportedDocument, SaftImport, SaftImportFile
from myntos.storage.base import StorageError
from myntos.storage.crypto import is_encrypted_blob, resolve_storage_cipher
from myntos.storage.keys import new_key, thumbnail_key
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.r2 import R2DocumentStorage
from myntos.storage.reencrypt import (
    WORKING_STORE_COLUMNS,
    StorageTarget,
    discover_storage_columns,
    main,
    reencrypt_documents,
    reencrypt_targets,
)
from myntos.storage.working import new_key as new_working_key
from tests.conftest import register, write

SAMPLE_PDF = b"%PDF-1.7\nConfidential voucher content 999888777\n%%EOF\n"
SAMPLE_JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
SAMPLE_EML = b"From: vendor@example.no\r\nSubject: Faktura\r\n\r\nBody"
SAMPLE_CSV = b"Dato;Belop\n2026-06-01;1250.00\n"
SAMPLE_PNG = b"\x89PNG\r\n\x1a\nlogo-bytes"

EXPECTED_CORE_DOCUMENT_COLUMNS: dict[tuple[str, str], str | None] = {
    ("aarsregnskap_filing_document", "storage_key"): "sha256",
    ("aksjonaer_filing_document", "storage_key"): "sha256",
    ("amelding_submission", "a02_xml_storage_key"): None,
    ("amelding_submission", "a03_storage_key"): None,
    ("bank_statement_file", "storage_key"): "sha256",
    ("bilag_attachment", "storage_key"): "sha256",
    ("company", "logo_storage_key"): None,
    ("company_document", "storage_key"): "sha256",
    ("imported_document", "storage_key"): "sha256",
    ("incoming_mail_document", "storage_key"): "sha256",
    ("incoming_mail_document", "raw_eml_storage_key"): "raw_eml_sha256",
    ("invoice_extra_attachment", "storage_key"): "sha256",
    ("invoice_reminder", "pdf_storage_key"): "pdf_sha256",
    ("mva_filing_document", "storage_key"): "sha256",
    ("ocr_import_file", "storage_key"): "sha256",
    ("payroll_run_line", "payslip_storage_key"): "payslip_sha256",
    ("skattemelding_attachment", "storage_key"): "sha256",
    ("skattemelding_filing_document", "storage_key"): "sha256",
}


def _fresh_key() -> str:
    return Fernet.generate_key().decode("ascii")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- Discovery & table classification -------------------------------------------


def test_discover_storage_columns_covers_all_core_tables_and_excludes_working_store() -> None:
    specs = discover_storage_columns()
    found = {(spec.table_name, spec.key_column): spec.sha256_column for spec in specs}

    # Every expected core DocumentStorage column must be present with exact SHA-256 pairing.
    for key, expected_sha in EXPECTED_CORE_DOCUMENT_COLUMNS.items():
        assert key in found, f"Missing DocumentStorage column {key}"
        assert found[key] == expected_sha

    # WorkingStore columns must never be included.
    for working_col in WORKING_STORE_COLUMNS:
        assert working_col not in found
    assert ("saft_import_file", "storage_key") not in found

    # bilag_attachment enables derived thumbnail lookup via content_type.
    bilag_spec = next(
        spec
        for spec in specs
        if (spec.table_name, spec.key_column) == ("bilag_attachment", "storage_key")
    )
    assert bilag_spec.content_type_column == "content_type"


def test_discover_storage_columns_picks_up_plugin_tables_and_validates_filter() -> None:
    custom_meta = sa.MetaData()
    sa.Table(
        "plugin_chat_attachment",
        custom_meta,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("storage_key", sa.String(512), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
    )
    sa.Table(
        "saft_import_file",
        custom_meta,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("storage_key", sa.String(64), nullable=True),
    )

    specs = discover_storage_columns(custom_meta)
    assert len(specs) == 1
    assert specs[0].table_name == "plugin_chat_attachment"
    assert specs[0].key_column == "storage_key"
    assert specs[0].sha256_column == "sha256"

    with pytest.raises(ValueError, match="saft_import_file"):
        discover_storage_columns(custom_meta, tables=["saft_import_file"])


# --- Multi-table re-encryption, deduplication, thumbnails, WorkingStore skip ----


async def test_reencrypt_documents_across_tables_thumbnails_dedup_and_working_skip(
    client: TestClient, tmp_path: Path, database_url: str
) -> None:
    session = register(client, "multi-reenc@example.no", full_name="Multi Reenc")
    org_id: int = session["memberships"][0]["organization_id"]
    company_data = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": "910000004", "name": "Hemmelig Selskap AS"},
    ).json()
    cid: int = company_data["id"]

    legacy_store = LocalDocumentStorage(tmp_path, cipher=None)

    pdf_key = await legacy_store.save(
        content=SAMPLE_PDF, filename="bilag.pdf", content_type="application/pdf"
    )
    img_with_thumb_key = await legacy_store.save(
        content=SAMPLE_JPG, filename="photo1.jpg", content_type="image/jpeg"
    )
    thumb_key = thumbnail_key(img_with_thumb_key)
    await legacy_store.save_derived(
        thumb_key, content=b"thumb-jpeg-bytes", content_type="image/jpeg"
    )

    img_without_thumb_key = await legacy_store.save(
        content=SAMPLE_JPG + b"2", filename="photo2.jpg", content_type="image/jpeg"
    )
    logo_key = await legacy_store.save(
        content=SAMPLE_PNG, filename="logo.png", content_type="image/png"
    )
    imported_key = await legacy_store.save(
        content=b"imported-pdf-bytes", filename="old.pdf", content_type="application/pdf"
    )
    mail_pdf_key = await legacy_store.save(
        content=b"mail-pdf-bytes", filename="mail.pdf", content_type="application/pdf"
    )
    mail_eml_key = await legacy_store.save(
        content=SAMPLE_EML, filename="raw.eml", content_type="message/rfc822"
    )
    bank_key = await legacy_store.save(
        content=SAMPLE_CSV, filename="bank.csv", content_type="text/csv"
    )
    doc_key = await legacy_store.save(
        content=b"contract-bytes", filename="avtale.pdf", content_type="application/pdf"
    )

    engine = create_async_engine(database_url)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            company = await db.get(Company, cid)
            assert company is not None
            company.logo_storage_key = logo_key

            journal = Journal(
                company_id=cid,
                journal_id="BILAG",
                description="Bilag",
                journal_type="diverse",
            )
            db.add(journal)
            await db.flush()

            tx = Transaction(
                journal_id=journal.id,
                transaction_id="1",
                financial_year=2026,
                period=6,
                transaction_date=date(2026, 6, 1),
                gl_posting_date=date(2026, 6, 1),
                description="Test",
            )
            db.add(tx)
            await db.flush()

            db.add_all(
                [
                    Attachment(
                        company_id=cid,
                        transaction_pk=tx.id,
                        filename="bilag.pdf",
                        content_type="application/pdf",
                        byte_size=len(SAMPLE_PDF),
                        sha256=_sha(SAMPLE_PDF),
                        storage_key=pdf_key,
                    ),
                    Attachment(
                        company_id=cid,
                        transaction_pk=tx.id,
                        filename="photo1.jpg",
                        content_type="image/jpeg",
                        byte_size=len(SAMPLE_JPG),
                        sha256=_sha(SAMPLE_JPG),
                        storage_key=img_with_thumb_key,
                    ),
                    Attachment(
                        company_id=cid,
                        transaction_pk=tx.id,
                        filename="photo2.jpg",
                        content_type="image/jpeg",
                        byte_size=len(SAMPLE_JPG) + 1,
                        sha256=_sha(SAMPLE_JPG + b"2"),
                        storage_key=img_without_thumb_key,
                    ),
                ]
            )

            # Reminder sharing pdf_key with bilag_attachment tests cross-table deduplication.
            sales_doc = SalesDocument(
                company_id=cid,
                document_type="faktura",
                buyer_name="Kunde AS",
                seller_name="Hemmelig Selskap AS",
            )
            db.add(sales_doc)
            await db.flush()
            db.add(
                InvoiceReminder(
                    company_id=cid,
                    sales_document_id=sales_doc.id,
                    kind="purring",
                    sequence_no=1,
                    sent_date=date(2026, 6, 20),
                    new_due_date=date(2026, 7, 4),
                    principal_amount=Decimal("125.00"),
                    fee_amount=Decimal("35.00"),
                    interest_amount=Decimal("0.00"),
                    interest_rate=Decimal("0.00"),
                    total_amount=Decimal("160.00"),
                    transaction_pk=tx.id,
                    pdf_storage_key=pdf_key,
                    pdf_sha256=_sha(SAMPLE_PDF),
                )
            )

            db.add(
                ImportedDocument(
                    company_id=cid,
                    export_name="fiken.zip",
                    path="bilag/old.pdf",
                    filename="old.pdf",
                    content_type="application/pdf",
                    byte_size=len(b"imported-pdf-bytes"),
                    sha256=_sha(b"imported-pdf-bytes"),
                    storage_key=imported_key,
                )
            )
            db.add(
                IncomingMailDocument(
                    company_id=cid,
                    source_kind="epost",
                    message_id="<msg-1@example.no>",
                    attachment_index=0,
                    sender_email="vendor@example.no",
                    envelope_from="vendor@example.no",
                    recipient_address="test@myntos.no",
                    filename="mail.pdf",
                    content_type="application/pdf",
                    byte_size=len(b"mail-pdf-bytes"),
                    sha256=_sha(b"mail-pdf-bytes"),
                    storage_key=mail_pdf_key,
                    received_at=datetime(2026, 6, 1, 12, 0, tzinfo=UTC),
                    rendered_from_body=True,
                    raw_eml_storage_key=mail_eml_key,
                    raw_eml_sha256=_sha(SAMPLE_EML),
                )
            )
            db.add(
                BankStatementFile(
                    company_id=cid,
                    filename="bank.csv",
                    content_type="text/csv",
                    byte_size=len(SAMPLE_CSV),
                    sha256=_sha(SAMPLE_CSV),
                    storage_key=bank_key,
                    camt_version="csv",
                )
            )
            db.add(
                CompanyDocument(
                    company_id=cid,
                    title="Avtale",
                    filename="avtale.pdf",
                    content_type="application/pdf",
                    byte_size=len(b"contract-bytes"),
                    sha256=_sha(b"contract-bytes"),
                    storage_key=doc_key,
                )
            )

            # WorkingStore row: must be completely excluded and never inflate missing/errors.
            saft_imp = SaftImport(company_id=cid, status="ready")
            db.add(saft_imp)
            await db.flush()
            db.add(
                SaftImportFile(
                    import_id=saft_imp.id,
                    position=0,
                    filename="export.zip",
                    size=100,
                    storage_key=new_working_key(),
                )
            )
            await db.flush()

            cipher = resolve_storage_cipher(Settings(storage_encryption_key=_fresh_key()))
            assert cipher is not None
            enc_store = LocalDocumentStorage(tmp_path, cipher=cipher)

            # 9 unique primary objects + 1 existing thumbnail = 10 scanned.
            # (photo2 has no thumbnail -> absent optional thumbnail does NOT count as missing!)
            # (invoice_reminder shares pdf_key -> duplicates_skipped == 1!)
            dry = await reencrypt_documents(db, storage=enc_store, cipher=cipher, apply=False)
            assert dry.scanned == 10
            assert dry.reencrypted == 10
            assert dry.already_current == 0
            assert dry.missing == 0
            assert dry.hash_mismatch == 0
            assert dry.errors == 0
            assert dry.duplicates_skipped == 1
            assert dry.by_source["bilag_attachment.storage_key"].reencrypted == 3
            assert dry.by_source["bilag_attachment.thumbnail"].reencrypted == 1
            assert dry.by_source["company.logo_storage_key"].reencrypted == 1
            assert dry.by_source["imported_document.storage_key"].reencrypted == 1
            assert dry.by_source["incoming_mail_document.storage_key"].reencrypted == 1
            assert dry.by_source["incoming_mail_document.raw_eml_storage_key"].reencrypted == 1
            assert dry.by_source["bank_statement_file.storage_key"].reencrypted == 1
            assert dry.by_source["company_document.storage_key"].reencrypted == 1
            assert dry.by_source["invoice_reminder.pdf_storage_key"].scanned == 0

            # Dry-run must not mutate storage.
            assert not is_encrypted_blob(await enc_store.load_raw(pdf_key))
            assert not is_encrypted_blob(await enc_store.load_raw(thumb_key))

            # --limit caps primary objects scanned.
            limited = await reencrypt_documents(
                db, storage=enc_store, cipher=cipher, apply=False, limit=2, include_thumbnails=False
            )
            assert limited.scanned == 2
            assert limited.reencrypted == 2

            # Apply re-encryption.
            applied = await reencrypt_documents(db, storage=enc_store, cipher=cipher, apply=True)
            assert applied.scanned == 10
            assert applied.reencrypted == 10
            assert applied.missing == 0
            assert applied.hash_mismatch == 0
            assert applied.errors == 0

            for obj_key, expected_bytes in (
                (pdf_key, SAMPLE_PDF),
                (img_with_thumb_key, SAMPLE_JPG),
                (thumb_key, b"thumb-jpeg-bytes"),
                (img_without_thumb_key, SAMPLE_JPG + b"2"),
                (logo_key, SAMPLE_PNG),
                (imported_key, b"imported-pdf-bytes"),
                (mail_pdf_key, b"mail-pdf-bytes"),
                (mail_eml_key, SAMPLE_EML),
                (bank_key, SAMPLE_CSV),
                (doc_key, b"contract-bytes"),
            ):
                assert is_encrypted_blob(await enc_store.load_raw(obj_key))
                assert await enc_store.load(obj_key) == expected_bytes

            # Idempotent re-run sees every object as already_current.
            second = await reencrypt_documents(db, storage=enc_store, cipher=cipher, apply=True)
            assert second.scanned == 10
            assert second.already_current == 10
            assert second.reencrypted == 0
    finally:
        await engine.dispose()


# --- Defense-in-depth WorkingStore skip & SHA-256 fail-closed -------------------


async def test_skips_working_store_keys_even_in_unknown_tables_and_fails_closed_on_hash_mismatch(
    tmp_path: Path,
) -> None:
    meta = sa.MetaData()
    docs = sa.Table(
        "custom_docs",
        meta,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("storage_key", sa.String(128), nullable=True),
        sa.Column("sha256", sa.String(64), nullable=True),
    )

    db_path = tmp_path / "custom.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(meta.create_all)

        legacy_store = LocalDocumentStorage(tmp_path / "store", cipher=None)
        good_key = await legacy_store.save(
            content=b"good-bytes", filename="good.pdf", content_type="application/pdf"
        )
        corrupt_key = await legacy_store.save(
            content=b"tampered-bytes", filename="bad.pdf", content_type="application/pdf"
        )
        missing_key = new_key("application/pdf")
        work_key = new_working_key()

        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            await db.execute(
                docs.insert(),
                [
                    {"id": 1, "storage_key": good_key, "sha256": _sha(b"good-bytes")},
                    {"id": 2, "storage_key": corrupt_key, "sha256": _sha(b"expected-different")},
                    {"id": 3, "storage_key": missing_key, "sha256": None},
                    {"id": 4, "storage_key": work_key, "sha256": None},
                    {"id": 5, "storage_key": None, "sha256": None},
                ],
            )
            await db.commit()

            cipher = resolve_storage_cipher(Settings(storage_encryption_key=_fresh_key()))
            assert cipher is not None
            enc_store = LocalDocumentStorage(tmp_path / "store", cipher=cipher)

            summary = await reencrypt_documents(
                db,
                storage=enc_store,
                cipher=cipher,
                apply=True,
                metadata=meta,
            )
            assert summary.scanned == 3
            assert summary.reencrypted == 1
            assert summary.hash_mismatch == 1
            assert summary.missing == 1
            assert summary.errors == 0
            assert summary.skipped_working == 1

            # Good object was encrypted; mismatched object was left untouched (fail closed).
            assert is_encrypted_blob(await enc_store.load_raw(good_key))
            assert await enc_store.load(good_key) == b"good-bytes"
            assert await enc_store.load_raw(corrupt_key) == b"tampered-bytes"
    finally:
        await engine.dispose()


# --- Bounded async concurrency on R2DocumentStorage + KEK rotation + thumbnails -


async def test_r2_concurrent_reencrypt_respects_semaphore_rotates_kek_and_encrypts_thumbnails() -> (
    None
):
    key1 = _fresh_key()
    key2 = _fresh_key()
    cipher1 = resolve_storage_cipher(Settings(storage_encryption_key=key1))
    cipher2 = resolve_storage_cipher(
        Settings(storage_encryption_key=key2, storage_encryption_legacy_keys=key1)
    )
    assert cipher1 is not None and cipher2 is not None

    objects: dict[str, bytes] = {}
    in_flight = 0
    max_in_flight = 0

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.01)
            if request.method == "PUT":
                if request.url.path.endswith("eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee.pdf"):
                    return httpx.Response(503)
                objects[request.url.path] = request.content
                return httpx.Response(200)
            if request.method == "GET":
                data = objects.get(request.url.path)
                if data is None:
                    return httpx.Response(404)
                return httpx.Response(200, content=data)
            return httpx.Response(405)
        finally:
            in_flight -= 1

    r2 = R2DocumentStorage(
        access_key_id="AKID",
        secret_access_key="secret",
        bucket="myntos-bilag",
        endpoint_url="https://acct.eu.r2.cloudflarestorage.com",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
        cipher=cipher2,
    )

    try:
        targets: list[StorageTarget] = []
        expected_plain: dict[str, bytes] = {}

        # 16 legacy plaintext objects
        for i in range(16):
            k = new_key("application/pdf")
            body = f"plaintext-doc-{i}".encode()
            objects[f"/myntos-bilag/{k}"] = body
            expected_plain[k] = body
            targets.append(
                StorageTarget(
                    source="imported_document.storage_key",
                    key=k,
                    expected_sha256s=(_sha(body),),
                )
            )

        # 4 legacy-KEK encrypted objects (need rotation to key2)
        for i in range(4):
            k = new_key("application/pdf")
            body = f"kek1-doc-{i}".encode()
            objects[f"/myntos-bilag/{k}"] = cipher1.encrypt_blob(body, aad=k)
            expected_plain[k] = body
            targets.append(
                StorageTarget(
                    source="bilag_attachment.storage_key",
                    key=k,
                    expected_sha256s=(_sha(body),),
                )
            )

        # 2 already-current objects
        for i in range(2):
            k = new_key("application/pdf")
            body = f"current-doc-{i}".encode()
            objects[f"/myntos-bilag/{k}"] = cipher2.encrypt_blob(body, aad=k)
            expected_plain[k] = body
            targets.append(
                StorageTarget(
                    source="bilag_attachment.storage_key",
                    key=k,
                    expected_sha256s=(_sha(body),),
                )
            )

        # 1 derived thumbnail (plaintext -> encrypted under key2)
        tkey = thumbnail_key(targets[0].key)
        objects[f"/myntos-bilag/{tkey}"] = b"legacy-thumb"
        expected_plain[tkey] = b"legacy-thumb"
        targets.append(StorageTarget(source="bilag_attachment.thumbnail", key=tkey, optional=True))

        # 1 transient PUT failure -> counted as errors without crashing batch
        fail_key = "2026/eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee.pdf"
        objects[f"/myntos-bilag/{fail_key}"] = b"will-fail-put"
        targets.append(
            StorageTarget(
                source="company_document.storage_key",
                key=fail_key,
                expected_sha256s=(_sha(b"will-fail-put"),),
            )
        )

        summary = await reencrypt_targets(
            targets,
            storage=r2,
            cipher=cipher2,
            apply=True,
            concurrency=4,
        )

        assert max_in_flight <= 4
        assert max_in_flight >= 2
        assert summary.scanned == 24
        assert summary.reencrypted == 21
        assert summary.already_current == 2
        assert summary.errors == 1
        assert summary.missing == 0
        assert summary.hash_mismatch == 0

        for k, body in expected_plain.items():
            raw = objects[f"/myntos-bilag/{k}"]
            assert not cipher2.needs_reencrypt(raw)
            assert await r2.load(k) == body
    finally:
        await r2.aclose()


# --- CLI behavior & DB disposal before R2 I/O -----------------------------------


def test_cli_releases_db_before_storage_io_and_prints_zero_pii_summary(
    client: TestClient,
    tmp_path: Path,
    database_url: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    session = register(client, "cli-reenc@example.no", full_name="CLI Reenc")
    org_id: int = session["memberships"][0]["organization_id"]
    company_data = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": "910000004", "name": "SecretCompanyName AS"},
    ).json()
    cid: int = company_data["id"]

    legacy_store = LocalDocumentStorage(tmp_path, cipher=None)
    logo_key = asyncio.run(
        legacy_store.save(content=SAMPLE_PNG, filename="secret-logo.png", content_type="image/png")
    )

    async def _seed() -> None:
        eng = create_async_engine(database_url)
        try:
            async with async_sessionmaker(eng, expire_on_commit=False)() as db:
                company = await db.get(Company, cid)
                assert company is not None
                company.logo_storage_key = logo_key
                await db.commit()
        finally:
            await eng.dispose()

    asyncio.run(_seed())

    cipher = resolve_storage_cipher(Settings(storage_encryption_key=_fresh_key()))
    assert cipher is not None

    events: list[str] = []

    class TrackingStorage(LocalDocumentStorage):
        async def load_raw(self, key: str) -> bytes:
            events.append("storage.load_raw")
            return await super().load_raw(key)

    tracking_store = TrackingStorage(tmp_path, cipher=cipher)
    cli_engine = create_async_engine(database_url)
    cli_factory = async_sessionmaker(cli_engine, expire_on_commit=False)

    async def _tracked_dispose() -> None:
        if "dispose_engine" not in events:
            events.append("dispose_engine")
        await cli_engine.dispose()

    async def _noop_close() -> None:
        return None

    with (
        patch("myntos.storage.reencrypt.resolve_storage_cipher", return_value=cipher),
        patch("myntos.storage.reencrypt.get_storage", return_value=tracking_store),
        patch("myntos.storage.reencrypt.get_session_factory", return_value=cli_factory),
        patch("myntos.storage.reencrypt.dispose_engine", side_effect=_tracked_dispose),
        patch("myntos.storage.reencrypt.close_cached_stores", side_effect=_noop_close),
    ):
        rc = main(["--concurrency", "4", "--table", "company"])

    assert rc == 0
    # DB engine must be disposed BEFORE any object-storage read starts.
    assert events.index("dispose_engine") < events.index("storage.load_raw")

    out = capsys.readouterr().out
    assert "[DRY-RUN]" in out
    assert "company.logo_storage_key: scanned=1 already_current=0 reencrypted=1" in out
    assert (
        "TOTAL scanned=1 already_current=0 reencrypted=1 missing=0 hash_mismatch=0 errors=0" in out
    )
    # Zero PII or storage keys in CLI output.
    assert "SecretCompanyName" not in out
    assert "secret-logo" not in out
    assert logo_key not in out


def test_cli_rejects_invalid_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--concurrency", "0"]) == 2
    assert "--concurrency" in capsys.readouterr().err

    assert main(["--limit", "0"]) == 2
    assert "--limit" in capsys.readouterr().err

    cipher = resolve_storage_cipher(Settings(storage_encryption_key=_fresh_key()))
    assert cipher is not None
    with patch("myntos.storage.reencrypt.resolve_storage_cipher", return_value=cipher):
        assert main(["--table", "saft_import_file"]) == 2
    assert "saft_import_file" in capsys.readouterr().err


async def test_reencrypt_targets_handles_storage_load_error_cleanly(tmp_path: Path) -> None:
    cipher = resolve_storage_cipher(Settings(storage_encryption_key=_fresh_key()))
    assert cipher is not None

    class BrokenStorage(LocalDocumentStorage):
        async def load_raw(self, key: str) -> bytes:
            raise StorageError("simulated outage")

    summary = await reencrypt_targets(
        [StorageTarget(source="bilag_attachment.storage_key", key=new_key("application/pdf"))],
        storage=BrokenStorage(tmp_path, cipher=cipher),
        cipher=cipher,
        apply=False,
    )
    assert summary.scanned == 1
    assert summary.errors == 1
    assert summary.reencrypted == 0


def test_reencrypt_data_covers_every_encrypted_text_column_in_metadata() -> None:
    """Guard against drift between ORM EncryptedText columns and ENCRYPTED_COLUMNS."""
    from myntos.core.field_crypto import EncryptedText
    from myntos.core.reencrypt_data import ENCRYPTED_COLUMNS
    from myntos.db.base import Base
    from myntos.db.models import load_all_core_models

    load_all_core_models()
    discovered: set[tuple[str, str, str]] = set()
    for table in Base.metadata.tables.values():
        for col in table.columns:
            if isinstance(col.type, EncryptedText):
                discovered.add((table.name, col.name, col.type._aad))
                pk_cols = [pk.name for pk in table.primary_key.columns]
                assert pk_cols == ["id"], f"Expected single 'id' PK on {table.name}, got {pk_cols}"

    configured = set(ENCRYPTED_COLUMNS)
    assert len(configured) == len(ENCRYPTED_COLUMNS), "Duplicate entry in ENCRYPTED_COLUMNS"
    assert configured == discovered, (
        f"ENCRYPTED_COLUMNS drift: missing={discovered - configured}, "
        f"extra={configured - discovered}"
    )
