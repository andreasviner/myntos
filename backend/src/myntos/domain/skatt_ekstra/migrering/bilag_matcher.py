"""Deterministic voucher matching for uploaded bilag ZIP archive members."""

from __future__ import annotations

import re
from dataclasses import dataclass

from myntos.domain.ledger.models import Transaction

# Structured voucher directory names used by Fiken, Myntos dumps, and similar
# exports (e.g. ``bilag/2026/78-46-fiken-bilag-2026-03-30.jpg``).
_VOUCHER_DIR_NAMES = frozenset({"bilag", "bilagsvedlegg", "vouchers"})
# Export folders whose files are keyed by pay date, invoice number, or inbox
# order rather than accounting voucher number. Never guess a voucher from
# filenames inside these folders: archive them safely as unmatched instead.
_NON_VOUCHER_DIR_NAMES = frozenset(
    {
        "lønnsslipp",
        "lonnsslipp",
        "lønnsslipper",
        "lonnsslipper",
        "lønn",
        "lonn",
        "payslip",
        "payslips",
        "ehf",
        "innboks",
        "inbox",
        "bank",
        "kontoutskrift",
        "kontoutskrifter",
        "mva",
        "skatt",
        "a-melding",
        "amelding",
        "årsregnskap",
        "aarsregnskap",
        "rapporter",
        "tilbud",
        "ordre",
        "purring",
        "purringer",
    }
)

_YEAR_SEGMENT_RE = re.compile(r"^20\d{2}$")
_LEADING_NUM_RE = re.compile(r"^(\d{1,8})(?:$|[-_\s])")
_LEADING_YEAR_NUM_RE = re.compile(r"^(20\d{2})[-_](\d{1,8})(?:$|[-_\s])")
_ISO_DATE_RE = re.compile(
    r"(?<![0-9])(?:19|20)\d{2}([-_.])(?:0[1-9]|1[0-2])\1(?:0[1-9]|[12]\d|3[01])"
    r"(?:t\d{2}[:_-]\d{2}(?:[:_-]\d{2})?)?(?![0-9])",
    re.IGNORECASE,
)
_EURO_DATE_RE = re.compile(
    r"(?<![0-9])(?:0?[1-9]|[12]\d|3[01])([-_.])(?:0?[1-9]|1[0-2])\1(?:19|20)\d{2}(?![0-9])"
)
_YEAR_NUM_RE = re.compile(r"(?<![a-z0-9])(20\d{2})[-_](\d{1,8})(?![a-z0-9])")
_NUM_YEAR_RE = re.compile(r"(?<![a-z0-9])(\d{1,8})[-_](20\d{2})(?![a-z0-9])")
_EXPLICIT_VOUCHER_PREFIX_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:bilag|bilagsnr|voucher|postering|verifikat)[-_.\s#]*$"
)
_NON_VOUCHER_PREFIX_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:invoice|faktura|kreditnota|order|ordre|tilbud|ref|lønnsslipp|lonnsslipp|"
    r"payslip|mva|kontoutskrift|rapport|bank)[-_.\s#]*$"
)
_BILAG_NUM_RE = re.compile(
    r"(?<![a-z0-9])(?:bilag|bilagsnr|voucher|postering|verifikat)[-_.\s#]*(\d{1,8})(?![a-z0-9])"
)
_YEAR_MONTH_TX_RE = re.compile(r"^20\d{2}[-_](?:0[1-9]|1[0-2])$")
_SPLIT_TX_RE = re.compile(r"^(20\d{2})-(\d{1,8})(?:-\d{4})?$")
_SPLIT_PART_TX_RE = re.compile(r"^20\d{2}-\d{1,8}-\d{4}$")


def _base_voucher_key(tx: Transaction) -> tuple[int, int] | None:
    """Base ``(year, number)`` shared by a voucher and any date-split parts (``2026-246-1010``)."""
    m = _SPLIT_TX_RE.match(tx.transaction_id.strip())
    if m is not None:
        return int(m.group(1)), int(m.group(2))
    _, sep, tail = tx.transaction_id.partition("-")
    num_str = (
        tail
        if sep and tail.isdigit()
        else (tx.transaction_id if tx.transaction_id.isdigit() else "")
    )
    if num_str:
        return tx.financial_year, int(num_str)
    return None


def _unique_voucher_group(
    candidates: list[Transaction],
    *,
    prefer_journal_id: int | None = None,
) -> list[Transaction] | None:
    """Return all date-split parts of ONE voucher in ONE journal, else None.

    Never merges transactions from different journals (e.g. an imported Fiken
    voucher ``IMPORT 2026-1`` and a native Myntos bank voucher ``B 2026-0001``
    both share base key ``(2026, 1)`` but are unrelated entries). When
    ``prefer_journal_id`` is given (the ``IMPORT`` journal during migration ZIP
    matching) and candidates span multiple journals, narrows to ``IMPORT`` if
    it uniquely holds the voucher; otherwise refuses to guess.
    """
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates
    journal_ids = {tx.journal_id for tx in candidates}
    if len(journal_ids) > 1:
        if prefer_journal_id is not None:
            preferred = [tx for tx in candidates if tx.journal_id == prefer_journal_id]
            if preferred:
                return _unique_voucher_group(preferred)
        return None
    keys = {_base_voucher_key(tx) for tx in candidates}
    if len(keys) == 1 and None not in keys:
        return sorted(candidates, key=lambda t: (t.transaction_date, t.transaction_id))
    return None


@dataclass(frozen=True)
class _VoucherMatchResult:
    vouchers: list[Transaction]
    #: Financial year from a structured ``bilag/<YYYY>/...`` folder when present.
    structured_year: int | None = None
    #: True when the path sat inside ``bilag/<YYYY>/`` and carried an explicit
    #: voucher number/ID (even if that voucher is not imported yet).
    structured_key_parsed: bool = False


def _strip_dates(text: str) -> str:
    """Blank out full calendar dates so YYYY-MM-DD / DD.MM.YYYY never look like voucher IDs."""
    cleaned = _ISO_DATE_RE.sub(" ", text)
    return _EURO_DATE_RE.sub(" ", cleaned)


def _is_two_digit_month(num_str: str) -> bool:
    return len(num_str) == 2 and 1 <= int(num_str) <= 12


def _structured_bilag_dir(dirs: list[str]) -> tuple[int, list[str]] | None:
    """Return ``(year, sub_dirs)`` for ``.../bilag/<YYYY>/...`` or ``.../<YYYY>/bilag/...``."""
    for idx in range(len(dirs) - 1):
        first = dirs[idx]
        second = dirs[idx + 1]
        if first in _VOUCHER_DIR_NAMES and _YEAR_SEGMENT_RE.match(second):
            return int(second), dirs[idx + 2 :]
        if _YEAR_SEGMENT_RE.match(first) and second in _VOUCHER_DIR_NAMES:
            return int(first), dirs[idx + 2 :]
    return None


def _unique_group_from_candidates(candidates: list[list[Transaction]]) -> list[Transaction]:
    """Return the single unambiguous voucher group, or ``[]`` when zero or conflicting."""
    by_identity: dict[tuple[int, ...], list[Transaction]] = {}
    for group in candidates:
        if not group:
            continue
        identity = tuple(tx.id for tx in group)
        by_identity.setdefault(identity, group)
    if len(by_identity) == 1:
        return next(iter(by_identity.values()))
    return []


def _bounded_occurrences(text: str, needle: str) -> list[tuple[int, int]]:
    """All ``(start, end)`` spans of ``needle`` in ``text`` bounded by non-alphanumerics."""
    spans: list[tuple[int, int]] = []
    pos = 0
    nlen = len(needle)
    tlen = len(text)
    while True:
        idx = text.find(needle, pos)
        if idx == -1:
            break
        end = idx + nlen
        left_ok = idx == 0 or not text[idx - 1].isalnum()
        right_ok = end == tlen or not text[end].isalnum()
        if left_ok and right_ok:
            spans.append((idx, end))
        pos = idx + 1
    return spans


def _is_covered(span: tuple[int, int], covered: list[tuple[int, int]]) -> bool:
    return any(c_start <= span[0] and span[1] <= c_end for c_start, c_end in covered)


def _match_filename_vouchers(
    lower_stem: str,
    *,
    in_bilag_dir: bool,
    restrict_year: int | None,
    import_journal_id: int | None,
    by_exact_tx_id: dict[str, list[Transaction]],
    by_source_doc: dict[str, list[Transaction]],
    by_year_and_num: dict[tuple[int, int], list[Transaction]],
    by_plain_num: dict[int, list[Transaction]],
) -> list[Transaction]:
    cleaned_stem = _strip_dates(lower_stem)

    def _filter_year(txs: list[Transaction]) -> list[Transaction]:
        if restrict_year is None:
            return txs
        return [tx for tx in txs if tx.financial_year == restrict_year]

    # 1. Exact transaction_id token match (strict non-alphanumeric boundaries,
    #    dates already stripped, YYYY-MM requires explicit voucher context so
    #    payslips like "lønnsslipp-2024-10-ola.pdf" never match voucher 2024-10,
    #    and invoice/order prefixes never match voucher numbers).
    step1_groups: list[list[Transaction]] = []
    step1_secondary: list[list[Transaction]] = []
    covered_spans: list[tuple[int, int]] = []
    for tx_key in sorted(by_exact_tx_id.keys(), key=len, reverse=True):
        if len(tx_key) < 4 or tx_key not in cleaned_stem:
            continue
        group = _unique_voucher_group(_filter_year(by_exact_tx_id[tx_key]))
        if group is None:
            continue
        looks_like_year_month = bool(_YEAR_MONTH_TX_RE.match(tx_key))
        m_simple = _YEAR_NUM_RE.fullmatch(tx_key)
        is_zero_padded = bool(
            m_simple is not None
            and len(m_simple.group(2)) >= 4
            and m_simple.group(2).startswith("0")
        )
        is_simple_year_num = m_simple is not None and not is_zero_padded
        for span in _bounded_occurrences(cleaned_stem, tx_key):
            if _is_covered(span, covered_spans):
                continue
            prefix = cleaned_stem[: span[0]]
            if _NON_VOUCHER_PREFIX_RE.search(prefix):
                continue
            has_voucher_prefix = bool(_EXPLICIT_VOUCHER_PREFIX_RE.search(prefix))
            at_start = span[0] == 0
            if looks_like_year_month:
                if not (has_voucher_prefix or (in_bilag_dir and at_start)):
                    continue
            elif is_simple_year_num and not (at_start or has_voucher_prefix or in_bilag_dir):
                covered_spans.append(span)
                step1_secondary.append(group)
                continue
            covered_spans.append(span)
            step1_groups.append(group)
    if step1_groups:
        return _unique_group_from_candidates(step1_groups + step1_secondary)

    # 2. Exact source_document_id token match (bounded, >= 4 chars, never bare year/month).
    step2_groups: list[list[Transaction]] = []
    src_covered: list[tuple[int, int]] = []
    for src_key in sorted(by_source_doc.keys(), key=len, reverse=True):
        if len(src_key) < 4 or src_key not in cleaned_stem:
            continue
        if src_key.isdigit() and 1900 <= int(src_key) <= 2100:
            continue
        if _YEAR_MONTH_TX_RE.match(src_key):
            continue
        group = _unique_voucher_group(_filter_year(by_source_doc[src_key]))
        if group is None:
            continue
        for span in _bounded_occurrences(cleaned_stem, src_key):
            if _is_covered(span, src_covered):
                continue
            src_covered.append(span)
            step2_groups.append(group)
    if step2_groups:
        return _unique_group_from_candidates(step2_groups)

    # 3a. Year-Number pattern like 2026-0042 or 2026_42 (stem only, dates stripped).
    step3a_groups: list[list[Transaction]] = []
    for match in _YEAR_NUM_RE.finditer(cleaned_stem):
        yr = int(match.group(1))
        if restrict_year is not None and yr != restrict_year:
            continue
        num_str = match.group(2)
        num = int(num_str)
        prefix = cleaned_stem[: match.start(1)]
        if _NON_VOUCHER_PREFIX_RE.search(prefix):
            continue
        has_voucher_prefix = bool(_EXPLICIT_VOUCHER_PREFIX_RE.search(prefix))
        at_start = match.start(1) == 0
        is_zero_padded = len(num_str) >= 4 and num_str.startswith("0")
        if _is_two_digit_month(num_str):
            if not (has_voucher_prefix or (in_bilag_dir and at_start)):
                continue
        elif not (at_start or has_voucher_prefix or in_bilag_dir or is_zero_padded):
            continue
        group = _unique_voucher_group(
            _filter_year(by_year_and_num.get((yr, num), [])),
            prefer_journal_id=import_journal_id,
        )
        if group is not None:
            step3a_groups.append(group)
    if step3a_groups:
        return _unique_group_from_candidates(step3a_groups)

    # 3b. Number-Year pattern like Tripletex's Bilag-240-2026.pdf or 500165-2026.pdf.
    step3b_groups: list[list[Transaction]] = []
    for match in _NUM_YEAR_RE.finditer(cleaned_stem):
        num_str = match.group(1)
        num = int(num_str)
        yr = int(match.group(2))
        if restrict_year is not None and yr != restrict_year:
            continue
        prefix = cleaned_stem[: match.start(1)]
        if _NON_VOUCHER_PREFIX_RE.search(prefix):
            continue
        has_voucher_prefix = bool(_EXPLICIT_VOUCHER_PREFIX_RE.search(prefix))
        at_start = match.start(1) == 0
        if _is_two_digit_month(num_str):
            if not (has_voucher_prefix or (in_bilag_dir and at_start)):
                continue
        elif not (at_start or has_voucher_prefix or in_bilag_dir):
            continue
        group = _unique_voucher_group(
            _filter_year(by_year_and_num.get((yr, num), [])),
            prefer_journal_id=import_journal_id,
        )
        if group is not None:
            step3b_groups.append(group)
    if step3b_groups:
        return _unique_group_from_candidates(step3b_groups)

    # 4. Explicit voucher keyword prefix without year (e.g. bilag-42.pdf, voucher_42.pdf).
    #    Never uses "faktura", "nr", or bare "v", and never matches arbitrary numbers.
    step4_groups: list[list[Transaction]] = []
    for match in _BILAG_NUM_RE.finditer(cleaned_stem):
        num = int(match.group(1))
        if 1900 <= num <= 2100:
            continue
        group = _unique_voucher_group(
            _filter_year(by_plain_num.get(num, [])),
            prefer_journal_id=import_journal_id,
        )
        if group is not None:
            step4_groups.append(group)
    if step4_groups:
        return _unique_group_from_candidates(step4_groups)

    return []


def _match_vouchers(
    path: str,
    *,
    by_exact_tx_id: dict[str, list[Transaction]],
    by_source_doc: dict[str, list[Transaction]],
    by_year_and_num: dict[tuple[int, int], list[Transaction]],
    by_plain_num: dict[int, list[Transaction]],
    import_journal_id: int | None = None,
) -> _VoucherMatchResult:
    """Match an archive member path to its unique voucher (or split parts).

    Because the bilag archive is append-only (bokføringsloven § 13), an
    ambiguous or uncertain file must return no match (so it is archived safely
    in ``ImportedDocument``) rather than risk attaching to the wrong voucher.
    """
    lower_path = path.lower()
    parts = [p for p in lower_path.split("/") if p]
    if not parts:
        return _VoucherMatchResult(vouchers=[])
    dirs = parts[:-1]
    lower_stem = parts[-1].rsplit(".", 1)[0]

    # 0. Authoritative structured voucher folder:
    #    ``bilag/<YYYY>/<nr>-...`` (Fiken), ``bilag/<YYYY>/<YYYY>-<nr>_...`` (Myntos),
    #    ``bilag/<YYYY>/<nr>/...``, or ``<YYYY>/bilag/...``.
    structured = _structured_bilag_dir(dirs)
    if structured is not None:
        folder_year, sub_dirs = structured
        if sub_dirs:
            seg = sub_dirs[0]
            if seg in by_exact_tx_id:
                group = _unique_voucher_group(
                    [tx for tx in by_exact_tx_id[seg] if tx.financial_year == folder_year]
                )
                return _VoucherMatchResult(
                    vouchers=group or [],
                    structured_year=folder_year,
                    structured_key_parsed=True,
                )
            if seg.isdigit() and 1 <= len(seg) <= 8:
                group = _unique_voucher_group(
                    by_year_and_num.get((folder_year, int(seg)), []),
                    prefer_journal_id=import_journal_id,
                )
                return _VoucherMatchResult(
                    vouchers=group or [],
                    structured_year=folder_year,
                    structured_key_parsed=True,
                )
            m_sub = _LEADING_YEAR_NUM_RE.fullmatch(seg)
            if m_sub is not None and int(m_sub.group(1)) == folder_year:
                group = _unique_voucher_group(
                    by_year_and_num.get((folder_year, int(m_sub.group(2))), []),
                    prefer_journal_id=import_journal_id,
                )
                return _VoucherMatchResult(
                    vouchers=group or [],
                    structured_year=folder_year,
                    structured_key_parsed=True,
                )
            vouchers = _match_filename_vouchers(
                lower_stem,
                in_bilag_dir=True,
                restrict_year=folder_year,
                import_journal_id=import_journal_id,
                by_exact_tx_id=by_exact_tx_id,
                by_source_doc=by_source_doc,
                by_year_and_num=by_year_and_num,
                by_plain_num=by_plain_num,
            )
            return _VoucherMatchResult(
                vouchers=vouchers,
                structured_year=folder_year,
                structured_key_parsed=bool(vouchers),
            )

        # File directly inside ``bilag/<YYYY>/``: ignore leading full calendar dates
        # (``2026-03-30-kvittering.pdf`` or ``30.03.2026-kvittering.pdf``).
        if not (_ISO_DATE_RE.match(lower_stem) or _EURO_DATE_RE.match(lower_stem)):
            # 0a. Exact transaction_id prefix (e.g. ``2026-0001_01_kvittering.pdf``
            #     or multi-journal ``2026-k-10_01_doc.pdf``).
            year_prefix = f"{folder_year}-"
            has_year_as_voucher_num = (folder_year, folder_year) in by_year_and_num
            for tx_key in sorted(by_exact_tx_id.keys(), key=len, reverse=True):
                if len(tx_key) < 4 or not lower_stem.startswith(tx_key):
                    continue
                end = len(tx_key)
                if end < len(lower_stem) and lower_stem[end] not in "-_ ":
                    continue
                if has_year_as_voucher_num and tx_key.startswith(year_prefix):
                    tail = tx_key[len(year_prefix) :]
                    if tail.isdigit() and not tail.startswith("0"):
                        return _VoucherMatchResult(
                            vouchers=[],
                            structured_year=folder_year,
                            structured_key_parsed=True,
                        )
                group = _unique_voucher_group(
                    [tx for tx in by_exact_tx_id[tx_key] if tx.financial_year == folder_year]
                )
                if group is not None:
                    base_key = _base_voucher_key(group[0])
                    if base_key is not None and not _SPLIT_PART_TX_RE.match(tx_key):
                        same_journal = [
                            tx
                            for tx in by_year_and_num.get(base_key, [])
                            if tx.journal_id == group[0].journal_id
                        ]
                        full_group = _unique_voucher_group(same_journal)
                        if full_group is not None:
                            group = full_group
                    return _VoucherMatchResult(
                        vouchers=group,
                        structured_year=folder_year,
                        structured_key_parsed=True,
                    )

            # 0b. Leading ``<YYYY>-<nr>`` / ``<YYYY>_<nr>`` matching ``folder_year``.
            m_yn = _LEADING_YEAR_NUM_RE.match(lower_stem)
            if m_yn is not None and int(m_yn.group(1)) == folder_year:
                num_str = m_yn.group(2)
                if has_year_as_voucher_num and not num_str.startswith("0"):
                    return _VoucherMatchResult(
                        vouchers=[],
                        structured_year=folder_year,
                        structured_key_parsed=True,
                    )
                group = _unique_voucher_group(
                    by_year_and_num.get((folder_year, int(num_str)), []),
                    prefer_journal_id=import_journal_id,
                )
                return _VoucherMatchResult(
                    vouchers=group or [],
                    structured_year=folder_year,
                    structured_key_parsed=True,
                )

            # 0c. Fiken's exact layout: ``bilag/<YYYY>/<bilagsnr>-<vedleggsid>-...``
            #     (also ``<bilagsnr>_...``, ``<bilagsnr> ...``, or ``<bilagsnr>.pdf``).
            #     Authoritative: if ``(folder_year, num)`` is not in the books, stop
            #     instead of falling through to later attachment IDs or dates.
            m_num = _LEADING_NUM_RE.match(lower_stem)
            if m_num is not None:
                group = _unique_voucher_group(
                    by_year_and_num.get((folder_year, int(m_num.group(1))), []),
                    prefer_journal_id=import_journal_id,
                )
                return _VoucherMatchResult(
                    vouchers=group or [],
                    structured_year=folder_year,
                    structured_key_parsed=True,
                )

        # Named file inside ``bilag/<YYYY>/`` (e.g. ``bilag/2026/Bilag-78-2026.pdf``).
        vouchers = _match_filename_vouchers(
            lower_stem,
            in_bilag_dir=True,
            restrict_year=folder_year,
            import_journal_id=import_journal_id,
            by_exact_tx_id=by_exact_tx_id,
            by_source_doc=by_source_doc,
            by_year_and_num=by_year_and_num,
            by_plain_num=by_plain_num,
        )
        return _VoucherMatchResult(
            vouchers=vouchers,
            structured_year=folder_year,
            structured_key_parsed=bool(vouchers),
        )

    # Non-voucher export directories (payslips, EHF, inbox, bank statements, reports)
    # never carry reliable voucher numbers in filenames.
    in_bilag_dir = any(d in _VOUCHER_DIR_NAMES for d in dirs)
    if not in_bilag_dir and any(d in _NON_VOUCHER_DIR_NAMES for d in dirs):
        return _VoucherMatchResult(vouchers=[])

    vouchers = _match_filename_vouchers(
        lower_stem,
        in_bilag_dir=in_bilag_dir,
        restrict_year=None,
        import_journal_id=import_journal_id,
        by_exact_tx_id=by_exact_tx_id,
        by_source_doc=by_source_doc,
        by_year_and_num=by_year_and_num,
        by_plain_num=by_plain_num,
    )
    return _VoucherMatchResult(vouchers=vouchers)
