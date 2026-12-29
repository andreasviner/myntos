"""Brønnøysund RR-0002 / RR-0002-U prior-year XML parser."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from myntos.aarsregnskap.compute import round_kr
from myntos.aarsregnskap.compute.notes import exceeds_note_decimal_bounds
from myntos.aarsregnskap.compute.schema import MAX_TALLRESTRIKSJON
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError

from .types import (
    _ORID_CURRENT_TO_KEY,
    _ORID_PRIOR_TO_KEY,
    _TAG_TO_KEY,
    ZERO,
    ImportedAarsregnskapPrior,
    _digits,
    _local,
    _parse_amount,
)

_VALOER_SCALE: dict[str, Decimal] = {
    "H": Decimal("1"),
    "T": Decimal("1000"),
    "M": Decimal("1000000"),
}


@dataclass(frozen=True)
class _ParsedUnderskjema:
    regnskapstype: str | None
    valuta: str | None
    valoer: str | None
    raw_amounts: dict[str, Decimal]
    antall_aarsverk: str | None


def _is_rr0002_root(root: ET.Element) -> bool:
    if _local(root.tag) == "melding":
        ns = root.tag.split("}")[0].lstrip("{") if "}" in root.tag else ""
        if "aarsregnskap" in ns.lower():
            return True
        if root.attrib.get("dataFormatId") in ("1266", "758"):
            return True
    for child in root:
        if _local(child.tag) in ("Skjemainnhold-RR0002U", "Rapport-RR0002U", "Skjemainnhold"):
            return True
    return False


def _parse_single_underskjema(
    root: ET.Element,
    *,
    target_child_tag: str,
    orid_map: dict[int, str],
) -> _ParsedUnderskjema:
    regnskapstype: str | None = None
    valuta: str | None = None
    valoer: str | None = None
    antall_aarsverk: str | None = None

    for elem in root.iter():
        loc = _local(elem.tag)
        orid = elem.attrib.get("orid")
        text = (elem.text or "").strip()
        if not text:
            continue
        if loc == "regnskapstype" or orid == "25942":
            regnskapstype = text.upper()
        elif loc == "valuta" or orid == "34984":
            valuta = text.upper()
        elif loc == "valoer" or orid == "28974":
            valoer = text.upper()
        elif loc == "antallAarsverk" or orid == "37467":
            val = _parse_amount(text)
            if val is not None and val >= ZERO and not exceeds_note_decimal_bounds(val):
                antall_aarsverk = str(val)

    raw_amounts: dict[str, Decimal] = {}
    # 1. Exact ORID match on <aarets> or <fjoraarets>.
    for elem in root.iter():
        if _local(elem.tag) != target_child_tag:
            continue
        orid_raw = elem.attrib.get("orid")
        if orid_raw and orid_raw.isascii() and orid_raw.isdigit():
            key = orid_map.get(int(orid_raw))
            if key is not None:
                parsed_val = _parse_amount(elem.text)
                if parsed_val is not None:
                    raw_amounts[key] = parsed_val

    # 2. Fallback by parent/tag pair when an external file omitted `orid` attributes.
    for parent in root.iter():
        parent_loc = _local(parent.tag)
        for child in parent:
            child_loc = _local(child.tag)
            key = _TAG_TO_KEY.get((parent_loc, child_loc))
            if key is None or key in raw_amounts:
                continue
            for leaf in child:
                if _local(leaf.tag) == target_child_tag:
                    parsed_leaf = _parse_amount(leaf.text)
                    if parsed_leaf is not None:
                        raw_amounts[key] = parsed_leaf

    return _ParsedUnderskjema(
        regnskapstype=regnskapstype,
        valuta=valuta,
        valoer=valoer,
        raw_amounts=raw_amounts,
        antall_aarsverk=antall_aarsverk,
    )


def _scale_amount(val: Decimal, scale: Decimal) -> int:
    try:
        scaled = round_kr(val * scale)
    except (InvalidOperation, ValueError, OverflowError) as err:
        raise InvalidAarsregnskapDataError(
            "RR-0002-filen inneholder et beløp utenfor gyldig tallområde."
        ) from err
    if abs(scaled) > MAX_TALLRESTRIKSJON:
        raise InvalidAarsregnskapDataError(
            "RR-0002-filen inneholder et beløp utenfor gyldig tallområde."
        )
    return scaled


def _parse_rr0002_documents(
    roots: list[ET.Element],
    *,
    for_year: int,
    expected_orgnr: str | None,
) -> ImportedAarsregnskapPrior:
    doc_year: int | None = None
    doc_orgnr: str | None = None
    draft_hints: dict[str, Any] = {}
    note_hints: dict[str, Any] = {}

    # Pass 1: inspect Hovedskjema metadata (if uploaded alongside Underskjema).
    for root in roots:
        for elem in root.iter():
            loc = _local(elem.tag)
            orid = elem.attrib.get("orid")
            text = (elem.text or "").strip()
            if not text:
                continue
            if loc == "organisasjonsnummer" or orid == "18":
                found_orgnr = _digits(text)
                if found_orgnr:
                    if expected_orgnr and _digits(expected_orgnr) != found_orgnr:
                        raise InvalidAarsregnskapDataError(
                            f"RR-0002-filen gjelder organisasjonsnummer {found_orgnr}, ikke "
                            f"{_digits(expected_orgnr)}."
                        )
                    if doc_orgnr is not None and doc_orgnr != found_orgnr:
                        raise InvalidAarsregnskapDataError(
                            f"RR-0002-filene gjelder ulike organisasjonsnumre "
                            f"({doc_orgnr} og {found_orgnr})."
                        )
                    doc_orgnr = found_orgnr
            elif loc == "regnskapsaar" or orid == "17102":
                if len(text) == 4 and text.isascii() and text.isdigit():
                    parsed_year = int(text)
                    if 1900 <= parsed_year <= 2100:
                        doc_year = parsed_year
            elif loc == "smaaForetak" or orid == "8079":
                if text.lower() in ("ja", "true"):
                    draft_hints["small_company"] = True
                elif text.lower() in ("nei", "false"):
                    draft_hints["small_company"] = False
            elif loc == "morselskap" or orid == "4168":
                if text.lower() in ("ja", "true"):
                    draft_hints["is_parent"] = True
                elif text.lower() in ("nei", "false"):
                    draft_hints["is_parent"] = False
            elif loc == "konsernregnskap" or orid == "25943":
                if text.lower() in ("ja", "true"):
                    draft_hints["consolidated"] = True
                elif text.lower() in ("nei", "false"):
                    draft_hints["consolidated"] = False
            elif loc == "aarsregnskapIkkeRevideres" or orid == "34669":
                if text.lower() in ("ja", "true"):
                    draft_hints["auditor_elected_out"] = True
                elif text.lower() in ("nei", "false"):
                    draft_hints["auditor_elected_out"] = False
            elif loc == "aarsregnskapUtarbeidetAutorisertRegnskapsfoerer" or orid == "34670":
                if text.lower() in ("ja", "true"):
                    draft_hints["prepared_by_external_accountant"] = True
                elif text.lower() in ("nei", "false"):
                    draft_hints["prepared_by_external_accountant"] = False
            elif loc == "tjenestebistandEksternAutorisertRegnskapsfoerer" or orid == "34671":
                if text.lower() in ("ja", "true"):
                    draft_hints["external_accountant_assistance"] = True
                elif text.lower() in ("nei", "false"):
                    draft_hints["external_accountant_assistance"] = False
            elif loc == "e-post" or orid == "19022":
                draft_hints["contact_email"] = text[:70]
            elif loc == "bekreftendeSelskapsrepresentant" or orid == "19023":
                draft_hints["confirming_representative"] = text[:70]

    if expected_orgnr and doc_orgnr and _digits(expected_orgnr) != doc_orgnr:
        raise InvalidAarsregnskapDataError(
            f"RR-0002-filen gjelder organisasjonsnummer {doc_orgnr}, ikke "
            f"{_digits(expected_orgnr)}."
        )

    # Reject future-year files whose prior column is >= for_year rather than for_year - 1.
    if doc_year is not None and doc_year > for_year:
        raise InvalidAarsregnskapDataError(
            f"RR-0002-filen gjelder regnskapsåret {doc_year}, som er nyere enn {for_year} "
            f"og ikke inneholder sammenligningstall for {for_year - 1}."
        )

    # If the file is for `for_year` itself, take its `fjoraarets` column;
    # otherwise (prior year's filed return, or standalone RR-0002-U without year)
    # take its `aarets` column as our prior-year comparative figures.
    use_prior_column = doc_year is not None and doc_year == for_year
    target_child_tag = "fjoraarets" if use_prior_column else "aarets"
    orid_map = _ORID_PRIOR_TO_KEY if use_prior_column else _ORID_CURRENT_TO_KEY

    # Parse per Underskjema root and prefer company accounts ("S") over consolidated
    # accounts ("K") so uploading both in one ZIP never overwrites S with K.
    candidates = [
        parsed
        for root in roots
        if (
            parsed := _parse_single_underskjema(
                root, target_child_tag=target_child_tag, orid_map=orid_map
            )
        ).raw_amounts
    ]
    if not candidates:
        raise InvalidAarsregnskapDataError(
            "Fant ingen regnskapslinjer i RR-0002-filen. Last opp selve "
            "selskapsregnskapet (RR-0002-U Underskjema XML)."
        )

    company_roots = [c for c in candidates if c.regnskapstype == "S"]
    non_consolidated = [c for c in candidates if c.regnskapstype != "K"]
    selected = company_roots or non_consolidated or candidates

    overrides: dict[str, int] = {}
    for parsed in selected:
        if parsed.valuta is not None and parsed.valuta != "NOK":
            raise InvalidAarsregnskapDataError(
                f"RR-0002-filen er oppgitt i {parsed.valuta}, men Myntos støtter bare import "
                "av årsregnskap i NOK."
            )
        valoer_code = parsed.valoer or "H"
        scale = _VALOER_SCALE.get(valoer_code)
        if scale is None:
            raise InvalidAarsregnskapDataError(
                f"Ukjent valør «{valoer_code}» i RR-0002-filen (forventet H, T eller M)."
            )
        for key, raw_val in parsed.raw_amounts.items():
            overrides[key] = _scale_amount(raw_val, scale)
        if parsed.antall_aarsverk is not None:
            note_hints["antall_aarsverk"] = parsed.antall_aarsverk

    source_year = (doc_year - 1) if (use_prior_column and doc_year is not None) else doc_year
    notes: list[str] = []
    if use_prior_column and doc_year is not None:
        notes.append(f"Leste fjorårskolonnen (sammenligningstall) fra RR-0002-U for {doc_year}.")
    else:
        yr_label = str(doc_year) if doc_year is not None else str(for_year - 1)
        notes.append(f"Importerte eksakte linjetall (årets kolonne) fra RR-0002-U for {yr_label}.")

    return ImportedAarsregnskapPrior(
        source="rr0002_xml",
        source_year=source_year,
        prior_year_overrides=overrides,
        draft_hints=draft_hints,
        note_hints=note_hints,
        notes=notes,
        lines_imported=len(overrides),
    )
