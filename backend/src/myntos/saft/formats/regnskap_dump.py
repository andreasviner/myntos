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
from typing import Any, Literal

from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import ZERO, clean_orgnr, parse_amount, parse_date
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
            "filen er en Myntos-dump, ikke en Kronel-dump. "
            "Bruk «Automatisk gjenkjenning» eller velg «Myntos regnskapsdump (ZIP)» "
            "under Eksportformat i stedet"
        )
    raise InvalidSaftFileError(
        "filen er en Kronel-dump, ikke en Myntos-dump. "
        "Bruk «Automatisk gjenkjenning» eller velg «Kronel regnskapsdump (ZIP)» "
        "under Eksportformat i stedet"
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
            # Profit & loss accounts (classes 3-8) open at zero each financial year;
            # balance-sheet accounts (classes 1-2) carry forward so importing from a
            # later ``fra_aar`` starts with accurate opening balances.
            for anum in list(running_acc_balance):
                if anum[:1] not in ("1", "2"):
                    running_acc_balance[anum] = ZERO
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
                voucher_acc_deltas: dict[str, Decimal] = {}
                voucher_party_deltas: dict[tuple[PartyKind, str, str], Decimal] = {}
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

                    voucher_acc_deltas[anum] = voucher_acc_deltas.get(anum, ZERO) + amt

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
                        voucher_party_deltas[(p_kind, p_id, anum)] = (
                            voucher_party_deltas.get((p_kind, p_id, anum), ZERO) + amt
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
                    for anum_key, delta in voucher_acc_deltas.items():
                        running_acc_balance[anum_key] = (
                            running_acc_balance.get(anum_key, ZERO) + delta
                        )
                    for party_key, delta in voucher_party_deltas.items():
                        running_party_balance[party_key] = (
                            running_party_balance.get(party_key, ZERO) + delta
                        )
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
