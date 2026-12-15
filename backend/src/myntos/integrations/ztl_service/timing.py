"""Oslo-time salary and cross-border FX cutoff & timing rules."""

from __future__ import annotations

from datetime import (
    date,
    datetime,
    time,
    timedelta,
)

from myntos.domain.bank.errors import InvalidOpenBankingRequestError

from ._common import pkg_oslo_now as oslo_now

# --- Timing & cutoff rules (Tests #24-26, #31-33) -------------------------------


def evaluate_salary_timing(due_date: date, *, now: datetime | None = None) -> str:
    """Validate Norwegian salary cutoff times (Oslo time) and return payout expectation.

    - Past due date -> 422.
    - Same-day salary initiated at or after 11:00 Oslo time -> 422 telling the
      user to choose the next business day (ZTL Acceptance Test #26).
    - Same-day salary before 11:00 -> expected credit ~15:30 (Test #25).
    - Next-day / future salary -> expected credit 09:30-10:00 on due date (Test #24).
    """
    local = oslo_now(now)
    today = local.date()
    if due_date < today:
        raise InvalidOpenBankingRequestError(
            "Forfallsdato for lønn kan ikke ligge tilbake i tid. "
            "Velg i dag eller en fremtidig virkedag."
        )
    if due_date == today:
        if local.time() >= time(11, 0):
            raise InvalidOpenBankingRequestError(
                "Fristen for lønnsutbetaling med utbetaling i dag var kl. 11:00. "
                "Sett forfallsdato til neste virkedag og prøv igjen."
            )
        return "Lønn godkjent før kl. 11:00 utbetales normalt til ansattkonto ca. kl. 15:30 i dag."
    if due_date == today + timedelta(days=1):
        return (
            "Lønn opprettet før kl. 23:59 med forfall i morgen krediteres normalt "
            "ansattkonto mellom kl. 09:30 og 10:00."
        )
    return f"Lønn er planlagt for utbetaling {due_date.isoformat()} (normalt kl. 09:30-10:00)."


def _is_weekend_fx_closed(local: datetime) -> bool:
    """True from Friday 23:00 through Monday 08:00 Oslo time (ZTL Test #33)."""
    wd = local.weekday()  # Mon=0 .. Sun=6
    t = local.time()
    if wd == 4 and t >= time(23, 0):
        return True
    if wd in (5, 6):
        return True
    return wd == 0 and t < time(8, 0)


def _is_friday_after_cutoff(local: datetime) -> bool:
    """True on Friday between 16:00 and 23:00 Oslo time (ZTL Test #32)."""
    return local.weekday() == 4 and time(16, 0) <= local.time() < time(23, 0)


def _is_forward_due_date(due_date: date, *, today: date) -> bool:
    """Heuristic distinguishing SPOT (today..+2 banking days) from FWD (further out)."""
    business_days = 0
    cursor = today
    while cursor < due_date:
        cursor += timedelta(days=1)
        if cursor.weekday() < 5:
            business_days += 1
            if business_days > 2:
                return True
    return False


def evaluate_cross_border_timing(
    due_date: date,
    *,
    now: datetime | None = None,
) -> tuple[bool, list[str]]:
    """Validate international/FX due date and weekend hours; return ``(is_forward, notices)``."""
    local = oslo_now(now)
    today = local.date()
    if due_date < today:
        raise InvalidOpenBankingRequestError(
            "Forfallsdato for utenlandsbetaling kan ikke ligge tilbake i tid."
        )
    if _is_weekend_fx_closed(local):
        raise InvalidOpenBankingRequestError(
            "Internasjonal betalingstjeneste er stengt i helgen "
            "(fredag kl. 23:00 til mandag kl. 08:00). Prøv igjen fra mandag kl. 08:00."
        )
    is_forward = _is_forward_due_date(due_date, today=today)
    notices: list[str] = []
    if not is_forward and _is_friday_after_cutoff(local):
        notices.append(
            "SPOT-betaling som opprettes fredag etter kl. 16:00 blir utført førstkommende mandag."
        )
    if is_forward:
        notices.append(
            "Dette er en terminbetaling (FWD) med bindende valutakursavtale. "
            "Kansellering etter godkjenning vil medføre kanselleringsgebyr."
        )
    else:
        notices.append(
            "Ved godkjenning av utenlandsbetaling med valutaveksling inngår du en bindende "
            "valutakursavtale. Kansellering kan medføre kanselleringsgebyr."
        )
    return is_forward, notices
