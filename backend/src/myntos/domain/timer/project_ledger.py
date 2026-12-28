"""Ledger aggregation and per-account P&L breakdown for project accounting (prosjektregnskap).

Reads posted general-ledger ``INNTEKT`` and ``KOSTNAD`` lines tagged with a
project's SAF-T ``dimension_value_id`` (plus any legacy billed project invoices
posted before automatic ``PROSJEKT`` dimension allocation existed) so every
revenue source (sales invoices, grants/tilskudd, cash sales) and every cost
source (supplier invoices, Innboks EHF/e-mail, receipts, mobile drives/reise)
rolls cleanly into one exact ``Decimal`` project P&L without double-counting.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import case, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger.chart import CLOSING_JOURNAL_ID, OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)
from myntos.domain.ledger.posting import quantize_money as _q2

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class ProjectAccountRow:
    """One NS 4102 account's net posted total on a project (excl. VAT)."""

    account_number: str
    account_name: str
    account_type: str  # "inntekt" | "kostnad"
    amount_nok: Decimal
    voucher_count: int


@dataclass(frozen=True)
class ProjectLedgerBreakdown:
    """Posted GL revenues, costs, and per-account P&L for a project scope."""

    gl_dimension_revenue_nok: Decimal
    gl_dimension_expenses_nok: Decimal
    gl_revenue_total_nok: Decimal
    gl_cost_total_nok: Decimal
    gl_result_nok: Decimal
    accounts: tuple[ProjectAccountRow, ...]
    available_years: tuple[int, ...]


async def project_ledger_breakdown(
    db: AsyncSession,
    *,
    company: Company,
    dimension_value_ids: Sequence[int],
    exclude_revenue_tx_pks: Sequence[int] = (),
    exclude_expense_tx_pks: Sequence[int] = (),
    fallback_invoice_tx_pks: Sequence[int] = (),
    year: int | None = None,
) -> ProjectLedgerBreakdown:
    """Compute GL income/cost totals and per-account P&L for a project scope.

    - ``gl_dimension_revenue_nok`` excludes ``exclude_revenue_tx_pks`` (already
      counted via linked ``SalesDocument`` totals in ``billed_revenue_nok``).
    - ``gl_dimension_expenses_nok`` excludes ``exclude_expense_tx_pks`` (already
      counted via ``ProjectRebillExpense`` cost amounts).
    - ``accounts`` presents the full GL P&L per NS 4102 account (including
      tagged sales invoices and, via ``fallback_invoice_tx_pks``, historical
      project invoices issued before automatic ``PROSJEKT`` tagging).
    """
    unique_dims = sorted(set(dimension_value_ids))
    excluded_rev = set(exclude_revenue_tx_pks)
    excluded_exp = set(exclude_expense_tx_pks)
    fallback_pks = sorted(set(fallback_invoice_tx_pks))

    # Track distinct years with posted activity across the project scope.
    years: set[int] = set()
    if unique_dims:
        dim_years = await db.scalars(
            select(distinct(Transaction.financial_year))
            .select_from(TransactionLineAnalysis)
            .join(TransactionLine, TransactionLine.id == TransactionLineAnalysis.line_id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
                Transaction.posted_at.is_not(None),
                Account.account_type.in_((AccountType.INNTEKT, AccountType.KOSTNAD)),
                TransactionLineAnalysis.dimension_value_id.in_(unique_dims),
            )
        )
        years.update(int(y) for y in dim_years)

    if fallback_pks:
        fb_years = await db.scalars(
            select(distinct(Transaction.financial_year))
            .select_from(Transaction)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.id.in_(fallback_pks),
                Transaction.posted_at.is_not(None),
            )
        )
        years.update(int(y) for y in fb_years)

    account_names: dict[str, tuple[str, str]] = {}
    account_totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
    account_vouchers: dict[str, set[int]] = defaultdict(set)

    gl_dim_rev_extra = ZERO
    gl_dim_exp_extra = ZERO
    tagged_tx_pks: set[int] = set()

    if unique_dims:
        stmt = (
            select(
                Transaction.id,
                Account.account_number,
                Account.description,
                Account.account_type,
                case((TransactionLine.debit > 0, TransactionLineAnalysis.amount), else_=ZERO),
                case((TransactionLine.credit > 0, TransactionLineAnalysis.amount), else_=ZERO),
            )
            .select_from(TransactionLineAnalysis)
            .join(TransactionLine, TransactionLine.id == TransactionLineAnalysis.line_id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
                Transaction.posted_at.is_not(None),
                Account.account_type.in_((AccountType.INNTEKT, AccountType.KOSTNAD)),
                TransactionLineAnalysis.dimension_value_id.in_(unique_dims),
            )
        )
        if year is not None:
            stmt = stmt.where(Transaction.financial_year == year)

        rows = (await db.execute(stmt)).all()
        for tx_id, acct_no, acct_desc, acct_type, debit_raw, credit_raw in rows:
            tx_pk = int(tx_id)
            tagged_tx_pks.add(tx_pk)
            debit = Decimal(str(debit_raw))
            credit = Decimal(str(credit_raw))
            if acct_type is AccountType.INNTEKT:
                net = credit - debit
                account_names[acct_no] = (acct_desc, "inntekt")
                account_totals[acct_no] += net
                account_vouchers[acct_no].add(tx_pk)
                if tx_pk not in excluded_rev:
                    gl_dim_rev_extra += net
            else:
                net = debit - credit
                account_names[acct_no] = (acct_desc, "kostnad")
                account_totals[acct_no] += net
                account_vouchers[acct_no].add(tx_pk)
                if tx_pk not in excluded_exp:
                    gl_dim_exp_extra += net

    # Include legacy billed project invoices whose vouchers predated automatic
    # PROSJEKT dimension tagging so the per-account P&L table still reflects them.
    untagged_fallback_pks = [pk for pk in fallback_pks if pk not in tagged_tx_pks]
    if untagged_fallback_pks:
        fb_stmt = (
            select(
                Transaction.id,
                Account.account_number,
                Account.description,
                Account.account_type,
                TransactionLine.debit,
                TransactionLine.credit,
            )
            .select_from(TransactionLine)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
                Transaction.posted_at.is_not(None),
                Transaction.id.in_(untagged_fallback_pks),
                Account.account_type == AccountType.INNTEKT,
            )
        )
        if year is not None:
            fb_stmt = fb_stmt.where(Transaction.financial_year == year)
        for tx_id, acct_no, acct_desc, _acct_type, debit_raw, credit_raw in (
            await db.execute(fb_stmt)
        ).all():
            tx_pk = int(tx_id)
            net = Decimal(str(credit_raw)) - Decimal(str(debit_raw))
            account_names[acct_no] = (acct_desc, "inntekt")
            account_totals[acct_no] += net
            account_vouchers[acct_no].add(tx_pk)

    account_rows: list[ProjectAccountRow] = []
    gl_rev_total = ZERO
    gl_cost_total = ZERO
    for acct_no in sorted(account_totals):
        net_val = _q2(account_totals[acct_no])
        if net_val == ZERO:
            continue
        acct_desc, kind = account_names[acct_no]
        if kind == "inntekt":
            gl_rev_total += net_val
        else:
            gl_cost_total += net_val
        account_rows.append(
            ProjectAccountRow(
                account_number=acct_no,
                account_name=acct_desc,
                account_type=kind,
                amount_nok=net_val,
                voucher_count=len(account_vouchers[acct_no]),
            )
        )

    gl_rev_total = _q2(gl_rev_total)
    gl_cost_total = _q2(gl_cost_total)
    return ProjectLedgerBreakdown(
        gl_dimension_revenue_nok=_q2(gl_dim_rev_extra),
        gl_dimension_expenses_nok=_q2(gl_dim_exp_extra),
        gl_revenue_total_nok=gl_rev_total,
        gl_cost_total_nok=gl_cost_total,
        gl_result_nok=_q2(gl_rev_total - gl_cost_total),
        accounts=tuple(account_rows),
        available_years=tuple(sorted(years, reverse=True)),
    )


async def count_project_linked_documents(
    db: AsyncSession, *, company: Company, project_id: int
) -> int:
    """Count invoices, recurring templates, or travel items linked to ``project_id``."""
    from myntos.domain.faktura.models import RecurringInvoice, SalesDocument
    from myntos.domain.reise.models import TravelClaimItem

    inv_count = await db.scalar(
        select(func.count())
        .select_from(SalesDocument)
        .where(SalesDocument.company_id == company.id, SalesDocument.project_id == project_id)
    )
    rec_count = await db.scalar(
        select(func.count())
        .select_from(RecurringInvoice)
        .where(RecurringInvoice.company_id == company.id, RecurringInvoice.project_id == project_id)
    )
    travel_count = await db.scalar(
        select(func.count())
        .select_from(TravelClaimItem)
        .where(
            TravelClaimItem.company_id == company.id,
            TravelClaimItem.project_id == project_id,
        )
    )
    return int(inv_count or 0) + int(rec_count or 0) + int(travel_count or 0)
