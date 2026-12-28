"""External zero-PII erasure ledger for Neon point-in-time restore (PITR) GDPR safety.

Neon's point-in-time recovery retains historical PostgreSQL pages across its
restore window. Restoring a backup taken before a GDPR account erasure
(art. 17) or a post-retention company purge (art. 5(1)(e)) would otherwise
resurrect erased personal data.

This module records every committed account erasure and post-retention company
purge **outside PostgreSQL** under the dedicated ``_erasure_ledger/`` key
prefix in the configured document store (EU R2 in production, or local disk in
self-hosted deployments) or in an explicit local directory
(``ERASURE_LEDGER_DIR``).

**Strictly zero PII:** ledger entries contain ONLY numeric IDs, a boolean flag,
an event kind, and a UTC ISO-8601 timestamp:

- ``{"kind": "user_erasure", "user_id": 42, "keeps_name": true, "erased_at": "..."}``
- ``{"kind": "company_purge", "company_id": 7, "purged_at": "..."}``

Emails, names, organisation numbers, and accounting content are NEVER stored
here. Entries older than ``retention_days`` (default 35 days, safely exceeding
Neon's PITR window) are pruned automatically so the ledger stays tiny and does
not outlive the backups it protects.

Recording is always **best-effort post-commit**: failures log a static zero-PII
``ERROR`` (reaching ``/drift/`` per ``docs/operator.md``) and never abort an
erasure or company purge.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol
from xml.etree import ElementTree as ET
from xml.parsers import expat

import httpx
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from sqlalchemy.util import await_only

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.xml_safe import DeclarationRefusedError, parse_xml_clark
from myntos.storage import _r2_access
from myntos.storage.base import DocumentStorage, StorageError
from myntos.storage.crypto import StorageCipher, is_encrypted_blob, resolve_storage_cipher
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.r2 import REGION, SERVICE, TIMEOUT, R2DocumentStorage, host_header
from myntos.storage.sigv4 import EMPTY_PAYLOAD_HASH, canonical_query, payload_hash, sign

logger = logging.getLogger(__name__)

LEDGER_PREFIX = "_erasure_ledger/"

# Strictly bounded key grammar so ledger paths can never traverse or collide
# with bilag archive keys (``yyyy/<32hex>.<ext>``) or thumbnails (``derived/``).
LEDGER_KEY_PATTERN = re.compile(
    r"^_erasure_ledger/(?:user|company)-[0-9]+-[0-9]{8}T[0-9]{12}Z(?:-[0-9a-f]{6})?\.json\Z"
)

_S3 = "{http://s3.amazonaws.com/doc/2006-03-01/}"
_PENDING_INFO_KEY = "_myntos_pitr_ledger_pending"
_HOOKED_INFO_KEY = "_myntos_pitr_ledger_hooked"

LedgerEntryKind = Literal["user_erasure", "company_purge"]


class InvalidLedgerKeyError(ValueError):
    """The key is not a valid ``_erasure_ledger/`` entry key."""


def validate_ledger_key(key: str) -> str:
    """Return ``key`` if it matches :data:`LEDGER_KEY_PATTERN`, else raise."""
    if not LEDGER_KEY_PATTERN.match(key):
        raise InvalidLedgerKeyError(f"invalid erasure ledger key: {key!r}")
    return key


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _format_iso(value: datetime) -> str:
    return _as_utc(value).isoformat().replace("+00:00", "Z")


def _parse_iso(raw: object) -> datetime:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("missing ISO timestamp")
    return _as_utc(datetime.fromisoformat(raw.strip()))


@dataclass(frozen=True)
class ErasureLedgerEntry:
    """One strictly zero-PII PITR erasure/purge marker stored outside PostgreSQL."""

    kind: LedgerEntryKind
    user_id: int | None = None
    keeps_name: bool | None = None
    erased_at: datetime | None = None
    company_id: int | None = None
    purged_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.kind == "user_erasure":
            if (
                not isinstance(self.user_id, int)
                or isinstance(self.user_id, bool)
                or self.user_id <= 0
            ):
                raise ValueError("user_erasure requires a positive integer user_id")
            if not isinstance(self.keeps_name, bool):
                raise ValueError("user_erasure requires a boolean keeps_name")
            if not isinstance(self.erased_at, datetime):
                raise ValueError("user_erasure requires an erased_at datetime")
            if self.company_id is not None or self.purged_at is not None:
                raise ValueError("user_erasure must not carry company_purge fields")
        elif self.kind == "company_purge":
            if (
                not isinstance(self.company_id, int)
                or isinstance(self.company_id, bool)
                or self.company_id <= 0
            ):
                raise ValueError("company_purge requires a positive integer company_id")
            if not isinstance(self.purged_at, datetime):
                raise ValueError("company_purge requires a purged_at datetime")
            if (
                self.user_id is not None
                or self.keeps_name is not None
                or self.erased_at is not None
            ):
                raise ValueError("company_purge must not carry user_erasure fields")
        else:
            raise ValueError(f"unsupported ledger entry kind: {self.kind!r}")

    @property
    def recorded_at(self) -> datetime:
        ts = self.erased_at if self.kind == "user_erasure" else self.purged_at
        assert ts is not None  # noqa: S101
        return _as_utc(ts)

    def build_key(self) -> str:
        """Build a unique, safe ``_erasure_ledger/`` object key for this entry."""
        stamp = self.recorded_at.strftime("%Y%m%dT%H%M%S%fZ")
        nonce = uuid.uuid4().hex[:6]
        if self.kind == "user_erasure":
            key = f"{LEDGER_PREFIX}user-{self.user_id}-{stamp}-{nonce}.json"
        else:
            key = f"{LEDGER_PREFIX}company-{self.company_id}-{stamp}-{nonce}.json"
        return validate_ledger_key(key)

    def to_json_dict(self) -> dict[str, Any]:
        """Serialize strictly non-PII fields to a JSON-compatible dictionary."""
        if self.kind == "user_erasure":
            assert self.erased_at is not None  # noqa: S101
            return {
                "kind": "user_erasure",
                "user_id": self.user_id,
                "keeps_name": self.keeps_name,
                "erased_at": _format_iso(self.erased_at),
            }
        assert self.purged_at is not None  # noqa: S101
        return {
            "kind": "company_purge",
            "company_id": self.company_id,
            "purged_at": _format_iso(self.purged_at),
        }

    def to_bytes(self) -> bytes:
        return json.dumps(self.to_json_dict(), sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )

    @classmethod
    def from_bytes(cls, payload: bytes) -> ErasureLedgerEntry:
        """Parse and validate a JSON ledger payload, discarding any unexpected fields."""
        raw = json.loads(payload.decode("utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("ledger entry payload must be a JSON object")
        kind = raw.get("kind")
        if kind == "user_erasure":
            return cls(
                kind="user_erasure",
                user_id=raw.get("user_id"),
                keeps_name=raw.get("keeps_name"),
                erased_at=_parse_iso(raw.get("erased_at")),
            )
        if kind == "company_purge":
            return cls(
                kind="company_purge",
                company_id=raw.get("company_id"),
                purged_at=_parse_iso(raw.get("purged_at")),
            )
        raise ValueError(f"unsupported ledger entry kind: {kind!r}")


class ErasureLedgerStore(Protocol):
    """External durable store for zero-PII PITR erasure markers."""

    async def put(self, key: str, payload: bytes) -> None: ...

    async def get(self, key: str) -> bytes | None: ...

    async def list_keys(self) -> list[str]: ...

    async def delete(self, key: str) -> None: ...


class LocalErasureLedgerStore:
    """Filesystem-backed erasure ledger (explicit ``ERASURE_LEDGER_DIR`` or local storage)."""

    def __init__(self, root: Path, *, include_prefix: bool = True) -> None:
        self._root = root
        self._include_prefix = include_prefix

    @property
    def directory(self) -> Path:
        return self._root / LEDGER_PREFIX.rstrip("/") if self._include_prefix else self._root

    def _path(self, key: str) -> Path:
        validated = validate_ledger_key(key)
        filename = validated[len(LEDGER_PREFIX) :]
        return self.directory / filename

    def put_sync(self, key: str, payload: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            partial.write_bytes(payload)
            partial.replace(path)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise

    async def put(self, key: str, payload: bytes) -> None:
        await asyncio.to_thread(self.put_sync, key, payload)

    async def get(self, key: str) -> bytes | None:
        path = self._path(key)
        try:
            return await asyncio.to_thread(path.read_bytes)
        except FileNotFoundError:
            return None

    async def list_keys(self) -> list[str]:
        return await asyncio.to_thread(self._list_sync)

    def _list_sync(self) -> list[str]:
        folder = self.directory
        if not folder.is_dir():
            return []
        keys: list[str] = []
        for path in sorted(folder.iterdir()):
            if not path.is_file():
                continue
            candidate = f"{LEDGER_PREFIX}{path.name}"
            if LEDGER_KEY_PATTERN.match(candidate):
                keys.append(candidate)
        return keys

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, missing_ok=True)


class R2ErasureLedgerStore:
    """S3/R2-backed erasure ledger under ``_erasure_ledger/`` in the configured EU bucket."""

    def __init__(
        self,
        *,
        access_key_id: str,
        secret_access_key: str,
        bucket: str,
        endpoint_url: str,
        client: httpx.AsyncClient | None = None,
        owns_client: bool | None = None,
        cipher: StorageCipher | None = None,
    ) -> None:
        self._access_key_id = access_key_id
        self._secret_access_key = secret_access_key
        self._bucket = bucket
        self._endpoint = httpx.URL(endpoint_url.rstrip("/"))
        self._client = client or httpx.AsyncClient(
            timeout=TIMEOUT, follow_redirects=False, trust_env=False
        )
        self._owns_client = (client is None) if owns_client is None else owns_client
        self._cipher = cipher

    @classmethod
    def from_r2_storage(cls, storage: R2DocumentStorage) -> R2ErasureLedgerStore:
        """Share credentials, bucket, and connection pool with an existing R2 storage instance."""
        return cls(
            access_key_id=storage._access_key_id,
            secret_access_key=storage._secret_access_key,
            bucket=storage._bucket,
            endpoint_url=str(storage._endpoint),
            client=storage._client,
            owns_client=False,
            cipher=storage._cipher,
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> R2ErasureLedgerStore | None:
        """Build from ``settings`` when R2 is configured, else return ``None``."""
        try:
            access = _r2_access(settings, bucket_setting="R2_BUCKET", bucket=settings.r2_bucket)
        except Exception:
            return None
        return cls(
            access_key_id=access.access_key_id,
            secret_access_key=access.secret_access_key,
            bucket=access.bucket,
            endpoint_url=access.endpoint_url,
            owns_client=True,
            cipher=resolve_storage_cipher(settings),
        )

    def _path(self, key: str | None) -> str:
        bucket = f"{self._endpoint.path.rstrip('/')}/{self._bucket}"
        return bucket if key is None else f"{bucket}/{validate_ledger_key(key)}"

    async def _send(
        self,
        method: str,
        key: str | None,
        *,
        query: dict[str, str] | None = None,
        body: bytes = b"",
        content_type: str | None = None,
    ) -> httpx.Response:
        path = self._path(key)
        query_string = canonical_query(query or {})
        headers = {"host": host_header(self._endpoint)}
        if content_type is not None:
            headers["content-type"] = content_type
            headers["content-length"] = str(len(body))
        signed = sign(
            method=method,
            path=path,
            query=query_string,
            headers=headers,
            content_hash=payload_hash(body) if body else EMPTY_PAYLOAD_HASH,
            access_key_id=self._access_key_id,
            secret_access_key=self._secret_access_key,
            region=REGION,
            service=SERVICE,
            now=utc_now(),
        )
        raw_path = path + (f"?{query_string}" if query_string else "")
        url = self._endpoint.copy_with(raw_path=raw_path.encode("ascii"))
        try:
            return await self._client.request(method, url, headers=signed, content=body)
        except httpx.HTTPError as error:
            raise StorageError(f"could not reach erasure ledger store: {error}") from error

    async def put(self, key: str, payload: bytes) -> None:
        validated = validate_ledger_key(key)
        if self._cipher is not None:
            body = self._cipher.encrypt_blob(payload, aad=validated)
            wire_content_type = "application/octet-stream"
        else:
            body = payload
            wire_content_type = "application/json"
        response = await self._send("PUT", validated, body=body, content_type=wire_content_type)
        if response.status_code not in (200, 201):
            raise StorageError(
                f"could not write erasure ledger entry in R2 (HTTP {response.status_code})"
            )

    async def get(self, key: str) -> bytes | None:
        validated = validate_ledger_key(key)
        response = await self._send("GET", validated)
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise StorageError(
                f"could not read erasure ledger entry from R2 (HTTP {response.status_code})"
            )
        raw = response.content
        if self._cipher is not None:
            return self._cipher.decrypt_blob(raw, aad=validated)
        if is_encrypted_blob(raw):
            raise StorageError("erasure ledger entry is encrypted without a configured key")
        return raw

    async def list_keys(self) -> list[str]:
        found: list[str] = []
        token: str | None = None
        for _ in range(1000):
            query = {"list-type": "2", "prefix": LEDGER_PREFIX}
            if token is not None:
                query["continuation-token"] = token
            response = await self._send("GET", None, query=query)
            if response.status_code != 200:
                raise StorageError(
                    f"could not list erasure ledger entries in R2 (HTTP {response.status_code})"
                )
            try:
                page = parse_xml_clark(response.content)
            except (DeclarationRefusedError, expat.ExpatError, ET.ParseError, ValueError) as error:
                raise StorageError("R2 returned invalid XML for erasure ledger listing") from error
            for item in page.iter(f"{_S3}Contents"):
                key = item.findtext(f"{_S3}Key") or ""
                if LEDGER_KEY_PATTERN.match(key):
                    found.append(key)
            token = page.findtext(f"{_S3}NextContinuationToken")
            if page.findtext(f"{_S3}IsTruncated") != "true" or not token:
                return sorted(found)
        raise StorageError("R2 erasure ledger listing exceeded page limit")

    async def delete(self, key: str) -> None:
        validated = validate_ledger_key(key)
        response = await self._send("DELETE", validated)
        if response.status_code not in (200, 204, 404):
            raise StorageError(
                f"could not delete erasure ledger entry in R2 (HTTP {response.status_code})"
            )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


def is_ledger_configured(settings: Settings | None = None) -> bool:
    """Whether an external erasure ledger store is active for this deployment."""
    cfg = settings or get_settings()
    if cfg.erasure_ledger_path is not None:
        return True
    if cfg.environment == "test":
        return False
    if cfg.storage_backend == "r2":
        try:
            _r2_access(cfg, bucket_setting="R2_BUCKET", bucket=cfg.r2_bucket)
        except Exception:
            return False
        return True
    return True


def resolve_ledger_store(
    *,
    storage: DocumentStorage | None = None,
    ledger_store: ErasureLedgerStore | None = None,
    settings: Settings | None = None,
) -> tuple[ErasureLedgerStore | None, bool]:
    """Resolve the active erasure ledger store and whether the caller owns its lifecycle.

    Precedence:
    1. Explicitly injected ``ledger_store`` (caller owns it).
    2. Explicit ``ERASURE_LEDGER_DIR`` in settings (works in every environment, tests included).
    3. ``R2DocumentStorage`` passed in ``storage`` -> ``_erasure_ledger/`` prefix in R2.
    4. ``LocalDocumentStorage`` passed in ``storage`` -> ``_erasure_ledger/`` under its root
       (graceful no-op when ``environment == "test"`` so unrelated tests stay clean).
    5. Fallback from ``settings`` when ``storage`` is omitted (graceful no-op in tests).
    """
    if ledger_store is not None:
        return ledger_store, False
    cfg = settings or get_settings()
    if cfg.erasure_ledger_path is not None:
        return LocalErasureLedgerStore(cfg.erasure_ledger_path, include_prefix=False), False
    if isinstance(storage, R2DocumentStorage):
        return R2ErasureLedgerStore.from_r2_storage(storage), False
    if isinstance(storage, LocalDocumentStorage):
        if cfg.environment == "test":
            return None, False
        return LocalErasureLedgerStore(storage._root, include_prefix=True), False
    if cfg.environment == "test":
        return None, False
    if cfg.storage_backend == "r2":
        store = R2ErasureLedgerStore.from_settings(cfg)
        return store, store is not None
    return LocalErasureLedgerStore(cfg.local_storage_path, include_prefix=True), False


async def _close_if_owned(store: ErasureLedgerStore | None, owned: bool) -> None:
    if owned and isinstance(store, R2ErasureLedgerStore):
        await store.aclose()


async def record_user_erasure(
    *,
    user_id: int,
    keeps_name: bool,
    erased_at: datetime | None = None,
    storage: DocumentStorage | None = None,
    ledger_store: ErasureLedgerStore | None = None,
    settings: Settings | None = None,
) -> str | None:
    """Best-effort write of a zero-PII ``user_erasure`` marker to the external ledger.

    Never raises: a failure logs a static zero-PII ``ERROR`` so it surfaces on
    ``/drift/`` without aborting a committed GDPR account erasure.
    """
    store: ErasureLedgerStore | None = None
    owned = False
    try:
        store, owned = resolve_ledger_store(
            storage=storage, ledger_store=ledger_store, settings=settings
        )
        if store is None:
            return None
        entry = ErasureLedgerEntry(
            kind="user_erasure",
            user_id=user_id,
            keeps_name=keeps_name,
            erased_at=erased_at or utc_now(),
        )
        key = entry.build_key()
        await store.put(key, entry.to_bytes())
        return key
    except Exception:
        logger.exception("Failed to record PITR erasure ledger entry for user erasure")
        return None
    finally:
        await _close_if_owned(store, owned)


async def record_company_purge(
    *,
    company_id: int,
    purged_at: datetime | None = None,
    storage: DocumentStorage | None = None,
    ledger_store: ErasureLedgerStore | None = None,
    settings: Settings | None = None,
) -> str | None:
    """Best-effort write of a zero-PII ``company_purge`` marker to the external ledger.

    Never raises: a failure logs a static zero-PII ``ERROR`` so it surfaces on
    ``/drift/`` without aborting a committed post-retention company purge.
    """
    store: ErasureLedgerStore | None = None
    owned = False
    try:
        store, owned = resolve_ledger_store(
            storage=storage, ledger_store=ledger_store, settings=settings
        )
        if store is None:
            return None
        entry = ErasureLedgerEntry(
            kind="company_purge",
            company_id=company_id,
            purged_at=purged_at or utc_now(),
        )
        key = entry.build_key()
        await store.put(key, entry.to_bytes())
        return key
    except Exception:
        logger.exception("Failed to record PITR erasure ledger entry for company purge")
        return None
    finally:
        await _close_if_owned(store, owned)


def _run_after_commit(session: Session) -> None:
    callbacks: list[Callable[[], Awaitable[None]]] = list(session.info.pop(_PENDING_INFO_KEY, ()))
    for callback in callbacks:
        try:
            await_only(callback())
        except Exception:
            logger.exception("Failed to execute post-commit PITR erasure ledger hook")


def _clear_on_rollback(session: Session) -> None:
    session.info.pop(_PENDING_INFO_KEY, None)


def schedule_user_erasure(
    db: AsyncSession,
    *,
    user_id: int,
    keeps_name: bool,
    storage: DocumentStorage | None = None,
    ledger_store: ErasureLedgerStore | None = None,
    settings: Settings | None = None,
) -> None:
    """Queue a post-commit ``user_erasure`` ledger write on ``db``.

    Runs strictly after ``db.commit()`` succeeds and is discarded automatically
    on ``db.rollback()`` so an aborted transaction never creates a false
    erasure marker in the external ledger.
    """
    sync_session = db.sync_session
    pending: list[Callable[[], Awaitable[None]]] = sync_session.info.setdefault(
        _PENDING_INFO_KEY, []
    )

    async def _write() -> None:
        await record_user_erasure(
            user_id=user_id,
            keeps_name=keeps_name,
            storage=storage,
            ledger_store=ledger_store,
            settings=settings,
        )

    pending.append(_write)
    if not sync_session.info.get(_HOOKED_INFO_KEY):
        sync_session.info[_HOOKED_INFO_KEY] = True
        event.listen(sync_session, "after_commit", _run_after_commit)
        event.listen(sync_session, "after_rollback", _clear_on_rollback)


def schedule_company_purge(
    db: AsyncSession,
    *,
    company_id: int,
    storage: DocumentStorage | None = None,
    ledger_store: ErasureLedgerStore | None = None,
    settings: Settings | None = None,
) -> None:
    """Queue a post-commit ``company_purge`` ledger write on ``db``.

    Runs strictly after ``db.commit()`` succeeds and is discarded automatically
    on ``db.rollback()`` so an aborted transaction never creates a false purge
    marker in the external ledger.
    """
    sync_session = db.sync_session
    pending: list[Callable[[], Awaitable[None]]] = sync_session.info.setdefault(
        _PENDING_INFO_KEY, []
    )

    async def _write() -> None:
        await record_company_purge(
            company_id=company_id,
            storage=storage,
            ledger_store=ledger_store,
            settings=settings,
        )

    pending.append(_write)
    if not sync_session.info.get(_HOOKED_INFO_KEY):
        sync_session.info[_HOOKED_INFO_KEY] = True
        event.listen(sync_session, "after_commit", _run_after_commit)
        event.listen(sync_session, "after_rollback", _clear_on_rollback)


async def read_entries(
    *,
    storage: DocumentStorage | None = None,
    ledger_store: ErasureLedgerStore | None = None,
    settings: Settings | None = None,
    retention_days: int | None = None,
    now: datetime | None = None,
) -> list[ErasureLedgerEntry]:
    """Read valid ledger entries ordered oldest-first, optionally filtered to ``retention_days``."""
    store, owned = resolve_ledger_store(
        storage=storage, ledger_store=ledger_store, settings=settings
    )
    if store is None:
        return []
    cutoff = (
        _as_utc(now or utc_now()) - timedelta(days=retention_days)
        if retention_days is not None
        else None
    )
    entries: list[ErasureLedgerEntry] = []
    try:
        for key in await store.list_keys():
            raw = await store.get(key)
            if raw is None:
                continue
            try:
                entry = ErasureLedgerEntry.from_bytes(raw)
            except (UnicodeDecodeError, ValueError, TypeError):
                logger.warning("Skipping unreadable PITR erasure ledger entry")
                continue
            if cutoff is not None and entry.recorded_at < cutoff:
                continue
            entries.append(entry)
    finally:
        await _close_if_owned(store, owned)
    entries.sort(key=lambda item: item.recorded_at)
    return entries


async def prune_expired_entries(
    *,
    storage: DocumentStorage | None = None,
    ledger_store: ErasureLedgerStore | None = None,
    settings: Settings | None = None,
    retention_days: int | None = None,
    now: datetime | None = None,
) -> int:
    """Delete external ledger entries older than ``retention_days`` (default 35 days)."""
    cfg = settings or get_settings()
    days = retention_days if retention_days is not None else cfg.erasure_ledger_retention_days
    cutoff = _as_utc(now or utc_now()) - timedelta(days=days)
    store, owned = resolve_ledger_store(storage=storage, ledger_store=ledger_store, settings=cfg)
    if store is None:
        return 0
    removed = 0
    try:
        for key in await store.list_keys():
            raw = await store.get(key)
            if raw is None:
                continue
            try:
                entry = ErasureLedgerEntry.from_bytes(raw)
            except (UnicodeDecodeError, ValueError, TypeError):
                logger.warning("Skipping unreadable PITR erasure ledger entry during prune")
                continue
            if entry.recorded_at < cutoff:
                await store.delete(key)
                removed += 1
    finally:
        await _close_if_owned(store, owned)
    return removed


async def run_daily_prune(storage_factory: Callable[[], DocumentStorage]) -> int:
    """Guarded daily pruning entrypoint for :func:`myntos.main._purge_daily`."""
    settings = get_settings()
    if not is_ledger_configured(settings):
        return 0
    ledger_storage = storage_factory() if settings.erasure_ledger_path is None else None
    pruned = await prune_expired_entries(storage=ledger_storage, settings=settings)
    if pruned:
        logger.info("Pruned %d expired PITR erasure ledger entries", pruned)
    return pruned
