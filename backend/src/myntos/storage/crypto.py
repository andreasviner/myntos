"""Application-level AES-256-GCM envelope encryption for document and working storage.

Myntos stores uploaded receipts, invoices, logos, A-melding XML archives, and
temporary SAF-T / migration working copies in Cloudflare R2 (production) or on
local disk (development and self-hosted setups). Even though R2 encrypts blocks
at the infrastructure layer, encrypting every object at the application layer
means a leaked R2 credential, bucket dump, or disk backup yields only
authenticated ciphertext.

Two wire formats are used, both authenticated with AES-256-GCM and bound to the
object's storage key as Associated Authenticated Data (AAD) so an attacker with
bucket write access cannot swap ciphertext between two keys:

1. **Whole-object envelope (``MYNTENC1``)** for :class:`DocumentStorage`:
   - 8-byte magic ``b"MYNTENC1"``
   - 8-byte KEK fingerprint (``SHA-256(kek || b"myntos-storage-kid-v1")[:8]``)
   - 12-byte DEK-wrap nonce
   - 48-byte wrapped random 256-bit DEK (32-byte key + 16-byte GCM tag)
   - 12-byte payload nonce
   - 4-byte reserved flags (``0``)
   - AES-256-GCM ciphertext + 16-byte tag

2. **Chunked seekable envelope (``MYNTSTR1``)** for :class:`WorkingStore`:
   Working copies can be 350-600 MB ZIP archives read via HTTP Range requests
   (:meth:`WorkingStore.open_seekable`) without buffering the whole file in RAM.
   - 8-byte magic ``b"MYNTSTR1"``
   - 8-byte KEK fingerprint
   - 4-byte unsigned big-endian plaintext chunk size (default 65 536 bytes)
   - 12-byte DEK-wrap nonce
   - 48-byte wrapped random 256-bit DEK
   - 12-byte base nonce (each chunk ``i`` derives its unique 96-bit nonce by
     XORing the last 8 bytes with ``i``)
   - 4-byte reserved flags (``0``)
   - Sequence of encrypted chunks; chunk ``i`` binds ``(magic, object_key, i,
     is_final)`` in its AAD so chunks cannot be reordered, substituted, or
     silently truncated.

**Backwards compatibility and key rotation:**
- Objects written before encryption was enabled do not start with ``MYNTENC1``
  or ``MYNTSTR1`` and are returned untouched on read.
- Objects that *do* start with either magic prefix fail closed with
  :class:`StorageError` if no matching key is configured or authentication
  fails; raw ciphertext is never silently returned as plaintext.
- Set ``STORAGE_ENCRYPTION_KEY`` to a dedicated 32-byte urlsafe-base64 key
  (same format as ``Fernet.generate_key()``). For zero-downtime key rotation,
  move the retired key into ``STORAGE_ENCRYPTION_LEGACY_KEYS`` (comma-separated)
  and run ``python -m myntos.storage.reencrypt``. When ``STORAGE_ENCRYPTION_KEY``
  is unset, a domain-separated KEK is derived via HKDF-SHA256 from
  ``GOVERNMENT_TOKEN_KEY`` if configured.
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import struct
from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from myntos.core.config import Settings, get_settings
from myntos.storage.base import StorageError

if TYPE_CHECKING:
    from _typeshed import WriteableBuffer

BLOB_MAGIC = b"MYNTENC1"
STREAM_MAGIC = b"MYNTSTR1"
_KID_LEN = 8
_NONCE_LEN = 12
_DEK_LEN = 32
_TAG_LEN = 16

# MYNTENC1 header: 8 + 8 + 12 + 48 + 12 + 4 = 92 bytes
_BLOB_HEADER_FMT = ">8s8s12s48s12sI"
_BLOB_HEADER_LEN = struct.calcsize(_BLOB_HEADER_FMT)

# MYNTSTR1 header: 8 + 8 + 4 + 12 + 48 + 12 + 4 = 96 bytes
_STREAM_HEADER_FMT = ">8s8sI12s48s12sI"
_STREAM_HEADER_LEN = struct.calcsize(_STREAM_HEADER_FMT)

DEFAULT_STREAM_CHUNK_SIZE = 64 * 1024  # 64 KiB plaintext per authenticated chunk
_MAX_STREAM_CHUNK_SIZE = 4 * 1024 * 1024  # 4 MiB safety ceiling when parsing untrusted headers

_PRIMARY_KDF_INFO = b"myntos-storage-kek-v1"
_FALLBACK_GOV_KDF_INFO = b"myntos-storage-kek-gov-fallback-v1"
_KID_DOMAIN = b"myntos-storage-kid-v1"


@dataclass(frozen=True)
class _KekEntry:
    kek: bytes
    kid: bytes


def _derive_kek(raw_b64_key: str, *, info: bytes, setting_name: str) -> _KekEntry:
    cleaned = raw_b64_key.strip()
    try:
        key_bytes = cleaned.encode("ascii")
        # Validate exact 32-byte urlsafe-base64 format (same ergonomics as Fernet keys).
        Fernet(key_bytes)
        raw_secret = base64.urlsafe_b64decode(key_bytes)
    except (ValueError, TypeError, UnicodeEncodeError) as err:
        raise StorageError(
            f"{setting_name} er ikke en gyldig 32-byte urlsafe-base64 nøkkel"
        ) from err
    kek = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=info,
    ).derive(raw_secret)
    kid = hashlib.sha256(kek + _KID_DOMAIN).digest()[:_KID_LEN]
    return _KekEntry(kek=kek, kid=kid)


def _chunk_nonce(base_nonce: bytes, index: int) -> bytes:
    prefix = base_nonce[:4]
    tail = int.from_bytes(base_nonce[4:], "big") ^ index
    return prefix + tail.to_bytes(8, "big")


def _chunk_aad(aad_bytes: bytes, index: int, *, is_final: bool) -> bytes:
    return STREAM_MAGIC + aad_bytes + struct.pack(">QB", index, 1 if is_final else 0)


def is_encrypted_blob(raw: bytes) -> bool:
    """Return True if ``raw`` starts with the whole-object ``MYNTENC1`` prefix."""
    return raw.startswith(BLOB_MAGIC)


def is_encrypted_stream_prefix(prefix: bytes) -> bool:
    """Return True if ``prefix`` starts with the chunked stream ``MYNTSTR1`` prefix."""
    return prefix.startswith(STREAM_MAGIC)


def _plaintext_size_from_stream(total_cipher_bytes: int, chunk_size: int) -> int:
    """Compute exact plaintext byte length from an encrypted ``MYNTSTR1`` object size."""
    body_bytes = total_cipher_bytes - _STREAM_HEADER_LEN
    if body_bytes <= 0:
        raise StorageError("kryptert arbeidskopi er avkortet i headeren")
    if body_bytes == _TAG_LEN:
        return 0
    cipher_chunk = chunk_size + _TAG_LEN
    full_chunks, remainder = divmod(body_bytes, cipher_chunk)
    if remainder == 0:
        return full_chunks * chunk_size
    if remainder <= _TAG_LEN:
        raise StorageError("kryptert arbeidskopi er avkortet i siste blokk")
    return full_chunks * chunk_size + (remainder - _TAG_LEN)


class StorageCipher:
    """AES-256-GCM envelope cipher with KEK rotation and key-bound AAD."""

    def __init__(self, primary: _KekEntry, *, legacy: tuple[_KekEntry, ...] = ()) -> None:
        self._primary = primary
        # Deduplicate while keeping primary first.
        seen: set[bytes] = {primary.kid}
        all_keys = [primary]
        for entry in legacy:
            if entry.kid not in seen:
                seen.add(entry.kid)
                all_keys.append(entry)
        self._keys: tuple[_KekEntry, ...] = tuple(all_keys)

    @property
    def primary_kid(self) -> bytes:
        return self._primary.kid

    def _candidate_keks(self, kid: bytes) -> list[_KekEntry]:
        exact = [entry for entry in self._keys if entry.kid == kid]
        rest = [entry for entry in self._keys if entry.kid != kid]
        return exact + rest

    def _wrap_dek(self, dek: bytes, *, magic: bytes, aad_bytes: bytes) -> tuple[bytes, bytes]:
        wrap_nonce = os.urandom(_NONCE_LEN)
        wrap_aad = magic + self._primary.kid + aad_bytes
        wrapped = AESGCM(self._primary.kek).encrypt(wrap_nonce, dek, wrap_aad)
        return wrap_nonce, wrapped

    def _unwrap_dek(
        self,
        *,
        magic: bytes,
        kid: bytes,
        wrap_nonce: bytes,
        wrapped_dek: bytes,
        aad_bytes: bytes,
    ) -> bytes:
        for entry in self._candidate_keks(kid):
            wrap_aad = magic + kid + aad_bytes
            try:
                dek = AESGCM(entry.kek).decrypt(wrap_nonce, wrapped_dek, wrap_aad)
            except InvalidTag:
                continue
            if len(dek) == _DEK_LEN:
                return dek
        raise StorageError(
            "kunne ikke dekryptere dokumentet (feil krypteringsnøkkel eller endrede data)"
        )

    # --- Whole-object envelope (DocumentStorage) ----------------------------------------

    def encrypt_blob(self, plaintext: bytes, *, aad: str) -> bytes:
        """Encrypt ``plaintext`` into a ``MYNTENC1`` envelope bound to ``aad``."""
        aad_bytes = aad.encode("utf-8")
        dek = os.urandom(_DEK_LEN)
        wrap_nonce, wrapped_dek = self._wrap_dek(dek, magic=BLOB_MAGIC, aad_bytes=aad_bytes)
        data_nonce = os.urandom(_NONCE_LEN)
        ciphertext = AESGCM(dek).encrypt(data_nonce, plaintext, BLOB_MAGIC + aad_bytes)
        header = struct.pack(
            _BLOB_HEADER_FMT,
            BLOB_MAGIC,
            self._primary.kid,
            wrap_nonce,
            wrapped_dek,
            data_nonce,
            0,
        )
        return header + ciphertext

    def decrypt_blob(self, raw: bytes, *, aad: str) -> bytes:
        """Decrypt a ``MYNTENC1`` blob, or return legacy plaintext if unencrypted."""
        if not is_encrypted_blob(raw):
            return raw
        if len(raw) < _BLOB_HEADER_LEN + _TAG_LEN:
            raise StorageError("kryptert dokument er avkortet eller skadet")
        magic, kid, wrap_nonce, wrapped_dek, data_nonce, reserved = struct.unpack_from(
            _BLOB_HEADER_FMT, raw, 0
        )
        if magic != BLOB_MAGIC or reserved != 0:
            raise StorageError("ukjent krypteringsformat i dokumentlageret")
        aad_bytes = aad.encode("utf-8")
        dek = self._unwrap_dek(
            magic=BLOB_MAGIC,
            kid=kid,
            wrap_nonce=wrap_nonce,
            wrapped_dek=wrapped_dek,
            aad_bytes=aad_bytes,
        )
        try:
            return AESGCM(dek).decrypt(data_nonce, raw[_BLOB_HEADER_LEN:], BLOB_MAGIC + aad_bytes)
        except InvalidTag as err:
            raise StorageError("dokumentet feilet integritetskontroll ved dekryptering") from err

    def needs_reencrypt(self, raw: bytes) -> bool:
        """Whether ``raw`` is unencrypted, truncated/malformed, or under a non-primary key."""
        if not is_encrypted_blob(raw):
            return True
        if len(raw) < _BLOB_HEADER_LEN + _TAG_LEN:
            return True
        _, kid, _, _, _, reserved = struct.unpack_from(_BLOB_HEADER_FMT, raw, 0)
        return bool(reserved != 0 or kid != self._primary.kid)

    # --- Chunked seekable envelope (WorkingStore) ---------------------------------------

    async def encrypt_stream_chunks(
        self,
        chunks: AsyncIterable[bytes],
        *,
        aad: str,
        chunk_size: int = DEFAULT_STREAM_CHUNK_SIZE,
    ) -> AsyncIterator[bytes]:
        """Yield a ``MYNTSTR1`` encrypted byte stream from plaintext ``chunks``.

        Buffers at most ``chunk_size + 1`` bytes so the final chunk is tagged
        with ``is_final=True`` in its AAD, preventing silent trailing truncation.
        """
        if chunk_size <= 0 or chunk_size > _MAX_STREAM_CHUNK_SIZE:
            raise ValueError(
                f"chunk_size må være mellom 1 og {_MAX_STREAM_CHUNK_SIZE} byte (fikk {chunk_size})"
            )
        aad_bytes = aad.encode("utf-8")
        dek = os.urandom(_DEK_LEN)
        wrap_nonce, wrapped_dek = self._wrap_dek(dek, magic=STREAM_MAGIC, aad_bytes=aad_bytes)
        base_nonce = os.urandom(_NONCE_LEN)
        header = struct.pack(
            _STREAM_HEADER_FMT,
            STREAM_MAGIC,
            self._primary.kid,
            chunk_size,
            wrap_nonce,
            wrapped_dek,
            base_nonce,
            0,
        )
        yield header

        aead = AESGCM(dek)
        buf = bytearray()
        index = 0
        async for incoming in chunks:
            if not incoming:
                continue
            buf.extend(incoming)
            # Keep at least 1 byte buffered until EOF so we know whether the
            # emitted chunk is strictly non-final.
            while len(buf) > chunk_size:
                block = bytes(buf[:chunk_size])
                del buf[:chunk_size]
                yield aead.encrypt(
                    _chunk_nonce(base_nonce, index),
                    block,
                    _chunk_aad(aad_bytes, index, is_final=False),
                )
                index += 1

        # Always emit an authenticated final chunk (even for 0-byte streams:
        # index=0, is_final=True, 16-byte tag) so truncating a MYNTSTR1 object
        # down to its 96-byte header cannot silently decrypt as empty bytes.
        yield aead.encrypt(
            _chunk_nonce(base_nonce, index),
            bytes(buf),
            _chunk_aad(aad_bytes, index, is_final=True),
        )

    def _parse_stream_header(
        self, header_bytes: bytes, *, aad_bytes: bytes
    ) -> tuple[AESGCM, int, bytes]:
        if len(header_bytes) != _STREAM_HEADER_LEN:
            raise StorageError("kryptert arbeidskopi har ufullstendig header")
        magic, kid, chunk_size, wrap_nonce, wrapped_dek, base_nonce, reserved = struct.unpack(
            _STREAM_HEADER_FMT, header_bytes
        )
        if magic != STREAM_MAGIC or reserved != 0:
            raise StorageError("ukjent krypteringsformat i arbeidskopien")
        if chunk_size <= 0 or chunk_size > _MAX_STREAM_CHUNK_SIZE:
            raise StorageError("ugyldig blokkstørrelse i kryptert arbeidskopi")
        dek = self._unwrap_dek(
            magic=STREAM_MAGIC,
            kid=kid,
            wrap_nonce=wrap_nonce,
            wrapped_dek=wrapped_dek,
            aad_bytes=aad_bytes,
        )
        return AESGCM(dek), chunk_size, base_nonce

    def decrypt_stream_bytes(self, raw: bytes, *, aad: str) -> bytes:
        """Decrypt an entire ``MYNTSTR1`` object in memory, or return legacy plaintext."""
        if not is_encrypted_stream_prefix(raw):
            return raw
        if len(raw) < _STREAM_HEADER_LEN:
            raise StorageError("kryptert arbeidskopi er avkortet")
        aad_bytes = aad.encode("utf-8")
        aead, chunk_size, base_nonce = self._parse_stream_header(
            raw[:_STREAM_HEADER_LEN], aad_bytes=aad_bytes
        )
        body = raw[_STREAM_HEADER_LEN:]
        if not body:
            raise StorageError("kryptert arbeidskopi er avkortet")
        cipher_chunk = chunk_size + _TAG_LEN
        out = bytearray()
        offset = 0
        index = 0
        total = len(body)
        while offset < total:
            end = min(offset + cipher_chunk, total)
            is_final = end == total
            piece = body[offset:end]
            if len(piece) < _TAG_LEN or (len(piece) == _TAG_LEN and not (index == 0 and is_final)):
                raise StorageError("kryptert arbeidskopi er avkortet i blokk")
            try:
                out.extend(
                    aead.decrypt(
                        _chunk_nonce(base_nonce, index),
                        piece,
                        _chunk_aad(aad_bytes, index, is_final=is_final),
                    )
                )
            except InvalidTag as err:
                raise StorageError(
                    "arbeidskopien feilet integritetskontroll ved dekryptering"
                ) from err
            offset = end
            index += 1
        return bytes(out)

    def wrap_stream_reader(self, raw_stream: BinaryIO, *, aad: str) -> BinaryIO:
        """Wrap a sequential binary stream, decrypting ``MYNTSTR1`` or passing plaintext."""
        try:
            prefix = _read_exact_up_to(raw_stream, len(STREAM_MAGIC))
            if not is_encrypted_stream_prefix(prefix):
                return io.BufferedReader(_PrependedRawStream(prefix, raw_stream))
            rest = _read_exact_up_to(raw_stream, _STREAM_HEADER_LEN - len(STREAM_MAGIC))
            aad_bytes = aad.encode("utf-8")
            aead, chunk_size, base_nonce = self._parse_stream_header(
                prefix + rest, aad_bytes=aad_bytes
            )
            return io.BufferedReader(
                _SequentialDecryptStream(
                    raw_stream=raw_stream,
                    aead=aead,
                    chunk_size=chunk_size,
                    base_nonce=base_nonce,
                    aad_bytes=aad_bytes,
                ),
                buffer_size=max(chunk_size, 64 * 1024),
            )
        except BaseException:
            raw_stream.close()
            raise

    def wrap_seekable_reader(self, raw_stream: BinaryIO, *, aad: str) -> BinaryIO:
        """Wrap a seekable binary stream, decrypting ``MYNTSTR1`` on demand per chunk."""
        try:
            raw_stream.seek(0, io.SEEK_END)
            total_size = raw_stream.tell()
            raw_stream.seek(0, io.SEEK_SET)
            prefix = _read_exact_up_to(raw_stream, len(STREAM_MAGIC))
            if not is_encrypted_stream_prefix(prefix):
                raw_stream.seek(0, io.SEEK_SET)
                return raw_stream
            rest = _read_exact_up_to(raw_stream, _STREAM_HEADER_LEN - len(STREAM_MAGIC))
            aad_bytes = aad.encode("utf-8")
            aead, chunk_size, base_nonce = self._parse_stream_header(
                prefix + rest, aad_bytes=aad_bytes
            )
            plaintext_size = _plaintext_size_from_stream(total_size, chunk_size)
            if plaintext_size == 0:
                # Authenticate the final empty chunk (index=0, is_final=True) immediately
                # so a tampered 0-byte encrypted object cannot silently read as b"".
                tag_piece = _read_exact_up_to(raw_stream, _TAG_LEN)
                if len(tag_piece) != _TAG_LEN:
                    raise StorageError("kryptert arbeidskopi er avkortet i blokk")
                try:
                    aead.decrypt(
                        _chunk_nonce(base_nonce, 0),
                        tag_piece,
                        _chunk_aad(aad_bytes, 0, is_final=True),
                    )
                except InvalidTag as err:
                    raise StorageError(
                        "arbeidskopien feilet integritetskontroll ved dekryptering"
                    ) from err
            return io.BufferedReader(
                _SeekableDecryptStream(
                    raw_stream=raw_stream,
                    aead=aead,
                    chunk_size=chunk_size,
                    base_nonce=base_nonce,
                    aad_bytes=aad_bytes,
                    total_cipher_size=total_size,
                    plaintext_size=plaintext_size,
                ),
                buffer_size=max(chunk_size, 64 * 1024),
            )
        except BaseException:
            raw_stream.close()
            raise


def _read_exact_up_to(stream: BinaryIO, n: int) -> bytes:
    """Read up to ``n`` bytes from ``stream``, handling short reads until EOF."""
    chunks: list[bytes] = []
    remaining = n
    while remaining > 0:
        piece = stream.read(remaining)
        if not piece:
            break
        chunks.append(piece)
        remaining -= len(piece)
    return b"".join(chunks)


class _PrependedRawStream(io.RawIOBase):
    """Non-seekable stream that yields already-peeked ``prefix`` before ``inner``."""

    def __init__(self, prefix: bytes, inner: BinaryIO) -> None:
        self._prefix = memoryview(prefix)
        self._inner = inner

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: WriteableBuffer) -> int:
        view = memoryview(buffer).cast("B")
        if self._prefix:
            count = min(len(view), len(self._prefix))
            view[:count] = self._prefix[:count]
            self._prefix = self._prefix[count:]
            return count
        data = self._inner.read(len(view))
        if not data:
            return 0
        view[: len(data)] = data
        return len(data)

    def close(self) -> None:
        if not self.closed:
            self._inner.close()
        super().close()


class _SequentialDecryptStream(io.RawIOBase):
    """Streaming AES-256-GCM decryptor for sequential ``MYNTSTR1`` reads."""

    def __init__(
        self,
        *,
        raw_stream: BinaryIO,
        aead: AESGCM,
        chunk_size: int,
        base_nonce: bytes,
        aad_bytes: bytes,
    ) -> None:
        self._raw = raw_stream
        self._aead = aead
        self._chunk_size = chunk_size
        self._cipher_chunk = chunk_size + _TAG_LEN
        self._base_nonce = base_nonce
        self._aad_bytes = aad_bytes
        self._index = 0
        self._eof = False
        self._pending = memoryview(b"")
        # Read-ahead by 1 byte so we know accurately whether a full-length chunk
        # is the final chunk in the stream (verifying the ``is_final`` AAD bit).
        self._lookahead = _read_exact_up_to(self._raw, 1)
        if not self._lookahead:
            raise StorageError("kryptert arbeidskopi er avkortet")

    def readable(self) -> bool:
        return True

    def _next_plaintext_chunk(self) -> bytes:
        if self._eof or not self._lookahead:
            self._eof = True
            return b""
        rest = _read_exact_up_to(self._raw, self._cipher_chunk - 1)
        piece = self._lookahead + rest
        if len(piece) == self._cipher_chunk:
            self._lookahead = _read_exact_up_to(self._raw, 1)
            is_final = not self._lookahead
        else:
            self._lookahead = b""
            is_final = True
        if len(piece) < _TAG_LEN or (
            len(piece) == _TAG_LEN and not (self._index == 0 and is_final)
        ):
            raise StorageError("kryptert arbeidskopi er avkortet i blokk")
        try:
            plaintext = self._aead.decrypt(
                _chunk_nonce(self._base_nonce, self._index),
                piece,
                _chunk_aad(self._aad_bytes, self._index, is_final=is_final),
            )
        except InvalidTag as err:
            raise StorageError("arbeidskopien feilet integritetskontroll ved dekryptering") from err
        self._index += 1
        if is_final:
            self._eof = True
        return plaintext

    def readinto(self, buffer: WriteableBuffer) -> int:
        view = memoryview(buffer).cast("B")
        while not self._pending:
            nxt = self._next_plaintext_chunk()
            if not nxt:
                return 0
            self._pending = memoryview(nxt)
        count = min(len(view), len(self._pending))
        view[:count] = self._pending[:count]
        self._pending = self._pending[count:]
        return count

    def close(self) -> None:
        if not self.closed:
            self._raw.close()
        super().close()


class _SeekableDecryptStream(io.RawIOBase):
    """Random-access AES-256-GCM decryptor for ``WorkingStore.open_seekable``."""

    def __init__(
        self,
        *,
        raw_stream: BinaryIO,
        aead: AESGCM,
        chunk_size: int,
        base_nonce: bytes,
        aad_bytes: bytes,
        total_cipher_size: int,
        plaintext_size: int,
    ) -> None:
        self._raw = raw_stream
        self._aead = aead
        self._chunk_size = chunk_size
        self._cipher_chunk = chunk_size + _TAG_LEN
        self._base_nonce = base_nonce
        self._aad_bytes = aad_bytes
        self._total_cipher_size = total_cipher_size
        self._plaintext_size = plaintext_size
        self._total_chunks = (
            (plaintext_size + chunk_size - 1) // chunk_size if plaintext_size > 0 else 0
        )
        self._pos = 0
        self._cached_index: int = -1
        self._cached_plain: bytes = b""

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            base = 0
        elif whence == io.SEEK_CUR:
            base = self._pos
        elif whence == io.SEEK_END:
            base = self._plaintext_size
        else:
            raise ValueError(f"ugyldig whence-verdi: {whence}")
        target = base + offset
        if target < 0:
            raise ValueError("kan ikke lese før starten av arbeidskopien")
        self._pos = target
        return self._pos

    def _load_chunk(self, index: int) -> bytes:
        if index == self._cached_index:
            return self._cached_plain
        cipher_offset = _STREAM_HEADER_LEN + index * self._cipher_chunk
        remaining_cipher = self._total_cipher_size - cipher_offset
        to_read = min(self._cipher_chunk, remaining_cipher)
        if to_read <= _TAG_LEN:
            raise StorageError("kryptert arbeidskopi er avkortet ved lesing av blokk")
        self._raw.seek(cipher_offset, io.SEEK_SET)
        piece = _read_exact_up_to(self._raw, to_read)
        if len(piece) != to_read:
            raise StorageError("kryptert arbeidskopi ga færre byte enn forventet")
        is_final = index == self._total_chunks - 1
        try:
            plain = self._aead.decrypt(
                _chunk_nonce(self._base_nonce, index),
                piece,
                _chunk_aad(self._aad_bytes, index, is_final=is_final),
            )
        except InvalidTag as err:
            raise StorageError("arbeidskopien feilet integritetskontroll ved dekryptering") from err
        self._cached_index = index
        self._cached_plain = plain
        return plain

    def readinto(self, buffer: WriteableBuffer) -> int:
        if self._pos >= self._plaintext_size:
            return 0
        view = memoryview(buffer).cast("B")
        chunk_index, offset_in_chunk = divmod(self._pos, self._chunk_size)
        plain = self._load_chunk(chunk_index)
        available = len(plain) - offset_in_chunk
        count = min(len(view), available)
        view[:count] = plain[offset_in_chunk : offset_in_chunk + count]
        self._pos += count
        return count

    def close(self) -> None:
        if not self.closed:
            self._raw.close()
        super().close()


def ensure_unencrypted_stream_reader(raw_stream: BinaryIO) -> BinaryIO:
    """Verify a sequential stream does not start with ``MYNTSTR1``, failing closed.

    Reads the full 8-byte magic prefix across arbitrarily fragmented underlying
    reads (unlike ``BufferedReader.peek(8)``, which may return fewer than 8
    bytes on a short TCP/HTTP chunk) and prepends those bytes back onto the
    returned stream. Closes ``raw_stream`` if encrypted or on error.
    """
    try:
        prefix = _read_exact_up_to(raw_stream, len(STREAM_MAGIC))
        if is_encrypted_stream_prefix(prefix):
            raise StorageError(
                "arbeidskopien er kryptert, men ingen krypteringsnøkkel er konfigurert"
            )
        return io.BufferedReader(_PrependedRawStream(prefix, raw_stream))
    except BaseException:
        raw_stream.close()
        raise


def _derive_legacy_entries(legacy_raw: list[str]) -> list[_KekEntry]:
    """Derive both primary and gov-fallback KEKs for each retired key.

    A deployment that originally relied on the ``GOVERNMENT_TOKEN_KEY`` fallback
    and later rotates that key into ``STORAGE_ENCRYPTION_LEGACY_KEYS`` needs the
    ``_FALLBACK_GOV_KDF_INFO`` KEK alongside the dedicated ``_PRIMARY_KDF_INFO``
    KEK so older objects remain readable until re-encrypted.
    """
    entries: list[_KekEntry] = []
    for item in legacy_raw:
        entries.append(
            _derive_kek(
                item,
                info=_PRIMARY_KDF_INFO,
                setting_name="STORAGE_ENCRYPTION_LEGACY_KEYS",
            )
        )
        entries.append(
            _derive_kek(
                item,
                info=_FALLBACK_GOV_KDF_INFO,
                setting_name="STORAGE_ENCRYPTION_LEGACY_KEYS",
            )
        )
    return entries


def resolve_storage_cipher(settings: Settings | None = None) -> StorageCipher | None:
    """Build the active :class:`StorageCipher`, or ``None`` if no key is configured.

    Raises :class:`StorageError` if a configured key is malformed or if
    ``STORAGE_ENCRYPTION_REQUIRED=true`` while no key is present.
    """
    cfg = settings or get_settings()
    dedicated = cfg.storage_encryption_key.strip()
    gov_key = cfg.government_token_key.strip()
    legacy_raw = [k.strip() for k in cfg.storage_encryption_legacy_keys.split(",") if k.strip()]

    primary: _KekEntry | None = None
    legacy_entries: list[_KekEntry] = []

    if dedicated:
        primary = _derive_kek(
            dedicated, info=_PRIMARY_KDF_INFO, setting_name="STORAGE_ENCRYPTION_KEY"
        )
        legacy_entries.extend(_derive_legacy_entries(legacy_raw))
        if gov_key:
            # Keep objects encrypted before a dedicated STORAGE_ENCRYPTION_KEY
            # was provisioned seamlessly readable.
            legacy_entries.append(
                _derive_kek(
                    gov_key,
                    info=_FALLBACK_GOV_KDF_INFO,
                    setting_name="GOVERNMENT_TOKEN_KEY",
                )
            )
    elif gov_key:
        primary = _derive_kek(
            gov_key, info=_FALLBACK_GOV_KDF_INFO, setting_name="GOVERNMENT_TOKEN_KEY"
        )
        legacy_entries.extend(_derive_legacy_entries(legacy_raw))

    if primary is None:
        if cfg.storage_encryption_required:
            raise StorageError(
                "STORAGE_ENCRYPTION_REQUIRED er aktivert, men verken "
                "STORAGE_ENCRYPTION_KEY eller GOVERNMENT_TOKEN_KEY er konfigurert"
            )
        return None

    return StorageCipher(primary, legacy=tuple(legacy_entries))


def is_storage_encryption_configured(settings: Settings | None = None) -> bool:
    """Whether valid application-level storage encryption is active."""
    try:
        return resolve_storage_cipher(settings) is not None
    except StorageError:
        return False
