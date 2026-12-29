"""PDF builders for Norwegian purchase orders (Innkjøpsordre) and pick lists (Plukkliste)."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today
from myntos.domain.lager import po_pdf
from myntos.domain.lager.service.types import QTY_ZERO, _clean_text
from myntos.domain.lager.service.valuation import get_stock_overview
from myntos.domain.lager.service.warehouses import _get_po_loaded, _get_warehouse
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money


def _format_address(
    address_line: str | None, postal_code: str | None, city: str | None
) -> str | None:
    parts = [p for p in (address_line, " ".join(filter(None, (postal_code, city)))) if p]
    return ", ".join(parts) if parts else None


async def build_purchase_order_pdf(
    db: AsyncSession, *, company: Company, po_id: int
) -> tuple[bytes, str]:
    """Build A4 Norwegian Innkjøpsordre PDF bytes and filename."""
    po = await _get_po_loaded(db, company=company, po_id=po_id)
    pdf_lines: list[po_pdf.PurchaseOrderPdfLine] = []
    net_total = ZERO
    for ln in po.lines:
        line_total = quantize_money(ln.ordered_qty * ln.unit_price)
        net_total = quantize_money(net_total + line_total)
        pdf_lines.append(
            po_pdf.PurchaseOrderPdfLine(
                line_no=ln.line_no,
                product_number=ln.product.product_number if ln.product else None,
                description=ln.description,
                ordered_qty=ln.ordered_qty,
                received_qty=ln.received_qty,
                unit_price=ln.unit_price,
                tax_code=ln.tax_code,
                line_total=line_total,
            )
        )
    data = po_pdf.PurchaseOrderPdfData(
        po_number=po.po_number,
        status=po.status,
        order_date=po.order_date,
        expected_date=po.expected_date,
        currency=po.currency,
        notes=po.notes,
        company_name=company.name,
        company_orgnr=company.orgnr,
        company_address=_format_address(company.address_line, company.postal_code, company.city),
        company_email=company.email,
        company_phone=company.phone,
        supplier_name=po.supplier.name,
        supplier_orgnr=po.supplier.orgnr,
        supplier_address=_format_address(
            po.supplier.address_line, po.supplier.postal_code, po.supplier.city
        ),
        warehouse_code=po.warehouse.code,
        warehouse_name=po.warehouse.name,
        warehouse_address=po.warehouse.address,
        lines=tuple(pdf_lines),
        net_total=net_total,
    )
    return po_pdf.render_purchase_order_pdf(data), po_pdf.po_filename(po.po_number)


async def build_pick_list_pdf(
    db: AsyncSession,
    *,
    company: Company,
    warehouse_id: int,
    reference: str | None = None,
    product_ids: Sequence[int] | None = None,
) -> tuple[bytes, str]:
    """Build A4 Norwegian Plukkliste PDF bytes and filename for one warehouse."""
    warehouse = await _get_warehouse(db, company=company, warehouse_id=warehouse_id)
    overview = await get_stock_overview(db, company=company, warehouse_id=warehouse.id)
    allowed = set(product_ids) if product_ids is not None else None
    pick_lines: list[po_pdf.PickListPdfLine] = []
    for row in overview.rows:
        if allowed is not None and row.product_id not in allowed:
            continue
        if allowed is None and row.on_hand_qty <= QTY_ZERO:
            continue
        pick_lines.append(
            po_pdf.PickListPdfLine(
                sku_location=row.sku_location,
                barcode=row.barcode,
                product_number=row.product_number,
                product_name=row.product_name,
                unit=row.unit,
                on_hand_qty=row.on_hand_qty,
                pick_qty=None,
            )
        )
    pick_lines.sort(key=lambda ln: (ln.sku_location or "ZZZ", ln.product_number))
    data = po_pdf.PickListPdfData(
        company_name=company.name,
        company_orgnr=company.orgnr,
        warehouse_code=warehouse.code,
        warehouse_name=warehouse.name,
        warehouse_address=warehouse.address,
        generated_on=oslo_today(),
        reference=_clean_text(reference, max_len=120),
        lines=tuple(pick_lines),
    )
    return po_pdf.render_pick_list_pdf(data), po_pdf.pick_list_filename(warehouse.code)
