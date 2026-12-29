"""Generic signed JSON webhook adapter for any Norwegian POS, webshop, or middleware.

Lets merchants connect PCKasse, Front Systems, Favrit, Mystore, 24Nettbutikk,
custom webshops, Zapier, Make, or n8n immediately by pushing signed canonical
JSON payloads to ``POST /api/v1/webhooks/koblinger/{public_id}``.

Signature verification:
- Header ``X-Myntos-Signature: sha256=<hex>`` over ``raw_body`` (or
  ``{X-Myntos-Timestamp}.{raw_body}`` when ``X-Myntos-Timestamp`` is sent,
  enforcing a 5-minute replay tolerance window).
"""

from __future__ import annotations

import time
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

import httpx

from myntos.domain.koblinger.adapters.base import (
    BaseConnectorAdapter,
    ConnectionTestResult,
    ConnectorFieldSpec,
    ConnectorManifest,
    FieldOption,
    parse_decimal_json,
    to_oslo_date,
    verify_hmac_sha256_hex,
)
from myntos.domain.koblinger.canonical import (
    MAX_COMMERCE_MONEY,
    MAX_TRANSACTION_COUNT,
    ZERO,
    AuthMode,
    CanonicalCommerceEvent,
    CanonicalFeeLine,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    ConnectorCategory,
    EventKind,
    SaleLineCategory,
    quantize_money,
)
from myntos.domain.koblinger.errors import (
    ConnectorAuthError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
)

_REPLAY_TOLERANCE_SECONDS = 300
_MAX_TIMESTAMP_DIGITS = 15
_MAX_LINES_PER_EVENT = 200
_MAX_TRANSACTION_COUNT = MAX_TRANSACTION_COUNT
_MAX_ABS_MONEY = MAX_COMMERCE_MONEY


def _reject_nul(text: str) -> str:
    if "\x00" in text:
        raise InvalidConnectorConfigError("feltet inneholder ugyldige tegn")
    return text


def _check_money_total(value: Decimal, *, field: str) -> Decimal:
    if not value.is_finite() or abs(value) > _MAX_ABS_MONEY:
        raise InvalidConnectorConfigError(f"beløpet i feltet «{field}» er utenfor tillatt område")
    return value


def _parse_money(value: Any, *, field: str) -> Decimal:
    if value is None:
        raise InvalidConnectorConfigError(f"manglende påkrevd felt «{field}»")
    try:
        dec = quantize_money(value)
    except (ValueError, TypeError, InvalidOperation) as err:
        raise InvalidConnectorConfigError(f"ugyldig beløp i feltet «{field}»") from err
    if abs(dec) > _MAX_ABS_MONEY:
        raise InvalidConnectorConfigError(f"beløpet i feltet «{field}» er utenfor tillatt område")
    return dec


def _parse_optional_vat_rate(value: Any, *, field: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise InvalidConnectorConfigError(f"ugyldig mva-sats i feltet «{field}»")
    try:
        dec = Decimal(str(value).strip())
    except (ValueError, TypeError, InvalidOperation) as err:
        raise InvalidConnectorConfigError(f"ugyldig mva-sats i feltet «{field}»") from err
    if not dec.is_finite() or dec < Decimal("0") or dec > Decimal("100"):
        raise InvalidConnectorConfigError(f"ugyldig mva-sats i feltet «{field}»")
    # Quantize immediately so extreme tiny exponents (e.g. ``1e-5000000``)
    # collapse in O(1) memory instead of expanding millions of digits later.
    return dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _parse_non_neg_int(value: Any, *, field: str) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        raise InvalidConnectorConfigError(f"ugyldig heltall i feltet «{field}»")
    try:
        parsed = int(value)
    except (ValueError, TypeError, OverflowError) as err:
        raise InvalidConnectorConfigError(f"ugyldig heltall i feltet «{field}»") from err
    if parsed < 0 or parsed > _MAX_TRANSACTION_COUNT:
        raise InvalidConnectorConfigError(f"feltet «{field}» er utenfor tillatt område")
    return parsed


def _require_dict_list(raw: Any, *, field: str) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise InvalidConnectorConfigError(f"feltet «{field}» må være en liste")
    if len(raw) > _MAX_LINES_PER_EVENT:
        raise InvalidConnectorConfigError(
            f"feltet «{field}» kan inneholde høyst {_MAX_LINES_PER_EVENT} linjer per hendelse"
        )
    out: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise InvalidConnectorConfigError(f"hver rad i «{field}» må være et JSON-objekt")
        out.append(entry)
    return out


class GenericWebhookAdapter(BaseConnectorAdapter):
    """Accepts signed canonical JSON settlements and multi-VAT Z-reports over HTTPS."""

    manifest = ConnectorManifest(
        slug="generic_webhook",
        name="Egen nettbutikk / kassasystem (Webhook)",
        category=ConnectorCategory.WEBHOOK,
        monogram="WH",
        tagline_nb="Motta oppgjør og Z-rapporter fra PCKasse, Front Systems, Favrit, Zapier m.fl.",
        tagline_en="Receive settlements and Z-reports from any POS, webshop, Zapier, or Make.",
        description_nb=(
            "Gir deg en unik, HMAC-signert webhook-adresse som tar imot dagsoppgjør (Z-rapporter "
            "med flere mva-satser) eller betalingsoppgjør i åpent JSON-format fra valgfri kasse "
            "eller nettbutikk."
        ),
        description_en=(
            "Provides a unique HMAC-signed webhook endpoint accepting multi-VAT daily Z-reports "
            "or payment settlements in clean JSON from any POS, custom webshop, Zapier, or Make."
        ),
        setup_steps_nb=(
            "Opprett tilkoblingen her for å få din unike webhook-URL og signeringshemmelighet.",
            (
                "Lim inn URL og hemmelighet i kassasystemet, nettbutikken eller "
                "integrasjonsverktøyet (f.eks. n8n, Make eller Zapier)."
            ),
            (
                "Send JSON signert med X-Myntos-Signature: sha256=<hmac-sha256-hex> "
                "(støtter både settlement og daily_sales)."
            ),
        ),
        setup_steps_en=(
            "Create the connection below to receive your unique webhook URL and signing secret.",
            (
                "Configure the URL and secret in your POS, webshop, or automation tool "
                "(n8n, Make, Zapier)."
            ),
            (
                "Send JSON signed with X-Myntos-Signature: sha256=<hmac-sha256-hex> "
                "(supports settlement and daily_sales)."
            ),
        ),
        auth_modes=(AuthMode.WEBHOOK,),
        supports_polling=False,
        supports_webhooks=True,
        default_event_kind=EventKind.DAILY_SALES,
        credential_fields=(),
        config_fields=(
            ConnectorFieldSpec(
                key="source_system",
                label_nb="Kildesystem (valgfritt)",
                label_en="Source system (optional)",
                kind="select",
                required=False,
                default="custom",
                options=(
                    FieldOption(
                        "custom",
                        "Egendefinert / Zapier / Make / n8n",
                        "Custom / Zapier / Make / n8n",
                    ),
                    FieldOption("pckasse", "PCKasse", "PCKasse"),
                    FieldOption("front_systems", "Front Systems", "Front Systems"),
                    FieldOption("favrit", "Favrit", "Favrit"),
                    FieldOption("mystore", "Mystore", "Mystore"),
                    FieldOption("24nettbutikk", "24Nettbutikk", "24Nettbutikk"),
                ),
            ),
        ),
    )

    async def test_connection(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> ConnectionTestResult:
        del credentials, config, http_client
        return ConnectionTestResult(
            ok=True,
            message_nb="Webhook-mottaket er klart til å ta imot signerte oppgjør.",
            message_en="Webhook receiver is ready to accept signed settlements and Z-reports.",
            account_label="Signert webhook",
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
        del credentials, config, since, until, http_client
        return []

    def _parse_single_event(
        self, item: dict[str, Any], *, config: dict[str, Any]
    ) -> CanonicalCommerceEvent:
        ext_id = _reject_nul(
            str(item.get("external_event_id") or item.get("event_id") or item.get("id") or "")
        ).strip()
        if not ext_id:
            raise InvalidConnectorConfigError("webhook-hendelsen mangler «external_event_id»")
        raw_kind = str(item.get("kind") or item.get("event_kind") or "daily_sales").strip().lower()
        try:
            kind = EventKind(raw_kind)
        except ValueError as err:
            raise InvalidConnectorConfigError(
                "ugyldig «kind» (bruk «settlement» eller «daily_sales»)"
            ) from err

        raw_date = item.get("event_date") or item.get("date")
        if not raw_date:
            raise InvalidConnectorConfigError("webhook-hendelsen mangler «event_date»")
        try:
            ev_date = to_oslo_date(raw_date)
        except (ValueError, TypeError, OverflowError, OSError) as err:
            raise InvalidConnectorConfigError("ugyldig dato i feltet «event_date»") from err
        currency = str(item.get("currency") or "NOK").strip().upper()
        if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
            raise InvalidConnectorConfigError("ugyldig valutakode i feltet «currency»")
        reference = _reject_nul(str(item.get("reference") or ext_id))[:35]
        source_label = _reject_nul(str(config.get("source_system") or "webhook"))
        description = _reject_nul(
            str(
                item.get("description")
                or f"Oppgjør ({source_label}) {reference} ({ev_date:%d.%m.%Y})"
            )
        )[:255]

        sales_lines: list[CanonicalSaleLine] = []
        for s in _require_dict_list(item.get("sales_lines"), field="sales_lines"):
            gross = _parse_money(s.get("gross_amount"), field="sales_lines[].gross_amount")
            rate_pct = _parse_optional_vat_rate(
                s.get("vat_rate_pct"), field="sales_lines[].vat_rate_pct"
            )
            raw_cat = str(s.get("category") or SaleLineCategory.PRODUCT.value).lower()
            try:
                cat = SaleLineCategory(raw_cat)
            except ValueError:
                cat = SaleLineCategory.PRODUCT
            sales_lines.append(
                CanonicalSaleLine(
                    gross_amount=gross,
                    vat_rate_pct=rate_pct,
                    suggested_tax_code=(
                        _reject_nul(str(s["tax_code"])).strip()[:16]
                        if s.get("tax_code") is not None
                        else None
                    ),
                    is_export=bool(s.get("is_export", False)),
                    income_account=(
                        _reject_nul(str(s["income_account"])).strip()[:16]
                        if s.get("income_account")
                        else None
                    ),
                    description=_reject_nul(str(s.get("description") or ""))[:255],
                    category=cat,
                )
            )

        fee_lines: list[CanonicalFeeLine] = []
        for f in _require_dict_list(item.get("fee_lines"), field="fee_lines"):
            fee_lines.append(
                CanonicalFeeLine(
                    amount=_parse_money(f.get("amount"), field="fee_lines[].amount"),
                    fee_account=(
                        _reject_nul(str(f["fee_account"])).strip()[:16]
                        if f.get("fee_account")
                        else None
                    ),
                    description=_reject_nul(str(f.get("description") or ""))[:255],
                )
            )
        if not fee_lines and item.get("fees") is not None:
            top_fee = _parse_money(item["fees"], field="fees")
            if top_fee != ZERO:
                fee_lines.append(CanonicalFeeLine(amount=top_fee, description="Transaksjonsgebyr"))

        payment_lines: list[CanonicalPaymentLine] = []
        for p in _require_dict_list(item.get("payment_lines"), field="payment_lines"):
            payment_lines.append(
                CanonicalPaymentLine(
                    method=_reject_nul(str(p.get("method") or "bankkort")).strip().lower()[:40],
                    amount=_parse_money(p.get("amount"), field="payment_lines[].amount"),
                    account_number=(
                        _reject_nul(str(p["account_number"])).strip()[:16]
                        if p.get("account_number")
                        else None
                    ),
                    description=_reject_nul(str(p.get("description") or ""))[:255],
                )
            )

        # Shorthand settlement format: gross_sales, refunds, fees without explicit line arrays.
        if not sales_lines and item.get("gross_sales") is not None:
            gross = _parse_money(item["gross_sales"], field="gross_sales")
            ref_amt = (
                _parse_money(item["refunds"], field="refunds")
                if item.get("refunds") is not None
                else ZERO
            )
            net_sales = _check_money_total(gross - ref_amt, field="gross_sales")
            if net_sales != ZERO:
                sales_lines.append(
                    CanonicalSaleLine(
                        gross_amount=net_sales,
                        vat_rate_pct=_parse_optional_vat_rate(
                            item.get("vat_rate_pct"), field="vat_rate_pct"
                        ),
                        suggested_tax_code=(
                            _reject_nul(str(item["tax_code"])).strip()[:16]
                            if item.get("tax_code") is not None
                            else None
                        ),
                        description=description,
                    )
                )

        gross_sales = _check_money_total(
            _parse_money(item["gross_sales"], field="gross_sales")
            if item.get("gross_sales") is not None
            else sum((s.gross_amount for s in sales_lines if s.gross_amount > ZERO), start=ZERO),
            field="gross_sales",
        )
        refunds = _check_money_total(
            _parse_money(item["refunds"], field="refunds")
            if item.get("refunds") is not None
            else sum((-s.gross_amount for s in sales_lines if s.gross_amount < ZERO), start=ZERO),
            field="refunds",
        )
        fees = _check_money_total(sum((f.amount for f in fee_lines), start=ZERO), field="fees")
        if not payment_lines:
            net_auto = _check_money_total(
                sum((s.gross_amount for s in sales_lines), start=ZERO) - fees,
                field="net_amount",
            )
            if net_auto != ZERO:
                payment_lines.append(
                    CanonicalPaymentLine(
                        method="bank" if kind is EventKind.SETTLEMENT else "bankkort",
                        amount=net_auto,
                        description=description,
                    )
                )
        net_amount = _check_money_total(
            sum((p.amount for p in payment_lines), start=ZERO), field="net_amount"
        )

        return CanonicalCommerceEvent(
            external_event_id=ext_id[:160],
            kind=kind,
            provider=self.manifest.slug,
            event_date=ev_date,
            reference=reference,
            description=description,
            currency=currency,
            gross_sales=gross_sales,
            refunds=refunds,
            fees=fees,
            net_amount=net_amount,
            transaction_count=_parse_non_neg_int(
                item.get("transaction_count"), field="transaction_count"
            ),
            sales_lines=tuple(sales_lines),
            fee_lines=tuple(fee_lines),
            payment_lines=tuple(payment_lines),
            warnings=(),
            needs_review=currency != "NOK",
            raw_metadata={"source_system": source_label},
        )

    def verify_and_parse_webhook(
        self,
        *,
        headers: dict[str, str],
        raw_body: bytes,
        webhook_secret: str,
        credentials: dict[str, Any],
        config: dict[str, Any],
    ) -> list[CanonicalCommerceEvent]:
        del credentials
        sig = headers.get("x-myntos-signature") or ""
        if not sig:
            raise ConnectorAuthError("mangler X-Myntos-Signature-header")
        ts_raw = headers.get("x-myntos-timestamp")
        if ts_raw:
            ts_clean = ts_raw.strip()
            if len(ts_clean) > _MAX_TIMESTAMP_DIGITS or not (
                ts_clean.isascii() and ts_clean.isdigit()
            ):
                raise ConnectorAuthError("ugyldig X-Myntos-Timestamp-header")
            if abs(int(time.time()) - int(ts_clean)) > _REPLAY_TOLERANCE_SECONDS:
                raise ConnectorAuthError("webhook-tidsstempel er utenfor tillatt tidsvindu")
            signed_bytes = f"{ts_clean}.".encode() + raw_body
            if not verify_hmac_sha256_hex(signed_bytes, webhook_secret, sig):
                raise ConnectorAuthError("ugyldig X-Myntos-Signature")
        elif not verify_hmac_sha256_hex(raw_body, webhook_secret, sig):
            raise ConnectorAuthError("ugyldig X-Myntos-Signature")

        try:
            body = parse_decimal_json(raw_body, provider_name="Webhook")
        except ConnectorSyncError as err:
            raise InvalidConnectorConfigError("ugyldig JSON i webhook-body") from err

        if isinstance(body, dict) and isinstance(body.get("events"), list):
            items = body["events"]
            if len(items) > 50:
                raise InvalidConnectorConfigError(
                    "en webhook-forsendelse kan inneholde høyst 50 hendelser om gangen"
                )
        elif isinstance(body, dict):
            items = [body]
        else:
            raise InvalidConnectorConfigError("webhook-body må være et JSON-objekt")

        events: list[CanonicalCommerceEvent] = []
        for entry in items:
            if not isinstance(entry, dict):
                raise InvalidConnectorConfigError("hver hendelse i «events» må være et JSON-objekt")
            events.append(self._parse_single_event(entry, config=config))
        return events
