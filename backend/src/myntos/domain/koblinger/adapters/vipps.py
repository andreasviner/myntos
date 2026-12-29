"""Vipps MobilePay Report API adapter: daily settlements, captures, refunds, and fees.

Authenticates directly with the merchant's Vipps Portal API keys
(``client_id``, ``client_secret``, ``Ocp-Apim-Subscription-Key``, and
``Merchant-Serial-Number``) and fetches daily ledger/settlement entries from the
Vipps Report API v2 in NOK.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from urllib.parse import quote

import httpx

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
    ConnectorSyncError,
    InvalidConnectorConfigError,
)

_VIPPS_BASE = {
    "production": "https://api.vipps.no",
    "test": "https://apitest.vipps.no",
}
_VIPPS_MAX_DAYS_PER_PULL = 31
_VIPPS_MAX_LEDGER_PAGES = 20
_VIPPS_MAX_DAY_PAGES = 50


class VippsAdapter(BaseConnectorAdapter):
    """Translates Vipps MobilePay Report API v2 ledger entries into canonical settlements."""

    manifest = ConnectorManifest(
        slug="vipps",
        name="Vipps MobilePay",
        category=ConnectorCategory.BETALING,
        monogram="VP",
        tagline_nb="Daglige oppgjør, refusjoner og Vipps-gebyrer via Report API.",
        tagline_en="Daily settlements, refunds, and Vipps fees via Report API.",
        description_nb=(
            "Henter daglige Vipps-oppgjør (salg, refusjoner og gebyrer) automatisk fra "
            "Vipps MobilePay Report API v2. Vipps-gebyrer føres mva-fritt på konto 7770."
        ),
        description_en=(
            "Automatically fetches daily Vipps settlements (sales, refunds, and fees) from "
            "the Vipps MobilePay Report API v2. Vipps fees post VAT-exempt to account 7770."
        ),
        setup_steps_nb=(
            (
                "Logg inn i Vipps MobilePay-portalen (portal.vippsmobilepay.com) "
                "og åpne Utvikler → API-nøkler."
            ),
            (
                "Kopier Client ID, Client Secret, Subscription Key og "
                "salgsstedets MSN (Merchant Serial Number)."
            ),
            "Kontroller at Report API er aktivert på salgsstedet og trykk Koble til.",
        ),
        setup_steps_en=(
            (
                "Sign in to the Vipps MobilePay portal (portal.vippsmobilepay.com) "
                "under Developer → API keys."
            ),
            (
                "Copy your Client ID, Client Secret, Subscription Key, and "
                "Merchant Serial Number (MSN)."
            ),
            "Ensure the Report API is enabled for the sales unit and click Connect.",
        ),
        auth_modes=(AuthMode.API_KEY,),
        supports_polling=True,
        supports_webhooks=False,
        default_event_kind=EventKind.SETTLEMENT,
        credential_fields=(
            ConnectorFieldSpec(
                key="client_id",
                label_nb="Client ID",
                label_en="Client ID",
                kind="text",
                required=True,
            ),
            ConnectorFieldSpec(
                key="client_secret",
                label_nb="Client Secret",
                label_en="Client Secret",
                kind="secret",
                required=True,
            ),
            ConnectorFieldSpec(
                key="subscription_key",
                label_nb="Ocp-Apim-Subscription-Key",
                label_en="Ocp-Apim-Subscription-Key",
                kind="secret",
                required=True,
            ),
        ),
        config_fields=(
            ConnectorFieldSpec(
                key="msn",
                label_nb="Salgsstedsnummer (MSN)",
                label_en="Merchant Serial Number (MSN)",
                kind="text",
                required=True,
                placeholder="123456",
                resets_sync_cursor=True,
            ),
            ConnectorFieldSpec(
                key="environment",
                label_nb="Miljø",
                label_en="Environment",
                kind="select",
                required=True,
                default="production",
                options=(
                    FieldOption(
                        "production", "Produksjon (api.vipps.no)", "Production (api.vipps.no)"
                    ),
                    FieldOption("test", "Test (apitest.vipps.no)", "Test (apitest.vipps.no)"),
                ),
            ),
        ),
        settles_per_day=True,
        max_catch_up_days=_VIPPS_MAX_DAYS_PER_PULL,
    )

    def validate_inputs(
        self,
        *,
        auth_mode: AuthMode,
        credentials: dict[str, Any],
        config: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        clean_creds, clean_config = super().validate_inputs(
            auth_mode=auth_mode, credentials=credentials, config=config
        )
        msn = str(clean_config.get("msn") or "").strip()
        if not (msn.isascii() and msn.isdigit() and 1 <= len(msn) <= 32):
            raise InvalidConnectorConfigError("Salgsstedsnummer (MSN) må bare bestå av sifre")
        clean_config["msn"] = msn
        return clean_creds, clean_config

    def _base_url(self, config: dict[str, Any]) -> str:
        env = str(config.get("environment") or "production").lower()
        return _VIPPS_BASE.get(env, _VIPPS_BASE["production"])

    async def _get_access_token(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> str:
        client_id = require_non_empty(credentials, "client_id", label="Client ID")
        client_secret = require_non_empty(credentials, "client_secret", label="Client Secret")
        sub_key = require_non_empty(
            credentials, "subscription_key", label="Ocp-Apim-Subscription-Key"
        )
        msn = require_non_empty(config, "msn", label="MSN")
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "POST",
            f"{self._base_url(config)}/accesstoken/get",
            provider_name="Vipps",
            headers={
                "client_id": client_id,
                "client_secret": client_secret,
                "Ocp-Apim-Subscription-Key": sub_key,
                "Merchant-Serial-Number": msn,
            },
        )
        if status_code in {401, 403}:
            raise ConnectorAuthError(
                "Vipps MobilePay avviste nøklene (kontroller Client ID, Secret, "
                "Subscription Key og MSN)"
            )
        if status_code >= 400:
            raise ConnectorSyncError(f"Vipps accesstoken ga HTTP {status_code}")
        token_body = parse_decimal_json(raw_body, provider_name="Vipps")
        token = (
            str(token_body.get("access_token") or "").strip()
            if isinstance(token_body, dict)
            else ""
        )
        if not token:
            raise ConnectorAuthError("Vipps returnerte ingen access_token")
        return token

    async def _fetch_ledgers(
        self,
        *,
        base: str,
        headers: dict[str, str],
        http_client: httpx.AsyncClient,
        auth_error: str,
        sync_error_prefix: str,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Discover accessible Vipps ledgers via ``GET /settlement/v1/ledgers``."""
        ledgers: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        cursor: str | None = None
        seen_cursors: set[str] = set()
        truncated = False

        for page in range(1, _VIPPS_MAX_LEDGER_PAGES + 1):
            params: dict[str, str] | None = {"cursor": cursor} if cursor else None
            status_code, raw_body = await fetch_bounded_bytes(
                http_client,
                "GET",
                f"{base}/settlement/v1/ledgers",
                provider_name="Vipps",
                headers=headers,
                params=params,
            )
            if status_code in {401, 403}:
                raise ConnectorAuthError(auth_error)
            if status_code >= 400:
                raise ConnectorSyncError(f"{sync_error_prefix} ga HTTP {status_code}")

            parsed = parse_decimal_json(raw_body, provider_name="Vipps")
            if isinstance(parsed, dict):
                page_items = parsed.get("items") or []
                next_cursor = str(parsed.get("cursor") or "").strip()
            elif isinstance(parsed, list):
                page_items = parsed
                next_cursor = ""
            else:
                page_items = []
                next_cursor = ""

            if isinstance(page_items, list):
                for entry in page_items:
                    if not isinstance(entry, dict):
                        continue
                    lid = str(entry.get("ledgerId") or entry.get("id") or "").strip()
                    if not lid or lid in seen_ids:
                        continue
                    seen_ids.add(lid)
                    ledgers.append(entry)

            if not next_cursor:
                break
            if next_cursor in seen_cursors or page >= _VIPPS_MAX_LEDGER_PAGES:
                truncated = True
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor

        return ledgers, truncated

    async def test_connection(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> ConnectionTestResult:
        token = await self._get_access_token(
            credentials=credentials, config=config, http_client=http_client
        )
        sub_key = require_non_empty(
            credentials, "subscription_key", label="Ocp-Apim-Subscription-Key"
        )
        msn = require_non_empty(config, "msn", label="MSN")
        ledgers, _ = await self._fetch_ledgers(
            base=self._base_url(config),
            headers={
                "Authorization": f"Bearer {token}",
                "Ocp-Apim-Subscription-Key": sub_key,
                "Merchant-Serial-Number": msn,
            },
            http_client=http_client,
            auth_error=("Vipps-nøkkelen mangler tilgang til Report API v2 for dette salgsstedet"),
            sync_error_prefix="Vipps Report API",
        )
        return ConnectionTestResult(
            ok=True,
            message_nb=(
                f"Tilkoblet Vipps MobilePay (MSN {msn}, {len(ledgers)} oppgjørskontoer funnet)."
            ),
            message_en=(f"Connected to Vipps MobilePay (MSN {msn}, {len(ledgers)} ledgers found)."),
            account_label=f"Vipps MSN {msn}",
            details={"msn": msn, "ledger_count": len(ledgers)},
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
        token = await self._get_access_token(
            credentials=credentials, config=config, http_client=http_client
        )
        sub_key = require_non_empty(
            credentials, "subscription_key", label="Ocp-Apim-Subscription-Key"
        )
        msn = require_non_empty(config, "msn", label="MSN")
        base = self._base_url(config)
        headers = {
            "Authorization": f"Bearer {token}",
            "Ocp-Apim-Subscription-Key": sub_key,
            "Merchant-Serial-Number": msn,
        }

        ledgers, ledgers_truncated = await self._fetch_ledgers(
            base=base,
            headers=headers,
            http_client=http_client,
            auth_error="Vipps avviste tilgang til oppgjørskontoer (ledgers)",
            sync_error_prefix="Vipps ledgers",
        )
        # Advance forward from ``since`` in bounded chunks (<= 31 day span per pull)
        # and report ``cursor_until`` so remaining days in a wide manual window are
        # never silently discarded or skipped.
        effective_end = min(until, since + timedelta(days=_VIPPS_MAX_DAYS_PER_PULL))
        if not ledgers:
            return ConnectorEventBatch(
                [],
                truncated=ledgers_truncated,
                cursor_until=None if ledgers_truncated else effective_end,
                advance_cursor=not ledgers_truncated,
            )

        events: list[CanonicalCommerceEvent] = []
        truncated = ledgers_truncated
        earliest_open_day: date | None = None

        for ledger in ledgers:
            ledger_id = str(ledger.get("ledgerId") or ledger.get("id") or "").strip()
            if not ledger_id:
                continue
            if (
                ledger_id in {".", ".."}
                or "/" in ledger_id
                or "\\" in ledger_id
                or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in ledger_id)
            ):
                raise ConnectorSyncError("Vipps returnerte en ugyldig oppgjørskonto-ID")
            default_currency = str(ledger.get("currency") or "NOK").upper()
            encoded_ledger = quote(ledger_id, safe="")
            cur_day = since
            while cur_day <= effective_end:
                day_items: list[dict[str, Any]] = []
                day_cursor: str | None = None
                seen_day_cursors: set[str] = set()
                day_try_later = False
                day_truncated = False
                reported_ledger_date: str | None = None

                for page in range(1, _VIPPS_MAX_DAY_PAGES + 1):
                    day_params: dict[str, str] | None = (
                        {"cursor": day_cursor} if day_cursor else None
                    )
                    day_status, day_raw = await fetch_bounded_bytes(
                        http_client,
                        "GET",
                        f"{base}/report/v2/ledgers/{encoded_ledger}/funds/dates/{cur_day.isoformat()}",
                        provider_name="Vipps",
                        headers=headers,
                        params=day_params,
                    )
                    if day_status in {401, 403}:
                        raise ConnectorAuthError("Vipps avviste tilgang til dagsoppgjør")
                    if day_status == 404:
                        raise ConnectorSyncError(
                            f"Vipps fant ikke oppgjørskontoen eller datoen {cur_day.isoformat()} "
                            "(HTTP 404)"
                        )
                    if day_status >= 400:
                        raise ConnectorSyncError(
                            f"Vipps dagsoppgjør {cur_day.isoformat()} ga HTTP {day_status}"
                        )
                    body = parse_decimal_json(day_raw, provider_name="Vipps")
                    if not isinstance(body, dict):
                        raise ConnectorSyncError(
                            f"Vipps returnerte ugyldig svar for {cur_day.isoformat()}"
                        )
                    if body.get("ledgerDate") and reported_ledger_date is None:
                        reported_ledger_date = str(body["ledgerDate"])
                    if body.get("tryLater"):
                        day_try_later = True
                    raw_items = body.get("items") or []
                    if isinstance(raw_items, list):
                        day_items.extend(it for it in raw_items if isinstance(it, dict))

                    raw_has_more = body.get("hasMore")
                    next_cursor = str(body.get("cursor") or "").strip()
                    if raw_has_more is False:
                        break
                    if raw_has_more is True or (raw_has_more is None and next_cursor):
                        if (
                            not next_cursor
                            or next_cursor in seen_day_cursors
                            or page >= _VIPPS_MAX_DAY_PAGES
                        ):
                            day_truncated = True
                            truncated = True
                            break
                        seen_day_cursors.add(next_cursor)
                        day_cursor = next_cursor
                        continue
                    break

                if day_try_later:
                    earliest_open_day = (
                        cur_day if earliest_open_day is None else min(earliest_open_day, cur_day)
                    )

                if not day_items:
                    cur_day += timedelta(days=1)
                    continue

                gross_sales = ZERO
                refunds = ZERO
                fees = ZERO
                tx_count = 0
                currencies: set[str] = set()
                unknown_types: set[str] = set()
                for item in day_items:
                    currencies.add(str(item.get("currency") or default_currency).upper())
                    entry_type = str(item.get("entryType") or "").lower()
                    amt = minor_field(item, "amount")
                    if entry_type in {"capture", "sale", "payment"}:
                        gross_sales += abs(amt)
                        tx_count += 1
                    elif entry_type == "refund":
                        refunds += abs(amt)
                        tx_count += 1
                    elif "fee" in entry_type:
                        # Vipps Report API v2 reports charged fees as negative
                        # minor units (debiting the merchant) and fee refunds
                        # as positive minor units (crediting the merchant).
                        fees += -amt
                    elif entry_type == "payout":
                        continue
                    else:
                        unknown_types.add(entry_type or "(tom)")

                warnings: list[str] = []
                if day_try_later:
                    warnings.append(
                        "Vipps-oppgjøret for denne dagen er ikke lukket ennå (tryLater); "
                        "nye transaksjoner kan fortsatt komme inn."
                    )
                if day_truncated or ledgers_truncated:
                    warnings.append(
                        "Vipps nådde maks sidegrense i denne hentingen; "
                        "kontroller at dagsoppgjøret er fullstendig før bokføring."
                    )
                if unknown_types:
                    warnings.append(
                        "Vipps-oppgjøret inneholder ukjente linjetyper "
                        f"({', '.join(sorted(unknown_types))}); "
                        "kontroller oppgjøret før bokføring."
                    )
                if len(currencies) > 1:
                    warnings.append(
                        f"Oppgjøret inneholder flere valutaer ({', '.join(sorted(currencies))})."
                    )
                currency = next(iter(currencies)) if len(currencies) == 1 else "MIXED"

                net_sales = gross_sales - refunds
                net_payout = net_sales - fees
                if net_sales != ZERO or fees != ZERO or unknown_types:
                    first_item_date = day_items[0].get("ledgerDate") if day_items else None
                    ev_date = to_oslo_date(
                        reported_ledger_date or first_item_date or cur_day.isoformat()
                    )
                    ref = f"VIPPS-{msn}-{ev_date:%Y%m%d}"[:35]
                    events.append(
                        CanonicalCommerceEvent(
                            external_event_id=f"vipps_{msn}_{ledger_id}_{ev_date.isoformat()}",
                            kind=EventKind.SETTLEMENT,
                            provider=self.manifest.slug,
                            event_date=ev_date,
                            reference=ref,
                            description=f"Vipps MobilePay oppgjør {ev_date:%d.%m.%Y} (MSN {msn})",
                            currency=currency,
                            gross_sales=gross_sales,
                            refunds=refunds,
                            fees=fees,
                            net_amount=net_payout,
                            transaction_count=tx_count,
                            sales_lines=(
                                (
                                    CanonicalSaleLine(
                                        gross_amount=net_sales,
                                        vat_rate_pct=None,
                                        description=(
                                            f"Salg via Vipps MobilePay ({ev_date:%d.%m.%Y})"
                                        ),
                                    ),
                                )
                                if net_sales != ZERO
                                else ()
                            ),
                            fee_lines=(
                                (
                                    CanonicalFeeLine(
                                        amount=fees,
                                        description=f"Vipps-gebyr ({ev_date:%d.%m.%Y})",
                                    ),
                                )
                                if fees != ZERO
                                else ()
                            ),
                            payment_lines=(
                                (
                                    CanonicalPaymentLine(
                                        method="vipps",
                                        amount=net_payout,
                                        description=f"Utbetaling fra Vipps ({ev_date:%d.%m.%Y})",
                                    ),
                                )
                                if net_payout != ZERO
                                else ()
                            ),
                            warnings=tuple(warnings),
                            needs_review=bool(warnings) or currency != "NOK",
                            raw_metadata={"msn": msn, "ledger_id": ledger_id},
                        )
                    )
                cur_day += timedelta(days=1)

        if truncated:
            return ConnectorEventBatch(
                events, truncated=True, cursor_until=None, advance_cursor=False
            )
        if earliest_open_day is not None:
            finalized_day = earliest_open_day - timedelta(days=1)
            if finalized_day < since:
                return ConnectorEventBatch(
                    events, truncated=False, cursor_until=None, advance_cursor=False
                )
            return ConnectorEventBatch(
                events, truncated=False, cursor_until=finalized_day, advance_cursor=True
            )
        return ConnectorEventBatch(
            events, truncated=False, cursor_until=effective_end, advance_cursor=True
        )
