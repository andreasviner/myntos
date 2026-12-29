"""Transactional posting of planned SAF-T vouchers into the IMPORT journal."""

from __future__ import annotations

import sys
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.arsoppgjor.findings import blocking
from myntos.domain.ledger import dimensions, period_locks, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import (
    Account,
    Company,
    DimensionValue,
    Party,
    TaxCode,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)
from myntos.saft.errors import InvalidVoucherImportError
from myntos.saft.reader import SaftEntries
from myntos.saft.voucher_import.dimensions import _company_dimensions, _journal
from myntos.saft.voucher_import.planner import plan
from myntos.saft.voucher_import.types import ImportedVouchers, PlannedLine, VoucherImport


async def post(
    db: AsyncSession,
    *,
    company: Company,
    found: SaftEntries,
    til: date | None,
    created_by_user_id: int | None,
    year: int | None = None,
    planned: VoucherImport | None = None,
    lock_company: bool = True,
    preview: bool = False,
) -> ImportedVouchers:
    """Post what :func:`plan` proposes, all of it or nothing. Cannot be undone, only reversed.

    ``planned`` is a plan the caller has just made in the same transaction, so a
    move of several years does not read each one twice. Acquires
    ``Company FOR UPDATE`` before planning/posting unless the caller already
    holds it (``lock_company=False``) or is running a rolled-back preview
    (``preview=True``).
    """
    if lock_company and not preview:
        locked = await db.scalar(
            select(Company.id)
            .where(Company.id == company.id, Company.closed_at.is_(None))
            .with_for_update()
        )
        if locked is None:
            raise CompanyNotFoundError("finner ikke selskapet")
    if planned is None:
        pkg = sys.modules.get("myntos.saft.voucher_import")
        plan_fn = getattr(pkg, "plan", plan) if pkg is not None else plan
        planned = await plan_fn(db, company=company, found=found, til=til, year=year)
    if not planned.postable:
        problems = blocking(planned.findings)
        raise InvalidVoucherImportError(
            problems[0].message if problems else "filen har ingen nye bilag å føre",
            problems,
        )
    journal = await _journal(db, company, create=True)
    assert journal is not None  # noqa: S101
    accounts = {
        account.account_number: account
        for account in await db.scalars(select(Account).where(Account.company_id == company.id))
    }
    parties = {
        party.id: party
        for party in await db.scalars(select(Party).where(Party.company_id == company.id))
    }
    tax_codes = {
        code.code: code
        for code in await db.scalars(select(TaxCode).where(TaxCode.company_id == company.id))
    }
    values: dict[tuple[str, str], DimensionValue] = {}
    existing = await _company_dimensions(db, company)
    for kind in {
        kind
        for voucher in planned.vouchers
        for line in voucher.lines
        for kind, _ in line.dimensions
    }:
        dimension = dimensions.find_kind(existing, kind)
        # plan() refused anything missing (dimensjoner_mangler).
        assert dimension is not None  # noqa: S101
        for value in dimension.values:
            values[(kind, value.value)] = value
    latest_by_year: dict[int, date] = {}
    for voucher in planned.vouchers:
        prev = latest_by_year.get(voucher.on.year)
        if prev is None or voucher.on > prev:
            latest_by_year[voucher.on.year] = voucher.on
    years = {
        year: await ledger_service.ensure_financial_year(
            db, company, year, on=None if preview else latest_on
        )
        for year, latest_on in latest_by_year.items()
    }
    seen_months: set[tuple[int, int]] = set()
    for voucher in planned.vouchers:
        ym = (voucher.on.year, voucher.on.month)
        if ym not in seen_months:
            seen_months.add(ym)
            await period_locks.require_period_open(db, company=company, on=voucher.on)
    posted_txs: list[Transaction] = []
    posted_lines: list[TransactionLine] = []
    posted_analyses: list[TransactionLineAnalysis] = []
    for voucher in planned.vouchers:
        transaction = Transaction(
            journal_id=journal.id,
            transaction_id=voucher.voucher_no,
            financial_year=years[voucher.on.year].year,
            period=voucher.on.month,
            transaction_date=voucher.on,
            gl_posting_date=voucher.on,
            description=voucher.description,
            voucher_type=voucher.voucher_type,
            source_document_id=voucher.document,
            created_by_user_id=created_by_user_id,
        )
        tx_lines = [_line(line, accounts, parties, tax_codes, values) for line in voucher.lines]
        transaction.lines = tx_lines
        posting.post(transaction)
        db.add(transaction)
        posted_txs.append(transaction)
        posted_lines.extend(tx_lines)
        for tx_line in tx_lines:
            posted_analyses.extend(tx_line.analysis)
    await db.flush()
    # Release flushed voucher ORM rows from the session identity map immediately
    # so multi-year streamed moves stay flat in memory across 10-100 years while
    # the enclosing database transaction remains atomic.
    for allocation in posted_analyses:
        if allocation in db:
            db.expunge(allocation)
    for tx_line in posted_lines:
        if tx_line in db:
            db.expunge(tx_line)
    for transaction in posted_txs:
        if transaction in db:
            db.expunge(transaction)
    return ImportedVouchers(
        posted=len(planned.vouchers),
        first_voucher_no=planned.vouchers[0].voucher_no,
        last_voucher_no=planned.vouchers[-1].voucher_no,
        first_date=planned.vouchers[0].on,
        last_date=planned.vouchers[-1].on,
    )


def _line(
    line: PlannedLine,
    accounts: dict[str, Account],
    parties: dict[int, Party],
    tax_codes: dict[str, TaxCode],
    values: dict[tuple[str, str], DimensionValue],
) -> TransactionLine:
    made = TransactionLine(
        record_id=line.record_id,
        account=accounts[line.account_number],
        party=parties[line.party_pk] if line.party_pk is not None else None,
        description=line.description,
        debit=line.debit,
        credit=line.credit,
    )
    if line.currency_code is not None:
        made.currency_code = line.currency_code
        made.currency_amount = line.currency_amount
        made.exchange_rate = line.exchange_rate
    if line.tax_code is not None:
        made.tax_code = tax_codes[line.tax_code]
        made.tax_rate = line.tax_rate
        made.tax_base = line.tax_base
        made.debit_tax_amount = line.debit_tax
        made.credit_tax_amount = line.credit_tax
        made.vat_specification = line.spesifikasjon
    # Copied as the old program had them, switched off or not: this is history
    # being brought over, not a new entry choosing a value.
    dimensions.allocate(made, [values[key] for key in line.dimensions])
    return made
