"""Lay Skatteetaten's own deadlines over the ones Myntos computed.

Pure: two lists in, one out. Skatteetaten's Frister API gives a title, a
description, a type and a date per deadline. It gives no year, no term, no
earlier date, and says nothing about whether the duty is met. So the overlay
only does what those four fields can carry:

- The date says which computed row it is. The same date confirms the row, also
  when Skatteetaten names the date before Myntos moved it off a weekend. A later
  date than the law's is an extension, and Skatteetaten's date wins.
- A deadline that fits no computed row is added with Skatteetaten's own words.
- Whether a duty is met is never taken from here. A row from the list of passed
  deadlines is shown with ``done=None``: the spec does not say whether that list
  leaves out what has been delivered, and «Over fristen» on a delivered return
  is how a list like this stops being read.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import date, timedelta

from myntos.domain.frister.rules import Kind, Recipient
from myntos.domain.frister.types import WINDOW, DoneBy, Frist, FristKilde, _shown
from myntos.integrations.skatteetaten.frister import FristMangel, SkatteetatenFrist
from myntos.integrations.skatteetaten.krav import _own_text

# An extension is a matter of weeks. MVA terms are two months apart, so a longer
# reach would take one term's extension for the next term's deadline.
_MAX_EXTENSION = timedelta(days=45)


def kind_of(item: SkatteetatenFrist) -> Kind:
    """Which of Myntos's duties a deadline is about, from its source, type and title."""
    title = (item.tittel or "").lower()
    if item.aktivitetstype == "rapporteringskrav":
        # The source first: the MVA return was once called «skattemelding for mva».
        if item.omraade == "merverdiavgift":
            return Kind.MVA_MELDING
        if item.omraade == "skatt" and "skattemelding" in title:
            return Kind.SKATTEMELDING
    if (
        item.aktivitetstype == "betalingskrav"
        and item.omraade == "skatt"
        and "forskuddsskatt" in title
    ):
        return Kind.FORSKUDDSSKATT
    return Kind.ANNEN_SKATTEFRIST


def _same_date(row: Frist, item: SkatteetatenFrist) -> bool:
    return item.fristdato in (row.deadline, row.opprinnelig_frist)


def _extended_index(
    rows: Sequence[Frist], confirmed: set[int], item: SkatteetatenFrist, kind: Kind
) -> int | None:
    """The unconfirmed row whose date ``item`` moves, or ``None`` when it fits none."""
    candidates = [
        idx
        for idx, row in enumerate(rows)
        if idx not in confirmed
        and row.kind is kind
        and row.deadline < item.fristdato
        and (
            row.deadline.year == item.fristdato.year
            if kind is Kind.SKATTEMELDING
            else item.fristdato - row.deadline <= _MAX_EXTENSION
        )
    ]
    return max(candidates, key=lambda idx: rows[idx].deadline, default=None)


def _extended(row: Frist, item: SkatteetatenFrist) -> Frist:
    original = row.opprinnelig_frist or row.deadline
    note = _own_text(
        f"Skatteetaten oppgir en senere frist enn den vanlige ({original:%d.%m.%Y}).",
        f"Skatteetaten states a later deadline than the usual one ({original:%d.%m.%Y}).",
    )
    return replace(
        row,
        deadline=item.fristdato,
        kilde=FristKilde.SKATTEETATEN,
        opprinnelig_frist=original,
        flyttet_grunn=None,
        note=f"{row.note} {note}" if row.note else note,
    )


def _added(item: SkatteetatenFrist, kind: Kind) -> Frist:
    notes = [item.beskrivelse] if item.beskrivelse else []
    if item.forfalt:
        notes.append(
            _own_text(
                "Står på Skatteetatens liste over frister som er gått ut. Er den levert, "
                "trenger du ikke gjøre noe.",
                "On Skatteetaten's list of deadlines that have passed. If it has been "
                "delivered, you do not need to do anything.",
            )
        )
    return Frist(
        kind=kind,
        deadline=item.fristdato,
        label=item.tittel or _own_text("Frist fra Skatteetaten", "Deadline from Skatteetaten"),
        year=item.fristdato.year,
        recipient=Recipient.SKATTEETATEN,
        files_from_myntos=False,
        done=None,
        note=" ".join(notes) or None,
        kilde=FristKilde.SKATTEETATEN,
    )


def merge_skatteetaten_frister(
    computed: Sequence[Frist],
    remote: Iterable[SkatteetatenFrist],
    today: date,
) -> list[Frist]:
    """The computed list with Skatteetaten's dates confirmed, moved or added."""
    rows = list(computed)
    items = [(item, kind_of(item)) for item in remote]
    confirmed: set[int] = set()
    unplaced: list[tuple[SkatteetatenFrist, Kind]] = []

    # Every equal date first, so that an extension of one MVA term can never
    # take a term that Skatteetaten lists with its ordinary date.
    for item, kind in items:
        same = [idx for idx, row in enumerate(rows) if row.kind is kind and _same_date(row, item)]
        # Two rows can share a date: a company with two MVA returns files both.
        for idx in same:
            rows[idx] = replace(rows[idx], kilde=FristKilde.SKATTEETATEN)
            confirmed.add(idx)
        if not same:
            unplaced.append((item, kind))

    added: dict[tuple[Kind, date, str], Frist] = {}
    for item, kind in unplaced:
        moved = None if item.forfalt else _extended_index(rows, confirmed, item, kind)
        if moved is not None:
            rows[moved] = _extended(rows[moved], item)
            confirmed.add(moved)
            continue
        if not today - WINDOW <= item.fristdato <= today + WINDOW:
            continue
        frist = _added(item, kind)
        added.setdefault((kind, frist.deadline, frist.label), frist)

    def _keep_computed(row: Frist) -> bool:
        if _shown(row, today):
            return True
        return (
            row.kind is Kind.A_MELDING
            and row.done is True
            and row.done_by == DoneBy.MYNTOS
            and row.note is not None
            and "A03" in row.note
            and today - WINDOW <= row.deadline < today
        )

    merged = [row for row in rows if _keep_computed(row)] + list(added.values())
    merged.sort(key=lambda frist: (frist.deadline, frist.label))
    return merged


def incomplete_message(mangler: Sequence[FristMangel]) -> str | None:
    """What Skatteetaten did not give, and what the list shows instead."""
    if not mangler:
        return None
    sources = {item for item in mangler if item != "forfalte"}
    if not sources:
        return (
            "Kommende frister er hentet fra Skatteetaten, men ikke listen over frister som er "
            "gått ut. Prøv igjen senere."
        )
    if sources == {"skatt"}:
        return (
            "Skatteetaten ga ikke alle fristene for skatt akkurat nå. Fristene som mangler, er "
            "beregnet etter loven."
        )
    if sources == {"merverdiavgift"}:
        return (
            "Skatteetaten ga ikke alle fristene for mva akkurat nå. Fristene som mangler, er "
            "beregnet etter loven."
        )
    return (
        "Skatteetaten ga bare en del av fristene akkurat nå. Fristene som mangler, er beregnet "
        "etter loven."
    )
