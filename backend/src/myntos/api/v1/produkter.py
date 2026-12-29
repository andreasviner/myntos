"""Products register (produktregister) endpoints.

Master data for reusable goods and services copied onto draft invoice lines.
Every route is strictly scoped to ``company_id`` via :data:`CurrentCompany`.
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field, model_validator

from myntos.api.deps import KEY_READ, CurrentCompany, DbSession, key_write
from myntos.core.clock import as_utc
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.produkter import service as produkt_service
from myntos.domain.produkter.models import Product

router = APIRouter(tags=["produkter"])

_MAX_PG_INT32 = 2_147_483_647
_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _reject_control_values(value: Any) -> None:
    if isinstance(value, str):
        if _CTRL_CHARS_RE.search(value):
            raise ValueError("feltet inneholder ugyldige tegn")
    elif isinstance(value, dict):
        for k, v in value.items():
            _reject_control_values(k)
            _reject_control_values(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_control_values(item)


class _SafeRequestModel(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _no_control_chars(cls, data: Any) -> Any:
        _reject_control_values(data)
        return data


class ProductResponse(BaseModel):
    id: int
    product_number: str
    name: str
    description: str | None
    unit: str
    # UN/ECE Recommendation 20 unit code matching ``unit`` (used on invoice lines and EHF).
    unit_code: str
    unit_price: Decimal
    cost_price: Decimal | None
    tax_code: str
    sales_account_number: str
    active: bool
    created_at: datetime
    updated_at: datetime


class CreateProductRequest(_SafeRequestModel):
    product_number: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    unit: str = Field(default="stk", min_length=1, max_length=16)
    unit_price: Decimal = Field(ge=0)
    cost_price: Decimal | None = Field(default=None, ge=0)
    tax_code: str = Field(default="3", min_length=1, max_length=16)
    sales_account_number: str | None = Field(default=None, max_length=32)
    active: bool = True


class UpdateProductRequest(_SafeRequestModel):
    product_number: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    unit: str | None = Field(default=None, min_length=1, max_length=16)
    unit_price: Decimal | None = Field(default=None, ge=0)
    cost_price: Decimal | None = Field(default=None, ge=0)
    tax_code: str | None = Field(default=None, min_length=1, max_length=16)
    sales_account_number: str | None = Field(default=None, max_length=32)
    active: bool | None = None


def _product_response(product: Product, *, include_cost_price: bool = True) -> ProductResponse:
    return ProductResponse(
        id=product.id,
        product_number=product.product_number,
        name=product.name,
        description=product.description,
        unit=product.unit,
        unit_code=produkt_service.unit_code_for_product_unit(product.unit),
        unit_price=product.unit_price,
        cost_price=product.cost_price if include_cost_price else None,
        tax_code=product.tax_code,
        sales_account_number=product.sales_account_number,
        active=product.active,
        created_at=as_utc(product.created_at),
        updated_at=as_utc(product.updated_at),
    )


@router.get("/companies/{company_id}/produkter", openapi_extra=KEY_READ)
async def list_produkter(
    context: CurrentCompany,
    db: DbSession,
    active_only: Annotated[bool, Query()] = False,
    sok: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[ProductResponse]:
    """List the company's registered products and services for invoicing.

    Master data, not bookkeeping: products are templates whose name, unit price
    (ex VAT), unit, SAF-T sales tax code and revenue account can be copied onto
    draft invoice lines. Active products sort before inactive ones, then by
    ``product_number``. Paginate with ``limit`` (1 to 500, default 100) and
    ``offset``.

    Pass ``active_only=true`` to hide deactivated products (useful when building
    an invoice line picker) and ``sok`` to search by product number, name, or
    description. Every item also includes ``unit_code``, the UN/ECE Rec 20 code
    corresponding to ``unit`` for direct use in ``POST …/faktura``.

    Any role with ``products:read`` may call this route (``cost_price`` is
    redacted when the caller lacks ``ledger:read``).
    """
    require_permission(context.membership.role, Permission.PRODUCTS_READ)
    include_cost = has_permission(context.membership.role, Permission.LEDGER_READ)
    items = await produkt_service.list_products(
        db,
        company=context.company,
        active_only=active_only,
        search=sok.replace("\x00", "") if sok is not None else None,
        limit=limit,
        offset=offset,
    )
    return [_product_response(item, include_cost_price=include_cost) for item in items]


@router.get("/companies/{company_id}/produkter/{product_id}", openapi_extra=KEY_READ)
async def get_produkt(
    product_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> ProductResponse:
    """Fetch one registered product or service from the company's product catalogue by id.

    Returns net unit price, cost price (when caller holds ``ledger:read``), unit
    and UN/ECE ``unit_code``, SAF-T ``tax_code``, ``sales_account_number``, and
    active flag. Refusals: 404 ``product_not_found`` when missing or belonging
    to another company. Needs ``products:read``.
    """
    require_permission(context.membership.role, Permission.PRODUCTS_READ)
    include_cost = has_permission(context.membership.role, Permission.LEDGER_READ)
    item = await produkt_service.get_product(db, company=context.company, product_id=product_id)
    return _product_response(item, include_cost_price=include_cost)


@router.post(
    "/companies/{company_id}/produkter",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette et produkt i produktregisteret"),
)
async def create_produkt(
    payload: CreateProductRequest, context: CurrentCompany, db: DbSession
) -> ProductResponse:
    """Register a reusable product or service in the company's product catalogue.

    Changes nothing in the ledger. ``product_number`` is unique per company and
    auto-generated sequentially starting at ``1001`` when omitted. ``unit_price``
    and optional ``cost_price`` are net amounts ex VAT in NOK with at most two
    decimals. ``tax_code`` must be a valid sales VAT code (for example ``3`` for
    25 %, ``31`` for 15 %, ``33`` for 12 %, ``5`` for 0 %, ``6`` for exempt,
    ``52`` for export, or ``0`` when unregistered). ``sales_account_number``
    defaults to the revenue account for ``tax_code`` (such as ``3000`` or
    ``3100``) and must exist as an income account in this company's chart.

    Refusals: 409 ``duplicate_product`` if ``product_number`` is already taken
    in this company; 422 ``invalid_product`` if price, tax code, unit, or sales
    account is invalid. Requires ``products:write``.
    """
    require_permission(context.membership.role, Permission.PRODUCTS_WRITE)
    include_cost = has_permission(context.membership.role, Permission.LEDGER_READ)
    product = await produkt_service.create_product(
        db,
        company=context.company,
        product_number=payload.product_number,
        name=payload.name,
        description=payload.description,
        unit=payload.unit,
        unit_price=payload.unit_price,
        cost_price=payload.cost_price if include_cost else None,
        tax_code=payload.tax_code,
        sales_account_number=payload.sales_account_number,
        active=payload.active,
    )
    return _product_response(product, include_cost_price=include_cost)


@router.patch(
    "/companies/{company_id}/produkter/{product_id}",
    openapi_extra=key_write("endre et produkt i produktregisteret"),
)
async def update_produkt(
    product_id: int,
    payload: UpdateProductRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ProductResponse:
    """Update fields on an existing product or deactivate it (``active: false``).

    Only fields present in the request body are updated. Issued invoices keep
    their snapshotted line descriptions, prices, VAT codes, and accounts, so
    updating a product never alters past bookkeeping.

    Refusals: 404 ``product_not_found`` when the id is not in this company;
    409 ``duplicate_product`` if the new ``product_number`` collides; 422
    ``invalid_product`` if any supplied value fails validation. Requires
    ``products:write``.
    """
    require_permission(context.membership.role, Permission.PRODUCTS_WRITE)
    include_cost = has_permission(context.membership.role, Permission.LEDGER_READ)
    fields = payload.model_fields_set
    product = await produkt_service.update_product(
        db,
        company=context.company,
        product_id=product_id,
        product_number=payload.product_number
        if "product_number" in fields and payload.product_number is not None
        else produkt_service.UNSET,
        name=payload.name
        if "name" in fields and payload.name is not None
        else produkt_service.UNSET,
        description=payload.description if "description" in fields else produkt_service.UNSET,
        unit=payload.unit
        if "unit" in fields and payload.unit is not None
        else produkt_service.UNSET,
        unit_price=payload.unit_price
        if "unit_price" in fields and payload.unit_price is not None
        else produkt_service.UNSET,
        cost_price=(
            payload.cost_price
            if ("cost_price" in fields and include_cost)
            else produkt_service.UNSET
        ),
        tax_code=payload.tax_code
        if "tax_code" in fields and payload.tax_code is not None
        else produkt_service.UNSET,
        sales_account_number=payload.sales_account_number
        if "sales_account_number" in fields and payload.sales_account_number is not None
        else produkt_service.UNSET,
        active=payload.active
        if "active" in fields and payload.active is not None
        else produkt_service.UNSET,
    )
    return _product_response(product, include_cost_price=include_cost)


@router.delete(
    "/companies/{company_id}/produkter/{product_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette et produkt fra produktregisteret"),
)
async def delete_produkt(product_id: int, context: CurrentCompany, db: DbSession) -> None:
    """Remove a product from the company's product register.

    Issued invoices copy product values onto their own lines rather than
    referencing this table, so products without stock history can be deleted
    safely. If the product has recorded inventory movements (``lager``),
    deletion is refused with 409 ``product_has_stock_movements`` to preserve
    stock valuation history in the accounts; deactivate the product instead via
    ``PATCH …/produkter/{product_id}`` with ``{"active": false}``.

    Refusals: 404 ``product_not_found`` when the id is not in this company;
    409 ``product_has_stock_movements`` when stock movements exist for this
    product. Requires ``products:write``.
    """
    require_permission(context.membership.role, Permission.PRODUCTS_WRITE)
    await produkt_service.delete_product(db, company=context.company, product_id=product_id)
