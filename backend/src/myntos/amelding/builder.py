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
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.amelding.errors import InvalidAmeldingDataError
from myntos.core.config import Settings
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn import aga, pii
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import (
    Employee,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
)


@dataclass(frozen=True)
class AmeldingArbeidsforhold:
    arbeidsforhold_id: str
    employment_type: str
    start_date: date
    end_date: date | None
    end_reason: str | None
    occupation_code: str
    fte_percent: Decimal
    hours_per_week: Decimal
    remuneration_type: str
    working_time_scheme: str


@dataclass(frozen=True)
class AmeldingInntekt:
    beskrivelse: str  # fastloenn | bonus | feriepenger | trekkILoennForFerie
    beloep: Decimal
    utloeser_arbeidsgiveravgift: bool
    inngaar_i_feriepengegrunnlag: bool
    trekkpliktig: bool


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
    gross_total: Decimal
    holiday_pay_payout: Decimal
    otp_amount: Decimal


@dataclass(frozen=True)
class AmeldingAgaLine:
    sone: str
    beregningsregel: str
    sats: Decimal
    avgiftsgrunnlag: Decimal
    beregnet_avgift: Decimal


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
    opplysningspliktig_orgnr: str
    virksomhet_orgnr: str | None
    run_ids: tuple[int, ...]
    inntektsmottakere: tuple[AmeldingInntektsmottaker, ...]
    arbeidsgiveravgift: tuple[AmeldingAgaLine, ...]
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

    @property
    def submittable(self) -> bool:
        return not any(f.blocking for f in self.findings)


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
    if not 2020 <= year <= 2100:
        raise InvalidAmeldingDataError(f"ugyldig år for a-melding: {year}")
    if not 1 <= month <= 12:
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
    all_employees = list(
        await db.scalars(
            select(Employee)
            .options(selectinload(Employee.employments))
            .where(Employee.company_id == company.id)
            .order_by(Employee.full_name, Employee.id)
        )
    )

    findings: list[AmeldingFinding] = []
    virksomhet_orgnr = payroll_settings.underenhet_orgnr
    if not virksomhet_orgnr:
        findings.append(
            AmeldingFinding(
                code="mangler_underenhet_orgnr",
                blocking=True,
                message=(
                    "Virksomhetsnummer (underenhet / bedriftsnummer) mangler i "
                    "lønnsinnstillingene. A-meldingen krever et 9-sifret virksomhetsnummer."
                ),
            )
        )

    # Aggregate posted payroll run lines by employee_id.
    lines_by_emp: dict[int, list[PayrollRunLine]] = {}
    for run in runs:
        for ln in run.lines:
            lines_by_emp.setdefault(ln.employee_id, []).append(ln)

    recipients: list[AmeldingInntektsmottaker] = []
    for emp in all_employees:
        active_employments = [
            e
            for e in emp.employments
            if e.start_date <= period_end and (e.end_date is None or e.end_date >= period_start)
        ]
        emp_lines = lines_by_emp.get(emp.id, [])
        if not active_employments and not emp_lines:
            continue

        af_items = tuple(
            AmeldingArbeidsforhold(
                arbeidsforhold_id=e.arbeidsforhold_id,
                employment_type=e.employment_type,
                start_date=e.start_date,
                end_date=e.end_date,
                end_reason=e.end_reason,
                occupation_code=e.occupation_code,
                fte_percent=e.fte_percent,
                hours_per_week=e.hours_per_week,
                remuneration_type=e.remuneration_type,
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
        sum_gross = sum((ln.gross_salary for ln in emp_lines), ZERO)
        sum_otp = sum((ln.otp_amount for ln in emp_lines), ZERO)

        inntekter: list[AmeldingInntekt] = []
        if sum_base > ZERO:
            inntekter.append(AmeldingInntekt("fastloenn", sum_base, True, True, True))
        if sum_bonus > ZERO:
            inntekter.append(AmeldingInntekt("bonus", sum_bonus, True, True, True))
        if sum_other > ZERO:
            inntekter.append(AmeldingInntekt("annet", sum_other, True, True, True))
        if sum_vac_ded > ZERO:
            inntekter.append(AmeldingInntekt("trekkILoennForFerie", -sum_vac_ded, True, True, True))
        if sum_holiday > ZERO:
            # Prior-year holiday pay triggers AGA, does not accrue new feriepenger,
            # and is exempt from withholding tax (except kildeskatt, handled in run).
            inntekter.append(AmeldingInntekt("feriepenger", sum_holiday, True, False, False))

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
                    f"Det finnes verken aktive arbeidsforhold eller bokførte lønnskjøringer for "
                    f"{period}. Bokfør en lønnskjøring eller registrer et aktivt arbeidsforhold "
                    "før du sender a-melding."
                ),
            )
        )
    elif not runs:
        findings.append(
            AmeldingFinding(
                code="ingen_bokfort_lonnskjoring",
                blocking=False,
                message=(
                    f"Ingen bokførte lønnskjøringer for {period}. A-meldingen vil bli sendt som "
                    "nullmelding med kun aktive arbeidsforhold."
                ),
            )
        )

    # Aggregate AGA per (zone, beregningsregel, rate) across posted runs in the period.
    aga_buckets: dict[tuple[str, str, Decimal], list[Decimal]] = {}
    for run in runs:
        key = (run.aga_zone, run.aga_beregningsregel, run.aga_rate)
        bucket = aga_buckets.setdefault(key, [ZERO, ZERO])
        for ln in run.lines:
            bucket[0] += ln.aga_basis
            bucket[1] += ln.aga_amount

    aga_lines: list[AmeldingAgaLine] = []
    if aga_buckets:
        for (zone, rule, rate), (basis, amount) in sorted(aga_buckets.items()):
            aga_lines.append(
                AmeldingAgaLine(
                    sone=zone,
                    beregningsregel=rule,
                    sats=rate,
                    avgiftsgrunnlag=basis,
                    beregnet_avgift=amount,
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
            )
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
        total_gross=total_gross,
        total_forskuddstrekk=total_tax,
        total_aga_basis=total_aga_basis,
        total_aga=total_aga,
        total_otp=total_otp,
        expected_forskuddstrekk_due_date=expected_tax_due,
        expected_aga_due_date=expected_aga_due,
        payment_account=aga.SKATTEETATEN_PAYMENT_ACCOUNT,
        findings=tuple(findings),
    )
