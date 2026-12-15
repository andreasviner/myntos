"""Shared header sets, parsing helpers, and outcome dataclasses for bulk CSV migration imports."""

from __future__ import annotations

from dataclasses import dataclass

from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.ledger.models import PartyType

_PRODUCT_HEADERS = frozenset(
    {
        "produktnummer",
        "produktkode",
        "varenr",
        "varenummer",
        "artikkelnr",
        "artikkelnummer",
        "product_number",
        "product_code",
        "itemcode",
        "item_code",
        "sku",
        "produktnavn",
        "varenavn",
        "artikkelnavn",
        "itemname",
        "item_name",
        "product_service_name",
        "product_name",
        "navn",
        "name",
        "enhetspris",
        "salgspris",
        "unit_price",
        "salesunitprice",
        "sales_unit_price",
    }
)

_PARTY_HEADERS = frozenset(
    {
        "kundenr",
        "kundenummer",
        "leverandornr",
        "leverandornummer",
        "kundenavn",
        "leverandornavn",
        "contactname",
        "contact_name",
        "customer",
        "customer_name",
        "supplier",
        "supplier_name",
        "vendor",
        "vendor_name",
        "orgnr",
        "organisasjonsnummer",
        "organisasjonsnr",
        "taxnumber",
        "tax_number",
        "navn",
        "firmanavn",
        "name",
    }
)


@dataclass(frozen=True)
class CsvRowOutcome:
    row_number: int
    identifier: str
    name: str
    status: str  # "created" | "preview" | "skipped_duplicate" | "error"
    message: str
    created_id: int | None = None


@dataclass(frozen=True)
class BulkCsvImportResult:
    dry_run: bool
    total_rows: int
    valid_rows: int
    created_count: int
    skipped_count: int
    error_count: int
    rows: tuple[CsvRowOutcome, ...]


def _pick(row: dict[str, str], *keys: str) -> str:
    for key in keys:
        val = row.get(key)
        if val:
            return val
    return ""


def _parse_bool(raw: str, *, default: bool = True) -> bool:
    if not raw.strip():
        return default
    lowered = raw.strip().lower()
    if lowered in {"1", "ja", "yes", "true", "aktiv", "active", "y"}:
        return True
    if lowered in {"0", "nei", "no", "false", "inaktiv", "inactive", "n"}:
        return False
    return default


def _normalize_sales_tax_code(raw: str, *, vat_registered: bool) -> str:
    cleaned = raw.strip().replace("%", "").replace(",", ".")
    if not cleaned:
        return "3" if vat_registered else "0"
    if cleaned in SALES_TAX_OPTIONS_BY_CODE:
        return cleaned
    lowered = cleaned.lower()
    if (
        lowered
        in {
            "25",
            "25.0",
            "25.00",
            "0.25",
            "høy",
            "hoy",
            "high",
            "standard",
            "output2",
            "tax on sales",
        }
        or "25" in lowered
    ):
        return "3"
    if lowered in {"15", "15.0", "15.00", "0.15", "middels", "mat"} or "15" in lowered:
        return "31"
    if lowered in {"12", "12.0", "12.00", "0.12", "lav", "low"} or "12" in lowered:
        return "33"
    if lowered in {
        "0",
        "0.0",
        "0.00",
        "ingen",
        "ingen mva",
        "fritatt",
        "avgiftsfri",
        "zero rated",
        "zero",
        "exempt",
        "tax exempt",
        "none",
        "no vat",
    }:
        return "5" if vat_registered else "0"
    return cleaned


def _parse_party_type(raw: str, default: PartyType) -> PartyType | None:
    cleaned = raw.strip().lower()
    if not cleaned:
        return default
    if cleaned in {"kunde", "customer", "k", "c"}:
        return PartyType.KUNDE
    if cleaned in {"leverandor", "leverandør", "supplier", "vendor", "l", "s"}:
        return PartyType.LEVERANDOR
    return None


def _clean_orgnr_input(raw: str) -> str | None:
    cleaned = raw.strip().upper()
    if not cleaned:
        return None
    cleaned = cleaned.removeprefix("NO")
    cleaned = cleaned.removesuffix("MVA")
    digits = "".join(ch for ch in cleaned if ch.isdigit())
    return digits or None
