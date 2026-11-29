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
2. :func:`verify_host_addresses`: DNS resolution check immediately before an
   outbound HTTP send (with redirects disabled on the HTTP client), defending
   against DNS rebinding to private or loopback addresses.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from myntos.domain.webhooks.errors import InvalidWebhookUrlError

MAX_URL_LENGTH = 500

# RFC 6598 Shared Address Space (CGNAT / cloud internal overlays such as Tailscale).
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")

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
    """Return True if ``ip`` is loopback, private, link-local, CGNAT, or non-global."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return is_blocked_ip(ip.ipv4_mapped)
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

    host = raw_host.rstrip(".").lower()
    if not host:
        raise InvalidWebhookUrlError("webhook-adressen mangler gyldig vertsnavn")

    if allow_insecure:
        return cleaned

    if host in _BLOCKED_HOST_EXACT or host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise InvalidWebhookUrlError(
            "webhook-adressen kan ikke peke på localhost eller lokale nettverksnavn"
        )

    ip = _parse_ip_literal(host)
    if ip is not None:
        if is_blocked_ip(ip):
            raise InvalidWebhookUrlError(
                "webhook-adressen kan ikke peke på private, lokale eller reserverte IP-adresser"
            )
        return cleaned

    # Reject single-label internal hostnames (e.g. "metadata", "redis", "2130706433").
    if "." not in host:
        raise InvalidWebhookUrlError(
            "webhook-adressen må peke på et offentlig domenenavn (for eksempel hooks.eksempel.no)"
        )

    # Reject non-standard dotted IPv4 forms (octal 0177.0.0.1, hex 0x7f.0.0.1, short 127.1).
    if _looks_like_obfuscated_ipv4(host):
        raise InvalidWebhookUrlError("webhook-adressen har et ugyldig IP-format og kan ikke brukes")

    return cleaned


def verify_host_addresses(
    url: str,
    *,
    allow_insecure: bool = False,
    resolver: HostResolver | None = None,
) -> None:
    """Resolve ``url``'s host and refuse if any address is private, loopback, or link-local.

    Defends against DNS rebinding where a public domain name resolves to an
    internal address at delivery time.
    """
    cleaned = validate_webhook_url(url, allow_insecure=allow_insecure)
    if allow_insecure:
        return

    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").rstrip(".")
    port = parsed.port or 443

    literal = _parse_ip_literal(host)
    if literal is not None:
        if is_blocked_ip(literal):
            raise InvalidWebhookUrlError("webhook-adressen peker på en blokkert IP-adresse")
        return

    resolve_fn: HostResolver = resolver or (
        lambda h, p: socket.getaddrinfo(h, p, type=socket.SOCK_STREAM)
    )
    try:
        infos = resolve_fn(host, port)
    except OSError as error:
        raise InvalidWebhookUrlError(
            "kunne ikke slå opp vertsnavnet for webhook-adressen"
        ) from error

    if not infos:
        raise InvalidWebhookUrlError("vertsnavnet for webhook-adressen ga ingen IP-adresse")

    for info in infos:
        sockaddr = info[4]
        addr_str = str(sockaddr[0])
        resolved_ip = _parse_ip_literal(addr_str)
        if resolved_ip is None or is_blocked_ip(resolved_ip):
            raise InvalidWebhookUrlError(
                "webhook-adressen løses til en privat eller lokal IP-adresse og ble blokkert"
            )
