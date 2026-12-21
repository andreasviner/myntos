"""SumUp adapter: card/cash POS transactions, payouts, and VAT-exempt fees.

Uses a SumUp API key (``sup_sk_...`` Bearer token, available directly in the
SumUp Developer Dashboard) or OAuth 2.0 when platform ``SUMUP_CLIENT_ID`` /
``SUMUP_CLIENT_SECRET`` are configured.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from myntos.core.config import Settings
from myntos.domain.koblinger.adapters.base import (
    BaseConnectorAdapter,
    ConnectionTestResult,
    ConnectorFieldSpec,
    ConnectorManifest,
    fetch_bounded_bytes,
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
    quantize_money,
)
from myntos.domain.koblinger.errors import (
    ConnectorAuthError,
    ConnectorOAuthNotConfiguredError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
)

_SUMUP_API_BASE = "https://api.sumup.com"
_MERCHANT_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _validate_merchant_code(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if not _MERCHANT_CODE_RE.fullmatch(cleaned):
        raise InvalidConnectorConfigError(
            "ugyldig Merchant Code (kun bokstaver, tall, bindestrek og understrek, maks 64 tegn)"
        )
    return cleaned


class SumUpAdapter(BaseConnectorAdapter):
    """Translates SumUp payouts and transaction history into canonical settlement events."""

    manifest = ConnectorManifest(
        slug="sumup",
        name="SumUp",
        category=ConnectorCategory.KASSASYSTEM,
        monogram="SU",
        tagline_nb="Utbetalinger, korttransaksjoner og gebyrer fra SumUp.",
        tagline_en="Payouts, card transactions, and fees from SumUp.",
        description_nb=(
            "Henter utbetalinger og transaksjoner fra SumUp og skiller ut SumUp-gebyrer "
            "mva-fritt på konto 7770."
        ),
        description_en=(
            "Fetches payouts and transactions from SumUp and splits SumUp fees VAT-exempt "
            "to account 7770."
        ),
        setup_steps_nb=(
            "Logg inn på developer.sumup.com og opprett en API-nøkkel (sup_sk_...).",
            "Valgfritt: finn Merchant Code i SumUp-profilen din (hentes ellers automatisk).",
            "Lim inn API-nøkkelen her og trykk Koble til.",
        ),
        setup_steps_en=(
            "Sign in at developer.sumup.com and create an API key (sup_sk_...).",
            "Optionally note your Merchant Code (otherwise detected automatically).",
            "Paste the API key below and click Connect.",
        ),
        auth_modes=(AuthMode.API_KEY, AuthMode.OAUTH2),
        supports_polling=True,
        supports_webhooks=False,
        default_event_kind=EventKind.SETTLEMENT,
        credential_fields=(
            ConnectorFieldSpec(
                key="api_key",
                label_nb="SumUp API-nøkkel",
                label_en="SumUp API key",
                kind="secret",
                required=True,
                placeholder="sup_sk_...",
            ),
        ),
        config_fields=(
            ConnectorFieldSpec(
                key="merchant_code",
                label_nb="Merchant Code (valgfritt)",
                label_en="Merchant Code (optional)",
                kind="text",
                required=False,
                placeholder="M1234567",
                help_nb="La stå tomt for å bruke hovedprofilen på API-nøkkelen.",
                help_en="Leave empty to use the primary merchant profile on the API key.",
            ),
        ),
    )

    def oauth_configured(self, settings: Settings) -> bool:
        return bool(
            settings.sumup_client_id.strip()
            and settings.sumup_client_secret.get_secret_value().strip()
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
        if cfg.get("merchant_code"):
            cfg["merchant_code"] = _validate_merchant_code(str(cfg["merchant_code"]))
        return creds, cfg

    def _headers(self, credentials: dict[str, Any]) -> dict[str, str]:
        token = require_non_empty(credentials, "api_key", label="SumUp API-nøkkel")
        return {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    async def test_connection(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> ConnectionTestResult:
        del config
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "GET",
            f"{_SUMUP_API_BASE}/v0.1/me",
            provider_name="SumUp",
            headers=self._headers(credentials),
        )
        if status_code in {401, 403}:
            raise ConnectorAuthError("SumUp avviste API-nøkkelen")
        if status_code >= 400:
            raise ConnectorSyncError(f"SumUp svarte med HTTP {status_code}")
        payload = parse_decimal_json(raw_body, provider_name="SumUp")
        profile = payload.get("merchant_profile") if isinstance(payload, dict) else {}
        if not isinstance(profile, dict):
            profile = {}
        mcode = str(profile.get("merchant_code") or "")
        cname = str(profile.get("company_name") or "SumUp")
        return ConnectionTestResult(
            ok=True,
            message_nb=f"Tilkoblet SumUp ({cname}).",
            message_en=f"Connected to SumUp ({cname}).",
            account_label=f"{cname} ({mcode})" if mcode else cname,
            details={"merchant_code": mcode},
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
        headers = self._headers(credentials)
        merchant_code = _validate_merchant_code(str(config.get("merchant_code") or ""))
        tx_url = (
            f"{_SUMUP_API_BASE}/v2.1/merchants/{quote(merchant_code, safe='')}/transactions/history"
            if merchant_code
            else f"{_SUMUP_API_BASE}/v0.1/me/transactions/history"
        )
        start_utc, end_utc = oslo_date_range_to_utc(since, until)
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "GET",
            tx_url,
            provider_name="SumUp",
            headers=headers,
            params={
                "oldest_time": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "newest_time": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "limit": 500,
            },
        )
        if status_code in {401, 403}:
            raise ConnectorAuthError("SumUp avviste tilgang til transaksjonshistorikk")
        if status_code >= 400:
            raise ConnectorSyncError(f"SumUp transactions ga HTTP {status_code}")

        payload = parse_decimal_json(raw_body, provider_name="SumUp")
        items = payload.get("items") if isinstance(payload, dict) else []
        if not isinstance(items, list):
            items = []
        truncated = len(items) >= 500
        by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
        for item in items:
            if not isinstance(item, dict):
                continue
            st = str(item.get("status") or "").upper()
            if st not in {"SUCCESSFUL", "REFUNDED"}:
                continue
            ts = item.get("timestamp")
            if not ts:
                continue
            trading_day = to_oslo_date(ts)
            if trading_day < since or trading_day > until:
                continue
            by_day[trading_day].append(item)

        events: list[CanonicalCommerceEvent] = []
        for trading_day in sorted(by_day):
            day_items = by_day[trading_day]
            gross_sales = ZERO
            refunds = ZERO
            fees = ZERO
            currencies: set[str] = set()
            for tx in day_items:
                curr = str(tx.get("currency") or "NOK").upper()
                currencies.add(curr)
                amt = quantize_money(str(tx.get("amount", "0.00")))
                fee = abs(quantize_money(str(tx.get("fee_amount", "0.00"))))
                tx_type = str(tx.get("type") or "PAYMENT").upper()
                if tx_type == "REFUND" or amt < ZERO:
                    refunds += abs(amt)
                else:
                    gross_sales += amt
                fees += fee

            warnings: list[str] = []
            if truncated:
                warnings.append(
                    "SumUp returnerte maks antall transaksjoner (500) i perioden; "
                    "kontroller at dagsoppgjøret er fullstendig før bokføring."
                )
            if len(currencies) > 1:
                warnings.append(
                    f"Oppgjøret inneholder flere valutaer ({', '.join(sorted(currencies))})."
                )
            currency = next(iter(currencies)) if len(currencies) == 1 else "MIXED"
            net_sales = gross_sales - refunds
            net_payout = net_sales - fees
            if net_sales == ZERO and fees == ZERO:
                continue
            events.append(
                CanonicalCommerceEvent(
                    external_event_id=f"sumup_day_{trading_day.isoformat()}",
                    kind=EventKind.SETTLEMENT,
                    provider=self.manifest.slug,
                    event_date=trading_day,
                    reference=f"SU-{trading_day:%Y%m%d}",
                    description=(
                        f"SumUp oppgjør {trading_day:%d.%m.%Y} ({len(day_items)} transaksjoner)"
                    ),
                    currency=currency,
                    gross_sales=gross_sales,
                    refunds=refunds,
                    fees=fees,
                    net_amount=net_payout,
                    transaction_count=len(day_items),
                    sales_lines=(
                        (
                            CanonicalSaleLine(
                                gross_amount=net_sales,
                                vat_rate_pct=None,
                                description=f"Salg via SumUp ({trading_day:%d.%m.%Y})",
                            ),
                        )
                        if net_sales != ZERO
                        else ()
                    ),
                    fee_lines=(
                        (
                            CanonicalFeeLine(
                                amount=fees, description=f"SumUp-gebyr ({trading_day:%d.%m.%Y})"
                            ),
                        )
                        if fees != ZERO
                        else ()
                    ),
                    payment_lines=(
                        (
                            CanonicalPaymentLine(
                                method="bankkort",
                                amount=net_payout,
                                description=f"SumUp oppgjør ({trading_day:%d.%m.%Y})",
                            ),
                        )
                        if net_payout != ZERO
                        else ()
                    ),
                    warnings=tuple(warnings),
                    needs_review=bool(warnings) or currency != "NOK",
                    raw_metadata={"transaction_count": len(day_items)},
                )
            )
        return events

    def build_oauth_authorize_url(
        self,
        *,
        settings: Settings,
        state: str,
        redirect_uri: str,
        config: dict[str, Any],
    ) -> str:
        del config
        client_id = settings.sumup_client_id.strip()
        if not client_id:
            raise ConnectorOAuthNotConfiguredError("SumUp OAuth er ikke konfigurert")
        params = urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "scope": "transactions.history user.profile_readonly",
                "redirect_uri": redirect_uri,
                "state": state,
            }
        )
        return f"https://api.sumup.com/authorize?{params}"

    async def exchange_oauth_code(
        self,
        *,
        settings: Settings,
        code: str,
        redirect_uri: str,
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> dict[str, Any]:
        del config
        client_id = settings.sumup_client_id.strip()
        client_secret = settings.sumup_client_secret.get_secret_value().strip()
        if not client_id or not client_secret:
            raise ConnectorOAuthNotConfiguredError("SumUp OAuth er ikke konfigurert")
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "POST",
            f"{_SUMUP_API_BASE}/token",
            provider_name="SumUp",
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        if status_code >= 400:
            raise ConnectorAuthError("SumUp avviste OAuth-utvekslingen")
        body = parse_decimal_json(raw_body, provider_name="SumUp")
        if not isinstance(body, dict):
            raise ConnectorAuthError("SumUp returnerte ugyldig OAuth-svar")
        token = str(body.get("access_token") or "").strip()
        if not token:
            raise ConnectorAuthError("SumUp returnerte ingen access_token")
        creds: dict[str, Any] = {"api_key": token}
        if body.get("refresh_token"):
            creds["refresh_token"] = str(body["refresh_token"]).strip()
        return creds
