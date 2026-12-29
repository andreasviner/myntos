"""Public Peppol SML/SMP lookup: whether a Norwegian business can receive EHF.

Ademico's REST API has no participant-lookup endpoint, and Peppol's Service
Metadata Locator (SML) and Service Metadata Publishers (SMPs, including ELMA
in Norway) are public infrastructure by design. Querying them directly carries
no credentials and sends nothing outside Myntos except the SHA-256 hash of
``0192:<orgnr>`` in DNS and the public orgnr to the recipient's own SMP.

How OpenPeppol BDXL + SMP 1.0 discovery works:

1. Compute ``base32(sha256("0192:<orgnr>")).rstrip("=").lower()`` and query a
   DNS ``NAPTR`` record under ``.iso6523-actorid-upis.<sml_zone>`` (in
   production: ``participant.sml.prod.tech.peppol.org``).
2. ``NXDOMAIN`` or no ``Meta:SMP`` record means the business is not registered
   to receive on Peppol at all (``False``).
3. Otherwise the NAPTR regexp gives the participant's SMP base URL (e.g.
   ``https://smp.elma-smp.no/``). ``GET {smp}/iso6523-actorid-upis::0192%3A<orgnr>``
   returns the XML ServiceGroup listing every document type the receiver accepts.
4. Check whether the exact Peppol BIS Billing 3.0 Invoice or CreditNote
   document identifier appears in ``ServiceMetadataReference/@href``.

Transient DNS or HTTP errors raise :class:`SmpLookupError` rather than
returning ``False``, because the review step treats an unavailable lookup as
"unknown, still try sending" rather than quietly falling back to PDF
(docs/integrations/peppol.md).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import logging
import re
import socket
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote, urlparse
from xml.parsers import expat

import dns.asyncresolver
import dns.exception
import dns.resolver
import httpx

from myntos.core.config import get_settings
from myntos.core.xml_safe import DeclarationRefusedError, parse_xml_bytes
from myntos.integrations._http_safety import (
    _hosts_agree_with_httpx,
    _is_blocked_discovery_host,
)

logger = logging.getLogger(__name__)

NORWEGIAN_SCHEME = "0192"
META_SCHEME = "iso6523-actorid-upis"
_ORGNR_RE = re.compile(r"^[0-9]{9}$")

# Peppol BIS Billing 3.0 (EHF 3.0) document type identifiers in SMP hrefs.
INVOICE_DOCTYPE = (
    "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2::Invoice"
    "##urn:cen.eu:en16931:2017#compliant#urn:fdc:peppol.eu:2017:poacc:billing:3.0::2.1"
)
CREDIT_NOTE_DOCTYPE = (
    "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2::CreditNote"
    "##urn:cen.eu:en16931:2017#compliant#urn:fdc:peppol.eu:2017:poacc:billing:3.0::2.1"
)

_HTTP_TIMEOUT = httpx.Timeout(10.0, connect=4.0)
_DNS_TIMEOUT = 5.0
MAX_SMP_XML_BYTES = 1024 * 1024  # 1 MiB cap for external SMP ServiceGroup XML.
_MAX_SMP_URL_LENGTH = 500
_ALLOWED_SMP_PORTS = frozenset({80, 443})

_IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


class SmpLookupError(Exception):
    """The public Peppol SML or SMP could not be reached or answered nonsense."""


def _parse_xml(content: bytes) -> ET.Element:
    """Parse SMP XML without ever reading a DTD or external entity."""
    try:
        return parse_xml_bytes(content)
    except (DeclarationRefusedError, expat.ExpatError) as error:
        logger.error("Peppol SMP returned unreadable XML: %s", type(error).__name__, exc_info=error)
        raise SmpLookupError("ugyldig XML fra SMP") from error


def bdxl_hostname(orgnr: str, *, sml_zone: str | None = None) -> str:
    """The BDXL DNS name for ``0192:<orgnr>`` under ``sml_zone``."""
    cleaned = orgnr.strip()
    if not _ORGNR_RE.fullmatch(cleaned):
        raise SmpLookupError("ugyldig organisasjonsnummer")
    zone = (sml_zone or get_settings().peppol_sml_zone).strip().rstrip(".")
    participant = f"{NORWEGIAN_SCHEME}:{cleaned}".lower().encode("ascii")
    digest = base64.b32encode(hashlib.sha256(participant).digest()).decode("ascii").rstrip("=")
    return f"{digest.lower()}.{META_SCHEME}.{zone}"


def _parse_smp_port(*, scheme: str, port: int | None) -> int | None:
    effective = port if port is not None else (443 if scheme == "https" else 80)
    return effective if effective in _ALLOWED_SMP_PORTS else None


def _is_global_ip(ip: _IPAddress) -> bool:
    """Return True only for globally routable unicast IP addresses."""
    from myntos.domain.webhooks.ssrf import is_blocked_ip

    return not is_blocked_ip(ip)


async def _resolve_host_ips(hostname: str, port: int) -> list[_IPAddress]:
    """Resolve ``hostname`` to IP addresses. Kept as a helper so tests can stub DNS."""
    loop = asyncio.get_running_loop()
    infos = await asyncio.wait_for(
        loop.getaddrinfo(hostname, port, type=socket.SOCK_STREAM),
        timeout=_DNS_TIMEOUT,
    )
    ips: list[_IPAddress] = []
    for _, _, _, _, sockaddr in infos:
        host = sockaddr[0]
        if isinstance(host, str):
            ips.append(ipaddress.ip_address(host))
    return ips


def _has_traversal_segments(path: str) -> bool:
    if not path:
        return False
    decoded = unquote(path)
    segments = decoded.split("/")
    return ".." in segments or "." in segments


async def _validate_smp_target(url: str) -> None:
    """Reject non-HTTP(S), non-standard ports, credentials, local hosts, and non-global IPs."""
    if "\\" in url or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in url):
        raise SmpLookupError("ugyldig SMP-adresse")
    try:
        parsed = urlparse(url)
        scheme = parsed.scheme.lower()
        port = _parse_smp_port(scheme=scheme, port=parsed.port)
    except ValueError as error:
        raise SmpLookupError("ugyldig SMP-adresse") from error

    raw_hostname = (parsed.hostname or "").strip()
    hostname = raw_hostname.rstrip(".")
    if (
        scheme not in ("http", "https")
        or not hostname
        or ".." in raw_hostname
        or "%" in raw_hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.params
        or parsed.query
        or parsed.fragment
        or _has_traversal_segments(parsed.path)
        or port is None
        or not _hosts_agree_with_httpx(url, scheme, hostname, parsed.port)
    ):
        raise SmpLookupError("ugyldig SMP-adresse")

    if _is_blocked_discovery_host(hostname):
        logger.warning("Refused blocked Peppol SMP target host")
        raise SmpLookupError("SMP-adressen peker til et ikke-offentlig nettverk")

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if not _is_global_ip(literal_ip):
            raise SmpLookupError("SMP-adressen peker til et ikke-offentlig nettverk")
        return

    try:
        resolved = await _resolve_host_ips(hostname, port)
    except (OSError, TimeoutError, ValueError) as error:
        logger.error("Peppol SMP host DNS lookup failed: %s", type(error).__name__, exc_info=error)
        raise SmpLookupError("fikk ikke slått opp mottakerens SMP") from error

    if not resolved or any(not _is_global_ip(ip) for ip in resolved):
        logger.warning("Refused non-global Peppol SMP target host")
        raise SmpLookupError("SMP-adressen peker til et ikke-offentlig nettverk")


def _extract_smp_url(service: str, regexp: str) -> str | None:
    """Read the SMP URL from a ``Meta:SMP`` NAPTR record's regexp field.

    RFC 3403 delimits the regexp with its first character (typically ``!``):
    ``!.*!https://smp.elma-smp.no/!``.
    """
    if service.lower() != "meta:smp" or len(regexp) < 4:
        return None
    delimiter = regexp[0]
    parts = regexp.split(delimiter)
    if len(parts) < 3:
        return None
    raw_candidate = parts[2]
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_candidate):
        return None
    candidate = raw_candidate.strip()
    if (
        not candidate
        or len(candidate) > _MAX_SMP_URL_LENGTH
        or "\\" in candidate
        or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in candidate)
    ):
        return None
    try:
        parsed = urlparse(candidate)
        scheme = parsed.scheme.lower()
        port = _parse_smp_port(scheme=scheme, port=parsed.port)
    except ValueError:
        return None
    raw_hostname = (parsed.hostname or "").strip()
    hostname = raw_hostname.rstrip(".")
    if (
        scheme not in ("http", "https")
        or not hostname
        or ".." in raw_hostname
        or "%" in raw_hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.params
        or parsed.query
        or parsed.fragment
        or _has_traversal_segments(parsed.path)
        or port is None
        or not _hosts_agree_with_httpx(candidate, scheme, hostname, parsed.port)
        or _is_blocked_discovery_host(hostname)
    ):
        return None
    return candidate.rstrip("/")


async def _resolve_smp_url(hostname: str) -> str | None:
    """Query DNS NAPTR for ``hostname`` and return the SMP base URL, or ``None`` if absent.

    Kept as a small helper so tests can replace DNS lookup without mocking
    dnspython internals.
    """
    try:
        resolver = dns.asyncresolver.Resolver()
        resolver.lifetime = _DNS_TIMEOUT
        answer = await resolver.resolve(hostname, "NAPTR")
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return None
    except (dns.exception.DNSException, OSError, TimeoutError) as error:
        logger.error("Peppol SML DNS lookup failed: %s", type(error).__name__, exc_info=error)
        raise SmpLookupError("fikk ikke svar fra Peppol SML") from error

    ordered = sorted(
        answer,
        key=lambda rec: (getattr(rec, "order", 0), getattr(rec, "preference", 0)),
    )
    for record in ordered:
        raw_service = getattr(record, "service", b"")
        raw_regexp = getattr(record, "regexp", b"")
        service = (
            raw_service.decode("ascii", errors="ignore")
            if isinstance(raw_service, bytes)
            else str(raw_service)
        )
        regexp = (
            raw_regexp.decode("utf-8", errors="ignore")
            if isinstance(raw_regexp, bytes)
            else str(raw_regexp)
        )
        url = _extract_smp_url(service, regexp)
        if url is not None:
            return url
    return None


def _client() -> httpx.AsyncClient:
    """The HTTP client for SMP fetches. A function so tests can hand in a mock transport."""
    from myntos.domain.webhooks.ssrf import build_ssrf_transport

    return httpx.AsyncClient(
        timeout=_HTTP_TIMEOUT,
        follow_redirects=False,
        transport=build_ssrf_transport(),
        trust_env=False,
    )


def _supports_doctype(xml_bytes: bytes, doctype: str) -> bool:
    """Whether ``doctype`` appears in any ``ServiceMetadataReference/@href`` of a ServiceGroup."""
    root = _parse_xml(xml_bytes)
    for elem in root.iter():
        local = elem.tag.rsplit("}", 1)[-1]
        if local != "ServiceMetadataReference":
            continue
        href = elem.attrib.get("href") or ""
        # SMP servers vary between single- and double-encoding colons/hashes in hrefs.
        decoded = unquote(unquote(href))
        if doctype in decoded:
            return True
    return False


async def registered_smp_url(orgnr: str) -> str | None:
    """The SMP base URL for ``0192:<orgnr>``, or ``None`` when not registered in SML."""
    return await _resolve_smp_url(bdxl_hostname(orgnr))


async def can_receive(orgnr: str, *, credit_note: bool) -> bool:
    """Whether ``0192:<orgnr>`` is registered on Peppol to receive BIS Billing 3.0."""
    smp_base = await registered_smp_url(orgnr)
    if smp_base is None:
        return False
    participant = quote(f"{NORWEGIAN_SCHEME}:{orgnr}", safe="")
    url = f"{smp_base}/{META_SCHEME}::{participant}"
    smp_host = urlparse(smp_base).hostname or "unknown"
    await _validate_smp_target(url)
    chunks: list[bytes] = []
    total_bytes = 0
    try:
        async with (
            _client() as client,
            client.stream(
                "GET",
                url,
                headers={"Accept": "application/xml, text/xml"},
                follow_redirects=False,
            ) as response,
        ):
            if response.status_code == httpx.codes.NOT_FOUND:
                return False
            if response.status_code != httpx.codes.OK:
                logger.error("Peppol SMP %s answered with HTTP %d", smp_host, response.status_code)
                raise SmpLookupError("uventet svar fra mottakerens SMP")

            content_length = response.headers.get("content-length")
            if content_length is not None:
                stripped_len = content_length.strip()
                if not stripped_len.isascii():
                    logger.error(
                        "Peppol SMP %s returned non-ASCII Content-Length header",
                        smp_host,
                    )
                    raise SmpLookupError("ugyldig Content-Length fra SMP")
                try:
                    declared = int(stripped_len)
                except ValueError as error:
                    logger.error(
                        "Peppol SMP %s returned invalid Content-Length header",
                        smp_host,
                        exc_info=error,
                    )
                    raise SmpLookupError("ugyldig Content-Length fra SMP") from error
                if declared < 0:
                    logger.error(
                        "Peppol SMP %s returned negative Content-Length header",
                        smp_host,
                    )
                    raise SmpLookupError("ugyldig Content-Length fra SMP")
                if declared > MAX_SMP_XML_BYTES:
                    logger.error(
                        "Peppol SMP %s declared oversized response (%d bytes)",
                        smp_host,
                        declared,
                    )
                    raise SmpLookupError("svaret fra mottakerens SMP er for stort")

            async for chunk in response.aiter_bytes():
                if not chunk:
                    continue
                total_bytes += len(chunk)
                if total_bytes > MAX_SMP_XML_BYTES:
                    logger.error(
                        "Peppol SMP %s response exceeded %d bytes",
                        smp_host,
                        MAX_SMP_XML_BYTES,
                    )
                    raise SmpLookupError("svaret fra mottakerens SMP er for stort")
                chunks.append(chunk)
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as error:
        logger.error(
            "Peppol SMP %s lookup failed: %s",
            smp_host,
            type(error).__name__,
            exc_info=error,
        )
        raise SmpLookupError("fikk ikke svar fra mottakerens SMP") from error
    except Exception as error:
        from myntos.domain.webhooks.errors import InvalidWebhookUrlError

        if isinstance(error, InvalidWebhookUrlError):
            logger.warning("Refused non-global Peppol SMP target host %s at connect time", smp_host)
            raise SmpLookupError("SMP-adressen peker til et ikke-offentlig nettverk") from error
        raise

    doctype = CREDIT_NOTE_DOCTYPE if credit_note else INVOICE_DOCTYPE
    return _supports_doctype(b"".join(chunks), doctype)
