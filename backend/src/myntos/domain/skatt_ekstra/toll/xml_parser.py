"""Tolletaten XML declaration parser and shared normalization/export-detection helpers."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from datetime import date, datetime
from decimal import Decimal

from myntos.domain.bank import camt
from myntos.domain.bank.errors import InvalidBankStatementError
from myntos.domain.skatt_ekstra._common import ZERO, parse_decimal_text
from myntos.domain.skatt_ekstra.errors import InvalidCustomsDeclarationError
from myntos.domain.skatt_ekstra.toll.types import (
    _EXPORT_KEYWORDS,
    _EXPORT_PROCEDURE_PREFIXES,
    _ISO_TIMESTAMP_RE,
    _ITEM_TAGS,
    _MISSING,
    _ORE,
    _PARTY_SKIP_ORGNR_TAGS,
    CUSTOMS_RATES,
    ParsedCustomsRow,
    _SkippedCustomsRow,
    compute_customs_vat,
)


def _normalize_norwegian(text: str) -> str:
    return text.strip().lower().replace("æ", "ae").replace("ø", "o").replace("å", "a")


def _parse_date_text(raw: str) -> date | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > 10 and _ISO_TIMESTAMP_RE.match(cleaned):
        iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
        try:
            return datetime.fromisoformat(iso_candidate).date()
        except ValueError:
            try:
                return date.fromisoformat(cleaned[:10])
            except ValueError:
                return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y%m%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def _local_tag(tag: str) -> str:
    name = tag.split("}", 1)[1] if "}" in tag else tag
    return _normalize_norwegian(name)


def _iter_header_nodes(element: ET.Element, *, skip_tags: frozenset[str]) -> Iterable[ET.Element]:
    """Depth-first walk of ``element`` descendants, pruning subtrees in ``skip_tags``."""
    stack: list[ET.Element] = list(reversed(list(element)))
    while stack:
        node = stack.pop()
        if _local_tag(node.tag) in skip_tags:
            continue
        yield node
        children = list(node)
        if children:
            stack.extend(reversed(children))


def _child_text(element: ET.Element, *candidates: str) -> str:
    """Return text of the highest-priority matching descendant tag in ``element``."""
    by_tag: dict[str, str] = {}
    wanted = {_normalize_norwegian(c) for c in candidates}
    for child in element.iter():
        if child is element:
            continue
        tag = _local_tag(child.tag)
        if tag in wanted and tag not in by_tag and child.text and child.text.strip():
            by_tag[tag] = child.text.strip()
    for candidate in candidates:
        val = by_tag.get(_normalize_norwegian(candidate))
        if val:
            return val
    return ""


def _header_text(
    element: ET.Element,
    *candidates: str,
    skip_tags: frozenset[str] = _ITEM_TAGS,
) -> str:
    """Priority search across header descendants (excluding ``skip_tags`` subtrees)."""
    by_tag: dict[str, str] = {}
    wanted = {_normalize_norwegian(c) for c in candidates}
    for child in _iter_header_nodes(element, skip_tags=skip_tags):
        tag = _local_tag(child.tag)
        if tag in wanted and tag not in by_tag and child.text and child.text.strip():
            by_tag[tag] = child.text.strip()
    for candidate in candidates:
        val = by_tag.get(_normalize_norwegian(candidate))
        if val:
            return val
    return ""


def _header_party_name(element: ET.Element, *candidates: str) -> str:
    """Extract a party/supplier name from either direct text or nested ``<Navn>``/``<Name>``."""
    by_tag: dict[str, str] = {}
    wanted = {_normalize_norwegian(c) for c in candidates}
    for child in _iter_header_nodes(element, skip_tags=_ITEM_TAGS):
        tag = _local_tag(child.tag)
        if tag not in wanted or tag in by_tag:
            continue
        if child.text and child.text.strip():
            by_tag[tag] = child.text.strip()
            continue
        nested = _child_text(child, "navn", "name", "firmanavn")
        if nested:
            by_tag[tag] = nested
    for candidate in candidates:
        val = by_tag.get(_normalize_norwegian(candidate))
        if val:
            return val
    return ""


def _header_all_texts(
    element: ET.Element,
    tag_name: str,
    *,
    skip_tags: frozenset[str] = _ITEM_TAGS,
) -> list[str]:
    target = _normalize_norwegian(tag_name)
    found: list[str] = []
    for child in _iter_header_nodes(element, skip_tags=skip_tags):
        if _local_tag(child.tag) == target and child.text and child.text.strip():
            found.append(child.text.strip())
    return found


def _direct_or_header_type_values(element: ET.Element) -> tuple[list[str], list[str]]:
    """Collect declaration direction/type strings and procedure code strings from ``element``."""
    type_tags = frozenset({"deklarasjonstype", "ekspedisjonstype", "retning", "trafikkretning"})
    proc_tags = frozenset({"prosedyre", "prosedyrekode"})
    header_wrappers = frozenset({"hode", "header", "deklarasjonshode"})

    type_values: list[str] = []
    proc_values: list[str] = []

    for child in element:
        tag = _local_tag(child.tag)
        text = (child.text or "").strip()
        if tag == "type" and text:
            type_values.append(text)
        elif tag in header_wrappers:
            for sub in child:
                if _local_tag(sub.tag) == "type" and sub.text and sub.text.strip():
                    type_values.append(sub.text.strip())

    for child in _iter_header_nodes(element, skip_tags=_ITEM_TAGS):
        tag = _local_tag(child.tag)
        text = (child.text or "").strip()
        if not text:
            continue
        if tag in type_tags:
            type_values.append(text)
        elif tag in proc_tags:
            proc_values.append(text)

    # Procedure codes in some TVINN files sit on the first goods item.
    if not proc_values:
        for item in _item_elements(element):
            proc = _child_text(item, "prosedyrekode", "prosedyre")
            if proc:
                proc_values.append(proc)
                break

    return type_values, proc_values


def _is_export_procedure_code(raw: str) -> bool:
    norm = _normalize_norwegian(raw)
    if not norm:
        return False
    first_token = norm.split()[0].strip("-./")
    if (
        first_token.isdigit()
        and len(first_token) >= 2
        and first_token.startswith(_EXPORT_PROCEDURE_PREFIXES)
    ):
        return True
    compact = re.sub(r"[\s.-]+", "", norm)
    return (
        compact.isdigit()
        and 2 <= len(compact) <= 6
        and compact.startswith(_EXPORT_PROCEDURE_PREFIXES)
    )


def _is_export_declaration(type_values: Iterable[str], procedure_values: Iterable[str]) -> bool:
    """Return True for export (utførsel) declarations that carry no Norwegian import VAT."""
    for raw in type_values:
        norm = _normalize_norwegian(raw)
        if not norm:
            continue
        if norm == "ex" or norm.startswith(("ex ", "ex-", "ex/")):
            return True
        if any(keyword in norm for keyword in _EXPORT_KEYWORDS):
            return True
        if _is_export_procedure_code(norm):
            return True
    for raw in procedure_values:
        norm = _normalize_norwegian(raw)
        if not norm:
            continue
        if any(keyword in norm for keyword in _EXPORT_KEYWORDS):
            return True
        if _is_export_procedure_code(norm):
            return True
    return False


def _normalize_orgnr_value(raw: str) -> str | None:
    cleaned = raw.strip().upper()
    if not cleaned:
        return None
    if cleaned.startswith("URN:ALTINN:ORGANIZATION:IDENTIFIER-NO:"):
        cleaned = cleaned[len("URN:ALTINN:ORGANIZATION:IDENTIFIER-NO:") :]
    if cleaned.startswith("0192:"):
        cleaned = cleaned[5:]
    if cleaned.startswith("NO"):
        cleaned = cleaned[2:]
    if cleaned.endswith("MVA"):
        cleaned = cleaned[:-3]
    digits = "".join(cleaned.split())
    if len(digits) == 9 and digits.isdigit():
        return digits
    return None


def _extract_importer_orgnr(element: ET.Element, *, skip_tags: frozenset[str]) -> str | None:
    """Read optional company/importer orgnr while ignoring foreign sender/declarant subtrees."""
    raw = _header_text(
        element,
        "importororgnr",
        "importoerorgnr",
        "mottakerorgnr",
        "organisasjonsnummer",
        "orgnr",
        skip_tags=skip_tags,
    )
    return _normalize_orgnr_value(raw) if raw else None


def _item_elements(node: ET.Element) -> list[ET.Element]:
    """Top-level goods item elements (``<vareLinje>`` / ``<varepost>`` / ``<goodsItem>``)."""
    found: list[ET.Element] = []
    stack: list[ET.Element] = list(reversed(list(node)))
    while stack:
        current = stack.pop()
        if _local_tag(current.tag) in _ITEM_TAGS:
            found.append(current)
            continue
        children = list(current)
        if children:
            stack.extend(reversed(children))
    return found


def _extract_xml_customs_value(node: ET.Element) -> Decimal | None:
    """Read header MVA/customs basis or sum item-level statistical/customs values."""
    header_raw = _header_text(
        node,
        "mvagrunnlag",
        "avgiftsgrunnlag",
        "beregningsgrunnlag",
        "tollverdi",
        "tollverdinok",
        "statistiskverdi",
        "customsvalue",
        "grunnlag",
    )
    if header_raw:
        return parse_decimal_text(header_raw, max_decimals=2)

    items = _item_elements(node)
    if not items:
        return None

    total = ZERO
    matched_any = False
    for item in items:
        item_raw = _child_text(
            item,
            "mvagrunnlag",
            "avgiftsgrunnlag",
            "beregningsgrunnlag",
            "statistiskverdi",
            "tollverdi",
            "tollverdinok",
            "vareverdi",
            "customsvalue",
            "grunnlag",
        )
        if not item_raw:
            continue
        parsed_item = parse_decimal_text(item_raw, max_decimals=2)
        if parsed_item is None or parsed_item < ZERO:
            return None
        total += parsed_item
        matched_any = True
    return total if matched_any else None


def _sum_decimal_texts(raw_values: list[str]) -> Decimal | None:
    total = ZERO
    for raw in raw_values:
        val = parse_decimal_text(raw, max_decimals=2)
        if val is None or val < ZERO:
            return None
        total += val
    return total


def _extract_scope_freight_duty(
    scope: ET.Element, *, skip_tags: frozenset[str]
) -> Decimal | object | None:
    """Extract duty + excise in ``scope`` without double-counting summary vs nested tags.

    Returns ``_MISSING`` when no duty/excise tags exist in ``scope``, ``None``
    when a tag exists with an invalid/negative amount, or the exact ``Decimal``.
    """
    summary_raw = _header_text(
        scope,
        "fraktogtoll",
        "frakt_toll_nok",
        "freightduty",
        "sumavgift",
        skip_tags=skip_tags,
    )
    if summary_raw:
        parsed_summary = parse_decimal_text(summary_raw, max_decimals=2)
        if parsed_summary is None or parsed_summary < ZERO:
            return None
        return parsed_summary

    found_any = False
    total = ZERO

    for duty_tag in ("tollavgift", "tollbelop", "tollbeloep", "toll"):
        duty_texts = _header_all_texts(scope, duty_tag, skip_tags=skip_tags)
        if duty_texts:
            duty_sum = _sum_decimal_texts(duty_texts)
            if duty_sum is None:
                return None
            total += duty_sum
            found_any = True
            break

    excise_plural = _header_all_texts(scope, "saeravgifter", skip_tags=skip_tags)
    if excise_plural:
        excise_sum = _sum_decimal_texts(excise_plural)
        if excise_sum is None:
            return None
        total += excise_sum
        found_any = True
    else:
        for excise_tag in ("saeravgift", "saravgift"):
            excise_texts = _header_all_texts(scope, excise_tag, skip_tags=skip_tags)
            if excise_texts:
                excise_sum = _sum_decimal_texts(excise_texts)
                if excise_sum is None:
                    return None
                total += excise_sum
                found_any = True
                break

    return total if found_any else _MISSING


def _extract_xml_freight_duty(node: ET.Element) -> Decimal | None:
    """Read header duty/excise or sum across goods items without double-counting."""
    header_result = _extract_scope_freight_duty(node, skip_tags=_ITEM_TAGS)
    if header_result is None or isinstance(header_result, Decimal):
        return header_result

    items = _item_elements(node)
    if not items:
        return ZERO

    total = ZERO
    for item in items:
        item_result = _extract_scope_freight_duty(item, skip_tags=frozenset())
        if item_result is None:
            return None
        if isinstance(item_result, Decimal):
            total += item_result
    return total


def _resolve_mva_code_hint(raw_code: str, raw_rate: str, default_code: str) -> str:
    code = raw_code.strip()
    if code in CUSTOMS_RATES:
        return code
    rate_clean = raw_rate.strip().replace("%", "").replace(",", ".")
    if rate_clean in {"25", "25.0", "25.00", "0.25"}:
        return "81"
    if rate_clean in {"15", "15.0", "15.00", "0.15"}:
        return "83"
    if rate_clean in {"0", "0.0", "0.00"}:
        return "85"
    return default_code


def _extract_xml_declaration_number(node: ET.Element) -> str:
    decl_no = _header_text(
        node,
        "deklarasjonsnummer",
        "deklarasjonsid",
        "tolldeklarasjonsid",
        "declarationnumber",
        "mrn",
        "referanse",
        "nummer",
    )
    if decl_no:
        return decl_no
    eksp = _header_text(node, "ekspedisjonsenhet", "ekspedisjonsnummer", "ekspedisjonsnr")
    lope = _header_text(node, "lopenummer", "loepenummer", "lopenr", "loepenr")
    if eksp and lope:
        return f"{eksp}-{lope}"
    return eksp or lope


def _parse_tolletaten_xml(
    raw_bytes: bytes,
    *,
    default_mva_code: str,
    expected_orgnr: str | None = None,
) -> list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]]:
    # Parse via Expat with DTD/ENTITY declarations refused regardless of XML
    # encoding (UTF-8, UTF-16LE/BE, etc.), preventing ASCII substring bypasses.
    try:
        root = camt.parse_xml_strict(raw_bytes)
    except InvalidBankStatementError as error:
        raise InvalidCustomsDeclarationError(
            f"kunne ikke lese XML-filen fra Tolletaten: {error}"
        ) from error

    decl_tags = frozenset({"deklarasjon", "tolldeklarasjon", "declaration", "customsdeclaration"})
    if expected_orgnr is not None:
        doc_orgnr = _extract_importer_orgnr(root, skip_tags=decl_tags | _PARTY_SKIP_ORGNR_TAGS)
        if doc_orgnr is not None and doc_orgnr != expected_orgnr:
            raise InvalidCustomsDeclarationError(
                "tolldeklarasjonsfilen gjelder et annet organisasjonsnummer enn dette selskapet"
            )

    nodes = [el for el in root.iter() if _local_tag(el.tag) in decl_tags]
    if not nodes:
        raise InvalidCustomsDeclarationError(
            "fant ingen <Deklarasjon>- eller <Declaration>-elementer i XML-filen"
        )

    parsed: list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]] = []
    for idx, node in enumerate(nodes, start=1):
        decl_no = _extract_xml_declaration_number(node)

        if expected_orgnr is not None:
            row_orgnr = _extract_importer_orgnr(node, skip_tags=_ITEM_TAGS | _PARTY_SKIP_ORGNR_TAGS)
            if row_orgnr is not None and row_orgnr != expected_orgnr:
                parsed.append((idx, "deklarasjonen gjelder et annet organisasjonsnummer"))
                continue

        type_values, proc_values = _direct_or_header_type_values(node)
        if _is_export_declaration(type_values, proc_values):
            parsed.append(
                (
                    idx,
                    _SkippedCustomsRow(
                        row_number=idx,
                        declaration_number=decl_no[:64],
                        status="skipped_export",
                        message="utførsel/eksport, ikke innførselsmva",
                    ),
                )
            )
            continue

        raw_date = _header_text(
            node,
            "deklarasjonsdato",
            "fortollingsdato",
            "ekspedisjonsdato",
            "registreringsdato",
            "regdato",
            "frigivelsesdato",
            "declarationdate",
            "clearingdate",
            "dato",
        ) or _child_text(
            node,
            "deklarasjonsdato",
            "fortollingsdato",
            "ekspedisjonsdato",
            "registreringsdato",
            "regdato",
            "frigivelsesdato",
            "declarationdate",
            "clearingdate",
            "dato",
        )
        supplier = (
            _header_party_name(
                node,
                "avsender",
                "leverandor",
                "leverandoer",
                "suppliername",
                "sender",
                "eksportor",
                "eksporter",
                "speditoer",
                "speditor",
                "deklarant",
                "declarant",
            )
            or "Ukjent utenlandsk leverandør"
        )
        currency = _header_text(node, "valuta", "valutakode", "currency") or (
            _child_text(node, "valuta", "valutakode", "currency") or "NOK"
        )
        raw_code = _header_text(node, "mvakode", "mva_kode", "taxcode", "mvacode") or _child_text(
            node, "mvakode", "mva_kode", "taxcode", "mvacode"
        )
        raw_rate = _header_text(node, "mvasats", "sats", "vatrate") or _child_text(
            node, "mvasats", "sats", "vatrate"
        )

        parsed_date = _parse_date_text(raw_date)
        parsed_value = _extract_xml_customs_value(node)
        parsed_freight = _extract_xml_freight_duty(node)
        mva_code = _resolve_mva_code_hint(raw_code, raw_rate, default_mva_code)

        if not decl_no:
            parsed.append((idx, "mangler deklarasjonsnummer"))
            continue
        if parsed_date is None:
            parsed.append((idx, f"ugyldig eller manglende dato for {decl_no}"))
            continue
        if parsed_value is None or parsed_value <= ZERO:
            parsed.append((idx, f"ugyldig tollverdi for {decl_no}"))
            continue
        if parsed_freight is None or parsed_freight < ZERO:
            parsed.append((idx, f"ugyldig frakt/toll-beløp for {decl_no}"))
            continue
        if mva_code not in CUSTOMS_RATES:
            parsed.append((idx, f"ugyldig mva-kode {mva_code!r} for {decl_no}"))
            continue
        cur = currency.strip().upper()
        if len(cur) != 3 or not cur.isalpha():
            cur = "NOK"
        vat_nok = compute_customs_vat(parsed_value, mva_code)
        parsed.append(
            (
                idx,
                ParsedCustomsRow(
                    row_number=idx,
                    declaration_number=decl_no[:64],
                    declaration_date=parsed_date,
                    supplier_name=supplier[:255],
                    currency=cur,
                    customs_value_nok=parsed_value.quantize(_ORE),
                    mva_code=mva_code,
                    vat_amount_nok=vat_nok,
                    freight_duty_nok=parsed_freight.quantize(_ORE),
                ),
            )
        )
    return parsed
