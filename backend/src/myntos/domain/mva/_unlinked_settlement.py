"""Deterministic matching of unlinked MVA settlement vouchers to their owning term."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import CompoundSelect, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger.chart import (
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    ROUNDING_ACCOUNT,
    SETTLEMENT_JOURNAL_ID,
    SETTLEMENT_VOUCHER_TYPE,
)
from myntos.domain.ledger.models import Account, Company, Journal, Transaction, TransactionLine
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.mva.periods import terminer as build_terminer

if TYPE_CHECKING:
    from myntos.domain.mva.settlement import VatBalances

ZERO = Decimal("0.00")
_LATE_SETTLEMENT_WINDOW = timedelta(days=115)
_SETTLEMENT_SOURCE_PREFIX = "MVA-"


def _settlement_source_id(termin: Termin, category: Meldingskategori) -> str:
    """Canonical ``source_document_id`` tagging a settlement voucher to its exact term."""
    return (
        f"{_SETTLEMENT_SOURCE_PREFIX}{termin.year}-{termin.period_type.value}-"
        f"{termin.index}-{category.value}"
    )


def _parse_settlement_source_id(
    raw: str | None,
) -> tuple[Termin, Meldingskategori] | None:
    """Parse ``MVA-<year>-<period_type>-<index>-<category>`` back into ``(Termin, category)``."""
    if not raw or not raw.startswith(_SETTLEMENT_SOURCE_PREFIX):
        return None
    parts = raw[len(_SETTLEMENT_SOURCE_PREFIX) :].split("-", 3)
    if len(parts) != 4:
        return None
    year_str, period_str, idx_str, cat_str = parts
    try:
        termin = Termin(PeriodType(period_str), int(year_str), int(idx_str))
        category = Meldingskategori(cat_str)
    except (ValueError, KeyError):
        return None
    return termin, category


def _settlement_day_for(company: Company, termin: Termin) -> date:
    return termin.end if company.wound_up_on is None else min(termin.end, company.wound_up_on)


def _match_term_from_description(
    description: str | None,
    candidates: Sequence[Termin],
    posting_date: date,
    company: Company,
) -> Termin | None:
    """Identify a term explicitly named in a settlement voucher's description."""
    desc_l = (description or "").strip().lower()
    if not desc_l:
        return None

    exact_label = [t for t in candidates if t.label.lower() in desc_l]
    if len(exact_label) == 1:
        return exact_label[0]

    name_and_year = [t for t in candidates if t.name.lower() in desc_l and str(t.year) in desc_l]
    if len(name_and_year) == 1:
        return name_and_year[0]

    recent = [
        t
        for t in candidates
        if _settlement_day_for(company, t)
        <= posting_date
        <= _settlement_day_for(company, t) + _LATE_SETTLEMENT_WINDOW
    ]
    if not recent:
        return None

    by_name = [t for t in recent if t.name.lower() in desc_l]
    if len(by_name) == 1:
        return by_name[0]

    by_ordinal = [
        t
        for t in recent
        if t.period_type is not PeriodType.AAR
        and re.search(
            rf"(?<!\d){t.index}\.\s*termin(?!\d)|(?<!\d)termin\s+{t.index}(?!\d)",
            desc_l,
        )
    ]
    if len(by_ordinal) == 1:
        return by_ordinal[0]

    return None


async def _resolve_unlinked_settlement_owner(
    db: AsyncSession,
    *,
    company: Company,
    tx: Transaction,
    moved: VatBalances,
    period_type: PeriodType,
    booked_cache: dict[Termin, VatBalances],
    load_booked: Callable[[Termin], Awaitable[VatBalances]],
) -> tuple[Termin, Meldingskategori | None] | None:
    """Assign an unlinked settlement voucher deterministically to at most one term."""
    parsed = _parse_settlement_source_id(tx.source_document_id)
    if parsed is not None:
        return parsed

    d = tx.gl_posting_date
    candidates: list[Termin] = []
    for y in (d.year - 1, d.year):
        if 2000 <= y <= 2100:
            candidates.extend(build_terminer(period_type, y))
    if company.wound_up_on is not None:
        # Terms starting after winding-up cannot exist; leaving them in would
        # clamp every later term's settlement day to wound_up_on and make
        # same_day ambiguous for the final term's settlement voucher.
        candidates = [t for t in candidates if t.start <= company.wound_up_on]

    described = _match_term_from_description(tx.description, candidates, d, company)
    if described is not None:
        return described, None

    same_day = [t for t in candidates if _settlement_day_for(company, t) == d]
    if len(same_day) == 1:
        return same_day[0], None

    ended = [
        t
        for t in candidates
        if _settlement_day_for(company, t)
        < d
        <= _settlement_day_for(company, t) + _LATE_SETTLEMENT_WINDOW
    ]
    if not ended:
        return None

    exact_amount_matches: list[Termin] = []
    for cand in ended:
        if cand not in booked_cache:
            booked_cache[cand] = await load_booked(cand)
        booked = booked_cache[cand]
        if (
            booked.output == moved.output
            and booked.input == moved.input
            and booked.import_input == moved.import_input
        ):
            exact_amount_matches.append(cand)
    if exact_amount_matches:
        return max(exact_amount_matches, key=lambda t: t.end), None

    return max(ended, key=lambda t: t.end), None


def _category_matches_unlinked(
    owner_cat: Meldingskategori | None,
    target_cat: Meldingskategori,
    *,
    is_split: bool,
) -> bool:
    if owner_cat is None:
        return True
    if is_split or target_cat is Meldingskategori.OMVENDT_AVGIFTSPLIKT:
        return owner_cat == target_cat
    return owner_cat is not Meldingskategori.OMVENDT_AVGIFTSPLIKT


async def unlinked_settlement_totals(
    db: AsyncSession,
    company: Company,
    termin: Termin,
    category: Meldingskategori,
    *,
    linked_vouchers: CompoundSelect[tuple[int | None]],
    load_booked: Callable[[Termin], Awaitable[VatBalances]],
    is_split: bool = False,
    tagged_only: bool = False,
) -> tuple[VatBalances, Decimal]:
    """Unlinked settlement VAT balances and 7740 rounding belonging to ``termin``.

    Assigns every unlinked settlement voucher deterministically to at most one
    term via (1) canonical ``source_document_id`` tag, (2) term label/ordinal in
    the description, (3) exact term closing date, or (4) nearest/exact-amount
    ended term within 115 days before a late posting date. Returns both the
    moved VAT balances and the net 7740 rounding (credit - debit) so
    :func:`~myntos.domain.mva.settlement._rounding_to_settle` never double-posts
    øre rounding onto 2740/7740.
    """
    from myntos.domain.mva.settlement import VatBalances

    if is_split or category is Meldingskategori.OMVENDT_AVGIFTSPLIKT:
        expected_sources: tuple[str, ...] = (_settlement_source_id(termin, category),)
    else:
        expected_sources = (
            _settlement_source_id(termin, Meldingskategori.ALMINNELIG),
            _settlement_source_id(termin, Meldingskategori.PRIMAERNAERING),
        )
    date_filter = (
        Transaction.source_document_id.in_(expected_sources)
        if tagged_only
        else or_(
            Transaction.source_document_id.in_(expected_sources),
            (
                (Transaction.gl_posting_date >= termin.start)
                & (Transaction.gl_posting_date <= termin.end + _LATE_SETTLEMENT_WINDOW)
            ),
        )
    )
    roots = list(
        await db.scalars(
            select(Transaction)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.is_(None),
                or_(
                    Journal.journal_id == SETTLEMENT_JOURNAL_ID,
                    Transaction.voucher_type == SETTLEMENT_VOUCHER_TYPE,
                ),
                Transaction.id.not_in(linked_vouchers),
                date_filter,
            )
            .order_by(Transaction.gl_posting_date.asc(), Transaction.id.asc())
        )
    )
    if not roots:
        return VatBalances(output=ZERO, input=ZERO, import_input=ZERO), ZERO

    root_ids = [r.id for r in roots]
    line_rows = await db.execute(
        select(
            func.coalesce(Transaction.reverses_transaction_pk, Transaction.id),
            Account.account_number,
            func.sum(TransactionLine.debit),
            func.sum(TransactionLine.credit),
        )
        .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            Account.company_id == company.id,
            Transaction.posted_at.is_not(None),
            or_(
                Transaction.id.in_(root_ids),
                Transaction.reverses_transaction_pk.in_(root_ids),
            ),
            Account.account_number.in_(
                (
                    OUTPUT_VAT_ACCOUNT,
                    INPUT_VAT_ACCOUNT,
                    IMPORT_INPUT_VAT_ACCOUNT,
                    ROUNDING_ACCOUNT,
                )
            ),
        )
        .group_by(
            func.coalesce(Transaction.reverses_transaction_pk, Transaction.id),
            Account.account_number,
        )
    )
    by_root: dict[int, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for root_pk, number, debit, credit in line_rows:
        if number == OUTPUT_VAT_ACCOUNT:
            by_root[int(root_pk)][OUTPUT_VAT_ACCOUNT] += (debit or ZERO) - (credit or ZERO)
        elif number == IMPORT_INPUT_VAT_ACCOUNT:
            by_root[int(root_pk)][IMPORT_INPUT_VAT_ACCOUNT] += (credit or ZERO) - (debit or ZERO)
        elif number == ROUNDING_ACCOUNT:
            by_root[int(root_pk)][ROUNDING_ACCOUNT] += (credit or ZERO) - (debit or ZERO)
        else:
            by_root[int(root_pk)][INPUT_VAT_ACCOUNT] += (credit or ZERO) - (debit or ZERO)

    booked_cache: dict[Termin, VatBalances] = {}
    output = ZERO
    input_ = ZERO
    import_input = ZERO
    rounding = ZERO
    for root in roots:
        acc_map = by_root.get(root.id)
        if not acc_map:
            continue
        moved = VatBalances(
            output=acc_map[OUTPUT_VAT_ACCOUNT],
            input=acc_map[INPUT_VAT_ACCOUNT],
            import_input=acc_map[IMPORT_INPUT_VAT_ACCOUNT],
        )
        root_rounding = acc_map[ROUNDING_ACCOUNT]
        if (
            moved.output == ZERO
            and moved.input == ZERO
            and moved.import_input == ZERO
            and root_rounding == ZERO
        ):
            continue
        owner = await _resolve_unlinked_settlement_owner(
            db,
            company=company,
            tx=root,
            moved=moved,
            period_type=termin.period_type,
            booked_cache=booked_cache,
            load_booked=load_booked,
        )
        if owner is None:
            continue
        owner_termin, owner_cat = owner
        if owner_termin == termin and _category_matches_unlinked(
            owner_cat, category, is_split=is_split
        ):
            output += moved.output
            input_ += moved.input
            import_input += moved.import_input
            rounding += root_rounding

    return VatBalances(output=output, input=input_, import_input=import_input), rounding
