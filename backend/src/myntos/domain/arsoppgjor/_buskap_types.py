"""Pure value types, account mapping, and constants for the farm year-end count (buskap).

Split out of :mod:`myntos.domain.arsoppgjor.buskap` to keep each module focused
and under the modularity limit. Every symbol here is re-exported from
:mod:`myntos.domain.arsoppgjor.buskap`.
"""

from __future__ import annotations

import enum
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from myntos.domain.arsoppgjor import takseringsregler as regler
from myntos.domain.arsoppgjor.findings import Finding, blocking
from myntos.domain.arsoppgjor.landbruk_models import FarmCount, FarmCountLine
from myntos.domain.arsoppgjor.takseringsregler import Kind
from myntos.domain.ledger.models import FinancialYear

ZERO = Decimal("0.00")
_QUANTITY_STEP = Decimal("0.001")
_UNIT_STEP = Decimal("0.0001")

# SAF-T TransactionType on the count's voucher and its reversals.
COUNT_VOUCHER_TYPE = "beholdningsendring"


class Side(enum.StrEnum):
    #: 1 January: last year's closing rows, or typed in the first year.
    INNGAENDE = "inngaende"
    #: 31 December: what was counted, and what posts.
    UTGAENDE = "utgaende"


class OpeningSource(enum.StrEnum):
    FORRIGE_TELLING = "forrige_telling"
    OPPGITT = "oppgitt"
    #: Stored by a withdrawal: an empty list that says no count stands.
    TRUKKET = "trukket"


@dataclass(frozen=True)
class KindAccounts:
    balance: str
    change: str
    #: The næringsspesifikasjon's element in ``SpesifikasjonAvSkattemessigVarelager``.
    naeringsspesifikasjon: str
    label: str


KIND_ACCOUNTS: dict[Kind, KindAccounts] = {
    Kind.BUSKAP: KindAccounts("1450", "4690", "buskap", "Buskap"),
    Kind.EGENPRODUSERT: KindAccounts(
        "1490",
        "4290",
        "selvprodusertVareBenyttetIEgenProduksjon",
        "Egenproduserte varer til eget bruk",
    ),
    Kind.INNKJOPT: KindAccounts(
        "1400", "4090", "raavareOgInnkjoeptHalvfabrikata", "Innkjøpt fôr, gjødsel og såvarer"
    ),
}


def kind_of_account(number: str) -> Kind | None:
    """The kind an account in NIBIO's inventory ranges holds, or None outside them.

    NIBIO: 1400-1439 innkjøpte varer, 1440-1449 egenproduserte, 1451-1458
    buskap by species. Myntos's own 1490 is the farm's own feed (NIBIO's 1490
    is «Biologiske eiendeler»; docs/landbruk.md has the conflict).
    """
    if len(number) != 4 or not number.isascii() or not number.isdigit():
        return None
    n = int(number)
    if 1450 <= n <= 1459:
        return Kind.BUSKAP
    if 1400 <= n <= 1439:
        return Kind.INNKJOPT
    if 1440 <= n <= 1449 or n == 1490:
        return Kind.EGENPRODUSERT
    return None


@dataclass(frozen=True)
class CountLineInput:
    """One row as a person typed it."""

    side: str
    category: str
    quantity: Decimal
    description: str = ""
    #: Only for ``annet``: the category says it otherwise.
    kind: str | None = None
    unit: str | None = None
    #: None: the category's own rule.
    valuation: str | None = None
    #: Required for kostpris and verdsatt, and for every opening row typed.
    unit_value: Decimal | None = None
    account_number: str | None = None


@dataclass(frozen=True)
class CountLine:
    side: Side
    kind: Kind
    category: str
    label: str
    description: str
    quantity: Decimal
    unit: str
    valuation: str
    unit_value: Decimal
    value: Decimal
    account_number: str
    nibio: str | None = None


@dataclass(frozen=True)
class AccountChange:
    account_number: str
    account_description: str | None
    kind: Kind
    #: What the books say on 31 December without this year's count.
    booked: Decimal
    counted: Decimal
    #: The opening rows' total, and the books' on 1 January.
    opening_counted: Decimal
    opening_booked: Decimal

    @property
    def change(self) -> Decimal:
        return self.counted - self.booked


@dataclass(frozen=True)
class PlannedCountLine:
    account_number: str
    description: str
    debit: Decimal = ZERO
    credit: Decimal = ZERO


@dataclass(frozen=True)
class KindTotal:
    kind: Kind
    naeringsspesifikasjon: str
    opening: Decimal
    closing: Decimal


@dataclass(frozen=True)
class CountReview:
    year: int
    counted_on: date | None
    opening_source: OpeningSource
    opening: list[CountLine]
    closing: list[CountLine]
    accounts: list[AccountChange]
    voucher_lines: list[PlannedCountLine]
    totals: list[KindTotal]
    findings: list[Finding]

    @property
    def postable(self) -> bool:
        return not blocking(self.findings)


@dataclass(frozen=True)
class CountView:
    """A stored list, as it was posted."""

    id: int
    year: int
    counted_on: date
    opening_source: str
    corrects_id: int | None
    voucher_id: int | None
    voucher_no: str | None
    created_by_user_id: int | None
    created_at: datetime
    opening: list[CountLine]
    closing: list[CountLine]
    totals: list[KindTotal]

    @property
    def withdrawn(self) -> bool:
        return self.opening_source == OpeningSource.TRUKKET


@dataclass(frozen=True)
class BookedAccount:
    account_number: str
    account_description: str
    kind: Kind
    balance: Decimal


@dataclass(frozen=True)
class CountState:
    year: int
    counted_on: date | None
    #: Why nothing may be posted for the year now, or None.
    refusal: str | None
    rates: regler.YearRates | None
    #: The categories offered: the year's, else the latest published year's,
    #: whose normalverdi lines the review then refuses.
    catalogue: regler.YearRates
    opening_source: OpeningSource
    #: Last year's closing rows when there is a count to copy them from.
    opening: list[CountLine]
    #: Accounts in the ranges with a balance on 31 December before the count:
    #: each needs a line, so the page proposes one per account.
    booked: list[BookedAccount]
    standing: CountView | None
    history: list[CountView]


def catalogue(year: int) -> regler.YearRates:
    """The year's categories, or the nearest published year's when the year has none."""
    found = regler.for_year(year)
    if found is not None:
        return found
    years = regler.known_years()
    earlier = [y for y in years if y < year]
    chosen = earlier[-1] if earlier else years[0]
    return regler.RATES[chosen]


def year_refusal(fiscal: FinancialYear | None, year: int) -> str | None:
    if fiscal is None:
        return (
            f"selskapet har ikke regnskapsåret {year} i Myntos. En telling føres i et år "
            "regnskapet føres her"
        )
    if fiscal.closed_at is not None:
        return f"regnskapsåret {year} er avsluttet. Gjenåpne året først hvis tellingen må rettes"
    return None


def _line_of(row: FarmCountLine, year: int) -> CountLine:
    entry = catalogue(year).category(row.category)
    return CountLine(
        side=Side(row.side),
        kind=Kind(row.kind),
        category=row.category,
        label=entry.label if entry is not None else row.description,
        description=row.description,
        quantity=row.quantity,
        unit=row.unit,
        valuation=row.valuation,
        unit_value=row.unit_value,
        value=row.value,
        account_number=row.account_number,
        nibio=entry.nibio if entry is not None else None,
    )


def _totals(opening: Sequence[CountLine], closing: Sequence[CountLine]) -> list[KindTotal]:
    return [
        KindTotal(
            kind=kind,
            naeringsspesifikasjon=accounts.naeringsspesifikasjon,
            opening=sum((li.value for li in opening if li.kind is kind), ZERO),
            closing=sum((li.value for li in closing if li.kind is kind), ZERO),
        )
        for kind, accounts in KIND_ACCOUNTS.items()
    ]


def _view(row: FarmCount, numbers: dict[int, str]) -> CountView:
    lines = [_line_of(line, row.financial_year) for line in row.lines]
    opening = [li for li in lines if li.side is Side.INNGAENDE]
    closing = [li for li in lines if li.side is Side.UTGAENDE]
    return CountView(
        id=row.id,
        year=row.financial_year,
        counted_on=row.counted_on,
        opening_source=row.opening_source,
        corrects_id=row.corrects_id,
        voucher_id=row.transaction_pk,
        voucher_no=numbers.get(row.transaction_pk) if row.transaction_pk else None,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
        opening=opening,
        closing=closing,
        totals=_totals(opening, closing),
    )


def _as_opening(line: CountLine) -> CountLine:
    return CountLine(
        side=Side.INNGAENDE,
        kind=line.kind,
        category=line.category,
        label=line.label,
        description=line.description,
        quantity=line.quantity,
        unit=line.unit,
        valuation=line.valuation,
        unit_value=line.unit_value,
        value=line.value,
        account_number=line.account_number,
        nibio=line.nibio,
    )
