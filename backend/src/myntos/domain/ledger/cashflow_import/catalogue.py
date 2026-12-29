"""Company-scoped active catalogue loader shared by the template builder and importer."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import landbruk, vatstatus
from myntos.domain.ledger.cashflow import CashFlowType, types_for
from myntos.domain.ledger.chart import (
    ADVANCE_TAX_ACCOUNT,
    AGA_PAYABLE_ACCOUNT,
    CREDIT_CARD_ACCOUNT,
    DIVIDEND_PAYABLE_ACCOUNT,
    EMPLOYEE_GIFT_ACCOUNT,
    EXEMPT_SALES_ACCOUNT,
    GIFT_DEDUCTIBLE_ACCOUNT,
    GIFT_NONDEDUCTIBLE_ACCOUNT,
    LANDBRUK_ACCOUNTS,
    REPRESENTATION_DEDUCTIBLE_ACCOUNT,
    REPRESENTATION_NONDEDUCTIBLE_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
    STANDARD_TAX_CODES,
    TAX_PAYABLE_ACCOUNT,
    SeedTaxCode,
)
from myntos.domain.ledger.models import Account, AccountType, Company


async def _company_active_catalogue(
    db: AsyncSession,
    *,
    company: Company,
    on_date: date,
) -> tuple[
    bool,
    dict[str, Account | None],
    dict[str, AccountType],
    list[CashFlowType],
    list[SeedTaxCode],
]:
    """Load active accounts, categories, and allowed tax codes for one company.

    Mirrors ``GET /api/v1/companies/{company_id}/cashflow/types`` so the
    downloadable template and the bulk importer agree with the web form.
    """
    registered = vatstatus.registered_on(company, on_date)
    allowed = vatstatus.allowed_tax_codes_on(company, on_date)
    segments = landbruk.segments_for(company)

    all_accounts = list(await db.scalars(select(Account).where(Account.company_id == company.id)))
    known = {acct.account_number for acct in all_accounts}
    active_by_number: dict[str, Account | None] = {
        acct.account_number: acct for acct in all_accounts if acct.is_active
    }
    account_types: dict[str, AccountType] = {
        acct.account_number: acct.account_type for acct in all_accounts if acct.is_active
    }
    for auto_seeded_liability in (
        CREDIT_CARD_ACCOUNT,
        TAX_PAYABLE_ACCOUNT,
        ADVANCE_TAX_ACCOUNT,
        AGA_PAYABLE_ACCOUNT,
        DIVIDEND_PAYABLE_ACCOUNT,
        SALARY_PAYABLE_ACCOUNT,
    ):
        if auto_seeded_liability not in known:
            active_by_number[auto_seeded_liability] = None
            account_types[auto_seeded_liability] = AccountType.GJELD
    if EXEMPT_SALES_ACCOUNT not in known:
        active_by_number[EXEMPT_SALES_ACCOUNT] = None
        account_types[EXEMPT_SALES_ACCOUNT] = AccountType.INNTEKT
    for auto_seeded_cost in (
        EMPLOYEE_GIFT_ACCOUNT,
        REPRESENTATION_DEDUCTIBLE_ACCOUNT,
        REPRESENTATION_NONDEDUCTIBLE_ACCOUNT,
        GIFT_DEDUCTIBLE_ACCOUNT,
        GIFT_NONDEDUCTIBLE_ACCOUNT,
    ):
        if auto_seeded_cost not in known:
            active_by_number[auto_seeded_cost] = None
            account_types[auto_seeded_cost] = AccountType.KOSTNAD
    if landbruk.SEGMENT in segments:
        for seed in LANDBRUK_ACCOUNTS:
            if seed.number not in known:
                active_by_number[seed.number] = None
                account_types[seed.number] = seed.account_type

    active_types: list[CashFlowType] = []
    for entry in types_for(segments=segments, organisation_form=company.organisation_form):
        if entry.account_number not in active_by_number:
            continue
        if not registered and entry.code in vatstatus.REGISTERED_ONLY_TYPES:
            continue
        active_types.append(entry)

    allowed_seeds = [seed for seed in STANDARD_TAX_CODES if allowed is None or seed.code in allowed]
    return registered, active_by_number, account_types, active_types, allowed_seeds
