"""What import VAT is calculated from (merverdiavgiftsloven § 4-11).

The basis is the statistical value of the goods (rubrikk 46 in the customs
declaration) **plus** duty and every other charge due at import (rubrikk 47).
Freight and insurance to Norway are normally inside the value already
(vareførselsloven § 6-10), and freight inside Norway stays outside it (§ 6-11),
so a freight amount is never added here: it can only be booked as a cost.

A declaration therefore carries one total for what can be booked as a cost
(``freight_duty_nok``) and says how much of it is duty and charges. When nobody
has said, the basis is unknown, and the declaration waits for an answer instead
of being booked with VAT calculated from too little.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from myntos.core.formatting import format_kroner
from myntos.domain.skatt_ekstra._common import ZERO, check_money
from myntos.domain.skatt_ekstra.errors import InvalidCustomsDeclarationError
from myntos.domain.skatt_ekstra.models import CustomsDeclaration

VatBasisSource = Literal["beregnet", "oppgitt", "uavklart", "uten_avgifter"]


@dataclass(frozen=True)
class ImportCosts:
    """What was paid on top of the goods, and how much of it belongs in the VAT basis."""

    total: Decimal
    # Duty and other import charges. ``None``: one mixed amount, share not known.
    charges: Decimal | None


def mixed_costs(total: Decimal, charges: Decimal | None) -> ImportCosts:
    """A «frakt og toll» amount from a file, with the duty amounts found next to it, if any."""
    if total == ZERO and not charges:
        return ImportCosts(total=ZERO, charges=ZERO)
    if charges is not None and charges > total:
        # The two contradict each other, so ask instead of picking one.
        return ImportCosts(total=charges, charges=None)
    return ImportCosts(total=total, charges=charges)


def checked(value: Decimal, field_name: str, *, allow_zero: bool) -> Decimal:
    try:
        return check_money(value, field_name=field_name, allow_zero=allow_zero)
    except ValueError as error:
        raise InvalidCustomsDeclarationError(str(error)) from error


def checked_given_basis(value: Decimal) -> Decimal:
    if value == ZERO:
        raise InvalidCustomsDeclarationError(
            "er mva-grunnlaget null, er det ingen innførselsmva å føre"
        )
    return checked(value, "mva-grunnlaget", allow_zero=False)


def resolve_costs(
    *,
    freight_duty_nok: Decimal | None,
    import_charges_nok: Decimal | None,
    freight_nok: Decimal | None,
) -> ImportCosts:
    """Combine the total and its two parts; any of them may be left out.

    A total alone, above zero, is the mixed amount nobody has split.
    """
    charges = (
        None
        if import_charges_nok is None
        else checked(import_charges_nok, "toll og andre avgifter", allow_zero=True)
    )
    freight = None if freight_nok is None else checked(freight_nok, "frakt", allow_zero=True)
    if freight_duty_nok is None:
        combined_total = checked(
            (charges or ZERO) + (freight or ZERO), "frakt og toll", allow_zero=True
        )
        return ImportCosts(
            total=combined_total,
            charges=charges if charges is not None else ZERO,
        )

    total = checked(freight_duty_nok, "frakt og toll", allow_zero=True)
    if charges is None and freight is None:
        return ImportCosts(total=total, charges=ZERO if total == ZERO else None)
    if charges is None:
        charges = total - (freight or ZERO)
    if charges < ZERO or charges > total or (freight is not None and charges + freight != total):
        raise InvalidCustomsDeclarationError(
            "toll og andre avgifter og frakt må til sammen være lik frakt og toll"
        )
    return ImportCosts(total=total, charges=charges)


def resolve_basis(
    customs_value: Decimal, costs: ImportCosts, given_basis: Decimal | None
) -> Decimal | None:
    """The basis to calculate VAT from, or ``None`` while the duty share is unknown.

    ``given_basis`` is a complete basis from the source, or entered by the person
    for the exceptions in § 4-11 (art, dental products, repairs, damaged goods).
    Nothing is added to it.
    """
    if given_basis is not None:
        return given_basis
    if costs.charges is None:
        return None
    return checked(customs_value + costs.charges, "mva-grunnlaget", allow_zero=False)


def basis_source(row: CustomsDeclaration) -> VatBasisSource:
    if row.vat_basis_nok is None:
        return "uavklart"
    if row.vat_basis_given:
        return "oppgitt"
    # Booked before duty was counted: the voucher's basis is the value alone.
    return "uten_avgifter" if row.import_charges_nok is None else "beregnet"


def freight_part(row: CustomsDeclaration) -> Decimal | None:
    """The part of ``freight_duty_nok`` that is freight and stays out of the basis."""
    if row.import_charges_nok is None:
        return None
    return row.freight_duty_nok - row.import_charges_nok


def basis_explanation(row: CustomsDeclaration) -> str:
    """How the basis was made up, written on the voucher so the entry documents itself."""
    if basis_source(row) == "oppgitt":
        return "oppgitt grunnlag"
    if not row.import_charges_nok:
        return "verdi uten toll og avgifter"
    return (
        f"verdi {format_kroner(row.customs_value_nok)} + toll og avgifter "
        f"{format_kroner(row.import_charges_nok)}"
    )
