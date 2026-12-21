"""The books brought over: every year in the previous program's SAF-T files, in one go.

:mod:`myntos.saft.opening_import` reads one file's balances and
:mod:`myntos.saft.voucher_import` one year's vouchers, each for the company's
first year in Myntos and nothing else. This package takes every file a person
has, one per financial year, and brings all of them over in one atomic database
transaction while streaming one year's vouchers at a time in memory:

**The earliest file is where the books start.** Its opening balances are the
inngående balanse, posted on its 1 January, and the years in between are the
vouchers of each file. Myntos opens the years before its first one to take them
(:func:`myntos.domain.ledger.service.open_earlier_years`), and carries proven
pre-2022 VAT rates back once the earlier years have streamed through
(:func:`myntos.domain.ledger.service.extend_observed_tax_rates`).

**An opening balance already posted for a later year is replaced, not doubled.**
A standing opening balance for a later year is reversed and the new one posted
for the earliest year in one step (:func:`myntos.domain.arsoppgjor.opening.post_opening`
with ``correct``), preserving any account the person had moved.

**The files must be in a row, and only the last may be unfinished.** Validation
uses each file's header and master files (:attr:`SourceFile.balances`) before
any year's vouchers are loaded.

**What each year names and the books lack is added on demand**: accounts,
customers and suppliers, and avdelinger and products, under the person's name.

**Flat memory across decades.** Each year's vouchers are loaded via
:meth:`SourceFile.load`, planned, flushed and expunged from the SQLAlchemy
identity map (:func:`myntos.saft.voucher_import.post`), and discarded before
the next year is read. :data:`MAX_FILES` (100) and :data:`MAX_TOTAL_LINES`
(1 000 000) bound runaway uploads while handling multi-decade histories.

**All of it, or none of it.** :func:`apply` does everything in the session it
is given and says what it did; the caller commits, or rolls back to show the
same report as a preview (:mod:`myntos.saft.jobs`).
"""

from __future__ import annotations

from myntos.saft.move.ordering import order_files
from myntos.saft.move.runner import apply
from myntos.saft.move.setup import observed_rates, record_observed_rates
from myntos.saft.move.types import (
    MAX_FILES,
    MAX_TOTAL_LINES,
    ZERO,
    MoveReport,
    OpeningAction,
    OpeningReport,
    ProgressCallback,
    SourceFile,
    YearFinding,
    YearReport,
)

__all__ = [
    "MAX_FILES",
    "MAX_TOTAL_LINES",
    "ZERO",
    "MoveReport",
    "OpeningAction",
    "OpeningReport",
    "ProgressCallback",
    "SourceFile",
    "YearFinding",
    "YearReport",
    "apply",
    "observed_rates",
    "order_files",
    "record_observed_rates",
]
