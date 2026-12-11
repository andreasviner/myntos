"""Re-encrypt existing archive documents in R2 or local storage with AES-256-GCM.

Run from ``backend/``:

    uv run python -m myntos.storage.reencrypt                 # dry-run (default)
    uv run python -m myntos.storage.reencrypt --apply         # encrypt plaintext / rotate KEK
    uv run python -m myntos.storage.reencrypt --apply --limit 100

Safety invariants:
- Dry-run by default: never mutates storage unless ``--apply`` is passed.
- Verifies SHA-256 of the plaintext bytes against ``bilag_document.sha256``
  before replacing any object, and round-trip verifies decryption of the newly
  sealed ciphertext before writing it back.
- Never prints company names, filenames, or document content.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import sys
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.db.session import dispose_engine, get_session_factory
from myntos.domain.bilag.models import Attachment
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


@dataclass
class ReencryptSummary:
    scanned: int = 0
    already_current: int = 0
    reencrypted: int = 0
    missing: int = 0
    hash_mismatch: int = 0
    errors: int = 0


async def reencrypt_documents(
    session: AsyncSession,
    *,
    storage: LocalDocumentStorage | R2DocumentStorage,
    cipher: StorageCipher,
    apply: bool = False,
    limit: int | None = None,
) -> ReencryptSummary:
    """Encrypt unencrypted archive documents or rotate them to ``cipher.primary_kid``."""
    summary = ReencryptSummary()
    stmt = select(Attachment.id, Attachment.storage_key, Attachment.sha256).order_by(Attachment.id)
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = (await session.execute(stmt)).all()

    for _doc_id, key, expected_sha256 in rows:
        summary.scanned += 1
        try:
            raw = await storage.load_raw(key)
        except ObjectNotFoundError:
            summary.missing += 1
            continue
        except StorageError:
            summary.errors += 1
            continue

        if not cipher.needs_reencrypt(raw):
            summary.already_current += 1
            continue

        try:
            plaintext = cipher.decrypt_blob(raw, aad=key)
        except StorageError:
            summary.errors += 1
            continue

        actual_sha256 = hashlib.sha256(plaintext).hexdigest()
        if expected_sha256 and actual_sha256 != expected_sha256:
            summary.hash_mismatch += 1
            continue

        sealed = cipher.encrypt_blob(plaintext, aad=key)
        if cipher.decrypt_blob(sealed, aad=key) != plaintext:
            summary.errors += 1
            continue

        if apply:
            await storage.replace_encrypted(key, sealed)
        summary.reencrypted += 1

    return summary


async def _run(args: argparse.Namespace) -> int:
    cipher = resolve_storage_cipher()
    if cipher is None:
        print(
            "Error: no storage encryption key configured "
            "(set STORAGE_ENCRYPTION_KEY or GOVERNMENT_TOKEN_KEY).",
            file=sys.stderr,
        )
        return 2
    storage = get_storage()
    if not isinstance(storage, (LocalDocumentStorage, R2DocumentStorage)):
        print("Error: unsupported storage backend for re-encryption.", file=sys.stderr)
        return 2
    try:
        factory = get_session_factory()
        async with factory() as session:
            summary = await reencrypt_documents(
                session,
                storage=storage,
                cipher=cipher,
                apply=args.apply,
                limit=args.limit,
            )
    finally:
        await close_cached_stores()
        await dispose_engine()

    mode = "APPLIED" if args.apply else "DRY-RUN"
    print(
        f"[{mode}] scanned={summary.scanned} already_current={summary.already_current} "
        f"would_reencrypt={summary.reencrypted} missing={summary.missing} "
        f"hash_mismatch={summary.hash_mismatch} errors={summary.errors}"
    )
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
        help="Maximum number of bilag_attachment rows to scan.",
    )
    args = parser.parse_args(argv)
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
