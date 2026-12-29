"""Shared manifest, ZIP-member, and scalar parsing helpers for ``regnskap-dump`` v1.0 ZIPs."""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
import zipfile
import zlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import ORE, ZERO, clean_orgnr, parse_amount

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

_SAFE_ID = re.compile(r"[^A-Za-z0-9._-]+")
_ASCII_SIGNED_INT_RE = re.compile(r"^[+-]?[0-9]{1,10}$")
_MAX_EXCHANGE_RATE = Decimal("10000000000")
_FX_QUANT = Decimal("0.00000001")
_BATCH = 20
_MIN_FISCAL_YEAR = 1900
_MAX_FISCAL_YEAR = 2100
_MAX_YEAR_SPAN = 100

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
    if any(not ch.isprintable() for ch in path):
        return None
    cleaned = path.replace("\\", "/").lstrip("/")
    parts = [part for part in cleaned.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    return "/".join(parts)


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Unsupported JSON constant: {token}")


def _index_members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    indexed: dict[str, zipfile.ZipInfo] = {}
    for info in archive.infolist():
        if info.is_dir():
            continue
        norm = _norm_member(info.filename)
        if norm is not None:
            indexed[norm] = info
    return indexed


def _contains_nul(value: Any) -> bool:
    """Iteratively detect any NUL byte (``\\x00``) inside parsed JSON keys or strings."""
    stack: list[Any] = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if "\x00" in item:
                return True
        elif isinstance(item, dict):
            for key, val in item.items():
                if isinstance(key, str) and "\x00" in key:
                    return True
                stack.append(val)
        elif isinstance(item, list):
            stack.extend(item)
    return False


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
    if len(raw) > max_bytes or b"\x00" in raw:
        return None
    try:
        parsed = json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
        return None
    if _contains_nul(parsed):
        return None
    return parsed


def _safe_int(raw: Any, default: int = 0) -> int:
    if raw is None or isinstance(raw, bool):
        return default
    if isinstance(raw, float) and not math.isfinite(raw):
        return default
    if isinstance(raw, str) and not _ASCII_SIGNED_INT_RE.fullmatch(raw.strip()):
        return default
    try:
        return int(raw)
    except (ValueError, TypeError, OverflowError):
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
    years_set: set[int] = set()
    for y in raw_years:
        if isinstance(y, int) and not isinstance(y, bool):
            parsed_y = y
        elif isinstance(y, str) and y.isascii() and y.isdigit() and len(y) == 4:
            parsed_y = int(y)
        else:
            continue
        if _MIN_FISCAL_YEAR <= parsed_y <= _MAX_FISCAL_YEAR:
            years_set.add(parsed_y)
    years = tuple(sorted(years_set))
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


def _parse_strict_dec(raw: Any, *, default: Decimal = ZERO) -> Decimal:
    """Parse a numeric field strictly, raising ``InvalidSaftFileError`` on corrupt values."""
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        raise InvalidSaftFileError("regnskapsdumpen har ugyldig beløp i et bilag")
    parsed = parse_amount(str(raw))
    if parsed is None:
        raise InvalidSaftFileError("regnskapsdumpen har ugyldig beløp i et bilag")
    try:
        quantized = parsed.quantize(ORE)
    except InvalidOperation as error:
        raise InvalidSaftFileError("regnskapsdumpen har ugyldig beløp i et bilag") from error
    if parsed != quantized:
        raise InvalidSaftFileError("regnskapsdumpen har ugyldig beløp i et bilag")
    return quantized


def _parse_valid_year(raw: Any) -> int:
    """Validate that an explicit fiscal year falls within ``1900..2100``."""
    if isinstance(raw, bool):
        raise InvalidSaftFileError("regnskapsdumpen inneholder ugyldig regnskapsår")
    if isinstance(raw, int):
        year = raw
    elif isinstance(raw, str) and _ASCII_SIGNED_INT_RE.fullmatch(raw.strip()):
        year = int(raw.strip())
    else:
        raise InvalidSaftFileError("regnskapsdumpen inneholder ugyldig regnskapsår")
    if not (_MIN_FISCAL_YEAR <= year <= _MAX_FISCAL_YEAR):
        raise InvalidSaftFileError("regnskapsdumpen inneholder ugyldig regnskapsår")
    return year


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

    Both :func:`myntos.saft.formats.regnskap_dump.parse_regnskap_dump_zip` and
    :func:`myntos.saft.formats.regnskap_dump_restore.restore_dump_artifacts`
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
