"""Deterministic text parser for Skatteetaten / Altinn A-melding PDF summaries (A07/A03/A02)."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from myntos.domain.ledger.posting import ZERO
from myntos.integrations._http_safety import _FNR_RE, scrub_fnr_text
from myntos.integrations.skatteetaten._common import clean_text, strip_control_chars

from .types import (
    _VALID_AGA_ZONES,
    A07DetailedReport,
    A07MonthlyRow,
    SkatteetatenAmeldingError,
    _clean_orgnr,
)

_AMELDING_PDF_MARKERS: tuple[str, ...] = (
    "a-melding",
    "amelding",
    "a-ordningen",
    "avstemmingsinformasjon",
    "avstemmingsrapport",
    "opplysningspliktig",
    "arbeidsgiveravgift",
    "forskuddstrekk",
    "tilbakemelding (a03)",
    "a07",
    "a03",
    "a02",
)

_NB_MONTHS: dict[str, int] = {
    "januar": 1,
    "jan": 1,
    "februar": 2,
    "feb": 2,
    "mars": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "mai": 5,
    "may": 5,
    "juni": 6,
    "jun": 6,
    "juli": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "oktober": 10,
    "okt": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "desember": 12,
    "des": 12,
    "dec": 12,
}

_PDF_AMOUNT_TOKEN_RE = re.compile(
    r"(?<![\d.,/\-])"
    r"((?:[+-][ \t]{0,3})?(?=\d)(?:"
    r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?"
    r"|(?:\d{1,3}(?:[ .]\d{3})+|\d+)(?:,\d{1,2}|\.\d{1,2})?"
    r"))"
    r"(?!\.\d{4}\b)"
    r"(?!-\d{2}\b)"
    r"(?![ \t]{0,3}%)"
    r"(?![\d,/]|\.\d)"
    r"[ \t]{0,3}(?:kr\.?|nok)?",
    re.IGNORECASE,
)

# Payment/footer metadata keywords whose lines carry due dates, KIDs, or bank
# account numbers rather than reported payroll/AGA totals.
_PDF_PAYMENT_METADATA_KEYWORDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("forfall", re.compile(r"forfall", re.IGNORECASE)),
    ("frist", re.compile(r"frist", re.IGNORECASE)),
    ("kid", re.compile(r"\bkid\b", re.IGNORECASE)),
    ("kontonummer", re.compile(r"kontonummer", re.IGNORECASE)),
    ("konto", re.compile(r"konto(?:nr|nummer)?\b", re.IGNORECASE)),
)
_PDF_NON_AMOUNT_PREFIX_RE = re.compile(
    r"(?:\bkid|\bkonto(?:nr|nummer)?|\bsone|\borg\.?\s*nr\.?)[\s:#-]*$",
    re.IGNORECASE,
)
_PDF_NON_PERIOD_LINE_RE = re.compile(
    r"(?:forfall|frist|utskrevet|skrevet\s+ut|betaling|kvittering|sendt\s+dato)",
    re.IGNORECASE,
)
_PDF_DAY_OF_MONTH_PREFIX_RE = re.compile(r"\b\d{1,2}\.?\s*$")


_INTL_GROUPED_DEC_RE = re.compile(r"^[+-]?[1-9][0-9]{0,2}(?:,[0-9]{3})+\.[0-9]+$")
_NB_GROUPED_DEC_RE = re.compile(r"^[+-]?[1-9][0-9]{0,2}(?:\.[0-9]{3})+,[0-9]+$")
_COMMA_GROUPED_INT_RE = re.compile(r"^[+-]?[1-9][0-9]{0,2}(?:,[0-9]{3})+$")
_DOT_GROUPED_INT_RE = re.compile(r"^[+-]?[1-9][0-9]{0,2}(?:\.[0-9]{3})+$")
_COMMA_DECIMAL_RE = re.compile(r"^[+-]?[0-9]+,[0-9]+$")
_DOT_DECIMAL_RE = re.compile(r"^[+-]?[0-9]+\.[0-9]+$")
_PLAIN_INT_RE = re.compile(r"^[+-]?[0-9]+$")


def _parse_pdf_amount(raw: str) -> Decimal | None:
    """Parse a Norwegian or international currency string into a 2-decimal ``Decimal``."""
    cleaned = re.sub(r"[\s\u00a0\u202f]+", "", raw.strip().replace("\u2212", "-"))
    if not cleaned or len(cleaned) > 64:
        return None
    if "," in cleaned and "." in cleaned:
        if _INTL_GROUPED_DEC_RE.fullmatch(cleaned):
            # International grouping: 125,000.50 -> 125000.50
            cleaned = cleaned.replace(",", "")
        elif _NB_GROUPED_DEC_RE.fullmatch(cleaned):
            # Norwegian grouping: 125.000,50 -> 125000.50
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            return None
    elif "," in cleaned:
        if _COMMA_GROUPED_INT_RE.fullmatch(cleaned):
            # Thousands grouping (never leading-zero like "0,500" or malformed "1,2,3").
            cleaned = cleaned.replace(",", "")
        elif _COMMA_DECIMAL_RE.fullmatch(cleaned):
            cleaned = cleaned.replace(",", ".")
        else:
            return None
    elif "." in cleaned:
        if _DOT_GROUPED_INT_RE.fullmatch(cleaned):
            # Norwegian thousands grouping (never leading-zero like "0.500" or "1.2.3").
            cleaned = cleaned.replace(".", "")
        elif not _DOT_DECIMAL_RE.fullmatch(cleaned):
            return None
    elif not _PLAIN_INT_RE.fullmatch(cleaned):
        return None
    try:
        dec = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not dec.is_finite() or abs(dec.adjusted()) > 15:
        return None
    try:
        return dec.quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _is_plausible_pdf_amount_token(raw_token: str, prefix: str) -> bool:
    """Reject KIDs, account numbers, org numbers, and zone indices masquerading as amounts."""
    if _PDF_NON_AMOUNT_PREFIX_RE.search(prefix):
        return False
    stripped = raw_token.strip().lstrip("+-").strip()
    has_decimal = "," in stripped or "." in stripped
    has_group_space = " " in stripped
    digits_only = re.sub(r"\D", "", stripped)
    # Bare 9+ digit integers without decimals or thousand spaces are almost
    # always KIDs, bank account numbers (11 digits), or org numbers (9 digits).
    if not has_decimal and not has_group_space and len(digits_only) >= 9:
        return False
    # Leading-zero multi-digit integers without decimals (e.g. KID 00012345).
    return not (not has_decimal and len(digits_only) >= 2 and digits_only.startswith("0"))


def _extract_pdf_labeled_amount(
    text: str,
    label_pattern: str,
    *,
    exclude_pattern: str | None = None,
) -> Decimal | None:
    """Find the last monetary figure following ``label_pattern`` on a non-metadata line."""
    normalized = text.replace("\u00a0", " ").replace("\u202f", " ").replace("\u2212", "-")
    label_re = re.compile(rf"(?:{label_pattern})", re.IGNORECASE)
    exclude_re = re.compile(exclude_pattern, re.IGNORECASE) if exclude_pattern else None
    label_lower = label_pattern.lower()
    active_meta_res = [
        pattern for keyword, pattern in _PDF_PAYMENT_METADATA_KEYWORDS if keyword not in label_lower
    ]
    for line in reversed(normalized.splitlines()):
        if exclude_re and exclude_re.search(line):
            continue
        if any(meta_re.search(line) for meta_re in active_meta_res):
            continue
        for label_match in reversed(list(label_re.finditer(line))):
            tail = line[label_match.end() :]
            matches = list(_PDF_AMOUNT_TOKEN_RE.finditer(tail))
            for match in reversed(matches):
                token = match.group(1)
                if not _is_plausible_pdf_amount_token(token, tail[: match.start()]):
                    continue
                parsed = _parse_pdf_amount(token)
                if parsed is not None:
                    return parsed
    return None


def _extract_pdf_months(text: str) -> list[tuple[int, int]]:
    """Extract sorted unique ``(year, month)`` periods from an A-melding / A07 PDF."""
    found: set[tuple[int, int]] = set()
    # Ignore footer/payment lines (due dates, print timestamps, payment receipts)
    # so e.g. «Forfallsdato: 2026-05-15» or «15. mai 2026» is never mistaken for
    # a reported A-melding period.
    period_lines = [ln for ln in text.splitlines() if not _PDF_NON_PERIOD_LINE_RE.search(ln)]
    period_text = "\n".join(period_lines)

    # 1. Explicit YYYY-MM ranges, e.g. «2026-01 til 2026-06» or «2026-01 - 2026-03».
    for m in re.finditer(
        r"\b(20\d{2})-(0[1-9]|1[0-2])(?!-\d{2}\b)"
        r"\s*(?:til|to|-|\u2013|\u2014)\s*"
        r"(20\d{2})-(0[1-9]|1[0-2])(?!-\d{2}\b)\b",
        period_text,
        re.IGNORECASE,
    ):
        y1, m1, y2, m2 = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
        if y1 == y2 and 2020 <= y1 <= 2100 and m1 <= m2:
            for month in range(m1, m2 + 1):
                found.add((y1, month))

    # 2. Individual YYYY-MM tokens (e.g. «Kalendermåned: 2026-03» or innsendinger table),
    #    anchored with (?!-\d{2}\b) so full ISO dates (2026-05-15) are never sliced.
    for m in re.finditer(r"\b(20\d{2})-(0[1-9]|1[0-2])(?!-\d{2}\b)\b", period_text):
        y, mo = int(m.group(1)), int(m.group(2))
        if 2020 <= y <= 2100:
            found.add((y, mo))

    # 3. Norwegian/English month names + year, including ranges «januar 2026 - mars 2026».
    month_names = "|".join(sorted(_NB_MONTHS.keys(), key=len, reverse=True))
    range_re = re.compile(
        rf"\b({month_names})\.?\s*(20\d{{2}})?\s*(?:til|to|-|\u2013)\s*"
        rf"({month_names})\.?\s+(20\d{{2}})\b",
        re.IGNORECASE,
    )
    single_month_re = re.compile(rf"\b({month_names})\.?\s+(20\d{{2}})\b", re.IGNORECASE)
    for line in period_lines:
        for m in range_re.finditer(line):
            start_mo = _NB_MONTHS.get(m.group(1).lower())
            y2 = int(m.group(4))
            y1 = int(m.group(2)) if m.group(2) else y2
            end_mo = _NB_MONTHS.get(m.group(3).lower())
            if (
                start_mo is not None
                and end_mo is not None
                and y1 == y2
                and 2020 <= y1 <= 2100
                and start_mo <= end_mo
            ):
                for month in range(start_mo, end_mo + 1):
                    found.add((y1, month))

        for m in single_month_re.finditer(line):
            # Skip full dates like «15. mai 2026» where a day-of-month precedes the month.
            if _PDF_DAY_OF_MONTH_PREFIX_RE.search(line[: m.start()]):
                continue
            single_mo = _NB_MONTHS.get(m.group(1).lower())
            y = int(m.group(2))
            if single_mo is not None and 2020 <= y <= 2100:
                found.add((y, single_mo))

    # 4. MM.YYYY or MM/YYYY next to periode/kalendermåned.
    for m in re.finditer(
        r"(?:periode|kalenderm[åa]ned|m[åa]ned)[^\d\n]{0,20}(?<!\d\.)(0?[1-9]|1[0-2])[./](20\d{2})\b",
        period_text,
        re.IGNORECASE,
    ):
        mo, y = int(m.group(1)), int(m.group(2))
        if 2020 <= y <= 2100:
            found.add((y, mo))

    return sorted(found)


def parse_amelding_pdf_text(text: str, *, reference: str | None = None) -> A07DetailedReport:
    """Parse extracted text from a Skatteetaten / Altinn A-melding PDF (A07, A03, or A02).

    Deterministically reads organisation number, sub-unit number, AGA zone,
    reported calendar month(s), and summary totals (gross salary, withholding
    tax, employer national insurance contributions, and AGA basis) without
    ever storing raw PDF text or personal identity numbers in ``safe_raw``.
    """
    normalized = strip_control_chars(
        text.replace("\u00a0", " ")
        .replace("\u202f", " ")
        .replace("\u2212", "-")
        .replace("\r\n", "\n")
    )
    lower = normalized.lower()
    if not any(marker in lower for marker in _AMELDING_PDF_MARKERS):
        raise SkatteetatenAmeldingError(
            "PDF-filen ser ikke ut som en a-melding eller avstemmingsrapport (A07/A03) "
            "fra Skatteetaten eller Altinn."
        )

    opp_match = re.search(
        r"(?:opplysningspliktig|juridisk\s+enhet|organisasjonsnummer|org\.?\s*nr\.?)"
        r"[^\d\n]{0,45}(\d{3}\s?\d{3}\s?\d{3})\b",
        normalized,
        re.IGNORECASE,
    )
    opplysningspliktig_orgnr = _clean_orgnr(opp_match.group(1)) if opp_match else None

    virk_match = re.search(
        r"(?:virksomhet(?:snummer)?|underenhet|bedriftsnummer)"
        r"[^\d\n]{0,45}(\d{3}\s?\d{3}\s?\d{3})\b",
        normalized,
        re.IGNORECASE,
    )
    virksomhet_orgnr = _clean_orgnr(virk_match.group(1)) if virk_match else None
    if virksomhet_orgnr == opplysningspliktig_orgnr:
        virksomhet_orgnr = None

    ref_match = re.search(
        r"(?:meldingsid|forsendelsesid|arkivreferanse|avstemmingsreferanse|referanse(?:nummer)?)"
        r"\s*[:#]?\s*([A-Za-z0-9_-]{4,64})",
        normalized,
        re.IGNORECASE,
    )
    extracted_ref: str | None = None
    if ref_match is not None:
        cand_ref = ref_match.group(1).strip()
        if cand_ref and not _FNR_RE.search(cand_ref):
            extracted_ref = cand_ref
    clean_ref = clean_text(reference, max_len=128) if isinstance(reference, str) else None
    parsed_ref = clean_ref or extracted_ref
    safe_ref = scrub_fnr_text(parsed_ref, limit=128).strip() or None if parsed_ref else None

    zone_match = re.search(
        r"(?:avgiftssone|sone)\s*[:\s]?\s*(1a|4a|[1-5])\b",
        normalized,
        re.IGNORECASE,
    )
    aga_zone: str | None = None
    if zone_match:
        candidate_zone = zone_match.group(1).lower()
        if candidate_zone in _VALID_AGA_ZONES:
            aga_zone = candidate_zone

    sum_gross = (
        _extract_pdf_labeled_amount(
            normalized,
            r"sum\s+(?:brutto)?l[øo]nn(?:\s+og\s+(?:ytelser|godtgj[øo]relse))?"
            r"|bruttol[øo]nn|sum\s+inntekt(?:er)?|samlet\s+inntekt"
            r"|l[øo]nn\s+og\s+(?:ytelser|godtgj[øo]relse)",
        )
        or ZERO
    )
    raw_tax = _extract_pdf_labeled_amount(
        normalized,
        r"sum\s+forskuddstrekk|forskuddstrekk|sum\s+skattetrekk|skattetrekk",
    )
    sum_forskuddstrekk = abs(raw_tax) if raw_tax is not None else ZERO
    sum_aga_basis = (
        _extract_pdf_labeled_amount(
            normalized,
            r"(?:sum\s+)?(?:grunnlag\s+(?:for\s+)?arbeidsgiveravgift"
            r"|arbeidsgiveravgiftsgrunnlag|avgiftsgrunnlag)",
        )
        or ZERO
    )
    sum_aga = (
        _extract_pdf_labeled_amount(
            normalized,
            r"(?:sum|beregnet|skyldig)\s+arbeidsgiveravgift"
            r"|arbeidsgiveravgift(?!\s*(?:grunnlag|sone|sats|s-?grunnlag))",
            exclude_pattern=r"grunnlag",
        )
        or ZERO
    )

    periods = _extract_pdf_months(normalized)
    year: int | None = None
    month_from: int | None = None
    month_to: int | None = None
    monthly_rows: list[A07MonthlyRow] = []

    if periods:
        # Keep periods from the latest year present in the PDF (typically all belong to one year).
        year = periods[-1][0]
        year_months = sorted({mo for y, mo in periods if y == year})
        month_from = year_months[0]
        month_to = year_months[-1]
        if len(year_months) == 1:
            monthly_rows.append(
                A07MonthlyRow(
                    period=f"{year}-{year_months[0]:02d}",
                    gross=sum_gross,
                    forskuddstrekk=sum_forskuddstrekk,
                    aga=sum_aga,
                    aga_basis=sum_aga_basis,
                )
            )
        else:
            for mo in year_months:
                monthly_rows.append(
                    A07MonthlyRow(
                        period=f"{year}-{mo:02d}",
                        gross=ZERO,
                        forskuddstrekk=ZERO,
                        aga=ZERO,
                        aga_basis=ZERO,
                    )
                )

    has_any_data = (
        bool(monthly_rows)
        or sum_gross != ZERO
        or sum_forskuddstrekk != ZERO
        or sum_aga != ZERO
        or sum_aga_basis != ZERO
    )
    if not has_any_data:
        raise SkatteetatenAmeldingError(
            "Fant ingen periode eller beløp i a-melding PDF-en. Kontroller at PDF-en er en "
            "oppsummering eller avstemmingsrapport (A07/A03) fra Skatteetaten/Altinn, eller "
            "last opp A07 i JSON- eller XML-format."
        )

    # Keep safe_raw strictly zero-PII and zero-orgnr, matching a07_parser.py's maaneder schema.
    safe_raw: dict[str, Any] = {
        "format": "pdf",
        "avstemmingsreferanse": safe_ref,
        "aga_sone": aga_zone,
        "antall_inntektsmottakere": 0,
        "maaneder": [
            {
                "periode": row.period,
                "sum_gross": f"{row.gross:.2f}",
                "sum_forskuddstrekk": f"{row.forskuddstrekk:.2f}",
                "sum_aga": f"{row.aga:.2f}",
                "sum_aga_basis": f"{row.aga_basis:.2f}",
            }
            for row in monthly_rows
        ],
    }

    return A07DetailedReport(
        reference=parsed_ref,
        opplysningspliktig_orgnr=opplysningspliktig_orgnr,
        virksomhet_orgnr=virksomhet_orgnr,
        aga_zone=aga_zone,
        year=year,
        month_from=month_from,
        month_to=month_to,
        sum_gross=sum_gross.quantize(Decimal("0.01")),
        sum_forskuddstrekk=sum_forskuddstrekk.quantize(Decimal("0.01")),
        sum_aga=sum_aga.quantize(Decimal("0.01")),
        sum_aga_basis=sum_aga_basis.quantize(Decimal("0.01")),
        recipients=(),
        months=tuple(monthly_rows),
        safe_raw=safe_raw,
    )
