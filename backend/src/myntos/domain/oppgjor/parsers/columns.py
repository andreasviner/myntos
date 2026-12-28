"""Per-provider CSV column maps and skip-status lists for payment settlements."""

from __future__ import annotations

_VIPPS_DATE_COLS = (
    "settlementdate",
    "settlement_date",
    "oppgjorsdato",
    "payoutdate",
    "payout_date",
    "utbetalingsdato",
    "transactiondate",
    "transaction_date",
    "transaksjonsdato",
    "date",
    "dato",
)
_VIPPS_REF_COLS = (
    "settlementid",
    "settlement_id",
    "oppgjors_id",
    "oppgjorsid",
    "oppgjorsnummer",
    "payoutid",
    "payout_id",
    "batchid",
    "batch_id",
)
_VIPPS_TYPE_COLS = ("transactiontype", "transaction_type", "transaksjonstype", "type")
_VIPPS_AMOUNT_COLS = ("amount", "belop", "grossamount", "gross_amount", "brutto", "bruttobelop")
_VIPPS_FEE_COLS = ("fee", "gebyr", "transactionfee", "transaction_fee", "transaksjonsgebyr")
_VIPPS_NET_COLS = ("netamount", "net_amount", "netto", "nettobelop", "net")
_VIPPS_CURRENCY_COLS = ("currency", "valuta")
_VIPPS_DESC_COLS = (
    "orderid",
    "order_id",
    "ordrenummer",
    "description",
    "beskrivelse",
    "reference",
    "referanse",
)

_STRIPE_DATE_COLS = (
    "available_on",
    "available_on_utc",
    "payout_date",
    "created",
    "created_utc",
    "effective_at",
)
_STRIPE_REF_COLS = (
    "automatic_payout_id",
    "payout_id",
    "transfer_id",
    "id",
    "balance_transaction_id",
)
_STRIPE_TYPE_COLS = ("type", "reporting_category")
_STRIPE_AMOUNT_COLS = ("amount", "gross")
_STRIPE_FEE_COLS = ("fee",)
_STRIPE_NET_COLS = ("net",)
_STRIPE_CURRENCY_COLS = ("currency",)
_STRIPE_DESC_COLS = ("description", "source", "id", "balance_transaction_id")

_KLARNA_DATE_COLS = (
    "payout_date",
    "settlement_date",
    "sale_date",
    "capture_date",
    "posting_date",
)
_KLARNA_REF_COLS = (
    "payout_reference",
    "settlement_id",
    "payment_reference",
    "klarna_reference",
    "order_id",
)
_KLARNA_TYPE_COLS = ("type", "transaction_type", "detailed_type")
_KLARNA_AMOUNT_COLS = ("amount", "gross_amount", "capture_amount", "detailed_type_amount")
_KLARNA_FEE_COLS = ("merchant_fee", "fee", "commission_fee", "commission")
_KLARNA_NET_COLS = ("net_amount", "net", "payout_amount")
_KLARNA_CURRENCY_COLS = ("settlement_currency", "currency", "purchase_currency")
_KLARNA_DESC_COLS = ("merchant_reference1", "order_id", "klarna_reference", "description")

_ZETTLE_DATE_COLS = (
    "payout_date",
    "utbetalingsdato",
    "transaction_date",
    "transaksjonsdato",
    "date",
    "dato",
    "timestamp",
    "tidspunkt",
)
_ZETTLE_REF_COLS = (
    "payout_id",
    "utbetalings_id",
    "utbetalingsid",
    "payout_reference",
    "utbetalingsreferanse",
    "settlement_id",
    "receipt_number",
    "kvitteringsnummer",
    "reference",
    "referanse",
)
_ZETTLE_TYPE_COLS = (
    "type",
    "transaction_type",
    "transaksjonstype",
    "payment_method",
    "betalingsmaate",
    "betalingsmetode",
)
_ZETTLE_AMOUNT_COLS = (
    "total",
    "totalt",
    "gross",
    "gross_amount",
    "brutto",
    "bruttobelop",
    "amount",
    "belop",
    "sales",
    "salg",
)
_ZETTLE_FEE_COLS = (
    "zettle_fee",
    "zettle_gebyr",
    "card_fee",
    "kortgebyr",
    "transaction_fee",
    "transaksjonsgebyr",
    "fee",
    "gebyr",
)
_ZETTLE_NET_COLS = (
    "net",
    "netto",
    "net_amount",
    "nettobelop",
    "payout_amount",
    "utbetalt",
)
_ZETTLE_CURRENCY_COLS = ("currency", "valuta")
_ZETTLE_DESC_COLS = (
    "receipt_number",
    "kvitteringsnummer",
    "description",
    "beskrivelse",
    "payment_method",
    "betalingsmaate",
    "card_type",
    "korttype",
    "reference",
    "referanse",
)

_SUMUP_DATE_COLS = (
    "payout_date",
    "utbetalingsdato",
    "date",
    "dato",
    "transaction_date",
    "transaksjonsdato",
    "timestamp",
    "tidspunkt",
)
_SUMUP_REF_COLS = (
    "payout_reference",
    "utbetalingsreferanse",
    "payout_id",
    "utbetalings_id",
    "utbetalingsid",
    "transaction_code",
    "transaksjonskode",
    "tx_code",
    "transaction_id",
    "transaksjons_id",
    "transaksjonsid",
)
_SUMUP_TYPE_COLS = (
    "type",
    "transaction_type",
    "transaksjonstype",
    "payment_type",
    "betalingstype",
)
_SUMUP_AMOUNT_COLS = (
    "amount",
    "belop",
    "total",
    "totalt",
    "gross_amount",
    "bruttobelop",
    "transaction_amount",
    "transaksjonsbelop",
    "price_gross",
    "gross",
)
_SUMUP_FEE_COLS = (
    "sumup_fee",
    "sumup_gebyr",
    "transaction_fee",
    "transaksjonsgebyr",
    "fee",
    "gebyr",
)
_SUMUP_NET_COLS = (
    "payout",
    "utbetaling",
    "payout_amount",
    "utbetalingsbelop",
    "net",
    "netto",
    "net_amount",
    "nettobelop",
)
_SUMUP_CURRENCY_COLS = ("currency", "valuta")
_SUMUP_DESC_COLS = (
    "description",
    "beskrivelse",
    "transaction_code",
    "transaksjonskode",
    "transaction_id",
    "transaksjons_id",
    "payment_type",
    "betalingstype",
    "reference",
    "referanse",
)

_SHOPIFY_DATE_COLS = (
    "payout_date",
    "utbetalingsdato",
    "available_on",
    "tilgjengelig",
    "transaction_date",
    "transaksjonsdato",
    "date",
    "dato",
)
_SHOPIFY_REF_COLS = (
    "payout_id",
    "shopify_payout_id",
    "utbetalings_id",
    "utbetalingsid",
    "payout_reference",
    "reference",
    "referanse",
    "order",
    "ordre",
    "checkout",
)
_SHOPIFY_TYPE_COLS = ("type", "transaction_type", "transaksjonstype")
_SHOPIFY_AMOUNT_COLS = ("amount", "belop", "gross", "gross_amount", "brutto", "charge")
_SHOPIFY_FEE_COLS = (
    "fee",
    "gebyr",
    "shopify_fee",
    "shopify_gebyr",
    "transaction_fee",
    "transaksjonsgebyr",
)
_SHOPIFY_NET_COLS = ("net", "netto", "net_amount", "nettobelop")
# Always validate the payout/settlement currency, never Presentment Currency
# (a Norwegian Shopify store may charge a customer in EUR while settling in NOK).
_SHOPIFY_CURRENCY_COLS = ("currency", "valuta")
_SHOPIFY_DESC_COLS = (
    "order",
    "ordre",
    "checkout",
    "description",
    "beskrivelse",
    "payment_method_name",
    "card_brand",
    "kortmerke",
    "reference",
    "referanse",
)

_SUMUP_SKIP_STATUSES: frozenset[str] = frozenset(
    {
        "failed",
        "declined",
        "cancelled",
        "canceled",
        "pending",
        "mislykket",
        "avvist",
        "avbrutt",
        "kansellert",
        "venter",
    }
)
_SHOPIFY_SKIP_PAYOUT_STATUSES: frozenset[str] = frozenset(
    {"failed", "canceled", "cancelled", "mislykket", "kansellert"}
)
