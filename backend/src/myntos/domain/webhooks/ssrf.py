"""SSRF-safe URL validation for outbound webhook endpoints.

Outbound webhooks make HTTP requests initiated by a company administrator's
chosen URL. Without strict validation, a malicious or mistyped URL could reach
cloud metadata services (``169.254.169.254``), internal services on loopback or
RFC 1918 networks, IPv6 ULA/link-local addresses, or embed credentials in the
authority component.

Validation runs in two stages:

1. :func:`validate_webhook_url`: purely syntactic + IP-literal check at
   create/update time (no live DNS dependency, so offline tests and edits stay
   fast and deterministic).
2. :func:`verify_host_addresses_async`: DNS resolution check immediately before an
   outbound HTTP send (with redirects disabled on the HTTP client), defending
   against DNS rebinding to private or loopback addresses.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import ssl
import time
from collections.abc import Callable, Iterable
from typing import Any
from urllib.parse import urlparse

import httpcore
import httpx

from myntos.domain.webhooks.errors import InvalidWebhookUrlError

MAX_URL_LENGTH = 500
_MAX_HOSTNAME_LENGTH = 253
_DNS_TIMEOUT_SECONDS = 5.0
_MAX_CONNECT_IPS = 4

# RFC 6598 Shared Address Space (CGNAT / cloud internal overlays such as Tailscale).
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
# RFC 6052 Well-Known Prefix and RFC 8215 Local-Use Prefix for NAT64 IPv4/IPv6 translation.
_NAT64_WELL_KNOWN_NETWORK = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL_NETWORK = ipaddress.ip_network("64:ff9b:1::/48")
# Standard RFC 1123 DNS hostname label (after IDNA punycode normalization).
_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

_BLOCKED_HOST_EXACT = frozenset({"localhost", "localhost.localdomain", "ip6-localhost"})
_BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".localdomain",
    ".home.arpa",
)

HostResolver = Callable[[str, int], list[Any]]


def is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if ``ip`` is loopback, private, link-local, site-local, CGNAT, or non-global."""
    if isinstance(ip, ipaddress.IPv6Address):
        # Any interface-scoped IPv6 address (e.g. ``%eth0`` or ``%wg0``) targets a local link.
        if ip.scope_id is not None:
            return True
        if ip.ipv4_mapped is not None:
            return is_blocked_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None and is_blocked_ip(ip.sixtofour):
            return True
        if ip.teredo is not None and (is_blocked_ip(ip.teredo[0]) or is_blocked_ip(ip.teredo[1])):
            return True
        if ip.is_site_local or ip in _NAT64_WELL_KNOWN_NETWORK or ip in _NAT64_LOCAL_NETWORK:
            return True
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        return True
    return isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NETWORK


def _looks_like_obfuscated_ipv4(host: str) -> bool:
    """Detect dotted octal/hex/short IPv4 spellings like ``0177.0.0.1`` or ``127.1``."""
    labels = host.split(".")
    if not labels:
        return False
    for label in labels:
        if not label:
            return False
        if label.isdigit():
            continue
        if label.startswith(("0x", "0X")) and len(label) > 2:
            try:
                int(label, 16)
                continue
            except ValueError:
                return False
        return False
    return True


def _parse_ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def validate_webhook_url(url: str, *, allow_insecure: bool = False) -> str:
    """Validate and return a cleaned outbound webhook URL.

    Enforces HTTPS (unless ``allow_insecure=True`` for explicit test overrides),
    forbids embedded credentials and control characters, and rejects loopback,
    private, link-local, CGNAT, IPv6 ULA/link-local, and local hostnames.
    """
    if not isinstance(url, str):
        raise InvalidWebhookUrlError("webhook-adressen må være tekst")
    cleaned = url.strip()
    if not cleaned:
        raise InvalidWebhookUrlError("webhook-adressen kan ikke være tom")
    if len(cleaned) > MAX_URL_LENGTH:
        raise InvalidWebhookUrlError(f"webhook-adressen kan ha høyst {MAX_URL_LENGTH} tegn")
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise InvalidWebhookUrlError("webhook-adressen inneholder ugyldige tegn eller mellomrom")

    try:
        parsed = urlparse(cleaned)
    except ValueError as error:
        raise InvalidWebhookUrlError("webhook-adressen har ugyldig URL-format") from error

    scheme = parsed.scheme.lower()
    if allow_insecure:
        if scheme not in {"http", "https"}:
            raise InvalidWebhookUrlError("webhook-adressen må bruke https://")
    elif scheme != "https":
        raise InvalidWebhookUrlError(
            "webhook-adressen må bruke https:// (kryptert tilkobling er påkrevd)"
        )

    if parsed.username is not None or parsed.password is not None:
        raise InvalidWebhookUrlError(
            "webhook-adressen kan ikke inneholde brukernavn eller passord i URL-en"
        )

    try:
        port = parsed.port
    except ValueError as error:
        raise InvalidWebhookUrlError("webhook-adressen har ugyldig portnummer") from error
    if port is not None and not (1 <= port <= 65535):
        raise InvalidWebhookUrlError("webhook-adressen har ugyldig portnummer")

    raw_host = parsed.hostname
    if not raw_host:
        raise InvalidWebhookUrlError("webhook-adressen mangler vertsnavn")

    # Reject backslashes in authority, percent-encoded / zone-scoped hosts,
    # and empty DNS labels like ``hooks.example.com..``.
    if "\\" in parsed.netloc or "%" in raw_host or ".." in raw_host:
        raise InvalidWebhookUrlError("webhook-adressen har et ugyldig vertsnavn")

    host = raw_host.removesuffix(".").lower()
    if not host:
        raise InvalidWebhookUrlError("webhook-adressen mangler gyldig vertsnavn")

    # Cross-check with httpx.URL so stage-1 validation never disagrees with the
    # HTTP client that executes the outbound request.
    try:
        httpx_url = httpx.URL(cleaned)
    except httpx.InvalidURL as error:
        raise InvalidWebhookUrlError("webhook-adressen har ugyldig URL-format") from error
    if httpx_url.username or httpx_url.password:
        raise InvalidWebhookUrlError(
            "webhook-adressen kan ikke inneholde brukernavn eller passord i URL-en"
        )
    default_port = 443 if scheme == "https" else 80
    if httpx_url.scheme.lower() != scheme or (httpx_url.port or default_port) != (
        port or default_port
    ):
        raise InvalidWebhookUrlError("webhook-adressen har ugyldig URL-format")

    if allow_insecure:
        return cleaned

    ip = _parse_ip_literal(host)
    if ip is not None:
        if is_blocked_ip(ip):
            raise InvalidWebhookUrlError(
                "webhook-adressen kan ikke peke på private, lokale eller reserverte IP-adresser"
            )
        if _parse_ip_literal(httpx_url.host.rstrip(".").lower()) != ip:
            raise InvalidWebhookUrlError("webhook-adressen har et ugyldig vertsnavn")
        return cleaned

    # IDNA-normalize non-ASCII hostnames (e.g. full-width dots like ``127.0。0.1``)
    # before applying hostname/IP blocklists so stage-1 validation agrees with
    # httpx's IDNA normalization.
    try:
        ascii_host = host.encode("idna").decode("ascii").removesuffix(".").lower()
    except UnicodeError as error:
        raise InvalidWebhookUrlError("webhook-adressen har et ugyldig vertsnavn") from error

    if ascii_host in _BLOCKED_HOST_EXACT or ascii_host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise InvalidWebhookUrlError(
            "webhook-adressen kan ikke peke på localhost eller lokale nettverksnavn"
        )

    idna_ip = _parse_ip_literal(ascii_host)
    if idna_ip is not None:
        if is_blocked_ip(idna_ip):
            raise InvalidWebhookUrlError(
                "webhook-adressen kan ikke peke på private, lokale eller reserverte IP-adresser"
            )
        return cleaned

    # Reject single-label internal hostnames (e.g. "metadata", "redis", "2130706433").
    if "." not in ascii_host:
        raise InvalidWebhookUrlError(
            "webhook-adressen må peke på et offentlig domenenavn (for eksempel hooks.eksempel.no)"
        )

    # Reject non-standard dotted IPv4 forms (octal 0177.0.0.1, hex 0x7f.0.0.1, short 127.1).
    if _looks_like_obfuscated_ipv4(ascii_host):
        raise InvalidWebhookUrlError("webhook-adressen har et ugyldig IP-format og kan ikke brukes")

    if len(ascii_host) > _MAX_HOSTNAME_LENGTH or not all(
        _DNS_LABEL_RE.match(label) for label in ascii_host.split(".")
    ):
        raise InvalidWebhookUrlError("webhook-adressen har et ugyldig vertsnavn")

    httpx_host = httpx_url.host.removesuffix(".").lower()
    try:
        httpx_ascii_host = httpx_host.encode("idna").decode("ascii").removesuffix(".").lower()
    except UnicodeError as error:
        raise InvalidWebhookUrlError("webhook-adressen har et ugyldig vertsnavn") from error
    if httpx_ascii_host != ascii_host:
        raise InvalidWebhookUrlError("webhook-adressen har et ugyldig vertsnavn")

    return cleaned


def _validate_resolved_infos(infos: list[Any]) -> list[str]:
    if not infos:
        raise InvalidWebhookUrlError("vertsnavnet for webhook-adressen ga ingen IP-adresse")
    validated: list[str] = []
    for info in infos:
        sockaddr = info[4]
        addr_str = str(sockaddr[0])
        resolved_ip = _parse_ip_literal(addr_str)
        if resolved_ip is None or is_blocked_ip(resolved_ip):
            raise InvalidWebhookUrlError(
                "webhook-adressen løses til en privat eller lokal IP-adresse og ble blokkert"
            )
        canonical = str(resolved_ip)
        if canonical not in validated:
            validated.append(canonical)
    return validated


async def verify_host_addresses_async(
    url: str,
    *,
    allow_insecure: bool = False,
    resolver: HostResolver | None = None,
    dns_timeout: float = _DNS_TIMEOUT_SECONDS,
) -> list[str]:
    """Resolve ``url``'s host without blocking the event loop and refuse private/local IPs."""
    cleaned = validate_webhook_url(url, allow_insecure=allow_insecure)
    if allow_insecure:
        return []

    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").rstrip(".")
    port = parsed.port or 443

    literal = _parse_ip_literal(host)
    if literal is not None:
        if is_blocked_ip(literal):
            raise InvalidWebhookUrlError("webhook-adressen peker på en blokkert IP-adresse")
        return [str(literal)]

    bounded_dns = max(0.1, dns_timeout)
    try:
        if resolver is not None:
            infos = await asyncio.wait_for(
                asyncio.to_thread(resolver, host, port), timeout=bounded_dns
            )
        else:
            loop = asyncio.get_running_loop()
            infos = list(
                await asyncio.wait_for(
                    loop.getaddrinfo(host, port, type=socket.SOCK_STREAM),
                    timeout=bounded_dns,
                )
            )
    except (OSError, TimeoutError) as error:
        raise InvalidWebhookUrlError(
            "kunne ikke slå opp vertsnavnet for webhook-adressen"
        ) from error

    return _validate_resolved_infos(infos)


class ResponseTooLargeError(ValueError):
    """Raised when an untrusted outbound HTTP response exceeds its byte budget."""


async def read_bounded_response(response: httpx.Response, *, max_bytes: int) -> bytes:
    """Read an ``httpx.Response`` stream up to ``max_bytes``, aborting immediately if exceeded."""
    content_length = response.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length.strip()) > max_bytes:
                raise ResponseTooLargeError("svaret fra ekstern server er for stort")
        except ValueError:
            pass
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise ResponseTooLargeError("svaret fra ekstern server er for stort")
        chunks.append(chunk)
    return b"".join(chunks)


class _SsrfCheckedNetworkBackend(httpcore.AsyncNetworkBackend):
    """Async network backend that validates DNS and pins TCP to the verified IP.

    Eliminates DNS-rebinding TOCTOU by performing a single async DNS lookup at
    connect time, refusing private/loopback/link-local/CGNAT IPs, and opening
    the TCP socket directly to the verified IP while ``httpcore`` preserves the
    original hostname for TLS SNI and the HTTP ``Host`` header.
    """

    def __init__(
        self,
        *,
        allow_insecure: bool = False,
        resolver: HostResolver | None = None,
    ) -> None:
        from httpcore._backends.anyio import AnyIOBackend

        self._inner: httpcore.AsyncNetworkBackend = AnyIOBackend()
        self._allow_insecure = allow_insecure
        self._resolver = resolver

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        effective_timeout = timeout if (timeout is not None and timeout > 0) else 10.0
        deadline = time.monotonic() + effective_timeout
        target_hosts = [host]
        if not self._allow_insecure:
            clean_host = host.removesuffix(".")
            if not clean_host or ".." in host or "%" in clean_host or "\\" in clean_host:
                raise InvalidWebhookUrlError("webhook-adressen har et ugyldig vertsnavn")
            literal = _parse_ip_literal(clean_host)
            if literal is not None:
                if is_blocked_ip(literal):
                    raise InvalidWebhookUrlError("webhook-adressen peker på en blokkert IP-adresse")
                target_hosts = [str(literal)]
            else:
                dns_budget = min(_DNS_TIMEOUT_SECONDS, max(0.1, deadline - time.monotonic()))
                try:
                    if self._resolver is not None:
                        infos = await asyncio.wait_for(
                            asyncio.to_thread(self._resolver, clean_host, port),
                            timeout=dns_budget,
                        )
                    else:
                        loop = asyncio.get_running_loop()
                        infos = list(
                            await asyncio.wait_for(
                                loop.getaddrinfo(clean_host, port, type=socket.SOCK_STREAM),
                                timeout=dns_budget,
                            )
                        )
                except TimeoutError as error:
                    raise httpcore.ConnectTimeout("DNS lookup timed out") from error
                except OSError as error:
                    raise InvalidWebhookUrlError(
                        "kunne ikke slå opp vertsnavnet for webhook-adressen"
                    ) from error
                # Validate EVERY resolved IP first (so private IPs cannot hide
                # past the connect cap), then cap how many IPs are attempted.
                target_hosts = _validate_resolved_infos(infos)[:_MAX_CONNECT_IPS]

        # Try up to _MAX_CONNECT_IPS validated addresses under one shared
        # deadline so dual-stack hosts fall through cleanly without multiplying
        # timeouts across arbitrary A/AAAA record lists.
        last_error: Exception | None = None
        for target_host in target_hosts:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise httpcore.ConnectTimeout("connection timed out")
            try:
                return await self._inner.connect_tcp(
                    host=target_host,
                    port=port,
                    timeout=remaining,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (OSError, httpcore.ConnectError, httpcore.ConnectTimeout) as error:
                last_error = error
        assert last_error is not None  # noqa: S101 - target_hosts is always non-empty
        raise last_error

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise InvalidWebhookUrlError("unix-sockets er ikke tillatt for eksterne kall")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def build_ssrf_transport(
    *,
    allow_insecure: bool = False,
    resolver: HostResolver | None = None,
) -> httpx.AsyncBaseTransport:
    """Create an ``httpx`` async transport that enforces pinned-IP SSRF checks on connect."""
    transport = httpx.AsyncHTTPTransport(verify=True, trust_env=False)
    ssl_context = ssl.create_default_context()
    transport._pool = httpcore.AsyncConnectionPool(
        ssl_context=ssl_context,
        max_connections=100,
        keepalive_expiry=5.0,
        network_backend=_SsrfCheckedNetworkBackend(
            allow_insecure=allow_insecure,
            resolver=resolver,
        ),
    )
    return transport
