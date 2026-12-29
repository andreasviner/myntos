"""Norwegian VAT code normalization and inference for tabular / non-SAF-T imports.

Spreadsheet and legacy exports (PowerOffice Go, Fiken Excel, Conta, Visma,
Tripletex CSV, GBAT10, Xero, QuickBooks) write VAT columns in several shapes:
bare codes (``3``, ``03``, ``3.0``), code-plus-label strings
(``"3 - Utgående mva, høy sats (25%)"``), percentage strings (``"25%"``,
``"15%"``), Fiken enum names (``"HIGH"``, ``"NONE"``), or empty/dash/no-VAT
markers (``"-"``, ``"Ingen mva"``, ``"NA"``).

This module normalizes unambiguous representations into canonical Norwegian
SAF-T standard VAT codes without ever silently rewriting compensation codes
(``-K``) or guessing ambiguous custom codes.
"""

from __future__ import annotations

import re
from decimal import Decimal

from myntos.domain.ledger.chart import TAX_CODES_BY_CODE
from myntos.domain.ledger.models import NON_REPORTABLE_STANDARD_TAX_CODES

ZERO = Decimal("0.00")
ORE = Decimal("0.01")

#: All 30 official Norwegian SAF-T ``StandardTaxCode`` values (reportable + silent).
STANDARD_SAFT_VAT_CODES: frozenset[str] = (
    frozenset(TAX_CODES_BY_CODE) | NON_REPORTABLE_STANDARD_TAX_CODES
)

_NO_VAT_TOKENS = frozenset(
    {
        "-",
        "\u2013",
        "\u2014",
        "na",
        "n/a",
        "notapplicable",
        "notavailable",
        "none",
        "no_vat",
        "no vat",
        "no tax",
        "ingen",
        "ingen mva",
        "uten mva",
        "ikke mva",
        "ingen merverdiavgiftsbehandling",
    }
)
_COMPENSATION_RE = re.compile(r"^0*(\d{1,2})\s*[-\u2013\u2014]\s*k(?:\b|[\s(:/-]|$)", re.IGNORECASE)
_PERCENT_RE = re.compile(r"^([0-9]{1,5}(?:[.,][0-9]{1,4})?)\s*%$")
_DECIMAL_ZERO_CODE_RE = re.compile(r"^0*(\d{1,2})[.,]0+$")
_PREFIXED_CODE_RE = re.compile(r"^(?:mva|kode|vat)[\s:-]*0*(\d{1,2})$", re.IGNORECASE)
_SPESIFIKASJON_RE = re.compile(
    r"^(uttak|tap|just|tilb)[-_]\s*0*(\d{1,2})(?:[-\u2013\u2014:/(\s].*)?$",
    re.IGNORECASE,
)
_LEADING_CODE_WITH_DESC_RE = re.compile(
    r"^(?:(?:mva|kode|vat)[\s:-]*)?0*(\d{1,2})(?:\s*[-\u2013\u2014:/(]\s*|\s+)(\S.*)$",
    re.IGNORECASE,
)
_HAS_LETTER_OR_PCT_RE = re.compile(r"[A-Za-zæøåÆØÅ%]")
_WS_RE = re.compile(r"\s+")

_FIKEN_AND_SYMBOLIC_SALES_OR_PURCHASE: dict[str, tuple[str, str]] = {
    "HIGH": ("3", "1"),
    "HOY": ("3", "1"),
    "HØY": ("3", "1"),
    "HOY SATS": ("3", "1"),
    "HØY SATS": ("3", "1"),
    "MEDIUM": ("31", "11"),
    "MIDDELS": ("31", "11"),
    "MIDDELS SATS": ("31", "11"),
    "LOW": ("33", "13"),
    "LAV": ("33", "13"),
    "LAV SATS": ("33", "13"),
    "RAW_FISH": ("32", "12"),
    "RAFISK": ("32", "12"),
    "RÅFISK": ("32", "12"),
}
_SYMBOLIC_FIXED: dict[str, str] = {
    "HIGH_DIRECT": "14",
    "MEDIUM_DIRECT": "15",
}
_SYMBOLIC_ZERO_SALES: dict[str, str] = {
    "EXEMPT": "5",
    "AVGIFTSFRI": "5",
    "AVGIFTSFRITT": "5",
    "FRITATT": "5",
    "ZERO RATED": "5",
    "ZERO_RATED": "5",
    "TAX EXEMPT": "5",
    "OUTSIDE": "6",
    "UTENFOR": "6",
    "UTENFOR MVA-LOVEN": "6",
    "UTENFOR MERVERDIAVGIFTSLOVEN": "6",
    "UNNTATT": "6",
    "UNNTATT MVA": "6",
    "OUT OF SCOPE": "6",
    "OUT_OF_SCOPE": "6",
    "EXEMPT_IMPORT_EXPORT": "52",
    "UTFØRSEL": "52",
    "UTFORSEL": "52",
    "EKSPORT": "52",
    "EXPORT": "52",
}


def _strip_leading_zeros(digits: str) -> str:
    return digits.lstrip("0") or "0"


def _is_sale_line(account_number: str, amount: Decimal) -> bool:
    return account_number.startswith("3") or (
        not account_number.startswith(("4", "5", "6", "7")) and amount < ZERO
    )


def normalize_vat_code(raw: str | None) -> str:
    """Normalize a Norwegian VAT code cell from CSV/Excel/legacy exports.

    Handles leading zeros (``"03"`` -> ``"3"``), Excel float-zero cells
    (``"3.0"`` -> ``"3"``), dash/no-VAT placeholders (``"-"``, ``"Ingen mva"``,
    ``"0%"`` -> ``"0"``), prefixed codes (``"MVA 3"`` -> ``"3"``), specification
    codes (``"UTTAK-3 - Uttak"`` -> ``"UTTAK-3"``), and code-plus-description
    cells (``"3 - Utgående mva, høy sats (25%)"`` -> ``"3"``).

    Preserves non-zero percentage strings (``"15%"``, ``"12%"``, ``"25%"``) so
    they are never mistaken for SAF-T codes ``15`` or ``12``, and preserves
    compensation codes (``"1-K"``) so the planner refuses them explicitly.
    """
    if not raw:
        return ""
    cleaned = _WS_RE.sub(" ", raw.strip())
    if not cleaned:
        return ""
    lowered = cleaned.lower()
    if lowered in _NO_VAT_TOKENS:
        return "0"

    # Preserve percentage strings BEFORE leading-code matching so "15 %" / "12 %"
    # are never misread as SAF-T codes 15 (import VAT) or 12 (raw fish).
    pct_match = _PERCENT_RE.fullmatch(cleaned)
    if pct_match is not None:
        num = Decimal(pct_match.group(1).replace(",", "."))
        return "0" if num == ZERO else cleaned

    # Preserve municipal/non-profit compensation codes (-K) intact.
    comp_match = _COMPENSATION_RE.match(cleaned)
    if comp_match is not None:
        return f"{_strip_leading_zeros(comp_match.group(1))}-K"

    # Specification prefixes (Tripletex UTTAK-3, TAP-1, JUST-1, TILB-1).
    spec_match = _SPESIFIKASJON_RE.fullmatch(cleaned)
    if spec_match is not None:
        code = _strip_leading_zeros(spec_match.group(2))
        if code in STANDARD_SAFT_VAT_CODES:
            return f"{spec_match.group(1).upper()}-{code}"

    # Excel numeric cells formatted with trailing zeros ("3.0", "0.00", "11,0").
    dec_match = _DECIMAL_ZERO_CODE_RE.fullmatch(cleaned)
    if dec_match is not None:
        return _strip_leading_zeros(dec_match.group(1))

    # Prefixed bare codes ("MVA 3", "Kode 1", "VAT 03").
    pref_match = _PREFIXED_CODE_RE.fullmatch(cleaned)
    if pref_match is not None:
        return _strip_leading_zeros(pref_match.group(1))

    # Pure digits ("03" -> "3", "00" -> "0").
    if cleaned.isdigit():
        return _strip_leading_zeros(cleaned)

    # Leading official Norwegian SAF-T standard code + description
    # (e.g. "3 - Utgående mva 25%", "0 - Ingen mva", "11 (15%)").
    lead_match = _LEADING_CODE_WITH_DESC_RE.fullmatch(cleaned)
    if lead_match is not None:
        code = _strip_leading_zeros(lead_match.group(1))
        rest = lead_match.group(2).strip()
        rest_lower = rest.lower()
        if (
            code in STANDARD_SAFT_VAT_CODES
            and not rest.startswith("%")
            and not rest_lower.startswith(("kompensasjon", "k ", "k-", "k)"))
            and rest_lower != "k"
            and _HAS_LETTER_OR_PCT_RE.search(rest) is not None
        ):
            return code

    return cleaned


def _code_for_percentage(pct: Decimal, *, is_sale: bool) -> str | None:
    if pct == ZERO:
        return "0"
    if Decimal("24.5") <= pct <= Decimal("25.5"):
        return "3" if is_sale else "1"
    if Decimal("14.5") <= pct <= Decimal("15.5"):
        return "31" if is_sale else "11"
    if Decimal("11.5") <= pct <= Decimal("12.5"):
        return "33" if is_sale else "13"
    if Decimal("10.8") <= pct <= Decimal("11.4"):
        return "32" if is_sale else "12"
    return None


def _resolve_descriptive_norwegian_vat(cleaned: str) -> str | None:
    """Resolve explicit Norwegian VAT prose without a leading numeric code."""
    low = cleaned.lower()
    if "kompensasjon" in low:
        return None
    is_out = any(tok in low for tok in ("utgående", "utgaaende", "utgaende", "salg"))
    is_in = any(tok in low for tok in ("inngående", "inngaaende", "inngaende", "kjøp", "kjop"))
    if is_out == is_in:
        return None
    if "25%" in low or "25 %" in low or "høy sats" in low or "hoy sats" in low:
        return "3" if is_out else "1"
    if "15%" in low or "15 %" in low or "middels sats" in low:
        return "31" if is_out else "11"
    if "12%" in low or "12 %" in low or "lav sats" in low:
        return "33" if is_out else "13"
    if "11,11%" in low or "11.11%" in low or "råfisk" in low or "rafisk" in low:
        return "32" if is_out else "12"
    return None


def resolve_tabular_vat_code(
    raw: str | None,
    *,
    account_number: str,
    amount: Decimal,
) -> str:
    """Resolve a tabular VAT cell using account/amount context when needed.

    Turns percentage cells (``"25%"``, ``"15%"``), Fiken enum labels
    (``"HIGH"``, ``"EXEMPT"``), and unambiguous Norwegian VAT prose into
    canonical Norwegian SAF-T standard codes while leaving compensation codes
    and unknown custom values untouched.
    """
    norm = normalize_vat_code(raw)
    if not norm or norm in STANDARD_SAFT_VAT_CODES:
        return norm
    upper = norm.upper()
    if upper.endswith("-K") or upper.startswith(("UTTAK-", "TAP-", "JUST-", "TILB-")):
        return norm

    is_sale = _is_sale_line(account_number, amount)

    pct_match = _PERCENT_RE.fullmatch(norm)
    if pct_match is not None:
        pct = Decimal(pct_match.group(1).replace(",", "."))
        mapped = _code_for_percentage(pct, is_sale=is_sale)
        if mapped is not None:
            return mapped
        return norm

    if upper in _SYMBOLIC_FIXED:
        return _SYMBOLIC_FIXED[upper]
    if upper in _FIKEN_AND_SYMBOLIC_SALES_OR_PURCHASE:
        sale_code, purchase_code = _FIKEN_AND_SYMBOLIC_SALES_OR_PURCHASE[upper]
        return sale_code if is_sale else purchase_code
    if upper in _SYMBOLIC_ZERO_SALES:
        return _SYMBOLIC_ZERO_SALES[upper] if is_sale else "0"
    if upper == "EXEMPT EXPENSES":
        return "0"

    prose = _resolve_descriptive_norwegian_vat(norm)
    if prose is not None:
        return prose

    return norm


def vat_rate_for_code(code: str) -> Decimal:
    """Standard percentage rate (e.g. ``Decimal('25.00')``) for a Norwegian standard VAT code."""
    norm = normalize_vat_code(code)
    spec_match = _SPESIFIKASJON_RE.fullmatch(norm)
    if spec_match is not None:
        norm = _strip_leading_zeros(spec_match.group(2))
    known = TAX_CODES_BY_CODE.get(norm)
    if known is not None:
        return (known.rate * Decimal("100")).quantize(ORE)
    return ZERO


def infer_vat_code_from_rate(
    *, account_number: str, amount: Decimal, vat_amount: Decimal
) -> tuple[str, Decimal] | None:
    """Infer standard Norwegian VAT code and rate when only net amount and VAT amount exist."""
    if not amount.is_finite() or not vat_amount.is_finite():
        return None
    if ZERO in (amount, vat_amount):
        return None
    abs_amt = abs(amount)
    abs_vat = abs(vat_amount)
    # Standard Norwegian VAT rates are 11.11%-25%; short-circuit ratios > 100%
    # before dividing/quantizing so extreme values never raise InvalidOperation.
    if abs_vat > abs_amt:
        return None
    ratio = (abs_vat / abs_amt * Decimal("100")).quantize(Decimal("0.1"))
    is_sale = _is_sale_line(account_number, amount)
    if Decimal("24.5") <= ratio <= Decimal("25.5"):
        return ("3" if is_sale else "1"), Decimal("25.00")
    if Decimal("14.5") <= ratio <= Decimal("15.5"):
        return ("31" if is_sale else "11"), Decimal("15.00")
    if Decimal("11.5") <= ratio <= Decimal("12.5"):
        return ("33" if is_sale else "13"), Decimal("12.00")
    if Decimal("10.8") <= ratio <= Decimal("11.4"):
        return ("32" if is_sale else "12"), Decimal("11.11")
    return None


__all__ = [
    "STANDARD_SAFT_VAT_CODES",
    "infer_vat_code_from_rate",
    "normalize_vat_code",
    "resolve_tabular_vat_code",
    "vat_rate_for_code",
]
