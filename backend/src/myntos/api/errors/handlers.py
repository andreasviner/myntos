"""FastAPI exception handlers for domain, validation, HTTP, approval, and idempotency errors."""

from __future__ import annotations

import logging

from fastapi import Request, Response, status
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from myntos import ext
from myntos.auth.agent_keys import is_agent_credential
from myntos.auth.approvals import REPLAY_SCOPE, ApprovalHeld
from myntos.auth.idempotency import IDEMPOTENCY_REPLAYED_HEADER, IdempotencyReplayedError
from myntos.auth.integration_keys import is_integration_key
from myntos.auth.oidc.client import ProviderMisconfiguredError, ProviderNotConfiguredError
from myntos.core.clock import as_utc
from myntos.core.config import get_settings
from myntos.core.error_messages_en import translate_http_detail
from myntos.core.i18n import current_language
from myntos.domain.altinn.errors import SystemUserRateLimitedError
from myntos.domain.bank.errors import OpenBankingRateLimitedError
from myntos.domain.feedback.errors import FeedbackBusyError, FeedbackInboxFullError
from myntos.domain.identity.errors import (
    AccountMailRateLimitedError,
    AgentRateLimitedError,
    AuthRateLimitedError,
    InvitationRateLimitedError,
)
from myntos.domain.ledger.errors import (
    CashFlowTypeNotAllowedError,
    InactiveAccountError,
    TaxCodeNotAllowedError,
    UnknownCashFlowTypeError,
    UnknownTaxCodeError,
)
from myntos.domain.ledger.posting import PostingError
from myntos.domain.mottak.errors import InboundEmailRateLimitedError
from myntos.domain.notifications.errors import PushDeviceRateLimitedError
from myntos.domain.server_errors.recorder import ROUTE_ATTRIBUTE

from .registry import error_code, is_handled_error, localized_error_detail, status_for

# Keep logger name pinned to ``myntos.api.errors`` to match error log handlers and tests.
_logger = logging.getLogger("myntos.api.errors")


def _route_template(request: Request) -> str | None:
    """``"PUT /api/v1/companies/{company_id}/peppol/mottak"``, never carrying ids."""
    route = getattr(request.scope.get("route"), "path", None)
    return f"{request.method} {route}" if isinstance(route, str) and route else None


def _validation_summary(exc: RequestValidationError) -> str:
    """Location and Pydantic error type only, never the rejected input values."""
    parts: list[str] = []
    for item in exc.errors()[:5]:
        loc = ".".join(str(segment) for segment in item.get("loc", ())) or "request"
        kind = str(item.get("type") or "invalid")
        parts.append(f"{loc}:{kind}")
    return ", ".join(parts) or "invalid"


async def http_error_handler(request: Request, exc: Exception) -> Response:
    """Log every FastAPI/Starlette HTTPException so 5xx gateway errors never vanish.

    Routes that raise ``HTTPException(502/503)`` directly (for instance Altinn,
    Skatteetaten, or OIDC startup) bypass :func:`domain_error_handler`. Logging
    5xx at ERROR with the route template ensures they reach both the journal
    and ``/drift/`` without carrying user data or request IDs; 4xx refusals log
    at WARNING in the journal only.
    """
    if not isinstance(exc, StarletteHTTPException):  # pragma: no cover - registered for this type
        raise exc
    route = _route_template(request)
    if exc.status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR:
        if (
            exc.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
            and isinstance(exc.__cause__, ProviderNotConfiguredError)
            and not isinstance(exc.__cause__, ProviderMisconfiguredError)
        ):
            # Optional OIDC providers (e.g. BankID) that a deployment has
            # intentionally left unconfigured are omitted from /auth/providers,
            # so crawler/bot probes of /auth/{provider}/callback or /start log
            # at WARNING only and never inject /drift/ rows or arm the alert
            # quiet window. Broken/unreadable keys raise ProviderMisconfiguredError
            # and still log at ERROR below.
            _logger.warning(
                "HTTP %d unavailable (provider_not_configured) on %s",
                exc.status_code,
                route or f"{request.method} <unmatched>",
            )
        else:
            _logger.error(
                "HTTP %d error on %s",
                exc.status_code,
                route or f"{request.method} <unmatched>",
                exc_info=exc,
                extra={ROUTE_ATTRIBUTE: route},
            )
    elif exc.status_code >= status.HTTP_400_BAD_REQUEST:
        _logger.warning(
            "HTTP %d refusal on %s",
            exc.status_code,
            route or f"{request.method} <unmatched>",
        )
    lang = current_language()
    if lang == "en" and isinstance(exc.detail, str):
        translated = translate_http_detail(exc.detail, language=lang)
        if translated != exc.detail:
            exc = StarletteHTTPException(
                status_code=exc.status_code,
                detail=str(translated),
                headers=exc.headers,
            )
    return await http_exception_handler(request, exc)


def _sanitized_validation_error(exc: RequestValidationError) -> RequestValidationError:
    """Strip all request input values and error messages before logging.

    Python's logging formatter calls ``str(exc)`` when rendering ``exc_info``,
    and FastAPI's ``RequestValidationError`` embeds raw ``'input'`` values
    (passwords, national IDs, API keys, feedback text). Passing a stripped copy
    keeps ``fastapi.exceptions.RequestValidationError`` as the recorded type
    without ever writing request payloads to the journal.
    """
    stripped = [
        {
            "loc": item.get("loc", ()),
            "type": str(item.get("type") or "invalid"),
        }
        for item in exc.errors()[:10]
    ]
    return RequestValidationError(errors=stripped)


def _localize_validation_issue(item: dict[str, object], *, language: str) -> dict[str, object]:
    """Localize one FastAPI/Pydantic 422 issue ``msg`` while preserving ``loc`` and ``type``."""
    raw_msg = item.get("msg")
    if not isinstance(raw_msg, str):
        return item
    issue_type = str(item.get("type") or "")
    raw_ctx = item.get("ctx")
    ctx: dict[str, object] = raw_ctx if isinstance(raw_ctx, dict) else {}

    # Strip Pydantic's noisy "Value error, " prefix on custom validator messages.
    if issue_type == "value_error" and raw_msg.startswith("Value error, "):
        stripped = raw_msg.removeprefix("Value error, ").strip()
        if language == "en":
            translated = translate_http_detail(stripped, language="en")
            return {**item, "msg": str(translated)}
        if stripped.startswith("value is not a valid email address"):
            return {**item, "msg": "Skriv inn en gyldig e-postadresse."}
        return {**item, "msg": stripped}

    if language == "en":
        if issue_type == "value_error":
            translated = translate_http_detail(raw_msg, language="en")
            if translated != raw_msg:
                return {**item, "msg": str(translated)}
        return item

    # Norwegian Bokmål translations for Pydantic's built-in English validation types.
    nb_msg: str | None = None
    if issue_type == "missing":
        nb_msg = "Feltet må fylles ut."
    elif issue_type == "string_too_short" and "min_length" in ctx:
        nb_msg = f"Må være minst {ctx['min_length']} tegn."
    elif issue_type == "string_too_long" and "max_length" in ctx:
        nb_msg = f"Kan være høyst {ctx['max_length']} tegn."
    elif issue_type == "string_pattern_mismatch":
        nb_msg = "Ugyldig format."
    elif issue_type == "greater_than" and "gt" in ctx:
        nb_msg = f"Må være større enn {ctx['gt']}."
    elif issue_type == "greater_than_equal" and "ge" in ctx:
        nb_msg = f"Må være minst {ctx['ge']}."
    elif issue_type == "less_than" and "lt" in ctx:
        nb_msg = f"Må være mindre enn {ctx['lt']}."
    elif issue_type == "less_than_equal" and "le" in ctx:
        nb_msg = f"Kan være høyst {ctx['le']}."
    elif issue_type in {"int_parsing", "int_type"}:
        nb_msg = "Må være et heltall."
    elif issue_type in {"decimal_parsing", "decimal_type", "float_parsing", "float_type"}:
        nb_msg = "Må være et gyldig tall."
    elif issue_type in {"date_parsing", "date_from_datetime_parsing", "date_type"}:
        nb_msg = "Oppgi en gyldig dato."
    elif issue_type in {"datetime_parsing", "datetime_from_date_parsing", "datetime_type"}:
        nb_msg = "Oppgi en gyldig dato og klokkeslett."
    elif issue_type in {"bool_parsing", "bool_type"}:
        nb_msg = "Ugyldig verdi."
    elif issue_type == "json_invalid":
        nb_msg = "Ugyldig JSON-format i forespørselen."
    elif issue_type in {"literal_error", "enum"}:
        nb_msg = "Ugyldig valg."
    elif issue_type in {"list_type", "dict_type", "model_type"}:
        nb_msg = "Ugyldig datastruktur i forespørselen."
    elif raw_msg.startswith("value is not a valid email address"):
        nb_msg = "Skriv inn en gyldig e-postadresse."
    elif raw_msg == "path parameter must be a canonical unsigned integer":
        nb_msg = "Ugyldig ID i adressen."

    if nb_msg is not None:
        return {**item, "msg": nb_msg}
    return item


# Unauthenticated endpoints used exclusively by external API agents/integrations
# to exchange or revoke keys (never called by first-party web/mobile apps).
_EXTERNAL_AGENT_AUTH_PATHS = frozenset({"/agent/token", "/agent/revoke"})


def _is_external_api_key_request(request: Request) -> bool:
    """Whether a 422 came from an external agent or server integration key caller.

    First-party web frontends authenticate with session cookies, mobile apps
    use unprefixed session bearer tokens, and ``/drift/`` uses ``myntos_op_``;
    none of them ever send ``myntos_at_``/``myntos_ik_``/``myntos_ck_``/
    ``myntos_rt_`` credentials or call ``/agent/token``/``/agent/revoke``.
    External AI agents and third-party integrations are outside our control and
    routinely self-correct from a 422 payload error on their next call, so
    their 422 validation refusals belong at WARNING in the journal rather than
    as ERROR alerts on ``/drift/``. Held-approval replays (``REPLAY_SCOPE``)
    stay at ERROR so schema drift between hold and approval never goes unseen.
    """
    if REPLAY_SCOPE in request.scope:
        return False
    raw_path = getattr(request.scope.get("route"), "path", None)
    if isinstance(raw_path, str) and raw_path.removeprefix("/api/v1") in _EXTERNAL_AGENT_AUTH_PATHS:
        return True
    header = request.headers.get("authorization")
    if not header:
        return False
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer":
        return False
    token = value.strip()
    return is_agent_credential(token) or is_integration_key(token)


async def validation_error_handler(request: Request, exc: Exception) -> Response:
    """Log FastAPI 422 request validation errors before returning the standard 422 JSON.

    A Pydantic/FastAPI 422 from our own web/mobile clients or approval replays
    usually indicates a frontend-to-backend contract mismatch (such as a
    missing Content-Type header or renamed field), so it logs at ERROR with the
    route template to reach ``/drift/`` without ever keeping request input
    values. External agent/integration key 422 payload mistakes log at WARNING
    in the journal only.
    """
    if not isinstance(exc, RequestValidationError):  # pragma: no cover - registered for this type
        raise exc
    route = _route_template(request)
    if _is_external_api_key_request(request):
        _logger.warning(
            "API key request validation failed on %s (%s)",
            route or f"{request.method} <unmatched>",
            _validation_summary(exc),
        )
    else:
        _logger.error(
            "request validation failed on %s (%s)",
            route or f"{request.method} <unmatched>",
            _validation_summary(exc),
            exc_info=_sanitized_validation_error(exc),
            extra={ROUTE_ATTRIBUTE: route},
        )
    lang = current_language()
    localized_errors = [
        _localize_validation_issue(dict(item), language=lang) if isinstance(item, dict) else item
        for item in exc.errors()
    ]
    try:
        return await request_validation_exception_handler(
            request, RequestValidationError(errors=localized_errors)
        )
    except (RecursionError, TypeError, ValueError, UnicodeDecodeError):
        # Deeply nested JSON (RecursionError), non-finite JSON floats such as
        # NaN/Infinity (ValueError from json.dumps(allow_nan=False)), unserializable
        # context/input objects (TypeError), or raw non-UTF-8 bytes in ``input``
        # (UnicodeDecodeError from jsonable_encoder) must still return a clean 422
        # rather than crashing with HTTP 500.
        stripped_errors = [
            {k: v for k, v in item.items() if k != "input"} if isinstance(item, dict) else item
            for item in localized_errors
        ]
        try:
            return await request_validation_exception_handler(
                request, RequestValidationError(errors=stripped_errors)
            )
        except (RecursionError, TypeError, ValueError, UnicodeDecodeError):
            minimal_errors = []
            for item in localized_errors:
                if isinstance(item, dict):
                    raw_loc = item.get("loc", ())
                    safe_loc = (
                        tuple(seg if isinstance(seg, (str, int)) else str(seg) for seg in raw_loc)
                        if isinstance(raw_loc, (list, tuple))
                        else ()
                    )
                    minimal_errors.append(
                        {
                            "loc": safe_loc,
                            "msg": str(item.get("msg") or "Invalid input"),
                            "type": str(item.get("type") or "value_error"),
                        }
                    )
                else:
                    minimal_errors.append(
                        {"loc": (), "msg": "Invalid input", "type": "value_error"}
                    )
            return await request_validation_exception_handler(
                request, RequestValidationError(errors=minimal_errors)
            )


# Handled 4xx write/posting refusals that should never escape a read-only
# (GET/HEAD) route: if one does (for example ``GET /manuelt-bilag`` or
# ``GET /likviditet`` crashing with ``TaxRateNotFoundError`` on a company's own
# stored rows), the page cannot load at all and it is an internal bug or data
# corruption rather than a user-input validation refusal. Log at ERROR so it
# reaches ``/drift/`` with zero customer data.
_UNEXPECTED_ON_READ_ERRORS: tuple[type[Exception], ...] = (
    PostingError,
    UnknownTaxCodeError,
    UnknownCashFlowTypeError,
    CashFlowTypeNotAllowedError,
    TaxCodeNotAllowedError,
    InactiveAccountError,
)


async def domain_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Render a handled error as JSON and log it so no failure goes unseen."""
    if not is_handled_error(exc):  # pragma: no cover - registered per type
        raise exc
    status_code = status_for(exc)
    code = error_code(type(exc))
    route = _route_template(request)
    if status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR:
        # 502/503 integration and infrastructure failures (Ademico, Skatteetaten,
        # Brreg, mail, unconfigured services) belong on /drift/ as well as in the
        # journal. Template and route carry no user data.
        _logger.error(
            "handled %d error (%s) on %s",
            status_code,
            code,
            route or f"{request.method} <unmatched>",
            exc_info=exc,
            extra={ROUTE_ATTRIBUTE: route},
        )
    elif request.method in {"GET", "HEAD"} and isinstance(exc, _UNEXPECTED_ON_READ_ERRORS):
        _logger.error(
            "unexpected %d error (%s) on read route %s",
            status_code,
            code,
            route or f"{request.method} <unmatched>",
            exc_info=exc,
            extra={ROUTE_ATTRIBUTE: route},
        )
    else:
        # 4xx refusals are logged to the journal by status, error code and route
        # template only (never paths carrying ids or feedback references).
        _logger.warning(
            "handled %d refusal (%s) on %s",
            status_code,
            code,
            route or f"{request.method} <unmatched>",
        )
    detail = (
        str(exc) if getattr(exc, "localized", False) else localized_error_detail(code, str(exc))
    )
    response = JSONResponse(
        status_code=status_code,
        content={"detail": detail, "code": code},
    )
    if status_code == status.HTTP_401_UNAUTHORIZED:
        # RFC 9110: a 401 must say how to authenticate. "Bearer" is the machine
        # answer; browsers get a cookie and the frontend's login form.
        response.headers["WWW-Authenticate"] = "Bearer"
    if isinstance(exc, AgentRateLimitedError):
        # The per-key limit counts a rolling minute. Prefer the exact reset
        # seconds computed by check_rate_limit when available, else 60.
        rate_limit = getattr(request.state, "rate_limit", None)
        retry_after = getattr(rate_limit, "reset_seconds", 60)
        response.headers["Retry-After"] = str(max(1, int(retry_after)))
    elif isinstance(exc, PushDeviceRateLimitedError):
        # Short rolling-minute throttle so looping mobile clients shed load
        # without exhausting the DB pool while legitimate retries recover fast.
        response.headers["Retry-After"] = str(max(1, int(exc.retry_after)))
    elif isinstance(exc, FeedbackInboxFullError):
        # Until the operator has read some, which is days rather than minutes.
        response.headers["Retry-After"] = str(24 * 60 * 60)
    elif isinstance(
        exc,
        (
            FeedbackBusyError,
            InboundEmailRateLimitedError,
            AccountMailRateLimitedError,
            AuthRateLimitedError,
            InvitationRateLimitedError,
            OpenBankingRateLimitedError,
            SystemUserRateLimitedError,
        ),
    ):
        # Rolling-window throttle; callers can retry after the cooldown/hour window.
        response.headers["Retry-After"] = str(60 * 60)
    return response


async def approval_held_handler(request: Request, exc: Exception) -> JSONResponse:
    """Answer a request that was stored to wait for its key's person: 202 and where to look.

    Not an error, but raised like one, because the gate that stores it is a
    dependency and cannot answer any other way (myntos.auth.approvals). The
    ``code`` is what an agent branches on, as on a refusal, and ``Location``
    is the route that says how it went, as RFC 9110 suggests for a 202.
    """
    if not isinstance(exc, ApprovalHeld):  # pragma: no cover - registered for this type
        raise exc
    base = get_settings().frontend_base_url.rstrip("/")
    brand_name = ext.brand().name
    location = f"/api/v1/companies/{exc.company_id}/godkjenninger/{exc.approval_id}"
    lang = current_language()
    detail = (
        "This has not been executed yet. It is waiting for approval under Approvals in "
        f"{brand_name}. Do not resend; poll the URL in Location for status."
        if lang == "en"
        else (
            "Dette er ikke gjort ennå. Det venter på at personen godkjenner det under "
            f"Godkjenning i {brand_name}. Ikke send det på nytt; spør etter status på adressen i "
            "Location."
        )
    )
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        headers={"Location": location},
        content={
            "code": "approval_pending",
            "detail": detail,
            "approval_id": exc.approval_id,
            "status": "pending",
            "expires_at": as_utc(exc.expires_at).isoformat(),
            "url": f"{base}/godkjenning/#godkjenning-{exc.approval_id}",
        },
    )


async def idempotency_replayed_handler(request: Request, exc: Exception) -> Response:
    """Replay a previously completed 2xx response for a matching ``Idempotency-Key``."""
    if not isinstance(exc, IdempotencyReplayedError):  # pragma: no cover - registered for this type
        raise exc
    del request
    headers: dict[str, str] = {IDEMPOTENCY_REPLAYED_HEADER: "true"}
    if exc.location:
        headers["Location"] = exc.location
    return Response(
        content=exc.body,
        status_code=exc.status_code,
        media_type=exc.content_type,
        headers=headers,
    )
