"""The yearly deadlines, per organisation form, as the law names them.

Pure: an organisation form and an income year in, the deadlines out. The MVA
terms are not here; :mod:`myntos.domain.mva.periods` already owns them, and a
second copy would be a second place for a wrong date.

Where each date comes from:

- **Skattemelding**, 31 May in the year after: skatteforvaltningsloven § 8-2,
  for an aksjeselskap and for a person with business income alike (the
  person's 30 April does not apply to an ENK's owner).
- **Årsregnskap** to Regnskapsregisteret, 31 July in the year after: the
  general meeting adopts it within six months (aksjeloven § 5-5), and it is
  filed within a month of that (regnskapsloven § 8-2). Brønnøysund's late fee
  starts on 1 August (regnskapsloven § 8-3), and electronic submission stays
  open on weekends, so 31 July is kept fixed and *not* shifted onto August even
  when it lands on a Saturday or Sunday.
- **Aksjonærregisteroppgaven** (RF-1086), 31 January in the year after, as
  Skatteetaten's page for the form gives it. Every aksjeselskap files it,
  whether or not anything changed, and one wound up during the year too.
- **Forskuddsskatt**: skattebetalingsloven § 10-20. A company pays in two
  terms, 15 February and 15 April in the year after (third paragraph); a
  person, the owner of an ENK, in four terms in the year itself, 15 March,
  June, September and **December** (first paragraph; November was the old
  fourth term, and a list that still says so is wrong by a month). The amount
  is Skatteetaten's, and may be nothing: the date is shown because it is a
  date, and Myntos does not claim to know what is owed on it. The law moves a
  term to three weeks after the notice when the notice is late, which only
  ever makes the real date later than the one shown here.

**Weekends and Norwegian public holidays.** Statutory Skatteetaten filing and
payment deadlines that fall on a Saturday, Sunday, or official Norwegian public
holiday (lov om helligdager og helligdagsfred) move to the next Norwegian
business day via :func:`myntos.core.holidays.shift_to_norwegian_business_day`
(skatteforvaltningsloven § 5-5 / domstolloven § 149 / skattebetalingsloven
§ 10-2), recording the unshifted date in ``opprinnelig_frist`` and the reason
in ``flyttet_grunn``. Årsregnskap to Regnskapsregisteret is intentionally kept
fixed on 31 July.

**A-melding and sammenstillingsoppgave.** A-melding is due on the 5th of the
following month (a-opplysningsloven § 4) and the annual sammenstillingsoppgave
to employees is due on 1 February the year after (skatteforvaltningsloven
§ 7-12). :mod:`myntos.domain.frister.service` emits them *only* for companies
that have at least one active employee or a posted payroll run in Myntos, so
zero-employee companies are never spammed with twelve irrelevant dates a year.

**No other forms yet.** An NUF, a DA or an SA has deadlines of its own that
nobody has written down here; it gets its MVA terms and nothing else, and the
API says so (``covers_yearly``), rather than a list that looks complete.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import date

from myntos.core.holidays import next_norwegian_business_day, shift_to_norwegian_business_day


class Kind(enum.StrEnum):
    MVA_MELDING = "mva_melding"
    A_MELDING = "a_melding"
    SAMMENSTILLINGSOPPGAVE = "sammenstillingsoppgave"
    SKATTEMELDING = "skattemelding"
    ARSREGNSKAP = "arsregnskap"
    AKSJONAERREGISTEROPPGAVE = "aksjonaerregisteroppgave"
    FORSKUDDSSKATT = "forskuddsskatt"
    ANNEN_SKATTEFRIST = "annen_skattefrist"


class Recipient(enum.StrEnum):
    SKATTEETATEN = "skatteetaten"
    BRONNOYSUND = "bronnoysund"
    ANSATTE = "ansatte"


def a_melding_deadline_with_shift(year: int, month: int) -> tuple[date, date | None, str | None]:
    """Statutory A-melding deadline with weekend/holiday shift metadata."""
    next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
    return shift_to_norwegian_business_day(date(next_year, next_month, 5))


def a_melding_deadline(year: int, month: int) -> date:
    """Statutory A-melding deadline: 5th of the following month, shifted to business day."""
    next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
    return next_norwegian_business_day(date(next_year, next_month, 5))


def sammenstillingsoppgave_deadline_with_shift(
    year: int,
) -> tuple[date, date | None, str | None]:
    """Statutory Sammenstillingsoppgave deadline (1 February) with shift metadata."""
    return shift_to_norwegian_business_day(date(year + 1, 2, 1))


def sammenstillingsoppgave_deadline(year: int) -> date:
    """Statutory Sammenstillingsoppgave deadline: 1 February of ``year + 1``."""
    return next_norwegian_business_day(date(year + 1, 2, 1))


def mva_omvendt_avgiftsplikt_deadlines(year: int) -> list[tuple[int, date]]:
    """Quarterly reverse-charge MVA deadlines for ``year`` (1 month + 10 days after quarter end).

    Covers companies not registered in Merverdiavgiftsregisteret buying remotely
    deliverable services from abroad (mval § 3-30, skatteforvaltningsforskriften
    § 8-3-9): 10 May, 10 August, 10 November and 10 February next year, each
    shifted off weekends and official Norwegian public holidays.
    """
    from myntos.domain.mva.codes import Meldingskategori
    from myntos.domain.mva.periods import PeriodType, terminer

    return [
        (t.index, t.deadline(Meldingskategori.OMVENDT_AVGIFTSPLIKT))
        for t in terminer(PeriodType.TRE_MAANEDER, year)
    ]


#: Aksjeselskap and allmennaksjeselskap: the same yearly duties.
AKSJESELSKAP_FORMS = frozenset({"AS", "ASA"})
#: The forms Myntos files the skattemelding for. An ASA reaches the same
#: næringsspesifikasjon code path and is refused there
#: (``organisasjonsform_ikke_stottet``), so it is not promised here either.
FILES_SKATTEMELDING = frozenset({"AS", "ENK"})


@dataclass(frozen=True)
class YearlyDeadline:
    kind: Kind
    #: The income year the duty is about, not the year the date falls in.
    year: int
    deadline: date
    label: str
    recipient: Recipient
    #: Whether Myntos can file or send it today.
    files_from_myntos: bool
    note: str | None = None
    #: Raw statutory date when ``deadline`` shifted off a weekend or public holiday.
    opprinnelig_frist: date | None = None
    #: Norwegian name of the weekend day or public holiday that caused the shift.
    flyttet_grunn: str | None = None


def _form(organisation_form: str | None) -> str:
    return (organisation_form or "").strip().upper()


def covers_yearly(organisation_form: str | None) -> bool:
    """Whether this module knows the form's yearly deadlines at all."""
    form = _form(organisation_form)
    return form in AKSJESELSKAP_FORMS or form == "ENK"


def yearly(organisation_form: str | None, year: int) -> list[YearlyDeadline]:
    """Every yearly deadline about income year ``year``, whenever it falls."""
    form = _form(organisation_form)
    if form in AKSJESELSKAP_FORMS:
        return _aksjeselskap(form, year)
    if form == "ENK":
        return _enkeltpersonforetak(year)
    return []


_FORSKUDD_NOTE_SELSKAP = (
    "Beløpet fastsetter Skatteetaten, og Myntos vet ikke hva det er. Har selskapet "
    "ingen forskuddsskatt, er det ingenting å betale."
)
_FORSKUDD_NOTE_PERSON = (
    "Forskuddsskatten er innehaverens egen. Beløpet fastsetter Skatteetaten, og Myntos "
    "vet ikke hva det er. Er den under 2 000 kroner, betales alt 15. juni."
)


_ARSREGNSKAP_WEEKEND_NOTE = (
    "Regnskapsregisterets forsinkelsesgebyr starter 1. august også når 31. juli faller på helg."
)


def _aksjeselskap(form: str, year: int) -> list[YearlyDeadline]:
    after = year + 1
    files = form in FILES_SKATTEMELDING
    aksjonaer_due, aksjonaer_orig, aksjonaer_reason = shift_to_norwegian_business_day(
        date(after, 1, 31)
    )
    forskudd1_due, forskudd1_orig, forskudd1_reason = shift_to_norwegian_business_day(
        date(after, 2, 15)
    )
    forskudd2_due, forskudd2_orig, forskudd2_reason = shift_to_norwegian_business_day(
        date(after, 4, 15)
    )
    skatt_due, skatt_orig, skatt_reason = shift_to_norwegian_business_day(date(after, 5, 31))
    arsregnskap_due = date(after, 7, 31)
    arsregnskap_note = _ARSREGNSKAP_WEEKEND_NOTE if arsregnskap_due.weekday() >= 5 else None
    return [
        YearlyDeadline(
            kind=Kind.AKSJONAERREGISTEROPPGAVE,
            year=year,
            deadline=aksjonaer_due,
            label=f"Aksjonærregisteroppgaven for {year}",
            recipient=Recipient.SKATTEETATEN,
            files_from_myntos=True,
            note=None,
            opprinnelig_frist=aksjonaer_orig,
            flyttet_grunn=aksjonaer_reason,
        ),
        YearlyDeadline(
            kind=Kind.FORSKUDDSSKATT,
            year=year,
            deadline=forskudd1_due,
            label=f"Forskuddsskatt for {year}, 1. termin",
            recipient=Recipient.SKATTEETATEN,
            files_from_myntos=False,
            note=_FORSKUDD_NOTE_SELSKAP,
            opprinnelig_frist=forskudd1_orig,
            flyttet_grunn=forskudd1_reason,
        ),
        YearlyDeadline(
            kind=Kind.FORSKUDDSSKATT,
            year=year,
            deadline=forskudd2_due,
            label=f"Forskuddsskatt for {year}, 2. termin",
            recipient=Recipient.SKATTEETATEN,
            files_from_myntos=False,
            note=_FORSKUDD_NOTE_SELSKAP,
            opprinnelig_frist=forskudd2_orig,
            flyttet_grunn=forskudd2_reason,
        ),
        YearlyDeadline(
            kind=Kind.SKATTEMELDING,
            year=year,
            deadline=skatt_due,
            label=f"Skattemeldingen for {year}",
            recipient=Recipient.SKATTEETATEN,
            files_from_myntos=files,
            note=None if files else "Myntos sender skattemeldingen bare for AS og ENK ennå.",
            opprinnelig_frist=skatt_orig,
            flyttet_grunn=skatt_reason,
        ),
        YearlyDeadline(
            kind=Kind.ARSREGNSKAP,
            year=year,
            deadline=arsregnskap_due,
            label=f"Årsregnskapet for {year}",
            recipient=Recipient.BRONNOYSUND,
            files_from_myntos=True,
            note=arsregnskap_note,
        ),
    ]


def _enkeltpersonforetak(year: int) -> list[YearlyDeadline]:
    terms: list[YearlyDeadline] = []
    for number, month in enumerate((3, 6, 9, 12), start=1):
        term_due, term_orig, term_reason = shift_to_norwegian_business_day(date(year, month, 15))
        terms.append(
            YearlyDeadline(
                kind=Kind.FORSKUDDSSKATT,
                year=year,
                deadline=term_due,
                label=f"Forskuddsskatt for {year}, {number}. termin",
                recipient=Recipient.SKATTEETATEN,
                files_from_myntos=False,
                note=_FORSKUDD_NOTE_PERSON,
                opprinnelig_frist=term_orig,
                flyttet_grunn=term_reason,
            )
        )
    skatt_due, skatt_orig, skatt_reason = shift_to_norwegian_business_day(date(year + 1, 5, 31))
    return [
        *terms,
        YearlyDeadline(
            kind=Kind.SKATTEMELDING,
            year=year,
            deadline=skatt_due,
            label=f"Skattemeldingen for {year}",
            recipient=Recipient.SKATTEETATEN,
            files_from_myntos=True,
            note=(
                "Det er innehaverens egen skattemelding, med næringsspesifikasjonen. Myntos "
                "sender næringsdelen til din personlige skattemelding, så du kan fullføre "
                "private poster på skatteetaten.no."
            ),
            opprinnelig_frist=skatt_orig,
            flyttet_grunn=skatt_reason,
        ),
    ]
