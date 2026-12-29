"""Shared types, constants, formatting/CSV helpers, and ZIP writer for regnskap dumps."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from myntos.core.clock import OSLO as _OSLO
from myntos.core.formatting import filename_orgnr
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.ledger.models import AccountType, Company, PartyType
from myntos.saft.archive import unique_arcname as _unique_arcname
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

DUMP_FORMAT = "regnskap-dump"
DUMP_FORMAT_VERSION = "1.0"
ZERO = Decimal("0.00")

_SPOOL_MAX_MEMORY = 16 * 1024 * 1024

_ACCOUNT_TYPE_TO_PORTABLE: dict[AccountType, str] = {
    AccountType.EIENDEL: "asset",
    AccountType.GJELD: "liability",
    AccountType.EGENKAPITAL: "equity",
    AccountType.INNTEKT: "income",
    AccountType.KOSTNAD: "expense",
}

_PARTY_TYPE_TO_PORTABLE: dict[PartyType, str] = {
    PartyType.KUNDE: "customer",
    PartyType.LEVERANDOR: "supplier",
}

_EXT_FOR_MIME: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "application/pdf": ".pdf",
}


@dataclass
class RegnskapDump:
    """A built portable regnskap dump ZIP ready to stream to the caller."""

    filename: str
    spool: tempfile.SpooledTemporaryFile[bytes]
    file_count: int


class _DumpWriter:
    """Writes deduplicated files into the dump ZIP while tracking SHA-256 and warnings."""

    def __init__(
        self,
        archive: zipfile.ZipFile,
        zip_time: tuple[int, int, int, int, int, int],
    ) -> None:
        self.archive = archive
        self.zip_time = zip_time
        self.used_names: set[str] = set()
        self.files_meta: dict[str, dict[str, Any]] = {}
        self.warnings: list[str] = []

    def add_bytes(self, arcname: str, data: bytes) -> str:
        unique = _unique_arcname(self.used_names, arcname)
        info = zipfile.ZipInfo(filename=unique, date_time=self.zip_time)
        info.compress_type = zipfile.ZIP_DEFLATED
        self.archive.writestr(info, data)
        self.files_meta[unique] = {
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
        }
        return unique

    def add_json(self, arcname: str, payload: Any) -> str:
        raw = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
        return self.add_bytes(arcname, raw)


def dump_filename(
    orgnr: str | None,
    exported_at: datetime,
    *,
    year: int | None = None,
    company_id: int | None = None,
) -> str:
    """``myntos-dump-<orgnr>-<yyyymmdd>.zip`` (or with ``-<year>``) in Oslo time."""
    stamp = exported_at.astimezone(_OSLO).strftime("%Y%m%d")
    slug = filename_orgnr(orgnr, company_id=company_id)
    if year is not None:
        return f"myntos-dump-{slug}-{year}-{stamp}.zip"
    return f"myntos-dump-{slug}-{stamp}.zip"


def _fmt_nok_csv(value: Decimal) -> str:
    return f"{value:.2f}".replace(".", ",")


def _fmt_date_no(value: date | None) -> str:
    if value is None:
        return ""
    return value.strftime("%d.%m.%Y")


def _dec_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{value:.2f}"


def _rate_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.normalize(), "f")


def _csv_cell(value: Any) -> str:
    # Strip C0 control chars (keeping TAB/LF/CR) BEFORE checking formula triggers
    # so leading NUL/control bytes such as "\x00=CMD()" cannot hide formulas from
    # sanitization while Excel strips them on CSV import.
    text = "" if value is None else strip_illegal_xml_chars(str(value))
    stripped = text.lstrip()
    if (text and text[0] in ("=", "+", "-", "@", "\t", "\r")) or (
        stripped and stripped[0] in ("=", "+", "-", "@")
    ):
        return "'" + text
    return text


def _build_csv(headers: list[str], rows: list[list[Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([_csv_cell(cell) for cell in row])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _dimension_kind(code: str, description: str) -> str:
    low = f"{code} {description}".lower()
    if "prosjekt" in low or "project" in low:
        return "prosjekt"
    if "driftsgren" in low:
        return "driftsgren"
    if "produkt" in low or "product" in low:
        return "produkt"
    return "avdeling"


def is_enk_skattemelding_filing(company: Company, skatt_filing: Any) -> bool:
    """Return True if ``skatt_filing`` may carry an unmasked personal fødselsnummer.

    ENK tax returns wrap ``skattemeldingPersonlig`` base64-encoded inside
    ``request_xml`` (and ``beregnetSkattPersonlig`` in ``validation_xml``), so
    ``<foedselsnummer>`` is NOT always plaintext in the outer XML envelope.
    """
    is_enk_company = (
        company.organisation_form or ""
    ).strip().upper() == "ENK" or company.is_private
    if is_enk_company:
        return True
    if isinstance(skatt_filing.answers, dict) and "naeringstype" in skatt_filing.answers:
        return True
    req_low = (skatt_filing.request_xml or "").lower()
    val_low = (skatt_filing.validation_xml or "").lower()
    return any(
        marker in req_low or marker in val_low
        for marker in ("skattemeldingpersonlig", "beregnetskattpersonlig", "foedselsnummer")
    )


async def _load_or_missing(
    storage: DocumentStorage, storage_key: str, *, label: str
) -> tuple[bytes | None, str | None]:
    try:
        return await storage.load(storage_key), None
    except ObjectNotFoundError:
        logger.exception("Missing document storage object during regnskap dump: %s", label)
        note = (
            f"Kunne ikke hente filen fra dokumentlageret ({label}).\n"
            "Ta kontakt med kontakt@myntos.no dersom du trenger bistand.\n"
        )
        return None, note
