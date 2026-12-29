"""Tolletaten CSV parsing, safe ZIP extraction, and single-file format dispatch."""

from __future__ import annotations

import io
import zipfile
import zlib
from decimal import Decimal
from pathlib import PurePosixPath

from myntos.domain.skatt_ekstra._common import (
    MAX_MIGRATION_ROWS,
    ZERO,
    parse_csv_rows,
    parse_decimal_text,
)
from myntos.domain.skatt_ekstra._common import pick_first as _pick
from myntos.domain.skatt_ekstra.errors import InvalidCustomsDeclarationError
from myntos.domain.skatt_ekstra.toll.basis import ImportCosts, mixed_costs
from myntos.domain.skatt_ekstra.toll.overview import is_overview, read_overview_declaration
from myntos.domain.skatt_ekstra.toll.rows import finish_row
from myntos.domain.skatt_ekstra.toll.types import (
    _CUSTOMS_DATA_EXTENSIONS,
    _ZIP_CHUNK_SIZE,
    _ZIP_JUNK_NAMES,
    _ZIP_MAGIC_PREFIXES,
    MAX_CUSTOMS_ZIP_ENTRIES,
    MAX_CUSTOMS_ZIP_ENTRY_BYTES,
    MAX_CUSTOMS_ZIP_RAW_ENTRIES,
    MAX_CUSTOMS_ZIP_TOTAL_BYTES,
    ParsedCustomsRow,
    _SkippedCustomsRow,
)
from myntos.domain.skatt_ekstra.toll.xml_parser import (
    _is_export_declaration,
    _normalize_orgnr_value,
    _parse_tolletaten_xml,
    _resolve_mva_code_hint,
)


def _extract_csv_costs(row: dict[str, str]) -> ImportCosts | None:
    """Duty, excise and freight in one row; ``None`` when an amount cannot be read."""
    charge_texts = [_pick(row, "sumavgift", "sum_avgift")]
    if not charge_texts[0]:
        charge_texts = [
            _pick(row, "tollavgift", "tollbelop", "tollbeloep", "toll"),
            _pick(row, "saeravgifter", "saeravgift", "saravgift", "saer_avgift"),
        ]
    charges: Decimal | None = None
    for raw in filter(None, charge_texts):
        amount = parse_decimal_text(raw, max_decimals=2)
        if amount is None or amount < ZERO:
            return None
        charges = (charges or ZERO) + amount

    mixed_raw = _pick(row, "frakt_toll_nok", "frakt_og_toll", "fraktogtoll", "freight_duty_nok")
    if not mixed_raw:
        return ImportCosts(total=charges or ZERO, charges=charges or ZERO)
    total = parse_decimal_text(mixed_raw, max_decimals=2)
    if total is None or total < ZERO:
        return None
    return mixed_costs(total, charges)


def _extract_csv_amounts(
    row: dict[str, str],
) -> tuple[Decimal | None, ImportCosts | None, Decimal | None]:
    """Return (value of the goods, duty and freight, complete VAT basis if the row has one)."""
    costs = _extract_csv_costs(row)
    given_raw = _pick(row, "mvagrunnlag", "mva_grunnlag", "avgiftsgrunnlag", "beregningsgrunnlag")
    value_raw = _pick(
        row,
        "tollverdi_nok",
        "tollverdi",
        "customs_value_nok",
        "customs_value",
        "statistisk_verdi",
        "statistiskverdi",
        "vareverdi",
    )
    if given_raw:
        given = parse_decimal_text(given_raw, max_decimals=2)
        if given is None or given <= ZERO:
            return None, costs, None
        value = parse_decimal_text(value_raw, max_decimals=2) if value_raw else None
        return value or given, costs, given
    if not value_raw:
        # «Grunnlag» alone does not say whether duty is included, so a duty amount is a question.
        value_raw = _pick(row, "grunnlag")
        if costs is not None and costs.total > ZERO:
            costs = ImportCosts(total=costs.total, charges=None)
    return parse_decimal_text(value_raw, max_decimals=2), costs, None


def _read_overview_row(
    row: dict[str, str], row_number: int, default_mva_code: str, expected_orgnr: str | None
) -> ParsedCustomsRow | _SkippedCustomsRow | str:
    """One line of Tolletaten's XML opened in Excel and saved as CSV.

    Excel repeats a declaration once per invoice reference. The importer keeps
    the first line of each number, so the amounts are never added up twice.
    Matches :func:`toll.xml_parser._is_for_company`: a customer number on its
    own can be a forwarder's, so ``kundenummer`` is only consulted alongside an
    ``organisasjonsnr``.
    """
    named: set[str] = set()
    overview_orgnr_raw = row.get("organisasjonsnr", "").strip()
    if overview_orgnr_raw:
        for raw_val in (overview_orgnr_raw, row.get("kundenummer", "")):
            orgnr = _normalize_orgnr_value(raw_val)
            if orgnr is not None:
                named.add(orgnr)
    if expected_orgnr is not None and named and expected_orgnr not in named:
        return "deklarasjonen gjelder et annet organisasjonsnummer"
    return read_overview_declaration(row, row_number=row_number, default_mva_code=default_mva_code)


def _parse_tolletaten_csv(
    raw_bytes: bytes,
    *,
    default_mva_code: str,
    expected_orgnr: str | None = None,
) -> list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]]:
    headers, rows = parse_csv_rows(raw_bytes, max_rows=MAX_MIGRATION_ROWS)
    if not headers or not rows:
        raise InvalidCustomsDeclarationError("CSV-filen er tom eller mangler gyldig overskriftsrad")

    parsed: list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]] = []
    overview_format = is_overview(headers)
    for idx, row in enumerate(rows, start=1):
        if overview_format:
            parsed.append((idx, _read_overview_row(row, idx, default_mva_code, expected_orgnr)))
            continue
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
        supplier = _pick(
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
        raw_code = _pick(row, "mva_kode", "mvakode", "mva", "mva_code", "tax_code")
        raw_rate = _pick(row, "mva_sats", "sats", "vat_rate")

        customs_value, costs, given_basis = _extract_csv_amounts(row)
        parsed.append(
            (
                idx,
                finish_row(
                    row_number=idx,
                    declaration_number=decl_no,
                    raw_date=raw_date,
                    supplier_name=supplier,
                    currency=_pick(row, "valuta", "valutakode", "currency"),
                    customs_value=customs_value,
                    costs=costs,
                    given_basis=given_basis,
                    mva_code=_resolve_mva_code_hint(raw_code, raw_rate, default_mva_code),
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
    except (
        zipfile.BadZipFile,
        zlib.error,
        OSError,
        EOFError,
        NotImplementedError,
        RuntimeError,
    ) as err:
        raise InvalidCustomsDeclarationError("ZIP-filen er skadet eller ugyldig") from err

    extracted: list[tuple[str, bytes]] = []
    entry_count = 0
    total_bytes = 0

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_CUSTOMS_ZIP_RAW_ENTRIES:
            raise InvalidCustomsDeclarationError(
                f"ZIP-filen inneholder for mange filer (maks {MAX_CUSTOMS_ZIP_ENTRIES})"
            )
        for info in infos:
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
            except (
                zipfile.BadZipFile,
                zlib.error,
                OSError,
                EOFError,
                NotImplementedError,
            ) as err:
                raise InvalidCustomsDeclarationError("ZIP-filen er skadet eller ugyldig") from err
            except RuntimeError as err:
                raise InvalidCustomsDeclarationError(
                    "Passordbeskyttede ZIP-filer støttes ikke"
                ) from err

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
