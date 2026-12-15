"""Weekly/monthly timeline bucketing, minimum balance walk, and liquidity warnings."""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.likviditet.service.types import (
    _MONTH_NAMES_NB,
    LIVE_BANK_DIFF_WARNING_THRESHOLD,
    OVERDUE_RECEIVABLES_WARNING_THRESHOLD,
    CashForecastEvent,
    CashForecastPoint,
    _kroner,
    _next_month,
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
) -> tuple[str, ...]:
    """Generate plain Norwegian Bokmål liquidity warnings."""
    warnings: list[str] = []
    if missing_live_balance_warning:
        warnings.append(
            "Ingen sanntidssaldo i NOK fra bankkobling (PSD2) er tilgjengelig ennå. "
            "Prognosen starter fra bokført saldo i hovedboken."
        )
    if goes_negative:
        date_str = lowest_balance_date.strftime("%d.%m.%Y")
        if opening_balance < ZERO:
            warnings.append(
                f"Nåværende banksaldo er allerede negativ ({_kroner(opening_balance)} kr), og "
                f"laveste forventede saldo i perioden er {_kroner(lowest_balance)} kr ({date_str})."
            )
        else:
            warnings.append(
                f"Forventet banksaldo går under 0 kr og når {_kroner(lowest_balance)} kr den "
                f"{date_str}. Følg opp utestående kundefordringer eller planlegg likviditetsbuffer "
                "i god tid."
            )

    if overdue_receivables_total >= OVERDUE_RECEIVABLES_WARNING_THRESHOLD or (
        overdue_receivables_total > ZERO and goes_negative
    ):
        warnings.append(
            f"Du har {_kroner(overdue_receivables_total)} kr i forfalte kundefordringer som "
            "ikke er medregnet i prognosen. Følg opp innbetalingene eller send purring under "
            "Faktura."
        )

    if overdue_payables_total > ZERO:
        warnings.append(
            f"Du har {_kroner(overdue_payables_total)} kr i forfalte utbetalinger som ikke er "
            "registrert betalt ennå. Disse kommer i tillegg til utbetalingene i prognosen."
        )

    if (
        live_booked_total is not None
        and gl_vs_live_bank_diff is not None
        and abs(gl_vs_live_bank_diff) >= LIVE_BANK_DIFF_WARNING_THRESHOLD
    ):
        warnings.append(
            f"Bokført saldo i banken ({_kroner(live_booked_total)} kr) avviker fra hovedbokens "
            f"banksaldo ({_kroner(gl_opening_balance)} kr) med {_kroner(gl_vs_live_bank_diff)} kr. "
            "Kontroller uavstemte bevegelser under Bankavstemming."
        )

    if pending_psd2_payments_count > 0:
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

    return tuple(warnings)
