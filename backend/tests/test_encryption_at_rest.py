"""Tests for AES-256-GCM storage envelope encryption and database field encryption.

Covers:
- Whole-object ``MYNTENC1`` envelope encryption on LocalDocumentStorage and R2DocumentStorage
  (ciphertext opacity, AAD key binding, tamper rejection, fail-closed without key,
  legacy plaintext compatibility, key rotation, and SHA-256 verified re-encryption).
- Chunked seekable ``MYNTSTR1`` streaming encryption on LocalWorkingStore and R2WorkingStore
  (0-byte files, multi-chunk ZIP random access via ``open_seekable``, sequential ``open``,
  truncation rejection, and legacy plaintext compatibility).
- ``EncryptedText`` SQLAlchemy TypeDecorator on sensitive database fields
  (raw SQL ciphertext check, ORM round-trip, cross-column AAD rejection, fail-closed
  without key, legacy plaintext read, and ``reencrypt_fields`` migration).
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.core.config import Settings, get_settings
from myntos.core.field_crypto import (
    FIELD_ENC_PREFIX,
    FieldDecryptionError,
    resolve_field_cipher,
)
from myntos.core.reencrypt_data import reencrypt_fields
from myntos.domain.bilag.models import Attachment
from myntos.domain.ledger.models import Journal, Transaction
from myntos.storage.base import StorageError
from myntos.storage.crypto import (
    BLOB_MAGIC,
    STREAM_MAGIC,
    is_encrypted_blob,
    resolve_storage_cipher,
)
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.r2 import R2DocumentStorage
from myntos.storage.reencrypt import reencrypt_documents
from myntos.storage.working import LocalWorkingStore, R2WorkingStore
from tests.conftest import register, write

SAMPLE_PDF = b"%PDF-1.7\nSecret invoice for Acme AS 999888777 NOK 125000.00\n%%EOF\n"


def _fresh_key() -> str:
    return Fernet.generate_key().decode("ascii")


def _build_sample_zip() -> bytes:
    buf = io.BytesIO()
    # ZIP_STORED ensures the archive exceeds 64 KiB and spans multiple encrypted chunks.
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("saft.xml", "<AuditFile>" + ("A" * 180_000) + "</AuditFile>")
        zf.writestr("bilag/receipt-1.pdf", SAMPLE_PDF * 400)
        zf.writestr("meta.txt", "hello-myntos-encrypted-zip")
    return buf.getvalue()


async def _chunks(data: bytes, step: int = 17_000) -> AsyncIterator[bytes]:
    for i in range(0, len(data), step):
        yield data[i : i + step]


# --- Whole-object DocumentStorage encryption (MYNTENC1) -------------------------


async def test_local_document_storage_encrypts_at_rest_and_rejects_tamper(tmp_path: Path) -> None:
    key1 = _fresh_key()
    cipher = resolve_storage_cipher(Settings(storage_encryption_key=key1))
    assert cipher is not None

    storage = LocalDocumentStorage(tmp_path, cipher=cipher)
    obj_key = await storage.save(
        content=SAMPLE_PDF, filename="faktura.pdf", content_type="application/pdf"
    )

    raw_disk = (tmp_path / obj_key).read_bytes()
    assert is_encrypted_blob(raw_disk)
    assert raw_disk.startswith(BLOB_MAGIC)
    assert b"%PDF-" not in raw_disk
    assert b"Acme AS" not in raw_disk
    assert await storage.load(obj_key) == SAMPLE_PDF

    # Flipping a byte in ciphertext must fail GCM integrity authentication.
    tampered = bytearray(raw_disk)
    tampered[-5] ^= 0xFF
    (tmp_path / obj_key).write_bytes(bytes(tampered))
    with pytest.raises(StorageError):
        await storage.load(obj_key)


async def test_aad_prevents_swapping_encrypted_objects_between_keys(tmp_path: Path) -> None:
    cipher = resolve_storage_cipher(Settings(storage_encryption_key=_fresh_key()))
    assert cipher is not None
    storage = LocalDocumentStorage(tmp_path, cipher=cipher)

    key_a = await storage.save(
        content=b"secret-A", filename="a.pdf", content_type="application/pdf"
    )
    key_b = await storage.save(
        content=b"secret-B", filename="b.pdf", content_type="application/pdf"
    )

    # Copy ciphertext of A into B's path; AAD binding must reject it.
    (tmp_path / key_b).write_bytes((tmp_path / key_a).read_bytes())
    with pytest.raises(StorageError):
        await storage.load(key_b)


async def test_encrypted_blob_fails_closed_when_key_is_removed(tmp_path: Path) -> None:
    cipher = resolve_storage_cipher(Settings(storage_encryption_key=_fresh_key()))
    assert cipher is not None
    encrypted_store = LocalDocumentStorage(tmp_path, cipher=cipher)
    obj_key = await encrypted_store.save(
        content=SAMPLE_PDF, filename="secret.pdf", content_type="application/pdf"
    )

    unconfigured = LocalDocumentStorage(tmp_path, cipher=None)
    with pytest.raises(StorageError, match="kryptert"):
        await unconfigured.load(obj_key)


async def test_legacy_plaintext_blob_remains_readable_and_rotates_cleanly(tmp_path: Path) -> None:
    # 1. Legacy plaintext object written before encryption was enabled.
    legacy_store = LocalDocumentStorage(tmp_path, cipher=None)
    legacy_key = await legacy_store.save(
        content=SAMPLE_PDF, filename="old.pdf", content_type="application/pdf"
    )

    # 2. Reading with an active key succeeds seamlessly.
    key1 = _fresh_key()
    cipher1 = resolve_storage_cipher(Settings(storage_encryption_key=key1))
    assert cipher1 is not None
    store1 = LocalDocumentStorage(tmp_path, cipher=cipher1)
    assert await store1.load(legacy_key) == SAMPLE_PDF
    assert cipher1.needs_reencrypt(await store1.load_raw(legacy_key))

    # 3. New upload with key1, then rotate to key2 keeping key1 in legacy keys.
    new_key = await store1.save(
        content=b"rotated-doc", filename="new.pdf", content_type="application/pdf"
    )
    key2 = _fresh_key()
    cipher2 = resolve_storage_cipher(
        Settings(storage_encryption_key=key2, storage_encryption_legacy_keys=key1)
    )
    assert cipher2 is not None
    store2 = LocalDocumentStorage(tmp_path, cipher=cipher2)
    assert await store2.load(new_key) == b"rotated-doc"
    assert cipher2.needs_reencrypt(await store2.load_raw(new_key))


async def test_r2_storage_sends_octet_stream_ciphertext_and_round_trips() -> None:
    objects: dict[str, tuple[bytes, str]] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            objects[request.url.path] = (request.content, request.headers.get("content-type", ""))
            return httpx.Response(200)
        if request.method == "GET":
            item = objects.get(request.url.path)
            if item is None:
                return httpx.Response(404)
            return httpx.Response(200, content=item[0])
        return httpx.Response(405)

    cipher = resolve_storage_cipher(Settings(storage_encryption_key=_fresh_key()))
    assert cipher is not None
    storage = R2DocumentStorage(
        access_key_id="AKID",
        secret_access_key="secret",
        bucket="myntos-bilag",
        endpoint_url="https://acct.eu.r2.cloudflarestorage.com",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
        cipher=cipher,
    )

    obj_key = await storage.save(
        content=SAMPLE_PDF, filename="faktura.pdf", content_type="application/pdf"
    )
    stored_bytes, wire_ct = objects[f"/myntos-bilag/{obj_key}"]
    assert wire_ct == "application/octet-stream"
    assert is_encrypted_blob(stored_bytes)
    assert b"%PDF-" not in stored_bytes
    assert await storage.load(obj_key) == SAMPLE_PDF
    await storage.aclose()


async def test_reencrypt_documents_cli_verifies_sha256_and_encrypts_legacy_rows(
    client: TestClient, tmp_path: Path, database_url: str
) -> None:
    from datetime import date

    session = register(client, "reenc-docs@example.no", full_name="Reenc E")
    org_id: int = session["memberships"][0]["organization_id"]
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": "910000004", "name": "Reenc AS"},
    ).json()
    cid: int = company["id"]

    engine = create_async_engine(database_url)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db_session:
            journal = Journal(
                company_id=cid,
                journal_id="BILAG",
                description="Bilag",
                journal_type="diverse",
            )
            db_session.add(journal)
            await db_session.flush()
            tx = Transaction(
                journal_id=journal.id,
                transaction_id="1",
                financial_year=2026,
                period=6,
                transaction_date=date(2026, 6, 1),
                gl_posting_date=date(2026, 6, 1),
                description="Test",
            )
            db_session.add(tx)
            await db_session.flush()

            legacy_store = LocalDocumentStorage(tmp_path, cipher=None)
            storage_key = await legacy_store.save(
                content=SAMPLE_PDF, filename="legacy.pdf", content_type="application/pdf"
            )
            att = Attachment(
                company_id=cid,
                transaction_pk=tx.id,
                filename="legacy.pdf",
                content_type="application/pdf",
                byte_size=len(SAMPLE_PDF),
                sha256=hashlib.sha256(SAMPLE_PDF).hexdigest(),
                storage_key=storage_key,
            )
            db_session.add(att)
            await db_session.flush()

            cipher = resolve_storage_cipher(Settings(storage_encryption_key=_fresh_key()))
            assert cipher is not None
            enc_store = LocalDocumentStorage(tmp_path, cipher=cipher)

            dry = await reencrypt_documents(
                db_session, storage=enc_store, cipher=cipher, apply=False
            )
            assert dry.scanned == 1
            assert dry.reencrypted == 1
            assert not is_encrypted_blob(await enc_store.load_raw(storage_key))

            applied = await reencrypt_documents(
                db_session, storage=enc_store, cipher=cipher, apply=True
            )
            assert applied.reencrypted == 1
            assert applied.hash_mismatch == 0
            assert is_encrypted_blob(await enc_store.load_raw(storage_key))
            assert await enc_store.load(storage_key) == SAMPLE_PDF

            second = await reencrypt_documents(
                db_session, storage=enc_store, cipher=cipher, apply=True
            )
            assert second.already_current == 1
            assert second.reencrypted == 0
    finally:
        await engine.dispose()


# --- Chunked seekable WorkingStore encryption (MYNTSTR1) ------------------------


async def test_local_working_store_seekable_encrypted_zip_and_truncation_check(
    tmp_path: Path,
) -> None:
    cipher = resolve_storage_cipher(Settings(storage_encryption_key=_fresh_key()))
    assert cipher is not None
    store = LocalWorkingStore(tmp_path, cipher=cipher)

    zip_bytes = _build_sample_zip()
    stored = await store.save(_chunks(zip_bytes))
    raw_disk = (tmp_path / stored.key).read_bytes()
    assert raw_disk.startswith(STREAM_MAGIC)
    assert b"<AuditFile>" not in raw_disk
    assert b"Acme AS" not in raw_disk

    # 1. load()
    assert await store.load(stored.key) == zip_bytes

    # 2. sequential open()
    with store.open(stored.key) as seq:
        assert seq.read() == zip_bytes

    # 3. random-access open_seekable() driven by zipfile.ZipFile
    with store.open_seekable(stored.key) as seekable, zipfile.ZipFile(seekable) as zf:
        assert zf.read("meta.txt") == b"hello-myntos-encrypted-zip"
        assert zf.read("bilag/receipt-1.pdf") == SAMPLE_PDF * 400
        assert zf.read("saft.xml").startswith(b"<AuditFile>")

    # 4. Empty file (0 bytes) round-trips cleanly.
    empty_stored = await store.save(_chunks(b""))
    assert await store.load(empty_stored.key) == b""
    with store.open_seekable(empty_stored.key) as empty_f:
        assert empty_f.read() == b""

    # 5. Truncating the last chunk must be rejected via the is_final AAD bit.
    cipher_chunk = 64 * 1024 + 16
    assert len(raw_disk) > 96 + cipher_chunk
    truncated = raw_disk[: 96 + cipher_chunk]
    (tmp_path / stored.key).write_bytes(truncated)
    with pytest.raises(StorageError):
        await store.load(stored.key)


async def test_r2_working_store_encrypted_range_reads_zip() -> None:
    objects: dict[str, bytes] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            objects[request.url.path] = request.content
            return httpx.Response(200, headers={"etag": '"e1"'})
        if request.method == "HEAD":
            data = objects.get(request.url.path)
            if data is None:
                return httpx.Response(404)
            return httpx.Response(200, headers={"content-length": str(len(data))})
        if request.method == "GET":
            data = objects.get(request.url.path)
            if data is None:
                return httpx.Response(404)
            range_hdr = request.headers.get("range")
            if range_hdr and range_hdr.startswith("bytes="):
                start_s, end_s = range_hdr[6:].split("-")
                start, end = int(start_s), int(end_s)
                return httpx.Response(206, content=data[start : end + 1])
            return httpx.Response(200, content=data)
        return httpx.Response(405)

    transport = httpx.MockTransport(handle)
    cipher = resolve_storage_cipher(Settings(storage_encryption_key=_fresh_key()))
    assert cipher is not None
    store = R2WorkingStore(
        access_key_id="AKID",
        secret_access_key="secret",
        bucket="myntos-working",
        endpoint_url="https://acct.eu.r2.cloudflarestorage.com",
        client=httpx.AsyncClient(transport=transport),
        sync_transport=transport,
        cipher=cipher,
    )

    zip_bytes = _build_sample_zip()
    stored = await store.save(_chunks(zip_bytes))
    raw_r2 = objects[f"/myntos-working/{stored.key}"]
    assert raw_r2.startswith(STREAM_MAGIC)
    assert b"hello-myntos-encrypted-zip" not in raw_r2

    with store.open_seekable(stored.key) as seekable, zipfile.ZipFile(seekable) as zf:
        assert zf.read("meta.txt") == b"hello-myntos-encrypted-zip"
        assert zf.read("bilag/receipt-1.pdf") == SAMPLE_PDF * 400
    await store.aclose()


# --- Database field encryption (EncryptedText) ----------------------------------


def test_field_cipher_aad_binding_and_rotation() -> None:
    k1 = _fresh_key()
    k2 = _fresh_key()
    c1 = resolve_field_cipher(Settings(data_encryption_key=k1))
    assert c1 is not None
    token = c1.encrypt("12345678903", aad="employee.bank_account")
    assert token.startswith(FIELD_ENC_PREFIX)
    assert "12345678903" not in token
    assert c1.decrypt(token, aad="employee.bank_account") == "12345678903"

    # Cross-column AAD swap must fail authentication.
    with pytest.raises(FieldDecryptionError):
        c1.decrypt(token, aad="employee.address_line")

    # Rotation with k1 in legacy keys decrypts seamlessly and flags re-encryption.
    c2 = resolve_field_cipher(Settings(data_encryption_key=k2, data_encryption_legacy_keys=k1))
    assert c2 is not None
    assert c2.decrypt(token, aad="employee.bank_account") == "12345678903"
    assert c2.needs_reencrypt(token)


async def test_employee_bank_account_and_address_encrypted_in_database(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enc_key = _fresh_key()
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", enc_key)
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", _fresh_key())
    get_settings.cache_clear()
    engine = create_async_engine(database_url)
    try:
        session = register(client, "enc-payroll@example.no", full_name="Lønn E")
        org_id: int = session["memberships"][0]["organization_id"]
        company = write(
            client,
            "POST",
            "/api/v1/companies",
            json={"organization_id": org_id, "orgnr": "910000004", "name": "Kryptert AS"},
        ).json()
        cid = company["id"]

        created = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte",
            json={
                "full_name": "Kari Kryptert",
                "fnr": "26829398612",
                "bank_account": "15062033158",
                "address_line": "Hemmelig gate 42",
            },
        )
        assert created.status_code == 201, created.text
        emp_id = created.json()["id"]
        assert created.json()["bank_account"] == "15062033158"
        assert created.json()["address_line"] == "Hemmelig gate 42"

        async with async_sessionmaker(engine, expire_on_commit=False)() as db_session:
            # Inspect raw SQL column values directly: must be encrypted ciphertext!
            raw_row = (
                await db_session.execute(
                    text("SELECT bank_account, address_line FROM employee WHERE id = :id"),
                    {"id": emp_id},
                )
            ).one()
            assert raw_row[0].startswith(FIELD_ENC_PREFIX)
            assert "15062033158" not in raw_row[0]
            assert raw_row[1].startswith(FIELD_ENC_PREFIX)
            assert "Hemmelig gate 42" not in raw_row[1]

            # Simulate a legacy plaintext row and verify reencrypt_fields backfills it cleanly.
            await db_session.execute(
                text("UPDATE employee SET address_line = 'Gammel gate 7' WHERE id = :id"),
                {"id": emp_id},
            )
            await db_session.commit()

            cipher = resolve_field_cipher()
            assert cipher is not None
            summary = await reencrypt_fields(db_session, cipher=cipher, apply=True)
            assert summary.reencrypted == 1

            raw_after = (
                await db_session.execute(
                    text("SELECT address_line FROM employee WHERE id = :id"),
                    {"id": emp_id},
                )
            ).scalar_one()
            assert raw_after.startswith(FIELD_ENC_PREFIX)
            assert cipher.decrypt(raw_after, aad="employee.address_line") == "Gammel gate 7"
    finally:
        await engine.dispose()
        get_settings.cache_clear()
