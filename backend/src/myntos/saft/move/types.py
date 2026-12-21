"""Data types and hard bounds for multi-year SAF-T moves."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal

from myntos.domain.arsoppgjor.findings import Finding, Severity
from myntos.saft.mapping import AccountMappingChoice, SourceAccountSummary
from myntos.saft.opening_import import AccountToAdd, PartyToAdd
from myntos.saft.reader import SaftBalances, SaftEntries
from myntos.saft.voucher_import import DimensionToAdd, MonthCount

ZERO = Decimal("0.00")

#: Anti-abuse cap on files per move. Because :func:`myntos.saft.move.apply`
#: streams one year at a time and releases flushed ORM rows per year, 100
#: annual files (a century of books) stays flat in memory while still refusing
#: runaway ZIP archives before unpacking. Callers with even older histories
#: can pass ``fra_aar`` to import from a chosen start year.
MAX_FILES = 100

#: Cumulative voucher-line budget across all years in a single atomic move.
#: Keeps one PostgreSQL transaction and worker request bounded even if a
#: multi-decade export contains very dense ledgers; callers exceeding this can
#: pass ``fra_aar`` to import from a later start year.
MAX_TOTAL_LINES = 1_000_000

#: Findings the move resolves itself by adding what is missing, so the person is
#: shown what will be added instead of being told to add it.
_RESOLVED_BY_ADDING = frozenset({"kontoer_mangler", "parter_mangler", "dimensjoner_mangler"})

#: ``none``: the earliest file opens at zero (the books start in its year), so
#: there is no opening balance to post, and one standing for a later year is
#: only reversed.
OpeningAction = Literal["post", "replace", "keep", "none"]

#: Optional progress hook invoked before streaming each open year:
#: ``(year, zero_based_index, total_years, file_name)``.
ProgressCallback = Callable[[int, int, int, str], Awaitable[None]]


@dataclass(frozen=True)
class SourceFile:
    """One uploaded file, either already parsed or lazy-loaded on its year's turn."""

    name: str
    entries: SaftEntries | None = None
    balances_only: SaftBalances | None = None
    load_entries: Callable[[], Awaitable[SaftEntries]] | None = None

    def __post_init__(self) -> None:
        if self.entries is None and (self.balances_only is None or self.load_entries is None):
            raise ValueError("SourceFile requires entries or both balances_only and load_entries")

    @property
    def balances(self) -> SaftBalances:
        """Header and master-file balances, available without loading vouchers."""
        if self.entries is not None:
            return self.entries.balances
        assert self.balances_only is not None  # noqa: S101 - guaranteed by __post_init__
        return self.balances_only

    async def load(self) -> SaftEntries:
        """Return full entries (header, master files, and vouchers) for this year."""
        if self.entries is not None:
            return self.entries
        assert self.load_entries is not None  # noqa: S101 - guaranteed by __post_init__
        return await self.load_entries()


@dataclass(frozen=True)
class YearFinding:
    """A finding, and the year it is about (None for the move as a whole)."""

    year: int | None
    finding: Finding


@dataclass(frozen=True)
class YearReport:
    year: int
    file_name: str
    software: str | None
    start: date
    end: date
    #: Whether the file runs to 31 December. Only the last year may not.
    complete: bool
    through: date
    #: Whether the year is new in Myntos: opened by this move.
    opened: bool
    vouchers: int
    lines: int
    first_date: date | None
    last_date: date | None
    already_imported: int
    later: int
    months: list[MonthCount]
    software_id: str | None = None


@dataclass(frozen=True)
class OpeningReport:
    year: int
    action: OpeningAction
    #: The voucher number of the opening balance replaced, when one is.
    replaces: str | None
    replaces_year: int | None
    lines: int
    total: Decimal


@dataclass
class MoveReport:
    """What the move does, or did."""

    years: list[YearReport]
    opening: OpeningReport | None
    #: The company's first year in Myntos before the move, and after it.
    first_year_before: int | None
    first_year_after: int
    years_opened: list[int]
    accounts_to_add: list[AccountToAdd]
    parties_to_add: list[PartyToAdd]
    dimensions_to_add: list[DimensionToAdd]
    findings: list[YearFinding] = field(default_factory=list)
    #: Active source accounts seen across all uploaded years, with balances & active targets.
    source_accounts: list[SourceAccountSummary] = field(default_factory=list)
    #: Effective source-account overrides applied during this move (auto-proposed or user-chosen).
    account_mappings: dict[str, AccountMappingChoice] = field(default_factory=dict)
    #: Count of zero-balance, zero-line template accounts omitted from ``source_accounts``.
    unused_source_accounts: int = 0

    @property
    def vouchers(self) -> int:
        return sum(year.vouchers for year in self.years)

    @property
    def blocking(self) -> list[YearFinding]:
        return [item for item in self.findings if item.finding.severity is Severity.FEIL]

    @property
    def postable(self) -> bool:
        opening = self.opening
        changes = self.vouchers > 0 or (
            opening is not None
            and (opening.action in ("post", "replace") or opening.replaces is not None)
        )
        return changes and not self.blocking
