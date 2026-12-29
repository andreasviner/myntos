"""Klarna Settlements API v1 adapter: payouts, sales, returns, and commission fees.

Uses the merchant's Klarna API username and password (HTTP Basic Auth) against
either the European production host (``https://api.klarna.com``) or Playground
(``https://api.playground.klarna.com``). Converts all Klarna minor-unit amounts
into exact ``Decimal`` kroner.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx

from myntos.core.clock import oslo_today
from myntos.domain.koblinger.adapters.base import (
    BaseConnectorAdapter,
    ConnectionTestResult,
    ConnectorEventBatch,
    ConnectorFieldSpec,
    ConnectorManifest,
    FieldOption,
    fetch_bounded_bytes,
    minor_field,
    parse_decimal_json,
    require_non_empty,
    to_oslo_date,
)
from myntos.domain.koblinger.canonical import (
    MAX_TRANSACTION_COUNT,
    ZERO,
    AuthMode,
    CanonicalCommerceEvent,
    CanonicalFeeLine,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    ConnectorCategory,
    EventKind,
)
from myntos.domain.koblinger.errors import ConnectorAuthError, ConnectorSyncError

_KLARNA_BASE = {
    "eu": "https://api.klarna.com",
    "playground": "https://api.playground.klarna.com",
}
_KLARNA_PAGE_SIZE = 100
_KLARNA_MAX_PAGES = 20


class KlarnaAdapter(BaseConnectorAdapter):
    """Translates Klarna Settlements API payouts into canonical settlement events."""

    manifest = ConnectorManifest(
        slug="klarna",
        name="Klarna",
        category=ConnectorCategory.BETALING,
        monogram="KL",
        tagline_nb="Utbetalinger, salg, returer og Klarna-provisjon.",
        tagline_en="Payouts, sales, returns, and Klarna commission fees.",
        description_nb=(
            "Henter utbetalinger fra Klarna Settlements API og splitter automatisk bruttosalg, "
            "returer og mva-frie transaksjonsgebyrer (konto 7770)."
        ),
        description_en=(
            "Fetches payouts from the Klarna Settlements API and automatically separates gross "
            "sales, returns, and VAT-exempt commission fees (account 7770)."
        ),
        setup_steps_nb=(
            "Logg inn i Klarna Merchant Portal og gå til Settings → Klarna API credentials.",
            "Opprett et sett med API-nøkler (Username og Password) med tilgang til Settlements.",
            "Lim inn brukernavn og passord her og trykk Koble til.",
        ),
        setup_steps_en=(
            "Sign in to the Klarna Merchant Portal and open Settings → Klarna API credentials.",
            "Generate an API credential pair (Username and Password) with Settlements access.",
            "Paste the credentials below and click Connect.",
        ),
        auth_modes=(AuthMode.API_KEY,),
        supports_polling=True,
        supports_webhooks=False,
        default_event_kind=EventKind.SETTLEMENT,
        credential_fields=(
            ConnectorFieldSpec(
                key="api_username",
                label_nb="Klarna API-brukernavn",
                label_en="Klarna API username",
                kind="text",
                required=True,
                placeholder="PK12345_...",
            ),
            ConnectorFieldSpec(
                key="api_password",
                label_nb="Klarna API-passord",
                label_en="Klarna API password",
                kind="secret",
                required=True,
            ),
        ),
        config_fields=(
            ConnectorFieldSpec(
                key="environment",
                label_nb="Miljø",
                label_en="Environment",
                kind="select",
                required=True,
                default="eu",
                options=(
                    FieldOption(
                        "eu", "Produksjon EU (api.klarna.com)", "Production EU (api.klarna.com)"
                    ),
                    FieldOption(
                        "playground",
                        "Test / Playground (api.playground.klarna.com)",
                        "Test / Playground (api.playground.klarna.com)",
                    ),
                ),
            ),
        ),
    )

    def _base_url(self, config: dict[str, Any]) -> str:
        env = str(config.get("environment") or "eu").lower()
        return _KLARNA_BASE.get(env, _KLARNA_BASE["eu"])

    async def test_connection(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> ConnectionTestResult:
        user = require_non_empty(credentials, "api_username", label="Klarna API-brukernavn")
        pw = require_non_empty(credentials, "api_password", label="Klarna API-passord")
        status_code, _ = await fetch_bounded_bytes(
            http_client,
            "GET",
            f"{self._base_url(config)}/settlements/v1/payouts",
            provider_name="Klarna",
            auth=(user, pw),
            params={"size": 1},
        )
        if status_code in {401, 403}:
            raise ConnectorAuthError("Klarna avviste API-brukernavn eller passord")
        if status_code >= 400:
            raise ConnectorSyncError(f"Klarna svarte med HTTP {status_code}")
        env = str(config.get("environment") or "eu").upper()
        return ConnectionTestResult(
            ok=True,
            message_nb=f"Tilkoblet Klarna Settlements API ({env}).",
            message_en=f"Connected to Klarna Settlements API ({env}).",
            account_label=f"Klarna ({env})",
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
        user = require_non_empty(credentials, "api_username", label="Klarna API-brukernavn")
        pw = require_non_empty(credentials, "api_password", label="Klarna API-passord")
        base = self._base_url(config)

        raw_payouts: list[dict[str, Any]] = []
        seen_refs: set[str] = set()
        offset = 0
        truncated = False

        for page in range(1, _KLARNA_MAX_PAGES + 1):
            status_code, raw_body = await fetch_bounded_bytes(
                http_client,
                "GET",
                f"{base}/settlements/v1/payouts",
                provider_name="Klarna",
                auth=(user, pw),
                params={
                    "start_date": f"{since.isoformat()}T00:00:00.000Z",
                    "end_date": f"{until.isoformat()}T23:59:59.999Z",
                    "size": _KLARNA_PAGE_SIZE,
                    "offset": offset,
                },
            )
            if status_code in {401, 403}:
                raise ConnectorAuthError("Klarna avviste tilgang til utbetalinger")
            if status_code >= 400:
                raise ConnectorSyncError(f"Klarna payouts ga HTTP {status_code}")

            payload = parse_decimal_json(raw_body, provider_name="Klarna")
            batch = (payload.get("payouts") or []) if isinstance(payload, dict) else []
            if not isinstance(batch, list) or not batch:
                break
            for entry in batch:
                if not isinstance(entry, dict):
                    continue
                ref_key = str(entry.get("payment_reference") or "").strip()
                if not ref_key or ref_key in seen_refs:
                    continue
                seen_refs.add(ref_key)
                raw_payouts.append(entry)

            pagination = payload.get("pagination") if isinstance(payload, dict) else None
            has_more = False
            if isinstance(pagination, dict):
                if pagination.get("next"):
                    has_more = True
                else:
                    raw_total = pagination.get("total")
                    if raw_total is not None and not isinstance(raw_total, bool):
                        try:
                            if offset + len(batch) < int(raw_total):
                                has_more = True
                        except (ValueError, TypeError, OverflowError):
                            pass
            elif len(batch) >= _KLARNA_PAGE_SIZE:
                has_more = True

            if not has_more:
                break
            if page >= _KLARNA_MAX_PAGES:
                truncated = True
                break
            offset += len(batch)

        events: list[CanonicalCommerceEvent] = []
        for payout in raw_payouts:
            ref = str(payout.get("payment_reference") or "").strip()
            if not ref:
                continue
            currency = str(payout.get("currency_code") or "NOK").upper()
            payout_date = to_oslo_date(payout.get("payout_date") or oslo_today().isoformat())
            raw_totals = payout.get("totals")
            totals = raw_totals if isinstance(raw_totals, dict) else {}

            gross_sales = minor_field(totals, "sale_amount")
            refunds = abs(minor_field(totals, "return_amount"))
            commission = abs(minor_field(totals, "commission_amount"))
            fee_amt = abs(minor_field(totals, "fee_amount"))
            fee_correction = minor_field(totals, "fee_correction_amount")
            fees = commission + fee_amt - fee_correction
            reported_net = minor_field(totals, "settlement_amount")
            net_sales = gross_sales - refunds
            computed_net = net_sales - fees

            warnings: list[str] = []
            if truncated:
                warnings.append(
                    "Klarna nådde maks sidegrense i en henting; "
                    "kontroller at alle utbetalinger i perioden er kommet med."
                )
            if computed_net != reported_net:
                warnings.append(
                    f"Beregnet netto ({computed_net} {currency}) avviker fra Klarnas "
                    f"utbetalingsbeløp ({reported_net} {currency})."
                )
            raw_tx_count = payout.get("transactions_count")
            try:
                tx_count = (
                    0
                    if raw_tx_count is None or isinstance(raw_tx_count, bool)
                    else min(max(0, int(raw_tx_count)), MAX_TRANSACTION_COUNT)
                )
            except (ValueError, TypeError, OverflowError):
                tx_count = 0
            events.append(
                CanonicalCommerceEvent(
                    external_event_id=f"klarna_payout_{ref}",
                    kind=EventKind.SETTLEMENT,
                    provider=self.manifest.slug,
                    event_date=payout_date,
                    reference=ref[:35],
                    description=f"Klarna-oppgjør {ref} ({payout_date:%d.%m.%Y})",
                    currency=currency,
                    gross_sales=gross_sales,
                    refunds=refunds,
                    fees=fees,
                    net_amount=computed_net,
                    transaction_count=tx_count,
                    sales_lines=(
                        (
                            CanonicalSaleLine(
                                gross_amount=net_sales,
                                vat_rate_pct=None,
                                description=f"Salg via Klarna ({ref})",
                            ),
                        )
                        if net_sales != ZERO
                        else ()
                    ),
                    fee_lines=(
                        (CanonicalFeeLine(amount=fees, description=f"Klarna-gebyr ({ref})"),)
                        if fees != ZERO
                        else ()
                    ),
                    payment_lines=(
                        (
                            CanonicalPaymentLine(
                                method="klarna",
                                amount=computed_net,
                                description=f"Utbetaling fra Klarna ({ref})",
                            ),
                        )
                        if computed_net != ZERO
                        else ()
                    ),
                    warnings=tuple(warnings),
                    needs_review=bool(warnings) or currency != "NOK",
                    raw_metadata={"payment_reference": ref},
                )
            )
        return ConnectorEventBatch(events, truncated=truncated)
