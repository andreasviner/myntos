"""The MVA-melding against the database: build it, keep what was filed, settle it.

Like the ledger service, nothing here commits and nothing here talks to
Skatteetaten. The API layer does the talking, because the government login it
needs is an API-layer fact, and calls in here before and after: to build the
melding, to record what validation said, to record that it was filed, and to
store what came back.

**Which lines belong to a period** is decided by ``gl_posting_date``, the date
the entry hits the ledger. A reversal keeps its original's posting date
(:func:`myntos.domain.ledger.service.reverse_cash_flow`), so a corrected entry
nets out in the period it was booked in rather than leaving a hole there and a
bump somewhere else, which is what a filed period has to be corrected for.

**Preserving filed term lengths.** Once a calendar year holds a filed return (or
a standing «filed elsewhere» declaration), that year's terms keep the
``period_type`` those filings were made under (:func:`effective_naering_for_year`).
Changing ``vat_period_type`` for a future year never hides historical filed
terms or exposes an already-reported year as an unfiled annual return.

Settlement and 2740 payment recognition live in :mod:`.settlement` and
:mod:`.payments` and are re-exported here so callers keep one import surface.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from sqlalchemy import ColumnElement, Select, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.mva import melding as melding_module
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva.codes import (
    OMVENDT_AVGIFTSPLIKT_CODES,
    SUPPORTED_CATEGORIES,
    Meldingskategori,
)
from myntos.domain.mva.errors import (
    FilingNotFoundError,
    InvalidPeriodError,
    MeldingNotBuildableError,
    UnsupportedCategoryError,
)
from myntos.domain.mva.melding import Melding, TaxedLine, Valideringsresultat
from myntos.domain.mva.models import FilingStatus, MvaFiling, MvaFilingDocument
from myntos.domain.mva.payments import (
    Payment as Payment,
)
from myntos.domain.mva.payments import (
    Settlement as Settlement,
)
from myntos.domain.mva.payments import (
    financial_year_closed_at as financial_year_closed_at,
)
from myntos.domain.mva.payments import (
    payments as payments,
)
from myntos.domain.mva.payments import (
    settlement_account_balance as settlement_account_balance,
)
from myntos.domain.mva.payments import (
    termin_of_filing as termin_of_filing,
)
from myntos.domain.mva.periods import (
    PeriodType,
    Termin,
    UnknownPeriodError,
    parse_period_type,
)
from myntos.domain.mva.settlement import (
    SettlementVoucherInfo as SettlementVoucherInfo,
)
from myntos.domain.mva.settlement import (
    post_settlement as post_settlement,
)
from myntos.domain.mva.settlement import (
    settlement_voucher_info as settlement_voucher_info,
)
from myntos.domain.mva.settlement import (
    to_settle as to_settle,
)
from myntos.domain.mva.settlement import (
    unsettled_terms as unsettled_terms,
)
from myntos.domain.mva.settlement import (
    vat_balances as vat_balances,
)

ZERO = Decimal("0.00")
_MAX_PG_INT32 = 2_147_483_647


# --- Settings ---------------------------------------------------------------------


def period_type_of(company: Company) -> PeriodType:
    """The main melding's term length. A second melding has its own (:mod:`.naering`)."""
    return naering_module.main_period_type(company)


def category_of(company: Company) -> Meldingskategori:
    """The main melding's category. A second melding has the other one (:mod:`.naering`)."""
    return naering_module.main_category(company)


def resolve_settings(
    company: Company, *, period_type: str | None = None, category: str | None = None
) -> tuple[Meldingskategori, PeriodType]:
    """Validate and resolve the target ``(category, period_type)`` without mutating ``company``."""
    chosen_category = category_of(company)
    if category is not None:
        try:
            chosen_category = Meldingskategori(category)
        except ValueError as error:
            raise UnsupportedCategoryError(f"ukjent meldingskategori: {category!r}") from error
        if chosen_category not in SUPPORTED_CATEGORIES:
            raise UnsupportedCategoryError(
                f"Myntos sender ikke mva-melding av typen «{chosen_category.value}» ennå"
            )

    chosen_period = period_type_of(company)
    if period_type is not None:
        try:
            chosen_period = parse_period_type(period_type)
        except UnknownPeriodError as error:
            raise InvalidPeriodError(str(error)) from error
    elif category is not None:
        if chosen_category is Meldingskategori.OMVENDT_AVGIFTSPLIKT:
            chosen_period = PeriodType.TRE_MAANEDER
        elif chosen_period is PeriodType.TRE_MAANEDER:
            chosen_period = (
                PeriodType.AAR
                if chosen_category is Meldingskategori.PRIMAERNAERING
                else PeriodType.TO_MAANEDER
            )

    if (
        chosen_category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
        and chosen_period is not PeriodType.TRE_MAANEDER
    ):
        raise InvalidPeriodError(
            "mva-melding for omvendt avgiftsplikt leveres kvartalsvis (treMaaneder)"
        )
    if (
        chosen_category is not Meldingskategori.OMVENDT_AVGIFTSPLIKT
        and chosen_period is PeriodType.TRE_MAANEDER
    ):
        raise InvalidPeriodError(
            "kvartalsvise terminer (treMaaneder) gjelder bare for omvendt avgiftsplikt"
        )
    return chosen_category, chosen_period


def update_settings(
    company: Company, *, period_type: str | None = None, category: str | None = None
) -> None:
    chosen_category, chosen_period = resolve_settings(
        company, period_type=period_type, category=category
    )
    company.vat_category = chosen_category.value
    company.vat_period_type = chosen_period.value


# --- Building the melding ---------------------------------------------------------


_LineRow = tuple[
    date, str, Decimal | None, Decimal, Decimal | None, Decimal | None, Decimal | None, str | None
]


def _company_lines(company_id: int) -> Select[_LineRow]:
    """Posted lines carrying a reportable tax code, with their posting date."""
    return (
        select(
            Transaction.gl_posting_date,
            TaxCode.standard_tax_code,
            TransactionLine.tax_rate,
            TransactionLine.debit,
            TransactionLine.tax_base,
            TransactionLine.debit_tax_amount,
            TransactionLine.credit_tax_amount,
            TransactionLine.vat_specification,
        )
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .join(TaxCode, TaxCode.id == TransactionLine.tax_code_id)
        .where(
            Journal.company_id == company_id,
            Transaction.posted_at.is_not(None),
            TaxCode.is_reportable.is_(True),
        )
    )


def _taxed(row: Sequence[object]) -> TaxedLine:
    # Read defensively: SQLite hands back what it stored, and a NULL tax column
    # on a line with a tax code is a broken posting that should count as zero
    # here rather than crash the page that would show it.
    _, code, rate, debit, base, debit_tax, credit_tax, spesifikasjon = row
    return TaxedLine(
        code=str(code),
        rate=rate if isinstance(rate, Decimal) else ZERO,
        is_debit=isinstance(debit, Decimal) and debit > ZERO,
        base=base if isinstance(base, Decimal) else ZERO,
        debit_tax=debit_tax if isinstance(debit_tax, Decimal) else ZERO,
        credit_tax=credit_tax if isinstance(credit_tax, Decimal) else ZERO,
        spesifikasjon=spesifikasjon if isinstance(spesifikasjon, str) else None,
    )


async def taxed_lines(
    db: AsyncSession, company: Company, start: date, end: date
) -> list[tuple[date, TaxedLine]]:
    rows = await db.execute(
        _company_lines(company.id).where(
            Transaction.gl_posting_date >= start, Transaction.gl_posting_date <= end
        )
    )
    return [(row[0], _taxed(row)) for row in rows]


async def taxed_lines_by_naering(
    db: AsyncSession,
    company: Company,
    start: date,
    end: date,
    setup: naering_module.Naeringer,
) -> list[tuple[date, Meldingskategori, TaxedLine]]:
    """The same lines, each with the melding it belongs to (:mod:`.naering`)."""
    rows = await db.execute(
        _company_lines(company.id)
        .add_columns(Account.account_number)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(Transaction.gl_posting_date >= start, Transaction.gl_posting_date <= end)
    )
    return [(row[0], setup.of_line(row[0], str(row[8])), _taxed(tuple(row)[:8])) for row in rows]


def _build(
    company: Company,
    termin: Termin,
    lines: list[TaxedLine],
    category: Meldingskategori | None = None,
) -> Melding:
    try:
        return melding_module.build(
            lines,
            termin=termin,
            category=category if category is not None else category_of(company),
            orgnr=company.orgnr,
        )
    except melding_module.MeldingError as error:
        raise MeldingNotBuildableError(str(error)) from error


async def closed_omvendt_terms(
    db: AsyncSession, company: Company, start: date, end: date
) -> list[Termin]:
    """Closed quarterly ``omvendtAvgiftsplikt`` terms overlapping ``[start, end]``.

    When an unregistered company files and settles Q1/Q3 under
    ``omvendtAvgiftsplikt`` and then registers mid-year for ordinary two-monthly
    VAT, ordinary ``2. termin (mars-april)`` and ``5. termin (september-oktober)``
    overlap March/September and must exclude reverse-charge lines already covered
    by the closed quarterly return.
    """
    closing = [s.value for s in FilingStatus if s.closes_term]
    rows = (
        await db.execute(
            select(MvaFiling.period_type, MvaFiling.year, MvaFiling.period_index)
            .where(
                MvaFiling.company_id == company.id,
                MvaFiling.category == Meldingskategori.OMVENDT_AVGIFTSPLIKT.value,
                MvaFiling.status.in_(closing),
                MvaFiling.year >= start.year,
                MvaFiling.year <= end.year,
            )
            .distinct()
        )
    ).all()
    overlapping: list[Termin] = []
    for raw_pt, yr, idx in rows:
        try:
            term = Termin(parse_period_type(str(raw_pt)), int(yr), int(idx))
        except UnknownPeriodError:
            continue
        if term.start <= end and term.end >= start:
            overlapping.append(term)
    overlapping.sort(key=lambda t: (t.start, t.end))
    return overlapping


def _covered_by_closed_omvendt(day: date, line: TaxedLine, omvendt_terms: Sequence[Termin]) -> bool:
    return (
        bool(omvendt_terms)
        and line.code in OMVENDT_AVGIFTSPLIKT_CODES
        and any(term.contains(day) for term in omvendt_terms)
    )


async def closed_omvendt_tx_pks(
    db: AsyncSession, company: Company, start: date, end: date
) -> list[int]:
    """Posted tx PKs in ``[start, end]`` covered by a closed ``omvendtAvgiftsplikt`` term."""
    omvendt_terms = await closed_omvendt_terms(db, company, start, end)
    if not omvendt_terms:
        return []
    date_windows = [
        and_(
            Transaction.gl_posting_date >= max(start, term.start),
            Transaction.gl_posting_date <= min(end, term.end),
        )
        for term in omvendt_terms
    ]
    rows = (
        await db.execute(
            select(TransactionLine.transaction_pk, TaxCode.standard_tax_code)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(TaxCode, TaxCode.id == TransactionLine.tax_code_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                TaxCode.is_reportable.is_(True),
                or_(*date_windows),
            )
        )
    ).all()
    codes_by_tx: dict[int, set[str]] = defaultdict(set)
    for tx_pk, std_code in rows:
        codes_by_tx[int(tx_pk)].add(str(std_code))
    return sorted(
        tx_pk
        for tx_pk, codes in codes_by_tx.items()
        if codes and codes.issubset(OMVENDT_AVGIFTSPLIKT_CODES)
    )


async def build_melding(
    db: AsyncSession,
    company: Company,
    termin: Termin,
    naering: naering_module.Naering | None = None,
    setup: naering_module.Naeringer | None = None,
) -> Melding:
    """One term's melding as the books have it now: the main melding's unless ``naering`` says.

    With one melding every reportable line of the term is in it, exactly as
    before there could be two. With two, each line goes to the melding its
    account and date say (:meth:`~.naering.Naeringer.of_line`). For ordinary
    meldinger, reverse-charge lines already covered by a closed
    ``omvendtAvgiftsplikt`` term are excluded so mid-year transitions never
    double-report overlapping March/September VAT.
    """
    if setup is None:
        setup = await naering_module.load(db, company)
    chosen = naering if naering is not None else setup.main
    omvendt_terms = (
        []
        if chosen.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
        else await closed_omvendt_terms(db, company, termin.start, termin.end)
    )
    if not setup.is_split:
        rows = await taxed_lines(db, company, termin.start, termin.end)
        return _build(
            company,
            termin,
            [
                line
                for day, line in rows
                if not _covered_by_closed_omvendt(day, line, omvendt_terms)
            ],
            chosen.category,
        )
    split = await taxed_lines_by_naering(db, company, termin.start, termin.end, setup)
    return _build(
        company,
        termin,
        [
            line
            for day, category, line in split
            if category is chosen.category
            and not _covered_by_closed_omvendt(day, line, omvendt_terms)
        ],
        chosen.category,
    )


async def build_all_naeringer(db: AsyncSession, company: Company, termin: Termin) -> Melding:
    """Every reportable line in the term's dates, whichever melding it belongs to.

    Not a melding anybody files. It is what the VAT accounts 2700 and 2710 hold
    for those dates, so it is what the reconciliation compares them with: the
    accounts cannot tell the two meldinger apart, and a difference between them
    and *all* the coded lines is still exactly "something was booked on a VAT
    account without a code".
    """
    rows = await taxed_lines(db, company, termin.start, termin.end)
    main_cat = category_of(company)
    omvendt_terms = (
        []
        if main_cat is Meldingskategori.OMVENDT_AVGIFTSPLIKT
        else await closed_omvendt_terms(db, company, termin.start, termin.end)
    )
    return _build(
        company,
        termin,
        [line for day, line in rows if not _covered_by_closed_omvendt(day, line, omvendt_terms)],
        main_cat,
    )


def content_hash(melding: Melding) -> str:
    """A fingerprint of what the melding *says*, for "has the ledger moved".

    Over the figures, the period, the category and the orgnr, and nothing that
    differs between two builds of the same thing.
    """
    payload = {
        "orgnr": melding.orgnr,
        "category": melding.category.value,
        "period": [melding.termin.period_type.value, melding.termin.year, melding.termin.index],
        "lines": [
            [
                line.mva_kode,
                line.spesifikasjon,
                None if line.grunnlag is None else str(line.grunnlag),
                None if line.sats is None else str(line.sats),
                str(line.merverdiavgift),
            ]
            for line in melding.lines
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def lines_snapshot(melding: Melding) -> list[dict[str, object]]:
    return [
        {
            "mva_kode": line.mva_kode,
            "spesifikasjon": line.spesifikasjon,
            "grunnlag": None if line.grunnlag is None else str(line.grunnlag),
            "sats": None if line.sats is None else str(line.sats),
            "merverdiavgift": str(line.merverdiavgift),
        }
        for line in melding.lines
    ]


# --- Overview & year-scoped period-type preservation ------------------------------


@dataclass(frozen=True)
class PeriodSummary:
    termin: Termin
    deadline: date
    melding: Melding
    # The newest row for the term that still stands: a statement taken back
    # (``opphevet``) is history, and says nothing about the term now.
    latest: MvaFiling | None
    # The most recent filing that actually reached Skatteetaten, which is the
    # one the ledger is compared against.
    filed: MvaFiling | None
    # A standing «filed from another program» statement, if there is one.
    elsewhere: MvaFiling | None = None

    @property
    def changed_since_filed(self) -> bool:
        return self.filed is not None and self.filed.content_hash != content_hash(self.melding)

    @property
    def closed(self) -> bool:
        """Filed from Myntos or said to be filed elsewhere: nothing is due here."""
        return self.filed is not None or self.elsewhere is not None


def standing(filings: Sequence[MvaFiling]) -> list[MvaFiling]:
    """The rows that still say something about the term, newest first."""
    return [f for f in filings if f.status != FilingStatus.OPPHEVET.value]


def standing_elsewhere(filings: Sequence[MvaFiling]) -> MvaFiling | None:
    return next((f for f in filings if f.status == FilingStatus.ANNET_PROGRAM.value), None)


def _filings_where(
    company: Company,
    chosen: naering_module.Naering,
    setup: naering_module.Naeringer,
) -> tuple[ColumnElement[bool], ...]:
    """Which filing rows belong to ``chosen``'s terms.

    With one melding, every row of the term length, whatever its category: a
    company that changed category kept seeing what it had filed before, and a
    company with one melding still does. With two, the category tells them
    apart, since both may well file every two months.
    """
    return (
        MvaFiling.company_id == company.id,
        MvaFiling.period_type == chosen.period_type.value,
        naering_module.filing_category_filter(chosen.category, is_split=setup.is_split),
    )


async def effective_period_types_by_year(
    db: AsyncSession,
    company: Company,
    chosen: naering_module.Naering,
    setup: naering_module.Naeringer,
    years: Sequence[int],
) -> dict[int, PeriodType]:
    """Per-year ``PeriodType`` preserving filed terms when settings change in a later year.

    For any year that already holds a closed filing (``sendt``, ``mottatt``, or
    ``annet_program``), returns the ``PeriodType`` those filings used (preferring
    Myntos-submitted filings over ``annet_program``, newest first). Years without
    closed filings use ``chosen.period_type``.
    """
    unique_years = sorted(set(years))
    if not unique_years:
        return {}
    closing = [s.value for s in FilingStatus if s.closes_term]
    where: list[ColumnElement[bool]] = [
        MvaFiling.company_id == company.id,
        MvaFiling.year.in_(unique_years),
        MvaFiling.status.in_(closing),
        naering_module.filing_category_filter(chosen.category, is_split=setup.is_split),
    ]
    rows = (
        await db.execute(
            select(MvaFiling.year, MvaFiling.period_type, MvaFiling.status)
            .where(*where)
            .order_by(MvaFiling.id.desc())
        )
    ).all()

    by_year_filed: dict[int, PeriodType] = {}
    by_year_elsewhere: dict[int, PeriodType] = {}
    for yr, raw_pt, raw_status in rows:
        try:
            parsed = parse_period_type(str(raw_pt))
        except UnknownPeriodError:
            continue
        if FilingStatus(str(raw_status)).is_filed:
            by_year_filed.setdefault(int(yr), parsed)
        else:
            by_year_elsewhere.setdefault(int(yr), parsed)

    return {
        yr: by_year_filed.get(yr) or by_year_elsewhere.get(yr) or chosen.period_type
        for yr in unique_years
    }


async def effective_naering_for_year(
    db: AsyncSession,
    company: Company,
    chosen: naering_module.Naering,
    setup: naering_module.Naeringer,
    year: int,
) -> naering_module.Naering:
    """Return ``chosen`` with ``period_type`` pinned to ``year``'s filed schedule if any."""
    resolved = await effective_period_types_by_year(db, company, chosen, setup, [year])
    effective_pt = resolved.get(year, chosen.period_type)
    if effective_pt is chosen.period_type:
        return chosen
    return replace(chosen, period_type=effective_pt)


async def year_overview(
    db: AsyncSession,
    company: Company,
    year: int,
    naering: naering_module.Naering | None = None,
    setup: naering_module.Naeringer | None = None,
) -> list[PeriodSummary]:
    """Every period of ``year`` of one melding, each as the ledger has it now.

    One query for the lines and one for the filings, partitioned here, rather
    than a pair per period: a monthly filer has twelve. The second melding has
    no terms before the day it starts. If ``year`` already has filed returns
    under a prior ``period_type``, those terms are preserved so filed terms
    never vanish when the company switches terminlengde for a later year.
    """
    if setup is None:
        setup = await naering_module.load(db, company)
    base_chosen = naering if naering is not None else setup.main
    chosen = await effective_naering_for_year(db, company, base_chosen, setup, year)
    periods = chosen.terminer(year)
    if not periods:
        return []
    omvendt_terms = (
        []
        if chosen.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
        else await closed_omvendt_terms(db, company, periods[0].start, periods[-1].end)
    )
    if setup.is_split:
        split = await taxed_lines_by_naering(db, company, periods[0].start, periods[-1].end, setup)
        rows = [
            (day, line)
            for day, category, line in split
            if category is chosen.category
            and not _covered_by_closed_omvendt(day, line, omvendt_terms)
        ]
    else:
        raw_rows = await taxed_lines(db, company, periods[0].start, periods[-1].end)
        rows = [
            (day, line)
            for day, line in raw_rows
            if not _covered_by_closed_omvendt(day, line, omvendt_terms)
        ]
    filings = list(
        await db.scalars(
            select(MvaFiling)
            .where(*_filings_where(company, chosen, setup), MvaFiling.year == year)
            .order_by(MvaFiling.id.desc())
        )
    )

    summaries: list[PeriodSummary] = []
    for termin in periods:
        lines = [line for day, line in rows if termin.contains(day)]
        mine = standing([f for f in filings if f.period_index == termin.index])
        summaries.append(
            PeriodSummary(
                termin=termin,
                deadline=termin.deadline(chosen.category),
                melding=_build(company, termin, lines, chosen.category),
                latest=mine[0] if mine else None,
                filed=next((f for f in mine if FilingStatus(f.status).is_filed), None),
                elsewhere=standing_elsewhere(mine),
            )
        )
    return summaries


async def closing_filings(
    db: AsyncSession,
    company: Company,
    naering: naering_module.Naering,
    setup: naering_module.Naeringer,
    years: Sequence[int],
) -> dict[tuple[int, int], MvaFiling]:
    """The row that closes each term of ``naering`` in ``years``, keyed by (year, index).

    Without building a melding: the deadline list asks only whether each term
    is done, and computing every term's figures from the ledger to answer that
    would cost the whole year's lines per year asked. A filing from Myntos is
    preferred over a statement that another program filed it, because it is
    the one with a receipt.
    """
    if not years:
        return {}
    period_types = await effective_period_types_by_year(db, company, naering, setup, years)
    where: list[ColumnElement[bool]] = [
        MvaFiling.company_id == company.id,
        MvaFiling.year.in_(list(years)),
        naering_module.filing_category_filter(naering.category, is_split=setup.is_split),
    ]
    filings = [
        f
        for f in await db.scalars(select(MvaFiling).where(*where).order_by(MvaFiling.id.desc()))
        if f.period_type == period_types.get(f.year, naering.period_type).value
    ]
    closing: dict[tuple[int, int], MvaFiling] = {}
    for key in {(f.year, f.period_index) for f in filings}:
        mine = standing([f for f in filings if (f.year, f.period_index) == key])
        found = next((f for f in mine if FilingStatus(f.status).is_filed), None)
        found = found or standing_elsewhere(mine)
        if found is not None:
            closing[key] = found
    return closing


async def filings_for(
    db: AsyncSession,
    company: Company,
    termin: Termin,
    naering: naering_module.Naering | None = None,
    setup: naering_module.Naeringer | None = None,
) -> list[MvaFiling]:
    """Every row for one term of one melding, newest first, statements taken back included."""
    if setup is None:
        setup = await naering_module.load(db, company)
    chosen = naering if naering is not None else setup.main
    if chosen.period_type is not termin.period_type:
        chosen = replace(chosen, period_type=termin.period_type)
    return list(
        await db.scalars(
            select(MvaFiling)
            .where(
                *_filings_where(company, chosen, setup),
                MvaFiling.year == termin.year,
                MvaFiling.period_index == termin.index,
            )
            .options(selectinload(MvaFiling.documents))
            .order_by(MvaFiling.id.desc())
            .execution_options(populate_existing=True)
        )
    )


async def get_filing(
    db: AsyncSession, company: Company, filing_id: int, *, lock: bool = False
) -> MvaFiling:
    """One filing, looked up through its company like every sub-resource.

    ``lock`` takes the row for the rest of the request (``SELECT … FOR UPDATE``
    on PostgreSQL; SQLite has one writer anyway). The submission asks for it,
    because two presses of the button that both read "validert" before either
    wrote "sendt" would file the melding twice.
    """
    if filing_id < 1 or filing_id > _MAX_PG_INT32:
        raise FilingNotFoundError("finner ikke mva-meldingen")
    query = (
        select(MvaFiling)
        .where(MvaFiling.id == filing_id, MvaFiling.company_id == company.id)
        .options(selectinload(MvaFiling.documents))
    )
    if lock:
        query = query.with_for_update(of=MvaFiling).execution_options(populate_existing=True)
    filing = await db.scalar(query)
    if filing is None:
        raise FilingNotFoundError("finner ikke mva-meldingen")
    return filing


# --- Recording what happened ------------------------------------------------------


async def record_validation(
    db: AsyncSession,
    *,
    company: Company,
    melding: Melding,
    reference: str,
    xml: bytes,
    validation_xml: bytes,
    result: Valideringsresultat,
    merknad: str | None,
    user_id: int | None,
) -> MvaFiling:
    filing = MvaFiling(
        company_id=company.id,
        year=melding.termin.year,
        period_type=melding.termin.period_type.value,
        period_index=melding.termin.index,
        category=melding.category.value,
        status=(FilingStatus.AVVIST if result.blocks_submission else FilingStatus.VALIDERT).value,
        reference=reference,
        melding_xml=xml.decode("utf-8"),
        content_hash=content_hash(melding),
        fastsatt_merverdiavgift=melding.fastsatt_merverdiavgift,
        lines=lines_snapshot(melding),
        merknad=merknad,
        validation_status=result.status[:64],
        validation_xml=validation_xml.decode("utf-8", errors="replace"),
        validated_at=utc_now(),
        created_by_user_id=user_id,
        documents=[],
    )
    db.add(filing)
    await db.flush()
    return filing


async def record_document(
    db: AsyncSession,
    filing: MvaFiling,
    *,
    data_type: str,
    filename: str,
    content_type: str,
    content: bytes,
    storage_key: str,
) -> MvaFilingDocument:
    document = MvaFilingDocument(
        filing_id=filing.id,
        data_type=data_type,
        filename=filename,
        content_type=content_type,
        byte_size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_key=storage_key,
        fetched_at=utc_now(),
    )
    filing.documents.append(document)
    await db.flush()
    return document


def record_payment(filing: MvaFiling, payment: melding_module.Betalingsinformasjon) -> None:
    filing.payment_kid = payment.kid
    filing.payment_amount = payment.beloep
    filing.payment_due = payment.betalingsfrist
    filing.payment_account = payment.kontonummer


def is_past(termin: Termin, today: date) -> bool:
    return today > termin.end


def latest_filed(filings: Sequence[MvaFiling]) -> MvaFiling | None:
    return next((f for f in filings if FilingStatus(f.status).is_filed), None)
