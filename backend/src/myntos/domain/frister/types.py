"""Core data structures and window predicate for company deadlines (frister)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from myntos.domain.frister.rules import Kind, Recipient

#: How far ahead the list reaches, and how far back a missed deadline stays on it.
WINDOW = timedelta(days=365)


class DoneBy:
    """Who says a deadline is met. Strings, because the API repeats them as they are."""

    MYNTOS = "myntos"
    # The person said another program filed the MVA term (``annet_program``).
    ANNET_PROGRAM = "annet_program"
    # Brønnøysund's register lists the year's annual accounts as received.
    REGNSKAPSREGISTERET = "regnskapsregisteret"
    # Skatteetaten has the month's A-melding (the A07 reconciliation).
    SKATTEETATEN = "skatteetaten"


class FristKilde:
    """Where a deadline date came from."""

    BEREGNET = "beregnet"
    SKATTEETATEN = "skatteetaten"


@dataclass(frozen=True)
class Frist:
    kind: Kind
    deadline: date
    label: str
    #: The year the duty is about: the income year, or the MVA term's year.
    year: int
    recipient: Recipient
    files_from_myntos: bool
    #: True met, False not met (and Myntos knows), None not known to Myntos.
    done: bool | None
    done_by: str | None = None
    note: str | None = None
    #: The MVA term's number in its year, as the MVA routes take it.
    termin: int | None = None
    #: The MVA melding's category, only for a company that files two.
    naering: str | None = None
    #: Whether the date came from Myntos's statutory calculation or Skatteetaten's Frister API.
    kilde: str = FristKilde.BEREGNET
    #: Original statutory date when moved off a weekend/holiday or extended by Skatteetaten.
    opprinnelig_frist: date | None = None
    #: Norwegian name of the weekend day or public holiday that shifted ``opprinnelig_frist``.
    flyttet_grunn: str | None = None

    def is_overdue(self, today: date) -> bool:
        return self.done is False and self.deadline < today


@dataclass(frozen=True)
class UnmarkedZeroMvaTerm:
    """A past-deadline 0 kr VAT term inside the books not filed or marked as sent elsewhere."""

    year: int
    termin: int
    label: str
    deadline: date
    naering: str | None = None


@dataclass(frozen=True)
class Frister:
    today: date
    until: date
    #: Whether the yearly duties of the company's form are in the list at all.
    covers_yearly: bool
    #: When Brønnøysund was last asked, which is as fresh as the årsregnskap line is.
    register_checked_at: datetime | None
    wound_up_on: date | None
    frister: list[Frist]
    #: Past-deadline empty (0 kr) VAT terms inside the books that are neither filed
    #: nor marked as filed from another program. Kept separate from ``frister`` so
    #: historical 0 kr terms do not spam individual overdue rows while still making
    #: sure required zero-krone returns never disappear without trace.
    unmarked_zero_mva_terms: tuple[UnmarkedZeroMvaTerm, ...] = ()
    #: Outcome of optional Skatteetaten Frister API lookup.
    skatteetaten_status: str = "ikke_hentet"
    skatteetaten_melding: str | None = None
    #: What Skatteetaten's answer lacked: ``skatt``, ``merverdiavgift``, ``forfalte``, ``ukjent``.
    skatteetaten_mangler: tuple[str, ...] = ()
    #: True when this deployment has Frister configured AND company has an approved systembruker.
    skatteetaten_systembruker_klar: bool = False


def _shown(frist: Frist, today: date) -> bool:
    """In the window ahead, or behind it and known to be missed."""
    if today <= frist.deadline <= today + WINDOW:
        return True
    return frist.done is False and today - WINDOW <= frist.deadline < today
