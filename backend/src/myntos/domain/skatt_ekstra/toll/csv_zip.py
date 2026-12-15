"""Tolletaten CSV parsing, safe ZIP extraction, and single-file format dispatch."""

from __future__ import annotations

import io
import zipfile
import zlib
from decimal import Decimal
from pathlib import PurePosixPath

from myntos.domain.skatt_ekstra._common import ZERO, parse_csv_rows, parse_decimal_text
from myntos.domain.skatt_ekstra.errors import InvalidCustomsDeclarationError
from myntos.domain.skatt_ekstra.toll.types import (
    _CUSTOMS_DATA_EXTENSIONS,
    _ORE,
    _ZIP_CHUNK_SIZE,
    _ZIP_JUNK_NAMES,
    _ZIP_MAGIC_PREFIXES,
    CUSTOMS_RATES,
    MAX_CUSTOMS_ZIP_ENTRIES,
    MAX_CUSTOMS_ZIP_ENTRY_BYTES,
    MAX_CUSTOMS_ZIP_TOTAL_BYTES,
    ParsedCustomsRow,
    _SkippedCustomsRow,
    compute_customs_vat,
)
from myntos.domain.skatt_ekstra.toll.xml_parser import (
    _is_export_declaration,
    _normalize_orgnr_value,
    _parse_date_text,
    _parse_tolletaten_xml,
    _resolve_mva_code_hint,
)


def _pick(row: dict[str, str], *keys: str) -> str:
    for key in keys:
        val = row.get(key)
        if val:
            return val
    return ""


def _extract_csv_freight_duty(row: dict[str, str]) -> Decimal | None:
    summary_raw = _pick(
        row,
        "frakt_toll_nok",
        "frakt_og_toll",
        "fraktogtoll",
        "freight_duty_nok",
        "sumavgift",
        "sum_avgift",
    )
    if summary_raw:
        parsed_summary = parse_decimal_text(summary_raw, max_decimals=2)
        if parsed_summary is None or parsed_summary < ZERO:
            return None
        return parsed_summary

    duty_raw = _pick(row, "tollavgift", "tollbelop", "tollbeloep", "toll")
    excise_raw = _pick(row, "saeravgifter", "saeravgift", "saravgift", "saer_avgift")
    if not duty_raw and not excise_raw:
        return ZERO

    total = ZERO
    if duty_raw:
        parsed_duty = parse_decimal_text(duty_raw, max_decimals=2)
        if parsed_duty is None or parsed_duty < ZERO:
            return None
        total += parsed_duty
    if excise_raw:
        parsed_excise = parse_decimal_text(excise_raw, max_decimals=2)
        if parsed_excise is None or parsed_excise < ZERO:
            return None
        total += parsed_excise
    return total


def _parse_tolletaten_csv(
    raw_bytes: bytes,
    *,
    default_mva_code: str,
    expected_orgnr: str | None = None,
) -> list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]]:
    headers, rows = parse_csv_rows(raw_bytes)
    if not headers or not rows:
        raise InvalidCustomsDeclarationError("CSV-filen er tom eller mangler gyldig overskriftsrad")

    parsed: list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]] = []
    for idx, row in enumerate(rows, start=1):
        decl_no = _pick(
            row,
            "deklarasjonsnummer",
            "deklarasjonsid",
            "deklarasjons_id",
            "tolldeklarasjonsid",
            "tolldeklarasjons_id",
            "declaration_number",
            "declarationnumber",
            "mrn",
            "referanse",
            "nummer",
            "nr",
        )
        if not decl_no:
            eksp = _pick(row, "ekspedisjonsenhet", "ekspedisjonsnummer", "ekspedisjonsnr")
            lope = _pick(row, "lopenummer", "loepenummer", "lopenr", "loepenr")
            decl_no = f"{eksp}-{lope}" if eksp and lope else eksp or lope

        if expected_orgnr is not None:
            raw_row_orgnr = _pick(
                row,
                "importor_orgnr",
                "importororgnr",
                "importoer_orgnr",
                "importoerorgnr",
                "mottaker_orgnr",
                "mottakerorgnr",
                "organisasjonsnummer",
                "orgnr",
            )
            row_orgnr = _normalize_orgnr_value(raw_row_orgnr) if raw_row_orgnr else None
            if row_orgnr is not None and row_orgnr != expected_orgnr:
                parsed.append((idx, "deklarasjonen gjelder et annet organisasjonsnummer"))
                continue

        type_values = [
            val
            for val in (
                row.get("deklarasjonstype"),
                row.get("ekspedisjonstype"),
                row.get("retning"),
                row.get("trafikkretning"),
                row.get("type"),
            )
            if val
        ]
        proc_values = [
            val
            for val in (
                row.get("prosedyrekode"),
                row.get("prosedyre"),
            )
            if val
        ]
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

        raw_date = _pick(
            row,
            "deklarasjonsdato",
            "fortollingsdato",
            "ekspedisjonsdato",
            "registreringsdato",
            "regdato",
            "reg_dato",
            "frigivelsesdato",
            "declaration_date",
            "clearing_date",
            "clearingdate",
            "dato",
        )
        supplier = (
            _pick(
                row,
                "leverandor",
                "leverandoer",
                "avsender",
                "supplier_name",
                "supplier",
                "sender",
                "eksportor",
                "eksporter",
                "speditoer",
                "speditor",
                "deklarant",
                "declarant",
                "navn",
            )
            or "Ukjent utenlandsk leverandør"
        )
        currency = _pick(row, "valuta", "valutakode", "currency") or "NOK"
        raw_value = _pick(
            row,
            "mvagrunnlag",
            "mva_grunnlag",
            "avgiftsgrunnlag",
            "beregningsgrunnlag",
            "tollverdi_nok",
            "tollverdi",
            "customs_value_nok",
            "customs_value",
            "statistisk_verdi",
            "statistiskverdi",
            "vareverdi",
            "grunnlag",
        )
        raw_code = _pick(row, "mva_kode", "mvakode", "mva", "mva_code", "tax_code")
        raw_rate = _pick(row, "mva_sats", "sats", "vat_rate")

        parsed_date = _parse_date_text(raw_date)
        parsed_value = parse_decimal_text(raw_value, max_decimals=2)
        parsed_freight = _extract_csv_freight_duty(row)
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


def _is_zip_bytes(raw_bytes: bytes) -> bool:
    return raw_bytes[:4] in _ZIP_MAGIC_PREFIXES


def _validate_zip_member_path(raw_name: str) -> str:
    """Reject zip-slip traversal, absolute paths, drive prefixes, and NUL bytes."""
    if not raw_name or "\x00" in raw_name:
        raise InvalidCustomsDeclarationError("ZIP-filen inneholder ugyldig filsti")
    if raw_name.startswith(("/", "\\")):
        raise InvalidCustomsDeclarationError("ZIP-filen inneholder ugyldig filsti")
    normalized = raw_name.replace("\\", "/")
    parts = PurePosixPath(normalized).parts
    if not parts:
        raise InvalidCustomsDeclarationError("ZIP-filen inneholder ugyldig filsti")
    if ":" in parts[0]:
        raise InvalidCustomsDeclarationError("ZIP-filen inneholder ugyldig filsti")
    if any(part in ("..", "") for part in parts):
        raise InvalidCustomsDeclarationError("ZIP-filen inneholder ugyldig filsti")
    return "/".join(parts)


def extract_customs_files_from_zip(raw_bytes: bytes) -> list[tuple[str, bytes]]:
    """Safely extract Tolletaten ``.xml`` and ``.csv`` files from a ZIP archive.

    Enforces strict caps (max 20 entries, max 10 MB per entry, max 20 MB total
    uncompressed) and refuses encrypted archives, zip-slip traversal paths, and
    nested ZIP archives.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), mode="r")
    except (zipfile.BadZipFile, zlib.error, OSError) as err:
        raise InvalidCustomsDeclarationError("ZIP-filen er skadet eller ugyldig") from err

    extracted: list[tuple[str, bytes]] = []
    entry_count = 0
    total_bytes = 0

    with zf:
        for info in zf.infolist():
            clean_path = _validate_zip_member_path(info.filename)
            if info.is_dir():
                continue
            parts = PurePosixPath(clean_path).parts
            base_lower = parts[-1].lower()
            if (
                parts[0] == "__MACOSX"
                or base_lower.startswith("._")
                or base_lower in _ZIP_JUNK_NAMES
            ):
                continue

            if info.flag_bits & 0x1:
                raise InvalidCustomsDeclarationError("Passordbeskyttede ZIP-filer støttes ikke")

            entry_count += 1
            if entry_count > MAX_CUSTOMS_ZIP_ENTRIES:
                raise InvalidCustomsDeclarationError(
                    f"ZIP-filen inneholder for mange filer (maks {MAX_CUSTOMS_ZIP_ENTRIES})"
                )

            suffix = PurePosixPath(base_lower).suffix
            if suffix == ".zip":
                raise InvalidCustomsDeclarationError("Nøstede ZIP-arkiver støttes ikke")

            if info.file_size > MAX_CUSTOMS_ZIP_ENTRY_BYTES:
                raise InvalidCustomsDeclarationError(
                    "En fil i ZIP-arkivet er for stor (maks 10 MB)"
                )

            buf = bytearray()
            try:
                with zf.open(info, "r") as member:
                    while True:
                        chunk = member.read(_ZIP_CHUNK_SIZE)
                        if not chunk:
                            break
                        if len(buf) + len(chunk) > MAX_CUSTOMS_ZIP_ENTRY_BYTES:
                            raise InvalidCustomsDeclarationError(
                                "En fil i ZIP-arkivet er for stor (maks 10 MB)"
                            )
                        total_bytes += len(chunk)
                        if total_bytes > MAX_CUSTOMS_ZIP_TOTAL_BYTES:
                            raise InvalidCustomsDeclarationError(
                                "ZIP-arkivet er for stort utpakket (maks 20 MB)"
                            )
                        buf.extend(chunk)
            except InvalidCustomsDeclarationError:
                raise
            except RuntimeError as err:
                raise InvalidCustomsDeclarationError(
                    "Passordbeskyttede ZIP-filer støttes ikke"
                ) from err
            except (zipfile.BadZipFile, zlib.error, OSError) as err:
                raise InvalidCustomsDeclarationError("ZIP-filen er skadet eller ugyldig") from err

            content = bytes(buf)
            if _is_zip_bytes(content):
                raise InvalidCustomsDeclarationError("Nøstede ZIP-arkiver støttes ikke")

            if suffix in _CUSTOMS_DATA_EXTENSIONS:
                extracted.append((clean_path, content))

    if not extracted:
        raise InvalidCustomsDeclarationError("ZIP-filen inneholder ingen XML- eller CSV-filer")
    return extracted


def _parse_single_customs_file(
    raw_bytes: bytes,
    *,
    filename: str = "",
    default_mva_code: str,
    expected_orgnr: str | None = None,
) -> tuple[str, list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]]]:
    stripped = raw_bytes.lstrip(b"\xef\xbb\xbf \t\r\n")
    is_xml = stripped.startswith(b"<") or filename.lower().endswith(".xml")
    source_format = "xml" if is_xml else "csv"
    items = (
        _parse_tolletaten_xml(
            raw_bytes, default_mva_code=default_mva_code, expected_orgnr=expected_orgnr
        )
        if is_xml
        else _parse_tolletaten_csv(
            raw_bytes, default_mva_code=default_mva_code, expected_orgnr=expected_orgnr
        )
    )
    return source_format, items
