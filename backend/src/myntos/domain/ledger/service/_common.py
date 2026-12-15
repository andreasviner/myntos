"""Shared constants, enums, and sentinels for the ledger service."""

from __future__ import annotations

import enum
import logging
from datetime import date
from decimal import Decimal

from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CASH_ACCOUNT,
    CREDIT_CARD_ACCOUNT,
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.chart import PAYMENT_ACCOUNTS as PAYMENT_ACCOUNTS

logger = logging.getLogger("myntos.domain.ledger.service")

# The two accounts the register pays through, and the two VAT accounts a
# payment can touch. Used to read a voucher back as a cash-flow entry
# (:func:`describe`), which only ever meets the register's own vouchers and
# the bank reconciliation's candidates, all paid through 1920 or 1900. An
# account marked as a bank account (a driftskreditt on 2390) is the company's
# money too, and the overview counts it (:func:`summarise`), but no register
# entry is paid through it.
# PAYMENT_ACCOUNTS is re-exported directly from chart.py (same frozenset as
# kontoplan.PAYMENT_ACCOUNTS) so importing ledger.service during a
# kontoplan -> arsoppgjor -> service chain never triggers a circular import.
VAT_ACCOUNTS = frozenset({OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, IMPORT_INPUT_VAT_ACCOUNT})
#: What is owed to or by Skatteetaten now: the open terms on 2700, 2710 and
#: 2711, and the filed ones waiting on 2740 to be paid.
OWED_VAT_ACCOUNTS = frozenset(
    {OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, IMPORT_INPUT_VAT_ACCOUNT, VAT_SETTLEMENT_ACCOUNT}
)

ZERO = Decimal("0.00")

#: Bounds enforced on ``first_financial_year`` across company setup and changes.
FIRST_FINANCIAL_YEAR_MIN = 2000
FIRST_FINANCIAL_YEAR_MAX = 2100

#: Norway's current VAT rates (25 / 15 / 12 / 11.11 %) have been continuously in
#: force since 1 October 2021 (after the temporary COVID-19 6 % low rate ended),
#: so they are exact for every full calendar year from 2022 onwards. Non-zero
#: seeded rates are never stamped before this date, so Myntos never fabricates
#: today's 12 % rate onto 2020-2021 (when low rate was 6 %) or earlier years.
SEEDED_VAT_RATES_FIRST_YEAR = 2022
SEEDED_VAT_RATES_VALID_FROM = date(SEEDED_VAT_RATES_FIRST_YEAR, 1, 1)


def _seeded_tax_rate_valid_from(year: int, rate: Decimal) -> date:
    """Earliest date a seeded VAT code's current rate may honestly claim.

    Zero-rate codes (0, 5, 6, 51, 52, 85) have always been 0 %, so they apply
    from ``date(year, 1, 1)`` for any year. Positive rates are clamped to
    :data:`SEEDED_VAT_RATES_VALID_FROM` (2022-01-01) so historical pre-2022
    rate changes are never silently miscalculated.
    """
    year_start = date(year, 1, 1)
    if rate == ZERO:
        return year_start
    return max(year_start, SEEDED_VAT_RATES_VALID_FROM)


class PaymentMethod(enum.StrEnum):
    """Where the money moved through."""

    BANK = "bank"
    KONTANT = "kontant"
    KREDITTKORT = "kredittkort"

    @property
    def account_number(self) -> str:
        if self is PaymentMethod.BANK:
            return BANK_ACCOUNT
        if self is PaymentMethod.KREDITTKORT:
            return CREDIT_CARD_ACCOUNT
        return CASH_ACCOUNT


class _UnsetType(enum.Enum):
    UNSET = "UNSET"


UNSET = _UnsetType.UNSET


#: The voucher type (SAF-T TransactionType) of a composite entry. Not a category:
#: the categories are on its lines (``TransactionLine.entry_type``).
COMPOSITE_TYPE = "sammensatt"
COMPOSITE_LABEL = "Sammensatt bilag"

#: How many lines one composite entry may have. A Tine settlement with every
#: tillegg and trekk split out is a dozen or so; past this it is more likely a
#: whole statement pasted in as one voucher, which the bank import does better.
MAX_COMPOSITE_PARTS = 40
