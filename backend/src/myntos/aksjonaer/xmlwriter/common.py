"""Shared constants, dataclasses, and formatting/XML helpers for RF-1086 XML generation."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from myntos.aksjonaer.compute import ComputedShareClass
from myntos.core.xml_safe import strip_illegal_xml_chars

_ZERO = Decimal("0")
_TWO = Decimal("0.01")
_SIX = Decimal("0.000001")
_POSTAL_4 = re.compile(r"^[0-9]{4}$")
_PHONE_CLEAN = re.compile(r"[^0-9+]")
_PHONE_VALID = re.compile(r"^[+]?[0-9]{1,14}$")
_NO_ISIN = re.compile(r"^NO[0-9]{10}$")


@dataclass(frozen=True)
class ContactInfo:
    email: str | None = None
    name: str | None = None
    role: str | None = None
    phone: str | None = None


@dataclass(frozen=True)
class BuiltFilingXml:
    """Complete canonical XML set for one share class and income year."""

    hovedskjema_xml: str
    underskjemaer: tuple[tuple[int, str, str], ...]  # (shareholder_id, name, xml)
    content_hash: str


def _fmt_decimal(value: Decimal, *, max_decimals: int = 2) -> str:
    """Format a Decimal matching XSD patterns without trailing noise.

    ``Decimal('100000.00')`` -> ``'100000'``; ``Decimal('12.50')`` -> ``'12.5'``;
    ``Decimal('-0.00')`` -> ``'0'``.
    """
    quant = _TWO if max_decimals == 2 else _SIX
    rounded = value.quantize(quant, rounding=ROUND_HALF_UP)
    if rounded == _ZERO:
        return "0"
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _fmt_dt(day: date) -> str:
    return f"{day.isoformat()}T00:00:00"


def _event_dt(computed: ComputedShareClass, ev: Any) -> str:
    return computed.event_timestamps.get(ev.id) or _fmt_dt(ev.event_date)


def _clean_xml_text(raw: str | None) -> str:
    """Strip illegal XML control chars and surrounding whitespace before truthiness checks."""
    return strip_illegal_xml_chars(raw or "").strip()


def _str_d(d: dict[str, Any], key: str) -> str | None:
    val = d.get(key)
    if not isinstance(val, str):
        return None
    cleaned = _clean_xml_text(val)
    return cleaned or None


def _no_isin_d(d: dict[str, Any], key: str) -> str | None:
    raw = _str_d(d, key)
    if raw and _NO_ISIN.match(raw.upper()):
        return raw.upper()
    return None


def _dec_d(d: dict[str, Any], key: str) -> Decimal | None:
    val = d.get(key)
    if val is None or val == "" or isinstance(val, bool):
        return None
    if isinstance(val, Decimal):
        return val if (val.is_finite() and abs(val.adjusted()) <= 15) else None
    try:
        parsed = Decimal(str(val).strip().replace(",", "."))
    except InvalidOperation:
        return None
    if not parsed.is_finite() or abs(parsed.adjusted()) > 15:
        return None
    return parsed


def _int_d(d: dict[str, Any], key: str) -> int | None:
    val = d.get(key)
    if val is None or val == "" or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _add(parent: ET.Element, tag: str, *, orid: str, text: str) -> ET.Element:
    elem = ET.SubElement(parent, tag, {"orid": orid})
    elem.text = strip_illegal_xml_chars(text)
    return elem


def _grp(parent: ET.Element, tag: str, *, gruppeid: str) -> ET.Element:
    return ET.SubElement(parent, tag, {"gruppeid": gruppeid})


def _clean_phone(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = _PHONE_CLEAN.sub("", raw.strip())
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    if len(cleaned) > 15:
        cleaned = cleaned[:15]
    return cleaned if _PHONE_VALID.match(cleaned) else None


def _split_address(address: str | None) -> list[str]:
    """Split an address into at most two lines of 35 chars (XSD maxLength=35)."""
    if not address:
        return []
    raw_lines = [
        cleaned
        for part in address.replace("\r", "").split("\n")
        if (cleaned := _clean_xml_text(part))
    ]
    out: list[str] = []
    for line in raw_lines:
        if len(line) <= 35:
            out.append(line)
        else:
            out.append(line[:35].rstrip())
            rest = line[35:].strip()
            if rest:
                out.append(rest[:35].rstrip())
        if len(out) >= 2:
            break
    return out[:2]


def _serialise(root: ET.Element) -> str:
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode", xml_declaration=False)
