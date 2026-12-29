"""Bank line listing and voucher-to-line reconciliation routes."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    can_see_mottak_mail,
    can_see_psd2,
    key_write,
)
from myntos.api.v1.bank.helpers import _line_response
from myntos.api.v1.bank.schemas import (
    ConfirmMatchRequest,
    LineResponse,
    MatchMultipleVouchersRequest,
    UnmatchedBankVoucherResponse,
)
from myntos.domain.bank import rules as bank_rules
from myntos.domain.bank import service as bank_service
from myntos.domain.bank import smart_suggestions as bank_smart
from myntos.domain.bank import subledger_suggestions as bank_subledger
from myntos.domain.bank import transfers as bank_transfers
from myntos.domain.bank.service._common import _MAX_PG_INT32
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.cashflow import CashFlowDirection

router = APIRouter(tags=["bank"])


@router.get("/companies/{company_id}/bank/linjer", openapi_extra=KEY_READ)
async def list_lines(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    status_filter: Annotated[
        Literal["alle", "uavstemt", "avstemt"], Query(alias="status")
    ] = "alle",
    fra: Annotated[date | None, Query()] = None,
    til: Annotated[date | None, Query()] = None,
    bank_account_id: Annotated[int | None, Query()] = None,
    sok: Annotated[str | None, Query(max_length=200)] = None,
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=_MAX_PG_INT32),
) -> list[LineResponse]:
    """List imported bank statement lines (banklinjer), newest first, with matching suggestions.

    Filter with ``status`` (``alle``, ``uavstemt`` for unmatched lines, or
    ``avstemt`` for reconciled lines), optional booking date range
    ``fra``..``til`` (inclusive, ``YYYY-MM-DD``), ``bank_account_id``, and
    case-insensitive substring ``sok`` (counterparty, remittance, KID,
    end-to-end ID, bank reference, or additional info). Paginate via ``limit``
    (1-500, default 200) and ``offset``. Each unmatched line includes
    deterministic matching suggestions against posted vouchers, open sales
    invoices (by KID/amount), open supplier invoices, unhandled incoming EHF
    invoices (``incoming_ehf_suggestions``), unhandled Mottatt receipts/e-mails
    (``incoming_mail_suggestions``), and configured bank rules
    (``bankregler``). Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    matched = {"alle": None, "uavstemt": False, "avstemt": True}[status_filter]
    lines = await bank_service.list_lines(
        db,
        company=context.company,
        matched=matched,
        bank_account_id=bank_account_id,
        fra=fra,
        til=til,
        sok=sok,
        limit=limit,
        offset=offset,
    )
    show_psd2 = can_see_psd2(request, context)
    psd2_instructions = (
        await bank_service.psd2_instructions_for_lines(db, company=context.company, lines=lines)
        if show_psd2
        else None
    )
    connected_accounts = (
        await bank_service.connected_accounts_by_bank_account(
            db, company=context.company, active_only=True
        )
        if show_psd2
        else None
    )
    suggestions = await bank_service.suggest(
        db, company=context.company, lines=lines, psd2_instructions=psd2_instructions
    )
    transfer_pairs = await bank_transfers.load_transfer_pairs_for_lines(
        db, company=context.company, lines=lines
    )
    split_vouchers = await bank_transfers.load_split_vouchers_for_lines(
        db, company=context.company, lines=lines
    )
    matched_pks = [line.transaction_pk for line in lines if line.transaction_pk is not None]
    matched_pks.extend(link.transaction_pk for line in lines for link in line.voucher_matches)
    matched_pks.extend(
        info.voucher.id for info in transfer_pairs.values() if info.voucher is not None
    )
    matched_pks.extend(tx.id for tx, _ in split_vouchers.values())
    reversed_ = await bank_service.reversed_vouchers(db, matched_pks)
    invoices = await bank_service.invoices_by_kid(
        db, company=context.company, kids=[line.kid for line in lines if line.kid]
    )
    supplier_suggestions = await bank_service.suggest_supplier_invoices(
        db, company=context.company, lines=lines, psd2_instructions=psd2_instructions
    )
    subledger_suggestions = await bank_subledger.suggest_subledger_open_items(
        db,
        company=context.company,
        lines=lines,
        invoices=invoices,
        supplier_suggestions=supplier_suggestions,
    )
    strong_subledger_ids = {
        lid for lid, items in subledger_suggestions.items() if any(s.strong for s in items)
    }
    ehf_suggestions = await bank_service.suggest_incoming_ehf(
        db, company=context.company, lines=lines
    )
    mail_suggestions = await bank_service.suggest_incoming_mails(
        db,
        company=context.company,
        lines=lines,
        include_email=can_see_mottak_mail(request, context),
    )
    transfer_suggestions = await bank_transfers.suggest_internal_transfers(
        db,
        company=context.company,
        lines=lines,
        psd2_instructions=psd2_instructions,
        invoices=invoices,
    )
    rule_suggestions = await bank_rules.suggest_rules(
        db,
        company=context.company,
        lines=lines,
        voucher_suggestions=suggestions,
        invoices=invoices,
        supplier_suggestions=supplier_suggestions,
        ehf_suggestions=ehf_suggestions,
        mail_suggestions=mail_suggestions,
        transfer_line_ids=set(transfer_suggestions.keys()),
        subledger_line_ids=strong_subledger_ids,
    )
    smart_suggestions = bank_smart.suggest_smart_lines(
        lines,
        voucher_suggestions=suggestions,
        invoices=invoices,
        supplier_suggestions=supplier_suggestions,
        ehf_suggestions=ehf_suggestions,
        mail_suggestions=mail_suggestions,
        transfer_suggestions=transfer_suggestions,
        rule_suggestions=rule_suggestions,
        subledger_line_ids=strong_subledger_ids,
    )
    refund_hints = await bank_smart.suggest_refund_hints(
        db,
        company=context.company,
        lines=lines,
        exclude_line_ids=set(transfer_suggestions.keys()),
    )
    return [
        _line_response(
            line,
            suggestions=suggestions.get(line.id),
            reversed_vouchers=reversed_,
            invoices=invoices,
            supplier_suggestions=supplier_suggestions.get(line.id),
            subledger_suggestions=subledger_suggestions.get(line.id),
            ehf_suggestions=ehf_suggestions.get(line.id),
            mail_suggestions=mail_suggestions.get(line.id),
            rule_suggestion=rule_suggestions.get(line.id),
            internal_transfer_suggestion=transfer_suggestions.get(line.id),
            transfer_pair=transfer_pairs.get(line.id),
            smart_suggestion=smart_suggestions.get(line.id),
            refund_hint=refund_hints.get(line.id),
            split_voucher=split_vouchers.get(line.id),
            psd2_instructions=psd2_instructions,
            connected_accounts=connected_accounts,
        )
        for line in lines
    ]


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/avstemming",
    openapi_extra=key_write("koble en banklinje til et bilag"),
)
async def confirm_match(
    line_id: int,
    payload: ConfirmMatchRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Reconcile a bank statement line 1:1 against an existing posted voucher (avstemming).

    Links ``line_id`` to ``voucher_id`` without modifying the voucher. Refusals:
    404 ``bank_line_not_found`` or ``voucher_not_found``; 409
    ``bank_line_already_matched``, ``voucher_already_matched``, ``period_locked``,
    or ``closed_financial_year``; 422 ``bank_match_mismatch`` if amount or
    direction does not match. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line = await bank_service.confirm_match(
        db,
        company=context.company,
        line_pk=line_id,
        voucher_pk=payload.voucher_id,
        user_id=user.id,
    )
    return _line_response(line)


@router.get("/companies/{company_id}/bank/uavstemte-bilag", openapi_extra=KEY_READ)
async def list_unmatched_bank_vouchers(
    context: CurrentCompany,
    db: DbSession,
    retning: CashFlowDirection | None = None,
    fra_dato: date | None = None,
    til_dato: date | None = None,
    sok: Annotated[str | None, Query(max_length=120)] = None,
    limit: int = Query(default=200, ge=1, le=500),
) -> list[UnmatchedBankVoucherResponse]:
    """List standing posted bank vouchers not yet reconciled to any bank line.

    Returns posted, non-reversed vouchers in this company that move money on
    ``1920`` or any bank-marked account (``is_bank_account``) and are not
    linked to any bank statement line (neither 1:1 nor via multi-voucher
    reconciliation). Filter by ``retning`` (``inn`` or ``ut``), ``fra_dato``,
    ``til_dato``, and ``sok`` (case-insensitive search across voucher number,
    description, party name, date, and amount) to pick one voucher for
    ``POST .../bank/linjer/{line_id}/avstemming`` or two or more vouchers for
    ``POST .../bank/linjer/{line_id}/flere-bilag``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await bank_service.list_unmatched_bank_vouchers(
        db,
        company=context.company,
        direction=retning,
        from_date=fra_dato,
        to_date=til_dato,
        search=sok,
        limit=limit,
    )
    return [
        UnmatchedBankVoucherResponse(
            voucher_id=item.voucher_id,
            voucher_no=item.voucher_no,
            occurred_on=item.occurred_on,
            description=item.description,
            amount=item.amount,
            direction=item.direction,
            bank_account=item.bank_account,
            party_name=item.party_name,
        )
        for item in items
    ]


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/flere-bilag",
    openapi_extra=key_write("koble banklinje til flere bilag"),
)
async def match_multiple_vouchers(
    line_id: int,
    payload: MatchMultipleVouchersRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Reconcile one bank statement line against two or more pre-existing vouchers.

    Links the bank statement line to all selected vouchers in
    ``bank_line_voucher_match`` without modifying any posted voucher, setting
    ``match_kind="flere_bilag"``. Use ``DELETE .../bank/linjer/{line_id}/avstemming``
    to undo the link and return the line and vouchers to unmatched status.

    Validates that every voucher belongs to this company (404
    ``voucher_not_found``), that at least two distinct standing posted vouchers
    are selected, that the line is not already reconciled (409
    ``bank_line_already_matched``), that none of the vouchers are already
    matched to another bank line (409 ``voucher_already_matched``), that the
    booking period and financial year are open (409 ``period_locked``,
    ``closed_financial_year``), that every voucher has a bank-account movement
    (``1920`` or bank-marked account) in the same direction as the bank line,
    and that the exact decimal sum of those bank movements equals the bank
    line's amount to the øre (422 ``bank_match_mismatch``). Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line = await bank_service.match_multiple_vouchers(
        db,
        company=context.company,
        line_pk=line_id,
        voucher_pks=payload.voucher_ids,
        user_id=user.id,
    )
    return _line_response(line)


@router.delete(
    "/companies/{company_id}/bank/linjer/{line_id}/avstemming",
    openapi_extra=key_write("fjerne koblingen mellom en banklinje og et bilag"),
)
async def remove_match(
    line_id: int, request: Request, context: CurrentCompany, db: DbSession
) -> LineResponse:
    """Remove the reconciliation link from a bank statement line, returning it to unmatched status.

    The linked voucher(s) remain untouched in the ledger (undoable). Returns the
    refreshed line together with fresh matching suggestions. Refusals: 404
    ``bank_line_not_found``; 409 ``period_locked`` or ``closed_financial_year``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line = await bank_service.remove_match(db, company=context.company, line_pk=line_id)
    show_psd2 = can_see_psd2(request, context)
    psd2_instructions = (
        await bank_service.psd2_instructions_for_lines(db, company=context.company, lines=[line])
        if show_psd2
        else None
    )
    connected_accounts = (
        await bank_service.connected_accounts_by_bank_account(
            db, company=context.company, active_only=True
        )
        if show_psd2
        else None
    )
    suggestions = await bank_service.suggest(
        db, company=context.company, lines=[line], psd2_instructions=psd2_instructions
    )
    invoices = await bank_service.invoices_by_kid(
        db, company=context.company, kids=[line.kid] if line.kid else []
    )
    supplier_suggestions = await bank_service.suggest_supplier_invoices(
        db, company=context.company, lines=[line], psd2_instructions=psd2_instructions
    )
    subledger_suggestions = await bank_subledger.suggest_subledger_open_items(
        db,
        company=context.company,
        lines=[line],
        invoices=invoices,
        supplier_suggestions=supplier_suggestions,
    )
    strong_subledger_ids = {
        lid for lid, items in subledger_suggestions.items() if any(s.strong for s in items)
    }
    ehf_suggestions = await bank_service.suggest_incoming_ehf(
        db, company=context.company, lines=[line]
    )
    mail_suggestions = await bank_service.suggest_incoming_mails(
        db,
        company=context.company,
        lines=[line],
        include_email=can_see_mottak_mail(request, context),
    )
    transfer_suggestions = await bank_transfers.suggest_internal_transfers(
        db,
        company=context.company,
        lines=[line],
        psd2_instructions=psd2_instructions,
        invoices=invoices,
    )
    rule_suggestions = await bank_rules.suggest_rules(
        db,
        company=context.company,
        lines=[line],
        voucher_suggestions=suggestions,
        invoices=invoices,
        supplier_suggestions=supplier_suggestions,
        ehf_suggestions=ehf_suggestions,
        mail_suggestions=mail_suggestions,
        transfer_line_ids=set(transfer_suggestions.keys()),
        subledger_line_ids=strong_subledger_ids,
    )
    smart_suggestions = bank_smart.suggest_smart_lines(
        [line],
        voucher_suggestions=suggestions,
        invoices=invoices,
        supplier_suggestions=supplier_suggestions,
        ehf_suggestions=ehf_suggestions,
        mail_suggestions=mail_suggestions,
        transfer_suggestions=transfer_suggestions,
        rule_suggestions=rule_suggestions,
        subledger_line_ids=strong_subledger_ids,
    )
    refund_hints = await bank_smart.suggest_refund_hints(
        db,
        company=context.company,
        lines=[line],
        exclude_line_ids=set(transfer_suggestions.keys()),
    )
    return _line_response(
        line,
        suggestions=suggestions.get(line.id),
        invoices=invoices,
        supplier_suggestions=supplier_suggestions.get(line.id),
        subledger_suggestions=subledger_suggestions.get(line.id),
        ehf_suggestions=ehf_suggestions.get(line.id),
        mail_suggestions=mail_suggestions.get(line.id),
        rule_suggestion=rule_suggestions.get(line.id),
        internal_transfer_suggestion=transfer_suggestions.get(line.id),
        smart_suggestion=smart_suggestions.get(line.id),
        refund_hint=refund_hints.get(line.id),
        psd2_instructions=psd2_instructions,
        connected_accounts=connected_accounts,
    )
