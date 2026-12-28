"""Client organizations delegated to a person via Altinn 3 client delegations.

Accounting firms and auditors receive client access in Altinn 3 through client
delegations (klientdelegering) rather than only direct roles. Altinn's enduser
Access Management API exposes the list of clients delegated to the signed-in
person at::

    GET {platform}/accessmanagement/api/v1/enduser/clientdelegations/my/clients
        Authorization: Bearer <an Altinn token>

Like :mod:`myntos.integrations.altinn.authorized_parties`, this is strictly a
person's endpoint:

- It requires an Altinn token exchanged from an ID-porten login
  (:func:`~myntos.integrations.altinn.tokens.exchange_id_porten_token`), never
  a Maskinporten token.
- The ID-porten client must hold the ``altinn:clientdelegations/myclients.read``
  scope in Samarbeidsportalen and request it in ``IDPORTEN_SCOPES``.

Nothing here is persisted. Entries without a 9-digit organisation number
(personal clients identified by fødselsnummer) and deleted units are dropped so
personal national identity numbers never leave this module.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from myntos.core.config import get_settings
from myntos.integrations.altinn.tokens import AltinnAuthError, AltinnError

logger = logging.getLogger(__name__)

SCOPE = "altinn:clientdelegations/myclients.read"

_PATH = "/accessmanagement/api/v1/enduser/clientdelegations/my/clients"

_HTTP_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
# Guard against runaway pagination loops from an unexpected upstream response.
_MAX_PAGES = 20


def _client() -> httpx.AsyncClient:
    """HTTP client factory kept separate so tests can inject a stub transport."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False)


@dataclass(frozen=True)
class DelegatedClient:
    """One client organisation delegated to the signed-in person in Altinn."""

    orgnr: str
    name: str
    unit_type: str | None = None
    provider_name: str | None = None
    provider_orgnr: str | None = None
    access_packages: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()


def _same_origin_next(base: str, next_url: Any) -> str | None:
    """Resolve a pagination ``links.next`` value, refusing any different origin (SEC-27).

    Always validates scheme and netloc on the final resolved URL so inputs like
    ``/https://evil.example/...`` or protocol-relative ``//evil.example/...``
    can never forward the user's Altinn bearer token to a third-party host.
    """
    if not isinstance(next_url, str) or not next_url.strip():
        return None
    candidate = next_url.strip()
    if candidate.startswith("//") or "\\" in candidate:
        logger.warning("Dropped protocol-relative or backslash pagination link from Altinn")
        return None
    base_parsed = urlparse(base)
    resolved = (
        urljoin(f"{base.rstrip('/')}/", candidate) if candidate.startswith("/") else candidate
    )
    cand_parsed = urlparse(resolved)
    if (
        cand_parsed.scheme in {"http", "https"}
        and cand_parsed.scheme == base_parsed.scheme
        and cand_parsed.netloc == base_parsed.netloc
    ):
        return resolved
    logger.warning("Dropped cross-origin pagination link from Altinn client delegations")
    return None


async def fetch_my_clients(
    altinn_token: str,
    *,
    provider: str | None = None,
) -> list[DelegatedClient]:
    """Fetch every active client organisation delegated to the holder of ``altinn_token``."""
    base = get_settings().altinn_platform_base_url.rstrip("/")
    next_url: str | None = f"{base}{_PATH}"
    params: dict[str, str] | None = {"provider": provider} if provider else None
    seen_urls: set[str] = set()
    raw_entries: list[dict[str, Any]] = []

    async with _client() as http:
        for _ in range(_MAX_PAGES):
            if next_url is None or next_url in seen_urls:
                break
            seen_urls.add(next_url)
            try:
                response = await http.get(
                    next_url,
                    params=params,
                    headers={
                        "Authorization": f"Bearer {altinn_token}",
                        "Accept": "application/json",
                    },
                )
            except httpx.HTTPError as error:
                logger.error(
                    "Altinn client delegations fetch failed: %s",
                    type(error).__name__,
                    exc_info=error,
                )
                raise AltinnError(f"could not reach Altinn at {base}") from error
            # Only send explicit query params on the initial request; subsequent
            # ``links.next`` URLs already carry their own query string.
            params = None

            if response.status_code in {httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN}:
                logger.error(
                    "Altinn client delegations refused token with HTTP %d", response.status_code
                )
                raise AltinnAuthError(
                    f"Altinn would not list delegated clients ({response.status_code})"
                    f" - the token needs the {SCOPE} scope, registered on the ID-porten"
                    " client and requested in IDPORTEN_SCOPES, and it must be exchanged"
                    " from a person's ID-porten token"
                )
            if response.status_code != httpx.codes.OK:
                logger.error("Altinn client delegations answered HTTP %d", response.status_code)
                raise AltinnError(
                    f"Altinn would not list delegated clients ({response.status_code})"
                )

            try:
                payload: Any = response.json()
            except ValueError as error:
                logger.error("Altinn client delegations returned unreadable JSON", exc_info=error)
                raise AltinnError("Altinn's client-delegations answer was not JSON") from error

            entries, candidate_next = _entries_and_next(payload)
            raw_entries.extend(entries)
            next_url = _same_origin_next(base, candidate_next)

    return parse_delegated_clients(raw_entries)


def _entries_and_next(payload: Any) -> tuple[list[dict[str, Any]], Any]:
    """Extract item dicts and optional ``links.next`` from Altinn's response."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)], None
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            links = payload.get("links")
            next_link = links.get("next") if isinstance(links, dict) else None
            return [item for item in data if isinstance(item, dict)], next_link
    logger.error("Altinn client delegations returned unexpected JSON shape")
    raise AltinnError("Altinn's client-delegations answer was not a list of clients")


def parse_delegated_clients(entries: list[dict[str, Any]]) -> list[DelegatedClient]:
    """Normalise Altinn ``MyClientDto`` (nested) or flat client items and merge by orgnr.

    Non-organisation clients (no 9-digit orgnr) and deleted entities are
    excluded. Duplicate rows for the same orgnr (for example multiple
    facilitators or access bundles) are merged so each client appears once with
    the union of its access packages and roles.
    """
    merged: dict[str, DelegatedClient] = {}
    for entry in entries:
        parsed = _parse_entry(entry)
        if parsed is None:
            continue
        existing = merged.get(parsed.orgnr)
        if existing is None:
            merged[parsed.orgnr] = parsed
            continue
        merged[parsed.orgnr] = DelegatedClient(
            orgnr=existing.orgnr,
            name=existing.name or parsed.name,
            unit_type=existing.unit_type or parsed.unit_type,
            provider_name=existing.provider_name or parsed.provider_name,
            provider_orgnr=existing.provider_orgnr or parsed.provider_orgnr,
            access_packages=_dedupe((*existing.access_packages, *parsed.access_packages)),
            roles=_dedupe((*existing.roles, *parsed.roles)),
        )
    return list(merged.values())


def _parse_entry(entry: dict[str, Any]) -> DelegatedClient | None:
    raw_client = entry.get("client")
    client_obj: dict[str, Any] = raw_client if isinstance(raw_client, dict) else entry
    raw_provider = entry.get("provider")
    provider_obj: dict[str, Any] | None = raw_provider if isinstance(raw_provider, dict) else None

    if bool(entry.get("isDeleted")) or bool(entry.get("deleted")):
        return None
    if bool(client_obj.get("isDeleted")) or bool(client_obj.get("deleted")):
        return None

    orgnr = _orgnr(
        client_obj.get("organizationIdentifier")
        or client_obj.get("organizationNumber")
        or entry.get("clientOrganizationNumber")
        or entry.get("clientOrgNo")
        or entry.get("organizationIdentifier")
        or entry.get("organizationNumber")
    )
    if orgnr is None:
        return None

    name = (
        _text(client_obj.get("name"))
        or _text(entry.get("clientName"))
        or _text(entry.get("clientOrganizationName"))
        or _text(entry.get("name"))
        or orgnr
    )
    unit_type = _text(client_obj.get("unitType")) or _text(entry.get("unitType"))

    provider_name: str | None = None
    provider_orgnr: str | None = None
    if provider_obj is not None:
        provider_name = _text(provider_obj.get("name"))
        provider_orgnr = _orgnr(
            provider_obj.get("organizationIdentifier") or provider_obj.get("organizationNumber")
        )
    else:
        provider_name = _text(entry.get("providerName"))
        provider_orgnr = _orgnr(
            entry.get("providerOrgNo")
            or entry.get("providerOrganizationNumber")
            or entry.get("providerOrganizationIdentifier")
        )

    packages: list[str] = []
    roles: list[str] = []

    access_list = entry.get("access")
    if isinstance(access_list, list):
        for item in access_list:
            if not isinstance(item, dict):
                continue
            role_val = item.get("role")
            role_code = _identifier(role_val)
            if role_code:
                roles.append(role_code)
            _collect_identifiers(item.get("packages"), packages)
            _collect_identifiers(item.get("accessPackages"), packages)

    _collect_identifiers(entry.get("accessPackages"), packages)
    _collect_identifiers(entry.get("authorizedAccessPackages"), packages)
    _collect_identifiers(entry.get("packages"), packages)
    _collect_identifiers(entry.get("roles"), roles)
    _collect_identifiers(entry.get("authorizedRoles"), roles)

    return DelegatedClient(
        orgnr=orgnr,
        name=name,
        unit_type=unit_type,
        provider_name=provider_name,
        provider_orgnr=provider_orgnr,
        access_packages=_dedupe(packages),
        roles=_dedupe(roles),
    )


def _collect_identifiers(value: Any, target: list[str]) -> None:
    if not isinstance(value, list):
        return
    for item in value:
        found = _identifier(item)
        if found:
            target.append(found)


def _identifier(value: Any) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        for key in ("urn", "code", "name", "id"):
            candidate = _text(value.get(key))
            if candidate:
                return candidate
    return None


def _dedupe(items: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            ordered.append(item)
    return tuple(ordered)


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return value.strip() or None


def _orgnr(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    digits = "".join(ch for ch in value if ch.isdigit())
    return digits if len(digits) == 9 else None
