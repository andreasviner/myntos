"""Multi-month Cash Flow Forecast (likviditetsprognose), derived from live books.

Nothing here is stored in the database and nothing mutates the ledger: every
figure is computed deterministically in exact ``Decimal`` øre directly from
posted GL balances, open customer invoices (1500), open supplier invoices and
credit notes (2400), active recurring invoice templates, VAT balances
(2700/2710/2740), and payroll settings/employees/runs (2930/2600/2770).

Key design invariants:
- **Opening cash balance** equals the exact sum of posted lines up to ``today``
  across ``PAYMENT_ACCOUNTS`` (1920, 1900), any account explicitly marked
  ``is_bank_account``, and any 19xx asset cash account in the company's chart.
- **Overdue open items** (due dates strictly before ``today``) are reported in
  ``overdue_items`` with summary totals (``overdue_receivables_total`` and
  ``overdue_payables_total``) and surfaced in warnings, without distorting the
  opening cash balance or assuming immediate settlement today.
- **Zero double-counting on MVA and payroll:** unsettled VAT terms on 2700/2710
  automatically zero out when settled onto 2740; posted payroll months are
  excluded from forward projection so booked balances on 2930/2600/2770 are
  never counted alongside projected monthly runs.
- **2026 Norwegian statutory deadlines:** forskuddstrekk follows the 2026
  «Fremtidens innkreving» reform (next Norwegian business day after payday),
  AGA is paid bimonthly on the 15th of odd months (holiday-adjusted), and MVA
  uses ``domain/mva/periods.py`` + ``core/holidays.py``.
"""

from __future__ import annotations

import calendar
import enum
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
from myntos.core.formatting import format_kroner
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankPaymentInstruction,
)
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import totals as faktura_totals
from myntos.domain.faktura.models import (
    DEFAULT_PAYMENT_TERM_DAYS,
    DocumentType,
    InvoiceStatus,
    RecurringInvoice,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.faktura.service import LineInput
from myntos.domain.ledger import kontoplan, posting, vatstatus
from myntos.domain.ledger.chart import (
    AGA_PAYABLE_ACCOUNT,
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ORE, ZERO, quantize_money
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.service import SupplierPaymentState
from myntos.domain.lonn import aga, skattetrekk
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus
from myntos.domain.lonn.skattetrekk import SkattekortType, TaxCardInput
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import termin_for
from myntos.integrations import open_banking

_OSLO = ZoneInfo("Europe/Oslo")

MIN_HORIZON_DAYS = 7
MAX_HORIZON_DAYS = 365
DEFAULT_HORIZON_DAYS = 90
OVERDUE_RECEIVABLES_WARNING_THRESHOLD = Decimal("10000.00")
LIVE_BANK_DIFF_WARNING_THRESHOLD = Decimal("1.00")

_ACTIVE_CONSENT_STATUSES = frozenset(
    {BankConsentStatus.AKTIV.value, BankConsentStatus.UTLOP_SNART.value}
)
_FINAL_PSD2_PAYMENT_STATUSES = frozenset({"Completed", "Rejected", "Cancelled", "Failed"})

_MAX_RECURRING_STEPS = 600
_MVA_OVERDUE_LOOKBACK_DAYS = 365

_MONTH_NAMES_NB: tuple[str, ...] = (
    "Januar",
    "Februar",
    "Mars",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Desember",
)

_AGA_TERM_LABELS: dict[int, str] = {
    1: "jan-feb",
    2: "jan-feb",
    3: "mar-apr",
    4: "mar-apr",
    5: "mai-jun",
    6: "mai-jun",
    7: "jul-aug",
    8: "jul-aug",
    9: "sep-okt",
    10: "sep-okt",
    11: "nov-des",
    12: "nov-des",
}


class ForecastCategory(enum.StrEnum):
    """Origin category for a forecasted or overdue cash movement."""

    KUNDEFORDRING = "kundefordring"
    LEVERANDORGJELD = "leverandorgjeld"
    FAST_FAKTURA = "fast_faktura"
    MVA = "mva"
    LONN = "lonn"
    FORSKUDDSTREKK = "forskuddstrekk"
    AGA = "aga"


CATEGORY_LABELS: dict[ForecastCategory, str] = {
    ForecastCategory.KUNDEFORDRING: "Kundefordring",
    ForecastCategory.LEVERANDORGJELD: "Leverandørgjeld",
    ForecastCategory.FAST_FAKTURA: "Fast faktura",
    ForecastCategory.MVA: "MVA",
    ForecastCategory.LONN: "Lønn",
    ForecastCategory.FORSKUDDSTREKK: "Forskuddstrekk",
    ForecastCategory.AGA: "Arbeidsgiveravgift",
}


@dataclass(frozen=True)
class CashAccountBalance:
    """Opening balance of one cash/bank account included in the forecast."""

    account_number: str
    description: str
    balance: Decimal


@dataclass(frozen=True)
class LiveBankAccountSnapshot:
    """Latest cached PSD2 real-time balance snapshot for one active connected account."""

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
class CashForecastEvent:
    """One expected (or overdue) cash inflow or outflow."""

    event_date: date
    category: ForecastCategory
    category_label: str
    description: str
    counterparty: str | None
    reference: str | None
    # Signed NOK amount: > 0 inflow, < 0 outflow.
    amount: Decimal
    # False for booked/open obligations; True for forward projections.
    is_projected: bool
    # True for items in overdue_items (event_date < today).
    is_overdue: bool
    source_route: str
    source_id: int | None = None
    currency_note: str | None = None


@dataclass(frozen=True)
class CashForecastPoint:
    """Cumulative cash flow bucket (one ISO week or one calendar month)."""

    period: str
    label: str
    start_date: date
    end_date: date
    opening_balance: Decimal
    inflows: Decimal
    outflows: Decimal
    net_change: Decimal
    closing_balance: Decimal
    event_count: int


@dataclass(frozen=True)
class CashForecast:
    """Complete deterministic cash flow forecast for a single company."""

    company_id: int
    as_of: date
    horizon_days: int
    horizon_end: date
    include_recurring: bool
    include_payroll: bool
    include_mva: bool
    opening_balance: Decimal
    ending_balance: Decimal
    lowest_balance: Decimal
    lowest_balance_date: date
    goes_negative: bool
    total_inflows: Decimal
    total_outflows: Decimal
    net_change: Decimal
    overdue_receivables_total: Decimal
    overdue_payables_total: Decimal
    cash_accounts: tuple[CashAccountBalance, ...]
    weekly_points: tuple[CashForecastPoint, ...]
    monthly_points: tuple[CashForecastPoint, ...]
    events: tuple[CashForecastEvent, ...]
    overdue_items: tuple[CashForecastEvent, ...]
    warnings: tuple[str, ...]
    opening_balance_source: Literal["gl", "live_bank"] = "gl"
    gl_opening_balance: Decimal = ZERO
    live_bank_accounts: tuple[LiveBankAccountSnapshot, ...] = ()
    live_booked_total: Decimal | None = None
    live_available_total: Decimal | None = None
    gl_vs_live_bank_diff: Decimal | None = None
    pending_psd2_payments_count: int = 0
    pending_psd2_payments_total: Decimal = ZERO


def today_in_norway() -> date:
    """Current calendar date in Europe/Oslo."""
    return datetime.now(_OSLO).date()


def _to_decimal(value: object) -> Decimal:
    if value is None:
        return ZERO
    if isinstance(value, Decimal):
        return quantize_money(value)
    return quantize_money(Decimal(str(value)))


def _kroner(value: Decimal) -> str:
    """Format Decimal as Norwegian kroner text without currency suffix (e.g. ``12 345,67``)."""
    return format_kroner(quantize_money(value))


def _aga_term_label(year: int, month: int) -> str:
    return f"{_AGA_TERM_LABELS[month]} {year}"


def _next_month(year: int, month: int) -> tuple[int, int]:
    if month == 12:
        return year + 1, 1
    return year, month + 1


# --- Opening cash balance -----------------------------------------------------------


async def _opening_cash_accounts(
    db: AsyncSession, company: Company, as_of: date
) -> tuple[Decimal, tuple[CashAccountBalance, ...]]:
    """Derive current cash balance across 1920, 1900, 19xx asset accounts, and bank accounts."""
    cash_clause = or_(
        kontoplan.bank_accounts_clause(),
        (Account.account_type == AccountType.EIENDEL) & Account.account_number.like("19%"),
    )
    accounts = list(
        await db.scalars(
            select(Account)
            .where(Account.company_id == company.id, cash_clause)
            .order_by(Account.account_number)
        )
    )
    if not accounts:
        return ZERO, ()

    account_ids = [acc.id for acc in accounts]
    balance_by_id: dict[int, Decimal] = {}
    rows = (
        await db.execute(
            select(
                TransactionLine.account_id,
                func.coalesce(func.sum(TransactionLine.debit), 0),
                func.coalesce(func.sum(TransactionLine.credit), 0),
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date <= as_of,
                TransactionLine.account_id.in_(account_ids),
            )
            .group_by(TransactionLine.account_id)
        )
    ).all()
    for acc_id, raw_debit, raw_credit in rows:
        balance_by_id[int(acc_id)] = _to_decimal(raw_debit) - _to_decimal(raw_credit)

    breakdown: list[CashAccountBalance] = []
    total = ZERO
    for acc in accounts:
        bal = balance_by_id.get(acc.id, ZERO)
        total += bal
        if bal != ZERO or acc.account_number in kontoplan.PAYMENT_ACCOUNTS or acc.is_bank_account:
            breakdown.append(
                CashAccountBalance(
                    account_number=acc.account_number,
                    description=acc.description,
                    balance=bal,
                )
            )
    return quantize_money(total), tuple(breakdown)


async def _live_psd2_context(
    db: AsyncSession, company: Company
) -> tuple[tuple[LiveBankAccountSnapshot, ...], Decimal | None, Decimal | None, int, Decimal]:
    """Read active PSD2 connected-account balances and non-final outgoing payments (DB-only)."""
    ref_now = as_utc(utc_now())
    consents = list(
        await db.scalars(
            select(BankConsent)
            .where(BankConsent.company_id == company.id)
            .order_by(BankConsent.created_at.desc(), BankConsent.id.desc())
        )
    )
    active_status_by_consent: dict[int, str] = {}
    for consent in consents:
        health = open_banking.evaluate_consent_health(consent, now=ref_now)
        if health.effective_status in _ACTIVE_CONSENT_STATUSES:
            active_status_by_consent[consent.id] = health.effective_status

    snapshots: list[LiveBankAccountSnapshot] = []
    booked_sum = ZERO
    has_booked = False
    avail_sum = ZERO
    has_avail = False

    if active_status_by_consent:
        connected_rows = list(
            await db.scalars(
                select(BankConnectedAccount)
                .where(
                    BankConnectedAccount.company_id == company.id,
                    BankConnectedAccount.consent_id.in_(tuple(active_status_by_consent)),
                )
                .options(selectinload(BankConnectedAccount.company_bank_account))
                .order_by(BankConnectedAccount.created_at.desc(), BankConnectedAccount.id.desc())
            )
        )
        for acct in connected_rows:
            ccy = (acct.balance_currency or acct.currency or "NOK").strip().upper()
            booked = (
                quantize_money(acct.booked_balance) if acct.booked_balance is not None else None
            )
            avail = (
                quantize_money(acct.available_balance)
                if acct.available_balance is not None
                else None
            )
            account_no = (
                acct.company_bank_account.account
                if acct.company_bank_account is not None
                else (acct.bban or acct.iban)
            )
            snapshots.append(
                LiveBankAccountSnapshot(
                    connected_account_id=acct.id,
                    name=acct.name,
                    account=account_no,
                    currency=ccy,
                    booked_balance=booked,
                    available_balance=avail,
                    balance_fetched_at=acct.balance_fetched_at,
                    last_synced_at=acct.last_synced_at,
                    consent_status=active_status_by_consent[acct.consent_id],
                )
            )
            if ccy == "NOK":
                if booked is not None:
                    booked_sum += booked
                    has_booked = True
                if avail is not None:
                    avail_sum += avail
                    has_avail = True

    live_booked_total = booked_sum.quantize(ORE) if has_booked else None
    live_available_total = avail_sum.quantize(ORE) if has_avail else None

    pending_rows = list(
        await db.scalars(
            select(BankPaymentInstruction).where(
                BankPaymentInstruction.company_id == company.id,
                BankPaymentInstruction.status.notin_(tuple(_FINAL_PSD2_PAYMENT_STATUSES)),
            )
        )
    )
    pending_count = len(pending_rows)
    pending_total = ZERO
    for instr in pending_rows:
        instr_ccy = (instr.currency or "NOK").strip().upper()
        if instr_ccy == "NOK":
            pending_total += quantize_money(instr.amount)
        elif (
            instr.cost_amount is not None
            and (instr.cost_currency or "NOK").strip().upper() == "NOK"
        ):
            pending_total += quantize_money(instr.cost_amount)

    return (
        tuple(snapshots),
        live_booked_total,
        live_available_total,
        pending_count,
        quantize_money(pending_total),
    )


# --- 1. Open customer invoices (1500) -----------------------------------------------


async def _customer_invoice_events(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    horizon_end: date,
) -> tuple[list[CashForecastEvent], list[CashForecastEvent]]:
    """Collect open issued sales invoices (NOK and foreign currency)."""
    issued = list(
        await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
                SalesDocument.document_type == DocumentType.FAKTURA,
            )
            .order_by(SalesDocument.due_date, SalesDocument.id)
        )
    )
    if not issued:
        return [], []

    settled = await faktura_payments.settlements(db, company=company, documents=issued)
    upcoming: list[CashForecastEvent] = []
    overdue: list[CashForecastEvent] = []

    for doc in issued:
        st = settled.get(doc.id)
        if st is None or st.state not in (PaymentState.UBETALT, PaymentState.DELVIS_BETALT):
            continue
        remaining_nok = quantize_money(st.outstanding_nok)
        if remaining_nok <= ZERO:
            continue

        due = doc.due_date or doc.issue_date or as_of
        if due > horizon_end:
            continue

        currency_note: str | None = None
        if doc.currency_code != "NOK":
            rate = faktura_totals.effective_exchange_rate(doc)
            rate_str = (
                f" (kurs {format(rate.normalize(), 'f').replace('.', ',')})"
                if rate is not None
                else ""
            )
            currency_note = f"{doc.currency_code} {_kroner(st.outstanding)}{rate_str}"

        is_overdue = due < as_of
        doc_no = doc.document_number or str(doc.id)
        event = CashForecastEvent(
            event_date=due,
            category=ForecastCategory.KUNDEFORDRING,
            category_label=CATEGORY_LABELS[ForecastCategory.KUNDEFORDRING],
            description=f"Faktura {doc_no}, {doc.buyer_name}",
            counterparty=doc.buyer_name,
            reference=doc_no,
            amount=remaining_nok,
            is_projected=False,
            is_overdue=is_overdue,
            source_route="/faktura/",
            source_id=doc.id,
            currency_note=currency_note,
        )
        if is_overdue:
            overdue.append(event)
        else:
            upcoming.append(event)

    return upcoming, overdue


# --- 2. Open supplier invoices & credit notes (2400) --------------------------------


async def _supplier_invoice_events(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    horizon_end: date,
) -> tuple[list[CashForecastEvent], list[CashForecastEvent]]:
    """Collect open supplier invoices (outflows) and supplier credit notes (inflows)."""
    invoices = list(
        await db.scalars(
            select(SupplierInvoice)
            .options(selectinload(SupplierInvoice.party))
            .where(SupplierInvoice.company_id == company.id)
            .order_by(SupplierInvoice.due_date, SupplierInvoice.id)
        )
    )
    if not invoices:
        return [], []

    settled = await leverandor_service.settlements(
        db, company=company, invoices=invoices, today=as_of
    )
    upcoming: list[CashForecastEvent] = []
    overdue: list[CashForecastEvent] = []

    for inv in invoices:
        st = settled.get(inv.id)
        if st is None or st.payment_state is SupplierPaymentState.REVERSERT:
            continue
        outstanding = quantize_money(st.outstanding)
        if outstanding <= ZERO:
            continue
        if inv.due_date > horizon_end:
            continue

        party_name = inv.party.name if inv.party is not None else "Leverandør"
        signed = outstanding if inv.is_credit_note else -outstanding
        prefix = "Leverandørkreditnota" if inv.is_credit_note else "Leverandørfaktura"
        is_overdue = inv.due_date < as_of
        event = CashForecastEvent(
            event_date=inv.due_date,
            category=ForecastCategory.LEVERANDORGJELD,
            category_label=CATEGORY_LABELS[ForecastCategory.LEVERANDORGJELD],
            description=f"{prefix} {inv.invoice_number}, {party_name}",
            counterparty=party_name,
            reference=inv.invoice_number,
            amount=signed,
            is_projected=False,
            is_overdue=is_overdue,
            source_route="/leverandorfaktura/",
            source_id=inv.id,
        )
        if is_overdue:
            overdue.append(event)
        else:
            upcoming.append(event)

    return upcoming, overdue


# --- 3. Upcoming recurring invoice templates (fast_faktura) -------------------------


def _recurring_payable_nok(
    company: Company,
    template: RecurringInvoice,
    parsed_lines: list[LineInput],
    tax_codes_by_code: dict[str, TaxCode],
    issue_on: date,
) -> Decimal:
    """Compute exact NOK gross payable for one projected occurrence of ``template``."""
    registered = vatstatus.registered_on(company, issue_on)
    transient_doc = SalesDocument(
        reverse_charge=False,
        document_discount_rate=template.document_discount_rate,
        document_discount_amount=template.document_discount_amount,
        currency_code="NOK",
    )
    transient_lines: list[SalesDocumentLine] = []
    for idx, item in enumerate(parsed_lines, start=1):
        tax = tax_codes_by_code.get(item.tax_code)
        rate = posting.rate_on(tax, issue_on) if (tax is not None and registered) else ZERO
        net = faktura_totals.line_net(
            quantity=item.quantity,
            unit_price=item.unit_price,
            discount_rate=item.discount_rate,
        )
        transient_lines.append(
            SalesDocumentLine(
                line_no=idx,
                description=item.description,
                quantity=item.quantity,
                unit_code=item.unit_code,
                unit_price=item.unit_price,
                discount_rate=item.discount_rate,
                tax_code=item.tax_code,
                tax_rate=rate,
                income_account_number=item.income_account_number or "3000",
                net_amount=net,
                vat_amount=quantize_money(net * rate),
            )
        )
    return quantize_money(faktura_totals.totals(transient_doc, transient_lines).payable)


async def _recurring_invoice_events(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    horizon_end: date,
) -> list[CashForecastEvent]:
    """Project cash inflows from active recurring invoice templates within the horizon."""
    templates = await recurring_service.list_recurring(db, company=company, active_only=True)
    if not templates:
        return []

    tax_codes = {
        tc.code: tc
        for tc in await db.scalars(
            select(TaxCode)
            .options(selectinload(TaxCode.rates))
            .where(TaxCode.company_id == company.id)
        )
    }

    events: list[CashForecastEvent] = []
    for template in templates:
        parsed_lines = recurring_service.parse_lines(template.lines_json)
        terms_days = (
            template.payment_terms_days
            if template.payment_terms_days is not None
            else DEFAULT_PAYMENT_TERM_DAYS
        )
        party_name = template.party.name if template.party is not None else None
        issue_dt = template.next_issue_date

        for _ in range(_MAX_RECURRING_STEPS):
            if template.end_date is not None and issue_dt > template.end_date:
                break
            expected_dt = issue_dt + timedelta(days=terms_days)
            if expected_dt > horizon_end:
                break
            if expected_dt >= as_of:
                amount = _recurring_payable_nok(
                    company, template, parsed_lines, tax_codes, issue_dt
                )
                if amount > ZERO:
                    events.append(
                        CashForecastEvent(
                            event_date=expected_dt,
                            category=ForecastCategory.FAST_FAKTURA,
                            category_label=CATEGORY_LABELS[ForecastCategory.FAST_FAKTURA],
                            description=(
                                f"Fast faktura: {template.title} "
                                f"(fakturadato {issue_dt.strftime('%d.%m.%Y')})"
                            ),
                            counterparty=party_name,
                            reference=template.title,
                            amount=amount,
                            is_projected=True,
                            is_overdue=False,
                            source_route="/faktura/",
                            source_id=template.id,
                        )
                    )
            next_dt = recurring_service.advance_date(issue_dt, template.interval)
            if next_dt <= issue_dt:  # pragma: no cover - defensive guard
                break
            issue_dt = next_dt

    return events


# --- 4. Upcoming MVA settlements (2700 / 2710 / 2740) -------------------------------


async def _mva_events(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    horizon_end: date,
) -> tuple[list[CashForecastEvent], list[CashForecastEvent]]:
    """Project net MVA payable/refundable from unsettled open periods and unpaid 2740."""
    if not company.vat_registered and company.vat_registered_until is None:
        return [], []

    setup = await naering_module.load(db, company)
    years = sorted({as_of.year - 1, as_of.year, horizon_end.year})
    overdue_cutoff = as_of - timedelta(days=_MVA_OVERDUE_LOOKBACK_DAYS)

    upcoming: list[CashForecastEvent] = []
    overdue: list[CashForecastEvent] = []

    # 4A. Unsettled open periods on 2700 / 2710.
    if not setup.is_split:
        range_start = date(years[0], 1, 1)
        range_end = date(years[-1], 12, 31)
        vat_rows = (
            await db.execute(
                select(
                    Transaction.gl_posting_date,
                    Account.account_number,
                    TransactionLine.debit,
                    TransactionLine.credit,
                )
                .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .join(Account, Account.id == TransactionLine.account_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                    Account.account_number.in_(
                        (OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, IMPORT_INPUT_VAT_ACCOUNT)
                    ),
                    Transaction.gl_posting_date >= range_start,
                    Transaction.gl_posting_date <= range_end,
                )
            )
        ).all()

        # Bucket posted 2700/2710 net liability per (year, period_index) in one pass.
        net_by_termin: dict[tuple[int, int], Decimal] = defaultdict(lambda: ZERO)
        for posting_date, acc_no, raw_debit, raw_credit in vat_rows:
            t = termin_for(setup.main.period_type, posting_date)
            debit = _to_decimal(raw_debit)
            credit = _to_decimal(raw_credit)
            if acc_no == OUTPUT_VAT_ACCOUNT:
                net_by_termin[(t.year, t.index)] += credit - debit
            else:
                net_by_termin[(t.year, t.index)] -= debit - credit

        for year in years:
            for termin in setup.main.terminer(year):
                if not vatstatus.was_registered_during(company, termin.start, termin.end):
                    continue
                deadline = termin.deadline(setup.main.category)
                if deadline > horizon_end or deadline < overdue_cutoff:
                    continue
                net = quantize_money(net_by_termin.get((termin.year, termin.index), ZERO))
                if net == ZERO:
                    continue
                is_overdue = deadline < as_of
                desc = (
                    f"MVA-oppgjør {termin.label}" if net > ZERO else f"MVA til gode {termin.label}"
                )
                event = CashForecastEvent(
                    event_date=deadline,
                    category=ForecastCategory.MVA,
                    category_label=CATEGORY_LABELS[ForecastCategory.MVA],
                    description=desc,
                    counterparty="Skatteetaten",
                    reference=termin.label,
                    amount=-net,
                    is_projected=True,
                    is_overdue=is_overdue,
                    source_route="/mva/",
                )
                if is_overdue:
                    overdue.append(event)
                else:
                    upcoming.append(event)
    else:
        for naering in setup.all:
            for year in years:
                for termin in naering.terminer(year):
                    if not vatstatus.was_registered_during(company, termin.start, termin.end):
                        continue
                    deadline = termin.deadline(naering.category)
                    if deadline > horizon_end or deadline < overdue_cutoff:
                        continue
                    balances = await mva_service.to_settle(db, company, termin, naering, setup)
                    net = quantize_money(balances.net)
                    if net == ZERO:
                        continue
                    is_overdue = deadline < as_of
                    desc = (
                        f"MVA-oppgjør {termin.label} ({naering.label.lower()})"
                        if net > ZERO
                        else f"MVA til gode {termin.label} ({naering.label.lower()})"
                    )
                    event = CashForecastEvent(
                        event_date=deadline,
                        category=ForecastCategory.MVA,
                        category_label=CATEGORY_LABELS[ForecastCategory.MVA],
                        description=desc,
                        counterparty="Skatteetaten",
                        reference=termin.label,
                        amount=-net,
                        is_projected=True,
                        is_overdue=is_overdue,
                        source_route="/mva/",
                    )
                    if is_overdue:
                        overdue.append(event)
                    else:
                        upcoming.append(event)

    # 4B. Already-settled unpaid balance on 2740 Oppgjørskonto mva.
    settled_row = (
        await db.execute(
            select(
                func.coalesce(func.sum(TransactionLine.debit), 0),
                func.coalesce(func.sum(TransactionLine.credit), 0),
                func.max(Transaction.transaction_date),
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Account.account_number == VAT_SETTLEMENT_ACCOUNT,
            )
        )
    ).one()
    owed_2740 = _to_decimal(settled_row[1]) - _to_decimal(settled_row[0])
    last_2740_date: date | None = settled_row[2]

    if owed_2740 != ZERO:
        closing_statuses = [s.value for s in FilingStatus if s.closes_term]
        latest_filing = await db.scalar(
            select(MvaFiling)
            .where(
                MvaFiling.company_id == company.id,
                MvaFiling.status.in_(closing_statuses),
            )
            .order_by(MvaFiling.year.desc(), MvaFiling.period_index.desc(), MvaFiling.id.desc())
            .limit(1)
        )
        if latest_filing is not None:
            filing_termin = mva_service.termin_of_filing(latest_filing)
            due_date = latest_filing.payment_due or filing_termin.deadline(
                Meldingskategori(latest_filing.category)
            )
            ref_label = filing_termin.label
        else:
            ref_date = last_2740_date or as_of
            fallback_termin = termin_for(setup.main.period_type, ref_date)
            due_date = fallback_termin.deadline(setup.main.category)
            ref_label = fallback_termin.label

        if due_date <= horizon_end:
            is_overdue = due_date < as_of
            desc = (
                f"Ubetalt mva på oppgjørskonto 2740 ({ref_label})"
                if owed_2740 > ZERO
                else f"Mva til gode på oppgjørskonto 2740 ({ref_label})"
            )
            event = CashForecastEvent(
                event_date=due_date,
                category=ForecastCategory.MVA,
                category_label=CATEGORY_LABELS[ForecastCategory.MVA],
                description=desc,
                counterparty="Skatteetaten",
                reference="Konto 2740",
                amount=-owed_2740,
                is_projected=False,
                is_overdue=is_overdue,
                source_route="/mva/",
            )
            if is_overdue:
                overdue.append(event)
            else:
                upcoming.append(event)

    return upcoming, overdue


# --- 5. Payroll obligations (2930 / 2600 / 2770 + forward projection) ---------------


async def _payroll_events(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    horizon_end: date,
) -> tuple[list[CashForecastEvent], list[CashForecastEvent]]:
    """Collect posted unpaid payroll liabilities and project upcoming payroll runs."""
    upcoming: list[CashForecastEvent] = []
    overdue: list[CashForecastEvent] = []

    # 5A. Query posted unpaid balances up to ``as_of`` on 2930, 2600, 2770.
    liability_accounts = (SALARY_PAYABLE_ACCOUNT, WITHHOLDING_TAX_ACCOUNT, AGA_PAYABLE_ACCOUNT)
    bal_rows = (
        await db.execute(
            select(
                Account.account_number,
                func.coalesce(func.sum(TransactionLine.debit), 0),
                func.coalesce(func.sum(TransactionLine.credit), 0),
                func.max(Transaction.transaction_date),
            )
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date <= as_of,
                Account.account_number.in_(liability_accounts),
            )
            .group_by(Account.account_number)
        )
    ).all()
    balances: dict[str, tuple[Decimal, date | None]] = {}
    for acc_no, raw_debit, raw_credit, max_dt in bal_rows:
        balances[str(acc_no)] = (_to_decimal(raw_credit) - _to_decimal(raw_debit), max_dt)

    # Load posted payroll runs across prior, current, and horizon years.
    run_years = sorted({as_of.year - 1, as_of.year, horizon_end.year})
    posted_runs = list(
        await db.scalars(
            select(PayrollRun)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRun.year.in_(run_years),
            )
            .order_by(PayrollRun.payday, PayrollRun.id)
        )
    )
    past_or_today_runs = [run for run in posted_runs if run.payday <= as_of]
    future_posted_runs = [run for run in posted_runs if as_of < run.payday <= horizon_end]
    covered_months = {(run.year, run.month) for run in posted_runs}

    # Unpaid posted net salary (2930)
    bal_2930, last_2930_date = balances.get(SALARY_PAYABLE_ACCOUNT, (ZERO, None))
    if bal_2930 > ZERO:
        due_2930 = (
            past_or_today_runs[-1].payday if past_or_today_runs else (last_2930_date or as_of)
        )
        if due_2930 <= horizon_end:
            is_overdue = due_2930 < as_of
            event = CashForecastEvent(
                event_date=due_2930,
                category=ForecastCategory.LONN,
                category_label=CATEGORY_LABELS[ForecastCategory.LONN],
                description="Skyldig nettolønn (konto 2930)",
                counterparty="Ansatte",
                reference="Konto 2930",
                amount=-bal_2930,
                is_projected=False,
                is_overdue=is_overdue,
                source_route="/lonn/",
            )
            if is_overdue:
                overdue.append(event)
            else:
                upcoming.append(event)

    # Unpaid posted forskuddstrekk (2600), due next business day after payday (2026 reform)
    bal_2600, last_2600_date = balances.get(WITHHOLDING_TAX_ACCOUNT, (ZERO, None))
    if bal_2600 > ZERO:
        base_payday = (
            past_or_today_runs[-1].payday if past_or_today_runs else (last_2600_date or as_of)
        )
        due_2600 = aga.forskuddstrekk_due_date(base_payday)
        if due_2600 <= horizon_end:
            is_overdue = due_2600 < as_of
            event = CashForecastEvent(
                event_date=due_2600,
                category=ForecastCategory.FORSKUDDSTREKK,
                category_label=CATEGORY_LABELS[ForecastCategory.FORSKUDDSTREKK],
                description="Skyldig forskuddstrekk (konto 2600)",
                counterparty="Skatteetaten",
                reference="Konto 2600",
                amount=-bal_2600,
                is_projected=False,
                is_overdue=is_overdue,
                source_route="/lonn/",
            )
            if is_overdue:
                overdue.append(event)
            else:
                upcoming.append(event)

    # Unpaid posted AGA (2770), allocated backwards across posted bimonthly terms
    bal_2770, last_2770_date = balances.get(AGA_PAYABLE_ACCOUNT, (ZERO, None))
    if bal_2770 > ZERO:
        aga_by_term: dict[tuple[date, str], Decimal] = defaultdict(lambda: ZERO)
        for run in past_or_today_runs:
            if run.total_aga > ZERO:
                key = (
                    aga.bimonthly_aga_due_date(run.year, run.month),
                    _aga_term_label(run.year, run.month),
                )
                aga_by_term[key] += quantize_money(run.total_aga)

        remaining_2770 = bal_2770
        for (aga_due, term_label), term_aga in sorted(
            aga_by_term.items(), key=lambda item: item[0][0], reverse=True
        ):
            if remaining_2770 <= ZERO:
                break
            alloc = min(remaining_2770, term_aga)
            remaining_2770 -= alloc
            if alloc > ZERO and aga_due <= horizon_end:
                is_overdue = aga_due < as_of
                event = CashForecastEvent(
                    event_date=aga_due,
                    category=ForecastCategory.AGA,
                    category_label=CATEGORY_LABELS[ForecastCategory.AGA],
                    description=f"Skyldig arbeidsgiveravgift {term_label} (konto 2770)",
                    counterparty="Skatteetaten",
                    reference="Konto 2770",
                    amount=-alloc,
                    is_projected=False,
                    is_overdue=is_overdue,
                    source_route="/lonn/",
                )
                if is_overdue:
                    overdue.append(event)
                else:
                    upcoming.append(event)

        if remaining_2770 > ZERO:
            ref_date = last_2770_date or as_of
            fallback_due = aga.bimonthly_aga_due_date(ref_date.year, ref_date.month)
            fallback_label = _aga_term_label(ref_date.year, ref_date.month)
            if fallback_due <= horizon_end:
                is_overdue = fallback_due < as_of
                event = CashForecastEvent(
                    event_date=fallback_due,
                    category=ForecastCategory.AGA,
                    category_label=CATEGORY_LABELS[ForecastCategory.AGA],
                    description=f"Skyldig arbeidsgiveravgift {fallback_label} (konto 2770)",
                    counterparty="Skatteetaten",
                    reference="Konto 2770",
                    amount=-remaining_2770,
                    is_projected=False,
                    is_overdue=is_overdue,
                    source_route="/lonn/",
                )
                if is_overdue:
                    overdue.append(event)
                else:
                    upcoming.append(event)

    # 5B. Already-posted future-dated payroll runs (exact booked amounts, not projected).
    posted_future_aga: dict[tuple[date, str], Decimal] = defaultdict(lambda: ZERO)
    for run in future_posted_runs:
        month_name = _MONTH_NAMES_NB[run.month - 1].lower()
        if run.total_net > ZERO:
            upcoming.append(
                CashForecastEvent(
                    event_date=run.payday,
                    category=ForecastCategory.LONN,
                    category_label=CATEGORY_LABELS[ForecastCategory.LONN],
                    description=f"Lønnsutbetaling {month_name} {run.year} (bokført)",
                    counterparty="Ansatte",
                    reference=run.period,
                    amount=-quantize_money(run.total_net),
                    is_projected=False,
                    is_overdue=False,
                    source_route="/lonn/",
                    source_id=run.id,
                )
            )
        ft_due = aga.forskuddstrekk_due_date(run.payday)
        if run.total_forskuddstrekk > ZERO and ft_due <= horizon_end:
            upcoming.append(
                CashForecastEvent(
                    event_date=ft_due,
                    category=ForecastCategory.FORSKUDDSTREKK,
                    category_label=CATEGORY_LABELS[ForecastCategory.FORSKUDDSTREKK],
                    description=f"Forskuddstrekk {month_name} {run.year} (bokført)",
                    counterparty="Skatteetaten",
                    reference=run.period,
                    amount=-quantize_money(run.total_forskuddstrekk),
                    is_projected=False,
                    is_overdue=False,
                    source_route="/lonn/",
                    source_id=run.id,
                )
            )
        aga_due = aga.bimonthly_aga_due_date(run.year, run.month)
        if run.total_aga > ZERO and aga_due <= horizon_end:
            posted_future_aga[(aga_due, _aga_term_label(run.year, run.month))] += quantize_money(
                run.total_aga
            )

    for (aga_due, term_label), amount in sorted(posted_future_aga.items()):
        if amount > ZERO:
            upcoming.append(
                CashForecastEvent(
                    event_date=aga_due,
                    category=ForecastCategory.AGA,
                    category_label=CATEGORY_LABELS[ForecastCategory.AGA],
                    description=f"Arbeidsgiveravgift {term_label} (bokført)",
                    counterparty="Skatteetaten",
                    reference=term_label,
                    amount=-amount,
                    is_projected=False,
                    is_overdue=False,
                    source_route="/lonn/",
                )
            )

    # 5C. Project future unposted payroll months from active employees/employments.
    employees = await lonn_service.list_employees(db, company, include_inactive=False)
    has_salaried_employment = any(
        emp_rel.monthly_salary > ZERO for emp in employees for emp_rel in emp.employments
    )
    if not has_salaried_employment:
        return upcoming, overdue

    settings_row = await lonn_service.get_settings_for_company(db, company)
    ytd_cache: dict[int, tuple[dict[int, dict[str, Decimal]], Decimal]] = {}
    running_emp_gross: dict[tuple[int, int], Decimal] = {}
    running_aga_basis: dict[int, Decimal] = {}

    projected_aga: dict[tuple[date, str], Decimal] = defaultdict(lambda: ZERO)
    yr, mo = as_of.year, as_of.month
    while date(yr, mo, 1) <= horizon_end:
        if (yr, mo) not in covered_months:
            payday = lonn_service._default_payday(yr, mo, settings_row.default_payday_day)
            if as_of <= payday <= horizon_end:
                if yr not in ytd_cache:
                    ytd_by_emp, ytd_aga_basis = await lonn_service._ytd_totals_for_year(
                        db, company, yr
                    )
                    ytd_cache[yr] = (ytd_by_emp, ytd_aga_basis)
                    running_aga_basis[yr] = ytd_aga_basis
                    for emp_id, vals in ytd_by_emp.items():
                        running_emp_gross[(yr, emp_id)] = vals.get("gross", ZERO)

                period_start = date(yr, mo, 1)
                period_end = date(yr, mo, calendar.monthrange(yr, mo)[1])

                month_net = ZERO
                month_tax = ZERO
                month_aga = ZERO

                for emp in employees:
                    employment = lonn_service._active_employment_for_period(
                        emp.employments, period_start, period_end
                    )
                    if employment is None or employment.monthly_salary <= ZERO:
                        continue
                    gross = quantize_money(employment.monthly_salary)
                    prev_gross = running_emp_gross.get((yr, emp.id), ZERO)
                    card_input = TaxCardInput(
                        skattekort_type=SkattekortType(emp.skattekort_type),
                        tabellnummer=emp.skattekort_tabell,
                        prosent=emp.skattekort_prosent,
                        frikort_belop=emp.skattekort_frikort_belop,
                        frikort_brukt=emp.skattekort_frikort_brukt + prev_gross,
                    )
                    withholding = skattetrekk.compute_withholding(
                        regular_gross=gross,
                        extra_taxable=ZERO,
                        holiday_pay_payout=ZERO,
                        card=card_input,
                        year=yr,
                        halv_skatt=False,
                    )
                    tax_amt = quantize_money(withholding.amount)
                    net_amt = quantize_money(gross - tax_amt)
                    otp_amt = quantize_money(gross * settings_row.otp_rate)
                    aga_basis = gross + otp_amt
                    aga_calc = aga.compute_aga(
                        aga_basis,
                        zone=settings_row.aga_zone,
                        year=yr,
                        beregningsregel=settings_row.aga_beregningsregel,
                        ytd_zone_1a_basis=running_aga_basis.get(yr, ZERO),
                    )
                    running_aga_basis[yr] = running_aga_basis.get(yr, ZERO) + aga_basis
                    running_emp_gross[(yr, emp.id)] = prev_gross + gross

                    month_net += net_amt
                    month_tax += tax_amt
                    month_aga += quantize_money(aga_calc.amount)

                month_name = _MONTH_NAMES_NB[mo - 1].lower()
                period_key = f"{yr:04d}-{mo:02d}"
                if month_net > ZERO:
                    upcoming.append(
                        CashForecastEvent(
                            event_date=payday,
                            category=ForecastCategory.LONN,
                            category_label=CATEGORY_LABELS[ForecastCategory.LONN],
                            description=f"Beregnet lønnsutbetaling {month_name} {yr}",
                            counterparty="Ansatte",
                            reference=period_key,
                            amount=-month_net,
                            is_projected=True,
                            is_overdue=False,
                            source_route="/lonn/",
                        )
                    )
                ft_due = aga.forskuddstrekk_due_date(payday)
                if month_tax > ZERO and ft_due <= horizon_end:
                    upcoming.append(
                        CashForecastEvent(
                            event_date=ft_due,
                            category=ForecastCategory.FORSKUDDSTREKK,
                            category_label=CATEGORY_LABELS[ForecastCategory.FORSKUDDSTREKK],
                            description=f"Beregnet forskuddstrekk {month_name} {yr}",
                            counterparty="Skatteetaten",
                            reference=period_key,
                            amount=-month_tax,
                            is_projected=True,
                            is_overdue=False,
                            source_route="/lonn/",
                        )
                    )
                aga_due = aga.bimonthly_aga_due_date(yr, mo)
                if month_aga > ZERO and aga_due <= horizon_end:
                    projected_aga[(aga_due, _aga_term_label(yr, mo))] += month_aga

        yr, mo = _next_month(yr, mo)

    for (aga_due, term_label), amount in sorted(projected_aga.items()):
        if amount > ZERO:
            upcoming.append(
                CashForecastEvent(
                    event_date=aga_due,
                    category=ForecastCategory.AGA,
                    category_label=CATEGORY_LABELS[ForecastCategory.AGA],
                    description=f"Beregnet arbeidsgiveravgift {term_label}",
                    counterparty="Skatteetaten",
                    reference=term_label,
                    amount=-amount,
                    is_projected=True,
                    is_overdue=False,
                    source_route="/lonn/",
                )
            )

    return upcoming, overdue


# --- Timeline & KPI aggregation -----------------------------------------------------


def _build_weekly_points(
    opening_balance: Decimal,
    as_of: date,
    horizon_end: date,
    events: list[CashForecastEvent],
) -> tuple[CashForecastPoint, ...]:
    """Partition ``[as_of, horizon_end]`` into contiguous ISO week buckets."""
    by_date: dict[date, list[CashForecastEvent]] = defaultdict(list)
    for event in events:
        by_date[event.event_date].append(event)

    spans_years = as_of.isocalendar().year != horizon_end.isocalendar().year
    points: list[CashForecastPoint] = []
    running = opening_balance
    cursor = as_of

    while cursor <= horizon_end:
        days_to_sunday = 6 - cursor.weekday()
        bucket_end = min(horizon_end, cursor + timedelta(days=days_to_sunday))
        iso = cursor.isocalendar()
        period = f"{iso.year}-W{iso.week:02d}"
        label = f"Uke {iso.week} ({iso.year})" if spans_years else f"Uke {iso.week}"

        inflows = ZERO
        outflows = ZERO
        count = 0
        day = cursor
        while day <= bucket_end:
            for ev in by_date.get(day, ()):
                count += 1
                if ev.amount >= ZERO:
                    inflows += ev.amount
                else:
                    outflows += -ev.amount
            day += timedelta(days=1)

        net = inflows - outflows
        closing = running + net
        points.append(
            CashForecastPoint(
                period=period,
                label=label,
                start_date=cursor,
                end_date=bucket_end,
                opening_balance=running,
                inflows=inflows,
                outflows=outflows,
                net_change=net,
                closing_balance=closing,
                event_count=count,
            )
        )
        running = closing
        cursor = bucket_end + timedelta(days=1)

    return tuple(points)


def _build_monthly_points(
    opening_balance: Decimal,
    as_of: date,
    horizon_end: date,
    events: list[CashForecastEvent],
) -> tuple[CashForecastPoint, ...]:
    """Partition ``[as_of, horizon_end]`` into contiguous calendar month buckets."""
    by_ym: dict[tuple[int, int], list[CashForecastEvent]] = defaultdict(list)
    for event in events:
        by_ym[(event.event_date.year, event.event_date.month)].append(event)

    points: list[CashForecastPoint] = []
    running = opening_balance
    yr, mo = as_of.year, as_of.month

    while date(yr, mo, 1) <= horizon_end:
        bucket_start = as_of if (yr == as_of.year and mo == as_of.month) else date(yr, mo, 1)
        last_dom = date(yr, mo, calendar.monthrange(yr, mo)[1])
        bucket_end = min(horizon_end, last_dom)

        inflows = ZERO
        outflows = ZERO
        bucket_events = by_ym.get((yr, mo), [])
        for ev in bucket_events:
            if ev.amount >= ZERO:
                inflows += ev.amount
            else:
                outflows += -ev.amount

        net = inflows - outflows
        closing = running + net
        points.append(
            CashForecastPoint(
                period=f"{yr:04d}-{mo:02d}",
                label=f"{_MONTH_NAMES_NB[mo - 1]} {yr}",
                start_date=bucket_start,
                end_date=bucket_end,
                opening_balance=running,
                inflows=inflows,
                outflows=outflows,
                net_change=net,
                closing_balance=closing,
                event_count=len(bucket_events),
            )
        )
        running = closing
        yr, mo = _next_month(yr, mo)

    return tuple(points)


def _lowest_daily_balance(
    opening_balance: Decimal,
    as_of: date,
    events: list[CashForecastEvent],
) -> tuple[Decimal, date]:
    """Walk daily netted cash flows to find the exact minimum projected balance and date."""
    by_date: dict[date, Decimal] = defaultdict(lambda: ZERO)
    for ev in events:
        by_date[ev.event_date] += ev.amount

    running = opening_balance
    lowest = opening_balance
    lowest_date = as_of

    for day in sorted(by_date):
        running += by_date[day]
        if running < lowest:
            lowest = running
            lowest_date = day

    return quantize_money(lowest), lowest_date


def _build_warnings(
    *,
    opening_balance: Decimal,
    gl_opening_balance: Decimal,
    lowest_balance: Decimal,
    lowest_balance_date: date,
    goes_negative: bool,
    overdue_receivables_total: Decimal,
    overdue_payables_total: Decimal,
    live_booked_total: Decimal | None = None,
    gl_vs_live_bank_diff: Decimal | None = None,
    pending_psd2_payments_count: int = 0,
    pending_psd2_payments_total: Decimal = ZERO,
    missing_live_balance_warning: bool = False,
) -> tuple[str, ...]:
    """Generate plain Norwegian Bokmål liquidity warnings."""
    warnings: list[str] = []
    if missing_live_balance_warning:
        warnings.append(
            "Ingen sanntidssaldo i NOK fra bankkobling (PSD2) er tilgjengelig ennå. "
            "Prognosen starter fra bokført saldo i hovedboken."
        )
    if goes_negative:
        date_str = lowest_balance_date.strftime("%d.%m.%Y")
        if opening_balance < ZERO:
            warnings.append(
                f"Nåværende banksaldo er allerede negativ ({_kroner(opening_balance)} kr), og "
                f"laveste forventede saldo i perioden er {_kroner(lowest_balance)} kr ({date_str})."
            )
        else:
            warnings.append(
                f"Forventet banksaldo går under 0 kr og når {_kroner(lowest_balance)} kr den "
                f"{date_str}. Følg opp utestående kundefordringer eller planlegg likviditetsbuffer "
                "i god tid."
            )

    if overdue_receivables_total >= OVERDUE_RECEIVABLES_WARNING_THRESHOLD or (
        overdue_receivables_total > ZERO and goes_negative
    ):
        warnings.append(
            f"Du har {_kroner(overdue_receivables_total)} kr i forfalte kundefordringer som "
            "ikke er medregnet i prognosen. Følg opp innbetalingene eller send purring under "
            "Faktura."
        )

    if overdue_payables_total > ZERO:
        warnings.append(
            f"Du har {_kroner(overdue_payables_total)} kr i forfalte utbetalinger som ikke er "
            "registrert betalt ennå. Disse kommer i tillegg til utbetalingene i prognosen."
        )

    if (
        live_booked_total is not None
        and gl_vs_live_bank_diff is not None
        and abs(gl_vs_live_bank_diff) >= LIVE_BANK_DIFF_WARNING_THRESHOLD
    ):
        warnings.append(
            f"Bokført saldo i banken ({_kroner(live_booked_total)} kr) avviker fra hovedbokens "
            f"banksaldo ({_kroner(gl_opening_balance)} kr) med {_kroner(gl_vs_live_bank_diff)} kr. "
            "Kontroller uavstemte bevegelser under Bankavstemming."
        )

    if pending_psd2_payments_count > 0:
        noun = (
            "ventende PSD2-betaling"
            if pending_psd2_payments_count == 1
            else "ventende PSD2-betalinger"
        )
        if pending_psd2_payments_total > ZERO:
            warnings.append(
                f"Du har {pending_psd2_payments_count} {noun} på til sammen "
                f"{_kroner(pending_psd2_payments_total)} kr som venter på godkjenning eller "
                "behandling i banken."
            )
        else:
            warnings.append(
                f"Du har {pending_psd2_payments_count} {noun} som venter på godkjenning eller "
                "behandling i banken."
            )

    return tuple(warnings)


# --- Public entry point -------------------------------------------------------------


async def build_cash_forecast(
    db: AsyncSession,
    company: Company,
    *,
    today: date | None = None,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    include_recurring: bool = True,
    include_payroll: bool = True,
    include_mva: bool = True,
    use_live_bank_balance: bool = False,
    include_psd2: bool = True,
) -> CashForecast:
    """Build a complete, deterministic, øre-exact Cash Flow Forecast for ``company``."""
    as_of = today or today_in_norway()
    clamped_days = max(MIN_HORIZON_DAYS, min(MAX_HORIZON_DAYS, horizon_days))
    horizon_end = as_of + timedelta(days=clamped_days)

    gl_opening_balance, cash_accounts = await _opening_cash_accounts(db, company, as_of)
    if include_psd2:
        (
            live_bank_accounts,
            live_booked_total,
            live_available_total,
            pending_psd2_count,
            pending_psd2_total,
        ) = await _live_psd2_context(db, company)
    else:
        live_bank_accounts = ()
        live_booked_total = None
        live_available_total = None
        pending_psd2_count = 0
        pending_psd2_total = ZERO
    gl_vs_live_bank_diff = (
        (live_booked_total - gl_opening_balance).quantize(ORE)
        if live_booked_total is not None
        else None
    )

    opening_balance_source: Literal["gl", "live_bank"] = "gl"
    opening_balance = gl_opening_balance
    missing_live_balance_warning = False
    if use_live_bank_balance and include_psd2:
        live_start = live_available_total if live_available_total is not None else live_booked_total
        if live_start is not None:
            opening_balance = live_start
            opening_balance_source = "live_bank"
        else:
            missing_live_balance_warning = True

    upcoming: list[CashForecastEvent] = []
    overdue: list[CashForecastEvent] = []

    cust_up, cust_over = await _customer_invoice_events(
        db, company, as_of=as_of, horizon_end=horizon_end
    )
    upcoming.extend(cust_up)
    overdue.extend(cust_over)

    sup_up, sup_over = await _supplier_invoice_events(
        db, company, as_of=as_of, horizon_end=horizon_end
    )
    upcoming.extend(sup_up)
    overdue.extend(sup_over)

    if include_recurring:
        upcoming.extend(
            await _recurring_invoice_events(db, company, as_of=as_of, horizon_end=horizon_end)
        )

    if include_mva:
        mva_up, mva_over = await _mva_events(db, company, as_of=as_of, horizon_end=horizon_end)
        upcoming.extend(mva_up)
        overdue.extend(mva_over)

    if include_payroll:
        pay_up, pay_over = await _payroll_events(db, company, as_of=as_of, horizon_end=horizon_end)
        upcoming.extend(pay_up)
        overdue.extend(pay_over)

    upcoming.sort(
        key=lambda ev: (
            ev.event_date,
            0 if ev.amount >= ZERO else 1,
            ev.category.value,
            ev.reference or "",
            ev.description,
        )
    )
    overdue.sort(
        key=lambda ev: (
            ev.event_date,
            0 if ev.amount < ZERO else 1,
            ev.category.value,
            ev.reference or "",
            ev.description,
        )
    )

    total_inflows = quantize_money(sum((ev.amount for ev in upcoming if ev.amount > ZERO), ZERO))
    total_outflows = quantize_money(sum((-ev.amount for ev in upcoming if ev.amount < ZERO), ZERO))
    net_change = quantize_money(total_inflows - total_outflows)
    ending_balance = quantize_money(opening_balance + net_change)

    lowest_balance, lowest_balance_date = _lowest_daily_balance(opening_balance, as_of, upcoming)
    goes_negative = lowest_balance < ZERO

    overdue_receivables_total = quantize_money(
        sum((ev.amount for ev in overdue if ev.amount > ZERO), ZERO)
    )
    overdue_payables_total = quantize_money(
        sum((-ev.amount for ev in overdue if ev.amount < ZERO), ZERO)
    )

    weekly_points = _build_weekly_points(opening_balance, as_of, horizon_end, upcoming)
    monthly_points = _build_monthly_points(opening_balance, as_of, horizon_end, upcoming)
    warnings = _build_warnings(
        opening_balance=opening_balance,
        gl_opening_balance=gl_opening_balance,
        lowest_balance=lowest_balance,
        lowest_balance_date=lowest_balance_date,
        goes_negative=goes_negative,
        overdue_receivables_total=overdue_receivables_total,
        overdue_payables_total=overdue_payables_total,
        live_booked_total=live_booked_total,
        gl_vs_live_bank_diff=gl_vs_live_bank_diff,
        pending_psd2_payments_count=pending_psd2_count,
        pending_psd2_payments_total=pending_psd2_total,
        missing_live_balance_warning=missing_live_balance_warning,
    )

    return CashForecast(
        company_id=company.id,
        as_of=as_of,
        horizon_days=clamped_days,
        horizon_end=horizon_end,
        include_recurring=include_recurring,
        include_payroll=include_payroll,
        include_mva=include_mva,
        opening_balance=opening_balance,
        ending_balance=ending_balance,
        lowest_balance=lowest_balance,
        lowest_balance_date=lowest_balance_date,
        goes_negative=goes_negative,
        total_inflows=total_inflows,
        total_outflows=total_outflows,
        net_change=net_change,
        overdue_receivables_total=overdue_receivables_total,
        overdue_payables_total=overdue_payables_total,
        cash_accounts=cash_accounts,
        weekly_points=weekly_points,
        monthly_points=monthly_points,
        events=tuple(upcoming),
        overdue_items=tuple(overdue),
        warnings=warnings,
        opening_balance_source=opening_balance_source,
        gl_opening_balance=gl_opening_balance,
        live_bank_accounts=live_bank_accounts,
        live_booked_total=live_booked_total,
        live_available_total=live_available_total,
        gl_vs_live_bank_diff=gl_vs_live_bank_diff,
        pending_psd2_payments_count=pending_psd2_count,
        pending_psd2_payments_total=pending_psd2_total,
    )
