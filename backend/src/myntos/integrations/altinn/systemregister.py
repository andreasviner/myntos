"""Registering Myntos as a system vendor in Altinn, for systembruker access.

Everything else in this package acts for a taxpayer who is present: a person
logs in with ID-porten and the calls are made on the strength of what that
person may do. That is the whole reason retrieval on the machine plane answers
400 ``SME-EKSTERN-005`` - "cannot check whether the logged-in user has the
rights to represent the taxpayer" - because a client-credentials token has no
logged-in user for anyone's rights to be checked against.

**Systembruker is the answer to that.** A vendor registers its system here,
declaring which Altinn resources the system may ever ask for and which
Maskinporten client it authenticates as. A customer then approves a *system
user* for that system, and the vendor can afterwards obtain tokens that carry
both the customer's system user and this system - through RFC 9396 rich
authorization requests, type ``urn:altinn:systemuser``. Such a token has a
subject whose rights Skatteetaten can check, which is exactly what the plain
machine token lacked.

It also matters for a deadline. The route proven in test today works because
being daglig leder is an Altinn *role*, and roles stop counting in access checks
on **2026-12-01**, replaced by tilgangspakker. Systembruker does not depend on
them.

Three things about this module are worth knowing before changing it.

**The system id is permanent in practice.** Altinn requires the form
``{vendor orgnr}_{name}``, and once a customer has approved a system user
against it, changing it means every customer approving again. It is built from
configuration rather than written inline so that test and production cannot
silently share one id.

**``rights`` is a ceiling, not a grant.** It lists the resources the system may
*ever* request; a customer's approval is what actually grants them, per
customer, and each request names only what that customer uses
(:mod:`.systemuser`). So the ceiling may run ahead of what is built: it is
every resource Skatteetaten has granted us for (decided 2026-11-03,
docs/integrations/skatteetaten.md «The second application»). Widening it later
is a ``PUT``, but a customer who already approved has to approve again for
anything new, so the first production registration (2026-11-25) declared the
year's list at once rather than the two apps filed through at the time.

**A resource where Altinn allows one, an access package only where it does
not.** A resource is the narrower grant. A package is a bundle: whatever else it
covers comes along with it.
- Frister and Krav og betalinger are delegable resources, so they go in
  ``rights``. The ``krav-og-utlegg`` package would reach them too (read off
  ``…/resource/{id}/policy/subjects``, 2026-11-25).
- **The MVA app is not delegable in production** (``delegable: false`` in the
  resource registry, 2026-11-25). The first production registration named it
  in ``rights``, as TT02 had accepted in August, and Altinn answered 400
  ``AUTH.VLD-00021``. MVA moved to access packages on 2026-04-15, so it goes in
  as ``merverdiavgift``, the narrowest of the packages its policy accepts.
  The others are the regnskapsfører and revisor packages, which cover far
  more.

**``isVisible`` controls being found, not being usable.** A visible system
appears in Altinn's own catalogue, so a customer can pick it there; an invisible
one can still have system users, because the vendor generates the confirmation
URL itself. It defaults to true because this system is meant to be findable, and
is a parameter so a scratch registration can avoid advertising itself.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from typing import Any

import httpx

from myntos.core.config import Settings, get_settings
from myntos.integrations._http_safety import (
    ResponseTooLargeError,
    safe_path_segment,
    scrub_fnr_text,
    send_bounded_request,
)

logger = logging.getLogger(__name__)

# The scope the registration calls check. Both reading and writing a vendor's
# own systems use the *write* scope; there is no separate read scope, which is
# surprising enough to write down.
SCOPE = "altinn:authentication/systemregister.write"

_PATH = "/authentication/api/v1/systemregister/vendor"

# The Altinn resources this system submits to. Resource ids, not app URLs: the
# same app is addressed by URL when creating an instance and by resource id when
# declaring rights, and the two are easy to confuse.
SKATTEMELDING_RESOURCE = "app_skd_formueinntekt-skattemelding-v2"
MVA_RESOURCE = "app_skd_mva-melding-innsending-v1"
# Brønnøysundregistrene's Altinn 3 app for årsregnskap (RR-0002). Verified
# ``delegable: true`` in both production and TT02 resource registries (2026-11-28),
# requiring only the already-granted ``altinn:instances.read`` and ``.write`` scopes.
AARSREGNSKAP_RESOURCE = "app_brg_aarsregnskap-vanlig-202406"
# Skatteetaten's API resources, one per scope granted by 2026-11-25, each
# checked to exist and be delegable in production's resource registry that day.
# The scope gets Myntos a token; the resource is what a customer's systembruker
# must hold for that token to be allowed to act for them.
AKSJONAERREGISTER_RESOURCE = "ske-innrapportering-aksjonaerregisteroppgave"
AMELDING_RESOURCE = "ske-innrapportering-amelding"
# The A07 avstemmingsrapport is a resource of its own, behind the same scope.
AMELDING_AVSTEMMING_RESOURCE = "ske-avstemmingsinformasjon-amelding"
SKATTEKORT_RESOURCE = "ske-skattekort-til-arbeidsgiver"
RF1321_RESOURCE = "ske-innrapportering-betalinger-selvstendig-naeringsdrivende"
KRAV_OG_BETALINGER_RESOURCE = "ske-krav-og-betalinger"
FRISTER_RESOURCE = "ske-frister"
# Tolletaten monthly TVINN Deklarasjonsoversikt delivered via Altinn 3
# Correspondence API (scope ``altinn:correspondence.read``). Verified
# ``delegable: true`` in both production and TT02 resource registries (2026-12-13).
TOLL_DEKLARASJONSOVERSIKT_RESOURCE = "deklarasjonsoversikt-altinn3"
# NAV LPS Inntektsmelding & Sykmelding API resources (scopes
# ``nav:helseytelser/sykepenger``, ``nav:inntektsmelding/foreldrepenger``,
# ``nav:inntektsmelding/sif``). Verified ``delegable: true`` in both production
# and TT02 resource registries (2026-12-13).
NAV_SYKEPENGER_INNTEKTSMELDING_RESOURCE = "nav_sykepenger_inntektsmelding"
NAV_SYKEPENGER_SYKMELDING_RESOURCE = "nav_sykepenger_sykmelding"
NAV_FORELDREPENGER_INNTEKTSMELDING_RESOURCE = "nav_foreldrepenger_inntektsmelding"
NAV_SIF_INNTEKTSMELDING_RESOURCE = "nav_sykdom-i-familien_inntektsmelding"

# The ceiling, in the order the features are expected to arrive. A PUT rebuilt
# from the default must never shrink it, or a customer's system user could hold
# a right the system no longer declares.
SYSTEM_RESOURCES = (
    SKATTEMELDING_RESOURCE,
    AARSREGNSKAP_RESOURCE,
    AKSJONAERREGISTER_RESOURCE,
    FRISTER_RESOURCE,
    KRAV_OG_BETALINGER_RESOURCE,
    AMELDING_RESOURCE,
    AMELDING_AVSTEMMING_RESOURCE,
    SKATTEKORT_RESOURCE,
    RF1321_RESOURCE,
    TOLL_DEKLARASJONSOVERSIKT_RESOURCE,
    NAV_SYKEPENGER_INNTEKTSMELDING_RESOURCE,
    NAV_SYKEPENGER_SYKMELDING_RESOURCE,
    NAV_FORELDREPENGER_INNTEKTSMELDING_RESOURCE,
    NAV_SIF_INNTEKTSMELDING_RESOURCE,
)

# MVA, through the one way production allows (module docstring). The full URN,
# because that is how both the register and a system-user request spell it.
MVA_ACCESS_PACKAGE = "urn:altinn:accesspackage:merverdiavgift"
SYSTEM_ACCESS_PACKAGES = (MVA_ACCESS_PACKAGE,)


def access_packages_field(packages: tuple[str, ...]) -> list[dict[str, str]]:
    """``accessPackages`` as Altinn spells it, in the register and in a request."""
    return [{"urn": package} for package in packages]


# ISO 6523 issuing agency for Norwegian organisation numbers. Altinn requires
# the prefix, and rejects a bare orgnr.
_NORWEGIAN_ORG = "iso6523-actorid-upis"
_ORG_PREFIX = "0192:"

_HTTP_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024


def _client() -> httpx.AsyncClient:
    """The HTTP client one request runs on. A seam for tests."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False)


class SystemRegisterError(Exception):
    """Altinn refused a system-register call."""


class NotConfiguredError(SystemRegisterError):
    """The vendor settings needed to identify this system are missing."""


def system_id(settings: Settings | None = None) -> str:
    """This system's id in Altinn's register.

    ``{vendor orgnr}_{name}``, which Altinn requires. Raises rather than
    guessing when the orgnr is unset: a system registered under the wrong id
    cannot be renamed once a customer has approved a system user against it.
    """
    settings = settings or get_settings()
    orgnr = settings.altinn_vendor_orgnr.strip()
    name = settings.altinn_system_name.strip()
    if not orgnr or not name:
        raise NotConfiguredError(
            "ALTINN_VENDOR_ORGNR and ALTINN_SYSTEM_NAME are both required to "
            "build the system id, which Altinn requires to be "
            "'{vendor orgnr}_{name}'"
        )
    return f"{orgnr}_{name}"


def registration_payload(
    settings: Settings | None = None,
    *,
    resources: tuple[str, ...] = SYSTEM_RESOURCES,
    access_packages: tuple[str, ...] = SYSTEM_ACCESS_PACKAGES,
    visible: bool = True,
) -> dict[str, Any]:
    """The body that registers this system.

    A pure function, so the shape can be asserted without a network: it is a
    nested document with several Altinn-specific spellings, and a typo in it
    surfaces as a 400 with a validation code rather than as anything readable.
    """
    settings = settings or get_settings()
    orgnr = settings.altinn_vendor_orgnr.strip()
    client_id = (settings.maskinporten_client_id or "").strip()
    if not client_id:
        raise NotConfiguredError(
            "MASKINPORTEN_CLIENT_ID is required: it is the client a systembruker "
            "token will be requested with, and Altinn ties the system to it"
        )
    redirect = settings.effective_altinn_system_redirect_url
    if not redirect.startswith("https://"):
        raise NotConfiguredError(
            "ALTINN_SYSTEM_REDIRECT_URL must be an https URL - Altinn rejects "
            "anything else, loopback development URLs included"
        )
    return {
        "id": system_id(settings),
        "vendor": {"authority": _NORWEGIAN_ORG, "ID": f"{_ORG_PREFIX}{orgnr}"},
        # All three languages, because Altinn shows this to the customer who is
        # asked to approve a system user. A name only we can read is a name that
        # makes somebody refuse.
        "name": {
            "nb": "Myntos regnskap",
            "nn": "Myntos rekneskap",
            "en": "Myntos accounting",
        },
        "description": {
            "nb": "Leverer skattemelding, næringsspesifikasjon og MVA-melding "
            "direkte fra regnskapet.",
            "nn": "Leverer skattemelding, næringsspesifikasjon og MVA-melding "
            "direkte frå rekneskapen.",
            "en": "Files the skattemelding, næringsspesifikasjon and "
            "MVA-melding directly from the accounts.",
        },
        "rights": [
            {"resource": [{"id": "urn:altinn:resource", "value": resource}]}
            for resource in resources
        ],
        "accessPackages": access_packages_field(access_packages),
        "clientId": [client_id],
        "allowedredirecturls": [redirect],
        "isVisible": visible,
    }


async def get_system(token: str, settings: Settings | None = None) -> dict[str, Any] | None:
    """This system as Altinn holds it, or ``None`` if it is not registered.

    ``None`` rather than an error for a 404: "not registered yet" is the
    ordinary state before the first registration, and the caller's next step
    differs from the one it would take on a real failure.
    """
    settings = settings or get_settings()
    base = settings.altinn_platform_base_url.rstrip("/")
    safe_sys_id = safe_path_segment(
        system_id(settings), label="system_id", error_cls=SystemRegisterError
    )
    url = f"{base}{_PATH}/{safe_sys_id}"
    async with _client() as http:
        try:
            response = await send_bounded_request(
                http,
                "GET",
                url,
                max_bytes=_MAX_RESPONSE_BYTES,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
        except ResponseTooLargeError as error:
            logger.error(
                "Altinn systemregister GET response exceeded %d bytes (HTTP %d)",
                error.max_bytes,
                error.status_code,
            )
            raise SystemRegisterError(
                f"Altinn systemregister response exceeded {error.max_bytes} bytes"
            ) from error
        except httpx.HTTPError as error:
            logger.error(
                "Altinn systemregister GET failed: %s", type(error).__name__, exc_info=error
            )
            raise SystemRegisterError(f"could not reach Altinn at {base}") from error
    if response.status_code == httpx.codes.NOT_FOUND:
        return None
    if response.status_code != httpx.codes.OK:
        logger.error("Altinn systemregister GET answered HTTP %d", response.status_code)
        raise SystemRegisterError(
            f"Altinn would not return the system ({response.status_code}): "
            f"{scrub_fnr_text(response.text, limit=300)}"
        )
    try:
        payload: Any = response.json()
    except ValueError as error:
        logger.error("Altinn systemregister GET returned unreadable JSON", exc_info=error)
        raise SystemRegisterError("Altinn systemregister returned unreadable JSON") from error
    if not isinstance(payload, dict):
        logger.error("Altinn systemregister GET returned non-object JSON")
        raise SystemRegisterError("Altinn systemregister returned unexpected JSON shape")
    return payload


async def update_system(
    token: str,
    settings: Settings | None = None,
    *,
    payload: dict[str, Any] | None = None,
) -> None:
    """Replace this system's registration.

    A whole-document **replace**, not a patch: Altinn takes the same body as
    registration on ``PUT {vendor}/{system id}``, so the payload is rebuilt from
    :func:`registration_payload` rather than assembled by hand. A PUT missing
    ``clientId`` would unhook the system from its Maskinporten client, and
    nothing would say so until the next token request.

    Verified against tt02 on 2026-08-28, answering ``{"succeeded": true}``.
    """
    settings = settings or get_settings()
    base = settings.altinn_platform_base_url.rstrip("/")
    safe_sys_id = safe_path_segment(
        system_id(settings), label="system_id", error_cls=SystemRegisterError
    )
    body = payload if payload is not None else registration_payload(settings)
    async with _client() as http:
        try:
            response = await send_bounded_request(
                http,
                "PUT",
                f"{base}{_PATH}/{safe_sys_id}",
                max_bytes=_MAX_RESPONSE_BYTES,
                content=json.dumps(body).encode(),
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
        except ResponseTooLargeError as error:
            logger.error(
                "Altinn systemregister PUT response exceeded %d bytes (HTTP %d)",
                error.max_bytes,
                error.status_code,
            )
            raise SystemRegisterError(
                f"Altinn systemregister response exceeded {error.max_bytes} bytes"
            ) from error
        except httpx.HTTPError as error:
            logger.error(
                "Altinn systemregister PUT failed: %s", type(error).__name__, exc_info=error
            )
            raise SystemRegisterError(f"could not reach Altinn at {base}") from error
    if response.status_code not in (httpx.codes.OK, httpx.codes.NO_CONTENT):
        logger.error("Altinn systemregister PUT answered HTTP %d", response.status_code)
        raise SystemRegisterError(
            f"Altinn refused the update ({response.status_code}): "
            f"{scrub_fnr_text(response.text, limit=500)}"
        )


def _dedupe_str(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in values:
        item = raw.strip()
        if item and item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def registered_resources(system_doc: dict[str, Any]) -> tuple[str, ...]:
    """Extract declared ``urn:altinn:resource`` values from a :func:`get_system` payload."""
    raw_rights = system_doc.get("rights")
    if not isinstance(raw_rights, list):
        return ()
    found: list[str] = []
    for entry in raw_rights:
        if not isinstance(entry, dict):
            continue
        resources = entry.get("resource")
        if not isinstance(resources, list):
            continue
        for item in resources:
            if not isinstance(item, dict):
                continue
            if item.get("id") != "urn:altinn:resource":
                continue
            value = item.get("value")
            if isinstance(value, str) and value.strip():
                found.append(value)
    return tuple(_dedupe_str(found))


async def sync_missing_rights(
    token: str,
    *,
    required_resources: tuple[str, ...],
    settings: Settings | None = None,
) -> bool:
    """Ensure Altinn's live system registration declares all ``required_resources``.

    When new delegable resources are added to :data:`SYSTEM_RESOURCES` in code
    before ``update_system`` has been run against Altinn's vendor register,
    customer system-user requests fail with HTTP 400 ``AUTH-00001``. Reading
    the live registration first and sending an additive-only ``PUT`` (never
    shrinking existing rights, access packages, client IDs, or redirect URLs)
    heals that drift automatically without ever creating a brand-new system
    registration if ``get_system`` returns ``None``.

    Returns ``True`` when the registration was updated and ``False`` when the
    system does not exist or already declares every requested resource.
    """
    settings = settings or get_settings()
    current = await get_system(token, settings=settings)
    if current is None:
        return False

    existing_resources = registered_resources(current)
    if all(resource in existing_resources for resource in required_resources):
        return False

    merged_resources = tuple(
        _dedupe_str((*existing_resources, *SYSTEM_RESOURCES, *required_resources))
    )
    existing_packages: list[str] = []
    raw_packages = current.get("accessPackages")
    if isinstance(raw_packages, list):
        for pkg in raw_packages:
            if isinstance(pkg, dict) and isinstance(pkg.get("urn"), str) and pkg["urn"].strip():
                existing_packages.append(pkg["urn"])
    merged_packages = tuple(_dedupe_str((*existing_packages, *SYSTEM_ACCESS_PACKAGES)))
    raw_visible = current.get("isVisible")
    visible = True if raw_visible is None else bool(raw_visible)
    payload = registration_payload(
        settings,
        resources=merged_resources,
        access_packages=merged_packages,
        visible=visible,
    )

    raw_clients = current.get("clientId")
    if isinstance(raw_clients, list):
        existing_clients = [c for c in raw_clients if isinstance(c, str) and c.strip()]
        if existing_clients:
            payload["clientId"] = _dedupe_str((*existing_clients, *payload["clientId"]))

    raw_redirects = current.get("allowedredirecturls") or current.get("allowedRedirectUrls")
    if isinstance(raw_redirects, list):
        existing_redirects = [u for u in raw_redirects if isinstance(u, str) and u.strip()]
        if existing_redirects:
            payload["allowedredirecturls"] = _dedupe_str(
                (*existing_redirects, *payload["allowedredirecturls"])
            )

    added_count = len(merged_resources) - len(existing_resources)
    await update_system(token, settings=settings, payload=payload)
    logger.info("Altinn systemregister synced %d missing right(s)", added_count)
    return True


async def register_system(
    token: str,
    settings: Settings | None = None,
    *,
    payload: dict[str, Any] | None = None,
) -> str | None:
    """Register this system with Altinn, returning Altinn's id for it.

    The answer is a bare JSON string holding a uuid, not an object - verified
    against tt02 on 2026-08-28, where it was
    ``"426f7e05-23e1-4fd3-b256-e929063b0a30"``. That uuid is Altinn's internal
    handle; the *system id* we address the system by remains
    :func:`system_id`, so this is returned for logging rather than for use.

    ``None`` when the body is empty, which is treated as success: the
    registration is confirmed by reading the system back with
    :func:`get_system`, never by parsing this.
    """
    settings = settings or get_settings()
    base = settings.altinn_platform_base_url.rstrip("/")
    body = payload if payload is not None else registration_payload(settings)
    async with _client() as http:
        try:
            response = await send_bounded_request(
                http,
                "POST",
                f"{base}{_PATH}",
                max_bytes=_MAX_RESPONSE_BYTES,
                content=json.dumps(body).encode(),
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
        except ResponseTooLargeError as error:
            logger.error(
                "Altinn systemregister POST response exceeded %d bytes (HTTP %d)",
                error.max_bytes,
                error.status_code,
            )
            raise SystemRegisterError(
                f"Altinn systemregister response exceeded {error.max_bytes} bytes"
            ) from error
        except httpx.HTTPError as error:
            logger.error(
                "Altinn systemregister POST failed: %s", type(error).__name__, exc_info=error
            )
            raise SystemRegisterError(f"could not reach Altinn at {base}") from error
    if response.status_code not in (httpx.codes.OK, httpx.codes.CREATED):
        # Altinn answers 400 with codes AUTH.VLD-0000x naming the field it
        # objected to, which is the only useful part of the failure.
        logger.error("Altinn systemregister POST answered HTTP %d", response.status_code)
        raise SystemRegisterError(
            f"Altinn refused the registration ({response.status_code}): "
            f"{scrub_fnr_text(response.text, limit=500)}"
        )
    if not response.content.strip():
        return None
    try:
        answer = response.json()
    except ValueError as error:
        logger.error("Altinn systemregister POST returned unreadable JSON", exc_info=error)
        raise SystemRegisterError("Altinn systemregister returned unreadable JSON") from error
    return answer if isinstance(answer, str) else json.dumps(answer)
