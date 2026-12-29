"""Pre-fetch FX rates and pre-lock batch targets for expense spreadsheet imports.

Split out of :mod:`myntos.domain.skatt_ekstra.regneark_import.expenses` to keep
both modules focused and within the Rule 11 modularity limit.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.db.session import release_db_before_io
from myntos.domain.faktura.errors import ExchangeRateUnavailableError
from myntos.domain.faktura.models import SUPPORTED_CURRENCIES
from myntos.domain.faktura.service.validation import lookup_exchange_rate
from myntos.domain.ledger.chart import CASH_JOURNAL_ID, PURCHASE_JOURNAL_ID
from myntos.domain.ledger.models import Account, Company, FinancialYear, Journal, Party
from myntos.domain.skatt_ekstra._common import PostIoCompanyVerifier, reload_open_company
from myntos.domain.skatt_ekstra.migrering import _clean_orgnr_input
from myntos.domain.skatt_ekstra.regneark_import.common import (
    _name_key,
    _normalize_row,
    _pick,
)
from myntos.domain.skatt_ekstra.regneark_import.expense_rules import _parse_expense_status
from myntos.saft.formats.common import parse_date

_DATE_COLS = (
    "dato",
    "fakturadato",
    "bilagsdato",
    "utgiftsdato",
    "kjopsdato",
    "date",
    "expense_date",
    "invoice_date",
    "bill_date",
    "transaksjonsdato",
)
_ORGNR_COLS = (
    "orgnr",
    "org_nr",
    "organisasjonsnummer",
    "organisasjonsnr",
    "leverandor_orgnr",
    "supplier_orgnr",
)
_SUPPLIER_COLS = (
    "leverandor",
    "leverandornavn",
    "supplier",
    "supplier_name",
    "vendor",
    "vendor_name",
    "motpart",
    "butikk",
    "merchant",
    "selger",
    "navn",
)


async def prefetch_fx_and_prelock_expense_targets(
    db: AsyncSession,
    *,
    company: Company,
    rows: Sequence[dict[str, str]],
    default_status: Literal["betalt", "ubetalt"],
    existing_suppliers: Sequence[Party],
    supp_by_orgnr: dict[str, Party],
    supp_by_name: dict[str, Party],
    company_accounts: dict[str, Account] | None = None,
    post_io_verify: PostIoCompanyVerifier | None = None,
) -> tuple[dict[tuple[str, date], tuple[Decimal, date]], dict[tuple[str, date], str]]:
    """Pre-fetch FX rates outside DB tx, then pre-lock Party & FinancialYear in canonical order.

    Acquiring matched supplier ``Party`` rows in ``ORDER BY id ASC FOR UPDATE``
    and existing ``FinancialYear`` rows in ``ORDER BY year ASC FOR SHARE`` before
    the per-row savepoint loop prevents PostgreSQL AB-BA deadlocks against
    concurrent single bookings locking ``Party -> FinancialYear -> Journal(KJOP)``.
    """
    needed_fx: set[tuple[str, date]] = set()
    batch_years: set[int] = set()
    batch_orgnrs: set[str] = set()
    batch_names: set[str] = set()

    for raw_row in rows:
        norm = _normalize_row(raw_row)
        raw_dt = _pick(norm, *_DATE_COLS)
        dt = parse_date(raw_dt) if raw_dt else None
        if dt is not None:
            batch_years.add(dt.year)
        curr = (_pick(norm, "valuta", "currency", "currency_code") or "NOK").strip().upper()
        if curr != "NOK" and curr in SUPPORTED_CURRENCIES and dt is not None:
            raw_st = _pick(norm, "status", "betalt", "paid", "betalingsstatus")
            if _parse_expense_status(raw_st, default_status) == "ubetalt":
                needed_fx.add((curr, dt))
        raw_org = _pick(norm, *_ORGNR_COLS)
        if raw_org:
            digits = _clean_orgnr_input(raw_org)
            if digits:
                batch_orgnrs.add(digits)
        supp_nm = _pick(norm, *_SUPPLIER_COLS)
        if supp_nm:
            batch_names.add(_name_key(supp_nm))

    prefetched_fx_by_key: dict[tuple[str, date], tuple[Decimal, date]] = {}
    prefetched_fx_err_by_key: dict[tuple[str, date], str] = {}
    if needed_fx:
        company_id = company.id
        await release_db_before_io(db)
        for fx_ccy, fx_dt in sorted(needed_fx):
            try:
                quoted = await lookup_exchange_rate(fx_ccy, on=fx_dt)
                prefetched_fx_by_key[(fx_ccy, fx_dt)] = (
                    quoted.kroner_per_unit.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP),
                    quoted.quoted_on,
                )
            except ExchangeRateUnavailableError as fx_err:
                prefetched_fx_err_by_key[(fx_ccy, fx_dt)] = str(fx_err)
        # Re-lock User -> Company FOR NO KEY UPDATE post-I/O and verify live
        # auth + open company before acquiring Party/FinancialYear/Journal locks.
        company = await reload_open_company(
            db, company_id=company_id, lock=True, post_io_verify=post_io_verify
        )
        if company_accounts is not None:
            company_accounts.clear()
            for acct in await db.scalars(
                select(Account)
                .where(Account.company_id == company.id)
                .execution_options(populate_existing=True)
            ):
                company_accounts[acct.account_number] = acct

    matched_party_ids = sorted(
        {
            p.id
            for p in existing_suppliers
            if (p.orgnr and p.orgnr in batch_orgnrs) or _name_key(p.name) in batch_names
        }
    )
    if matched_party_ids:
        locked_parties = list(
            await db.scalars(
                select(Party)
                .where(Party.company_id == company.id, Party.id.in_(matched_party_ids))
                .order_by(Party.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        for p in locked_parties:
            if p.orgnr:
                supp_by_orgnr[p.orgnr] = p
            supp_by_name[_name_key(p.name)] = p

    if batch_years:
        await db.scalars(
            select(FinancialYear)
            .where(
                FinancialYear.company_id == company.id,
                FinancialYear.year.in_(sorted(batch_years)),
            )
            .order_by(FinancialYear.year.asc())
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )

    # Canonical lock order: pre-lock existing B (cash/paid) and KJOP (unpaid
    # supplier bill) journals in ascending ``id`` order so concurrent mixed
    # paid/unpaid imports cannot deadlock AB-BA on ``Journal(B) <-> Journal(KJOP)``.
    await db.scalars(
        select(Journal)
        .where(
            Journal.company_id == company.id,
            Journal.journal_id.in_((CASH_JOURNAL_ID, PURCHASE_JOURNAL_ID)),
        )
        .order_by(Journal.id.asc())
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    return prefetched_fx_by_key, prefetched_fx_err_by_key
