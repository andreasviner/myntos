"""Securities register (verdipapirer) and annual tax-wealth (formuesverdi) routes.

``GET    /companies/{id}/verdipapirer``
    List every owned security (shares, funds, bonds) and aggregate cost,
    dividends received, and realized gains/losses.
``POST   /companies/{id}/verdipapirer``
    Register an owned security.
``PATCH  /companies/{id}/verdipapirer/{security_id}`` / ``DELETE``
    Update or delete an owned security.
``GET    /companies/{id}/verdipapirer/formue``
    List annual tax-wealth (formue) valuations for real estate, shares, or
    other assets whose tax value differs from book value.
``POST   /companies/{id}/verdipapirer/formue``
    Register a tax-wealth valuation for a tax year.
``PATCH  /companies/{id}/verdipapirer/formue/{valuation_id}`` / ``DELETE``
    Update or delete a tax-wealth valuation.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_write,
)
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.verdipapirer import service
from myntos.domain.verdipapirer.models import FormueValuation, OwnedSecurity

router = APIRouter(tags=["verdipapirer"])
_ZERO = Decimal("0.00")


# --- Shapes ------------------------------------------------------------------------


class SecurityCreatePayload(BaseModel):
    security_type: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=255)
    orgnr: str | None = Field(default=None, max_length=16)
    isin: str | None = Field(default=None, max_length=32)
    country_code: str = Field(default="NO", min_length=2, max_length=2)
    quantity: Decimal = Field(default=Decimal("0"))
    acquisition_cost: Decimal = Field(default=_ZERO)
    account_code: str = Field(default="1350", min_length=1, max_length=32)
    fritaksmetoden_eligible: bool = True
    acquired_on: date | None = None
    disposed_on: date | None = None
    realized_gain_loss: Decimal = Field(default=_ZERO)
    dividends_received: Decimal = Field(default=_ZERO)
    note: str | None = Field(default=None, max_length=1000)


class SecurityPatchPayload(BaseModel):
    security_type: str | None = Field(default=None, min_length=1, max_length=32)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    orgnr: str | None = Field(default=None, max_length=16)
    isin: str | None = Field(default=None, max_length=32)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    quantity: Decimal | None = None
    acquisition_cost: Decimal | None = None
    account_code: str | None = Field(default=None, min_length=1, max_length=32)
    fritaksmetoden_eligible: bool | None = None
    acquired_on: date | None = None
    disposed_on: date | None = None
    realized_gain_loss: Decimal | None = None
    dividends_received: Decimal | None = None
    note: str | None = Field(default=None, max_length=1000)


class OwnedSecurityResponse(BaseModel):
    id: int
    company_id: int
    security_type: str
    name: str
    orgnr: str | None
    isin: str | None
    country_code: str
    quantity: Decimal
    acquisition_cost: Decimal
    account_code: str
    fritaksmetoden_eligible: bool
    acquired_on: date | None
    disposed_on: date | None
    realized_gain_loss: Decimal
    dividends_received: Decimal
    note: str | None
    created_at: datetime
    updated_at: datetime


class SecuritiesListResponse(BaseModel):
    company_id: int
    securities: list[OwnedSecurityResponse]
    total_acquisition_cost: Decimal
    total_dividends_received: Decimal
    total_realized_gain_loss: Decimal


class FormueCreatePayload(BaseModel):
    tax_year: int = Field(ge=2000, le=2100)
    asset_kind: str = Field(min_length=1, max_length=32)
    security_id: int | None = None
    fixed_asset_id: int | None = None
    label: str = Field(min_length=1, max_length=255)
    kommune_nr: str | None = Field(default=None, max_length=4)
    gnr_bnr: str | None = Field(default=None, max_length=64)
    book_value: Decimal = Field(default=_ZERO)
    formue_value: Decimal
    note: str | None = Field(default=None, max_length=1000)


class FormuePatchPayload(BaseModel):
    tax_year: int | None = Field(default=None, ge=2000, le=2100)
    asset_kind: str | None = Field(default=None, min_length=1, max_length=32)
    security_id: int | None = None
    fixed_asset_id: int | None = None
    label: str | None = Field(default=None, min_length=1, max_length=255)
    kommune_nr: str | None = Field(default=None, max_length=4)
    gnr_bnr: str | None = Field(default=None, max_length=64)
    book_value: Decimal | None = None
    formue_value: Decimal | None = None
    note: str | None = Field(default=None, max_length=1000)


class FormueValuationResponse(BaseModel):
    id: int
    company_id: int
    tax_year: int
    asset_kind: str
    security_id: int | None
    fixed_asset_id: int | None
    label: str
    kommune_nr: str | None
    gnr_bnr: str | None
    book_value: Decimal
    formue_value: Decimal
    note: str | None
    created_at: datetime
    updated_at: datetime


class FormueValuationListResponse(BaseModel):
    company_id: int
    tax_year: int | None
    valuations: list[FormueValuationResponse]
    total_book_value: Decimal
    total_formue_value: Decimal


def _security_response(row: OwnedSecurity) -> OwnedSecurityResponse:
    return OwnedSecurityResponse(
        id=row.id,
        company_id=row.company_id,
        security_type=row.security_type,
        name=row.name,
        orgnr=row.orgnr,
        isin=row.isin,
        country_code=row.country_code,
        quantity=row.quantity,
        acquisition_cost=row.acquisition_cost,
        account_code=row.account_code,
        fritaksmetoden_eligible=row.fritaksmetoden_eligible,
        acquired_on=row.acquired_on,
        disposed_on=row.disposed_on,
        realized_gain_loss=row.realized_gain_loss,
        dividends_received=row.dividends_received,
        note=row.note,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _valuation_response(row: FormueValuation) -> FormueValuationResponse:
    return FormueValuationResponse(
        id=row.id,
        company_id=row.company_id,
        tax_year=row.tax_year,
        asset_kind=row.asset_kind,
        security_id=row.security_id,
        fixed_asset_id=row.fixed_asset_id,
        label=row.label,
        kommune_nr=row.kommune_nr,
        gnr_bnr=row.gnr_bnr,
        book_value=row.book_value,
        formue_value=row.formue_value,
        note=row.note,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


# --- OwnedSecurity endpoints -------------------------------------------------------


@router.get("/companies/{company_id}/verdipapirer", openapi_extra=KEY_READ)
async def list_securities(context: CurrentCompany, db: DbSession) -> SecuritiesListResponse:
    """List the company's owned securities (verdipapirer: shares, fund units, bonds).

    Returns every registered holding together with totals for historical
    acquisition cost (kostpris), dividends received, and realized gains/losses.
    For an aksjeselskap (AS), holdings with ``fritaksmetoden_eligible`` true
    automatically generate fritaksmetoden permanent differences (skatteloven
    § 2-38) in ``GET /companies/{company_id}/skattemelding``: 100 % dividend
    reversal plus the 3 % taxable share (sjablongregelen), and reversal of
    exempt realized gains or non-deductible realized losses.

    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_securities(db, company=context.company)
    return SecuritiesListResponse(
        company_id=context.company.id,
        securities=[_security_response(r) for r in rows],
        total_acquisition_cost=sum((r.acquisition_cost for r in rows), _ZERO),
        total_dividends_received=sum((r.dividends_received for r in rows), _ZERO),
        total_realized_gain_loss=sum((r.realized_gain_loss for r in rows), _ZERO),
    )


@router.post(
    "/companies/{company_id}/verdipapirer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("registrere et verdipapir"),
)
async def create_security(
    payload: SecurityCreatePayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> OwnedSecurityResponse:
    """Register an owned security (verdipapir) in the company's securities register.

    ``security_type`` is one of ``aksje_norsk``, ``aksje_utenlandsk``,
    ``aksjefond``, ``rentefond``, ``obligasjon``, or ``annet``.
    ``fritaksmetoden_eligible`` marks holdings covered by the Norwegian
    exemption method (skatteloven § 2-38, AS only). ``account_code`` is the
    NS 4102 balance-sheet account (typically ``1350`` for long-term shares or
    ``1810`` for current market-based shares).

    Refusals: 422 ``invalid_owned_security`` for invalid type, orgnr, ISIN,
    country code, negative cost/quantity/dividends, or disposal before
    acquisition. Needs ``ledger:write``; a key needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_security(
        db,
        company=context.company,
        data=service.SecurityInput(
            security_type=payload.security_type,
            name=payload.name,
            orgnr=payload.orgnr,
            isin=payload.isin,
            country_code=payload.country_code,
            quantity=payload.quantity,
            acquisition_cost=payload.acquisition_cost,
            account_code=payload.account_code,
            fritaksmetoden_eligible=payload.fritaksmetoden_eligible,
            acquired_on=payload.acquired_on,
            disposed_on=payload.disposed_on,
            realized_gain_loss=payload.realized_gain_loss,
            dividends_received=payload.dividends_received,
            note=payload.note,
        ),
        created_by_user_id=user.id,
    )
    return _security_response(row)


@router.patch(
    "/companies/{company_id}/verdipapirer/{security_id}",
    openapi_extra=key_write("oppdatere et verdipapir"),
)
async def update_security(
    security_id: int,
    payload: SecurityPatchPayload,
    context: CurrentCompany,
    db: DbSession,
) -> OwnedSecurityResponse:
    """Update an existing security in the company's securities register.

    Only fields supplied in the request body are changed; omitted fields keep
    their current values.

    Refusals: 404 ``owned_security_not_found``; 422 ``invalid_owned_security``.
    Needs ``ledger:write``; a key needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    existing = await service.get_security(db, company=context.company, security_id=security_id)
    sent = payload.model_fields_set
    merged = service.SecurityInput(
        security_type=payload.security_type
        if "security_type" in sent and payload.security_type is not None
        else existing.security_type,
        name=payload.name if "name" in sent and payload.name is not None else existing.name,
        orgnr=payload.orgnr if "orgnr" in sent else existing.orgnr,
        isin=payload.isin if "isin" in sent else existing.isin,
        country_code=payload.country_code
        if "country_code" in sent and payload.country_code is not None
        else existing.country_code,
        quantity=payload.quantity
        if "quantity" in sent and payload.quantity is not None
        else existing.quantity,
        acquisition_cost=payload.acquisition_cost
        if "acquisition_cost" in sent and payload.acquisition_cost is not None
        else existing.acquisition_cost,
        account_code=payload.account_code
        if "account_code" in sent and payload.account_code is not None
        else existing.account_code,
        fritaksmetoden_eligible=payload.fritaksmetoden_eligible
        if "fritaksmetoden_eligible" in sent and payload.fritaksmetoden_eligible is not None
        else existing.fritaksmetoden_eligible,
        acquired_on=payload.acquired_on if "acquired_on" in sent else existing.acquired_on,
        disposed_on=payload.disposed_on if "disposed_on" in sent else existing.disposed_on,
        realized_gain_loss=payload.realized_gain_loss
        if "realized_gain_loss" in sent and payload.realized_gain_loss is not None
        else existing.realized_gain_loss,
        dividends_received=payload.dividends_received
        if "dividends_received" in sent and payload.dividends_received is not None
        else existing.dividends_received,
        note=payload.note if "note" in sent else existing.note,
    )
    row = await service.update_security(
        db, company=context.company, security_id=security_id, data=merged
    )
    return _security_response(row)


@router.delete(
    "/companies/{company_id}/verdipapirer/{security_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette et verdipapir"),
)
async def delete_security(security_id: int, context: CurrentCompany, db: DbSession) -> Response:
    """Delete a security from the company's register.

    Any formue valuations that linked to it remain stored with ``security_id``
    cleared so historical tax-year wealth records are preserved.

    Refusals: 404 ``owned_security_not_found``. Needs ``ledger:write``; a key
    needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_security(db, company=context.company, security_id=security_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- FormueValuation endpoints -----------------------------------------------------


@router.get("/companies/{company_id}/verdipapirer/formue", openapi_extra=KEY_READ)
async def list_formue_valuations(
    context: CurrentCompany,
    db: DbSession,
    tax_year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> FormueValuationListResponse:
    """List registered tax-wealth (formuesverdi) valuations for real estate, shares, or other.

    In Norwegian tax returns, real estate (fast eiendom) and shares/fund units
    (aksjer og verdipapirfond) are valued for formue at their skattemessig
    formuesverdi rather than accounting book value. Values registered here for
    a ``tax_year`` are picked up automatically by ``GET /companies/{company_id}/skattemelding``
    and included in ``formueOgGjeld`` instead of leaving real estate and shares
    out of the skattemelding.

    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_formue_valuations(db, company=context.company, tax_year=tax_year)
    return FormueValuationListResponse(
        company_id=context.company.id,
        tax_year=tax_year,
        valuations=[_valuation_response(r) for r in rows],
        total_book_value=sum((r.book_value for r in rows), _ZERO),
        total_formue_value=sum((r.formue_value for r in rows), _ZERO),
    )


@router.post(
    "/companies/{company_id}/verdipapirer/formue",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("registrere en skattemessig formuesverdi"),
)
async def create_formue_valuation(
    payload: FormueCreatePayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FormueValuationResponse:
    """Register a tax-wealth valuation (skattemessig formuesverdi) for a tax year.

    ``asset_kind`` is ``eiendom`` (real estate, with optional ``kommune_nr``
    and ``gnr_bnr``), ``verdipapir`` (shares/funds, optionally linked to
    ``security_id``), or ``annet``. ``formue_value`` is the skattemessig
    formuesverdi before verdsettingsrabatt, kept distinct from ``book_value``.

    Refusals: 404 ``owned_security_not_found`` or ``fixed_asset_not_found`` if
    a linked id does not belong to this company; 422
    ``invalid_formue_valuation``. Needs ``ledger:write``; a key needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_formue_valuation(
        db,
        company=context.company,
        data=service.FormueValuationInput(
            tax_year=payload.tax_year,
            asset_kind=payload.asset_kind,
            label=payload.label,
            formue_value=payload.formue_value,
            book_value=payload.book_value,
            security_id=payload.security_id,
            fixed_asset_id=payload.fixed_asset_id,
            kommune_nr=payload.kommune_nr,
            gnr_bnr=payload.gnr_bnr,
            note=payload.note,
        ),
        created_by_user_id=user.id,
    )
    return _valuation_response(row)


@router.patch(
    "/companies/{company_id}/verdipapirer/formue/{valuation_id}",
    openapi_extra=key_write("oppdatere en skattemessig formuesverdi"),
)
async def update_formue_valuation(
    valuation_id: int,
    payload: FormuePatchPayload,
    context: CurrentCompany,
    db: DbSession,
) -> FormueValuationResponse:
    """Update a registered tax-wealth valuation (skattemessig formuesverdi).

    Only fields present in the request body are updated.

    Refusals: 404 ``formue_valuation_not_found`` (or linked security/asset not
    found); 422 ``invalid_formue_valuation``. Needs ``ledger:write``; a key
    needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    existing = await service.get_formue_valuation(
        db, company=context.company, valuation_id=valuation_id
    )
    sent = payload.model_fields_set
    merged = service.FormueValuationInput(
        tax_year=payload.tax_year
        if "tax_year" in sent and payload.tax_year is not None
        else existing.tax_year,
        asset_kind=payload.asset_kind
        if "asset_kind" in sent and payload.asset_kind is not None
        else existing.asset_kind,
        security_id=payload.security_id if "security_id" in sent else existing.security_id,
        fixed_asset_id=payload.fixed_asset_id
        if "fixed_asset_id" in sent
        else existing.fixed_asset_id,
        label=payload.label if "label" in sent and payload.label is not None else existing.label,
        kommune_nr=payload.kommune_nr if "kommune_nr" in sent else existing.kommune_nr,
        gnr_bnr=payload.gnr_bnr if "gnr_bnr" in sent else existing.gnr_bnr,
        book_value=payload.book_value
        if "book_value" in sent and payload.book_value is not None
        else existing.book_value,
        formue_value=payload.formue_value
        if "formue_value" in sent and payload.formue_value is not None
        else existing.formue_value,
        note=payload.note if "note" in sent else existing.note,
    )
    row = await service.update_formue_valuation(
        db, company=context.company, valuation_id=valuation_id, data=merged
    )
    return _valuation_response(row)


@router.delete(
    "/companies/{company_id}/verdipapirer/formue/{valuation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette en skattemessig formuesverdi"),
)
async def delete_formue_valuation(
    valuation_id: int, context: CurrentCompany, db: DbSession
) -> Response:
    """Delete a registered tax-wealth valuation.

    Refusals: 404 ``formue_valuation_not_found``. Needs ``ledger:write``; a
    key needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_formue_valuation(db, company=context.company, valuation_id=valuation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
