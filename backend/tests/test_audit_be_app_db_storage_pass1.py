"""Regression tests for Pass-1 audit of be-app-db-storage."""

from __future__ import annotations

import logging
import struct
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from fastapi import Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from myntos.api._error_middleware import _safe_log_path
from myntos.api.errors.handlers import validation_error_handler
from myntos.api.files import (
    FILE_SECURITY_HEADERS,
    content_disposition,
    file_response,
    read_upload_capped,
    safe_download_filename,
)
from myntos.api.v1 import client_errors
from myntos.core.config import Settings
from myntos.db.session import direct_migration_url, is_pooled_database_url
from myntos.db.verify_schema import _check_alembic_targets
from myntos.main import create_app
from myntos.storage import (
    R2DocumentStorage,
    R2WorkingStore,
    StorageError,
    close_cached_stores,
    get_storage,
    get_working_store,
)
from myntos.storage import working as working_module
from myntos.storage.crypto import (
    _BLOB_HEADER_FMT,
    _KID_LEN,
    BLOB_MAGIC,
    STREAM_MAGIC,
    resolve_storage_cipher,
)
from myntos.storage.sigv4 import sign
from tests.conftest import TEST_ORIGIN

WORK_KEY = "work/" + "a" * 32


class _FragmentedStream(httpx.SyncByteStream):
    """Yields body in deliberately tiny chunks (e.g. 3-4 bytes) to test streaming magic checks."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    def __iter__(self) -> Iterator[bytes]:
        yield from self._chunks


async def _async_chunks(*items: bytes) -> AsyncIterator[bytes]:
    for item in items:
        yield item


def _r2_working(
    async_transport: httpx.AsyncBaseTransport,
    sync_transport: httpx.BaseTransport | None = None,
    *,
    bucket: str = "myntos-working",
) -> R2WorkingStore:
    return R2WorkingStore(
        access_key_id="AKID",
        secret_access_key="secret",
        bucket=bucket,
        endpoint_url="https://acct.eu.r2.cloudflarestorage.com",
        client=httpx.AsyncClient(transport=async_transport),
        sync_transport=sync_transport,
    )


# --- Storage crypto, streaming fail-closed & R2 edge cases ----------------------


def test_r2_working_open_fails_closed_on_fragmented_encrypted_magic() -> None:
    """Short first HTTP chunks (< 8 bytes) must not bypass MYNTSTR1 fail-closed detection."""
    encrypted_bytes = STREAM_MAGIC + b"\x00" * 120

    def handle(_request: httpx.Request) -> httpx.Response:
        # Split the 8-byte STREAM_MAGIC across 4+4 byte TCP/HTTP chunks so a
        # single BufferedReader.peek(8) would only observe b"MYNT".
        return httpx.Response(
            200,
            stream=_FragmentedStream(
                [encrypted_bytes[:4], encrypted_bytes[4:8], encrypted_bytes[8:]]
            ),
        )

    store = _r2_working(httpx.MockTransport(handle), httpx.MockTransport(handle))
    with pytest.raises(StorageError, match="kryptert"):
        store.open(WORK_KEY)


def test_r2_working_open_preserves_fragmented_plaintext_stream() -> None:
    """Fragmented plaintext chunks (< 8 bytes) still stream cleanly when cipher is unset."""
    chunks = [b"MY", b"NT", b"PLAIN", b"-12345"]

    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_FragmentedStream(chunks))

    store = _r2_working(httpx.MockTransport(handle), httpx.MockTransport(handle))
    with store.open(WORK_KEY) as stream:
        assert stream.read() == b"".join(chunks)


def test_needs_reencrypt_flags_truncated_or_reserved_blobs_matching_primary_kid() -> None:
    """A truncated MYNTENC1 blob with primary kid must not be treated as ALREADY_CURRENT."""
    key = Fernet.generate_key().decode("ascii")
    cipher = resolve_storage_cipher(Settings(_env_file=None, storage_encryption_key=key))
    assert cipher is not None

    aad = "2026/" + "0" * 32 + ".pdf"
    valid = cipher.encrypt_blob(b"hello", aad=aad)
    assert not cipher.needs_reencrypt(valid)

    # 92-byte header without the 16-byte GCM tag -> must need attention (fail in decrypt).
    header_only = valid[: struct.calcsize(_BLOB_HEADER_FMT)]
    assert cipher.needs_reencrypt(header_only)
    assert cipher.needs_reencrypt(valid[: struct.calcsize(_BLOB_HEADER_FMT) + 8])

    # Non-zero reserved flags with matching kid -> must also be flagged.
    magic, kid, wrap_nonce, wrapped_dek, data_nonce, _ = struct.unpack_from(
        _BLOB_HEADER_FMT, valid, 0
    )
    assert magic == BLOB_MAGIC
    assert len(kid) == _KID_LEN
    bad_flags = (
        struct.pack(_BLOB_HEADER_FMT, magic, kid, wrap_nonce, wrapped_dek, data_nonce, 1)
        + valid[struct.calcsize(_BLOB_HEADER_FMT) :]
    )
    assert cipher.needs_reencrypt(bad_flags)


def test_legacy_keys_decrypt_objects_encrypted_under_retired_gov_fallback_key() -> None:
    """Moving a retired GOVERNMENT_TOKEN_KEY to STORAGE_ENCRYPTION_LEGACY_KEYS stays readable."""
    old_gov = Fernet.generate_key().decode("ascii")
    new_gov = Fernet.generate_key().decode("ascii")
    new_dedicated = Fernet.generate_key().decode("ascii")
    aad = "2026/" + "b" * 32 + ".pdf"

    # Phase 1: deployment encrypted using GOVERNMENT_TOKEN_KEY fallback.
    old_cipher = resolve_storage_cipher(
        Settings(_env_file=None, storage_encryption_key="", government_token_key=old_gov)
    )
    assert old_cipher is not None
    ciphertext = old_cipher.encrypt_blob(b"statutory-pdf", aad=aad)

    # Phase 2: deployment provisions a new dedicated key and rotates old_gov to legacy.
    rotated_cipher = resolve_storage_cipher(
        Settings(
            _env_file=None,
            storage_encryption_key=new_dedicated,
            government_token_key=new_gov,
            storage_encryption_legacy_keys=old_gov,
        )
    )
    assert rotated_cipher is not None
    assert rotated_cipher.decrypt_blob(ciphertext, aad=aad) == b"statutory-pdf"
    assert rotated_cipher.needs_reencrypt(ciphertext)


async def test_encrypt_stream_chunks_validates_chunk_size_and_seek_whence() -> None:
    key = Fernet.generate_key().decode("ascii")
    cipher = resolve_storage_cipher(Settings(_env_file=None, storage_encryption_key=key))
    assert cipher is not None

    with pytest.raises(ValueError, match="chunk_size"):
        async for _ in cipher.encrypt_stream_chunks(
            _async_chunks(b"abc"), aad=WORK_KEY, chunk_size=0
        ):
            pass

    encrypted = b"".join(
        [chunk async for chunk in cipher.encrypt_stream_chunks(_async_chunks(b"abc"), aad=WORK_KEY)]
    )
    with (
        cipher.wrap_seekable_reader(BytesIO(encrypted), aad=WORK_KEY) as reader,
        pytest.raises(ValueError, match="whence"),
    ):
        reader.seek(0, 99)


@pytest.mark.parametrize(
    "body",
    [
        b'<Error xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Code>InternalError</Code></Error>',
        b"   ",
        b"<not-closed",
    ],
)
async def test_r2_complete_rejects_namespaced_error_empty_and_invalid_xml(
    monkeypatch: pytest.MonkeyPatch, body: bytes
) -> None:
    monkeypatch.setattr(working_module, "PART_SIZE", 4)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and "uploads=" in request.url.query.decode():
            return httpx.Response(
                200,
                content=b'<R xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><UploadId>U1</UploadId></R>',
            )
        if request.method == "PUT":
            return httpx.Response(200, headers={"etag": '"e1"'})
        if request.method == "POST":
            return httpx.Response(200, content=body)
        return httpx.Response(204)

    store = _r2_working(httpx.MockTransport(handle))
    with pytest.raises(StorageError):
        await store.save(_async_chunks(b"12345"))


async def test_r2_complete_accepts_leading_keepalive_whitespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(working_module, "PART_SIZE", 4)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and "uploads=" in request.url.query.decode():
            return httpx.Response(
                200,
                content=b'<R xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><UploadId>U1</UploadId></R>',
            )
        if request.method == "PUT":
            return httpx.Response(200, headers={"etag": '"e1"'})
        if request.method == "POST":
            return httpx.Response(200, content=b"   \n  <CompleteMultipartUploadResult/>")
        return httpx.Response(204)

    store = _r2_working(httpx.MockTransport(handle))
    stored = await store.save(_async_chunks(b"12345"))
    assert stored.size == 5


async def test_r2_listing_normalizes_naive_last_modified_to_utc() -> None:
    body = (
        b'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        b"<IsTruncated>false</IsTruncated>"
        b"<Contents><Key>" + WORK_KEY.encode() + b"</Key>"
        b"<LastModified>2026-10-20T10:00:00</LastModified></Contents>"
        b"</ListBucketResult>"
    )
    store = _r2_working(httpx.MockTransport(lambda _: httpx.Response(200, content=body)))
    items = await store.listing()
    assert len(items) == 1
    assert items[0].modified.tzinfo == UTC


def test_sigv4_sign_normalizes_non_utc_aware_datetime_to_utc() -> None:
    oslo_tz = timezone(timedelta(hours=2))
    dt_oslo = datetime(2026, 6, 1, 14, 0, 0, tzinfo=oslo_tz)
    dt_utc = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)

    h_oslo = sign(
        method="GET",
        path="/bucket/key",
        headers={"host": "example.com"},
        content_hash="a" * 64,
        access_key_id="AKID",
        secret_access_key="secret",
        region="auto",
        service="s3",
        now=dt_oslo,
    )
    h_utc = sign(
        method="GET",
        path="/bucket/key",
        headers={"host": "example.com"},
        content_hash="a" * 64,
        access_key_id="AKID",
        secret_access_key="secret",
        region="auto",
        service="s3",
        now=dt_utc,
    )
    assert h_oslo == h_utc


async def test_close_cached_stores_closes_working_store_even_if_doc_store_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    doc_store = R2DocumentStorage(
        access_key_id="a",
        secret_access_key="b",
        bucket="doc",
        endpoint_url="https://acct.eu.r2.cloudflarestorage.com",
    )
    work_store = R2WorkingStore(
        access_key_id="a",
        secret_access_key="b",
        bucket="work",
        endpoint_url="https://acct.eu.r2.cloudflarestorage.com",
    )
    doc_store.aclose = AsyncMock(side_effect=RuntimeError("boom"))  # type: ignore[method-assign]
    work_store.aclose = AsyncMock()  # type: ignore[method-assign]

    get_storage.cache_clear()
    get_working_store.cache_clear()
    monkeypatch.setattr("myntos.storage._r2_storage", lambda _s: doc_store)
    monkeypatch.setattr("myntos.storage._r2_working", lambda _s: work_store)
    monkeypatch.setattr(
        "myntos.storage.get_settings",
        lambda: Settings(_env_file=None, storage_backend="r2"),
    )

    assert get_storage() is doc_store
    assert get_working_store() is work_store

    with pytest.raises(RuntimeError, match="boom"):
        await close_cached_stores()

    work_store.aclose.assert_awaited_once()
    assert get_storage.cache_info().currsize == 0
    assert get_working_store.cache_info().currsize == 0


# --- api/files.py security hardening -------------------------------------------


async def test_api_files_hardens_fallback_media_type_active_inline_and_headers() -> None:
    # Unsafe fallback is sanitized just like filename.
    sanitized_fallback = safe_download_filename("///", fallback='evil";\r\nX-Bad: 1.pdf')
    assert '"' not in sanitized_fallback
    assert ";" not in sanitized_fallback
    assert "\r" not in sanitized_fallback
    assert "\n" not in sanitized_fallback
    assert sanitized_fallback.endswith(".pdf")
    assert safe_download_filename("///", fallback='../../evil";\r\n/1.pdf') == "1.pdf"
    assert safe_download_filename("", fallback="///...") == "dokument"

    # Runtime disposition guard.
    with pytest.raises(ValueError, match="Content-Disposition"):
        content_disposition("inline; X-Evil: 1", "ok.pdf")  # type: ignore[arg-type]

    # CRLF media_type falls back to application/octet-stream.
    crlf_resp = file_response(
        b"data",
        media_type="application/pdf\r\nX-Injected: yes",
        filename="doc.pdf",
        disposition="inline",
    )
    assert crlf_resp.media_type == "application/octet-stream"
    assert "\r" not in crlf_resp.headers["content-type"]

    # Active web MIME types downgrade inline -> attachment even if requested inline.
    for active_mime in (
        "text/html",
        "text/html; charset=utf-8",
        "image/svg+xml",
        "application/xhtml+xml",
        "application/javascript",
        "application/xml",
    ):
        resp = file_response(
            b"<svg onload=alert(1)>",
            media_type=active_mime,
            filename="pic.svg",
            disposition="inline",
        )
        assert resp.headers["content-disposition"].startswith("attachment; "), active_mime

    # Safe inline types remain inline.
    safe_pdf = file_response(
        b"%PDF-1.7",
        media_type="application/pdf",
        filename="faktura.pdf",
        disposition="inline",
    )
    assert safe_pdf.headers["content-disposition"].startswith("inline; ")

    # Protected security headers cannot be weakened via case-mismatched extra_headers.
    protected = file_response(
        b"data",
        media_type="application/pdf",
        filename="faktura.pdf",
        extra_headers={
            "content-security-policy": "default-src *",
            "x-content-type-options": "sniff",
            "content-disposition": "inline; filename=evil.html",
            "Cache-Control": "private, no-store",
        },
    )
    for k, v in FILE_SECURITY_HEADERS.items():
        assert protected.headers[k.lower()] == v
    assert protected.headers["content-disposition"] == 'attachment; filename="faktura.pdf"'
    assert protected.headers["cache-control"] == "private, no-store"

    # Negative max_bytes is rejected.
    with pytest.raises(ValueError, match="max_bytes"):
        await read_upload_capped(UploadFile(file=BytesIO(b"abc"), filename="a.txt"), max_bytes=-1)


# --- Error handlers & middleware -----------------------------------------------


def test_validation_error_handler_returns_422_for_nan_and_infinity_json(client: TestClient) -> None:
    """Non-finite JSON floats must return 422, never crash with HTTP 500."""
    no_raise = TestClient(client.app, raise_server_exceptions=False)
    for payload in (
        b'{"email": NaN, "password": "secret"}',
        b'{"email": Infinity, "password": "secret"}',
        b'{"email": -Infinity, "password": "secret"}',
    ):
        resp = no_raise.post(
            "/api/v1/auth/login",
            content=payload,
            headers={"content-type": "application/json"},
        )
        assert resp.status_code == 422, resp.text


async def test_validation_error_handler_returns_422_for_non_utf8_bytes_input() -> None:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/login",
        "headers": [],
        "query_string": b"",
    }
    request = Request(scope)
    exc = RequestValidationError(
        errors=[
            {
                "type": "json_invalid",
                "loc": ("body", 0),
                "msg": "JSON decode error",
                "input": b"\xff\xfe\x00",
            }
        ]
    )
    resp = await validation_error_handler(request, exc)
    assert resp.status_code == 422


def test_safe_log_path_redacts_multi_slash_feedback_path() -> None:
    assert (
        _safe_log_path("//api/v1/tilbakemeldinger/secret-ref-1234567890", None)
        == "/api/v1/tilbakemeldinger/<redacted>"
    )


# --- Client errors route & access log filter -----------------------------------


def test_client_errors_access_log_filter_handles_multi_slash_and_boundaries() -> None:
    filt = client_errors._NotClientErrorRoute()
    access = logging.getLogger("uvicorn.access")

    def _rec(path: str) -> logging.LogRecord:
        return access.makeRecord(
            "uvicorn.access",
            logging.INFO,
            __file__,
            1,
            '%s - "%s %s HTTP/%s" %d',
            ("203.0.113.10", "POST", path, "1.1", 204),
            None,
        )

    assert filt.filter(_rec("/api/v1/klientfeil")) is False
    assert filt.filter(_rec("//api/v1/klientfeil")) is False
    assert filt.filter(_rec("/api/v1/klientfeil?x=1")) is False
    assert filt.filter(_rec("/api/v1/klientfeil-other")) is True


def test_client_errors_rejects_oversized_content_length_without_buffering(
    client: TestClient,
) -> None:
    client_errors.reset_rate_limit()
    resp = client.post(
        "/api/v1/klientfeil",
        headers={
            "Origin": TEST_ORIGIN,
            "Content-Length": str(client_errors.MAX_BODY_BYTES + 100),
        },
        content=b"{}",
    )
    assert resp.status_code == 400


# --- DB URL helpers, verify_schema & OpenAPI public routes ---------------------


def test_is_pooled_database_url_false_for_sqlite_even_with_env_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DB_DISABLE_STATEMENT_CACHE", "true")
    assert is_pooled_database_url("sqlite+aiosqlite:///./local.db") is False
    assert is_pooled_database_url("postgresql+asyncpg://u:p@127.0.0.1:5432/app") is True


def test_direct_migration_url_handles_uppercase_host_and_preserves_password() -> None:
    upper = "postgresql+asyncpg://u:my-pooler.secret@EP-ABC-POOLER.eu-central-1.aws.neon.tech/db"
    assert direct_migration_url(upper) == (
        "postgresql+asyncpg://u:my-pooler.secret@EP-ABC.eu-central-1.aws.neon.tech/db"
    )


def test_verify_schema_rejects_trailing_newline_in_version_table(tmp_path: Path) -> None:
    engine = sa.create_engine("sqlite://")
    try:
        with engine.connect() as conn:
            mismatches = _check_alembic_targets(conn, [(tmp_path, "alembic_version\n")])
            assert len(mismatches) == 1
            assert "invalid version table name" in mismatches[0]
    finally:
        engine.dispose()


def test_openapi_marks_well_known_discovery_routes_public() -> None:
    schema = create_app().openapi()
    for path in (
        "/.well-known/openid-configuration",
        "/.well-known/openai-apps-challenge",
    ):
        op = schema["paths"][path]["get"]
        assert op["security"] == [], path
        assert "401" not in op["responses"], path
