"""Inbound server-to-server webhook receiver for third-party commerce connectors."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse

from myntos.api.deps import DbSession
from myntos.auth.rate_limit import SlidingWindowLimiter, rate_limit_ip
from myntos.core.security import read_bounded_body
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.koblinger.errors import (
    ConnectionNotFoundError,
    ConnectorAuthError,
    InvalidConnectorConfigError,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["tilkoblinger"])

_MAX_WEBHOOK_BYTES = 512 * 1024
# Per-IP and per-connection sliding-window limits prevent unauthenticated floods
# from waking or exhausting the database pool before HMAC verification runs.
_WEBHOOK_IP_LIMITER = SlidingWindowLimiter(window_seconds=60.0)
_WEBHOOK_CONN_LIMITER = SlidingWindowLimiter(window_seconds=60.0)
_WEBHOOK_MAX_PER_IP_PER_MINUTE = 180
_WEBHOOK_MAX_PER_CONN_PER_MINUTE = 120


@router.post("/webhooks/koblinger/{public_id}", include_in_schema=False)
async def commerce_connector_webhook(
    public_id: str,
    request: Request,
    db: DbSession,
) -> Response:
    """Receive signed inbound webhooks from connected webshops, payment gateways, or POS systems.

    Routes by opaque ``public_id``, verifies the provider-specific HMAC signature
    before touching the database payload, deduplicates retries by ``external_event_id``,
    and returns 200 on accepted/duplicate events, 401 on bad signature, 404 on unknown
    or paused connections, and 400 on malformed JSON.
    """
    caller_ip = rate_limit_ip(request)
    ip_ok, ip_retry = _WEBHOOK_IP_LIMITER.allow(caller_ip, limit=_WEBHOOK_MAX_PER_IP_PER_MINUTE)
    if not ip_ok:
        return Response(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(ip_retry)},
        )
    # Key pre-auth connection throttling by (ip, public_id) so an unauthenticated
    # caller who knows public_id cannot starve valid provider deliveries from
    # other IPs before HMAC verification runs.
    conn_ok, conn_retry = _WEBHOOK_CONN_LIMITER.allow(
        f"{caller_ip}:{public_id.strip()[:80]}", limit=_WEBHOOK_MAX_PER_CONN_PER_MINUTE
    )
    if not conn_ok:
        return Response(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(conn_retry)},
        )

    raw_body = await read_bounded_body(request, max_bytes=_MAX_WEBHOOK_BYTES)
    if raw_body is None:
        return Response(status_code=status.HTTP_413_CONTENT_TOO_LARGE)

    try:
        result = await koblinger_sync.process_inbound_webhook(
            db,
            public_id=public_id,
            headers=dict(request.headers),
            raw_body=raw_body,
        )
    except ConnectionNotFoundError:
        return Response(status_code=status.HTTP_404_NOT_FOUND)
    except ConnectorAuthError:
        logger.warning("Rejected commerce connector webhook (invalid_signature)")
        return Response(status_code=status.HTTP_401_UNAUTHORIZED)
    except InvalidConnectorConfigError:
        return Response(status_code=status.HTTP_400_BAD_REQUEST)

    logger.info(
        "Processed commerce connector webhook created=%d duplicate=%d auto_booked=%d",
        result.created_count,
        result.duplicate_count,
        result.auto_booked_count,
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "ok": True,
            "created_count": result.created_count,
            "duplicate_count": result.duplicate_count,
            "auto_booked_count": result.auto_booked_count,
            "needs_review_count": result.needs_review_count,
            "event_ids": list(result.event_ids),
        },
    )
