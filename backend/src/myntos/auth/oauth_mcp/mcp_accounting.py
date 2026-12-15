"""Accounting-scoped Remote MCP tool executors and shared MCP tool response helpers."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.agent_keys import KeyAccess
from myntos.core.clock import utc_now
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import InvoiceStatus
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.frister import service as frister_service
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import AgentKeyScope, CompanyMembership
from myntos.domain.kontohjelp import service as kontohjelp_service
from myntos.domain.ledger import report as report_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Account, Company


def _mcp_tool_ok(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": False,
    }


def _mcp_tool_err(message: str, code: str) -> dict[str, Any]:
    payload = {"error": code, "detail": message}
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": True,
    }


def _parse_decimal_arg(raw: Any, field: str) -> Decimal:
    if isinstance(raw, bool):
        raise ValueError(f"{field} må være et desimaltall")
    try:
        return Decimal(str(raw).strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValueError(f"{field} må være et gyldig desimaltall") from exc


async def _call_accounting_mcp_tool(
    db: AsyncSession,
    *,
    access: KeyAccess,
    company: Company,
    membership: CompanyMembership,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any] | None:
    """Execute one accounting-scoped MCP tool, or return ``None`` if not handled here."""
    key = access.key

    if tool_name == "get_company_overview":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        year = int(arguments.get("year") or utc_now().year)
        summary = await ledger_service.summarise(db, company=company, financial_year=year)
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "name": company.name,
                "orgnr": company.orgnr,
                "organisation_form": company.organisation_form,
                "vat_registered": bool(company.vat_registered),
                "financial_year": summary.financial_year,
                "total_in": str(summary.total_in),
                "total_out": str(summary.total_out),
                "net": str(summary.net),
                "cash_position": str(summary.cash_position),
                "vat_position": str(summary.vat_position),
                "entry_count": summary.entry_count,
            }
        )

    if tool_name == "list_vouchers":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        limit = min(max(int(arguments.get("limit") or 25), 1), 100)
        year_arg = arguments.get("year")
        search_arg = arguments.get("search")
        views = await ledger_service.list_cash_flows(
            db,
            company=company,
            financial_year=int(year_arg) if year_arg is not None else None,
            search=str(search_arg) if search_arg else None,
            limit=limit,
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "count": len(views),
                "vouchers": [
                    {
                        "id": v.id,
                        "voucher_no": v.voucher_no,
                        "occurred_on": v.occurred_on.isoformat(),
                        "direction": v.direction.value,
                        "type_code": v.type_code,
                        "gross_amount": str(v.gross_amount),
                        "net_amount": str(v.net_amount),
                        "vat_amount": str(v.vat_amount),
                        "account_number": v.account_number,
                        "description": v.description,
                        "party_name": v.party_name,
                        "is_reversal": v.is_reversal,
                    }
                    for v in views
                ],
            }
        )

    if tool_name == "get_resultat_balanse":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        if arguments.get("from_date") and arguments.get("to_date"):
            try:
                start = date.fromisoformat(str(arguments["from_date"]))
                end = date.fromisoformat(str(arguments["to_date"]))
            except ValueError:
                return _mcp_tool_err("ugyldig datoformat (bruk YYYY-MM-DD)", "invalid_date")
        else:
            year = int(arguments.get("year") or utc_now().year)
            start = date(year, 1, 1)
            end = date(year, 12, 31)
        period = await report_service.for_period(
            db, company=company, start_date=start, end_date=end
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "start_date": period.start_date.isoformat(),
                "end_date": period.end_date.isoformat(),
                "voucher_count": period.voucher_count,
                "resultat": [
                    {
                        "key": ln.key,
                        "label": ln.label,
                        "kind": ln.kind.value,
                        "amount": str(ln.amount),
                    }
                    for ln in period.result_lines
                ],
                "balanse": [
                    {
                        "key": ln.key,
                        "label": ln.label,
                        "kind": ln.kind.value,
                        "amount": str(ln.amount),
                    }
                    for ln in period.balance_lines
                ],
            }
        )

    if tool_name == "list_invoices":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        limit = min(max(int(arguments.get("limit") or 25), 1), 100)
        status_arg = arguments.get("status")
        inv_status = InvoiceStatus(str(status_arg)) if status_arg in {"utkast", "utstedt"} else None
        docs = await faktura_service.list_documents(
            db,
            company=company,
            status=inv_status,
            search=str(arguments["search"]) if arguments.get("search") else None,
            limit=limit,
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "count": len(docs),
                "invoices": [
                    {
                        "id": doc.id,
                        "document_type": doc.document_type.value,
                        "status": doc.status.value,
                        "document_number": doc.document_number,
                        "buyer_name": doc.buyer_name,
                        "issue_date": doc.issue_date.isoformat() if doc.issue_date else None,
                        "due_date": doc.due_date.isoformat() if doc.due_date else None,
                        "currency_code": doc.currency_code,
                        "payable": str(invoice_totals(doc).payable),
                    }
                    for doc in docs
                ],
            }
        )

    if tool_name == "list_deadlines":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        today = utc_now().date()
        frister = await frister_service.for_company(db, company, today)
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "today": today.isoformat(),
                "deadlines": [
                    {
                        "kind": f.kind.value,
                        "label": f.label,
                        "deadline": f.deadline.isoformat(),
                        "year": f.year,
                        "recipient": f.recipient.value,
                        "done": f.done,
                        "overdue": f.is_overdue(today),
                    }
                    for f in frister.frister
                ],
            }
        )

    if tool_name == "search_kontohjelp":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        query_text = str(arguments.get("query") or "").strip()
        if not query_text:
            return _mcp_tool_err("query mangler", "invalid_params")
        limit = min(max(int(arguments.get("limit") or 5), 1), 20)
        accounts = list(await db.scalars(select(Account).where(Account.company_id == company.id)))
        res = kontohjelp_service.search_kontohjelp(
            query_text,
            company_accounts=accounts,
            company_id=company.id,
            organisation_form=company.organisation_form,
            vat_registered=bool(company.vat_registered),
            landbruk=bool(company.landbruk),
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "query": query_text,
                "scenarios": [
                    {
                        "id": s.id,
                        "title": s.title,
                        "recommended_account": s.recommended_account,
                        "recommended_account_name": s.recommended_account_name,
                        "vat_rule": s.vat_rule,
                        "summary": s.summary,
                    }
                    for s in res.scenarios[:limit]
                ],
                "accounts": [
                    {
                        "number": a.number,
                        "description": a.description,
                        "account_type": a.account_type.value,
                    }
                    for a in res.accounts[:limit]
                ],
            }
        )

    if tool_name == "create_invoice_draft":
        if not has_permission(membership.role, Permission.LEDGER_WRITE):
            return _mcp_tool_err("rollen din mangler ledger:write-tilgang", "permission_denied")
        if AgentKeyScope.WRITE not in key.scope_set:
            if AgentKeyScope.WRITE in key.approval_scope_set:
                return _mcp_tool_err(
                    "denne nøkkelen krever menneskelig godkjenning for «write». "
                    f"Kall POST /api/v1/companies/{company.id}/faktura direkte slik at "
                    "forespørselen havner i godkjenningskøen på /godkjenning/.",
                    "approval_required",
                )
            return _mcp_tool_err(
                "nøkkelen mangler tilgangen «write» for å opprette fakturautkast",
                "missing_scope",
            )
        raw_lines = arguments.get("lines")
        if not isinstance(raw_lines, list) or not raw_lines:
            return _mcp_tool_err("lines må inneholde minst en fakturalinje", "invalid_params")
        line_inputs: list[faktura_service.LineInput] = []
        try:
            for item in raw_lines:
                if not isinstance(item, dict):
                    raise ValueError("hver linje må være et objekt")
                desc = str(item.get("description") or "").strip()
                if not desc:
                    raise ValueError("beskrivelse mangler på fakturalinje")
                qty = _parse_decimal_arg(item.get("quantity"), "quantity")
                price = _parse_decimal_arg(item.get("unit_price"), "unit_price")
                tax_code = str(item.get("tax_code") or ("3" if company.vat_registered else "0"))
                line_inputs.append(
                    faktura_service.LineInput(
                        description=desc,
                        quantity=qty,
                        unit_price=price,
                        tax_code=tax_code,
                    )
                )
        except ValueError as exc:
            return _mcp_tool_err(str(exc), "invalid_params")

        due_date: date | None = None
        if arguments.get("due_date"):
            try:
                due_date = date.fromisoformat(str(arguments["due_date"]))
            except ValueError:
                return _mcp_tool_err("ugyldig due_date (bruk YYYY-MM-DD)", "invalid_date")

        party_pk = int(arguments["party_id"]) if arguments.get("party_id") is not None else None
        buyer_name = str(arguments["buyer_name"]).strip() if arguments.get("buyer_name") else None
        note = str(arguments["note"]).strip() if arguments.get("note") else None
        doc = await faktura_service.create_draft(
            db,
            company=company,
            party_pk=party_pk,
            buyer_name=buyer_name,
            due_date=due_date,
            note=note,
            lines=line_inputs,
        )
        doc_totals = invoice_totals(doc)
        return _mcp_tool_ok(
            {
                "id": doc.id,
                "company_id": company.id,
                "status": doc.status.value,
                "buyer_name": doc.buyer_name,
                "currency_code": doc.currency_code,
                "net_total": str(doc_totals.tax_exclusive),
                "vat_total": str(doc_totals.tax_total),
                "payable": str(doc_totals.payable),
                "line_count": len(doc.lines),
            }
        )

    return None
