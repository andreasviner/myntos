"""Annual tax-wealth (formuesverdi) routes mounted under ``/verdipapirer/formue``."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_write
from myntos.api.v1.verdipapirer_schemas import (
    FormueCreatePayload,
    FormuePatchPayload,
    FormueValuationListResponse,
    FormueValuationResponse,
)
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.verdipapirer import service
from myntos.domain.verdipapirer.models import FormueValuation

router = APIRouter(tags=["verdipapirer"])
_ZERO = Decimal("0.00")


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


@router.get("/companies/{company_id}/verdipapirer/formue", openapi_extra=KEY_READ)
async def list_formue_valuations(
    context: CurrentCompany,
    db: DbSession,
    tax_year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> FormueValuationListResponse:
    """List registered tax-wealth (formuesverdi) valuations for real estate, shares, or other.

    Values registered here for a ``tax_year`` are picked up automatically by
    ``GET /companies/{company_id}/skattemelding`` and included in
    ``formueOgGjeld`` instead of leaving real estate and shares out.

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

    ``asset_kind`` is ``eiendom``, ``verdipapir`` (optionally linked to
    ``security_id``), or ``annet``. ``formue_value`` is the skattemessig
    formuesverdi before verdsettingsrabatt, kept distinct from ``book_value``.

    Refusals: 404 ``owned_security_not_found`` or ``fixed_asset_not_found``;
    422 ``invalid_formue_valuation``. Needs ``ledger:write``; a key needs ``write``.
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
