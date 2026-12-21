"""Validation and chronological ordering of multi-year SAF-T files from headers alone."""

from __future__ import annotations

import logging
import sys
from collections.abc import Sequence
from datetime import date

from myntos.domain.ledger.models import Company
from myntos.saft.errors import SaftWrongYearError
from myntos.saft.move.types import MAX_FILES, SourceFile
from myntos.saft.opening_import import check_company

logger = logging.getLogger(__name__)


def _max_files() -> int:
    pkg = sys.modules.get("myntos.saft.move")
    return int(getattr(pkg, "MAX_FILES", MAX_FILES)) if pkg is not None else MAX_FILES


def _day(value: date) -> str:
    return f"{value.day}.{value.month}.{value.year}"


def _year_span(years: Sequence[int]) -> str:
    first, last = min(years), max(years)
    return str(first) if first == last else f"{first}\u2013{last}"


def order_files(
    company: Company, files: Sequence[SourceFile], *, fra_aar: int | None = None
) -> dict[int, SourceFile]:
    """The files by year, after the checks that refuse the whole move.

    Reads only ``item.balances`` so no year's vouchers are loaded during
    validation. Refused outright, not reported: another company's file (nothing
    of it may be shown, CLAUDE.md rule 1), a file that is not one year from
    1 January, two files for one year, a gap, and an unfinished year before the
    last.

    When ``fra_aar`` is given, files whose entire span ends before ``fra_aar``
    are skipped after checking company identity so complete multi-year exports
    can start from a chosen financial year.
    """
    if not files:
        raise SaftWrongYearError("ingen SAF-T-fil å lese")
    for item in files:
        check_company(company, item.balances.orgnr, item.balances.company_name)
    active: list[SourceFile] = []
    skipped_years: list[int] = []
    for item in files:
        start, end = item.balances.start, item.balances.end
        if fra_aar is not None and start.year < fra_aar and end.year < fra_aar:
            skipped_years.append(start.year)
            if end.year != start.year:
                skipped_years.append(end.year)
            continue
        active.append(item)
    if not active and fra_aar is not None:
        raise SaftWrongYearError(
            f"filene gjelder {_year_span(skipped_years)}, og ingen av dem er fra og med "
            f"{fra_aar}. Velg et tidligere startår, eller la startår stå tomt"
        )
    max_files = _max_files()
    if len(active) > max_files:
        logger.error(
            "SAF-T move rejected: active file count exceeded MAX_FILES (count=%d, limit=%d)",
            len(active),
            max_files,
        )
        raise SaftWrongYearError(
            f"Myntos leser høyst {max_files} filer, en per år, på en gang. "
            "Velg et startår for å hente inn nyere år"
        )
    by_year: dict[int, SourceFile] = {}
    for item in active:
        balances = item.balances
        start, end = balances.start, balances.end
        if (start.month, start.day) != (1, 1) or end.year != start.year or end < start:
            raise SaftWrongYearError(
                f"«{item.name}» gjelder {_day(start)} til {_day(end)}. Hver fil må gjelde ett "
                "regnskapsår, fra 1. januar: ta ut en fil per år i det gamle programmet"
            )
        other = by_year.get(start.year)
        if other is not None:
            raise SaftWrongYearError(
                f"«{other.name}» og «{item.name}» gjelder begge {start.year}. Last opp en fil "
                "per år"
            )
        by_year[start.year] = item
    years = sorted(by_year)
    missing = [year for year in range(years[0], years[-1] + 1) if year not in by_year]
    if missing:
        raise SaftWrongYearError(
            "filen for " + ", ".join(str(year) for year in missing) + " mangler. Årene må komme "
            "etter hverandre, ellers vet ikke Myntos hva året etter startet med"
        )
    for year in years[:-1]:
        end = by_year[year].balances.end
        if end != date(year, 12, 31):
            raise SaftWrongYearError(
                f"«{by_year[year].name}» slutter {_day(end)}. Bare det siste året kan være "
                f"uferdig: ta ut filen for hele {year}"
            )
    return dict(sorted(by_year.items()))
