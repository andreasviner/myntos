"""Inbound server-to-server ZTL Payment V2 lifecycle webhook receiver."""

from __future__ import annotations

import hmac
import json
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request, Response, status

from myntos.api.deps import DbSession
from myntos.core.config import get_settings
from myntos.core.security import read_bounded_body
from myntos.integrations import ztl_service
from myntos.integrations.ztl import verify_webhook_signature

from .helpers import _schedule_queued_bank_webhooks, logger

router = APIRouter(tags=["betalinger"])


@router.post("/webhooks/ztl", include_in_schema=False)
async def ztl_webhook(request: Request, background: BackgroundTasks, db: DbSession) -> Response:
    """Server-to-server webhook receiving ``ONBOARDING_STATUS_*``, ``PAYMENT_STATUS_*``,
    ``PAYROLL_STATUS_*``, and ``webhook.test`` deliveries from ZTL Payment V2.

    Verifies ``X-ZTL-Webhook-Signature`` (``v1={hex}`` HMAC-SHA256 over
    ``{X-ZTL-Webhook-Timestamp}.{raw_body}`` using the raw UTF-8 signing secret) plus any
    configured bearer token before parsing JSON. Deduplicates retries by event ``id`` and
    protects against out-of-order deliveries using ``occurredAt``.

    Returns 503 when ``ZTL_WEBHOOK_SIGNING_SECRET`` is unset, 401 on invalid credentials or
    signature, 400 on malformed JSON, and 200 on accepted or already-processed events.
    """
    settings = get_settings()
    if not settings.ztl_webhook_configured or settings.ztl_webhook_signing_secret is None:
        return Response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE)

    # Reject obviously unauthenticated calls before buffering the request body.
    ts_header = request.headers.get("x-ztl-webhook-timestamp")
    sig_header = request.headers.get("x-ztl-webhook-signature")
    auth_header = request.headers.get("authorization")
    bearer = (
        settings.ztl_webhook_bearer_token.get_secret_value().strip()
        if settings.ztl_webhook_bearer_token is not None
        else None
    )
    if bearer:
        scheme, _, token = (auth_header or "").partition(" ")
        try:
            bearer_ok = scheme.lower() == "bearer" and hmac.compare_digest(
                token.strip().encode("utf-8"), bearer.encode("utf-8")
            )
        except UnicodeEncodeError:
            bearer_ok = False
        if not bearer_ok:
            logger.warning("Rejected ZTL webhook call (invalid_bearer)")
            return Response(status_code=status.HTTP_401_UNAUTHORIZED)
    if not ts_header or not sig_header:
        logger.warning("Rejected ZTL webhook call (missing_signature_headers)")
        return Response(status_code=status.HTTP_401_UNAUTHORIZED)

    raw_body = await read_bounded_body(request, max_bytes=1024 * 1024)
    if raw_body is None:
        return Response(status_code=status.HTTP_413_CONTENT_TOO_LARGE)
    secret = settings.ztl_webhook_signing_secret.get_secret_value().strip()
    ok, reason = verify_webhook_signature(
        raw_body=raw_body,
        timestamp_header=ts_header,
        signature_header=sig_header,
        signing_secret=secret,
        authorization_header=auth_header,
        expected_bearer_token=bearer or None,
        tolerance_seconds=settings.ztl_webhook_tolerance_seconds,
    )
    if not ok:
        logger.warning("Rejected ZTL webhook call (%s)", reason)
        return Response(status_code=status.HTTP_401_UNAUTHORIZED)

    try:
        parsed: Any = json.loads(raw_body)
    except (ValueError, RecursionError):
        return Response(status_code=status.HTTP_400_BAD_REQUEST)
    if not isinstance(parsed, dict):
        return Response(status_code=status.HTTP_400_BAD_REQUEST)

    delivery_id = request.headers.get("x-ztl-webhook-id")
    event_header = request.headers.get("x-ztl-webhook-event")
    result = await ztl_service.process_ztl_webhook_event(
        db,
        payload=parsed,
        delivery_id=delivery_id,
        event_header=event_header,
    )
    await _schedule_queued_bank_webhooks(db, request, background)
    logger.info(
        "Processed ZTL webhook event type=%s duplicate=%s updated=%s delivery=%s",
        result.event_type,
        result.duplicate,
        result.updated,
        delivery_id or "none",
    )
    return Response(status_code=status.HTTP_200_OK)
