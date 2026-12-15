"""Reader and artifact restorer for portable ``regnskap-dump`` v1.0 ZIP archives.

Reads accounting dumps exported by **Kronel** (``source_program="kronel"``) or
**Myntos** (``source_program="myntos"``) without requiring SAF-T Financial XML:

1. :func:`inspect_regnskap_dump_zip` peeks only ``manifest.json`` so auto-detection
   and intake classify multi-hundred-MB archives in milliseconds.
2. :func:`extract_ledger_bundle` pulls only the lightweight JSON tables
   (``manifest.json`` and ``data/*.json``) into the working store's ``READ`` copy
   while the full ZIP stays as ``FileKind.EXPORT``.
3. :func:`parse_regnskap_dump_zip` converts the structured JSON into one
   :class:`~myntos.saft.reader.SaftEntries` per contiguous financial year so the
   books go through Myntos's single atomic review and posting engine
   (:mod:`myntos.saft.move`).
4. :func:`restore_dump_artifacts` runs once the vouchers are committed: it
   attaches every original bilag PDF and image directly onto its imported
   voucher in :class:`~myntos.domain.bilag.models.Attachment`, restores § 5-12
   explanations and products idempotently, and archives the remaining files
   (invoice PDFs, reports, bank files, payslips, filings) into
   :class:`~myntos.saft.models.ImportedDocument`.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import re
import zipfile
import zlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath
from typing import Any, BinaryIO, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import DocumentTooLargeError, UnsupportedDocumentError
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES, Attachment, VoucherExplanation
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.produkter.models import Product
from myntos.saft import archive as export_archive
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import ZERO, clean_orgnr, parse_amount, parse_date
from myntos.saft.models import ImportedDocument
from myntos.saft.reader import (
    AnalysisRecord,
    PartyKind,
    PartyRecord,
    SaftBalances,
    SaftEntries,
    SourceAccount,
    SourceAnalysis,
    SourceLine,
    SourceParty,
    SourceTax,
    SourceTransaction,
)
from myntos.storage.base import DocumentStorage, StorageError
from myntos.storage.working import WorkingStore

logger = logging.getLogger(__name__)

DUMP_FORMAT = "regnskap-dump"
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
MAX_JSON_BYTES = 64 * 1024 * 1024

DumpSource = Literal["kronel", "myntos"]

_SOURCE_NAMES: dict[str, str] = {
    "kronel": "Kronel",
    "myntos": "Myntos",
}

_BUNDLE_MEMBERS = frozenset(
    {
        "manifest.json",
        "data/selskap.json",
        "data/kontoplan.json",
        "data/dimensjoner.json",
        "data/parter.json",
        "data/produkter.json",
        "data/bilag.json",
        "data/fakturaer.json",
    }
)

_DIM_TYPE_META: dict[str, tuple[str, str]] = {
    "avdeling": ("AVD", "Avdeling"),
    "prosjekt": ("PRJ", "Prosjekt"),
    "driftsgren": ("DRG", "Driftsgren"),
    "produkt": ("PRD", "Produkt"),
}

_SAFE_ID = re.compile(r"[^A-Za-z0-9._-]+")
_BATCH = 20

Progress = Callable[[int, int], Awaitable[None]]


@dataclass(frozen=True)
class DumpManifest:
    """Validated root metadata from a ``regnskap-dump`` archive's ``manifest.json``."""

    source_program: DumpSource
    source_program_name: str
    format_version: str
    company_name: str
    company_orgnr: str
    fiscal_years: tuple[int, ...]
    voucher_count: int
    attachment_count: int
    invoice_count: int
    product_count: int


def _norm_member(path: str) -> str | None:
    cleaned = path.replace("\\", "/").lstrip("/")
    parts = [part for part in cleaned.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    return "/".join(parts)


def _index_members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    indexed: dict[str, zipfile.ZipInfo] = {}
    for info in archive.infolist():
        if info.is_dir():
            continue
        norm = _norm_member(info.filename)
        if norm is not None:
            indexed[norm] = info
    return indexed


def _read_json_member(
    archive: zipfile.ZipFile,
    members: dict[str, zipfile.ZipInfo],
    path: str,
    *,
    max_bytes: int = MAX_JSON_BYTES,
) -> Any:
    info = members.get(path)
    if info is None or info.flag_bits & 0x1 or info.file_size > max_bytes:
        return None
    try:
        with archive.open(info) as member:
            raw = member.read(max_bytes + 1)
    except (zipfile.BadZipFile, EOFError, zlib.error, RuntimeError, NotImplementedError):
        return None
    if len(raw) > max_bytes:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def _safe_int(raw: Any, default: int = 0) -> int:
    if raw is None or isinstance(raw, bool):
        return default
    try:
        return int(raw)
    except (ValueError, TypeError):
        return default


def _safe_nonneg_int(raw: Any) -> int:
    return max(0, _safe_int(raw, 0))


def inspect_regnskap_dump_zip(archive: zipfile.ZipFile) -> DumpManifest | None:
    """Return :class:`DumpManifest` if ``archive`` is a supported ``regnskap-dump``, else None."""
    members = _index_members(archive)
    if "manifest.json" not in members or "data/bilag.json" not in members:
        return None
    raw = _read_json_member(archive, members, "manifest.json", max_bytes=MAX_MANIFEST_BYTES)
    if not isinstance(raw, dict) or raw.get("format") != DUMP_FORMAT:
        return None
    source_raw = str(raw.get("source_program") or "").strip().lower()
    if source_raw not in _SOURCE_NAMES:
        return None
    source: DumpSource = "kronel" if source_raw == "kronel" else "myntos"
    version_str = str(raw.get("format_version") or "1.0")
    if not version_str.startswith("1."):
        return None
    raw_comp = raw.get("company")
    comp: dict[str, Any] = raw_comp if isinstance(raw_comp, dict) else {}
    raw_counts = raw.get("counts")
    counts: dict[str, Any] = raw_counts if isinstance(raw_counts, dict) else {}
    raw_years_val = raw.get("fiscal_years")
    raw_years: list[Any] = raw_years_val if isinstance(raw_years_val, list) else []
    years = tuple(
        sorted(
            {
                int(y)
                for y in raw_years
                if (isinstance(y, int) and not isinstance(y, bool))
                or (isinstance(y, str) and y.isdigit())
            }
        )
    )
    return DumpManifest(
        source_program=source,
        source_program_name=_SOURCE_NAMES[source],
        format_version=version_str,
        company_name=str(comp.get("name") or "").strip(),
        company_orgnr=clean_orgnr(str(comp.get("orgnr") or "")) or "",
        fiscal_years=years,
        voucher_count=_safe_nonneg_int(counts.get("vouchers")),
        attachment_count=_safe_nonneg_int(counts.get("attachments")),
        invoice_count=_safe_nonneg_int(counts.get("sales_invoices")),
        product_count=_safe_nonneg_int(counts.get("products")),
    )


def is_regnskap_dump_zip(archive: zipfile.ZipFile) -> bool:
    """Whether ``archive`` is a portable Myntos or Kronel regnskap dump ZIP."""
    return inspect_regnskap_dump_zip(archive) is not None


def extract_ledger_bundle(archive: zipfile.ZipFile) -> bytes:
    """Extract only ``manifest.json`` and ``data/*.json`` into a compact ZIP for ``jobs.read``."""
    members = _index_members(archive)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as out:
        for path in sorted(_BUNDLE_MEMBERS):
            info = members.get(path)
            if info is None or info.flag_bits & 0x1:
                continue
            if info.file_size > MAX_JSON_BYTES:
                raise InvalidSaftFileError(f"«{path}» i regnskapsdumpen er for stor til å leses")
            try:
                with archive.open(info) as member:
                    data = member.read(MAX_JSON_BYTES + 1)
            except (
                zipfile.BadZipFile,
                EOFError,
                zlib.error,
                RuntimeError,
                NotImplementedError,
            ) as error:
                raise InvalidSaftFileError(
                    f"«{path}» i regnskapsdumpen kan ikke pakkes ut. Last filen ned på nytt"
                ) from error
            if len(data) > MAX_JSON_BYTES:
                raise InvalidSaftFileError(f"«{path}» i regnskapsdumpen er for stor til å leses")
            out.writestr(path, data)
    return buf.getvalue()


def _parse_dec(raw: Any, default: Decimal = ZERO) -> Decimal:
    if raw is None or raw == "":
        return default
    parsed = parse_amount(str(raw))
    return parsed if parsed is not None else default


def _parse_opt_dec(raw: Any) -> Decimal | None:
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        value = Decimal(str(raw).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or abs(value.adjusted()) > 15:
        return None
    return value


def _short_tx_id(voucher_key: str, year: int, seq: int, used: set[str]) -> str:
    """Deterministic <=17-char transaction id so ``<Software> bilag <id>-<year>`` stays <=35 chars.

    Both :func:`parse_regnskap_dump_zip` and :func:`restore_dump_artifacts`
    assign ids in the same deterministic sort order so every attachment binds
    1-to-1 to its posted voucher in the ``IMPORT`` journal via
    ``Transaction.source_document_id``.
    """
    cleaned = voucher_key.strip()
    prefix = f"{year}-"
    cleaned = cleaned.removeprefix(prefix)
    cleaned = _SAFE_ID.sub("-", cleaned).strip("-")
    if not cleaned or len(cleaned) > 15:
        digest = hashlib.sha256(f"{year}:{voucher_key}".encode()).hexdigest()[:10]
        cleaned = f"D{seq}-{digest}"[:15]
    candidate = cleaned
    n = 2
    while candidate in used:
        suffix = f"-{n}"
        candidate = f"{cleaned[: max(1, 17 - len(suffix))]}{suffix}"
        n += 1
    used.add(candidate)
    return candidate


def _expected_source_document_id(software_name: str, tx_id: str, year: int) -> str:
    """Exact mirror of :func:`myntos.saft.voucher_import._document`."""
    reference = f"{software_name[:12]} bilag {tx_id}-{year}"
    return reference if len(reference) <= 35 else reference[-35:]


def _sorted_vouchers(raw_vouchers: list[Any]) -> list[dict[str, Any]]:
    return sorted(
        [v for v in raw_vouchers if isinstance(v, dict)],
        key=lambda v: (
            _safe_int(v.get("fiscal_year"), 0),
            str(v.get("posting_date") or v.get("voucher_date") or ""),
            str(v.get("voucher_key") or ""),
        ),
    )


def _party_kind(raw: str | None) -> PartyKind | None:
    if not raw:
        return None
    low = raw.strip().lower()
    if low in {"customer", "kunde"}:
        return "kunde"
    if low in {"supplier", "leverandor"}:
        return "leverandor"
    return None


def _party_id(p_raw: dict[str, Any]) -> str:
    num = str(p_raw.get("party_number") or p_raw.get("party_key") or "").strip()
    if not num:
        num = hashlib.sha256(str(p_raw.get("name") or "").encode("utf-8")).hexdigest()[:8]
    return num[:64]


def _check_expected_source(manifest: DumpManifest, expected_source: DumpSource | None) -> None:
    if expected_source is None or manifest.source_program == expected_source:
        return
    if expected_source == "kronel":
        raise InvalidSaftFileError(
            "filen er en Myntos-dump, ikke en Kronel-dump. Bruk «Importer Myntos-dump» i stedet"
        )
    raise InvalidSaftFileError(
        "filen er en Kronel-dump, ikke en Myntos-dump. Bruk «Flytt fra Kronel» i stedet"
    )


def parse_regnskap_dump_zip(
    raw: bytes,
    *,
    company_orgnr: str,
    company_name: str,
    expected_source: DumpSource | None = None,
) -> list[SaftEntries]:
    """Parse a portable ``regnskap-dump`` v1.0 ZIP into one :class:`SaftEntries` per year."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as error:
        raise InvalidSaftFileError(
            "regnskapsdumpen kan ikke åpnes som ZIP. Last den ned på nytt"
        ) from error

    with archive:
        manifest = inspect_regnskap_dump_zip(archive)
        if manifest is None:
            raise InvalidSaftFileError(
                "filen er ikke en gyldig regnskapsdump "
                "(mangler manifest.json eller data/bilag.json)"
            )
        _check_expected_source(manifest, expected_source)

        members = _index_members(archive)
        company_data = _read_json_member(archive, members, "data/selskap.json") or {}
        accounts_data = _read_json_member(archive, members, "data/kontoplan.json") or []
        dims_data = _read_json_member(archive, members, "data/dimensjoner.json") or []
        parties_data = _read_json_member(archive, members, "data/parter.json") or []
        vouchers_data = _read_json_member(archive, members, "data/bilag.json")
        if not isinstance(vouchers_data, list):
            raise InvalidSaftFileError("data/bilag.json i regnskapsdumpen er ugyldig")

        raw_org_form = (
            str(company_data.get("org_form") or "").strip().upper()
            if isinstance(company_data, dict)
            else ""
        )
        is_private_dump = not manifest.company_orgnr and raw_org_form == "PRIVAT"
        eff_orgnr = (
            ""
            if is_private_dump
            else (manifest.company_orgnr or clean_orgnr(company_orgnr) or company_orgnr)
        )
        eff_name = manifest.company_name or company_name

        # Bank accounts from selskap.json
        bank_nums: list[str] = []
        raw_banks = company_data.get("bank_accounts") if isinstance(company_data, dict) else []
        if isinstance(raw_banks, list):
            for ba in raw_banks:
                if not isinstance(ba, dict):
                    continue
                digits = "".join(ch for ch in str(ba.get("account_number") or "") if ch.isdigit())
                if len(digits) == 11 and digits not in bank_nums:
                    bank_nums.append(digits)

        # Register of parties keyed by party_key + fallback by kind
        party_records: list[PartyRecord] = []
        party_key_lookup: dict[str, tuple[PartyKind, str]] = {}
        party_key_by_kind: dict[tuple[str, PartyKind], str] = {}
        seen_party_ids: set[tuple[PartyKind, str]] = set()
        if isinstance(parties_data, list):
            for p_raw in parties_data:
                if not isinstance(p_raw, dict):
                    continue
                pname = str(p_raw.get("name") or "").strip()
                if not pname:
                    continue
                raw_ptype = str(p_raw.get("party_type") or "customer").strip().lower()
                kinds: list[PartyKind] = (
                    ["kunde", "leverandor"]
                    if raw_ptype in {"both", "begge"}
                    else [_party_kind(raw_ptype) or "kunde"]
                )
                pkey = str(p_raw.get("party_key") or "").strip()
                p_orgnr = clean_orgnr(str(p_raw.get("orgnr") or ""))
                addr = str(p_raw.get("address") or "").strip() or None
                postal = str(p_raw.get("postal_code") or "").strip() or None
                city = str(p_raw.get("city") or "").strip() or None
                for kind in kinds:
                    pid = _party_id(p_raw)
                    if (kind, pid) not in seen_party_ids:
                        seen_party_ids.add((kind, pid))
                        party_records.append(
                            PartyRecord(
                                kind=kind,
                                party_id=pid,
                                name=pname[:255],
                                orgnr=p_orgnr,
                                address_line=addr,
                                postal_code=postal,
                                city=city,
                            )
                        )
                    if pkey:
                        party_key_by_kind[(pkey, kind)] = pid
                        party_key_lookup.setdefault(pkey, (kind, pid))

        # Dimensions table
        analysis_records: dict[tuple[str, str], AnalysisRecord] = {}
        if isinstance(dims_data, list):
            for dim in dims_data:
                if not isinstance(dim, dict):
                    continue
                dkind = str(dim.get("kind") or "avdeling").strip().lower()
                type_code, type_desc = _DIM_TYPE_META.get(dkind, ("AVD", "Avdeling"))
                code = str(dim.get("code") or "").strip()[:64]
                if not code:
                    continue
                dname = str(dim.get("name") or code).strip()[:255]
                analysis_records[(type_code, code)] = AnalysisRecord(
                    analysis_type=type_code,
                    type_description=type_desc,
                    analysis_id=code,
                    description=dname,
                )

        # Accounts metadata and stored opening balances
        account_meta: dict[str, tuple[str, str | None, str | None]] = {}
        stored_account_ob: dict[tuple[int, str], Decimal] = {}
        if isinstance(accounts_data, list):
            for acc in accounts_data:
                if not isinstance(acc, dict):
                    continue
                anum = str(acc.get("number") or "").strip()[:32]
                if not anum:
                    continue
                aname = str(acc.get("name") or f"Konto {anum}").strip()[:255]
                gcat = str(acc.get("grouping_category") or "").strip() or None
                gcode = str(acc.get("grouping_code") or "").strip() or None
                if gcat == "NA" or gcode == "NA":
                    gcat, gcode = None, None
                account_meta[anum] = (aname, gcat, gcode)
                obs = acc.get("opening_balances")
                if isinstance(obs, dict):
                    for yr_s, val_raw in obs.items():
                        if str(yr_s).isdigit():
                            ob_val = _parse_dec(val_raw)
                            if ob_val != ZERO:
                                stored_account_ob[(int(yr_s), anum)] = ob_val

        # Group vouchers by year, separating IB vouchers from movement vouchers
        sorted_v = _sorted_vouchers(vouchers_data)
        years_present: set[int] = set(manifest.fiscal_years)
        ib_vouchers_by_year: dict[int, list[dict[str, Any]]] = {}
        move_vouchers_by_year: dict[int, list[dict[str, Any]]] = {}

        for v in sorted_v:
            v_date = parse_date(str(v.get("posting_date") or v.get("voucher_date") or ""))
            if v_date is None:
                continue
            raw_fy = _safe_int(v.get("fiscal_year"), 0)
            fy = raw_fy if 1900 <= raw_fy <= 2100 else v_date.year
            years_present.add(fy)
            j_code = str(v.get("journal_code") or "DIV").strip().upper()
            if j_code == "IB":
                ib_vouchers_by_year.setdefault(fy, []).append(v)
            else:
                move_vouchers_by_year.setdefault(fy, []).append(v)

        for yr, _ in stored_account_ob:
            years_present.add(yr)

        if not years_present:
            raise InvalidSaftFileError(
                "regnskapsdumpen inneholder ingen bilag eller regnskapsår å lese inn"
            )

        min_year = min(years_present)
        max_year = max(years_present)
        contiguous_years = list(range(min_year, max_year + 1))

        # Earliest year's opening balance (from IB voucher if present, else stored account OB).
        # Later years' IB vouchers are skipped when earlier years are already in the dump
        # because Myntos derives each year's opening from the preceding year's postings.
        earliest_acc_opening: dict[str, Decimal] = {}
        earliest_party_opening: dict[tuple[PartyKind, str, str], Decimal] = {}
        if min_year in ib_vouchers_by_year:
            for ib_v in ib_vouchers_by_year[min_year]:
                for ln in ib_v.get("lines") or []:
                    if not isinstance(ln, dict):
                        continue
                    anum = str(ln.get("account_number") or "").strip()[:32]
                    if not anum:
                        continue
                    net = _parse_dec(ln.get("debit")) - _parse_dec(ln.get("credit"))
                    if net == ZERO:
                        continue
                    earliest_acc_opening[anum] = earliest_acc_opening.get(anum, ZERO) + net
                    if anum not in account_meta:
                        account_meta[anum] = (
                            str(ln.get("account_name") or f"Konto {anum}").strip()[:255],
                            None,
                            None,
                        )
                    l_pkey = str(ln.get("party_key") or "").strip()
                    if l_pkey and l_pkey in party_key_lookup:
                        pk, pid = party_key_lookup[l_pkey]
                        earliest_party_opening[(pk, pid, anum)] = (
                            earliest_party_opening.get((pk, pid, anum), ZERO) + net
                        )
        else:
            for (yr, anum), val in stored_account_ob.items():
                if yr == min_year:
                    earliest_acc_opening[anum] = earliest_acc_opening.get(anum, ZERO) + val

        # Build SaftEntries for each year in the contiguous span
        running_acc_balance: dict[str, Decimal] = dict(earliest_acc_opening)
        running_party_balance: dict[tuple[PartyKind, str, str], Decimal] = dict(
            earliest_party_opening
        )
        results: list[SaftEntries] = []
        tax_codes_seen: dict[str, str] = {}

        for fy in contiguous_years:
            year_vouchers = move_vouchers_by_year.get(fy, [])
            used_tx_ids: set[str] = set()
            source_txs: list[SourceTransaction] = []
            year_acc_opening = dict(running_acc_balance)
            year_party_opening = dict(running_party_balance)
            last_tx_date: date | None = None

            for seq, v in enumerate(year_vouchers, start=1):
                v_date = parse_date(str(v.get("voucher_date") or v.get("posting_date") or ""))
                p_date = parse_date(str(v.get("posting_date") or v.get("voucher_date") or ""))
                eff_date = p_date or v_date
                if eff_date is None:
                    continue
                if last_tx_date is None or eff_date > last_tx_date:
                    last_tx_date = eff_date

                vkey = str(v.get("voucher_key") or f"{fy}-{seq}")
                tx_id = _short_tx_id(vkey, fy, seq, used_tx_ids)
                j_code = str(v.get("journal_code") or "DIV").strip().upper()
                v_desc = str(v.get("description") or f"Bilag {vkey}").strip()[:255]
                v_type = str(v.get("voucher_type") or "").strip() or None

                src_lines: list[SourceLine] = []
                raw_lines = v.get("lines") or []
                for idx, ln in enumerate(raw_lines, start=1):
                    if not isinstance(ln, dict):
                        continue
                    anum = str(ln.get("account_number") or "").strip()[:32]
                    if not anum:
                        continue
                    if anum not in account_meta:
                        account_meta[anum] = (
                            str(ln.get("account_name") or f"Konto {anum}").strip()[:255],
                            None,
                            None,
                        )
                    deb = _parse_dec(ln.get("debit"))
                    cred = _parse_dec(ln.get("credit"))
                    amt = deb - cred
                    if amt == ZERO:
                        continue

                    running_acc_balance[anum] = running_acc_balance.get(anum, ZERO) + amt

                    # Party resolution
                    p_kind: PartyKind | None = None
                    p_id: str | None = None
                    l_pkey = str(ln.get("party_key") or "").strip()
                    hint_kind = _party_kind(ln.get("party_type"))
                    if l_pkey:
                        if hint_kind is not None and (l_pkey, hint_kind) in party_key_by_kind:
                            p_kind = hint_kind
                            p_id = party_key_by_kind[(l_pkey, hint_kind)]
                        elif anum.startswith("15") and (l_pkey, "kunde") in party_key_by_kind:
                            p_kind = "kunde"
                            p_id = party_key_by_kind[(l_pkey, "kunde")]
                        elif anum.startswith("24") and (l_pkey, "leverandor") in party_key_by_kind:
                            p_kind = "leverandor"
                            p_id = party_key_by_kind[(l_pkey, "leverandor")]
                        elif l_pkey in party_key_lookup:
                            p_kind, p_id = party_key_lookup[l_pkey]
                    if p_kind is not None and p_id is not None:
                        running_party_balance[(p_kind, p_id, anum)] = (
                            running_party_balance.get((p_kind, p_id, anum), ZERO) + amt
                        )

                    # VAT on non-VAT basis lines only
                    taxes: list[SourceTax] = []
                    vat_code = str(ln.get("vat_code") or "").strip()
                    is_vat_line = bool(ln.get("is_vat_line", False))
                    if vat_code and not is_vat_line:
                        tax_codes_seen[vat_code] = vat_code
                        vat_rate = _parse_opt_dec(ln.get("vat_rate")) or ZERO
                        vat_basis = _parse_dec(ln.get("vat_basis"), abs(amt))
                        v_deb = _parse_dec(ln.get("vat_debit"))
                        v_cred = _parse_dec(ln.get("vat_credit"))
                        if v_deb == ZERO and v_cred == ZERO:
                            v_amt = abs(_parse_dec(ln.get("vat_amount")))
                            if v_amt > ZERO:
                                if amt > ZERO:
                                    v_deb = v_amt
                                else:
                                    v_cred = v_amt
                        # Preserve specification prefix when Myntos exported vat_specification
                        spec = str(ln.get("vat_specification") or "").strip()
                        effective_code = vat_code
                        if spec == "uttak":
                            effective_code = f"UTTAK-{vat_code}"
                            tax_codes_seen[effective_code] = vat_code
                        elif spec == "tapPåKrav":
                            effective_code = f"TAP-{vat_code}"
                            tax_codes_seen[effective_code] = vat_code
                        elif spec == "justering":
                            effective_code = f"JUST-{vat_code}"
                            tax_codes_seen[effective_code] = vat_code
                        elif spec == "tilbakeføringAvInngåendeMerverdiavgift":
                            effective_code = f"TILB-{vat_code}"
                            tax_codes_seen[effective_code] = vat_code

                        taxes.append(
                            SourceTax(
                                code=effective_code,
                                percentage=vat_rate,
                                base=abs(vat_basis),
                                debit_tax=abs(v_deb),
                                credit_tax=abs(v_cred),
                            )
                        )

                    # Dimensions
                    line_analyses: list[SourceAnalysis] = []
                    for dim in ln.get("dimensions") or []:
                        if not isinstance(dim, dict):
                            continue
                        dkind = str(dim.get("kind") or "avdeling").strip().lower()
                        dcode = str(dim.get("code") or "").strip()[:64]
                        if not dcode:
                            continue
                        type_code, type_desc = _DIM_TYPE_META.get(dkind, ("AVD", "Avdeling"))
                        if (type_code, dcode) not in analysis_records:
                            analysis_records[(type_code, dcode)] = AnalysisRecord(
                                analysis_type=type_code,
                                type_description=type_desc,
                                analysis_id=dcode,
                                description=str(dim.get("name") or dcode).strip()[:255],
                            )
                        line_analyses.append(
                            SourceAnalysis(
                                analysis_type=type_code,
                                analysis_id=dcode,
                                amount=abs(amt),
                            )
                        )

                    cur_code = str(ln.get("currency_code") or "NOK").strip().upper()[:3] or "NOK"
                    cur_amt = _parse_opt_dec(ln.get("currency_amount"))
                    fx_rate = _parse_opt_dec(ln.get("exchange_rate"))
                    if cur_code == "NOK":
                        cur_code_opt = None
                        cur_amt = None
                        fx_rate = None
                    else:
                        cur_code_opt = cur_code

                    src_lines.append(
                        SourceLine(
                            record_id=str(ln.get("line_number") or idx),
                            account_id=anum,
                            description=str(ln.get("description") or v_desc).strip()[:255],
                            amount=amt,
                            on=eff_date,
                            party_kind=p_kind,
                            party_id=p_id,
                            taxes=tuple(taxes),
                            currency_code=cur_code_opt,
                            currency_amount=cur_amt,
                            exchange_rate=fx_rate,
                            analysis=tuple(line_analyses),
                        )
                    )

                if len(src_lines) >= 2 and sum((x.amount for x in src_lines), ZERO) == ZERO:
                    source_txs.append(
                        SourceTransaction(
                            transaction_id=tx_id,
                            period_year=fy,
                            on=v_date or eff_date,
                            posted_on=eff_date,
                            description=v_desc,
                            voucher_type=v_type,
                            lines=tuple(src_lines),
                            journal_id=j_code,
                        )
                    )

            # Build SourceAccount & SourceParty snapshots for this year
            src_accounts = tuple(
                SourceAccount(
                    account_id=anum,
                    description=desc,
                    grouping_category=gcat,
                    grouping_code=gcode,
                    opening=year_acc_opening.get(anum, ZERO),
                    closing=running_acc_balance.get(anum, ZERO),
                )
                for anum, (desc, gcat, gcode) in sorted(account_meta.items())
            )
            party_by_id_map = {(pr.kind, pr.party_id): pr for pr in party_records}
            all_party_acc_keys = set(year_party_opening.keys()) | set(running_party_balance.keys())
            src_parties: list[SourceParty] = []
            for p_kind, p_id, anum in sorted(all_party_acc_keys):
                op = year_party_opening.get((p_kind, p_id, anum), ZERO)
                cl = running_party_balance.get((p_kind, p_id, anum), ZERO)
                if op == ZERO and cl == ZERO:
                    continue
                pr = party_by_id_map.get((p_kind, p_id))
                src_parties.append(
                    SourceParty(
                        kind=p_kind,
                        party_id=p_id,
                        name=pr.name if pr else p_id,
                        orgnr=pr.orgnr if pr else None,
                        account_id=anum,
                        opening=op,
                        closing=cl,
                        address_line=pr.address_line if pr else None,
                        postal_code=pr.postal_code if pr else None,
                        city=pr.city if pr else None,
                    )
                )

            year_end = (
                date(fy, 12, 31)
                if fy < max_year or last_tx_date is None
                else max(last_tx_date, date(fy, 1, 1))
            )
            balances = SaftBalances(
                audit_file_version=f"regnskap-dump-{manifest.format_version}",
                software=manifest.source_program_name,
                software_id=manifest.source_program_name,
                orgnr=eff_orgnr,
                company_name=eff_name,
                start=date(fy, 1, 1),
                end=year_end,
                bank_accounts=tuple(bank_nums),
                accounts=src_accounts,
                parties=tuple(src_parties),
                register=tuple(party_records),
                tax_codes=dict(tax_codes_seen) if tax_codes_seen else None,
                analysis=tuple(analysis_records.values()),
            )
            results.append(SaftEntries(balances=balances, transactions=tuple(source_txs)))

        return results


# ---------------------------------------------------------------------------
# Review & post-commit artifact restoration (voucher attachments + products + archive)
# ---------------------------------------------------------------------------


def _collect_voucher_attachment_targets(
    archive: zipfile.ZipFile,
    members: dict[str, zipfile.ZipInfo],
    manifest: DumpManifest,
) -> tuple[dict[str, list[tuple[str, str]]], dict[str, str], set[str]]:
    """Map ``source_document_id`` -> ``[(arc_path, display_name)]`` and explanations."""
    vouchers_raw = _read_json_member(archive, members, "data/bilag.json")
    invoices_raw = _read_json_member(archive, members, "data/fakturaer.json") or []
    if not isinstance(vouchers_raw, list):
        return {}, {}, set()

    invoice_pdf_by_vkey: dict[str, str] = {}
    if isinstance(invoices_raw, list):
        for inv in invoices_raw:
            if not isinstance(inv, dict):
                continue
            vk = str(inv.get("voucher_key") or "").strip()
            pdf_p = _norm_member(str(inv.get("pdf_path") or ""))
            if vk and pdf_p and pdf_p in members and vk not in invoice_pdf_by_vkey:
                invoice_pdf_by_vkey[vk] = pdf_p

    sorted_v = _sorted_vouchers(vouchers_raw)
    by_year: dict[int, list[dict[str, Any]]] = {}
    for v in sorted_v:
        v_date = parse_date(str(v.get("posting_date") or v.get("voucher_date") or ""))
        if v_date is None:
            continue
        j_code = str(v.get("journal_code") or "DIV").strip().upper()
        if j_code == "IB":
            continue
        raw_fy = _safe_int(v.get("fiscal_year"), 0)
        fy = raw_fy if 1900 <= raw_fy <= 2100 else v_date.year
        by_year.setdefault(fy, []).append(v)

    attachments_by_doc_id: dict[str, list[tuple[str, str]]] = {}
    explanations_by_doc_id: dict[str, str] = {}
    attached_arc_paths: set[str] = set()

    for fy, year_vouchers in sorted(by_year.items()):
        used_tx_ids: set[str] = set()
        for seq, v in enumerate(year_vouchers, start=1):
            vkey = str(v.get("voucher_key") or f"{fy}-{seq}")
            tx_id = _short_tx_id(vkey, fy, seq, used_tx_ids)
            doc_id = _expected_source_document_id(manifest.source_program_name, tx_id, fy)

            expl = str(v.get("explanation") or "").strip()
            if expl:
                explanations_by_doc_id[doc_id] = expl

            targets: list[tuple[str, str]] = []
            for att in v.get("attachments") or []:
                if not isinstance(att, dict):
                    continue
                arc = _norm_member(str(att.get("archive_path") or ""))
                if arc and arc in members:
                    fname = str(att.get("filename") or PurePosixPath(arc).name)
                    targets.append((arc, fname))
                    attached_arc_paths.add(arc)

            if not targets and vkey in invoice_pdf_by_vkey:
                inv_pdf = invoice_pdf_by_vkey[vkey]
                targets.append((inv_pdf, PurePosixPath(inv_pdf).name))

            if targets:
                attachments_by_doc_id[doc_id] = targets

    return attachments_by_doc_id, explanations_by_doc_id, attached_arc_paths


def _should_skip_archive_member(path: str, attached_bilag_paths: set[str]) -> bool:
    if path == "manifest.json" or path.startswith("data/"):
        return True
    return path in attached_bilag_paths


def review_dump_archive(working: WorkingStore, key: str, file_name: str) -> dict[str, Any] | None:
    """Build the archive review dict if ``key`` is a ``regnskap-dump`` ZIP, else return None."""
    with working.open_seekable(key) as raw:
        try:
            with zipfile.ZipFile(raw) as archive:
                manifest = inspect_regnskap_dump_zip(archive)
                if manifest is None:
                    return None
                members = _index_members(archive)
                att_map, _, attached_paths = _collect_voucher_attachment_targets(
                    archive, members, manifest
                )
                voucher_att_count = sum(len(items) for items in att_map.values())
                all_entries = export_archive.entries(archive)
                remaining = [
                    entry
                    for entry in all_entries
                    if not _should_skip_archive_member(entry.path, attached_paths)
                ]
                base = export_archive.review(file_name, remaining)
                base["dump_source"] = manifest.source_program
                base["voucher_attachments"] = voucher_att_count
                base["attached"] = None
                base["already_attached"] = None
                base["products_count"] = manifest.product_count
                base["products_added"] = None
                return base
        except zipfile.BadZipFile as error:
            raise InvalidSaftFileError(
                f"kopien av «{file_name}» hos Myntos kan ikke leses. Last den opp på nytt"
            ) from error


async def restore_dump_artifacts(
    sessions: async_sessionmaker[AsyncSession],
    storage: DocumentStorage,
    working: WorkingStore,
    *,
    key: str,
    file_name: str,
    company_id: int,
    import_pk: int,
    software: str | None,
    user_id: int | None,
    progress: Progress,
) -> dict[str, Any] | None:
    """Restore bilag attachments onto posted vouchers, products, and remaining documents.

    Returns ``None`` if ``key`` is not a ``regnskap-dump`` archive so the caller
    falls back to standard :func:`myntos.saft.archive.keep`.
    """
    source: BinaryIO = await asyncio.to_thread(working.open_seekable, key)
    try:
        try:
            archive = await asyncio.to_thread(zipfile.ZipFile, source)
        except zipfile.BadZipFile as error:
            raise InvalidSaftFileError(
                f"kopien av «{file_name}» hos Myntos kan ikke leses. Last den opp på nytt"
            ) from error

        manifest = await asyncio.to_thread(inspect_regnskap_dump_zip, archive)
        if manifest is None:
            return None

        members = await asyncio.to_thread(_index_members, archive)
        att_map, expl_map, attached_paths = await asyncio.to_thread(
            _collect_voucher_attachment_targets, archive, members, manifest
        )
        products_raw = await asyncio.to_thread(
            _read_json_member, archive, members, "data/produkter.json"
        )
        all_entries = await asyncio.to_thread(export_archive.entries, archive)
        remaining_entries = [
            entry
            for entry in all_entries
            if not _should_skip_archive_member(entry.path, attached_paths)
        ]

        result = export_archive.review(file_name, remaining_entries)
        result["dump_source"] = manifest.source_program
        total_voucher_atts = sum(len(v) for v in att_map.values())
        result["voucher_attachments"] = total_voucher_atts
        result["products_count"] = manifest.product_count

        to_keep = [entry for entry in remaining_entries if entry.skip is None]
        total_work = total_voucher_atts + len(to_keep)
        done_work = 0
        attached_count = 0
        already_attached = 0
        products_added = 0

        # Step 1: Attach bilag PDFs/images directly to imported vouchers + explanations + products
        async with sessions() as db:
            company = await db.scalar(select(Company).where(Company.id == company_id))
            if company is None:
                raise InvalidSaftFileError("finner ikke selskapet innlesingen gjelder")

            tx_rows = list(
                await db.scalars(
                    select(Transaction)
                    .join(Journal, Journal.id == Transaction.journal_id)
                    .where(
                        Journal.company_id == company_id,
                        Journal.journal_id == IMPORT_JOURNAL_ID,
                        Transaction.source_document_id.is_not(None),
                    )
                )
            )
            txs_by_doc_id: dict[str, list[Transaction]] = {}
            for tx in tx_rows:
                if tx.source_document_id:
                    txs_by_doc_id.setdefault(tx.source_document_id, []).append(tx)

            existing_att_shas: dict[int, set[str]] = {}
            if tx_rows:
                tx_pks = [tx.id for tx in tx_rows]
                for tx_pk, sha in (
                    await db.execute(
                        select(Attachment.transaction_pk, Attachment.sha256).where(
                            Attachment.company_id == company_id,
                            Attachment.transaction_pk.in_(tx_pks),
                        )
                    )
                ).tuples():
                    existing_att_shas.setdefault(tx_pk, set()).add(sha)

                existing_expl_pks = set(
                    await db.scalars(
                        select(VoucherExplanation.transaction_pk).where(
                            VoucherExplanation.company_id == company_id,
                            VoucherExplanation.transaction_pk.in_(tx_pks),
                        )
                    )
                )
            else:
                existing_expl_pks = set()

            # Restore § 5-12 explanations
            for doc_id, expl_text in expl_map.items():
                for tx in txs_by_doc_id.get(doc_id, []):
                    if tx.id not in existing_expl_pks:
                        db.add(
                            VoucherExplanation(
                                company_id=company_id,
                                transaction_pk=tx.id,
                                text=expl_text[:2000],
                                created_by_user_id=user_id,
                            )
                        )
                        existing_expl_pks.add(tx.id)

            # Attach every PDF/image directly onto its matching imported voucher(s)
            for doc_id, targets in att_map.items():
                matched_txs = txs_by_doc_id.get(doc_id, [])
                for arc_path, disp_name in targets:
                    if done_work % _BATCH == 0:
                        await db.commit()
                        await progress(done_work, max(total_work, 1))
                    done_work += 1
                    if not matched_txs:
                        continue
                    info = members.get(arc_path)
                    if (
                        info is None
                        or info.flag_bits & 0x1
                        or info.file_size > MAX_ATTACHMENT_BYTES
                    ):
                        continue
                    try:
                        with archive.open(info) as member:
                            content = await asyncio.to_thread(member.read, MAX_ATTACHMENT_BYTES + 1)
                    except (
                        zipfile.BadZipFile,
                        EOFError,
                        zlib.error,
                        RuntimeError,
                        NotImplementedError,
                    ):
                        continue
                    if not content or len(content) > MAX_ATTACHMENT_BYTES:
                        continue
                    digest = hashlib.sha256(content).hexdigest()
                    for tx in matched_txs:
                        tx_shas = existing_att_shas.setdefault(tx.id, set())
                        if digest in tx_shas:
                            already_attached += 1
                            continue
                        try:
                            await bilag_service.attach_document(
                                db,
                                storage,
                                company=company,
                                transaction=tx,
                                content=content,
                                filename=disp_name,
                                uploaded_by_user_id=user_id,
                            )
                        except (UnsupportedDocumentError, DocumentTooLargeError):
                            continue
                        except StorageError:
                            await db.commit()
                            raise
                        tx_shas.add(digest)
                        attached_count += 1
                    del content

            # Restore products idempotently
            if isinstance(products_raw, list):
                existing_pnums = set(
                    await db.scalars(
                        select(Product.product_number).where(Product.company_id == company_id)
                    )
                )
                for pr in products_raw:
                    if not isinstance(pr, dict):
                        continue
                    pnum = str(pr.get("code") or "").strip()[:64]
                    pname = str(pr.get("name") or "").strip()[:255]
                    if not pnum or not pname or pnum in existing_pnums:
                        continue
                    unit_price = max(ZERO, _parse_dec(pr.get("unit_price")))
                    cost_raw = _parse_opt_dec(pr.get("cost_price"))
                    cost_price = (
                        max(ZERO, cost_raw.quantize(Decimal("0.01")))
                        if cost_raw is not None
                        else None
                    )
                    db.add(
                        Product(
                            company_id=company_id,
                            product_number=pnum,
                            name=pname,
                            description=str(pr.get("description") or "").strip() or None,
                            unit=str(pr.get("unit") or "stk").strip()[:16] or "stk",
                            unit_price=unit_price,
                            cost_price=cost_price,
                            tax_code=(
                                "0"
                                if company.is_private
                                else (str(pr.get("vat_code") or "3").strip()[:16] or "3")
                            ),
                            sales_account_number=(
                                str(pr.get("sales_account") or "3000").strip()[:32] or "3000"
                            ),
                            active=bool(pr.get("is_active", True)),
                        )
                    )
                    existing_pnums.add(pnum)
                    products_added += 1

            await db.commit()

        # Step 2: Archive remaining documents (invoices, reports, bank, payslips, filings)
        kept = 0
        already = 0
        kept_bytes = 0
        broken: list[export_archive.Entry] = []
        async with sessions() as db:
            there = {
                (path, digest)
                for path, digest in (
                    await db.execute(
                        select(ImportedDocument.path, ImportedDocument.sha256).where(
                            ImportedDocument.company_id == company_id
                        )
                    )
                ).tuples()
            }
            for entry in to_keep:
                if done_work % _BATCH == 0:
                    await db.commit()
                    await progress(done_work, max(total_work, 1))
                done_work += 1
                try:
                    content = await asyncio.to_thread(
                        export_archive._read_member, archive, entry.info
                    )
                except export_archive._BrokenMemberError:
                    broken.append(
                        export_archive.Entry(
                            info=entry.info, path=entry.path, skip=export_archive.Skip.BROKEN
                        )
                    )
                    continue
                kept_bytes += len(content)
                if kept_bytes > export_archive.MAX_EXPORT_BYTES:
                    await db.commit()
                    raise InvalidSaftFileError(
                        "eksportfilen pakker ut mer enn 8 GB dokumenter og ble stoppet av "
                        "sikkerhetshensyn"
                    )
                digest = hashlib.sha256(content).hexdigest()
                if (entry.path, digest) in there:
                    already += 1
                    continue
                ctype = export_archive.content_type_of(content)
                fname = bilag_service.sanitise_filename(entry.path, content_type=ctype)
                try:
                    stored_key = await storage.save(
                        content=content, filename=fname, content_type=ctype
                    )
                except StorageError:
                    await db.commit()
                    raise
                db.add(
                    ImportedDocument(
                        company_id=company_id,
                        import_id=import_pk,
                        software=software or manifest.source_program_name,
                        export_name=file_name[:255],
                        path=entry.path,
                        filename=fname,
                        content_type=ctype,
                        byte_size=len(content),
                        sha256=digest,
                        storage_key=stored_key,
                        kept_by_user_id=user_id,
                    )
                )
                there.add((entry.path, digest))
                kept += 1
                del content
            await db.commit()

        await progress(max(total_work, 1), max(total_work, 1))
    finally:
        await asyncio.to_thread(source.close)

    if broken:
        listed = result["skipped"]
        room = max(0, export_archive._LISTED - len(listed))
        listed.extend(
            {"path": entry.path, "reason": export_archive.Skip.BROKEN.value}
            for entry in broken[:room]
        )
        result["skipped_count"] += len(broken)
        result["documents"] -= len(broken)
        result["bytes"] -= sum(entry.info.file_size for entry in broken)
    result["kept"] = kept
    result["already_kept"] = already
    result["attached"] = attached_count
    result["already_attached"] = already_attached
    result["products_added"] = products_added
    return result
