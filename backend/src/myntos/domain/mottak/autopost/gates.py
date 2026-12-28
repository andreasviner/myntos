"""Deterministic bookkeeping safety gates for automatic invoice posting."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.i18n import current_language
from myntos.domain.ledger import kontoplan, period_locks
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CASH_ACCOUNT,
    CREDIT_CARD_ACCOUNT,
    PAYABLES_ACCOUNT,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.errors import PeriodLockedError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    DimensionType,
    DimensionValue,
    FinancialYear,
    Journal,
    Party,
    PartyType,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.mva.codes import CodeKind, kind_of

from .types import _clean_orgnr_for_match, _kr


async def _find_duplicate_reason(
    db: AsyncSession,
    *,
    company: Company,
    supplier_orgnr: str | None,
    supplier_name: str,
    invoice_number: str | None,
    invoice_date: date | None,
    amount_nok: Decimal,
) -> str | None:
    """Detect already-booked duplicate supplier invoices (non-reversed AP & cashflow vouchers)."""
    is_en = current_language() == "en"
    norm_orgnr = _clean_orgnr_for_match(supplier_orgnr)
    norm_name = supplier_name.strip().casefold()
    norm_num = (invoice_number or "").strip().casefold()

    def _same_supplier(party: Party) -> bool:
        if norm_orgnr and party.orgnr and _clean_orgnr_for_match(party.orgnr) == norm_orgnr:
            return True
        return bool(norm_name and party.name.strip().casefold() == norm_name)

    inv_rows = (
        await db.execute(
            select(SupplierInvoice, Party)
            .join(Party, Party.id == SupplierInvoice.party_id)
            .where(SupplierInvoice.company_id == company.id)
        )
    ).all()
    if inv_rows:
        tx_pks = [inv.transaction_pk for inv, _ in inv_rows]
        reversed_pks = set(
            await db.scalars(
                select(Transaction.reverses_transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.reverses_transaction_pk.in_(tx_pks),
                )
            )
        )
        for inv, party in inv_rows:
            if inv.transaction_pk in reversed_pks:
                continue
            if not _same_supplier(party):
                continue
            if norm_num and inv.invoice_number.strip().casefold() == norm_num:
                if is_en:
                    return (
                        f"Possible duplicate: supplier invoice {inv.invoice_number} "
                        f"from {party.name} is already booked"
                    )
                return (
                    f"Mulig duplikat: leverandørfaktura med fakturanummer {inv.invoice_number} "
                    f"fra {party.name} er allerede bokført"
                )
            inv_nok = leverandor_service.effective_nok_gross(inv)
            if (
                invoice_date is not None
                and inv.invoice_date == invoice_date
                and inv_nok == amount_nok
            ):
                if is_en:
                    return (
                        f"Possible duplicate: invoice for {_kr(amount_nok)} NOK dated "
                        f"{invoice_date.isoformat()} from {party.name} is already booked"
                    )
                return (
                    f"Mulig duplikat: faktura på {_kr(amount_nok)} kr datert "
                    f"{invoice_date.isoformat()} fra {party.name} er allerede bokført"
                )

    # Also catch duplicates booked directly in cash-flow (same supplier + date + amount).
    if invoice_date is not None:
        matching_tx_rows = (
            await db.execute(
                select(Transaction, Party, Journal.journal_id)
                .join(Journal, Journal.id == Transaction.journal_id)
                .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
                .join(Party, Party.id == TransactionLine.party_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                    Transaction.reverses_transaction_pk.is_(None),
                    Transaction.transaction_date == invoice_date,
                    Party.company_id == company.id,
                    Party.party_type == PartyType.LEVERANDOR,
                )
                .distinct()
            )
        ).all()
        if matching_tx_rows:
            cand_pks = [tx.id for tx, _, _ in matching_tx_rows]
            rev_cand = set(
                await db.scalars(
                    select(Transaction.reverses_transaction_pk)
                    .join(Journal, Journal.id == Transaction.journal_id)
                    .where(
                        Journal.company_id == company.id,
                        Transaction.reverses_transaction_pk.in_(cand_pks),
                    )
                )
            )
            settlement_accounts = frozenset(
                {BANK_ACCOUNT, CASH_ACCOUNT, CREDIT_CARD_ACCOUNT, PAYABLES_ACCOUNT}
            )
            for tx, party, journal_code in matching_tx_rows:
                if tx.id in rev_cand or not _same_supplier(party):
                    continue
                tx_ref = (
                    f"{journal_code} {tx.transaction_id}" if journal_code else tx.transaction_id
                )
                if (
                    norm_num
                    and tx.source_document_id
                    and tx.source_document_id.strip().casefold() == norm_num
                ):
                    if is_en:
                        return (
                            f"Possible duplicate: voucher {tx_ref} with document "
                            f"number {tx.source_document_id} from {party.name} is already booked"
                        )
                    return (
                        f"Mulig duplikat: bilag {tx_ref} med dokumentnummer "
                        f"{tx.source_document_id} fra {party.name} er allerede bokført"
                    )
                tx_line_rows = (
                    await db.execute(
                        select(
                            Account.account_number,
                            TransactionLine.debit,
                            TransactionLine.credit,
                        )
                        .join(Account, Account.id == TransactionLine.account_id)
                        .where(TransactionLine.transaction_pk == tx.id)
                    )
                ).all()
                # Use the actual payment/payable settlement line (1920/1900/2385/2400
                # or sub-bank 192x) so reverse-charge VAT postings (Dr 2710 / Cr 2700)
                # do not inflate a 1 000 kr invoice into 1 250 kr.
                settlement_lines = [
                    (debit or ZERO, credit or ZERO)
                    for acct_no, debit, credit in tx_line_rows
                    if acct_no in settlement_accounts or acct_no.startswith("192")
                ]
                if settlement_lines:
                    tx_total = quantize_money(
                        abs(sum((credit - debit for debit, credit in settlement_lines), ZERO))
                    )
                else:
                    tx_total = quantize_money(
                        sum((debit or ZERO for _, debit, _ in tx_line_rows), ZERO)
                    )
                if tx_total == amount_nok:
                    if is_en:
                        return (
                            f"Possible duplicate: voucher {tx_ref} for "
                            f"{_kr(amount_nok)} NOK dated {invoice_date.isoformat()} from "
                            f"{party.name} is already booked"
                        )
                    return (
                        f"Mulig duplikat: bilag {tx_ref} på {_kr(amount_nok)} kr "
                        f"datert {invoice_date.isoformat()} fra {party.name} er allerede bokført"
                    )

    return None


async def _check_period_open_reason(db: AsyncSession, *, company: Company, on: date) -> str | None:
    is_en = current_language() == "en"
    fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == on.year,
        )
    )
    if fy is not None and fy.closed_at is not None:
        if is_en:
            return f"Financial year {on.year} is closed and locked for new postings"
        return f"Regnskapsåret {on.year} er avsluttet og stengt for nye føringer"
    try:
        await period_locks.require_period_open(db, company=company, on=on)
    except PeriodLockedError:
        if is_en:
            return (
                f"Period {on.year:04d}-{on.month:02d} is locked under Period lock and cannot "
                "be posted automatically"
            )
        return (
            f"Perioden {on.year:04d}-{on.month:02d} er låst under Periodelås og kan ikke "
            "bokføres automatisk"
        )
    return None


async def _load_valid_purchase_accounts_and_tax(
    db: AsyncSession, company: Company
) -> tuple[dict[str, Account], dict[str, TaxCode], set[int]]:
    accounts = list(
        await db.scalars(
            select(Account).where(Account.company_id == company.id, Account.is_active.is_(True))
        )
    )
    valid_accounts = {
        a.account_number: a
        for a in accounts
        if a.account_number not in kontoplan.LOCKED_ACCOUNTS
        and a.account_type in (AccountType.KOSTNAD, AccountType.EIENDEL, AccountType.GJELD)
    }
    tax_codes = list(
        await db.scalars(
            select(TaxCode)
            .where(TaxCode.company_id == company.id)
            .options(selectinload(TaxCode.rates))
        )
    )
    # Exclude output codes and 100 %-VAT-only import codes (14/15): the latter
    # post the entire gross amount to 2710 and must never be auto-posted.
    valid_tax_codes = {
        t.code: t
        for t in tax_codes
        if kind_of(t.standard_tax_code) is not CodeKind.UTGAAENDE
        and not ((seed := TAX_CODES_BY_CODE.get(t.standard_tax_code)) is not None and seed.vat_only)
    }
    active_dim_ids = set(
        await db.scalars(
            select(DimensionValue.id)
            .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
            .where(
                DimensionType.company_id == company.id,
                DimensionType.is_active.is_(True),
                DimensionValue.is_active.is_(True),
            )
        )
    )
    return valid_accounts, valid_tax_codes, active_dim_ids
