"""Norwegian Excel CSV export for Cash Flow Forecast (likviditetsprognose).

Reuses :mod:`myntos.domain.ledger.report_csv`'s UTF-8 BOM, semicolon delimiter,
comma decimal separator, CRLF line endings, and spreadsheet formula-injection
protection on untrusted free-text cells.
"""

from __future__ import annotations

from myntos.domain.ledger.models import Company
from myntos.domain.ledger.report_csv import (
    _company_header,
    _encode_csv,
    _fmt_amount,
    _fmt_date,
    _safe_text,
)
from myntos.domain.likviditet.service import CashForecast


def render_cash_forecast_csv(company: Company, forecast: CashForecast) -> bytes:
    """Export cash flow forecast KPIs, weekly/monthly timelines, and events as Norwegian CSV."""
    period_label = (
        f"{_fmt_date(forecast.as_of)} - {_fmt_date(forecast.horizon_end)} "
        f"({forecast.horizon_days} dager)"
    )
    rows = _company_header(company, "Likviditetsprognose", period_label)
    rows.append(
        [
            "Inkludert i prognosen",
            f"Faste fakturaer: {'Ja' if forecast.include_recurring else 'Nei'}",
            f"Lønn og AGA: {'Ja' if forecast.include_payroll else 'Nei'}",
            f"MVA: {'Ja' if forecast.include_mva else 'Nei'}",
        ]
    )
    rows.append([])

    # 1. KPI summary
    rows.append(["Nøkkeltall"])
    rows.append(["Post", "Beløp NOK", "Merknad"])
    opening_note = (
        f"Per {_fmt_date(forecast.as_of)} (saldo fra banken)"
        if forecast.opening_balance_source == "live_bank"
        else f"Per {_fmt_date(forecast.as_of)}"
    )
    rows.append(
        [
            "Nåværende banksaldo",
            _fmt_amount(forecast.opening_balance),
            opening_note,
        ]
    )
    rows.append(["Forventet inn", _fmt_amount(forecast.total_inflows), ""])
    rows.append(["Forventet ut", _fmt_amount(forecast.total_outflows), ""])
    rows.append(["Netto endring", _fmt_amount(forecast.net_change), ""])
    rows.append(
        [
            "Forventet sluttsaldo",
            _fmt_amount(forecast.ending_balance),
            f"Per {_fmt_date(forecast.horizon_end)}",
        ]
    )
    rows.append(
        [
            "Laveste forventede saldo",
            _fmt_amount(forecast.lowest_balance),
            f"Dato: {_fmt_date(forecast.lowest_balance_date)}",
        ]
    )
    rows.append(
        [
            "Forfalte kundefordringer (ikke i prognosen)",
            _fmt_amount(forecast.overdue_receivables_total),
            "",
        ]
    )
    rows.append(
        [
            "Forfalte utbetalinger (ikke i prognosen)",
            _fmt_amount(forecast.overdue_payables_total),
            "",
        ]
    )

    if forecast.cash_accounts:
        rows.append([])
        rows.append(["Bank- og kontantkontoer i åpningssaldo"])
        rows.append(["Konto", "Kontonavn", "Saldo NOK"])
        for acc in forecast.cash_accounts:
            rows.append(
                [
                    _safe_text(acc.account_number),
                    _safe_text(acc.description),
                    _fmt_amount(acc.balance),
                ]
            )

    if forecast.live_bank_accounts:
        rows.append([])
        rows.append(["Saldo fra tilkoblet bank"])
        rows.append(
            [
                "Kontonummer",
                "Kontonavn",
                "Valuta",
                "Saldo per",
                "Bokført saldo",
                "Disponibel saldo",
                "Samtykkestatus",
            ]
        )
        for live in forecast.live_bank_accounts:
            rows.append(
                [
                    _safe_text(live.account),
                    _safe_text(live.name),
                    _safe_text(live.currency),
                    _fmt_date(live.balance_date) if live.balance_date is not None else "",
                    _fmt_amount(live.booked_balance),
                    _fmt_amount(live.available_balance),
                    _safe_text(live.consent_status),
                ]
            )

    # 2. Weekly timeline
    rows.append([])
    rows.append(["Tidslinje per uke"])
    rows.append(
        [
            "Periode",
            "Fra",
            "Til",
            "Inngående saldo",
            "Inn",
            "Ut",
            "Netto",
            "Utgående saldo",
            "Antall poster",
        ]
    )
    for pt in forecast.weekly_points:
        rows.append(
            [
                _safe_text(pt.label),
                _fmt_date(pt.start_date),
                _fmt_date(pt.end_date),
                _fmt_amount(pt.opening_balance),
                _fmt_amount(pt.inflows),
                _fmt_amount(pt.outflows),
                _fmt_amount(pt.net_change),
                _fmt_amount(pt.closing_balance),
                str(pt.event_count),
            ]
        )

    # 3. Monthly timeline
    rows.append([])
    rows.append(["Tidslinje per måned"])
    rows.append(
        [
            "Måned",
            "Fra",
            "Til",
            "Inngående saldo",
            "Inn",
            "Ut",
            "Netto",
            "Utgående saldo",
            "Antall poster",
        ]
    )
    for pt in forecast.monthly_points:
        rows.append(
            [
                _safe_text(pt.label),
                _fmt_date(pt.start_date),
                _fmt_date(pt.end_date),
                _fmt_amount(pt.opening_balance),
                _fmt_amount(pt.inflows),
                _fmt_amount(pt.outflows),
                _fmt_amount(pt.net_change),
                _fmt_amount(pt.closing_balance),
                str(pt.event_count),
            ]
        )

    # 4. Chronological events with running balance
    rows.append([])
    rows.append(["Forventede hendelser"])
    rows.append(
        [
            "Dato",
            "Kategori",
            "Type",
            "Motpart",
            "Referanse",
            "Beskrivelse",
            "Valutanotat",
            "Beløp NOK",
            "Forventet saldo",
        ]
    )
    running = forecast.opening_balance
    for ev in forecast.events:
        running += ev.amount
        rows.append(
            [
                _fmt_date(ev.event_date),
                _safe_text(ev.category_label),
                "Beregnet" if ev.is_projected else "Bokført",
                _safe_text(ev.counterparty),
                _safe_text(ev.reference),
                _safe_text(ev.description),
                _safe_text(ev.currency_note),
                _fmt_amount(ev.amount),
                _fmt_amount(running),
            ]
        )

    # 5. Overdue items (separate)
    if forecast.overdue_items:
        rows.append([])
        rows.append(["Forfalte poster (ikke medregnet i åpningssaldo eller tidslinje)"])
        rows.append(
            [
                "Forfallsdato",
                "Kategori",
                "Type",
                "Motpart",
                "Referanse",
                "Beskrivelse",
                "Valutanotat",
                "Beløp NOK",
            ]
        )
        for ev in forecast.overdue_items:
            rows.append(
                [
                    _fmt_date(ev.event_date),
                    _safe_text(ev.category_label),
                    "Beregnet" if ev.is_projected else "Bokført",
                    _safe_text(ev.counterparty),
                    _safe_text(ev.reference),
                    _safe_text(ev.description),
                    _safe_text(ev.currency_note),
                    _fmt_amount(ev.amount),
                ]
            )

    return _encode_csv(rows)
