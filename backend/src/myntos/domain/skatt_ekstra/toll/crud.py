"""Registering, listing and correcting customs declarations before they are booked."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import extract, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.ledger.models import Company
from myntos.domain.skatt_ekstra._common import has_nul_byte, is_valid_pg_int32
from myntos.domain.skatt_ekstra.errors import (
    CustomsDeclarationNotFoundError,
    CustomsDeclarationStateError,
    DuplicateCustomsDeclarationError,
    InvalidCustomsDeclarationError,
)
from myntos.domain.skatt_ekstra.models import CUSTOMS_STATUSES, CustomsDeclaration
from myntos.domain.skatt_ekstra.toll.basis import (
    ImportCosts,
    checked,
    checked_given_basis,
    resolve_basis,
    resolve_costs,
)
from myntos.domain.skatt_ekstra.toll.types import (
    UNBOOKED_CUSTOMS_STATUSES,
    _validate_currency,
    compute_customs_vat,
    validate_customs_code,
)


async def list_declarations(
    db: AsyncSession,
    *,
    company: Company,
    year: int | None = None,
    status: str | None = None,
) -> list[CustomsDeclaration]:
    """List customs declarations strictly scoped to ``company``."""
    query = select(CustomsDeclaration).where(CustomsDeclaration.company_id == company.id)
    if year is not None:
        query = query.where(extract("year", CustomsDeclaration.declaration_date) == year)
    if status is not None and status.strip():
        cleaned_status = status.strip()
        if cleaned_status not in CUSTOMS_STATUSES:
            raise InvalidCustomsDeclarationError(f"ugyldig statusfilter: {status!r}")
        query = query.where(CustomsDeclaration.status == cleaned_status)
    rows = await db.scalars(
        query.order_by(CustomsDeclaration.declaration_date.desc(), CustomsDeclaration.id.desc())
    )
    return list(rows)


async def get_declaration(
    db: AsyncSession, *, company: Company, declaration_id: int, for_update: bool = False
) -> CustomsDeclaration:
    """Fetch one customs declaration belonging to ``company``, or 404.

    ``for_update`` makes a second request about the same declaration wait, so that two
    presses at once never book or reverse it twice.
    """
    if not is_valid_pg_int32(declaration_id):
        raise CustomsDeclarationNotFoundError("finner ikke tolldeklarasjonen")
    query = select(CustomsDeclaration).where(
        CustomsDeclaration.id == declaration_id,
        CustomsDeclaration.company_id == company.id,
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    row = await db.scalar(query)
    if row is None:
        raise CustomsDeclarationNotFoundError("finner ikke tolldeklarasjonen")
    return row


async def create_declaration(
    db: AsyncSession,
    *,
    company: Company,
    declaration_number: str,
    declaration_date: date,
    supplier_name: str,
    currency: str = "NOK",
    customs_value_nok: Decimal,
    mva_code: str,
    freight_duty_nok: Decimal | None = None,
    import_charges_nok: Decimal | None = None,
    freight_nok: Decimal | None = None,
    vat_basis_nok: Decimal | None = None,
    created_by_user_id: int | None = None,
) -> CustomsDeclaration:
    """Register a customs declaration before booking its import VAT voucher.

    ``import_charges_nok`` (duty and other import charges) is added to the VAT
    basis and ``freight_nok`` is not. ``freight_duty_nok`` alone is one mixed
    amount: the declaration is registered, but its basis stays unknown until
    :func:`set_vat_basis` says how much of it is duty. ``vat_basis_nok`` is a
    complete basis that nothing is added to.
    """
    if any(has_nul_byte(v) for v in (declaration_number, supplier_name, currency, mva_code)):
        raise InvalidCustomsDeclarationError("feltet inneholder ugyldige tegn")
    cleaned_number = declaration_number.strip()
    if not cleaned_number:
        raise InvalidCustomsDeclarationError("deklarasjonsnummer kan ikke være tomt")
    cleaned_supplier = supplier_name.strip()
    if not cleaned_supplier:
        raise InvalidCustomsDeclarationError("leverandørnavn kan ikke være tomt")
    checked_currency = _validate_currency(currency)
    checked_code = validate_customs_code(mva_code)
    checked_value = checked(customs_value_nok, "tollverdi", allow_zero=False)
    costs = resolve_costs(
        freight_duty_nok=freight_duty_nok,
        import_charges_nok=import_charges_nok,
        freight_nok=freight_nok,
    )
    given_basis = None if vat_basis_nok is None else checked_given_basis(vat_basis_nok)
    basis = resolve_basis(checked_value, costs, given_basis)
    row = CustomsDeclaration(
        company_id=company.id,
        declaration_number=cleaned_number[:64],
        declaration_date=declaration_date,
        supplier_name=cleaned_supplier[:255],
        currency=checked_currency,
        customs_value_nok=checked_value,
        mva_code=checked_code,
        vat_amount_nok=compute_customs_vat(checked_value if basis is None else basis, checked_code),
        freight_duty_nok=costs.total,
        import_charges_nok=costs.charges,
        vat_basis_nok=basis,
        vat_basis_given=given_basis is not None,
        status="registrert",
        transaction_pk=None,
        created_by_user_id=created_by_user_id,
        created_at=utc_now(),
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError as error:
        raise DuplicateCustomsDeclarationError(
            f"tolldeklarasjon {cleaned_number!r} er allerede registrert for dette selskapet"
        ) from error
    return row


async def set_vat_basis(
    db: AsyncSession,
    *,
    company: Company,
    declaration_id: int,
    import_charges_nok: Decimal | None = None,
    vat_basis_nok: Decimal | None = None,
    mva_code: str | None = None,
) -> CustomsDeclaration:
    """Correct what the import VAT of a declaration that is not booked is calculated from.

    ``import_charges_nok`` splits a mixed amount: the rest of it is freight, and
    the total stays. On a declaration that is already split, freight stays and the
    total follows. ``vat_basis_nok`` replaces the calculation with a complete
    basis, and leaving it out goes back to value plus charges when
    ``import_charges_nok`` is given. A booked voucher is history and is refused until
    it is reversed.
    """
    decl = await get_declaration(
        db, company=company, declaration_id=declaration_id, for_update=True
    )
    if decl.status not in UNBOOKED_CUSTOMS_STATUSES:
        raise CustomsDeclarationStateError(
            f"tolldeklarasjon {decl.declaration_number} er bokført, så mva-grunnlaget kan ikke "
            "endres. Reverser bilaget først"
        )
    if has_nul_byte(mva_code):
        raise InvalidCustomsDeclarationError("feltet inneholder ugyldige tegn")
    if import_charges_nok is None and vat_basis_nok is None and mva_code is None:
        raise InvalidCustomsDeclarationError(
            "oppgi toll og andre avgifter, mva-grunnlag eller mva-kode"
        )
    checked_code = decl.mva_code if mva_code is None else validate_customs_code(mva_code)

    costs = ImportCosts(total=decl.freight_duty_nok, charges=decl.import_charges_nok)
    if import_charges_nok is not None:
        charges = checked(import_charges_nok, "toll og andre avgifter", allow_zero=True)
        if costs.charges is None:
            if charges > costs.total:
                raise InvalidCustomsDeclarationError(
                    "toll og andre avgifter kan ikke være mer enn frakt og toll til sammen"
                )
            costs = ImportCosts(total=costs.total, charges=charges)
        else:
            new_total = checked(
                costs.total - costs.charges + charges, "frakt og toll", allow_zero=True
            )
            costs = ImportCosts(total=new_total, charges=charges)

    if vat_basis_nok is not None:
        given_basis: Decimal | None = checked_given_basis(vat_basis_nok)
    elif import_charges_nok is None and decl.vat_basis_given:
        given_basis = decl.vat_basis_nok
    else:
        given_basis = None
    basis = resolve_basis(decl.customs_value_nok, costs, given_basis)

    decl.mva_code = checked_code
    decl.freight_duty_nok = costs.total
    decl.import_charges_nok = costs.charges
    decl.vat_basis_nok = basis
    decl.vat_basis_given = given_basis is not None
    decl.vat_amount_nok = compute_customs_vat(
        decl.customs_value_nok if basis is None else basis, checked_code
    )
    await db.flush()
    return decl
