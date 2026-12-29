"""Deterministic CSV parsers for Norwegian payment-service settlements.

Supports Vipps MobilePay, Stripe, Klarna, Zettle (PayPal), SumUp, and Shopify
Payments CSV settlement/payout reports, plus automatic provider detection from
column headers and transaction types. Pure Python standard library (``csv``,
``decimal``, ``datetime``) with zero external dependencies:

- Handles UTF-8 BOM, Windows-1252/Latin-1 fallback, and ``;``, ``,``, or tab
  delimiters.
- Parses both Norwegian (``1 234,50``, ``1.234,50``, Unicode minus U+2212) and
  English (``1234.50``, ``1,234.50``) decimal formats into exact :class:`Decimal`.
- Parses ISO (``2026-03-14``, timestamps) and Norwegian (``14.03.2026``) dates.
- Enforces NOK payout currency: foreign-currency settlement files are refused
  clearly rather than booked as kroner.
- Verifies ``gross_sales - refunds - fees == reported_net_payout`` and records
  any discrepancy in ``warnings`` and ``discrepancy``.
"""

from myntos.domain.oppgjor.parsers.detection import detect_provider
from myntos.domain.oppgjor.parsers.primitives import (
    MAX_SETTLEMENT_CSV_BYTES,
    MAX_SETTLEMENT_ROWS,
    ORE,
    ZERO,
    ParsedSettlement,
    PaymentProvider,
    ProviderChoice,
    SettlementRow,
    SettlementRowKind,
    parse_date,
    parse_decimal,
)
from myntos.domain.oppgjor.parsers.settlement_csv import parse_settlement_csv

__all__ = [
    "MAX_SETTLEMENT_CSV_BYTES",
    "MAX_SETTLEMENT_ROWS",
    "ORE",
    "ZERO",
    "ParsedSettlement",
    "PaymentProvider",
    "ProviderChoice",
    "SettlementRow",
    "SettlementRowKind",
    "detect_provider",
    "parse_date",
    "parse_decimal",
    "parse_settlement_csv",
]
