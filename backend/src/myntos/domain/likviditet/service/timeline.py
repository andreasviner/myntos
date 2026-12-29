"""Weekly/monthly timeline bucketing, minimum balance walk, and liquidity warnings."""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from myntos.core.i18n import is_english
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.likviditet.service.types import (
    _MONTH_NAMES_NB,
    LIVE_BANK_DIFF_WARNING_THRESHOLD,
    OVERDUE_RECEIVABLES_WARNING_THRESHOLD,
    CashForecastEvent,
    CashForecastPoint,
    _date_en,
    _kroner,
    _next_month,
    _nok_en,
)


def _build_weekly_points(
    opening_balance: Decimal,
    as_of: date,
    horizon_end: date,
    events: list[CashForecastEvent],
) -> tuple[CashForecastPoint, ...]:
    """Partition ``[as_of, horizon_end]`` into contiguous ISO week buckets."""
    by_date: dict[date, list[CashForecastEvent]] = defaultdict(list)
    for event in events:
        by_date[event.event_date].append(event)

    spans_years = as_of.isocalendar().year != horizon_end.isocalendar().year
    points: list[CashForecastPoint] = []
    running = opening_balance
    cursor = as_of

    while cursor <= horizon_end:
        days_to_sunday = 6 - cursor.weekday()
        bucket_end = min(horizon_end, cursor + timedelta(days=days_to_sunday))
        iso = cursor.isocalendar()
        period = f"{iso.year}-W{iso.week:02d}"
        label = f"Uke {iso.week} ({iso.year})" if spans_years else f"Uke {iso.week}"

        inflows = ZERO
        outflows = ZERO
        count = 0
        day = cursor
        while day <= bucket_end:
            for ev in by_date.get(day, ()):
                count += 1
                if ev.amount >= ZERO:
                    inflows += ev.amount
                else:
                    outflows += -ev.amount
            day += timedelta(days=1)

        net = inflows - outflows
        closing = running + net
        points.append(
            CashForecastPoint(
                period=period,
                label=label,
                start_date=cursor,
                end_date=bucket_end,
                opening_balance=running,
                inflows=inflows,
                outflows=outflows,
                net_change=net,
                closing_balance=closing,
                event_count=count,
            )
        )
        running = closing
        cursor = bucket_end + timedelta(days=1)

    return tuple(points)


def _build_monthly_points(
    opening_balance: Decimal,
    as_of: date,
    horizon_end: date,
    events: list[CashForecastEvent],
) -> tuple[CashForecastPoint, ...]:
    """Partition ``[as_of, horizon_end]`` into contiguous calendar month buckets."""
    by_ym: dict[tuple[int, int], list[CashForecastEvent]] = defaultdict(list)
    for event in events:
        by_ym[(event.event_date.year, event.event_date.month)].append(event)

    points: list[CashForecastPoint] = []
    running = opening_balance
    yr, mo = as_of.year, as_of.month

    while date(yr, mo, 1) <= horizon_end:
        bucket_start = as_of if (yr == as_of.year and mo == as_of.month) else date(yr, mo, 1)
        last_dom = date(yr, mo, calendar.monthrange(yr, mo)[1])
        bucket_end = min(horizon_end, last_dom)

        inflows = ZERO
        outflows = ZERO
        bucket_events = by_ym.get((yr, mo), [])
        for ev in bucket_events:
            if ev.amount >= ZERO:
                inflows += ev.amount
            else:
                outflows += -ev.amount

        net = inflows - outflows
        closing = running + net
        points.append(
            CashForecastPoint(
                period=f"{yr:04d}-{mo:02d}",
                label=f"{_MONTH_NAMES_NB[mo - 1]} {yr}",
                start_date=bucket_start,
                end_date=bucket_end,
                opening_balance=running,
                inflows=inflows,
                outflows=outflows,
                net_change=net,
                closing_balance=closing,
                event_count=len(bucket_events),
            )
        )
        running = closing
        yr, mo = _next_month(yr, mo)

    return tuple(points)


def _lowest_daily_balance(
    opening_balance: Decimal,
    as_of: date,
    events: list[CashForecastEvent],
) -> tuple[Decimal, date]:
    """Walk daily netted cash flows to find the exact minimum projected balance and date."""
    by_date: dict[date, Decimal] = defaultdict(lambda: ZERO)
    for ev in events:
        by_date[ev.event_date] += ev.amount

    running = opening_balance
    lowest = opening_balance
    lowest_date = as_of

    for day in sorted(by_date):
        running += by_date[day]
        if running < lowest:
            lowest = running
            lowest_date = day

    return quantize_money(lowest), lowest_date


def _build_warnings(
    *,
    opening_balance: Decimal,
    gl_opening_balance: Decimal,
    lowest_balance: Decimal,
    lowest_balance_date: date,
    goes_negative: bool,
    overdue_receivables_total: Decimal,
    overdue_payables_total: Decimal,
    live_booked_total: Decimal | None = None,
    gl_vs_live_bank_diff: Decimal | None = None,
    pending_psd2_payments_count: int = 0,
    pending_psd2_payments_total: Decimal = ZERO,
    missing_live_balance_warning: bool = False,
    provisional_years: tuple[int, ...] = (),
    latest_rates_year: int | None = None,
    missing_fx_currencies: tuple[str, ...] = (),
) -> tuple[str, ...]:
    """Generate plain liquidity warnings in Norwegian Bokmål or English."""
    en = is_english()
    warnings: list[str] = []
    if missing_live_balance_warning:
        warnings.append(
            (
                "No NOK balance from a connected bank is available yet. "
                "The forecast starts from the posted general ledger balance."
            )
            if en
            else (
                "Ingen saldo i NOK fra en tilkoblet bank er tilgjengelig ennå. "
                "Prognosen starter fra bokført saldo i hovedboken."
            )
        )
    if goes_negative:
        date_str = _date_en(lowest_balance_date) if en else lowest_balance_date.strftime("%d.%m.%Y")
        if opening_balance < ZERO:
            warnings.append(
                (
                    f"Current bank balance is already negative ({_nok_en(opening_balance)}), and "
                    f"the lowest projected balance in the period is {_nok_en(lowest_balance)} "
                    f"({date_str})."
                )
                if en
                else (
                    f"Nåværende banksaldo er allerede negativ ({_kroner(opening_balance)} kr), og "
                    f"laveste forventede saldo i perioden er {_kroner(lowest_balance)} kr "
                    f"({date_str})."
                )
            )
        else:
            warnings.append(
                (
                    f"Projected bank balance drops below NOK 0, reaching {_nok_en(lowest_balance)} "
                    f"on {date_str}. Follow up on unpaid customer invoices or plan a cash buffer "
                    "in good time."
                )
                if en
                else (
                    f"Forventet banksaldo går under 0 kr og når {_kroner(lowest_balance)} kr den "
                    f"{date_str}. Følg opp utestående kundefordringer eller planlegg "
                    "likviditetsbuffer i god tid."
                )
            )

    if overdue_receivables_total >= OVERDUE_RECEIVABLES_WARNING_THRESHOLD or (
        overdue_receivables_total > ZERO and goes_negative
    ):
        warnings.append(
            (
                f"You have {_nok_en(overdue_receivables_total)} in overdue customer receivables "
                "not included in the forecast. Follow up on payments or send a reminder under "
                "Invoices."
            )
            if en
            else (
                f"Du har {_kroner(overdue_receivables_total)} kr i forfalte kundefordringer som "
                "ikke er medregnet i prognosen. Følg opp innbetalingene eller send purring under "
                "Faktura."
            )
        )

    if overdue_payables_total > ZERO:
        warnings.append(
            (
                f"You have {_nok_en(overdue_payables_total)} in overdue outgoing payments not yet "
                "recorded as paid. These come in addition to the outflows in the forecast."
            )
            if en
            else (
                f"Du har {_kroner(overdue_payables_total)} kr i forfalte utbetalinger som ikke er "
                "registrert betalt ennå. Disse kommer i tillegg til utbetalingene i prognosen."
            )
        )

    if (
        live_booked_total is not None
        and gl_vs_live_bank_diff is not None
        and abs(gl_vs_live_bank_diff) >= LIVE_BANK_DIFF_WARNING_THRESHOLD
    ):
        warnings.append(
            (
                f"Booked bank balance ({_nok_en(live_booked_total)}) differs from general ledger "
                f"bank balance ({_nok_en(gl_opening_balance)}) by "
                f"{_nok_en(gl_vs_live_bank_diff)}. Check unmatched transactions under Bank "
                "reconciliation."
            )
            if en
            else (
                f"Bokført saldo i banken ({_kroner(live_booked_total)} kr) avviker fra "
                f"hovedbokens banksaldo ({_kroner(gl_opening_balance)} kr) med "
                f"{_kroner(gl_vs_live_bank_diff)} kr. Kontroller uavstemte bevegelser under "
                "Bankavstemming."
            )
        )

    if pending_psd2_payments_count > 0:
        if en:
            noun = (
                "pending PSD2 payment"
                if pending_psd2_payments_count == 1
                else "pending PSD2 payments"
            )
            if pending_psd2_payments_total > ZERO:
                warnings.append(
                    f"You have {pending_psd2_payments_count} {noun} totalling "
                    f"{_nok_en(pending_psd2_payments_total)} awaiting approval or processing "
                    "at the bank."
                )
            else:
                warnings.append(
                    f"You have {pending_psd2_payments_count} {noun} awaiting approval or "
                    "processing at the bank."
                )
        else:
            noun = (
                "ventende PSD2-betaling"
                if pending_psd2_payments_count == 1
                else "ventende PSD2-betalinger"
            )
            if pending_psd2_payments_total > ZERO:
                warnings.append(
                    f"Du har {pending_psd2_payments_count} {noun} på til sammen "
                    f"{_kroner(pending_psd2_payments_total)} kr som venter på godkjenning eller "
                    "behandling i banken."
                )
            else:
                warnings.append(
                    f"Du har {pending_psd2_payments_count} {noun} som venter på godkjenning eller "
                    "behandling i banken."
                )

    if provisional_years:
        years_label = ", ".join(str(yr) for yr in provisional_years)
        ref_year = latest_rates_year if latest_rates_year is not None else provisional_years[0] - 1
        warnings.append(
            (
                f"Projected payroll, withholding tax, and employer's national insurance for "
                f"{years_label} use provisional {ref_year} tax tables and rates until official "
                "rates are enacted."
            )
            if en
            else (
                f"Beregnet lønn, forskuddstrekk og arbeidsgiveravgift for {years_label} bruker "
                f"foreløpige skattesatser og trekktabeller fra {ref_year} inntil nye satser er "
                "vedtatt."
            )
        )

    if missing_fx_currencies:
        currencies_label = ", ".join(missing_fx_currencies)
        warnings.append(
            (
                f"Active recurring invoice templates in {currencies_label} have no available "
                "exchange rate and are excluded from the NOK forecast."
            )
            if en
            else (
                f"Aktive faste fakturaer i {currencies_label} mangler tilgjengelig valutakurs "
                "og er ikke medregnet i NOK-prognosen."
            )
        )

    return tuple(warnings)
