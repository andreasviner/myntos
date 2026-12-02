"""Per-company custom AI backend endpoints (egen KI-backend).

Admin and owner only (``organization:manage``), and closed to every AI agent
and server integration key: configuring where a company's bilag texts and
accounting summaries are sent for inference is a human privacy and security
boundary, never one an API key may alter.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import CurrentCompany, CurrentUser, DbSession
from myntos.core.clock import as_utc
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ki import backend as ki_backend
from myntos.domain.ki.models import KiBackendProvider, KiCustomBackend
from myntos.integrations.loynd import Level

router = APIRouter(tags=["ki"])


def _default_transport() -> httpx.AsyncBaseTransport | None:
    return None


def get_ki_backend_transport() -> httpx.AsyncBaseTransport | None:
    """Return an optional custom HTTP transport for custom AI backend probe tests.

    Production returns ``None`` so ``httpx.AsyncClient`` uses its default
    transport and runs live DNS SSRF checks before every outbound call.
    """
    return _default_transport()


KiBackendTransport = Annotated[httpx.AsyncBaseTransport | None, Depends(get_ki_backend_transport)]


class KiCustomBackendResponse(BaseModel):
    company_id: int
    configured: bool = Field(
        description="Whether this company has saved a custom AI backend configuration."
    )
    available: bool = Field(
        description=(
            "Whether this deployment has a Fernet encryption key configured so custom AI backend "
            "API keys and headers can be sealed at rest."
        )
    )
    enabled: bool = Field(
        description="Whether configured KI levels currently route to this custom backend."
    )
    provider: Literal["loynd", "custom"] = Field(
        description="Preset type: `loynd` (own Løynd API key or Løynd on-prem) or `custom`."
    )
    base_url: str | None = Field(
        description="Shared HTTPS base URL (e.g. `https://api.loynd.no` or `https://ki.eksempel.no`)."
    )
    has_api_key: bool = Field(description="Whether a shared API key is stored encrypted.")
    api_key_hint: str | None = Field(
        description="Short masked hint for the stored shared API key (never the raw key)."
    )
    medium_model: str | None = Field(description="Model name used when «Medium» is selected.")
    medium_base_url: str | None = Field(
        description="Optional dedicated HTTPS base URL override for «Medium»."
    )
    has_medium_api_key: bool = Field(
        description="Whether a dedicated API key override is stored for «Medium»."
    )
    medium_api_key_hint: str | None = Field(
        description="Short masked hint for the «Medium» API key override, if set."
    )
    smart_model: str | None = Field(
        description="Model name used when «Smart» (`thinking`) is selected."
    )
    smart_base_url: str | None = Field(
        description="Optional dedicated HTTPS base URL override for «Smart»."
    )
    has_smart_api_key: bool = Field(
        description="Whether a dedicated API key override is stored for «Smart»."
    )
    smart_api_key_hint: str | None = Field(
        description="Short masked hint for the «Smart» API key override, if set."
    )
    free_model: str | None = Field(
        description=(
            "Optional model override for «Lite» (`free`). Null keeps built-in Løynd in Norway."
        )
    )
    free_base_url: str | None = Field(
        description="Optional dedicated HTTPS base URL override for «Lite»."
    )
    has_free_api_key: bool = Field(
        description="Whether a dedicated API key override is stored for «Lite»."
    )
    free_api_key_hint: str | None = Field(
        description="Short masked hint for the «Lite» API key override, if set."
    )
    extra_body: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Optional extra JSON parameters merged into `/chat/completions` requests "
            "(values set to `null` remove the default parameter)."
        ),
    )
    extra_header_names: list[str] = Field(
        default_factory=list,
        description=(
            "Names of encrypted custom HTTP headers stored on this backend. Header values are "
            "never returned after saving."
        ),
    )
    timeout_seconds: int | None = Field(
        description="Optional read timeout in seconds (10 to 600), or null for level defaults."
    )
    privacy_acknowledged_at: datetime | None = Field(
        description="UTC timestamp when an owner/admin accepted privacy/EEA responsibility."
    )
    updated_at: datetime | None = Field(description="UTC timestamp of the last save.")
    resolved_urls: dict[str, str] = Field(
        default_factory=dict,
        description="Concrete `/chat/completions` endpoint URL per configured KI level.",
    )


class UpdateKiCustomBackendRequest(BaseModel):
    enabled: bool = Field(
        default=False,
        description="Turn custom AI backend routing on or off for this company.",
    )
    provider: Literal["loynd", "custom"] = Field(
        default="custom",
        description="`loynd` (own Løynd API key or Løynd on-prem) or `custom` (OpenAI-compatible).",
    )
    base_url: str | None = Field(
        default=None,
        max_length=500,
        description=(
            "Shared public HTTPS base URL. Accepts host root (`https://ki.eksempel.no`), `/v1`, "
            "or full `/v1/chat/completions`. Defaults to `https://api.loynd.no` when provider is "
            "`loynd`."
        ),
    )
    api_key: str | None = Field(
        default=None,
        max_length=512,
        description="Shared Bearer API key. Omit or pass null to keep the currently stored key.",
    )
    clear_api_key: bool = Field(
        default=False,
        description="Set true to remove the currently stored shared API key.",
    )
    medium_model: str | None = Field(
        default=None,
        max_length=160,
        description="Model identifier for «Medium» (for example `medium` or `qwen2.5:14b`).",
    )
    medium_base_url: str | None = Field(
        default=None,
        max_length=500,
        description="Optional dedicated HTTPS base URL for «Medium».",
    )
    medium_api_key: str | None = Field(
        default=None,
        max_length=512,
        description="Optional dedicated API key for «Medium». Omit/null to keep stored key.",
    )
    clear_medium_api_key: bool = Field(default=False)
    smart_model: str | None = Field(
        default=None,
        max_length=160,
        description="Model identifier for «Smart» (`thinking`, for example `high` or `qwen3:32b`).",
    )
    smart_base_url: str | None = Field(
        default=None,
        max_length=500,
        description="Optional dedicated HTTPS base URL for «Smart».",
    )
    smart_api_key: str | None = Field(
        default=None,
        max_length=512,
        description="Optional dedicated API key for «Smart». Omit/null to keep stored key.",
    )
    clear_smart_api_key: bool = Field(default=False)
    free_model: str | None = Field(
        default=None,
        max_length=160,
        description=(
            "Optional model override for «Lite» (`free`). Leave null to keep built-in Løynd in "
            "Norway."
        ),
    )
    free_base_url: str | None = Field(
        default=None,
        max_length=500,
        description="Optional dedicated HTTPS base URL for «Lite».",
    )
    free_api_key: str | None = Field(
        default=None,
        max_length=512,
        description="Optional dedicated API key for «Lite». Omit/null to keep stored key.",
    )
    clear_free_api_key: bool = Field(default=False)
    extra_body: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Optional extra JSON parameters merged into `/chat/completions` payloads. Keys set to "
            '`null` remove the default field (e.g. `{"temperature": null}`). Cannot override '
            "`messages` or `stream`."
        ),
    )
    extra_headers: dict[str, str] | None = Field(
        default=None,
        description=(
            "Optional custom HTTP headers (stored Fernet-encrypted). Omit/null to keep existing "
            "headers; pass `{}` or `clear_extra_headers: true` to clear them."
        ),
    )
    clear_extra_headers: bool = Field(default=False)
    timeout_seconds: int | None = Field(
        default=None,
        ge=10,
        le=600,
        description="Optional read timeout in seconds (10..600).",
    )
    privacy_acknowledged: bool = Field(
        default=False,
        description=(
            "Must be true when enabling a custom backend or changing its target URLs, confirming "
            "that the company accepts responsibility for where its accounting prompts are sent."
        ),
    )


class TestKiCustomBackendRequest(UpdateKiCustomBackendRequest):
    use_saved: bool = Field(
        default=False,
        description=(
            "When true, probe the currently saved configuration instead of the submitted draft "
            "fields."
        ),
    )
    level: Literal["free", "medium", "thinking"] | None = Field(
        default=None,
        description="Optional single KI level to test; omit to test every configured level.",
    )


class KiBackendLevelTestResponse(BaseModel):
    level: str = Field(description="`free`, `medium`, or `thinking`.")
    label: str = Field(description="Display label: «Lite», «Medium», or «Smart».")
    model: str
    chat_url: str
    ok: bool
    http_status: int | None
    latency_ms: int | None
    answered_model: str | None
    detail: str


class KiCustomBackendTestResponse(BaseModel):
    company_id: int
    ok: bool
    results: list[KiBackendLevelTestResponse]


def _optional_utc(moment: datetime | None) -> datetime | None:
    return None if moment is None else as_utc(moment)


def _to_response(company_id: int, row: KiCustomBackend | None) -> KiCustomBackendResponse:
    available = ki_backend.is_backend_encryption_configured()
    if row is None:
        return KiCustomBackendResponse(
            company_id=company_id,
            configured=False,
            available=available,
            enabled=False,
            provider="custom",
            base_url=None,
            has_api_key=False,
            api_key_hint=None,
            medium_model=None,
            medium_base_url=None,
            has_medium_api_key=False,
            medium_api_key_hint=None,
            smart_model=None,
            smart_base_url=None,
            has_smart_api_key=False,
            smart_api_key_hint=None,
            free_model=None,
            free_base_url=None,
            has_free_api_key=False,
            free_api_key_hint=None,
            extra_body={},
            extra_header_names=[],
            timeout_seconds=None,
            privacy_acknowledged_at=None,
            updated_at=None,
            resolved_urls={},
        )
    provider: Literal["loynd", "custom"] = (
        "loynd" if row.provider == KiBackendProvider.LOYND.value else "custom"
    )
    return KiCustomBackendResponse(
        company_id=company_id,
        configured=True,
        available=available,
        enabled=row.enabled,
        provider=provider,
        base_url=row.base_url,
        has_api_key=row.api_key_encrypted is not None,
        api_key_hint=row.api_key_hint,
        medium_model=row.medium_model,
        medium_base_url=row.medium_base_url,
        has_medium_api_key=row.medium_api_key_encrypted is not None,
        medium_api_key_hint=row.medium_api_key_hint,
        smart_model=row.smart_model,
        smart_base_url=row.smart_base_url,
        has_smart_api_key=row.smart_api_key_encrypted is not None,
        smart_api_key_hint=row.smart_api_key_hint,
        free_model=row.free_model,
        free_base_url=row.free_base_url,
        has_free_api_key=row.free_api_key_encrypted is not None,
        free_api_key_hint=row.free_api_key_hint,
        extra_body=dict(row.extra_body) if isinstance(row.extra_body, dict) else {},
        extra_header_names=list(row.extra_header_names or []),
        timeout_seconds=row.timeout_seconds,
        privacy_acknowledged_at=_optional_utc(row.privacy_acknowledged_at),
        updated_at=_optional_utc(row.updated_at),
        resolved_urls=ki_backend.resolved_urls_for_row(row),
    )


def _to_input(payload: UpdateKiCustomBackendRequest) -> ki_backend.CustomBackendInput:
    return ki_backend.CustomBackendInput(
        enabled=payload.enabled,
        provider=payload.provider,
        base_url=payload.base_url,
        api_key=payload.api_key,
        clear_api_key=payload.clear_api_key,
        medium_model=payload.medium_model,
        medium_base_url=payload.medium_base_url,
        medium_api_key=payload.medium_api_key,
        clear_medium_api_key=payload.clear_medium_api_key,
        smart_model=payload.smart_model,
        smart_base_url=payload.smart_base_url,
        smart_api_key=payload.smart_api_key,
        clear_smart_api_key=payload.clear_smart_api_key,
        free_model=payload.free_model,
        free_base_url=payload.free_base_url,
        free_api_key=payload.free_api_key,
        clear_free_api_key=payload.clear_free_api_key,
        extra_body=payload.extra_body,
        extra_headers=payload.extra_headers,
        clear_extra_headers=payload.clear_extra_headers,
        timeout_seconds=payload.timeout_seconds,
        privacy_acknowledged=payload.privacy_acknowledged,
    )


@router.get("/companies/{company_id}/ki/backend")
async def get_ki_backend(
    context: CurrentCompany,
    db: DbSession,
) -> KiCustomBackendResponse:
    """Read this company's custom AI backend settings («Egen KI-backend»).

    Returns URLs, configured model names («Medium», «Smart», optional «Lite»),
    non-secret masked API key hints, non-secret ``extra_body`` JSON parameters,
    and stored custom HTTP header names. Raw API keys and custom header values
    are never returned.

    Requires ``organization:manage`` (Administrator or Owner). Closed to all
    agent keys and integration keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    row = await ki_backend.get_custom_backend(db, context.company.id)
    return _to_response(context.company.id, row)


@router.put("/companies/{company_id}/ki/backend")
async def update_ki_backend(
    payload: UpdateKiCustomBackendRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> KiCustomBackendResponse:
    """Save or update this company's custom OpenAI-compatible AI backend.

    Lets a company route «Medium» and «Smart» (and optionally «Lite» in
    Advanced settings) to its own Løynd API key, Løynd on-prem deployment, or
    any self-hosted/OpenAI-compatible ``/v1/chat/completions`` endpoint without
    needing a Myntos KI subscription plan. Image/PDF OCR always remains on
    built-in Løynd in Norway.

    All URLs must use public ``https://`` hosts (loopback, private RFC 1918,
    link-local and CGNAT addresses are rejected to prevent SSRF). API keys and
    custom HTTP headers are sealed at rest with Fernet. Enabling or changing
    target URLs requires ``privacy_acknowledged: true``.

    Refusals: 403 ``permission_denied``; 422 ``invalid_ki_backend_url``,
    ``invalid_ki_backend_config``, or ``ki_backend_privacy_consent_required``;
    503 ``ki_backend_not_available`` when no Fernet key is configured.
    Requires ``organization:manage``; closed to all agent and integration keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    row = await ki_backend.upsert_custom_backend(
        db,
        company_id=context.company.id,
        user_id=user.id,
        data=_to_input(payload),
    )
    return _to_response(context.company.id, row)


@router.post("/companies/{company_id}/ki/backend/test")
async def test_ki_backend(
    payload: TestKiCustomBackendRequest,
    context: CurrentCompany,
    db: DbSession,
    transport: KiBackendTransport,
) -> KiCustomBackendTestResponse:
    """Send a small test completion to the company's custom AI backend.

    Tests either the submitted unsaved form fields (reusing stored encrypted
    keys where key inputs are left empty) or the saved configuration when
    ``use_saved: true``. Performs DNS SSRF verification and disables redirects
    before sending a minimal chat completion to each configured level.

    Refusals: 403 ``permission_denied``; 422 ``invalid_ki_backend_url`` or
    ``invalid_ki_backend_config``; 503 ``ki_backend_not_available`` if stored
    secrets cannot be decrypted. Requires ``organization:manage``; closed to all
    agent and integration keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    only_level = Level(payload.level) if payload.level is not None else None
    draft = None if payload.use_saved else _to_input(payload)
    results = await ki_backend.test_custom_backend(
        db,
        company_id=context.company.id,
        draft=draft,
        only_level=only_level,
        transport=transport,
    )
    return KiCustomBackendTestResponse(
        company_id=context.company.id,
        ok=all(item.ok for item in results),
        results=[
            KiBackendLevelTestResponse(
                level=item.level.value,
                label=item.label,
                model=item.model,
                chat_url=item.chat_url,
                ok=item.ok,
                http_status=item.http_status,
                latency_ms=item.latency_ms,
                answered_model=item.answered_model,
                detail=item.detail,
            )
            for item in results
        ],
    )


@router.delete(
    "/companies/{company_id}/ki/backend",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_ki_backend(
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Delete this company's custom AI backend and all stored encrypted keys.

    Returns the company immediately to Myntos's built-in KI (Løynd). Idempotent:
    succeeds with 204 even when no custom backend was configured.

    Requires ``organization:manage``; closed to all agent and integration keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    await ki_backend.delete_custom_backend(db, context.company.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
