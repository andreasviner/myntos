"""Push notification transport: direct Apple APNs (HTTP/2) and Expo Push API.

Direct APNs is preferred on iOS whenever ``APNS_*`` credentials are configured
so iOS notifications go straight from the Norwegian server to Apple without an
extra relay. Otherwise (and for Android), Expo Push API is used whenever
``PUSH_EXPO_ENABLED`` is true and the device provided an ``ExpoPushToken[...]``.

Both transports honor ``PushPayload.time_sensitive``:
- Direct APNs sets ``aps["interruption-level"] = "time-sensitive"`` (or ``"active"``).
- Expo Push sets ``interruptionLevel = "time-sensitive"`` (or ``"active"``) and
  passes Android ``channelId`` + ``priority = "high"``.

Neither transport logs device tokens or message bodies.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx
import jwt

from myntos import ext
from myntos.core.config import Settings, get_settings
from myntos.domain.notifications.models import ApnsEnvironment, PushDevice, PushPlatform

logger = logging.getLogger(__name__)

EXPO_PUSH_URL = "https://exp.host/--/api/v2/push/send"
APNS_PRODUCTION_HOST = "https://api.push.apple.com"
APNS_SANDBOX_HOST = "https://api.sandbox.push.apple.com"
_REQUEST_TIMEOUT_SECONDS = 10.0
# Apple APNs device tokens are hexadecimal strings (never path separators or dots).
_APNS_DEVICE_TOKEN_RE = re.compile(r"^[0-9A-Fa-f]{32,256}$")
# Apple accepts a provider JWT for up to 60 minutes; refresh at 50 minutes to
# avoid clock-skew rejections (HTTP 403 ExpiredProviderToken).
_APNS_JWT_TTL_SECONDS = 50 * 60

_apns_jwt_cache: tuple[str, str, float] | None = None


@dataclass(frozen=True)
class PushPayload:
    """Zero-PII push notification content ready for APNs or Expo Push."""

    title: str
    body: str
    category: str
    event_type: str
    channel_id: str = "general"
    time_sensitive: bool = False
    data: dict[str, int | str] = field(default_factory=dict)


@dataclass(frozen=True)
class DeliveryOutcome:
    """Result of one device delivery attempt."""

    sent: bool
    invalid_token: bool = False
    provider: str = "none"
    error: str | None = None


TransportSender = Callable[[PushDevice, PushPayload, Settings], Awaitable[DeliveryOutcome]]
_sender_override: TransportSender | None = None


def set_sender_override(sender: TransportSender | None) -> None:
    """Install a test hook replacing outbound HTTP push delivery."""
    global _sender_override
    _sender_override = sender


def _apns_provider_jwt(settings: Settings) -> str:
    global _apns_jwt_cache
    key_id = (settings.apns_key_id or "").strip()
    team_id = (settings.apns_team_id or "").strip()
    key_material = settings.apns_private_key_material
    if not key_id or not team_id or not key_material:
        raise ValueError("APNs credentials are not fully configured")

    key_fp = hashlib.sha256(key_material).hexdigest()[:16]
    cache_key = f"{team_id}:{key_id}:{key_fp}"
    now_mono = time.monotonic()
    if (
        _apns_jwt_cache is not None
        and _apns_jwt_cache[0] == cache_key
        and now_mono < _apns_jwt_cache[2]
    ):
        return _apns_jwt_cache[1]

    token = jwt.encode(
        {"iss": team_id, "iat": int(time.time())},
        key_material,
        algorithm="ES256",
        headers={"alg": "ES256", "kid": key_id},
    )
    _apns_jwt_cache = (cache_key, token, now_mono + _APNS_JWT_TTL_SECONDS)
    return token


def brand_display_name() -> str:
    """Return the active product's display name for push notification copy."""
    raw = (ext.brand().name or "").strip()
    if not raw:
        return "Myntos"
    return raw[0].upper() + raw[1:]


def build_apns_body(payload: PushPayload) -> dict[str, Any]:
    """Construct an APNs alert JSON payload with explicit interruption-level."""
    scheme = (ext.brand().mobile_scheme or "myntos").strip() or "myntos"
    return {
        "aps": {
            "alert": {
                "title": payload.title,
                "body": payload.body,
            },
            "sound": "default",
            "interruption-level": "time-sensitive" if payload.time_sensitive else "active",
            "thread-id": f"{scheme}-{payload.category}",
        },
        **payload.data,
    }


def build_expo_body(token: str, payload: PushPayload) -> dict[str, Any]:
    """Construct an Expo Push API JSON object for iOS and Android."""
    return {
        "to": token,
        "title": payload.title,
        "body": payload.body,
        "sound": "default",
        "priority": "high",
        "channelId": payload.channel_id,
        "interruptionLevel": "time-sensitive" if payload.time_sensitive else "active",
        "data": payload.data,
    }


async def _send_apns(
    device: PushDevice, payload: PushPayload, settings: Settings
) -> DeliveryOutcome:
    token = (device.native_push_token or "").strip()
    if not token:
        return DeliveryOutcome(sent=False, provider="apns", error="missing_native_token")
    if not _APNS_DEVICE_TOKEN_RE.match(token):
        logger.warning("Refused malformed APNs device token for device %d", device.id)
        return DeliveryOutcome(
            sent=False, invalid_token=True, provider="apns", error="invalid_apns_token"
        )

    use_sandbox = settings.apns_use_sandbox or (
        device.apns_environment == ApnsEnvironment.SANDBOX.value
    )
    base_url = APNS_SANDBOX_HOST if use_sandbox else APNS_PRODUCTION_HOST
    topic = (settings.apns_bundle_id or "").strip() or ext.brand().mobile_bundle_id

    try:
        auth_jwt = _apns_provider_jwt(settings)
    except Exception as exc:
        logger.warning("APNs JWT signing failed: %s", type(exc).__name__)
        return DeliveryOutcome(sent=False, provider="apns", error="apns_jwt_error")

    headers = {
        "authorization": f"bearer {auth_jwt}",
        "apns-topic": topic,
        "apns-push-type": "alert",
        "apns-priority": "10",
    }
    try:
        async with httpx.AsyncClient(
            http2=True,
            timeout=_REQUEST_TIMEOUT_SECONDS,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = await client.post(
                f"{base_url}/3/device/{quote(token, safe='')}",
                headers=headers,
                json=build_apns_body(payload),
            )
    except ImportError:
        logger.warning("Direct APNs skipped: httpx HTTP/2 dependency (h2) is not installed")
        return DeliveryOutcome(sent=False, provider="apns", error="http2_unavailable")
    except httpx.HTTPError as exc:
        logger.warning("APNs request failed for device %d: %s", device.id, type(exc).__name__)
        return DeliveryOutcome(sent=False, provider="apns", error=type(exc).__name__)

    if response.status_code == 200:
        return DeliveryOutcome(sent=True, provider="apns")

    reason = ""
    try:
        body = response.json()
        if isinstance(body, dict):
            reason = str(body.get("reason") or "")
    except ValueError:
        reason = ""

    if reason in {"ExpiredProviderToken", "InvalidProviderToken"}:
        # Evict the cached provider JWT immediately so the next push mints a fresh one.
        global _apns_jwt_cache
        _apns_jwt_cache = None

    invalid = response.status_code == 410 or reason in {
        "BadDeviceToken",
        "Unregistered",
        "DeviceTokenNotForTopic",
    }
    logger.warning(
        "APNs rejected push for device %d: status=%d reason=%s",
        device.id,
        response.status_code,
        reason or "unknown",
    )
    return DeliveryOutcome(
        sent=False,
        invalid_token=invalid,
        provider="apns",
        error=reason or f"http_{response.status_code}",
    )


async def _send_expo(
    device: PushDevice, payload: PushPayload, settings: Settings
) -> DeliveryOutcome:
    token = (device.expo_push_token or "").strip()
    if not token:
        return DeliveryOutcome(sent=False, provider="expo", error="missing_expo_token")

    headers: dict[str, str] = {
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if settings.expo_access_token is not None:
        secret = settings.expo_access_token.get_secret_value().strip()
        if secret:
            headers["Authorization"] = f"Bearer {secret}"

    try:
        async with httpx.AsyncClient(
            timeout=_REQUEST_TIMEOUT_SECONDS,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = await client.post(
                EXPO_PUSH_URL,
                headers=headers,
                json=build_expo_body(token, payload),
            )
    except httpx.HTTPError as exc:
        logger.warning("Expo Push request failed for device %d: %s", device.id, type(exc).__name__)
        return DeliveryOutcome(sent=False, provider="expo", error=type(exc).__name__)

    if response.status_code != 200:
        logger.warning(
            "Expo Push HTTP error for device %d: status=%d",
            device.id,
            response.status_code,
        )
        return DeliveryOutcome(sent=False, provider="expo", error=f"http_{response.status_code}")

    try:
        data = response.json()
    except ValueError:
        return DeliveryOutcome(sent=False, provider="expo", error="invalid_json")

    ticket = data.get("data") if isinstance(data, dict) else None
    if isinstance(ticket, list) and ticket:
        ticket = ticket[0]
    if isinstance(ticket, dict):
        if ticket.get("status") == "ok":
            return DeliveryOutcome(sent=True, provider="expo")
        details = ticket.get("details")
        error_code = str(details.get("error") or "") if isinstance(details, dict) else ""
        invalid = error_code == "DeviceNotRegistered"
        logger.warning(
            "Expo Push ticket error for device %d: code=%s",
            device.id,
            error_code or "unknown",
        )
        return DeliveryOutcome(
            sent=False,
            invalid_token=invalid,
            provider="expo",
            error=error_code or "expo_ticket_error",
        )
    return DeliveryOutcome(sent=False, provider="expo", error="unexpected_response")


async def send_to_device(
    device: PushDevice,
    payload: PushPayload,
    *,
    settings: Settings | None = None,
) -> DeliveryOutcome:
    """Deliver ``payload`` to one registered mobile device using the best available transport."""
    cfg = settings or get_settings()
    if not cfg.push_notifications_enabled:
        return DeliveryOutcome(sent=False, provider="none", error="disabled")

    if _sender_override is not None:
        return await _sender_override(device, payload, cfg)

    # Prefer direct APNs for iOS when configured so Apple push traffic leaves
    # Norway straight to Apple without traversing a third-party relay.
    if (
        device.platform == PushPlatform.IOS.value
        and device.native_push_token
        and cfg.apns_configured
    ):
        outcome = await _send_apns(device, payload, cfg)
        if (
            outcome.sent
            or outcome.invalid_token
            or not (device.expo_push_token and cfg.push_expo_enabled)
        ):
            return outcome

    if device.expo_push_token and cfg.push_expo_enabled:
        return await _send_expo(device, payload, cfg)

    return DeliveryOutcome(sent=False, provider="none", error="not_configured")
