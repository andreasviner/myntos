"""Altinn Dialogporten MVA receipt extraction and period/category matching."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from myntos.domain.mva._altinn_xml import _MONTH_NAMES, _QUARTER_NAMES, _TWO_MONTH_NAMES
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.periods import PeriodType, Termin, UnknownPeriodError
from myntos.integrations.altinn.dialogporten import DialogSummary, party_matches_orgnr

_YEAR_RE = re.compile(r"(?<!\d[./-])\b(20\d{2})\b(?!-\d{2}-\d{2}\b)")
_ANNUAL_TOKEN_RE = re.compile(
    r"\b(?:årlig|aarlig|helår|helaar|årstermin|aarstermin|hele\s+20\d{2})\b",
    re.IGNORECASE,
)
_QUARTER_TOKEN_RE = re.compile(
    r"(?:\b(?:januar\s*[-\u2013]\s*mars|april\s*[-\u2013]\s*juni|"
    r"juli\s*[-\u2013]\s*september|oktober\s*[-\u2013]\s*desember)\b|"
    r"\b[1-4]\.\s*kvartal\b|\bkvartal\s*[1-4]\b|\bq[1-4]\b)",
    re.IGNORECASE,
)
_DIALOG_TERMIN_RE = re.compile(
    r"(?:\b([1-9]|1[0-2])\.\s*termin\b|\btermin\s*([1-9]|1[0-2])\b|\bt([1-6])\b)",
    re.IGNORECASE,
)
_ALL_MONTHS_PATTERN = "|".join(sorted(_MONTH_NAMES, key=len, reverse=True))
_TWO_MONTH_PATTERN = "|".join(
    sorted(
        (re.escape(name).replace(r"\-", r"\s*[-\u2013]\s*") for name in _TWO_MONTH_NAMES),
        key=len,
        reverse=True,
    )
)
_MONTH_TOKEN_RE = re.compile(rf"\b({_ALL_MONTHS_PATTERN})\b", re.IGNORECASE)
_MONTH_WITH_YEAR_RE = re.compile(
    rf"(?<!\d\.\s)(?<!\d\s)\b({_ALL_MONTHS_PATTERN})\s+(\d{{4}})\b", re.IGNORECASE
)
_DAY_OF_MONTH_PREFIX_RE = re.compile(r"\b\d{1,2}\.?\s*$")
_SUBMISSION_CLAUSE_RE = re.compile(
    rf"\b(?:levert|innsendt|sendt(?:\s+inn)?|mottatt|fastsatt|opprettet|frist|forfall(?:sdato)?)\b"
    rf"[^0-9\n.,;]{{0,20}}(?:"
    rf"\b\d{{1,2}}[./-]\d{{1,2}}[./-]20\d{{2}}\b"
    rf"|\b20\d{{2}}-\d{{2}}-\d{{2}}\b"
    rf"|\b\d{{1,2}}\.?\s+(?:{_ALL_MONTHS_PATTERN})\s+20\d{{2}}\b"
    rf")",
    re.IGNORECASE,
)
_FULL_DATE_RE = re.compile(
    rf"\b\d{{1,2}}[./-]\d{{1,2}}[./-]20\d{{2}}\b"
    rf"|\b20\d{{2}}-\d{{2}}-\d{{2}}\b"
    rf"|\b\d{{1,2}}\.?\s+(?:{_ALL_MONTHS_PATTERN})\s+20\d{{2}}\b",
    re.IGNORECASE,
)
_PERIOD_BOUND_YEAR_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:\b(?:[1-9]|1[0-2])\.\s*termin|\btermin\s*(?:[1-9]|1[0-2])\b|\bt[1-6]\b)"
        r"\D{0,10}(?<!\d[./-])(20\d{2})\b(?!-\d{2}-\d{2}\b)",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?:{_TWO_MONTH_PATTERN}|\b[1-4]\.\s*kvartal\b|\bkvartal\s*[1-4]\b|\bq[1-4]\b|"
        rf"(?<!\d\.\s)(?<!\d\s)\b(?:{_ALL_MONTHS_PATTERN})\b)"
        r"\D{0,10}(?<!\d[./-])(20\d{2})\b(?!-\d{2}-\d{2}\b)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<!\d[./-])\b(20\d{2})\b(?!-\d{2}-\d{2}\b)"
        r"\D{0,10}(?:\b(?:[1-9]|1[0-2])\.\s*termin|\btermin\s*(?:[1-9]|1[0-2])\b"
        r"|\bt[1-6]\b|\bq[1-4]\b)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:mva-melding|mvamelding|merverdiavgift|årlig|aarlig)\b"
        r"\D{0,15}(?<!\d[./-])(20\d{2})\b(?!-\d{2}-\d{2}\b)",
        re.IGNORECASE,
    ),
)


_MVA_RETURN_TOKENS: tuple[str, ...] = (
    "mva-melding",
    "mvamelding",
    "mva_melding",
    "skattemelding for merverdiavgift",
    "merverdiavgiftsmelding",
    "mva-oppgave",
    "mvaoppgave",
)
_NON_RETURN_NOTICE_TOKENS: tuple[str, ...] = (
    "registrering i merverdiavgiftsregisteret",
    "sletting fra merverdiavgiftsregisteret",
    "betalingspåminnelse",
    "betalingspaaminnelse",
    "purring",
    "tvangsmulkt",
)
_TWO_MONTH_NAME_PATTERNS: tuple[tuple[re.Pattern[str], int], ...] = tuple(
    (
        re.compile(rf"\b{re.escape(name).replace(r'\-', r'\s*[-\u2013]\s*')}\b", re.IGNORECASE),
        idx,
    )
    for name, idx in _TWO_MONTH_NAMES.items()
)
_QUARTER_NAME_PATTERNS: tuple[tuple[re.Pattern[str], int], ...] = tuple(
    (
        re.compile(
            rf"\b{re.escape(name).replace(r'\-', r'\s*[-\u2013]\s*').replace(r'\ ', r'\s+')}\b",
            re.IGNORECASE,
        ),
        idx,
    )
    for name, idx in _QUARTER_NAMES.items()
)


@dataclass(frozen=True)
class _DialogMvaReceipt:
    termin: int
    filed_on: date | None
    reference: str


def _dialog_named_categories(combined: str) -> set[Meldingskategori]:
    """Extract explicit ``meldingskategori`` mentions from lowercased Dialogporten metadata."""
    found: set[Meldingskategori] = set()
    if "omvendt avgiftsplikt" in combined or "omvendtavgiftsplikt" in combined:
        found.add(Meldingskategori.OMVENDT_AVGIFTSPLIKT)
    if any(
        token in combined
        for token in ("primærnæring", "primaernaering", "primærnaering", "primaernæring")
    ):
        found.add(Meldingskategori.PRIMAERNAERING)
    if "kompensasjon" in combined:
        found.add(Meldingskategori.KOMPENSASJON)
    if any(token in combined for token in ("e-handel", "ehandel", "voec")):
        found.add(Meldingskategori.EHANDEL)
    if "alminnelig" in combined:
        found.add(Meldingskategori.ALMINNELIG)
    return found


def _extract_mva_receipts_from_dialogs(
    items: tuple[DialogSummary, ...],
    *,
    orgnr: str,
    year: int,
    period_type: PeriodType,
    category: Meldingskategori | None = None,
) -> dict[int, _DialogMvaReceipt]:
    """Identify submitted MVA return receipts for ``year`` in Altinn Dialogporten."""
    receipts: dict[int, _DialogMvaReceipt] = {}
    for item in items:
        if item.party and not party_matches_orgnr(item.party, orgnr):
            continue
        org_low = item.org.strip().lower()
        sender_low = item.sender_name.strip().lower()
        if org_low not in ("skd", "skatteetaten", "") and "skatteetaten" not in sender_low:
            continue
        if item.status.strip().lower() == "draft":
            continue

        resource_low = item.service_resource.strip().lower()
        title_text = item.title or ""
        summary_text = item.summary or ""
        combined = f"{resource_low} {title_text} {summary_text}".lower()

        is_mva = any(token in combined for token in _MVA_RETURN_TOKENS) and not any(
            token in combined for token in _NON_RETURN_NOTICE_TOKENS
        )
        if not is_mva:
            continue

        if category is not None:
            named_categories = _dialog_named_categories(combined)
            if named_categories and category not in named_categories:
                continue

        # Check whether the dialog looks like a submitted return/receipt (skip pure reminders).
        status_low = f"{item.status} {item.extended_status or ''}".lower()
        is_submitted = any(
            token in status_low
            for token in ("completed", "sent", "levert", "mottatt", "innsendt", "fastsatt")
        ) or any(
            token in combined
            for token in ("kvittering", "levert", "mottatt", "innsendt", "fastsatt")
        )
        if not is_submitted:
            continue

        # Year check: strip submission-date clauses (e.g. «levert 10.02.2026»)
        # before matching the tax period's year so a prior-year receipt filed in
        # the new year never falsely matches the new year.
        text_for_period = _strip_submission_date_clauses(f"{title_text} {summary_text}".lower())
        period_year = _extract_dialog_period_year(text_for_period)
        if period_year is not None:
            if period_year != year:
                continue
        else:
            ref_dt = item.updated_at or item.created_at
            if ref_dt is None or ref_dt.year != year:
                continue

        termin_idx = _extract_dialog_termin_index(text_for_period, period_type, year=year)
        if termin_idx is None or not 1 <= termin_idx <= period_type.per_year:
            continue

        try:
            termin = Termin(period_type, year, termin_idx)
        except UnknownPeriodError:
            continue

        filed_dt = item.updated_at or item.created_at
        filed_on = filed_dt.date() if filed_dt is not None else None
        # Guard against temporal impossibility: a receipt without an explicit
        # year in its title/summary dated on or before the term ended (such as
        # a Feb/Mar receipt for the previous year's 6. termin or annual return)
        # cannot be a filing of the current year's term. Even with an explicit
        # year, a receipt predating the term's start cannot belong to that term.
        if period_year is None:
            if filed_on is None or filed_on <= termin.end:
                continue
        elif filed_on is not None and filed_on < termin.start:
            continue
        existing = receipts.get(termin_idx)
        if existing is None or (
            filed_on is not None and (existing.filed_on is None or filed_on > existing.filed_on)
        ):
            receipts[termin_idx] = _DialogMvaReceipt(
                termin=termin_idx,
                filed_on=filed_on,
                reference=item.dialog_id,
            )
    return receipts


def _strip_submission_date_clauses(text: str) -> str:
    """Remove filing/receipt date clauses like «levert 10.02.2026» or «innsendt 10. januar 2026»."""
    return _SUBMISSION_CLAUSE_RE.sub(" ", text)


def _extract_dialog_period_year(period_text: str) -> int | None:
    """Extract the VAT period's year, binding tightly to period phrases first."""
    for pattern in _PERIOD_BOUND_YEAR_PATTERNS:
        match = pattern.search(period_text)
        if match is not None:
            return int(match.group(1))
    # Fallback: standalone year outside any full calendar date (DD.MM.YYYY / YYYY-MM-DD).
    without_dates = _FULL_DATE_RE.sub(" ", period_text)
    standalone = _YEAR_RE.search(without_dates)
    return int(standalone.group(1)) if standalone is not None else None


def _has_sub_annual_period_token(period_text: str) -> bool:
    """Return True if ``period_text`` names a bimonthly, quarterly, monthly, or numbered termin."""
    without_dates = _FULL_DATE_RE.sub(" ", period_text)
    if re.search(_TWO_MONTH_PATTERN, without_dates, re.IGNORECASE) is not None:
        return True
    if _QUARTER_TOKEN_RE.search(without_dates) is not None:
        return True
    if _DIALOG_TERMIN_RE.search(without_dates) is not None:
        return True
    return any(
        not _DAY_OF_MONTH_PREFIX_RE.search(without_dates[: match.start()])
        for match in _MONTH_TOKEN_RE.finditer(without_dates)
    )


def _extract_dialog_termin_index(
    text: str, period_type: PeriodType, *, year: int | None = None
) -> int | None:
    period_text = _strip_submission_date_clauses(text.lower())
    if period_type is PeriodType.AAR:
        if _has_sub_annual_period_token(period_text) and not _ANNUAL_TOKEN_RE.search(period_text):
            return None
        if (
            year is not None
            and not _ANNUAL_TOKEN_RE.search(period_text)
            and _extract_dialog_period_year(period_text) != year
        ):
            return None
        return 1

    has_two_month = any(
        pattern.search(period_text) is not None for pattern, _ in _TWO_MONTH_NAME_PATTERNS
    )
    has_quarter = _QUARTER_TOKEN_RE.search(period_text) is not None
    has_annual = _ANNUAL_TOKEN_RE.search(period_text) is not None

    if period_type is PeriodType.TO_MAANEDER:
        best_pos: int | None = None
        best_idx: int | None = None
        for pattern, idx in _TWO_MONTH_NAME_PATTERNS:
            found_match = pattern.search(period_text)
            if found_match is not None and (best_pos is None or found_match.start() < best_pos):
                best_pos = found_match.start()
                best_idx = idx
        if best_idx is not None:
            return best_idx
        if has_quarter or has_annual:
            return None
    elif period_type is PeriodType.TRE_MAANEDER:
        best_pos = None
        best_idx = None
        for pattern, idx in _QUARTER_NAME_PATTERNS:
            found_match = pattern.search(period_text)
            if found_match is not None and (best_pos is None or found_match.start() < best_pos):
                best_pos = found_match.start()
                best_idx = idx
        if best_idx is not None:
            return best_idx
        if has_two_month or has_annual:
            return None
    elif period_type is PeriodType.MAANED:
        if has_two_month or has_quarter or has_annual:
            return None
        if year is not None:
            for paired in _MONTH_WITH_YEAR_RE.finditer(period_text):
                if int(paired.group(2)) == year:
                    return _MONTH_NAMES[paired.group(1).lower()]
        # Match earliest month occurrence in the stripped period phrase (not Jan..Dec dict order),
        # preferring months not preceded by a day-of-month like «10. januar».
        first_any: int | None = None
        for m in _MONTH_TOKEN_RE.finditer(period_text):
            month_idx = _MONTH_NAMES[m.group(1).lower()]
            if first_any is None:
                first_any = month_idx
            if not _DAY_OF_MONTH_PREFIX_RE.search(period_text[: m.start()]):
                return month_idx
        if first_any is not None:
            return first_any

    match = _DIALOG_TERMIN_RE.search(period_text)
    if match is not None:
        raw_num = match.group(1) or match.group(2) or match.group(3)
        if raw_num is not None:
            return int(raw_num)
    return None
