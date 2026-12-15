"""Import and synchronize historical VAT returns (MVA-melding) from Altinn / Skatteetaten.

Companies moving to Myntos mid-year (or verifying historical filings) need two
complementary workflows:

1. **Live sync from Altinn / Skatteetaten** (:func:`sync_mva_from_altinn`):
   combines Skatteetaten's ``mvameldinginnsendingstatus`` API, optional
   ``skatteetaten:mvamelding`` filed-return retrieval (for exact assessed VAT
   and lines), and Altinn Dialogporten (``digdir:dialogporten``) MVA receipts
   when available. Compares every term of a year against Myntos's ledger and,
   when confirmed (``dry_run=False``), records submitted past terms as
   «Sendt fra et annet program» (:mod:`myntos.domain.mva.elsewhere`) without
   ever double-marking or overwriting Myntos's own filings.
2. **XML file import** (:func:`import_mva_xml`):
   parses a standard Skatteetaten ``mvaMeldingDto`` XML file downloaded from
   Altinn (works even without Maskinporten or an Altinn systembruker), enforces
   strict ``orgnr`` company isolation and XXE-safe Expat parsing, produces a
   line-by-line comparison per SAF-T VAT code against Myntos's ledger, and
   optionally records the term as «Sendt fra et annet program» with the exact
   filed ``fastsattMerverdiavgift``.

All monetary amounts are exact :class:`~decimal.Decimal`. Nothing here commits;
callers control the transaction boundary.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal
from xml.parsers import expat

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.clock import oslo_today
from myntos.core.config import Settings, get_settings
from myntos.core.xml_safe import DeclarationRefusedError, local_name, make_safe_parser
from myntos.domain.altinn import dialoger
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.chart import STANDARD_TAX_CODES
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.mva import elsewhere, service
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva.codes import DISPLAY_ORDER, Meldingskategori
from myntos.domain.mva.errors import (
    AlreadyFiledError,
    FiledElsewhereError,
    InvalidFilingDateError,
    InvalidPeriodError,
    MeldingNotBuildableError,
    NotVatRegisteredError,
    PeriodNotOverError,
)
from myntos.domain.mva.melding import Melding
from myntos.domain.mva.models import FilingStatus
from myntos.domain.mva.periods import PeriodType, Termin, UnknownPeriodError, parse_period_type
from myntos.integrations.altinn.dialogporten import DialogSummary, party_matches_orgnr
from myntos.integrations.skatteetaten import mva_lookup
from myntos.integrations.skatteetaten.mva_lookup import (
    FiledMvaLine,
    FiledMvaReturn,
    MvaTermSubmissionStatus,
)

logger = logging.getLogger(__name__)

MAX_MVA_XML_BYTES = 10 * 1024 * 1024  # 10 MB upper bound for uploaded MVA XML
ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
_MATCH_TOLERANCE = Decimal("1.00")

SyncAction = Literal[
    "allerede_i_myntos",
    "klar_for_merking",
    "ikke_levert",
    "ikke_utlopt",
]

TokenFetcher = Callable[[AsyncSession, Company, str], Awaitable[str]]

_CODE_DESCRIPTIONS: dict[str, str] = {seed.code: seed.description for seed in STANDARD_TAX_CODES}
_DISPLAY_RANK: dict[str, int] = {code: idx for idx, code in enumerate(DISPLAY_ORDER)}

_PERIOD_ELEMENT_TO_TYPE: dict[str, PeriodType] = {
    "skattleggingsperiodetomaaneder": PeriodType.TO_MAANEDER,
    "skattleggingsperiodemaaned": PeriodType.MAANED,
    "skattleggingsperiodetremaaneder": PeriodType.TRE_MAANEDER,
    "skattleggingsperiodekvartal": PeriodType.TRE_MAANEDER,
    "skattleggingsperiodeaar": PeriodType.AAR,
}

_TWO_MONTH_NAMES: dict[str, int] = {
    "januar-februar": 1,
    "mars-april": 2,
    "mai-juni": 3,
    "juli-august": 4,
    "september-oktober": 5,
    "november-desember": 6,
}

_QUARTER_NAMES: dict[str, int] = {
    "januar-mars": 1,
    "april-juni": 2,
    "juli-september": 3,
    "oktober-desember": 4,
    "1. kvartal": 1,
    "2. kvartal": 2,
    "3. kvartal": 3,
    "4. kvartal": 4,
    "q1": 1,
    "q2": 2,
    "q3": 3,
    "q4": 4,
}

_MONTH_NAMES: dict[str, int] = {
    "januar": 1,
    "februar": 2,
    "mars": 3,
    "april": 4,
    "mai": 5,
    "juni": 6,
    "juli": 7,
    "august": 8,
    "september": 9,
    "oktober": 10,
    "november": 11,
    "desember": 12,
}

_YEAR_RE = re.compile(r"(?<!\d[./-])\b(20\d{2})\b(?!-\d{2}-\d{2}\b)")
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


# --- Dataclasses -----------------------------------------------------------------


@dataclass(frozen=True)
class LineComparison:
    """Side-by-side comparison for one ``(mva_kode, spesifikasjon)`` bucket."""

    mva_kode: str
    description: str
    spesifikasjon: str | None
    imported_grunnlag: Decimal | None
    ledger_grunnlag: Decimal | None
    imported_mva: Decimal
    ledger_mva: Decimal
    difference: Decimal
    matches: bool


@dataclass(frozen=True)
class ReturnComparison:
    """Line-by-line and overall comparison between an imported return and Myntos's ledger."""

    imported_fastsatt: Decimal
    ledger_fastsatt: Decimal
    difference: Decimal
    agrees: bool
    lines: tuple[LineComparison, ...]


@dataclass(frozen=True)
class AltinnSyncTermRow:
    """One term's reconciliation state between Altinn/Skatteetaten and Myntos."""

    year: int
    termin: int
    label: str
    start: date
    end: date
    deadline: date
    altinn_status: str | None
    altinn_filed_on: date | None
    altinn_reference: str | None
    altinn_amount: Decimal | None
    myntos_status: str | None
    ledger_amount: Decimal
    difference: Decimal | None
    agrees: bool | None
    action: SyncAction
    marked: bool
    filing_id: int | None


@dataclass(frozen=True)
class AltinnMvaSyncResult:
    """Result of synchronizing one year's MVA terms from Altinn / Skatteetaten."""

    year: int
    naering: str
    dry_run: bool
    sources_used: tuple[str, ...]
    notice: str | None
    ready_to_mark_count: int
    marked_count: int
    already_closed_count: int
    open_count: int
    terms: tuple[AltinnSyncTermRow, ...]


@dataclass(frozen=True)
class XmlMvaImportResult:
    """Result of previewing or recording an uploaded ``mvaMeldingDto`` XML return."""

    dry_run: bool
    filed_return: FiledMvaReturn
    comparison: ReturnComparison
    filed_on: date
    already_closed: bool
    already_filed_in_myntos: bool
    already_marked_elsewhere: bool
    marked: bool
    filing_id: int | None


# --- XML parsing helpers ---------------------------------------------------------


def _parse_xml_safe(raw_bytes: bytes) -> ET.Element:
    """Parse ``raw_bytes`` with :func:`make_safe_parser` (refuses DTD/entities)."""
    if not raw_bytes or not raw_bytes.strip():
        raise MeldingNotBuildableError("XML-filen er tom.")
    if len(raw_bytes) > MAX_MVA_XML_BYTES:
        raise MeldingNotBuildableError("XML-filen er for stor (maks 10 MB).")
    builder = ET.TreeBuilder()
    parser = make_safe_parser()
    parser.StartElementHandler = builder.start
    parser.EndElementHandler = builder.end
    parser.CharacterDataHandler = builder.data
    try:
        parser.Parse(raw_bytes, True)
        return builder.close()
    except DeclarationRefusedError as err:
        raise MeldingNotBuildableError(
            "XML-filen inneholder DOCTYPE eller entitetserklæringer og ble avvist av "
            "sikkerhetsgrunner."
        ) from err
    except (expat.ExpatError, ET.ParseError) as err:
        raise MeldingNotBuildableError(
            "XML-filen kunne ikke leses. Kontroller at den er en gyldig MVA-melding (XML) "
            "fra Altinn."
        ) from err


def _child(element: ET.Element | None, name: str) -> ET.Element | None:
    if element is None:
        return None
    for node in element:
        if local_name(node.tag) == name:
            return node
    return None


def _children(element: ET.Element | None, name: str) -> list[ET.Element]:
    if element is None:
        return []
    return [node for node in element if local_name(node.tag) == name]


def _text(element: ET.Element | None, name: str) -> str | None:
    found = _child(element, name)
    if found is None or found.text is None:
        return None
    stripped = found.text.strip()
    return stripped or None


def _parse_decimal(raw: str | None, *, quantize_money: bool = True) -> Decimal | None:
    if raw is None:
        return None
    cleaned = (
        raw.strip().replace("\u00a0", "").replace(" ", "").replace("\u2212", "-").replace(",", ".")
    )
    if not cleaned:
        return None
    try:
        dec = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not dec.is_finite() or abs(dec.adjusted()) > 15:
        return None
    if not quantize_money:
        return dec
    try:
        return dec.quantize(_ORE)
    except InvalidOperation:
        return None


def _parse_iso_date_or_datetime(raw: str | None) -> date | None:
    if not raw:
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        pass
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _normalize_orgnr(raw: str | None) -> str | None:
    if raw is None:
        return None
    digits = "".join(ch for ch in raw if ch.isdigit())
    return digits or None


def _extract_merknad(line_el: ET.Element) -> str | None:
    note_el = _child(line_el, "merknad")
    if note_el is None:
        return None
    parts: list[str] = []
    for tag in ("utvalgtMerknad", "beskrivelse", "merknadstekst"):
        val = _text(note_el, tag)
        if val:
            parts.append(val)
    if not parts and note_el.text and note_el.text.strip():
        parts.append(note_el.text.strip())
    if not parts:
        return None
    return " ".join("; ".join(parts).split())[:500]


def _resolve_termin_from_xml(periode_el: ET.Element | None) -> Termin:
    if periode_el is None:
        raise InvalidPeriodError("Mva-meldingen mangler skattleggingsperiode.")

    raw_year = _text(periode_el, "aar")
    if raw_year is None or not raw_year.isdigit():
        raise InvalidPeriodError("Mva-meldingen mangler gyldig år i skattleggingsperiode.")
    year = int(raw_year)

    inner = _child(periode_el, "periode")
    if inner is None:
        raise InvalidPeriodError("Mva-meldingen mangler periodeelement i skattleggingsperiode.")

    period_type: PeriodType | None = None
    raw_period_value: str | None = None
    for child in inner:
        mapped = _PERIOD_ELEMENT_TO_TYPE.get(local_name(child.tag).lower())
        if mapped is not None:
            period_type = mapped
            raw_period_value = (child.text or "").strip()
            break

    if period_type is None or not raw_period_value:
        raise InvalidPeriodError(
            "Mva-meldingen har en skattleggingsperiode som Myntos ikke støtter."
        )

    low = raw_period_value.lower()
    termin_idx: int | None = None
    if period_type is PeriodType.TO_MAANEDER:
        termin_idx = _TWO_MONTH_NAMES.get(low)
    elif period_type is PeriodType.MAANED:
        termin_idx = _MONTH_NAMES.get(low)
    elif period_type is PeriodType.TRE_MAANEDER:
        termin_idx = _QUARTER_NAMES.get(low)
    elif period_type is PeriodType.AAR and low in ("aarlig", "årlig", "1"):
        termin_idx = 1

    if termin_idx is None and low.isdigit():
        termin_idx = int(low)

    if termin_idx is None:
        raise InvalidPeriodError(
            f"Ukjent terminverdi «{raw_period_value}» for periodetype {period_type.value}."
        )

    try:
        return Termin(period_type, year, termin_idx)
    except UnknownPeriodError as err:
        raise InvalidPeriodError(str(err)) from err


def _parse_category(raw: str | None) -> str:
    if not raw:
        return Meldingskategori.ALMINNELIG.value
    cleaned = raw.strip()
    try:
        return Meldingskategori(cleaned).value
    except ValueError:
        low = cleaned.lower()
        for member in Meldingskategori:
            if member.value.lower() == low:
                return member.value
        raise MeldingNotBuildableError(
            f"Ukjent meldingskategori i mva-meldingen: «{cleaned}»."
        ) from None


def parse_mva_melding_xml(
    raw_bytes: bytes,
    *,
    expected_orgnr: str | None = None,
) -> FiledMvaReturn:
    """Parse a Skatteetaten ``mvaMeldingDto`` XML document safely.

    Accepts both namespace-qualified (``no:skatteetaten:fastsetting:avgift:mva:…``)
    and unqualified XML. Rejects DTD/entity declarations (XXE) and enforces strict
    ``orgnr`` isolation when ``expected_orgnr`` is provided.
    """
    root = _parse_xml_safe(raw_bytes)
    dto = root if local_name(root.tag) == "mvaMeldingDto" else _child(root, "mvaMeldingDto")
    if dto is None:
        raise MeldingNotBuildableError(
            "XML-filen er ikke en gyldig MVA-melding (mangler rotelementet mvaMeldingDto)."
        )

    skattepliktig = _child(dto, "skattepliktig")
    innsender = _child(dto, "innsender")
    orgnr = (
        _normalize_orgnr(_text(skattepliktig, "organisasjonsnummer"))
        or _normalize_orgnr(_text(_child(innsender, "norskIdentifikator"), "organisasjonsnummer"))
        or _normalize_orgnr(_text(innsender, "norskIdentifikator"))
        or _normalize_orgnr(_text(_child(dto, "norskIdentifikator"), "organisasjonsnummer"))
    )
    if expected_orgnr is not None and orgnr is not None and orgnr != expected_orgnr:
        raise MeldingNotBuildableError(
            f"Mva-meldingen gjelder organisasjonsnummer {orgnr}, ikke dette selskapet."
        )

    grunnlag_node = _child(dto, "skattegrunnlagOgBeregnetSkatt")
    if grunnlag_node is None:
        raise MeldingNotBuildableError("Mva-meldingen mangler skattegrunnlagOgBeregnetSkatt.")

    periode_node = _child(grunnlag_node, "skattleggingsperiode")
    if periode_node is None:
        periode_node = _child(dto, "skattleggingsperiode")
    termin = _resolve_termin_from_xml(periode_node)
    category = _parse_category(_text(dto, "meldingskategori"))

    lines: list[FiledMvaLine] = []
    for line_el in _children(grunnlag_node, "mvaSpesifikasjonslinje"):
        code = _text(line_el, "mvaKode")
        if not code:
            raise MeldingNotBuildableError("En linje i mva-meldingen mangler mvaKode.")
        mva_amount = _parse_decimal(_text(line_el, "merverdiavgift"), quantize_money=True)
        if mva_amount is None:
            raise MeldingNotBuildableError(
                f"Linjen for mva-kode {code} mangler gyldig beløp i merverdiavgift."
            )
        raw_grunnlag = _text(line_el, "grunnlag")
        grunnlag = _parse_decimal(raw_grunnlag, quantize_money=True)
        if raw_grunnlag is not None and grunnlag is None:
            raise MeldingNotBuildableError(f"Linjen for mva-kode {code} har ugyldig grunnlag.")
        raw_sats = _text(line_el, "sats")
        sats = _parse_decimal(raw_sats, quantize_money=False)
        lines.append(
            FiledMvaLine(
                mva_kode=code[:16],
                spesifikasjon=(_text(line_el, "spesifikasjon") or None),
                grunnlag=grunnlag,
                sats=sats,
                merverdiavgift=mva_amount,
                merknad=_extract_merknad(line_el),
            )
        )

    raw_fastsatt = _text(grunnlag_node, "fastsattMerverdiavgift")
    fastsatt = _parse_decimal(raw_fastsatt, quantize_money=True)
    if fastsatt is None:
        if raw_fastsatt is not None:
            raise MeldingNotBuildableError(
                "Mva-meldingen har ugyldig beløp i fastsattMerverdiavgift."
            )
        if not lines:
            raise MeldingNotBuildableError(
                "Mva-meldingen mangler både fastsattMerverdiavgift og spesifikasjonslinjer."
            )
        try:
            fastsatt = sum((line.merverdiavgift for line in lines), start=ZERO).quantize(_ORE)
        except InvalidOperation as err:
            raise MeldingNotBuildableError(
                "Mva-meldingen har ugyldig sum av merverdiavgift."
            ) from err

    innsending = _child(dto, "innsending")
    reference = (
        _text(innsending, "regnskapssystemsreferanse")
        or _text(dto, "altinnReferanse")
        or _text(dto, "referanse")
    )
    filed_on = (
        _parse_iso_date_or_datetime(_text(innsending, "innsendingstidspunkt"))
        or _parse_iso_date_or_datetime(_text(dto, "innsendingstidspunkt"))
        or _parse_iso_date_or_datetime(_text(dto, "fastsettingstidspunkt"))
        or _parse_iso_date_or_datetime(_text(innsending, "opprettingstidspunkt"))
    )

    return FiledMvaReturn(
        orgnr=orgnr,
        year=termin.year,
        termin=termin.index,
        period_type=termin.period_type.value,
        period_label=termin.label,
        category=category,
        fastsatt_merverdiavgift=fastsatt,
        filed_on=filed_on,
        reference=reference[:128] if reference else None,
        lines=tuple(lines),
    )


# --- Line-by-line comparison with Myntos ledger ----------------------------------


@dataclass
class _Bucket:
    grunnlag: Decimal | None = None
    merverdiavgift: Decimal = ZERO

    def add(self, grunnlag: Decimal | None, mva: Decimal) -> None:
        if grunnlag is not None:
            self.grunnlag = (self.grunnlag or ZERO) + grunnlag
        self.merverdiavgift += mva


def _code_description(code: str) -> str:
    return _CODE_DESCRIPTIONS.get(code, f"Mva-kode {code}")


def compare_return_with_ledger(
    filed_return: FiledMvaReturn,
    melding: Melding | None,
) -> ReturnComparison:
    """Compare an imported or fetched :class:`FiledMvaReturn` against Myntos's ``Melding``.

    Groups lines on both sides by ``(mva_kode, spesifikasjon)`` and computes
    per-bucket basis, VAT, difference (``ledger_mva - imported_mva``), and
    within-one-krone agreement, as well as the overall assessed VAT comparison.
    """
    imported_buckets: dict[tuple[str, str | None], _Bucket] = {}
    for line in filed_return.lines:
        key = (line.mva_kode, line.spesifikasjon)
        imported_buckets.setdefault(key, _Bucket()).add(line.grunnlag, line.merverdiavgift)

    ledger_buckets: dict[tuple[str, str | None], _Bucket] = {}
    if melding is not None:
        for m_line in melding.lines:
            key = (m_line.mva_kode, m_line.spesifikasjon)
            ledger_buckets.setdefault(key, _Bucket()).add(m_line.grunnlag, m_line.merverdiavgift)

    all_keys = sorted(
        set(imported_buckets) | set(ledger_buckets),
        key=lambda item: (
            _DISPLAY_RANK.get(item[0], len(_DISPLAY_RANK)),
            item[0],
            item[1] is not None,
            item[1] or "",
        ),
    )

    compared_lines: list[LineComparison] = []
    for code, spes in all_keys:
        imp = imported_buckets.get((code, spes))
        led = ledger_buckets.get((code, spes))
        imp_grunnlag = (
            imp.grunnlag.quantize(_ORE) if imp is not None and imp.grunnlag is not None else None
        )
        led_grunnlag = (
            led.grunnlag.quantize(_ORE) if led is not None and led.grunnlag is not None else None
        )
        imp_mva = (imp.merverdiavgift if imp is not None else ZERO).quantize(_ORE)
        led_mva = (led.merverdiavgift if led is not None else ZERO).quantize(_ORE)
        diff = (led_mva - imp_mva).quantize(_ORE)
        compared_lines.append(
            LineComparison(
                mva_kode=code,
                description=_code_description(code),
                spesifikasjon=spes,
                imported_grunnlag=imp_grunnlag,
                ledger_grunnlag=led_grunnlag,
                imported_mva=imp_mva,
                ledger_mva=led_mva,
                difference=diff,
                matches=abs(diff) < _MATCH_TOLERANCE,
            )
        )

    ledger_fastsatt = (
        melding.fastsatt_merverdiavgift.quantize(_ORE) if melding is not None else ZERO
    )
    imported_fastsatt = filed_return.fastsatt_merverdiavgift.quantize(_ORE)
    total_diff = (ledger_fastsatt - imported_fastsatt).quantize(_ORE)
    return ReturnComparison(
        imported_fastsatt=imported_fastsatt,
        ledger_fastsatt=ledger_fastsatt,
        difference=total_diff,
        agrees=bool(elsewhere.agrees(ledger_fastsatt, imported_fastsatt)),
        lines=tuple(compared_lines),
    )


# --- Dialogporten MVA receipt extraction -----------------------------------------


@dataclass(frozen=True)
class _DialogMvaReceipt:
    termin: int
    filed_on: date | None
    reference: str


def _extract_mva_receipts_from_dialogs(
    items: tuple[DialogSummary, ...],
    *,
    orgnr: str,
    year: int,
    period_type: PeriodType,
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

        is_mva = any(
            token in combined
            for token in (
                "mva-melding",
                "mvamelding",
                "skattemelding for merverdiavgift",
                "merverdiavgift",
                "mva",
            )
        )
        if not is_mva:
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

        filed_dt = item.updated_at or item.created_at
        filed_on = filed_dt.date() if filed_dt is not None else None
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


def _extract_dialog_termin_index(
    text: str, period_type: PeriodType, *, year: int | None = None
) -> int | None:
    period_text = _strip_submission_date_clauses(text.lower())
    if period_type is PeriodType.AAR:
        return 1

    if period_type is PeriodType.TO_MAANEDER:
        best_pos: int | None = None
        best_idx: int | None = None
        for name, idx in _TWO_MONTH_NAMES.items():
            for variant in (name, name.replace("-", " - "), name.replace("-", "\u2013")):
                pos = period_text.find(variant)
                if pos != -1 and (best_pos is None or pos < best_pos):
                    best_pos = pos
                    best_idx = idx
        if best_idx is not None:
            return best_idx
    elif period_type is PeriodType.TRE_MAANEDER:
        best_pos = None
        best_idx = None
        for name, idx in _QUARTER_NAMES.items():
            for variant in (name, name.replace("-", "\u2013")):
                pos = period_text.find(variant)
                if pos != -1 and (best_pos is None or pos < best_pos):
                    best_pos = pos
                    best_idx = idx
        if best_idx is not None:
            return best_idx
    elif period_type is PeriodType.MAANED:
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


# --- Live Altinn / Skatteetaten sync ---------------------------------------------


async def _default_token_fetcher(db: AsyncSession, company: Company, scope: str) -> str:
    sysuser = await systemuser_service.approved_for_company(db, company)
    provider = get_token_provider()
    if sysuser is not None:
        return await provider.get_access_token(
            [scope],
            systemuser_org=company.orgnr,
            external_ref=sysuser.external_ref,
        )
    return await provider.get_access_token([scope])


def _clamped_filed_on(
    candidate: date | None,
    *,
    termin: Termin,
    deadline: date,
    today: date,
) -> date:
    """Return a valid ``filed_on`` strictly inside ``(termin.end, today]``."""
    chosen = candidate if candidate is not None else deadline
    if chosen > today:
        chosen = today
    if chosen <= termin.end:
        chosen = min(termin.end + timedelta(days=1), today)
    return chosen


def _require_vat_applicable_for_year(
    company: Company,
    year: int,
    *,
    category: Meldingskategori,
) -> str:
    orgnr = require_company_orgnr(company, feature="MVA-melding")
    if category is Meldingskategori.OMVENDT_AVGIFTSPLIKT:
        return orgnr
    if not vatstatus.was_registered_during(company, date(year, 1, 1), date(year, 12, 31)):
        raise NotVatRegisteredError(
            "Selskapet er ikke registrert i Merverdiavgiftsregisteret for dette året."
        )
    return orgnr


async def sync_mva_from_altinn(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    dry_run: bool = True,
    book_settlement: bool = False,
    naering: str | None = None,
    user_id: int | None = None,
    key_id: int | None = None,
    today: date | None = None,
    settings: Settings | None = None,
    token_fetcher: TokenFetcher | None = None,
) -> AltinnMvaSyncResult:
    """Synchronize submitted VAT terms for ``year`` from Altinn and Skatteetaten.

    Combines every available remote source for this installation:
    1. Skatteetaten ``mvameldinginnsendingstatus`` (authoritative per-term status).
    2. Altinn Dialogporten (``digdir:dialogporten``) MVA receipts for ``year``
       when the company has an approved Altinn 3 systembruker.
    3. Skatteetaten ``skatteetaten:mvamelding`` (optional filed return amounts
       and lines for each submitted term).

    With ``dry_run=True``, previews every term side by side against Myntos's
    books. With ``dry_run=False``, marks every unclosed past submitted term as
    «Sendt fra et annet program» (:func:`elsewhere.record`) without modifying
    terms already filed or marked.
    """
    as_of = today or oslo_today()
    cfg = settings or get_settings()
    fetch_token = token_fetcher or _default_token_fetcher

    setup = await naering_module.load(db, company)
    chosen = setup.get(naering)
    orgnr = _require_vat_applicable_for_year(company, year, category=chosen.category)
    summaries = await service.year_overview(db, company, year, chosen, setup)
    imported_proposals = (
        await elsewhere.proposals(db, company, summaries, setup) if not dry_run else {}
    )

    sources_used: list[str] = []
    warnings: list[str] = []
    status_by_term: dict[int, MvaTermSubmissionStatus] = {}
    dialog_by_term: dict[int, _DialogMvaReceipt] = {}
    returns_by_term: dict[int, FiledMvaReturn] = {}

    # 1. Skatteetaten mvameldinginnsendingstatus
    if mva_lookup.is_status_configured(cfg):
        try:
            token = await fetch_token(db, company, mva_lookup.STATUS_SCOPE)
            overview = await mva_lookup.fetch_mva_submission_status(
                token, orgnr=orgnr, year=year, settings=cfg
            )
            sources_used.append("skatteetaten_status")
            for term in overview.terms:
                if term.termin is None:
                    continue
                if (
                    setup.is_split
                    and term.category is not None
                    and term.category != chosen.category.value
                ):
                    continue
                status_by_term[term.termin] = term
        except (MaskinportenError, mva_lookup.SkatteetatenMvaLookupError) as err:
            logger.warning(
                "Skatteetaten mvameldinginnsendingstatus failed during Altinn MVA sync "
                "(company %s): %s",
                company.id,
                type(err).__name__,
            )
            warnings.append("Skatteetatens API for innsendingsstatus svarte ikke.")

    # 2. Altinn Dialogporten receipts (automatic complement when systembruker is approved)
    if dialoger.is_dialogporten_available(cfg):
        dialog_result = await dialoger.list_for_company(
            db,
            company=company,
            org="skd",
            limit=100,
            settings=cfg,
        )
        if dialog_result.status == "ok":
            sources_used.append("altinn_dialogporten")
            dialog_by_term = _extract_mva_receipts_from_dialogs(
                dialog_result.items,
                orgnr=orgnr,
                year=year,
                period_type=chosen.period_type,
            )
        elif dialog_result.status == "utilgjengelig":
            warnings.append("Altinn Dialogporten svarte ikke akkurat nå.")

    # 3. Skatteetaten skatteetaten:mvamelding (exact filed amounts & lines)
    if mva_lookup.is_melding_fetch_configured(cfg):
        candidate_indices: list[int] = []
        if status_by_term or dialog_by_term:
            for summary in summaries:
                idx = summary.termin.index
                st = status_by_term.get(idx)
                if (st is not None and st.status == "levert") or idx in dialog_by_term:
                    candidate_indices.append(idx)
        else:
            candidate_indices = [
                summary.termin.index
                for summary in summaries
                if service.is_past(summary.termin, as_of)
            ]

        if candidate_indices:
            try:
                melding_token = await fetch_token(db, company, mva_lookup.MELDING_SCOPE)
                fetched_any_call = False
                for idx in candidate_indices:
                    filed_ret = await mva_lookup.fetch_filed_mva_melding(
                        melding_token,
                        orgnr=orgnr,
                        year=year,
                        termin=idx,
                        period_type=chosen.period_type.value,
                        category=chosen.category.value,
                        settings=cfg,
                    )
                    fetched_any_call = True
                    if filed_ret is not None:
                        returns_by_term[idx] = filed_ret
                if fetched_any_call:
                    sources_used.append("skatteetaten_melding")
            except (MaskinportenError, mva_lookup.SkatteetatenMvaLookupError) as err:
                logger.warning(
                    "Skatteetaten mvamelding fetch failed during Altinn MVA sync (company %s): %s",
                    company.id,
                    type(err).__name__,
                )
                warnings.append("Klarte ikke å hente innsendte beløp fra Skatteetaten MVA-melding.")

    # Build side-by-side rows and optionally record klar_for_merking terms.
    rows: list[AltinnSyncTermRow] = []
    ready_to_mark_count = 0
    marked_count = 0
    already_closed_count = 0
    open_count = 0

    for summary in summaries:
        idx = summary.termin.index
        remote_status = status_by_term.get(idx)
        remote_dialog = dialog_by_term.get(idx)
        remote_return = returns_by_term.get(idx)

        altinn_status: str | None = None
        if remote_status is not None:
            altinn_status = remote_status.status
        if altinn_status != "levert" and (remote_return is not None or remote_dialog is not None):
            altinn_status = "levert"

        altinn_filed_on: date | None = None
        if remote_return is not None and remote_return.filed_on is not None:
            altinn_filed_on = remote_return.filed_on
        elif remote_status is not None and remote_status.submitted_at is not None:
            altinn_filed_on = remote_status.submitted_at.date()
        elif remote_dialog is not None and remote_dialog.filed_on is not None:
            altinn_filed_on = remote_dialog.filed_on

        altinn_reference: str | None = (
            (remote_return.reference if remote_return is not None else None)
            or (remote_status.reference if remote_status is not None else None)
            or (remote_dialog.reference if remote_dialog is not None else None)
        )
        altinn_amount: Decimal | None = (
            remote_return.fastsatt_merverdiavgift.quantize(_ORE)
            if remote_return is not None
            else None
        )

        ledger_amount = summary.melding.fastsatt_merverdiavgift.quantize(_ORE)
        difference = (
            (ledger_amount - altinn_amount).quantize(_ORE) if altinn_amount is not None else None
        )
        term_agrees = elsewhere.agrees(ledger_amount, altinn_amount)

        if summary.filed is not None:
            myntos_status: str | None = summary.filed.status
        elif summary.elsewhere is not None:
            myntos_status = FilingStatus.ANNET_PROGRAM.value
        elif summary.latest is not None:
            myntos_status = summary.latest.status
        else:
            myntos_status = None

        is_past = service.is_past(summary.termin, as_of)
        action: SyncAction
        if summary.closed:
            action = "allerede_i_myntos"
            already_closed_count += 1
        elif not is_past:
            action = "ikke_utlopt"
            open_count += 1
        elif altinn_status == "levert":
            action = "klar_for_merking"
            ready_to_mark_count += 1
        else:
            action = "ikke_levert"
            open_count += 1

        marked = False
        filing_id: int | None = (
            summary.filed.id
            if summary.filed is not None
            else (summary.elsewhere.id if summary.elsewhere is not None else None)
        )

        if not dry_run and action == "klar_for_merking":
            effective_filed_on = _clamped_filed_on(
                altinn_filed_on,
                termin=summary.termin,
                deadline=summary.deadline,
                today=as_of,
            )
            imported_voucher = imported_proposals.get(summary.termin.index)
            created = await elsewhere.record(
                db,
                company=company,
                naering=chosen,
                setup=setup,
                termin=summary.termin,
                filed_on=effective_filed_on,
                amount=altinn_amount,
                voucher_id=imported_voucher.voucher_pk if imported_voucher is not None else None,
                user_id=user_id,
                key_id=key_id,
                book_settlement=book_settlement and imported_voucher is None,
            )
            marked = True
            filing_id = created.id
            myntos_status = FilingStatus.ANNET_PROGRAM.value
            marked_count += 1

        rows.append(
            AltinnSyncTermRow(
                year=summary.termin.year,
                termin=idx,
                label=summary.termin.label,
                start=summary.termin.start,
                end=summary.termin.end,
                deadline=summary.deadline,
                altinn_status=altinn_status,
                altinn_filed_on=altinn_filed_on,
                altinn_reference=altinn_reference,
                altinn_amount=altinn_amount,
                myntos_status=myntos_status,
                ledger_amount=ledger_amount,
                difference=difference,
                agrees=term_agrees,
                action=action,
                marked=marked,
                filing_id=filing_id,
            )
        )

    notice = _build_sync_notice(
        year=year,
        dry_run=dry_run,
        sources_used=sources_used,
        warnings=warnings,
        ready_to_mark_count=ready_to_mark_count,
        marked_count=marked_count,
        rows=rows,
    )

    return AltinnMvaSyncResult(
        year=year,
        naering=chosen.category.value,
        dry_run=dry_run,
        sources_used=tuple(sources_used),
        notice=notice,
        ready_to_mark_count=ready_to_mark_count,
        marked_count=marked_count,
        already_closed_count=already_closed_count,
        open_count=open_count,
        terms=tuple(rows),
    )


def _build_sync_notice(
    *,
    year: int,
    dry_run: bool,
    sources_used: list[str],
    warnings: list[str],
    ready_to_mark_count: int,
    marked_count: int,
    rows: list[AltinnSyncTermRow],
) -> str | None:
    if not sources_used:
        prefix = f"{' '.join(warnings)} " if warnings else ""
        return (
            f"{prefix}Ingen automatisk Altinn- eller Skatteetaten-kilde for MVA-synkronisering er "
            "tilgjengelig for dette selskapet ennå (krever Maskinporten-tilgang eller godkjent "
            "Altinn-systembruker). Du kan laste opp en tidligere mva-melding (XML) fra Altinn "
            "rett ved siden av for å sammenligne mot regnskapet og merke terminen."
        )
    parts: list[str] = []
    if warnings:
        parts.append(" ".join(warnings))
    if not dry_run and marked_count > 0:
        noun = "termin" if marked_count == 1 else "terminer"
        parts.append(f"Merket {marked_count} {noun} for {year} som sendt fra et annet program.")
    elif dry_run and ready_to_mark_count > 0:
        phrase = (
            "1 levert termin"
            if ready_to_mark_count == 1
            else f"{ready_to_mark_count} leverte terminer"
        )
        parts.append(
            f"Fant {phrase} i Altinn for {year} som kan merkes som sendt fra et annet program."
        )
    elif any(row.altinn_status == "levert" for row in rows):
        parts.append(f"Alle leverte terminer i Altinn for {year} er allerede lukket i Myntos.")
    else:
        parts.append(f"Ingen leverte mva-meldinger funnet i Altinn for {year}.")
    return " ".join(parts) if parts else None


# --- XML return import -----------------------------------------------------------


async def import_mva_xml(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    filed_on: date | None = None,
    dry_run: bool = True,
    book_settlement: bool = False,
    user_id: int | None = None,
    key_id: int | None = None,
    today: date | None = None,
) -> XmlMvaImportResult:
    """Parse an uploaded Altinn ``mvaMeldingDto`` XML return and compare or mark it.

    Enforces strict ``orgnr`` isolation, VAT registration checks, and XXE-safe
    parsing. With ``dry_run=True``, returns the line-by-line comparison without
    writing to the database. With ``dry_run=False``, records the term as
    «Sendt fra et annet program» with the exact ``fastsattMerverdiavgift`` from
    the XML, refusing if the term is not yet over, already filed from Myntos
    (409 ``already_filed``), or already marked elsewhere (409 ``filed_elsewhere``).
    """
    as_of = today or oslo_today()
    expected_orgnr = require_company_orgnr(company, feature="MVA-melding")
    parsed = parse_mva_melding_xml(raw_bytes, expected_orgnr=expected_orgnr)

    setup = await naering_module.load(db, company)
    chosen = setup.get(parsed.category)
    parsed_period_type = parse_period_type(parsed.period_type)
    if parsed_period_type is not chosen.period_type:
        raise InvalidPeriodError(
            f"Mva-meldingen har terminlengde «{parsed_period_type.label}», men selskapet er "
            f"satt opp med «{chosen.period_type.label}». Endre terminlengde under "
            "Mva-innstillinger før import."
        )
    termin = chosen.termin(parsed.year, parsed.termin)

    if (
        not vatstatus.was_registered_during(company, termin.start, termin.end)
        and chosen.category is not Meldingskategori.OMVENDT_AVGIFTSPLIKT
    ):
        raise NotVatRegisteredError(
            "Selskapet er ikke registrert i Merverdiavgiftsregisteret for denne terminen."
        )

    melding: Melding | None
    try:
        melding = await service.build_melding(db, company, termin, chosen, setup)
    except MeldingNotBuildableError:
        melding = None

    comparison = compare_return_with_ledger(parsed, melding)

    filings = await service.filings_for(db, company, termin, chosen, setup)
    already_filed_in_myntos = service.latest_filed(filings) is not None
    already_marked_elsewhere = service.standing_elsewhere(filings) is not None
    already_closed = already_filed_in_myntos or already_marked_elsewhere

    deadline = termin.deadline(chosen.category)
    if filed_on is not None:
        if filed_on > as_of or filed_on <= termin.end:
            raise InvalidFilingDateError(
                f"{termin.label} kan bare være sendt mellom "
                f"{termin.end.strftime('%d.%m.%Y')} og i dag"
            )
        effective_filed_on = filed_on
    elif service.is_past(termin, as_of):
        effective_filed_on = _clamped_filed_on(
            parsed.filed_on,
            termin=termin,
            deadline=deadline,
            today=as_of,
        )
    else:
        effective_filed_on = parsed.filed_on or deadline

    marked = False
    filing_id: int | None = None
    if already_filed_in_myntos:
        existing_filed = service.latest_filed(filings)
        filing_id = existing_filed.id if existing_filed is not None else None
    elif already_marked_elsewhere:
        existing_marked = service.standing_elsewhere(filings)
        filing_id = existing_marked.id if existing_marked is not None else None

    if not dry_run:
        if not service.is_past(termin, as_of):
            raise PeriodNotOverError(
                f"terminen slutter {termin.end.strftime('%d.%m.%Y')}; "
                "meldingen kan først merkes fra dagen etter"
            )
        if already_filed_in_myntos:
            raise AlreadyFiledError(
                f"{termin.label} er sendt fra Myntos, så den kan ikke merkes som sendt fra et "
                "annet program"
            )
        if already_marked_elsewhere:
            raise FiledElsewhereError(
                f"{termin.label} er allerede merket som sendt fra et annet program"
            )
        if effective_filed_on > as_of or effective_filed_on <= termin.end:
            raise InvalidFilingDateError(
                f"{termin.label} kan bare være sendt mellom "
                f"{termin.end.strftime('%d.%m.%Y')} og i dag"
            )
        imported_voucher = None
        if melding is not None:
            term_summary = service.PeriodSummary(
                termin=termin,
                deadline=deadline,
                melding=melding,
                latest=None,
                filed=None,
            )
            imported_voucher = (await elsewhere.proposals(db, company, [term_summary], setup)).get(
                termin.index
            )
        created = await elsewhere.record(
            db,
            company=company,
            naering=chosen,
            setup=setup,
            termin=termin,
            filed_on=effective_filed_on,
            amount=parsed.fastsatt_merverdiavgift,
            voucher_id=imported_voucher.voucher_pk if imported_voucher is not None else None,
            user_id=user_id,
            key_id=key_id,
            book_settlement=book_settlement and imported_voucher is None,
        )
        marked = True
        already_closed = True
        already_marked_elsewhere = True
        filing_id = created.id

    return XmlMvaImportResult(
        dry_run=dry_run,
        filed_return=parsed,
        comparison=comparison,
        filed_on=effective_filed_on,
        already_closed=already_closed,
        already_filed_in_myntos=already_filed_in_myntos,
        already_marked_elsewhere=already_marked_elsewhere,
        marked=marked,
        filing_id=filing_id,
    )
