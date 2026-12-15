"""Data types, formatting helpers, and cutoff/balance utilities for reconciliation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from myntos.core.clock import OSLO as _OSLO
from myntos.core.clock import as_utc
from myntos.domain.avstemming import skatt_booking
from myntos.domain.avstemming.errors import InvalidReconciliationPeriodError
from myntos.domain.bank.payment_models import BankConsentStatus
from myntos.domain.ledger import statutory
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.skatt.krav import KravOversikt

CheckStatus = Literal["avstemt", "avvik", "mangler_grunnlag", "ikke_relevant"]

_ACTIVE_CONSENT_STATUSES = frozenset(
    {BankConsentStatus.AKTIV.value, BankConsentStatus.UTLOP_SNART.value}
)


@dataclass(frozen=True)
class DetailMetric:
    """One labelled key figure or breakdown row inside a reconciliation check."""

    label: str
    value: str
    amount: Decimal | None = None


@dataclass(frozen=True)
class ReconciliationCheck:
    """One of the 6 reconciliation cards in the reconciliation center."""

    code: str
    title: str
    status: CheckStatus
    accounts: tuple[str, ...]
    gl_balance: Decimal | None
    reference_balance: Decimal | None
    difference: Decimal | None
    summary: str
    drilldown_href: str
    drilldown_label: str
    metrics: tuple[DetailMetric, ...] = ()
    issues: tuple[str, ...] = ()


@dataclass(frozen=True)
class UnmatchedBankLineRow:
    """One unmatched bank statement line included in ``bank-avvik.csv``."""

    booking_date: date
    direction: str
    amount: Decimal
    counterparty_name: str | None
    remittance: str | None
    kid: str | None
    bank_reference: str | None


@dataclass(frozen=True)
class Psd2AccountReconciliationSnapshot:
    """Cached live PSD2 balance and sync metadata for one active connected bank account."""

    connected_account_id: int
    name: str | None
    account: str | None
    currency: str
    booked_balance: Decimal | None
    available_balance: Decimal | None
    balance_fetched_at: datetime | None
    last_synced_at: datetime | None
    consent_status: str


@dataclass(frozen=True)
class BankCheckDetails:
    gl_1920_balance: Decimal
    statement_closing_balance: Decimal | None
    statement_date: date | None
    statement_count: int
    unmatched_count: int
    unmatched_lines: tuple[UnmatchedBankLineRow, ...]
    psd2_connected_count: int = 0
    psd2_booked_total: Decimal | None = None
    psd2_available_total: Decimal | None = None
    psd2_last_synced_at: datetime | None = None
    psd2_expiring_consents: int = 0
    psd2_accounts: tuple[Psd2AccountReconciliationSnapshot, ...] = ()


@dataclass(frozen=True)
class MvaTermRow:
    termin_index: int
    label: str
    naering: str
    end_date: date
    is_ended: bool
    closed: bool
    changed_since_filed: bool
    fastsatt_mva: Decimal


@dataclass(frozen=True)
class MvaCheckDetails:
    vat_registered: bool
    balance_2700: Decimal
    balance_2710: Decimal
    balance_2711: Decimal
    balance_2740: Decimal
    net_vat_gl: Decimal
    expected_open_2740: Decimal
    coding_difference: Decimal
    terms: tuple[MvaTermRow, ...]


@dataclass(frozen=True)
class PayrollCheckDetails:
    relevant: bool
    employee_count: int
    posted_run_count: int
    source: str
    reported_gross: Decimal
    reported_forskuddstrekk: Decimal
    reported_aga: Decimal
    ledger_5000: Decimal
    ledger_2600_lonn: Decimal
    ledger_2770_lonn: Decimal
    closing_2600: Decimal
    closing_2770: Decimal
    closing_2940: Decimal
    expected_2940: Decimal
    diff_gross: Decimal
    diff_forskuddstrekk: Decimal
    diff_aga: Decimal
    diff_2940: Decimal


@dataclass(frozen=True)
class TaxCheckDetails:
    organisation_form: str | None
    balance_2500: Decimal
    balance_2540: Decimal
    net_tax_gl: Decimal
    include_skatteetaten: bool
    skatteetaten: KravOversikt | None


@dataclass(frozen=True)
class ReconciliationSummary:
    avstemt_antall: int
    avvik_antall: int
    mangler_grunnlag_antall: int
    ikke_relevant_antall: int


@dataclass(frozen=True)
class ReconciliationReport:
    """Complete reconciliation report for a company as of ``as_of``."""

    company_id: int
    year: int
    as_of: date
    organisation_form: str | None
    summary: ReconciliationSummary
    checks: tuple[ReconciliationCheck, ...]
    tax_balances: skatt_booking.TaxBalancesSnapshot
    # Detailed backing data reused by export.py (PDF + CSVs) without extra DB round trips.
    bank_details: BankCheckDetails
    customer_subledger: statutory.SubledgerReport
    supplier_subledger: statutory.SubledgerReport
    mva_details: MvaCheckDetails
    payroll_details: PayrollCheckDetails
    tax_details: TaxCheckDetails


def _fmt_nok(amount: Decimal) -> str:
    sign = "-" if amount < ZERO else ""
    whole, _, cents = f"{abs(amount):,.2f}".partition(".")
    return f"{sign}{whole.replace(',', ' ')},{cents} kr"


def _fmt_oslo_dt(value: datetime | None) -> str:
    if value is None:
        return "Aldri synkronisert"
    local = as_utc(value).astimezone(_OSLO)
    return f"{local:%d.%m.%Y} kl. {local:%H:%M}"


def _resolve_cutoff(year: int, as_of: date | None, today: date) -> date:
    if not 2000 <= year <= 2100:
        raise InvalidReconciliationPeriodError("regnskapsåret må være mellom 2000 og 2100")
    if as_of is not None:
        if as_of.year != year:
            raise InvalidReconciliationPeriodError(
                f"avstemmingsdato ({as_of:%d.%m.%Y}) må ligge i valgt regnskapsår ({year})"
            )
        return as_of
    if year == today.year:
        return today
    return date(year, 12, 31)


def _dr_minus_cr(balances: dict[str, tuple[Decimal, Decimal]], number: str) -> Decimal:
    dr, cr = balances.get(number, (ZERO, ZERO))
    return (dr - cr).quantize(ORE)


def _cr_minus_dr(balances: dict[str, tuple[Decimal, Decimal]], number: str) -> Decimal:
    dr, cr = balances.get(number, (ZERO, ZERO))
    return (cr - dr).quantize(ORE)
