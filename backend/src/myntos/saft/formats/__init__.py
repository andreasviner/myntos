"""Unified multi-program ledger format converters into :class:`~myntos.saft.reader.SaftEntries`.

Every supported full-ledger accounting export format (SAF-T Financial, Tripletex
``Årsregnskap`` CSV dump, Nordic SIE4, Norwegian GBAT10, and multi-vendor
Hovedbok / General Ledger CSV & Excel ``.xlsx``) is parsed into the same
:class:`~myntos.saft.reader.SaftEntries` representation so it flows through
Myntos's single atomic review and posting engine (:mod:`myntos.saft.move`).
"""

from __future__ import annotations

import io
import zipfile

from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import (
    PROGRAMS,
    PROGRAMS_BY_SLUG,
    AccountingProgram,
    identify_program,
)
from myntos.saft.formats.gbat10 import is_gbat10, parse_gbat10, sniff_gbat10_years
from myntos.saft.formats.journal_tabular import (
    detect_journal_columns,
    has_parseable_journal_rows,
    parse_tabular_journal,
    pick_journal_sheet,
)
from myntos.saft.formats.regnskap_dump import (
    DumpManifest,
    extract_ledger_bundle,
    inspect_regnskap_dump_zip,
    is_regnskap_dump_zip,
    parse_regnskap_dump_zip,
)
from myntos.saft.formats.regnskap_dump_restore import (
    restore_dump_artifacts,
    review_dump_archive,
)
from myntos.saft.formats.sie4 import is_sie4, parse_sie4, sniff_sie4_metadata
from myntos.saft.formats.tripletex_csv import (
    is_tripletex_dump_zip,
    is_tripletex_ledger_csv,
    is_tripletex_subledger_filename,
    parse_tripletex_dump,
    parse_tripletex_zip,
)
from myntos.saft.reader import SaftEntries
from myntos.saft.xlsx_reader import is_xlsx, read_xlsx

_ZIP_MAGIC = b"PK\x03\x04"

#: Format codes accepted as explicit overrides on ``POST .../saft/innlesing``.
LEDGER_FORMAT_OVERRIDES = frozenset(
    {
        "auto",
        "saft",
        "kronel_dump",
        "myntos_dump",
        "tripletex_csv",
        "sie4",
        "gbat10",
        "journal_csv",
        "journal_xlsx",
    }
)


def parse_non_saft_ledger(
    raw: bytes,
    *,
    filename: str,
    company_orgnr: str,
    company_name: str,
    format_hint: str = "auto",
    software_hint: str | None = None,
) -> list[SaftEntries]:
    """Parse any non-SAF-T ledger export into one :class:`SaftEntries` per financial year."""
    hint = (format_hint or "auto").strip().lower()
    if hint == "kronel_dump":
        return parse_regnskap_dump_zip(
            raw,
            company_orgnr=company_orgnr,
            company_name=company_name,
            expected_source="kronel",
        )
    if hint == "myntos_dump":
        return parse_regnskap_dump_zip(
            raw,
            company_orgnr=company_orgnr,
            company_name=company_name,
            expected_source="myntos",
        )
    if hint == "tripletex_csv":
        if raw.startswith(_ZIP_MAGIC):
            return parse_tripletex_zip(raw, company_orgnr=company_orgnr, company_name=company_name)
        return parse_tripletex_dump(
            [(filename, raw)], company_orgnr=company_orgnr, company_name=company_name
        )
    if hint == "sie4":
        return parse_sie4(raw, company_orgnr=company_orgnr, company_name=company_name)
    if hint == "gbat10":
        return parse_gbat10(
            raw,
            company_orgnr=company_orgnr,
            company_name=company_name,
            software=software_hint,
        )
    if hint in {"journal_csv", "journal_xlsx"}:
        return parse_tabular_journal(
            raw,
            company_orgnr=company_orgnr,
            company_name=company_name,
            software=software_hint,
        )

    # Auto-detect from bytes
    if raw.startswith(_ZIP_MAGIC):
        if is_xlsx(raw):
            return parse_tabular_journal(
                raw,
                company_orgnr=company_orgnr,
                company_name=company_name,
                software=software_hint,
            )
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                if is_regnskap_dump_zip(archive):
                    return parse_regnskap_dump_zip(
                        raw, company_orgnr=company_orgnr, company_name=company_name
                    )
                if is_tripletex_dump_zip(archive):
                    return parse_tripletex_zip(
                        raw, company_orgnr=company_orgnr, company_name=company_name
                    )
        except zipfile.BadZipFile as error:
            raise InvalidSaftFileError(
                f"«{filename}» kan ikke åpnes som ZIP. Last den ned på nytt"
            ) from error
        raise InvalidSaftFileError(f"«{filename}» inneholder ingen gjenkjent regnskapseksport")

    if is_sie4(raw):
        return parse_sie4(raw, company_orgnr=company_orgnr, company_name=company_name)
    if is_gbat10(raw):
        return parse_gbat10(
            raw,
            company_orgnr=company_orgnr,
            company_name=company_name,
            software=software_hint,
        )
    if is_tripletex_ledger_csv(raw):
        return parse_tripletex_dump(
            [(filename, raw)], company_orgnr=company_orgnr, company_name=company_name
        )
    return parse_tabular_journal(
        raw,
        company_orgnr=company_orgnr,
        company_name=company_name,
        software=software_hint,
    )


def can_parse_as_ledger(raw: bytes) -> str | None:
    """Return the detected non-SAF-T ledger format code if ``raw`` is a valid dump, else None."""
    if not raw:
        return None
    if raw.startswith(_ZIP_MAGIC):
        if is_xlsx(raw):
            try:
                sheets = read_xlsx(raw)
            except InvalidSaftFileError:
                return None
            return "journal_xlsx" if pick_journal_sheet(sheets) is not None else None
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                dump_meta = inspect_regnskap_dump_zip(archive)
                if dump_meta is not None:
                    return "kronel_dump" if dump_meta.source_program == "kronel" else "myntos_dump"
                if is_tripletex_dump_zip(archive):
                    return "tripletex_csv"
        except zipfile.BadZipFile:
            return None
        return None
    if is_sie4(raw):
        return "sie4"
    if is_gbat10(raw):
        return "gbat10"
    if is_tripletex_ledger_csv(raw):
        return "tripletex_csv"
    # Check generic journal CSV (requires date + account + amount/debit+credit and >= 1 valid row)
    from myntos.saft.formats.common import parse_csv_matrix

    sample = raw[:65536]
    if len(raw) > 65536:
        last_nl = sample.rfind(b"\n")
        if last_nl > 0:
            sample = sample[:last_nl]
    try:
        rows = parse_csv_matrix(sample)
    except InvalidSaftFileError:
        return None
    if len(rows) >= 2:
        col_map = detect_journal_columns(rows)
        if col_map is not None and has_parseable_journal_rows(rows, col_map):
            return "journal_csv"
    return None


__all__ = [
    "LEDGER_FORMAT_OVERRIDES",
    "PROGRAMS",
    "PROGRAMS_BY_SLUG",
    "AccountingProgram",
    "DumpManifest",
    "can_parse_as_ledger",
    "detect_journal_columns",
    "extract_ledger_bundle",
    "has_parseable_journal_rows",
    "identify_program",
    "inspect_regnskap_dump_zip",
    "is_gbat10",
    "is_regnskap_dump_zip",
    "is_sie4",
    "is_tripletex_dump_zip",
    "is_tripletex_ledger_csv",
    "is_tripletex_subledger_filename",
    "parse_gbat10",
    "parse_non_saft_ledger",
    "parse_regnskap_dump_zip",
    "parse_sie4",
    "parse_tabular_journal",
    "parse_tripletex_dump",
    "parse_tripletex_zip",
    "pick_journal_sheet",
    "restore_dump_artifacts",
    "review_dump_archive",
    "sniff_gbat10_years",
    "sniff_sie4_metadata",
]
