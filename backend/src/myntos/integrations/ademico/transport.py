"""Low-level HTTP transport, transient retry, and error decoding for Ademico V2."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from myntos.integrations._http_safety import ResponseTooLargeError, send_bounded_request

from .auth import (
    _auth_config,
    _get_oauth2_token,
    _pkg_client,
    _pkg_get_retry_delay,
    api_base_url,
)
from .types import (
    _HTTP_TIMEOUT,
    _TRANSIENT_GET_STATUSES,
    ENVIRONMENT_TOKEN_HEADER,
    AdemicoNotConfiguredError,
    AdemicoNotFoundError,
    AdemicoRefusedError,
    AdemicoUnavailableError,
    ParticipantConflictError,
    RecipientUnreachableError,
    SendUncertainError,
    _OAuth2Credentials,
    logger,
)


def _error_details(body: object) -> tuple[str | None, list[str]]:
    """Extract Ademico's error code and human-readable problem list from a response body.

    Ademico uses two shapes across its endpoints: flat ``ApplicationMessage``
    (``{"code": ..., "message": "..."}``) on entity/webhook/auth errors, and
    ``FileSubmissionResultErrorROV2`` (``{"message": {"code": ..., "message": "..."},
    "validationReport": {...}}``) on UBL submission errors.
    """
    if not isinstance(body, dict):
        return None, []
    code = body.get("code")
    code_str = str(code) if isinstance(code, str) and code else None
    problems: list[str] = []
    message = body.get("message")
    if isinstance(message, dict):
        nested_code = message.get("code")
        if code_str is None and isinstance(nested_code, str) and nested_code:
            code_str = nested_code
        nested_msg = message.get("message")
        if isinstance(nested_msg, str) and nested_msg.strip():
            problems.append(nested_msg.strip())
    elif isinstance(message, str) and message.strip():
        problems.append(message.strip())
    # Validation reports or details arrays may list individual Schematron/XSD findings.
    for key in ("details", "errors"):
        items = body.get(key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    msg = item.get("message") or item.get("description")
                    item_code = item.get("code")
                    if isinstance(msg, str) and msg.strip():
                        text = f"{item_code}: {msg.strip()}" if item_code else msg.strip()
                        if text not in problems:
                            problems.append(text)
                elif isinstance(item, str) and item.strip() and item.strip() not in problems:
                    problems.append(item.strip())
    report = body.get("validationReport")
    if isinstance(report, dict):
        val_errors = report.get("validationErrors")
        if isinstance(val_errors, list):
            for item in val_errors:
                if isinstance(item, dict):
                    msg = item.get("message")
                    rule = item.get("ruleId") or item.get("code")
                    if isinstance(msg, str) and msg.strip():
                        text = f"[{rule}] {msg.strip()}" if rule else msg.strip()
                        if text not in problems:
                            problems.append(text)
        # PeppolValidationReportROV2 splits XML, XSD and Schematron findings by stage.
        for stage_key, msgs_key in (
            ("xmlValidationReport", "xmlValidationMessages"),
            ("xsdValidationReport", "xsdValidationMessages"),
        ):
            stage = report.get(stage_key)
            if isinstance(stage, dict):
                stage_msgs = stage.get(msgs_key)
                if isinstance(stage_msgs, list):
                    for item in stage_msgs:
                        if isinstance(item, dict) and item.get("errorLevel") not in (
                            "WARNING",
                            "INFO",
                        ):
                            desc = item.get("description") or item.get("message")
                            if (
                                isinstance(desc, str)
                                and desc.strip()
                                and desc.strip() not in problems
                            ):
                                problems.append(desc.strip())
        schematron_stages = report.get("schematronValidationReport")
        if isinstance(schematron_stages, list):
            for stage in schematron_stages:
                if not isinstance(stage, dict):
                    continue
                schematron_msgs = stage.get("schematronValidationMessages")
                if not isinstance(schematron_msgs, list):
                    continue
                for item in schematron_msgs:
                    if isinstance(item, dict) and item.get("errorLevel") not in (
                        "WARNING",
                        "INFO",
                    ):
                        desc = item.get("description") or item.get("message")
                        rule = item.get("errorId") or item.get("ruleId") or item.get("code")
                        if isinstance(desc, str) and desc.strip():
                            text = f"[{rule}] {desc.strip()}" if rule else desc.strip()
                            if text not in problems:
                                problems.append(text)
    return (
        code_str.replace("\x00", "") if code_str is not None else None,
        [p.replace("\x00", "") for p in problems[:20] if p.replace("\x00", "").strip()],
    )


def _is_participant_conflict(code: str | None, problems: list[str]) -> bool:
    """Whether an Ademico refusal means the orgnr is already registered in SML/SMP.

    Ademico V2 reports an ELMA/SML conflict on ``PUT …/peppol-registrations/{id}``
    (and legal-entity creation with ``peppolRegistration: true``) under
    ``LEGAL_ENTITY_ERROR`` (the same broad code it uses for payload validation
    errors such as a missing ``registrationDate``), with a message like
    ``"Legal entity [0192:…] is already registered in the Peppol network(SML)"``
    (observed in production 2026-12-06). Match that specific SML/SMP conflict
    alongside ``PARTICIPANT_ERROR`` so genuine payload bugs still log at ERROR
    and reach ``/drift/``.
    """
    if code == "PARTICIPANT_ERROR":
        return True
    if code != "LEGAL_ENTITY_ERROR":
        return False
    for problem in problems:
        lower = problem.casefold()
        if "already registered" in lower and (
            "peppol network" in lower or "sml" in lower or "smp" in lower
        ):
            return True
    return False


def _safe_problem_summary(problems: list[str], *, limit: int = 400) -> str:
    """Compact one-line summary of Ademico error findings for the local journal.

    Never persisted to ``server_error`` (which keeps only the static log
    template), and capped so an upstream validation report never floods the
    journal. Credentials and raw request bodies never enter ``problems``.
    """
    cleaned = [" ".join(item.split()) for item in problems if item and item.strip()]
    if not cleaned:
        return "-"
    joined = "; ".join(cleaned)
    return joined if len(joined) <= limit else f"{joined[: limit - 1]}…"


def _safe_response_hint(response: httpx.Response, body: object, problems: list[str]) -> str:
    """Diagnostic summary of an Ademico error response without secrets or raw bodies."""
    if problems:
        return _safe_problem_summary(problems)
    if isinstance(body, dict) and body:
        keys = ",".join(sorted(str(key) for key in body)[:20])
        return f"keys={keys}"
    content_type = (response.headers.get("content-type") or "unknown").split(";", 1)[0].strip()
    return f"content_type={content_type} bytes={len(response.content)}"


_MAX_JSON_RESPONSE_BYTES = 10 * 1024 * 1024
_MAX_ERROR_BODY_BYTES = 1024 * 1024


async def _raw_request(
    method: str,
    path: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, str | int] | None = None,
    files: dict[str, tuple[str, bytes, str]] | None = None,
    accept: str = "application/json",
    timeout: httpx.Timeout = _HTTP_TIMEOUT,
    allow_not_found: bool = True,
    max_bytes: int | None = None,
) -> httpx.Response:
    auth_cfg = _auth_config()
    if auth_cfg is None:
        raise AdemicoNotConfiguredError("e-faktura er ikke satt opp i denne installasjonen")
    url = f"{api_base_url(auth_cfg)}{path}"
    query: dict[str, str | int] = dict(params or {})
    # V2 requires the environment token in X-ADEMICO-ENVIRONMENT-TOKEN and
    # rejects requests that carry accessToken in the URL query string.
    base_headers = {"Accept": accept, ENVIRONMENT_TOKEN_HEADER: auth_cfg.token}
    is_ubl_submission = method == "POST" and path.endswith("/ubl-submissions")
    max_attempts = 2 if method == "GET" else 1
    refreshed_token = False
    next_bearer: str | None = None
    transient_error: str | None = None
    response: httpx.Response | None = None
    attempt = 0
    while attempt < max_attempts:
        headers = dict(base_headers)
        request_auth: httpx.BasicAuth | None = None
        bearer_token: str | None = None
        if isinstance(auth_cfg, _OAuth2Credentials):
            bearer_token = (
                next_bearer if next_bearer is not None else await _get_oauth2_token(auth_cfg)
            )
            next_bearer = None
            headers["Authorization"] = f"Bearer {bearer_token}"
        else:
            request_auth = httpx.BasicAuth(auth_cfg.user, auth_cfg.password)

        effective_max_bytes = max_bytes if max_bytes is not None else _MAX_JSON_RESPONSE_BYTES
        try:
            async with _pkg_client(timeout) as client:
                response = await send_bounded_request(
                    client,
                    method,
                    url,
                    max_bytes=effective_max_bytes,
                    max_error_bytes=_MAX_ERROR_BODY_BYTES,
                    json=json,
                    params=query,
                    files=files,
                    headers=headers,
                    auth=request_auth,
                )
        except ResponseTooLargeError as error:
            logger.error(
                "Ademico %s %s returned oversized response body (>%d bytes)",
                method,
                path,
                error.max_bytes,
            )
            if is_ubl_submission and 200 <= error.status_code < 300:
                raise SendUncertainError(
                    "tilgangspunktet ga et uventet svarformat etter opplasting", logged=True
                ) from error
            raise AdemicoUnavailableError(
                "EHF-filen fra tilgangspunktet er for stor"
                if max_bytes is not None
                else "uventet svar fra tilgangspunktet",
                logged=True,
            ) from error
        except (httpx.ConnectTimeout, httpx.ConnectError) as error:
            attempt += 1
            if attempt < max_attempts:
                transient_error = type(error).__name__
                logger.warning(
                    "Ademico %s %s hit transient %s (attempt %d/%d), retrying",
                    method,
                    path,
                    transient_error,
                    attempt,
                    max_attempts,
                )
                retry_delay = _pkg_get_retry_delay()
                if retry_delay > 0:
                    await asyncio.sleep(retry_delay)
                continue
            logger.error(
                "Ademico could not be reached on %s %s: %s",
                method,
                path,
                type(error).__name__,
                exc_info=error,
            )
            raise AdemicoUnavailableError(
                "fikk ikke kontakt med tilgangspunktet", logged=True
            ) from error
        except httpx.RemoteProtocolError as error:
            if is_ubl_submission:
                logger.error(
                    "Ademico send outcome uncertain on %s %s: %s",
                    method,
                    path,
                    type(error).__name__,
                    exc_info=error,
                )
                raise SendUncertainError(
                    "forbindelsen til tilgangspunktet ble brutt etter opplasting", logged=True
                ) from error
            attempt += 1
            if attempt < max_attempts:
                transient_error = type(error).__name__
                logger.warning(
                    "Ademico %s %s hit transient %s (attempt %d/%d), retrying",
                    method,
                    path,
                    transient_error,
                    attempt,
                    max_attempts,
                )
                retry_delay = _pkg_get_retry_delay()
                if retry_delay > 0:
                    await asyncio.sleep(retry_delay)
                continue
            logger.error(
                "Ademico could not be reached on %s %s: %s",
                method,
                path,
                type(error).__name__,
                exc_info=error,
            )
            raise AdemicoUnavailableError(
                "fikk ikke kontakt med tilgangspunktet", logged=True
            ) from error
        except httpx.TimeoutException as error:
            if is_ubl_submission:
                # The XML was on its way and no answer came: it may well have gone.
                # At ERROR so the operator's page and mail catch it (docs/operator.md).
                logger.error("Ademico did not answer a send in time", exc_info=error)
                raise SendUncertainError(
                    "tilgangspunktet svarte ikke i tide", logged=True
                ) from error
            logger.error(
                "Ademico could not be reached on %s %s: %s",
                method,
                path,
                type(error).__name__,
                exc_info=error,
            )
            raise AdemicoUnavailableError(
                "fikk ikke kontakt med tilgangspunktet", logged=True
            ) from error
        except httpx.HTTPError as error:
            if is_ubl_submission:
                logger.error(
                    "Ademico send outcome uncertain on %s %s: %s",
                    method,
                    path,
                    type(error).__name__,
                    exc_info=error,
                )
                raise SendUncertainError(
                    "tilgangspunktet ga et usikkert svar på sendingen", logged=True
                ) from error
            logger.error(
                "Ademico could not be reached on %s %s: %s",
                method,
                path,
                type(error).__name__,
                exc_info=error,
            )
            raise AdemicoUnavailableError(
                "fikk ikke kontakt med tilgangspunktet", logged=True
            ) from error

        # A cached OAuth2 JWT may be rejected early (revocation, key rotation,
        # clock skew). Because HTTP 401 happens at auth before any business
        # mutation executes, refresh the token once and retry, even for POST.
        if (
            response.status_code == httpx.codes.UNAUTHORIZED
            and isinstance(auth_cfg, _OAuth2Credentials)
            and bearer_token is not None
            and not refreshed_token
        ):
            refreshed_token = True
            logger.warning(
                "Ademico answered HTTP 401 on %s %s; refreshing OAuth2 token and retrying once",
                method,
                path,
            )
            next_bearer = await _get_oauth2_token(auth_cfg, invalidated_token=bearer_token)
            continue

        # Fixed collection/settings routes never return 404 when empty (they
        # return 200 with an empty list), so a 404 there (like 502/503/504)
        # happens when Ademico's Domibus servlet is mid-reload (seen in prod
        # 2026-11-29 on GET …/notifications). Retry once on idempotent GETs.
        retryable_status = response.status_code in _TRANSIENT_GET_STATUSES or (
            not allow_not_found and response.status_code == httpx.codes.NOT_FOUND
        )
        attempt += 1
        if method == "GET" and retryable_status and attempt < max_attempts:
            transient_error = f"HTTP {response.status_code}"
            logger.warning(
                "Ademico %s %s answered transient %s (attempt %d/%d), retrying",
                method,
                path,
                transient_error,
                attempt,
                max_attempts,
            )
            retry_delay = _pkg_get_retry_delay()
            if retry_delay > 0:
                await asyncio.sleep(retry_delay)
            continue
        if transient_error is not None and 200 <= response.status_code < 300:
            logger.info(
                "Ademico GET %s recovered on retry after transient %s",
                path,
                transient_error,
            )
        break
    if response is None:
        raise AdemicoUnavailableError("fikk ikke kontakt med tilgangspunktet", logged=True)

    if response.status_code == httpx.codes.UNAUTHORIZED:
        # Ours to fix, not the user's: wrong or revoked deployment credentials.
        try:
            unauth_body: object = response.json()
        except (ValueError, RecursionError):
            unauth_body = None
        unauth_code, unauth_problems = _error_details(unauth_body)
        logger.error(
            "Ademico refused the deployment's credentials on %s %s (code=%s, details=%s)",
            method,
            path,
            unauth_code or "unknown",
            _safe_response_hint(response, unauth_body, unauth_problems),
        )
        raise AdemicoUnavailableError(
            "tilgangspunktet godtok ikke nøkkelen til Myntos", logged=True
        )
    if response.status_code == httpx.codes.NOT_FOUND and allow_not_found:
        raise AdemicoNotFoundError("tilgangspunktet kjenner ikke denne")

    if not (200 <= response.status_code < 300):
        try:
            body: object = response.json()
        except (ValueError, RecursionError):
            body = None
        code, problems = _error_details(body)
        hint = _safe_response_hint(response, body, problems)
        if code in ("PARTICIPANT_LOOKUP_ERROR", "PARTICIPANT_NOT_REGISTERED_IN_SML"):
            logger.warning(
                "Ademico reported recipient unreachable on %s %s (HTTP %d, code=%s): %s",
                method,
                path,
                response.status_code,
                code,
                hint,
            )
            raise RecipientUnreachableError("kunden kan ikke nås over Peppol", problems)
        if _is_participant_conflict(code, problems):
            logger.warning(
                "Ademico reported participant conflict on %s %s (HTTP %d, code=%s): %s",
                method,
                path,
                response.status_code,
                code or "unknown",
                hint,
            )
            raise ParticipantConflictError("tilgangspunktet avviste registreringen", problems)
        if response.status_code == httpx.codes.BAD_REQUEST:
            logger.error(
                "Ademico refused %s %s with HTTP %d code=%s (%d problems): %s",
                method,
                path,
                response.status_code,
                code or "unknown",
                len(problems),
                hint,
            )
            raise AdemicoRefusedError(
                "tilgangspunktet avviste forespørselen", problems, error_code=code, logged=True
            )
        if is_ubl_submission and response.status_code in _TRANSIENT_GET_STATUSES:
            logger.error(
                "Ademico answered UBL submission %s %s with uncertain HTTP %d code=%s "
                "(%d problems): %s",
                method,
                path,
                response.status_code,
                code or "unknown",
                len(problems),
                hint,
            )
            raise SendUncertainError(
                "tilgangspunktet svarte med en midlertidig feil etter opplasting", logged=True
            )
        logger.error(
            "Ademico answered %s %s with HTTP %d code=%s (%d problems): %s",
            method,
            path,
            response.status_code,
            code or "unknown",
            len(problems),
            hint,
        )
        raise AdemicoUnavailableError("uventet svar fra tilgangspunktet", logged=True)
    return response


async def _json_request(
    method: str,
    path: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, str | int] | None = None,
    files: dict[str, tuple[str, bytes, str]] | None = None,
    timeout: httpx.Timeout = _HTTP_TIMEOUT,
    allow_not_found: bool = True,
) -> dict[str, Any]:
    response = await _raw_request(
        method,
        path,
        json=json,
        params=params,
        files=files,
        timeout=timeout,
        allow_not_found=allow_not_found,
    )
    is_ubl_submission = method == "POST" and path.endswith("/ubl-submissions")
    if not (200 <= response.status_code < 300):
        logger.error(
            "Ademico returned non-2xx HTTP %d for %s %s", response.status_code, method, path
        )
        raise AdemicoUnavailableError("uventet svar fra tilgangspunktet", logged=True)
    if not response.content:
        return {}
    try:
        body: object = response.json()
    except (ValueError, RecursionError) as error:
        logger.error("Ademico returned unreadable JSON for %s %s", method, path, exc_info=error)
        if is_ubl_submission:
            raise SendUncertainError(
                "tilgangspunktet ga et uleselig svar etter opplasting", logged=True
            ) from error
        raise AdemicoUnavailableError(
            "uventet svarformat fra tilgangspunktet", logged=True
        ) from error
    if not isinstance(body, dict):
        logger.error(
            "Ademico returned unexpected JSON shape (%s) for %s %s",
            type(body).__name__,
            method,
            path,
        )
        if is_ubl_submission:
            raise SendUncertainError(
                "tilgangspunktet ga et uventet svarformat etter opplasting", logged=True
            )
        raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
    return body
