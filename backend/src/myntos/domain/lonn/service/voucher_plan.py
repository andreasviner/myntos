"""Travel claim linking, variable line validation, and NS 4102 payroll voucher planning."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger import posting, vatstatus
from myntos.domain.ledger.chart import (
    AGA_EXPENSE_ACCOUNT,
    AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
    AGA_HOLIDAY_PAY_EXPENSE_ACCOUNT,
    AGA_PAYABLE_ACCOUNT,
    EMPLOYEE_PAYABLES_ACCOUNT,
    HOLIDAY_PAY_EXPENSE_ACCOUNT,
    HOLIDAY_PAY_PAYABLE_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OTP_EXPENSE_ACCOUNT,
    OTP_PAYABLE_ACCOUNT,
    SALARY_EXPENSE_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.models import Company, TaxCode
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ZERO, quantize_money
from myntos.domain.lonn import benefits
from myntos.domain.lonn._guards import is_valid_pg_int32, reject_nul_required, reject_nul_text
from myntos.domain.lonn.errors import (
    EmployeeNotFoundError,
    InvalidPayrollDataError,
    PayCodeNotFoundError,
    PayrollRunConflictError,
)
from myntos.domain.lonn.models import (
    CustomPayCode,
    Employee,
    PayCodeCategory,
    PayrollRun,
    PayrollRunStatus,
    PayrollVariableKind,
)
from myntos.domain.reise.errors import TravelClaimNotFoundError
from myntos.domain.reise.models import ClaimStatus, ClaimType, ItemKind, TravelClaim

from ._common import (
    _NO_VAT_CODE,
    _VALID_VARIABLE_KINDS,
    _VARIABLE_DEFAULT_LABELS,
    _VARIABLE_KIND_DEFAULTS,
    ComputedRunLine,
    ComputedVariableLine,
    LinkedTravelClaimInfo,
    PlannedVoucherLine,
    ReadyTravelClaim,
    VariableLineInput,
    _validate_gl_account_code,
)
from .employees import list_employees


def _match_claim_to_employee(claim: TravelClaim, employees: Sequence[Employee]) -> Employee | None:
    """Resolve the active employee owning ``claim`` by explicit link or unique full-name match."""
    if claim.employee_id is not None:
        return next((emp for emp in employees if emp.id == claim.employee_id), None)
    needle = claim.claimant_name.strip().casefold()
    if not needle:
        return None
    matches = [emp for emp in employees if emp.full_name.strip().casefold() == needle]
    return matches[0] if len(matches) == 1 else None


def _linked_claim_info(claim: TravelClaim) -> LinkedTravelClaimInfo:
    return LinkedTravelClaimInfo(
        id=claim.id,
        claim_number=claim.claim_number,
        claim_type=claim.claim_type,
        status=claim.status,
        employee_id=claim.employee_id,
        claimant_name=claim.claimant_name,
        title=claim.title,
        total_amount=claim.total_amount,
        tax_free_amount=claim.tax_free_amount,
        taxable_amount=claim.taxable_amount,
        is_booked=claim.transaction_pk is not None,
    )


async def list_ready_travel_claims(db: AsyncSession, company: Company) -> list[ReadyTravelClaim]:
    """List approved/booked unpaid AS travel claims ready to pull into a payroll run."""
    claims = list(
        await db.scalars(
            select(TravelClaim)
            .options(selectinload(TravelClaim.items))
            .where(
                TravelClaim.company_id == company.id,
                TravelClaim.claim_type.in_((ClaimType.REISEREGNING.value, ClaimType.UTLEGG.value)),
                TravelClaim.status.in_((ClaimStatus.GODKJENT.value, ClaimStatus.BOKFORT.value)),
                TravelClaim.payout_transaction_pk.is_(None),
                TravelClaim.payroll_run_id.is_(None),
            )
            .order_by(TravelClaim.claim_number.asc(), TravelClaim.id.asc())
        )
    )
    if not claims:
        return []
    employees = await list_employees(db, company, include_inactive=False)
    result: list[ReadyTravelClaim] = []
    for claim in claims:
        matched = _match_claim_to_employee(claim, employees)
        km_total = sum(
            (it.km or ZERO for it in claim.items if it.item_kind == ItemKind.KJORING.value), ZERO
        )
        taxable_km = sum(
            (it.taxable_amount for it in claim.items if it.item_kind == ItemKind.KJORING.value),
            ZERO,
        )
        taxable_diett = sum(
            (it.taxable_amount for it in claim.items if it.item_kind == ItemKind.DIETT.value),
            ZERO,
        )
        result.append(
            ReadyTravelClaim(
                id=claim.id,
                claim_number=claim.claim_number,
                claim_type=claim.claim_type,
                status=claim.status,
                employee_id=claim.employee_id,
                matched_employee_id=matched.id if matched is not None else None,
                matched_employee_name=matched.full_name if matched is not None else None,
                claimant_name=claim.claimant_name,
                title=claim.title,
                total_amount=claim.total_amount,
                tax_free_amount=claim.tax_free_amount,
                taxable_amount=claim.taxable_amount,
                km_total=km_total,
                taxable_km_excess=taxable_km,
                taxable_diett_excess=taxable_diett,
                is_booked=claim.transaction_pk is not None,
            )
        )
    return result


async def travel_claims_by_run(
    db: AsyncSession, company: Company, run_ids: Sequence[int]
) -> dict[int, list[LinkedTravelClaimInfo]]:
    """Load travel claims linked to one or more payroll runs for API serialization."""
    ids = sorted({rid for rid in run_ids if is_valid_pg_int32(rid)})
    if not ids:
        return {}
    rows = list(
        await db.scalars(
            select(TravelClaim)
            .where(
                TravelClaim.company_id == company.id,
                TravelClaim.payroll_run_id.in_(ids),
            )
            .order_by(TravelClaim.claim_number.asc(), TravelClaim.id.asc())
        )
    )
    by_run: dict[int, list[LinkedTravelClaimInfo]] = {}
    for claim in rows:
        if claim.payroll_run_id is not None:
            by_run.setdefault(claim.payroll_run_id, []).append(_linked_claim_info(claim))
    return by_run


def _validate_variable_lines(
    variable_lines: Sequence[VariableLineInput],
    emp_by_id: dict[int, Employee],
    *,
    pay_codes_by_id: dict[int, CustomPayCode] | None = None,
) -> dict[int, list[ComputedVariableLine]]:
    """Validate hourly/variable/honorarium wage lines and group them by ``employee_id``."""
    pc_map = pay_codes_by_id or {}
    grouped: dict[int, list[ComputedVariableLine]] = {}
    for item in variable_lines:
        if item.employee_id not in emp_by_id:
            raise EmployeeNotFoundError(
                f"finner ikke aktiv ansatt med id {item.employee_id} i dette selskapet"
            )
        reject_nul_required(item.description)
        reject_nul_text(item.amelding_beskrivelse)
        pay_code: CustomPayCode | None = None
        if item.pay_code_id is not None:
            pay_code = pc_map.get(item.pay_code_id)
            if pay_code is None:
                raise PayCodeNotFoundError("finner ikke lønnsarten i dette selskapet")
            if not pay_code.active:
                raise InvalidPayrollDataError(f"lønnsart «{pay_code.code}» er deaktivert")

        raw_kind = item.kind.strip()
        if not raw_kind and pay_code is not None:
            raw_kind = (
                PayrollVariableKind.TILLEGG.value
                if pay_code.category == PayCodeCategory.LONN.value
                else pay_code.category
            )
        kind = raw_kind
        if kind not in _VALID_VARIABLE_KINDS:
            raise InvalidPayrollDataError(
                f"ugyldig variabel lønnstype «{item.kind}». Velg timelonn, overtid, bonus, "
                "provisjon, tillegg, trekk, styrehonorar, frilanser eller kaar."
            )
        if item.is_net_deduction and kind != PayrollVariableKind.TREKK.value:
            raise InvalidPayrollDataError("trekk i nettolønn kan bare brukes når type er «trekk»")
        if item.is_net_deduction and item.feriepenger_eligible is True:
            raise InvalidPayrollDataError("trekk i nettolønn kan ikke inngå i feriepengegrunnlaget")

        clean_hours: Decimal | None = None
        clean_rate: Decimal | None = None
        max_hours = Decimal("9999999.99")
        max_money = Decimal("999999999999.99")
        if item.hours is not None and (
            not item.hours.is_finite()
            or abs(item.hours.adjusted()) > MAX_DECIMAL_EXPONENT
            or abs(item.hours) > max_hours
        ):
            raise InvalidPayrollDataError(
                "antall timer på variabel lønnslinje er utenfor gyldig område"
            )
        if item.rate is not None and (
            not item.rate.is_finite()
            or abs(item.rate.adjusted()) > MAX_DECIMAL_EXPONENT
            or abs(item.rate) > max_money
        ):
            raise InvalidPayrollDataError("sats på variabel lønnslinje er utenfor gyldig område")
        if item.amount is not None and (
            not item.amount.is_finite()
            or abs(item.amount.adjusted()) > MAX_DECIMAL_EXPONENT
            or abs(item.amount) > max_money
        ):
            raise InvalidPayrollDataError("beløp på variabel lønnslinje er utenfor gyldig område")
        if kind in (PayrollVariableKind.TIMELONN.value, PayrollVariableKind.OVERTID.value):
            if item.hours is None or item.hours <= ZERO or item.rate is None or item.rate <= ZERO:
                raise InvalidPayrollDataError(
                    "timelønn og overtid krever både antall timer og timesats større enn 0"
                )
            clean_hours = item.hours.quantize(Decimal("0.01"))
            clean_rate = quantize_money(item.rate)
            if clean_hours <= ZERO or clean_rate <= ZERO:
                raise InvalidPayrollDataError(
                    "timelønn og overtid krever både antall timer og timesats større enn 0"
                )
            raw_prod = clean_hours * clean_rate
            if not raw_prod.is_finite() or abs(raw_prod) > max_money:
                raise InvalidPayrollDataError(
                    "beløp på variabel lønnslinje er utenfor gyldig område"
                )
            computed_amount = quantize_money(raw_prod)
            if item.amount is not None and quantize_money(item.amount) != computed_amount:
                raise InvalidPayrollDataError(
                    f"beløp ({quantize_money(item.amount):.2f} kr) stemmer ikke med timer * "
                    f"timesats ({computed_amount:.2f} kr)"
                )
        elif item.hours is not None or item.rate is not None:
            if item.hours is None or item.hours <= ZERO or item.rate is None or item.rate <= ZERO:
                raise InvalidPayrollDataError(
                    "når timer eller sats oppgis, må både antall timer og timesats "
                    "være større enn 0"
                )
            clean_hours = item.hours.quantize(Decimal("0.01"))
            clean_rate = quantize_money(item.rate)
            if clean_hours <= ZERO or clean_rate <= ZERO:
                raise InvalidPayrollDataError(
                    "når timer eller sats oppgis, må både antall timer og timesats "
                    "være større enn 0"
                )
            raw_prod = clean_hours * clean_rate
            if not raw_prod.is_finite() or abs(raw_prod) > max_money:
                raise InvalidPayrollDataError(
                    "beløp på variabel lønnslinje er utenfor gyldig område"
                )
            computed_amount = quantize_money(raw_prod)
            if item.amount is not None and quantize_money(item.amount) != computed_amount:
                raise InvalidPayrollDataError(
                    f"beløp ({quantize_money(item.amount):.2f} kr) stemmer ikke med timer * "
                    f"timesats ({computed_amount:.2f} kr)"
                )
        else:
            if item.amount is None or item.amount <= ZERO:
                raise InvalidPayrollDataError("beløp på variabel lønnslinje må være over 0 kr")
            computed_amount = quantize_money(item.amount)

        if computed_amount <= ZERO:
            raise InvalidPayrollDataError("beløp på variabel lønnslinje må være over 0 kr")

        kind_gl, kind_fp, kind_aga, kind_taxable, kind_am = _VARIABLE_KIND_DEFAULTS.get(
            kind, (None, True, True, True, None)
        )
        default_desc = pay_code.name if pay_code is not None else _VARIABLE_DEFAULT_LABELS[kind]
        desc = (item.description or "").strip()[:255] or default_desc

        if item.is_net_deduction:
            fp_eligible = False
        elif item.feriepenger_eligible is not None:
            fp_eligible = item.feriepenger_eligible
        elif pay_code is not None:
            fp_eligible = pay_code.feriepenger_eligible
        else:
            fp_eligible = kind_fp

        resolved_gl: str | None = None
        if item.gl_account is not None and item.gl_account.strip():
            resolved_gl = _validate_gl_account_code(item.gl_account)
        elif pay_code is not None:
            resolved_gl = pay_code.gl_account
        else:
            resolved_gl = kind_gl

        resolved_aga = (
            item.aga_liable
            if item.aga_liable is not None
            else (pay_code.aga_liable if pay_code is not None else kind_aga)
        )
        resolved_taxable = (
            item.taxable
            if item.taxable is not None
            else (pay_code.taxable if pay_code is not None else kind_taxable)
        )
        resolved_am = (item.amelding_beskrivelse or "").strip()[:64] or (
            pay_code.amelding_beskrivelse if pay_code is not None else kind_am
        )

        grouped.setdefault(item.employee_id, []).append(
            ComputedVariableLine(
                employee_id=item.employee_id,
                kind=kind,
                description=desc,
                hours=clean_hours,
                rate=clean_rate,
                amount=computed_amount,
                feriepenger_eligible=fp_eligible,
                is_net_deduction=item.is_net_deduction,
                pay_code_id=pay_code.id if pay_code is not None else None,
                gl_account=resolved_gl,
                aga_liable=resolved_aga,
                taxable=resolved_taxable,
                amelding_beskrivelse=resolved_am,
            )
        )
    return grouped


async def _load_travel_claims_for_payroll(
    db: AsyncSession,
    *,
    company: Company,
    travel_claim_ids: Sequence[int],
    employees: Sequence[Employee],
    allow_run_id: int | None = None,
    allow_draft_period: tuple[int, int] | None = None,
) -> list[tuple[TravelClaim, Employee]]:
    """Validate and resolve travel claims to include in a payroll run."""
    if not travel_claim_ids:
        return []
    if len(set(travel_claim_ids)) != len(travel_claim_ids):
        raise InvalidPayrollDataError(
            "samme reiseregning kan ikke legges til flere ganger i samme lønnskjøring"
        )
    if any(not is_valid_pg_int32(cid) for cid in travel_claim_ids):
        raise TravelClaimNotFoundError("finner ikke reiseregningen i dette selskapet")
    rows = list(
        await db.scalars(
            select(TravelClaim)
            .options(selectinload(TravelClaim.items))
            .where(
                TravelClaim.company_id == company.id,
                TravelClaim.id.in_(travel_claim_ids),
            )
            .execution_options(populate_existing=True)
        )
    )
    by_id = {c.id: c for c in rows}
    linked_draft_run_ids: set[int] = set()
    if allow_draft_period is not None:
        candidate_run_ids = sorted(
            {
                c.payroll_run_id
                for c in rows
                if c.payroll_run_id is not None and c.payroll_run_id != allow_run_id
            }
        )
        if candidate_run_ids:
            # Read-only previews for a period allow inspecting travel claims that
            # belong to an unposted draft in the same period so previewing draft
            # edits never fails with a spurious 409 conflict.
            linked_draft_run_ids = set(
                await db.scalars(
                    select(PayrollRun.id).where(
                        PayrollRun.company_id == company.id,
                        PayrollRun.id.in_(candidate_run_ids),
                        PayrollRun.status == PayrollRunStatus.UTKAST.value,
                        PayrollRun.year == allow_draft_period[0],
                        PayrollRun.month == allow_draft_period[1],
                    )
                )
            )
    resolved: list[tuple[TravelClaim, Employee]] = []
    for cid in travel_claim_ids:
        claim = by_id.get(cid)
        if claim is None:
            raise TravelClaimNotFoundError("finner ikke reiseregningen i dette selskapet")
        if claim.claim_type == ClaimType.KJOREBOK.value:
            raise InvalidPayrollDataError("ENK kjørebok kan ikke tas med i lønnskjøring")
        if (
            claim.payroll_run_id is not None
            and claim.payroll_run_id != allow_run_id
            and claim.payroll_run_id not in linked_draft_run_ids
        ):
            raise PayrollRunConflictError(
                f"reiseregning nr. {claim.claim_number} er allerede koblet til en lønnskjøring "
                "og kan ikke utbetales to ganger"
            )
        if claim.payout_transaction_pk is not None or claim.status == ClaimStatus.UTBETALT.value:
            raise PayrollRunConflictError(
                f"reiseregning nr. {claim.claim_number} er allerede utbetalt og kan ikke "
                "utbetales på nytt via lønn"
            )
        if claim.status == ClaimStatus.REVERSERT.value:
            raise PayrollRunConflictError(
                f"reiseregning nr. {claim.claim_number} er reversert og kan ikke tas med i lønn"
            )
        if claim.status not in (ClaimStatus.GODKJENT.value, ClaimStatus.BOKFORT.value):
            raise PayrollRunConflictError(
                f"reiseregning nr. {claim.claim_number} må godkjennes før den kan tas med i lønn"
            )
        from myntos.domain.attestering import service as attestering_service

        await attestering_service.assert_travel_claim_approved_for_booking_or_payout(
            db, company, claim
        )
        emp = _match_claim_to_employee(claim, employees)
        if emp is None:
            raise InvalidPayrollDataError(
                f"reiseregning nr. {claim.claim_number} ({claim.claimant_name}) må kobles til "
                "en aktiv ansatt før den kan tas med i lønnskjøring"
            )
        resolved.append((claim, emp))
    return resolved


async def _build_travel_voucher_lines(
    db: AsyncSession,
    *,
    company: Company,
    claims: Sequence[TravelClaim],
    payday: date,
) -> list[PlannedVoucherLine]:
    """Build balanced debit lines for travel claims included in a ``LONN`` voucher.

    - Already-booked claims (``transaction_pk is not None``) already debited travel
      expense accounts in ``REISE`` and credited ``2910``; in ``LONN`` we only clear
      ``Dr 2910`` so the expense is never double-booked.
    - Approved unbooked claims (``transaction_pk is None``) book their expense lines
      (``7100/7140/7150/7160`` + ``2710`` input VAT when VAT-registered on ``payday``)
      directly inside the ``LONN`` voucher.
    """
    if not claims:
        return []
    vat_registered = vatstatus.registered_on(company, payday)
    tax_codes_cache: dict[str, TaxCode] = {}
    result: list[PlannedVoucherLine] = []

    for claim in claims:
        if claim.transaction_pk is not None:
            result.append(
                PlannedVoucherLine(
                    EMPLOYEE_PAYABLES_ACCOUNT,
                    f"Avregning bokført reiseregning nr. {claim.claim_number} "
                    f"({claim.claimant_name})"[:255],
                    claim.total_amount,
                    ZERO,
                )
            )
            continue

        for item in claim.items:
            if item.gross_amount == ZERO:
                continue
            item_tax_code = (item.tax_code or _NO_VAT_CODE).strip() or _NO_VAT_CODE
            if item.item_kind == ItemKind.UTLEGG.value and item_tax_code != _NO_VAT_CODE:
                if not vat_registered:
                    raise InvalidPayrollDataError(
                        f"selskapet var ikke mva-registrert {payday.isoformat()}, så mva-kode "
                        f"{item_tax_code} på reiseregning nr. {claim.claim_number} kan ikke gi "
                        "mva-fradrag ved utbetaling i lønn"
                    )
                tax = tax_codes_cache.get(item_tax_code)
                if tax is None:
                    tax = await db.scalar(
                        select(TaxCode)
                        .options(selectinload(TaxCode.rates))
                        .where(TaxCode.company_id == company.id, TaxCode.code == item_tax_code)
                    )
                    if tax is None:
                        raise InvalidPayrollDataError(
                            f"selskapet har ingen mva-kode {item_tax_code}"
                        )
                    tax_codes_cache[item_tax_code] = tax
                rate = posting.rate_on(tax, payday)
                net, vat = posting.split_gross(item.gross_amount, rate)
                if net == ZERO:
                    net, vat = item.gross_amount, ZERO
                result.append(
                    PlannedVoucherLine(
                        item.account_number,
                        f"Reiseregning nr. {claim.claim_number}: {item.description}"[:255],
                        net,
                        ZERO,
                        tax_code=item_tax_code,
                        tax_rate=rate,
                        tax_basis=net,
                        tax_amount=vat,
                        project_id=item.project_id,
                    )
                )
                if vat > ZERO:
                    result.append(
                        PlannedVoucherLine(
                            INPUT_VAT_ACCOUNT,
                            f"Inngående mva kode {item_tax_code} "
                            f"(reiseregning nr. {claim.claim_number})"[:255],
                            vat,
                            ZERO,
                        )
                    )
            else:
                result.append(
                    PlannedVoucherLine(
                        item.account_number,
                        f"Reiseregning nr. {claim.claim_number}: {item.description}"[:255],
                        item.gross_amount,
                        ZERO,
                        project_id=item.project_id,
                    )
                )
    return result


def _build_voucher_plan(
    *,
    period: str,
    lines: Sequence[ComputedRunLine],
    is_june_settlement: bool,
    travel_voucher_lines: Sequence[PlannedVoucherLine] = (),
) -> list[PlannedVoucherLine]:
    """Assemble balanced NS 4102 voucher lines for a payroll run."""
    total_earnings = sum(
        (
            ln.base_salary
            + ln.bonus
            + ln.other_taxable
            + sum(
                (
                    vl.amount
                    for vl in ln.variable_lines
                    if vl.kind != PayrollVariableKind.TREKK.value
                    and (vl.gl_account is None or vl.gl_account == SALARY_EXPENSE_ACCOUNT)
                ),
                ZERO,
            )
            for ln in lines
        ),
        ZERO,
    )
    custom_earnings_by_acct: dict[str, Decimal] = {}
    for ln in lines:
        for vl in ln.variable_lines:
            if (
                vl.kind != PayrollVariableKind.TREKK.value
                and vl.gl_account is not None
                and vl.gl_account != SALARY_EXPENSE_ACCOUNT
            ):
                custom_earnings_by_acct[vl.gl_account] = (
                    custom_earnings_by_acct.get(vl.gl_account, ZERO) + vl.amount
                )

    total_vac_ded = sum((ln.vacation_deduction for ln in lines), ZERO)
    gross_var_ded_by_acct: dict[str, Decimal] = {}
    for ln in lines:
        for vl in ln.variable_lines:
            if vl.kind == PayrollVariableKind.TREKK.value and not vl.is_net_deduction:
                acct = vl.gl_account or SALARY_EXPENSE_ACCOUNT
                gross_var_ded_by_acct[acct] = gross_var_ded_by_acct.get(acct, ZERO) + vl.amount

    benefit_debits_by_acct: dict[str, Decimal] = {}
    for ln in lines:
        for bl in ln.benefit_lines:
            if bl.taxable_value > ZERO:
                benefit_debits_by_acct[bl.gl_account] = (
                    benefit_debits_by_acct.get(bl.gl_account, ZERO) + bl.taxable_value
                )
    total_taxable_benefits = sum(benefit_debits_by_acct.values(), ZERO)

    garnishment_credits_by_acct: dict[str, Decimal] = {}
    for ln in lines:
        for dl in ln.deduction_lines:
            if dl.amount > ZERO:
                garnishment_credits_by_acct[dl.gl_account] = (
                    garnishment_credits_by_acct.get(dl.gl_account, ZERO) + dl.amount
                )

    total_net_ded = sum((ln.net_deduction for ln in lines), ZERO)
    total_holiday_payout = sum((ln.holiday_pay_payout for ln in lines), ZERO)
    total_tax = sum((ln.forskuddstrekk for ln in lines), ZERO)
    total_net = sum((ln.net_pay for ln in lines), ZERO)
    total_aga = sum((ln.aga_amount for ln in lines), ZERO)
    total_fp_acc = sum((ln.feriepenger_accrued for ln in lines), ZERO)
    total_aga_fp_acc = sum((ln.aga_feriepenger_accrued for ln in lines), ZERO)
    total_otp = sum((ln.otp_amount for ln in lines), ZERO)
    total_prior_aga_released = sum((ln.prior_year_accrued_aga_released for ln in lines), ZERO)

    voucher: list[PlannedVoucherLine] = []

    # 1. Gross wages (5000 + custom pay code / styrehonorar 5330 / frilanser 5300 accounts),
    #    optional vacation/gross deductions, June holiday pay settlement, travel claim
    #    reimbursements (2910 clearing or 71xx+2710 booking), net deductions (2910),
    #    garnishments/union deductions (2620/2690), withholding tax (2600), and net salary (2930).
    if total_earnings > ZERO:
        voucher.append(
            PlannedVoucherLine(SALARY_EXPENSE_ACCOUNT, f"Bruttolønn {period}", total_earnings, ZERO)
        )
    for acct, amount in sorted(custom_earnings_by_acct.items()):
        if amount > ZERO:
            label = (
                f"Styrehonorar {period}"
                if acct == "5330"
                else f"Lønn / godtgjørelse konto {acct} {period}"
            )
            voucher.append(PlannedVoucherLine(acct, label, amount, ZERO))
    if total_vac_ded > ZERO:
        voucher.append(
            PlannedVoucherLine(
                SALARY_EXPENSE_ACCOUNT, f"Trekk i lønn for ferie {period}", ZERO, total_vac_ded
            )
        )
    for acct, amount in sorted(gross_var_ded_by_acct.items()):
        if amount > ZERO:
            voucher.append(PlannedVoucherLine(acct, f"Bruttotrekk i lønn {period}", ZERO, amount))
    if total_holiday_payout > ZERO:
        voucher.append(
            PlannedVoucherLine(
                HOLIDAY_PAY_PAYABLE_ACCOUNT,
                f"Utbetaling av opptjente feriepenger {period}",
                total_holiday_payout,
                ZERO,
            )
        )
    voucher.extend(travel_voucher_lines)
    if total_net_ded > ZERO:
        voucher.append(
            PlannedVoucherLine(
                EMPLOYEE_PAYABLES_ACCOUNT,
                f"Trekk i nettolønn {period}",
                ZERO,
                total_net_ded,
            )
        )
    for acct, amount in sorted(garnishment_credits_by_acct.items()):
        if amount > ZERO:
            ded_label = (
                f"Utleggs- og bidragstrekk {period}"
                if acct == "2620"
                else f"Fagforenings- og lønnstrekk {period}"
            )
            voucher.append(PlannedVoucherLine(acct, ded_label, ZERO, amount))
    if total_tax > ZERO:
        voucher.append(
            PlannedVoucherLine(
                WITHHOLDING_TAX_ACCOUNT,
                f"Forskuddstrekk {period} (betales direkte til Skatteetaten)",
                ZERO,
                total_tax,
            )
        )
    if total_net > ZERO:
        voucher.append(
            PlannedVoucherLine(
                SALARY_PAYABLE_ACCOUNT, f"Skyldig nettolønn {period}", ZERO, total_net
            )
        )
    elif total_net < ZERO:
        voucher.append(
            PlannedVoucherLine(
                SALARY_PAYABLE_ACCOUNT, f"Korrigering skyldig lønn {period}", -total_net, ZERO
            )
        )

    # 1b. Non-cash taxable benefits (naturalytelser: Dr 52xx / Cr 5290 motkonto).
    if total_taxable_benefits > ZERO:
        for acct, amount in sorted(benefit_debits_by_acct.items()):
            if amount > ZERO:
                voucher.append(
                    PlannedVoucherLine(acct, f"Naturalytelse konto {acct} {period}", amount, ZERO)
                )
        voucher.append(
            PlannedVoucherLine(
                benefits.BENEFIT_OFFSET_ACCOUNT,
                f"Motkonto naturalytelser {period}",
                ZERO,
                total_taxable_benefits,
            )
        )

    # 2. Arbeidsgiveravgift (5400 / 2770) + release of accrued AGA on holiday pay
    #    (2780 -> 2770, with any rate difference adjusted on 5401) in BOTH June
    #    settlements and non-June payouts (e.g. leaver final settlement) so AGA on
    #    holiday pay is never expensed twice.
    if total_holiday_payout > ZERO and total_prior_aga_released > ZERO:
        # Release accrued AGA from 2780 to 2770, and book remaining AGA
        # (including salary+OTP and any AGA rate delta on holiday pay) to 5400/5401.
        aga_on_salary_and_otp = total_aga - total_prior_aga_released
        voucher.append(
            PlannedVoucherLine(
                AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
                f"Avregning påløpt AGA på feriepenger {period}",
                total_prior_aga_released,
                ZERO,
            )
        )
        if aga_on_salary_and_otp > ZERO:
            voucher.append(
                PlannedVoucherLine(
                    AGA_EXPENSE_ACCOUNT,
                    f"Arbeidsgiveravgift lønn og OTP {period}",
                    aga_on_salary_and_otp,
                    ZERO,
                )
            )
        elif aga_on_salary_and_otp < ZERO:
            voucher.append(
                PlannedVoucherLine(
                    AGA_HOLIDAY_PAY_EXPENSE_ACCOUNT,
                    f"Justering AGA feriepenger / ferietrekk {period}",
                    ZERO,
                    -aga_on_salary_and_otp,
                )
            )
        if total_aga > ZERO:
            voucher.append(
                PlannedVoucherLine(
                    AGA_PAYABLE_ACCOUNT, f"Skyldig arbeidsgiveravgift {period}", ZERO, total_aga
                )
            )
        elif total_aga < ZERO:
            voucher.append(
                PlannedVoucherLine(
                    AGA_PAYABLE_ACCOUNT,
                    f"Justering skyldig arbeidsgiveravgift {period}",
                    -total_aga,
                    ZERO,
                )
            )
    elif total_aga > ZERO:
        voucher.append(
            PlannedVoucherLine(AGA_EXPENSE_ACCOUNT, f"Arbeidsgiveravgift {period}", total_aga, ZERO)
        )
        voucher.append(
            PlannedVoucherLine(
                AGA_PAYABLE_ACCOUNT, f"Skyldig arbeidsgiveravgift {period}", ZERO, total_aga
            )
        )
    elif total_aga < ZERO:
        voucher.append(
            PlannedVoucherLine(
                AGA_PAYABLE_ACCOUNT,
                f"Justering skyldig arbeidsgiveravgift {period}",
                -total_aga,
                ZERO,
            )
        )
        voucher.append(
            PlannedVoucherLine(
                AGA_EXPENSE_ACCOUNT, f"Justering arbeidsgiveravgift {period}", ZERO, -total_aga
            )
        )

    # 3. Accrued feriepenger (5020 / 2940) and accrued AGA on feriepenger (5401 / 2780).
    # Negative totals occur on 5-week June settlements (-4/26 basis) and reduce
    # prior-month accrual symmetrically (Dr 2940 / Cr 5020 and Dr 2780 / Cr 5401).
    if total_fp_acc > ZERO:
        voucher.append(
            PlannedVoucherLine(
                HOLIDAY_PAY_EXPENSE_ACCOUNT, f"Avsetning feriepenger {period}", total_fp_acc, ZERO
            )
        )
        voucher.append(
            PlannedVoucherLine(
                HOLIDAY_PAY_PAYABLE_ACCOUNT, f"Skyldige feriepenger {period}", ZERO, total_fp_acc
            )
        )
    elif total_fp_acc < ZERO:
        adj_fp = -total_fp_acc
        voucher.append(
            PlannedVoucherLine(
                HOLIDAY_PAY_PAYABLE_ACCOUNT,
                f"Nedjustering skyldige feriepenger {period}",
                adj_fp,
                ZERO,
            )
        )
        voucher.append(
            PlannedVoucherLine(
                HOLIDAY_PAY_EXPENSE_ACCOUNT,
                f"Nedjustering avsetning feriepenger {period}",
                ZERO,
                adj_fp,
            )
        )
    if total_aga_fp_acc > ZERO:
        voucher.append(
            PlannedVoucherLine(
                AGA_HOLIDAY_PAY_EXPENSE_ACCOUNT,
                f"Avsetning AGA av feriepenger {period}",
                total_aga_fp_acc,
                ZERO,
            )
        )
        voucher.append(
            PlannedVoucherLine(
                AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
                f"Påløpt AGA på feriepenger {period}",
                ZERO,
                total_aga_fp_acc,
            )
        )
    elif total_aga_fp_acc < ZERO:
        adj_aga_fp = -total_aga_fp_acc
        voucher.append(
            PlannedVoucherLine(
                AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
                f"Nedjustering påløpt AGA på feriepenger {period}",
                adj_aga_fp,
                ZERO,
            )
        )
        voucher.append(
            PlannedVoucherLine(
                AGA_HOLIDAY_PAY_EXPENSE_ACCOUNT,
                f"Nedjustering AGA av feriepenger {period}",
                ZERO,
                adj_aga_fp,
            )
        )

    # 4. Employer OTP pension (5940 / 2950).
    if total_otp > ZERO:
        voucher.append(
            PlannedVoucherLine(
                OTP_EXPENSE_ACCOUNT,
                f"Obligatorisk tjenestepensjon (OTP) {period}",
                total_otp,
                ZERO,
            )
        )
        voucher.append(
            PlannedVoucherLine(OTP_PAYABLE_ACCOUNT, f"Skyldig OTP {period}", ZERO, total_otp)
        )

    return voucher
