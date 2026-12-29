"""Reconcile A-melding / A07 avstemmingsrapport figures against the general ledger.

Compares official A07 totals (or accepted A-melding submissions when no A07 has
been fetched yet) against posted ``LONN`` journal movements on:
- ``5000`` Lønn til ansatte (net debit = reported gross wage)
- ``2600`` Forskuddstrekk (net credit = reported withheld tax)
- ``2770`` Skyldig arbeidsgiveravgift (net credit = reported payable AGA)

Any discrepancy down to 0.01 kr (1 øre) marks ``is_balanced = False`` so
bookkeepers catch missed submissions, unreversed corrections, or manual
adjustments before year end.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.amelding.errors import InvalidAmeldingDataError
from myntos.core.i18n import is_english
from myntos.domain.ledger.chart import (
    AGA_PAYABLE_ACCOUNT,
    PAYROLL_JOURNAL_ID,
    SALARY_EXPENSE_ACCOUNT,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.models import Account, Company, Journal, Transaction, TransactionLine
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ZERO
from myntos.domain.lonn.models import (
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollVariableLine,
)


@dataclass(frozen=True)
class LedgerPayrollTotals:
    """Net posted ``LONN`` journal balances on 5000, 2600, and 2770 for a period range."""

    account_5000_gross: Decimal
    account_2600_forskuddstrekk: Decimal
    account_2770_aga: Decimal


@dataclass(frozen=True)
class ReconciliationResult:
    """Side-by-side comparison of A07 (or submitted A-melding) vs. ``LONN`` ledger."""

    year: int
    month_from: int
    month_to: int
    source: str  # "a07" | "innsendte_ameldinger"
    a07_reference: str | None
    reported_gross: Decimal
    reported_forskuddstrekk: Decimal
    reported_aga: Decimal
    reported_aga_basis: Decimal
    ledger_5000: Decimal
    ledger_2600: Decimal
    ledger_2770: Decimal
    diff_gross: Decimal
    diff_forskuddstrekk: Decimal
    diff_aga: Decimal
    is_balanced: bool
    discrepancies: tuple[str, ...]


def _quantize_finite(value: Decimal) -> Decimal:
    """Quantize a monetary ``Decimal`` to øre, rejecting non-finite or huge-exponent values."""
    if not value.is_finite() or abs(value.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidAmeldingDataError("beløp på a-melding må være et gyldig tall")
    return value.quantize(Decimal("0.01"))


def validate_reconciliation_period(year: int, month_from: int = 1, month_to: int = 12) -> None:
    """Validate reconciliation year and month range without touching the database."""
    if isinstance(year, bool) or not 2020 <= year <= 2100:
        raise InvalidAmeldingDataError(f"ugyldig år for avstemming: {year}")
    if (
        isinstance(month_from, bool)
        or isinstance(month_to, bool)
        or not (1 <= month_from <= 12 and 1 <= month_to <= 12 and month_from <= month_to)
    ):
        raise InvalidAmeldingDataError(
            f"ugyldig månedsintervall for avstemming: {month_from} til {month_to}"
        )


async def ledger_payroll_totals(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month_from: int = 1,
    month_to: int = 12,
) -> LedgerPayrollTotals:
    """Read net posted ``LONN`` journal movements on 5000, 2600, and 2770."""
    validate_reconciliation_period(year, month_from, month_to)

    # Include any custom wage-expense GL accounts booked via PayrollVariableLine in posted
    # runs (excluding net deductions and liability/benefit accounts) alongside 5000/5300/5330.
    custom_gl_rows = list(
        await db.scalars(
            select(PayrollVariableLine.gl_account)
            .distinct()
            .join(PayrollRunLine, PayrollRunLine.id == PayrollVariableLine.payroll_run_line_id)
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.month >= month_from,
                PayrollRun.month <= month_to,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollVariableLine.is_net_deduction.is_(False),
                PayrollVariableLine.gl_account.is_not(None),
            )
        )
    )
    gross_accounts = tuple(
        sorted(
            {SALARY_EXPENSE_ACCOUNT, "5300", "5330"}
            | {
                acc.strip()
                for acc in custom_gl_rows
                if acc
                and acc.strip()
                and acc.strip() not in (WITHHOLDING_TAX_ACCOUNT, AGA_PAYABLE_ACCOUNT)
            }
        )
    )
    queried_accounts = (*gross_accounts, WITHHOLDING_TAX_ACCOUNT, AGA_PAYABLE_ACCOUNT)

    rows = (
        await db.execute(
            select(
                Account.account_number,
                func.coalesce(func.sum(TransactionLine.debit), ZERO),
                func.coalesce(func.sum(TransactionLine.credit), ZERO),
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Journal.journal_id == PAYROLL_JOURNAL_ID,
                Transaction.financial_year == year,
                Transaction.period >= month_from,
                Transaction.period <= month_to,
                Transaction.posted_at.is_not(None),
                Account.account_number.in_(queried_accounts),
            )
            .group_by(Account.account_number)
        )
    ).all()

    by_acc: dict[str, tuple[Decimal, Decimal]] = {
        str(acc): (Decimal(str(dr)), Decimal(str(cr))) for acc, dr, cr in rows
    }
    dr_5000 = sum((by_acc.get(acc, (ZERO, ZERO))[0] for acc in gross_accounts), ZERO)
    cr_5000 = sum((by_acc.get(acc, (ZERO, ZERO))[1] for acc in gross_accounts), ZERO)
    dr_2600, cr_2600 = by_acc.get(WITHHOLDING_TAX_ACCOUNT, (ZERO, ZERO))
    dr_2770, cr_2770 = by_acc.get(AGA_PAYABLE_ACCOUNT, (ZERO, ZERO))

    return LedgerPayrollTotals(
        # Expense account: net debit = gross salary booked (reversals & deductions net out).
        account_5000_gross=_quantize_finite(dr_5000 - cr_5000),
        # Liability accounts: net credit = accrued/withheld payable booked in LONN journal.
        account_2600_forskuddstrekk=_quantize_finite(cr_2600 - dr_2600),
        account_2770_aga=_quantize_finite(cr_2770 - dr_2770),
    )


def compare_figures(
    *,
    year: int,
    month_from: int,
    month_to: int,
    source: str,
    a07_reference: str | None,
    reported_gross: Decimal,
    reported_forskuddstrekk: Decimal,
    reported_aga: Decimal,
    reported_aga_basis: Decimal,
    ledger: LedgerPayrollTotals,
) -> ReconciliationResult:
    """Compute exact øre discrepancies between reported A07/A-melding figures and ledger."""
    rep_gross = _quantize_finite(reported_gross)
    rep_tax = _quantize_finite(reported_forskuddstrekk)
    rep_aga = _quantize_finite(reported_aga)
    rep_aga_basis = _quantize_finite(reported_aga_basis)
    diff_gross = _quantize_finite(rep_gross - ledger.account_5000_gross)
    diff_tax = _quantize_finite(rep_tax - ledger.account_2600_forskuddstrekk)
    diff_aga = _quantize_finite(rep_aga - ledger.account_2770_aga)

    en = is_english()
    issues: list[str] = []
    if diff_gross != ZERO:
        issues.append(
            (
                f"Gross salary discrepancy (account 5000): reported {rep_gross:.2f} NOK "
                f"vs. booked {ledger.account_5000_gross:.2f} NOK "
                f"(difference {diff_gross:+.2f} NOK)."
            )
            if en
            else (
                f"Avvik på bruttolønn (konto 5000): innrapportert {rep_gross:.2f} kr mot "
                f"bokført {ledger.account_5000_gross:.2f} kr (differanse {diff_gross:+.2f} kr)."
            )
        )
    if diff_tax != ZERO:
        issues.append(
            (
                f"Withholding tax discrepancy (account 2600): reported "
                f"{rep_tax:.2f} NOK vs. booked "
                f"{ledger.account_2600_forskuddstrekk:.2f} NOK (difference {diff_tax:+.2f} NOK)."
            )
            if en
            else (
                f"Avvik på forskuddstrekk (konto 2600): innrapportert "
                f"{rep_tax:.2f} kr mot bokført "
                f"{ledger.account_2600_forskuddstrekk:.2f} kr (differanse {diff_tax:+.2f} kr)."
            )
        )
    if diff_aga != ZERO:
        issues.append(
            (
                f"Employer national insurance (AGA) discrepancy (account 2770): reported "
                f"{rep_aga:.2f} NOK vs. booked {ledger.account_2770_aga:.2f} NOK "
                f"(difference {diff_aga:+.2f} NOK)."
            )
            if en
            else (
                f"Avvik på arbeidsgiveravgift (konto 2770): innrapportert {rep_aga:.2f} kr "
                f"mot bokført {ledger.account_2770_aga:.2f} kr (differanse {diff_aga:+.2f} kr)."
            )
        )

    return ReconciliationResult(
        year=year,
        month_from=month_from,
        month_to=month_to,
        source=source,
        a07_reference=a07_reference,
        reported_gross=rep_gross,
        reported_forskuddstrekk=rep_tax,
        reported_aga=rep_aga,
        reported_aga_basis=rep_aga_basis,
        ledger_5000=ledger.account_5000_gross,
        ledger_2600=ledger.account_2600_forskuddstrekk,
        ledger_2770=ledger.account_2770_aga,
        diff_gross=diff_gross,
        diff_forskuddstrekk=diff_tax,
        diff_aga=diff_aga,
        is_balanced=(diff_gross == ZERO and diff_tax == ZERO and diff_aga == ZERO),
        discrepancies=tuple(issues),
    )
