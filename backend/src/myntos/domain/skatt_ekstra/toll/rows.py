"""The last step of every file reader: check the fields and build one import row."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from myntos.domain.skatt_ekstra._common import ZERO
from myntos.domain.skatt_ekstra.toll.basis import ImportCosts, resolve_basis
from myntos.domain.skatt_ekstra.toll.types import (
    _ISO_TIMESTAMP_RE,
    _ORE,
    CUSTOMS_RATES,
    ParsedCustomsRow,
    compute_customs_vat,
)

UNKNOWN_SUPPLIER = "Ukjent utenlandsk leverandør"


def _parse_date_text(raw: str) -> date | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > 10 and _ISO_TIMESTAMP_RE.match(cleaned):
        iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
        try:
            return datetime.fromisoformat(iso_candidate).date()
        except ValueError:
            try:
                return date.fromisoformat(cleaned[:10])
            except ValueError:
                return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y%m%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def finish_row(
    *,
    row_number: int,
    declaration_number: str,
    raw_date: str,
    supplier_name: str,
    currency: str,
    customs_value: Decimal | None,
    costs: ImportCosts | None,
    given_basis: Decimal | None,
    mva_code: str,
    note: str = "",
    charges_include_vat_if_unregistered: bool = False,
) -> ParsedCustomsRow | str:
    """Return the row, or the reason it cannot be imported.

    ``customs_value`` and ``costs`` are ``None`` when the file has them but they
    cannot be read.
    """
    if not declaration_number:
        return "mangler deklarasjonsnummer"
    parsed_date = _parse_date_text(raw_date)
    if parsed_date is None:
        return f"ugyldig eller manglende dato for {declaration_number}"
    if customs_value is None or customs_value <= ZERO:
        return f"ugyldig tollverdi for {declaration_number}"
    if costs is None:
        return f"ugyldig frakt/toll-beløp for {declaration_number}"
    if mva_code not in CUSTOMS_RATES:
        return f"ugyldig mva-kode {mva_code!r} for {declaration_number}"

    cleaned_currency = currency.strip().upper()
    if len(cleaned_currency) != 3 or not cleaned_currency.isalpha():
        cleaned_currency = "NOK"
    value = customs_value.quantize(_ORE)
    basis = resolve_basis(value, costs, given_basis)
    return ParsedCustomsRow(
        row_number=row_number,
        declaration_number=declaration_number[:64],
        declaration_date=parsed_date,
        supplier_name=(supplier_name.strip() or UNKNOWN_SUPPLIER)[:255],
        currency=cleaned_currency,
        customs_value_nok=value,
        mva_code=mva_code,
        vat_amount_nok=compute_customs_vat(value if basis is None else basis, mva_code),
        freight_duty_nok=costs.total.quantize(_ORE),
        import_charges_nok=None if costs.charges is None else costs.charges.quantize(_ORE),
        vat_basis_nok=None if basis is None else basis.quantize(_ORE),
        vat_basis_given=given_basis is not None,
        note=note,
        charges_include_vat_if_unregistered=charges_include_vat_if_unregistered,
    )
