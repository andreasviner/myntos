"""Partner webhook subscription and delivery history endpoints for ZTL V2."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from myntos.core.clock import as_utc
from myntos.domain.bank.errors import InvalidOpenBankingRequestError, OpenBankingRemoteError

from .errors import _parse_datetime, _safe_path_segment, _validate_https_url
from .transport import _ZtlTransportBase
from .types import (
    ZtlWebhookDelivery,
    ZtlWebhookDeliveryAttempt,
    ZtlWebhookDeliveryDetail,
    ZtlWebhookDeliveryPage,
    ZtlWebhookDeliveryRetryRecord,
    ZtlWebhookRetryResult,
    ZtlWebhookSecretRotation,
    ZtlWebhookSubscription,
    ZtlWebhookSubscriptionCreated,
    ZtlWebhookTestResult,
)


class _ZtlWebhooksMixin(_ZtlTransportBase):
    """Partner webhook subscription CRUD, secret/token rotation, deliveries, retry & test."""

    def _parse_webhook_subscription(self, raw: Any, req_id: str | None) -> ZtlWebhookSubscription:
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("targetUrl"):
            raise OpenBankingRemoteError("ZTL Payment returnerte et ufullstendig webhook-svar.")
        events_raw = raw.get("eventTypes")
        event_types = (
            tuple(str(ev).strip() for ev in events_raw if str(ev).strip())
            if isinstance(events_raw, list)
            else ()
        )
        return ZtlWebhookSubscription(
            subscription_id=str(raw["id"]).strip(),
            target_url=str(raw["targetUrl"]).strip(),
            enabled=bool(raw.get("enabled", True)),
            event_types=event_types,
            has_bearer_token=bool(raw.get("hasBearerToken", False)),
            created_at=_parse_datetime(raw.get("createdAt")),
            updated_at=_parse_datetime(raw.get("updatedAt")),
            ztl_request_id=req_id,
        )

    def _parse_webhook_delivery(self, raw: Any) -> ZtlWebhookDelivery:
        if not isinstance(raw, dict) or not raw.get("id"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig leveringssvar for webhook."
            )
        code_raw = raw.get("lastResponseCode")
        last_code = int(code_raw) if isinstance(code_raw, int) else None
        return ZtlWebhookDelivery(
            delivery_id=str(raw["id"]).strip(),
            event_type=str(raw.get("eventType") or "").strip(),
            status=str(raw.get("status") or "UNKNOWN").strip(),
            created_at=_parse_datetime(raw.get("createdAt")),
            attempt_count=int(raw.get("attemptCount") or 0),
            last_attempt_at=_parse_datetime(raw.get("lastAttemptAt")),
            delivered_at=_parse_datetime(raw.get("deliveredAt")),
            next_attempt_at=_parse_datetime(raw.get("nextAttemptAt")),
            last_response_code=last_code,
            last_error=str(raw["lastError"]).strip() if raw.get("lastError") else None,
        )

    async def list_webhook_subscriptions(self) -> tuple[ZtlWebhookSubscription, ...]:
        raw, req_id = await self._request(
            "GET",
            "/api/webhooks/subscription/list",
            action_nb="henting av webhook-abonnementer",
        )
        if not isinstance(raw, list):
            raise OpenBankingRemoteError("ZTL Payment returnerte et ufullstendig webhook-svar.")
        return tuple(self._parse_webhook_subscription(item, req_id) for item in raw)

    async def get_webhook_subscription(self, subscription_id: str) -> ZtlWebhookSubscription:
        sub_seg = _safe_path_segment(subscription_id, label="abonnement-ID")
        raw, req_id = await self._request(
            "GET",
            f"/api/webhooks/subscription/{sub_seg}",
            action_nb="oppslag på webhook-abonnement",
        )
        return self._parse_webhook_subscription(raw, req_id)

    async def create_webhook_subscription(
        self,
        *,
        target_url: str,
        event_types: Sequence[str],
        bearer_token: str | None = None,
    ) -> ZtlWebhookSubscriptionCreated:
        safe_url = _validate_https_url(target_url, label="webhook")
        events = list(dict.fromkeys(str(e).strip() for e in event_types if str(e).strip()))
        if not events:
            raise InvalidOpenBankingRequestError(
                "Oppgi minst en hendelsestype for webhook-abonnementet."
            )
        body: dict[str, Any] = {
            "targetUrl": safe_url,
            "eventTypes": events,
        }
        if bearer_token is not None and bearer_token.strip():
            body["bearerToken"] = bearer_token.strip()
        raw, req_id = await self._request(
            "POST",
            "/api/webhooks/subscription",
            action_nb="opprettelse av webhook-abonnement",
            json_body=body,
        )
        sub = self._parse_webhook_subscription(raw, req_id)
        secret = str(raw.get("signingSecret") or "").strip() if isinstance(raw, dict) else ""
        if not secret:
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte ikke en gyldig signeringshemmelighet for webhook."
            )
        return ZtlWebhookSubscriptionCreated(
            subscription=sub,
            signing_secret=secret,
            ztl_request_id=req_id,
        )

    async def update_webhook_subscription(
        self,
        subscription_id: str,
        *,
        target_url: str | None = None,
        event_types: Sequence[str] | None = None,
    ) -> ZtlWebhookSubscription:
        resolved_url = target_url
        resolved_events = (
            list(dict.fromkeys(str(e).strip() for e in event_types if str(e).strip()))
            if event_types is not None
            else None
        )
        # ZTL's PATCH /api/webhooks/subscription/{id} schema requires both
        # targetUrl and eventTypes; fill any omitted field from current state.
        if resolved_url is None or resolved_events is None:
            current = await self.get_webhook_subscription(subscription_id)
            if resolved_url is None:
                resolved_url = current.target_url
            if resolved_events is None:
                resolved_events = list(current.event_types)
        safe_url = _validate_https_url(resolved_url, label="webhook")
        if not resolved_events:
            raise InvalidOpenBankingRequestError(
                "Oppgi minst en hendelsestype for webhook-abonnementet."
            )
        sub_seg = _safe_path_segment(subscription_id, label="abonnement-ID")
        raw, req_id = await self._request(
            "PATCH",
            f"/api/webhooks/subscription/{sub_seg}",
            action_nb="oppdatering av webhook-abonnement",
            json_body={
                "targetUrl": safe_url,
                "eventTypes": resolved_events,
            },
        )
        return self._parse_webhook_subscription(raw, req_id)

    async def delete_webhook_subscription(self, subscription_id: str) -> str | None:
        sub_seg = _safe_path_segment(subscription_id, label="abonnement-ID")
        _, req_id = await self._request(
            "DELETE",
            f"/api/webhooks/subscription/{sub_seg}",
            action_nb="sletting av webhook-abonnement",
            expect_no_content=True,
        )
        return req_id

    async def rotate_webhook_secret(self, subscription_id: str) -> ZtlWebhookSecretRotation:
        sub_seg = _safe_path_segment(subscription_id, label="abonnement-ID")
        raw, req_id = await self._request(
            "POST",
            f"/api/webhooks/subscription/{sub_seg}/rotate-secret",
            action_nb="rotasjon av signeringshemmelighet for webhook",
        )
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("signingSecret"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte ikke en gyldig signeringshemmelighet for webhook."
            )
        return ZtlWebhookSecretRotation(
            subscription_id=str(raw["id"]).strip(),
            signing_secret=str(raw["signingSecret"]).strip(),
            ztl_request_id=req_id,
        )

    async def rotate_webhook_bearer_token(
        self, subscription_id: str, *, bearer_token: str
    ) -> ZtlWebhookSubscription:
        cleaned = bearer_token.strip()
        if not cleaned:
            raise InvalidOpenBankingRequestError("Bearer-token for webhook kan ikke være tomt.")
        sub_seg = _safe_path_segment(subscription_id, label="abonnement-ID")
        raw, req_id = await self._request(
            "POST",
            f"/api/webhooks/subscription/{sub_seg}/rotate-bearer-token",
            action_nb="rotasjon av bearer-token for webhook",
            json_body={"bearerToken": cleaned},
        )
        return self._parse_webhook_subscription(raw, req_id)

    async def list_webhook_deliveries(
        self,
        subscription_id: str,
        *,
        cursor: str | None = None,
        status: str | None = None,
        from_at: datetime | None = None,
        to_at: datetime | None = None,
        limit: int | None = None,
    ) -> ZtlWebhookDeliveryPage:
        params: dict[str, str] = {}
        if cursor:
            params["cursor"] = cursor
        if status:
            params["status"] = status.strip().upper()
        if from_at is not None:
            params["from"] = as_utc(from_at).isoformat()
        if to_at is not None:
            params["to"] = as_utc(to_at).isoformat()
        if limit is not None:
            params["limit"] = str(max(1, min(limit, 100)))
        sub_seg = _safe_path_segment(subscription_id, label="abonnement-ID")
        raw, req_id = await self._request(
            "GET",
            f"/api/webhooks/subscription/{sub_seg}/deliveries",
            action_nb="henting av webhook-leveringer",
            params=params or None,
        )
        if not isinstance(raw, dict) or not isinstance(raw.get("deliveries"), list):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig leveringssvar for webhook."
            )
        deliveries = tuple(self._parse_webhook_delivery(item) for item in raw["deliveries"])
        next_cursor = str(raw["nextCursor"]).strip() if raw.get("nextCursor") else None
        return ZtlWebhookDeliveryPage(
            deliveries=deliveries,
            next_cursor=next_cursor,
            ztl_request_id=req_id,
        )

    async def get_webhook_delivery(
        self, subscription_id: str, delivery_id: str
    ) -> ZtlWebhookDeliveryDetail:
        sub_seg = _safe_path_segment(subscription_id, label="abonnement-ID")
        del_seg = _safe_path_segment(delivery_id, label="leverings-ID")
        raw, req_id = await self._request(
            "GET",
            f"/api/webhooks/subscription/{sub_seg}/deliveries/{del_seg}",
            action_nb="oppslag på webhook-levering",
        )
        if not isinstance(raw, dict) or not isinstance(raw.get("delivery"), dict):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig leveringssvar for webhook."
            )
        delivery = self._parse_webhook_delivery(raw["delivery"])
        payload_raw = raw.get("payload")
        payload: dict[str, Any] = dict(payload_raw) if isinstance(payload_raw, dict) else {}
        attempts: list[ZtlWebhookDeliveryAttempt] = []
        for att in raw.get("attempts") or []:
            if not isinstance(att, dict):
                continue
            rc_raw = att.get("responseCode")
            attempts.append(
                ZtlWebhookDeliveryAttempt(
                    attempt_number=int(att.get("attemptNumber") or 0),
                    started_at=_parse_datetime(att.get("startedAt")),
                    completed_at=_parse_datetime(att.get("completedAt")),
                    target_url=str(att["targetUrl"]).strip() if att.get("targetUrl") else None,
                    response_code=int(rc_raw) if isinstance(rc_raw, int) else None,
                    error=str(att["error"]).strip() if att.get("error") else None,
                )
            )
        retries: list[ZtlWebhookDeliveryRetryRecord] = []
        for ret in raw.get("retries") or []:
            if not isinstance(ret, dict) or not ret.get("id"):
                continue
            retries.append(
                ZtlWebhookDeliveryRetryRecord(
                    retry_id=str(ret["id"]).strip(),
                    requested_at=_parse_datetime(ret.get("requestedAt")),
                )
            )
        return ZtlWebhookDeliveryDetail(
            delivery=delivery,
            payload=payload,
            attempts=tuple(attempts),
            retries=tuple(retries),
            ztl_request_id=req_id,
        )

    async def retry_webhook_delivery(
        self, subscription_id: str, delivery_id: str
    ) -> ZtlWebhookRetryResult:
        sub_seg = _safe_path_segment(subscription_id, label="abonnement-ID")
        del_seg = _safe_path_segment(delivery_id, label="leverings-ID")
        raw, req_id = await self._request(
            "POST",
            f"/api/webhooks/subscription/{sub_seg}/deliveries/{del_seg}/retry",
            action_nb="nytt forsøk på webhook-levering",
        )
        res_id = (
            str(raw["deliveryId"]).strip()
            if isinstance(raw, dict) and raw.get("deliveryId")
            else delivery_id.strip()
        )
        return ZtlWebhookRetryResult(delivery_id=res_id, ztl_request_id=req_id)

    async def test_webhook_subscription(self, subscription_id: str) -> ZtlWebhookTestResult:
        sub_seg = _safe_path_segment(subscription_id, label="abonnement-ID")
        raw, req_id = await self._request(
            "POST",
            f"/api/webhooks/subscription/{sub_seg}/test",
            action_nb="testing av webhook-abonnement",
        )
        if not isinstance(raw, dict) or not raw.get("deliveryId") or "succeeded" not in raw:
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig testsvar for webhook."
            )
        return ZtlWebhookTestResult(
            delivery_id=str(raw["deliveryId"]).strip(),
            succeeded=bool(raw["succeeded"]),
            error=str(raw["error"]).strip() if raw.get("error") else None,
            ztl_request_id=req_id,
        )
