"""Top-level orchestrator assembling the 6-part period/year-end reconciliation report."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.avstemming import skatt_booking
from myntos.domain.avstemming.service.balances import (
    _cumulative_balances,
    _year_period_balances,
)
from myntos.domain.avstemming.service.bank import _check_bank
from myntos.domain.avstemming.service.payroll_tax import (
    _check_payroll,
    _check_tax,
    _payroll_gross_accounts,
)
from myntos.domain.avstemming.service.subledger_mva import _check_mva, _check_subledger
from myntos.domain.avstemming.service.types import (
    CheckStatus,
    ReconciliationReport,
    ReconciliationSummary,
    _cr_minus_dr,
    _dr_minus_cr,
    _resolve_cutoff,
)
from myntos.domain.ledger import statutory
from myntos.domain.ledger.chart import (
    AGA_PAYABLE_ACCOUNT,
    BANK_ACCOUNT,
    HOLIDAY_PAY_PAYABLE_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.models import Company, CompanyBankAccount, PartyType
from myntos.domain.ledger.posting import ORE, ZERO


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

    bank_account_rows = list(
        await db.scalars(
            select(CompanyBankAccount)
            .where(CompanyBankAccount.company_id == company.id)
            .order_by(CompanyBankAccount.is_primary.desc(), CompanyBankAccount.id.asc())
        )
    )
    extra_bank_gl = sorted(
        {
            row.effective_ledger_account
            for row in bank_account_rows
            if row.effective_ledger_account != BANK_ACCOUNT
        }
    )
    bank_gl_accounts = (BANK_ACCOUNT, *extra_bank_gl)

    cum = await _cumulative_balances(
        db,
        company,
        as_of=cutoff,
        account_numbers=(
            *bank_gl_accounts,
            WITHHOLDING_TAX_ACCOUNT,
            AGA_PAYABLE_ACCOUNT,
            HOLIDAY_PAY_PAYABLE_ACCOUNT,
        ),
    )
    vat_cum = await _cumulative_balances(
        db,
        company,
        as_of=cutoff,
        account_numbers=(
            OUTPUT_VAT_ACCOUNT,
            INPUT_VAT_ACCOUNT,
            "2711",
            VAT_SETTLEMENT_ACCOUNT,
        ),
        use_gl_posting_date=True,
    )
    gross_wage_accounts = await _payroll_gross_accounts(
        db, company, year=year, month_to=cutoff.month
    )
    ytd = await _year_period_balances(
        db,
        company,
        year=year,
        month_to=cutoff.month,
        account_numbers=gross_wage_accounts,
    )

    gl_bank_by_account: dict[str, Decimal] = {
        acc: _dr_minus_cr(cum, acc) for acc in bank_gl_accounts
    }
    gl_bank_total = sum(gl_bank_by_account.values(), start=ZERO).quantize(ORE)
    bal_2700 = _cr_minus_dr(vat_cum, OUTPUT_VAT_ACCOUNT)
    bal_2710 = _dr_minus_cr(vat_cum, INPUT_VAT_ACCOUNT)
    bal_2711 = _dr_minus_cr(vat_cum, "2711")
    bal_2740 = _cr_minus_dr(vat_cum, VAT_SETTLEMENT_ACCOUNT)
    gl_5000_ytd = sum((_dr_minus_cr(ytd, acc) for acc in gross_wage_accounts), start=ZERO).quantize(
        ORE
    )
    closing_2600 = _cr_minus_dr(cum, WITHHOLDING_TAX_ACCOUNT)
    closing_2770 = _cr_minus_dr(cum, AGA_PAYABLE_ACCOUNT)
    closing_2940 = _cr_minus_dr(cum, HOLIDAY_PAY_PAYABLE_ACCOUNT)

    bank_check, bank_details = await _check_bank(
        db,
        company,
        as_of=cutoff,
        today=now_date,
        gl_1920=gl_bank_total,
        include_psd2=include_psd2,
        gl_bank_by_account=gl_bank_by_account,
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
        today=now_date,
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
