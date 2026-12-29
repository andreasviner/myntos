"""Tolletaten XML declaration parser and shared normalization/export-detection helpers."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from decimal import Decimal

from myntos.domain.bank import camt
from myntos.domain.bank.errors import InvalidBankStatementError
from myntos.domain.skatt_ekstra._common import MAX_MIGRATION_ROWS, ZERO, parse_decimal_text
from myntos.domain.skatt_ekstra.errors import InvalidCustomsDeclarationError
from myntos.domain.skatt_ekstra.toll.basis import ImportCosts, mixed_costs
from myntos.domain.skatt_ekstra.toll.overview import (
    OVERVIEW_FIELDS,
    is_overview,
    read_overview_declaration,
)
from myntos.domain.skatt_ekstra.toll.rows import finish_row
from myntos.domain.skatt_ekstra.toll.types import (
    _EXPORT_KEYWORDS,
    _EXPORT_PROCEDURE_PREFIXES,
    _ITEM_TAGS,
    _MISSING,
    _PARTY_SKIP_ORGNR_TAGS,
    CUSTOMS_RATES,
    ParsedCustomsRow,
    _SkippedCustomsRow,
)

# A complete VAT basis (duty and charges included). Nothing may be added to these.
_GIVEN_BASIS_TAGS = ("mvagrunnlag", "avgiftsgrunnlag", "beregningsgrunnlag")
# Does not say whether duty is included, so a duty amount next to it is a question for the person.
_AMBIGUOUS_VALUE_TAG = "grunnlag"


def _normalize_norwegian(text: str) -> str:
    return text.strip().lower().replace("æ", "ae").replace("ø", "o").replace("å", "a")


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


def _amount_in_declaration(
    node: ET.Element, *header_tags: str, item_tags: tuple[str, ...] | None = None
) -> Decimal | object | None:
    """Read an amount from the header, or add it up over the goods items.

    Returns ``_MISSING`` when the file does not have it (or has it on some items
    only, which would give too low a sum), and ``None`` when it cannot be read.
    """
    header_raw = _header_text(node, *header_tags)
    if header_raw:
        return parse_decimal_text(header_raw, max_decimals=2)

    items = _item_elements(node)
    if not items:
        return _MISSING
    total = ZERO
    for item in items:
        item_raw = _child_text(item, *(item_tags or header_tags))
        if not item_raw:
            return _MISSING
        parsed_item = parse_decimal_text(item_raw, max_decimals=2)
        if parsed_item is None or parsed_item < ZERO:
            return None
        total += parsed_item
    return total


def _extract_xml_amounts(
    node: ET.Element,
) -> tuple[Decimal | None, ImportCosts | None, Decimal | None]:
    """Return (value of the goods, duty and freight, complete VAT basis if the file has one)."""
    costs = _extract_xml_costs(node)
    given = _amount_in_declaration(node, *_GIVEN_BASIS_TAGS)
    value = _amount_in_declaration(
        node,
        "tollverdi",
        "tollverdinok",
        "statistiskverdi",
        "customsvalue",
        item_tags=("statistiskverdi", "tollverdi", "tollverdinok", "vareverdi", "customsvalue"),
    )
    if value is _MISSING and given is _MISSING:
        value = _amount_in_declaration(node, _AMBIGUOUS_VALUE_TAG)
        if costs is not None and costs.total > ZERO:
            costs = ImportCosts(total=costs.total, charges=None)

    if isinstance(given, Decimal) and given > ZERO:
        # The value alone is shown next to the basis, and is the basis when the file has no other.
        return (value if isinstance(value, Decimal) else given), costs, given
    if given is not _MISSING:
        return None, costs, None
    return (value if isinstance(value, Decimal) else None), costs, None


def _sum_decimal_texts(raw_values: list[str]) -> Decimal | None:
    total = ZERO
    for raw in raw_values:
        val = parse_decimal_text(raw, max_decimals=2)
        if val is None or val < ZERO:
            return None
        total += val
    return total


def _extract_scope_costs(
    scope: ET.Element, *, skip_tags: frozenset[str]
) -> ImportCosts | object | None:
    """Extract duty, excise and freight in ``scope`` without counting a sum and its parts twice.

    Returns ``_MISSING`` when no such tags exist in ``scope`` and ``None`` when a
    tag exists with an invalid or negative amount.
    """
    charges: Decimal | None = None
    charges_sum_raw = _header_text(scope, "sumavgift", skip_tags=skip_tags)
    if charges_sum_raw:
        charges = _sum_decimal_texts([charges_sum_raw])
        if charges is None:
            return None
    else:
        for tag_group in (
            ("tollavgift", "tollbelop", "tollbeloep", "toll"),
            ("saeravgifter", "saeravgift", "saravgift"),
        ):
            for tag in tag_group:
                texts = _header_all_texts(scope, tag, skip_tags=skip_tags)
                if not texts:
                    continue
                amount = _sum_decimal_texts(texts)
                if amount is None:
                    return None
                charges = (charges or ZERO) + amount
                break

    mixed_raw = _header_text(
        scope, "fraktogtoll", "frakt_toll_nok", "freightduty", skip_tags=skip_tags
    )
    if not mixed_raw:
        return _MISSING if charges is None else ImportCosts(total=charges, charges=charges)
    total = _sum_decimal_texts([mixed_raw])
    if total is None:
        return None
    return mixed_costs(total, charges)


def _extract_xml_costs(node: ET.Element) -> ImportCosts | None:
    """Read header duty/excise/freight, or add it up over the goods items."""
    header_result = _extract_scope_costs(node, skip_tags=_ITEM_TAGS)
    if header_result is None or isinstance(header_result, ImportCosts):
        return header_result

    total = ZERO
    charges: Decimal | None = ZERO
    for item in _item_elements(node):
        item_result = _extract_scope_costs(item, skip_tags=frozenset())
        if item_result is None:
            return None
        if isinstance(item_result, ImportCosts):
            total += item_result.total
            charges = (
                None
                if charges is None or item_result.charges is None
                else charges + item_result.charges
            )
    return ImportCosts(total=total, charges=charges)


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


def _overview_fields(node: ET.Element) -> dict[str, str]:
    """The fields of one declaration in Tolletaten's published format, by tag name."""
    fields: dict[str, str] = {}
    for child in _iter_header_nodes(node, skip_tags=_ITEM_TAGS):
        tag = _local_tag(child.tag)
        if tag in OVERVIEW_FIELDS and tag not in fields:
            fields[tag] = (child.text or "").strip()
    return fields


def _is_for_company(node: ET.Element, expected_orgnr: str, *, skip_tags: frozenset[str]) -> bool:
    """Whether the importer named in ``node`` can be the company.

    Tolletaten's overview has both an organisation number and a customer number.
    They differ when the goods were declared on an underenhet, so either may match.
    A customer number on its own can be anyone's (a forwarder's), so it says nothing.
    """
    named = {_extract_importer_orgnr(node, skip_tags=skip_tags)}
    overview_orgnr = _header_text(node, "organisasjonsnr", skip_tags=skip_tags)
    if overview_orgnr:
        customer = _header_text(node, "kundenummer", skip_tags=skip_tags)
        named |= {_normalize_orgnr_value(overview_orgnr), _normalize_orgnr_value(customer)}
    named.discard(None)
    return not named or expected_orgnr in named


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
    if expected_orgnr is not None and not _is_for_company(
        root, expected_orgnr, skip_tags=decl_tags | _PARTY_SKIP_ORGNR_TAGS
    ):
        raise InvalidCustomsDeclarationError(
            "tolldeklarasjonsfilen gjelder et annet organisasjonsnummer enn dette selskapet"
        )

    nodes: list[ET.Element] = []
    for el in root.iter():
        if _local_tag(el.tag) in decl_tags:
            nodes.append(el)
            if len(nodes) > MAX_MIGRATION_ROWS:
                raise InvalidCustomsDeclarationError(
                    f"XML-filen inneholder flere enn {MAX_MIGRATION_ROWS} deklarasjoner, "
                    "som overstiger maksgrensen per import"
                )
    if not nodes:
        raise InvalidCustomsDeclarationError(
            "fant ingen <Deklarasjon>- eller <Declaration>-elementer i XML-filen"
        )

    parsed: list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]] = []
    for idx, node in enumerate(nodes, start=1):
        if expected_orgnr is not None and not _is_for_company(
            node, expected_orgnr, skip_tags=_ITEM_TAGS | _PARTY_SKIP_ORGNR_TAGS
        ):
            parsed.append((idx, "deklarasjonen gjelder et annet organisasjonsnummer"))
            continue

        overview = _overview_fields(node)
        if is_overview(overview):
            parsed.append(
                (
                    idx,
                    read_overview_declaration(
                        overview, row_number=idx, default_mva_code=default_mva_code
                    ),
                )
            )
            continue

        decl_no = _extract_xml_declaration_number(node)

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
        supplier = _header_party_name(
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
        currency = _header_text(node, "valuta", "valutakode", "currency") or _child_text(
            node, "valuta", "valutakode", "currency"
        )
        raw_code = _header_text(node, "mvakode", "mva_kode", "taxcode", "mvacode") or _child_text(
            node, "mvakode", "mva_kode", "taxcode", "mvacode"
        )
        raw_rate = _header_text(node, "mvasats", "sats", "vatrate") or _child_text(
            node, "mvasats", "sats", "vatrate"
        )

        customs_value, costs, given_basis = _extract_xml_amounts(node)
        parsed.append(
            (
                idx,
                finish_row(
                    row_number=idx,
                    declaration_number=decl_no,
                    raw_date=raw_date,
                    supplier_name=supplier,
                    currency=currency,
                    customs_value=customs_value,
                    costs=costs,
                    given_basis=given_basis,
                    mva_code=_resolve_mva_code_hint(raw_code, raw_rate, default_mva_code),
                ),
            )
        )
    return parsed
