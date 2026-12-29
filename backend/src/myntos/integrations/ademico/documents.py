"""UBL submission, document lookup, notifications, webhooks, and connectivity for Ademico."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from myntos.integrations._http_safety import safe_path_segment

from .transport import _json_request, _raw_request
from .types import (
    _DELIVERED_STATUSES,
    _FAILED_STATUSES,
    _MAX_PUSHED_NOTIFICATIONS,
    _SEND_TIMEOUT,
    WEBHOOK_PAYLOAD_VERSION,
    WEBHOOK_USER,
    WEBHOOK_VERIFICATION_TYPE,
    AdemicoUnavailableError,
    Delivery,
    DocumentRecord,
    Notification,
    SendUncertainError,
    Sent,
    WebhookSettings,
    _parse_utc,
    _text,
    logger,
)


async def send(*, xml: str, filename: str) -> Sent:
    """Submit the frozen EHF XML verbatim to Ademico's UBL submission endpoint."""
    body = await _json_request(
        "POST",
        "/api/peppol/v2/invoices/ubl-submissions",
        files={"file": (filename, xml.encode("utf-8"), "application/xml")},
        timeout=_SEND_TIMEOUT,
    )
    transmission_id = body.get("transmissionId")
    if (
        not isinstance(transmission_id, str)
        or not transmission_id.strip()
        or "\x00" in transmission_id
    ):
        logger.error(
            "Ademico UBL submission returned no transmissionId (keys=%s)",
            ",".join(sorted(str(key) for key in body)[:20]),
        )
        raise SendUncertainError(
            "tilgangspunktet ga et uventet svarformat etter opplasting", logged=True
        )
    # Submissions are queued asynchronously; delivery arrives as a pushed or
    # queued notification, or by asking GET /api/peppol/v2/documents.
    return Sent(id=transmission_id.strip(), delivery=Delivery(status="pending"))


def delivery_from_status(document_status: str | None, *, details: tuple[str, ...] = ()) -> Delivery:
    """Map Ademico's ``DocumentStatusEnumRO`` to Myntos's ``pending``/``delivered``/``failed``."""
    if document_status in _DELIVERED_STATUSES:
        return Delivery(status="delivered")
    if document_status in _FAILED_STATUSES:
        category = "recipient_rejected" if document_status == "REJECTED" else "transport"
        message = "; ".join(details)[:1000] if details else None
        return Delivery(status="failed", failure_category=category, failure_message=message)
    return Delivery(status="pending")


def _document_record(raw: object) -> DocumentRecord | None:
    if not isinstance(raw, dict):
        return None
    transmission_id = _text(raw, "transmissionId")
    direction = _text(raw, "direction")
    if transmission_id is None or direction is None:
        return None
    return DocumentRecord(
        transmission_id=transmission_id,
        direction=direction,
        document_type=_text(raw, "peppolDocumentType"),
        document_status=_text(raw, "documentStatus"),
        sender=_text(raw, "sender"),
        receiver=_text(raw, "receiver"),
        # V2 renamed sbdhTransmissionId to sbdhInstanceIdentifier and omits the old name.
        sbdh_transmission_id=_text(raw, "sbdhInstanceIdentifier"),
        created_at=_parse_utc(raw.get("creationTime")),
    )


def _documents(body: dict[str, Any]) -> list[DocumentRecord]:
    raw_items = body.get("documents")
    if not isinstance(raw_items, list):
        logger.error(
            "Ademico returned unexpected documents list shape (keys=%s)",
            ",".join(sorted(str(key) for key in body)[:20]),
        )
        raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
    return [record for raw in raw_items if (record := _document_record(raw)) is not None]


async def find_document(transmission_id: str, *, direction: str) -> DocumentRecord | None:
    """Ademico's record of one transmission in one direction, or ``None``.

    The direction is checked on the answer as well as asked for: a document
    sent between two companies under this deployment is two records, and the
    receiving one must never be taken for the sending one.
    """
    body = await _json_request(
        "GET",
        "/api/peppol/v2/documents",
        params={"transmissionId": transmission_id, "direction": direction, "pageSize": 5},
        allow_not_found=False,
    )
    for record in _documents(body):
        if record.transmission_id == transmission_id and record.direction == direction:
            return record
    return None


def _pagination_count(body: dict[str, Any], *, default: int) -> int:
    pagination = body.get("pagination")
    if not isinstance(pagination, dict):
        return default
    raw_count = pagination.get("count")
    if isinstance(raw_count, int) and not isinstance(raw_count, bool) and raw_count >= 0:
        return raw_count
    return default


async def list_documents(
    *, direction: str, since: datetime, page: int = 0, page_size: int = 100
) -> tuple[list[DocumentRecord], int]:
    """One page of the documents exchanged in ``direction`` since ``since``, all companies."""
    body = await _json_request(
        "GET",
        "/api/peppol/v2/documents",
        params={
            "direction": direction,
            "startDateTime": since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "page": page,
            "pageSize": page_size,
        },
        allow_not_found=False,
    )
    records = _documents(body)
    return records, _pagination_count(body, default=len(records))


async def delivery(transmission_id: str) -> Delivery:
    """Ask Ademico where an outgoing transmission stands now."""
    record = await find_document(transmission_id, direction="SENDING")
    if record is None:
        return Delivery(status="pending")
    return delivery_from_status(record.document_status)


def _notification(raw: object, *, require_id: bool = True) -> Notification | None:
    if not isinstance(raw, dict):
        return None
    nid = raw.get("notificationId")
    event_type = _text(raw, "eventType")
    if event_type is None:
        return None
    if not isinstance(nid, int) or isinstance(nid, bool) or nid < 0:
        if require_id:
            return None
        nid = None
    details: list[str] = []
    raw_details = raw.get("details")
    if isinstance(raw_details, list):
        for item in raw_details:
            if isinstance(item, dict):
                msg = item.get("message")
                code = item.get("code")
                code_text = (
                    str(code).replace("\x00", "").strip()
                    if isinstance(code, (str, int)) and not isinstance(code, bool)
                    else ""
                )
                if isinstance(msg, str):
                    clean_msg = msg.replace("\x00", "").strip()
                    if clean_msg:
                        details.append(f"{code_text}: {clean_msg}" if code_text else clean_msg)
    invoice_response = raw.get("invoiceResponse")
    if isinstance(invoice_response, dict):
        note = invoice_response.get("note")
        if isinstance(note, str):
            clean_note = note.replace("\x00", "").strip()
            if clean_note:
                details.append(clean_note)
    raw_tx = raw.get("transmissionId")
    tx_id = (
        raw_tx.replace("\x00", "").strip()
        if isinstance(raw_tx, str) and raw_tx.replace("\x00", "").strip()
        else None
    )
    if tx_id is None and isinstance(invoice_response, dict):
        inv_tx = invoice_response.get("invoiceTransmissionId")
        if isinstance(inv_tx, str) and inv_tx.replace("\x00", "").strip():
            tx_id = inv_tx.replace("\x00", "").strip()
    return Notification(
        notification_id=nid,
        event_type=event_type,
        transmission_id=tx_id,
        # Accept V2's sbdhInstanceIdentifier first, falling back to V1's
        # sbdhTransmissionId so webhooks decode both formats during transition.
        sbdh_transmission_id=(
            _text(raw, "sbdhInstanceIdentifier") or _text(raw, "sbdhTransmissionId")
        ),
        document_id=_text(raw, "documentId"),
        document_type=_text(raw, "peppolDocumentType"),
        document_status=_text(raw, "documentStatus"),
        sender=_text(raw, "sender"),
        receiver=_text(raw, "receiver"),
        # V2 removed receivedDate in favour of notificationDate; kept here for
        # V1 webhook payloads still arriving before/during payloadVersion switch.
        received_at=_parse_utc(raw.get("receivedDate")),
        notification_at=_parse_utc(raw.get("notificationDate")),
        details=tuple(details),
        notification_type=_text(raw, "notificationType"),
    )


def delivery_from_notification(notification: Notification) -> Delivery | None:
    """Turn a sending-side notification into a :class:`Delivery`, or ``None``."""
    event = notification.event_type
    if event == "DOCUMENT_SENT":
        return Delivery(status="delivered")
    if event == "DOCUMENT_SEND_FAILED":
        message = "; ".join(notification.details)[:1000] if notification.details else None
        return Delivery(status="failed", failure_category="transport", failure_message=message)
    if event in ("INVOICE_RESPONSE_RECEIVED", "MLR_RECEIVED"):
        return delivery_from_status(notification.document_status, details=notification.details)
    return None


async def list_notifications(
    *, page: int = 0, page_size: int = 100
) -> tuple[list[Notification], int]:
    """Fetch one page of unconsumed notifications for all companies in the workspace."""
    body = await _json_request(
        "GET",
        "/api/peppol/v2/notifications",
        params={"page": page, "pageSize": page_size},
        allow_not_found=False,
    )
    raw_items = body.get("notifications")
    if not isinstance(raw_items, list):
        logger.error(
            "Ademico returned unexpected notifications list shape (keys=%s)",
            ",".join(sorted(str(key) for key in body)[:20]),
        )
        raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
    items = [parsed for raw in raw_items if (parsed := _notification(raw)) is not None]
    return items, _pagination_count(body, default=len(items))


def _push_items(body: object) -> list[object]:
    if isinstance(body, dict):
        nested = body.get("notifications")
        if isinstance(nested, list):
            return list(nested)
    if isinstance(body, list):
        return list(body)
    return [body]


def is_webhook_verification(body: object) -> bool:
    """Whether a webhook body is Ademico's V2 ``WEBHOOK_VERIFICATION`` probe.

    Ademico posts this synchronously before saving active V2 webhook settings
    (single bare object when ``bulk: false``, or wrapped in ``notifications``
    when ``bulk: true``). It carries no ``eventType`` or ``notificationId``
    and expects HTTP 2xx without business processing.
    """
    items = _push_items(body)
    return bool(items) and all(
        isinstance(item, dict) and item.get("notificationType") == WEBHOOK_VERIFICATION_TYPE
        for item in items
    )


def notifications_from_push(body: object) -> list[Notification]:
    """The notifications in a webhook body, in V1 or V2 shape.

    Ademico V2 documents single delivery (``bulk: false``) as a bare
    notification object and bulk delivery (``bulk: true``) as
    ``{"pagination": ..., "notifications": [...]}``; bare JSON arrays are also
    accepted defensively. Both V1 and V2 notification payloads are decoded so
    in-flight V1 retries keep working while switching ``payloadVersion`` to V2.
    Nothing read here is believed (myntos.integrations.peppol_sync).
    """
    items = _push_items(body)
    return [
        notification
        for raw in items[:_MAX_PUSHED_NOTIFICATIONS]
        if (notification := _notification(raw, require_id=False)) is not None
    ]


async def consume_notification(notification_id: int) -> None:
    """Remove a processed notification from Ademico's queue."""
    await _raw_request("DELETE", f"/api/peppol/v2/notifications/{notification_id}")


def _webhook_settings(body: dict[str, Any]) -> WebhookSettings:
    auth = body.get("authentication")
    auth = auth if isinstance(auth, dict) else {}
    return WebhookSettings(
        active=bool(body.get("active")),
        bulk=bool(body.get("bulk")),
        url=_text(body, "webhookUrl"),
        authentication=_text(auth, "type") or "NONE",
        user=_text(auth, "user"),
        payload_version=_text(body, "payloadVersion"),
    )


async def webhook_settings() -> WebhookSettings:
    """Where Ademico pushes this deployment's events now."""
    return _webhook_settings(
        await _json_request("GET", "/api/peppol/v2/settings/webhooks", allow_not_found=False)
    )


async def set_webhook(
    *,
    url: str,
    secret: str,
    payload_version: str = WEBHOOK_PAYLOAD_VERSION,
    skip_verification: bool = False,
) -> None:
    """Tell Ademico to push every event to ``url``, one per request, with Basic Auth.

    ``PUT`` rather than ``PATCH``, so nothing set by hand in Ademico's portal
    (an OAuth2 block, extra headers) survives beside it. One event per request
    (``bulk: false``) so a 503 asks Ademico to push again only the event that
    could not be confirmed, and so each request stays well inside Ademico's
    timeout: a received invoice costs Myntos two calls back to Ademico.

    Explicitly selects ``payloadVersion`` (``V2`` by default): with
    ``active: true`` and ``payloadVersion: V2``, Ademico synchronously sends a
    ``WEBHOOK_VERIFICATION`` probe to ``url`` before saving unless
    ``skip_verification=True``.
    """
    params: dict[str, str | int] | None = (
        {"skipVerification": "true"} if skip_verification else None
    )
    await _json_request(
        "PUT",
        "/api/peppol/v2/settings/webhooks",
        params=params,
        json={
            "active": True,
            "bulk": False,
            "payloadVersion": payload_version,
            "webhookUrl": url,
            "authentication": {"type": "BASIC_AUTH", "user": WEBHOOK_USER, "password": secret},
            "additionalHeaders": {},
        },
    )


async def disable_webhook() -> None:
    """Stop Ademico pushing. Everything is then left to the sweep."""
    await _json_request("PATCH", "/api/peppol/v2/settings/webhooks", json={"active": False})


async def check_connectivity() -> None:
    """Verify credentials and environment token against Ademico's V2 connectivity probe."""
    await _raw_request("GET", "/api/peppol/v2/tools/connectivity", allow_not_found=False)


async def get_invoice_ubl(transmission_id: str) -> bytes:
    """Download the raw UBL XML of a received (or sent) invoice or credit note."""
    from myntos.domain.peppol.ubl_reader import MAX_UBL_XML_BYTES

    safe_tx = safe_path_segment(
        transmission_id, label="transmission_id", error_cls=AdemicoUnavailableError
    )
    response = await _raw_request(
        "GET",
        f"/api/peppol/v2/invoices/{safe_tx}/ubl",
        accept="application/xml",
        max_bytes=MAX_UBL_XML_BYTES,
    )
    if not response.content:
        logger.error("Ademico returned empty UBL XML body for transmission %s", transmission_id)
        raise AdemicoUnavailableError("tomt svar fra tilgangspunktet", logged=True)
    if len(response.content) > MAX_UBL_XML_BYTES:
        logger.error(
            "Ademico returned oversized UBL XML body for transmission %s (%d bytes)",
            transmission_id,
            len(response.content),
        )
        raise AdemicoUnavailableError("EHF-filen fra tilgangspunktet er for stor", logged=True)
    return response.content
