"""Payslip PDF rendering and archived payslip retrieval for posted payroll runs."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.i18n import Language, pick_language
from myntos.db.session import release_db_before_io
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company, Transaction
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import payslip_pdf
from myntos.domain.lonn._guards import is_valid_pg_int32
from myntos.domain.lonn.errors import PayrollRunStateError, PayslipNotFoundError
from myntos.domain.lonn.models import PayrollRun, PayrollRunLine, PayrollRunStatus
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

from ._common import company_address_line as _company_address
from ._common import logger
from ._holiday_pay import compute_holiday_pay_state
from .drafts import get_payroll_run
from .preview import _ytd_totals_for_year


def _to_payslip_variable_lines(
    line: PayrollRunLine,
) -> tuple[payslip_pdf.PayslipVariableLine, ...]:
    return tuple(
        payslip_pdf.PayslipVariableLine(
            kind=vl.kind,
            description=vl.description,
            hours=vl.hours,
            rate=vl.rate,
            amount=vl.amount,
            is_net_deduction=vl.is_net_deduction,
            taxable=vl.taxable,
            feriepenger_eligible=vl.feriepenger_eligible,
            aga_liable=vl.aga_liable,
        )
        for vl in line.variable_lines
    )


def _to_payslip_benefit_lines(
    line: PayrollRunLine,
) -> tuple[payslip_pdf.PayslipBenefitLine, ...]:
    return tuple(
        payslip_pdf.PayslipBenefitLine(
            benefit_kind=bl.benefit_kind,
            description=bl.description,
            taxable_value=bl.taxable_value,
        )
        for bl in line.benefit_lines
    )


def _to_payslip_deduction_lines(
    line: PayrollRunLine,
) -> tuple[payslip_pdf.PayslipDeductionLine, ...]:
    return tuple(
        payslip_pdf.PayslipDeductionLine(
            deduction_kind=dl.deduction_kind,
            creditor_name=dl.creditor_name,
            amount=dl.amount,
        )
        for dl in line.deduction_lines
    )


def render_line_payslip_pdf(
    *,
    company: Company,
    company_address: str | None,
    run: PayrollRun,
    line: PayrollRunLine,
    voucher_number: str | None,
    emp_ytd: Mapping[str, Decimal],
    taxable_holiday_pay: Decimal,
    language: Language = "nb",
) -> bytes:
    """Render one employee's payslip PDF from a posted payroll run line."""
    return payslip_pdf.render_payslip_pdf(
        payslip_pdf.PayslipData(
            company_name=company.name,
            company_orgnr=company.orgnr,
            company_address=company_address,
            employee_name=line.employee_name,
            employee_number=line.employee.employee_number if line.employee else None,
            employee_bank_account=line.employee.bank_account if line.employee else None,
            fte_percent=line.employment.fte_percent if line.employment else None,
            period=run.period,
            payday=run.payday,
            voucher_number=voucher_number,
            is_june_settlement=run.is_june_settlement,
            halv_skatt=run.halv_skatt,
            skattekort_type=line.skattekort_type,
            skattekort_tabell=line.skattekort_tabell,
            skattekort_prosent=line.skattekort_prosent,
            base_salary=line.base_salary,
            bonus=line.bonus,
            other_taxable=line.other_taxable,
            vacation_deduction=line.vacation_deduction,
            holiday_pay_payout=line.holiday_pay_payout,
            taxable_holiday_pay=taxable_holiday_pay,
            gross_salary=line.gross_salary,
            forskuddstrekk=line.forskuddstrekk,
            extra_forskuddstrekk=line.extra_forskuddstrekk,
            net_pay=line.net_pay,
            feriepenger_basis=line.feriepenger_basis,
            feriepenger_rate=line.feriepenger_rate,
            feriepenger_accrued=line.feriepenger_accrued,
            otp_amount=line.otp_amount,
            ytd_gross=emp_ytd.get("gross", line.gross_salary),
            ytd_forskuddstrekk=emp_ytd.get("forskuddstrekk", line.forskuddstrekk),
            ytd_feriepenger_basis=emp_ytd.get("feriepenger_basis", line.feriepenger_basis),
            ytd_feriepenger_accrued=emp_ytd.get("feriepenger_accrued", line.feriepenger_accrued),
            variable_lines=_to_payslip_variable_lines(line),
            travel_tax_free=line.travel_tax_free,
            travel_taxable=line.travel_taxable,
            net_deduction=line.net_deduction,
            taxable_benefits=line.taxable_benefits,
            garnishment_deduction=line.garnishment_deduction,
            benefit_lines=_to_payslip_benefit_lines(line),
            deduction_lines=_to_payslip_deduction_lines(line),
        ),
        language=language,
    )


async def get_payslip_pdf(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    payroll_run_id: int,
    payroll_line_id: int,
    language: str | None = None,
) -> tuple[bytes, str]:
    """Return ``(pdf_bytes, filename)`` for one employee's payslip in a posted run."""
    lang = pick_language(language)
    run = await get_payroll_run(db, company, payroll_run_id)
    if not is_valid_pg_int32(payroll_line_id):
        raise PayslipNotFoundError("finner ikke lønnsslippen")
    line = next((ln for ln in run.lines if ln.id == payroll_line_id), None)
    if line is None:
        raise PayslipNotFoundError("finner ikke lønnsslippen")
    if run.status == PayrollRunStatus.UTKAST.value:
        raise PayrollRunStateError("lønnsslippen genereres når lønnskjøringen er bokført")

    prefix = "payslip" if lang == "en" else "lonnsslipp"
    filename = f"{prefix}-{run.period}-{line.employee_id}.pdf"
    if lang != "en" and line.payslip_storage_key:
        stored_key = line.payslip_storage_key
        line_id = line.id
        company_id = company.id
        await release_db_before_io(db)
        try:
            return await storage.load(stored_key), filename
        except ObjectNotFoundError:
            logger.exception(
                "Missing archived payslip PDF for company %s line %s; regenerating",
                company_id,
                line_id,
            )
            fresh_company = await db.scalar(
                select(Company)
                .where(Company.id == company_id, Company.closed_at.is_(None))
                .execution_options(populate_existing=True)
            )
            if fresh_company is None:
                raise CompanyNotFoundError("finner ikke selskapet") from None
            company = fresh_company
            run = await get_payroll_run(db, company, payroll_run_id)
            line = next((ln for ln in run.lines if ln.id == payroll_line_id), None)
            if line is None:
                raise PayslipNotFoundError("finner ikke lønnsslippen") from None

    # Fallback: regenerate deterministically with YTD through run.month (never prints fnr).
    ytd_map, _ = await _ytd_totals_for_year(db, company, run.year, max_month=run.month)
    emp_ytd = ytd_map.get(line.employee_id, {})
    line_taxable_hp = ZERO
    if line.holiday_pay_payout > ZERO:
        if (
            line.holiday_pay_prior_year_part is not None
            or line.holiday_pay_same_year_part is not None
        ):
            line_taxable_hp = quantize_money(line.holiday_pay_same_year_part or ZERO)
        else:
            hp_state = await compute_holiday_pay_state(db, company, up_to_year=run.year)
            line_taxable_hp = hp_state.per_run_line_split.get(
                (run.id, line.employee_id), (ZERO, ZERO)
            )[1]
    voucher_no: str | None = None
    if run.transaction_pk is not None:
        voucher_no = await db.scalar(
            select(Transaction.transaction_id).where(Transaction.id == run.transaction_pk)
        )
    pdf_bytes = render_line_payslip_pdf(
        company=company,
        company_address=_company_address(company),
        run=run,
        line=line,
        voucher_number=voucher_no,
        emp_ytd=emp_ytd,
        taxable_holiday_pay=line_taxable_hp,
        language=lang,
    )
    return pdf_bytes, filename
