"""Accounting-scoped Remote MCP tool executors and shared MCP tool response helpers."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import BackgroundTasks, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.agent_keys import KeyAccess
from myntos.core.clock import oslo_today
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import MAX_INVOICE_NOTE_LENGTH, InvoiceStatus
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.frister import service as frister_service
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.errors import InvalidIdempotencyKeyError
from myntos.domain.identity.models import AgentKeyScope, CompanyMembership
from myntos.domain.kontohjelp import service as kontohjelp_service
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import report as report_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Account, Company
from myntos.domain.timer import prosjekt as prosjekt_service
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.duration import format_duration
from myntos.storage.base import DocumentStorage

from .mcp_idempotency import (
    MAX_PG_INT32,
    canonical_decimal,
    parse_mcp_bool_arg,
    parse_mcp_decimal_arg,
    parse_mcp_int_arg,
    parse_mcp_limit_arg,
    parse_mcp_year_arg,
    run_idempotent_mcp_tool,
    validate_mcp_idempotency_key,
)
from .mcp_mottak import call_mottak_mcp_tool
from .mcp_purchases_vat import call_purchases_or_vat_mcp_tool
from .mcp_tools import ACCOUNTING_MCP_TOOLS
from .mcp_widgets import tool_meta_for_widget, widget_uri_for_tool

_ACCOUNTING_DRAFT_WRITE_TOOLS: frozenset[str] = frozenset(
    {"create_invoice_draft", "upload_to_mottak"}
)
_MAX_MCP_INVOICE_LINES = 500
_MAX_MCP_LINE_DESCRIPTION_LEN = 500
_MAX_MCP_BUYER_NAME_LEN = 255
_MAX_MCP_PROJECT_REF_LEN = 128


def _optional_str_arg(arguments: dict[str, Any], field: str, *, max_length: int) -> str | None:
    raw = arguments.get(field)
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError(f"{field} må være en tekststreng")
    if "\x00" in raw:
        raise ValueError(f"{field} inneholder ugyldige tegn")
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise ValueError(f"{field} kan ha høyst {max_length} tegn")
    return cleaned


_NEVER_ALLOWED_AGENT_ACTIONS: tuple[str, ...] = (
    "send_invoices_without_human_approval",
    "file_with_skatteetaten_without_human_approval",
    "initiate_bank_payments_or_move_money",
    "change_bank_account_numbers",
    "manage_company_users_or_api_keys",
    "approve_own_requests",
    "delete_company_or_account",
)


def _serialize_project_profitability(item: prosjekt_service.ProjectProfitability) -> dict[str, Any]:
    return {
        "project_id": item.project_id,
        "project_code": item.project_code,
        "project_name": item.project_name,
        "party_id": item.party_id,
        "party_name": item.party_name,
        "billing_type": item.billing_type,
        "active": item.active,
        "parent_project_id": item.parent_project_id,
        "parent_project_code": item.parent_project_code,
        "sub_project_count": item.sub_project_count,
        "fixed_price_amount": str(item.fixed_price_amount)
        if item.fixed_price_amount is not None
        else None,
        "progress_percent": str(item.progress_percent),
        "budget_hours": str(item.budget_hours) if item.budget_hours is not None else None,
        "budget_hours_remaining": str(item.budget_hours_remaining)
        if item.budget_hours_remaining is not None
        else None,
        "budget_amount_nok": str(item.budget_amount_nok)
        if item.budget_amount_nok is not None
        else None,
        "budget_nok_remaining": str(item.budget_nok_remaining)
        if item.budget_nok_remaining is not None
        else None,
        "total_hours": str(item.total_hours),
        "billable_hours": str(item.billable_hours),
        "unbilled_hours": str(item.unbilled_hours),
        "billed_hours": str(item.billed_hours),
        "total_duration_seconds": item.total_duration_seconds,
        "total_duration_display": format_duration(item.total_duration_seconds),
        "billable_duration_seconds": item.billable_duration_seconds,
        "unbilled_duration_seconds": item.unbilled_duration_seconds,
        "billed_duration_seconds": item.billed_duration_seconds,
        "billed_revenue_nok": str(item.billed_revenue_nok),
        "draft_billed_nok": str(item.draft_billed_nok),
        "unbilled_wip_nok": str(item.unbilled_wip_nok),
        "total_revenue_nok": str(item.total_revenue_nok),
        "internal_labor_cost_nok": str(item.internal_labor_cost_nok),
        "rebill_expenses_cost_nok": str(item.rebill_expenses_cost_nok),
        "gl_dimension_expenses_nok": str(item.gl_dimension_expenses_nok),
        "direct_expenses_nok": str(item.direct_expenses_nok),
        "total_cost_nok": str(item.total_cost_nok),
        "gross_margin_nok": str(item.gross_margin_nok),
        "gross_margin_percent": str(item.gross_margin_percent)
        if item.gross_margin_percent is not None
        else None,
        "remaining_contract_value_nok": str(item.remaining_contract_value_nok)
        if item.remaining_contract_value_nok is not None
        else None,
    }


def _mcp_tool_ok(payload: dict[str, Any], *, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    res: dict[str, Any] = {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": False,
    }
    if meta:
        res["_meta"] = meta
    return res


def _mcp_tool_err(message: str, code: str) -> dict[str, Any]:
    payload = {"error": code, "detail": message}
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": True,
    }


def _parse_decimal_arg(raw: Any, field: str) -> Decimal:
    return parse_mcp_decimal_arg(raw, field)


async def _call_accounting_mcp_tool(
    db: AsyncSession,
    *,
    access: KeyAccess,
    company: Company,
    membership: CompanyMembership,
    tool_name: str,
    arguments: dict[str, Any],
    storage: DocumentStorage | None = None,
    request: Request | None = None,
    background: BackgroundTasks | None = None,
) -> dict[str, Any] | None:
    """Execute one accounting-scoped MCP tool, or return ``None`` if not handled here."""
    key = access.key

    if tool_name == "get_company_overview":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        year = parse_mcp_year_arg(arguments.get("year"), default=oslo_today().year)
        summary = await ledger_service.summarise(db, company=company, financial_year=year)
        uri = widget_uri_for_tool("get_company_overview")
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
            },
            meta=tool_meta_for_widget(uri) if uri else None,
        )

    if tool_name == "list_vouchers":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        limit = parse_mcp_limit_arg(arguments.get("limit"), default=25, maximum=100)
        year_arg = arguments.get("year")
        search_arg = arguments.get("search")
        search_text = str(search_arg) if search_arg else None
        if search_text is not None and "\x00" in search_text:
            return _mcp_tool_err("search inneholder ugyldige tegn", "invalid_params")
        views = await ledger_service.list_cash_flows(
            db,
            company=company,
            financial_year=(
                parse_mcp_year_arg(year_arg, default=oslo_today().year)
                if year_arg is not None and year_arg != ""
                else None
            ),
            search=search_text,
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
        raw_from = arguments.get("from_date")
        raw_to = arguments.get("to_date")
        has_from = raw_from is not None and raw_from != ""
        has_to = raw_to is not None and raw_to != ""
        if has_from or has_to:
            if not (has_from and has_to):
                return _mcp_tool_err(
                    "oppgi både from_date og to_date, eller bruk year", "invalid_date"
                )
            if not isinstance(raw_from, str) or not isinstance(raw_to, str):
                return _mcp_tool_err("ugyldig datoformat (bruk YYYY-MM-DD)", "invalid_date")
            try:
                start = date.fromisoformat(raw_from.strip())
                end = date.fromisoformat(raw_to.strip())
            except ValueError:
                return _mcp_tool_err("ugyldig datoformat (bruk YYYY-MM-DD)", "invalid_date")
        else:
            year = parse_mcp_year_arg(arguments.get("year"), default=oslo_today().year)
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
        limit = parse_mcp_limit_arg(arguments.get("limit"), default=25, maximum=100)
        status_arg = arguments.get("status")
        if (
            status_arg is not None
            and status_arg != ""
            and (not isinstance(status_arg, str) or status_arg not in {"utkast", "utstedt"})
        ):
            return _mcp_tool_err(
                "ugyldig status (bruk utkast eller utstedt)",
                "invalid_params",
            )
        payment_status = str(arguments.get("payment_status") or "all").strip().lower()
        valid_payment_filters = {"all", "unpaid", "overdue", "paid", "partial", "credited"}
        if payment_status not in valid_payment_filters:
            return _mcp_tool_err(
                "ugyldig payment_status (bruk all, unpaid, overdue, paid, partial eller credited)",
                "invalid_params",
            )
        inv_status = (
            InvoiceStatus.UTSTEDT
            if payment_status != "all"
            else (InvoiceStatus(status_arg) if isinstance(status_arg, str) and status_arg else None)
        )
        fetch_limit = 500 if payment_status != "all" else limit
        inv_search = str(arguments["search"]) if arguments.get("search") else None
        if inv_search is not None and "\x00" in inv_search:
            return _mcp_tool_err("search inneholder ugyldige tegn", "invalid_params")
        docs = await faktura_service.list_documents(
            db,
            company=company,
            status=inv_status,
            search=inv_search,
            limit=fetch_limit,
        )
        settled_map = await faktura_payments.settlements(db, company=company, documents=docs)
        today = faktura_payments.today_in_norway()
        open_states = {PaymentState.UBETALT, PaymentState.DELVIS_BETALT}
        unpaid_count = 0
        unpaid_total_nok = Decimal("0.00")
        overdue_count = 0
        overdue_total_nok = Decimal("0.00")
        rows_out: list[dict[str, Any]] = []
        for doc in docs:
            st = settled_map.get(doc.id)
            is_open = st is not None and st.state in open_states and st.outstanding > 0
            is_overdue = bool(is_open and doc.due_date is not None and doc.due_date < today)
            if is_open and st is not None:
                unpaid_count += 1
                unpaid_total_nok += st.outstanding_nok
                if is_overdue:
                    overdue_count += 1
                    overdue_total_nok += st.outstanding_nok
            if payment_status == "unpaid" and not is_open:
                continue
            if payment_status == "overdue" and not is_overdue:
                continue
            if payment_status == "paid" and (st is None or st.state is not PaymentState.BETALT):
                continue
            if payment_status == "partial" and (
                st is None or st.state is not PaymentState.DELVIS_BETALT
            ):
                continue
            if payment_status == "credited" and (
                st is None or st.state is not PaymentState.KREDITERT
            ):
                continue
            rows_out.append(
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
                    "payment_state": st.state.value if st is not None else None,
                    "paid_amount": str(st.paid) if st is not None else None,
                    "outstanding_amount": str(st.outstanding) if st is not None else None,
                    "outstanding_nok": str(st.outstanding_nok) if st is not None else None,
                    "overdue": is_overdue,
                }
            )
        sliced_rows = rows_out[:limit]
        uri = widget_uri_for_tool("list_invoices")
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "count": len(sliced_rows),
                "total_matching": len(rows_out),
                "summary": {
                    "unpaid_count": unpaid_count,
                    "unpaid_total_nok": str(unpaid_total_nok),
                    "overdue_count": overdue_count,
                    "overdue_total_nok": str(overdue_total_nok),
                },
                "invoices": sliced_rows,
            },
            meta=tool_meta_for_widget(uri) if uri else None,
        )

    purchases_or_vat = await call_purchases_or_vat_mcp_tool(
        db,
        company=company,
        membership=membership,
        tool_name=tool_name,
        arguments=arguments,
        ok_fn=_mcp_tool_ok,
        err_fn=_mcp_tool_err,
    )
    if purchases_or_vat is not None:
        return purchases_or_vat

    if tool_name == "list_deadlines":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        today = oslo_today()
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
        limit = parse_mcp_limit_arg(arguments.get("limit"), default=5, maximum=20)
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

    if tool_name == "get_agent_permissions":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        direct_scopes = sorted(s.value for s in key.scope_set)
        approval_scopes = sorted(s.value for s in key.approval_scope_set)
        can_write_role = has_permission(membership.role, Permission.LEDGER_WRITE)
        can_draft_directly = can_write_role and AgentKeyScope.WRITE in key.scope_set
        can_draft_approval = can_write_role and AgentKeyScope.WRITE in key.approval_scope_set
        can_post_directly = can_write_role and AgentKeyScope.POST in key.scope_set
        can_post_approval = can_write_role and AgentKeyScope.POST in key.approval_scope_set
        read_tools = [
            t["name"]
            for t in ACCOUNTING_MCP_TOOLS
            if t["name"] not in _ACCOUNTING_DRAFT_WRITE_TOOLS
        ]
        draft_tools = (
            [t["name"] for t in ACCOUNTING_MCP_TOOLS if t["name"] in _ACCOUNTING_DRAFT_WRITE_TOOLS]
            if can_draft_directly
            else []
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "company_name": company.name,
                "key_name": key.name,
                "user_role": membership.role.value,
                "scopes": direct_scopes,
                "approval_scopes": approval_scopes,
                "capabilities": {
                    "can_read_books": True,
                    "can_prepare_drafts_directly": can_draft_directly,
                    "can_prepare_drafts_with_approval": can_draft_approval,
                    "can_post_directly": can_post_directly,
                    "can_post_with_approval": can_post_approval,
                    "can_send_invoices_or_filings_directly": False,
                },
                "mcp_tools": {
                    "read_tools": read_tools,
                    "draft_tools": draft_tools,
                    "posting_tools": [],
                    "sending_tools": [],
                },
                "never_allowed": list(_NEVER_ALLOWED_AGENT_ACTIONS),
            }
        )

    if tool_name == "list_projects":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        try:
            active_only = parse_mcp_bool_arg(
                arguments.get("active_only"), "active_only", default=False
            )
        except ValueError as exc:
            return _mcp_tool_err(str(exc), "invalid_params")
        items = await timer_service.list_projects(db, company=company, active_only=active_only)
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "count": len(items),
                "projects": [
                    {
                        "id": ov.project.id,
                        "code": ov.project.code,
                        "name": ov.project.name,
                        "party_id": ov.project.party_id,
                        "party_name": ov.project.party.name if ov.project.party else None,
                        "billing_type": ov.project.billing_type,
                        "active": bool(ov.project.active),
                        "dimension_value_id": ov.project.dimension_value_id,
                        "dimension_label": (
                            f"{ov.project.dimension_value.value} "
                            f"{ov.project.dimension_value.description}"
                            if ov.project.dimension_value is not None
                            else None
                        ),
                        "default_hourly_rate": str(ov.project.default_hourly_rate),
                        "default_tax_code": ov.project.default_tax_code,
                        "budget_hours": (
                            str(ov.project.budget_hours)
                            if ov.project.budget_hours is not None
                            else None
                        ),
                        "budget_amount_nok": (
                            str(ov.project.budget_amount_nok)
                            if ov.project.budget_amount_nok is not None
                            else None
                        ),
                        "fixed_price_amount": (
                            str(ov.project.fixed_price_amount)
                            if ov.project.fixed_price_amount is not None
                            else None
                        ),
                        "progress_percent": str(ov.project.progress_percent),
                        "total_hours": str(ov.summary.total_hours),
                        "billable_hours": str(ov.summary.billable_hours),
                        "unbilled_hours": str(ov.summary.unbilled_hours),
                        "billed_hours": str(ov.summary.billed_hours),
                        "total_duration_seconds": ov.summary.total_duration_seconds,
                        "total_duration_display": format_duration(
                            ov.summary.total_duration_seconds
                        ),
                        "billable_duration_seconds": ov.summary.billable_duration_seconds,
                        "unbilled_duration_seconds": ov.summary.unbilled_duration_seconds,
                        "billed_duration_seconds": ov.summary.billed_duration_seconds,
                        "unbilled_hours_amount": str(ov.summary.unbilled_hours_amount),
                        "unbilled_expenses_total": str(ov.summary.unbilled_expenses_total),
                        "unbilled_amount": str(ov.summary.unbilled_amount),
                    }
                    for ov in items
                ],
            }
        )

    if tool_name == "get_project_report":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        raw_project_id = arguments.get("project_id")
        if raw_project_id is not None:
            try:
                project_pk = parse_mcp_int_arg(
                    raw_project_id, "project_id", min_value=1, max_value=MAX_PG_INT32
                )
                include_subprojects = parse_mcp_bool_arg(
                    arguments.get("include_subprojects"), "include_subprojects", default=False
                )
            except ValueError as exc:
                return _mcp_tool_err(str(exc), "invalid_params")
            prof = await prosjekt_service.project_profitability(
                db,
                company=company,
                project_id=project_pk,
                include_subprojects=include_subprojects,
            )
            serialized = [_serialize_project_profitability(prof)]
            sum_rev = prof.total_revenue_nok
            sum_cost = prof.total_cost_nok
            sum_margin = prof.gross_margin_nok
        else:
            try:
                active_only = parse_mcp_bool_arg(
                    arguments.get("active_only"), "active_only", default=False
                )
            except ValueError as exc:
                return _mcp_tool_err(str(exc), "invalid_params")
            rows = await prosjekt_service.list_projects_profitability(
                db, company=company, active_only=active_only
            )
            serialized = [_serialize_project_profitability(r) for r in rows]
            sum_rev = sum((r.total_revenue_nok for r in rows), Decimal("0.00"))
            sum_cost = sum((r.total_cost_nok for r in rows), Decimal("0.00"))
            sum_margin = sum((r.gross_margin_nok for r in rows), Decimal("0.00"))
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "count": len(serialized),
                "summary": {
                    "total_revenue_nok": f"{sum_rev:.2f}",
                    "total_cost_nok": f"{sum_cost:.2f}",
                    "gross_margin_nok": f"{sum_margin:.2f}",
                },
                "projects": serialized,
            }
        )

    if tool_name == "get_dimension_report":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        year = parse_mcp_year_arg(arguments.get("year"), default=oslo_today().year)
        code_filter = str(arguments.get("dimension_code") or "").strip().upper()
        all_dims = await dimension_service.list_dimensions(db, company=company)
        if code_filter:
            selected_dims = [
                d
                for d in all_dims
                if d.code.upper() == code_filter
                or (d.kind is not None and d.kind.upper() == code_filter)
            ]
        else:
            selected_dims = [d for d in all_dims if d.is_active]
        dim_reports: list[dict[str, Any]] = []
        for dim in selected_dims:
            dim_res = await dimension_service.result(
                db, company=company, dimension_pk=dim.id, year=year
            )
            dim_reports.append(
                {
                    "dimension_id": dim.id,
                    "code": dim.code,
                    "description": dim.description,
                    "kind": dim.kind,
                    "year": dim_res.year,
                    "rows": [
                        {
                            "value_id": r.value_id,
                            "value": r.value,
                            "description": r.description,
                            "is_active": r.is_active,
                            "income": str(r.total.income),
                            "costs": str(r.total.costs),
                            "result": str(r.total.result),
                        }
                        for r in dim_res.rows
                    ],
                    "unallocated": {
                        "description": dim_res.unallocated.description,
                        "income": str(dim_res.unallocated.total.income),
                        "costs": str(dim_res.unallocated.total.costs),
                        "result": str(dim_res.unallocated.total.result),
                    },
                    "total": {
                        "income": str(dim_res.total.total.income),
                        "costs": str(dim_res.total.total.costs),
                        "result": str(dim_res.total.total.result),
                    },
                }
            )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "year": year,
                "count": len(dim_reports),
                "dimensions": dim_reports,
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
        raw_idempotency_key = arguments.get("idempotency_key")
        try:
            validate_mcp_idempotency_key(raw_idempotency_key)
        except InvalidIdempotencyKeyError as exc:
            return _mcp_tool_err(str(exc), "invalid_idempotency_key")

        raw_lines = arguments.get("lines")
        if not isinstance(raw_lines, list) or not raw_lines:
            return _mcp_tool_err("lines må inneholde minst en fakturalinje", "invalid_params")
        if len(raw_lines) > _MAX_MCP_INVOICE_LINES:
            return _mcp_tool_err(
                f"lines kan inneholde høyst {_MAX_MCP_INVOICE_LINES} fakturalinjer",
                "invalid_params",
            )
        line_inputs: list[faktura_service.LineInput] = []
        try:
            for item in raw_lines:
                if not isinstance(item, dict):
                    raise ValueError("hver linje må være et objekt")
                raw_desc = item.get("description")
                if not isinstance(raw_desc, str) or not raw_desc.strip():
                    raise ValueError("beskrivelse mangler på fakturalinje")
                if "\x00" in raw_desc:
                    raise ValueError("beskrivelse på fakturalinje inneholder ugyldige tegn")
                desc = raw_desc.strip()
                if len(desc) > _MAX_MCP_LINE_DESCRIPTION_LEN:
                    raise ValueError(
                        f"beskrivelse på fakturalinje kan ha høyst "
                        f"{_MAX_MCP_LINE_DESCRIPTION_LEN} tegn"
                    )
                qty = _parse_decimal_arg(item.get("quantity"), "quantity")
                price = _parse_decimal_arg(item.get("unit_price"), "unit_price")
                raw_tax_code = item.get("tax_code")
                if raw_tax_code is not None and not isinstance(raw_tax_code, str):
                    raise ValueError("tax_code må være en tekststreng")
                if isinstance(raw_tax_code, str) and "\x00" in raw_tax_code:
                    raise ValueError("tax_code inneholder ugyldige tegn")
                tax_code = (
                    raw_tax_code.strip()
                    if isinstance(raw_tax_code, str) and raw_tax_code.strip()
                    else ("3" if company.vat_registered else "0")
                )
                if len(tax_code) > 32:
                    raise ValueError("tax_code kan ha høyst 32 tegn")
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
        raw_due_date = arguments.get("due_date")
        if raw_due_date is not None and raw_due_date != "":
            if not isinstance(raw_due_date, str):
                return _mcp_tool_err("ugyldig due_date (bruk YYYY-MM-DD)", "invalid_date")
            try:
                due_date = date.fromisoformat(raw_due_date.strip())
            except ValueError:
                return _mcp_tool_err("ugyldig due_date (bruk YYYY-MM-DD)", "invalid_date")

        exchange_rate: Decimal | None = None
        if arguments.get("exchange_rate") is not None:
            try:
                exchange_rate = _parse_decimal_arg(arguments["exchange_rate"], "exchange_rate")
            except ValueError as exc:
                return _mcp_tool_err(str(exc), "invalid_params")

        raw_party_id = arguments.get("party_id")
        if raw_party_id is not None:
            try:
                party_pk: int | None = parse_mcp_int_arg(
                    raw_party_id, "party_id", min_value=1, max_value=MAX_PG_INT32
                )
            except ValueError as exc:
                return _mcp_tool_err(str(exc), "invalid_params")
        else:
            party_pk = None
        try:
            buyer_name = _optional_str_arg(
                arguments, "buyer_name", max_length=_MAX_MCP_BUYER_NAME_LEN
            )
            buyer_country = _optional_str_arg(arguments, "buyer_country", max_length=16)
            raw_currency = _optional_str_arg(arguments, "currency_code", max_length=16)
            currency_code = raw_currency.upper() if raw_currency else "NOK"
            raw_language = _optional_str_arg(arguments, "language", max_length=16)
            language = raw_language.lower() if raw_language else None
            project_reference = _optional_str_arg(
                arguments, "project_reference", max_length=_MAX_MCP_PROJECT_REF_LEN
            )
            note = _optional_str_arg(arguments, "note", max_length=MAX_INVOICE_NOTE_LENGTH)
        except ValueError as exc:
            return _mcp_tool_err(str(exc), "invalid_params")

        company_id = company.id
        user_id = access.user.id
        canonical_request = {
            "party_id": party_pk,
            "buyer_name": buyer_name,
            "buyer_country": buyer_country.upper() if buyer_country else None,
            "due_date": due_date.isoformat() if due_date is not None else None,
            "currency_code": currency_code,
            "exchange_rate": (
                canonical_decimal(exchange_rate) if exchange_rate is not None else None
            ),
            "language": language,
            "project_reference": project_reference,
            "note": note,
            "lines": [
                {
                    "description": ln.description,
                    "quantity": canonical_decimal(ln.quantity),
                    "unit_price": canonical_decimal(ln.unit_price),
                    "tax_code": ln.tax_code,
                }
                for ln in line_inputs
            ],
        }
        uri = widget_uri_for_tool("create_invoice_draft")

        async def _create_draft_payload() -> dict[str, Any]:
            doc = await faktura_service.create_draft(
                db,
                company=company,
                party_pk=party_pk,
                buyer_name=buyer_name,
                buyer_country=buyer_country,
                due_date=due_date,
                currency_code=currency_code,
                exchange_rate=exchange_rate,
                language=language,
                project_reference=project_reference,
                note=note,
                lines=line_inputs,
            )
            doc_totals = invoice_totals(doc)
            return {
                "id": doc.id,
                "company_id": company_id,
                "status": doc.status.value,
                "buyer_name": doc.buyer_name,
                "buyer_country": doc.buyer_country,
                "currency_code": doc.currency_code,
                "exchange_rate": str(doc.exchange_rate) if doc.exchange_rate is not None else None,
                "language": doc.language,
                "project_reference": doc.project_reference,
                "net_total": str(doc_totals.tax_exclusive),
                "vat_total": str(doc_totals.tax_total),
                "payable": str(doc_totals.payable),
                "line_count": len(doc.lines),
            }

        return await run_idempotent_mcp_tool(
            db,
            company_id=company_id,
            user_id=user_id,
            tool_name="create_invoice_draft",
            raw_idempotency_key=raw_idempotency_key,
            canonical_request=canonical_request,
            execute=_create_draft_payload,
            ok_fn=_mcp_tool_ok,
            err_fn=_mcp_tool_err,
            meta=tool_meta_for_widget(uri) if uri else None,
            refresh_objects=(company,),
        )

    mottak_result = await call_mottak_mcp_tool(
        db,
        access=access,
        company=company,
        membership=membership,
        tool_name=tool_name,
        arguments=arguments,
        ok_fn=_mcp_tool_ok,
        err_fn=_mcp_tool_err,
        storage=storage,
        request=request,
        background=background,
    )
    if mottak_result is not None:
        return mottak_result

    return None
