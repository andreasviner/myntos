"""Account-scoped notification preferences, mobile push devices, and 1-click email unsubscribe.

All routes live under ``/api/v1/account/notifications/*`` and are strictly for
human users (never callable by AI agent keys):

- ``GET /api/v1/account/notifications/preferences``: read push switches,
  per-category switches, iOS Time-Sensitive toggle, proactive EEA deadline
  email settings, and muted companies.
- ``PATCH /api/v1/account/notifications/preferences``: update push/email
  switches, cadence stages, and per-company mutes (validated strictly against
  the caller's memberships).
- ``GET /api/v1/account/notifications/deadline-email/unsubscribe``: public
  1-click unsubscribe page authenticated by a stateless signed HMAC token from
  proactive deadline reminder emails (returns standalone localized HTML).
- ``POST /api/v1/account/notifications/deadline-email/unsubscribe``: RFC 8058
  one-click unsubscribe endpoint for email clients (``List-Unsubscribe-Post``).
- ``GET /api/v1/account/notifications/devices``: list registered push devices
  without ever returning raw push tokens.
- ``PUT /api/v1/account/notifications/devices``: upsert the current phone's
  push token(s) cleanly on launch or OS token rotation (works for BankID
  accounts too, unlike biometric key enrollment).
- ``DELETE /api/v1/account/notifications/devices/{installation_id}``: remove
  a device registration on sign-out.
- ``POST /api/v1/account/notifications/test``: send a single test push to the
  caller's registered devices so the user can confirm OS notification setup.
"""

from __future__ import annotations

import html
import json
from datetime import datetime
from typing import Annotated
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from myntos import ext
from myntos.api.deps import CurrentUser, DbSession
from myntos.auth import rate_limit
from myntos.core.i18n import Language, current_language, is_english
from myntos.core.security import read_bounded_body
from myntos.domain.identity.models import User
from myntos.domain.notifications import email_reminders
from myntos.domain.notifications import service as notifications_service
from myntos.domain.notifications.errors import PushDeviceRateLimitedError
from myntos.domain.notifications.models import ApnsEnvironment, PushDevice, PushPlatform

router = APIRouter(prefix="/account/notifications", tags=["notifications"])

_TEST_PUSH_MAX_PER_MINUTE = 10
_TEST_PUSH_LIMITER = rate_limit.SlidingWindowLimiter(window_seconds=60)


def reset_test_notification_rate_limit() -> None:
    """Clear the in-memory test-push rate limiter (for automated tests)."""
    _TEST_PUSH_LIMITER.reset()


_UNSUBSCRIBE_HTML_HEADERS: dict[str, str] = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}
_UNSUBSCRIBE_MAX_BODY_BYTES = 16 * 1024


class NotificationPreferencesResponse(BaseModel):
    enabled: bool
    incoming_invoices: bool
    deadlines: bool
    unpaid_invoices: bool
    supplier_due_reminders: bool
    approvals: bool
    mva_threshold: bool
    time_sensitive_enabled: bool
    supplier_due_hours: list[int]
    deadline_stages: list[str]
    unpaid_invoice_stages: list[str]
    deadline_email_enabled: bool
    deadline_email_stages: list[str]
    deadline_email_configured: bool
    muted_company_ids: list[int]
    psd2_company_ids: list[int]
    has_active_psd2: bool
    active_device_count: int
    push_configured: bool


class NotificationPreferencesUpdate(BaseModel):
    enabled: bool | None = None
    incoming_invoices: bool | None = None
    deadlines: bool | None = None
    unpaid_invoices: bool | None = None
    supplier_due_reminders: bool | None = None
    approvals: bool | None = None
    mva_threshold: bool | None = None
    time_sensitive_enabled: bool | None = None
    supplier_due_hours: list[int] | None = Field(default=None, max_length=8)
    deadline_stages: list[str] | None = Field(default=None, max_length=8)
    unpaid_invoice_stages: list[str] | None = Field(default=None, max_length=8)
    deadline_email_enabled: bool | None = None
    deadline_email_stages: list[str] | None = Field(default=None, max_length=8)
    muted_company_ids: list[int] | None = Field(default=None, max_length=500)


class DeadlineEmailUnsubscribeResponse(BaseModel):
    unsubscribed: bool


class PushDeviceRegisterRequest(BaseModel):
    installation_id: str = Field(min_length=8, max_length=128)
    platform: PushPlatform
    device_name: str | None = Field(default=None, max_length=120)
    expo_push_token: str | None = Field(default=None, max_length=255)
    native_push_token: str | None = Field(default=None, max_length=512)
    apns_environment: ApnsEnvironment = ApnsEnvironment.PRODUCTION
    app_version: str | None = Field(default=None, max_length=32)


class PushDeviceInfo(BaseModel):
    id: int
    installation_id: str
    platform: PushPlatform
    device_name: str
    apns_environment: ApnsEnvironment
    app_version: str | None
    is_active: bool
    last_seen_at: datetime
    created_at: datetime


class PushDeviceListResponse(BaseModel):
    devices: list[PushDeviceInfo]


class TestNotificationRequest(BaseModel):
    time_sensitive: bool = False


class TestNotificationResponse(BaseModel):
    attempted: int
    sent: int
    failed: int
    reason: str | None = None


def _prefs_response(
    snap: notifications_service.PreferencesSnapshot,
) -> NotificationPreferencesResponse:
    return NotificationPreferencesResponse(
        enabled=snap.enabled,
        incoming_invoices=snap.incoming_invoices,
        deadlines=snap.deadlines,
        unpaid_invoices=snap.unpaid_invoices,
        supplier_due_reminders=snap.supplier_due_reminders,
        approvals=snap.approvals,
        mva_threshold=snap.mva_threshold,
        time_sensitive_enabled=snap.time_sensitive_enabled,
        supplier_due_hours=snap.supplier_due_hours,
        deadline_stages=snap.deadline_stages,
        unpaid_invoice_stages=snap.unpaid_invoice_stages,
        deadline_email_enabled=snap.deadline_email_enabled,
        deadline_email_stages=snap.deadline_email_stages,
        deadline_email_configured=snap.deadline_email_configured,
        muted_company_ids=snap.muted_company_ids,
        psd2_company_ids=snap.psd2_company_ids,
        has_active_psd2=snap.has_active_psd2,
        active_device_count=snap.active_device_count,
        push_configured=snap.push_configured,
    )


def _device_info(device: PushDevice) -> PushDeviceInfo:
    return PushDeviceInfo(
        id=device.id,
        installation_id=device.installation_id,
        platform=PushPlatform(device.platform),
        device_name=device.device_name,
        apns_environment=ApnsEnvironment(device.apns_environment),
        app_version=device.app_version,
        is_active=device.is_active,
        last_seen_at=device.last_seen_at,
        created_at=device.created_at,
    )


@router.get("/preferences", response_model=NotificationPreferencesResponse)
async def get_notification_preferences(
    user: CurrentUser,
    db: DbSession,
) -> NotificationPreferencesResponse:
    """Read the signed-in user's push and proactive deadline email notification preferences.

    Returns mobile push toggles (``enabled``, ``incoming_invoices``,
    ``deadlines``, ``unpaid_invoices``, ``supplier_due_reminders``,
    ``approvals``, ``mva_threshold``, ``time_sensitive_enabled``), customizable
    cadence stage lists, opt-in EEA proactive deadline email settings
    (``deadline_email_enabled``, ``deadline_email_stages``,
    ``deadline_email_configured``), any muted company IDs belonging to the
    user, and whether push delivery is configured. Human session only; closed
    to AI agent keys.
    """
    snap = await notifications_service.get_preferences(db, user)
    return _prefs_response(snap)


@router.patch("/preferences", response_model=NotificationPreferencesResponse)
async def update_notification_preferences(
    payload: NotificationPreferencesUpdate,
    user: CurrentUser,
    db: DbSession,
) -> NotificationPreferencesResponse:
    """Update the signed-in user's push and proactive deadline email notification preferences.

    Accepts partial updates for push switches, iOS Time-Sensitive alerts,
    cadence lists, opt-in EEA deadline email reminders
    (``deadline_email_enabled`` and ``deadline_email_stages``), and
    ``muted_company_ids``. Returns 404 ``push_company_not_found`` if
    ``muted_company_ids`` includes any company ID the user is not an active
    member of, or 422 ``invalid_push_device`` on invalid stage values. Human
    session only; closed to AI agent keys.
    """
    snap = await notifications_service.update_preferences(
        db,
        user,
        enabled=payload.enabled,
        incoming_invoices=payload.incoming_invoices,
        deadlines=payload.deadlines,
        unpaid_invoices=payload.unpaid_invoices,
        supplier_due_reminders=payload.supplier_due_reminders,
        approvals=payload.approvals,
        mva_threshold=payload.mva_threshold,
        time_sensitive_enabled=payload.time_sensitive_enabled,
        supplier_due_hours=payload.supplier_due_hours,
        deadline_stages=payload.deadline_stages,
        unpaid_invoice_stages=payload.unpaid_invoice_stages,
        deadline_email_enabled=payload.deadline_email_enabled,
        deadline_email_stages=payload.deadline_email_stages,
        muted_company_ids=payload.muted_company_ids,
    )
    return _prefs_response(snap)


def _render_unsubscribe_confirm_html(*, token: str, language: Language) -> str:
    """Render a read-only confirmation page with a 1-click POST form.

    Prevents corporate email link scanners (Microsoft Defender Safe Links,
    Proofpoint, Mimecast) from mutating preferences via automated GET fetches.
    """
    from myntos.core import brand as core_brand

    brand = ext.brand()
    lang = email_reminders.resolve_email_language(language)
    en = lang == "en"
    product = brand.name
    home_url = core_brand.public_website_url() + "/"
    ink = html.escape(brand.ink_color, quote=True)
    accent = html.escape(brand.accent_color, quote=True)
    btn = html.escape(brand.button_color, quote=True)
    safe_product = html.escape(product)
    safe_home = html.escape(home_url, quote=True)
    safe_token = html.escape(token, quote=True)

    title = (
        f"Unsubscribe from deadline emails | {product}"
        if en
        else f"Meld av fristpåminnelser | {product}"
    )
    heading = (
        "Unsubscribe from deadline email reminders?"
        if en
        else "Vil du melde deg av fristpåminnelser på e-post?"
    )
    body = (
        f"Click the button below to stop receiving proactive deadline reminder emails from "
        f"{product}. You can turn them back on at any time in your account notification settings."
        if en
        else (
            f"Trykk på knappen under for å slutte å motta fristpåminnelser på e-post fra "
            f"{product}. Du kan når som helst slå dem på igjen i varslingsinnstillingene på "
            "kontoen din."
        )
    )
    confirm_label = "Confirm unsubscribe" if en else "Bekreft avmelding"
    cancel_label = f"Back to {product}" if en else f"Tilbake til {product}"

    return f"""<!doctype html>
<html lang="{lang}">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <meta name="robots" content="noindex, nofollow" />
    <title>{html.escape(title)}</title>
  </head>
  <body style="margin:0;padding:32px 16px;background:#f6f6f4;
               font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
               color:{ink};line-height:1.55;">
    <main style="max-width:32rem;margin:48px auto;background:#fff;border:1px solid #e4e4df;
                 border-radius:12px;padding:32px;">
      <p style="margin:0 0 14px;font-size:0.9rem;font-weight:700;letter-spacing:0.01em;
                color:{accent};">{safe_product}</p>
      <h1 style="margin:0 0 14px;font-size:1.35rem;line-height:1.3;color:{ink};">
        {html.escape(heading)}
      </h1>
      <p style="margin:0 0 24px;font-size:0.96rem;color:#555a5e;">{html.escape(body)}</p>
      <form method="POST" action="/api/v1/account/notifications/deadline-email/unsubscribe"
            style="margin:0 0 18px;">
        <input type="hidden" name="token" value="{safe_token}" />
        <input type="hidden" name="ui" value="1" />
        <button type="submit"
                style="display:inline-block;background:{btn};color:#fff;border:0;cursor:pointer;
                       padding:12px 20px;border-radius:8px;font-weight:600;font-size:0.95rem;"
                >{html.escape(confirm_label)}</button>
      </form>
      <a href="{safe_home}"
         style="font-size:0.9rem;color:{ink};text-decoration:underline;"
         >{html.escape(cancel_label)}</a>
    </main>
  </body>
</html>
"""


async def _extract_unsubscribe_payload(
    request: Request, query_token: str | None
) -> tuple[str | None, bool, bool]:
    """Return ``(token, is_html_form, too_large)`` from query string or bounded body."""
    resolved: str | None = query_token.strip() if query_token and query_token.strip() else None
    is_html_form = False
    content_type = (request.headers.get("content-type") or "").lower()
    raw_body = await read_bounded_body(request, max_bytes=_UNSUBSCRIBE_MAX_BODY_BYTES)
    if raw_body is None:
        return None, False, True
    if not raw_body:
        return resolved, False, False
    if "application/json" in content_type:
        try:
            parsed = json.loads(raw_body)
        except (ValueError, RecursionError):
            return resolved, False, False
        if isinstance(parsed, dict) and resolved is None and isinstance(parsed.get("token"), str):
            resolved = parsed["token"].strip() or None
        return resolved, False, False
    if "application/x-www-form-urlencoded" in content_type:
        form = parse_qs(raw_body.decode("utf-8", errors="ignore"), keep_blank_values=False)
        if resolved is None:
            values = form.get("token")
            if values and values[0].strip():
                resolved = values[0].strip()
        ui_values = form.get("ui")
        is_html_form = bool(ui_values and ui_values[0].strip() == "1")
    return resolved, is_html_form, False


@router.head("/deadline-email/unsubscribe", include_in_schema=False)
async def head_deadline_email_unsubscribe() -> Response:
    """Protect against automated email link scanners sending HEAD probes without mutating state."""
    return Response(status_code=status.HTTP_200_OK, headers=_UNSUBSCRIBE_HTML_HEADERS)


@router.get(
    "/deadline-email/unsubscribe",
    response_class=HTMLResponse,
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)
async def get_deadline_email_unsubscribe(
    request: Request,
    db: DbSession,
    token: Annotated[str | None, Query(max_length=512)] = None,
) -> Response:
    """Read-only browser confirmation page for unsubscribing from deadline reminder emails.

    Validates the signed HMAC-SHA256 ``token`` included in proactive deadline
    emails without mutating preferences (so corporate email link scanners
    performing ``GET`` probes never silently disable reminders), and renders a
    1-click ``POST`` confirmation form styled for the active brand. Returns
    HTTP 400 when ``token`` is missing, tampered, or expired. Public
    signed-link route; closed to AI agent keys.
    """
    if request.method == "HEAD":
        return Response(status_code=status.HTTP_200_OK, headers=_UNSUBSCRIBE_HTML_HEADERS)

    user_id = email_reminders.verify_unsubscribe_token(token)
    if user_id is None:
        html_body = email_reminders.render_unsubscribe_html(
            success=False,
            language=current_language(),
        )
        return HTMLResponse(
            content=html_body,
            status_code=status.HTTP_400_BAD_REQUEST,
            headers=_UNSUBSCRIBE_HTML_HEADERS,
        )

    preferred_lang = await db.scalar(select(User.preferred_language).where(User.id == user_id))
    lang = (
        email_reminders.resolve_email_language(preferred_lang)
        if preferred_lang
        else current_language()
    )
    html_body = _render_unsubscribe_confirm_html(
        token=(token or "").strip(),
        language=lang,
    )
    return HTMLResponse(
        content=html_body,
        status_code=status.HTTP_200_OK,
        headers=_UNSUBSCRIBE_HTML_HEADERS,
    )


@router.post(
    "/deadline-email/unsubscribe",
    response_model=DeadlineEmailUnsubscribeResponse,
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)
async def post_deadline_email_unsubscribe(
    request: Request,
    db: DbSession,
    token: Annotated[str | None, Query(max_length=512)] = None,
) -> Response:
    """RFC 8058 and 1-click browser-form unsubscribe from proactive deadline reminder emails.

    Mail clients honoring ``List-Unsubscribe-Post: List-Unsubscribe=One-Click``
    POST directly to the signed ``List-Unsubscribe`` URI with an
    ``application/x-www-form-urlencoded`` body and receive HTTP 200 JSON
    ``{"unsubscribed": true}`` (or HTTP 400 ``invalid_unsubscribe_token``).
    Browser form submissions from the ``GET`` confirmation page include
    ``ui=1`` and receive a standalone localized confirmation HTML page.
    Public signed-link route; closed to AI agent keys.
    """
    resolved_token, is_html_form, too_large = await _extract_unsubscribe_payload(request, token)
    if too_large:
        return Response(status_code=status.HTTP_413_CONTENT_TOO_LARGE)
    user_id = email_reminders.verify_unsubscribe_token(resolved_token)
    if user_id is None:
        if is_html_form:
            html_body = email_reminders.render_unsubscribe_html(
                success=False,
                language=current_language(),
            )
            return HTMLResponse(
                content=html_body,
                status_code=status.HTTP_400_BAD_REQUEST,
                headers=_UNSUBSCRIBE_HTML_HEADERS,
            )
        detail = (
            "Invalid or expired unsubscribe link."
            if is_english()
            else "Ugyldig eller utløpt avmeldingslenke."
        )
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"detail": detail, "code": "invalid_unsubscribe_token"},
        )

    _, user_lang = await email_reminders.unsubscribe_user_deadline_emails(db, user_id)
    if is_html_form:
        html_body = email_reminders.render_unsubscribe_html(
            success=True,
            language=user_lang or current_language(),
        )
        return HTMLResponse(
            content=html_body,
            status_code=status.HTTP_200_OK,
            headers=_UNSUBSCRIBE_HTML_HEADERS,
        )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"unsubscribed": True},
    )


@router.get("/devices", response_model=PushDeviceListResponse)
async def list_push_devices(
    user: CurrentUser,
    db: DbSession,
) -> PushDeviceListResponse:
    """List mobile devices registered for push notifications on this account.

    Returns metadata only (installation ID, platform, device label, active
    state, and timestamps); raw push tokens are never sent back. Human session
    only; closed to AI agent keys.
    """
    devices = await notifications_service.list_devices(db, user)
    return PushDeviceListResponse(devices=[_device_info(d) for d in devices])


@router.put(
    "/devices",
    response_model=PushDeviceInfo,
    dependencies=[Depends(rate_limit.check_push_device_register_rate_limit)],
)
async def register_push_device(
    payload: PushDeviceRegisterRequest,
    user: CurrentUser,
    db: DbSession,
) -> PushDeviceInfo:
    """Register or refresh a mobile device's push notification token.

    Upserts by ``(user_id, installation_id)`` and detaches the same push token
    from any previous account on the same physical phone so notifications never
    leak across accounts. Requires at least one valid ``expo_push_token`` or
    ``native_push_token`` (422 ``invalid_push_device`` otherwise). Human
    session only; closed to AI agent keys.
    """
    device = await notifications_service.register_device(
        db,
        user,
        installation_id=payload.installation_id,
        platform=payload.platform,
        device_name=payload.device_name,
        expo_push_token=payload.expo_push_token,
        native_push_token=payload.native_push_token,
        apns_environment=payload.apns_environment,
        app_version=payload.app_version,
    )
    return _device_info(device)


@router.delete("/devices/{installation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def unregister_push_device(
    installation_id: str,
    user: CurrentUser,
    db: DbSession,
) -> Response:
    """Remove a registered mobile push device on sign-out.

    Idempotent: always returns 204 even if the installation was already
    removed, and strictly scoped to the signed-in user. Human session only;
    closed to AI agent keys.
    """
    await notifications_service.unregister_device(db, user, installation_id=installation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/test", response_model=TestNotificationResponse)
async def send_test_push_notification(
    payload: TestNotificationRequest,
    user: CurrentUser,
    db: DbSession,
) -> TestNotificationResponse:
    """Send a single zero-PII test push notification to the user's active devices.

    Useful inside the mobile app's notification settings screen to verify OS
    permissions and iOS Time-Sensitive delivery. Human session only; closed to
    AI agent keys. Rate-limited per user (10 per minute).
    """
    allowed, retry_after = _TEST_PUSH_LIMITER.allow(f"u:{user.id}", limit=_TEST_PUSH_MAX_PER_MINUTE)
    if not allowed:
        raise PushDeviceRateLimitedError(
            "For mange testvarsler på kort tid. Vent litt og prøv igjen.",
            retry_after=retry_after,
        )
    result = await notifications_service.send_test_notification(
        db,
        user,
        time_sensitive=payload.time_sensitive,
    )
    return TestNotificationResponse(
        attempted=result.attempted,
        sent=result.sent,
        failed=result.failed,
        reason=result.reason,
    )
