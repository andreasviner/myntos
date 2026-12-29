"""Deterministic year computation and pre-flight compliance checks for RF-1086.

Pure functions over loaded ORM/data structures: no database queries, no network.
Given a company's share classes, shareholders, opening holdings, and events,
this module computes the exact opening (01.01) and closing (31.12) state of
every share class and every shareholder for a chosen income year, plus every
blocking error (``feil``) and advisory note (``merknad``) before sending to
Skatteetaten.

Every monetary calculation uses :class:`decimal.Decimal` end to end (CLAUDE.md
rule 4).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from myntos.aksjonaer._bounds import (
    _check_replay_bounds as _check_replay_bounds,
)
from myntos.aksjonaer._bounds import (
    check_class_xsd_bounds,
    check_mid_year_negative_holdings,
    check_shareholder_withholding_consistency,
)
from myntos.aksjonaer.codes import (
    EventLineRole,
    EventType,
    validate_event_time,
)
from myntos.aksjonaer.errors import InvalidAksjonaerDataError
from myntos.aksjonaer.models import ShareClass, ShareEvent, ShareEventLine, Shareholder
from myntos.aksjonaer.validation import (
    _dec_detail,
    _str_detail,
    _validate_event,
    _validate_shareholder,
)
from myntos.aksjonaer.validation import event_details as event_details
from myntos.domain.arsoppgjor.findings import Finding, Severity
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import quantize_money as _q2

ZERO = Decimal("0.00")
ZERO_PAR = Decimal("0")
SIX_DEC = Decimal("0.000001")

# Organisation forms that file RF-1086 (aksjeloven / allmennaksjeloven).
SUPPORTED_FORMS = frozenset({"AS", "ASA"})


@dataclass(frozen=True)
class ClassSnapshot:
    """Point-in-time state of one share class."""

    shares: int
    par_value: Decimal
    share_capital: Decimal
    paid_in_capital: Decimal
    paid_in_premium: Decimal


@dataclass(frozen=True)
class ShareholderYearEvent:
    """One event entry attached to a specific shareholder's Underskjema."""

    event: ShareEvent
    line: ShareEventLine


@dataclass(frozen=True)
class ShareholderYearState:
    """Computed RF-1086-U state for one shareholder in one share class and year."""

    shareholder: Shareholder
    opening_shares: int
    closing_shares: int
    ownership_percent: Decimal
    dividends_total: Decimal
    events: tuple[ShareholderYearEvent, ...]


@dataclass(frozen=True)
class ComputedShareClass:
    """Computed RF-1086 state for one share class and income year."""

    share_class: ShareClass
    year: int
    opening: ClassSnapshot
    closing: ClassSnapshot
    # Company-wide share capital across all share classes (Hovedskjema Post 1).
    company_opening_capital: Decimal
    company_closing_capital: Decimal
    # Events that occurred during ``year`` for this class, with shares-after stamped.
    year_events: tuple[tuple[ShareEvent, int, Decimal], ...]
    # Only shareholders who held > 0 shares at 01.01, > 0 at 31.12, or had an
    # event during the year need an Underskjema (RF-1086-U).
    shareholders: tuple[ShareholderYearState, ...]
    liquidated: bool
    findings: tuple[Finding, ...] = field(default_factory=tuple)
    # Exact ISO dateTime (YYYY-MM-DDTHH:MM:SS) per event id so Hovedskjema and
    # Underskjema always agree, including when multiple events share one date.
    event_timestamps: dict[int, str] = field(default_factory=dict)
    # Pre-event (shares_before, par_value_before) per event id so Post 11/12
    # deletions and Post 27/29 par-value deltas reflect mid-year state accurately.
    event_before_state: dict[int, tuple[int, Decimal]] = field(default_factory=dict)

    @property
    def blocked(self) -> bool:
        return any(f.severity is Severity.FEIL for f in self.findings)


@dataclass(frozen=True)
class ComputedYear:
    """Computed state for all share classes of a company in one income year."""

    year: int
    classes: tuple[ComputedShareClass, ...]
    company_opening_capital: Decimal
    company_closing_capital: Decimal
    ledger_share_capital: Decimal | None
    findings: tuple[Finding, ...]

    @property
    def blocked(self) -> bool:
        return any(f.severity is Severity.FEIL for f in self.findings) or any(
            c.blocked for c in self.classes
        )


def _q6(val: Decimal) -> Decimal:
    return val.quantize(SIX_DEC, rounding=ROUND_HALF_UP)


def has_opening_balance(sc: ShareClass) -> bool:
    """Whether ``sc`` carries any non-zero opening capital figure or shareholder opening holding."""
    return bool(
        sc.opening_shares
        or sc.opening_share_capital
        or sc.opening_paid_in_capital
        or sc.opening_paid_in_premium
        or any(oh.shares for oh in sc.opening_holdings)
    )


def _next_unused_day_time(used: set[str], start_minute: int) -> tuple[str, int]:
    """Return the lowest ``HH:MM:00`` (or ``HH:MM:SS``) slot not in ``used``."""
    minute = start_minute
    while minute < 24 * 60:
        hours, rem = divmod(minute, 60)
        candidate = f"{hours:02d}:{rem:02d}:00"
        minute += 1
        if candidate not in used:
            return candidate, minute
    for second in range(24 * 60 * 60):
        hours, rem = divmod(second, 3600)
        mins, secs = divmod(rem, 60)
        candidate = f"{hours:02d}:{mins:02d}:{secs:02d}"
        if candidate not in used:
            return candidate, minute
    return "23:59:59", minute


def _resolve_event_order_and_timestamps(
    events: Sequence[ShareEvent],
) -> tuple[list[ShareEvent], dict[int, str]]:
    """Assign collision-free ISO dateTimes and sort events chronologically.

    Explicit ``details["event_time"]`` values are reserved first per day so
    auto-generated timestamps (``00:00:00``, ``00:01:00``, ...) never collide
    with them, and events are then ordered by ``(event_date, resolved_time, id)``
    so replay state matches the timestamps emitted in Hovedskjema/Underskjema.
    """
    explicit_time_by_id: dict[int, str] = {}
    used_per_day: dict[date, set[str]] = {}
    for ev in events:
        d = event_details(ev)
        explicit = _str_detail(d, "event_time")
        if explicit:
            try:
                valid_t = validate_event_time(explicit)
            except InvalidAksjonaerDataError:
                valid_t = None
            if valid_t:
                explicit_time_by_id[ev.id] = valid_t
                used_per_day.setdefault(ev.event_date, set()).add(valid_t)

    assigned_time: dict[int, str] = {}
    cursor_per_day: dict[date, int] = {}
    for ev in sorted(events, key=lambda e: (e.event_date, e.id)):
        explicit_t = explicit_time_by_id.get(ev.id)
        if explicit_t is not None:
            assigned_time[ev.id] = explicit_t
            continue
        used = used_per_day.setdefault(ev.event_date, set())
        slot, next_cursor = _next_unused_day_time(used, cursor_per_day.get(ev.event_date, 0))
        cursor_per_day[ev.event_date] = next_cursor
        used.add(slot)
        assigned_time[ev.id] = slot

    ordered = sorted(events, key=lambda e: (e.event_date, assigned_time[e.id], e.id))
    timestamps = {ev.id: f"{ev.event_date.isoformat()}T{assigned_time[ev.id]}" for ev in ordered}
    return ordered, timestamps


def _apply_class_event(state: ClassSnapshot, event: ShareEvent) -> tuple[ClassSnapshot, bool]:
    """Advance ``state`` by one corporate event; returns ``(new_state, liquidated)``."""
    etype = EventType(event.event_type)
    details = event_details(event)
    shares = state.shares
    par = state.par_value
    capital = state.share_capital
    paid_in = state.paid_in_capital
    premium = state.paid_in_premium
    liquidated = False

    if etype in (EventType.STIFTELSE, EventType.NYEMISJON):
        added = int(event.total_shares or 0)
        new_par = event.par_value_after if event.par_value_after is not None else par
        new_shares = shares + added
        added_capital = (
            _q2(event.total_amount)
            if event.total_amount is not None
            else _q2(Decimal(added) * new_par)
        )
        added_premium = _q2(event.premium_amount) if event.premium_amount is not None else ZERO
        shares = new_shares
        par = new_par
        capital = _q2(capital + added_capital)
        paid_in = _q2(paid_in + added_capital)
        premium = _q2(premium + added_premium)

    elif etype is EventType.SPLITT:
        added = int(event.total_shares or 0)
        shares = shares + added
        if event.par_value_after is not None:
            par = event.par_value_after
        elif shares > 0:
            par = _q6(capital / Decimal(shares))

    elif etype is EventType.SPLEIS:
        removed = int(event.total_shares or 0)
        shares = max(0, shares - removed)
        if event.par_value_after is not None:
            par = event.par_value_after
        elif shares > 0:
            par = _q6(capital / Decimal(shares))

    elif etype is EventType.FONDSEMISJON:
        sub = (event.subtype or "nye_aksjer").strip().casefold()
        if sub == "okning_palydende":
            inc = _q2(event.total_amount or ZERO)
            capital = _q2(capital + inc)
            if event.par_value_after is not None:
                par = event.par_value_after
            elif shares > 0:
                par = _q6(capital / Decimal(shares))
        elif sub == "nye_aksjer":
            added = int(event.total_shares or 0)
            shares = shares + added
            new_par = event.par_value_after if event.par_value_after is not None else par
            added_cap = (
                _q2(event.total_amount)
                if event.total_amount is not None
                else _q2(Decimal(added) * new_par)
            )
            par = new_par
            capital = _q2(capital + added_cap)
        # Fondsemisjon does not increase skattemessig innbetalt aksjekapital.

    elif etype is EventType.KAPITALFORHOYELSE_PALYDENDE:
        inc = _q2(event.total_amount or ZERO)
        inc_prem = _q2(event.premium_amount or ZERO)
        paid_in_delta = _dec_detail(details, "paid_in_capital_change")
        capital = _q2(capital + inc)
        paid_in = _q2(paid_in + (_q2(paid_in_delta) if paid_in_delta is not None else inc))
        premium = _q2(premium + inc_prem)
        if event.par_value_after is not None:
            par = event.par_value_after
        elif shares > 0:
            par = _q6(capital / Decimal(shares))

    elif etype is EventType.KAPITALNEDSETTELSE:
        sub = (event.subtype or "utbetaling").strip().casefold()
        amt = _q2(event.total_amount or ZERO)
        paid_in_red = _dec_detail(details, "paid_in_capital_change", "paid_in_capital_reduction")
        if sub == "overkurs":
            premium = max(ZERO, _q2(premium - amt))
        elif sub == "tapsdekning":
            capital = max(ZERO, _q2(capital - amt))
            if paid_in_red is not None:
                paid_in = max(ZERO, _q2(paid_in - _q2(paid_in_red)))
            if event.par_value_after is not None:
                par = event.par_value_after
            elif shares > 0:
                par = _q6(capital / Decimal(shares))
        elif sub == "utbetaling":
            # Utbetaling til aksjonærene ved reduksjon av pålydende.
            capital = max(ZERO, _q2(capital - amt))
            paid_in = _q2(paid_in - (_q2(paid_in_red) if paid_in_red is not None else amt))
            if event.par_value_after is not None:
                par = event.par_value_after
            elif shares > 0:
                par = _q6(capital / Decimal(shares))

    elif etype is EventType.LIKVIDASJON:
        sub = (event.subtype or "L").strip().upper()
        if sub == "L":
            # Skatteetaten hard rule: on full liquidation, Post 1-6 closing values are 0.
            shares = 0
            par = ZERO_PAR
            capital = ZERO
            paid_in = ZERO
            premium = ZERO
            liquidated = True
        else:
            # Partial liquidation / share cancellation / taxable merger or demerger deletion.
            removed = int(event.total_shares or 0)
            shares = max(0, shares - removed)
            if shares == 0:
                par = ZERO_PAR
                capital = ZERO
                paid_in = ZERO
                premium = ZERO
            else:
                removed_cap = _q2(Decimal(removed) * par)
                capital = max(ZERO, _q2(capital - removed_cap))
                paid_in_red = _dec_detail(
                    details, "paid_in_capital_change", "paid_in_capital_reduction"
                )
                paid_in = max(
                    ZERO,
                    _q2(paid_in - (_q2(paid_in_red) if paid_in_red is not None else removed_cap)),
                )
                prem_red = _dec_detail(details, "paid_in_premium_change")
                if prem_red is None:
                    avg_prem = _dec_detail(details, "deleted_avg_premium")
                    if avg_prem is not None:
                        prem_red = _q2(Decimal(removed) * avg_prem)
                if prem_red is not None:
                    premium = max(ZERO, _q2(premium - _q2(prem_red)))
                if event.par_value_after is not None:
                    par = event.par_value_after

    elif etype in (EventType.FUSJON_TILGANG, EventType.FISJON_TILGANG):
        added = int(event.total_shares or 0)
        new_par = event.par_value_after if event.par_value_after is not None else par
        added_cap = (
            _q2(event.total_amount)
            if event.total_amount is not None
            else _q2(Decimal(added) * new_par)
        )
        paid_in_inc = _dec_detail(details, "paid_in_capital_change")
        prem_inc = (
            _q2(event.premium_amount)
            if event.premium_amount is not None
            else (
                _q2(p)
                if (p := _dec_detail(details, "paid_in_premium_change")) is not None
                else ZERO
            )
        )
        shares = shares + added
        par = new_par
        capital = _q2(capital + added_cap)
        paid_in = _q2(paid_in + (_q2(paid_in_inc) if paid_in_inc is not None else added_cap))
        premium = _q2(premium + prem_inc)

    elif etype in (EventType.FUSJON_AVGANG, EventType.FISJON_AVGANG):
        removed = int(event.total_shares or 0)
        shares = max(0, shares - removed)
        if shares == 0:
            par = ZERO_PAR
            capital = ZERO
            paid_in = ZERO
            premium = ZERO
        else:
            removed_cap = (
                _q2(event.total_amount)
                if event.total_amount is not None
                else _q2(Decimal(removed) * par)
            )
            capital = max(ZERO, _q2(capital - removed_cap))
            paid_in_red = _dec_detail(
                details, "paid_in_capital_change", "paid_in_capital_reduction"
            )
            paid_in = max(
                ZERO,
                _q2(paid_in - (_q2(paid_in_red) if paid_in_red is not None else removed_cap)),
            )
            prem_red = _dec_detail(details, "paid_in_premium_change")
            if prem_red is not None:
                premium = max(ZERO, _q2(premium - _q2(prem_red)))
            if event.par_value_after is not None:
                par = event.par_value_after

    elif etype is EventType.UTFISJONERING_PALYDENDE:
        amt = _q2(event.total_amount or ZERO)
        capital = max(ZERO, _q2(capital - amt))
        paid_in_red = _dec_detail(details, "paid_in_capital_change", "paid_in_capital_reduction")
        paid_in = max(
            ZERO,
            _q2(paid_in - (_q2(paid_in_red) if paid_in_red is not None else amt)),
        )
        prem_red = _dec_detail(details, "paid_in_premium_change")
        if prem_red is not None:
            premium = max(ZERO, _q2(premium - _q2(prem_red)))
        if event.par_value_after is not None:
            par = event.par_value_after
        elif shares > 0:
            par = _q6(capital / Decimal(shares))

    elif etype is EventType.KLASSEENDRING:
        sub = (event.subtype or "SD_INN").strip().upper()
        if sub == "SD_INN":
            added = int(event.total_shares or 0)
            new_par = event.par_value_after if event.par_value_after is not None else par
            added_cap = (
                _q2(event.total_amount)
                if event.total_amount is not None
                else _q2(Decimal(added) * new_par)
            )
            paid_in_inc = _dec_detail(details, "paid_in_capital_change")
            prem_inc = (
                _q2(event.premium_amount)
                if event.premium_amount is not None
                else (
                    _q2(p)
                    if (p := _dec_detail(details, "paid_in_premium_change")) is not None
                    else ZERO
                )
            )
            shares = shares + added
            par = new_par
            capital = _q2(capital + added_cap)
            paid_in = _q2(paid_in + (_q2(paid_in_inc) if paid_in_inc is not None else added_cap))
            premium = _q2(premium + prem_inc)
        elif sub == "SD_UT":
            removed = int(event.total_shares or 0)
            shares = max(0, shares - removed)
            if shares == 0:
                par = ZERO_PAR
                capital = ZERO
                paid_in = ZERO
                premium = ZERO
            else:
                removed_cap = (
                    _q2(event.total_amount)
                    if event.total_amount is not None
                    else _q2(Decimal(removed) * par)
                )
                capital = max(ZERO, _q2(capital - removed_cap))
                paid_in_red = _dec_detail(
                    details, "paid_in_capital_change", "paid_in_capital_reduction"
                )
                paid_in = max(
                    ZERO,
                    _q2(paid_in - (_q2(paid_in_red) if paid_in_red is not None else removed_cap)),
                )
                prem_red = _dec_detail(details, "paid_in_premium_change")
                if prem_red is not None:
                    premium = max(ZERO, _q2(premium - _q2(prem_red)))
                if event.par_value_after is not None:
                    par = event.par_value_after

    elif etype is EventType.TILBAKEBETALING_KAPITAL:
        amt = _q2(event.total_amount or ZERO)
        paid_in = max(ZERO, _q2(paid_in - amt))

    # OVERDRAGELSE and UTBYTTE do not change share capital or share count.
    return (
        ClassSnapshot(
            shares=shares,
            par_value=par,
            share_capital=capital,
            paid_in_capital=paid_in,
            paid_in_premium=premium,
        ),
        liquidated,
    )


def _apply_holder_delta(holdings: dict[int, int], event: ShareEvent) -> None:
    """Update per-shareholder share counts for one event."""
    etype = EventType(event.event_type)
    for line in event.lines:
        hid = line.shareholder_id
        current = holdings.get(hid, 0)
        qty = int(line.shares or 0)
        if etype in (
            EventType.STIFTELSE,
            EventType.NYEMISJON,
            EventType.SPLITT,
            EventType.FUSJON_TILGANG,
            EventType.FISJON_TILGANG,
        ):
            holdings[hid] = current + qty
        elif etype is EventType.FONDSEMISJON:
            if (event.subtype or "nye_aksjer").strip().casefold() == "nye_aksjer":
                holdings[hid] = current + qty
        elif etype in (
            EventType.SPLEIS,
            EventType.LIKVIDASJON,
            EventType.FUSJON_AVGANG,
            EventType.FISJON_AVGANG,
        ):
            holdings[hid] = current - qty
        elif etype is EventType.KLASSEENDRING:
            sub = (event.subtype or "SD_INN").strip().upper()
            if sub == "SD_INN":
                holdings[hid] = current + qty
            elif sub == "SD_UT":
                holdings[hid] = current - qty
        elif etype is EventType.OVERDRAGELSE:
            if line.role == EventLineRole.AVGIVER.value:
                holdings[hid] = current - qty
            else:
                holdings[hid] = current + qty


def compute_year(
    *,
    company: Company,
    year: int,
    share_classes: Sequence[ShareClass],
    shareholders: Sequence[Shareholder],
    contact_email: str | None = None,
    ledger_share_capital: Decimal | None = None,
) -> ComputedYear:
    """Compute opening/closing RF-1086 state and pre-flight checks for ``year``."""
    top_findings: list[Finding] = []
    form = (company.organisation_form or "").strip().upper()
    if form not in SUPPORTED_FORMS:
        top_findings.append(
            Finding(
                severity=Severity.FEIL,
                code="organisasjonsform_ikke_stottet",
                message=(
                    f"Aksjonærregisteroppgaven (RF-1086) gjelder aksjeselskap (AS/ASA), "
                    f"ikke «{company.organisation_form or 'ukjent'}»."
                ),
            )
        )

    if not share_classes:
        top_findings.append(
            Finding(
                severity=Severity.FEIL,
                code="ingen_aksjeklasse",
                message=(
                    "Selskapet har ingen aksjeklasse registrert ennå. Legg til aksjeklassen "
                    "(vanligvis 01 Ordinære aksjer) eller hent fra fjorårets oppgave."
                ),
            )
        )

    effective_email = (contact_email or company.email or "").strip()
    if not effective_email:
        top_findings.append(
            Finding(
                severity=Severity.MERKNAD,
                code="mangler_kontakt_epost",
                message=(
                    "Ingen kontakt-e-post er satt. Oppgi en e-postadresse før innsending slik "
                    "at Skatteetaten kan sende kvittering og eventuelle tilbakemeldinger."
                ),
            )
        )

    holder_by_id = {h.id: h for h in shareholders}

    # First pass: compute opening & closing snapshots for every share class so
    # Post 1 (AksjekapitalForHeleSelskapet) sums across all classes accurately.
    per_class_raw: list[
        tuple[
            ShareClass,
            ClassSnapshot,
            ClassSnapshot,
            list[tuple[ShareEvent, int, Decimal]],
            dict[int, tuple[int, Decimal]],
            dict[int, str],
            dict[int, int],
            dict[int, int],
            bool,
            list[Finding],
        ]
    ] = []

    year_start = date(year, 1, 1)
    year_end = date(year, 12, 31)

    zero_state = ClassSnapshot(
        shares=0,
        par_value=ZERO_PAR,
        share_capital=ZERO,
        paid_in_capital=ZERO,
        paid_in_premium=ZERO,
    )

    for sc in share_classes:
        base_state = ClassSnapshot(
            shares=int(sc.opening_shares),
            par_value=sc.opening_par_value,
            share_capital=_q2(sc.opening_share_capital),
            paid_in_capital=_q2(sc.opening_paid_in_capital),
            paid_in_premium=_q2(sc.opening_paid_in_premium),
        )
        # Opening holdings apply as of end of opening_year (or initial state if None).
        base_holdings: dict[int, int] = {
            oh.shareholder_id: int(oh.shares) for oh in sc.opening_holdings if oh.shares
        }
        ordered_events, all_timestamps = _resolve_event_order_and_timestamps(sc.events)
        has_opening = has_opening_balance(sc)

        # Decide whether the stored opening snapshot (31.12 of ``opening_year``,
        # i.e. 01.01 of ``opening_year + 1``) anchors ``year``:
        # - ``opening_year is None``: opening figures precede all events.
        # - ``not has_opening``: an all-zero opening snapshot anchors nothing,
        #   so a stale ``opening_year`` must never hide earlier events.
        # - ``year > opening_year``: normal forward calculation from the
        #   31.12.{opening_year} snapshot (skipping events <= 31.12.{opening_year}
        #   so they are not double-counted); except when no shareholder opening
        #   holdings were ever entered and the class has a ``stiftelse`` event on
        #   or before 31.12.{opening_year} (e.g. class auto-created from Brreg
        #   for a later year, then recorded from founding instead).
        # - ``year < opening_year``: the 31.12.{opening_year} snapshot lies in
        #   the future relative to ``year``; compute from zero using events.
        # - ``year == opening_year``: replay from zero when earlier events or a
        #   ``stiftelse`` in ``year`` exist; otherwise keep the opening figures
        #   and still include events dated in ``year`` so nothing saved is hidden.
        if sc.opening_year is None:
            opening_state = base_state
            opening_holdings = dict(base_holdings)
            after_opening_date: date | None = None
        elif not has_opening:
            opening_state = zero_state
            opening_holdings = {}
            after_opening_date = None
        elif year > sc.opening_year:
            opening_cutoff = date(sc.opening_year, 12, 31)
            has_stiftelse_up_to_opening = any(
                ev.event_type == EventType.STIFTELSE.value and ev.event_date <= opening_cutoff
                for ev in ordered_events
            )
            if not base_holdings and has_stiftelse_up_to_opening:
                opening_state = zero_state
                opening_holdings = {}
                after_opening_date = None
            else:
                opening_state = base_state
                opening_holdings = dict(base_holdings)
                after_opening_date = opening_cutoff
        else:
            has_events_before_year = any(ev.event_date < year_start for ev in ordered_events)
            has_stiftelse_in_year = any(
                year_start <= ev.event_date <= year_end
                and ev.event_type == EventType.STIFTELSE.value
                for ev in ordered_events
            )
            if year < sc.opening_year or has_events_before_year or has_stiftelse_in_year:
                opening_state = zero_state
                opening_holdings = {}
                after_opening_date = None
            else:
                opening_state = base_state
                opening_holdings = dict(base_holdings)
                after_opening_date = date(year - 1, 12, 31)

        for ev in ordered_events:
            if after_opening_date is not None and ev.event_date <= after_opening_date:
                continue
            if ev.event_date < year_start:
                opening_state, _ = _apply_class_event(opening_state, ev)
                _apply_holder_delta(opening_holdings, ev)

        closing_state = opening_state
        closing_holdings = dict(opening_holdings)
        year_events_stamped: list[tuple[ShareEvent, int, Decimal]] = []
        event_before_state: dict[int, tuple[int, Decimal]] = {}
        year_timestamps: dict[int, str] = {}
        replay_findings: list[Finding] = []
        liquidated = False

        for ev in ordered_events:
            if after_opening_date is not None and ev.event_date <= after_opening_date:
                continue
            if year_start <= ev.event_date <= year_end:
                event_before_state[ev.id] = (closing_state.shares, closing_state.par_value)
                replay_findings.extend(_check_replay_bounds(closing_state, ev))
                closing_state, ev_liq = _apply_class_event(closing_state, ev)
                before_holdings = {
                    line.shareholder_id: closing_holdings.get(line.shareholder_id, 0)
                    for line in ev.lines
                }
                _apply_holder_delta(closing_holdings, ev)
                replay_findings.extend(
                    check_mid_year_negative_holdings(
                        before_holdings, closing_holdings, ev, holder_by_id
                    )
                )
                year_events_stamped.append((ev, closing_state.shares, closing_state.par_value))
                year_timestamps[ev.id] = all_timestamps[ev.id]
                if ev_liq:
                    liquidated = True

        per_class_raw.append(
            (
                sc,
                opening_state,
                closing_state,
                year_events_stamped,
                event_before_state,
                year_timestamps,
                opening_holdings,
                closing_holdings,
                liquidated,
                replay_findings,
            )
        )

    company_open_cap = _q2(sum((item[1].share_capital for item in per_class_raw), ZERO))
    company_close_cap = _q2(sum((item[2].share_capital for item in per_class_raw), ZERO))

    # Cross-check against ledger account 2000 when the company has postings for the year.
    if ledger_share_capital is not None and share_classes:
        ledger_cap = _q2(ledger_share_capital)
        if ledger_cap != company_close_cap:
            top_findings.append(
                Finding(
                    severity=Severity.MERKNAD,
                    code="aksjekapital_avviker_fra_regnskap",
                    message=(
                        f"Aksjekapitalen i aksjeeierboken ({company_close_cap} kr) avviker fra "
                        f"konto 2000 i regnskapet ({ledger_cap} kr) ved utgangen av {year}. "
                        "Kontroller at eventuelle kapitalendringer er registrert begge steder."
                    ),
                )
            )

    computed_classes: list[ComputedShareClass] = []
    for (
        sc,
        opening_state,
        closing_state,
        year_events_stamped,
        event_before_state,
        timestamps,
        opening_holdings,
        closing_holdings,
        liquidated,
        replay_findings,
    ) in per_class_raw:
        class_findings: list[Finding] = list(replay_findings)

        # Collect per-shareholder events in ``year``.
        holder_events: dict[int, list[ShareholderYearEvent]] = {}
        for ev, _, _ in year_events_stamped:
            class_findings.extend(_validate_event(ev, holder_by_id=holder_by_id))
            for line in ev.lines:
                holder_events.setdefault(line.shareholder_id, []).append(
                    ShareholderYearEvent(event=ev, line=line)
                )

        # Determine every shareholder who needs an Underskjema (RF-1086-U) for this year.
        involved_ids = sorted(
            {hid for hid, cnt in opening_holdings.items() if cnt != 0}
            | {hid for hid, cnt in closing_holdings.items() if cnt != 0}
            | set(holder_events.keys())
        )

        holder_states: list[ShareholderYearState] = []
        for hid in involved_ids:
            holder = holder_by_id.get(hid)
            if holder is None:
                continue
            o_cnt = opening_holdings.get(hid, 0)
            c_cnt = closing_holdings.get(hid, 0)
            if o_cnt < 0 or c_cnt < 0:
                class_findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="negativ_beholdning",
                        message=(
                            f"Aksjonæren «{holder.name}» har negativ aksjebeholdning "
                            f"({o_cnt} ved årets start, {c_cnt} ved årets slutt)."
                        ),
                    )
                )
            pct = (
                _q2((Decimal(c_cnt) * Decimal("100")) / Decimal(closing_state.shares))
                if closing_state.shares > 0
                else ZERO
            )
            evs = tuple(holder_events.get(hid, ()))
            div_total = _q2(
                sum(
                    (
                        (se.line.amount or ZERO)
                        for se in evs
                        if se.event.event_type == EventType.UTBYTTE.value
                    ),
                    ZERO,
                )
            )
            class_findings.extend(_validate_shareholder(holder))
            class_findings.extend(check_shareholder_withholding_consistency(holder, evs))
            holder_states.append(
                ShareholderYearState(
                    shareholder=holder,
                    opening_shares=o_cnt,
                    closing_shares=c_cnt,
                    ownership_percent=pct,
                    dividends_total=div_total,
                    events=evs,
                )
            )

        if not holder_states:
            if shareholders:
                no_holders_msg = (
                    f"Ingen aksjonærer har aksjer i aksjeklasse {sc.code} ({sc.name}) i {year}. "
                    "Registrer stiftelse under «Hendelser i året» eller fyll inn inngående "
                    "aksjer på aksjonærene før innsending."
                )
            else:
                no_holders_msg = (
                    f"Aksjeklasse {sc.code} ({sc.name}) har ingen aksjonærer i {year}. "
                    "Legg til minst en aksjonær under «Aksjeeierbok» før innsending."
                )
            class_findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="ingen_aksjonaerer",
                    message=no_holders_msg,
                )
            )

        sum_open = sum(h.opening_shares for h in holder_states)
        if sum_open != opening_state.shares:
            class_findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="inngaende_aksjer_ulik",
                    message=(
                        f"Aksjeklasse {sc.code} har {opening_state.shares} aksjer 01.01.{year}, "
                        f"men summen på aksjonærene er {sum_open}."
                    ),
                )
            )

        sum_close = sum(h.closing_shares for h in holder_states)
        if sum_close != closing_state.shares:
            class_findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="utgaende_aksjer_ulik",
                    message=(
                        f"Aksjeklasse {sc.code} har {closing_state.shares} aksjer 31.12.{year}, "
                        f"men summen på aksjonærene er {sum_close}."
                    ),
                )
            )

        if not liquidated and (closing_state.shares > 0 or closing_state.share_capital != ZERO):
            expected_cap = _q2(Decimal(closing_state.shares) * closing_state.par_value)
            if abs(expected_cap - closing_state.share_capital) > Decimal("0.05"):
                class_findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="aksjekapital_stemmer_ikke",
                        message=(
                            f"Aksjeklasse {sc.code}: antall aksjer ({closing_state.shares}) ganger "
                            f"pålydende ({closing_state.par_value}) gir {expected_cap} kr, men "
                            f"aksjekapitalen er {closing_state.share_capital} kr."
                        ),
                    )
                )

        if liquidated and (
            closing_state.shares != 0
            or closing_state.share_capital != ZERO
            or closing_state.paid_in_capital != ZERO
            or closing_state.paid_in_premium != ZERO
        ):
            class_findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="likvidasjon_ikke_null",
                    message=(
                        "Ved likvidasjon av selskapet må utgående aksjekapital og aksjer være 0."
                    ),
                )
            )

        class_findings.extend(
            check_class_xsd_bounds(
                share_class_code=sc.code,
                opening=opening_state,
                closing=closing_state,
                company_open_cap=company_open_cap,
                company_close_cap=company_close_cap,
                year_events_stamped=year_events_stamped,
                holder_counts=[(h.opening_shares, h.closing_shares) for h in holder_states],
            )
        )

        computed_classes.append(
            ComputedShareClass(
                share_class=sc,
                year=year,
                opening=opening_state,
                closing=closing_state,
                company_opening_capital=company_open_cap,
                company_closing_capital=company_close_cap,
                year_events=tuple(year_events_stamped),
                shareholders=tuple(holder_states),
                liquidated=liquidated,
                findings=tuple(class_findings),
                event_timestamps=timestamps,
                event_before_state=event_before_state,
            )
        )

    return ComputedYear(
        year=year,
        classes=tuple(computed_classes),
        company_opening_capital=company_open_cap,
        company_closing_capital=company_close_cap,
        ledger_share_capital=ledger_share_capital,
        findings=tuple(top_findings),
    )
