"""Provider auto-detection and per-provider row classification for settlement CSVs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from myntos.domain.oppgjor.errors import UnsupportedSettlementFormatError
from myntos.domain.oppgjor.parsers.columns import (
    _KLARNA_AMOUNT_COLS,
    _KLARNA_CURRENCY_COLS,
    _KLARNA_DATE_COLS,
    _KLARNA_DESC_COLS,
    _KLARNA_FEE_COLS,
    _KLARNA_NET_COLS,
    _KLARNA_REF_COLS,
    _KLARNA_TYPE_COLS,
    _SHOPIFY_AMOUNT_COLS,
    _SHOPIFY_CURRENCY_COLS,
    _SHOPIFY_DATE_COLS,
    _SHOPIFY_DESC_COLS,
    _SHOPIFY_FEE_COLS,
    _SHOPIFY_NET_COLS,
    _SHOPIFY_REF_COLS,
    _SHOPIFY_SKIP_PAYOUT_STATUSES,
    _SHOPIFY_TYPE_COLS,
    _STRIPE_AMOUNT_COLS,
    _STRIPE_CURRENCY_COLS,
    _STRIPE_DATE_COLS,
    _STRIPE_DESC_COLS,
    _STRIPE_FEE_COLS,
    _STRIPE_NET_COLS,
    _STRIPE_REF_COLS,
    _STRIPE_TYPE_COLS,
    _SUMUP_AMOUNT_COLS,
    _SUMUP_CURRENCY_COLS,
    _SUMUP_DATE_COLS,
    _SUMUP_DESC_COLS,
    _SUMUP_FEE_COLS,
    _SUMUP_NET_COLS,
    _SUMUP_REF_COLS,
    _SUMUP_SKIP_STATUSES,
    _SUMUP_TYPE_COLS,
    _VIPPS_AMOUNT_COLS,
    _VIPPS_CURRENCY_COLS,
    _VIPPS_DATE_COLS,
    _VIPPS_DESC_COLS,
    _VIPPS_FEE_COLS,
    _VIPPS_NET_COLS,
    _VIPPS_REF_COLS,
    _VIPPS_TYPE_COLS,
    _ZETTLE_AMOUNT_COLS,
    _ZETTLE_CURRENCY_COLS,
    _ZETTLE_DATE_COLS,
    _ZETTLE_DESC_COLS,
    _ZETTLE_FEE_COLS,
    _ZETTLE_NET_COLS,
    _ZETTLE_REF_COLS,
    _ZETTLE_TYPE_COLS,
)
from myntos.domain.oppgjor.parsers.primitives import (
    ZERO,
    PaymentProvider,
    SettlementRowKind,
    _has_any,
)


@dataclass(frozen=True)
class ProviderSpec:
    """Column aliases, declarative capabilities, and row classifier for one payment provider."""

    date_cols: tuple[str, ...]
    ref_cols: tuple[str, ...]
    type_cols: tuple[str, ...]
    amount_cols: tuple[str, ...]
    fee_cols: tuple[str, ...]
    net_cols: tuple[str, ...]
    currency_cols: tuple[str, ...]
    desc_cols: tuple[str, ...]
    classifier: Callable[[str, Decimal], SettlementRowKind | None]
    net_equals_gross_minus_fee: bool = False
    split_fee_cols: tuple[str, str] | None = None
    skip_status_cols: tuple[str, ...] = ()
    skip_status_values: frozenset[str] = frozenset()
    skip_status_label: str = "status"
    payout_amount_negated: bool = False


def detect_provider(headers: set[str], sample_rows: list[dict[str, str]]) -> PaymentProvider:
    """Detect Vipps, Stripe, Klarna, Zettle, SumUp, or Shopify Payments from CSV headers/rows."""
    # 1. Shopify Payments first: real Shopify exports share ``available_on`` with Stripe,
    #    so Shopify's distinct columns must be recognised before Stripe.
    if _has_any(
        headers,
        (
            "payout_status",
            "utbetalingsstatus",
            "card_brand",
            "kortmerke",
            "card_source",
            "presentment_currency",
            "presentment_amount",
            "payment_method_name",
            "checkout",
            "shopify_payout_id",
            "shopify_fee",
            "shopify_gebyr",
        ),
    ) or (
        _has_any(headers, ("order", "ordre"))
        and _has_any(headers, ("payout_date", "utbetalingsdato"))
        and _has_any(headers, _SHOPIFY_FEE_COLS)
        and _has_any(headers, _SHOPIFY_NET_COLS)
    ):
        return PaymentProvider.SHOPIFY

    # 2. Stripe strong signatures.
    if _has_any(
        headers,
        ("available_on", "available_on_utc", "reporting_category", "automatic_payout_id"),
    ) or ({"created", "type", "amount", "fee", "net", "currency"} <= headers):
        return PaymentProvider.STRIPE

    # 3. Klarna strong signatures (before SumUp/Zettle so Klarna merchant_fee never collides).
    if _has_any(
        headers,
        (
            "sale_date",
            "merchant_fee",
            "klarna_reference",
            "merchant_reference1",
            "purchase_currency",
            "settlement_currency",
        ),
    ):
        return PaymentProvider.KLARNA

    # 4. SumUp strong signatures.
    if _has_any(
        headers,
        (
            "transaction_code",
            "transaksjonskode",
            "sumup_fee",
            "sumup_gebyr",
            "payment_type",
            "betalingstype",
            "reader_type",
            "kortleser",
            "tx_code",
        ),
    ) or (
        _has_any(headers, ("transaction_id", "transaksjons_id", "transaksjonsid"))
        and "status" in headers
        and _has_any(headers, _SUMUP_AMOUNT_COLS)
        and _has_any(headers, _SUMUP_FEE_COLS)
    ):
        return PaymentProvider.SUMUP

    # 5. Zettle (PayPal Zettle) strong signatures.
    if _has_any(
        headers,
        (
            "receipt_number",
            "kvitteringsnummer",
            "zettle_fee",
            "zettle_gebyr",
            "card_type",
            "korttype",
            "izettle_reference",
            "zettle_reference",
            "zettle_id",
        ),
    ) or (
        _has_any(headers, ("payment_method", "betalingsmaate", "betalingsmetode"))
        and _has_any(headers, _ZETTLE_AMOUNT_COLS)
        and _has_any(headers, _ZETTLE_FEE_COLS)
    ):
        return PaymentProvider.ZETTLE

    # 6. Klarna fallback signature (payout_date + type + amount + fee).
    if {"payout_date", "type", "amount"} <= headers and _has_any(headers, _KLARNA_FEE_COLS):
        return PaymentProvider.KLARNA

    # 7. Vipps MobilePay strong signatures.
    if _has_any(
        headers,
        (
            "settlementdate",
            "settlement_date",
            "oppgjorsdato",
            "settlementid",
            "settlement_id",
            "oppgjors_id",
            "oppgjorsid",
            "transactiontype",
            "transaksjonstype",
            "belop",
            "gebyr",
            "netto",
        ),
    ):
        return PaymentProvider.VIPPS

    # 8. Secondary check on row type tokens and descriptions.
    types = {
        (
            row.get("type")
            or row.get("transactiontype")
            or row.get("transaction_type")
            or row.get("transaksjonstype")
            or ""
        )
        .strip()
        .lower()
        for row in sample_rows
    }
    blob = " ".join(
        (v or "").strip().lower() for row in sample_rows[:10] for v in row.values() if v
    )
    if "shopify" in blob:
        return PaymentProvider.SHOPIFY
    if "sumup" in blob:
        return PaymentProvider.SUMUP
    if (
        "zettle" in blob
        or "izettle" in blob
        or types & {"card payment", "kortbetaling", "card refund"}
    ):
        return PaymentProvider.ZETTLE
    if types & {"charge", "stripe_fee", "payment_refund"}:
        return PaymentProvider.STRIPE
    if types & {"return"} and "sale" in types:
        return PaymentProvider.KLARNA
    if types & {"sale", "salg", "capture", "refusjon"} and _has_any(headers, _VIPPS_AMOUNT_COLS):
        return PaymentProvider.VIPPS

    raise UnsupportedSettlementFormatError(
        "klarte ikke å gjenkjenne formatet på oppgjørsfilen. Støttede formater er CSV-eksport "
        "fra Vipps MobilePay, Stripe, Klarna, Zettle, SumUp og Shopify Payments (i NOK). "
        "Velg leverandør manuelt eller sjekk kolonneoverskriftene"
    )


def _classify_vipps(raw_type: str, amount: Decimal) -> SettlementRowKind | None:
    token = raw_type.strip().lower()
    if token in {"sale", "capture", "salg", "betaling", "payment", "innbetaling"}:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    if token in {"refund", "refusjon", "credit", "kreditering", "return", "retur"}:
        return SettlementRowKind.REFUND
    if token in {
        "fee",
        "gebyr",
        "transaction fee",
        "transaksjonsgebyr",
        "vipps fee",
        "commission",
        "provisjon",
    }:
        return SettlementRowKind.FEE
    if token in {"payout", "utbetaling", "settlement", "oppgjor", "oppgjør", "total", "sum"}:
        return SettlementRowKind.PAYOUT
    if not token:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    return None


def _classify_stripe(raw_type: str, amount: Decimal) -> SettlementRowKind | None:
    token = raw_type.strip().lower()
    if token in {"charge", "payment", "payment_intent"}:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    if token in {"refund", "payment_refund", "chargeback", "dispute", "adjustment"}:
        return SettlementRowKind.REFUND if amount <= ZERO else SettlementRowKind.SALE
    if token in {"stripe_fee", "fee", "application_fee", "network_cost", "tax"}:
        return SettlementRowKind.FEE
    if token in {"payout", "payout_cancel", "payout_failure", "transfer"}:
        return SettlementRowKind.PAYOUT
    return None


def _classify_klarna(raw_type: str, amount: Decimal) -> SettlementRowKind | None:
    token = raw_type.strip().lower()
    if token in {"sale", "capture", "purchase", "salg"}:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    if token in {"return", "refund", "credit", "reversal", "chargeback", "retur", "refusjon"}:
        return SettlementRowKind.REFUND
    if token in {
        "fee",
        "merchant_fee",
        "commission",
        "service_fee",
        "payout_fee",
        "gebyr",
        "provisjon",
    }:
        return SettlementRowKind.FEE
    if token in {"payout", "settlement", "utbetaling"}:
        return SettlementRowKind.PAYOUT
    if not token:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    return None


def _classify_zettle(raw_type: str, amount: Decimal) -> SettlementRowKind | None:
    token = raw_type.strip().lower()
    if token in {
        "card",
        "kort",
        "card payment",
        "card_payment",
        "kortbetaling",
        "contactless",
        "kontaktlos",
        "kontaktløs",
        "apple pay",
        "google pay",
        "vipps",
        "swish",
        "klarna",
        "invoice",
        "invoice payment",
        "cash",
        "kontant",
    }:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    if token in {"sale", "salg", "payment", "betaling", "purchase", "kjop", "kjøp"}:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    if token in {
        "refund",
        "card refund",
        "card_refund",
        "refusjon",
        "kortrefusjon",
        "tilbakebetaling",
        "return",
        "retur",
        "credit",
        "kreditering",
        "chargeback",
    }:
        return SettlementRowKind.REFUND
    if token in {
        "fee",
        "zettle fee",
        "zettle_fee",
        "card fee",
        "card_fee",
        "transaction fee",
        "gebyr",
        "zettle-gebyr",
        "kortgebyr",
        "transaksjonsgebyr",
        "monthly fee",
        "manedsgebyr",
        "månedsgebyr",
    }:
        return SettlementRowKind.FEE
    if token in {
        "payout",
        "bank payout",
        "bank_payout",
        "utbetaling",
        "bankutbetaling",
        "deposit",
        "overforing",
        "overføring",
        "settlement",
        "oppgjor",
        "oppgjør",
        "total",
    }:
        return SettlementRowKind.PAYOUT
    if not token:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    return None


def _classify_sumup(raw_type: str, amount: Decimal) -> SettlementRowKind | None:
    token = raw_type.strip().lower()
    if token in {
        "sales",
        "sale",
        "salg",
        "payment",
        "betaling",
        "card",
        "kort",
        "contactless",
        "kontaktlos",
        "kontaktløs",
        "visa",
        "mastercard",
        "vpay",
        "maestro",
        "amex",
        "pos",
        "ecom",
        "payment link",
        "betalingslenke",
        "capture",
    }:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    if token in {
        "refund",
        "refunded",
        "refusjon",
        "refundert",
        "return",
        "retur",
        "chargeback",
        "tilbakebetaling",
        "reversal",
        "kreditering",
    }:
        return SettlementRowKind.REFUND
    if token in {
        "fee",
        "sumup fee",
        "sumup_fee",
        "transaction fee",
        "gebyr",
        "sumup-gebyr",
        "transaksjonsgebyr",
        "commission",
        "provisjon",
    }:
        return SettlementRowKind.FEE
    if token in {
        "payout",
        "utbetaling",
        "bank payout",
        "bankutbetaling",
        "settlement",
        "oppgjor",
        "oppgjør",
        "transfer",
    }:
        return SettlementRowKind.PAYOUT
    if not token:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    return None


def _classify_shopify(raw_type: str, amount: Decimal) -> SettlementRowKind | None:
    token = raw_type.strip().lower()
    if token in {
        "charge",
        "sale",
        "salg",
        "payment",
        "betaling",
        "capture",
        "belastning",
        "marketplace_charge",
    }:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    if token in {
        "refund",
        "refusjon",
        "chargeback",
        "dispute",
        "tilbakeforing",
        "tilbakeføring",
        "return",
        "retur",
        "credit",
        "kreditering",
        "adjustment",
        "justering",
        "chargeback_won",
    }:
        return SettlementRowKind.REFUND if amount <= ZERO else SettlementRowKind.SALE
    if token in {
        "fee",
        "shopify_fee",
        "shopify fee",
        "transaction_fee",
        "transaction fee",
        "billing",
        "app_fee",
        "dispute_fee",
        "gebyr",
        "shopify-gebyr",
        "transaksjonsgebyr",
    }:
        return SettlementRowKind.FEE
    if token in {
        "payout",
        "payout_failure",
        "payout_cancellation",
        "utbetaling",
        "transfer",
        "settlement",
    }:
        return SettlementRowKind.PAYOUT
    if not token:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    return None


PROVIDER_SPECS: dict[PaymentProvider, ProviderSpec] = {
    PaymentProvider.VIPPS: ProviderSpec(
        date_cols=_VIPPS_DATE_COLS,
        ref_cols=_VIPPS_REF_COLS,
        type_cols=_VIPPS_TYPE_COLS,
        amount_cols=_VIPPS_AMOUNT_COLS,
        fee_cols=_VIPPS_FEE_COLS,
        net_cols=_VIPPS_NET_COLS,
        currency_cols=_VIPPS_CURRENCY_COLS,
        desc_cols=_VIPPS_DESC_COLS,
        classifier=_classify_vipps,
    ),
    PaymentProvider.STRIPE: ProviderSpec(
        date_cols=_STRIPE_DATE_COLS,
        ref_cols=_STRIPE_REF_COLS,
        type_cols=_STRIPE_TYPE_COLS,
        amount_cols=_STRIPE_AMOUNT_COLS,
        fee_cols=_STRIPE_FEE_COLS,
        net_cols=_STRIPE_NET_COLS,
        currency_cols=_STRIPE_CURRENCY_COLS,
        desc_cols=_STRIPE_DESC_COLS,
        classifier=_classify_stripe,
        net_equals_gross_minus_fee=True,
        payout_amount_negated=True,
    ),
    PaymentProvider.KLARNA: ProviderSpec(
        date_cols=_KLARNA_DATE_COLS,
        ref_cols=_KLARNA_REF_COLS,
        type_cols=_KLARNA_TYPE_COLS,
        amount_cols=_KLARNA_AMOUNT_COLS,
        fee_cols=_KLARNA_FEE_COLS,
        net_cols=_KLARNA_NET_COLS,
        currency_cols=_KLARNA_CURRENCY_COLS,
        desc_cols=_KLARNA_DESC_COLS,
        classifier=_classify_klarna,
        split_fee_cols=("fixed_fee", "variable_fee"),
    ),
    PaymentProvider.ZETTLE: ProviderSpec(
        date_cols=_ZETTLE_DATE_COLS,
        ref_cols=_ZETTLE_REF_COLS,
        type_cols=_ZETTLE_TYPE_COLS,
        amount_cols=_ZETTLE_AMOUNT_COLS,
        fee_cols=_ZETTLE_FEE_COLS,
        net_cols=_ZETTLE_NET_COLS,
        currency_cols=_ZETTLE_CURRENCY_COLS,
        desc_cols=_ZETTLE_DESC_COLS,
        classifier=_classify_zettle,
    ),
    PaymentProvider.SUMUP: ProviderSpec(
        date_cols=_SUMUP_DATE_COLS,
        ref_cols=_SUMUP_REF_COLS,
        type_cols=_SUMUP_TYPE_COLS,
        amount_cols=_SUMUP_AMOUNT_COLS,
        fee_cols=_SUMUP_FEE_COLS,
        net_cols=_SUMUP_NET_COLS,
        currency_cols=_SUMUP_CURRENCY_COLS,
        desc_cols=_SUMUP_DESC_COLS,
        classifier=_classify_sumup,
        skip_status_cols=("status",),
        skip_status_values=_SUMUP_SKIP_STATUSES,
        skip_status_label="status",
    ),
    PaymentProvider.SHOPIFY: ProviderSpec(
        date_cols=_SHOPIFY_DATE_COLS,
        ref_cols=_SHOPIFY_REF_COLS,
        type_cols=_SHOPIFY_TYPE_COLS,
        amount_cols=_SHOPIFY_AMOUNT_COLS,
        fee_cols=_SHOPIFY_FEE_COLS,
        net_cols=_SHOPIFY_NET_COLS,
        currency_cols=_SHOPIFY_CURRENCY_COLS,
        desc_cols=_SHOPIFY_DESC_COLS,
        classifier=_classify_shopify,
        net_equals_gross_minus_fee=True,
        skip_status_cols=("payout_status", "utbetalingsstatus"),
        skip_status_values=_SHOPIFY_SKIP_PAYOUT_STATUSES,
        skip_status_label="utbetalingsstatus",
    ),
}
