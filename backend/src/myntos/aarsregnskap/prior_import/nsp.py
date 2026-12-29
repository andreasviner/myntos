"""Skatteetaten Næringsspesifikasjon XML extractor & parser for prior-year import."""

from __future__ import annotations

import base64
import xml.etree.ElementTree as ET
from decimal import Decimal
from xml.parsers import expat

from myntos.aarsregnskap.compute import LedgerAccountBalance
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.core import xml_safe
from myntos.skattemelding import codes as skatt_codes
from myntos.skattemelding.naeringsspesifikasjon import SECTIONS as NSP_SECTIONS

from .types import (
    _MAX_UNPACKED_BYTES,
    ZERO,
    ImportedAarsregnskapPrior,
    _account_type_for_code,
    _balances_to_overrides,
    _effective_limit,
    _local,
    _parse_amount,
)


def _extract_embedded_nsp_xmls(root: ET.Element) -> list[ET.Element]:
    """Extract embedded base64 ``naeringsspesifikasjon`` documents from a Skatteetaten envelope."""
    found: list[ET.Element] = []
    if _local(root.tag) == "naeringsspesifikasjon":
        return [root]

    max_unpacked = _effective_limit("_MAX_UNPACKED_BYTES", _MAX_UNPACKED_BYTES)
    decoded_total = 0
    for elem in root.iter():
        content_node = None
        doc_type = ""
        for child in elem:
            loc = _local(child.tag)
            if loc == "type" and child.text:
                doc_type = child.text.strip().lower()
            elif loc == "content" and child.text:
                content_node = child
        if content_node is None or not content_node.text:
            continue
        if doc_type and "naeringsspesifikasjon" not in doc_type:
            continue
        raw_b64 = content_node.text.strip()
        if (len(raw_b64) * 3) // 4 > (max_unpacked - decoded_total) + 4:
            raise InvalidAarsregnskapDataError(
                "Vedlagte XML-dokumenter i konvolutten er for store (maks 25 MB totalt)."
            )
        try:
            decoded = base64.b64decode(raw_b64, validate=False)
        except ValueError:
            continue
        decoded_total += len(decoded)
        if decoded_total > max_unpacked:
            raise InvalidAarsregnskapDataError(
                "Vedlagte XML-dokumenter i konvolutten er for store (maks 25 MB totalt)."
            )
        if b"<" not in decoded:
            continue
        try:
            inner_root = xml_safe.parse_xml_bytes(decoded)
        except xml_safe.DeclarationRefusedError as err:
            raise InvalidAarsregnskapDataError(
                "XML-filen inneholder DOCTYPE/ENTITY-deklarasjoner og kan ikke importeres."
            ) from err
        except (expat.ExpatError, ET.ParseError):
            continue
        if _local(inner_root.tag) == "naeringsspesifikasjon":
            found.append(inner_root)
    return found


def _extract_beloep(node: ET.Element) -> Decimal | None:
    """Extract numeric amount from Skatteetaten's nested <beloep><beloep><beloep>...</beloep>."""
    for child in node.iter():
        if (
            _local(child.tag) in ("beloep", "beloepSomHeltall")
            and child.text
            and child.text.strip()
        ):
            val = _parse_amount(child.text)
            if val is not None:
                return val
    return _parse_amount(node.text)


def _parse_naeringsspesifikasjon(
    nsp_root: ET.Element,
    *,
    for_year: int,
    account_mapping: dict[str, str] | None,
) -> ImportedAarsregnskapPrior:
    doc_year: int | None = None
    for child in nsp_root:
        if _local(child.tag) == "inntektsaar" and child.text:
            yr_text = child.text.strip()
            if len(yr_text) == 4 and yr_text.isascii() and yr_text.isdigit():
                parsed_year = int(yr_text)
                if 1900 <= parsed_year <= 2100:
                    doc_year = parsed_year
            break

    if doc_year is not None and doc_year >= for_year:
        raise InvalidAarsregnskapDataError(
            f"Næringsspesifikasjonen gjelder inntektsåret {doc_year}, som ikke er et tidligere "
            f"år før {for_year}. Last opp næringsspesifikasjonen for {for_year - 1}."
        )

    code_year = doc_year if (doc_year in skatt_codes.YEARS) else max(skatt_codes.YEARS)
    post_meta = skatt_codes.posts(code_year)

    movements: list[LedgerAccountBalance] = []
    cumulative: list[LedgerAccountBalance] = []

    for section in NSP_SECTIONS.values():
        cur: ET.Element | None = nsp_root
        for segment in section.path:
            if cur is None:
                break
            nxt = None
            for child in cur:
                if _local(child.tag) == segment:
                    nxt = child
                    break
            cur = nxt
        if cur is None:
            continue

        for item in cur:
            if _local(item.tag) != section.item:
                continue
            code = ""
            amount: Decimal | None = None
            for sub in item:
                sloc = _local(sub.tag)
                if sloc == "type":
                    for leaf in sub:
                        if leaf.text and leaf.text.strip():
                            code = leaf.text.strip()
                            break
                    if not code and sub.text and sub.text.strip():
                        code = sub.text.strip()
                elif sloc == "beloep":
                    amount = _extract_beloep(sub)
            if not code or amount is None or amount == ZERO:
                continue

            meta = post_meta.get((section.category, code))
            subtracted = meta is not None and meta.kategori == "negativ"
            # Known fallback negative posts if code list year didn't contain an older code.
            if meta is None and code in ("2080", "2090", "3300", "7099"):
                subtracted = True
            natural = -amount if subtracted else amount
            net = -natural if section.credit_side else natural
            acc_type = _account_type_for_code(
                code, result_side=section.result, credit_side=section.credit_side
            )
            entry = LedgerAccountBalance(
                account_number=code,
                description=meta.name if meta is not None else code,
                account_type=acc_type,
                net=net,
            )
            if section.result:
                movements.append(entry)
            else:
                cumulative.append(entry)

    if not movements and not cumulative:
        raise InvalidAarsregnskapDataError(
            "Fant ingen resultat- eller balanseposter i næringsspesifikasjonen."
        )

    overrides = _balances_to_overrides(movements, cumulative, account_mapping=account_mapping)
    notes = [
        f"Importerte fjorårstall fra næringsspesifikasjon ({doc_year or for_year - 1}) "
        "og mappet postene til Brønnøysund-linjer (RR-0002-U)."
    ]
    return ImportedAarsregnskapPrior(
        source="naeringsspesifikasjon_xml",
        source_year=doc_year,
        prior_year_overrides=overrides,
        notes=notes,
        lines_imported=len(overrides),
    )
