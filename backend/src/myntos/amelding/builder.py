"""Build structured A-melding payloads from posted payroll runs and active employments.

Per a-opplysningsloven / Skatteetaten's A-melding specification:
- ``opplysningspliktig`` is the legal entity's 9-digit orgnr (``company.orgnr``).
- ``virksomhet`` is the 9-digit underenhet (bedriftsnummer) from ``payroll_settings``.
- Every active employment (``arbeidsforhold``) in the month is reported even if
  no salary was paid that month (0-kr employment reporting).
- ``forskuddstrekk`` is reported as a **negative** amount (e.g. ``-15000.00``).
- ``arbeidsgiveravgift`` is aggregated per AGA zone with basis, rate, and amount.

Note on PII: :class:`AmeldingPayload` holds decrypted ``fnr`` only when
``include_fnr=True`` (exclusively for building the A02 XML for submission or
authorized human XML download); JSON preview calls keep ``include_fnr=False``
so plaintext national IDs never enter JSON responses.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from myntos.amelding.errors import InvalidAmeldingDataError
from myntos.core.config import Settings
from myntos.core.i18n import is_english
from myntos.domain.ledger.models import Company, Transaction
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import aga, benefits, pii
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import (
    Employee,
    EmploymentType,
    NavRefundClaim,
    NavRefundStatus,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollVariableKind,
)
from myntos.domain.reise.models import ClaimStatus, ClaimType, ItemKind, TravelClaim

# Employment types that require a 7-digit STYRK-98 occupation code in A-melding.
_OCCUPATION_REQUIRED_TYPES: frozenset[str] = frozenset(
    {EmploymentType.ORDINAERT.value, EmploymentType.MARITIMT.value}
)

# Former buggy application default ("Fylkesmann/statsforvalter" in STYRK-98).
_LEGACY_DEFAULT_OCCUPATION_CODE = "1120105"

# Matches Skatteetaten's A02 XSD pattern for arbeidsforholdId.
_ARBEIDSFORHOLD_ID_RE = re.compile(r"^[0-9a-zA-Z_.-]{1,64}\Z")

_VARIABLE_KIND_TO_A02: dict[str, str] = {
    PayrollVariableKind.TIMELONN.value: "timeloenn",
    PayrollVariableKind.OVERTID.value: "overtidsgodtgjoerelse",
    PayrollVariableKind.BONUS.value: "bonus",
    PayrollVariableKind.PROVISJON.value: "provisjon",
    PayrollVariableKind.TILLEGG.value: "annet",
    PayrollVariableKind.TREKK.value: "annet",
    PayrollVariableKind.STYREHONORAR.value: "styrehonorarOgGodtgjoerelseIVerv",
    PayrollVariableKind.FRILANSER.value: "honorarAkkordProsentEllerProvisjonsloenn",
    PayrollVariableKind.KAAR.value: "annet",
}


@dataclass(frozen=True)
class AmeldingArbeidsforhold:
    arbeidsforhold_id: str
    employment_type: str
    start_date: date
    end_date: date | None
    end_reason: str | None
    occupation_code: str | None
    fte_percent: Decimal
    hours_per_week: Decimal
    remuneration_type: str
    working_time_scheme: str


@dataclass(frozen=True)
class AmeldingInntekt:
    beskrivelse: str
    beloep: Decimal
    utloeser_arbeidsgiveravgift: bool
    inngaar_i_feriepengegrunnlag: bool
    trekkpliktig: bool
    fordel: str = "kontantytelse"
    antall: Decimal | None = None


@dataclass(frozen=True)
class AmeldingInntektsmottaker:
    employee_id: int
    full_name: str
    fnr_masked: str
    fnr_plain: str | None  # Populated ONLY when include_fnr=True for A02 XML
    arbeidsforhold: tuple[AmeldingArbeidsforhold, ...]
    inntekter: tuple[AmeldingInntekt, ...]
    # Negative value per Skatteetaten A-melding spec (e.g. Decimal("-15000.00")).
    forskuddstrekk: Decimal
    # Positive magnitude of voluntary extra withholding included in abs(forskuddstrekk).
    extra_forskuddstrekk: Decimal
    gross_total: Decimal
    holiday_pay_payout: Decimal
    otp_amount: Decimal


@dataclass(frozen=True)
class AmeldingPaydayWithholding:
    """Total withheld forskuddstrekk (positive magnitude) per salary payout date.

    Required in ``<betalingsinformasjon><sumForskuddstrekkPerLoennsutbetalingsdato>``
    from period ``2026-01`` (Skatteetaten rules F173-2 / F527 / F532).
    """

    payday: date
    amount: Decimal


@dataclass(frozen=True)
class AmeldingAgaLine:
    sone: str
    beregningsregel: str
    sats: Decimal
    avgiftsgrunnlag: Decimal
    beregnet_avgift: Decimal
    # Gross bases before deducting NAV refunds so A02 XML emits
    # <loennOgGodtgjoerelse> + <tilskuddOgPremieTilPensjon> alongside negative
    # <fradragIGrunnlagetForSone> without double-subtracting refunds.
    wage_aga_basis: Decimal = ZERO
    otp_aga_basis: Decimal = ZERO


@dataclass(frozen=True)
class AmeldingNavRefundAgaLine:
    sone: str
    sats: Decimal
    avgiftsgrunnlag: Decimal
    refundert_avgift: Decimal
    beregningsregel: str = "generelleNaeringer"


@dataclass(frozen=True)
class AmeldingFinding:
    code: str
    blocking: bool
    message: str


@dataclass(frozen=True)
class AmeldingPayload:
    company_id: int
    company_name: str
    year: int
    month: int
    period: str
    opplysningspliktig_orgnr: str | None
    virksomhet_orgnr: str | None
    run_ids: tuple[int, ...]
    inntektsmottakere: tuple[AmeldingInntektsmottaker, ...]
    arbeidsgiveravgift: tuple[AmeldingAgaLine, ...]
    nav_refund_aga_lines: tuple[AmeldingNavRefundAgaLine, ...]
    nav_refund_aga_basis: Decimal
    nav_refund_aga_amount: Decimal
    total_gross: Decimal
    # Stored as positive magnitude for display/summary, while each recipient's
    # ``forskuddstrekk`` is negative per Skatteetaten's A02 spec.
    total_forskuddstrekk: Decimal
    total_aga_basis: Decimal
    total_aga: Decimal
    total_otp: Decimal
    expected_forskuddstrekk_due_date: date | None
    expected_aga_due_date: date
    payment_account: str
    findings: tuple[AmeldingFinding, ...]
    forskuddstrekk_by_payday: tuple[AmeldingPaydayWithholding, ...] = ()

    @property
    def submittable(self) -> bool:
        return not any(f.blocking for f in self.findings)


def _diett_a02_beskrivelse(diett_type: str | None) -> str:
    if diett_type and diett_type.startswith("dag_"):
        return "reiseKostUtenOvernatting"
    return "reiseKostMedOvernatting"


def _has_reportable_travel_allowance(claim: TravelClaim) -> bool:
    """Whether ``claim`` contains A-melding reportable mileage, diett, or nattillegg."""
    return any(
        item.item_kind in (ItemKind.KJORING.value, ItemKind.DIETT.value, ItemKind.NATTILLEGG.value)
        and (item.tax_free_amount > ZERO or item.taxable_amount > ZERO)
        for item in claim.items
    )


def _match_direct_claim_employee(claim: TravelClaim, employees: list[Employee]) -> Employee | None:
    """Match a direct-paid travel claim to an employee by ``employee_id`` or unique full name."""
    if claim.employee_id is not None:
        return next((e for e in employees if e.id == claim.employee_id), None)
    needle = claim.claimant_name.strip().casefold()
    if not needle:
        return None
    matches = [e for e in employees if e.full_name.strip().casefold() == needle]
    return matches[0] if len(matches) == 1 else None


async def build_amelding(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int,
    include_fnr: bool = False,
    settings: Settings | None = None,
) -> AmeldingPayload:
    """Assemble the complete A-melding payload for ``(company, year, month)``."""
    if isinstance(year, bool) or not 2020 <= year <= 2100:
        raise InvalidAmeldingDataError(f"ugyldig år for a-melding: {year}")
    if isinstance(month, bool) or not 1 <= month <= 12:
        raise InvalidAmeldingDataError(f"ugyldig måned for a-melding: {month}")

    period = f"{year:04d}-{month:02d}"
    period_start = date(year, month, 1)
    period_end = date(year, month, calendar.monthrange(year, month)[1])

    payroll_settings = await lonn_service.get_settings_for_company(db, company)
    runs = list(
        await db.scalars(
            select(PayrollRun)
            .options(
                selectinload(PayrollRun.lines).selectinload(PayrollRunLine.employee),
                selectinload(PayrollRun.lines).selectinload(PayrollRunLine.employment),
                selectinload(PayrollRun.lines).selectinload(PayrollRunLine.variable_lines),
                selectinload(PayrollRun.lines).selectinload(PayrollRunLine.benefit_lines),
            )
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.month == month,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
            )
            .order_by(PayrollRun.payday, PayrollRun.id)
        )
    )
    run_ids = [run.id for run in runs]
    linked_travel_claims: list[TravelClaim] = []
    if run_ids:
        linked_travel_claims = list(
            await db.scalars(
                select(TravelClaim)
                .options(selectinload(TravelClaim.items))
                .where(
                    TravelClaim.company_id == company.id,
                    TravelClaim.payroll_run_id.in_(run_ids),
                )
                .order_by(TravelClaim.claim_number, TravelClaim.id)
            )
        )
    # Include tax-free travel allowances paid directly via /reise/{id}/utbetal
    # outside a payroll run (kontantprinsippet: reported in the payout month).
    payout_tx = aliased(Transaction)
    direct_travel_claims = list(
        await db.scalars(
            select(TravelClaim)
            .options(selectinload(TravelClaim.items))
            .join(payout_tx, payout_tx.id == TravelClaim.payout_transaction_pk)
            .where(
                TravelClaim.company_id == company.id,
                TravelClaim.payroll_run_id.is_(None),
                TravelClaim.claim_type.in_((ClaimType.REISEREGNING.value, ClaimType.UTLEGG.value)),
                TravelClaim.status == ClaimStatus.UTBETALT.value,
                TravelClaim.reversal_transaction_pk.is_(None),
                TravelClaim.payout_reversal_transaction_pk.is_(None),
                payout_tx.gl_posting_date >= period_start,
                payout_tx.gl_posting_date <= period_end,
            )
            .order_by(TravelClaim.claim_number, TravelClaim.id)
        )
    )
    has_holiday_payouts = any(ln.holiday_pay_payout > ZERO for run in runs for ln in run.lines)
    holiday_state = (
        await lonn_service.compute_holiday_pay_state(db, company, up_to_year=year)
        if has_holiday_payouts
        else None
    )
    nav_claims = list(
        await db.scalars(
            select(NavRefundClaim)
            .where(
                NavRefundClaim.company_id == company.id,
                NavRefundClaim.status.in_(
                    (NavRefundStatus.BOKFORT.value, NavRefundStatus.UTBETALT.value)
                ),
                NavRefundClaim.booked_date >= period_start,
                NavRefundClaim.booked_date <= period_end,
            )
            .order_by(NavRefundClaim.booked_date, NavRefundClaim.id)
        )
    )
    all_employees = list(
        await db.scalars(
            select(Employee)
            .options(selectinload(Employee.employments))
            .where(Employee.company_id == company.id)
            .order_by(Employee.full_name, Employee.id)
        )
    )

    en = is_english()
    findings: list[AmeldingFinding] = []
    if not company.has_orgnr:
        findings.append(
            AmeldingFinding(
                code="mangler_opplysningspliktig_orgnr",
                blocking=True,
                message=(
                    "A-melding requires a 9-digit Norwegian organisation number."
                    if en
                    else "A-melding krever et 9-sifret organisasjonsnummer."
                ),
            )
        )
    virksomhet_orgnr = payroll_settings.underenhet_orgnr
    if not virksomhet_orgnr:
        findings.append(
            AmeldingFinding(
                code="mangler_underenhet_orgnr",
                blocking=True,
                message=(
                    (
                        "Sub-entity organisation number (virksomhetsnummer / bedriftsnummer) is "
                        "missing in payroll settings. A-melding requires a 9-digit sub-entity "
                        "number."
                    )
                    if en
                    else (
                        "Virksomhetsnummer (underenhet / bedriftsnummer) mangler i "
                        "lønnsinnstillingene. A-meldingen krever et 9-sifret virksomhetsnummer."
                    )
                ),
            )
        )

    # Aggregate posted payroll run lines and linked travel claims by employee_id.
    lines_by_emp: dict[int, list[PayrollRunLine]] = {}
    for run in runs:
        for ln in run.lines:
            lines_by_emp.setdefault(ln.employee_id, []).append(ln)

    claims_by_emp: dict[int, list[TravelClaim]] = {}
    for claim in linked_travel_claims:
        if claim.employee_id is not None:
            claims_by_emp.setdefault(claim.employee_id, []).append(claim)
    for claim in direct_travel_claims:
        if not _has_reportable_travel_allowance(claim):
            continue
        matched_emp = _match_direct_claim_employee(claim, all_employees)
        if matched_emp is not None:
            claims_by_emp.setdefault(matched_emp.id, []).append(claim)
        else:
            findings.append(
                AmeldingFinding(
                    code="ukoblet_reiseregning_utbetalt",
                    blocking=False,
                    message=(
                        (
                            f"Travel claim no. {claim.claim_number} ({claim.claimant_name}) was "
                            f"paid out in {period} with reportable mileage or per-diem allowances "
                            "but is not linked to an employee, so it could not be included in "
                            "the A-melding."
                        )
                        if en
                        else (
                            f"Reiseregning nr. {claim.claim_number} ({claim.claimant_name}) ble "
                            f"utbetalt i {period} med oppgavepliktig kjøregodtgjørelse eller "
                            "diett, men er ikke koblet til en ansatt og ble derfor ikke tatt med "
                            "i a-meldingen."
                        )
                    ),
                )
            )

    recipients: list[AmeldingInntektsmottaker] = []
    for emp in all_employees:
        active_employments = [
            e
            for e in emp.employments
            if e.start_date <= period_end and (e.end_date is None or e.end_date >= period_start)
        ]
        emp_lines = lines_by_emp.get(emp.id, [])
        emp_claims = claims_by_emp.get(emp.id, [])
        if not active_employments and not emp_lines and not emp_claims:
            continue

        for af in active_employments:
            if not _ARBEIDSFORHOLD_ID_RE.match((af.arbeidsforhold_id or "").strip()):
                findings.append(
                    AmeldingFinding(
                        code="ugyldig_arbeidsforhold_id",
                        blocking=True,
                        message=(
                            (
                                f"{emp.full_name} has an employment ID that contains invalid "
                                "characters for A-melding (only A-Z, digits, _, . and - are "
                                "allowed)."
                            )
                            if en
                            else (
                                f"{emp.full_name} har en arbeidsforhold-ID med ugyldige tegn for "
                                "a-melding (kun bokstavene A-Z, tall og _, . eller - er tillatt)."
                            )
                        ),
                    )
                )
            clean_occ = (af.occupation_code or "").strip()
            if af.employment_type in _OCCUPATION_REQUIRED_TYPES and not (
                len(clean_occ) == 7 and clean_occ.isascii() and clean_occ.isdigit()
            ):
                findings.append(
                    AmeldingFinding(
                        code="mangler_yrkeskode",
                        blocking=True,
                        message=(
                            (
                                f"{emp.full_name} is missing an occupation code (STYRK-98) on "
                                f"employment {af.arbeidsforhold_id}. Select an occupation code "
                                "on /lonn/ before submitting A-melding."
                            )
                            if en
                            else (
                                f"{emp.full_name} mangler yrkeskode (STYRK-98) på arbeidsforhold "
                                f"{af.arbeidsforhold_id}. Velg yrkeskode under Lønn før du sender "
                                "a-melding."
                            )
                        ),
                    )
                )
            elif clean_occ == _LEGACY_DEFAULT_OCCUPATION_CODE:
                findings.append(
                    AmeldingFinding(
                        code="kontroller_yrkeskode_1120105",
                        blocking=False,
                        message=(
                            (
                                f"{emp.full_name} has occupation code 1120105 "
                                "(Fylkesmann/statsforvalter) on employment "
                                f"{af.arbeidsforhold_id}. Verify on /lonn/ whether this code came "
                                "from an older default and should be changed (for example 1310101 "
                                "for managing director with fewer than 10 employees, or 1210203 "
                                "with 10 or more)."
                            )
                            if en
                            else (
                                f"{emp.full_name} står med yrkeskode 1120105 "
                                "(Fylkesmann/statsforvalter) på arbeidsforhold "
                                f"{af.arbeidsforhold_id}. Kontroller under Lønn om koden stammer "
                                "fra den gamle standardverdien og bør endres (for eksempel "
                                "1310101 for daglig leder med færre enn 10 ansatte, eller 1210203 "
                                "med 10 eller flere)."
                            )
                        ),
                    )
                )

        af_items = tuple(
            AmeldingArbeidsforhold(
                arbeidsforhold_id=e.arbeidsforhold_id,
                employment_type=e.employment_type,
                start_date=e.start_date,
                end_date=e.end_date if e.end_date and e.end_date <= period_end else None,
                end_reason=e.end_reason if e.end_date and e.end_date <= period_end else None,
                occupation_code=(e.occupation_code or "").strip() or None,
                fte_percent=e.fte_percent,
                hours_per_week=e.hours_per_week,
                remuneration_type=(
                    e.salary_type
                    if e.remuneration_type == "fastloenn" and e.salary_type != "fastloenn"
                    else e.remuneration_type
                ),
                working_time_scheme=e.working_time_scheme,
            )
            for e in active_employments
        )

        sum_base = sum((ln.base_salary for ln in emp_lines), ZERO)
        sum_bonus = sum((ln.bonus for ln in emp_lines), ZERO)
        sum_other = sum((ln.other_taxable for ln in emp_lines), ZERO)
        sum_vac_ded = sum((ln.vacation_deduction for ln in emp_lines), ZERO)
        sum_holiday = sum((ln.holiday_pay_payout for ln in emp_lines), ZERO)
        sum_tax = sum((ln.forskuddstrekk for ln in emp_lines), ZERO)
        sum_extra_tax = sum((ln.extra_forskuddstrekk for ln in emp_lines), ZERO)
        sum_gross = sum((ln.gross_salary for ln in emp_lines), ZERO)
        sum_otp = sum((ln.otp_amount for ln in emp_lines), ZERO)

        inntekter: list[AmeldingInntekt] = []
        if sum_base > ZERO:
            inntekter.append(AmeldingInntekt("fastloenn", sum_base, True, True, True))
        if sum_bonus > ZERO:
            inntekter.append(AmeldingInntekt("bonus", sum_bonus, True, True, True))
        if sum_other > ZERO:
            inntekter.append(AmeldingInntekt("annet", sum_other, True, True, True))

        # Hourly, honorarium & variable wage lines (excluding post-tax net trekk).
        var_buckets: dict[tuple[str, bool, bool, bool], list[Decimal]] = {}
        var_order: list[tuple[str, bool, bool, bool]] = []
        for ln in emp_lines:
            for vl in ln.variable_lines:
                if vl.kind == PayrollVariableKind.TREKK.value and vl.is_net_deduction:
                    continue
                code = (vl.amelding_beskrivelse or "").strip() or _VARIABLE_KIND_TO_A02.get(
                    vl.kind, "annet"
                )
                signed_amount = (
                    -vl.amount if vl.kind == PayrollVariableKind.TREKK.value else vl.amount
                )
                key = (code, vl.feriepenger_eligible, vl.aga_liable, vl.taxable)
                if key not in var_buckets:
                    var_buckets[key] = [ZERO, ZERO]
                    var_order.append(key)
                var_buckets[key][0] += signed_amount
                if vl.hours is not None and code in ("timeloenn", "overtidsgodtgjoerelse"):
                    var_buckets[key][1] += vl.hours

        for code, fp_eligible, aga_liable, taxable in var_order:
            total_amt, total_hours = var_buckets[(code, fp_eligible, aga_liable, taxable)]
            if total_amt != ZERO:
                inntekter.append(
                    AmeldingInntekt(
                        beskrivelse=code,
                        beloep=total_amt,
                        utloeser_arbeidsgiveravgift=aga_liable,
                        inngaar_i_feriepengegrunnlag=fp_eligible,
                        trekkpliktig=taxable,
                        fordel="kontantytelse",
                        antall=total_hours if total_hours > ZERO else None,
                    )
                )

        # Non-cash taxable benefits (naturalytelser: EKOM, firmabil, forsikring, fri bolig).
        benefit_buckets: dict[str, Decimal] = {}
        benefit_order: list[str] = []
        for ln in emp_lines:
            for bl in ln.benefit_lines:
                if bl.taxable_value <= ZERO:
                    continue
                bcode = benefits.BENEFIT_AMELDING_CODES.get(bl.benefit_kind, "annet")
                if bcode not in benefit_buckets:
                    benefit_buckets[bcode] = ZERO
                    benefit_order.append(bcode)
                benefit_buckets[bcode] += bl.taxable_value
        for bcode in benefit_order:
            if benefit_buckets[bcode] > ZERO:
                inntekter.append(
                    AmeldingInntekt(
                        beskrivelse=bcode,
                        beloep=benefit_buckets[bcode],
                        utloeser_arbeidsgiveravgift=True,
                        inngaar_i_feriepengegrunnlag=False,
                        trekkpliktig=True,
                        fordel="naturalytelse",
                    )
                )

        if sum_vac_ded > ZERO:
            inntekter.append(AmeldingInntekt("trekkILoennForFerie", -sum_vac_ded, True, True, True))
        if sum_holiday > ZERO:
            # Prior-year holiday pay triggers AGA, does not accrue new feriepenger,
            # and is exempt from withholding tax EXCEPT for kildeskatt (PAYE 25 %).
            # Same-year holiday pay (earned and paid out in the same calendar year,
            # e.g. final settlement on leaving) is ALWAYS taxable (trekkpliktig=True).
            # Use the snapshotted tax-card type on the posted payroll run lines so
            # later tax-card updates never alter historical A-melding taxability.
            holiday_tax_free = ZERO
            holiday_taxable = ZERO
            for ln in emp_lines:
                if ln.holiday_pay_payout <= ZERO:
                    continue
                if ln.skattekort_type == "kildeskatt":
                    holiday_taxable += ln.holiday_pay_payout
                elif (
                    ln.holiday_pay_prior_year_part is not None
                    or ln.holiday_pay_same_year_part is not None
                ):
                    holiday_tax_free += ln.holiday_pay_prior_year_part or ZERO
                    holiday_taxable += ln.holiday_pay_same_year_part or ZERO
                elif holiday_state is not None:
                    prior_part, same_year_part = holiday_state.per_run_line_split.get(
                        (ln.payroll_run_id, emp.id), (ln.holiday_pay_payout, ZERO)
                    )
                    holiday_tax_free += prior_part
                    holiday_taxable += same_year_part
                else:
                    holiday_tax_free += ln.holiday_pay_payout
            if holiday_tax_free > ZERO:
                inntekter.append(
                    AmeldingInntekt("feriepenger", holiday_tax_free, True, False, False)
                )
            if holiday_taxable > ZERO:
                inntekter.append(AmeldingInntekt("feriepenger", holiday_taxable, True, False, True))

        # Travel claim allowances (kilometergodtgjoerelseBil, diett, nattillegg).
        # Receipt outlays (utlegg) are documented expense reimbursements and are not
        # reported as loennsinntekt on A-melding.
        km_tax_free_amt = ZERO
        km_tax_free_antall = ZERO
        km_taxable_amt = ZERO
        diett_tax_free: dict[str, Decimal] = {}
        diett_taxable: dict[str, Decimal] = {}
        nattillegg_tax_free = ZERO
        nattillegg_taxable = ZERO

        for claim in emp_claims:
            for item in claim.items:
                if item.item_kind == ItemKind.KJORING.value:
                    if item.tax_free_amount > ZERO:
                        km_tax_free_amt += item.tax_free_amount
                        if item.km is not None:
                            km_tax_free_antall += item.km
                    if item.taxable_amount > ZERO:
                        km_taxable_amt += item.taxable_amount
                elif item.item_kind == ItemKind.DIETT.value:
                    code = _diett_a02_beskrivelse(item.diett_type)
                    if item.tax_free_amount > ZERO:
                        diett_tax_free[code] = diett_tax_free.get(code, ZERO) + item.tax_free_amount
                    if item.taxable_amount > ZERO:
                        diett_taxable[code] = diett_taxable.get(code, ZERO) + item.taxable_amount
                elif item.item_kind == ItemKind.NATTILLEGG.value:
                    if item.tax_free_amount > ZERO:
                        nattillegg_tax_free += item.tax_free_amount
                    if item.taxable_amount > ZERO:
                        nattillegg_taxable += item.taxable_amount

        if km_tax_free_amt > ZERO:
            inntekter.append(
                AmeldingInntekt(
                    beskrivelse="kilometergodtgjoerelseBil",
                    beloep=km_tax_free_amt,
                    utloeser_arbeidsgiveravgift=False,
                    inngaar_i_feriepengegrunnlag=False,
                    trekkpliktig=False,
                    fordel="utgiftsgodtgjoerelse",
                    antall=km_tax_free_antall if km_tax_free_antall > ZERO else None,
                )
            )
        if km_taxable_amt > ZERO:
            inntekter.append(
                AmeldingInntekt(
                    beskrivelse="kilometergodtgjoerelseBil",
                    beloep=km_taxable_amt,
                    utloeser_arbeidsgiveravgift=True,
                    inngaar_i_feriepengegrunnlag=False,
                    trekkpliktig=True,
                    fordel="utgiftsgodtgjoerelse",
                )
            )
        for code in ("reiseKostMedOvernatting", "reiseKostUtenOvernatting"):
            if diett_tax_free.get(code, ZERO) > ZERO:
                inntekter.append(
                    AmeldingInntekt(
                        beskrivelse=code,
                        beloep=diett_tax_free[code],
                        utloeser_arbeidsgiveravgift=False,
                        inngaar_i_feriepengegrunnlag=False,
                        trekkpliktig=False,
                        fordel="utgiftsgodtgjoerelse",
                    )
                )
            if diett_taxable.get(code, ZERO) > ZERO:
                inntekter.append(
                    AmeldingInntekt(
                        beskrivelse=code,
                        beloep=diett_taxable[code],
                        utloeser_arbeidsgiveravgift=True,
                        inngaar_i_feriepengegrunnlag=False,
                        trekkpliktig=True,
                        fordel="utgiftsgodtgjoerelse",
                    )
                )
        if nattillegg_tax_free > ZERO:
            inntekter.append(
                AmeldingInntekt(
                    beskrivelse="reiseNattillegg",
                    beloep=nattillegg_tax_free,
                    utloeser_arbeidsgiveravgift=False,
                    inngaar_i_feriepengegrunnlag=False,
                    trekkpliktig=False,
                    fordel="utgiftsgodtgjoerelse",
                )
            )
        if nattillegg_taxable > ZERO:
            inntekter.append(
                AmeldingInntekt(
                    beskrivelse="reiseNattillegg",
                    beloep=nattillegg_taxable,
                    utloeser_arbeidsgiveravgift=True,
                    inngaar_i_feriepengegrunnlag=False,
                    trekkpliktig=True,
                    fordel="utgiftsgodtgjoerelse",
                )
            )

        fnr_plain = pii.open_fnr(emp.fnr_encrypted, settings=settings) if include_fnr else None
        recipients.append(
            AmeldingInntektsmottaker(
                employee_id=emp.id,
                full_name=emp.full_name,
                fnr_masked=emp.fnr_masked,
                fnr_plain=fnr_plain,
                arbeidsforhold=af_items,
                inntekter=tuple(inntekter),
                # Negative value per Skatteetaten A-melding specification!
                forskuddstrekk=-sum_tax if sum_tax > ZERO else ZERO,
                extra_forskuddstrekk=min(sum_extra_tax, sum_tax) if sum_tax > ZERO else ZERO,
                gross_total=sum_gross,
                holiday_pay_payout=sum_holiday,
                otp_amount=sum_otp,
            )
        )

    if not recipients:
        findings.append(
            AmeldingFinding(
                code="ingen_ansatte_eller_lonn",
                blocking=True,
                message=(
                    (
                        f"There are neither active employments nor posted payroll runs for "
                        f"{period}. Post a payroll run or register an active employment "
                        "before submitting A-melding."
                    )
                    if en
                    else (
                        "Det finnes verken aktive arbeidsforhold eller bokførte lønnskjøringer "
                        f"for {period}. Bokfør en lønnskjøring eller registrer et aktivt "
                        "arbeidsforhold før du sender a-melding."
                    )
                ),
            )
        )
    elif not runs and not any(r.inntekter for r in recipients):
        findings.append(
            AmeldingFinding(
                code="ingen_bokfort_lonnskjoring",
                blocking=False,
                message=(
                    (
                        f"No posted payroll runs for {period}. The A-melding will be submitted "
                        "as a zero return with active employments only."
                    )
                    if en
                    else (
                        f"Ingen bokførte lønnskjøringer for {period}. A-meldingen vil bli sendt "
                        "som nullmelding med kun aktive arbeidsforhold."
                    )
                ),
            )
        )

    # Aggregate AGA per (zone, beregningsregel, rate) across posted runs in the period,
    # keeping gross wage/OTP bases separate for A02 XML (<loennOgGodtgjoerelse> +
    # <tilskuddOgPremieTilPensjon>) while deducting NAV refund AGA reductions from
    # net totals so A-melding matches ledger account 2770 (Dr 2770 / Cr 5400).
    # For Zone 1a (generelleNaeringer), replay YTD basis against the 850 000 kr
    # fribeløp cap so basis above 24 285 714.29 kr is emitted at 14.1 % instead of
    # 10.6 %, keeping A02 XML/JSON buckets reconciled with sumArbeidsgiveravgift.
    # Bucket tuple: [net_basis, net_amount, gross_wage_basis, gross_otp_basis].
    rate_quant = Decimal("0.0001")
    has_zone_1a_general = any(
        run.aga_zone == "1a" and run.aga_beregningsregel == "generelleNaeringer" for run in runs
    )
    running_1a_basis = ZERO
    if has_zone_1a_general:
        prior_1a = await db.scalar(
            select(func.coalesce(func.sum(PayrollRunLine.aga_basis), ZERO))
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.month < month,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRun.aga_zone == "1a",
                PayrollRun.aga_beregningsregel == "generelleNaeringer",
            )
        )
        running_1a_basis = Decimal(str(prior_1a or ZERO))

    aga_buckets: dict[tuple[str, str, Decimal], list[Decimal]] = {}

    def _add_aga_bucket(
        zone: str,
        rule: str,
        rate: Decimal,
        net_basis: Decimal,
        net_amount: Decimal,
        wage_basis: Decimal,
        otp_basis: Decimal,
    ) -> None:
        key = (zone, rule, rate.quantize(rate_quant))
        bucket = aga_buckets.setdefault(key, [ZERO, ZERO, ZERO, ZERO])
        bucket[0] += net_basis
        bucket[1] += net_amount
        bucket[2] += wage_basis
        bucket[3] += otp_basis

    for run in runs:
        is_1a_general = run.aga_zone == "1a" and run.aga_beregningsregel == "generelleNaeringer"
        for ln in run.lines:
            wage_basis = ln.aga_basis - ln.otp_amount
            otp_basis = ln.otp_amount
            if is_1a_general:
                calc = aga.compute_aga(
                    ln.aga_basis,
                    zone="1a",
                    year=year,
                    beregningsregel="generelleNaeringer",
                    ytd_zone_1a_basis=running_1a_basis,
                )
                running_1a_basis += ln.aga_basis
                if calc.high_basis == ZERO:
                    _add_aga_bucket(
                        run.aga_zone,
                        run.aga_beregningsregel,
                        calc.nominal_rate,
                        ln.aga_basis,
                        ln.aga_amount,
                        wage_basis,
                        otp_basis,
                    )
                elif calc.low_basis == ZERO:
                    _add_aga_bucket(
                        run.aga_zone,
                        run.aga_beregningsregel,
                        calc.high_rate,
                        ln.aga_basis,
                        ln.aga_amount,
                        wage_basis,
                        otp_basis,
                    )
                else:
                    if ln.aga_basis > ZERO:
                        low_wage = min(max(ZERO, wage_basis), calc.low_basis)
                        low_otp = calc.low_basis - low_wage
                        high_wage = wage_basis - low_wage
                        high_otp = otp_basis - low_otp
                    else:
                        high_wage = calc.high_basis
                        high_otp = ZERO
                        low_wage = wage_basis - high_wage
                        low_otp = otp_basis
                    low_amt = quantize_money(calc.low_basis * calc.nominal_rate)
                    high_amt = quantize_money(ln.aga_amount - low_amt)
                    _add_aga_bucket(
                        run.aga_zone,
                        run.aga_beregningsregel,
                        calc.nominal_rate,
                        calc.low_basis,
                        low_amt,
                        low_wage,
                        low_otp,
                    )
                    _add_aga_bucket(
                        run.aga_zone,
                        run.aga_beregningsregel,
                        calc.high_rate,
                        calc.high_basis,
                        high_amt,
                        high_wage,
                        high_otp,
                    )
            else:
                _add_aga_bucket(
                    run.aga_zone,
                    run.aga_beregningsregel,
                    run.aga_rate,
                    ln.aga_basis,
                    ln.aga_amount,
                    wage_basis,
                    otp_basis,
                )

    nav_aga_buckets: dict[tuple[str, str, Decimal], list[Decimal]] = {}
    for nav_claim in nav_claims:
        nav_basis = nav_claim.refund_amount + nav_claim.feriepenger_refund_amount
        nav_amt = nav_claim.aga_refund_amount
        if nav_basis == ZERO and nav_amt == ZERO:
            continue
        nav_key = (
            payroll_settings.aga_zone,
            payroll_settings.aga_beregningsregel,
            nav_claim.aga_rate.quantize(rate_quant),
        )
        nb = nav_aga_buckets.setdefault(nav_key, [ZERO, ZERO])
        nb[0] += nav_basis
        nb[1] += nav_amt

        ab = aga_buckets.setdefault(nav_key, [ZERO, ZERO, ZERO, ZERO])
        ab[0] -= nav_basis
        ab[1] -= nav_amt

    aga_lines: list[AmeldingAgaLine] = []
    if aga_buckets:
        for (zone, rule, rate), (basis, amount, wage_basis, otp_basis) in sorted(
            aga_buckets.items()
        ):
            aga_lines.append(
                AmeldingAgaLine(
                    sone=zone,
                    beregningsregel=rule,
                    sats=rate,
                    avgiftsgrunnlag=basis,
                    beregnet_avgift=amount,
                    wage_aga_basis=wage_basis,
                    otp_aga_basis=otp_basis,
                )
            )
    else:
        default_rate = aga.aga_rate(
            payroll_settings.aga_zone,
            year=year,
            beregningsregel=payroll_settings.aga_beregningsregel,
        )
        aga_lines.append(
            AmeldingAgaLine(
                sone=payroll_settings.aga_zone,
                beregningsregel=payroll_settings.aga_beregningsregel,
                sats=default_rate,
                avgiftsgrunnlag=ZERO,
                beregnet_avgift=ZERO,
                wage_aga_basis=ZERO,
                otp_aga_basis=ZERO,
            )
        )

    nav_refund_aga_lines = tuple(
        AmeldingNavRefundAgaLine(
            sone=zone,
            sats=rate,
            avgiftsgrunnlag=basis,
            refundert_avgift=amount,
            beregningsregel=rule,
        )
        for (zone, rule, rate), (basis, amount) in sorted(nav_aga_buckets.items())
    )
    nav_refund_aga_basis = sum((n.avgiftsgrunnlag for n in nav_refund_aga_lines), ZERO)
    nav_refund_aga_amount = sum((n.refundert_avgift for n in nav_refund_aga_lines), ZERO)

    payday_tax_buckets: dict[date, Decimal] = {}
    for run in runs:
        run_tax = sum((ln.forskuddstrekk for ln in run.lines), ZERO)
        if run_tax > ZERO:
            payday_tax_buckets[run.payday] = payday_tax_buckets.get(run.payday, ZERO) + run_tax
    forskuddstrekk_by_payday = tuple(
        AmeldingPaydayWithholding(payday=pd, amount=amt)
        for pd, amt in sorted(payday_tax_buckets.items())
    )

    total_gross = sum((r.gross_total for r in recipients), ZERO)
    total_tax = sum((-r.forskuddstrekk for r in recipients), ZERO)
    total_aga_basis = sum((a.avgiftsgrunnlag for a in aga_lines), ZERO)
    total_aga = sum((a.beregnet_avgift for a in aga_lines), ZERO)
    total_otp = sum((r.otp_amount for r in recipients), ZERO)

    latest_payday = max((run.payday for run in runs), default=None)
    expected_tax_due = aga.forskuddstrekk_due_date(latest_payday) if latest_payday else None
    expected_aga_due = aga.bimonthly_aga_due_date(year, month)

    return AmeldingPayload(
        company_id=company.id,
        company_name=company.name,
        year=year,
        month=month,
        period=period,
        opplysningspliktig_orgnr=company.orgnr,
        virksomhet_orgnr=virksomhet_orgnr,
        run_ids=tuple(run.id for run in runs),
        inntektsmottakere=tuple(recipients),
        arbeidsgiveravgift=tuple(aga_lines),
        nav_refund_aga_lines=nav_refund_aga_lines,
        nav_refund_aga_basis=nav_refund_aga_basis,
        nav_refund_aga_amount=nav_refund_aga_amount,
        total_gross=total_gross,
        total_forskuddstrekk=total_tax,
        total_aga_basis=total_aga_basis,
        total_aga=total_aga,
        total_otp=total_otp,
        expected_forskuddstrekk_due_date=expected_tax_due,
        expected_aga_due_date=expected_aga_due,
        payment_account=aga.SKATTEETATEN_PAYMENT_ACCOUNT,
        findings=tuple(findings),
        forskuddstrekk_by_payday=forskuddstrekk_by_payday,
    )
