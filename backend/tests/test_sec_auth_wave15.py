"""Wave 15 security & hardening regression tests for auth, core, storage, and API middleware.

Covers all 13 assigned `#523` items (`#530`):
- `#1`: OAuth refresh `populate_existing=True` + scalar `verify_oauth_refresh_client`.
- `#2`: Held approval `ATTACH_TO_VOUCHER` `voucher_id` fallback + explicit missing-target failure.
- `#3`: `core/field_crypto.py` honors `STORAGE_ENCRYPTION_LEGACY_KEYS` in storage fallback mode.
- `#31`: `api/_error_middleware.py` redacts bearer URL tokens and prefers route templates.
- `#32`: `core/mail.py` + `doc_mail` + `doc_mail_reminders` reject Unicode line separators &
  `Address(addr_spec=...)`-invalid emails without crashing.
- `#33`: `storage/crypto.py` authenticates 0-byte `MYNTSTR1` streams & rejects 96-byte truncation.
- `#34`: `storage/working.py` + `storage/crypto.py` close streams/clients on header-peek failure.
- `#35` & `#108`: 12 missing Pydantic 422 EN translations + 3 deduplicated EN regex pairs.
- `#40`: `mcp_idempotency` + `mcp_mottak` clean orphan R2 blobs on pre-commit failure/cancel
  without deleting blobs once DB commit succeeds.
- `#86`: `passkeys.finish_login` locks `PasskeyCredential FOR UPDATE` + conditional `UPDATE`.
- `#87`: `core/xml_safe.py` handles `namespaces={"": uri}` and unqualified descendants.
- `#88`: `BodySizeLimitMiddleware` rejects non-ASCII `.isdigit()` `Content-Length` cleanly.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import sqlite3
import struct
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.api._error_middleware import OuterErrorLoggingMiddleware, _safe_log_path
from myntos.auth import agent_keys, approvals, passkeys
from myntos.auth.oauth_mcp import oauth as oauth_service
from myntos.auth.oauth_mcp.mcp_mottak import call_mottak_mcp_tool
from myntos.auth.oauth_models import OAuthClient
from myntos.auth.passkey_models import PasskeyCredential
from myntos.core import doc_mail, doc_mail_reminders, error_messages_en, mail
from myntos.core.clock import utc_now
from myntos.core.config import Settings
from myntos.core.field_crypto import resolve_field_cipher
from myntos.core.i18n_audit import looks_like_untranslated_norwegian
from myntos.core.security import BodySizeLimitMiddleware
from myntos.core.xml_safe import parse_xml_clark, serialize_xml_bytes
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.faktura.portal_errors import InvalidPortalRequestError
from myntos.domain.identity.errors import AgentKeyStoppedError
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    AgentKeyStop,
    CompanyMembership,
    IdempotencyRecord,
    OrganizationRole,
    User,
)
from myntos.domain.ledger.models import Company
from myntos.domain.mottak.models import IncomingMailDocument
from myntos.storage.base import DocumentStorage, StorageError
from myntos.storage.crypto import (
    _STREAM_HEADER_LEN,
    _TAG_LEN,
    STREAM_MAGIC,
    resolve_storage_cipher,
)
from myntos.storage.working import LocalWorkingStore, R2WorkingStore
from tests.conftest import register, write


def _setup_company(client: TestClient, *, email: str) -> int:
    session = register(client, email, full_name="Wave15 Test")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": "910000012", "name": f"Wave15 {email}"},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def _minimal_pdf() -> bytes:
    return b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class _MemoryStorage(DocumentStorage):
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.deleted: list[str] = []

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        del filename, content_type
        key = f"doc-{len(self.blobs) + 1}.pdf"
        self.blobs[key] = content
        return key

    async def load(self, key: str) -> bytes:
        return self.blobs[key]

    async def save_derived(self, key: str, *, content: bytes, content_type: str) -> None:
        del content_type
        self.blobs[key] = content

    async def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.blobs.pop(key, None)


# --- #1: OAuth refresh populate_existing + scalar verify_oauth_refresh_client ---


@pytest.mark.asyncio
async def test_wave15_oauth_refresh_sees_concurrent_revocation(
    client: TestClient,
    database_url: str,
) -> None:
    """``verify_oauth_refresh_client`` stays scalar; ``refresh`` reloads via populate_existing."""
    cid = _setup_company(client, email="oauth-w15@example.no")

    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    sf = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sf() as setup_db:
            user = await setup_db.scalar(select(User))
            company = await setup_db.get(Company, cid)
            membership = await setup_db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert user is not None and company is not None and membership is not None
            company.agent_access_enabled = True
            oauth_client = OAuthClient(
                client_id="myntos_oc_w15test",
                name="W15 Client",
                redirect_uris_json=json.dumps(["https://app.example/cb"]),
                created_by_user_id=user.id,
            )
            setup_db.add(oauth_client)
            await setup_db.flush()
            issued = await agent_keys.issue_key(
                setup_db,
                company=company,
                membership=membership,
                user=user,
                name="OAuth Key",
                scopes=frozenset({AgentKeyScope.READ}),
                oauth_client_id=oauth_client.client_id,
            )
            pair = await agent_keys.exchange_connection_key(
                setup_db, issued.connection_key, client="test"
            )
            key_id = issued.key.id
            refresh_token = pair.refresh_token
            await setup_db.commit()

        # Session A validates OAuth client (must NOT hydrate AgentKey/AgentToken into identity map),
        # then Session B revokes the key before Session A calls agent_keys.refresh().
        async with sf() as db_a:
            await oauth_service.verify_oauth_refresh_client(
                db_a,
                refresh_token=refresh_token,
                client_id="myntos_oc_w15test",
            )
            hydrated_types = {type(obj) for obj in db_a.identity_map.values()}
            assert AgentKey not in hydrated_types

            # Even if an earlier helper *did* hydrate AgentKey unlocked, populate_existing wins.
            stale_key = await db_a.get(AgentKey, key_id)
            assert stale_key is not None and stale_key.revoked_at is None

            async with sf() as db_b:
                await db_b.execute(
                    update(AgentKey)
                    .where(AgentKey.id == key_id)
                    .values(revoked_at=utc_now(), revoked_reason=AgentKeyStop.PERSON.value)
                )
                await db_b.commit()

            with pytest.raises(AgentKeyStoppedError):
                await agent_keys.refresh(db_a, refresh_token, client="test")
    finally:
        await engine.dispose()


# --- #2: Held approval ATTACH_TO_VOUCHER voucher_id fallback & missing target ---


@pytest.mark.asyncio
async def test_wave15_approval_run_voucher_id_fallback_and_missing_target() -> None:
    """``approvals.run`` attaches using ``voucher_id`` and records explicit failure if missing."""
    received_paths: list[str] = []

    async def _fake_app(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        while True:
            msg = await receive()
            if not msg.get("more_body", False):
                break
        path = scope["path"]
        received_paths.append(path)
        if path.endswith("/oppgjor"):
            payload = json.dumps({"voucher_id": 777}).encode()
            status_code = 200
        elif path.endswith("/no-id"):
            payload = json.dumps({"ok": True}).encode()
            status_code = 200
        elif path.endswith("/vedlegg"):
            payload = json.dumps({"attached": True}).encode()
            status_code = 201
        else:
            payload = b"{}"
            status_code = 404
        await send(
            {
                "type": "http.response.start",
                "status": status_code,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": payload})

    claimed_voucher_id = approvals.Claimed(
        replay=approvals.Replay(
            approval_id=10,
            key_id=1,
            company_id=42,
            method="POST",
            path="/api/v1/companies/42/oppgjor",
        ),
        company_id=42,
        method="POST",
        path="/api/v1/companies/42/oppgjor",
        query="",
        content_type="application/json",
        body=b"{}",
        form=None,
        form_files=[],
        attachments=[("kvittering.pdf", _minimal_pdf(), "application/pdf")],
        attachments_route="/api/v1/companies/{company_id}/bilag/{id}/vedlegg",
    )
    outcome = await approvals.run(_fake_app, claimed_voucher_id)
    assert outcome.ok is True
    assert "/api/v1/companies/42/bilag/777/vedlegg" in received_paths
    result_data = json.loads(outcome.result)
    assert result_data["attachments"] == [
        {"filename": "kvittering.pdf", "status": 201, "body": {"attached": True}}
    ]

    claimed_missing = approvals.Claimed(
        replay=approvals.Replay(
            approval_id=11,
            key_id=1,
            company_id=42,
            method="POST",
            path="/api/v1/companies/42/no-id",
        ),
        company_id=42,
        method="POST",
        path="/api/v1/companies/42/no-id",
        query="",
        content_type="application/json",
        body=b"{}",
        form=None,
        form_files=[],
        attachments=[("orphaned.pdf", _minimal_pdf(), "application/pdf")],
        attachments_route="/api/v1/companies/{company_id}/bilag/{id}/vedlegg",
    )
    outcome_missing = await approvals.run(_fake_app, claimed_missing)
    assert outcome_missing.ok is True
    missing_data = json.loads(outcome_missing.result)
    assert missing_data["attachments"] == [
        {
            "filename": "orphaned.pdf",
            "status": 500,
            "body": {"code": "attachment_target_missing"},
        }
    ]


# --- #3: Field crypto storage fallback honors STORAGE_ENCRYPTION_LEGACY_KEYS ---


def test_wave15_field_crypto_storage_fallback_rotation() -> None:
    """Rotating ``STORAGE_ENCRYPTION_KEY`` without ``DATA_ENCRYPTION_KEY`` keeps rows readable."""
    old_key = Fernet.generate_key().decode("ascii")
    new_key = Fernet.generate_key().decode("ascii")

    before_cfg = Settings(
        data_encryption_key="",
        data_encryption_legacy_keys="",
        storage_encryption_key=old_key,
        storage_encryption_legacy_keys="",
        payroll_pii_encryption_key="",
        government_token_key="",
    )
    cipher_before = resolve_field_cipher(before_cfg)
    assert cipher_before is not None
    ct_old = cipher_before.encrypt("12345678901", aad="employee.fnr")

    rotated_cfg = Settings(
        data_encryption_key="",
        data_encryption_legacy_keys="",
        storage_encryption_key=new_key,
        storage_encryption_legacy_keys=old_key,
        payroll_pii_encryption_key="",
        government_token_key="",
    )
    cipher_rotated = resolve_field_cipher(rotated_cfg)
    assert cipher_rotated is not None
    assert cipher_rotated.decrypt(ct_old, aad="employee.fnr") == "12345678901"
    assert cipher_rotated.needs_reencrypt(ct_old) is True
    ct_new = cipher_rotated.encrypt("12345678901", aad="employee.fnr")
    assert cipher_rotated.needs_reencrypt(ct_new) is False
    assert cipher_rotated.decrypt(ct_new, aad="employee.fnr") == "12345678901"


# --- #31: Error middleware redacts bearer tokens & prefers matched route ---


@pytest.mark.asyncio
async def test_wave15_error_middleware_redacts_bearer_tokens(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """``_safe_log_path`` and ``OuterErrorLoggingMiddleware`` never leak URL bearer tokens."""
    assert (
        _safe_log_path("/api/v1/vis-dokument/TopSecretDocTok99", None)
        == "/api/v1/vis-dokument/[REDACTED]"
    )
    assert (
        _safe_log_path("/api/v1/frister/kalender/TopSecretCal88.ics", None)
        == "/api/v1/frister/kalender/[REDACTED].ics"
    )
    assert (
        _safe_log_path(
            "/api/v1/vis-dokument/TopSecretDocTok99",
            "GET /api/v1/vis-dokument/{token}",
        )
        == "/api/v1/vis-dokument/{token}"
    )

    async def _exploding_app(_scope: Any, _receive: Any, _send: Any) -> None:
        raise RuntimeError("boom")

    mw = OuterErrorLoggingMiddleware(_exploding_app)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/vis-dokument/SuperSecretBearerToken12345",
        "headers": [],
    }

    async def _noop_receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _noop_send(_msg: dict[str, Any]) -> None:
        return None

    caplog.set_level("ERROR", logger="myntos.api.errors")
    with pytest.raises(RuntimeError, match="boom"):
        await mw(scope, _noop_receive, _noop_send)  # type: ignore[arg-type]
    logged = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "SuperSecretBearerToken12345" not in logged
    assert "/api/v1/vis-dokument/[REDACTED]" in logged


# --- #32: _validate_address rejects Unicode line separators & invalid Address ---


@pytest.mark.asyncio
async def test_wave15_mail_address_validation_hardening() -> None:
    """Unicode line separators, colons, and non-ASCII local parts fail cleanly (no 500)."""
    for bad in (
        "foo\u0085@example.com",
        "foo\u2028@example.com",
        "foo\u2029@example.com",
        "foo@example.com\u2028",
        "foo\u00a0bar@example.com",
        "a:b@example.com",
        "a@b:c.com",
        "øla@example.no",
    ):
        with pytest.raises(ValueError):
            mail._validate_address(bad)
        with pytest.raises(InvalidPortalRequestError):
            doc_mail.build_document_mime_message(
                sender_email="faktura@example.no",
                sender_name="Eksempel AS",
                recipient_email=bad,
                subject="Faktura 1",
                text_body="Hei",
            )

    # Valid ASCII and IDN domain addresses remain accepted.
    assert mail._validate_address("ola.nordmann+tag@firma.no") == "ola.nordmann+tag@firma.no"
    assert mail._validate_address("ola@sør.no") == "ola@sør.no"

    # Reminder sweep catches invalid sender/recipient cleanly without raising.
    bad_sender_settings = doc_mail.EeaDocMailSettings(
        eea_doc_mail_smtp_host="mail.example.no",
        eea_doc_mail_smtp_from="øla@example.no",
    )
    res = await doc_mail_reminders.send_eea_reminder_email(
        recipient_email="kunde@example.no",
        subject="Frist",
        text_body="Husk frist",
        settings=bad_sender_settings,
        app_settings=Settings(mail_check_mx=False),
    )
    assert res.sent is False
    assert res.transient is False


# --- #33 & #34: MYNTSTR1 authenticated empty stream, truncation & leak-free closes ---


@pytest.mark.asyncio
async def test_wave15_stream_crypto_empty_truncation_and_close_on_peek_error(
    tmp_path: Path,
) -> None:
    """0-byte streams emit an authenticated 16-byte final tag; 96-byte truncation is rejected."""
    key = Fernet.generate_key().decode("ascii")
    cipher = resolve_storage_cipher(Settings(storage_encryption_key=key))
    assert cipher is not None

    async def _chunks(data: bytes) -> Any:
        if data:
            yield data

    empty_ct = b"".join(
        [c async for c in cipher.encrypt_stream_chunks(_chunks(b""), aad="k/empty")]
    )
    assert empty_ct.startswith(STREAM_MAGIC)
    assert len(empty_ct) == _STREAM_HEADER_LEN + _TAG_LEN

    # Valid 0-byte encrypted stream decrypts cleanly in all 3 readers.
    assert cipher.decrypt_stream_bytes(empty_ct, aad="k/empty") == b""
    with cipher.wrap_stream_reader(io.BytesIO(empty_ct), aad="k/empty") as seq_reader:
        assert seq_reader.read() == b""
    with cipher.wrap_seekable_reader(io.BytesIO(empty_ct), aad="k/empty") as seek_reader:
        assert seek_reader.read() == b""

    # Tampering the 16-byte tag of a 0-byte stream fails integrity check in all 3 readers.
    tampered_empty = empty_ct[:-1] + bytes([empty_ct[-1] ^ 0x01])
    with pytest.raises(StorageError):
        cipher.decrypt_stream_bytes(tampered_empty, aad="k/empty")
    with (
        pytest.raises(StorageError),
        cipher.wrap_stream_reader(io.BytesIO(tampered_empty), aad="k/empty") as r,
    ):
        r.read()
    with pytest.raises(StorageError):
        cipher.wrap_seekable_reader(io.BytesIO(tampered_empty), aad="k/empty")

    # Truncating a non-empty stream down to its 96-byte header fails in all 3 readers.
    nonempty_ct = b"".join(
        [c async for c in cipher.encrypt_stream_chunks(_chunks(b"hello world"), aad="k/data")]
    )
    header_only = nonempty_ct[:_STREAM_HEADER_LEN]
    with pytest.raises(StorageError):
        cipher.decrypt_stream_bytes(header_only, aad="k/data")
    header_seq_raw = io.BytesIO(header_only)
    with pytest.raises(StorageError):
        cipher.wrap_stream_reader(header_seq_raw, aad="k/data")
    assert header_seq_raw.closed is True
    header_seek_raw = io.BytesIO(header_only)
    with pytest.raises(StorageError):
        cipher.wrap_seekable_reader(header_seek_raw, aad="k/data")
    assert header_seek_raw.closed is True

    # #34: Header-peek I/O failure closes raw streams & httpx.Client cleanly.
    class _FailingStream(io.RawIOBase):
        def readable(self) -> bool:
            return True

        def seekable(self) -> bool:
            return True

        def read(self, _size: int = -1) -> bytes:
            raise OSError("simulated network drop")

        def seek(self, _offset: int, _whence: int = io.SEEK_SET) -> int:
            raise OSError("simulated seek drop")

    bad_seq = _FailingStream()
    with pytest.raises(OSError, match="simulated network drop"):
        cipher.wrap_stream_reader(bad_seq, aad="k/fail")  # type: ignore[arg-type]
    assert bad_seq.closed is True

    bad_seek = _FailingStream()
    with pytest.raises(OSError, match="simulated seek drop"):
        cipher.wrap_seekable_reader(bad_seek, aad="k/fail")  # type: ignore[arg-type]
    assert bad_seek.closed is True

    # R2WorkingStore.open & open_seekable close their httpx.Client on peek failure.
    closed_clients: list[bool] = []

    class _TrackingTransport(httpx.BaseTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            if request.method == "HEAD":
                return httpx.Response(200, headers={"content-length": "128"})

            class _BoomStream(httpx.SyncByteStream):
                def __iter__(self) -> Any:
                    raise httpx.ReadError("mid-peek reset")
                    yield b""

            return httpx.Response(200, stream=_BoomStream())

        def close(self) -> None:
            closed_clients.append(True)

    r2 = R2WorkingStore(
        access_key_id="k",
        secret_access_key="s",
        bucket="b",
        endpoint_url="https://r2.example",
        sync_transport=_TrackingTransport(),
    )
    valid_key = "work/" + "a" * 32
    with pytest.raises(StorageError):
        r2.open(valid_key)
    assert len(closed_clients) == 1

    with pytest.raises(StorageError):
        r2.open_seekable(valid_key)
    assert len(closed_clients) == 2

    # LocalWorkingStore round-trip of 0-byte encrypted file works end-to-end.
    local = LocalWorkingStore(tmp_path, cipher=cipher)
    stored = await local.save(_chunks(b""))
    assert await local.load(stored.key) == b""
    with local.open(stored.key) as fh:
        assert fh.read() == b""
    with local.open_seekable(stored.key) as fh:
        assert fh.read() == b""


# --- #35, #108 & #537: Pydantic 422 EN translations & deduplicated regexes ---


def test_wave15_en_translations_and_deduped_patterns() -> None:
    """All 12 #35 Pydantic 422 strings, #537 CSV cap, and 3 #108 pairs localize cleanly."""
    samples = [
        # #35 (companies_schemas, faktura/schemas, aarsregnskap/schemas)
        "Selskapsnavn må fylles ut",
        "Eksempeldata kan bare legges inn for testforetak",
        "Oppgi minst ett felt: invoice_email_style eller email_logo_layout.",
        "ugyldig boolsk verdi for fortsatt_drift_usikkerhet",
        "ukjent notefelt: ukjent_felt",
        "regnskapsprinsipper må være tekst",
        "regnskapsprinsipper kan være høyst 9999 tegn",
        "egendefinerte_noter må være en liste",
        "du kan ha høyst 20 egendefinerte noter",
        "hver egendefinert note må være et objekt",
        "tittel på egendefinert note kan være høyst 200 tegn",
        "tekst i egendefinert note kan være høyst 9999 tegn",
        # #537, #538, #541 & #545
        "CSV-filen er for stor (maks 5 MB)",
        "Svaret fra NAV overstiger maks tillatt størrelse.",
        "kan ikke godkjenne vaktbytte på en avlyst vakt",
        "vakten tilhører ikke lenger den ansatte som ba om bytte",
        "ikke nok beholdning på Hovedlager etter 2026-03-10 "
        "(tilgjengelig uten negativ fremtidig beholdning: 5, forsøkt overført: 8)",
        "kan ikke endre gjeldskonto på et firmakort som har bokførte transaksjoner. "
        "Reverser de bokførte transaksjonene først eller opprett et nytt kort",
        "kan ikke bokføre verdiendring når beholdningen er 0 andeler",
        "kan ikke endre balansekonto på et driftsmiddel som har bokførte regnskapsmessige "
        "avskrivninger eller nedskrivninger. Reverser hendelsene først",
        "kan ikke endre regnskapsmessig avskrivningsmetode på et driftsmiddel som har "
        "bokførte regnskapsmessige avskrivninger eller nedskrivninger. "
        "Reverser hendelsene først",
        "kostpris kan ikke settes lavere enn allerede bokførte regnskapsmessige "
        "avskrivninger og nedskrivninger (25000.00 kr)",
        "kan ikke reversere utbetalingen så lenge det finnes aktive avdrag, utvidelser "
        "eller renteføringer på lånet. Reverser disse først",
        "Refusjonen inneholder en manuell justering uten mva-fordeling. "
        "Kontroller mva-koden før bokføring.",
        "Refusjonsbeløpet er lavere enn summen av refunderte vare- og fraktlinjer "
        "(for eksempel retur- eller håndteringsgebyr). Kontroller mva-koden på "
        "differansen før bokføring.",
        # #546 (w15-skatt-ekstra)
        "selskapet var ikke mva-registrert 2026-01-15 og har ikke fradragsrett for "
        "omvendt avgiftsplikt (mva-kode 86); bruk kode 87 uten fradragsrett",
        "navn kan være maks 255 tegn",
        "partnummer kan være maks 64 tegn",
        "adresse kan være maks 255 tegn",
        "postnummer kan være maks 16 tegn",
        "poststed kan være maks 128 tegn",
        "poststedet er lengre enn 128 tegn",
        "postnummeret er lengre enn 16 tegn",
        "leveringsstedet er lengre enn 255 tegn",
        "fakturanummer 1001 har ulike organisasjonsnumre på ulike rader (912345678 / 987654321)",
        "fakturanummer 1001 har ulike valutaer på ulike rader (NOK / EUR)",
        "fakturanummer 1001 har ulike fakturadatoer på ulike rader (2026-01-01 / 2026-01-02)",
        "fakturanummer 1001 har ulike leveringsdatoer på ulike rader (2026-01-01 / 2026-01-05)",
        "fakturanummer 1001 har ulike forfallsdatoer på ulike rader (2026-01-15 / 2026-01-20)",
        "fakturanummer 1001 har ulike betalingsdatoer på ulike rader (2026-01-16 / 2026-01-21)",
        "fakturanummer 1001 har ulike valutakurser på ulike rader (11.50 / 11.75)",
        "Gjelder kun aksjeselskap (AS/ASA), ikke ENK.",
        # #554 (w15-mva & skatteetaten)
        "dette mva-oppgjørsbilaget er allerede koblet til en annen termin",
        "terminen passer ikke med selskapets terminlengde for mva",
        "Svaret fra Skatteetatens MVA-register API var for stort.",
        "Svaret fra Skatteetatens API for MVA innsendingsstatus var for stort.",
        "Svaret fra Skatteetatens Frister API var for stort.",
        "Svaret fra Skatteetatens tjeneste for krav og betalinger var for stort.",
        "Svaret fra Skatteetatens tjeneste for skattekort var for stort.",
        "Svaret fra Skatteetatens tjeneste for aksjonærregisteroppgaven var for stort.",
        "Prefill-svaret fra Skatteetaten var for stort.",
        "Skattekort-svaret fra Skatteetaten tilhører et annet organisasjonsnummer.",
        "Avstemmingsrapporten (A07) fra Skatteetaten tilhører et annet organisasjonsnummer.",
        "Svaret fra Skatteetatens MVA-register API tilhører et annet organisasjonsnummer.",
        "Svaret fra Skatteetatens API for MVA innsendingsstatus tilhører et annet "
        "organisasjonsnummer.",
        # #562 (w15-filings: skattemelding, aarsregnskap, aksjonaer)
        "Ikke-fradragsberettigede gjeldsposter er holdt utenfor gjelden i "
        "formuesberegningen (2120 Utsatt skatt, 2500 Betalbar skatt). Utsatt skatt, "
        "avsatt utbytte og ikke fastsatt betalbar skatt gir ikke gjeldsfradrag per 31.12.",
        "Inngående jordbrukskonto (50000 kr) ble ikke lagret fordi jordbrukskonto "
        "først gjelder fra 2025.",
        "Overførte inngående saldo for jordbrukskonto (50000 kr) og tømmerkonto "
        "(20000 kr) til landbrukets skattekort for 2025.",
        "Overførte inngående saldo for jordbrukskonto (50000 kr) til landbrukets "
        "skattekort for 2025.",
        "Overførte inngående saldo for tømmerkonto (20000 kr) til landbrukets skattekort for 2025.",
        "Inngående saldo for jordbrukskonto (50000 kr) og tømmerkonto (20000 kr) "
        "kunne ikke lagres automatisk på skattekortet: conflict",
        "Inngående saldo for jordbrukskonto (50000 kr) kunne ikke lagres automatisk "
        "på skattekortet: conflict",
        "Inngående saldo for tømmerkonto (20000 kr) kunne ikke lagres automatisk "
        "på skattekortet: conflict",
        "Filen inneholdt inngående saldo for jordbrukskonto (50000 kr) og "
        "tømmerkonto (20000 kr). Registrer denne manuelt under Landbruk (skattekort) "
        "når landbrukstillegget er slått på for et enkeltpersonforetak.",
        "Filen inneholdt inngående saldo for jordbrukskonto (50000 kr). Registrer "
        "denne manuelt under Landbruk (skattekort) når landbrukstillegget er slått på "
        "for et enkeltpersonforetak.",
        "Filen inneholdt inngående saldo for tømmerkonto (20000 kr). Registrer "
        "denne manuelt under Landbruk (skattekort) når landbrukstillegget er slått på "
        "for et enkeltpersonforetak.",
        "RR-0002-filen inneholder et beløp utenfor gyldig tallområde.",
        "RR-0002-filen er oppgitt i EUR, men Myntos støtter bare import av årsregnskap i NOK.",
        "Ukjent valør «X» i RR-0002-filen (forventet H, T eller M).",
        "sammenligningstall for salgsinntekt overstiger maksgrense på 15 siffer",
        "beløp for lonnskostnad overstiger maksgrense på 15 siffer",
        "verdi for antall_aarsverk overstiger maks 9 siffer (inntil 2 desimaler)",
        "Antall årsverk (1234567890) overstiger Brønnøysundregistrenes grense på maks "
        "9 siffer (med inntil 2 desimaler) i RR-0002-U.",
        "Rentesats lån til styret (1234567890) overstiger Brønnøysundregistrenes grense "
        "på maks 9 siffer (med inntil 2 desimaler) i RR-0002-U.",
        "Rentesats lån til daglig leder (1234567890) overstiger Brønnøysundregistrenes "
        "grense på maks 9 siffer (med inntil 2 desimaler) i RR-0002-U.",
        "Egne aksjer (antall) (1000000000000000) overstiger Brønnøysundregistrenes "
        "maksgrense på 15 siffer (999 999 999 999 999) i RR-0002-U.",
        "Note 4 (immaterielle eiendeler) (1000000000000000) overstiger "
        "Brønnøysundregistrenes maksgrense på 15 siffer (999 999 999 999 999) i RR-0002-U.",
        "En eller flere regnskapslinjer overstiger Brønnøysundregistrenes maksgrense "
        "på 15 siffer (999 999 999 999 999) i RR-0002-U.",
        "Utbyttet 2025-06-01 kan ikke tildeles egne aksjer («Eksempel AS»). "
        "Selskapets egne aksjer gir ikke rett til utbytte (aksjeloven § 8-1 / § 9-2).",
        "Aksjesplitten 2025-06-01 har 200 nye aksjer, men 150 fordelt på aksjonærene.",
        "Aksjespleisen 2025-06-01 har 50 slettede aksjer, men 40 fordelt på aksjonærene.",
        "Fondsemisjonen 2025-06-01 har 100 nye aksjer, men 80 fordelt på aksjonærene.",
        "Fondsemisjonen 2025-06-01 må ha et beløp større enn 0.",
        "Likvidasjonen 2025-06-01 må ha slettede aksjer fordelt på aksjonærene.",
        "Likvidasjonen 2025-06-01 har 100 slettede aksjer, men 80 fordelt på aksjonærene.",
        "Hendelsen 2025-06-01 sletter 150 aksjer, men aksjeklassen har bare 100 aksjer.",
        "Full likvidasjon 2025-06-01 må slette samtlige 100 aksjer i aksjeklassen "
        "(oppgitt 80 samlet, 80 på aksjonærene).",
        "Kapitalnedsettelsen 2025-06-01 (50000 kr) overstiger aksjekapitalen i "
        "aksjeklassen (30000 kr).",
        "inngående aksjer, pålydende, aksjekapital og overkurs kan ikke være negative",
        "ugyldig fødselsnummer i RF-1086-importen",
        "ugyldig utenlandsk aksjonær-ID i RF-1086-importen",
        "Ugyldig fødselsnummer i RF-1086-filen (forventet 11 siffer).",
        "Inngående antall aksjer i RF-1086-filen kan ikke være negativt.",
        "Inngående pålydende i RF-1086-filen kan ikke være negativt.",
        "Inngående aksjekapital i RF-1086-filen kan ikke være negativt.",
        "Inngående overkurs i RF-1086-filen kan ikke være negativt.",
        "Ugyldig landkode i RF-1086-filen (forventet to bokstaver, f.eks. NO).",
        "Ugyldig utenlandsk aksjonær-ID i RF-1086-filen (maks 12 tegn).",
        "mva-satsen i filen, -5, er ugyldig",
        "Mva-satsen i filen, 100000, er ugyldig.",
        "1 bilag i filen har en ugyldig mva-sats som ikke kan føres: V-1. "
        "Rett bilaget i det gamle programmet eller ta ut filen på nytt.",
        "3 bilag i filen har en ugyldig mva-sats som ikke kan føres: V-1, V-2, V-3. "
        "Rett bilaget i det gamle programmet eller ta ut filen på nytt.",
        "filen gjelder 2024-01-01 til 2025-06-30. Sammenligningen trenger en fil for "
        "ett regnskapsår: ta ut SAF-T-filen for ett år om gangen",
        # #108 deduplicated pairs (with & without period)
        "«Til og med» må være 1. januar 2025 eller senere",
        "«Til og med» må være 1. januar 2025 eller senere.",
        "Begrunnelsen kan være høyst 4000 tegn",
        "Begrunnelsen kan være høyst 4000 tegn.",
        "Debet 1000,00 og kredit 900,00 går ikke i null (differanse 100,00)",
        "Debet 1000,00 og kredit 900,00 går ikke i null (differanse 100,00).",
    ]
    untranslated: list[Any] = []
    with patch.object(
        error_messages_en,
        "report_untranslated_text",
        side_effect=lambda *a, **kw: untranslated.append((a, kw)),
    ):
        for nb in samples:
            out = error_messages_en.localize_text(nb, language="en")
            assert out != nb, f"Untranslated: {nb!r}"
            assert not looks_like_untranslated_norwegian(out), f"Leaked NB: {nb!r} -> {out!r}"
            assert "\u2014" not in out
    assert untranslated == []


# --- #40: MCP mottak orphan blob cleanup vs post-commit cancel preservation ---


@pytest.mark.asyncio
async def test_wave15_mcp_mottak_orphan_cleanup_and_post_commit_preservation(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failed finalize cleans uploaded blobs; CancelledError during commit preserves them."""
    cid = _setup_company(client, email="mcp-w15@example.no")

    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    sf = async_sessionmaker(engine, expire_on_commit=False)
    pdf_b64 = base64.b64encode(_minimal_pdf()).decode("ascii")

    def _ok(payload: dict[str, Any], *, meta: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"ok": True, "payload": payload, "meta": meta}

    def _err(detail: str, code: str) -> dict[str, Any]:
        return {"ok": False, "detail": detail, "code": code}

    try:
        # Case 1: keyed upload fails during finalize commit -> blob deleted, claim released.
        storage1 = _MemoryStorage()
        async with sf() as db:
            user = await db.scalar(select(User))
            company = await db.get(Company, cid)
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert user is not None and company is not None and membership is not None
            access = agent_keys.KeyAccess(
                key=AgentKey(
                    company_id=cid,
                    user_id=user.id,
                    name="MCP",
                    scopes=AgentKeyScope.WRITE.value,
                ),
                user=user,
                role=OrganizationRole.OWNER,
                company_name=company.name,
            )
            real_commit = db.commit
            commit_calls = 0

            async def _fail_finalize_commit() -> None:
                nonlocal commit_calls
                commit_calls += 1
                if commit_calls == 2:
                    raise RuntimeError("simulated finalize commit failure")
                await real_commit()

            monkeypatch.setattr(db, "commit", _fail_finalize_commit)
            with pytest.raises(RuntimeError, match="simulated finalize commit failure"):
                await call_mottak_mcp_tool(
                    db,
                    company=company,
                    membership=membership,
                    access=access,
                    tool_name="upload_to_mottak",
                    arguments={
                        "idempotency_key": "w15-fail-commit-1",
                        "files": [{"filename": "kvittering.pdf", "content_base64": pdf_b64}],
                    },
                    ok_fn=_ok,
                    err_fn=_err,
                    storage=storage1,
                )
        assert storage1.blobs == {}
        assert len(storage1.deleted) == 1
        async with sf() as verify_db:
            assert (await verify_db.scalars(select(IncomingMailDocument))).all() == []
            assert (
                await verify_db.scalars(
                    select(IdempotencyRecord).where(
                        IdempotencyRecord.idempotency_key == "w15-fail-commit-1"
                    )
                )
            ).all() == []

        # Case 2: CancelledError arrives while finalize commit is running -> commit completes
        # via run_uninterruptible and committed blob MUST NOT be deleted.
        storage2 = _MemoryStorage()
        async with sf() as db:
            user = await db.scalar(select(User))
            company = await db.get(Company, cid)
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert user is not None and company is not None and membership is not None
            access = agent_keys.KeyAccess(
                key=AgentKey(
                    company_id=cid,
                    user_id=user.id,
                    name="MCP",
                    scopes=AgentKeyScope.WRITE.value,
                ),
                user=user,
                role=OrganizationRole.OWNER,
                company_name=company.name,
            )
            real_commit2 = db.commit
            commit_calls2 = 0
            in_finalize = asyncio.Event()

            async def _slow_finalize_commit() -> None:
                nonlocal commit_calls2
                commit_calls2 += 1
                if commit_calls2 == 2:
                    in_finalize.set()
                    await asyncio.sleep(0.05)
                await real_commit2()

            monkeypatch.setattr(db, "commit", _slow_finalize_commit)
            task = asyncio.create_task(
                call_mottak_mcp_tool(
                    db,
                    company=company,
                    membership=membership,
                    access=access,
                    tool_name="upload_to_mottak",
                    arguments={
                        "idempotency_key": "w15-cancel-commit-2",
                        "files": [{"filename": "committed.pdf", "content_base64": pdf_b64}],
                    },
                    ok_fn=_ok,
                    err_fn=_err,
                    storage=storage2,
                )
            )
            await in_finalize.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        assert len(storage2.blobs) == 1
        assert storage2.deleted == []
        async with sf() as verify_db:
            docs = (await verify_db.scalars(select(IncomingMailDocument))).all()
            assert len(docs) == 1
            rec = await verify_db.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.idempotency_key == "w15-cancel-commit-2"
                )
            )
            assert rec is not None and rec.state == "completed"
    finally:
        await engine.dispose()


# --- #86: passkeys.finish_login blocks concurrent revocation / sign_count race ---


@pytest.mark.asyncio
async def test_wave15_passkeys_finish_login_guards_concurrent_revocation(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent revocation between signature check and sign_count update is rejected."""
    register(client, "pk-w15@example.no")
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    sf = async_sessionmaker(engine, expire_on_commit=False)
    try:
        priv_key = ec.generate_private_key(ec.SECP256R1())
        pub_pem = (
            priv_key.public_key()
            .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
            .decode("ascii")
        )
        cred_id = passkeys.b64url_encode(b"w15-cred-id-123456")

        async with sf() as setup_db:
            user = await setup_db.scalar(select(User).where(User.email == "pk-w15@example.no"))
            assert user is not None
            setup_db.add(
                PasskeyCredential(
                    user_id=user.id,
                    credential_id=cred_id,
                    public_key_pem=pub_pem,
                    algorithm=-7,
                    sign_count=1,
                    device_name="Test Key",
                )
            )
            await setup_db.commit()
            opts = await passkeys.begin_login(
                setup_db, rp_id="app.example", email="pk-w15@example.no"
            )
            await setup_db.commit()

        rp_hash = hashlib.sha256(opts.rp_id.encode("utf-8")).digest()
        auth_data = rp_hash + bytes([0x05]) + struct.pack(">I", 2)  # UP|UV, sign_count=2
        client_data = json.dumps(
            {
                "type": "webauthn.get",
                "challenge": opts.challenge,
                "origin": "https://app.example",
                "crossOrigin": False,
            }
        ).encode("utf-8")
        sig = priv_key.sign(
            auth_data + hashlib.sha256(client_data).digest(),
            ec.ECDSA(hashes.SHA256()),
        )

        # Simulate concurrent revocation happening right after cred was hydrated unlocked
        # (during signature verification, before finish_login locks PasskeyCredential).
        db_file_path = database_url.removeprefix("sqlite+aiosqlite:///")
        orig_verify = passkeys.verify_webauthn_signature

        def _verify_and_revoke(**kwargs: Any) -> bool:
            ok = orig_verify(**kwargs)
            assert ok is True
            with sqlite3.connect(db_file_path) as conn:
                conn.execute(
                    "UPDATE passkey_credential SET revoked_at = ? WHERE credential_id = ?",
                    (utc_now().isoformat(" "), cred_id),
                )
                conn.commit()
            return ok

        monkeypatch.setattr(passkeys, "verify_webauthn_signature", _verify_and_revoke)

        async with sf() as login_db:
            with pytest.raises(passkeys.PasskeyVerificationError):
                await passkeys.finish_login(
                    login_db,
                    credential_id=cred_id,
                    client_data_json_b64=passkeys.b64url_encode(client_data),
                    authenticator_data_b64=passkeys.b64url_encode(auth_data),
                    signature_b64=passkeys.b64url_encode(sig),
                    allowed_origins=frozenset({"https://app.example"}),
                )
    finally:
        await engine.dispose()


# --- #87: xml_safe empty-prefix namespace & unqualified descendants ---


def test_wave15_xml_safe_namespaces_and_unqualified_descendants() -> None:
    """``namespaces={'': uri}`` emits ``xmlns`` and unqualified descendants emit ``xmlns=''``."""
    ns = "urn:example:invoice:v1"
    root = ET.Element(f"{{{ns}}}Root")
    local = ET.SubElement(root, "Local")
    grand = ET.SubElement(local, "GrandChild")
    grand.text = "plain"
    back_in = ET.SubElement(local, f"{{{ns}}}BackIn")
    back_in.text = "namespaced"

    xml_bytes = serialize_xml_bytes(root, namespaces={"": ns})
    assert b'xmlns="urn:example:invoice:v1"' in xml_bytes
    assert b'<Local xmlns="">' in xml_bytes

    parsed = parse_xml_clark(xml_bytes)
    assert parsed.tag == f"{{{ns}}}Root"
    children = list(parsed)
    assert children[0].tag == "Local"
    sub = list(children[0])
    assert sub[0].tag == "GrandChild" and sub[0].text == "plain"
    assert sub[1].tag == f"{{{ns}}}BackIn" and sub[1].text == "namespaced"

    # Unqualified root with namespaced child must keep root unqualified.
    unqual_root = ET.Element("Outer")
    ET.SubElement(unqual_root, f"{{{ns}}}Inner").text = "ok"
    unqual_bytes = serialize_xml_bytes(unqual_root, default_namespace=ns)
    parsed_unqual = parse_xml_clark(unqual_bytes)
    assert parsed_unqual.tag == "Outer"
    assert next(iter(parsed_unqual)).tag == f"{{{ns}}}Inner"


# --- #88: BodySizeLimitMiddleware rejects non-ASCII superscript Content-Length ---


@pytest.mark.asyncio
async def test_wave15_body_size_limit_rejects_unicode_superscript_digit() -> None:
    """Superscript ``²`` (where ``str.isdigit()`` is True) returns HTTP 413 instead of 500."""
    called = False

    async def _inner(_scope: Any, _receive: Any, _send: Any) -> None:
        nonlocal called
        called = True

    mw = BodySizeLimitMiddleware(_inner, body=1024, upload=1024, large_uploads=())
    responses: list[dict[str, Any]] = []

    async def _send(msg: dict[str, Any]) -> None:
        responses.append(msg)

    async def _receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    # Latin-1 byte 0xB2 decodes as U+00B2 '²' (isdigit() == True, int('²') raises ValueError).
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/companies",
        "headers": [(b"content-length", b"\xb2")],
    }
    await mw(scope, _receive, _send)  # type: ignore[arg-type]
    assert called is False
    start = next(m for m in responses if m["type"] == "http.response.start")
    assert start["status"] == 413
