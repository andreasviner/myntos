"""Pure XML parsing and line-by-line ledger comparison for Altinn MVA returns."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from xml.parsers import expat

from myntos.core.xml_safe import DeclarationRefusedError, local_name, parse_xml_bytes
from myntos.domain.ledger.chart import STANDARD_TAX_CODES
from myntos.domain.mva import elsewhere
from myntos.domain.mva.codes import DISPLAY_ORDER, Meldingskategori
from myntos.domain.mva.errors import InvalidPeriodError, MeldingNotBuildableError
from myntos.domain.mva.melding import Melding
from myntos.domain.mva.periods import PeriodType, Termin, UnknownPeriodError
from myntos.integrations.skatteetaten.mva_lookup import FiledMvaLine, FiledMvaReturn

MAX_MVA_XML_BYTES = 10 * 1024 * 1024  # 10 MB upper bound for uploaded MVA XML
MAX_MVA_XML_LINES = 500  # Upper bound on mvaSpesifikasjonslinje nodes in uploaded XML
ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
_MATCH_TOLERANCE = Decimal("1.00")
# Fits strictly inside PostgreSQL MONEY (Numeric(18, 2)) even after .01 rounding.
_MAX_XML_MONEY = Decimal("999999999999999.99")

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


@dataclass(frozen=True)
class LineComparison:
    """Side-by-side comparison for one ``(mva_kode, spesifikasjon, has_basis)`` bucket."""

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


def _parse_xml_safe(raw_bytes: bytes) -> ET.Element:
    """Parse ``raw_bytes`` with :func:`parse_xml_bytes` (refuses DTD/entities/deep nesting)."""
    if not raw_bytes or not raw_bytes.strip():
        raise MeldingNotBuildableError("XML-filen er tom.")
    if len(raw_bytes) > MAX_MVA_XML_BYTES:
        raise MeldingNotBuildableError("XML-filen er for stor (maks 10 MB).")
    try:
        return parse_xml_bytes(raw_bytes)
    except DeclarationRefusedError as err:
        raise MeldingNotBuildableError(
            "XML-filen inneholder DOCTYPE, entitetserklæringer eller for dyp struktur og ble "
            "avvist av sikkerhetsgrunner."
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
    from myntos.core.amount_parse import parse_optional_decimal

    try:
        dec = parse_optional_decimal(raw, max_exponent=14 if quantize_money else 15)
    except ValueError:
        return None
    if dec is None or not quantize_money:
        return dec
    try:
        quantized = dec.quantize(_ORE)
    except InvalidOperation:
        return None
    return None if abs(quantized) > _MAX_XML_MONEY else quantized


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
    digits = "".join(ch for ch in raw if ch.isascii() and ch.isdigit())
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
    if raw_year is None or len(raw_year) != 4 or not (raw_year.isascii() and raw_year.isdigit()):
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

    if termin_idx is None and 1 <= len(low) <= 2 and low.isascii() and low.isdigit():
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
    ``orgnr`` isolation when ``expected_orgnr`` is provided (including rejecting
    XML files that omit ``<organisasjonsnummer>`` altogether).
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
    if expected_orgnr is not None:
        if orgnr is None:
            raise MeldingNotBuildableError(
                "Mva-meldingen mangler organisasjonsnummer og kan ikke importeres."
            )
        if orgnr != expected_orgnr:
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

    line_elements = _children(grunnlag_node, "mvaSpesifikasjonslinje")
    if len(line_elements) > MAX_MVA_XML_LINES:
        raise MeldingNotBuildableError(
            f"Mva-meldingen inneholder for mange linjer (maks {MAX_MVA_XML_LINES})."
        )
    lines: list[FiledMvaLine] = []
    for line_el in line_elements:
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
        raw_spes = _text(line_el, "spesifikasjon")
        lines.append(
            FiledMvaLine(
                mva_kode=code[:16],
                spesifikasjon=raw_spes[:128] if raw_spes else None,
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
        if abs(fastsatt) > _MAX_XML_MONEY:
            raise MeldingNotBuildableError("Mva-meldingen har ugyldig sum av merverdiavgift.")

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

    Groups lines on both sides by ``(mva_kode, spesifikasjon, grunnlag is None)``
    so reverse-charge output/input pairs (codes 81, 83, 86, 88, 91, where the
    output line carries ``grunnlag`` and positive VAT while the matching input
    deduction line omits ``grunnlag`` with negative VAT) never cancel to 0.00 kr.
    Verifies both ``merverdiavgift`` and ``grunnlag`` within the 1 kr rounding
    tolerance.
    """
    imported_buckets: dict[tuple[str, str | None, bool], _Bucket] = {}
    for line in filed_return.lines:
        key = (line.mva_kode, line.spesifikasjon, line.grunnlag is None)
        imported_buckets.setdefault(key, _Bucket()).add(line.grunnlag, line.merverdiavgift)

    ledger_buckets: dict[tuple[str, str | None, bool], _Bucket] = {}
    if melding is not None:
        for m_line in melding.lines:
            key = (m_line.mva_kode, m_line.spesifikasjon, m_line.grunnlag is None)
            ledger_buckets.setdefault(key, _Bucket()).add(m_line.grunnlag, m_line.merverdiavgift)

    all_keys = sorted(
        set(imported_buckets) | set(ledger_buckets),
        key=lambda item: (
            _DISPLAY_RANK.get(item[0], len(_DISPLAY_RANK)),
            item[0],
            item[1] is not None,
            item[1] or "",
            item[2],
        ),
    )

    compared_lines: list[LineComparison] = []
    for code, spes, is_deduction in all_keys:
        bucket_key = (code, spes, is_deduction)
        imp = imported_buckets.get(bucket_key)
        led = ledger_buckets.get(bucket_key)
        imp_grunnlag = (
            imp.grunnlag.quantize(_ORE) if imp is not None and imp.grunnlag is not None else None
        )
        led_grunnlag = (
            led.grunnlag.quantize(_ORE) if led is not None and led.grunnlag is not None else None
        )
        imp_mva = (imp.merverdiavgift if imp is not None else ZERO).quantize(_ORE)
        led_mva = (led.merverdiavgift if led is not None else ZERO).quantize(_ORE)
        diff = (led_mva - imp_mva).quantize(_ORE)
        mva_matches = abs(diff) < _MATCH_TOLERANCE
        if imp_grunnlag is not None or led_grunnlag is not None:
            grunnlag_diff = ((led_grunnlag or ZERO) - (imp_grunnlag or ZERO)).quantize(_ORE)
            grunnlag_matches = abs(grunnlag_diff) < _MATCH_TOLERANCE
        else:
            grunnlag_matches = True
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
                matches=mva_matches and grunnlag_matches,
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
        agrees=(
            melding is not None
            and bool(elsewhere.agrees(ledger_fastsatt, imported_fastsatt))
            and all(line.matches for line in compared_lines)
        ),
        lines=tuple(compared_lines),
    )
