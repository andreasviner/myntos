"""Shared parsing, validation, pricing, and period-check helpers for spreadsheet imports."""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura.models import DEFAULT_UNIT_CODE
from myntos.domain.faktura.totals import line_net
from myntos.domain.ledger import period_locks, posting
from myntos.domain.ledger.models import Company, FinancialYear
from myntos.domain.ledger.posting import ORE, ZERO, quantize_money
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.skatt_ekstra.errors import InvalidMigrationDataError
from myntos.domain.skatt_ekstra.regneark_import.constants import (
    _CASH_METHOD_TOKENS,
    _CLEAN_KEY_RE,
    _COUNTRY_NAME_TO_ISO,
    _PRICE_QUANT,
    _RATE_QUANT,
    _SPACE_COLLAPSE_RE,
    _UNIT_ALIASES,
    _XML_ILLEGAL_CTRL_RE,
    MAX_SPREADSHEET_BYTES,
)
from myntos.saft import codes as saft_codes
from myntos.saft.formats.common import parse_amount


def _normalize_row(row: dict[str, str]) -> dict[str, str]:
    """Keep original normalized keys plus punctuation-stripped aliases (e.g. ``belop_inkl_mva``)."""
    out = dict(row)
    for key, val in row.items():
        cleaned = re.sub(r"_+", "_", _CLEAN_KEY_RE.sub("", key)).strip("_")
        if cleaned and (cleaned not in out or not out[cleaned]):
            out[cleaned] = val
    return out


def _pick(row: dict[str, str], *keys: str) -> str:
    for key in keys:
        val = row.get(key)
        if val:
            cleaned = _XML_ILLEGAL_CTRL_RE.sub("", val).strip()
            if cleaned:
                return cleaned
    return ""


def _fold_text(text: str) -> str:
    folded = text.strip().lower()
    folded = folded.replace("æ", "ae").replace("ø", "o").replace("å", "a")
    return _SPACE_COLLAPSE_RE.sub(" ", folded)


def _name_key(name: str) -> str:
    return _SPACE_COLLAPSE_RE.sub(" ", name.strip().lower())


def _parse_checked_decimal(
    raw: str, *, max_decimals: int, allow_zero: bool = False
) -> Decimal | None:
    parsed = parse_amount(raw)
    if parsed is None or not parsed.is_finite():
        return None
    if allow_zero:
        if parsed < ZERO:
            return None
    elif parsed <= ZERO:
        return None
    exponent = parsed.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -max_decimals:
        return None
    return parsed


def _parse_discount_rate(raw: str, *, header_is_fraction: bool = False) -> Decimal | None:
    cleaned = raw.strip()
    if not cleaned:
        return ZERO
    has_pct = "%" in cleaned
    numeric_text = cleaned.replace("%", "").strip()
    parsed = parse_amount(numeric_text)
    if parsed is None or parsed < ZERO:
        return None
    if header_is_fraction and not has_pct and parsed <= Decimal("1"):
        rate = parsed
    else:
        if parsed > Decimal("100"):
            return None
        rate = parsed / Decimal("100")
    if rate > Decimal("1"):
        return None
    return rate.quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)


def _parse_unit_code(raw: str) -> str:
    if not raw.strip():
        return DEFAULT_UNIT_CODE
    return _UNIT_ALIASES.get(raw.strip().lower(), DEFAULT_UNIT_CODE)


def _parse_payment_method(raw: str) -> PaymentMethod:
    if raw.strip().lower() in _CASH_METHOD_TOKENS:
        return PaymentMethod.KONTANT
    return PaymentMethod.BANK


def _parse_country_code(raw: str) -> tuple[str | None, str | None]:
    """Validate and normalize a country cell to an ISO 3166-1 alpha-2 code.

    Refuses unrecognized non-empty values instead of slicing the first two letters
    (which would turn ``Danmark`` into invalid ``DA`` or ``Sverige`` into ``SV``,
    breaking Skatteetaten's SAF-T ``ISOCountryCode`` check).
    """
    cleaned = raw.strip()
    if not cleaned:
        return "NO", None
    upper = cleaned.upper()
    if len(upper) == 2 and upper in saft_codes.ISO_COUNTRY_CODES:
        return upper, None
    folded = _fold_text(cleaned)
    mapped = _COUNTRY_NAME_TO_ISO.get(folded)
    if mapped is not None:
        return mapped, None
    return (
        None,
        f"ugyldig landkode {cleaned!r} (bruk to-bokstavs ISO-kode som NO, SE, DK, GB eller US)",
    )


def _derive_unit_price_from_gross(
    *,
    gross_total: Decimal,
    quantity: Decimal,
    discount_rate: Decimal,
    vat_rate: Decimal,
) -> Decimal:
    """Derive exact net ``unit_price`` (up to 4 decimals) from a line's gross amount incl. VAT.

    Chooses the whole-øre net total minimizing ``|(net + round(net * vat_rate)) - gross_total|``
    so ``net + vat == gross_total`` to the exact øre whenever mathematically possible.
    """
    gross = quantize_money(gross_total)
    if gross == ZERO or discount_rate >= Decimal("1"):
        return ZERO
    if vat_rate == ZERO:
        target_net = gross
    else:
        base_net, _ = posting.split_gross(gross, vat_rate)
        candidates = [c for c in (base_net, base_net - ORE, base_net + ORE) if c >= ZERO]
        target_net = min(
            candidates,
            key=lambda cand: (
                abs((cand + quantize_money(cand * vat_rate)) - gross),
                abs(cand - base_net),
            ),
        )
    denom = quantity * (Decimal("1") - discount_rate)
    if denom <= ZERO:
        return ZERO
    unit_price = (target_net / denom).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
    computed_net = line_net(quantity=quantity, unit_price=unit_price, discount_rate=discount_rate)
    if computed_net != target_net:
        step = _PRICE_QUANT
        for delta in (-step, step, -step * 2, step * 2):
            cand_price = unit_price + delta
            if cand_price >= ZERO and (
                line_net(quantity=quantity, unit_price=cand_price, discount_rate=discount_rate)
                == target_net
            ):
                return cand_price
    return unit_price


async def _check_date_postable_readonly(db: AsyncSession, company: Company, on: date) -> str | None:
    """Read-only check mirroring ``ensure_financial_year`` for accurate ``dry_run`` previews."""
    wound_up = company.wound_up_on
    if wound_up is not None and (on.year > wound_up.year or on > wound_up):
        return (
            f"selskapet er oppløst, og regnskapet sluttet {wound_up:%d.%m.%Y}; "
            "det går ikke an å føre etter det"
        )
    existing = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == on.year,
        )
    )
    if existing is not None:
        if existing.closed_at is not None:
            return f"regnskapsåret {on.year} er avsluttet"
    else:
        earliest = await db.scalar(
            select(func.min(FinancialYear.year)).where(FinancialYear.company_id == company.id)
        )
        if earliest is not None and on.year < int(earliest):
            return (
                f"selskapets første regnskapsår i Myntos er {int(earliest)}; "
                f"det går ikke an å føre på {on.year}"
            )
    if await period_locks.is_period_locked(db, company=company, year=on.year, month=on.month):
        return (
            f"perioden {on.year:04d}-{on.month:02d} er låst. Lås den opp under Periodelås "
            "før du bokfører i denne måneden"
        )
    return None


def _validate_raw_spreadsheet(raw_bytes: bytes) -> None:
    if not raw_bytes or not raw_bytes.strip():
        raise InvalidMigrationDataError("Filen er tom")
    if len(raw_bytes) > MAX_SPREADSHEET_BYTES:
        raise InvalidMigrationDataError("Filen er større enn 5 MB")
