"""Cross-source and unstable-reference deduplication for imported bank lines.

Bank movements arrive in Myntos through three paths; live Open Banking / PSD2
sync (``ztl-v2``), ISO 20022 ``camt.053`` XML uploads (``001.xx``), and bank
CSV exports (``csv-v1``). Exact ``(bank_account_id, dedup_key)`` matching handles
repeated exports from the same source when references are stable, but duplicates
can still arise when:

1. A bank rotates or changes a PSD2 ``transactionId`` across syncs (for example
   encrypted ``enc!!`` identifiers, provisional intraday references replaced at
   end-of-day settlement, or an entry arriving without ``transactionId`` first
   and gaining one later).
2. A ``transactionId``-less entry gains enriched metadata (counterparty name,
   remittance, KID, value date, or purpose text) on a subsequent sync, or
   ``/entries/extended`` temporarily falls back to ``/entries``, changing its
   ``fp:`` fingerprint hash.
3. The same period is imported across two different sources in either order
   (CSV → PSD2, ``camt.053`` → PSD2, PSD2 → ``camt.053``, or CSV → ``camt.053``).
4. A booking date shifts by 1-2 days between intraday/UTC representation and
   final bank settlement while carrying the same strong ``EndToEndId`` or KID.

This module implements a conservative, accounting-safe three-pass planner:

- **Pass 1 (exact ``dedup_key``):** preserves strict ``409 bank_statement_conflict``
  semantics whenever an already-stored reference reappears with a different
  date, amount, or direction, and repairs truncated legacy references.
- **Pass 2 (semantic multiset pairing):** pairs remaining incoming entries 1-to-1
  against unconsumed existing lines on the same bank account, preferring exact
  ``EndToEndId`` / KID / text / date / matched-line affinity, refusing to pair
  conflicting non-empty KIDs or ``EndToEndId``s, and preserving genuinely
  distinct identical bookings on the same day (e.g. two 25 kr card fees both
  present in the bank's response).
- **Pass 3 (PSD2 self-healing):** when a live ``ztl-v2`` sync proves fewer
  movements exist for a date/direction/amount than currently sit in the DB
  across separate statements, safely prunes excess **unmatched** duplicate rows
  while always preserving reconciled rows (migrating the fresher ZTL reference
  and ``dedup_key`` onto the matched keeper). Archived ``BankStatementFile``
  documents and posted vouchers are never modified or deleted.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.bank import camt
from myntos.domain.bank.errors import BankStatementConflictError
from myntos.domain.bank.models import (
    MAX_BANK_REFERENCE_LENGTH,
    BankLineTransferPair,
    BankLineVoucherMatch,
    BankStatement,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import BankVoucherSplitLine
from myntos.domain.ledger.cashflow import CashFlowDirection

from ._common import _ORE, logger

ImportSourceKind = Literal["psd2", "ztl-v2", "camt053", "direct-api", "csv-v1"]
PlannedRowStatus = Literal["ny", "finnes", "overlapp"]


@dataclass(frozen=True)
class _SourceCapabilities:
    """Deduplication capabilities for an incoming bank-statement source kind."""

    #: Deduplicate intra-batch duplicates sharing a strong EndToEndId.
    dedup_intra_batch_e2e: bool
    #: Pair ±2-day shifted booking dates sharing an identical strong EndToEndId or KID.
    allows_shift_match: bool
    #: Refresh stored provider references/dedup keys on lines from the same PSD2 source.
    refreshes_provider_ref: bool
    #: Prune unmatched duplicate lines disproved by a full live PSD2 window response.
    supports_self_heal: bool
    #: Restrict semantic matching against already-stored camt.053 entries to fp: rows only.
    camt_strict_same_source: bool = False


_PSD2_CAPABILITIES = _SourceCapabilities(
    dedup_intra_batch_e2e=True,
    allows_shift_match=True,
    refreshes_provider_ref=True,
    supports_self_heal=True,
)

_SOURCE_CAPABILITIES: dict[str, _SourceCapabilities] = {
    "psd2": _PSD2_CAPABILITIES,
    "direct-api": _SourceCapabilities(
        dedup_intra_batch_e2e=True,
        allows_shift_match=True,
        refreshes_provider_ref=False,
        supports_self_heal=False,
    ),
    "camt053": _SourceCapabilities(
        dedup_intra_batch_e2e=False,
        allows_shift_match=True,
        refreshes_provider_ref=False,
        supports_self_heal=False,
        camt_strict_same_source=True,
    ),
    "csv-v1": _SourceCapabilities(
        dedup_intra_batch_e2e=False,
        allows_shift_match=False,
        refreshes_provider_ref=False,
        supports_self_heal=False,
    ),
}


def _capabilities_for(source: str) -> _SourceCapabilities:
    from myntos.integrations import open_banking

    if source == "psd2" or open_banking.is_psd2_statement_format(source):
        return _PSD2_CAPABILITIES
    return _SOURCE_CAPABILITIES[source]


_MIN_STRONG_E2E_LENGTH = 6
_MIN_KID_LENGTH = 5
_DATE_SHIFT_MAX_DAYS = 2
_TRUNCATION_BOUNDARY_THRESHOLD = 200
_IN_CHUNK_SIZE = 5_000
_PLACEHOLDER_E2E_TOKENS: frozenset[str] = frozenset(
    {"NOTPROVIDED", "NONE", "NULL", "N/A", "000000", "00000000"}
)
_NOISE_TOKENS: frozenset[str] = frozenset(
    {"asa", "ans", "norge", "norway", "bank", "as", "betaling", "overforing", "overføring"}
)


@dataclass(frozen=True)
class PlannedBankLine:
    """One incoming parsed entry classified as new, exact-known, or semantic overlap."""

    dedup_key: str
    entry: camt.ParsedEntry
    status: PlannedRowStatus
    matched_existing_id: int | None = None

    @property
    def known(self) -> bool:
        return self.status != "ny"


@dataclass(frozen=True)
class DedupPlanResult:
    """Result of planning incoming bank entries against existing lines on one account."""

    rows: list[PlannedBankLine]
    existing_in_period: int
    healed_duplicates: int = 0


def _cut(value: str | None, length: int) -> str | None:
    return value[:length] if value else None


def _norm_e2e(value: str | None) -> str | None:
    """Normalize an ISO 20022 EndToEndId, returning ``None`` for blank/placeholder values."""
    if not value:
        return None
    cleaned = "".join(value.split()).upper()
    if not cleaned or cleaned in _PLACEHOLDER_E2E_TOKENS:
        return None
    return cleaned


def _strong_e2e(value: str | None) -> str | None:
    """Return a normalized EndToEndId only when long enough to identify one transfer."""
    norm = _norm_e2e(value)
    if norm is None or len(norm) < _MIN_STRONG_E2E_LENGTH or len(set(norm)) <= 1:
        return None
    return norm


def _norm_kid(value: str | None) -> str | None:
    """Normalize a Norwegian KID when it contains at least 5 digits."""
    if not value:
        return None
    cleaned = "".join(value.split())
    if len(cleaned) < _MIN_KID_LENGTH or not cleaned.isdigit():
        return None
    return cleaned


def _line_currency(line: BankStatementLine) -> str:
    return (line.currency or camt.NOK).strip().upper()


def _entry_currency(entry: camt.ParsedEntry) -> str:
    return (entry.original_currency or entry.currency or camt.NOK).strip().upper()


def _line_amount(line: BankStatementLine) -> Decimal:
    return Decimal(str(line.amount)).quantize(_ORE)


def _entry_amount(entry: camt.ParsedEntry) -> Decimal:
    return entry.amount.quantize(_ORE)


def _line_source(line: BankStatementLine) -> str:
    stmt = line.__dict__.get("statement")
    if stmt is None:
        return ""
    stmt_file = stmt.__dict__.get("file")
    if stmt_file is None:
        return ""
    return str(stmt_file.camt_version or "").strip()


def _is_psd2_line(line: BankStatementLine) -> bool:
    from myntos.integrations import open_banking

    return open_banking.is_psd2_statement_format(_line_source(line))


def _is_camt053_line(line: BankStatementLine) -> bool:
    return _line_source(line).startswith("001.")


def _text_tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    return {
        tok
        for tok in re.findall(r"[a-zæøå0-9]+", text.casefold())
        if len(tok) >= 3 and tok not in _NOISE_TOKENS
    }


def _assert_same(
    key: str,
    entry: camt.ParsedEntry,
    booking_date: date,
    amount: Decimal,
    direction: CashFlowDirection,
) -> None:
    """A line we already hold must say what it said the first time.

    Only reachable for a bank reference: a fingerprint *is* those fields, so a
    changed one is a different fingerprint and simply a new line.
    """
    if (entry.booking_date, entry.amount.quantize(_ORE), entry.direction) == (
        booking_date,
        Decimal(str(amount)).quantize(_ORE),
        direction,
    ):
        return
    reference = key.removeprefix("ref:")
    raise BankStatementConflictError(
        f"bankreferansen {reference} er allerede importert med {direction.value} {amount} "
        f"kroner bokført {booking_date.isoformat()}, men denne filen sier "
        f"{entry.direction.value} {entry.amount} kroner bokført {entry.booking_date.isoformat()}. "
        "Filen er ikke importert. Kontakt banken om utskriften er rettet"
    )


def _entries_compatible(existing: BankStatementLine, incoming: camt.ParsedEntry) -> bool:
    """True when ``incoming`` can legally represent the same movement as ``existing``."""
    if existing.direction is not incoming.direction:
        return False
    if _line_amount(existing) != _entry_amount(incoming):
        return False
    if _line_currency(existing) != _entry_currency(incoming):
        return False
    ex_kid = _norm_kid(existing.kid)
    in_kid = _norm_kid(incoming.kid)
    if ex_kid is not None and in_kid is not None and ex_kid != in_kid:
        return False
    ex_e2e = _norm_e2e(existing.end_to_end_id)
    in_e2e = _norm_e2e(incoming.end_to_end_id)
    return not (ex_e2e is not None and in_e2e is not None and ex_e2e != in_e2e)


def _lines_compatible(a: BankStatementLine, b: BankStatementLine) -> bool:
    """True when two persisted lines can represent the same underlying bank movement."""
    if a.direction is not b.direction:
        return False
    if _line_amount(a) != _line_amount(b):
        return False
    if _line_currency(a) != _line_currency(b):
        return False
    a_kid = _norm_kid(a.kid)
    b_kid = _norm_kid(b.kid)
    if a_kid is not None and b_kid is not None and a_kid != b_kid:
        return False
    a_e2e = _norm_e2e(a.end_to_end_id)
    b_e2e = _norm_e2e(b.end_to_end_id)
    return not (a_e2e is not None and b_e2e is not None and a_e2e != b_e2e)


def _shares_strong_identity(
    kid_a: str | None, e2e_a: str | None, kid_b: str | None, e2e_b: str | None
) -> bool:
    s_e2e_a = _strong_e2e(e2e_a)
    s_e2e_b = _strong_e2e(e2e_b)
    if s_e2e_a is not None and s_e2e_a == s_e2e_b:
        return True
    n_kid_a = _norm_kid(kid_a)
    n_kid_b = _norm_kid(kid_b)
    return n_kid_a is not None and n_kid_a == n_kid_b


def _match_score(
    existing: BankStatementLine,
    incoming: camt.ParsedEntry,
    *,
    is_matched: bool,
) -> tuple[int, int, int, int, int, int]:
    """Higher tuple = stronger affinity between ``existing`` and ``incoming``."""
    same_e2e = (
        1
        if (_strong_e2e(existing.end_to_end_id) is not None)
        and (_strong_e2e(existing.end_to_end_id) == _strong_e2e(incoming.end_to_end_id))
        else 0
    )
    same_kid = (
        1
        if (_norm_kid(existing.kid) is not None)
        and (_norm_kid(existing.kid) == _norm_kid(incoming.kid))
        else 0
    )
    same_date = 1 if existing.booking_date == incoming.booking_date else 0
    ex_tokens = (
        _text_tokens(existing.counterparty_name)
        | _text_tokens(existing.remittance)
        | _text_tokens(existing.additional_info)
    )
    in_tokens = (
        _text_tokens(incoming.counterparty_name)
        | _text_tokens(incoming.remittance)
        | _text_tokens(incoming.additional_info)
    )
    overlap = len(ex_tokens & in_tokens)
    same_value_date = (
        1 if existing.value_date is not None and existing.value_date == incoming.value_date else 0
    )
    return (same_e2e, same_kid, same_date, overlap, same_value_date, 1 if is_matched else 0)


def _enrich_line_from_entry(
    line: BankStatementLine,
    entry: camt.ParsedEntry,
    *,
    incoming_key: str,
    incoming_source: ImportSourceKind,
    occupied_keys: set[str],
    allow_key_update: bool,
) -> None:
    """Fill blank metadata and refresh stale ZTL references without touching accounting facts.

    Never alters ``booking_date``, ``amount``, ``direction``, ``currency``, or
    reconciliation links.
    """
    if line.value_date is None and entry.value_date is not None:
        line.value_date = entry.value_date
    if not line.counterparty_name and entry.counterparty_name:
        line.counterparty_name = _cut(entry.counterparty_name, 255)
    if not line.remittance and entry.remittance:
        line.remittance = _cut(entry.remittance, 1000)
    if not line.kid and entry.kid:
        line.kid = _cut(entry.kid, 64)
    if not line.end_to_end_id and entry.end_to_end_id:
        line.end_to_end_id = _cut(entry.end_to_end_id, 64)
    if not line.additional_info and entry.additional_info:
        line.additional_info = _cut(entry.additional_info, 500)

    caps = _capabilities_for(incoming_source)
    full_ref = _cut(entry.bank_reference, MAX_BANK_REFERENCE_LENGTH)
    if full_ref and (
        not line.bank_reference
        or (len(full_ref) > len(line.bank_reference) and full_ref.startswith(line.bank_reference))
        or (caps.refreshes_provider_ref and _is_psd2_line(line) and line.bank_reference != full_ref)
    ):
        line.bank_reference = full_ref

    if (
        allow_key_update
        and caps.refreshes_provider_ref
        and _is_psd2_line(line)
        and incoming_key != line.dedup_key
        and incoming_key not in occupied_keys
    ):
        occupied_keys.discard(line.dedup_key)
        line.dedup_key = incoming_key
        occupied_keys.add(incoming_key)


def _enrich_line_from_sibling(keeper: BankStatementLine, donor: BankStatementLine) -> None:
    """Copy any missing descriptive metadata from a pruned duplicate onto ``keeper``."""
    if keeper.value_date is None and donor.value_date is not None:
        keeper.value_date = donor.value_date
    if not keeper.counterparty_name and donor.counterparty_name:
        keeper.counterparty_name = donor.counterparty_name
    if not keeper.remittance and donor.remittance:
        keeper.remittance = donor.remittance
    if not keeper.kid and donor.kid:
        keeper.kid = donor.kid
    if not keeper.end_to_end_id and donor.end_to_end_id:
        keeper.end_to_end_id = donor.end_to_end_id
    if not keeper.additional_info and donor.additional_info:
        keeper.additional_info = donor.additional_info
    if not keeper.bank_reference and donor.bank_reference:
        keeper.bank_reference = donor.bank_reference


async def _load_held_lines(
    db: AsyncSession,
    *,
    company_id: int,
    bank_account_id: int,
    keys: Sequence[str],
) -> dict[str, BankStatementLine]:
    unique_keys = list(dict.fromkeys(keys))
    if not unique_keys:
        return {}
    held: dict[str, BankStatementLine] = {}
    for start in range(0, len(unique_keys), _IN_CHUNK_SIZE):
        batch = unique_keys[start : start + _IN_CHUNK_SIZE]
        rows = await db.scalars(
            select(BankStatementLine)
            .where(
                BankStatementLine.company_id == company_id,
                BankStatementLine.bank_account_id == bank_account_id,
                BankStatementLine.dedup_key.in_(batch),
            )
            .options(
                selectinload(BankStatementLine.statement).selectinload(BankStatement.file),
                selectinload(BankStatementLine.voucher_matches),
            )
        )
        for line in rows:
            held[line.dedup_key] = line
    return held


async def _load_period_lines(
    db: AsyncSession,
    *,
    company_id: int,
    bank_account_id: int,
    min_date: date,
    max_date: date,
) -> list[BankStatementLine]:
    return list(
        await db.scalars(
            select(BankStatementLine)
            .where(
                BankStatementLine.company_id == company_id,
                BankStatementLine.bank_account_id == bank_account_id,
                BankStatementLine.booking_date >= min_date,
                BankStatementLine.booking_date <= max_date,
            )
            .options(
                selectinload(BankStatementLine.statement).selectinload(BankStatement.file),
                selectinload(BankStatementLine.voucher_matches),
            )
            .order_by(BankStatementLine.booking_date.asc(), BankStatementLine.id.asc())
        )
    )


async def _load_split_matched_ids(
    db: AsyncSession, *, company_id: int, line_ids: Sequence[int]
) -> set[int]:
    unique_ids = list(dict.fromkeys(line_ids))
    if not unique_ids:
        return set()
    matched: set[int] = set()
    for start in range(0, len(unique_ids), _IN_CHUNK_SIZE):
        batch = unique_ids[start : start + _IN_CHUNK_SIZE]
        matched.update(
            await db.scalars(
                select(BankVoucherSplitLine.bank_line_id).where(
                    BankVoucherSplitLine.company_id == company_id,
                    BankVoucherSplitLine.bank_line_id.in_(batch),
                )
            )
        )
    return matched


def _is_effectively_matched(line: BankStatementLine, split_ids: set[int]) -> bool:
    return line.is_matched or line.id in split_ids


async def _is_line_matched_in_db(
    db: AsyncSession, *, company_id: int, line: BankStatementLine
) -> bool:
    """Re-verify across all four reconciliation tables while holding ``FOR UPDATE``."""
    if line.is_matched:
        return True
    has_multi = await db.scalar(
        select(BankLineVoucherMatch.id)
        .where(
            BankLineVoucherMatch.company_id == company_id,
            BankLineVoucherMatch.bank_line_id == line.id,
        )
        .limit(1)
    )
    if has_multi is not None:
        return True
    has_split = await db.scalar(
        select(BankVoucherSplitLine.id)
        .where(
            BankVoucherSplitLine.company_id == company_id,
            BankVoucherSplitLine.bank_line_id == line.id,
        )
        .limit(1)
    )
    if has_split is not None:
        return True
    has_transfer = await db.scalar(
        select(BankLineTransferPair.id)
        .where(
            BankLineTransferPair.company_id == company_id,
            or_(
                BankLineTransferPair.from_line_id == line.id,
                BankLineTransferPair.to_line_id == line.id,
            ),
        )
        .limit(1)
    )
    return has_transfer is not None


async def _lock_lines_for_heal(
    db: AsyncSession, *, company_id: int, line_ids: Sequence[int]
) -> dict[int, BankStatementLine]:
    """Lock target ``BankStatementLine`` rows in strict ascending ID order with fresh state."""
    ordered = sorted(set(line_ids))
    if not ordered:
        return {}
    locked: dict[int, BankStatementLine] = {}
    for start in range(0, len(ordered), _IN_CHUNK_SIZE):
        batch = ordered[start : start + _IN_CHUNK_SIZE]
        rows = await db.scalars(
            select(BankStatementLine)
            .where(
                BankStatementLine.company_id == company_id,
                BankStatementLine.id.in_(batch),
            )
            .options(
                selectinload(BankStatementLine.statement).selectinload(BankStatement.file),
                selectinload(BankStatementLine.voucher_matches),
            )
            .order_by(BankStatementLine.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        for row in rows:
            locked[row.id] = row
    return locked


def _eligible_for_semantic_match(
    existing: BankStatementLine, *, incoming_source: ImportSourceKind
) -> bool:
    caps = _capabilities_for(incoming_source)
    if not caps.camt_strict_same_source:
        return True
    # For camt.053 uploads: match cross-source rows (PSD2 / direct-api / csv-v1) or
    # fingerprint-only rows (fp:), while keeping distinct AcctSvcrRef entries
    # across two camt.053 statements strictly separate.
    return (not _is_camt053_line(existing)) or existing.dedup_key.startswith("fp:")


def _can_pair_for_heal(
    stale: BankStatementLine,
    kept: BankStatementLine,
) -> bool:
    """True when ``stale`` and ``kept`` are provably duplicates of one movement."""
    if stale.id == kept.id or not _lines_compatible(stale, kept):
        return False
    # Never prune two lines when neither came from PSD2 sync.
    if not (_is_psd2_line(stale) or _is_psd2_line(kept)):
        return False
    same_day = stale.booking_date == kept.booking_date
    strong_id = _shares_strong_identity(
        stale.kid, stale.end_to_end_id, kept.kid, kept.end_to_end_id
    )
    if not same_day and (
        not strong_id or abs((stale.booking_date - kept.booking_date).days) > _DATE_SHIFT_MAX_DAYS
    ):
        return False
    # Two rows from the same statement are distinct bookings unless both carry
    # the exact same strong EndToEndId/KID on a PSD2 statement.
    return not (
        stale.statement_id == kept.statement_id and not (strong_id and _is_psd2_line(stale))
    )


async def _heal_excess_ztl_duplicates(
    db: AsyncSession,
    *,
    company_id: int,
    bank_account_id: int,
    period_lines: list[BankStatementLine],
    paired_db_ids: set[int],
    split_ids: set[int],
    incoming_keys: set[str],
    occupied_keys: set[str],
    effective_from: date,
    effective_to: date,
    min_returned_date: date,
    total_returned: int,
    already_locked: bool = False,
) -> int:
    """Prune pre-existing unmatched duplicate lines disproved by a live ZTL sync.

    When a prior bug/ID-rotation/cross-source import left two rows in
    ``bank_statement_line`` for one real bank movement, the live ZTL response
    covers that day with only ``K`` entries while the DB holds ``M > K`` rows.
    If one row is matched to a voucher and the other is unmatched, the matched
    row is **always** kept and receives the fresher ZTL reference and
    ``dedup_key`` while the unmatched duplicate is removed.
    """
    if not already_locked and period_lines:
        # Lock every candidate line in ONE ascending-ID FOR UPDATE batch up front
        # so multi-iteration healing can never AB-BA deadlock with ascending lockers.
        locked_map = await _lock_lines_for_heal(
            db, company_id=company_id, line_ids=[line.id for line in period_lines]
        )
        period_lines = [locked_map[line.id] for line in period_lines if line.id in locked_map]

    paired_lines = [line for line in period_lines if line.id in paired_db_ids]
    unconsumed = [line for line in period_lines if line.id not in paired_db_ids]
    if not unconsumed or not paired_lines:
        return 0

    deleted_ids: set[int] = set()
    healed = 0

    for stale in unconsumed:
        if stale.id in deleted_ids:
            continue
        if stale.booking_date < effective_from or stale.booking_date > effective_to:
            continue
        # Guard against a potentially truncated large response cutting off the
        # oldest day mid-day.
        if total_returned >= _TRUNCATION_BOUNDARY_THRESHOLD and (
            stale.booking_date == min_returned_date
        ):
            continue
        # Stale row's dedup_key must not itself be in the live ZTL response.
        if stale.dedup_key in incoming_keys:
            continue

        candidates = [
            kept
            for kept in paired_lines
            if kept.id not in deleted_ids and _can_pair_for_heal(stale, kept)
        ]
        if not candidates:
            continue

        stale_matched = _is_effectively_matched(stale, split_ids)
        if stale_matched:
            # Prefer swapping with an UNMATCHED paired row so reconciled work is
            # never lost. If all paired rows are also matched, touch nothing.
            unmatched_candidates = [
                c for c in candidates if not _is_effectively_matched(c, split_ids)
            ]
            if not unmatched_candidates:
                continue
            fresh_drop = unmatched_candidates[0]
            if await _is_line_matched_in_db(db, company_id=company_id, line=fresh_drop):
                continue

            new_key = fresh_drop.dedup_key
            new_ref = fresh_drop.bank_reference
            drop_is_psd2 = _is_psd2_line(fresh_drop)
            _enrich_line_from_sibling(stale, fresh_drop)

            occupied_keys.discard(fresh_drop.dedup_key)
            deleted_ids.add(fresh_drop.id)
            paired_lines = [p for p in paired_lines if p.id != fresh_drop.id]
            await db.delete(fresh_drop)
            await db.flush()

            if new_ref and (not stale.bank_reference or (_is_psd2_line(stale) and drop_is_psd2)):
                stale.bank_reference = new_ref
            if _is_psd2_line(stale) and new_key not in occupied_keys:
                occupied_keys.discard(stale.dedup_key)
                stale.dedup_key = new_key
                occupied_keys.add(new_key)
            paired_lines.append(stale)
            healed += 1
        else:
            # ``stale`` is unmatched: prefer keeping a matched paired row, else
            # the first paired live row.
            candidates.sort(
                key=lambda c: (
                    1 if _is_effectively_matched(c, split_ids) else 0,
                    1 if c.dedup_key in incoming_keys else 0,
                    c.id,
                ),
                reverse=True,
            )
            fresh_keeper = candidates[0]
            if await _is_line_matched_in_db(db, company_id=company_id, line=stale):
                continue

            _enrich_line_from_sibling(fresh_keeper, stale)
            occupied_keys.discard(stale.dedup_key)
            deleted_ids.add(stale.id)
            await db.delete(stale)
            healed += 1

    if healed:
        await db.flush()
        logger.info(
            "Self-healed %d duplicate unmatched bank statement line(s) for company=%s account=%s",
            healed,
            company_id,
            bank_account_id,
        )
    return healed


async def plan_bank_lines(
    db: AsyncSession,
    *,
    company_id: int,
    bank_account_id: int,
    entries: Sequence[camt.ParsedEntry],
    source: ImportSourceKind,
    skip_semantic_matches: bool = True,
    mutate_existing: bool = True,
    heal_duplicates: bool = False,
    sync_from_date: date | None = None,
    sync_to_date: date | None = None,
    claimed_keys: dict[str, camt.ParsedEntry] | None = None,
    consumed_db_ids: set[int] | None = None,
) -> DedupPlanResult:
    """Classify ``entries`` as ``ny``, ``finnes``, or ``overlapp`` against existing rows.

    When ``mutate_existing`` is False (CSV dry-run preview), performs zero writes
    to ORM instances or the database.
    """
    if not entries:
        return DedupPlanResult(rows=[], existing_in_period=0, healed_duplicates=0)

    keys = camt.dedup_keys(entries)
    held = await _load_held_lines(
        db,
        company_id=company_id,
        bank_account_id=bank_account_id,
        keys=keys,
    )

    min_entry_date = min(e.booking_date for e in entries)
    max_entry_date = max(e.booking_date for e in entries)
    low_anchor = min(min_entry_date, sync_from_date or min_entry_date)
    high_anchor = max(max_entry_date, sync_to_date or max_entry_date)
    shift = timedelta(days=_DATE_SHIFT_MAX_DAYS)
    query_min = date.min if low_anchor <= date.min + shift else low_anchor - shift
    query_max = date.max if high_anchor >= date.max - shift else high_anchor + shift

    period_lines = await _load_period_lines(
        db,
        company_id=company_id,
        bank_account_id=bank_account_id,
        min_date=query_min,
        max_date=query_max,
    )
    existing_in_period = sum(
        1 for line in period_lines if min_entry_date <= line.booking_date <= max_entry_date
    )

    all_loaded_ids = sorted(
        {line.id for line in period_lines} | {line.id for line in held.values()}
    )
    key_set = set(keys)
    if mutate_existing and all_loaded_ids:
        # Pre-lock every BankStatementLine that Pass 1/2/3 may enrich or prune
        # in ONE ascending-ID FOR UPDATE batch so arbitrary flush order or
        # multi-iteration self-healing never AB-BA deadlocks with ascending lockers.
        locked_map = await _lock_lines_for_heal(db, company_id=company_id, line_ids=all_loaded_ids)
        period_lines = [locked_map[line.id] for line in period_lines if line.id in locked_map]
        held = {row.dedup_key: row for row in locked_map.values() if row.dedup_key in key_set}
        all_loaded_ids = sorted(locked_map)
    split_ids = await _load_split_matched_ids(db, company_id=company_id, line_ids=all_loaded_ids)

    occupied_keys: set[str] = set(held.keys()) | {line.dedup_key for line in period_lines}
    batch_claimed: dict[str, camt.ParsedEntry] = claimed_keys if claimed_keys is not None else {}
    consumed: set[int] = consumed_db_ids if consumed_db_ids is not None else set()
    paired_this_call: set[int] = set()

    # Pass 1: exact dedup_key matching (enforcing bank_reference conflict checks)
    # plus intra-batch strong EndToEndId duplicate protection for live API sources.
    caps = _capabilities_for(source)
    preliminary: list[tuple[str, camt.ParsedEntry, PlannedRowStatus | None, int | None]] = []
    seen_strong_e2e: set[tuple[date, CashFlowDirection, Decimal, str, str]] = set()

    for key, entry in zip(keys, entries, strict=True):
        s_e2e = _strong_e2e(entry.end_to_end_id) if caps.dedup_intra_batch_e2e else None
        e2e_sig = (
            (
                entry.booking_date,
                entry.direction,
                _entry_amount(entry),
                _entry_currency(entry),
                s_e2e,
            )
            if s_e2e is not None
            else None
        )
        prev = held.get(key)
        earlier = batch_claimed.get(key)
        if prev is not None:
            _assert_same(key, entry, prev.booking_date, prev.amount, prev.direction)
            consumed.add(prev.id)
            paired_this_call.add(prev.id)
            if e2e_sig is not None:
                seen_strong_e2e.add(e2e_sig)
            if mutate_existing:
                _enrich_line_from_entry(
                    prev,
                    entry,
                    incoming_key=key,
                    incoming_source=source,
                    occupied_keys=occupied_keys,
                    allow_key_update=False,
                )
            preliminary.append((key, entry, "finnes", prev.id))
            continue
        if earlier is not None:
            _assert_same(key, entry, earlier.booking_date, earlier.amount, earlier.direction)
            if e2e_sig is not None:
                seen_strong_e2e.add(e2e_sig)
            preliminary.append((key, entry, "finnes", None))
            continue

        # Intra-response duplicate guard for PSD2: if a bank returns the exact
        # same movement twice inside one response with different transactionIds
        # (or one missing transactionId) but identical strong EndToEndId, keep
        # only the first occurrence.
        if e2e_sig is not None:
            if e2e_sig in seen_strong_e2e:
                preliminary.append((key, entry, "overlapp", None))
                continue
            seen_strong_e2e.add(e2e_sig)

        batch_claimed[key] = entry
        preliminary.append((key, entry, None, None))

    # Pass 2: 1-to-1 semantic multiset pairing against unconsumed existing DB rows.
    pool: list[BankStatementLine] = [
        line
        for line in period_lines
        if line.id not in consumed and _eligible_for_semantic_match(line, incoming_source=source)
    ]

    planned_rows: list[PlannedBankLine] = []
    for key, entry, fixed_status, matched_id in preliminary:
        if fixed_status is not None:
            planned_rows.append(
                PlannedBankLine(
                    dedup_key=key,
                    entry=entry,
                    status=fixed_status,
                    matched_existing_id=matched_id,
                )
            )
            continue

        best: BankStatementLine | None = None
        if skip_semantic_matches and pool:
            # Tier 1: exact booking_date + compatible (direction, amount, currency, KID, E2E).
            exact_day_candidates = [
                line
                for line in pool
                if line.booking_date == entry.booking_date and _entries_compatible(line, entry)
            ]
            if exact_day_candidates:
                exact_day_candidates.sort(
                    key=lambda line: (
                        _match_score(
                            line,
                            entry,
                            is_matched=_is_effectively_matched(line, split_ids),
                        ),
                        -line.id,
                    ),
                    reverse=True,
                )
                best = exact_day_candidates[0]
            elif caps.allows_shift_match:
                # Tier 2: ±2 day booking-date shift carrying identical strong EndToEndId or KID.
                shifted_candidates = [
                    line
                    for line in pool
                    if abs((line.booking_date - entry.booking_date).days) <= _DATE_SHIFT_MAX_DAYS
                    and _entries_compatible(line, entry)
                    and _shares_strong_identity(
                        line.kid, line.end_to_end_id, entry.kid, entry.end_to_end_id
                    )
                ]
                if shifted_candidates:
                    shifted_candidates.sort(
                        key=lambda line: (
                            _match_score(
                                line,
                                entry,
                                is_matched=_is_effectively_matched(line, split_ids),
                            ),
                            -abs((line.booking_date - entry.booking_date).days),
                            -line.id,
                        ),
                        reverse=True,
                    )
                    best = shifted_candidates[0]

        if best is not None:
            pool.remove(best)
            consumed.add(best.id)
            paired_this_call.add(best.id)
            if mutate_existing:
                _enrich_line_from_entry(
                    best,
                    entry,
                    incoming_key=key,
                    incoming_source=source,
                    occupied_keys=occupied_keys,
                    allow_key_update=True,
                )
            planned_rows.append(
                PlannedBankLine(
                    dedup_key=key,
                    entry=entry,
                    status="overlapp",
                    matched_existing_id=best.id,
                )
            )
            continue

        occupied_keys.add(key)
        planned_rows.append(PlannedBankLine(dedup_key=key, entry=entry, status="ny"))

    healed = 0
    if heal_duplicates and mutate_existing and caps.supports_self_heal:
        healed = await _heal_excess_ztl_duplicates(
            db,
            company_id=company_id,
            bank_account_id=bank_account_id,
            period_lines=period_lines,
            paired_db_ids=paired_this_call,
            split_ids=split_ids,
            incoming_keys=set(keys),
            occupied_keys=occupied_keys,
            effective_from=sync_from_date or min_entry_date,
            effective_to=sync_to_date or max_entry_date,
            min_returned_date=min_entry_date,
            total_returned=len(entries),
            already_locked=True,
        )

    return DedupPlanResult(
        rows=planned_rows,
        existing_in_period=existing_in_period,
        healed_duplicates=healed,
    )
