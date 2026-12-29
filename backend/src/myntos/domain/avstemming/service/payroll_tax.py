"""Checks 5 & 6: Payroll / A-melding / holiday pay and Tax / Skatteetaten claims."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.amelding import service as amelding_service
from myntos.domain.avstemming import skatt_booking
from myntos.domain.avstemming.service.balances import _cumulative_balances
from myntos.domain.avstemming.service.types import (
    CheckStatus,
    DetailMetric,
    PayrollCheckDetails,
    ReconciliationCheck,
    TaxCheckDetails,
    _cr_minus_dr,
)
from myntos.domain.avstemming.skatt_booking import format_nok as _fmt_nok
from myntos.domain.ledger.chart import (
    AGA_PAYABLE_ACCOUNT,
    HOLIDAY_PAY_PAYABLE_ACCOUNT,
    OPENING_JOURNAL_ID,
    SALARY_EXPENSE_ACCOUNT,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import (
    Employee,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollVariableLine,
)
from myntos.domain.skatt import krav as krav_service
from myntos.domain.skatt.krav import KravOversikt


async def _payroll_gross_accounts(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    month_to: int,
) -> tuple[str, ...]:
    """Return the exact wage-expense account set summed by A-melding reconciliation.

    Mirrors :func:`myntos.amelding.reconcile.ledger_payroll_totals` (``5000``,
    ``5300``, ``5330``, plus any custom non-net-deduction variable-line GL
    accounts booked in posted runs for ``year`` through ``month_to``).
    """
    custom_gl_rows = list(
        await db.scalars(
            select(PayrollVariableLine.gl_account)
            .distinct()
            .join(PayrollRunLine, PayrollRunLine.id == PayrollVariableLine.payroll_run_line_id)
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.month >= 1,
                PayrollRun.month <= month_to,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollVariableLine.is_net_deduction.is_(False),
                PayrollVariableLine.gl_account.is_not(None),
            )
        )
    )
    return tuple(
        sorted(
            {SALARY_EXPENSE_ACCOUNT, "5300", "5330"}
            | {
                acc.strip()
                for acc in custom_gl_rows
                if acc
                and acc.strip()
                and acc.strip() not in (WITHHOLDING_TAX_ACCOUNT, AGA_PAYABLE_ACCOUNT)
            }
        )
    )


async def _check_payroll(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    as_of: date,
    gl_5000_ytd: Decimal,
    closing_2600: Decimal,
    closing_2770: Decimal,
    closing_2940: Decimal,
) -> tuple[ReconciliationCheck, PayrollCheckDetails]:
    payroll_accounts = (
        SALARY_EXPENSE_ACCOUNT,
        WITHHOLDING_TAX_ACCOUNT,
        AGA_PAYABLE_ACCOUNT,
        HOLIDAY_PAY_PAYABLE_ACCOUNT,
    )
    employee_count = int(
        await db.scalar(select(func.count(Employee.id)).where(Employee.company_id == company.id))
        or 0
    )
    run_count = int(
        await db.scalar(
            select(func.count(PayrollRun.id)).where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRun.payday <= as_of,
            )
        )
        or 0
    )

    has_any_balance = any(
        val != ZERO for val in (gl_5000_ytd, closing_2600, closing_2770, closing_2940)
    )
    if employee_count == 0 and run_count == 0 and not has_any_balance:
        details = PayrollCheckDetails(
            relevant=False,
            employee_count=0,
            posted_run_count=0,
            source="innsendte_ameldinger",
            reported_gross=ZERO,
            reported_forskuddstrekk=ZERO,
            reported_aga=ZERO,
            ledger_5000=ZERO,
            ledger_2600_lonn=ZERO,
            ledger_2770_lonn=ZERO,
            closing_2600=ZERO,
            closing_2770=ZERO,
            closing_2940=ZERO,
            expected_2940=ZERO,
            diff_gross=ZERO,
            diff_forskuddstrekk=ZERO,
            diff_aga=ZERO,
            diff_2940=ZERO,
        )
        return (
            ReconciliationCheck(
                code="lonn",
                title="Lønn, skattetrekk, AGA og feriepenger",
                status="ikke_relevant",
                accounts=payroll_accounts,
                gl_balance=ZERO,
                reference_balance=ZERO,
                difference=ZERO,
                summary="Ingen ansatte eller lønnsføringer registrert for selskapet.",
                drilldown_href="/amelding/",
                drilldown_label="Gå til A-melding",
                metrics=(DetailMetric("Ansatte", "0"),),
            ),
            details,
        )

    rec, _ = await amelding_service.get_reconciliation(
        db, company=company, year=year, month_from=1, month_to=as_of.month
    )

    # Feriepenger accrual reconciliation: IB on 2940 + cumulative net accruals
    # from posted PayrollRuns up to as_of vs. GL closing balance on 2940.
    ib_balances = await _cumulative_balances(
        db,
        company,
        as_of=as_of,
        account_numbers=(HOLIDAY_PAY_PAYABLE_ACCOUNT,),
        journal_id=OPENING_JOURNAL_ID,
    )
    ib_2940 = _cr_minus_dr(ib_balances, HOLIDAY_PAY_PAYABLE_ACCOUNT)

    fp_accrued_raw, fp_paid_raw = (
        await db.execute(
            select(
                func.coalesce(func.sum(PayrollRun.total_feriepenger_accrued), ZERO),
                func.coalesce(func.sum(PayrollRun.total_holiday_pay_payout), ZERO),
            ).where(
                PayrollRun.company_id == company.id,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRun.payday <= as_of,
            )
        )
    ).one()
    fp_adj = await lonn_service.standing_feriepenger_adjustment_total(db, company, up_to=as_of)
    fp_accrued = (Decimal(str(fp_accrued_raw)) + fp_adj).quantize(ORE)
    fp_paid = Decimal(str(fp_paid_raw)).quantize(ORE)
    expected_2940 = (ib_2940 + fp_accrued - fp_paid).quantize(ORE)
    diff_2940 = (closing_2940 - expected_2940).quantize(ORE)

    issues = list(rec.discrepancies)
    manual_5000_diff = (gl_5000_ytd - rec.ledger_5000).quantize(ORE)
    if manual_5000_diff != ZERO:
        issues.append(
            f"Konto 5000 har {_fmt_nok(manual_5000_diff)} ført utenfor LONN-journalen "
            f"(totalt {_fmt_nok(gl_5000_ytd)} mot LONN {_fmt_nok(rec.ledger_5000)})."
        )
    if diff_2940 != ZERO:
        issues.append(
            f"Avvik på 2940 Skyldige feriepenger: hovedbok viser {_fmt_nok(closing_2940)} "
            f"mot opptjente feriepenger fra lønn {_fmt_nok(expected_2940)} "
            f"(differanse {_fmt_nok(diff_2940)})."
        )

    is_ok = rec.is_balanced and diff_2940 == ZERO and manual_5000_diff == ZERO
    status: CheckStatus = "avstemt" if is_ok else "avvik"
    source_label = "A07 avstemmingsrapport" if rec.source == "a07" else "Innsendte a-meldinger"
    if is_ok:
        summary = (
            f"Lønn (5000), forskuddstrekk (2600), AGA (2770) og feriepenger (2940) "
            f"stemmer med {source_label.lower()} per {as_of:%d.%m.%Y}."
        )
    else:
        summary = issues[0]

    # Headline reconciliation numbers: total gross 5000 vs reported gross.
    headline_diff = (gl_5000_ytd - rec.reported_gross).quantize(ORE)

    details = PayrollCheckDetails(
        relevant=True,
        employee_count=employee_count,
        posted_run_count=run_count,
        source=rec.source,
        reported_gross=rec.reported_gross,
        reported_forskuddstrekk=rec.reported_forskuddstrekk,
        reported_aga=rec.reported_aga,
        ledger_5000=rec.ledger_5000,
        ledger_2600_lonn=rec.ledger_2600,
        ledger_2770_lonn=rec.ledger_2770,
        closing_2600=closing_2600,
        closing_2770=closing_2770,
        closing_2940=closing_2940,
        expected_2940=expected_2940,
        diff_gross=rec.diff_gross,
        diff_forskuddstrekk=rec.diff_forskuddstrekk,
        diff_aga=rec.diff_aga,
        diff_2940=diff_2940,
    )
    check = ReconciliationCheck(
        code="lonn",
        title="Lønn, skattetrekk, AGA og feriepenger",
        status=status,
        accounts=payroll_accounts,
        gl_balance=gl_5000_ytd,
        reference_balance=rec.reported_gross,
        difference=headline_diff,
        summary=summary,
        drilldown_href="/amelding/",
        drilldown_label="Gå til A-melding",
        metrics=(
            DetailMetric("Kilde", source_label),
            DetailMetric("5000 Bruttolønn (hovedbok)", _fmt_nok(gl_5000_ytd), gl_5000_ytd),
            DetailMetric(
                "Innrapportert bruttolønn",
                _fmt_nok(rec.reported_gross),
                rec.reported_gross,
            ),
            DetailMetric("2600 Forskuddstrekk (saldo)", _fmt_nok(closing_2600), closing_2600),
            DetailMetric("2770 Skyldig AGA (saldo)", _fmt_nok(closing_2770), closing_2770),
            DetailMetric(
                "2940 Skyldige feriepenger (hovedbok)",
                _fmt_nok(closing_2940),
                closing_2940,
            ),
            DetailMetric(
                "Opptjente feriepenger (lønn)",
                _fmt_nok(expected_2940),
                expected_2940,
            ),
        ),
        issues=tuple(issues),
    )
    return check, details


async def _check_tax(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    as_of: date,
    today: date,
    tax_balances: skatt_booking.TaxBalancesSnapshot,
    include_skatteetaten: bool,
) -> tuple[ReconciliationCheck, TaxCheckDetails]:
    form = (company.organisation_form or "").strip().upper() or None
    is_enk = form == "ENK"
    bal_2500 = tax_balances.account_2500_provision
    bal_2540 = tax_balances.account_2540_advance_tax
    net_tax_gl = tax_balances.net_payable

    krav: KravOversikt | None = None
    if include_skatteetaten:
        # Stay within Skatteetaten's 365-inclusive-day payment window even in leap years.
        krav_from = min(
            as_of,
            max(date(year, 1, 1), as_of - timedelta(days=krav_service.MAX_RANGE_DAYS - 1)),
        )
        krav = await krav_service.fetch_for_company(
            db,
            company=company,
            today=today,
            fra_dato=krav_from,
            til_dato=as_of,
        )

    metrics: list[DetailMetric] = [
        DetailMetric("2500 Betalbar skatt, ikke fastsatt", _fmt_nok(bal_2500), bal_2500),
        DetailMetric("2540 Forskuddsskatt (innbetalt)", _fmt_nok(bal_2540), bal_2540),
        DetailMetric("Netto skattebalanse (2500 - 2540)", _fmt_nok(net_tax_gl), net_tax_gl),
    ]
    issues: list[str] = []
    # Zero open claims in an incomplete answer is not a tax account in order.
    incomplete = krav is not None and krav.tilgjengelig and not krav.aapne_krav_komplett
    # Skatteetaten gives the open claims as they stand now, for no other date.
    is_past = as_of < today
    dated = f" Kravene er slik de står i dag, ikke per {as_of:%d.%m.%Y}." if is_past else ""

    if krav is not None:
        if krav.tilgjengelig:
            suffix = " (ikke fullstendig)" if incomplete else ""
            metrics.extend(
                [
                    DetailMetric(
                        f"Skatteetaten utestående krav{suffix}",
                        _fmt_nok(krav.sum_utestaaende),
                        krav.sum_utestaaende,
                    ),
                    DetailMetric(
                        f"Skatteetaten forfalt{suffix}",
                        _fmt_nok(krav.sum_forfalt),
                        krav.sum_forfalt,
                    ),
                    DetailMetric(
                        f"Skatteetaten til gode{suffix}",
                        _fmt_nok(krav.sum_tilgode),
                        krav.sum_tilgode,
                    ),
                    DetailMetric(
                        f"Skatteetaten netto saldo{suffix}",
                        _fmt_nok(krav.netto_saldo),
                        krav.netto_saldo,
                    ),
                ]
            )
        if krav.status_melding and (incomplete or not krav.tilgjengelig):
            issues.append(krav.status_melding)

    status: CheckStatus
    summary: str
    reference_balance: Decimal | None = None
    diff: Decimal | None = None

    if is_enk:
        if bal_2500 != ZERO or bal_2540 != ZERO:
            status = "avvik"
            issue = (
                "Enkeltpersonforetak skal ikke ha saldo på 2500/2540. Privat skatt for ENK "
                "føres mot 2060 Privatkonto."
            )
            issues.insert(0, issue)
            summary = issue
        elif krav is not None and not krav.tilgjengelig:
            status = "mangler_grunnlag"
            summary = krav.status_melding or "Klarte ikke å hente krav fra Skatteetaten."
        elif krav is not None and krav.tilgjengelig:
            reference_balance = None if incomplete else krav.netto_saldo
            if krav.sum_forfalt > ZERO:
                status = "avvik"
                issue = (
                    f"Skatteetaten viser forfalte krav på {_fmt_nok(krav.sum_forfalt)} "
                    "(inkluderer eventuelle mva- og avgiftskrav)."
                )
                issues.append(issue)
                summary = f"{issue}{dated}"
            elif incomplete:
                status = "mangler_grunnlag"
                summary = krav.status_melding or "Oversikten fra Skatteetaten er ikke fullstendig."
            else:
                status = "avstemt"
                summary = (
                    "Ingen selskapsskatt på 2500/2540 (ENK), og Skatteetaten viser ingen "
                    f"forfalte krav.{dated}"
                )
        else:
            status = "ikke_relevant"
            summary = (
                "Enkeltpersonforetak fører ikke selskapsskatt på 2500/2540. Privat "
                "forskuddsskatt og restskatt føres mot 2060 Privatkonto."
            )
    elif bal_2540 < ZERO:
        status = "avvik"
        issue = (
            f"Konto 2540 Forskuddsskatt har negativ saldo ({_fmt_nok(bal_2540)}). "
            "Kontroller om forskuddsskatt er avregnet dobbelt."
        )
        issues.insert(0, issue)
        summary = issue
    elif krav is not None and not krav.tilgjengelig:
        status = "mangler_grunnlag"
        summary = (
            krav.status_melding or "Klarte ikke å hente åpne krav fra Skatteetaten akkurat nå."
        )
    elif krav is not None and krav.tilgjengelig:
        reference_balance = None if incomplete else krav.netto_saldo
        if not incomplete and not is_past:
            diff = (net_tax_gl - krav.netto_saldo).quantize(ORE)
        if krav.sum_forfalt > ZERO:
            status = "avvik"
            issue = (
                f"Skatteetaten viser forfalte krav på {_fmt_nok(krav.sum_forfalt)} "
                f"(utestående totalt {_fmt_nok(krav.sum_utestaaende)})."
            )
            issues.append(issue)
            summary = f"{issue}{dated}"
        elif incomplete:
            status = "mangler_grunnlag"
            summary = krav.status_melding or "Oversikten fra Skatteetaten er ikke fullstendig."
        else:
            status = "avstemt"
            summary = (
                f"Hovedbok viser 2500: {_fmt_nok(bal_2500)}, 2540: {_fmt_nok(bal_2540)}. "
                f"Skatteetaten viser {_fmt_nok(krav.netto_saldo)} netto uten forfalte krav."
                f"{dated}"
            )
    else:
        status = "avstemt"
        summary = (
            f"Saldo per {as_of:%d.%m.%Y}: 2500 {_fmt_nok(bal_2500)}, 2540 "
            f"{_fmt_nok(bal_2540)} (netto {_fmt_nok(net_tax_gl)}). "
            "Aktiver oppslag mot Skatteetaten eller føring av skatteoppgjør ved behov."
        )

    details = TaxCheckDetails(
        organisation_form=form,
        balance_2500=bal_2500,
        balance_2540=bal_2540,
        net_tax_gl=net_tax_gl,
        include_skatteetaten=include_skatteetaten,
        skatteetaten=krav,
    )
    check = ReconciliationCheck(
        code="skatt",
        title="Skatt og Skatteetaten (2500 / 2540)",
        status=status,
        accounts=("2500", "2540"),
        gl_balance=net_tax_gl,
        reference_balance=reference_balance,
        difference=diff,
        summary=summary,
        drilldown_href="/meldinger/",
        drilldown_label="Se krav hos Skatteetaten",
        metrics=tuple(metrics),
        issues=tuple(issues),
    )
    return check, details
