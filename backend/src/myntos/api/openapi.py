"""OpenAPI 3.1 schema craftsmanship: operationIds, tags, security schemes, and errors.

``/api/v1/openapi.json`` is the contract developers, SDK generators, and AI agents
build against (docs/agents-and-api.md rule 11). FastAPI's defaults leave out
``securitySchemes``, top-level tag descriptions, standard error envelopes, and
``202 approval_pending`` responses, and generate 80-character ``operationId``
strings that turn generated clients into noise.

This module enriches the generated schema in one place without duplicating
annotations across 545 routes:

- :func:`generate_operation_id` assigns short, deterministic, collision-free
  ``<tag>_<function>`` ids (ASCII-normalised for code generators).
- :data:`OPENAPI_TAGS` and :data:`OPENAPI_TAG_GROUPS` give every tag a concise
  English description (naming the bokmål domain word) and group the 56 tags into
  seven intuitive areas for explorers and docs.
- :func:`install_custom_openapi` adds ``components.securitySchemes``
  (``AgentBearer``, ``IntegrationKey``, ``SessionCookie``, ``OperatorBearer``),
  ``ErrorResponse``, ``ApprovalPendingResponse``, shared response headers
  (``X-Request-Id``, ``X-RateLimit-*``, ``Idempotency-Replayed``), and accurate
  per-operation ``security`` and standard error/approval responses derived
  directly from each route's ``x-myntos-*`` metadata.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute

from myntos.api.deps import (
    INTEGRATION_EXTENSION,
    KEY_MOTTAK_MAIL_EXTENSION,
    KEY_PREVIEW_EXTENSION,
    KEY_PSD2_EXTENSION,
    KEY_SCOPE_EXTENSION,
)
from myntos.api.openapi_tags import (
    OPENAPI_TAG_GROUPS as OPENAPI_TAG_GROUPS,
)
from myntos.api.openapi_tags import (
    OPENAPI_TAGS as OPENAPI_TAGS,
)
from myntos.auth.idempotency import is_forbidden_path

_HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete"})


def _ascii_slug(tag: str) -> str:
    return (
        tag.lower()
        .replace("ø", "o")
        .replace("æ", "ae")
        .replace("å", "a")
        .replace("-", "_")
        .replace(" ", "_")
    )


def generate_operation_id(route: APIRoute) -> str:
    """Short, deterministic, SDK-friendly operationId: ``<tag>_<handler>``.

    FastAPI's built-in generator appends the entire path template and HTTP method
    to every handler name, yielding 90-character method names in OpenAPI clients.
    Combining the primary tag slug and handler name stays readable and collision-free
    across the whole v1 surface (guarded by ``tests/test_api_dx.py``).
    """
    tag = _ascii_slug(str(route.tags[0])) if route.tags else "api"
    name = route.endpoint.__name__
    if name.startswith(f"{tag}_"):
        return name
    return f"{tag}_{name}"


_SECURITY_SCHEMES: dict[str, Any] = {
    "AgentBearer": {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "myntos_at_...",
        "description": (
            "Short-lived (15 min) access token for AI agents and developer programs. "
            "Exchange a one-time connection key (`myntos_ck_...`) or rotating refresh token "
            "(`myntos_rt_...`) at `POST /api/v1/agent/token`. Scoped to one company and "
            "governed by `x-myntos-key-scope` (`read`, `write`, `post`)."
        ),
    },
    "IntegrationKey": {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "myntos_ik_...",
        "description": (
            "Static, IP-bound server key created by a company owner under "
            "Organisasjon -> Integrasjoner. Calls operations carrying "
            "`x-myntos-integration: faktura` directly with no approval step."
        ),
    },
    "SessionCookie": {
        "type": "apiKey",
        "in": "cookie",
        "name": "myntos_session",
        "description": (
            "HttpOnly browser session cookie set by `POST /api/v1/auth/login` or OIDC callback. "
            "State-changing cookie requests require a trusted `Origin` header. Browser session "
            "tokens may also be sent as `Authorization: Bearer <session_token>`."
        ),
    },
    "OperatorBearer": {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "operator_key",
        "description": (
            "Deployment-level operator bearer secret (`OPERATOR_KEY_SHA256`) used exclusively "
            "for `/api/v1/drift/*` routes."
        ),
    },
}

_SHARED_SCHEMAS: dict[str, Any] = {
    "ErrorResponse": {
        "title": "ErrorResponse",
        "type": "object",
        "required": ["detail", "code"],
        "properties": {
            "detail": {
                "type": "string",
                "description": "Human-readable explanation in Norwegian bokmål.",
            },
            "code": {
                "type": "string",
                "description": (
                    "Stable machine-readable snake_case error code to branch on. "
                    "Full live catalog at `GET /api/v1/meta/errors`."
                ),
            },
            "request_id": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "Correlation ID mirroring `X-Request-Id` on unhandled 500 errors.",
            },
        },
        "example": {
            "detail": "finner ikke selskapet",
            "code": "company_not_found",
        },
    },
    "ApprovalPendingResponse": {
        "title": "ApprovalPendingResponse",
        "type": "object",
        "required": ["code", "detail", "approval_id", "status", "expires_at", "url"],
        "properties": {
            "code": {
                "type": "string",
                "enum": ["approval_pending"],
                "description": (
                    "Always `approval_pending` when a key request is held for human yes/no."
                ),
            },
            "detail": {"type": "string"},
            "approval_id": {
                "type": "integer",
                "description": (
                    "Poll `GET /api/v1/companies/{company_id}/godkjenninger/{approval_id}`."
                ),
            },
            "status": {"type": "string", "enum": ["pending"]},
            "expires_at": {"type": "string", "format": "date-time"},
            "url": {
                "type": "string",
                "format": "uri",
                "description": "Direct Myntos web URL where the key's person approves or declines.",
            },
        },
        "example": {
            "code": "approval_pending",
            "detail": (
                "Dette er ikke gjort ennå. Det venter på at personen godkjenner det under "
                "Godkjenning i Myntos. Ikke send det på nytt; spør etter status på adressen i "
                "Location."
            ),
            "approval_id": 42,
            "status": "pending",
            "expires_at": "2026-12-13T12:00:00+00:00",
            "url": "https://myntos.no/godkjenning/#godkjenning-42",
        },
    },
}

_SHARED_HEADERS: dict[str, Any] = {
    "X-Request-Id": {
        "description": (
            "Unique request correlation ID (echoes a valid client-supplied "
            "`X-Request-Id` or generates `req_<hex>`)."
        ),
        "schema": {"type": "string"},
    },
    "X-RateLimit-Limit": {
        "description": (
            "Maximum requests per rolling minute for the API or integration key (default 120)."
        ),
        "schema": {"type": "integer"},
    },
    "X-RateLimit-Remaining": {
        "description": "Remaining requests in the current 60-second window for this key.",
        "schema": {"type": "integer"},
    },
    "X-RateLimit-Reset": {
        "description": "Seconds until the oldest request in the rolling window expires.",
        "schema": {"type": "integer"},
    },
    "Idempotency-Replayed": {
        "description": (
            "Set to `true` when this response was safely replayed from a previous request "
            "with the same `Idempotency-Key`."
        ),
        "schema": {"type": "string", "enum": ["true"]},
    },
}

_SHARED_PARAMETERS: dict[str, Any] = {
    "IdempotencyKey": {
        "name": "Idempotency-Key",
        "in": "header",
        "required": False,
        "description": (
            "Optional client-generated unique key (1-128 printable ASCII chars, e.g. a UUIDv4) "
            "making `POST`/`PUT`/`PATCH` retries safe for 24 hours. Identical retries replay "
            "the original 2xx response with `Idempotency-Replayed: true`; reusing a key with "
            "a different request body answers 409 `idempotency_conflict`."
        ),
        "schema": {"type": "string", "minLength": 1, "maxLength": 128},
    },
    "MyntosNote": {
        "name": "Myntos-Note",
        "in": "header",
        "required": False,
        "description": (
            "Optional one-sentence human-readable explanation shown on `/godkjenning/` when "
            "an agent key's request waits for approval."
        ),
        "schema": {"type": "string", "maxLength": 400},
    },
}

_PUBLIC_AUTH_PATHS = frozenset(
    {
        "/api/v1/auth/login",
        "/api/v1/auth/login/totp",
        "/api/v1/auth/register",
        "/api/v1/auth/providers",
        "/api/v1/auth/password/forgot",
        "/api/v1/auth/password/reset",
        "/api/v1/auth/email/release",
        "/api/v1/auth/email/verify",
        "/api/v1/auth/email-change/confirm",
        "/api/v1/auth/biometric/challenge",
        "/api/v1/auth/biometric/verify",
        "/api/v1/account/notifications/deadline-email/unsubscribe",
        "/api/v1/auth/invitations/lookup",
        "/api/v1/auth/invitations/accept",
        "/api/v1/auth/provider-signup",
        "/api/v1/auth/provider-signup/lookup",
        "/api/v1/auth/switch-to-email/confirm",
        "/api/v1/auth/{provider}/start",
        "/api/v1/auth/{provider}/callback",
        "/api/v1/auth/apple/callback",
        "/api/v1/auth/mobile/exchange",
        "/api/v1/auth/apple/native",
        "/api/v1/webhooks/inbound-email",
        "/api/v1/webhooks/mollie",
        "/api/v1/webhooks/ademico",
        "/api/v1/webhooks/ztl",
        "/api/v1/webhooks/koblinger/{public_id}",
        "/api/v1/frister/kalender/{token}.ics",
        "/api/v1/vis-dokument/{token}",
        "/api/v1/vis-dokument/{token}/pdf",
        "/api/v1/vis-dokument/{token}/vedlegg/{attachment_id}",
        "/api/v1/vis-dokument/{token}/svar",
        "/api/v1/auth/passkeys/login/begin",
        "/api/v1/auth/passkeys/login/finish",
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/api/v1/mcp",
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-authorization-server/api/v1/mcp",
        "/.well-known/openid-configuration",
        "/.well-known/openai-apps-challenge",
        "/authorize",
        "/api/v1/oauth/metadata",
        "/api/v1/oauth/register",
        "/api/v1/oauth/token",
        "/api/v1/klientfeil",
    }
)


def _error_response(
    description: str, *, extra_headers: dict[str, Any] | None = None
) -> dict[str, Any]:
    resp: dict[str, Any] = {
        "description": description,
        "content": {
            "application/json": {
                "schema": {"$ref": "#/components/schemas/ErrorResponse"},
            }
        },
    }
    if extra_headers:
        resp["headers"] = extra_headers
    return resp


def _operation_security(path: str, operation: dict[str, Any]) -> list[dict[str, list[str]]]:
    scope = operation.get(KEY_SCOPE_EXTENSION)
    if scope == "none" or path in _PUBLIC_AUTH_PATHS:
        return []
    if path.startswith("/api/v1/drift/"):
        return [{"OperatorBearer": []}]
    if path == "/api/v1/mcp":
        return [{"AgentBearer": []}]
    schemes: list[dict[str, list[str]]] = []
    if path != "/api/v1/agent/me":
        schemes.append({"SessionCookie": []})
    if scope in {"read", "write", "post"}:
        schemes.append({"AgentBearer": [str(scope)]})
    integration = operation.get(INTEGRATION_EXTENSION)
    if isinstance(integration, str):
        schemes.append({"IntegrationKey": [integration]})
    return schemes


def _is_multipart_only(operation: dict[str, Any]) -> bool:
    request_body = operation.get("requestBody")
    if not isinstance(request_body, dict):
        return False
    content = request_body.get("content")
    if not isinstance(content, dict) or not content:
        return False
    return all(
        isinstance(media_type, str) and media_type.strip().lower().startswith("multipart/")
        for media_type in content
    )


def _supports_idempotency(method: str, path: str, operation: dict[str, Any]) -> bool:
    if method not in {"post", "put", "patch"}:
        return False
    if operation.get(KEY_SCOPE_EXTENSION) == "none":
        return False
    if path in _PUBLIC_AUTH_PATHS:
        return False
    if _is_multipart_only(operation):
        return False
    # Single source of truth with ``myntos.auth.idempotency`` so endpoints that
    # mint one-time secrets, OAuth states, or accept multipart uploads are never
    # advertised as idempotent.
    return not is_forbidden_path(path)


def install_custom_openapi(app: FastAPI) -> None:
    """Attach the enriched OpenAPI 3.1 generator to ``app``."""

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema

        schema = get_openapi(
            title=app.title,
            version=app.version,
            openapi_version=app.openapi_version,
            description=app.description,
            routes=app.routes,
            tags=OPENAPI_TAGS,
            servers=app.servers,
        )

        from myntos import ext
        from myntos.core import brand as core_brand
        from myntos.core.config import get_settings

        settings = get_settings()
        brand = ext.brand()
        website = core_brand.public_website_url(settings)
        contact_email = core_brand.effective_contact_email(settings)
        contact_info: dict[str, str] = {
            "name": brand.legal_entity,
            "url": f"{website}/api/",
        }
        if contact_email:
            contact_info["email"] = contact_email
        info = schema.setdefault("info", {})
        info.setdefault("contact", contact_info)
        info.setdefault(
            "license",
            {
                "name": "Elastic License 2.0",
                "url": "https://www.elastic.co/licensing/elastic-license",
            },
        )
        info["x-myntos-developer-portal"] = f"{website}/api/"
        info["x-myntos-llms-txt"] = f"{website}/llms.txt"

        schema["x-tagGroups"] = OPENAPI_TAG_GROUPS

        schemes = {
            k: ({**v, "name": settings.session_cookie_name} if k == "SessionCookie" else dict(v))
            for k, v in _SECURITY_SCHEMES.items()
        }
        shared_schemas = {
            name: (
                {
                    **defn,
                    "example": {
                        **defn["example"],
                        "detail": (
                            "Dette er ikke gjort ennå. Det venter på at personen godkjenner det "
                            f"under Godkjenning i {brand.name}. Ikke send det på nytt; spør etter "
                            "status på adressen i Location."
                        ),
                        "url": f"{website}/godkjenning/#godkjenning-42",
                    },
                }
                if name == "ApprovalPendingResponse" and isinstance(defn.get("example"), dict)
                else defn
            )
            for name, defn in _SHARED_SCHEMAS.items()
        }
        components = schema.setdefault("components", {})
        components.setdefault("securitySchemes", {}).update(schemes)
        components.setdefault("schemas", {}).update(shared_schemas)
        components.setdefault("headers", {}).update(_SHARED_HEADERS)
        components.setdefault("parameters", {}).update(_SHARED_PARAMETERS)

        for path, item in schema.get("paths", {}).items():
            for method, operation in item.items():
                if method not in _HTTP_METHODS or not isinstance(operation, dict):
                    continue
                operation["security"] = _operation_security(path, operation)

                responses = operation.setdefault("responses", {})
                scope = operation.get(KEY_SCOPE_EXTENSION)
                is_public = scope == "none" or path in _PUBLIC_AUTH_PATHS
                is_preview = operation.get(KEY_PREVIEW_EXTENSION) is True
                is_psd2 = operation.get(KEY_PSD2_EXTENSION) is True
                is_mottak_mail = operation.get(KEY_MOTTAK_MAIL_EXTENSION) is True

                if (
                    (scope in {"write", "post"} and not is_preview) or is_psd2 or is_mottak_mail
                ) and "202" not in responses:
                    responses["202"] = {
                        "description": (
                            "Held for human approval on `/godkjenning/` (`approval_pending`). "
                            "Returned when an agent key may only ask for this scope, on PSD2 "
                            "bank-data routes until direct PSD2 access is enabled on the key, "
                            "on Mottatt email-read routes until direct Mottatt email reading is "
                            "enabled on the key, or always for `x-myntos-key-send` / "
                            "`x-myntos-always-approve` routes. Poll the URL in `Location`."
                        ),
                        "headers": {
                            "Location": {
                                "description": "API path to poll approval status.",
                                "schema": {"type": "string"},
                            }
                        },
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/ApprovalPendingResponse"},
                            }
                        },
                    }

                if not is_public:
                    responses.setdefault(
                        "401",
                        _error_response(
                            "Missing, expired, or invalid credentials (`invalid_agent_token`, "
                            "`not_an_access_token`, or unauthenticated)."
                        ),
                    )
                    responses.setdefault(
                        "403",
                        _error_response(
                            "Insufficient role permission, missing key scope (`missing_scope`), "
                            "or route closed to keys (`not_for_agent_keys`)."
                        ),
                    )
                if "{company_id}" in path:
                    responses.setdefault(
                        "404",
                        _error_response(
                            "Company or resource not found "
                            "(same 404 when belonging to another company)."
                        ),
                    )
                if scope in {"read", "write", "post"}:
                    responses.setdefault(
                        "429",
                        _error_response(
                            "Per-key rate limit exceeded (`agent_rate_limited`). "
                            "Wait `Retry-After` seconds.",
                            extra_headers={
                                "Retry-After": {
                                    "description": "Seconds to wait before retrying.",
                                    "schema": {"type": "integer"},
                                },
                                "X-RateLimit-Limit": {
                                    "$ref": "#/components/headers/X-RateLimit-Limit"
                                },
                                "X-RateLimit-Remaining": {
                                    "$ref": "#/components/headers/X-RateLimit-Remaining"
                                },
                                "X-RateLimit-Reset": {
                                    "$ref": "#/components/headers/X-RateLimit-Reset"
                                },
                            },
                        ),
                    )

                # Advertise optional Idempotency-Key & Myntos-Note headers where supported.
                supports_idemp = _supports_idempotency(method, path, operation)
                supports_note = (
                    (scope in {"write", "post"} and not is_preview) or is_psd2 or is_mottak_mail
                ) and not is_public
                if supports_idemp or supports_note:
                    params = operation.setdefault("parameters", [])
                    existing_names = {
                        p.get("name") for p in params if isinstance(p, dict) and "name" in p
                    }
                    if supports_idemp and "Idempotency-Key" not in existing_names:
                        params.append({"$ref": "#/components/parameters/IdempotencyKey"})
                    if supports_note and "Myntos-Note" not in existing_names:
                        params.append({"$ref": "#/components/parameters/MyntosNote"})

        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]
