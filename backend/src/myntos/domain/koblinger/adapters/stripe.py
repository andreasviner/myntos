"""Stripe adapter: payouts, balance transactions, and signed ``payout.paid`` webhooks.

Uses a read-only Restricted API Key (``rk_live_...`` or ``rk_test_...``) or an
OAuth2 Connect access token so Myntos never needs write access to the merchant's
Stripe account. Every Stripe minor-unit integer amount is converted via
:func:`minor_units_to_decimal` into exact ``Decimal`` kroner.
"""

from __future__ import annotations

import dataclasses
import hashlib
import hmac
import time
from datetime import date
from decimal import InvalidOperation
from typing import Any
from urllib.parse import urlencode

import httpx

from myntos.core.clock import oslo_today
from myntos.core.config import Settings
from myntos.domain.koblinger.adapters.base import (
    BaseConnectorAdapter,
    ConnectionTestResult,
    ConnectorEventBatch,
    ConnectorFieldSpec,
    ConnectorManifest,
    compute_expires_at,
    fetch_bounded_bytes,
    minor_field,
    oslo_date_range_to_utc,
    parse_decimal_json,
    require_non_empty,
    to_oslo_date,
)
from myntos.domain.koblinger.canonical import (
    ZERO,
    AuthMode,
    CanonicalCommerceEvent,
    CanonicalFeeLine,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    ConnectorCategory,
    EventKind,
)
from myntos.domain.koblinger.errors import (
    ConnectorAuthError,
    ConnectorOAuthNotConfiguredError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
)

_STRIPE_API_BASE = "https://api.stripe.com/v1"
_WEBHOOK_TOLERANCE_SECONDS = 300
_STRIPE_MAX_PAYOUT_PAGES = 20
_STRIPE_MAX_TX_PAGES = 50


def _stripe_headers(api_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "Stripe-Version": "2024-06-20",
    }


_MAX_TIMESTAMP_DIGITS = 15
_MAX_STRIPE_SIGNATURES = 10


def _parse_stripe_signature(header_value: str) -> tuple[int, list[str]]:
    timestamp: int | None = None
    signatures: list[str] = []
    for part in header_value.split(","):
        key, _, val = part.strip().partition("=")
        if key == "t":
            if (
                timestamp is not None
                or not val
                or len(val) > _MAX_TIMESTAMP_DIGITS
                or not (val.isascii() and val.isdigit())
            ):
                raise ConnectorAuthError("ugyldig Stripe-Signature-header")
            timestamp = int(val)
        elif key == "v1" and val:
            if len(signatures) >= _MAX_STRIPE_SIGNATURES:
                raise ConnectorAuthError("ugyldig Stripe-Signature-header")
            signatures.append(val.strip().lower())
    if timestamp is None or not signatures:
        raise ConnectorAuthError("ugyldig Stripe-Signature-header")
    return timestamp, signatures


class StripeAdapter(BaseConnectorAdapter):
    """Translates Stripe payouts and balance transactions into canonical settlement events."""

    supports_oauth_refresh = True
    manifest = ConnectorManifest(
        slug="stripe",
        name="Stripe",
        category=ConnectorCategory.BETALING,
        monogram="ST",
        tagline_nb="Utbetalinger, kortgebyrer og refusjoner fra Stripe.",
        tagline_en="Payouts, card fees, and refunds from Stripe.",
        description_nb=(
            "Henter betalte utbetalinger og underliggende balansebevegelser fra Stripe. "
            "Stripe-gebyrer føres automatisk mva-fritt på konto 7770."
        ),
        description_en=(
            "Fetches paid payouts and underlying balance transactions from Stripe. "
            "Stripe fees are automatically posted VAT-exempt to account 7770."
        ),
        setup_steps_nb=(
            (
                "Gå til Developers → API keys i Stripe Dashboard og opprett en "
                "Restricted key (rk_live_...)."
            ),
            "Gi nøkkelen kun lesetilgang (Read) til Payouts, Balance transactions og Account.",
            "Lim inn nøkkelen her, velg standard mva-kode for salget og trykk Koble til.",
        ),
        setup_steps_en=(
            (
                "Open Developers → API keys in Stripe Dashboard and create a "
                "Restricted key (rk_live_...)."
            ),
            "Grant Read-only access to Payouts, Balance transactions, and Account.",
            "Paste the key below, pick the default sales VAT code, and click Connect.",
        ),
        auth_modes=(AuthMode.API_KEY, AuthMode.OAUTH2),
        supports_polling=True,
        supports_webhooks=True,
        default_event_kind=EventKind.SETTLEMENT,
        credential_fields=(
            ConnectorFieldSpec(
                key="api_key",
                label_nb="Stripe Restricted API-nøkkel",
                label_en="Stripe Restricted API key",
                kind="secret",
                required=True,
                placeholder="rk_live_...",
                help_nb=(
                    "Anbefalt: bruk en Restricted key med kun lesetilgang til "
                    "Payouts og Balance transactions."
                ),
                help_en=(
                    "Recommended: use a Restricted key with Read-only access to "
                    "Payouts and Balance transactions."
                ),
            ),
        ),
        config_fields=(),
    )

    def oauth_configured(self, settings: Settings) -> bool:
        return bool(
            settings.stripe_connect_client_id.strip()
            and settings.stripe_connect_client_secret.get_secret_value().strip()
        )

    def validate_inputs(
        self,
        *,
        auth_mode: AuthMode,
        credentials: dict[str, Any],
        config: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        creds, cfg = super().validate_inputs(
            auth_mode=auth_mode, credentials=credentials, config=config
        )
        if auth_mode is AuthMode.API_KEY:
            key = creds.get("api_key", "")
            if not key.startswith(("rk_", "sk_")):
                raise InvalidConnectorConfigError(
                    "Stripe API-nøkkel må starte med «rk_live_», «rk_test_», "
                    "«sk_live_» eller «sk_test_»"
                )
        return creds, cfg

    async def test_connection(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> ConnectionTestResult:
        del config
        api_key = require_non_empty(credentials, "api_key", label="Stripe API-nøkkel")
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "GET",
            f"{_STRIPE_API_BASE}/balance",
            provider_name="Stripe",
            headers=_stripe_headers(api_key),
        )
        if status_code in {401, 403}:
            raise ConnectorAuthError("Stripe avviste API-nøkkelen (sjekk nøkkel og lesetilgang)")
        if status_code >= 400:
            raise ConnectorSyncError(f"Stripe svarte med HTTP {status_code}")
        data = parse_decimal_json(raw_body, provider_name="Stripe")
        livemode = bool(data.get("livemode", False)) if isinstance(data, dict) else False
        mode_label = "Live" if livemode else "Test"
        return ConnectionTestResult(
            ok=True,
            message_nb=f"Tilkoblet Stripe ({mode_label}-modus).",
            message_en=f"Connected to Stripe ({mode_label} mode).",
            account_label=f"Stripe ({mode_label})",
            details={"livemode": livemode},
        )

    async def _fetch_payout_transactions(
        self,
        *,
        api_key: str,
        payout_id: str,
        http_client: httpx.AsyncClient,
    ) -> tuple[list[dict[str, Any]], bool]:
        txs: list[dict[str, Any]] = []
        starting_after: str | None = None
        seen_cursors: set[str] = set()
        truncated = False
        for page in range(1, _STRIPE_MAX_TX_PAGES + 1):
            params: dict[str, Any] = {"payout": payout_id, "limit": 100}
            if starting_after:
                params["starting_after"] = starting_after
            status_code, raw_body = await fetch_bounded_bytes(
                http_client,
                "GET",
                f"{_STRIPE_API_BASE}/balance_transactions",
                provider_name="Stripe",
                headers=_stripe_headers(api_key),
                params=params,
            )
            if status_code in {401, 403}:
                raise ConnectorAuthError("Stripe avviste tilgang til balance_transactions")
            if status_code >= 400:
                raise ConnectorSyncError(f"Stripe balance_transactions ga HTTP {status_code}")
            body = parse_decimal_json(raw_body, provider_name="Stripe")
            batch = (body.get("data") or []) if isinstance(body, dict) else []
            if isinstance(batch, list):
                txs.extend(tx for tx in batch if isinstance(tx, dict))
            has_more = bool(isinstance(body, dict) and body.get("has_more"))
            if not has_more or not batch:
                break
            next_cursor = (
                str(batch[-1].get("id") or "").strip() if isinstance(batch[-1], dict) else ""
            )
            if not next_cursor or next_cursor in seen_cursors or page >= _STRIPE_MAX_TX_PAGES:
                truncated = True
                break
            seen_cursors.add(next_cursor)
            starting_after = next_cursor
        return txs, truncated

    def _translate_payout(
        self,
        payout: dict[str, Any],
        transactions: list[dict[str, Any]],
        *,
        tx_truncated: bool = False,
    ) -> CanonicalCommerceEvent:
        payout_id = str(payout["id"])
        currency = str(payout.get("currency") or "nok").upper()
        arrival = payout.get("arrival_date") or payout.get("created")
        event_date = to_oslo_date(arrival) if arrival is not None else oslo_today()
        reported_net = minor_field(payout, "amount")

        gross_sales = ZERO
        refunds = ZERO
        fees = ZERO
        tx_count = 0
        warnings: list[str] = []

        for tx in transactions:
            tx_type = str(tx.get("type") or "").lower()
            if tx_type == "payout":
                continue
            tx_count += 1
            amt = minor_field(tx, "amount")
            fee = minor_field(tx, "fee")
            fees += fee
            if tx_type in {"charge", "payment"}:
                if amt >= ZERO:
                    gross_sales += amt
                else:
                    refunds += -amt
            elif tx_type in {"refund", "payment_refund", "adjustment"}:
                if amt < ZERO:
                    refunds += -amt
                else:
                    gross_sales += amt
            elif tx_type == "stripe_fee":
                fees += -amt
            else:
                # Disputes / other adjustments reflected cleanly in net sales or refunds.
                if amt >= ZERO:
                    gross_sales += amt
                else:
                    refunds += -amt
                warnings.append(
                    f"Uvanlig Stripe-transaksjonstype «{tx_type}» inkludert i oppgjøret."
                )

        # Fallback when webhook payload has no transaction breakdown yet.
        if not transactions and reported_net != ZERO:
            gross_sales = max(reported_net, ZERO)
            refunds = max(-reported_net, ZERO)
            warnings.append(
                "Utbetalingen kom uten transaksjonsdetaljer (gebyrer kan mangle). "
                "Kjør synkronisering for full gebyrsplitt."
            )

        net_sales = gross_sales - refunds
        computed_net = net_sales - fees
        if tx_truncated:
            warnings.append(
                "Stripe nådde maks sidegrense for balansebevegelser i denne utbetalingen; "
                "kontroller at oppgjøret er fullstendig før bokføring."
            )
        if transactions and computed_net != reported_net:
            warnings.append(
                f"Beregnet netto ({computed_net} {currency}) avviker fra rapportert "
                f"Stripe-utbetaling ({reported_net} {currency})."
            )

        needs_review = bool(warnings) or currency != "NOK"
        sales_lines = (
            (
                CanonicalSaleLine(
                    gross_amount=net_sales,
                    vat_rate_pct=None,
                    suggested_tax_code=None,
                    tax_code_needs_review=False,
                    description=f"Salg via Stripe ({payout_id})",
                ),
            )
            if net_sales != ZERO
            else ()
        )
        fee_lines = (
            (CanonicalFeeLine(amount=fees, description=f"Stripe-gebyr ({payout_id})"),)
            if fees != ZERO
            else ()
        )
        payment_lines = (
            (
                CanonicalPaymentLine(
                    method="bank",
                    amount=computed_net,
                    description=f"Utbetaling fra Stripe ({payout_id})",
                ),
            )
            if computed_net != ZERO
            else ()
        )
        return CanonicalCommerceEvent(
            external_event_id=f"stripe_payout_{payout_id}",
            kind=EventKind.SETTLEMENT,
            provider=self.manifest.slug,
            event_date=event_date,
            reference=payout_id[:35],
            description=f"Stripe-utbetaling {payout_id} ({event_date:%d.%m.%Y})",
            currency=currency,
            gross_sales=gross_sales,
            refunds=refunds,
            fees=fees,
            net_amount=computed_net,
            transaction_count=tx_count,
            sales_lines=sales_lines,
            fee_lines=fee_lines,
            payment_lines=payment_lines,
            warnings=tuple(dict.fromkeys(warnings)),
            needs_review=needs_review,
            raw_metadata={"payout_id": payout_id, "status": payout.get("status")},
        )

    async def fetch_events(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        since: date,
        until: date,
        http_client: httpx.AsyncClient,
    ) -> list[CanonicalCommerceEvent]:
        del config
        api_key = require_non_empty(credentials, "api_key", label="Stripe API-nøkkel")
        start_utc, end_utc = oslo_date_range_to_utc(since, until)
        gte = int(start_utc.timestamp())
        lte = int(end_utc.timestamp()) - 1

        payouts: list[dict[str, Any]] = []
        seen_payout_ids: set[str] = set()
        starting_after: str | None = None
        seen_cursors: set[str] = set()
        payouts_truncated = False

        for page in range(1, _STRIPE_MAX_PAYOUT_PAGES + 1):
            params: dict[str, Any] = {
                "status": "paid",
                "arrival_date[gte]": gte,
                "arrival_date[lte]": lte,
                "limit": 100,
            }
            if starting_after:
                params["starting_after"] = starting_after
            status_code, raw_body = await fetch_bounded_bytes(
                http_client,
                "GET",
                f"{_STRIPE_API_BASE}/payouts",
                provider_name="Stripe",
                headers=_stripe_headers(api_key),
                params=params,
            )
            if status_code in {401, 403}:
                raise ConnectorAuthError("Stripe avviste tilgang til utbetalinger (payouts)")
            if status_code >= 400:
                raise ConnectorSyncError(f"Stripe payouts ga HTTP {status_code}")

            payload = parse_decimal_json(raw_body, provider_name="Stripe")
            batch = (payload.get("data") or []) if isinstance(payload, dict) else []
            if isinstance(batch, list):
                for payout in batch:
                    if not isinstance(payout, dict):
                        continue
                    pid = str(payout.get("id") or "").strip()
                    if not pid or pid in seen_payout_ids:
                        continue
                    seen_payout_ids.add(pid)
                    payouts.append(payout)
            has_more = bool(isinstance(payload, dict) and payload.get("has_more"))
            if not has_more or not batch:
                break
            next_cursor = (
                str(batch[-1].get("id") or "").strip() if isinstance(batch[-1], dict) else ""
            )
            if not next_cursor or next_cursor in seen_cursors or page >= _STRIPE_MAX_PAYOUT_PAGES:
                payouts_truncated = True
                break
            seen_cursors.add(next_cursor)
            starting_after = next_cursor

        events: list[CanonicalCommerceEvent] = []
        any_tx_truncated = False
        for payout in payouts:
            payout_id = str(payout["id"])
            txs, tx_truncated = await self._fetch_payout_transactions(
                api_key=api_key, payout_id=payout_id, http_client=http_client
            )
            if tx_truncated:
                any_tx_truncated = True
            events.append(self._translate_payout(payout, txs, tx_truncated=tx_truncated))

        if payouts_truncated:
            trunc_warn = (
                "Stripe nådde maks sidegrense for utbetalinger i perioden; "
                "kontroller at alle utbetalinger er kommet med før bokføring."
            )
            events = [
                dataclasses.replace(ev, warnings=(*ev.warnings, trunc_warn), needs_review=True)
                for ev in events
            ]
        return ConnectorEventBatch(events, truncated=payouts_truncated or any_tx_truncated)

    def verify_and_parse_webhook(
        self,
        *,
        headers: dict[str, str],
        raw_body: bytes,
        webhook_secret: str,
        credentials: dict[str, Any],
        config: dict[str, Any],
    ) -> list[CanonicalCommerceEvent]:
        del credentials, config
        sig_header = headers.get("stripe-signature") or ""
        if not sig_header:
            raise ConnectorAuthError("mangler Stripe-Signature-header")
        ts, sigs = _parse_stripe_signature(sig_header)
        if abs(int(time.time()) - ts) > _WEBHOOK_TOLERANCE_SECONDS:
            raise ConnectorAuthError("Stripe webhook-tidsstempel er utenfor tillatt vindu")
        signed_payload = f"{ts}.".encode() + raw_body
        expected = (
            hmac.new(webhook_secret.encode("utf-8"), signed_payload, hashlib.sha256)
            .hexdigest()
            .encode("ascii")
        )
        if not any(hmac.compare_digest(expected, candidate.encode("utf-8")) for candidate in sigs):
            raise ConnectorAuthError("ugyldig Stripe webhook-signatur")

        try:
            payload = parse_decimal_json(raw_body, provider_name="Stripe")
        except ConnectorSyncError as err:
            raise InvalidConnectorConfigError("ugyldig JSON i Stripe webhook") from err
        if not isinstance(payload, dict) or payload.get("type") != "payout.paid":
            return []
        data_obj = payload.get("data")
        payout = data_obj.get("object") if isinstance(data_obj, dict) else None
        if not isinstance(payout, dict) or not payout.get("id"):
            return []
        try:
            return [self._translate_payout(payout, [])]
        except (
            ValueError,
            InvalidOperation,
            KeyError,
            TypeError,
            AttributeError,
            OverflowError,
            OSError,
        ) as err:
            raise InvalidConnectorConfigError("ugyldig utbetalingsdata i Stripe webhook") from err

    def build_oauth_authorize_url(
        self,
        *,
        settings: Settings,
        state: str,
        redirect_uri: str,
        config: dict[str, Any],
    ) -> str:
        del config
        client_id = settings.stripe_connect_client_id.strip()
        if not client_id:
            raise ConnectorOAuthNotConfiguredError("Stripe OAuth er ikke konfigurert")
        params = urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "scope": "read_only",
                "state": state,
                "redirect_uri": redirect_uri,
            }
        )
        return f"https://connect.stripe.com/oauth/authorize?{params}"

    async def exchange_oauth_code(
        self,
        *,
        settings: Settings,
        code: str,
        redirect_uri: str,
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> dict[str, Any]:
        del redirect_uri, config
        client_secret = settings.stripe_connect_client_secret.get_secret_value().strip()
        if not settings.stripe_connect_client_id.strip() or not client_secret:
            raise ConnectorOAuthNotConfiguredError("Stripe OAuth er ikke konfigurert")
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "POST",
            "https://connect.stripe.com/oauth/token",
            provider_name="Stripe",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_secret": client_secret,
            },
        )
        if status_code >= 400:
            raise ConnectorAuthError("Stripe avviste OAuth-utvekslingen")
        body = parse_decimal_json(raw_body, provider_name="Stripe")
        if not isinstance(body, dict):
            raise ConnectorAuthError("Stripe returnerte ugyldig OAuth-svar")
        token = str(body.get("access_token") or "").strip()
        if not token:
            raise ConnectorAuthError("Stripe returnerte ingen access_token")
        creds: dict[str, Any] = {"api_key": token}
        if body.get("refresh_token"):
            creds["refresh_token"] = str(body["refresh_token"]).strip()
        expires_at = compute_expires_at(body.get("expires_in"))
        if expires_at is not None:
            creds["expires_at"] = expires_at
        return creds

    async def refresh_oauth_token(
        self,
        *,
        settings: Settings,
        credentials: dict[str, Any],
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> dict[str, Any]:
        del config
        client_secret = settings.stripe_connect_client_secret.get_secret_value().strip()
        if not settings.stripe_connect_client_id.strip() or not client_secret:
            raise ConnectorOAuthNotConfiguredError("Stripe OAuth er ikke konfigurert")
        refresh_token = require_non_empty(credentials, "refresh_token", label="refresh_token")
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "POST",
            "https://connect.stripe.com/oauth/token",
            provider_name="Stripe",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_secret": client_secret,
            },
        )
        if status_code in {400, 401, 403}:
            raise ConnectorAuthError("Stripe avviste fornyelse av OAuth-token (koble til på nytt)")
        if status_code >= 400:
            raise ConnectorSyncError(f"Stripe OAuth-fornyelse ga HTTP {status_code}")
        body = parse_decimal_json(raw_body, provider_name="Stripe")
        if not isinstance(body, dict):
            raise ConnectorAuthError("Stripe returnerte ugyldig OAuth-svar")
        token = str(body.get("access_token") or "").strip()
        if not token:
            raise ConnectorAuthError("Stripe returnerte ingen access_token")
        rotated_refresh = str(body.get("refresh_token") or "").strip() or refresh_token
        creds: dict[str, Any] = {"api_key": token, "refresh_token": rotated_refresh}
        expires_at = compute_expires_at(body.get("expires_in"))
        if expires_at is not None:
            creds["expires_at"] = expires_at
        return creds
