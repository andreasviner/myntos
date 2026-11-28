"""Statutory bookkeeping specifications (bokføringsloven § 5).

Read-only, deterministic, Decimal-exact reports derived directly from posted
ledger lines, strictly scoped to one company:

- **Saldobalanse** (trial balance) for any date range ``[fra, til]``
- **Hovedbok** (general ledger / kontospesifikasjon) for any date range,
  optionally narrowed to one account
- **Kunde- og leverandørspesifikasjon** (sub-ledger open items & aging) as of
  any cutoff date ``per``, reconciling to the control account (1500/2400) to
  the exact øre
- **MVA-spesifikasjon** (VAT report) for any date range, grouped by SAF-T VAT
  code with underlying posted voucher lines

Every monetary calculation uses :class:`~decimal.Decimal` in øre. No floats
touch any amount.

Journal semantics match :mod:`myntos.domain.ledger.report` and
:mod:`myntos.saft.service`:

- The ``IB`` (opening balance) journal dated on or before ``fra`` is treated as
  opening balance rather than period movement, so a full-year trial balance or
  general ledger shows carried-in balances in IB and the year's operational
  activity in period debit/credit.
- The ``AVS`` (year-end closing) journal is part of the ledger on its closing
  date: closing moves a finished year's result from P&L/disposition accounts to
  equity so the following year opens with zero undisposed prior-year result.
- Profit-and-loss accounts reset to zero at the start of every financial year
  (``date(fra.year, 1, 1)``). If an earlier year has not yet been closed, its
  undisposed net result is surfaced as a clearly marked derived equity row in
  the trial balance so opening and closing totals prove ``debit == credit``
  without altering any real account's ledger balance.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.faktura.models import InvoiceStatus, SalesDocument
from myntos.domain.ledger.chart import (
    OPENING_JOURNAL_ID,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
)
from myntos.domain.ledger.errors import AccountNotFoundError, InvalidReportPeriodError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    FinancialYear,
    Journal,
    Party,
    PartyType,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.mva.codes import DISPLAY_ORDER, MVA_CODES, CodeKind

ZERO = Decimal("0.00")
_OSLO = ZoneInfo("Europe/Oslo")


def today_in_norway() -> date:
    """Current calendar date in Europe/Oslo."""
    return utc_now().astimezone(_OSLO).date()


def _to_decimal(value: object) -> Decimal:
    if value is None:
        return ZERO
    if isinstance(value, Decimal):
        return value.quantize(ZERO)
    return Decimal(str(value)).quantize(ZERO)


def _record_sort_key(record_id: str | None) -> tuple[int, str]:
    raw = record_id or ""
    if raw.isdigit():
        return (int(raw), raw)
    return (0, raw.zfill(18))


async def default_period(db: AsyncSession, company: Company) -> tuple[date, date]:
    """The latest financial year of ``company``, or the current calendar year if none exists."""
    latest = await db.scalar(
        select(FinancialYear)
        .where(FinancialYear.company_id == company.id)
        .order_by(FinancialYear.year.desc())
        .limit(1)
    )
    if latest is not None:
        return latest.start_date, latest.end_date
    year = today_in_norway().year
    return date(year, 1, 1), date(year, 12, 31)


async def resolve_period(
    db: AsyncSession,
    company: Company,
    start_date: date | None,
    end_date: date | None,
) -> tuple[date, date]:
    """Validate an optional ``(fra, til)`` pair, defaulting to the company's latest year."""
    if start_date is None and end_date is None:
        return await default_period(db, company)
    if start_date is None or end_date is None:
        raise InvalidReportPeriodError("oppgi både fra-dato og til-dato for perioden")
    if start_date > end_date:
        raise InvalidReportPeriodError("fra-dato kan ikke være etter til-dato")
    return start_date, end_date


# --- 1. Saldobalanse (Trial Balance) ----------------------------------------------


@dataclass(frozen=True)
class TrialBalanceRow:
    """One account line in the trial balance (signed debit minus credit)."""

    account_number: str
    description: str
    account_type: AccountType
    opening_balance: Decimal
    period_debit: Decimal
    period_credit: Decimal
    period_net: Decimal
    closing_balance: Decimal
    #: True only on the derived «Udisponert resultat tidligere år» equity line
    #: shown when an earlier year has not yet been closed through Årsavslutning.
    is_derived: bool = False


@dataclass(frozen=True)
class TrialBalanceTotals:
    """Column sums proving debit == credit across IB, period movements, and UB."""

    opening_debit: Decimal
    opening_credit: Decimal
    period_debit: Decimal
    period_credit: Decimal
    period_net: Decimal
    closing_debit: Decimal
    closing_credit: Decimal

    @property
    def balanced(self) -> bool:
        return (
            self.opening_debit == self.opening_credit
            and self.period_debit == self.period_credit
            and self.closing_debit == self.closing_credit
        )


@dataclass(frozen=True)
class TrialBalance:
    start_date: date
    end_date: date
    rows: tuple[TrialBalanceRow, ...]
    totals: TrialBalanceTotals
    #: Prior-year (< start_date.year) net P&L balance not yet moved to equity
    #: by an AVS closing voucher. Zero once prior years are closed.
    undisposed_prior_result: Decimal


async def trial_balance(
    db: AsyncSession,
    *,
    company: Company,
    start_date: date,
    end_date: date,
    include_zero: bool = False,
) -> TrialBalance:
    """Compute Saldobalanse for ``[start_date, end_date]``.

    Balance-sheet accounts carry their cumulative balance from all earlier
    entries (plus any ``IB`` voucher dated ``<= start_date``) into
    ``opening_balance``. Income and cost accounts open each financial year at
    zero, carrying only same-year entries dated before ``start_date``.

    If prior years contain undisposed P&L balances (because they have not been
    closed yet), that cumulative amount is included as a derived equity row
    «Udisponert resultat tidligere år» so ``opening_debit == opening_credit``
    and ``closing_debit == closing_credit`` always hold while every real account
    keeps its exact posted balance.
    """
    if start_date > end_date:
        raise InvalidReportPeriodError("fra-dato kan ikke være etter til-dato")

    accounts = list(
        await db.scalars(
            select(Account).where(Account.company_id == company.id).order_by(Account.account_number)
        )
    )
    by_id = {account.id: account for account in accounts}

    year_start = date(start_date.year, 1, 1)

    # 1. All posted lines dated strictly before start_date.year (prior years).
    prior_net: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for account_id, debit, credit in await db.execute(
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
            Transaction.transaction_date < year_start,
        )
        .group_by(TransactionLine.account_id)
    ):
        prior_net[account_id] = _to_decimal(debit) - _to_decimal(credit)

    # 2. Same-year lines strictly before start_date, PLUS any IB journal lines
    #    dated on start_date itself (so Jan 1 opening vouchers land in IB).
    ytd_before_net: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for account_id, debit, credit in await db.execute(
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
            Transaction.transaction_date >= year_start,
            (
                (Transaction.transaction_date < start_date)
                | (
                    (Journal.journal_id == OPENING_JOURNAL_ID)
                    & (Transaction.transaction_date == start_date)
                )
            ),
        )
        .group_by(TransactionLine.account_id)
    ):
        ytd_before_net[account_id] = _to_decimal(debit) - _to_decimal(credit)

    # 3. Period movements in [start_date, end_date], excluding IB lines on
    #    start_date itself (already counted in IB above).
    period_debit: dict[int, Decimal] = defaultdict(lambda: ZERO)
    period_credit: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for account_id, debit, credit in await db.execute(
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
            Transaction.transaction_date >= start_date,
            Transaction.transaction_date <= end_date,
            ~(
                (Journal.journal_id == OPENING_JOURNAL_ID)
                & (Transaction.transaction_date == start_date)
            ),
        )
        .group_by(TransactionLine.account_id)
    ):
        period_debit[account_id] = _to_decimal(debit)
        period_credit[account_id] = _to_decimal(credit)

    undisposed_prior = ZERO
    for account_id, net in prior_net.items():
        account = by_id.get(account_id)
        if account is not None and not account.account_type.is_balance_account:
            undisposed_prior += net

    rows: list[TrialBalanceRow] = []
    for account in accounts:
        if account.account_type.is_balance_account:
            opening = prior_net[account.id] + ytd_before_net[account.id]
        else:
            opening = ytd_before_net[account.id]
        p_deb = period_debit[account.id]
        p_cred = period_credit[account.id]
        p_net = p_deb - p_cred
        closing = opening + p_net
        if (
            not include_zero
            and opening == ZERO
            and p_deb == ZERO
            and p_cred == ZERO
            and closing == ZERO
        ):
            continue
        rows.append(
            TrialBalanceRow(
                account_number=account.account_number,
                description=account.description,
                account_type=account.account_type,
                opening_balance=opening,
                period_debit=p_deb,
                period_credit=p_cred,
                period_net=p_net,
                closing_balance=closing,
            )
        )

    if undisposed_prior != ZERO:
        rows.append(
            TrialBalanceRow(
                account_number="",
                description="Udisponert resultat tidligere år",
                account_type=AccountType.EGENKAPITAL,
                opening_balance=undisposed_prior,
                period_debit=ZERO,
                period_credit=ZERO,
                period_net=ZERO,
                closing_balance=undisposed_prior,
                is_derived=True,
            )
        )

    opening_debit_total = sum((r.opening_balance for r in rows if r.opening_balance > ZERO), ZERO)
    opening_credit_total = sum((-r.opening_balance for r in rows if r.opening_balance < ZERO), ZERO)
    period_debit_total = sum((r.period_debit for r in rows), ZERO)
    period_credit_total = sum((r.period_credit for r in rows), ZERO)
    closing_debit_total = sum((r.closing_balance for r in rows if r.closing_balance > ZERO), ZERO)
    closing_credit_total = sum((-r.closing_balance for r in rows if r.closing_balance < ZERO), ZERO)

    return TrialBalance(
        start_date=start_date,
        end_date=end_date,
        rows=tuple(rows),
        totals=TrialBalanceTotals(
            opening_debit=opening_debit_total,
            opening_credit=opening_credit_total,
            period_debit=period_debit_total,
            period_credit=period_credit_total,
            period_net=period_debit_total - period_credit_total,
            closing_debit=closing_debit_total,
            closing_credit=closing_credit_total,
        ),
        undisposed_prior_result=-undisposed_prior,
    )


# --- 2. Hovedbok (General Ledger specification) -----------------------------------


@dataclass(frozen=True)
class GeneralLedgerLine:
    transaction_date: date
    voucher_id: int
    voucher_no: str
    journal: str
    description: str
    party_name: str | None
    tax_code: str | None
    debit: Decimal
    credit: Decimal
    running_balance: Decimal


@dataclass(frozen=True)
class GeneralLedgerAccount:
    account_number: str
    description: str
    account_type: AccountType
    opening_balance: Decimal
    period_debit: Decimal
    period_credit: Decimal
    closing_balance: Decimal
    lines: tuple[GeneralLedgerLine, ...]


@dataclass(frozen=True)
class GeneralLedger:
    start_date: date
    end_date: date
    account_filter: str | None
    accounts: tuple[GeneralLedgerAccount, ...]
    total_debit: Decimal
    total_credit: Decimal
    line_count: int


async def general_ledger(
    db: AsyncSession,
    *,
    company: Company,
    start_date: date,
    end_date: date,
    account_number: str | None = None,
) -> GeneralLedger:
    """Compute Hovedbok (kontospesifikasjon, bokføringsloven § 5 første ledd nr. 2).

    Lists every account with an opening balance or posted lines in
    ``[start_date, end_date]`` (or the single requested ``account_number``, even
    when empty), with chronological posted lines and running balance.
    """
    if start_date > end_date:
        raise InvalidReportPeriodError("fra-dato kan ikke være etter til-dato")

    account_filter = account_number.strip() if account_number else None
    account_query = select(Account).where(Account.company_id == company.id)
    if account_filter:
        account_query = account_query.where(Account.account_number == account_filter)
    accounts = list(await db.scalars(account_query.order_by(Account.account_number)))
    if account_filter and not accounts:
        raise AccountNotFoundError(f"kontoplanen har ingen konto {account_filter}")

    account_ids = [account.id for account in accounts]
    if not account_ids:
        return GeneralLedger(
            start_date=start_date,
            end_date=end_date,
            account_filter=account_filter,
            accounts=(),
            total_debit=ZERO,
            total_credit=ZERO,
            line_count=0,
        )

    year_start = date(start_date.year, 1, 1)

    # Opening balances: balance accounts take all lines < start_date plus IB on
    # start_date; P&L accounts take same-year lines < start_date (non-IB).
    prior_net: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for acc_id, debit, credit in await db.execute(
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
            TransactionLine.account_id.in_(account_ids),
            Transaction.transaction_date < year_start,
        )
        .group_by(TransactionLine.account_id)
    ):
        prior_net[acc_id] = _to_decimal(debit) - _to_decimal(credit)

    ytd_before_net: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for acc_id, debit, credit in await db.execute(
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
            TransactionLine.account_id.in_(account_ids),
            Transaction.transaction_date >= year_start,
            (
                (Transaction.transaction_date < start_date)
                | (
                    (Journal.journal_id == OPENING_JOURNAL_ID)
                    & (Transaction.transaction_date == start_date)
                )
            ),
        )
        .group_by(TransactionLine.account_id)
    ):
        ytd_before_net[acc_id] = _to_decimal(debit) - _to_decimal(credit)

    # Fetch chronological lines in [start_date, end_date], excluding IB on start_date.
    raw_lines = (
        await db.execute(
            select(
                TransactionLine.account_id,
                Transaction.transaction_date,
                Transaction.id,
                Transaction.transaction_id,
                Journal.journal_id,
                Transaction.description,
                TransactionLine.description,
                TransactionLine.record_id,
                TransactionLine.id,
                TransactionLine.debit,
                TransactionLine.credit,
                Party.name,
                TaxCode.code,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .outerjoin(
                Party,
                (Party.id == TransactionLine.party_id) & (Party.company_id == company.id),
            )
            .outerjoin(
                TaxCode,
                (TaxCode.id == TransactionLine.tax_code_id) & (TaxCode.company_id == company.id),
            )
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                TransactionLine.account_id.in_(account_ids),
                Transaction.transaction_date >= start_date,
                Transaction.transaction_date <= end_date,
                ~(
                    (Journal.journal_id == OPENING_JOURNAL_ID)
                    & (Transaction.transaction_date == start_date)
                ),
            )
            .order_by(Transaction.transaction_date, Transaction.id, TransactionLine.id)
        )
    ).all()

    by_account: dict[
        int,
        list[
            tuple[
                date,
                int,
                str,
                str,
                str,
                str | None,
                str | None,
                Decimal,
                Decimal,
                tuple[int, str],
                int,
            ]
        ],
    ] = defaultdict(list)
    for (
        acc_id,
        tx_date,
        tx_pk,
        voucher_no,
        journal_code,
        tx_desc,
        line_desc,
        record_id,
        line_pk,
        debit,
        credit,
        party_name,
        tax_code,
    ) in raw_lines:
        text = (line_desc or "").strip() or (tx_desc or "").strip()
        by_account[acc_id].append(
            (
                tx_date,
                int(tx_pk),
                str(voucher_no),
                str(journal_code),
                text,
                str(party_name) if party_name is not None else None,
                str(tax_code) if tax_code is not None else None,
                _to_decimal(debit),
                _to_decimal(credit),
                _record_sort_key(record_id),
                int(line_pk),
            )
        )

    gl_accounts: list[GeneralLedgerAccount] = []
    total_debit = ZERO
    total_credit = ZERO
    total_lines = 0

    for account in accounts:
        opening = (
            prior_net[account.id] + ytd_before_net[account.id]
            if account.account_type.is_balance_account
            else ytd_before_net[account.id]
        )
        entries = sorted(
            by_account.get(account.id, []),
            key=lambda item: (item[0], item[1], item[9], item[10]),
        )
        if not account_filter and opening == ZERO and not entries:
            continue

        running = opening
        p_deb = ZERO
        p_cred = ZERO
        built_lines: list[GeneralLedgerLine] = []
        for (
            tx_date,
            tx_pk,
            voucher_no,
            journal_code,
            text,
            party_name,
            tax_code,
            debit,
            credit,
            _,
            _,
        ) in entries:
            running += debit - credit
            p_deb += debit
            p_cred += credit
            built_lines.append(
                GeneralLedgerLine(
                    transaction_date=tx_date,
                    voucher_id=tx_pk,
                    voucher_no=voucher_no,
                    journal=journal_code,
                    description=text,
                    party_name=party_name,
                    tax_code=tax_code,
                    debit=debit,
                    credit=credit,
                    running_balance=running,
                )
            )

        total_debit += p_deb
        total_credit += p_cred
        total_lines += len(built_lines)
        gl_accounts.append(
            GeneralLedgerAccount(
                account_number=account.account_number,
                description=account.description,
                account_type=account.account_type,
                opening_balance=opening,
                period_debit=p_deb,
                period_credit=p_cred,
                closing_balance=opening + p_deb - p_cred,
                lines=tuple(built_lines),
            )
        )

    return GeneralLedger(
        start_date=start_date,
        end_date=end_date,
        account_filter=account_filter,
        accounts=tuple(gl_accounts),
        total_debit=total_debit,
        total_credit=total_credit,
        line_count=total_lines,
    )


# --- 3. Kunde- og leverandørspesifikasjon (Reskontro / Open Items & Aging) --------


@dataclass(frozen=True)
class AgingBreakdown:
    """Open balance split by days overdue as of ``as_of``."""

    ikke_forfalt: Decimal = ZERO
    dager_1_30: Decimal = ZERO
    dager_31_60: Decimal = ZERO
    dager_61_90: Decimal = ZERO
    over_90: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return (
            self.ikke_forfalt + self.dager_1_30 + self.dager_31_60 + self.dager_61_90 + self.over_90
        )

    def plus(self, other: AgingBreakdown) -> AgingBreakdown:
        return AgingBreakdown(
            ikke_forfalt=self.ikke_forfalt + other.ikke_forfalt,
            dager_1_30=self.dager_1_30 + other.dager_1_30,
            dager_31_60=self.dager_31_60 + other.dager_31_60,
            dager_61_90=self.dager_61_90 + other.dager_61_90,
            over_90=self.over_90 + other.over_90,
        )


@dataclass(frozen=True)
class OpenItem:
    """One open receivable or payable item contributing to a party's balance."""

    reference: str
    document_date: date
    due_date: date
    days_overdue: int
    amount: Decimal
    description: str


@dataclass(frozen=True)
class SubledgerPartyRow:
    party_pk: int
    party_number: str
    name: str
    orgnr: str | None
    balance_account: str
    opening_balance: Decimal
    period_debit: Decimal
    period_credit: Decimal
    closing_balance: Decimal
    aging: AgingBreakdown
    open_items: tuple[OpenItem, ...]


@dataclass(frozen=True)
class SubledgerTotals:
    opening_balance: Decimal
    period_debit: Decimal
    period_credit: Decimal
    closing_balance: Decimal
    aging: AgingBreakdown


@dataclass(frozen=True)
class SubledgerReport:
    party_type: PartyType
    as_of: date
    period_start: date
    control_accounts: tuple[str, ...]
    parties: tuple[SubledgerPartyRow, ...]
    totals: SubledgerTotals
    control_account_balance: Decimal
    unallocated_balance: Decimal
    reconciles: bool


@dataclass(frozen=True)
class _RawSubledgerLine:
    line_id: int
    tx_pk: int
    reverses_tx_pk: int | None
    tx_date: date
    voucher_no: str
    journal_id: str
    description: str
    account_id: int
    party_id: int | None
    debit: Decimal
    credit: Decimal
    settles_document_pk: int | None
    settles_supplier_invoice_pk: int | None = None


def _bucket_for_days(days_overdue: int) -> str:
    if days_overdue <= 0:
        return "ikke_forfalt"
    if days_overdue <= 30:
        return "dager_1_30"
    if days_overdue <= 60:
        return "dager_31_60"
    if days_overdue <= 90:
        return "dager_61_90"
    return "over_90"


@dataclass
class _MutableOpenItem:
    reference: str
    document_date: date
    due_date: date
    amount: Decimal
    description: str


def _compute_party_open_items(
    lines: list[_RawSubledgerLine],
    *,
    party_type: PartyType,
    as_of: date,
    tx_to_doc: dict[int, SalesDocument],
    docs_by_id: dict[int, SalesDocument],
    tx_to_supplier_inv: dict[int, SupplierInvoice] | None = None,
    supplier_invs_by_id: dict[int, SupplierInvoice] | None = None,
) -> tuple[AgingBreakdown, tuple[OpenItem, ...]]:
    """Derive open items and exact aging buckets summing to the party's balance.

    Linked issued sales invoices and their payments (``settles_document_pk``) or
    credit notes (``credits_document_pk``), as well as registered supplier
    invoices/credit notes and their payments (``settles_supplier_invoice_pk``)
    or reversals, are netted per document using its exact ``due_date``. Unlinked
    lines (opening balances, imports, manual vouchers) first cancel exact
    reversal pairs and then apply FIFO matching of credits against oldest
    charges, falling back to ``transaction_date`` as due date. Any leftover
    unlinked credit also offsets oldest positive linked documents (for instance
    a manual bank payment without a settlement link) before landing as a credit
    balance in ``ikke_forfalt``.

    Invariant: ``aging.total == sum(signed amounts of lines)`` to the exact øre.
    """
    is_customer = party_type is PartyType.KUNDE
    sup_by_tx = tx_to_supplier_inv or {}
    sup_by_id = supplier_invs_by_id or {}

    def _signed(line: _RawSubledgerLine) -> Decimal:
        return (line.debit - line.credit) if is_customer else (line.credit - line.debit)

    # 1. Partition lines into linked-to-SalesDocument / SupplierInvoice vs unlinked.
    linked_groups: dict[int, list[_RawSubledgerLine]] = defaultdict(list)
    linked_supplier_groups: dict[int, list[_RawSubledgerLine]] = defaultdict(list)
    unlinked: list[_RawSubledgerLine] = []

    for line in lines:
        if is_customer:
            root_doc_id: int | None = None
            if line.settles_document_pk is not None and line.settles_document_pk in docs_by_id:
                root_doc_id = line.settles_document_pk
            elif line.tx_pk in tx_to_doc:
                doc = tx_to_doc[line.tx_pk]
                if doc.credits_document_pk is not None and doc.credits_document_pk in docs_by_id:
                    root_doc_id = doc.credits_document_pk
                else:
                    root_doc_id = doc.id
            if root_doc_id is not None:
                linked_groups[root_doc_id].append(line)
            else:
                unlinked.append(line)
        else:
            root_sup_id: int | None = None
            if (
                line.settles_supplier_invoice_pk is not None
                and line.settles_supplier_invoice_pk in sup_by_id
            ):
                root_sup_id = line.settles_supplier_invoice_pk
            elif line.tx_pk in sup_by_tx:
                root_sup_id = sup_by_tx[line.tx_pk].id
            elif line.reverses_tx_pk is not None and line.reverses_tx_pk in sup_by_tx:
                root_sup_id = sup_by_tx[line.reverses_tx_pk].id
            if root_sup_id is not None:
                linked_supplier_groups[root_sup_id].append(line)
            else:
                unlinked.append(line)

    # 2. Compute net residual per linked sales or supplier invoice.
    linked_items: list[_MutableOpenItem] = []
    for doc_id, group_lines in linked_groups.items():
        residual = sum((_signed(ln) for ln in group_lines), ZERO)
        if residual == ZERO:
            continue
        doc = docs_by_id[doc_id]
        doc_date = doc.issue_date or group_lines[0].tx_date
        due_date = doc.due_date or doc_date
        ref = f"Faktura {doc.document_number}" if doc.document_number else group_lines[0].voucher_no
        linked_items.append(
            _MutableOpenItem(
                reference=ref,
                document_date=doc_date,
                due_date=due_date,
                amount=residual,
                description=group_lines[0].description,
            )
        )

    for sup_id, group_lines in linked_supplier_groups.items():
        residual = sum((_signed(ln) for ln in group_lines), ZERO)
        if residual == ZERO:
            continue
        inv = sup_by_id[sup_id]
        prefix = "Leverandørkreditnota" if inv.is_credit_note else "Leverandørfaktura"
        ref = f"{prefix} {inv.invoice_number}"
        linked_items.append(
            _MutableOpenItem(
                reference=ref,
                document_date=inv.invoice_date,
                due_date=inv.due_date,
                amount=residual,
                description=inv.description or group_lines[0].description,
            )
        )

    # 3. Cancel exact reversal pairs inside unlinked lines so reversing a newer
    #    voucher never eats an older open item during FIFO matching.
    tx_ids_present = {ln.tx_pk for ln in unlinked}
    cancelled_txs: set[int] = set()
    for ln in unlinked:
        if ln.reverses_tx_pk is not None and ln.reverses_tx_pk in tx_ids_present:
            cancelled_txs.add(ln.tx_pk)
            cancelled_txs.add(ln.reverses_tx_pk)

    # Keep only non-cancelled unlinked lines (verify net of cancelled pair is zero;
    # if somehow asymmetrical, keep them in unlinked so sum invariant never drifts).
    active_unlinked: list[_RawSubledgerLine] = []
    cancelled_lines: list[_RawSubledgerLine] = []
    for ln in unlinked:
        if ln.tx_pk in cancelled_txs:
            cancelled_lines.append(ln)
        else:
            active_unlinked.append(ln)
    if sum((_signed(ln) for ln in cancelled_lines), ZERO) != ZERO:
        active_unlinked.extend(cancelled_lines)

    active_unlinked.sort(key=lambda ln: (ln.tx_date, ln.tx_pk, ln.line_id))

    unlinked_charges: list[_MutableOpenItem] = []
    unlinked_credit = ZERO
    latest_credit_date = as_of
    latest_credit_ref = ""
    for ln in active_unlinked:
        amt = _signed(ln)
        if amt > ZERO:
            unlinked_charges.append(
                _MutableOpenItem(
                    reference=ln.voucher_no,
                    document_date=ln.tx_date,
                    due_date=ln.tx_date,
                    amount=amt,
                    description=ln.description,
                )
            )
        elif amt < ZERO:
            unlinked_credit += -amt
            latest_credit_date = ln.tx_date
            latest_credit_ref = ln.voucher_no

    # 4. FIFO offset unlinked credits against oldest unlinked charges first.
    if unlinked_credit > ZERO:
        for item in unlinked_charges:
            if unlinked_credit == ZERO:
                break
            applied = min(item.amount, unlinked_credit)
            item.amount -= applied
            unlinked_credit -= applied

    # 5. If unlinked credit remains (e.g. a manual payment against an issued
    #    invoice), offset oldest positive linked invoices FIFO too.
    if unlinked_credit > ZERO:
        positive_linked = sorted(
            (it for it in linked_items if it.amount > ZERO),
            key=lambda it: (it.due_date, it.document_date, it.reference),
        )
        for item in positive_linked:
            if unlinked_credit == ZERO:
                break
            applied = min(item.amount, unlinked_credit)
            item.amount -= applied
            unlinked_credit -= applied

    final_items: list[OpenItem] = []
    buckets: dict[str, Decimal] = {
        "ikke_forfalt": ZERO,
        "dager_1_30": ZERO,
        "dager_31_60": ZERO,
        "dager_61_90": ZERO,
        "over_90": ZERO,
    }

    for item in [*linked_items, *unlinked_charges]:
        if item.amount == ZERO:
            continue
        days_overdue = (as_of - item.due_date).days if item.amount > ZERO else 0
        bucket = _bucket_for_days(days_overdue) if item.amount > ZERO else "ikke_forfalt"
        buckets[bucket] += item.amount
        final_items.append(
            OpenItem(
                reference=item.reference,
                document_date=item.document_date,
                due_date=item.due_date,
                days_overdue=max(0, days_overdue),
                amount=item.amount,
                description=item.description,
            )
        )

    if unlinked_credit > ZERO:
        buckets["ikke_forfalt"] -= unlinked_credit
        final_items.append(
            OpenItem(
                reference=latest_credit_ref or "Kreditsaldo",
                document_date=latest_credit_date,
                due_date=as_of,
                days_overdue=0,
                amount=-unlinked_credit,
                description="Forskudd / kreditsaldo",
            )
        )

    final_items.sort(key=lambda it: (it.due_date, it.document_date, it.reference))
    aging = AgingBreakdown(
        ikke_forfalt=buckets["ikke_forfalt"],
        dager_1_30=buckets["dager_1_30"],
        dager_31_60=buckets["dager_31_60"],
        dager_61_90=buckets["dager_61_90"],
        over_90=buckets["over_90"],
    )
    return aging, tuple(final_items)


async def subledger(
    db: AsyncSession,
    *,
    company: Company,
    party_type: PartyType,
    as_of: date | None = None,
    period_start: date | None = None,
    include_zero: bool = False,
) -> SubledgerReport:
    """Compute Kunde- eller leverandørspesifikasjon (bokføringsloven § 5 nr. 3-4).

    Natural sign convention:
    - Customers (``kunde``, control account 1500): positive = receivable owed
      by the customer (debit - credit).
    - Suppliers (``leverandor``, control account 2400): positive = payable owed
      to the supplier (credit - debit).

    Reconciles ``totals.closing_balance + unallocated_balance`` to the exact GL
    balance of the control account(s) as of ``as_of``.
    """
    cutoff = as_of or today_in_norway()
    start = period_start or date(cutoff.year, 1, 1)
    if start > cutoff:
        raise InvalidReportPeriodError("fra-dato kan ikke være etter per-dato")

    accounts_by_id = {
        acc.id: acc
        for acc in await db.scalars(select(Account).where(Account.company_id == company.id))
    }
    parties = list(
        await db.scalars(
            select(Party)
            .where(Party.company_id == company.id, Party.party_type == party_type)
            .order_by(Party.name, Party.party_id)
        )
    )
    parties_by_id = {party.id: party for party in parties}

    default_number = RECEIVABLES_ACCOUNT if party_type is PartyType.KUNDE else PAYABLES_ACCOUNT
    control_ids: set[int] = {party.balance_account_id for party in parties}
    for acc in accounts_by_id.values():
        if acc.account_number == default_number:
            control_ids.add(acc.id)

    control_numbers = tuple(
        sorted(
            accounts_by_id[acc_id].account_number
            for acc_id in control_ids
            if acc_id in accounts_by_id
        )
    )
    if not control_ids:
        return SubledgerReport(
            party_type=party_type,
            as_of=cutoff,
            period_start=start,
            control_accounts=control_numbers,
            parties=(),
            totals=SubledgerTotals(ZERO, ZERO, ZERO, ZERO, AgingBreakdown()),
            control_account_balance=ZERO,
            unallocated_balance=ZERO,
            reconciles=True,
        )

    raw_rows = (
        await db.execute(
            select(
                TransactionLine.id,
                Transaction.id,
                Transaction.reverses_transaction_pk,
                Transaction.transaction_date,
                Transaction.transaction_id,
                Journal.journal_id,
                Transaction.description,
                TransactionLine.description,
                TransactionLine.account_id,
                TransactionLine.party_id,
                TransactionLine.debit,
                TransactionLine.credit,
                TransactionLine.settles_document_pk,
                TransactionLine.settles_supplier_invoice_pk,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                TransactionLine.account_id.in_(control_ids),
                Transaction.transaction_date <= cutoff,
            )
            .order_by(Transaction.transaction_date, Transaction.id, TransactionLine.id)
        )
    ).all()

    all_lines: list[_RawSubledgerLine] = [
        _RawSubledgerLine(
            line_id=int(line_id),
            tx_pk=int(tx_pk),
            reverses_tx_pk=int(rev_pk) if rev_pk is not None else None,
            tx_date=tx_date,
            voucher_no=str(voucher_no),
            journal_id=str(journal_code),
            description=(line_desc or "").strip() or (tx_desc or "").strip(),
            account_id=int(acc_id),
            party_id=int(p_id) if p_id is not None else None,
            debit=_to_decimal(debit),
            credit=_to_decimal(credit),
            settles_document_pk=int(settles_pk) if settles_pk is not None else None,
            settles_supplier_invoice_pk=(
                int(settles_sup_pk) if settles_sup_pk is not None else None
            ),
        )
        for (
            line_id,
            tx_pk,
            rev_pk,
            tx_date,
            voucher_no,
            journal_code,
            tx_desc,
            line_desc,
            acc_id,
            p_id,
            debit,
            credit,
            settles_pk,
            settles_sup_pk,
        ) in raw_rows
    ]

    tx_to_doc: dict[int, SalesDocument] = {}
    docs_by_id: dict[int, SalesDocument] = {}
    tx_to_supplier_inv: dict[int, SupplierInvoice] = {}
    supplier_invs_by_id: dict[int, SupplierInvoice] = {}
    if party_type is PartyType.KUNDE:
        docs = list(
            await db.scalars(
                select(SalesDocument).where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.status == InvoiceStatus.UTSTEDT,
                )
            )
        )
        for doc in docs:
            docs_by_id[doc.id] = doc
            if doc.transaction_pk is not None:
                tx_to_doc[doc.transaction_pk] = doc
    else:
        supplier_invs = list(
            await db.scalars(
                select(SupplierInvoice).where(SupplierInvoice.company_id == company.id)
            )
        )
        for inv in supplier_invs:
            supplier_invs_by_id[inv.id] = inv
            tx_to_supplier_inv[inv.transaction_pk] = inv

    is_customer = party_type is PartyType.KUNDE

    def _signed_amount(debit: Decimal, credit: Decimal) -> Decimal:
        return (debit - credit) if is_customer else (credit - debit)

    control_balance = sum((_signed_amount(ln.debit, ln.credit) for ln in all_lines), ZERO)

    lines_by_party: dict[int, list[_RawSubledgerLine]] = defaultdict(list)
    for ln in all_lines:
        if ln.party_id is not None and ln.party_id in parties_by_id:
            lines_by_party[ln.party_id].append(ln)

    party_rows: list[SubledgerPartyRow] = []
    tot_opening = ZERO
    tot_debit = ZERO
    tot_credit = ZERO
    tot_closing = ZERO
    tot_aging = AgingBreakdown()

    for party in parties:
        p_lines = lines_by_party.get(party.id, [])
        opening = ZERO
        p_deb = ZERO
        p_cred = ZERO
        for ln in p_lines:
            is_opening = ln.tx_date < start or (
                ln.journal_id == OPENING_JOURNAL_ID and ln.tx_date == start
            )
            if is_opening:
                opening += _signed_amount(ln.debit, ln.credit)
            else:
                p_deb += ln.debit
                p_cred += ln.credit
        closing = opening + _signed_amount(p_deb, p_cred)
        if (
            not include_zero
            and opening == ZERO
            and p_deb == ZERO
            and p_cred == ZERO
            and closing == ZERO
        ):
            continue

        aging, open_items = _compute_party_open_items(
            p_lines,
            party_type=party_type,
            as_of=cutoff,
            tx_to_doc=tx_to_doc,
            docs_by_id=docs_by_id,
            tx_to_supplier_inv=tx_to_supplier_inv,
            supplier_invs_by_id=supplier_invs_by_id,
        )
        bal_acc = accounts_by_id.get(party.balance_account_id)
        party_rows.append(
            SubledgerPartyRow(
                party_pk=party.id,
                party_number=party.party_id,
                name=party.name,
                orgnr=party.orgnr,
                balance_account=bal_acc.account_number if bal_acc is not None else default_number,
                opening_balance=opening,
                period_debit=p_deb,
                period_credit=p_cred,
                closing_balance=closing,
                aging=aging,
                open_items=open_items,
            )
        )
        tot_opening += opening
        tot_debit += p_deb
        tot_credit += p_cred
        tot_closing += closing
        tot_aging = tot_aging.plus(aging)

    unallocated = control_balance - tot_closing
    return SubledgerReport(
        party_type=party_type,
        as_of=cutoff,
        period_start=start,
        control_accounts=control_numbers,
        parties=tuple(party_rows),
        totals=SubledgerTotals(
            opening_balance=tot_opening,
            period_debit=tot_debit,
            period_credit=tot_credit,
            closing_balance=tot_closing,
            aging=tot_aging,
        ),
        control_account_balance=control_balance,
        unallocated_balance=unallocated,
        reconciles=unallocated == ZERO,
    )


# --- 4. MVA-spesifikasjon (VAT Report) --------------------------------------------


@dataclass(frozen=True)
class VatSummaryRow:
    """One aggregated SAF-T VAT code row in the MVA specification."""

    standard_tax_code: str
    tax_code: str
    description: str
    #: ``utgaaende``, ``inngaaende``, or ``ikke_rapporterbar`` (codes 0, 7, 20-22).
    side: str
    is_reportable: bool
    rate: Decimal
    vat_specification: str | None
    #: Signed basis in øre (None on the deduction half of a reverse-charge code
    #: so total basis is never counted twice).
    basis: Decimal | None
    #: Signed VAT amount in øre: positive = payable output VAT, negative =
    #: deductible input VAT (matching Skatteetaten's MVA-melding sign convention).
    vat_amount: Decimal
    line_count: int


@dataclass(frozen=True)
class VatLineDetail:
    """One underlying posted voucher line carrying a VAT code."""

    gl_posting_date: date
    transaction_date: date
    voucher_id: int
    voucher_no: str
    journal: str
    account_number: str
    account_description: str
    description: str
    party_name: str | None
    tax_code: str
    standard_tax_code: str
    is_reportable: bool
    vat_specification: str | None
    rate: Decimal
    basis: Decimal
    output_vat: Decimal
    input_vat: Decimal
    net_vat: Decimal


@dataclass(frozen=True)
class VatReport:
    start_date: date
    end_date: date
    summary: tuple[VatSummaryRow, ...]
    lines: tuple[VatLineDetail, ...]
    total_output_vat: Decimal
    total_input_vat: Decimal
    net_vat: Decimal


@dataclass
class _VatBucket:
    description: str
    is_reportable: bool
    basis: Decimal = ZERO
    vat_amount: Decimal = ZERO
    line_count: int = 0


async def vat_report(
    db: AsyncSession,
    *,
    company: Company,
    start_date: date,
    end_date: date,
) -> VatReport:
    """Compute MVA-spesifikasjon for ``[start_date, end_date]`` by ``gl_posting_date``.

    Uses ``gl_posting_date`` to match :mod:`myntos.domain.mva.service` so a
    report covering a VAT termin reconciles to the booked figures in the
    MVA-melding to the exact øre.
    """
    if start_date > end_date:
        raise InvalidReportPeriodError("fra-dato kan ikke være etter til-dato")

    raw_rows = (
        await db.execute(
            select(
                Transaction.gl_posting_date,
                Transaction.transaction_date,
                Transaction.id,
                Transaction.transaction_id,
                Journal.journal_id,
                Account.account_number,
                Account.description,
                Account.account_type,
                Transaction.description,
                TransactionLine.description,
                TransactionLine.record_id,
                TransactionLine.id,
                Party.name,
                TaxCode.code,
                TaxCode.standard_tax_code,
                TaxCode.description,
                TaxCode.is_reportable,
                TransactionLine.tax_rate,
                TransactionLine.debit,
                TransactionLine.credit,
                TransactionLine.tax_base,
                TransactionLine.debit_tax_amount,
                TransactionLine.credit_tax_amount,
                TransactionLine.vat_specification,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .join(TaxCode, TaxCode.id == TransactionLine.tax_code_id)
            .outerjoin(
                Party,
                (Party.id == TransactionLine.party_id) & (Party.company_id == company.id),
            )
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date >= start_date,
                Transaction.gl_posting_date <= end_date,
            )
            .order_by(
                Transaction.gl_posting_date,
                Transaction.transaction_date,
                Transaction.id,
                TransactionLine.id,
            )
        )
    ).all()

    # Key: (standard_code, internal_code, side, rate, vat_specification)
    buckets: dict[tuple[str, str, str, Decimal, str | None], _VatBucket] = {}
    details: list[VatLineDetail] = []
    total_output = ZERO
    total_input = ZERO

    for (
        gl_date,
        tx_date,
        tx_pk,
        voucher_no,
        journal_code,
        acc_number,
        acc_desc,
        acc_type,
        tx_desc,
        line_desc,
        _record_id,
        _line_pk,
        party_name,
        internal_code,
        standard_code,
        tax_desc,
        is_reportable,
        rate_raw,
        debit_raw,
        credit_raw,
        base_raw,
        debit_tax_raw,
        credit_tax_raw,
        vat_spec,
    ) in raw_rows:
        rate = rate_raw if isinstance(rate_raw, Decimal) else Decimal("0.000000")
        debit = _to_decimal(debit_raw)
        credit = _to_decimal(credit_raw)
        is_debit = debit > ZERO
        base_abs = (
            _to_decimal(base_raw) if base_raw is not None else (debit if is_debit else credit)
        )
        debit_tax = _to_decimal(debit_tax_raw)
        credit_tax = _to_decimal(credit_tax_raw)

        signed_base_credit_pos = -base_abs if is_debit else base_abs
        credit_tax_net = credit_tax - debit_tax
        known = MVA_CODES.get(str(standard_code)) if is_reportable else None

        if known is not None and known.kind is CodeKind.UTGAAENDE:
            line_basis = signed_base_credit_pos
            line_out = credit_tax_net
            line_in = ZERO
            b_key = (str(standard_code), str(internal_code), "utgaaende", rate, vat_spec)
            bucket = buckets.setdefault(b_key, _VatBucket(str(tax_desc), True))
            bucket.basis += line_basis
            bucket.vat_amount += line_out
            bucket.line_count += 1
        elif known is not None and known.kind is CodeKind.INNGAAENDE:
            line_basis = -signed_base_credit_pos
            line_out = ZERO
            line_in = -credit_tax_net
            b_key = (str(standard_code), str(internal_code), "inngaaende", rate, vat_spec)
            bucket = buckets.setdefault(b_key, _VatBucket(str(tax_desc), True))
            bucket.basis += line_basis
            bucket.vat_amount += credit_tax_net
            bucket.line_count += 1
        elif known is not None and known.kind is CodeKind.OMVENDT:
            # Buyer owes VAT on a purchase: debit basis is positive basis and
            # positive output VAT; when deductible, an equal input deduction
            # appears on its own summary row.
            line_basis = -signed_base_credit_pos
            line_out = -credit_tax_net
            line_in = -credit_tax_net if known.deductible else ZERO
            out_key = (str(standard_code), str(internal_code), "utgaaende", rate, vat_spec)
            out_bucket = buckets.setdefault(out_key, _VatBucket(str(tax_desc), True))
            out_bucket.basis += line_basis
            out_bucket.vat_amount += line_out
            out_bucket.line_count += 1
            if known.deductible:
                in_key = (str(standard_code), str(internal_code), "inngaaende", rate, vat_spec)
                in_bucket = buckets.setdefault(in_key, _VatBucket(str(tax_desc), True))
                in_bucket.vat_amount += credit_tax_net
                in_bucket.line_count += 1
        else:
            # Non-reportable code (0, 7, 20-22) or unknown custom code.
            line_basis = (
                signed_base_credit_pos
                if acc_type is AccountType.INNTEKT
                else -signed_base_credit_pos
            )
            line_out = ZERO
            line_in = ZERO
            nr_key = (str(standard_code), str(internal_code), "ikke_rapporterbar", rate, vat_spec)
            bucket = buckets.setdefault(nr_key, _VatBucket(str(tax_desc), False))
            bucket.basis += line_basis
            bucket.line_count += 1

        total_output += line_out
        total_input += line_in

        text = (line_desc or "").strip() or (tx_desc or "").strip()
        details.append(
            VatLineDetail(
                gl_posting_date=gl_date,
                transaction_date=tx_date,
                voucher_id=int(tx_pk),
                voucher_no=str(voucher_no),
                journal=str(journal_code),
                account_number=str(acc_number),
                account_description=str(acc_desc),
                description=text,
                party_name=str(party_name) if party_name is not None else None,
                tax_code=str(internal_code),
                standard_tax_code=str(standard_code),
                is_reportable=bool(is_reportable),
                vat_specification=str(vat_spec) if vat_spec is not None else None,
                rate=rate,
                basis=line_basis,
                output_vat=line_out,
                input_vat=line_in,
                net_vat=line_out - line_in,
            )
        )

    order = {code: idx for idx, code in enumerate(DISPLAY_ORDER)}
    side_order = {"utgaaende": 0, "inngaaende": 1, "ikke_rapporterbar": 2}
    summary_rows: list[VatSummaryRow] = []
    for (std_code, int_code, side, rate, vat_spec), bucket in buckets.items():
        known = MVA_CODES.get(std_code) if bucket.is_reportable else None
        # Hide basis on the input deduction mirror of a reverse-charge code so
        # total basis is not counted twice.
        show_basis = not (
            known is not None and known.kind is CodeKind.OMVENDT and side == "inngaaende"
        )
        summary_rows.append(
            VatSummaryRow(
                standard_tax_code=std_code,
                tax_code=int_code,
                description=bucket.description,
                side=side,
                is_reportable=bucket.is_reportable,
                rate=rate,
                vat_specification=vat_spec,
                basis=bucket.basis if show_basis else None,
                vat_amount=bucket.vat_amount,
                line_count=bucket.line_count,
            )
        )

    summary_rows.sort(
        key=lambda r: (
            not r.is_reportable,
            order.get(r.standard_tax_code, len(order)),
            r.standard_tax_code,
            side_order.get(r.side, 9),
            r.vat_specification is not None,
            r.vat_specification or "",
            -r.rate,
            r.tax_code,
        )
    )

    return VatReport(
        start_date=start_date,
        end_date=end_date,
        summary=tuple(summary_rows),
        lines=tuple(details),
        total_output_vat=total_output,
        total_input_vat=total_input,
        net_vat=total_output - total_input,
    )
