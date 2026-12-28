"""Brønnøysund RR-0002 / RR-0002-U prior-year XML parser."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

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
    _round_opt,
)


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
                doc_orgnr = _digits(text)
            elif loc == "regnskapsaar" or orid == "17102":
                if text.isdigit():
                    doc_year = int(text)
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
            elif loc == "antallAarsverk" or orid == "37467":
                val = _parse_amount(text)
                if val is not None and val >= ZERO:
                    note_hints["antall_aarsverk"] = str(val)

    if expected_orgnr and doc_orgnr and _digits(expected_orgnr) != doc_orgnr:
        raise InvalidAarsregnskapDataError(
            f"RR-0002-filen gjelder organisasjonsnummer {doc_orgnr}, ikke "
            f"{_digits(expected_orgnr)}."
        )

    # If the file is for `for_year` itself, take its `fjoraarets` column;
    # otherwise (prior year's filed return, or standalone RR-0002-U without year)
    # take its `aarets` column as our prior-year comparative figures.
    use_prior_column = doc_year is not None and doc_year >= for_year
    target_child_tag = "fjoraarets" if use_prior_column else "aarets"
    orid_map = _ORID_PRIOR_TO_KEY if use_prior_column else _ORID_CURRENT_TO_KEY

    overrides: dict[str, int] = {}
    for root in roots:
        # 1. Exact ORID match on <aarets> or <fjoraarets>.
        for elem in root.iter():
            loc = _local(elem.tag)
            if loc != target_child_tag:
                continue
            orid_raw = elem.attrib.get("orid")
            if orid_raw and orid_raw.isdigit():
                key = orid_map.get(int(orid_raw))
                if key is not None:
                    val_kr = _round_opt(elem.text)
                    if val_kr is not None:
                        overrides[key] = val_kr

        # 2. Fallback by parent/tag pair when an external file omitted `orid` attributes.
        for parent in root.iter():
            parent_loc = _local(parent.tag)
            for child in parent:
                child_loc = _local(child.tag)
                key = _TAG_TO_KEY.get((parent_loc, child_loc))
                if key is None or key in overrides:
                    continue
                for leaf in child:
                    if _local(leaf.tag) == target_child_tag:
                        leaf_kr = _round_opt(leaf.text)
                        if leaf_kr is not None:
                            overrides[key] = leaf_kr

    if not overrides:
        raise InvalidAarsregnskapDataError(
            "Fant ingen regnskapslinjer i RR-0002-filen. Last opp selve "
            "selskapsregnskapet (RR-0002-U Underskjema XML)."
        )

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
