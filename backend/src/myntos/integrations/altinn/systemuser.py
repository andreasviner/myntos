"""Asking a customer to approve a system user, so we may act without them.

This is the half of systembruker that involves the customer. The other half is
:mod:`myntos.integrations.altinn.systemregister`, which declares the system
once; this one runs per customer, once, at onboarding.

The flow, and only the middle step is theirs:

1. We create a *request* naming their organisasjonsnummer and the resources we
   want. Altinn answers with a ``confirmUrl`` on its own access-management UI.
2. Somebody there with the tilgangsstyring or hovedadministrator access package
   opens it, logs in, and approves. **A vendor cannot approve on a customer's
   behalf** - the approval is what authorizes us to act unattended, so being
   unable to grant it to ourselves is the point rather than a limitation. The
   access-management approve endpoint answers 403 to a vendor token, and 403 to
   an exchanged ID-porten token too unless the client holds
   ``altinn:accessmanagement/enduser:requests.write``.
3. From then on, Maskinporten issues systembruker tokens for that customer with
   nobody present. Verified end to end on 2026-08-28: a client company's
   skattemelding came back 200 on the machine plane, where the same call without
   a system user answers 400 ``SME-EKSTERN-005``.

**``externalRef`` is part of the system user's identity, not a label.** This is
the trap. Altinn's documentation describes it as needed "only when multiple
system users point to the same system", which reads as optional - but a request
created *with* one produces a system user keyed by it, and a later token request
that omits it matches nothing. Maskinporten then answers 404
``invalid_altinn_customer_configuration``, which says nothing about a reference.
So this module treats it as required and returns it on the request, and
:func:`myntos.auth.maskinporten.client.systemuser_authorization_details` takes it
back verbatim. Do not change one without the other.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx

from myntos.core.config import Settings, get_settings
from myntos.core.urls import safe_https_url
from myntos.integrations._http_safety import (
    ResponseTooLargeError,
    safe_orgnr_segment,
    safe_path_segment,
    scrub_fnr_text,
    send_bounded_request,
)

logger = logging.getLogger(__name__)

# Creating a request needs write; reading one back needs read. Unlike the system
# register, where both are the write scope.
SCOPE_WRITE = "altinn:authentication/systemuser.request.write"
SCOPE_READ = "altinn:authentication/systemuser.request.read"

_PATH = "/authentication/api/v1/systemuser/request/vendor"

_HTTP_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_ALTINN_ERROR_CODE_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")


def _client() -> httpx.AsyncClient:
    """The HTTP client one request runs on. A seam for tests."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False)


def _altinn_error_code(response: httpx.Response) -> str | None:
    """Extract Altinn's short machine error code (e.g. ``AUTH-00001``) without PII."""
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    raw = payload.get("code")
    if isinstance(raw, str):
        code = raw.strip()
        if _ALTINN_ERROR_CODE_RE.fullmatch(code):
            return code
    return None


class SystemUserError(Exception):
    """Altinn refused a system-user call."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


@dataclass(frozen=True)
class SystemUserRequest:
    """One customer's pending or settled approval.

    ``external_ref`` is carried deliberately: it is needed again at token time,
    and a caller that has this object should never have to remember what it
    passed in.
    """

    id: str
    status: str
    customer_orgnr: str
    system_id: str
    external_ref: str
    confirm_url: str | None

    @property
    def is_approved(self) -> bool:
        """Whether a systembruker token can be obtained for this customer.

        Altinn spells it ``Accepted``. Compared case-insensitively because the
        alternative is a silent False if the spelling ever shifts, and a silent
        False here reads as "the customer has not got round to it".
        """
        return self.status.casefold() == "accepted"


def _str_field(payload: dict[str, Any], key: str) -> str:
    """Return a stripped string field from ``payload``, never coercing ``None`` to ``'None'``."""
    raw = payload.get(key)
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    return str(raw).strip()


def _request_from(payload: Any) -> SystemUserRequest:
    if not isinstance(payload, dict):
        logger.error("Altinn system-user response was not a JSON object")
        raise SystemUserError("Altinn returned unexpected JSON shape for system-user request")
    req_id = _str_field(payload, "id")
    if not req_id:
        logger.error("Altinn system-user response carried no request id")
        raise SystemUserError("Altinn returned a system-user request without an id")
    raw_confirm = payload.get("confirmUrl")
    confirm_url: str | None = None
    if isinstance(raw_confirm, str) and raw_confirm.strip():
        confirm_url = safe_https_url(raw_confirm)
        if confirm_url is None:
            logger.error("Altinn returned a non-HTTPS confirmUrl for system-user request")
            raise SystemUserError("Altinn returned a non-HTTPS confirmUrl")
    elif raw_confirm is not None:
        logger.error("Altinn returned a non-string confirmUrl for system-user request")
        raise SystemUserError("Altinn returned a non-HTTPS confirmUrl")
    return SystemUserRequest(
        id=req_id,
        status=_str_field(payload, "status"),
        customer_orgnr=_str_field(payload, "partyOrgNo"),
        system_id=_str_field(payload, "systemId"),
        external_ref=_str_field(payload, "externalRef"),
        confirm_url=confirm_url,
    )


def _rights(resources: tuple[str, ...]) -> list[dict[str, Any]]:
    return [
        {"resource": [{"id": "urn:altinn:resource", "value": resource}]} for resource in resources
    ]


async def request_system_user(
    token: str,
    *,
    customer_orgnr: str,
    external_ref: str,
    resources: tuple[str, ...],
    access_packages: tuple[str, ...] = (),
    settings: Settings | None = None,
    suppress_error_codes: frozenset[str] = frozenset(),
) -> SystemUserRequest:
    """Ask a customer to approve a system user for this system.

    ``external_ref`` is required rather than optional, and must be recorded
    against the customer: it becomes part of the system user's identity, and a
    token request that omits it is answered 404
    ``invalid_altinn_customer_configuration``. One stable value per customer per
    system is the intended use.

    ``resources`` must be a subset of what the system declared in the register;
    Altinn refuses anything beyond it, which is the register doing its job. The
    same holds for ``access_packages``, full URNs, which is how a customer is
    asked for MVA: production does not let the MVA app be delegated as a
    resource (systemregister's docstring). Sent only when there are any, so a
    request that needs none looks exactly as it did before packages existed.
    """
    settings = settings or get_settings()
    base = settings.altinn_platform_base_url.rstrip("/")
    clean_ref = external_ref.strip()
    if not clean_ref:
        raise SystemUserError(
            "external_ref is required: it is part of the system user's identity, "
            "and a token request that omits it cannot find the system user"
        )
    safe_orgnr = safe_orgnr_segment(customer_orgnr, error_cls=SystemUserError)
    body = {
        "externalRef": clean_ref,
        "systemId": _system_id(settings),
        "partyOrgNo": safe_orgnr,
        "rights": _rights(resources),
        "redirectUrl": settings.effective_altinn_system_redirect_url,
    }
    if access_packages:
        body["accessPackages"] = [{"urn": package} for package in access_packages]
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
                "Altinn system-user POST response exceeded %d bytes (HTTP %d)",
                error.max_bytes,
                error.status_code,
            )
            raise SystemUserError(
                f"Altinn system-user response exceeded {error.max_bytes} bytes"
            ) from error
        except httpx.HTTPError as error:
            logger.error("Altinn system-user POST failed: %s", type(error).__name__, exc_info=error)
            raise SystemUserError(f"could not reach Altinn at {base}") from error
    if response.status_code not in (httpx.codes.OK, httpx.codes.CREATED):
        code = _altinn_error_code(response)
        if code is not None and code in suppress_error_codes:
            logger.warning(
                "Altinn system-user POST answered HTTP %d (code=%s)",
                response.status_code,
                code,
            )
        else:
            logger.error(
                "Altinn system-user POST answered HTTP %d (code=%s)",
                response.status_code,
                code or "unknown",
            )
        raise SystemUserError(
            f"Altinn refused the system-user request ({response.status_code}): "
            f"{scrub_fnr_text(response.text)}",
            status_code=response.status_code,
            error_code=code,
        )
    try:
        payload = response.json()
    except ValueError as error:
        logger.error("Altinn system-user POST returned unreadable JSON", exc_info=error)
        raise SystemUserError("Altinn returned unreadable JSON for system-user request") from error
    return _request_from(payload)


async def get_request(
    token: str, request_id: str, settings: Settings | None = None
) -> SystemUserRequest:
    """One request as Altinn holds it, to see whether it has been approved."""
    safe_req_id = safe_path_segment(request_id, label="request_id", error_cls=SystemUserError)
    settings = settings or get_settings()
    base = settings.altinn_platform_base_url.rstrip("/")
    async with _client() as http:
        try:
            response = await send_bounded_request(
                http,
                "GET",
                f"{base}{_PATH}/{safe_req_id}",
                max_bytes=_MAX_RESPONSE_BYTES,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
        except ResponseTooLargeError as error:
            logger.error(
                "Altinn system-user GET response exceeded %d bytes (HTTP %d)",
                error.max_bytes,
                error.status_code,
            )
            raise SystemUserError(
                f"Altinn system-user response exceeded {error.max_bytes} bytes"
            ) from error
        except httpx.HTTPError as error:
            logger.error("Altinn system-user GET failed: %s", type(error).__name__, exc_info=error)
            raise SystemUserError(f"could not reach Altinn at {base}") from error
    if response.status_code != httpx.codes.OK:
        logger.error("Altinn system-user GET answered HTTP %d", response.status_code)
        raise SystemUserError(
            f"Altinn would not return the request ({response.status_code}): "
            f"{scrub_fnr_text(response.text, limit=300)}"
        )
    try:
        payload = response.json()
    except ValueError as error:
        logger.error("Altinn system-user GET returned unreadable JSON", exc_info=error)
        raise SystemUserError("Altinn returned unreadable JSON for system-user request") from error
    return _request_from(payload)


def _system_id(settings: Settings) -> str:
    """This system's register id.

    Imported lazily to keep the two modules from importing each other: the
    register declares the system, this one uses its id, and nothing needs to go
    the other way.
    """
    from myntos.integrations.altinn.systemregister import system_id

    return system_id(settings)
