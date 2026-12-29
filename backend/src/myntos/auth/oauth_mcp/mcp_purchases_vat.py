"""Supplier-invoice (purchases) and VAT (MVA) Remote MCP tool executors."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership
from myntos.domain.ledger.models import Company
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.mva import service as mva_service

from .mcp_idempotency import parse_mcp_limit_arg, parse_mcp_year_arg
from .mcp_widgets import tool_meta_for_widget, widget_uri_for_tool


class _OkFn(Protocol):
    def __call__(
        self, payload: dict[str, Any], *, meta: dict[str, Any] | None = None
    ) -> dict[str, Any]: ...


_PURCHASE_STATUS_MAP: dict[str, str] = {
    "all": "alle",
    "alle": "alle",
    "unpaid": "ubetalt",
    "ubetalt": "ubetalt",
    "overdue": "forfalt",
    "forfalt": "forfalt",
    "paid": "betalt",
    "betalt": "betalt",
    "partial": "delvis_betalt",
    "delvis_betalt": "delvis_betalt",
    "reversed": "reversert",
    "reversert": "reversert",
}


async def call_purchases_or_vat_mcp_tool(
    db: AsyncSession,
    *,
    company: Company,
    membership: CompanyMembership,
    tool_name: str,
    arguments: dict[str, Any],
    ok_fn: _OkFn,
    err_fn: Callable[[str, str], dict[str, Any]],
) -> dict[str, Any] | None:
    """Execute ``list_purchases`` or ``get_vat_summary``, or return ``None``."""
    if tool_name == "list_purchases":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return err_fn("manglende lesetilgang til selskapet", "permission_denied")
        limit = parse_mcp_limit_arg(arguments.get("limit"), default=25, maximum=100)
        raw_status = str(arguments.get("status") or "all").strip().lower()
        status_filter = _PURCHASE_STATUS_MAP.get(raw_status)
        if status_filter is None:
            return err_fn(
                "ugyldig status (bruk all, unpaid, overdue, paid eller partial)",
                "invalid_params",
            )
        search_arg = str(arguments["search"]).strip() if arguments.get("search") else None
        if search_arg is not None and "\x00" in search_arg:
            return err_fn("search inneholder ugyldige tegn", "invalid_params")
        as_of = leverandor_service.today_in_norway()
        rows, summary = await leverandor_service.list_supplier_invoices(
            db,
            company=company,
            status_filter=status_filter,
            sok=search_arg,
            today=as_of,
        )
        sliced = rows[:limit]
        payload = {
            "company_id": company.id,
            "count": len(sliced),
            "total_matching": len(rows),
            "summary": {
                "unpaid_count": summary.unpaid_count,
                "unpaid_total_nok": str(summary.unpaid_total),
                "overdue_count": summary.overdue_count,
                "overdue_total_nok": str(summary.overdue_total),
            },
            "purchases": [
                {
                    "id": inv.id,
                    "supplier_name": inv.party.name if inv.party is not None else None,
                    "invoice_number": inv.invoice_number,
                    "is_credit_note": bool(inv.is_credit_note),
                    "invoice_date": inv.invoice_date.isoformat(),
                    "due_date": inv.due_date.isoformat(),
                    "currency_code": inv.currency,
                    "gross_amount": str(inv.gross_amount),
                    "paid_amount": str(st.paid_amount),
                    "outstanding_amount": str(st.outstanding),
                    "outstanding_nok": str(st.outstanding_nok),
                    "payment_state": st.payment_state.value,
                    "overdue": bool(st.overdue),
                    "description": inv.description,
                }
                for inv, st in sliced
            ],
        }
        uri = widget_uri_for_tool("list_purchases")
        return ok_fn(payload, meta=tool_meta_for_widget(uri) if uri else None)

    if tool_name == "get_vat_summary":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return err_fn("manglende lesetilgang til selskapet", "permission_denied")
        year = parse_mcp_year_arg(arguments.get("year"), default=oslo_today().year)
        as_of = leverandor_service.today_in_norway()
        periods = await mva_service.year_overview(db, company=company, year=year)
        settlement_balance = await mva_service.settlement_account_balance(db, company=company)
        total_output = Decimal("0.00")
        total_input = Decimal("0.00")
        total_net = Decimal("0.00")
        period_rows: list[dict[str, Any]] = []
        for item in periods:
            output_vat = item.melding.output_vat
            input_vat = item.melding.input_vat
            net_vat = item.melding.fastsatt_merverdiavgift
            total_output += output_vat
            total_input += input_vat
            total_net += net_vat
            is_filed = item.filed is not None or item.elsewhere is not None
            is_overdue = (
                (not is_filed)
                and item.deadline < as_of
                and (output_vat != 0 or input_vat != 0 or net_vat != 0)
            )
            period_rows.append(
                {
                    "index": item.termin.index,
                    "label": item.termin.label,
                    "start_date": item.termin.start.isoformat(),
                    "end_date": item.termin.end.isoformat(),
                    "deadline": item.deadline.isoformat(),
                    "output_vat": str(output_vat),
                    "input_vat": str(input_vat),
                    "net_vat": str(net_vat),
                    "filed": is_filed,
                    "filed_at": (
                        item.filed.submitted_at.isoformat()
                        if item.filed is not None and item.filed.submitted_at is not None
                        else None
                    ),
                    "overdue": is_overdue,
                }
            )
        payload = {
            "company_id": company.id,
            "year": year,
            "vat_registered": bool(company.vat_registered),
            "period_type": mva_service.period_type_of(company).value,
            "category": mva_service.category_of(company).value,
            "settlement_account_balance": str(settlement_balance),
            "totals": {
                "output_vat": str(total_output),
                "input_vat": str(total_input),
                "net_vat": str(total_net),
            },
            "periods": period_rows,
        }
        uri = widget_uri_for_tool("get_vat_summary")
        return ok_fn(payload, meta=tool_meta_for_widget(uri) if uri else None)

    return None
