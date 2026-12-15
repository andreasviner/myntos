"""Period and year-end reconciliation center (Tier 3 #43).

Computes 6 deterministic, øre-exact ledger reconciliation checks as of a cutoff
date ``as_of`` (defaulting to ``31.12.<year>`` for past years and today in
Norway for the current year), strictly scoped to one company:

1. **Bank (1920):** GL closing balance on ``1920`` vs. latest imported
   ``camt.053`` bank statement closing balance on or before ``as_of``, plus
   count and list of unmatched bank lines.
2. **Kundereskontro (1500):** GL ``1500`` balance vs. sum of open customer
   receivables via :func:`myntos.domain.ledger.statutory.subledger`.
3. **Leverandørreskontro (2400):** GL ``2400`` balance vs. sum of open supplier
   payables via :func:`myntos.domain.ledger.statutory.subledger`.
4. **Merverdiavgift (2700/2710/2711/2740):** open VAT clearing balances,
   unfiled ended MVA terms, post-filing ledger changes, uncoded direct VAT
   postings, and unexplained ``2740`` balances.
5. **Lønn, skattetrekk, AGA og feriepenger (5000/2600/2770/2940):** A07 or
   accepted A-melding totals vs. ``LONN`` ledger via
   :mod:`myntos.amelding.service`, plus accrued ``2940 Skyldige feriepenger``
   vs. cumulative posted payroll holiday-pay accruals. Marked
   ``ikke_relevant`` for zero-employee companies with zero payroll balances.
6. **Skatt og Skatteetaten (2500/2540):** ``2500`` and ``2540`` ledger balances
   and, when ``include_skatteetaten=True``, live open Skatteetaten claims via
   :func:`myntos.domain.skatt.krav.fetch_for_company`.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.amelding import service as amelding_service
from myntos.core.clock import OSLO as _OSLO
from myntos.core.clock import as_utc, utc_now
from myntos.domain.avstemming import skatt_booking
from myntos.domain.avstemming.errors import InvalidReconciliationPeriodError
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger import statutory, vatstatus
from myntos.domain.ledger.chart import (
    AGA_PAYABLE_ACCOUNT,
    BANK_ACCOUNT,
    HOLIDAY_PAY_PAYABLE_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OPENING_JOURNAL_ID,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    SALARY_EXPENSE_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import Employee, PayrollRun, PayrollRunStatus
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import reconciliation as mva_reconciliation
from myntos.domain.mva import service as mva_service
from myntos.domain.skatt import krav as krav_service
from myntos.domain.skatt.krav import KravOversikt
from myntos.integrations import open_banking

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


async def _load_psd2_bank_snapshot(
    db: AsyncSession, company: Company
) -> tuple[
    tuple[Psd2AccountReconciliationSnapshot, ...],
    Decimal | None,
    Decimal | None,
    datetime | None,
    int,
]:
    """Read cached live PSD2 account balances and expiring consents (DB-only, company-scoped)."""
    ref_now = as_utc(utc_now())
    consents = list(
        await db.scalars(
            select(BankConsent)
            .where(BankConsent.company_id == company.id)
            .order_by(BankConsent.created_at.desc(), BankConsent.id.desc())
        )
    )
    non_revoked_ids = [c.id for c in consents if c.status != BankConsentStatus.TILBAKEKALT.value]
    all_connected_rows: list[BankConnectedAccount] = []
    if non_revoked_ids:
        all_connected_rows = list(
            await db.scalars(
                select(BankConnectedAccount)
                .where(
                    BankConnectedAccount.company_id == company.id,
                    BankConnectedAccount.consent_id.in_(tuple(non_revoked_ids)),
                )
                .options(selectinload(BankConnectedAccount.company_bank_account))
                .order_by(BankConnectedAccount.created_at.desc(), BankConnectedAccount.id.desc())
            )
        )

    evaluated_consents = open_banking.evaluate_company_consents(
        consents, connected_accounts=all_connected_rows, now=ref_now
    )
    active_status_by_consent: dict[int, str] = {}
    expiring_count = 0
    for consent, health in evaluated_consents:
        if health.effective_status in _ACTIVE_CONSENT_STATUSES:
            active_status_by_consent[consent.id] = health.effective_status
        if health.needs_renewal_reminder:
            expiring_count += 1

    if not active_status_by_consent:
        return (), None, None, None, expiring_count

    connected_rows = [
        acct for acct in all_connected_rows if acct.consent_id in active_status_by_consent
    ]

    snapshots: list[Psd2AccountReconciliationSnapshot] = []
    booked_sum = ZERO
    has_booked = False
    avail_sum = ZERO
    has_avail = False
    latest_sync: datetime | None = None

    for acct in connected_rows:
        ccy = (acct.balance_currency or acct.currency or "NOK").strip().upper()
        booked = (
            Decimal(str(acct.booked_balance)).quantize(ORE)
            if acct.booked_balance is not None
            else None
        )
        avail = (
            Decimal(str(acct.available_balance)).quantize(ORE)
            if acct.available_balance is not None
            else None
        )
        account_no = (
            acct.company_bank_account.account
            if acct.company_bank_account is not None
            else (acct.bban or acct.iban)
        )
        snapshots.append(
            Psd2AccountReconciliationSnapshot(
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
        if acct.last_synced_at is not None:
            synced_utc = as_utc(acct.last_synced_at)
            if latest_sync is None or synced_utc > as_utc(latest_sync):
                latest_sync = synced_utc

    return (
        tuple(snapshots),
        booked_sum.quantize(ORE) if has_booked else None,
        avail_sum.quantize(ORE) if has_avail else None,
        latest_sync,
        expiring_count,
    )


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


async def _cumulative_balances(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    account_numbers: tuple[str, ...],
    journal_id: str | None = None,
) -> dict[str, tuple[Decimal, Decimal]]:
    """Cumulative posted ``(debit, credit)`` per account number up to ``as_of``."""
    query = (
        select(
            Account.account_number,
            func.coalesce(func.sum(TransactionLine.debit), ZERO),
            func.coalesce(func.sum(TransactionLine.credit), ZERO),
        )
        .join(TransactionLine, TransactionLine.account_id == Account.id)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Account.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.transaction_date <= as_of,
            Account.account_number.in_(account_numbers),
        )
        .group_by(Account.account_number)
    )
    if journal_id is not None:
        query = query.where(Journal.journal_id == journal_id)
    rows = (await db.execute(query)).all()
    return {
        str(num): (Decimal(str(dr)).quantize(ORE), Decimal(str(cr)).quantize(ORE))
        for num, dr, cr in rows
    }


async def _year_balances(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    as_of: date,
    account_numbers: tuple[str, ...],
) -> dict[str, tuple[Decimal, Decimal]]:
    """Posted ``(debit, credit)`` within ``[date(year, 1, 1), as_of]``."""
    rows = (
        await db.execute(
            select(
                Account.account_number,
                func.coalesce(func.sum(TransactionLine.debit), ZERO),
                func.coalesce(func.sum(TransactionLine.credit), ZERO),
            )
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date >= date(year, 1, 1),
                Transaction.transaction_date <= as_of,
                Account.account_number.in_(account_numbers),
            )
            .group_by(Account.account_number)
        )
    ).all()
    return {
        str(num): (Decimal(str(dr)).quantize(ORE), Decimal(str(cr)).quantize(ORE))
        for num, dr, cr in rows
    }


def _dr_minus_cr(balances: dict[str, tuple[Decimal, Decimal]], number: str) -> Decimal:
    dr, cr = balances.get(number, (ZERO, ZERO))
    return (dr - cr).quantize(ORE)


def _cr_minus_dr(balances: dict[str, tuple[Decimal, Decimal]], number: str) -> Decimal:
    dr, cr = balances.get(number, (ZERO, ZERO))
    return (cr - dr).quantize(ORE)


# --- Check 1: Bank (1920) ---------------------------------------------------------


async def _check_bank(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    today: date,
    gl_1920: Decimal,
    include_psd2: bool = True,
) -> tuple[ReconciliationCheck, BankCheckDetails]:
    stmt_query = select(BankStatement).where(
        BankStatement.company_id == company.id,
        BankStatement.to_date <= as_of,
    )
    if not include_psd2:
        stmt_query = stmt_query.join(
            BankStatementFile, BankStatementFile.id == BankStatement.file_id
        ).where(BankStatementFile.camt_version != "ztl-v2")
    statements = list(
        await db.scalars(
            stmt_query.options(selectinload(BankStatement.bank_account)).order_by(
                BankStatement.to_date.desc(), BankStatement.id.desc()
            )
        )
    )
    latest_per_account: dict[int, BankStatement] = {}
    for stmt in statements:
        if not stmt.has_verified_balance:
            continue
        latest_per_account.setdefault(stmt.bank_account_id, stmt)

    unmatched_query = select(BankStatementLine).where(
        BankStatementLine.company_id == company.id,
        BankStatementLine.booking_date <= as_of,
        ~bank_service.is_line_matched_clause(),
    )
    if not include_psd2:
        unmatched_query = (
            unmatched_query.join(BankStatement, BankStatement.id == BankStatementLine.statement_id)
            .join(BankStatementFile, BankStatementFile.id == BankStatement.file_id)
            .where(BankStatementFile.camt_version != "ztl-v2")
        )
    unmatched_rows = list(
        await db.scalars(
            unmatched_query.order_by(
                BankStatementLine.booking_date.asc(), BankStatementLine.id.asc()
            )
        )
    )
    unmatched = tuple(
        UnmatchedBankLineRow(
            booking_date=line.booking_date,
            direction=line.direction.value,
            amount=Decimal(str(line.amount)).quantize(ORE),
            counterparty_name=line.counterparty_name,
            remittance=line.remittance,
            kid=line.kid,
            bank_reference=line.bank_reference,
        )
        for line in unmatched_rows
    )
    unmatched_count = len(unmatched)

    if include_psd2:
        (
            psd2_accounts,
            psd2_booked_total,
            psd2_available_total,
            psd2_last_synced_at,
            psd2_expiring_consents,
        ) = await _load_psd2_bank_snapshot(db, company)
    else:
        psd2_accounts = ()
        psd2_booked_total = None
        psd2_available_total = None
        psd2_last_synced_at = None
        psd2_expiring_consents = 0
    psd2_connected_count = len(psd2_accounts)

    psd2_metrics: list[DetailMetric] = []
    psd2_issues: list[str] = []
    if psd2_connected_count > 0:
        psd2_metrics.append(
            DetailMetric(
                "Sanntidssaldo i bank (PSD2)",
                _fmt_nok(psd2_booked_total)
                if psd2_booked_total is not None
                else "Ikke hentet ennå",
                psd2_booked_total,
            )
        )
        psd2_metrics.append(
            DetailMetric(
                "Disponibel saldo (PSD2)",
                _fmt_nok(psd2_available_total)
                if psd2_available_total is not None
                else "Ikke hentet ennå",
                psd2_available_total,
            )
        )
        psd2_metrics.append(
            DetailMetric(
                "Sist synkronisert (PSD2)",
                _fmt_oslo_dt(psd2_last_synced_at),
            )
        )
        if as_of == today and psd2_booked_total is not None and gl_1920 != psd2_booked_total:
            live_diff = (gl_1920 - psd2_booked_total).quantize(ORE)
            psd2_issues.append(
                f"Sanntidssaldo i banken (PSD2: {_fmt_nok(psd2_booked_total)}) avviker fra "
                f"hovedbok 1920 ({_fmt_nok(gl_1920)}) med {_fmt_nok(live_diff)} per i dag."
            )
    if psd2_expiring_consents > 0:
        noun = "banksamtykke" if psd2_expiring_consents == 1 else "banksamtykker"
        psd2_issues.append(
            f"{psd2_expiring_consents} {noun} (PSD2) utløper snart eller har utløpt. "
            "Forny samtykket med BankID under Betalinger for å beholde automatisk synkronisering."
        )

    if not latest_per_account:
        has_unverified_statements = len(statements) > 0
        latest_unverified_date = (
            max(s.to_date for s in statements) if has_unverified_statements else None
        )
        details = BankCheckDetails(
            gl_1920_balance=gl_1920,
            statement_closing_balance=None,
            statement_date=latest_unverified_date,
            statement_count=len(statements),
            unmatched_count=unmatched_count,
            unmatched_lines=unmatched,
            psd2_connected_count=psd2_connected_count,
            psd2_booked_total=psd2_booked_total,
            psd2_available_total=psd2_available_total,
            psd2_last_synced_at=psd2_last_synced_at,
            psd2_expiring_consents=psd2_expiring_consents,
            psd2_accounts=psd2_accounts,
        )
        missing_issues: list[str] = []
        if has_unverified_statements:
            summary_text = (
                f"{len(statements)} CSV-kontoutskrift(er) uten bekreftet saldokolonne er importert "
                f"per {as_of:%d.%m.%Y}. Hovedbok 1920 viser {_fmt_nok(gl_1920)}."
            )
            missing_issues.append(
                "Importerte CSV-kontoutskrifter mangler bekreftet sluttbeholdning. Importer en "
                "camt.053-fil, en CSV-fil med saldokolonne eller koble banken med PSD2 for å "
                "dokumentere banksaldoen."
            )
            if unmatched_count > 0:
                missing_issues.append(
                    f"{unmatched_count} banklinje(r) til og med {as_of:%d.%m.%Y} mangler "
                    "kobling til bilag."
                )
        else:
            summary_text = (
                f"Ingen kontoutskrift med bekreftet saldo er importert per {as_of:%d.%m.%Y}. "
                f"Hovedbok 1920 viser {_fmt_nok(gl_1920)}."
            )
            missing_issues.append(
                "Last opp camt.053- eller CSV-kontoutskrift fra banken (eller koble banken med "
                "PSD2) for å dokumentere banksaldoen."
            )
        check = ReconciliationCheck(
            code="bank",
            title="Bank (1920)",
            status="mangler_grunnlag",
            accounts=(BANK_ACCOUNT,),
            gl_balance=gl_1920,
            reference_balance=None,
            difference=None,
            summary=summary_text,
            drilldown_href="/bank/",
            drilldown_label="Gå til bankavstemming",
            metrics=(
                DetailMetric("Saldo hovedbok (1920)", _fmt_nok(gl_1920), gl_1920),
                DetailMetric("Importerte kontoutskrifter", str(len(statements))),
                DetailMetric("Uavstemte banklinjer", str(unmatched_count)),
                *psd2_metrics,
            ),
            issues=(
                *missing_issues,
                *psd2_issues,
            ),
        )
        return check, details

    stmt_closing = sum(
        (Decimal(str(s.closing_balance)).quantize(ORE) for s in latest_per_account.values()),
        start=ZERO,
    ).quantize(ORE)
    latest_date = max(s.to_date for s in latest_per_account.values())
    diff = (gl_1920 - stmt_closing).quantize(ORE)

    issues: list[str] = []
    if diff != ZERO:
        issues.append(
            f"Saldo på 1920 ({_fmt_nok(gl_1920)}) avviker fra siste kontoutskrift "
            f"({_fmt_nok(stmt_closing)}) med {_fmt_nok(diff)}."
        )
    if unmatched_count > 0:
        issues.append(
            f"{unmatched_count} banklinje(r) til og med {as_of:%d.%m.%Y} mangler kobling til bilag."
        )
    if latest_date < as_of:
        issues.append(
            f"Siste importerte kontoutskrift slutter {latest_date:%d.%m.%Y}, før "
            f"avstemmingsdato {as_of:%d.%m.%Y}."
        )

    status: CheckStatus = "avstemt" if (diff == ZERO and unmatched_count == 0) else "avvik"
    if status == "avstemt":
        summary = (
            f"Hovedbok 1920 stemmer med siste kontoutskrift per {latest_date:%d.%m.%Y} "
            f"({_fmt_nok(gl_1920)}), og alle banklinjer er koblet."
        )
    else:
        summary = issues[0]

    issues.extend(psd2_issues)

    details = BankCheckDetails(
        gl_1920_balance=gl_1920,
        statement_closing_balance=stmt_closing,
        statement_date=latest_date,
        statement_count=len(statements),
        unmatched_count=unmatched_count,
        unmatched_lines=unmatched,
        psd2_connected_count=psd2_connected_count,
        psd2_booked_total=psd2_booked_total,
        psd2_available_total=psd2_available_total,
        psd2_last_synced_at=psd2_last_synced_at,
        psd2_expiring_consents=psd2_expiring_consents,
        psd2_accounts=psd2_accounts,
    )
    check = ReconciliationCheck(
        code="bank",
        title="Bank (1920)",
        status=status,
        accounts=(BANK_ACCOUNT,),
        gl_balance=gl_1920,
        reference_balance=stmt_closing,
        difference=diff,
        summary=summary,
        drilldown_href="/bank/",
        drilldown_label="Gå til bankavstemming",
        metrics=(
            DetailMetric("Saldo hovedbok (1920)", _fmt_nok(gl_1920), gl_1920),
            DetailMetric(
                f"Utgående saldo bank ({latest_date:%d.%m.%Y})",
                _fmt_nok(stmt_closing),
                stmt_closing,
            ),
            DetailMetric("Differanse", _fmt_nok(diff), diff),
            DetailMetric("Uavstemte banklinjer", str(unmatched_count)),
            *psd2_metrics,
        ),
        issues=tuple(issues),
    )
    return check, details


# --- Checks 2 & 3: Kundereskontro (1500) & Leverandørreskontro (2400) -------------


async def _check_subledger(
    db: AsyncSession,
    company: Company,
    *,
    party_type: PartyType,
    year: int,
    as_of: date,
) -> tuple[ReconciliationCheck, statutory.SubledgerReport]:
    report = await statutory.subledger(
        db,
        company=company,
        party_type=party_type,
        as_of=as_of,
        period_start=date(year, 1, 1),
    )
    is_customer = party_type is PartyType.KUNDE
    open_items_count = sum(len(p.open_items) for p in report.parties)
    overdue_total = (
        report.totals.aging.dager_1_30
        + report.totals.aging.dager_31_60
        + report.totals.aging.dager_61_90
        + report.totals.aging.over_90
    ).quantize(ORE)

    if is_customer:
        code = "kundereskontro"
        title = "Kundereskontro (1500)"
        accounts = report.control_accounts or (RECEIVABLES_ACCOUNT,)
        href = "/faktura/"
        label = "Åpne fakturaer"
        party_word = "kunder"
        item_word = "åpne kundefakturaer"
    else:
        code = "leverandorreskontro"
        title = "Leverandørreskontro (2400)"
        accounts = report.control_accounts or (PAYABLES_ACCOUNT,)
        href = "/leverandorfaktura/"
        label = "Åpne leverandørfakturaer"
        party_word = "leverandører"
        item_word = "åpne leverandørfakturaer"

    issues: list[str] = []
    if not report.reconciles:
        issues.append(
            f"Ufordelt differanse på {_fmt_nok(report.unallocated_balance)} på samlekonto "
            f"{', '.join(accounts)} som mangler kobling til part."
        )
    if overdue_total > ZERO:
        issues.append(f"Herav forfalt per {as_of:%d.%m.%Y}: {_fmt_nok(overdue_total)}.")

    status: CheckStatus = "avstemt" if report.reconciles else "avvik"
    if report.reconciles:
        summary = (
            f"Hovedbok ({_fmt_nok(report.control_account_balance)}) stemmer på øret med "
            f"{open_items_count} {item_word} fordelt på {len(report.parties)} {party_word}."
        )
    else:
        summary = issues[0]

    check = ReconciliationCheck(
        code=code,
        title=title,
        status=status,
        accounts=accounts,
        gl_balance=report.control_account_balance,
        reference_balance=report.totals.closing_balance,
        difference=report.unallocated_balance,
        summary=summary,
        drilldown_href=href,
        drilldown_label=label,
        metrics=(
            DetailMetric(
                f"Saldo hovedbok ({', '.join(accounts)})",
                _fmt_nok(report.control_account_balance),
                report.control_account_balance,
            ),
            DetailMetric(
                "Sum åpne poster per part",
                _fmt_nok(report.totals.closing_balance),
                report.totals.closing_balance,
            ),
            DetailMetric(
                "Ufordelt differanse",
                _fmt_nok(report.unallocated_balance),
                report.unallocated_balance,
            ),
            DetailMetric("Forfalt beløp", _fmt_nok(overdue_total), overdue_total),
            DetailMetric("Antall åpne poster", str(open_items_count)),
        ),
        issues=tuple(issues),
    )
    return check, report


# --- Check 4: Merverdiavgift (2700 / 2710 / 2711 / 2740) --------------------------


async def _year_vat_coding_diff(
    db: AsyncSession, company: Company, *, year: int, as_of: date
) -> Decimal:
    """Compare non-settlement 2700/2710/2711 postings against reportable tax-coded lines."""
    start = date(year, 1, 1)
    # Non-settlement postings on VAT accounts in [Jan 1, as_of].
    rows = (
        await db.execute(
            select(
                Account.account_number,
                func.coalesce(func.sum(TransactionLine.debit), ZERO),
                func.coalesce(func.sum(TransactionLine.credit), ZERO),
            )
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date >= start,
                Transaction.gl_posting_date <= as_of,
                Account.account_number.in_((OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, "2711")),
                *ledger_service.not_a_settlement(),
            )
            .group_by(Account.account_number)
        )
    ).all()
    gl_out = ZERO
    gl_in = ZERO
    for num, dr, cr in rows:
        d = Decimal(str(dr)).quantize(ORE)
        c = Decimal(str(cr)).quantize(ORE)
        if num == OUTPUT_VAT_ACCOUNT:
            gl_out += c - d
        else:
            gl_in += d - c

    # Reportable VAT lines in [Jan 1, as_of] via statutory.vat_report.
    report = await statutory.vat_report(db, company=company, start_date=start, end_date=as_of)
    return ((gl_out - gl_in) - report.net_vat).quantize(ORE)


async def _check_mva(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    as_of: date,
    bal_2700: Decimal,
    bal_2710: Decimal,
    bal_2711: Decimal,
    bal_2740: Decimal,
) -> tuple[ReconciliationCheck, MvaCheckDetails]:
    net_vat_gl = (bal_2700 - (bal_2710 + bal_2711) + bal_2740).quantize(ORE)
    vat_accounts = (OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, "2711", VAT_SETTLEMENT_ACCOUNT)

    if not vatstatus.was_registered_during(company, date(year, 1, 1), as_of):
        has_balance = any(v != ZERO for v in (bal_2700, bal_2710, bal_2711, bal_2740))
        details = MvaCheckDetails(
            vat_registered=False,
            balance_2700=bal_2700,
            balance_2710=bal_2710,
            balance_2711=bal_2711,
            balance_2740=bal_2740,
            net_vat_gl=net_vat_gl,
            expected_open_2740=ZERO,
            coding_difference=net_vat_gl if has_balance else ZERO,
            terms=(),
        )
        if not has_balance:
            return (
                ReconciliationCheck(
                    code="mva",
                    title="Merverdiavgift (2700-2740)",
                    status="ikke_relevant",
                    accounts=vat_accounts,
                    gl_balance=ZERO,
                    reference_balance=ZERO,
                    difference=ZERO,
                    summary="Selskapet er ikke mva-registrert og har ingen saldo på mva-kontoene.",
                    drilldown_href="/mva/",
                    drilldown_label="Gå til MVA-melding",
                    metrics=(DetailMetric("Mva-registrering", "Ikke registrert"),),
                ),
                details,
            )
        issue = (
            "Selskapet er ikke registrert i Merverdiavgiftsregisteret, men har bokført "
            f"saldo på mva-kontoene (netto {_fmt_nok(net_vat_gl)})."
        )
        return (
            ReconciliationCheck(
                code="mva",
                title="Merverdiavgift (2700-2740)",
                status="avvik",
                accounts=vat_accounts,
                gl_balance=net_vat_gl,
                reference_balance=ZERO,
                difference=net_vat_gl,
                summary=issue,
                drilldown_href="/mva/",
                drilldown_label="Kontroller MVA-kontoer",
                metrics=(
                    DetailMetric("2700 Utgående mva", _fmt_nok(bal_2700), bal_2700),
                    DetailMetric("2710/2711 Inngående mva", _fmt_nok(bal_2710 + bal_2711)),
                    DetailMetric("2740 Oppgjørskonto mva", _fmt_nok(bal_2740), bal_2740),
                ),
                issues=(issue,),
            ),
            details,
        )

    setup = await naering_module.load(db, company)
    earliest = await mva_reconciliation._earliest_posting_date(db, company)
    term_rows: list[MvaTermRow] = []
    unfiled_ended: list[str] = []
    changed_after_filing: list[str] = []
    expected_unsettled_vat = ZERO

    for naering in setup.all:
        summaries = await mva_service.year_overview(db, company, year, naering=naering, setup=setup)
        for item in summaries:
            is_ended = item.termin.end <= as_of
            term_rows.append(
                MvaTermRow(
                    termin_index=item.termin.index,
                    label=item.termin.label,
                    naering=naering.category.value,
                    end_date=item.termin.end,
                    is_ended=is_ended,
                    closed=item.closed,
                    changed_since_filed=item.changed_since_filed,
                    fastsatt_mva=item.melding.fastsatt_merverdiavgift,
                )
            )
            if item.changed_since_filed:
                changed_after_filing.append(item.termin.label)
            if not item.closed and item.termin.start <= as_of:
                expected_unsettled_vat += (
                    item.melding.booked_output_vat - item.melding.booked_input_vat
                )
            if is_ended and not item.closed:
                has_term_activity = (
                    item.melding.booked_output_vat != ZERO or item.melding.booked_input_vat != ZERO
                )
                active_by_date = earliest is not None and item.termin.end >= earliest
                if has_term_activity or active_by_date:
                    unfiled_ended.append(item.termin.label)

    expected_open_2740 = await mva_reconciliation._expected_not_yet_due_2740(
        db, company, today=as_of
    )
    unexpected_2740 = (bal_2740 - expected_open_2740).quantize(ORE)
    coding_diff = await _year_vat_coding_diff(db, company, year=year, as_of=as_of)

    issues: list[str] = []
    if unfiled_ended:
        issues.append(
            f"{len(unfiled_ended)} avsluttet(e) mva-termin(er) mangler levert melding: "
            + ", ".join(unfiled_ended)
            + "."
        )
    if changed_after_filing:
        issues.append(
            "Bokføringen er endret etter innsending for: " + ", ".join(changed_after_filing) + "."
        )
    if coding_diff != ZERO:
        issues.append(
            f"Avvik på {_fmt_nok(coding_diff)} mellom mva-kontoer (2700/2710/2711) og "
            "mva-kodede linjer i perioden (sjekk direkte manuelle føringer uten mva-kode)."
        )
    if unexpected_2740 != ZERO:
        issues.append(
            f"Konto 2740 Oppgjørskonto mva har åpen saldo {_fmt_nok(bal_2740)} som avviker med "
            f"{_fmt_nok(unexpected_2740)} fra ikke-forfalte leverte mva-meldinger."
        )

    reference_vat = (expected_unsettled_vat + expected_open_2740).quantize(ORE)
    total_diff = (coding_diff + unexpected_2740).quantize(ORE)
    status: CheckStatus = "avstemt" if not issues else "avvik"
    filed_count = sum(1 for t in term_rows if t.closed)
    ended_count = sum(1 for t in term_rows if t.is_ended)

    if status == "avstemt":
        summary = (
            f"Mva-kontoene stemmer med mva-meldingene ({filed_count} av {ended_count} "
            f"avsluttede terminer levert, 2740 saldo {_fmt_nok(bal_2740)})."
        )
    else:
        summary = issues[0]

    details = MvaCheckDetails(
        vat_registered=True,
        balance_2700=bal_2700,
        balance_2710=bal_2710,
        balance_2711=bal_2711,
        balance_2740=bal_2740,
        net_vat_gl=net_vat_gl,
        expected_open_2740=expected_open_2740,
        coding_difference=coding_diff,
        terms=tuple(term_rows),
    )
    check = ReconciliationCheck(
        code="mva",
        title="Merverdiavgift (2700-2740)",
        status=status,
        accounts=vat_accounts,
        gl_balance=net_vat_gl,
        reference_balance=reference_vat,
        difference=total_diff,
        summary=summary,
        drilldown_href="/mva/",
        drilldown_label="Gå til MVA-melding",
        metrics=(
            DetailMetric("2700 Utgående mva", _fmt_nok(bal_2700), bal_2700),
            DetailMetric(
                "2710/2711 Inngående mva",
                _fmt_nok(bal_2710 + bal_2711),
                bal_2710 + bal_2711,
            ),
            DetailMetric("2740 Oppgjørskonto mva", _fmt_nok(bal_2740), bal_2740),
            DetailMetric("Leverte terminer", f"{filed_count} av {ended_count} avsluttede"),
            DetailMetric("Kodeavvik i perioden", _fmt_nok(coding_diff), coding_diff),
        ),
        issues=tuple(issues),
    )
    return check, details


# --- Check 5: Lønn, skattetrekk, AGA og feriepenger (5000/2600/2770/2940) --------


async def _check_payroll(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    as_of: date,
    gl_5000_ytd: Decimal,
    closing_2600: Decimal,
    closing_2770: Decimal,
    closing_2940: Decimal,
) -> tuple[ReconciliationCheck, PayrollCheckDetails]:
    payroll_accounts = (
        SALARY_EXPENSE_ACCOUNT,
        WITHHOLDING_TAX_ACCOUNT,
        AGA_PAYABLE_ACCOUNT,
        HOLIDAY_PAY_PAYABLE_ACCOUNT,
    )
    employee_count = int(
        await db.scalar(select(func.count(Employee.id)).where(Employee.company_id == company.id))
        or 0
    )
    run_count = int(
        await db.scalar(
            select(func.count(PayrollRun.id)).where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRun.payday <= as_of,
            )
        )
        or 0
    )

    has_any_balance = any(
        val != ZERO for val in (gl_5000_ytd, closing_2600, closing_2770, closing_2940)
    )
    if employee_count == 0 and run_count == 0 and not has_any_balance:
        details = PayrollCheckDetails(
            relevant=False,
            employee_count=0,
            posted_run_count=0,
            source="innsendte_ameldinger",
            reported_gross=ZERO,
            reported_forskuddstrekk=ZERO,
            reported_aga=ZERO,
            ledger_5000=ZERO,
            ledger_2600_lonn=ZERO,
            ledger_2770_lonn=ZERO,
            closing_2600=ZERO,
            closing_2770=ZERO,
            closing_2940=ZERO,
            expected_2940=ZERO,
            diff_gross=ZERO,
            diff_forskuddstrekk=ZERO,
            diff_aga=ZERO,
            diff_2940=ZERO,
        )
        return (
            ReconciliationCheck(
                code="lonn",
                title="Lønn, skattetrekk, AGA og feriepenger",
                status="ikke_relevant",
                accounts=payroll_accounts,
                gl_balance=ZERO,
                reference_balance=ZERO,
                difference=ZERO,
                summary="Ingen ansatte eller lønnsføringer registrert for selskapet.",
                drilldown_href="/amelding/",
                drilldown_label="Gå til A-melding",
                metrics=(DetailMetric("Ansatte", "0"),),
            ),
            details,
        )

    rec, _ = await amelding_service.get_reconciliation(
        db, company=company, year=year, month_from=1, month_to=as_of.month
    )

    # Feriepenger accrual reconciliation: IB on 2940 + cumulative net accruals
    # from posted PayrollRuns up to as_of vs. GL closing balance on 2940.
    ib_balances = await _cumulative_balances(
        db,
        company,
        as_of=as_of,
        account_numbers=(HOLIDAY_PAY_PAYABLE_ACCOUNT,),
        journal_id=OPENING_JOURNAL_ID,
    )
    ib_2940 = _cr_minus_dr(ib_balances, HOLIDAY_PAY_PAYABLE_ACCOUNT)

    fp_accrued_raw, fp_paid_raw = (
        await db.execute(
            select(
                func.coalesce(func.sum(PayrollRun.total_feriepenger_accrued), ZERO),
                func.coalesce(func.sum(PayrollRun.total_holiday_pay_payout), ZERO),
            ).where(
                PayrollRun.company_id == company.id,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRun.payday <= as_of,
            )
        )
    ).one()
    fp_adj = await lonn_service.standing_feriepenger_adjustment_total(db, company, up_to=as_of)
    fp_accrued = (Decimal(str(fp_accrued_raw)) + fp_adj).quantize(ORE)
    fp_paid = Decimal(str(fp_paid_raw)).quantize(ORE)
    expected_2940 = (ib_2940 + fp_accrued - fp_paid).quantize(ORE)
    diff_2940 = (closing_2940 - expected_2940).quantize(ORE)

    issues = list(rec.discrepancies)
    manual_5000_diff = (gl_5000_ytd - rec.ledger_5000).quantize(ORE)
    if manual_5000_diff != ZERO:
        issues.append(
            f"Konto 5000 har {_fmt_nok(manual_5000_diff)} ført utenfor LONN-journalen "
            f"(totalt {_fmt_nok(gl_5000_ytd)} mot LONN {_fmt_nok(rec.ledger_5000)})."
        )
    if diff_2940 != ZERO:
        issues.append(
            f"Avvik på 2940 Skyldige feriepenger: hovedbok viser {_fmt_nok(closing_2940)} "
            f"mot opptjente feriepenger fra lønn {_fmt_nok(expected_2940)} "
            f"(differanse {_fmt_nok(diff_2940)})."
        )

    is_ok = rec.is_balanced and diff_2940 == ZERO and manual_5000_diff == ZERO
    status: CheckStatus = "avstemt" if is_ok else "avvik"
    source_label = "A07 avstemmingsrapport" if rec.source == "a07" else "Innsendte a-meldinger"
    if is_ok:
        summary = (
            f"Lønn (5000), forskuddstrekk (2600), AGA (2770) og feriepenger (2940) "
            f"stemmer med {source_label.lower()} per {as_of:%d.%m.%Y}."
        )
    else:
        summary = issues[0]

    # Headline reconciliation numbers: total gross 5000 vs reported gross.
    headline_diff = (gl_5000_ytd - rec.reported_gross).quantize(ORE)

    details = PayrollCheckDetails(
        relevant=True,
        employee_count=employee_count,
        posted_run_count=run_count,
        source=rec.source,
        reported_gross=rec.reported_gross,
        reported_forskuddstrekk=rec.reported_forskuddstrekk,
        reported_aga=rec.reported_aga,
        ledger_5000=rec.ledger_5000,
        ledger_2600_lonn=rec.ledger_2600,
        ledger_2770_lonn=rec.ledger_2770,
        closing_2600=closing_2600,
        closing_2770=closing_2770,
        closing_2940=closing_2940,
        expected_2940=expected_2940,
        diff_gross=rec.diff_gross,
        diff_forskuddstrekk=rec.diff_forskuddstrekk,
        diff_aga=rec.diff_aga,
        diff_2940=diff_2940,
    )
    check = ReconciliationCheck(
        code="lonn",
        title="Lønn, skattetrekk, AGA og feriepenger",
        status=status,
        accounts=payroll_accounts,
        gl_balance=gl_5000_ytd,
        reference_balance=rec.reported_gross,
        difference=headline_diff,
        summary=summary,
        drilldown_href="/amelding/",
        drilldown_label="Gå til A-melding",
        metrics=(
            DetailMetric("Kilde", source_label),
            DetailMetric("5000 Bruttolønn (hovedbok)", _fmt_nok(gl_5000_ytd), gl_5000_ytd),
            DetailMetric(
                "Innrapportert bruttolønn",
                _fmt_nok(rec.reported_gross),
                rec.reported_gross,
            ),
            DetailMetric("2600 Forskuddstrekk (saldo)", _fmt_nok(closing_2600), closing_2600),
            DetailMetric("2770 Skyldig AGA (saldo)", _fmt_nok(closing_2770), closing_2770),
            DetailMetric(
                "2940 Skyldige feriepenger (hovedbok)",
                _fmt_nok(closing_2940),
                closing_2940,
            ),
            DetailMetric(
                "Opptjente feriepenger (lønn)",
                _fmt_nok(expected_2940),
                expected_2940,
            ),
        ),
        issues=tuple(issues),
    )
    return check, details


# --- Check 6: Skatt og Skatteetaten (2500 / 2540 + opt-in Krav og betalinger) ----


async def _check_tax(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    as_of: date,
    tax_balances: skatt_booking.TaxBalancesSnapshot,
    include_skatteetaten: bool,
) -> tuple[ReconciliationCheck, TaxCheckDetails]:
    form = (company.organisation_form or "").strip().upper() or None
    is_enk = form == "ENK"
    bal_2500 = tax_balances.account_2500_provision
    bal_2540 = tax_balances.account_2540_advance_tax
    net_tax_gl = tax_balances.net_payable

    krav: KravOversikt | None = None
    if include_skatteetaten:
        krav = await krav_service.fetch_for_company(
            db,
            company=company,
            today=as_of,
            fra_dato=date(year, 1, 1),
            til_dato=as_of,
        )

    metrics: list[DetailMetric] = [
        DetailMetric("2500 Betalbar skatt, ikke fastsatt", _fmt_nok(bal_2500), bal_2500),
        DetailMetric("2540 Forskuddsskatt (innbetalt)", _fmt_nok(bal_2540), bal_2540),
        DetailMetric("Netto skattebalanse (2500 - 2540)", _fmt_nok(net_tax_gl), net_tax_gl),
    ]
    issues: list[str] = []

    if krav is not None:
        if krav.tilgjengelig:
            metrics.extend(
                [
                    DetailMetric(
                        "Skatteetaten utestående krav",
                        _fmt_nok(krav.sum_utestaaende),
                        krav.sum_utestaaende,
                    ),
                    DetailMetric(
                        "Skatteetaten forfalt",
                        _fmt_nok(krav.sum_forfalt),
                        krav.sum_forfalt,
                    ),
                    DetailMetric(
                        "Skatteetaten til gode",
                        _fmt_nok(krav.sum_tilgode),
                        krav.sum_tilgode,
                    ),
                    DetailMetric(
                        "Skatteetaten netto saldo",
                        _fmt_nok(krav.netto_saldo),
                        krav.netto_saldo,
                    ),
                ]
            )
        elif krav.status_melding:
            issues.append(krav.status_melding)

    status: CheckStatus
    summary: str
    reference_balance: Decimal | None = None
    diff: Decimal | None = None

    if is_enk:
        if bal_2500 != ZERO or bal_2540 != ZERO:
            status = "avvik"
            issue = (
                "Enkeltpersonforetak skal ikke ha saldo på 2500/2540. Privat skatt for ENK "
                "føres mot 2060 Privatkonto."
            )
            issues.insert(0, issue)
            summary = issue
        elif krav is not None and not krav.tilgjengelig:
            status = "mangler_grunnlag"
            summary = krav.status_melding or "Klarte ikke å hente krav fra Skatteetaten."
        elif krav is not None and krav.tilgjengelig:
            reference_balance = krav.netto_saldo
            if krav.sum_forfalt > ZERO:
                status = "avvik"
                issue = (
                    f"Skatteetaten viser forfalte krav på {_fmt_nok(krav.sum_forfalt)} "
                    "(inkluderer eventuelle mva- og avgiftskrav)."
                )
                issues.append(issue)
                summary = issue
            else:
                status = "avstemt"
                summary = (
                    "Ingen selskapsskatt på 2500/2540 (ENK), og Skatteetaten viser ingen "
                    "forfalte krav."
                )
        else:
            status = "ikke_relevant"
            summary = (
                "Enkeltpersonforetak fører ikke selskapsskatt på 2500/2540. Privat "
                "forskuddsskatt og restskatt føres mot 2060 Privatkonto."
            )
    elif bal_2540 < ZERO:
        status = "avvik"
        issue = (
            f"Konto 2540 Forskuddsskatt har negativ saldo ({_fmt_nok(bal_2540)}). "
            "Kontroller om forskuddsskatt er avregnet dobbelt."
        )
        issues.insert(0, issue)
        summary = issue
    elif krav is not None and not krav.tilgjengelig:
        status = "mangler_grunnlag"
        summary = (
            krav.status_melding or "Klarte ikke å hente åpne krav fra Skatteetaten akkurat nå."
        )
    elif krav is not None and krav.tilgjengelig:
        reference_balance = krav.netto_saldo
        diff = (net_tax_gl - krav.netto_saldo).quantize(ORE)
        if krav.sum_forfalt > ZERO:
            status = "avvik"
            issue = (
                f"Skatteetaten viser forfalte krav på {_fmt_nok(krav.sum_forfalt)} "
                f"(utestående totalt {_fmt_nok(krav.sum_utestaaende)})."
            )
            issues.append(issue)
            summary = issue
        else:
            status = "avstemt"
            summary = (
                f"Hovedbok viser 2500: {_fmt_nok(bal_2500)}, 2540: {_fmt_nok(bal_2540)}. "
                f"Skatteetaten viser {_fmt_nok(krav.netto_saldo)} netto uten forfalte krav."
            )
    else:
        status = "avstemt"
        summary = (
            f"Saldo per {as_of:%d.%m.%Y}: 2500 {_fmt_nok(bal_2500)}, 2540 "
            f"{_fmt_nok(bal_2540)} (netto {_fmt_nok(net_tax_gl)}). "
            "Aktiver oppslag mot Skatteetaten eller føring av skatteoppgjør ved behov."
        )

    details = TaxCheckDetails(
        organisation_form=form,
        balance_2500=bal_2500,
        balance_2540=bal_2540,
        net_tax_gl=net_tax_gl,
        include_skatteetaten=include_skatteetaten,
        skatteetaten=krav,
    )
    check = ReconciliationCheck(
        code="skatt",
        title="Skatt og Skatteetaten (2500 / 2540)",
        status=status,
        accounts=("2500", "2540"),
        gl_balance=net_tax_gl,
        reference_balance=reference_balance,
        difference=diff,
        summary=summary,
        drilldown_href="/meldinger/",
        drilldown_label="Se krav hos Skatteetaten",
        metrics=tuple(metrics),
        issues=tuple(issues),
    )
    return check, details


# --- Main orchestrator ------------------------------------------------------------


async def build_reconciliation(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    as_of: date | None = None,
    include_skatteetaten: bool = False,
    include_psd2: bool = True,
    today: date | None = None,
) -> ReconciliationReport:
    """Build the 6-part deterministic reconciliation report for ``company``."""
    now_date = today or statutory.today_in_norway()
    cutoff = _resolve_cutoff(year, as_of, now_date)

    cum = await _cumulative_balances(
        db,
        company,
        as_of=cutoff,
        account_numbers=(
            BANK_ACCOUNT,
            OUTPUT_VAT_ACCOUNT,
            INPUT_VAT_ACCOUNT,
            "2711",
            VAT_SETTLEMENT_ACCOUNT,
            WITHHOLDING_TAX_ACCOUNT,
            AGA_PAYABLE_ACCOUNT,
            HOLIDAY_PAY_PAYABLE_ACCOUNT,
        ),
    )
    ytd = await _year_balances(
        db,
        company,
        year=year,
        as_of=cutoff,
        account_numbers=(SALARY_EXPENSE_ACCOUNT,),
    )

    gl_1920 = _dr_minus_cr(cum, BANK_ACCOUNT)
    bal_2700 = _cr_minus_dr(cum, OUTPUT_VAT_ACCOUNT)
    bal_2710 = _dr_minus_cr(cum, INPUT_VAT_ACCOUNT)
    bal_2711 = _dr_minus_cr(cum, "2711")
    bal_2740 = _cr_minus_dr(cum, VAT_SETTLEMENT_ACCOUNT)
    gl_5000_ytd = _dr_minus_cr(ytd, SALARY_EXPENSE_ACCOUNT)
    closing_2600 = _cr_minus_dr(cum, WITHHOLDING_TAX_ACCOUNT)
    closing_2770 = _cr_minus_dr(cum, AGA_PAYABLE_ACCOUNT)
    closing_2940 = _cr_minus_dr(cum, HOLIDAY_PAY_PAYABLE_ACCOUNT)

    bank_check, bank_details = await _check_bank(
        db,
        company,
        as_of=cutoff,
        today=now_date,
        gl_1920=gl_1920,
        include_psd2=include_psd2,
    )
    customer_check, customer_sub = await _check_subledger(
        db, company, party_type=PartyType.KUNDE, year=year, as_of=cutoff
    )
    supplier_check, supplier_sub = await _check_subledger(
        db, company, party_type=PartyType.LEVERANDOR, year=year, as_of=cutoff
    )
    mva_check, mva_details = await _check_mva(
        db,
        company,
        year=year,
        as_of=cutoff,
        bal_2700=bal_2700,
        bal_2710=bal_2710,
        bal_2711=bal_2711,
        bal_2740=bal_2740,
    )
    payroll_check, payroll_details = await _check_payroll(
        db,
        company,
        year=year,
        as_of=cutoff,
        gl_5000_ytd=gl_5000_ytd,
        closing_2600=closing_2600,
        closing_2770=closing_2770,
        closing_2940=closing_2940,
    )
    tax_balances = await skatt_booking.read_tax_balances(db, company=company, as_of=cutoff)
    tax_check, tax_details = await _check_tax(
        db,
        company,
        year=year,
        as_of=cutoff,
        tax_balances=tax_balances,
        include_skatteetaten=include_skatteetaten,
    )

    checks = (
        bank_check,
        customer_check,
        supplier_check,
        mva_check,
        payroll_check,
        tax_check,
    )
    counts: dict[CheckStatus, int] = defaultdict(int)
    for item in checks:
        counts[item.status] += 1

    summary = ReconciliationSummary(
        avstemt_antall=counts["avstemt"],
        avvik_antall=counts["avvik"],
        mangler_grunnlag_antall=counts["mangler_grunnlag"],
        ikke_relevant_antall=counts["ikke_relevant"],
    )

    form = (company.organisation_form or "").strip().upper() or None
    return ReconciliationReport(
        company_id=company.id,
        year=year,
        as_of=cutoff,
        organisation_form=form,
        summary=summary,
        checks=checks,
        tax_balances=tax_balances,
        bank_details=bank_details,
        customer_subledger=customer_sub,
        supplier_subledger=supplier_sub,
        mva_details=mva_details,
        payroll_details=payroll_details,
        tax_details=tax_details,
    )
