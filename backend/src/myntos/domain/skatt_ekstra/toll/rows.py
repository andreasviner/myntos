"""The last step of every file reader: check the fields and build one import row."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.skatt_ekstra._common import ZERO
from myntos.domain.skatt_ekstra.errors import InvalidCustomsDeclarationError
from myntos.domain.skatt_ekstra.toll.basis import ImportCosts, checked, resolve_basis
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
    cleaned_decl_no = strip_illegal_xml_chars(declaration_number).strip()
    if not cleaned_decl_no:
        return "mangler deklarasjonsnummer"
    parsed_date = _parse_date_text(raw_date)
    if parsed_date is None:
        return f"ugyldig eller manglende dato for {cleaned_decl_no}"
    if customs_value is None or customs_value <= ZERO:
        return f"ugyldig tollverdi for {cleaned_decl_no}"
    if costs is None:
        return f"ugyldig frakt/toll-beløp for {cleaned_decl_no}"
    if mva_code not in CUSTOMS_RATES:
        return f"ugyldig mva-kode {mva_code!r} for {cleaned_decl_no}"

    cleaned_currency = currency.strip().upper()
    if len(cleaned_currency) != 3 or not cleaned_currency.isalpha():
        cleaned_currency = "NOK"
    try:
        value = checked(customs_value, "tollverdi", allow_zero=False)
        checked_total = checked(costs.total, "frakt og toll", allow_zero=True)
        checked_charges = (
            None
            if costs.charges is None
            else checked(costs.charges, "toll og andre avgifter", allow_zero=True)
        )
        checked_costs = ImportCosts(total=checked_total, charges=checked_charges)
        checked_given = (
            None
            if given_basis is None
            else checked(given_basis, "mva-grunnlaget", allow_zero=False)
        )
        basis = resolve_basis(value, checked_costs, checked_given)
        vat_amount = compute_customs_vat(value if basis is None else basis, mva_code)
    except InvalidCustomsDeclarationError as err:
        return f"{err} ({cleaned_decl_no})"

    cleaned_supplier = strip_illegal_xml_chars(supplier_name).strip() or UNKNOWN_SUPPLIER
    return ParsedCustomsRow(
        row_number=row_number,
        declaration_number=cleaned_decl_no[:64],
        declaration_date=parsed_date,
        supplier_name=cleaned_supplier[:255],
        currency=cleaned_currency,
        customs_value_nok=value,
        mva_code=mva_code,
        vat_amount_nok=vat_amount,
        freight_duty_nok=checked_costs.total.quantize(_ORE),
        import_charges_nok=(
            None if checked_costs.charges is None else checked_costs.charges.quantize(_ORE)
        ),
        vat_basis_nok=None if basis is None else basis.quantize(_ORE),
        vat_basis_given=checked_given is not None,
        note=note,
        charges_include_vat_if_unregistered=charges_include_vat_if_unregistered,
    )
