"""Bank rule (bankregler) CRUD, proposals, and single/batch rule application routes."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request, Response, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    can_see_mottak_mail,
    can_see_psd2,
    key_post,
    key_write,
)
from myntos.api.v1.bank.helpers import (
    _line_response,
    _rule_response,
    _rule_suggestion_response,
)
from myntos.api.v1.bank.schemas import (
    ApplyBankRuleRequest,
    BankRuleLineProposalResponse,
    BankRuleResponse,
    BatchApplyBankRulesRequest,
    CreateBankRuleRequest,
    LineResponse,
    StarterRulesResultResponse,
    UpdateBankRuleRequest,
)
from myntos.domain.bank import rules as bank_rules
from myntos.domain.bank import service as bank_service
from myntos.domain.bank import subledger_suggestions as bank_subledger
from myntos.domain.bank import transfers as bank_transfers
from myntos.domain.bank.service._common import _MAX_PG_INT32
from myntos.domain.identity.access import Permission, require_permission

router = APIRouter(tags=["bank"])


@router.get("/companies/{company_id}/bank/regler", openapi_extra=KEY_READ)
async def list_rules(
    context: CurrentCompany,
    db: DbSession,
    active_only: bool = Query(default=False),
) -> list[BankRuleResponse]:
    """List this company's bank rules (bankregler), ordered by priority ascending.

    A bank rule matches unexplained bank statement lines using safe, regex-free
    case-insensitive substring filters (``match_text``, ``match_counterparty``),
    direction (``inn``, ``ut``, or ``begge``), and optional ``min_amount`` /
    ``max_amount`` bounds in NOK (decimal strings). Rules propose a cash-flow
    category (``type_code``), optional VAT code override, optional customer or
    supplier (``party_id``), optional dimensions (``dimension_value_ids``), and
    a default description template.

    Rules never post vouchers silently on import. They attach a
    ``rule_suggestion`` to unmatched lines in ``GET .../bank/linjer`` and
    ``GET .../bank/regler/forslag`` whenever no voucher or open invoice match
    already wins. Pass ``active_only=true`` to omit paused rules. Needs
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rules = await bank_rules.list_rules(db, company=context.company, active_only=active_only)
    return [_rule_response(rule) for rule in rules]


@router.post(
    "/companies/{company_id}/bank/regler",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette en bankregel"),
)
async def create_rule(
    payload: CreateBankRuleRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> BankRuleResponse:
    """Create a per-company bank rule (bankregel) for posting suggestions.

    Specify a ``name``, ``direction`` (``inn``, ``ut``, or ``begge``), at least
    one safe substring filter (``match_text`` matching remittance, counterparty
    and bank info, and/or ``match_counterparty``), optional ``min_amount`` and
    ``max_amount`` bounds as decimal strings, ``priority`` (lower runs first,
    default 100), and the target cash-flow ``type_code`` from
    ``GET .../cashflow/types``. Optional ``tax_code``, ``party_id``,
    ``dimension_value_ids`` and ``description_template`` (supporting safe
    placeholders ``{motpart}``, ``{tekst}``, ``{dato}`` and ``{belop}``)
    further tailor the proposal.

    Refuses missing text filters or inconsistent bounds/directions (422
    ``invalid_bank_rule``), duplicate rules with identical matching criteria on
    the same company (409 ``duplicate_bank_rule``), unknown category or VAT
    code (422 ``unknown_cash_flow_type``, ``unknown_tax_code``), disabled
    farming add-on (409 ``segment_not_enabled``), and party or dimension ids
    outside this company (404 ``party_not_found``, ``dimension_not_found``).
    When ``tax_code`` is omitted, booking from the rule defaults safely to VAT
    code ``0`` (no input VAT deduction without a receipt). Needs
    ``ledger:write`` (Medlem or above).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    rule = await bank_rules.create_rule(
        db,
        company=context.company,
        name=payload.name,
        priority=payload.priority,
        direction=payload.direction,
        match_text=payload.match_text,
        match_counterparty=payload.match_counterparty,
        min_amount=payload.min_amount,
        max_amount=payload.max_amount,
        type_code=payload.type_code,
        tax_code=payload.tax_code,
        party_pk=payload.party_id,
        dimension_value_ids=payload.dimension_value_ids,
        description_template=payload.description_template,
        active=payload.active,
        created_by_user_id=user.id,
    )
    return _rule_response(rule)


@router.post(
    "/companies/{company_id}/bank/regler/standard",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("legge til standard bankregler"),
)
async def install_starter_rules(
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> StarterRulesResultResponse:
    """Add built-in Norwegian starter bank rules (standard bankregler) with one click.

    Adds four common rules idempotently: «Bankgebyr» (``gebyr`` ->
    ``bankgebyr``), «Kontohold» (``kontohold`` -> ``bankgebyr``),
    «Renteinntekt» (``rente`` inn -> ``renteinntekt``), and «Rentekostnad»
    (``rente`` ut -> ``rentekostnad``). Any template that already exists on this
    company is skipped rather than duplicated. Returns the newly created rules,
    the skipped count, and the company's full rule list. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    created, skipped = await bank_rules.install_starter_rules(
        db, company=context.company, created_by_user_id=user.id
    )
    all_rules = await bank_rules.list_rules(db, company=context.company)
    return StarterRulesResultResponse(
        company_id=context.company.id,
        created=[_rule_response(r) for r in created],
        skipped=skipped,
        rules=[_rule_response(r) for r in all_rules],
    )


@router.get("/companies/{company_id}/bank/regler/forslag", openapi_extra=KEY_READ)
async def list_rule_proposals(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=_MAX_PG_INT32),
) -> list[BankRuleLineProposalResponse]:
    """List unmatched bank lines that match an active bank rule (regelforslag).

    Evaluates active rules in priority order over unmatched bank lines that do
    not already have a voucher suggestion, an open customer invoice KID match,
    an open supplier invoice suggestion, a strong 1500/2400 subledger balance
    match, an unhandled EHF or strong Mottatt receipt match, or a detected
    internal transfer between two of the company's own bank accounts. Nothing
    is posted here: show the proposals to the user and confirm via
    ``POST .../bank/linjer/{line_id}/bokfor-regel`` or
    ``POST .../bank/regler/bokfor-forslag``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    lines = await bank_service.list_lines(
        db, company=context.company, matched=False, limit=limit, offset=offset
    )
    show_psd2 = can_see_psd2(request, context)
    psd2_instructions = (
        await bank_service.psd2_instructions_for_lines(db, company=context.company, lines=lines)
        if show_psd2
        else None
    )
    suggestions = await bank_service.suggest(
        db, company=context.company, lines=lines, psd2_instructions=psd2_instructions
    )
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
    return [
        BankRuleLineProposalResponse(
            line_id=line.id,
            company_id=line.company_id,
            booking_date=line.booking_date,
            amount=line.amount,
            direction=line.direction,
            counterparty_name=line.counterparty_name,
            remittance=line.remittance,
            additional_info=line.additional_info,
            rule_suggestion=_rule_suggestion_response(rule_suggestions[line.id]),
        )
        for line in lines
        if line.id in rule_suggestions
    ]


@router.post(
    "/companies/{company_id}/bank/regler/bokfor-forslag",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre valgte banklinjer etter bankregler"),
)
async def batch_apply_rule_proposals(
    payload: BatchApplyBankRulesRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> list[LineResponse]:
    """Atomically post and reconcile an explicitly confirmed batch of rule proposals.

    Accepts ``items: [{line_id, rule_id, description?}]`` naming the exact bank
    lines and rules the user reviewed and confirmed. Every voucher is posted
    through ``record_cash_flow`` on each line's ``booking_date`` (obeying period
    locks, closed years, VAT registration and account status) and linked as
    ``opprettet``. If any line or rule fails validation, nothing in the batch is
    posted.

    Refuses empty or duplicate lists (422 ``invalid_bank_rule``), already
    matched lines (409 ``bank_line_already_matched``), non-matching or inactive
    rules (422 ``bank_rule_not_matched``), locked periods or closed years (409
    ``period_locked``, ``closed_financial_year``), and ids outside this company
    (404 ``bank_line_not_found``, ``bank_rule_not_found``). Irreversible; needs
    ``ledger:write`` and the ``post`` agent scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    booked = await bank_rules.apply_rules_batch(
        db,
        company=context.company,
        items=[(item.line_id, item.rule_id, item.description) for item in payload.items],
        created_by_user_id=user.id,
    )
    return [_line_response(line) for line in booked]


@router.patch(
    "/companies/{company_id}/bank/regler/{rule_id}",
    openapi_extra=key_write("endre en bankregel"),
)
async def update_rule(
    rule_id: int,
    payload: UpdateBankRuleRequest,
    context: CurrentCompany,
    db: DbSession,
) -> BankRuleResponse:
    """Update a bank rule (bankregel) in place. Omitted fields stay unchanged.

    Pass explicit ``null`` on optional fields (``match_text``,
    ``match_counterparty``, ``min_amount``, ``max_amount``, ``tax_code``,
    ``party_id``, ``description_template``) to clear them. Existing vouchers
    already posted from the rule are never modified.

    Refuses another company's rule id (404 ``bank_rule_not_found``), duplicate
    rules with identical matching criteria (409 ``duplicate_bank_rule``),
    invalid rule fields (422 ``invalid_bank_rule``), and foreign party or
    dimension ids (404 ``party_not_found``, ``dimension_not_found``). Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    rule = await bank_rules.update_rule(
        db,
        company=context.company,
        rule_pk=rule_id,
        name=payload.name if "name" in fields and payload.name is not None else bank_rules.UNSET,
        priority=(
            payload.priority
            if "priority" in fields and payload.priority is not None
            else bank_rules.UNSET
        ),
        direction=(
            payload.direction
            if "direction" in fields and payload.direction is not None
            else bank_rules.UNSET
        ),
        match_text=payload.match_text if "match_text" in fields else bank_rules.UNSET,
        match_counterparty=(
            payload.match_counterparty if "match_counterparty" in fields else bank_rules.UNSET
        ),
        min_amount=payload.min_amount if "min_amount" in fields else bank_rules.UNSET,
        max_amount=payload.max_amount if "max_amount" in fields else bank_rules.UNSET,
        type_code=(
            payload.type_code
            if "type_code" in fields and payload.type_code is not None
            else bank_rules.UNSET
        ),
        tax_code=payload.tax_code if "tax_code" in fields else bank_rules.UNSET,
        party_pk=payload.party_id if "party_id" in fields else bank_rules.UNSET,
        dimension_value_ids=(
            payload.dimension_value_ids
            if "dimension_value_ids" in fields and payload.dimension_value_ids is not None
            else bank_rules.UNSET
        ),
        description_template=(
            payload.description_template if "description_template" in fields else bank_rules.UNSET
        ),
        active=(
            payload.active
            if "active" in fields and payload.active is not None
            else bank_rules.UNSET
        ),
    )
    return _rule_response(rule)


@router.delete(
    "/companies/{company_id}/bank/regler/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette en bankregel"),
)
async def delete_rule(
    rule_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Delete a bank rule (bankregel). Posted vouchers are never affected.

    Refuses ids outside this company with 404 ``bank_rule_not_found``. Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await bank_rules.delete_rule(db, company=context.company, rule_pk=rule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/bokfor-regel",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre banklinje etter bankregel"),
)
async def apply_rule_to_line(
    line_id: int,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
    payload: ApplyBankRuleRequest | None = None,
) -> LineResponse:
    """Book an unmatched bank line using a matching bank rule and reconcile atomically.

    Posts one cash-flow voucher through ``record_cash_flow`` dated on the bank
    line's ``booking_date`` for the exact bank amount, using the rule's
    ``type_code``, ``tax_code`` (defaulting safely to ``0`` when the rule has
    no explicit VAT code, so input VAT is never deducted without a receipt),
    ``party_id``, ``dimension_value_ids``, and rendered description, and links
    the bank line as ``opprettet`` in the same transaction. Pass ``rule_id`` to
    apply a specific active matching rule, or omit the body to use the
    highest-priority active rule matching the line. Optional ``description``
    and ``tax_code`` override the rule's defaults for this posting.

    Obeys period locks (409 ``period_locked``) and closed financial years (409
    ``closed_financial_year``). Refuses already reconciled lines (409
    ``bank_line_already_matched``), lines with no matching rule or an inactive
    rule (422 ``bank_rule_not_matched``), and ids outside this company (404
    ``bank_line_not_found``, ``bank_rule_not_found``). Irreversible; undo via
    voucher reversal. Needs ``ledger:write`` and the ``post`` agent scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or ApplyBankRuleRequest()
    line, _, _ = await bank_rules.apply_rule_to_line(
        db,
        company=context.company,
        line_pk=line_id,
        rule_pk=body.rule_id,
        description=body.description,
        tax_code=body.tax_code,
        created_by_user_id=user.id,
    )
    return _line_response(line)
