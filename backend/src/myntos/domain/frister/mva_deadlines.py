"""MVA deadline evaluation helpers preserving per-year filed ``period_type``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal

from myntos.domain.frister.rules import Kind, Recipient
from myntos.domain.frister.types import WINDOW, DoneBy, Frist, UnmarkedZeroMvaTerm, _shown
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.models import Company, CompanyRegisterSnapshot
from myntos.domain.mva import melding as melding_module
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import OMVENDT_AVGIFTSPLIKT_CODES, Meldingskategori
from myntos.domain.mva.melding import TaxedLine
from myntos.domain.mva.models import FilingStatus, MvaFiling, MvaSecondNaering
from myntos.domain.mva.periods import PeriodType, Termin, UnknownPeriodError, parse_period_type

_ZERO = Decimal("0.00")
_ReportableLine = tuple[date, str, TaxedLine]


def _naeringer_from_loaded(
    company: Company,
    second_row: MvaSecondNaering | None,
    second_accounts: frozenset[str] = frozenset(),
) -> naering_module.Naeringer:
    """Build a company's MVA melding setup from pre-fetched rows."""
    main = naering_module.Naering(
        category=naering_module.main_category(company),
        period_type=naering_module.main_period_type(company),
        is_main=True,
    )
    if second_row is None:
        return naering_module.Naeringer(main=main)
    try:
        period_type = parse_period_type(second_row.period_type)
    except UnknownPeriodError:
        period_type = PeriodType.TO_MAANEDER
    return naering_module.Naeringer(
        main=main,
        second=naering_module.Naering(
            category=naering_module.other_category(main.category),
            period_type=period_type,
            is_main=False,
            valid_from=second_row.valid_from,
        ),
        second_accounts=second_accounts,
    )


def _filing_matches_category(
    filing_category: str,
    naering_category: Meldingskategori,
    *,
    is_split: bool,
) -> bool:
    """Mirror ``naering.filing_category_filter`` for pre-loaded ``MvaFiling`` rows.

    Always isolates ``omvendtAvgiftsplikt`` from ordinary categories
    (``alminnelig`` / ``primaernaering``) so a mid-year switch from quarterly
    reverse-charge reporting to ordinary VAT never hijacks the year's deadlines.
    """
    if is_split or naering_category is Meldingskategori.OMVENDT_AVGIFTSPLIKT:
        return filing_category == naering_category.value
    return filing_category != Meldingskategori.OMVENDT_AVGIFTSPLIKT.value


def _closed_omvendt_terms_from_loaded(filings: Sequence[MvaFiling]) -> tuple[Termin, ...]:
    """Closed quarterly ``omvendtAvgiftsplikt`` terms from pre-loaded filings."""
    seen: set[Termin] = set()
    for filing in filings:
        if filing.category != Meldingskategori.OMVENDT_AVGIFTSPLIKT.value:
            continue
        try:
            if not FilingStatus(filing.status).closes_term:
                continue
            term = Termin(parse_period_type(filing.period_type), filing.year, filing.period_index)
        except (ValueError, UnknownPeriodError):
            continue
        seen.add(term)
    return tuple(sorted(seen, key=lambda t: (t.start, t.end)))


def effective_period_types_from_loaded(
    filings: Sequence[MvaFiling],
    naering: naering_module.Naering,
    setup: naering_module.Naeringer,
    years: Sequence[int],
) -> dict[int, PeriodType]:
    """Derive per-year ``PeriodType`` from pre-loaded filings with zero extra DB queries.

    Mirrors :func:`myntos.domain.mva.service.effective_period_types_by_year`:
    any year holding a closed filing (``sendt``, ``mottatt``, or
    ``annet_program``) uses that year's filed ``PeriodType`` (preferring
    Myntos-submitted filings over ``annet_program``, newest first). Years
    without closed filings use ``naering.period_type``.
    """
    unique_years = sorted(set(years))
    if not unique_years:
        return {}
    year_set = set(unique_years)
    by_year_filed: dict[int, PeriodType] = {}
    by_year_elsewhere: dict[int, PeriodType] = {}
    for filing in sorted(filings, key=lambda f: f.id, reverse=True):
        if filing.year not in year_set:
            continue
        if not _filing_matches_category(filing.category, naering.category, is_split=setup.is_split):
            continue
        try:
            filing_status = FilingStatus(filing.status)
        except ValueError:
            continue
        if not filing_status.closes_term:
            continue
        try:
            parsed = parse_period_type(filing.period_type)
        except UnknownPeriodError:
            continue
        if filing_status.is_filed:
            by_year_filed.setdefault(filing.year, parsed)
        else:
            by_year_elsewhere.setdefault(filing.year, parsed)
    return {
        yr: by_year_filed.get(yr) or by_year_elsewhere.get(yr) or naering.period_type
        for yr in unique_years
    }


def _naering_for_year(
    naering: naering_module.Naering,
    period_types_by_year: Mapping[int, PeriodType],
    year: int,
) -> naering_module.Naering:
    effective_pt = period_types_by_year.get(year, naering.period_type)
    if effective_pt is naering.period_type:
        return naering
    return replace(naering, period_type=effective_pt)


def _filings_from_loaded(
    filings: Sequence[MvaFiling],
    naering: naering_module.Naering,
    setup: naering_module.Naeringer,
    *,
    period_types_by_year: Mapping[int, PeriodType] | None = None,
) -> tuple[dict[tuple[int, int], MvaFiling], set[tuple[int, int]]]:
    """Return ``(closing_by_term, standing_terms)`` for one melding setup.

    ``closing_by_term`` holds terms closed by a Myntos submission or an
    ``annet_program`` declaration. ``standing_terms`` holds every term with any
    non-withdrawn filing record (including ``validert``, ``avvist``, ``feilet``),
    so an unsubmitted validation attempt on a 0 kr return still stays visible.
    Matches each year against that year's effective filed ``PeriodType`` so
    switching terminlengde in a newer year never hides historical filed terms.
    """
    effective_by_year = (
        period_types_by_year
        if period_types_by_year is not None
        else effective_period_types_from_loaded(
            filings, naering, setup, sorted({f.year for f in filings})
        )
    )
    matching = [
        f
        for f in filings
        if f.period_type == effective_by_year.get(f.year, naering.period_type).value
        and _filing_matches_category(f.category, naering.category, is_split=setup.is_split)
    ]
    closing: dict[tuple[int, int], MvaFiling] = {}
    standing_terms: set[tuple[int, int]] = set()
    for key in {(f.year, f.period_index) for f in matching}:
        mine = mva_service.standing([f for f in matching if (f.year, f.period_index) == key])
        if not mine:
            continue
        standing_terms.add(key)
        found = next((f for f in mine if FilingStatus(f.status).is_filed), None)
        found = found or mva_service.standing_elsewhere(mine)
        if found is not None:
            closing[key] = found
    return closing, standing_terms


def _term_has_vat_activity(
    company: Company,
    termin: Termin,
    naering: naering_module.Naering,
    setup: naering_module.Naeringer,
    company_lines: Sequence[_ReportableLine],
    closed_omvendt: Sequence[Termin] = (),
) -> bool:
    """Whether ``termin`` carries any reportable VAT lines in the ledger.

    Uses the exact aggregation rules of :func:`myntos.domain.mva.melding.build`
    so reversed vouchers that net to zero count as empty (0 kr), while exempt
    turnover (codes 5/6/52) or reverse-charge lines that net to 0 kr still count
    as reportable activity. Excludes reverse-charge lines already covered by a
    closed ``omvendtAvgiftsplikt`` term when evaluating an ordinary melding. An
    unbuildable VAT code also returns ``True`` so a broken posting is never
    hidden.
    """
    if not company_lines:
        return False
    is_omvendt = naering.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
    lines = [
        taxed
        for posting_date, account_number, taxed in company_lines
        if termin.contains(posting_date)
        and (not setup.is_split or setup.of_line(posting_date, account_number) is naering.category)
        and not (
            not is_omvendt
            and bool(closed_omvendt)
            and taxed.code in OMVENDT_AVGIFTSPLIKT_CODES
            and any(term.contains(posting_date) for term in closed_omvendt)
        )
    ]
    if not lines:
        return False
    try:
        melding = melding_module.build(
            lines,
            termin=termin,
            category=naering.category,
            orgnr=company.orgnr,
        )
    except melding_module.MeldingError:
        return True
    return bool(melding.lines)


def _collect_mva_line_window(
    vat_ids: Sequence[int],
    by_id: Mapping[int, Company],
    second_by_company: Mapping[int, MvaSecondNaering],
    second_accounts_by_company: Mapping[int, set[str]],
    snapshots: Mapping[int, CompanyRegisterSnapshot],
    books_starts: Mapping[int, date | None],
    mva_filings_by_company: Mapping[int, Sequence[MvaFiling]],
    years: Sequence[int],
    today: date,
) -> tuple[dict[int, naering_module.Naeringer], set[int], date | None, date | None]:
    """Identify VAT-active companies needing ledger line inspection and the narrowest date span."""
    setup_by_company: dict[int, naering_module.Naeringer] = {}
    companies_needing_lines: set[int] = set()
    min_line_date: date | None = None
    max_line_date: date | None = None

    for cid in vat_ids:
        comp = by_id[cid]
        if not comp.has_orgnr:
            continue
        setup = _naeringer_from_loaded(
            comp,
            second_by_company.get(cid),
            frozenset(second_accounts_by_company.get(cid, ())),
        )
        setup_by_company[cid] = setup
        snap = snapshots.get(cid)
        snap_unit = snap.unit if snap is not None and isinstance(snap.unit, dict) else None
        books_start = books_starts.get(cid)
        filings = mva_filings_by_company.get(cid, ())
        for naering in setup.all:
            period_types_by_year = effective_period_types_from_loaded(
                filings, naering, setup, years
            )
            closing, standing_terms = _filings_from_loaded(
                filings, naering, setup, period_types_by_year=period_types_by_year
            )
            latest_closed = max(closing, default=None)
            is_omvendt = naering.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
            for year in years:
                year_naering = _naering_for_year(naering, period_types_by_year, year)
                for termin in year_naering.terminer(year):
                    if not is_omvendt and not vatstatus.was_registered_during(
                        comp, termin.start, termin.end
                    ):
                        continue
                    if comp.wound_up_on is not None and termin.start > comp.wound_up_on:
                        continue
                    deadline = termin.deadline(year_naering.category)
                    if not (today - WINDOW <= deadline <= today + WINDOW):
                        continue
                    key = (year, termin.index)
                    if key in closing or key in standing_terms:
                        continue
                    if deadline < today and latest_closed is not None and key < latest_closed:
                        continue
                    inferred_reg = is_omvendt or vatstatus.was_registered_during(
                        comp, termin.start, termin.end, register_unit=snap_unit
                    )
                    in_books = books_start is not None and termin.start >= books_start
                    needs_check = (not inferred_reg) or (deadline < today and in_books)
                    if needs_check:
                        companies_needing_lines.add(cid)
                        if min_line_date is None or termin.start < min_line_date:
                            min_line_date = termin.start
                        if max_line_date is None or termin.end > max_line_date:
                            max_line_date = termin.end

    return setup_by_company, companies_needing_lines, min_line_date, max_line_date


def _mva_and_zero_terms_from_loaded(
    company: Company,
    today: date,
    books_start: date | None,
    snapshot: CompanyRegisterSnapshot | None,
    setup: naering_module.Naeringer,
    filings: Sequence[MvaFiling],
    company_lines: Sequence[_ReportableLine],
    years: Sequence[int],
) -> tuple[list[Frist], list[UnmarkedZeroMvaTerm]]:
    found: list[Frist] = []
    unmarked_zero: list[UnmarkedZeroMvaTerm] = []
    if not company.has_orgnr:
        return found, unmarked_zero
    snapshot_unit = (
        snapshot.unit if snapshot is not None and isinstance(snapshot.unit, dict) else None
    )
    closed_omvendt = _closed_omvendt_terms_from_loaded(filings)
    for naering in setup.all:
        period_types_by_year = effective_period_types_from_loaded(filings, naering, setup, years)
        closing, standing_terms = _filings_from_loaded(
            filings, naering, setup, period_types_by_year=period_types_by_year
        )
        latest_closed = max(closing, default=None)
        for year in years:
            year_naering = _naering_for_year(naering, period_types_by_year, year)
            for termin in year_naering.terminer(year):
                # Active for at least one day of the term: the term registration
                # starts in is the first melding, and a mid-term deregistration
                # still owes its closing melding. ``omvendtAvgiftsplikt`` applies
                # to companies NOT registered in Merverdiavgiftsregisteret, so it
                # skips the registration gate.
                is_omvendt = year_naering.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
                if not is_omvendt and not vatstatus.was_registered_during(
                    company, termin.start, termin.end
                ):
                    continue
                if company.wound_up_on is not None and termin.start > company.wound_up_on:
                    continue
                key = (year, termin.index)
                filing = closing.get(key)
                has_standing = key in standing_terms
                deadline, orig_deadline, shift_reason = termin.deadline_with_shift(
                    year_naering.category
                )
                # Once a later term for the same melding has been delivered
                # (filed from Myntos or marked ``annet_program``), older unfiled
                # past-deadline terms were almost certainly filed elsewhere or
                # skipped. Omit them from ``frister`` so they stop nagging as
                # «Over fristen» (they remain visible on ``/mva/``).
                if (
                    filing is None
                    and deadline < today
                    and latest_closed is not None
                    and key < latest_closed
                ):
                    continue
                # When ``vat_registered_from`` was never typed in, Brønnøysund's
                # snapshot still knows when the company entered the VAT register
                # (or was founded). Drop pre-registration terms unless the books
                # actually carry a filing or reportable VAT for that term (e.g.
                # retroactive registration approved after the term ended).
                inferred_registered = is_omvendt or vatstatus.was_registered_during(
                    company, termin.start, termin.end, register_unit=snapshot_unit
                )
                has_activity: bool | None = None
                if not inferred_registered and filing is None and not has_standing:
                    has_activity = _term_has_vat_activity(
                        company,
                        termin,
                        year_naering,
                        setup,
                        company_lines,
                        closed_omvendt=closed_omvendt,
                    )
                    if not has_activity:
                        continue
                # Only a term wholly inside the books can be called missing: one
                # before them was the old program's, and nothing in Myntos says
                # whether it went.
                in_books = books_start is not None and termin.start >= books_start
                note = None
                if filing is not None:
                    done: bool | None = True
                    done_by: str | None = (
                        DoneBy.MYNTOS
                        if FilingStatus(filing.status).is_filed
                        else DoneBy.ANNET_PROGRAM
                    )
                elif in_books:
                    if deadline < today and not has_standing:
                        if has_activity is None:
                            has_activity = _term_has_vat_activity(
                                company,
                                termin,
                                year_naering,
                                setup,
                                company_lines,
                                closed_omvendt=closed_omvendt,
                            )
                        # Past deadline with nothing filed, no check/submission
                        # attempt, and zero reportable VAT in the books (0 kr).
                        # Keep ``done`` unknown so historical 0 kr terms do not
                        # flood «Frister» as individual overdue rows, while
                        # recording them in ``unmarked_zero`` so required zero
                        # returns are still surfaced calmly instead of vanishing.
                        if has_activity:
                            done, done_by = False, None
                        else:
                            done, done_by = None, None
                            if today - WINDOW <= deadline < today:
                                unmarked_zero.append(
                                    UnmarkedZeroMvaTerm(
                                        year=year,
                                        termin=termin.index,
                                        label=termin.label,
                                        deadline=deadline,
                                        naering=(
                                            year_naering.category.value if setup.is_split else None
                                        ),
                                    )
                                )
                    else:
                        done, done_by = False, None
                else:
                    done, done_by = None, None
                    note = (
                        "Perioden er fra før regnskapet i Myntos begynner. Er meldingen sendt "
                        "fra et annet program, kan du si det på mva-siden."
                    )
                label = f"Mva-melding for {termin.label}"
                if setup.is_split:
                    label += f", {year_naering.label.lower()}"
                frist = Frist(
                    kind=Kind.MVA_MELDING,
                    deadline=deadline,
                    label=label,
                    year=year,
                    recipient=Recipient.SKATTEETATEN,
                    files_from_myntos=True,
                    done=done,
                    done_by=done_by,
                    note=note,
                    termin=termin.index,
                    naering=year_naering.category.value if setup.is_split else None,
                    opprinnelig_frist=orig_deadline,
                    flyttet_grunn=shift_reason,
                )
                if _shown(frist, today):
                    found.append(frist)
    unmarked_zero.sort(key=lambda item: (item.deadline, item.year, item.termin))
    return found, unmarked_zero
