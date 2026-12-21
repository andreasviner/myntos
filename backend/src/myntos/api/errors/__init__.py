"""Mapping raised errors to HTTP responses.

The domain raises meaning ("this invitation is expired", "that year is
closed"); the status code is a transport detail decided here. One handler and
one table beats a try/except ladder in every endpoint, and it makes the whole
policy readable at once, including the deliberate choices, like every
credential failure being 401 with the same body so the response cannot be used
to enumerate accounts, and every "not yours" being 404 so ids cannot be probed.

Integration failures ride along in the same table. They are not domain errors
(an unreachable external register says nothing about our books), but they reach a
client the same way, and splitting them into a second mechanism would only mean
two places to look up how an error is rendered.

Response shape is ``{"detail": ..., "code": ...}``: ``detail`` is Norwegian
prose the frontend can show, ``code`` is the stable machine-readable name a
client should branch on.
"""

from __future__ import annotations

from myntos.api._error_middleware import (
    OuterErrorLoggingMiddleware as OuterErrorLoggingMiddleware,
)
from myntos.api._error_middleware import (
    UnhandledErrorMiddleware as UnhandledErrorMiddleware,
)
from myntos.api._error_middleware import (
    _route_template_from_scope as _route_template_from_scope,
)
from myntos.api._error_middleware import (
    _safe_log_path as _safe_log_path,
)

from .handlers import (
    _EXTERNAL_AGENT_AUTH_PATHS,
    _UNEXPECTED_ON_READ_ERRORS,
    _is_external_api_key_request,
    _localize_validation_issue,
    _logger,
    _route_template,
    _sanitized_validation_error,
    _validation_summary,
    approval_held_handler,
    domain_error_handler,
    http_error_handler,
    idempotency_replayed_handler,
    validation_error_handler,
)
from .registry import (
    _CAMEL_BOUNDARY,
    _HANDLED_ERROR_BASES,
    _STATUS_BY_ERROR,
    error_catalog,
    error_code,
    handled_error_bases,
    is_handled_error,
    localized_error_detail,
    register_plugin_errors,
    status_for,
)

__all__ = [
    "_CAMEL_BOUNDARY",
    "_EXTERNAL_AGENT_AUTH_PATHS",
    "_HANDLED_ERROR_BASES",
    "_STATUS_BY_ERROR",
    "_UNEXPECTED_ON_READ_ERRORS",
    "OuterErrorLoggingMiddleware",
    "UnhandledErrorMiddleware",
    "_is_external_api_key_request",
    "_localize_validation_issue",
    "_logger",
    "_route_template",
    "_route_template_from_scope",
    "_safe_log_path",
    "_sanitized_validation_error",
    "_validation_summary",
    "approval_held_handler",
    "domain_error_handler",
    "error_catalog",
    "error_code",
    "handled_error_bases",
    "http_error_handler",
    "idempotency_replayed_handler",
    "is_handled_error",
    "localized_error_detail",
    "register_plugin_errors",
    "status_for",
    "validation_error_handler",
]
