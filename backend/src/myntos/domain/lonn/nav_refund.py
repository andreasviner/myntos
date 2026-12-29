"""NAV refund tracking for sykepenger, foreldrepenger, and pleiepenger (1579 / 5800 / 5820).

Under Norwegian law (folketrygdloven § 23-2), when an employer pays full salary
during sick leave or parental leave and claims reimbursement from NAV:
- The receivable is booked on ``1579 Krav på refusjon fra NAV`` against contra-salary
  ``5800 Refusjon av sykepenger`` (or ``5820 Refusjon av foreldrepenger og andre
  NAV-ytelser``), covering both wage refund and refunded feriepenger.
- The employer reduces employer national insurance (arbeidsgiveravgift, AGA) on
  the refunded amount: ``Dr 2770 Skyldig arbeidsgiveravgift`` / ``Cr 5400
  Arbeidsgiveravgift``.
- When NAV pays out the claim: ``Dr 1920 Bankinnskudd`` (or chosen bank account) /
  ``Cr 1579 Krav på refusjon fra NAV``.
- All vouchers land in journal ``LONN`` so A-melding A07 reconciliation against
  ``2770`` automatically reflects the AGA reduction, and every posting/reversal
  enforces financial-year openness and monthly period locks.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    AGA_EXPENSE_ACCOUNT,
    AGA_PAYABLE_ACCOUNT,
    BANK_ACCOUNT,
    NAV_PARENTAL_REFUND_ACCOUNT,
    NAV_REFUND_ACCRUAL_VOUCHER_TYPE,
    NAV_REFUND_PAYOUT_VOUCHER_TYPE,
    NAV_REFUND_RECEIVABLE_ACCOUNT,
    NAV_SICK_PAY_REFUND_ACCOUNT,
)
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.models import Account, Company, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import aga
from myntos.domain.lonn._decimals import MAX_PAYROLL_AMOUNT, check_payroll_decimal
from myntos.domain.lonn._guards import is_valid_pg_int32, reject_nul_required, reject_nul_text
from myntos.domain.lonn.errors import (
    EmployeeNotFoundError,
    InvalidPayrollDataError,
    NavRefundNotFoundError,
    NavRefundStateError,
)
from myntos.domain.lonn.models import (
    Employee,
    NavRefundClaim,
    NavRefundKind,
    NavRefundStatus,
    PayrollSettings,
)
from myntos.domain.lonn.service import ensure_payroll_journal as _ensure_payroll_journal

_VALID_KINDS = {k.value for k in NavRefundKind}
MIN_REVERSAL_REASON = 5
MAX_REVERSAL_REASON = 4000


@dataclass(frozen=True)
class NavRefundSummary:
    """Aggregate NAV refund metrics for the company (optionally filtered by year)."""

    outstanding_receivable: Decimal
    received_ytd: Decimal
    total_aga_reduction: Decimal


async def _ensure_accounts(
    db: AsyncSession, company: Company, numbers: set[str]
) -> dict[str, Account]:
    accounts: dict[str, Account] = {}
    for num in sorted(numbers):
        account = await kontoplan.ensure_seeded_account(db, company=company, number=num)
        if not account.is_active:
            raise InactiveAccountError(
                f"konto {num} er deaktivert. Aktiver den i kontoplanen før bokføring"
            )
        accounts[num] = account
    return accounts


async def _resolve_bank_account(db: AsyncSession, company: Company, code: str) -> Account:
    reject_nul_required(code)
    cleaned = code.strip() or BANK_ACCOUNT
    account = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == cleaned)
    )
    if account is None:
        raise InvalidPayrollDataError(f"finner ikke bankkonto {cleaned} i selskapets kontoplan")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen før bokføring"
        )
    if not kontoplan.counts_as_bank(account):
        raise InvalidPayrollDataError(
            f"konto {cleaned} er ikke en bank- eller kontantkonto. Bruk 1920, 1900 eller en "
            "konto merket som bankkonto i kontoplanen"
        )
    return account


async def get_nav_refund(db: AsyncSession, company: Company, claim_id: int) -> NavRefundClaim:
    """Load one NAV refund claim scoped strictly to ``company.id``, or raise 404."""
    if not is_valid_pg_int32(claim_id):
        raise NavRefundNotFoundError("finner ikke NAV-refusjonskravet")
    row = await db.scalar(
        select(NavRefundClaim)
        .options(selectinload(NavRefundClaim.employee))
        .where(NavRefundClaim.id == claim_id, NavRefundClaim.company_id == company.id)
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise NavRefundNotFoundError("finner ikke NAV-refusjonskravet")
    return row


async def list_nav_refunds(
    db: AsyncSession,
    company: Company,
    *,
    year: int | None = None,
) -> tuple[list[NavRefundClaim], NavRefundSummary]:
    """List NAV refund claims for ``company`` with outstanding, received, and AGA totals."""
    query = (
        select(NavRefundClaim)
        .options(selectinload(NavRefundClaim.employee))
        .where(NavRefundClaim.company_id == company.id)
        .order_by(NavRefundClaim.booked_date.desc(), NavRefundClaim.id.desc())
    )
    if year is not None:
        if isinstance(year, bool) or not 1 <= year <= 9999:
            return [], NavRefundSummary(ZERO, ZERO, ZERO)
        query = query.where(
            NavRefundClaim.booked_date >= date(year, 1, 1),
            NavRefundClaim.booked_date <= date(year, 12, 31),
        )
    claims = list(await db.scalars(query))

    outstanding = sum(
        (
            c.refund_amount + c.feriepenger_refund_amount
            for c in claims
            if c.status == NavRefundStatus.BOKFORT.value
        ),
        ZERO,
    )
    received = sum(
        (
            c.refund_amount + c.feriepenger_refund_amount
            for c in claims
            if c.status == NavRefundStatus.UTBETALT.value
        ),
        ZERO,
    )
    aga_reduction = sum(
        (
            c.aga_refund_amount
            for c in claims
            if c.status in (NavRefundStatus.BOKFORT.value, NavRefundStatus.UTBETALT.value)
        ),
        ZERO,
    )
    return claims, NavRefundSummary(
        outstanding_receivable=outstanding,
        received_ytd=received,
        total_aga_reduction=aga_reduction,
    )


async def create_nav_refund(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    kind: str,
    period_from: date,
    period_to: date,
    refund_amount: Decimal,
    feriepenger_refund_amount: Decimal = ZERO,
    aga_rate: Decimal | None = None,
    aga_refund_amount: Decimal | None = None,
    booked_date: date | None = None,
    reference: str | None = None,
    note: str | None = None,
    user_id: int | None = None,
) -> NavRefundClaim:
    """Register and book a NAV refund claim in journal ``LONN`` (1579 / 5800|5820 + 2770 / 5400)."""
    reject_nul_text(reference)
    reject_nul_text(note)
    if kind not in _VALID_KINDS:
        raise InvalidPayrollDataError(
            f"ugyldig ytelsestype «{kind}». Velg sykepenger, foreldrepenger eller pleiepenger"
        )
    if period_to < period_from:
        raise InvalidPayrollDataError("til-dato kan ikke være før fra-dato")

    clean_refund = ledger_service._check_gross(refund_amount)
    feriepenger_refund_amount = check_payroll_decimal(
        feriepenger_refund_amount, max_abs=MAX_PAYROLL_AMOUNT
    )
    if feriepenger_refund_amount < ZERO:
        raise InvalidPayrollDataError("feriepengerefusjon kan ikke være negativ")
    clean_fp_refund = quantize_money(feriepenger_refund_amount)

    if not is_valid_pg_int32(employee_id):
        raise EmployeeNotFoundError("finner ikke den ansatte")
    emp = await db.scalar(
        select(Employee).where(Employee.id == employee_id, Employee.company_id == company.id)
    )
    if emp is None:
        raise EmployeeNotFoundError("finner ikke den ansatte")

    posting_date = booked_date or period_to
    financial_year = await ledger_service.ensure_financial_year(
        db, company, posting_date.year, on=posting_date
    )

    settings_row = await db.scalar(
        select(PayrollSettings).where(PayrollSettings.company_id == company.id)
    )
    zone = settings_row.aga_zone if settings_row is not None else "1"
    rule = settings_row.aga_beregningsregel if settings_row is not None else "generelleNaeringer"
    if aga_rate is not None:
        aga_rate = check_payroll_decimal(
            aga_rate,
            error_message="AGA-sats må være mellom 0 og 0.30",
            max_abs=Decimal("1"),
        )
        effective_aga_rate = aga_rate.quantize(Decimal("0.0001"))
    else:
        effective_aga_rate = aga.aga_rate(
            zone, year=posting_date.year, beregningsregel=rule
        ).quantize(Decimal("0.0001"))
    if effective_aga_rate < ZERO or effective_aga_rate > Decimal("0.3000"):
        raise InvalidPayrollDataError("AGA-sats må være mellom 0 og 0.30")

    total_refund = clean_refund + clean_fp_refund
    if aga_refund_amount is not None:
        aga_refund_amount = check_payroll_decimal(aga_refund_amount, max_abs=MAX_PAYROLL_AMOUNT)
        if aga_refund_amount < ZERO:
            raise InvalidPayrollDataError("AGA-refusjon kan ikke være negativ")
        clean_aga_refund = quantize_money(aga_refund_amount)
    else:
        clean_aga_refund = quantize_money(total_refund * effective_aga_rate)

    credit_account_no = (
        NAV_SICK_PAY_REFUND_ACCOUNT
        if kind == NavRefundKind.SYKEPENGER.value
        else NAV_PARENTAL_REFUND_ACCOUNT
    )
    needed_accounts = {NAV_REFUND_RECEIVABLE_ACCOUNT, credit_account_no}
    if clean_aga_refund > ZERO:
        needed_accounts.update({AGA_PAYABLE_ACCOUNT, AGA_EXPENSE_ACCOUNT})
    accounts = await _ensure_accounts(db, company, needed_accounts)

    kind_labels = {
        NavRefundKind.SYKEPENGER.value: "sykepenger",
        NavRefundKind.FORELDREPENGER.value: "foreldrepenger",
        NavRefundKind.PLEIEPENGER.value: "pleiepenger",
    }
    kind_label = kind_labels[kind]
    period_str = f"{period_from.isoformat()} til {period_to.isoformat()}"
    desc = f"NAV-refusjon {kind_label} ({emp.full_name}, {period_str})"[:255]

    lines: list[TransactionLine] = [
        TransactionLine(
            record_id="1",
            account=accounts[NAV_REFUND_RECEIVABLE_ACCOUNT],
            description=desc,
            debit=total_refund,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=accounts[credit_account_no],
            description=desc,
            debit=ZERO,
            credit=total_refund,
        ),
    ]
    if clean_aga_refund > ZERO:
        aga_desc = f"Reduksjon arbeidsgiveravgift ved NAV-refusjon ({emp.full_name})"[:255]
        lines.append(
            TransactionLine(
                record_id="3",
                account=accounts[AGA_PAYABLE_ACCOUNT],
                description=aga_desc,
                debit=clean_aga_refund,
                credit=ZERO,
            )
        )
        lines.append(
            TransactionLine(
                record_id="4",
                account=accounts[AGA_EXPENSE_ACCOUNT],
                description=aga_desc,
                debit=ZERO,
                credit=clean_aga_refund,
            )
        )

    journal = await _ensure_payroll_journal(db, company)
    now = utc_now()
    clean_ref = (reference or "").strip()[:128] or None
    voucher = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=posting_date.month,
        transaction_date=posting_date,
        gl_posting_date=posting_date,
        description=desc,
        voucher_type=NAV_REFUND_ACCRUAL_VOUCHER_TYPE,
        source_document_id=clean_ref or f"NAV-{kind}-{posting_date.isoformat()}",
        created_by_user_id=user_id,
    )
    voucher.lines = lines
    posting.post(voucher, now=now)
    db.add(voucher)
    await db.flush()

    claim = NavRefundClaim(
        company_id=company.id,
        employee_id=emp.id,
        kind=kind,
        period_from=period_from,
        period_to=period_to,
        booked_date=posting_date,
        refund_amount=clean_refund,
        feriepenger_refund_amount=clean_fp_refund,
        aga_rate=effective_aga_rate,
        aga_refund_amount=clean_aga_refund,
        status=NavRefundStatus.BOKFORT.value,
        accrual_voucher_id=voucher.id,
        reference=clean_ref,
        note=(note or "").strip()[:500] or None,
        created_by_user_id=user_id,
        created_at=now,
    )
    db.add(claim)
    await db.flush()
    return await get_nav_refund(db, company, claim.id)


async def mark_nav_refund_paid(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    paid_date: date,
    payment_account_code: str = BANK_ACCOUNT,
    user_id: int | None = None,
) -> NavRefundClaim:
    """Book received NAV payout: Dr 1920 (or bank account) / Cr 1579."""
    if not is_valid_pg_int32(claim_id):
        raise NavRefundNotFoundError("finner ikke NAV-refusjonskravet")
    # Lock the NavRefundClaim row before checking status/payout so two simultaneous
    # payout requests cannot both pass the status check and double-book Dr 1920 / Cr 1579.
    locked = await db.scalar(
        select(NavRefundClaim.id)
        .where(NavRefundClaim.id == claim_id, NavRefundClaim.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise NavRefundNotFoundError("finner ikke NAV-refusjonskravet")
    claim = await get_nav_refund(db, company, claim_id)
    if claim.status != NavRefundStatus.BOKFORT.value or claim.payout_voucher_id is not None:
        raise NavRefundStateError(
            "bare bokførte NAV-refusjonskrav som ikke er utbetalt eller reversert kan registreres "
            "som utbetalt"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, paid_date.year, on=paid_date
    )
    bank_account = await _resolve_bank_account(db, company, payment_account_code)
    accounts = await _ensure_accounts(db, company, {NAV_REFUND_RECEIVABLE_ACCOUNT})
    total_refund = claim.refund_amount + claim.feriepenger_refund_amount

    desc = f"Mottatt NAV-refusjon ({claim.employee.full_name}, krav #{claim.id})"[:255]
    journal = await _ensure_payroll_journal(db, company)
    now = utc_now()
    voucher = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=paid_date.month,
        transaction_date=paid_date,
        gl_posting_date=paid_date,
        description=desc,
        voucher_type=NAV_REFUND_PAYOUT_VOUCHER_TYPE,
        source_document_id=claim.reference or f"NAV-UTB-{claim.id}",
        created_by_user_id=user_id,
    )
    voucher.lines = [
        TransactionLine(
            record_id="1",
            account=bank_account,
            description=desc,
            debit=total_refund,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=accounts[NAV_REFUND_RECEIVABLE_ACCOUNT],
            description=desc,
            debit=ZERO,
            credit=total_refund,
        ),
    ]
    posting.post(voucher, now=now)
    db.add(voucher)
    await db.flush()

    claim.status = NavRefundStatus.UTBETALT.value
    claim.paid_date = paid_date
    claim.payout_voucher_id = voucher.id
    await db.flush()
    return await get_nav_refund(db, company, claim.id)


async def reverse_nav_refund(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    reason: str,
    user_id: int | None = None,
) -> NavRefundClaim:
    """Reverse accrual (and payout, if received) vouchers for a NAV refund claim."""
    reject_nul_required(reason)
    cleaned_reason = reason.strip()
    if len(cleaned_reason) < MIN_REVERSAL_REASON:
        raise InvalidPayrollDataError(
            f"reversering av NAV-refusjon krever en begrunnelse på minst {MIN_REVERSAL_REASON} tegn"
        )
    if len(cleaned_reason) > MAX_REVERSAL_REASON:
        raise InvalidPayrollDataError(f"begrunnelsen kan være høyst {MAX_REVERSAL_REASON} tegn")

    if not is_valid_pg_int32(claim_id):
        raise NavRefundNotFoundError("finner ikke NAV-refusjonskravet")
    # Lock the NavRefundClaim row before checking reversal state so concurrent
    # reversals cannot double-book counter-vouchers.
    locked = await db.scalar(
        select(NavRefundClaim.id)
        .where(NavRefundClaim.id == claim_id, NavRefundClaim.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise NavRefundNotFoundError("finner ikke NAV-refusjonskravet")
    claim = await get_nav_refund(db, company, claim_id)
    if claim.status not in (NavRefundStatus.BOKFORT.value, NavRefundStatus.UTBETALT.value):
        raise NavRefundStateError("bare bokførte eller utbetalte NAV-refusjoner kan reverseres")
    if claim.accrual_voucher_id is None or claim.reversed_by_voucher_id is not None:
        raise NavRefundStateError("NAV-refusjonskravet har ingen u-reverserte bilag å reversere")

    targets: list[tuple[str, Transaction]] = []
    if claim.payout_voucher_id is not None and claim.payout_reversal_voucher_id is None:
        payout_tx = await ledger_service.get_voucher(
            db, company=company, voucher_pk=claim.payout_voucher_id
        )
        targets.append(("payout", payout_tx))
    accrual_tx = await ledger_service.get_voucher(
        db, company=company, voucher_pk=claim.accrual_voucher_id
    )
    targets.append(("accrual", accrual_tx))

    # Lock any linked AbsenceRecord rows in ascending id order BEFORE acquiring
    # FinancialYear / Journal(LONN) so reverse_nav_refund never inverts the
    # AbsenceRecord -> Journal(LONN) lock order used by create_nav_refund_from_absence.
    from myntos.domain.fravaer.models import AbsenceRecord

    linked_absences = list(
        await db.scalars(
            select(AbsenceRecord)
            .where(
                AbsenceRecord.company_id == company.id,
                AbsenceRecord.nav_refund_claim_id == claim.id,
            )
            .order_by(AbsenceRecord.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )

    # Validate every target period in canonical ascending year order before posting
    # any reversal so a locked month never leaves a half-reversed NAV claim.
    for _, orig in sorted(
        targets, key=lambda pair: (pair[1].financial_year, pair[1].gl_posting_date)
    ):
        await ledger_service.ensure_financial_year(
            db, company, orig.financial_year, on=orig.gl_posting_date
        )

    now = utc_now()
    for role, orig in targets:
        reversal = posting.build_reversal(
            orig,
            transaction_id=await ledger_service._next_voucher_number(
                db, orig.journal_id, orig.financial_year
            ),
            gl_posting_date=orig.gl_posting_date,
            period=orig.period,
            financial_year=orig.financial_year,
            description=f"Reversering av NAV-refusjon #{claim.id} ({orig.transaction_id})",
        )
        reversal.reverses_transaction_pk = orig.id
        reversal.created_by_user_id = user_id
        posting.post(reversal, now=now)
        db.add(reversal)
        await db.flush()
        db.add(
            VoucherExplanation(
                company_id=company.id,
                transaction_pk=reversal.id,
                text=cleaned_reason,
            )
        )
        if role == "payout":
            claim.payout_reversal_voucher_id = reversal.id
        else:
            claim.reversed_by_voucher_id = reversal.id

    claim.status = NavRefundStatus.REVERSERT.value
    # Unlink any absence records that pointed to this reversed claim so the
    # absence can be cancelled or linked to a replacement NAV refund claim.
    for absence in linked_absences:
        absence.nav_refund_claim_id = None
    await db.flush()
    return await get_nav_refund(db, company, claim.id)
