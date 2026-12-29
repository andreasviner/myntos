"""Skatteetaten ``skatteetaten:mvamelding`` filed VAT return fetcher & XML/JSON parsers."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from typing import Any
from xml.parsers import expat

import httpx

from myntos.core.config import Settings
from myntos.core.xml_safe import DeclarationRefusedError, local_name, parse_xml_bytes
from myntos.integrations.skatteetaten._common import (
    ResponseTooLargeError,
    send_bounded_request,
    strip_control_chars,
)

from ._common import (
    _ORE,
    _PERIOD_NAME_TO_INDEX,
    _ZERO,
    FiledMvaLine,
    FiledMvaReturn,
    SkatteetatenMvaLookupError,
    _clean_text,
    _normalize_category,
    _normalize_period_type,
    _parse_date,
    _parse_datetime,
    _parse_error,
    _parse_int,
    _parse_json_decimal,
    _pkg_client,
    _validate_orgnr,
    _verify_response_orgnr,
    logger,
    melding_base_url,
)
from .status import _extract_term_index

_MAX_MELDING_RESPONSE_BYTES = 10 * 1024 * 1024

_PERIOD_NAMES_BY_TYPE: dict[str, tuple[str, ...]] = {
    "toMaaneder": (
        "januar-februar",
        "mars-april",
        "mai-juni",
        "juli-august",
        "september-oktober",
        "november-desember",
    ),
    "treMaaneder": (
        "januar-mars",
        "april-juni",
        "juli-september",
        "oktober-desember",
    ),
    "maaned": (
        "januar",
        "februar",
        "mars",
        "april",
        "mai",
        "juni",
        "juli",
        "august",
        "september",
        "oktober",
        "november",
        "desember",
    ),
    "aar": ("aarlig",),
}

_PERIOD_ELEMENT_TO_TYPE: dict[str, str] = {
    "skattleggingsperiodeToMaaneder": "toMaaneder",
    "skattleggingsperiodeTreMaaneder": "treMaaneder",
    "skattleggingsperiodeKvartal": "treMaaneder",
    "skattleggingsperiodeMaaned": "maaned",
    "skattleggingsperiodeAar": "aar",
}


def _period_name_for(period_type: str, termin: int) -> str:
    names = _PERIOD_NAMES_BY_TYPE.get(period_type)
    if names is not None and 1 <= termin <= len(names):
        return names[termin - 1]
    return str(termin)


def _period_label_for(period_type: str, year: int, termin: int) -> str:
    name = _period_name_for(period_type, termin)
    if period_type == "aar":
        return f"Hele {year}"
    if period_type == "maaned":
        return f"{name.capitalize()} {year}"
    return f"{termin}. termin {year} ({name})"


def _parse_decimal(value: Any, *, quantize_money: bool = False) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, float):
        try:
            dec = Decimal(str(value))
        except InvalidOperation:
            return None
    elif isinstance(value, str):
        cleaned = value.strip().replace(" ", "").replace("\u00a0", "").replace(",", ".")
        if not cleaned or len(cleaned) > 64:
            return None
        try:
            dec = Decimal(cleaned)
        except InvalidOperation:
            return None
    else:
        return None
    if not dec.is_finite() or abs(dec.adjusted()) > 15:
        return None
    if not quantize_money:
        return dec
    try:
        return dec.quantize(_ORE)
    except InvalidOperation:
        return None


def _normalize_orgnr(value: Any) -> str | None:
    if isinstance(value, str) and strip_control_chars(value) != value:
        return None
    text = _clean_text(value, max_len=32)
    if text is None:
        return None
    digits = "".join(ch for ch in text if ch.isascii() and ch.isdigit())
    return digits or None


def _bounded_year(raw: Any, fallback: int) -> int:
    parsed = _parse_int(raw)
    return parsed if parsed is not None and 2000 <= parsed <= 2100 else fallback


def _xml_find(element: ET.Element | None, name: str) -> ET.Element | None:
    if element is None:
        return None
    for child in element:
        if local_name(child.tag) == name:
            return child
    return None


def _xml_text(element: ET.Element | None, name: str) -> str | None:
    found = _xml_find(element, name)
    if found is None or found.text is None:
        return None
    return found.text.strip() or None


def _xml_children(element: ET.Element | None, name: str) -> list[ET.Element]:
    if element is None:
        return []
    return [child for child in element if local_name(child.tag) == name]


def _extract_xml_merknad(parent: ET.Element) -> str | None:
    node = _xml_find(parent, "merknad")
    if node is None:
        return None
    parts: list[str] = []
    for key in ("utvalgtMerknad", "beskrivelse", "merknadstekst"):
        text = _xml_text(node, key)
        if text:
            parts.append(text)
    if not parts and node.text and node.text.strip():
        parts.append(node.text.strip())
    return _clean_text("; ".join(parts), max_len=500) if parts else None


def _parse_filed_return_xml(
    content: bytes,
    *,
    fallback_orgnr: str,
    fallback_year: int,
    fallback_termin: int,
    fallback_period_type: str,
    fallback_category: str,
) -> FiledMvaReturn:
    try:
        cleaned_xml = content.removeprefix(b"\xef\xbb\xbf").lstrip(b" \t\r\n")
        root = parse_xml_bytes(cleaned_xml)
    except (DeclarationRefusedError, expat.ExpatError, ET.ParseError) as err:
        logger.error("Skatteetaten MVA-melding API returned unreadable XML")
        raise SkatteetatenMvaLookupError(
            "Uventet XML-svar fra Skatteetatens MVA-melding API."
        ) from err

    dto = root if local_name(root.tag) == "mvaMeldingDto" else _xml_find(root, "mvaMeldingDto")
    if dto is None:
        raise SkatteetatenMvaLookupError(
            "Uventet XML-svar fra Skatteetatens MVA-melding API (mangler mvaMeldingDto)."
        )

    skattepliktig = _xml_find(dto, "skattepliktig")
    innsender = _xml_find(dto, "innsender")
    raw_response_orgnr = (
        _xml_text(skattepliktig, "organisasjonsnummer")
        or _xml_text(_xml_find(innsender, "norskIdentifikator"), "organisasjonsnummer")
        or _xml_text(innsender, "norskIdentifikator")
    )
    response_orgnr = _normalize_orgnr(raw_response_orgnr)
    expected_orgnr = _normalize_orgnr(fallback_orgnr)
    if (raw_response_orgnr is not None and response_orgnr is None) or (
        response_orgnr is not None
        and expected_orgnr is not None
        and response_orgnr != expected_orgnr
    ):
        logger.error("Skatteetaten MVA-melding API returned a return for a different orgnr")
        raise SkatteetatenMvaLookupError(
            "MVA-meldingen fra Skatteetaten tilhører et annet organisasjonsnummer.",
            status_code=502,
        )
    parsed_orgnr = response_orgnr or fallback_orgnr

    grunnlag_node = _xml_find(dto, "skattegrunnlagOgBeregnetSkatt")
    periode_node = _xml_find(grunnlag_node, "skattleggingsperiode")
    if periode_node is None:
        periode_node = _xml_find(dto, "skattleggingsperiode")
    parsed_year = _bounded_year(_xml_text(periode_node, "aar"), fallback_year)
    parsed_period_type = fallback_period_type
    parsed_termin = fallback_termin

    inner_periode = _xml_find(periode_node, "periode")
    if inner_periode is not None:
        for child in inner_periode:
            tag = local_name(child.tag)
            mapped_type = _PERIOD_ELEMENT_TO_TYPE.get(tag)
            if mapped_type is not None:
                parsed_period_type = mapped_type
                val = (child.text or "").strip().lower()
                if val in _PERIOD_NAME_TO_INDEX:
                    parsed_termin = _PERIOD_NAME_TO_INDEX[val]
                else:
                    num = _parse_int(val)
                    if num is not None and 1 <= num <= 12:
                        parsed_termin = num
                break

    category = _normalize_category(_xml_text(dto, "meldingskategori")) or fallback_category
    innsending_node = _xml_find(dto, "innsending")
    reference = (
        _clean_text(_xml_text(innsending_node, "regnskapssystemsreferanse"), max_len=128)
        or _clean_text(_xml_text(dto, "altinnReferanse"), max_len=128)
        or _clean_text(_xml_text(dto, "referanse"), max_len=128)
    )
    filed_dt = (
        _parse_datetime(_xml_text(innsending_node, "innsendingstidspunkt"))
        or _parse_datetime(_xml_text(dto, "innsendingstidspunkt"))
        or _parse_datetime(_xml_text(dto, "fastsettingstidspunkt"))
    )
    filed_on = (
        filed_dt.date()
        if filed_dt is not None
        else (
            _parse_date(_xml_text(innsending_node, "innsendingstidspunkt"))
            or _parse_date(_xml_text(dto, "innsendingstidspunkt"))
            or _parse_date(_xml_text(dto, "fastsettingstidspunkt"))
        )
    )

    lines: list[FiledMvaLine] = []
    for line_el in _xml_children(grunnlag_node, "mvaSpesifikasjonslinje"):
        code = _clean_text(_xml_text(line_el, "mvaKode"), max_len=16)
        mva_amount = _parse_decimal(_xml_text(line_el, "merverdiavgift"), quantize_money=True)
        if code is None or mva_amount is None:
            continue
        lines.append(
            FiledMvaLine(
                mva_kode=code,
                spesifikasjon=_clean_text(_xml_text(line_el, "spesifikasjon"), max_len=64),
                grunnlag=_parse_decimal(_xml_text(line_el, "grunnlag"), quantize_money=True),
                sats=_parse_decimal(_xml_text(line_el, "sats"), quantize_money=False),
                merverdiavgift=mva_amount,
                merknad=_extract_xml_merknad(line_el),
            )
        )

    fastsatt = _parse_decimal(
        _xml_text(grunnlag_node, "fastsattMerverdiavgift"), quantize_money=True
    )
    if fastsatt is None:
        total = sum((line.merverdiavgift for line in lines), start=_ZERO)
        if not total.is_finite() or abs(total.adjusted()) > 15:
            raise SkatteetatenMvaLookupError("Uventet XML-svar fra Skatteetatens MVA-melding API.")
        try:
            fastsatt = total.quantize(_ORE)
        except InvalidOperation as err:
            raise SkatteetatenMvaLookupError(
                "Uventet XML-svar fra Skatteetatens MVA-melding API."
            ) from err

    return FiledMvaReturn(
        orgnr=parsed_orgnr,
        year=parsed_year,
        termin=parsed_termin,
        period_type=parsed_period_type,
        period_label=_period_label_for(parsed_period_type, parsed_year, parsed_termin),
        category=category,
        fastsatt_merverdiavgift=fastsatt,
        filed_on=filed_on,
        reference=reference,
        lines=tuple(lines),
    )


def _extract_json_merknad(value: Any) -> str | None:
    if isinstance(value, str):
        return _clean_text(value, max_len=500)
    if isinstance(value, dict):
        parts = [
            text
            for key in ("utvalgtMerknad", "beskrivelse", "merknadstekst")
            if (text := _clean_text(value.get(key), max_len=250)) is not None
        ]
        return _clean_text("; ".join(parts), max_len=500) if parts else None
    return None


def _parse_filed_return_json(
    payload: Any,
    *,
    fallback_orgnr: str,
    fallback_year: int,
    fallback_termin: int,
    fallback_period_type: str,
    fallback_category: str,
) -> FiledMvaReturn:
    if not isinstance(payload, dict):
        raise SkatteetatenMvaLookupError("Uventet JSON-svar fra Skatteetatens MVA-melding API.")
    root = payload.get("mvaMeldingDto")
    dto: dict[str, Any] = root if isinstance(root, dict) else payload

    skattepliktig = dto.get("skattepliktig")
    skattepliktig_dict = skattepliktig if isinstance(skattepliktig, dict) else {}
    innsender = dto.get("innsender")
    innsender_dict = innsender if isinstance(innsender, dict) else {}
    innsender_id = innsender_dict.get("norskIdentifikator")
    raw_innsender_orgnr = (
        innsender_id.get("organisasjonsnummer") if isinstance(innsender_id, dict) else innsender_id
    )
    raw_response_orgnr = (
        skattepliktig_dict.get("organisasjonsnummer")
        if skattepliktig_dict.get("organisasjonsnummer") is not None
        else (
            dto.get("organisasjonsnummer")
            if dto.get("organisasjonsnummer") is not None
            else raw_innsender_orgnr
        )
    )
    expected_orgnr = _normalize_orgnr(fallback_orgnr)
    if expected_orgnr is not None:
        _verify_response_orgnr(
            raw_response_orgnr, expected_orgnr=expected_orgnr, label="MVA-melding API"
        )
    response_orgnr = (
        str(raw_response_orgnr)
        if isinstance(raw_response_orgnr, int) and not isinstance(raw_response_orgnr, bool)
        else _normalize_orgnr(raw_response_orgnr)
    )
    parsed_orgnr = response_orgnr or fallback_orgnr

    grunnlag_raw = dto.get("skattegrunnlagOgBeregnetSkatt")
    grunnlag_dict = grunnlag_raw if isinstance(grunnlag_raw, dict) else dto
    periode_raw = grunnlag_dict.get("skattleggingsperiode") or dto.get("skattleggingsperiode")
    periode_dict = periode_raw if isinstance(periode_raw, dict) else {}

    raw_year = periode_dict.get("aar") if periode_dict.get("aar") is not None else dto.get("aar")
    parsed_year = _bounded_year(raw_year, fallback_year)
    parsed_period_type = fallback_period_type
    termin_idx, _ = _extract_term_index(dto, periode_dict)
    parsed_termin = termin_idx or fallback_termin

    nested_periode = periode_dict.get("periode")
    if isinstance(nested_periode, dict):
        for key in nested_periode:
            mapped_type = _PERIOD_ELEMENT_TO_TYPE.get(key)
            if mapped_type is not None:
                parsed_period_type = mapped_type
                break
    elif (
        norm_pt := _normalize_period_type(dto.get("terminlengde") or dto.get("periodType"))
    ) is not None:
        parsed_period_type = norm_pt

    category = (
        _normalize_category(dto.get("meldingskategori") or dto.get("kategori")) or fallback_category
    )
    innsending_raw = dto.get("innsending")
    innsending_dict = innsending_raw if isinstance(innsending_raw, dict) else {}
    reference = _clean_text(
        innsending_dict.get("regnskapssystemsreferanse")
        or dto.get("altinnReferanse")
        or dto.get("referanse"),
        max_len=128,
    )
    filed_dt = (
        _parse_datetime(innsending_dict.get("innsendingstidspunkt"))
        or _parse_datetime(dto.get("innsendingstidspunkt"))
        or _parse_datetime(dto.get("fastsettingstidspunkt"))
        or _parse_datetime(dto.get("levertTidspunkt"))
    )
    filed_on = (
        filed_dt.date()
        if filed_dt is not None
        else (
            _parse_date(innsending_dict.get("innsendingstidspunkt"))
            or _parse_date(dto.get("innsendingstidspunkt"))
            or _parse_date(dto.get("fastsettingstidspunkt"))
            or _parse_date(dto.get("leveringsdato"))
        )
    )

    raw_lines = (
        grunnlag_dict.get("mvaSpesifikasjonslinje")
        or grunnlag_dict.get("mvaSpesifikasjonslinjer")
        or dto.get("linjer")
        or dto.get("lines")
        or []
    )
    lines: list[FiledMvaLine] = []
    if isinstance(raw_lines, list):
        for item in raw_lines:
            if not isinstance(item, dict):
                continue
            code = _clean_text(item.get("mvaKode") or item.get("mva_kode"), max_len=16)
            mva_amount = _parse_decimal(item.get("merverdiavgift"), quantize_money=True)
            if code is None or mva_amount is None:
                continue
            lines.append(
                FiledMvaLine(
                    mva_kode=code,
                    spesifikasjon=_clean_text(item.get("spesifikasjon"), max_len=64),
                    grunnlag=_parse_decimal(item.get("grunnlag"), quantize_money=True),
                    sats=_parse_decimal(item.get("sats"), quantize_money=False),
                    merverdiavgift=mva_amount,
                    merknad=_extract_json_merknad(item.get("merknad")),
                )
            )

    fastsatt = _parse_decimal(
        grunnlag_dict.get("fastsattMerverdiavgift")
        if "fastsattMerverdiavgift" in grunnlag_dict
        else dto.get("fastsattMerverdiavgift"),
        quantize_money=True,
    )
    if fastsatt is None:
        total = sum((line.merverdiavgift for line in lines), start=_ZERO)
        if not total.is_finite() or abs(total.adjusted()) > 15:
            raise SkatteetatenMvaLookupError("Uventet JSON-svar fra Skatteetatens MVA-melding API.")
        try:
            fastsatt = total.quantize(_ORE)
        except InvalidOperation as err:
            raise SkatteetatenMvaLookupError(
                "Uventet JSON-svar fra Skatteetatens MVA-melding API."
            ) from err

    return FiledMvaReturn(
        orgnr=parsed_orgnr,
        year=parsed_year,
        termin=parsed_termin,
        period_type=parsed_period_type,
        period_label=_period_label_for(parsed_period_type, parsed_year, parsed_termin),
        category=category,
        fastsatt_merverdiavgift=fastsatt,
        filed_on=filed_on,
        reference=reference,
        lines=tuple(lines),
    )


async def fetch_filed_mva_melding(
    token: str,
    *,
    orgnr: str,
    year: int,
    termin: int,
    period_type: str,
    category: str = "alminnelig",
    settings: Settings | None = None,
) -> FiledMvaReturn | None:
    """Fetch a previously submitted MVA return via ``skatteetaten:mvamelding``.

    Accepts either XML (``mvaMeldingDto``) or JSON from Skatteetaten. Returns
    ``None`` on HTTP 404 (term not filed). Raises :class:`SkatteetatenMvaLookupError`
    on upstream HTTP/network/parse errors, and never logs raw payloads or tokens.
    """
    safe_orgnr = _validate_orgnr(orgnr)
    period_name = _period_name_for(period_type, termin)
    url = f"{melding_base_url(settings)}/{safe_orgnr}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/xml, application/json",
    }
    params = {
        "aar": str(year),
        "termin": str(termin),
        "periode": period_name,
        "periodetype": period_type,
        "meldingskategori": category,
    }
    try:
        async with _pkg_client() as client:
            response = await send_bounded_request(
                client,
                "GET",
                url,
                params=params,
                headers=headers,
                max_bytes=_MAX_MELDING_RESPONSE_BYTES,
            )
    except ResponseTooLargeError as err:
        logger.error(
            "Skatteetaten MVA-melding API response exceeded %d bytes",
            err.max_bytes,
        )
        raise SkatteetatenMvaLookupError(
            "MVA-meldingen fra Skatteetaten var for stor.",
            status_code=502,
        ) from err
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten MVA-melding API request failed: %s",
            type(err).__name__,
            exc_info=err,
        )
        raise SkatteetatenMvaLookupError("Klarte ikke å nå Skatteetatens MVA-melding API.") from err

    if response.status_code == httpx.codes.NOT_FOUND:
        return None
    if not (200 <= response.status_code < 300):
        if response.status_code in (401, 403):
            logger.warning("Skatteetaten MVA-melding API answered HTTP %d", response.status_code)
        else:
            logger.error("Skatteetaten MVA-melding API answered HTTP %d", response.status_code)
        raise _parse_error(response, "MVA-melding API")

    content_type = (response.headers.get("content-type") or "").lower()
    raw_bytes = response.content
    stripped = raw_bytes.removeprefix(b"\xef\xbb\xbf").lstrip()
    if "xml" in content_type or stripped.startswith(b"<"):
        return _parse_filed_return_xml(
            raw_bytes,
            fallback_orgnr=safe_orgnr,
            fallback_year=year,
            fallback_termin=termin,
            fallback_period_type=period_type,
            fallback_category=category,
        )

    try:
        # Parse monetary figures directly into Decimal (no IEEE-754 float hop).
        body: Any = _parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        logger.error("Skatteetaten MVA-melding API returned unreadable JSON", exc_info=err)
        raise SkatteetatenMvaLookupError(
            "Uventet svar fra Skatteetatens MVA-melding API.",
            status_code=response.status_code,
        ) from err

    return _parse_filed_return_json(
        body,
        fallback_orgnr=safe_orgnr,
        fallback_year=year,
        fallback_termin=termin,
        fallback_period_type=period_type,
        fallback_category=category,
    )
