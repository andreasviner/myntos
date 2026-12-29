"""Cloudflare R2 storage for bilag documents (production).

R2 speaks the S3 API, so this is an S3 client narrowed to the two operations a
bilag archive performs: put an object, get an object (and put a thumbnail,
which may land on one already there; see ``save_derived``). There is no delete, here
or anywhere above it: bokføringsloven § 13 requires primary documentation to
stay retrievable for five years after the financial year ends, and a delete
path is how that requirement quietly stops being met.

**Jurisdiction is part of the endpoint.** A bucket created with
``jurisdiction=eu`` is only reachable at ``<account>.eu.r2.cloudflarestorage.com``;
the plain hostname addresses a different, non-jurisdictional namespace. The
jurisdiction is fixed at bucket creation and cannot be changed afterwards, so
pointing at the wrong host does not fail over; it silently writes accounting
records outside the EEA. ``R2_JURISDICTION`` therefore defaults to ``eu`` and
has to be turned *off* deliberately.

Transport is httpx (already a dependency) with hand-rolled SigV4
(:mod:`myntos.storage.sigv4`) rather than boto3 (see that module for why).
"""

from __future__ import annotations

import httpx

from myntos.core.clock import utc_now
from myntos.storage.base import ObjectNotFoundError, StorageError
from myntos.storage.crypto import StorageCipher, is_encrypted_blob
from myntos.storage.keys import new_key, validate_derived_key, validate_key
from myntos.storage.sigv4 import canonical_path, payload_hash, sign

# R2 ignores the region but SigV4 does not: it is part of the signing scope, and
# Cloudflare's documented value is "auto".
REGION = "auto"
SERVICE = "s3"

# Generous, because a 25 MB bilag on a slow connection is a normal request and
# an upload that times out halfway is worse than one that takes a minute.
TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=60.0, pool=10.0)


def endpoint_for(account_id: str, jurisdiction: str | None) -> str:
    """The S3 endpoint for an account, in a jurisdiction if one is set."""
    if jurisdiction is None or jurisdiction == "default":
        return f"https://{account_id}.r2.cloudflarestorage.com"
    return f"https://{account_id}.{jurisdiction}.r2.cloudflarestorage.com"


def host_header(endpoint: httpx.URL) -> str:
    """The ``host`` an endpoint is signed with: the port only when it is not the scheme's own."""
    host = f"[{endpoint.host}]" if ":" in endpoint.host else endpoint.host
    port = endpoint.port
    default = {"https": 443, "http": 80}.get(endpoint.scheme)
    if port is None or port == default:
        return host
    return f"{host}:{port}"


class R2DocumentStorage:
    """Stores documents as objects in one R2 bucket."""

    def __init__(
        self,
        *,
        access_key_id: str,
        secret_access_key: str,
        bucket: str,
        endpoint_url: str,
        client: httpx.AsyncClient | None = None,
        cipher: StorageCipher | None = None,
    ) -> None:
        self._access_key_id = access_key_id
        self._secret_access_key = secret_access_key
        self._bucket = bucket
        self._endpoint = httpx.URL(endpoint_url.rstrip("/"))
        # Injectable so the tests can drive a transport instead of the network.
        self._client = client or httpx.AsyncClient(
            timeout=TIMEOUT, trust_env=False, follow_redirects=False
        )
        self._cipher = cipher

    @property
    def _host(self) -> str:
        return host_header(self._endpoint)

    def _object_path(self, key: str) -> str:
        """Path-style addressing: ``/bucket/key``, which R2 supports."""
        return f"{self._endpoint.path.rstrip('/')}/{self._bucket}/{key}"

    async def _send(
        self, method: str, key: str, *, body: bytes = b"", content_type: str | None = None
    ) -> httpx.Response:
        path = self._object_path(key)
        headers = {"host": self._host}
        if content_type is not None:
            headers["content-type"] = content_type
            headers["content-length"] = str(len(body))

        signed = sign(
            method=method,
            path=path,
            headers=headers,
            content_hash=payload_hash(body),
            access_key_id=self._access_key_id,
            secret_access_key=self._secret_access_key,
            region=REGION,
            service=SERVICE,
            now=utc_now(),
        )
        url = self._endpoint.copy_with(raw_path=canonical_path(path).encode("ascii"))
        try:
            return await self._client.request(method, url, headers=signed, content=body)
        except httpx.HTTPError as error:
            raise StorageError(f"nådde ikke dokumentlageret: {error}") from error

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        # filename stays in the database; it never reaches the object store,
        # where it would be attacker-chosen input deciding a path.
        del filename
        key = new_key(content_type)
        if self._cipher is not None:
            body = self._cipher.encrypt_blob(content, aad=key)
            wire_content_type = "application/octet-stream"
        else:
            body = content
            wire_content_type = content_type
        response = await self._send("PUT", key, body=body, content_type=wire_content_type)
        if response.status_code not in (200, 201):
            raise StorageError(f"kunne ikke lagre dokumentet i R2 (HTTP {response.status_code})")
        return key

    async def save_derived(self, key: str, *, content: bytes, content_type: str) -> None:
        validated = validate_derived_key(key)
        if self._cipher is not None:
            body = self._cipher.encrypt_blob(content, aad=validated)
            wire_content_type = "application/octet-stream"
        else:
            body = content
            wire_content_type = content_type
        response = await self._send("PUT", validated, body=body, content_type=wire_content_type)
        if response.status_code not in (200, 201):
            raise StorageError(f"kunne ikke lagre kopien i R2 (HTTP {response.status_code})")

    async def load_raw(self, key: str) -> bytes:
        """Fetch raw object bytes from R2 without decrypting (for re-encryption)."""
        response = await self._send("GET", validate_key(key))
        if response.status_code == 404:
            raise ObjectNotFoundError(f"dokumentet {key} finnes ikke i lageret")
        if response.status_code != 200:
            raise StorageError(f"kunne ikke hente dokumentet fra R2 (HTTP {response.status_code})")
        return response.content

    async def replace_encrypted(self, key: str, ciphertext: bytes) -> None:
        """Replace an existing object with verified re-encrypted ciphertext."""
        if not is_encrypted_blob(ciphertext):
            raise StorageError("kan bare erstatte arkivobjekt med kryptert innhold")
        response = await self._send(
            "PUT", validate_key(key), body=ciphertext, content_type="application/octet-stream"
        )
        if response.status_code not in (200, 201):
            raise StorageError(
                f"kunne ikke lagre rekryptert dokument i R2 (HTTP {response.status_code})"
            )

    async def load(self, key: str) -> bytes:
        validated = validate_key(key)
        raw = await self.load_raw(validated)
        if self._cipher is not None:
            return self._cipher.decrypt_blob(raw, aad=validated)
        if is_encrypted_blob(raw):
            raise StorageError("dokumentet er kryptert, men ingen krypteringsnøkkel er konfigurert")
        return raw

    async def delete(self, key: str) -> None:
        # Only the retention purge calls this (DocumentStorage.delete). S3, and
        # R2 with it, answers 204 whether or not the object was there.
        response = await self._send("DELETE", validate_key(key))
        if response.status_code not in (200, 204, 404):
            raise StorageError(f"kunne ikke slette dokumentet i R2 (HTTP {response.status_code})")

    async def aclose(self) -> None:
        await self._client.aclose()
