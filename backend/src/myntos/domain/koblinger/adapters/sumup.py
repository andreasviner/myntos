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
from urllib.parse import parse_qsl, quote, urlencode, urlparse

import httpx

from myntos.core.config import Settings
from myntos.domain.koblinger.adapters.base import (
    BaseConnectorAdapter,
    ConnectionTestResult,
    ConnectorEventBatch,
    ConnectorFieldSpec,
    ConnectorManifest,
    compute_expires_at,
    fetch_bounded_bytes,
    money_field,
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

_SUMUP_API_BASE = "https://api.sumup.com"
_SUMUP_API_HOST = "api.sumup.com"
_SUMUP_PAGE_LIMIT = 500
_SUMUP_MAX_PAGES = 20
_MERCHANT_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _extract_sumup_next_params(links: Any) -> list[tuple[str, str]] | None:
    """Extract validated query params from SumUp's ``links`` array for ``rel="next"``."""
    if not isinstance(links, list):
        return None
    for entry in links:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("rel") or "").strip().lower() != "next":
            continue
        href = str(entry.get("href") or "").strip()
        if not href:
            continue
        parsed = urlparse(href)
        if parsed.scheme or parsed.netloc:
            if (
                parsed.scheme.lower() != "https"
                or (parsed.hostname or "").lower() != _SUMUP_API_HOST
                or parsed.port is not None
                or parsed.username is not None
                or parsed.password is not None
                or parsed.fragment
            ):
                raise ConnectorSyncError("SumUp returnerte en ugyldig pagineringslenke")
            query_str = parsed.query
        elif "?" in href:
            query_str = parsed.query
        else:
            query_str = href.split("#", 1)[0].lstrip("?")
        params = parse_qsl(query_str, keep_blank_values=False)
        if params:
            return params
    return None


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

    supports_oauth_refresh = True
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
                resets_sync_cursor=True,
            ),
        ),
        settles_per_day=True,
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
        items: list[dict[str, Any]] = []
        seen_item_ids: set[str] = set()
        seen_queries: set[tuple[tuple[str, str], ...]] = set()
        next_params: list[tuple[str, str]] = [
            ("oldest_time", start_utc.strftime("%Y-%m-%dT%H:%M:%SZ")),
            ("newest_time", end_utc.strftime("%Y-%m-%dT%H:%M:%SZ")),
            ("limit", str(_SUMUP_PAGE_LIMIT)),
        ]
        truncated = False

        for page in range(1, _SUMUP_MAX_PAGES + 1):
            status_code, raw_body = await fetch_bounded_bytes(
                http_client,
                "GET",
                tx_url,
                provider_name="SumUp",
                headers=headers,
                params=next_params,
            )
            if status_code in {401, 403}:
                raise ConnectorAuthError("SumUp avviste tilgang til transaksjonshistorikk")
            if status_code >= 400:
                raise ConnectorSyncError(f"SumUp transactions ga HTTP {status_code}")

            payload = parse_decimal_json(raw_body, provider_name="SumUp")
            batch = payload.get("items") if isinstance(payload, dict) else []
            if not isinstance(batch, list):
                batch = []
            for entry in batch:
                if not isinstance(entry, dict):
                    continue
                item_id = str(entry.get("id") or entry.get("transaction_code") or "").strip()
                if item_id:
                    if item_id in seen_item_ids:
                        continue
                    seen_item_ids.add(item_id)
                items.append(entry)

            links = payload.get("links") if isinstance(payload, dict) else None
            candidate_params = _extract_sumup_next_params(links)
            if not candidate_params:
                if links is None and len(batch) >= _SUMUP_PAGE_LIMIT:
                    truncated = True
                break
            query_key = tuple(candidate_params)
            if query_key in seen_queries or page >= _SUMUP_MAX_PAGES:
                truncated = True
                break
            seen_queries.add(query_key)
            next_params = candidate_params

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
                amt = money_field(tx, "amount")
                fee = money_field(tx, "fee_amount")
                tx_type = str(tx.get("type") or "PAYMENT").upper()
                if tx_type == "REFUND" or amt < ZERO:
                    refunds += abs(amt)
                else:
                    gross_sales += amt
                fees += fee

            warnings: list[str] = []
            if truncated:
                warnings.append(
                    "SumUp nådde maks sidegrense i perioden; "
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
        return ConnectorEventBatch(events, truncated=truncated)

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
        client_id = settings.sumup_client_id.strip()
        client_secret = settings.sumup_client_secret.get_secret_value().strip()
        if not client_id or not client_secret:
            raise ConnectorOAuthNotConfiguredError("SumUp OAuth er ikke konfigurert")
        refresh_token = require_non_empty(credentials, "refresh_token", label="refresh_token")
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "POST",
            f"{_SUMUP_API_BASE}/token",
            provider_name="SumUp",
            data={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
            },
        )
        if status_code in {400, 401, 403}:
            raise ConnectorAuthError("SumUp avviste fornyelse av OAuth-token (koble til på nytt)")
        if status_code >= 400:
            raise ConnectorSyncError(f"SumUp OAuth-fornyelse ga HTTP {status_code}")
        body = parse_decimal_json(raw_body, provider_name="SumUp")
        if not isinstance(body, dict):
            raise ConnectorAuthError("SumUp returnerte ugyldig OAuth-svar")
        token = str(body.get("access_token") or "").strip()
        if not token:
            raise ConnectorAuthError("SumUp returnerte ingen access_token")
        rotated_refresh = str(body.get("refresh_token") or "").strip() or refresh_token
        creds: dict[str, Any] = {"api_key": token, "refresh_token": rotated_refresh}
        expires_at = compute_expires_at(body.get("expires_in"))
        if expires_at is not None:
            creds["expires_at"] = expires_at
        return creds
