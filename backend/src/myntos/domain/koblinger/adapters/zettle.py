"""Zettle by PayPal adapter: multi-VAT POS daily sales (Z-reports) and payout fees.

Supports Zettle's Self-Service API key (JWT assertion exchanged for a short-lived
bearer token via ``https://oauth.zettle.com/token``, usable immediately by any
Norwegian merchant with zero partner approval) as well as standard OAuth 2.0 when
platform ``ZETTLE_CLIENT_ID`` / ``ZETTLE_CLIENT_SECRET`` are configured.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode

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
    minor_field,
    oslo_date_range_to_utc,
    parse_decimal_json,
    require_non_empty,
    to_oslo_date,
)
from myntos.domain.koblinger.canonical import (
    MAX_COMMERCE_MONEY,
    ZERO,
    AuthMode,
    CanonicalCommerceEvent,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    ConnectorCategory,
    EventKind,
    SaleLineCategory,
)
from myntos.domain.koblinger.errors import (
    ConnectorAuthError,
    ConnectorOAuthNotConfiguredError,
    ConnectorSyncError,
)

_ZETTLE_OAUTH_URL = "https://oauth.zettle.com/token"
_ZETTLE_PURCHASE_URL = "https://purchase.izettle.com/purchases/v2"
_ZETTLE_ORG_URL = "https://oauth.zettle.com/users/self"
_ZETTLE_PAGE_LIMIT = 1000
_ZETTLE_MAX_PAGES = 20
_ZETTLE_REL_NEXT_RE = re.compile(r'\brel\s*=\s*"?next"?(?:\s*;|\s*$)', re.IGNORECASE)


def _zettle_has_next_link(link_urls: Any) -> bool:
    if not isinstance(link_urls, list):
        return False
    return any(
        isinstance(entry, str) and bool(_ZETTLE_REL_NEXT_RE.search(entry)) for entry in link_urls
    )


def _zettle_payment_method(raw_type: str) -> str:
    t = raw_type.upper()
    if "CASH" in t:
        return "kontant"
    if "VIPPS" in t:
        return "vipps"
    if "GIFT" in t:
        return "gavekort"
    if "KLARNA" in t:
        return "klarna"
    return "bankkort"


class ZettleAdapter(BaseConnectorAdapter):
    """Translates Zettle POS purchases into multi-VAT daily Z-report canonical events."""

    supports_oauth_refresh = True
    manifest = ConnectorManifest(
        slug="zettle",
        name="Zettle (PayPal)",
        category=ConnectorCategory.KASSASYSTEM,
        monogram="ZT",
        tagline_nb="Daglige kassaoppgjør (Z-rapporter) med mva-satser og betalingsmåter.",
        tagline_en="Daily POS Z-reports with VAT rates and payment methods.",
        description_nb=(
            "Henter salg fra Zettle Purchase API v2 og bygger daglige kassaoppgjør fordelt på "
            "eksakte mva-satser (25 %, 15 %, 12 %, 0 %) og betalingsmåter "
            "(kort, kontant, Vipps, gavekort)."
        ),
        description_en=(
            "Fetches sales from Zettle Purchase API v2 and builds daily Z-reports split by exact "
            "VAT rates (25%, 15%, 12%, 0%) and payment channels (card, cash, Vipps, gift card)."
        ),
        setup_steps_nb=(
            "Åpne my.zettle.com → Integrasjoner → API-nøkler og opprett en ny API-nøkkel.",
            "Gi nøkkelen lesetilgang til kjøp (READ:PURCHASE) og finans (READ:FINANCE).",
            "Kopier Client ID og API-nøkkelen (JWT) inn her og trykk Koble til.",
        ),
        setup_steps_en=(
            "Open my.zettle.com → Integrations → API keys and create a new API key.",
            "Grant read access to purchases (READ:PURCHASE) and finance (READ:FINANCE).",
            "Paste the Client ID and API key (JWT) below and click Connect.",
        ),
        auth_modes=(AuthMode.API_KEY, AuthMode.OAUTH2),
        supports_polling=True,
        supports_webhooks=False,
        default_event_kind=EventKind.DAILY_SALES,
        credential_fields=(
            ConnectorFieldSpec(
                key="client_id",
                label_nb="Zettle Client ID",
                label_en="Zettle Client ID",
                kind="text",
                required=True,
            ),
            ConnectorFieldSpec(
                key="api_key",
                label_nb="Zettle API-nøkkel (JWT assertion)",
                label_en="Zettle API key (JWT assertion)",
                kind="secret",
                required=True,
            ),
        ),
        config_fields=(),
    )

    def oauth_configured(self, settings: Settings) -> bool:
        return bool(
            settings.zettle_client_id.strip()
            and settings.zettle_client_secret.get_secret_value().strip()
        )

    async def _exchange_token(
        self,
        *,
        credentials: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> str:
        # Support direct OAuth access token if present, otherwise exchange self-service JWT key.
        direct_token = str(credentials.get("access_token") or "").strip()
        if direct_token and not credentials.get("api_key"):
            return direct_token
        client_id = require_non_empty(credentials, "client_id", label="Zettle Client ID")
        assertion = require_non_empty(credentials, "api_key", label="Zettle API-nøkkel")
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "POST",
            _ZETTLE_OAUTH_URL,
            provider_name="Zettle",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "client_id": client_id,
                "assertion": assertion,
            },
        )
        if status_code in {400, 401, 403}:
            raise ConnectorAuthError("Zettle avviste Client ID eller API-nøkkel")
        if status_code >= 400:
            raise ConnectorSyncError(f"Zettle OAuth ga HTTP {status_code}")
        token_body = parse_decimal_json(raw_body, provider_name="Zettle")
        token = (
            str(token_body.get("access_token") or "").strip()
            if isinstance(token_body, dict)
            else ""
        )
        if not token:
            raise ConnectorAuthError("Zettle returnerte ingen access_token")
        return token

    async def test_connection(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> ConnectionTestResult:
        del config
        token = await self._exchange_token(credentials=credentials, http_client=http_client)
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "GET",
            _ZETTLE_ORG_URL,
            provider_name="Zettle",
            headers={"Authorization": f"Bearer {token}"},
        )
        if status_code in {401, 403}:
            raise ConnectorAuthError("Zettle avviste tilgangstokenet")
        if status_code >= 400:
            raise ConnectorSyncError(f"Zettle svarte med HTTP {status_code}")
        data = parse_decimal_json(raw_body, provider_name="Zettle")
        org_uuid = str(data.get("organizationUuid") or "") if isinstance(data, dict) else ""
        return ConnectionTestResult(
            ok=True,
            message_nb="Tilkoblet Zettle (PayPal).",
            message_en="Connected to Zettle (PayPal).",
            account_label=f"Zettle ({org_uuid[:8]})" if org_uuid else "Zettle",
            details={"organization_uuid": org_uuid},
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
        token = await self._exchange_token(credentials=credentials, http_client=http_client)
        start_utc, end_utc = oslo_date_range_to_utc(since, until)

        purchases: list[dict[str, Any]] = []
        seen_purchase_ids: set[str] = set()
        last_hash: str | None = None
        seen_hashes: set[str] = set()
        truncated = False

        for page in range(1, _ZETTLE_MAX_PAGES + 1):
            params: dict[str, Any] = {
                "startDate": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "endDate": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "limit": _ZETTLE_PAGE_LIMIT,
            }
            if last_hash:
                params["lastPurchaseHash"] = last_hash
            status_code, raw_body = await fetch_bounded_bytes(
                http_client,
                "GET",
                _ZETTLE_PURCHASE_URL,
                provider_name="Zettle",
                headers={"Authorization": f"Bearer {token}"},
                params=params,
            )
            if status_code in {401, 403}:
                raise ConnectorAuthError(
                    "Zettle avviste tilgang til kjøpshistorikk (READ:PURCHASE)"
                )
            if status_code >= 400:
                raise ConnectorSyncError(f"Zettle Purchase API ga HTTP {status_code}")

            payload = parse_decimal_json(raw_body, provider_name="Zettle")
            batch = payload.get("purchases") if isinstance(payload, dict) else []
            if not isinstance(batch, list) or not batch:
                break
            for entry in batch:
                if not isinstance(entry, dict):
                    continue
                pid = str(entry.get("purchaseUUID1") or entry.get("purchaseUUID") or "").strip()
                if pid:
                    if pid in seen_purchase_ids:
                        continue
                    seen_purchase_ids.add(pid)
                purchases.append(entry)

            next_hash = (
                str(payload.get("lastPurchaseHash") or "").strip()
                if isinstance(payload, dict)
                else ""
            )
            has_next = _zettle_has_next_link(
                payload.get("linkUrls") if isinstance(payload, dict) else None
            )
            if not has_next and len(batch) < _ZETTLE_PAGE_LIMIT:
                break
            if not next_hash or next_hash in seen_hashes or page >= _ZETTLE_MAX_PAGES:
                truncated = True
                break
            seen_hashes.add(next_hash)
            last_hash = next_hash

        by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
        for purchase in purchases:
            if not isinstance(purchase, dict):
                continue
            ts = purchase.get("timestamp")
            if not ts:
                continue
            trading_day = to_oslo_date(ts)
            if trading_day < since or trading_day > until:
                continue
            by_day[trading_day].append(purchase)

        events: list[CanonicalCommerceEvent] = []
        for trading_day in sorted(by_day):
            day_purchases = by_day[trading_day]
            sale_buckets: dict[tuple[SaleLineCategory, Decimal], Decimal] = defaultdict(
                lambda: ZERO
            )
            payment_buckets: dict[str, Decimal] = defaultdict(lambda: ZERO)
            gross_sales = ZERO
            refunds = ZERO
            currencies: set[str] = set()

            for purchase in day_purchases:
                curr = str(purchase.get("currency") or "NOK").upper()
                currencies.add(curr)
                is_refund = bool(purchase.get("refund"))

                raw_products = purchase.get("products")
                for prod in raw_products if isinstance(raw_products, list) else ():
                    if not isinstance(prod, dict):
                        continue
                    raw_qty = prod.get("quantity")
                    if raw_qty is None or isinstance(raw_qty, bool):
                        qty = Decimal("1")
                    else:
                        try:
                            qty = Decimal(str(raw_qty).strip())
                        except (InvalidOperation, ValueError) as exc:
                            raise ConnectorSyncError("Zettle returnerte ugyldig antall") from exc
                    if not qty.is_finite() or abs(qty) > Decimal("1000000000"):
                        raise ConnectorSyncError("Zettle returnerte ugyldig antall")
                    unit_price = minor_field(prod, "unitPrice")
                    raw_line_gross = unit_price * qty
                    if abs(raw_line_gross) > MAX_COMMERCE_MONEY:
                        raise ConnectorSyncError("Zettle returnerte ugyldig beløp")
                    line_gross = raw_line_gross.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    if line_gross == ZERO:
                        continue
                    if is_refund and line_gross > ZERO:
                        line_gross = -line_gross
                    raw_vat = prod.get("vatPercentage")
                    if raw_vat is None or isinstance(raw_vat, bool):
                        vat_dec = Decimal("0")
                    else:
                        try:
                            vat_dec = Decimal(str(raw_vat).strip())
                        except (InvalidOperation, ValueError) as exc:
                            raise ConnectorSyncError("Zettle returnerte ugyldig mva-sats") from exc
                    if (
                        not vat_dec.is_finite()
                        or vat_dec < Decimal("0")
                        or vat_dec > Decimal("100")
                    ):
                        raise ConnectorSyncError("Zettle returnerte ugyldig mva-sats")
                    rate_pct = vat_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    cat = (
                        SaleLineCategory.GIFT_CARD
                        if str(prod.get("type") or "").upper() == "GIFT_CARD"
                        else SaleLineCategory.PRODUCT
                    )
                    sale_buckets[(cat, rate_pct)] += line_gross
                    if line_gross >= ZERO and not is_refund:
                        gross_sales += line_gross
                    else:
                        refunds += abs(line_gross)

                raw_payments = purchase.get("payments")
                for pay in raw_payments if isinstance(raw_payments, list) else ():
                    if not isinstance(pay, dict):
                        continue
                    pay_amt = minor_field(pay, "amount")
                    if is_refund and pay_amt > ZERO:
                        pay_amt = -pay_amt
                    method = _zettle_payment_method(str(pay.get("type") or "IZETTLE_CARD"))
                    payment_buckets[method] += pay_amt

            warnings: list[str] = []
            if truncated:
                warnings.append(
                    "Zettle nådde maks sidegrense i en henting; "
                    "kontroller at dagsoppgjøret er fullstendig før bokføring."
                )
            if len(currencies) > 1:
                warnings.append(
                    f"Dagsoppgjøret inneholder flere valutaer ({', '.join(sorted(currencies))})."
                )
            currency = next(iter(currencies)) if len(currencies) == 1 else "MIXED"

            sales_lines = tuple(
                CanonicalSaleLine(
                    gross_amount=amt,
                    vat_rate_pct=rate_pct,
                    category=cat,
                    description=(
                        "Zettle gavekort"
                        if cat is SaleLineCategory.GIFT_CARD
                        else f"Zettle kassesalg ({rate_pct.normalize():f} % mva)"
                    ),
                )
                for (cat, rate_pct), amt in sorted(
                    sale_buckets.items(), key=lambda x: (x[0][0].value, -x[0][1])
                )
                if amt != ZERO
            )
            payment_lines = tuple(
                CanonicalPaymentLine(
                    method=method,
                    amount=amt,
                    description=f"Zettle {method} ({trading_day:%d.%m.%Y})",
                )
                for method, amt in sorted(payment_buckets.items())
                if amt != ZERO
            )
            net_amount = sum((p.amount for p in payment_lines), start=ZERO)
            events.append(
                CanonicalCommerceEvent(
                    external_event_id=f"zettle_day_{trading_day.isoformat()}",
                    kind=EventKind.DAILY_SALES,
                    provider=self.manifest.slug,
                    event_date=trading_day,
                    reference=f"ZT-{trading_day:%Y%m%d}",
                    description=(
                        f"Zettle dagsoppgjør {trading_day:%d.%m.%Y} ({len(day_purchases)} salg)"
                    ),
                    currency=currency,
                    gross_sales=gross_sales,
                    refunds=refunds,
                    fees=ZERO,
                    net_amount=net_amount,
                    transaction_count=len(day_purchases),
                    sales_lines=sales_lines,
                    fee_lines=(),
                    payment_lines=payment_lines,
                    warnings=tuple(warnings),
                    needs_review=bool(warnings) or currency != "NOK",
                    raw_metadata={"purchase_count": len(day_purchases)},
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
        client_id = settings.zettle_client_id.strip()
        if not client_id:
            raise ConnectorOAuthNotConfiguredError("Zettle OAuth er ikke konfigurert")
        params = urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "scope": "READ:PURCHASE READ:FINANCE",
                "redirect_uri": redirect_uri,
                "state": state,
            }
        )
        return f"https://oauth.zettle.com/authorize?{params}"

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
        client_id = settings.zettle_client_id.strip()
        client_secret = settings.zettle_client_secret.get_secret_value().strip()
        if not client_id or not client_secret:
            raise ConnectorOAuthNotConfiguredError("Zettle OAuth er ikke konfigurert")
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "POST",
            _ZETTLE_OAUTH_URL,
            provider_name="Zettle",
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        if status_code >= 400:
            raise ConnectorAuthError("Zettle avviste OAuth-utvekslingen")
        body = parse_decimal_json(raw_body, provider_name="Zettle")
        if not isinstance(body, dict):
            raise ConnectorAuthError("Zettle returnerte ugyldig OAuth-svar")
        token = str(body.get("access_token") or "").strip()
        if not token:
            raise ConnectorAuthError("Zettle returnerte ingen access_token")
        creds: dict[str, Any] = {"access_token": token}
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
        client_id = settings.zettle_client_id.strip()
        client_secret = settings.zettle_client_secret.get_secret_value().strip()
        if not client_id or not client_secret:
            raise ConnectorOAuthNotConfiguredError("Zettle OAuth er ikke konfigurert")
        refresh_token = require_non_empty(credentials, "refresh_token", label="refresh_token")
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "POST",
            _ZETTLE_OAUTH_URL,
            provider_name="Zettle",
            data={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
            },
        )
        if status_code in {400, 401, 403}:
            raise ConnectorAuthError("Zettle avviste fornyelse av OAuth-token (koble til på nytt)")
        if status_code >= 400:
            raise ConnectorSyncError(f"Zettle OAuth-fornyelse ga HTTP {status_code}")
        body = parse_decimal_json(raw_body, provider_name="Zettle")
        if not isinstance(body, dict):
            raise ConnectorAuthError("Zettle returnerte ugyldig OAuth-svar")
        token = str(body.get("access_token") or "").strip()
        if not token:
            raise ConnectorAuthError("Zettle returnerte ingen access_token")
        rotated_refresh = str(body.get("refresh_token") or "").strip() or refresh_token
        creds: dict[str, Any] = {"access_token": token, "refresh_token": rotated_refresh}
        expires_at = compute_expires_at(body.get("expires_in"))
        if expires_at is not None:
            creds["expires_at"] = expires_at
        return creds
