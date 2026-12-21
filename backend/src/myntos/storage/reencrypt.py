"""Re-encrypt existing archive documents in R2 or local storage with AES-256-GCM.

Run from ``backend/``:

    uv run python -m myntos.storage.reencrypt                        # dry-run (default)
    uv run python -m myntos.storage.reencrypt --apply                # encrypt / rotate KEK
    uv run python -m myntos.storage.reencrypt --apply --concurrency 16
    uv run python -m myntos.storage.reencrypt --table bilag_attachment --limit 100

Discovery & scope:
- Inspects every core ORM table (:func:`myntos.db.models.load_all_core_models`)
  and every installed plugin table (:func:`myntos.ext.load_plugins`) registered
  on ``Base.metadata`` for ``storage_key`` / ``*_storage_key`` columns belonging
  to :class:`~myntos.storage.base.DocumentStorage`.
- Explicitly excludes ephemeral :class:`~myntos.storage.working.WorkingStore`
  columns (``saft_import_file.storage_key``) and skips any key matching the
  ``work/<hex>`` working-store pattern so temporary uploads are never probed
  against the document archive bucket.
- Probes optional lazily-generated derived thumbnails
  (``derived/thumbnail/YYYY/<hex>.jpg``) for image ``bilag_attachment`` rows so
  existing unencrypted thumbnails are encrypted too without inflating ``missing``
  counts for thumbnails that were never generated.

Safety invariants:
- Dry-run by default: never mutates storage unless ``--apply`` is passed.
- Closes the database session and disposes the SQLAlchemy engine before any
  object-storage HTTP I/O starts so serverless databases (such as Neon) are
  never held open during bulk R2 transfers.
- Deduplicates shared storage keys across tables (e.g. fee-bearing reminders
  sharing a ``bilag_attachment`` key) before launching concurrent workers so two
  workers never write the same object concurrently.
- Verifies SHA-256 of the plaintext bytes against every paired digest column
  recorded for that key before replacing any object, and round-trip verifies
  decryption of the newly sealed ciphertext before writing it back.
- Never prints company names, filenames, storage keys, or document content.
"""

from __future__ import annotations

import argparse
import asyncio
import enum
import hashlib
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.db.base import Base
from myntos.db.models import load_all_core_models
from myntos.db.session import dispose_engine, get_session_factory
from myntos.domain.bilag.derived import THUMBNAIL_SOURCES
from myntos.storage import (
    LocalDocumentStorage,
    ObjectNotFoundError,
    R2DocumentStorage,
    StorageCipher,
    StorageError,
    close_cached_stores,
    get_storage,
    resolve_storage_cipher,
)
from myntos.storage.keys import KEY_PATTERN, UnknownStorageKeyError, thumbnail_key
from myntos.storage.working import KEY_PATTERN as WORKING_KEY_PATTERN

DEFAULT_CONCURRENCY = 16

#: Columns whose keys live in :class:`~myntos.storage.working.WorkingStore`
#: (temporary chunked ``MYNTSTR1`` uploads in ``R2_WORKING_BUCKET``) rather than
#: :class:`~myntos.storage.base.DocumentStorage`.
WORKING_STORE_COLUMNS: frozenset[tuple[str, str]] = frozenset(
    {
        ("saft_import_file", "storage_key"),
    }
)

_THUMBNAIL_SOURCE_COLUMN = ("bilag_attachment", "storage_key")
_THUMBNAIL_SOURCE_LABEL = "bilag_attachment.thumbnail"
_PROGRESS_INTERVAL = 500


@dataclass(frozen=True)
class StorageColumnSpec:
    """One ``DocumentStorage`` key column discovered from SQLAlchemy metadata."""

    table_name: str
    key_column: str
    sha256_column: str | None = None
    content_type_column: str | None = None

    @property
    def label(self) -> str:
        return f"{self.table_name}.{self.key_column}"


@dataclass(frozen=True)
class StorageTarget:
    """One unique object in ``DocumentStorage`` queued for inspection/re-encryption."""

    source: str
    key: str
    expected_sha256s: tuple[str, ...] = ()
    optional: bool = False


@dataclass(frozen=True)
class CollectedTargets:
    """In-memory snapshot of storage keys fetched from the database."""

    targets: tuple[StorageTarget, ...]
    sources: tuple[str, ...]
    skipped_working: int = 0
    duplicates_skipped: int = 0


@dataclass
class TableReencryptSummary:
    """Per-source counters for one ``table.column`` (or derived thumbnail group)."""

    scanned: int = 0
    already_current: int = 0
    reencrypted: int = 0
    missing: int = 0
    hash_mismatch: int = 0
    errors: int = 0


@dataclass
class ReencryptSummary:
    """Total and per-source counters across a re-encryption run."""

    scanned: int = 0
    already_current: int = 0
    reencrypted: int = 0
    missing: int = 0
    hash_mismatch: int = 0
    errors: int = 0
    skipped_working: int = 0
    duplicates_skipped: int = 0
    by_source: dict[str, TableReencryptSummary] = field(default_factory=dict)


class _Outcome(enum.Enum):
    ALREADY_CURRENT = "already_current"
    REENCRYPTED = "reencrypted"
    MISSING = "missing"
    ABSENT_OPTIONAL = "absent_optional"
    HASH_MISMATCH = "hash_mismatch"
    ERROR = "error"


def _paired_sha256_column(table: sa.Table, key_col_name: str) -> str | None:
    """Return the companion SHA-256 column for ``key_col_name``, if present on ``table``."""
    if key_col_name == "storage_key":
        candidate = "sha256"
    elif key_col_name.endswith("_storage_key"):
        prefix = key_col_name[: -len("_storage_key")]
        candidate = f"{prefix}_sha256"
    else:
        return None
    return candidate if candidate in table.columns else None


def discover_storage_columns(
    metadata: sa.MetaData | None = None,
    *,
    tables: Sequence[str] | None = None,
) -> tuple[StorageColumnSpec, ...]:
    """Discover every ``DocumentStorage`` key column registered on ``metadata``.

    When ``metadata`` is omitted, loads all core ORM models and any installed
    ``myntos.plugins`` models so plugin-owned document tables are included
    automatically without hardcoding plugin names in core.
    """
    if metadata is None:
        load_all_core_models()
        ext.load_plugins()
        metadata = Base.metadata

    discovered: list[StorageColumnSpec] = []
    for table_name in sorted(metadata.tables):
        table = metadata.tables[table_name]
        for col in table.columns:
            if not (col.name == "storage_key" or col.name.endswith("_storage_key")):
                continue
            if (table_name, col.name) in WORKING_STORE_COLUMNS:
                continue
            content_type_column = (
                "content_type"
                if (table_name, col.name) == _THUMBNAIL_SOURCE_COLUMN
                and "content_type" in table.columns
                else None
            )
            discovered.append(
                StorageColumnSpec(
                    table_name=table_name,
                    key_column=col.name,
                    sha256_column=_paired_sha256_column(table, col.name),
                    content_type_column=content_type_column,
                )
            )

    if tables is not None:
        requested = set(tables)
        available = {spec.table_name for spec in discovered}
        unknown = sorted(requested - available)
        if unknown:
            known_list = ", ".join(sorted(available))
            raise ValueError(
                f"Unknown or non-DocumentStorage table(s): {', '.join(unknown)}. "
                f"Available tables: {known_list}"
            )
        discovered = [spec for spec in discovered if spec.table_name in requested]

    return tuple(discovered)


async def collect_storage_targets(
    session: AsyncSession,
    *,
    metadata: sa.MetaData | None = None,
    tables: Sequence[str] | None = None,
    limit: int | None = None,
    include_thumbnails: bool = True,
) -> CollectedTargets:
    """Read and deduplicate ``DocumentStorage`` keys from the database.

    All database reads complete before this function returns so callers can
    release or close the database session before starting object-storage I/O.
    """
    if limit is not None and limit < 1:
        raise ValueError("limit must be at least 1")

    specs = discover_storage_columns(metadata, tables=tables)
    meta = metadata if metadata is not None else Base.metadata

    primary_by_key: dict[str, StorageTarget] = {}
    thumbnail_keys: list[str] = []
    skipped_working = 0
    duplicates_skipped = 0

    for spec in specs:
        if limit is not None and len(primary_by_key) >= limit:
            break

        table = meta.tables[spec.table_name]
        key_col = table.c[spec.key_column]
        select_cols: list[sa.ColumnElement[object]] = [key_col]
        sha_idx: int | None = None
        ct_idx: int | None = None

        if spec.sha256_column is not None:
            sha_idx = len(select_cols)
            select_cols.append(table.c[spec.sha256_column])
        if include_thumbnails and spec.content_type_column is not None:
            ct_idx = len(select_cols)
            select_cols.append(table.c[spec.content_type_column])

        order_cols = list(table.primary_key.columns) or [key_col]
        stmt = sa.select(*select_cols).where(key_col.is_not(None)).order_by(*order_cols)
        if limit is not None:
            # Cap rows read per table when --limit is set while leaving enough
            # headroom for cross-table duplicates.
            stmt = stmt.limit(limit)

        rows = (await session.execute(stmt)).all()
        for row in rows:
            raw_key = row[0]
            if not isinstance(raw_key, str):
                continue
            key = raw_key.strip()
            if not key:
                continue
            # Defense in depth: never probe a WorkingStore key against DocumentStorage,
            # even if a future core or plugin table stores one in a *_storage_key column.
            if WORKING_KEY_PATTERN.match(key):
                skipped_working += 1
                continue

            sha: str | None = None
            if sha_idx is not None and isinstance(row[sha_idx], str):
                cleaned_sha = row[sha_idx].strip().lower()
                if cleaned_sha:
                    sha = cleaned_sha

            wants_thumb = (
                ct_idx is not None
                and isinstance(row[ct_idx], str)
                and row[ct_idx] in THUMBNAIL_SOURCES
                and bool(KEY_PATTERN.match(key))
            )

            existing = primary_by_key.get(key)
            if existing is not None:
                duplicates_skipped += 1
                if sha is not None and sha not in existing.expected_sha256s:
                    primary_by_key[key] = StorageTarget(
                        source=existing.source,
                        key=existing.key,
                        expected_sha256s=(*existing.expected_sha256s, sha),
                        optional=existing.optional,
                    )
                if wants_thumb:
                    thumbnail_keys.append(thumbnail_key(key))
                continue

            if limit is not None and len(primary_by_key) >= limit:
                break

            primary_by_key[key] = StorageTarget(
                source=spec.label,
                key=key,
                expected_sha256s=(sha,) if sha is not None else (),
                optional=False,
            )
            if wants_thumb:
                thumbnail_keys.append(thumbnail_key(key))

    all_targets: list[StorageTarget] = list(primary_by_key.values())
    seen_thumbs: set[str] = set()
    for tkey in thumbnail_keys:
        if tkey in seen_thumbs or tkey in primary_by_key:
            continue
        seen_thumbs.add(tkey)
        all_targets.append(
            StorageTarget(
                source=_THUMBNAIL_SOURCE_LABEL,
                key=tkey,
                expected_sha256s=(),
                optional=True,
            )
        )

    return CollectedTargets(
        targets=tuple(all_targets),
        sources=tuple(spec.label for spec in specs),
        skipped_working=skipped_working,
        duplicates_skipped=duplicates_skipped,
    )


def _seal_verified(
    raw: bytes,
    *,
    key: str,
    expected_sha256s: tuple[str, ...],
    cipher: StorageCipher,
) -> tuple[_Outcome, bytes | None]:
    """Decrypt (if legacy KEK), verify expected SHA-256 digests, and seal with primary KEK."""
    if not cipher.needs_reencrypt(raw):
        return _Outcome.ALREADY_CURRENT, None

    try:
        plaintext = cipher.decrypt_blob(raw, aad=key)
    except StorageError:
        return _Outcome.ERROR, None

    if expected_sha256s:
        actual_sha256 = hashlib.sha256(plaintext).hexdigest()
        if any(actual_sha256 != expected for expected in expected_sha256s):
            return _Outcome.HASH_MISMATCH, None

    sealed = cipher.encrypt_blob(plaintext, aad=key)
    if cipher.decrypt_blob(sealed, aad=key) != plaintext:
        return _Outcome.ERROR, None
    return _Outcome.REENCRYPTED, sealed


async def _reencrypt_one(
    target: StorageTarget,
    *,
    storage: LocalDocumentStorage | R2DocumentStorage,
    cipher: StorageCipher,
    apply: bool,
) -> _Outcome:
    """Inspect and optionally re-encrypt a single object in ``DocumentStorage``."""
    try:
        raw = await storage.load_raw(target.key)
    except ObjectNotFoundError:
        return _Outcome.ABSENT_OPTIONAL if target.optional else _Outcome.MISSING
    except (StorageError, UnknownStorageKeyError):
        return _Outcome.ERROR

    outcome, sealed = await asyncio.to_thread(
        _seal_verified,
        raw,
        key=target.key,
        expected_sha256s=target.expected_sha256s,
        cipher=cipher,
    )
    if outcome is not _Outcome.REENCRYPTED:
        return outcome

    if apply:
        if sealed is None:
            return _Outcome.ERROR
        try:
            await storage.replace_encrypted(target.key, sealed)
        except (StorageError, UnknownStorageKeyError):
            return _Outcome.ERROR
    return _Outcome.REENCRYPTED


def _record_outcome(summary: ReencryptSummary, source: str, outcome: _Outcome) -> None:
    if outcome is _Outcome.ABSENT_OPTIONAL:
        return

    bucket = summary.by_source.setdefault(source, TableReencryptSummary())
    summary.scanned += 1
    bucket.scanned += 1

    if outcome is _Outcome.ALREADY_CURRENT:
        summary.already_current += 1
        bucket.already_current += 1
    elif outcome is _Outcome.REENCRYPTED:
        summary.reencrypted += 1
        bucket.reencrypted += 1
    elif outcome is _Outcome.MISSING:
        summary.missing += 1
        bucket.missing += 1
    elif outcome is _Outcome.HASH_MISMATCH:
        summary.hash_mismatch += 1
        bucket.hash_mismatch += 1
    else:
        summary.errors += 1
        bucket.errors += 1


async def reencrypt_targets(
    collected: CollectedTargets | Sequence[StorageTarget],
    *,
    storage: LocalDocumentStorage | R2DocumentStorage,
    cipher: StorageCipher,
    apply: bool = False,
    concurrency: int = DEFAULT_CONCURRENCY,
    on_progress: Callable[[int, int, ReencryptSummary], None] | None = None,
) -> ReencryptSummary:
    """Re-encrypt collected ``DocumentStorage`` targets with bounded concurrency."""
    if concurrency < 1:
        raise ValueError("concurrency must be at least 1")

    if isinstance(collected, CollectedTargets):
        targets: Sequence[StorageTarget] = collected.targets
        summary = ReencryptSummary(
            skipped_working=collected.skipped_working,
            duplicates_skipped=collected.duplicates_skipped,
            by_source={source: TableReencryptSummary() for source in collected.sources},
        )
    else:
        targets = collected
        summary = ReencryptSummary()

    total = len(targets)
    if total == 0:
        return summary

    semaphore = asyncio.Semaphore(concurrency)
    iterator = iter(targets)
    processed = 0

    async def _worker() -> None:
        nonlocal processed
        for target in iterator:
            async with semaphore:
                outcome = await _reencrypt_one(
                    target,
                    storage=storage,
                    cipher=cipher,
                    apply=apply,
                )
            _record_outcome(summary, target.source, outcome)
            processed += 1
            if on_progress is not None:
                on_progress(processed, total, summary)

    worker_count = min(concurrency, total)
    await asyncio.gather(*(_worker() for _ in range(worker_count)))
    return summary


async def reencrypt_documents(
    session: AsyncSession,
    *,
    storage: LocalDocumentStorage | R2DocumentStorage,
    cipher: StorageCipher,
    apply: bool = False,
    limit: int | None = None,
    concurrency: int = DEFAULT_CONCURRENCY,
    tables: Sequence[str] | None = None,
    include_thumbnails: bool = True,
    metadata: sa.MetaData | None = None,
) -> ReencryptSummary:
    """Encrypt unencrypted archive documents or rotate them to ``cipher.primary_kid``."""
    collected = await collect_storage_targets(
        session,
        metadata=metadata,
        tables=tables,
        limit=limit,
        include_thumbnails=include_thumbnails,
    )
    return await reencrypt_targets(
        collected,
        storage=storage,
        cipher=cipher,
        apply=apply,
        concurrency=concurrency,
    )


def _format_report(summary: ReencryptSummary, *, apply: bool) -> str:
    mode = "APPLIED" if apply else "DRY-RUN"
    excluded = ", ".join(f"{tbl}.{col}" for tbl, col in sorted(WORKING_STORE_COLUMNS))
    lines = [
        f"[{mode}] Discovered {len(summary.by_source)} source(s) "
        f"(excluded working-store columns: {excluded})"
    ]
    for source in sorted(summary.by_source):
        counts = summary.by_source[source]
        lines.append(
            f"  {source}: scanned={counts.scanned} already_current={counts.already_current} "
            f"reencrypted={counts.reencrypted} missing={counts.missing} "
            f"hash_mismatch={counts.hash_mismatch} errors={counts.errors}"
        )
    lines.append(
        f"[{mode}] TOTAL scanned={summary.scanned} already_current={summary.already_current} "
        f"reencrypted={summary.reencrypted} missing={summary.missing} "
        f"hash_mismatch={summary.hash_mismatch} errors={summary.errors} "
        f"skipped_working={summary.skipped_working} "
        f"duplicates_skipped={summary.duplicates_skipped}"
    )
    return "\n".join(lines)


async def _run(args: argparse.Namespace) -> int:
    if args.concurrency < 1:
        print("Error: --concurrency must be at least 1.", file=sys.stderr)
        return 2
    if args.limit is not None and args.limit < 1:
        print("Error: --limit must be at least 1.", file=sys.stderr)
        return 2

    cipher = resolve_storage_cipher()
    if cipher is None:
        print(
            "Error: no storage encryption key configured "
            "(set STORAGE_ENCRYPTION_KEY or GOVERNMENT_TOKEN_KEY).",
            file=sys.stderr,
        )
        return 2

    try:
        discover_storage_columns(tables=args.tables)
    except ValueError as err:
        print(f"Error: {err}", file=sys.stderr)
        return 2

    storage = get_storage()
    if not isinstance(storage, (LocalDocumentStorage, R2DocumentStorage)):
        print("Error: unsupported storage backend for re-encryption.", file=sys.stderr)
        return 2

    try:
        factory = get_session_factory()
        async with factory() as session:
            collected = await collect_storage_targets(
                session,
                tables=args.tables,
                limit=args.limit,
                include_thumbnails=not args.skip_thumbnails,
            )
        # Release all database connections immediately before bulk R2 I/O.
        await dispose_engine()

        def _progress(done: int, total: int, current: ReencryptSummary) -> None:
            if total >= _PROGRESS_INTERVAL and (done % _PROGRESS_INTERVAL == 0 or done == total):
                print(
                    f"[progress] {done}/{total} scanned={current.scanned} "
                    f"already_current={current.already_current} "
                    f"reencrypted={current.reencrypted} missing={current.missing} "
                    f"hash_mismatch={current.hash_mismatch} errors={current.errors}",
                    file=sys.stderr,
                )

        summary = await reencrypt_targets(
            collected,
            storage=storage,
            cipher=cipher,
            apply=args.apply,
            concurrency=args.concurrency,
            on_progress=_progress,
        )
    finally:
        await close_cached_stores()
        await dispose_engine()

    print(_format_report(summary, apply=args.apply))
    return 0 if summary.errors == 0 and summary.hash_mismatch == 0 else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Encrypt existing unencrypted archive documents or rotate KEK."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write re-encrypted blobs back to storage (default is dry-run).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of primary storage keys to scan across tables.",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=DEFAULT_CONCURRENCY,
        help=f"Maximum concurrent object-storage operations (default: {DEFAULT_CONCURRENCY}).",
    )
    parser.add_argument(
        "--table",
        dest="tables",
        action="append",
        default=None,
        help="Restrict scan to one or more DocumentStorage table names (repeatable).",
    )
    parser.add_argument(
        "--skip-thumbnails",
        action="store_true",
        help="Skip probing optional derived thumbnails for image bilag_attachment rows.",
    )
    args = parser.parse_args(argv)
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
